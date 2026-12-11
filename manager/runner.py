#!/usr/bin/env python3
"""GitHub Actions entrypoint for the Fabric crossplay server.

The server itself is a normal Java Edition Fabric server. Geyser-Fabric runs
inside it and bridges Bedrock clients, so PC (Java) and Android (Bedrock)
players share the same world.

This manager owns:

- the Java process (stdin console, graceful stop)
- online world backups (`save-off` / `save-all flush` / `save-on`)
- uploads to the private `mine-bot` releases (`java-world-backup` tag)
- player tracking and `status.json` for the Discord bot
- a `control.json` channel for stop / op / say / backup requests
- a session timer and an idle shutdown
"""

from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import threading
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
os.chdir(ROOT)

SERVER_DIR = Path(os.environ.get("SERVER_DIR", "server")).resolve()
BACKUP_DIR = Path(os.environ.get("BACKUP_DIR", "backups")).resolve()
LOG_DIR = Path(os.environ.get("LOG_DIR", "logs")).resolve()

SESSION_MINUTES = max(1, min(330, int(os.environ.get("SESSION_MINUTES", "320"))))
BACKUP_EVERY_MINUTES = max(5, int(os.environ.get("BACKUP_EVERY_MINUTES", "15")))
IDLE_MINUTES = max(5, int(os.environ.get("IDLE_MINUTES", "20")))

BACKUP_REPO = os.environ.get("BACKUP_REPO", "Musafir02/mine-bot").strip()
BACKUP_PAT = os.environ.get("BACKUP_PAT", "").strip()
BACKUP_TAG = os.environ.get("BACKUP_TAG", "java-world-backup").strip()
GITHUB_RUN_ID = os.environ.get("GITHUB_RUN_ID", "").strip()

JAVA_ADDRESS = os.environ.get("JAVA_ADDRESS", "").strip()
BEDROCK_ADDRESS = os.environ.get("BEDROCK_ADDRESS", "").strip()
AUTH_MODE = os.environ.get("AUTH_MODE", "offline").strip() or "offline"
MC_VERSION = os.environ.get("MC_VERSION", "26.3").strip()

WORLD_DIRS = ("world", "world_nether", "world_the_end")
EXTRA_BACKUP_PATHS = ("config/floodgate",)
KEEP_SNAPSHOTS = 5
CONTROL_POLL_SECONDS = 15
STATUS_HEARTBEAT_SECONDS = 90
MAX_EVENTS = 40
SAVE_TIMEOUT_SECONDS = 120
STOP_TIMEOUT_SECONDS = 180

GITHUB_API = "https://api.github.com"
GH_HEADERS = {
    "Authorization": f"Bearer {BACKUP_PAT}",
    "Accept": "application/vnd.github+json",
    "X-GitHub-Api-Version": "2022-11-28",
}

ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
# 26.3 no longer prints the old "]: Name joined the game" line reliably; it
# logs "Name[/ip:port] logged in with entity id ..." instead. Match every
# known shape, anchored so player chat cannot fake a join/leave.
_NAME = r"([A-Za-z0-9_.\-]{1,32})"
JOIN_RE = re.compile(r"(?:^|:\s*|\)\s*)" + _NAME + r" joined the game\s*$")
LOGIN_RE = re.compile(_NAME + r"\[[^\]]*\] logged in with entity id")
LEAVE_RE = re.compile(r"(?:^|:\s*|\)\s*)" + _NAME + r" left the game\s*$")
DISCONNECT_RE = re.compile(_NAME + r" lost connection:")
LIST_RE = re.compile(r"There are (\d+) of a max of \d+ players online")
READY_MARKER = 'For help, type "help"'

shutdown = threading.Event()
process_exited = threading.Event()
server_ready = threading.Event()
save_done = threading.Event()
list_result = threading.Event()
state_lock = threading.Lock()
backup_lock = threading.Lock()
process_lock = threading.Lock()

PROCESS: subprocess.Popen[str] | None = None
players: list[str] = []
events: list[dict] = []
event_seq = 0
last_nonempty = time.time()
started_at = ""
state = "starting"
stop_reason: str | None = None
desired_admins: set[str] = set()
opped: set[str] = set()
last_say_id = 0
last_backup_request_id = 0
last_player_count: int | None = None
backup_ok = False


