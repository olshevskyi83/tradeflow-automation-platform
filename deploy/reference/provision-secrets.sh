#!/usr/bin/env bash
# Provision fresh, independent the reference-deployment secrets (Phase 11, TD-026).
#
# Runs ON THE SERVER ONLY. Generates database, application-encryption and reference-administrator
# credentials with openssl, writes them to mode-0600 files, and never prints a value. Re-running is
# guarded: existing secrets are never overwritten, so rotating requires an explicit delete.
set -euo pipefail
umask 077

ROOT="${TRADEFLOW_DEPLOY_ROOT:-$HOME/tradeflow-reference}"
APP="$ROOT/app"

mkdir -p "$ROOT/tls" "$ROOT/backups" "$ROOT/logs" "$ROOT/secrets" "$APP/backups" "$APP/reports"

ENV_FILE="$APP/.env"
ADMIN_FILE="$ROOT/secrets/reference-admin-password"
CERT="$ROOT/tls/fullchain.pem"
KEY="$ROOT/tls/privkey.pem"

for existing in "$ENV_FILE" "$ADMIN_FILE" "$KEY"; do
  if [ -e "$existing" ]; then
    echo "refusing to overwrite existing secret material: $existing" >&2
    exit 1
  fi
done

# 48 hex characters (~192 bits) keeps the values URI-safe for the PostgreSQL DSN.
DB_ADMIN_PASSWORD="$(openssl rand -hex 24)"
DB_APP_PASSWORD="$(openssl rand -hex 24)"
INTEGRATION_SECRET_KEY="$(openssl rand -base64 32)"
REFERENCE_ADMIN_PASSWORD="Aa1!$(openssl rand -hex 16)"  # 36 chars: upper, lower, digit, symbol

cat >"$ENV_FILE" <<EOF
# Generated on the reference deployment host by deploy/reference/provision-secrets.sh.
# Never copy this file back to a workstation, Git or evidence.
COMPOSE_PROJECT_NAME=tradeflow-reference
TRADEFLOW_DB_ADMIN_PASSWORD=$DB_ADMIN_PASSWORD
TRADEFLOW_DB_APP_USER=tradeflow_app
TRADEFLOW_DB_APP_PASSWORD=$DB_APP_PASSWORD
TRADEFLOW_INTEGRATION_SECRET_KEY=$INTEGRATION_SECRET_KEY
TRADEFLOW_PROD_BIND=127.0.0.1
TRADEFLOW_DEPLOY_PORT=8443
TRADEFLOW_TLS_DIR=$ROOT/tls
TRADEFLOW_SMTP_ENABLED=false
EOF

printf '%s\n' "$REFERENCE_ADMIN_PASSWORD" >"$ADMIN_FILE"

openssl req -x509 -nodes -newkey rsa:3072 -days 365 \
  -subj "/CN=localhost/O=TradeFlow Reference Environment" \
  -addext "subjectAltName=DNS:localhost,IP:127.0.0.1" \
  -keyout "$KEY" -out "$CERT" >/dev/null 2>&1

chmod 600 "$ENV_FILE" "$ADMIN_FILE" "$KEY" "$CERT"
chmod 700 "$ROOT/secrets" "$ROOT/tls"

echo "provisioned secrets in $ROOT (mode 0600, values not disclosed)"
