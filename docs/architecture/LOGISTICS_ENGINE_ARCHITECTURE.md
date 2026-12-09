# Logistics engine architecture (engineering Phase 7)

Scope: contractual module 4 — logistics and shipment tracking automation. This document records the
implemented design; it does not claim commercial carrier integration or client acceptance.

## Domain boundaries

```
backend/app/logistics/
  state.py       shipment state machine, cancellation restrictions, provider code normalization
  shipments.py   creation from confirmed orders, allocation controls, transitions, cancellation
  tracking.py    event normalization, dedupe, out-of-order handling, ETA/delay/stale detection,
                 discrepancy creation and resolution
  carrier.py     reference carrier REST adapter: connectivity, registration, recovery, tracking sync
  costs.py       cost lines, FX provenance, per-order allocation and reconciliation
  documents.py   transport-document linking, comparison and structured export
  pdf.py         labelled internal shipment summary PDF
```

`backend/app/models/logistics.py` owns ten tables and reuses organization, supplier, purchase order,
purchase order line, document, integration connection, integration execution and audit models.
`backend/app/api/logistics.py` exposes `/api/v1/logistics`; `frontend/src/logistics.tsx` renders the
workspace at `/shipments`.

## Shipment lifecycle

`draft → booked → awaiting_pickup → picked_up → in_transit → customs_clearance → out_for_delivery →
delivered`, with `exception` reachable from operational states and `cancelled` only from draft, booked
or awaiting pickup. Delivered and cancelled are terminal. Every change records a sequenced
`shipment_status_event` (occurred-at, recorded-at, source, location, note) and an audit event.
Provider-driven transitions use the same guarded transition function, so an out-of-sequence provider
status becomes an `unexpected_status` discrepancy instead of an invalid lifecycle jump.

## Quantity allocation

Allocation reads the purchase-order line with `SELECT … FOR UPDATE`, computes confirmed minus already
allocated quantity, and rejects any allocation that would exceed it. Lines are locked in identifier
order to avoid deadlocks, and the shipment number is allocated from `procurement_counter` using
`INSERT … ON CONFLICT DO NOTHING` followed by a locked increment. The concurrency test runs two
independent transactions against the same confirmed line and proves exactly one commits.

## Tracking ingestion

Provider events are stored with the provider event identifier, original provider timestamp, retrieval
timestamp, location and ETA. Duplicate deliveries are discarded by the unique
`(organization, shipment, provider_event_id)` key; late events are stored and flagged `out_of_order`
with an `unexpected_status` discrepancy instead of rewinding the shipment. ETA changes update the
estimated delivery date and raise an `eta_change` discrepancy with the day delta. Delay detection
compares the planned arrival against the current UTC date, stale detection uses the configured
threshold, and both are idempotent through a deterministic dedupe key.

## Carrier adapter

The adapter reuses integration connection configuration, encrypted credentials, outbound URL
validation, request timeouts and the execution history table. Registration uses a deterministic
idempotency key per connection, shipment and mode: a repeated call returns the stored registration, a
lost response or timeout is classified `ambiguous`, and recovery performs a carrier lookup before any
resubmission. Every attempt increments the execution retry counter and appends a sequenced execution
event, so history is preserved without violating the Phase 5 execution key.

## Costs and documents

Cost lines store the entered amount and currency, plus the base currency amount, rate, rate source and
effective date captured at entry. Allocation distributes the amount across linked purchase orders by
allocated quantity, assigns the rounding remainder to the final order and stores the adjustment.
Comparison of transport documents uses the existing extraction model and reports findings for shipment
and order references, supplier identity, SKU membership, quantities, package count, weight, container
and tracking identifiers; material findings become `document_mismatch` discrepancies.

## Isolation and authorization

Every query is organization-scoped, composite foreign keys enforce tenant integrity, and endpoints
require `shipment.read` or `shipment.write`. Escalations are recorded locally; outbound notification
delivery is deferred to Phase 9 (TD-018). Scheduled tracking synchronisation remains dependent on the
scheduler work tracked in TD-015, and commercial carrier verification remains external (TD-008).
