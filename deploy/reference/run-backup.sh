#!/usr/bin/env bash
# Server-side backup runner: reuses scripts/backup_stack.py against the deployed project.
# Usage: deploy/reference/run-backup.sh --output-dir "$HOME/tradeflow-reference/backups/phase11-..." --keep 3 --label reference-reference
#        deploy/reference/run-backup.sh --recover   # restart writers left stopped by a killed backup
set -euo pipefail
umask 077
ROOT="${TRADEFLOW_DEPLOY_ROOT:-$HOME/tradeflow-reference}"
cd "$ROOT/app"
export COMPOSE_FILE="compose.prod.yaml:compose.prod.tls.yaml:deploy/reference/compose.deploy.yaml"
export COMPOSE_PROJECT_NAME="tradeflow-reference"
# Every backup run first recovers an interrupted window (durable journal in
# reports/phase9-backup-window.json), so a killed backup cannot leave the API and workers down.
python3 scripts/backup_stack.py "$@"
# Publish the backup state into the container backup volume so the Operations page can report it.
STATE_FILE="reports/phase9-last-backup.json"
if [ -f "$STATE_FILE" ]; then
  docker compose exec -T backend sh -c 'cat > /var/lib/tradeflow/backups/last-backup.json' <"$STATE_FILE"
  echo "backup state published to the operations health volume"
fi
