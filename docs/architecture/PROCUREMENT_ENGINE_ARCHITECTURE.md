# Procurement engine, ERP synchronisation and reconciliation architecture

Phase 6 adds the procurement domain to the modular FastAPI monolith. Everything below is a local
reference implementation: supplier and ERP endpoints are synthetic reference simulators and no live
counterparty integration exists.

## Layering

```
api/procurement.py            HTTP boundary: schemas, permissions, pagination, stable error codes
procurement/service.py        numbering, audit helper, line normalisation, snapshot builder
procurement/financial.py      Decimal arithmetic, currency rounding, tolerance helpers
procurement/state.py          explicit purchase-order state machine and transition table
procurement/orders.py         purchase requests, purchase orders, revisions, approval workflow
procurement/catalog.py        supplier/product lookups and currency-normalised supplier options
procurement/routing.py        supplier order submission, idempotency, ambiguity resolution
procurement/confirmations.py  confirmation persistence and comparison with the approved snapshot
procurement/discrepancies.py procurement discrepancy creation and authorised resolution
procurement/erp.py            reference ERP connector and durable synchronisation engine
procurement/fx.py             exchange-rate providers, ingestion and conversion provenance
procurement/reconciliation.py multi-currency reconciliation records and lines
procurement/documents.py      JSON/CSV export and document metadata
procurement/pdf.py            reportlab purchase-order rendering
models/procurement.py         18 organisation-scoped tables (revision 0004_procurement_erp)
```

Procurement never talks to transport code directly: routing and ERP adapters receive an
`IntegrationConnection` row and use `httpx` with per-connection timeouts, credential material loaded
through the Phase 5 connector-secret abstraction, and every attempt is recorded.

## Purchase-order lifecycle

`draft → pending_approval → approved → sent → awaiting_confirmation → confirmed` with the side states
`rejected`, `partially_confirmed`, `discrepancy_detected`, `in_fulfillment` and `cancelled`.
`state.ALLOWED` is the single source of truth; `require_transition` raises a stable
`invalid_transition` error and every service that changes state writes an audit event.

Approved orders freeze an immutable JSON snapshot (`purchase_order.approved_snapshot`) containing the
currency, totals, FX rate used and every line. Routing, confirmation comparison, ERP export and PDF
generation read from that snapshot, so later catalog or FX changes cannot alter an approved order.
Material edits after approval require `revise_order`, which stores the previous revision with its own
snapshot and forces reapproval.

## Approval workflow

`approval_policy` rows are organisation-scoped reference policies keyed by normalised order value
(`min_amount`/`max_amount`, base currency), a required role and a required approval count. Submitting
an order normalises its value using the FX provider and records the rate inside
`approval_request.policy_snapshot`. `decide_approval` locks the request row, rejects duplicate
decisions, enforces the required role, blocks self-approval when `enforce_separation` is set, and only
flips the order to `approved` once the required count is reached.

## Supplier routing

`POST /reference/purchase-orders` on the reference simulator accepts the Phase 1 `purchase_order 1.0`
envelope. The idempotency key is `order_id:revision`; a repeated submission of an acknowledged
revision returns the original routing record without contacting the supplier. HTTP 409 with an
external order identifier is an idempotent duplicate, while a rejection without one is recorded as a
failure. Timeouts and 504 responses mark the routing ambiguous or failed; recovery uses
`GET /reference/purchase-orders/{id}` before any resubmission, which protects against a lost response
after the supplier committed the order.

## Confirmations and discrepancies

Confirmations are append-only. Each payload is stored with its lines and compared with the snapshot:
missing lines, unexpected lines, quantity, price, delivery-date and currency differences become
`procurement_discrepancy` rows with a deterministic dedupe key. Duplicate confirmations and
out-of-order versions are recorded rather than overwritten. A partial confirmation moves the order to
`partially_confirmed`; any detected discrepancy moves it to `discrepancy_detected`; a clean complete
confirmation confirms the order. Blocking price and currency discrepancies set `requires_reapproval`.

Resolution actions are `accept_supplier_change`, `reject_supplier_change`, `request_clarification`,
`create_amendment`, `escalate` and `cancel_order`; accepting a change that requires reapproval moves
the order back to `discrepancy_detected` so approval must be repeated. Notification delivery is not
implemented (TD-018).

## ERP reference adapter

`procurement/erp.py` implements health checks, idempotent creation and update, status retrieval,
external identifier mapping and conflict detection against the reference simulator. Data ownership is
a proposed reference rule: TradeFlow owns the approved order snapshot while the reference ERP owns
downstream fulfilment status. Conflicting financial values or revisions never overwrite each other;
they produce `erp_financial_mismatch` or `erp_version_conflict` discrepancies for review. Every call
is recorded in `erp_synchronization_record` with direction, revision before/after, sanitised payloads
and duration. Failed synchronisations are retried through `recover_after_failure`, which reuses the
existing mapping so no duplicate ERP order is created.

## Exchange rates and reconciliation

The rate convention is *quote units per one base unit*. `fx.rate_for` resolves direct, inverse and
EUR-cross rates and returns the path, source, effective date, freshness and age; stale rates are
flagged against `procurement_rate_stale_days`. Two providers exist:

1. `reference` — deterministic synthetic rates, clearly labelled as non-market values.
2. `ecb` — European Central Bank daily reference XML with cross rates derived as
   `ECB(quote)/ECB(base)` through the EUR base. It is an indicative reference rate, not an executable
   bank rate, and requires no paid access.

Ingestion writes `exchange_rate` rows idempotently and records every retrieval in
`exchange_rate_import` (provider, effective date, rate count, mode, source metadata). Historical
rates are never overwritten, so reconciliations computed earlier stay reproducible.

`reconciliation.create_reconciliation` freezes the order total, confirmation total, ERP total, the
conversion rate, converted amount, tolerance and percentage difference in
`reconciliation_record.rate_snapshot`; missing or stale rates produce statuses and discrepancies
rather than silently autocorrected values.

## Financial rules

All authoritative arithmetic is `Decimal`. Line amounts are `quantity × unit_price − discount`
rounded half-up at the currency minor unit, subtotals and totals are summed in `Decimal` at
`NUMERIC(18,4)`, and rates are stored at `NUMERIC(24,10)`. Floats are rejected at the boundary
(`float_not_permitted`). Server-side validation recomputes every line and total, so a client cannot
submit a forged total.

## Frontend

`frontend/src/procurement.tsx` provides the procurement workspace with server-side metrics, an order
registry with server-side filtering, order detail with authoritative totals and validation, an
approval queue, discrepancy comparison with resolution actions and exchange-rate provenance. Routing,
confirmation and ERP panels exist as API operations only (TD-016); browser end-to-end and axe sampling
were not added in this phase (TD-017).

