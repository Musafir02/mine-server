#!/usr/bin/env python3
"""Headless GitHub Actions entrypoint for the bedrock-server-manager core.

The core (`core/`, `utils/`, GPL-3.0) is copied from
https://github.com/colby-campbell/bedrock-server-manager. It owns the BDS
process and the online `save hold` / `save query` / `save resume` backup flow.
This wrapper adds:

- a session timer (GitHub Actions job limit)
- periodic online backups (the first one soon after startup)
- repackaging backups as `world-latest.zip` with a `worlds/<world>` layout
- uploads to the private `mine-bot` releases (`world-backup` tag)
- player tracking, published to `status.json` for Discord join/leave messages
- a `control.json` channel for graceful stop requests and operator promotion
- an idle shutdown after IDLE_MINUTES with no players online
"""

from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import requests

# `python manager/runner.py` puts manager/ on sys.path, which is where core/
# and utils/ live.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from core import ServerAutomation, ServerConfig, ServerRunner  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
os.chdir(ROOT)

SESSION_MINUTES = max(1, min(330, int(os.environ.get("SESSION_MINUTES", "320"))))
BACKUP_EVERY_MINUTES = max(5, int(os.environ.get("BACKUP_EVERY_MINUTES", "30")))
IDLE_MINUTES = max(5, int(os.environ.get("IDLE_MINUTES", "20")))
BACKUP_REPO = os.environ.get("BACKUP_REPO", "Musafir02/mine-bot").strip()
BACKUP_PAT = os.environ.get("BACKUP_PAT", "").strip()
GITHUB_RUN_ID = os.environ.get("GITHUB_RUN_ID", "").strip()
JOIN_ADDRESS = os.environ.get("JOIN_ADDRESS", "").strip()
KEEP_SNAPSHOTS = 5
CONTROL_POLL_SECONDS = 15
STATUS_HEARTBEAT_SECONDS = 90
MAX_EVENTS = 40

GITHUB_API = "https://api.github.com"
GH_HEADERS = {
    "Authorization": f"Bearer {BACKUP_PAT}",
    "Accept": "application/vnd.github+json",
    "X-GitHub-Api-Version": "2022-11-28",
}
CONNECT_PATTERN = re.compile(r"Player connected:\s*([^,]+)")
DISCONNECT_PATTERN = re.compile(r"Player disconnected:\s*([^,]+)")

shutdown = threading.Event()
state_lock = threading.Lock()

RUNNER: ServerRunner | None = None
AUTOMATION: ServerAutomation | None = None
CONFIG: ServerConfig | None = None

players: list[str] = []
events: list[dict] = []
event_seq = 0
last_nonempty = time.time()
started_at = ""
state = "starting"
stop_reason: str | None = None
desired_admins: set[str] = set()
opped: set[str] = set()
server_ready = threading.Event()
backup_lock = threading.Lock()
last_say_id = 0
last_backup_request_id = 0


def log(message: str) -> None:
    print(f"[manager] {message}", flush=True)


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# --------------------------------------------------------------------------- #
# BDS process commands
# --------------------------------------------------------------------------- #
def send(command: str) -> None:
    try:
        if RUNNER is None:
            return
        with RUNNER.lock():
            if RUNNER.is_running():
                RUNNER.send_command(command)
    except Exception as exc:  # noqa: BLE001
        log(f"send_command '{command}' failed: {exc}")


def sync_ops() -> None:
    """Make online players' operator state match the desired admins list."""
    with state_lock:
        desired = set(desired_admins)
        online = set(players)
        current = set(opped)
    for name in (online & desired) - current:
        send(f"op {name}")
        log(f"granted operator: {name}")
        with state_lock:
            opped.add(name)
    for name in current - desired:
        send(f"deop {name}")
        log(f"revoked operator: {name}")
        with state_lock:
            opped.discard(name)


# --------------------------------------------------------------------------- #
# Player tracking + events
# --------------------------------------------------------------------------- #
def add_event(kind: str, player: str) -> None:
    global event_seq
    with state_lock:
        event_seq += 1
        events.append(
            {
                "seq": event_seq,
                "type": kind,
                "player": player,
                "online": list(players),
                "count": len(players),
                "ts": utc_now(),
            }
        )
        del events[:-MAX_EVENTS]


def handle_server_output(_level, _timestamp, message: str, _line: str) -> None:
    global last_nonempty, state
    if "Server started" in message and not server_ready.is_set():
        server_ready.set()
        with state_lock:
            if state == "starting":
                state = "online"
        log("server reported ready")
        sync_ops()

    connect = CONNECT_PATTERN.search(message)
    if connect:
        name = connect.group(1).strip()
        if name:
            with state_lock:
                if name not in players:
                    players.append(name)
                last_nonempty = time.time()
            add_event("join", name)
            log(f"player joined: {name}")
            sync_ops()
        return

    disconnect = DISCONNECT_PATTERN.search(message)
    if disconnect:
        name = disconnect.group(1).strip()
        if name:
            with state_lock:
                if name in players:
                    players.remove(name)
                opped.discard(name)
                last_nonempty = time.time()
            add_event("leave", name)
            log(f"player left: {name}")


