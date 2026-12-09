# Supplier Integration Architecture (Engineering Phase 5)

Status: implemented and locally verified. Simulated reference environments, not live supplier
connections. Contractual Module 3 is shared with Phase 6 (procurement routing, ERP sync,
supplier confirmations, full currency reconciliation) and is **not** delivered by Phase 5.

## 1. Scope of this architecture

| Capability | Implementation |
|---|---|
| Supplier REST API connector | `backend/app/integrations/rest_connector.py` (httpx, async core with sync facade) |
| Supplier SFTP connector | `backend/app/integrations/sftp_connector.py` (paramiko, strict host keys) |
| Catalog import (CSV/XLSX/manual upload) | `parsers.py`, `catalog_profiles.py`, `staging.py` |
| Normalization and validation | `normalization.py` |
| Reconciliation and price history | `reconciliation.py`, `apply.py` |
| Discrepancy management | `discrepancies.py`, `api/integrations.py` |
| Execution management and scheduling | `execution.py`, `queue.py`, `scheduler.py`, `worker.py` |
| Monitoring surface | `GET /api/v1/integrations/overview`, executions, imports, discrepancies |

Out of scope by design: procurement order routing, ERP synchronization, order confirmations,
live currency-feed reconciliation, shipment tracking, dead-letter orchestration (Phase 9).

## 2. Pipeline

```
connector config  ->  connectivity check  ->  data retrieval  ->  raw import staging
      ->  parsing  ->  normalization  ->  validation  ->  change detection (reconciliation)
      ->  transactional catalog update  ->  discrepancy creation  ->  execution summary  ->  audit
```

Every transport converges on the same staging pipeline (ADR-0008). REST responses are rendered
into the CSV contract that file parsers consume, so a single parser, normalizer and reconciler
serves REST, SFTP and manual uploads.

## 3. Package layout

| Module | Responsibility |
|---|---|
| `types.py` | `ConnectorSpec`, raw and normalized records, `FetchResult`, `IntegrationError` with retry classification |
| `security.py` | Outbound destination validation (scheme, host, address class, redirects), remote path validation |
| `secrets.py` | AES-256-GCM credential storage with per-tenant associated data (ADR-0009) |
| `registry.py` | Configuration to `ConnectorSpec`, credential loading, connectivity and retrieval dispatch |
| `rest_connector.py` | Pagination, auth adapters, bounded retry, Retry-After, size limits, schema validation |
| `sftp_connector.py` | Host-key verification, password and key auth, listing, download, checksums |
| `parsers.py` / `catalog_profiles.py` | Header detection, column aliases, encodings, multi-sheet XLSX |
| `normalization.py` | Exact decimal parsing, date formats, currency, MOQ, lead time, status |
| `reconciliation.py` | Deterministic diff against current catalog state |
| `discrepancies.py` | Categorised discrepancies with thresholds and dedupe keys |
| `apply.py` | Transactional writes, price revisions, snapshots, deactivation of missing records |
| `staging.py` | Batch lifecycle, file storage, preview, application orchestration |
| `execution.py`, `queue.py`, `scheduler.py`, `worker.py` | Execution records, durable queue, bounded scheduling, worker loop |
| `api/integrations.py` | 18 organization-scoped endpoints with permissions, CSRF and audit |

## 4. Data model (revision `0003_supplier_integration`)

New tables: `integration_secret`, `integration_sync_job`, `import_batch`, `import_source_file`,
`imported_catalog_record`, `import_validation_result`, `supplier_catalog_snapshot`,
`supplier_discrepancy`, `synchronization_cursor`, `integration_execution_event`.

Extended tables: `integration_connection` (configuration, health, schedule, version) and
`integration_execution` (trigger, counters, cursor, sanitized errors, metrics). Total 41
application tables. Every tenant-scoped row carries `organization_id` with composite foreign
keys; identifiers are UUIDs; money is `NUMERIC(18,4)`; timestamps are timezone-aware UTC.

## 5. Execution model

- Manual runs enqueue a durable `integration_sync_job` (idempotency key, attempts, availability).
- `queue.ensure_idle` refuses overlapping runs for the same connector (409
  `synchronization_in_progress`).
- The worker claims jobs with `FOR UPDATE SKIP LOCKED`, runs the pipeline, records counters and
  ordered events, and requeues after bounded backoff on retryable failures.
- Scheduled runs come from `scheduler.enqueue_due`, keyed by a per-interval bucket, so a
  restarted worker cannot double-schedule the same window.
- Incremental cursors advance only after successful application.

## 6. Security boundaries

- Outbound HTTP and SFTP destinations are validated before every request: scheme allowlist, host
  allowlist, loopback/private/link-local/reserved blocking, credential-free URLs, no cross-host
  redirects.
- Plain HTTP is refused unless the host is explicitly allowlisted or the connector is marked as a
  local reference simulator.
- SFTP requires a readable `known_hosts` file and uses `RejectPolicy`; unknown or mismatched host
  keys abort the connection.
- Remote paths are canonicalised; traversal and nested names are rejected.
- Credentials are decrypted only inside the connector and never returned, logged or audited.
- Response size, file size, record count, timeout and retry budgets are bounded by configuration.

## 7. Failure semantics

| Condition | Behaviour |
|---|---|
| Invalid credentials | `http_401`/`authentication_failed`, connector health `unreachable`, no retry |
| Rate limit | `http_429`, Retry-After honoured up to 10 s, bounded attempts |
| Upstream 5xx | Retried up to `max_retries`, then recorded with sanitized detail |
| Partial pagination | `interrupted_pagination`; staged catalog untouched |
| Malformed payload | `malformed_json` / `invalid_response_schema`; nothing applied |
| Duplicate source file | Batch cancelled, discrepancy recorded, no catalog change |
| Invalid rows | Rejected with rule IDs; valid rows apply; batch `partially_applied` |
| Duplicate run | 409 `synchronization_in_progress` |

## 8. Related documents

- Connector contracts: `docs/specifications/SUPPLIER_CONNECTOR_CONTRACTS.md`
- Synchronization rules: `docs/specifications/CATALOG_SYNCHRONIZATION_AND_RECONCILIATION.md`
- Operations runbook: `docs/runbooks/SUPPLIER_INTEGRATION_OPERATIONS.md`
- Decisions: ADR-0008, ADR-0009, ADR-0010