def log(message: str) -> None:
    print(f"[manager] {message}", flush=True)


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# --------------------------------------------------------------------------- #
# Java process and console
# --------------------------------------------------------------------------- #
def is_running() -> bool:
    proc = PROCESS
    return proc is not None and proc.poll() is None


def send(command: str) -> None:
    with process_lock:
        proc = PROCESS
        if proc is None or proc.poll() is not None or proc.stdin is None:
            return
        try:
            proc.stdin.write(command + "\n")
            proc.stdin.flush()
        except Exception as exc:  # noqa: BLE001
            log(f"send '{command}' failed: {exc}")


def start_server() -> None:
    global PROCESS

    jar = SERVER_DIR / "fabric-server-launch.jar"
    if not jar.is_file():
        raise SystemExit(f"{jar} missing; the workflow must install Fabric first")

    java = shutil.which("java") or "java"
    memory = os.environ.get("JAVA_MEMORY", "6G").strip() or "6G"
    command = [
        java,
        f"-Xms{memory}",
        f"-Xmx{memory}",
        "-XX:+UseG1GC",
        "-XX:+ParallelRefProcEnabled",
        "-XX:MaxGCPauseMillis=200",
        "-XX:+UnlockExperimentalVMOptions",
        "-XX:+DisableExplicitGC",
        "-XX:+AlwaysPreTouch",
        "-XX:G1NewSizePercent=30",
        "-XX:G1MaxNewSizePercent=40",
        "-XX:G1HeapRegionSize=8M",
        "-XX:G1ReservePercent=20",
        "-XX:G1HeapWastePercent=5",
        "-XX:G1MixedGCCountTarget=4",
        "-XX:InitiatingHeapOccupancyPercent=15",
        "-XX:G1MixedGCLiveThresholdPercent=90",
        "-XX:G1RSetUpdatingPauseTimePercent=5",
        "-XX:SurvivorRatio=32",
        "-XX:+PerfDisableSharedMem",
        "-XX:MaxTenuringThreshold=1",
        "-Dusing.aikars.flags=https://mcflags.emc.gs",
        "-Daikars.new.flags=true",
        "-jar",
        "fabric-server-launch.jar",
        "nogui",
    ]

    log("starting Java server")
    PROCESS = subprocess.Popen(
        command,
        cwd=SERVER_DIR,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
        env=os.environ.copy(),
    )
    threading.Thread(target=reader_loop, args=(PROCESS,), daemon=True).start()


def reader_loop(proc: subprocess.Popen[str]) -> None:
    assert proc.stdout is not None
    for raw in proc.stdout:
        line = ANSI_RE.sub("", raw.rstrip("\n"))
        print(line, flush=True)
        handle_line(line)
    code = proc.wait()
    process_exited.set()
    if shutdown.is_set():
        log(f"Java server stopped (exit code {code})")
    else:
        log(f"Java server exited unexpectedly (code {code})")
        request_shutdown("crash")


def handle_line(line: str) -> None:
    global last_nonempty, last_player_count, state

    if READY_MARKER in line and not server_ready.is_set():
        server_ready.set()
        with state_lock:
            if state == "starting":
                state = "online"
        log("server ready")
        sync_ops()
        return

    if "Saved the game" in line or "Saved the world" in line:
        save_done.set()

    listed = LIST_RE.search(line)
    if listed:
        last_player_count = int(listed.group(1))
        list_result.set()

    joined = JOIN_RE.search(line) or LOGIN_RE.search(line)
    if joined:
        name = joined.group(1).strip()
        if name:
            with state_lock:
                already_online = name in players
                if not already_online:
                    players.append(name)
                last_nonempty = time.time()
            if not already_online:
                add_event("join", name)
                log(f"player joined: {name}")
                sync_ops()
        return

    left = LEAVE_RE.search(line) or DISCONNECT_RE.search(line)
    if left:
        name = left.group(1).strip()
        if name:
            with state_lock:
                was_online = name in players
                if was_online:
                    players.remove(name)
                opped.discard(name)
                if was_online:
                    last_nonempty = time.time()
            if was_online:
                add_event("leave", name)
                log(f"player left: {name}")


