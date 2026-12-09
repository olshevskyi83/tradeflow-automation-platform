# Reference operating model

**Status:** Proposed reference, unconfirmed by client. **Requirements:** BPA-001–BPA-007, SEC-003.

## Functions and accountabilities

| Function | Reference responsibility | Key data and system interaction |
|---|---|---|
| Sales / customer order administration | Capture inquiry, product and delivery needs; communicate status | Customer reference, requested SKU/quantity/date; creates inquiry, reads PO/shipment summary |
| Procurement | Request and compare quotes; select supplier; issue purchase request and PO | Supplier catalog, quotations, approved price, PO; initiates approval and routing |
| Supplier management | Maintain supplier identity, contacts, product crosswalk, lead time | Supplier and supplier-product mapping; reviews duplicate/unknown mappings |
| Finance | Validate currency, landed cost assumptions, invoice totals, reconciliation | FX source, rates, amounts, variance; approves financial exceptions |
| Document processing | Intake PDFs/XLSX, review extracted fields and generate documents | Source hash, extraction results, invoice and packing list versions |
| Logistics | Book freight externally, monitor milestones, resolve delays | Shipment reference, container/AWB, ETA, event sequence |
| Customs coordination | Check completeness and coordinate broker questions | HS reference, origin, document package; human classification sign-off |
| Management | Approve material exceptions and view KPIs | Approval queue, weekly reports, audit summaries |
| System administration | Configure connections, permissions, workers, alerts, retention | Configuration and operational events, not business approval authority by default |

## Operating cadence and control points

Daily: review new inquiries, outstanding RFQs, pending approvals, supplier confirmations, document exceptions, shipment alerts, and failed integration executions. Weekly: reconcile procurement and shipment digests against source records, review ageing exceptions, and certify report delivery. On every business handoff, capture actor, UTC timestamp, record revision, reason, and correlation ID.

Access is least privilege. Procurement may draft and route but cannot approve its own request above the agreed threshold. Finance can clear financial variance, document reviewers can correct extraction values but source files remain immutable, logistics can resolve tracking exceptions but cannot alter carrier raw events. Administrators may manage configuration and retries but not silently change approved business records. These are proposed controls pending identity and delegation rules.

## Information flows

Inquiry → canonical product need → supplier RFQs → quotations → selection record → purchase request → approval → PO → supplier acknowledgement → commercial documents → extraction/review → freight booking/tracking → delivery → FX/invoice reconciliation → closure/reporting. Each external message has a source ID, received timestamp, payload hash, and integration execution record. Email remains a notification channel, never the canonical state store.
