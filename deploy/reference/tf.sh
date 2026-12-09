#!/usr/bin/env bash
# Compose wrapper for the reference deployment (Phase 11).
# Usage: deploy/reference/tf.sh ps | logs backend | exec -T backend ... | up -d ...
set -euo pipefail
ROOT="${TRADEFLOW_DEPLOY_ROOT:-$HOME/tradeflow-reference}"
cd "$ROOT/app"
export COMPOSE_FILE="compose.prod.yaml:compose.prod.tls.yaml:deploy/reference/compose.deploy.yaml:deploy/reference/compose.simulators.yaml"
export COMPOSE_PROJECT_NAME="tradeflow-reference"
exec docker compose "$@"