def confirm_empty() -> bool:
    """Ask BDS for the player list; True only when it clearly reports zero."""
    if RUNNER is None or not RUNNER.is_running() or AUTOMATION is None:
        return False
    try:
        with RUNNER.lock():
            report = AUTOMATION.get_online_players()
    except Exception as exc:  # noqa: BLE001
        log(f"player list check failed: {exc}")
        return False
    return "There are 0/" in report


# --------------------------------------------------------------------------- #
# GitHub release assets: status.json (write) and control.json (read)
# --------------------------------------------------------------------------- #
def gh_release(tag: str):
    response = requests.get(
        f"{GITHUB_API}/repos/{BACKUP_REPO}/releases/tags/{tag}",
        headers=GH_HEADERS,
        timeout=30,
    )
    if response.status_code == 404:
        return None
    response.raise_for_status()
    return response.json()


def gh_read_json(tag: str, name: str):
    release = gh_release(tag)
    if not release:
        return None
    asset = next((a for a in release.get("assets", []) if a.get("name") == name), None)
    if not asset:
        return None
    response = requests.get(
        asset["url"],
        headers={**GH_HEADERS, "Accept": "application/octet-stream"},
        timeout=30,
    )
    if response.status_code != 200:
        return None
    try:
        return response.json()
    except ValueError:
        return None


def gh_write_json(tag: str, title: str, name: str, payload: dict) -> None:
    if not BACKUP_PAT:
        return
    release = gh_release(tag)
    if release is None:
        created = requests.post(
            f"{GITHUB_API}/repos/{BACKUP_REPO}/releases",
            headers=GH_HEADERS,
            json={"tag_name": tag, "name": title, "body": "managed by mine-bot"},
            timeout=30,
        )
        created.raise_for_status()
        release = gh_release(tag)
    for asset in release.get("assets", []):
        if asset.get("name") == name:
            requests.delete(
                f"{GITHUB_API}/repos/{BACKUP_REPO}/releases/assets/{asset['id']}",
                headers=GH_HEADERS,
                timeout=30,
            )
    response = requests.post(
        f"https://uploads.github.com/repos/{BACKUP_REPO}/releases/{release['id']}/assets",
        headers={**GH_HEADERS, "Content-Type": "application/json"},
        params={"name": name},
        data=json.dumps(payload).encode("utf-8"),
        timeout=30,
    )
    response.raise_for_status()


def status_payload() -> dict:
    with state_lock:
        return {
            "state": state,
            "join_address": JOIN_ADDRESS,
            "run_id": GITHUB_RUN_ID,
            "started_at": started_at,
            "updated_at": utc_now(),
            "players": list(players),
            "count": len(players),
            "event_seq": event_seq,
            "events": list(events),
            "idle_minutes": IDLE_MINUTES,
            "reason": stop_reason,
        }


def publish_status() -> None:
    payload = status_payload()
    try:
        gh_write_json("status", "Server status", "status.json", payload)
    except Exception as exc:  # noqa: BLE001
        log(f"status publish failed: {exc}")


# --------------------------------------------------------------------------- #
# Backups
# --------------------------------------------------------------------------- #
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
    """Turn a manager backup zip into `worlds/<world_name>/...`."""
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


def verify_zip(path: Path) -> bool:
    """Check a zip's CRCs before uploading it as a backup."""
    try:
        with zipfile.ZipFile(path) as archive:
            return archive.testzip() is None
    except Exception as exc:  # noqa: BLE001
        log(f"zip integrity check failed for {path.name}: {exc}")
        return False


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
        if not verify_zip(latest_zip):
            log(f"skipping upload: {latest_zip.name} failed the integrity check")
            return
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
    with backup_lock:
        try:
            message = automation.smart_backup()
        except Exception as exc:  # noqa: BLE001
            log(f"backup failed: {exc}")
            return

        log(message)
        if not message.startswith("Backup completed"):
            return

        try:
            upload_latest_backup(config)
        except Exception as exc:  # noqa: BLE001
            log(f"backup upload failed: {exc}")


# --------------------------------------------------------------------------- #
# Background workers
# --------------------------------------------------------------------------- #
def backup_worker(automation: ServerAutomation, config: ServerConfig) -> None:
    # First backup soon after startup so even a short session leaves a
    # restorable release backup, then every BACKUP_EVERY_MINUTES.
    if shutdown.wait(150):
        return
    backup_once(automation, config)
    while not shutdown.wait(BACKUP_EVERY_MINUTES * 60):
        backup_once(automation, config)


