#!/usr/bin/env bash
# Run the reference demo dataset + end-to-end workflow script inside the deployed stack.
# Usage: deploy/reference/run-demo-seed.sh --output /tmp/demo-dataset.json
set -euo pipefail
ROOT="${TRADEFLOW_DEPLOY_ROOT:-$HOME/tradeflow-reference}"
cd "$ROOT/app"
export COMPOSE_FILE="compose.prod.yaml:compose.prod.tls.yaml:deploy/reference/compose.deploy.yaml:deploy/reference/compose.simulators.yaml"
export COMPOSE_PROJECT_NAME="tradeflow-reference"
env_value() { grep -E "^$1=" .env | cut -d= -f2-; }
exec docker compose run --rm --no-deps -T \
  -v "$PWD/scripts:/app/scripts:ro" \
  -e TRADEFLOW_REFERENCE_ADMIN_PASSWORD="$(cat "$ROOT/secrets/reference-admin-password")" \
  -e TRADEFLOW_DEMO_USERS_PASSWORD="$(cat "$ROOT/secrets/demo-users-password")" \
  -e TRADEFLOW_SIM_SUPPLIER_TOKEN="$(env_value TRADEFLOW_SIM_SUPPLIER_TOKEN)" \
  -e TRADEFLOW_SIM_ERP_TOKEN="$(env_value TRADEFLOW_SIM_ERP_TOKEN)" \
  -e TRADEFLOW_SIM_CARRIER_TOKEN="$(env_value TRADEFLOW_SIM_CARRIER_TOKEN)" \
  -e TRADEFLOW_SIM_CONTROL_TOKEN="$(env_value TRADEFLOW_SIM_CONTROL_TOKEN)" \
  backend python scripts/demo_reference_dataset.py "$@"