def stop_server() -> None:
    if not is_running():
        return
    log("sending stop")
    send("stop")
    deadline = time.time() + STOP_TIMEOUT_SECONDS
    while time.time() < deadline:
        if process_exited.wait(2):
            break
    if is_running():
        log("server did not stop in time; killing it")
        PROCESS.kill()  # type: ignore[union-attr]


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


def confirm_empty() -> bool:
    """Ask the server for the player list; True only when it clearly reports zero."""
    global last_player_count
    if not server_ready.is_set() or not is_running():
        return False
    list_result.clear()
    last_player_count = None
    send("list")
    if not list_result.wait(8):
        log("player list check timed out")
        return False
    return last_player_count == 0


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
            json={"tag_name": tag, "name": title, "body": "managed by mine-server"},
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
            "edition": "java+bedrock",
            "version": MC_VERSION,
            "auth_mode": AUTH_MODE,
            "java_address": JAVA_ADDRESS,
            "bedrock_address": BEDROCK_ADDRESS,
            # Kept for older bot builds; the Java address is the default.
            "join_address": JAVA_ADDRESS,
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
        (ROOT / "status.json").write_text(
            json.dumps(payload, indent=2), encoding="utf-8"
        )
    except OSError as exc:
        log(f"local status write failed: {exc}")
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


def ensure_release() -> None:
    result = gh(["release", "view", BACKUP_TAG, "--repo", BACKUP_REPO], check=False)
    if result.returncode != 0:
        gh(
            [
                "release",
                "create",
                BACKUP_TAG,
                "--repo",
                BACKUP_REPO,
                "--title",
                "Java world backups",
                "--notes",
                "Automatic backups from the Fabric crossplay server",
            ]
        )


def flush_world() -> bool:
    if not server_ready.is_set() or not is_running():
        return False
    save_done.clear()
    send("save-off")
    send("save-all flush")
    saved = save_done.wait(SAVE_TIMEOUT_SECONDS)
    send("save-on")
    if not saved:
        log(f"save-all did not confirm within {SAVE_TIMEOUT_SECONDS}s")
    return saved


def zip_worlds(destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(
        destination, "w", zipfile.ZIP_DEFLATED, compresslevel=6
    ) as archive:
        for name in (*WORLD_DIRS, *EXTRA_BACKUP_PATHS):
            root = SERVER_DIR / name
            if not root.exists():
                continue
            for path in root.rglob("*"):
                if not path.is_file() or path.name == "session.lock":
                    continue
                archive.write(path, path.relative_to(SERVER_DIR))


def verify_zip(path: Path) -> bool:
    try:
        with zipfile.ZipFile(path) as archive:
            return archive.testzip() is None
    except Exception as exc:  # noqa: BLE001
        log(f"zip integrity check failed for {path.name}: {exc}")
        return False


def prune_snapshots() -> None:
    result = gh(
        ["release", "view", BACKUP_TAG, "--repo", BACKUP_REPO, "--json", "assets"],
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
                BACKUP_TAG,
                old,
                "--yes",
                "--repo",
                BACKUP_REPO,
            ],
            check=False,
        )
        log(f"pruned old snapshot {old}")


def prune_local_backups(keep: Path) -> None:
    for path in BACKUP_DIR.glob("world-*.zip"):
        if path != keep and path.name != "world-latest.zip":
            try:
                path.unlink()
            except OSError:
                pass


def upload_backup(latest: Path, snapshot: Path) -> bool:
    if not BACKUP_PAT:
        log("BACKUP_PAT missing; keeping the backup locally")
        return False
    try:
        ensure_release()
        gh(
            [
                "release",
                "upload",
                BACKUP_TAG,
                str(latest),
                "--clobber",
                "--repo",
                BACKUP_REPO,
            ]
        )
        gh(
            [
                "release",
                "upload",
                BACKUP_TAG,
                str(snapshot),
                "--repo",
                BACKUP_REPO,
            ]
        )
    except subprocess.CalledProcessError as exc:
        log(f"backup upload failed: {exc.stderr.strip()[:500]}")
        return False

    prune_snapshots()
    log(f"uploaded world-latest.zip and {snapshot.name}")
    return True


