# Reference integration process specification

**Status:** Internal reference contract only; no supplier, ERP, carrier, FX or SMTP provider specification has been received. **Requirements:** BPA-009, SUP-001–SUP-006, ERP-001–ERP-002, FX-001–FX-003, SHP-001–SHP-004, RPT-001–RPT-003. Canonical examples and JSON Schemas are under `../specifications/contracts/`. Field names, endpoints, authentication and rate limits must be replaced or mapped after counterpart confirmation.

![Reference ERP synchronization](diagrams/erp_synchronization.svg)

## Shared protocol envelope

All JSON requests use `Content-Type: application/json`, a correlation ID, UTC RFC 3339 timestamps, source-specific external IDs, and a schema version. Financial numbers are decimal **strings**, never JSON floats. Response errors use `{ "error": { "code": "...", "message": "...", "retryable": false, "correlation_id": "..." } }` with stable codes. Retry 429/5xx/timeouts using bounded exponential backoff and jitter; do not retry validation 4xx or authentication failures. A write carries `Idempotency-Key` scoped by organization, entity and revision. Preserve a redacted request hash and response metadata. Default rate limit is **unknown**; adapters must obey provider headers and configured budgets. Never place secrets in URLs or logs.

## Supplier REST API (reference)

| Operation | Method/path | Request / response | Failure and control |
|---|---|---|---|
| Product catalog | `GET /v1/products?cursor=&limit=100` | `supplier_catalog.schema.json`; `items`, `next_cursor`, `as_of_utc` | Follow cursor until null; reject repeated cursor and unknown SKU mapping |
| Price list | `GET /v1/prices?effective_date=YYYY-MM-DD&cursor=` | Product ID, amount string, currency, unit, validity, next cursor | Positive Decimal, currency and date; quarantine invalid row |
| Lead times | `GET /v1/lead-times?cursor=` | Supplier SKU, origin, destination, lead days, updated UTC | Nonnegative days; expired data flagged |
| Submit PO | `POST /v1/purchase-orders` | `purchase_order.schema.json`; response `external_order_id`, accepted revision, status | Idempotency key and authenticated receipt; 409 enters discrepancy queue |
| Confirmation | `GET /v1/purchase-orders/{external_id}/confirmation` or webhook | `supplier_confirmation.schema.json` | Compare every line, promised date and currency; missing response SLA |

Reference authentication: OAuth client credentials or scoped API key from OpenBao, chosen per supplier. Enforce TLS, timeouts, certificate validation, rate budget, pagination ceiling, response size limit, and schema version. Actual path/auth/limits remain open (C-003).

## Supplier SFTP (reference)

Pinned SSH host key, scoped account, read-only inbound directory `/inbound/catalog/`, atomic supplier upload to `.partial` then rename to `CATALOG_<supplier>_<YYYYMMDD>_<sequence>.csv` or `.xlsx`. Poll only stable final names. CSV is UTF-8 with header; XLSX uses sheet `Catalog`, first row identical. Required columns: `supplier_sku,description,unit,unit_price,currency,lead_days,effective_date`; optional `manufacturer_sku,hs_reference`. Decimal uses dot separator; date ISO 8601. Max row/file size is configurable and initially unset. Download to quarantine, checksum, validate row-by-row, import idempotently by supplier+filename+hash, then move remote file to `/archive/` only after durable receipt. Write sanitized ACK file `ACK_<source>.json` with accepted/rejected counts and row error IDs; on failure leave source recoverable. Host-key mismatch is a security incident, never auto-retry with trust disabled. Actual directories and file naming need supplier approval.

## ERP API (reference)

