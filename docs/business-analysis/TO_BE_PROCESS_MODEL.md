# Proposed TO-BE process model

**Status:** Design proposal, no business workflows implemented. **Requirements:** BPA-001–BPA-009.

![Proposed TO-BE workflow](diagrams/proposed_to_be.svg)

1. Capture the request once with product, quantity, unit, destination, and requested date. Validate required fields and map supplier identifiers to a canonical product.
2. Ingest and compare supplier quotes with currency, unit, validity, lead time, and version. Record the human selection reason.
3. Create a purchase request and enforce policy-based approval with separation of duties. Generate a versioned PO and dispatch with an idempotency key.
4. Capture supplier acknowledgement, detect line-level price/quantity/date differences, and route discrepancies to procurement or finance before allowing fulfilment.
5. Store original documents immutably, extract fields, validate totals and PO alignment, and require human review for low-confidence or material discrepancies. Generate versioned commercial invoice and packing list after approval.
6. Track ocean container or air AWB events, preserve source event order, normalize milestone state, and alert on customs hold, delay, or changed ETA.
7. Reconcile amounts using a dated, sourced FX rate; close only after delivery, document approval, and financial exception resolution. Generate weekly reports with explicit data completeness flags.

Each automation is bounded by an exception queue and manual override with reason, approver, and audit entry. The software does not decide customs classification, supplier suitability, or payment authorization. Client-specific thresholds, templates, and retention are open decisions.
