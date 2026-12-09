# Catalog Synchronization and Reconciliation (Engineering Phase 5)

Rules for staging, validation, reconciliation, idempotency and price history. Measured outcomes
are recorded in `reports/module-03/phase-05/CATALOG_SYNCHRONIZATION_AND_RECONCILIATION.md`.

## 1. Batch lifecycle

`received` → `parsing` → `validating` → `review_required` | `ready_to_apply` → `applying` →
`applied` | `partially_applied`, with `failed` and `cancelled` as terminal alternatives.
`ready_to_apply` is used when no high-severity discrepancy exists; `review_required` otherwise.
`cancelled` marks a duplicate source file that must not be applied.

## 2. Validation rules (record level)

| Rule ID | Condition | Severity |
|---|---|---|
| `missing_supplier_sku` / `invalid_supplier_sku` | absent, > 80 characters or contains whitespace | error |
| `missing_description` / `invalid_description` | absent or > 500 characters | error |
| `missing_unit` / `invalid_unit` | absent or > 20 characters | error |
| `invalid_price` | unparseable, ≤ 0, > 10⁹ or more than 4 decimals | error |
| `missing_currency` / `unsupported_currency` | absent or not in the active currency table | error |
| `invalid_lead_time` | unparseable, < 0 or > 3650 days | error |
| `invalid_effective_date` | unparseable or implausible (before 2000 or > 5 years ahead) | error |
| `invalid_minimum_order_quantity` | unparseable, ≤ 0, > 10⁶ or more than 3 decimals | error |
| `invalid_product_status` | not `active`/`discontinued`/`obsolete`/`inactive` | error |
| `invalid_hs_code` | non-numeric or not 6/8/10 digits | error |

Records with any error are staged as `invalid` with their raw values preserved; valid records in
the same batch continue.

## 3. Reconciliation outcomes

`new` (unmapped SKU, no internal collision), `update` (mapped SKU with changed fields),
`unchanged`, `conflict` (SKU already used by an unmapped internal product), `duplicate` (repeated
SKU inside the batch), `discontinued` (supplier marks the product discontinued).

Policy decisions:

- Internal product identity (`sku`) is never overwritten by supplier data.
- Description and unit follow supplier data; deactivation follows `status`/`available`.
- Full snapshots deactivate mappings absent from the feed; products are never deleted.
- Incremental runs never deactivate absent records.
- Supplier price changes create a new `product_price` revision and close the previous interval one
  day before the new `valid_from`; the same effective date updates in place (idempotent re-import).

## 4. Discrepancy categories and thresholds

`unknown_sku`, `duplicate_supplier_sku`, `conflicting_mapping`, `invalid_price`,
`unexpected_price_increase`, `unexpected_price_decrease`, `currency_change`, `missing_currency`,
`invalid_minimum_order_quantity`, `invalid_lead_time`, `unexpected_lead_time_increase`,
`missing_required_field`, `invalid_product_status`, `conflicting_source_data`.

Thresholds default to `integration_price_threshold_percent=15` and
`integration_lead_time_threshold_days=14`. Comparisons use `Decimal` arithmetic; percentage
changes are quantised to two decimals. Dedupe keys are deterministic hashes of supplier, category,
SKU and both value sets, so repeated runs never duplicate a discrepancy.

## 5. Idempotency guarantees

| Scenario | Result |
|---|---|
| Same file re-uploaded | `duplicate_source_file`, batch `cancelled`, no catalog change |
| Same API response twice | second run yields `unchanged` records, no new price rows |
| Repeated discrepancy detection | dedupe key prevents duplicates |
| Retry after failure | execution retried; cursor unchanged until success |
| Concurrent runs | second request rejected with 409 |
| Partial pagination failure | existing catalog untouched, failure recorded |

## 6. Measured verification

- 150 REST records applied from the reference simulator; the immediate repeat was detected as a
  duplicate file with zero applied changes.
- 150 SFTP records applied from `prices-2026-09.csv` after a real SSH session.
- Price revision history verified through `GET /api/v1/integrations/price-history` (two revisions
  for the same SKU after a +40% change).
- Full-snapshot deactivation and incremental non-deactivation verified by tests.
