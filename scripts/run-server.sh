#!/usr/bin/env bash
# Runs BDS with a stable stdin pipe so we can send "stop" and save the world.
set -uo pipefail

cd "$(dirname "$0")/../server"

SESSION_MINUTES="${SESSION_MINUTES:-320}"
if ! [[ "$SESSION_MINUTES" =~ ^[0-9]+$ ]]; then SESSION_MINUTES=320; fi
if (( SESSION_MINUTES < 1 )); then SESSION_MINUTES=1; fi
if (( SESSION_MINUTES > 330 )); then SESSION_MINUTES=330; fi

mkdir -p logs

FIFO="/tmp/bds_cmd_$$"
mkfifo "$FIFO"
exec 3<>"$FIFO"

BDS_PID=""
TIMER_PID=""

stop_server() {
  echo "stop" >&3 2>/dev/null || true
}

cleanup() {
  kill "$TIMER_PID" 2>/dev/null || true
  kill "$BDS_PID" 2>/dev/null || true
  exec 3>&- 2>/dev/null || true
  rm -f "$FIFO"
}

trap 'echo "Shutdown signal received"; stop_server' INT TERM

echo "Starting Bedrock server for ${SESSION_MINUTES} minutes..."
LD_LIBRARY_PATH=. ./bedrock_server < "$FIFO" > >(tee -a logs/console.log) 2>&1 &
BDS_PID=$!

(
  sleep $((SESSION_MINUTES * 60))
  echo "Session time over, stopping server..."
  echo "stop" >&3
) &
TIMER_PID=$!

wait "$BDS_PID"
EXIT_CODE=$?
echo "Server exited with code $EXIT_CODE"

cleanup
exit "$EXIT_CODE"
