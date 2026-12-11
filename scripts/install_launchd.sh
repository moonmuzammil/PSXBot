#!/usr/bin/env bash
# Install (or with --remove, uninstall) the launchd job that runs `psx-agent scheduler tick` every 15 minutes.
# Nothing is installed unless you run this script yourself.
set -euo pipefail
cd "$(dirname "$0")/.."
LABEL=com.psxagent.scheduler
DEST="$HOME/Library/LaunchAgents/$LABEL.plist"
if [ "${1:-}" = "--remove" ]; then
  launchctl bootout "gui/$(id -u)" "$DEST" 2>/dev/null || true
  rm -f "$DEST"; echo "Removed $LABEL"; exit 0
fi
REPO=$PWD
HOME_DIR=${PSX_AGENT_HOME:-$REPO/local_data}
mkdir -p "$HOME/Library/LaunchAgents" "$HOME_DIR/logs"
sed -e "s#__REPO__#$REPO#g" -e "s#__HOME__#$HOME_DIR#g" ops/launchd/$LABEL.plist.template >"$DEST"
plutil -lint "$DEST"
launchctl bootout "gui/$(id -u)" "$DEST" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$DEST"
echo "Installed $LABEL. Check with: psx-agent scheduler status   (logs: $HOME_DIR/logs/scheduler.log)"