`PUT /v1/purchase-orders/{tradeflow_po_id}` with `purchase_order.schema.json`, `If-Match` external revision, and idempotency key. Response maps `tradeflow_po_id ↔ erp_order_id`, ERP revision and status. `GET /v1/purchase-orders/{erp_order_id}/status` provides `erp_status.schema.json`; preferred callback if supported. TradeFlow owns workflow and approval state, ERP provisionally owns accounting posting. A 409 or conflicting authority field enters a human reconciliation queue; never overwrite silently. Transient errors retain the outbox event for retry; durable receipt prevents duplicate postings. Actual authority matrix, path, auth, and mapping are C-001/C-007.

## Freight carrier API and webhooks (reference)

`POST /api/v1/webhooks/carriers/{carrier_id}` accepts `carrier_event.schema.json`. Identify ocean shipments by carrier+booking/container reference and air shipments by carrier+AWB; preserve both source event UTC and receipt UTC. Validate HMAC signature and timestamp/replay window where provider supports them; if unavailable, define an equivalent approved authentication mechanism before live use. Reject invalid signature before persistence as business event, but log a redacted security audit. Deduplicate carrier+tracking+event ID. Out-of-order events are stored and may fill history without regressing normalized shipment state. Poll `GET /v1/shipments/{tracking_ref}/events?since=` when webhook SLA is breached; reconcile by event ID. Actual event codes, signature algorithm, polling quotas and availability are C-008.

## Exchange-rate provider (reference)

`GET /v1/rates/{base}/{quote}?effective_date=YYYY-MM-DD` returns `exchange_rate.schema.json` for USD/HKD/CNY pairs and historical dates. Rate is a positive decimal string with source, effective UTC and published UTC. Missing pair/date and stale published time block reconciliation and create a finance case. Do not silently substitute the latest rate or invert a pair without approved policy. Provider outage triggers bounded retry and a visible hold. Actual source, cut-off, precision, weekend handling and rounding are C-006.

## Notification and reporting (reference)

A weekly UTC cut-off creates one `ReportExecution` per report kind+period+revision. Report includes snapshot timestamp, currency basis, incomplete-source count, KPI formulas and links to source record IDs. SMTP uses TLS, role-based recipient resolution, stable message key (`report ID + recipient + template`), retry for transient 4xx, and terminal status for 5xx or exhausted attempts. A retry must not send a duplicate accepted delivery; provider message ID and attempt history are retained. Digest and notification example uses `report_delivery.schema.json`. Actual recipients, time zone, cut-off and retention are C-010.

## Integration acceptance boundary

The schemas are internally designed canonical envelopes. Simulators in later phases should implement them over real HTTP/SFTP/SMTP protocols with timeout, auth failure, duplicate, malformed, and delayed-response modes. Passing simulator tests will not prove live compatibility. No live endpoint or credential is configured in Phase 1.

## Canonical JSON examples

These are synthetic internal reference payloads, not observed partner messages. Complete versioned examples and Draft 2020-12 schemas are in `docs/specifications/contracts/`.

**Purchase order submission request:**

```json
{
  "schema_version": "1.0",
  "tradeflow_po_id": "PO-TEST-1",
  "revision": 1,
  "supplier_id": "SUP-TEST-1",
  "currency": "USD",
  "lines": [{"line_id": "1", "sku": "SKU-A1", "quantity": "10", "unit": "EA", "unit_price": "12.50"}],
  "total": "125.00",
  "approved_at_utc": "2026-12-07T11:00:00Z"
}
```

**Supplier acknowledgement response:**

```json
{
  "schema_version": "1.0",
  "external_confirmation_id": "CONF-TEST-1",
  "tradeflow_po_id": "PO-TEST-1",
  "po_revision": 1,
  "status": "confirmed",
  "lines": [{"line_id": "1", "accepted_quantity": "10", "unit_price": "12.50", "promised_date": "2026-12-21"}],
  "received_at_utc": "2026-12-07T12:00:00Z"
}
```

**Error response:**

```json
{
  "error": {
    "code": "VALIDATION_ERROR",
    "message": "Synthetic PO line has an unknown SKU",
    "retryable": false,
    "correlation_id": "CORR-TEST-1"
  }
}
```
