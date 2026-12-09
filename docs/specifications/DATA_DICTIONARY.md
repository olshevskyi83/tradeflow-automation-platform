# Preliminary data dictionary — Phase 1 reference model

The canonical entity list, purpose, attributes, relationships, owner, validation, lifecycle and retention considerations live in [`docs/business-analysis/DOMAIN_MODEL.md`](../business-analysis/DOMAIN_MODEL.md) and its machine-readable `domain_entities.json`. This file supplies shared cross-entity types and conventions; no schema is implemented.

| Type | Definition | Validation |
|---|---|---|
| Entity ID | UUID, scoped by organization unless global reference | No externally supplied primary key |
| External ID | Partner-provided opaque string + partner/connection scope | Unique within source; never used as primary key |
| Money | Decimal amount + ISO 4217 currency | Explicit precision and rounding policy |
| Quantity | Decimal + unit code | Positive for order/document lines |
| Timestamp | UTC ISO 8601 with offset | Preserve external event and receipt times separately |
| Rate | Positive Decimal, base/quote, source, effective UTC | Freshness and historical correction rules |
| Document source | Object key, media type, byte size, SHA-256 | Immutable original, versioned derived artifact |
| Audit reference | Actor, action, target, correlation ID, UTC, payload hash | Append-only, redact secret and personal data |

Client policy must set data retention, deletion, residency, and authoritative source for each field before physical schema work.
# Phase 2 physical implementation note

The Phase 1 dictionary remains a conceptual business reference. The implemented subset is exported from the migrated PostgreSQL catalog in [DATABASE_SCHEMA_REFERENCE.md](DATABASE_SCHEMA_REFERENCE.md) and `evidence/database/phase-02-schema.json`: 19 application tables plus `alembic_version`. Physical `organization_id` composite foreign keys, UUID IDs, `NUMERIC(18,4)` price amounts, `NUMERIC(18,3)` minimum quantities, `NUMERIC(24,10)` FX rates, and `TIMESTAMPTZ` are authoritative for Phase 2 code. Currency codes are global shared reference keys; all other tenant entities are application-scoped. Deferred conceptual entities are not physical tables yet. Client field authority, retention, and rounding decisions remain open.

# Phase 4 document processing tables

Migration `0002_document_processing` adds twelve organization-scoped tables (31 application tables in total). Every table has a UUID primary key, `created_at`/`updated_at` `TIMESTAMPTZ`, and an `organization_id` composite foreign key chain.

| Table | Purpose | Key columns and constraints |
|---|---|---|
| `document` | One uploaded source file | `sha256` unique per organization; `status`, `document_type`, `page_count`, `storage_key`, `text_engine`, `ocr_engine`, `profile_name/version`, `duplicate_of_id`, `metadata_safe JSONB`; FK to `supplier` and `app_user` |
| `document_page` | Extracted page content and previews | unique `(document_id, page_number)`; `text_source`, `char_count`, `text_hash`, `text`, `blocks JSONB`, `image_key`, `ocr_confidence NUMERIC(5,2)` |
| `document_extraction` | Append-only extraction revision | unique `(document_id, revision)`; `profile_name/version`, `text_engine`, `engine_version`, `ocr_languages`, `header_data JSONB` (raw), `normalized_data JSONB`, `preprocessing JSONB`, `warnings JSONB`, `duration_ms` |
| `extracted_field` | Header value with provenance | unique `(extraction_id, field_name)`; `raw_value`, `normalized_value`, `confidence`, `page_number`, `bbox JSONB`, `corrected*` |
| `extracted_line_item` | Line item with provenance | unique `(extraction_id, line_number)`; SKU fields, `description`, `hs_code`, `quantity`, `uom`, `unit_price`, `line_amount`, `package_quantity`, `gross_weight`, `net_weight`, `dimensions`, `raw JSONB`, `corrected*`; monetary columns `NUMERIC(18,4)` |
| `document_validation_result` | Rule outcome | `rule_id`, `category`, `severity`, `field_name`, `line_number`, `actual_value`, `expected_value`, `message`, `resolution_status` |
| `document_review` | Human decision | `extraction_id`, `reviewer_id`, `decision`, `comments`, `override_used`, `override_justification`, `decided_at` |
| `document_processing_job` | Durable queue entry | `status`, `stage`, `progress`, `attempts`, `max_attempts`, `idempotency_key`, `available_at`, `locked_by`, `lock_expires_at`, `error_code`, `error_message`, `metrics JSONB`; index on `(status, available_at)` |
| `commercial_invoice` | Generated invoice header | `invoice_number` unique per organization; party snapshots, `currency_code`, `subtotal`, `freight_amount`, `insurance_amount`, `discount_amount`, `other_charges`, `total_amount` `NUMERIC(18,4)`; `storage_key`, `sha256`, `data_snapshot JSONB` |
| `commercial_invoice_line` | Generated invoice line | unique `(invoice_id, line_number)`; sku, description, `hs_code`, `quantity`, `uom`, `unit_price`, `line_amount` |
| `packing_list` | Generated packing list header | `packing_list_number` unique per organization; `invoice_reference`, `total_packages`, `total_gross_weight`, `total_net_weight`, `weight_unit`, `storage_key`, `sha256`, `data_snapshot` |
| `packing_list_item` | Generated packing list line | unique `(packing_list_id, line_number)`; `package_id`, sku, description, `quantity`, `uom`, `packages`, `gross_weight`, `net_weight`, `dimensions` |

