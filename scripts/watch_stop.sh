#!/usr/bin/env bash
# Stop the watcher started by watch_start.sh.
set -euo pipefail
cd "$(dirname "$0")/.."
export PSX_AGENT_HOME=${PSX_AGENT_HOME:-$PWD/local_data}
PIDFILE="$PSX_AGENT_HOME/watch.pid"
if [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; then
  kill "$(cat "$PIDFILE")" && rm -f "$PIDFILE" && echo "Watcher stopped"
else
  rm -f "$PIDFILE"; echo "Watcher was not running"
fi