def backup_once(reason: str = "scheduled") -> bool:
    global backup_ok

    with backup_lock:
        if not server_ready.is_set() or not is_running():
            return False

        log(f"backup started ({reason})")
        flushed = flush_world()
        latest = BACKUP_DIR / "world-latest.zip"
        stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
        snapshot = BACKUP_DIR / f"world-{stamp}.zip"

        try:
            zip_worlds(snapshot)
        except Exception as exc:  # noqa: BLE001
            log(f"backup zip failed: {exc}")
            snapshot.unlink(missing_ok=True)
            return False

        if not verify_zip(snapshot):
            log("backup failed the integrity check; not uploading")
            snapshot.unlink(missing_ok=True)
            return False

        shutil.copy2(snapshot, latest)
        uploaded = upload_backup(latest, snapshot)
        if uploaded:
            backup_ok = True
            (ROOT / ".backup-ok").write_text(utc_now(), encoding="utf-8")
            prune_local_backups(keep=latest)
        else:
            log(f"backup kept locally at {snapshot}")
        log(f"backup finished ({'saved' if flushed else 'unclean save'})")
        return uploaded


def backup_worker() -> None:
    if shutdown.wait(120):
        return
    backup_once("startup")
    while not shutdown.wait(BACKUP_EVERY_MINUTES * 60):
        backup_once("scheduled")


# --------------------------------------------------------------------------- #
# Discord control channel
# --------------------------------------------------------------------------- #
def control_worker() -> None:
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

        admins = {
            str(name).strip()
            for name in (control.get("admins") or [])
            if str(name).strip()
        }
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
            log("manual backup requested")
            threading.Thread(target=backup_once, args=("manual",), daemon=True).start()

        if shutdown.wait(CONTROL_POLL_SECONDS):
            return


def idle_worker() -> None:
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
        if server_ready.is_set():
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
    global last_nonempty, started_at, state

    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)

    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    started_at = utc_now()
    last_nonempty = time.time()

    if not (SERVER_DIR / "eula.txt").is_file():
        (SERVER_DIR / "eula.txt").write_text("eula=true\n", encoding="utf-8")

    start_server()
    log(
        f"session={SESSION_MINUTES} min, backup every {BACKUP_EVERY_MINUTES} min, "
        f"idle stop after {IDLE_MINUTES} min, auth={AUTH_MODE}, "
        f"java={JAVA_ADDRESS or '?'}, bedrock={BEDROCK_ADDRESS or '?'}"
    )

    publish_status()

    # Wait for the server to finish starting, or fail early.
    while not server_ready.is_set():
        if process_exited.wait(1):
            with state_lock:
                state = "crashed"
            publish_status()
            log("server exited before it was ready")
            return 1
        if shutdown.is_set():
            break

    threads = [
        threading.Thread(target=backup_worker, daemon=True),
        threading.Thread(target=control_worker, daemon=True),
        threading.Thread(target=idle_worker, daemon=True),
        threading.Thread(target=status_worker, daemon=True),
    ]
    for thread in threads:
        thread.start()

    shutdown.wait(SESSION_MINUTES * 60)

    with state_lock:
        state = "stopping"
    if not shutdown.is_set():
        request_shutdown("session")
    publish_status()

    if server_ready.is_set() and is_running():
        log("final online backup before shutdown")
        backup_once("shutdown")

    stop_server()

    # If the online backup failed, try one last offline zip before exiting.
    if server_ready.is_set() and not backup_ok:
        log("attempting an offline backup")
        latest = BACKUP_DIR / "world-latest.zip"
        stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
        snapshot = BACKUP_DIR / f"world-{stamp}.zip"
        try:
            zip_worlds(snapshot)
            if verify_zip(snapshot):
                shutil.copy2(snapshot, latest)
                if upload_backup(latest, snapshot):
                    (ROOT / ".backup-ok").write_text(utc_now(), encoding="utf-8")
        except Exception as exc:  # noqa: BLE001
            log(f"offline backup failed: {exc}")

    with state_lock:
        state = "offline"
    publish_status()
    log("manager exited")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
