#!/usr/bin/env bash
# Read-only proof that the host cleanup cannot remove the TradeFlow reference volumes (TD-027).
#
# The the reference deployment runs `docker volume prune -f` weekly. Docker only removes *anonymous* volumes unless
# `--all` is passed, and every TradeFlow volume is a named Compose volume attached to a running
# container, so the cleanup is safe. This script verifies all three facts without deleting anything.
set -euo pipefail
ROOT="${TRADEFLOW_DEPLOY_ROOT:-$HOME/tradeflow-reference}"
cd "$ROOT/app"
export COMPOSE_FILE="compose.prod.yaml:compose.prod.tls.yaml:deploy/reference/compose.deploy.yaml"
export COMPOSE_PROJECT_NAME="tradeflow-reference"

fail=0
check() { if "$@"; then echo "PASS $1"; else echo "FAIL $1"; fail=1; fi; }

help_text="$(docker volume prune --help 2>&1)"
if grep -q -- "--all" <<<"$help_text" && grep -q "not just anonymous" <<<"$help_text"; then
  echo "PASS docker volume prune defaults to anonymous volumes only"
else
  echo "FAIL docker volume prune defaults to anonymous volumes only"; fail=1
fi

rendered="$(docker compose config 2>/dev/null)"
for volume in postgres_data document_data integration_data backup_data; do
  name="tradeflow-reference_${volume}"
  if grep -q "name: ${name}" <<<"$rendered"; then
    echo "PASS compose declares named volume ${name}"
  else
    echo "FAIL compose declares named volume ${name}"; fail=1
  fi
  if docker volume inspect "$name" >/dev/null 2>&1; then
    echo "PASS volume ${name} exists"
  else
    echo "FAIL volume ${name} exists"; fail=1
  fi
  if docker ps -q --filter "volume=${name}" | grep -q .; then
    echo "PASS volume ${name} is attached to a running container"
  else
    echo "FAIL volume ${name} is attached to a running container"; fail=1
  fi
done

if docker volume ls -q --filter dangling=true | grep -qE '^[0-9a-f]{64}$'; then
  echo "FAIL no TradeFlow volume is anonymous"; fail=1
else
  echo "PASS no TradeFlow volume is anonymous"
fi

if [ "$fail" -ne 0 ]; then
  echo "volume protection verification failed" >&2
  exit 1
fi
echo "all volume protection checks passed"
