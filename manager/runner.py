#!/usr/bin/env python3
"""Headless GitHub Actions entrypoint for the bedrock-server-manager core.

The core (`core/`, `utils/`, GPL-3.0) is copied from
https://github.com/colby-campbell/bedrock-server-manager. It owns the BDS
process and the online `save hold` / `save query` / `save resume` backup flow.
This wrapper adds:

- a session timer (GitHub Actions job limit)
- periodic online backups
- repackaging backups as `world-latest.zip` with a `worlds/<world>` layout
- uploads to the private `mine-bot` releases (`world-backup` tag)
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from pathlib import Path

# `python manager/runner.py` puts manager/ on sys.path, which is where core/
# and utils/ live.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from core import ServerAutomation, ServerConfig, ServerRunner  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
os.chdir(ROOT)

SESSION_MINUTES = max(1, min(330, int(os.environ.get("SESSION_MINUTES", "320"))))
BACKUP_EVERY_MINUTES = max(5, int(os.environ.get("BACKUP_EVERY_MINUTES", "30")))
BACKUP_REPO = os.environ.get("BACKUP_REPO", "Musafir02/mine-bot").strip()
BACKUP_PAT = os.environ.get("BACKUP_PAT", "").strip()
KEEP_SNAPSHOTS = 5

shutdown = threading.Event()


def log(message: str) -> None:
    print(f"[manager] {message}", flush=True)


def on_signal(signum, _frame) -> None:
    log(f"received signal {signum}; shutting down")
    shutdown.set()


def gh(args: list[str], check: bool = True) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["GH_TOKEN"] = BACKUP_PAT
    return subprocess.run(
        ["gh", *args],
        env=env,
        text=True,
        capture_output=True,
        check=check,
    )


def ensure_release(tag: str, title: str) -> None:
    result = gh(["release", "view", tag, "--repo", BACKUP_REPO], check=False)
    if result.returncode != 0:
        gh(
            [
                "release",
                "create",
                tag,
                "--repo",
                BACKUP_REPO,
                "--title",
                title,
                "--notes",
                "Automatic Bedrock world backups",
            ]
        )


def repackage_backup(backup_zip: Path, world_name: str, out_zip: Path) -> None:
    """Turn a manager backup zip into `worlds/<world_name>/...`.

    The manager zips one top-level directory (the backup name) whose contents
    are the world files. Older/other layouts may instead contain a directory
    literally named `world_name`, so both are supported.
    """
    with tempfile.TemporaryDirectory() as tmp:
        with zipfile.ZipFile(backup_zip) as archive:
            archive.extractall(tmp)

        top_level_dirs = [path for path in Path(tmp).iterdir() if path.is_dir()]
        candidates = [path for path in Path(tmp).rglob(world_name) if path.is_dir()]

        if len(top_level_dirs) == 1:
            world_dir = top_level_dirs[0]
        elif candidates:
            world_dir = candidates[0]
        else:
            raise RuntimeError(f"world directory not found in {backup_zip.name}")

        with zipfile.ZipFile(out_zip, "w", zipfile.ZIP_DEFLATED) as archive:
            for path in world_dir.rglob("*"):
                if path.is_file():
                    archive.write(
                        path,
                        Path("worlds") / world_name / path.relative_to(world_dir),
                    )


def prune_snapshots() -> None:
    result = gh(
        ["release", "view", "world-backup", "--repo", BACKUP_REPO, "--json", "assets"],
        check=False,
    )
    if result.returncode != 0:
        return

    names = [asset["name"] for asset in json.loads(result.stdout).get("assets", [])]
    snapshots = sorted(
        name
        for name in names
        if name.startswith("world-") and name.endswith(".zip") and name != "world-latest.zip"
    )
    for old in snapshots[:-KEEP_SNAPSHOTS]:
        gh(
            [
                "release",
                "delete-asset",
                "world-backup",
                old,
                "--yes",
                "--repo",
                BACKUP_REPO,
            ],
            check=False,
        )
        log(f"pruned old snapshot {old}")


def upload_latest_backup(config: ServerConfig) -> None:
    if not BACKUP_PAT:
        log("BACKUP_PAT missing; skipping release upload")
        return

    backup_root = Path(config.backup_folder)
    backups = sorted(
        backup_root.glob("*.zip"),
        key=lambda path: path.stat().st_mtime,
        reverse=True,
    )
    if not backups:
        log("no backup zip found; skipping upload")
        return

    latest = backups[0]
    stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime())

    with tempfile.TemporaryDirectory() as tmp:
        latest_zip = Path(tmp) / "world-latest.zip"
        snapshot_zip = Path(tmp) / f"world-{stamp}.zip"
        repackage_backup(latest, config.world_name, latest_zip)
        shutil.copy2(latest_zip, snapshot_zip)

        ensure_release("world-backup", "World backups")
        gh(
            [
                "release",
                "upload",
                "world-backup",
                str(latest_zip),
                "--clobber",
                "--repo",
                BACKUP_REPO,
            ]
        )
        gh(["release", "upload", "world-backup", str(snapshot_zip), "--repo", BACKUP_REPO])
        log(f"uploaded world-latest.zip and {snapshot_zip.name} from {latest.name}")

    prune_snapshots()


def backup_once(automation: ServerAutomation, config: ServerConfig) -> None:
    try:
        message = automation.smart_backup()
    except Exception as exc:
        log(f"backup failed: {exc}")
        return

    log(message)
    if not message.startswith("Backup completed"):
        return

    try:
        upload_latest_backup(config)
    except Exception as exc:
        log(f"backup upload failed: {exc}")


def main() -> int:
    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)

    config = ServerConfig()
    runner = ServerRunner(config)
    automation = ServerAutomation(config, runner)

    runner.stdout_broadcaster.subscribe(lambda _l, _t, _m, line: print(line, flush=True))
    automation.automation_output_broadcaster.subscribe(
        lambda _l, _t, _m, line: print(line, flush=True)
    )

    runner.start()
    log(
        f"server started; session={SESSION_MINUTES} min, "
        f"backup every {BACKUP_EVERY_MINUTES} min, backup repo={BACKUP_REPO}"
    )

    def backup_worker() -> None:
        # First backup soon after startup so even a short session leaves a
        # restorable release backup, then every BACKUP_EVERY_MINUTES.
        if shutdown.wait(150):
            return
        backup_once(automation, config)
        while not shutdown.wait(BACKUP_EVERY_MINUTES * 60):
            backup_once(automation, config)

    threading.Thread(target=backup_worker, daemon=True).start()

    shutdown.wait(SESSION_MINUTES * 60)

    try:
        if runner.is_running():
            log("final online backup before shutdown")
            backup_once(automation, config)
    finally:
        try:
            if runner.is_running():
                runner.stop()
        finally:
            try:
                if not runner.is_running():
                    message = automation.smart_backup()
                    log(message)
                    if message.startswith("Backup completed"):
                        upload_latest_backup(config)
            except Exception as exc:
                log(f"final offline backup failed: {exc}")
            automation.logger.stop()

    log("manager exited")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())