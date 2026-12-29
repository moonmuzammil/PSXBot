#!/usr/bin/env bash
# Start practice fills during market hours in the background (logs in $PSX_AGENT_HOME/logs/watch.log).
# Needs [live_watch] enabled = true in $PSX_AGENT_HOME/config.toml. Practice only: it never places a real order.
set -euo pipefail
cd "$(dirname "$0")/.."
# shellcheck disable=SC1091
source .venv/bin/activate
export PSX_AGENT_HOME=${PSX_AGENT_HOME:-$PWD/local_data}
mkdir -p "$PSX_AGENT_HOME/logs"
PIDFILE="$PSX_AGENT_HOME/watch.pid"
if [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; then
  echo "Watcher already running (pid $(cat "$PIDFILE"))"; exit 0
fi
nohup psx-agent watch >>"$PSX_AGENT_HOME/logs/watch.log" 2>&1 &
pid=$!
sleep 2
if ! kill -0 "$pid" 2>/dev/null; then
  echo "Watcher did not start:"; tail -3 "$PSX_AGENT_HOME/logs/watch.log"; exit 1
fi
echo $pid >"$PIDFILE"
echo "Watcher running (pid $pid). Stop it with scripts/watch_stop.sh"
