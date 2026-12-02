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

# Wait for BDS's own NetherNet signaling to come up before probing the tunnel.
ready=0
for _ in $(seq 1 180); do
  if ! kill -0 "$BDS_PID" 2>/dev/null; then
    echo "Bedrock server exited during startup."
    break
  fi
  code="$(curl -s -o /dev/null -w '%{http_code}' -m 2 "http://127.0.0.1:19132/v1/join" || true)"
  if [[ "$code" =~ ^[0-9]{3}$ && "$code" != "000" ]]; then
    ready=1
    echo "Local NetherNet signaling is up (HTTP ${code})."
    break
  fi
  sleep 1
done

if (( ready == 1 )); then
  if [[ -n "${JOIN_ADDRESS:-}" ]]; then
    printf '%s\n' "$JOIN_ADDRESS" > logs/join-address.txt
    echo "Player join address: ${JOIN_ADDRESS}"
    join_host="${JOIN_ADDRESS%:*}"
    join_port="${JOIN_ADDRESS##*:}"
    code="$(curl -s -o /dev/null -w '%{http_code}' -m 10 "http://${join_host}:${join_port}/v1/join" || true)"
    if [[ "$code" =~ ^[0-9]{3}$ && "$code" != "000" ]]; then
      echo "Public NetherNet signaling via tunnel is up (HTTP ${code})."
    else
      echo "WARNING: public signaling probe failed (HTTP ${code:-000}). Tunnel may still be starting."
    fi
  fi
else
  echo "WARNING: local signaling did not come up; check logs/console.log."
fi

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