def control_worker() -> None:
    """Poll control.json for stop requests, operator changes, say and backup."""
    global desired_admins, last_say_id, last_backup_request_id
    while not shutdown.is_set():
        try:
            control = gh_read_json("control", "control.json") or {}
        except Exception as exc:  # noqa: BLE001
            log(f"control read failed: {exc}")
            control = {}

        stop_run = control.get("stop_run_id")
        if (
            stop_run
            and GITHUB_RUN_ID
            and str(stop_run) == GITHUB_RUN_ID
            and not shutdown.is_set()
        ):
            log("graceful stop requested from Discord")
            if server_ready.is_set():
                send("say Server is shutting down for a backup.")
            request_shutdown("stop")
            return

        admins = {str(name).strip() for name in (control.get("admins") or []) if str(name).strip()}
        with state_lock:
            desired_admins = admins
        sync_ops()

        say = control.get("say") or {}
        try:
            say_id = int(say.get("id") or 0)
        except (TypeError, ValueError):
            say_id = 0
        if (
            say.get("run_id")
            and str(say.get("run_id")) == GITHUB_RUN_ID
            and say_id > last_say_id
        ):
            last_say_id = say_id
            text = " ".join(str(say.get("text") or "").split())
            if text:
                send(f"say {text}")
                log(f"say requested: {text}")

        backup_request = control.get("backup") or {}
        try:
            backup_id = int(backup_request.get("id") or 0)
        except (TypeError, ValueError):
            backup_id = 0
        if (
            backup_request.get("run_id")
            and str(backup_request.get("run_id")) == GITHUB_RUN_ID
            and backup_id > last_backup_request_id
        ):
            last_backup_request_id = backup_id
            if AUTOMATION is not None and CONFIG is not None:
                log("manual backup requested")
                threading.Thread(
                    target=backup_once, args=(AUTOMATION, CONFIG), daemon=True
                ).start()

        if shutdown.wait(CONTROL_POLL_SECONDS):
            return


def idle_worker() -> None:
    """Stop gracefully once nobody has been online for IDLE_MINUTES."""
    global last_nonempty
    while not shutdown.is_set():
        if shutdown.wait(60):
            return
        if not server_ready.is_set():
            continue
        with state_lock:
            empty = not players
            idle_for = time.time() - last_nonempty
        if not empty or idle_for < IDLE_MINUTES * 60:
            continue
        if not confirm_empty():
            with state_lock:
                last_nonempty = time.time()
            continue
        log(f"no players for {idle_for / 60:.1f} min; stopping (idle)")
        send("say Server shutting down (idle). Backing up first.")
        request_shutdown("idle")
        return


def status_worker() -> None:
    last_signature = None
    last_publish = 0.0
    while not shutdown.is_set():
        with state_lock:
            signature = (state, tuple(players), event_seq)
        now = time.time()
        if signature != last_signature or now - last_publish >= STATUS_HEARTBEAT_SECONDS:
            publish_status()
            last_signature = signature
            last_publish = now
        if shutdown.wait(10):
            return


def request_shutdown(reason: str) -> None:
    global stop_reason
    with state_lock:
        stop_reason = reason
    shutdown.set()


def on_signal(signum, _frame) -> None:
    log(f"received signal {signum}; shutting down")
    request_shutdown("signal")


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #
def main() -> int:
    global RUNNER, AUTOMATION, CONFIG, started_at, state, last_nonempty

    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)

    config = ServerConfig()
    runner = ServerRunner(config)
    automation = ServerAutomation(config, runner)
    RUNNER = runner
    AUTOMATION = automation
    CONFIG = config

    runner.stdout_broadcaster.subscribe(lambda _l, _t, _m, line: print(line, flush=True))
    runner.stdout_broadcaster.subscribe(handle_server_output)
    automation.automation_output_broadcaster.subscribe(
        lambda _l, _t, _m, line: print(line, flush=True)
    )

    started_at = utc_now()
    last_nonempty = time.time()
    runner.start()
    log(
        f"server started; session={SESSION_MINUTES} min, "
        f"backup every {BACKUP_EVERY_MINUTES} min, idle stop after {IDLE_MINUTES} min, "
        f"backup repo={BACKUP_REPO}"
    )

    threads = [
        threading.Thread(target=backup_worker, args=(automation, config), daemon=True),
        threading.Thread(target=control_worker, daemon=True),
        threading.Thread(target=idle_worker, daemon=True),
        threading.Thread(target=status_worker, daemon=True),
    ]
    for thread in threads:
        thread.start()

    publish_status()

    shutdown.wait(SESSION_MINUTES * 60)

    with state_lock:
        state = "stopping"
    publish_status()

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
            except Exception as exc:  # noqa: BLE001
                log(f"final offline backup failed: {exc}")
            automation.logger.stop()

    with state_lock:
        state = "offline"
    publish_status()
    log("manager exited")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
