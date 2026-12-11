#!/usr/bin/env bash
# Stop the dashboard started by start.sh. The scheduler (launchd) is managed by install_launchd.sh --remove.
set -euo pipefail
cd "$(dirname "$0")/.."
export PSX_AGENT_HOME=${PSX_AGENT_HOME:-$PWD/local_data}
PIDFILE="$PSX_AGENT_HOME/ui.pid"
if [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; then
  kill "$(cat "$PIDFILE")" && rm -f "$PIDFILE" && echo "Dashboard stopped"
else
  rm -f "$PIDFILE"; echo "Dashboard was not running"
fi
