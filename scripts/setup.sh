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
echo "Setup done. Data folder: $PSX_AGENT_HOME"
echo "Next: scripts/start.sh to open the dashboard; scripts/install_launchd.sh to run the scheduler automatically."
