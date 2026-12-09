# Business actors, permissions, and RACI

**Status:** Reference role model, pending client organization and delegation confirmation (C-002, C-013, C-014). **Requirements:** BPA-003, SEC-003, PRC-003.

## Actors and proposed permissions

| Actor | Permission boundary | Information received and produced |
|---|---|---|
| Sales (S) | Create/view inquiry; no PO approval | Customer need, delivery target; inquiry and product requirement |
| Procurement (P) | Maintain RFQ/quote, draft PO, route approved PO; no self-approval above threshold | Catalog/quotes/approval/confirmation; PO and discrepancy case |
| Supplier management (U) | Maintain supplier and product crosswalk; cannot approve own supplier selection | Supplier identity, catalog, lead time; mapping decisions |
| Finance (F) | Review FX, totals and financial variance; no source-document mutation | Rates, invoice/PO totals; reconciliation decision |
| Document reviewer (D) | Correct extracted fields and approve document version; cannot alter immutable source | PDF/XLSX, OCR result; review and generated document approval |
| Logistics (L) | Plan shipment, review carrier events and delay exceptions | Booking, container/AWB, milestones; disposition |
| Customs coordinator (C) | Check package completeness and liaise with broker; legal classification stays with qualified human | Origin, HS reference, invoice, packing list; customs case |
| Management approver (M) | Approve policy-controlled spend and material exceptions | Request, variance and risk; approval decision |
| Administrator (A) | Configure roles/connectors and replay jobs; no business approval by default | Health, redacted logs, workflow state; operational action |
| External supplier/carrier/ERP (X) | Scoped protocol identity, no interactive business role | Quotation, confirmation, tracking, ERP status |

## RACI key

R = performs; A = ultimately accountable; C = consulted; I = informed. Each row has exactly one A. This is a proposed allocation, not an observed client org chart.

| Workflow | S | P | U | F | D | L | C | M | A | X |
|---|---|---|---|---|---|---|---|---|---|---|
| Capture inquiry and requirements | A/R | C | I | I | I | I | I | I | I | - |
| Maintain supplier master and SKU map | I | C | A/R | I | I | I | I | I | I | C |
| Issue RFQ and receive quotes | I | A/R | C | I | I | I | I | I | I | R |
| Compare quotes and select supplier | I | R | C | C | I | I | I | A | I | - |
| Create purchase request | I | A/R | C | C | I | I | I | I | I | - |
| Approve material purchase request | I | R | I | C | I | I | I | A/R | I | - |
| Generate and route PO | I | A/R | I | I | I | I | I | I | I | C |
| Confirm PO and resolve supplier variance | I | A/R | C | C | I | I | I | I | I | R |
| Intake and review trade documents | I | C | I | C | A/R | I | C | I | I | C |
| Sign off customs package completeness | I | I | I | I | R | C | A/R | I | I | C |
| Generate commercial invoice and packing list | I | C | I | C | A/R | C | C | I | I | - |
| Book and dispatch freight | I | I | I | I | C | A/R | C | I | I | C |
| Review tracking and customs exceptions | I | I | I | I | C | A/R | R | I | I | C |
| Reconcile FX and invoice values | I | C | I | A/R | C | I | I | I | I | C |
| Close order | I | A/R | I | C | C | C | C | I | I | - |
| Produce and review weekly report | I | C | I | C | I | C | I | A/R | I | - |
| Configure integration and replay failed job | I | C | I | I | I | I | I | I | A/R | C |
| Maintain audit retention and access review | I | I | I | C | I | I | C | A | R | - |

A supplier or carrier may perform an external action marked R, but the internal A remains responsible for disposition. Delegation, monetary thresholds, dual control, and legal customs accountability need explicit client policy before implementation.
