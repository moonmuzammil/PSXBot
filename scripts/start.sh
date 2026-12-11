#!/usr/bin/env bash
# Start the dashboard on http://127.0.0.1:8501 in the background (logs in $PSX_AGENT_HOME/logs).
set -euo pipefail
cd "$(dirname "$0")/.."
# shellcheck disable=SC1091
source .venv/bin/activate
export PSX_AGENT_HOME=${PSX_AGENT_HOME:-$PWD/local_data}
mkdir -p "$PSX_AGENT_HOME/logs"
PIDFILE="$PSX_AGENT_HOME/ui.pid"
if [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; then
  echo "Dashboard already running (pid $(cat "$PIDFILE")): http://127.0.0.1:8501"; exit 0
fi
nohup psx-agent ui >"$PSX_AGENT_HOME/logs/ui.log" 2>&1 &
echo $! >"$PIDFILE"
echo "Dashboard: http://127.0.0.1:8501 (pid $!)"
