# Client confirmation checklist

**Status:** Open. No client confirmations have been received. Record decision owner, date, evidence, and revision before closing an item.

| ID | Decision requested | Required evidence / consequence |
|---|---|---|
| C-001 | Which system owns order, PO, shipment and accounting fields? | ERP mapping and conflict policy |
| C-002 | Who approves which PO values, currencies and exceptions? Is self-approval prohibited? | RBAC, threshold, delegation |
| C-003 | Supplier quotation/confirmation channels, response SLA, partial acceptance rules? | Connector contracts and alerts |
| C-004 | Approved commercial invoice and packing-list templates, languages, mandatory fields? | Document generation and review |
| C-005 | Destination jurisdictions, broker responsibilities, HS reference source and sign-off? | Customs checklist; no automated legal classification |
| C-006 | Approved exchange-rate provider, cut-off, freshness and rounding policies? | FX reconciliation |
| C-007 | ERP API schema, sandbox, auth, external IDs, rate limits and data authority? | Phase 6 integration |
| C-008 | Ocean/air carriers, container/AWB references, webhook or polling contracts, event SLAs? | Phase 7 integration |
| C-009 | Retention, residency, deletion, backup, access and audit policies? | Phase 2 schema/security |
| C-010 | KPI definitions, reporting cut-off, recipients and acceptance targets? | Phase 8 reporting |
| C-011 | Real anonymized documents and labeled OCR ground truth? | Phase 4 benchmark |
| C-012 | Confirm Module 1 planned 8.5 hours/USD 1,100 against 49-hour total and internal Phase 1 four-hour baseline | Schedule and budget revision |
| C-013 | Identity provider, user roster, role mapping and approval delegation? | Phase 2 auth |
| C-014 | Actual process maps and exception handling from process owners? | Replace reference baseline with verified client audit |
