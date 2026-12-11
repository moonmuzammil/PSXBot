#!/usr/bin/env bash
# Write a verified database backup to $PSX_AGENT_HOME/backups (keeps the latest 14).
# Optional: BACKUP_COPY_TO=/Volumes/External/psx-backups to copy it off the Mac's disk too.
set -euo pipefail
cd "$(dirname "$0")/.."
# shellcheck disable=SC1091
source .venv/bin/activate
export PSX_AGENT_HOME=${PSX_AGENT_HOME:-$PWD/local_data}
psx-agent backup
if [ -n "${BACKUP_COPY_TO:-}" ]; then
  latest=$(ls -t "$PSX_AGENT_HOME"/backups/psx_agent-*.db | head -1)
  mkdir -p "$BACKUP_COPY_TO" && cp "$latest" "$latest.json" "$BACKUP_COPY_TO"/ && echo "Copied to $BACKUP_COPY_TO"
fi
