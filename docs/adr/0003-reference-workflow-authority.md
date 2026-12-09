# ADR 0003: Reference workflow authority and human gates

Status: Proposed, pending client confirmation C-001, C-002, C-004, C-005, C-007 (2026-12-07).

Context: The Phase 1 reference lifecycle spans sales inquiry, supplier quotation, PO, documents, shipment, ERP and finance. Phase 0 did not assign data authority or approval ownership.

Proposal: TradeFlow owns workflow state and immutable decision/audit history. ERP provisionally owns accounting posting and external ledger IDs. Supplier and carrier messages are source observations, not silent authority over approved internal values. Human approvers select suppliers, approve spend, sign off commercial documents, resolve discrepancies and confirm customs classification. Each integration maps external IDs to canonical records and quarantines conflicts.

Consequence: The modular monolith needs sales and catalog logical boundaries, a field authority matrix, role policy and durable idempotency records. This proposal is not an implemented or client-approved decision. If the client assigns different authority, revise the domain model and transition guards before Phase 2 schema work.
