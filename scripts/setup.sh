#!/usr/bin/env bash
# One-time setup on the Mac: virtualenv, install, initialise the data folder. Safe to rerun.
set -euo pipefail
cd "$(dirname "$0")/.."
PY=${PYTHON:-python3}
"$PY" -c 'import sys; assert sys.version_info >= (3, 11), "Python 3.11+ needed (brew install python@3.12)"'
[ -d .venv ] || "$PY" -m venv .venv
# shellcheck disable=SC1091
source .venv/bin/activate
pip install -q --upgrade pip
pip install -q -e ".[ui,dev]"
export PSX_AGENT_HOME=${PSX_AGENT_HOME:-$PWD/local_data}
psx-agent init
psx-agent status
# Optional: wake the Mac from sleep at 09:00 PKT on weekdays so the scheduler is running before the open.
# Run as: PSX_WAKE=1 scripts/setup.sh   (asks for your password; undo with: sudo pmset repeat cancel)
if [ "${PSX_WAKE:-0}" = "1" ]; then
  WAKE=$(python3 - <<'PY'
from datetime import datetime, time
from zoneinfo import ZoneInfo
pkt = datetime.combine(datetime.now(ZoneInfo("Asia/Karachi")).date(), time(9, 0), ZoneInfo("Asia/Karachi"))
local = pkt.astimezone()
shift = (local.date() - pkt.date()).days
print(local.strftime("%H:%M:%S"), shift)
PY
)
  set -- $WAKE
  if [ "$2" != "0" ]; then
    echo "09:00 PKT falls on a different day in this Mac's time zone; set the wake time by hand with pmset."
  else
    echo "Scheduling wake at $1 local time (09:00 PKT), Monday to Friday"
    sudo pmset repeat wakeorpoweron MTWRF "$1"
    pmset -g sched
  fi
fi
echo "Setup done. Data folder: $PSX_AGENT_HOME"
echo "Next: scripts/start.sh to open the dashboard; scripts/install_launchd.sh to run the scheduler automatically."
