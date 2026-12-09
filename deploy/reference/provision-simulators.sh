#!/usr/bin/env bash
# Generate the synthetic simulator tokens and the demonstration-user password ON THE SERVER.
# Idempotent: existing values are never replaced, and no value is printed.
set -euo pipefail
umask 077

ROOT="${TRADEFLOW_DEPLOY_ROOT:-$HOME/tradeflow-reference}"
ENV_FILE="$ROOT/app/.env"
DEMO_FILE="$ROOT/secrets/demo-users-password"

if [ ! -f "$ENV_FILE" ]; then
  echo "missing $ENV_FILE; run deploy/reference/provision-secrets.sh first" >&2
  exit 1
fi

ensure_key() {
  local key="$1"
  if grep -q "^${key}=" "$ENV_FILE"; then
    echo "$key already present"
    return
  fi
  printf '%s=%s\n' "$key" "$(openssl rand -hex 24)" >>"$ENV_FILE"
  echo "$key generated"
}

ensure_key TRADEFLOW_SIM_SUPPLIER_TOKEN
ensure_key TRADEFLOW_SIM_ERP_TOKEN
ensure_key TRADEFLOW_SIM_CARRIER_TOKEN
ensure_key TRADEFLOW_SIM_CONTROL_TOKEN

if [ -f "$DEMO_FILE" ]; then
  echo "demo user password already present"
else
  printf 'Aa1!%s\n' "$(openssl rand -hex 16)" >"$DEMO_FILE"
  echo "demo user password generated"
fi

chmod 600 "$ENV_FILE" "$DEMO_FILE"
echo "simulator tokens and demo password are provisioned (values not disclosed)"
