# Supplier Integration Operations Runbook

Local reference-environment procedure. Simulated suppliers only; no live supplier or remote
environment is described here.

## 1. Start and seed the environment

```bash
set -a && . ./.env && set +a
docker compose up -d db backend worker integration-worker frontend
docker compose --profile simulators up -d supplier-api-sim supplier-sftp-sim

# create the reference connectors and encrypted credentials (idempotent)
docker compose run --rm -T \
  -e TRADEFLOW_DATABASE_URL="postgresql+psycopg://${TRADEFLOW_DB_APP_USER}:${TRADEFLOW_DB_APP_PASSWORD}@db:5432/tradeflow" \
  -e TRADEFLOW_INTEGRATION_SECRET_KEY -e TRADEFLOW_SIM_SUPPLIER_TOKEN -e TRADEFLOW_SIM_SFTP_PASSWORD \
  -v "$PWD:/app" backend python scripts/seed_phase5_integration.py
```

After adding a permission to the catalog, refresh existing roles:

```bash
docker compose run --rm -T -e TRADEFLOW_DATABASE_URL=... backend python -m backend.app.management sync-rbac
```

## 2. Verify connectivity

- UI: Integrations → Connections → **Test** on a REST or SFTP connector.
- API: `POST /api/v1/integrations/connections/{id}/test` (permission `integration.execute`).

Expected REST result: `{"result":"ok","status_code":200,"duration_ms":...}`.
Expected SFTP result: `{"status":"ok","host_key_sha256":"...","entries":N}`.

`blocked_destination`, `blocked_scheme`, `host_key_rejected` and `known_hosts_missing` are
security controls, not defects: they mean the destination is not permitted by configuration.

## 3. Run a synchronization

1. Ensure the connector is enabled and linked to a supplier.
2. UI: Synchronizations → choose mode (incremental or full snapshot).
3. The integration worker claims the job; the history refreshes every 10 seconds.

| Symptom | Likely cause | Action |
|---|---|---|
| 409 `synchronization_in_progress` | job already queued or running | wait for completion or inspect the job |
| `blocked_destination` | private/loopback target without opt-in | mark the connector as a reference simulator or use an allowlisted host |
| `http_401` | credential rejected | rotate the credential in the connector form |
| `interrupted_pagination` | upstream failed mid-pagination | retry; nothing was applied |
| `file_recently_modified` warning | upload still in progress | re-run after the file settles |
| `duplicate_source_file` batch | identical checksum already imported | nothing to do; the catalog is unchanged |

## 4. Review and apply imports

1. UI: Imports → **Preview** shows counts, validation issues and proposed changes.
2. Confirm high-severity discrepancies first (Discrepancies tab).
3. **Apply** requires `integration.import.approve`; the batch becomes `applied` or
   `partially_applied` and price revisions are written.

Applying is transactional: a failure rolls the batch back to its previous state and the catalog
keeps its prior values.

## 5. Resolve discrepancies

Accepting or rejecting requires a review comment; the action, actor, timestamp and category are
audited (`integration.discrepancy.resolved`). Dismissal marks the record without changing the
catalog.

## 6. Recover from a worker restart

The queue is durable. After the worker restarts:

- jobs in `running` with an expired lock are requeued (`recover_stale`);
- `queued` jobs remain until claimed;
- executions interrupted mid-run remain visible with their last recorded stage.

## 7. Troubleshooting data problems

```sql
-- recent executions with counters
select outcome, trigger_type, records_retrieved, records_invalid, discrepancy_count, error_code
from integration_execution order by started_at desc limit 10;

-- open high-severity discrepancies
select supplier_sku, category, detected_at from supplier_discrepancy
where status = 'open' and severity = 'high' order by detected_at desc;

-- price revisions for one supplier SKU
select p.supplier_sku, pr.amount, pr.lead_days, pr.valid_from, pr.valid_to
from product_price pr join supplier_product p on p.id = pr.supplier_product_id
order by pr.valid_from desc limit 20;
```

Do not edit staged rows directly; re-run the synchronization instead so counters, snapshots and
audit stay consistent.

## 8. Known limitations

- English-language supplier documents only; catalog files must be UTF-8/CP1252 CSV or XLSX.
- No centralized orchestration, dead-letter queue or alerting before Phase 9 (TD-015).
- Credential encryption depends on the environment key (TD-014).
- Reference simulators are labelled simulated environments and never represent live suppliers.