Conventions: money and quantities are `NUMERIC` and handled with Python `Decimal`; timestamps are UTC; raw and normalized values are separated; correction history and extraction revisions are retained; generated documents store a JSON snapshot and the SHA-256 of the rendered PDF. Retention and deletion policy for stored documents remains a client decision.

## Phase 5 supplier integration tables

Migration `0003_supplier_integration` adds ten organization-scoped tables and extends two existing
ones. `integration_connection` now carries connector type, endpoint, authentication method, remote
directory, file patterns, parser profile, paging/timeout/retry settings, schedule interval, health
status, last success/failure and a configuration version. `integration_execution` carries trigger
type, mode, start and completion, duration, record counters, page and request counts, cursor
before/after, sanitized error code and message, retry linkage and metrics.

New tables: `integration_secret` (ciphertext, nonce, purpose, key version, rotation time),
`integration_sync_job` (durable queue with idempotency key, attempts, availability, worker lock),
`import_batch` (source type, status, parser profile, mode, counters, duplicate linkage),
`import_source_file` (filename, size, SHA-256, storage key, source reference),
`imported_catalog_record` (raw values, normalized values, outcome, change summary, applied flag),
`import_validation_result` (rule, severity, field, message, raw value),
`supplier_catalog_snapshot` (observed price, currency, MOQ, lead time and availability per
synchronization), `supplier_discrepancy` (category, severity, original and proposed values, status,
resolution, dedupe key), `synchronization_cursor` (cursor advanced only after application) and
`integration_execution_event` (ordered, sanitized timeline). Money remains `NUMERIC(18,4)`,
quantities `NUMERIC(18,3)`, and every tenant row carries a composite `organization_id` foreign key.

# Phase 7 physical implementation note — logistics

Revision `0006_logistics` adds ten logistics tables: `shipment`, `shipment_order`, `shipment_item`,
`shipment_status_event`, `shipment_tracking_event`, `logistics_discrepancy`, `shipment_cost_line`,
`shipment_cost_allocation`, `shipment_document` and `carrier_registration`. The local catalog now
contains 70 application tables (71 including `alembic_version`). Conventions: UUID keys,
organization-scoped composite foreign keys, `NUMERIC(18,3)` allocated quantities, `NUMERIC(18,4)`
transport amounts, `NUMERIC(24,10)` exchange rates with rate source and effective date, and
`TIMESTAMPTZ` for provider event, retrieval, recorded and resolution timestamps. Duplicate provider
events are prevented by a unique `(organization_id, shipment_id, provider_event_id)` constraint, and
shipment numbers by a unique `(organization_id, shipment_number)` constraint. See
[`LOGISTICS_ENGINE_ARCHITECTURE.md`](../architecture/LOGISTICS_ENGINE_ARCHITECTURE.md).


# Phase 8 physical implementation note — reporting

Revision `0007_reporting` adds two reporting tables. `report_definition` stores organization-scoped
reusable report definitions (kind, export format, period days, filters, optional schedule interval and
next run) with a unique `(organization_id, name)` key. `report_execution` stores one durable execution per
generation with period and comparison bounds, reporting currency, filters, metric definitions, checksum,
content type, row count, duration, status (`running`, `succeeded`, `failed`), trigger (`manual`,
`scheduled`) and the rendered artefact bytes. The local catalog now holds 72 application tables (73 in
`public` including `alembic_version`). See
[`REPORTING_ANALYTICS_ARCHITECTURE.md`](../architecture/REPORTING_ANALYTICS_ARCHITECTURE.md).

