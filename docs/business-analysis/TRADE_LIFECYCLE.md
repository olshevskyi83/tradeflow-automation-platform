# End-to-end trade lifecycle — 28 reference steps

**Status:** Reference operating model only; not a verified client workflow. **Contract:** BPA-001–BPA-007. The trigger for a step is the preceding accepted output or the named external event. The success criterion is that its output is validated, versioned, and auditable; failure leaves the prior accepted state intact. All required manual decisions must retain actor, UTC timestamp, reason, and source version.

![Overall lifecycle](diagrams/overall_trade_lifecycle.svg)


## 01. Customer inquiry

- **Trigger:** External customer inquiry. **Responsible:** Sales.
- **Input:** Customer request, destination, target date. **Precondition:** Customer identity known.
- **Rule:** Capture source and requested terms. **Output / success:** Inquiry record; persist source and decision evidence.
- **Failure:** Missing contact or destination. **Exception and manual action:** Sales requests missing details; manual acceptance.
- **Automation opportunity:** Form validation and duplicate inquiry hint. **Requirements:** BPA-001.

## 02. Product requirement identification

- **Trigger:** Accepted output of step 1, or a relevant external event. **Responsible:** Sales.
- **Input:** Inquiry, product description, quantity, unit. **Precondition:** Inquiry accepted.
- **Rule:** Resolve canonical SKU or record unmapped request. **Output / success:** Product requirement; persist source and decision evidence.
- **Failure:** Unknown SKU or ambiguous unit. **Exception and manual action:** Product owner confirms mapping.
- **Automation opportunity:** Catalog lookup and crosswalk suggestion. **Requirements:** BPA-001 DOC-006.

## 03. Supplier quotation request

- **Trigger:** Accepted output of step 2, or a relevant external event. **Responsible:** Procurement.
- **Input:** Requirement, candidate suppliers. **Precondition:** Approved supplier list.
- **Rule:** Send equivalent RFQ revision to selected suppliers. **Output / success:** RFQ dispatch receipt; persist source and decision evidence.
- **Failure:** No eligible supplier or send failure. **Exception and manual action:** Buyer selects alternatives and retries.
- **Automation opportunity:** Template and idempotent dispatch. **Requirements:** BPA-005 SUP-001.

## 04. Supplier quotation receipt

- **Trigger:** Accepted output of step 3, or a relevant external event. **Responsible:** Procurement.
- **Input:** Supplier response and source ID. **Precondition:** Open RFQ within validity window.
- **Rule:** Preserve raw source and normalize lines. **Output / success:** Versioned quotation; persist source and decision evidence.
- **Failure:** Malformed or late response. **Exception and manual action:** Buyer reviews quarantine.
- **Automation opportunity:** REST/SFTP intake and schema validation. **Requirements:** BPA-005 SUP-001 SUP-002.

## 05. Quotation comparison

- **Trigger:** Accepted output of step 4, or a relevant external event. **Responsible:** Procurement.
- **Input:** Normalized quotes, FX rates, lead times. **Precondition:** At least one valid quote.
- **Rule:** Compare like units and dated currencies. **Output / success:** Comparison record; persist source and decision evidence.
- **Failure:** Incomparable unit or missing FX. **Exception and manual action:** Finance resolves conversion.
- **Automation opportunity:** Automated comparable view. **Requirements:** BPA-005 FX-001.

## 06. Product and price validation

- **Trigger:** Accepted output of step 5, or a relevant external event. **Responsible:** Procurement.
- **Input:** SKU map, price, quantity, HS reference. **Precondition:** Quote selected for review.
- **Rule:** Positive Decimal price and valid mapping. **Output / success:** Validation result; persist source and decision evidence.
- **Failure:** Unknown SKU, invalid price or HS format. **Exception and manual action:** Product/customs owner resolves.
- **Automation opportunity:** Rule engine and exception queue. **Requirements:** BPA-005 DOC-005 DOC-008.

## 07. Supplier selection

- **Trigger:** Accepted output of step 6, or a relevant external event. **Responsible:** Procurement.
- **Input:** Comparison, risk and lead time. **Precondition:** Valid quotes and selection authority.
- **Rule:** Record rationale, do not auto-select solely by lowest price. **Output / success:** Selected supplier and quote revision; persist source and decision evidence.
- **Failure:** Conflict of interest or expired quote. **Exception and manual action:** Manager reviews selection.
- **Automation opportunity:** Decision audit and expiry alerts. **Requirements:** BPA-005 PRC-003.

## 08. Purchase request creation

- **Trigger:** Accepted output of step 7, or a relevant external event. **Responsible:** Procurement.
- **Input:** Selected quote, need and budget reference. **Precondition:** Supplier selected.
- **Rule:** Preserve currency, unit, totals and source revision. **Output / success:** Purchase request; persist source and decision evidence.
- **Failure:** Missing budget or incorrect total. **Exception and manual action:** Buyer edits draft.
- **Automation opportunity:** Prefill from selected quote. **Requirements:** BPA-006 PRC-001.

## 09. Internal approval

- **Trigger:** Accepted output of step 8, or a relevant external event. **Responsible:** Approver.
- **Input:** Purchase request and policy. **Precondition:** Submitted revision stable.
- **Rule:** Enforce role, threshold and separation of duties. **Output / success:** Approval decision; persist source and decision evidence.
- **Failure:** Unauthorized or stale revision. **Exception and manual action:** Approver rejects or requests change.
- **Automation opportunity:** Queue, notification and audit. **Requirements:** BPA-003 SEC-003.

## 10. Purchase order generation

- **Trigger:** Accepted output of step 9, or a relevant external event. **Responsible:** Procurement.
- **Input:** Approved request and supplier terms. **Precondition:** Approved current revision.
- **Rule:** Line totals and document number reconcile. **Output / success:** Versioned PO; persist source and decision evidence.
- **Failure:** Total mismatch or missing terms. **Exception and manual action:** Buyer corrects and reapproves.
- **Automation opportunity:** Template generation. **Requirements:** BPA-006 PRC-001.

## 11. Purchase order routing

- **Trigger:** Accepted output of step 10, or a relevant external event. **Responsible:** Procurement.
- **Input:** Approved PO, supplier endpoint. **Precondition:** Dispatch authorization.
- **Rule:** Use revision-specific idempotency key. **Output / success:** Dispatch receipt; persist source and decision evidence.
- **Failure:** Timeout or rejected payload. **Exception and manual action:** Buyer reviews retry/quarantine.
- **Automation opportunity:** Outbox and adapter retry. **Requirements:** BPA-006 PRC-001 ORC-003.

## 12. Supplier confirmation

- **Trigger:** Accepted output of step 11, or a relevant external event. **Responsible:** Supplier management.
- **Input:** Acknowledgement with line decisions. **Precondition:** PO sent and response authenticated.
- **Rule:** Compare accepted quantity, price and date. **Output / success:** Confirmation record; persist source and decision evidence.
- **Failure:** Missing or conflicting response. **Exception and manual action:** Buyer chases and resolves.
- **Automation opportunity:** SLA timer and discrepancy alert. **Requirements:** BPA-006 SUP-006.

## 13. Commercial document receipt

- **Trigger:** Accepted output of step 12, or a relevant external event. **Responsible:** Document processing.
- **Input:** Supplier PDF/XLSX and PO reference. **Precondition:** PO exists or intake exception opened.
- **Rule:** Store immutable source and hash. **Output / success:** Trade document record; persist source and decision evidence.
- **Failure:** Unsupported, corrupt or duplicate file. **Exception and manual action:** Reviewer quarantines/links duplicate.
- **Automation opportunity:** Object storage and deduplication. **Requirements:** BPA-002 DOC-001 DOC-002.

## 14. OCR and structured extraction

- **Trigger:** Accepted output of step 13, or a relevant external event. **Responsible:** Document processing.
- **Input:** Stored source, parser version. **Precondition:** Document queued.
- **Rule:** Retain raw text, field confidence and provenance. **Output / success:** Extraction result; persist source and decision evidence.
- **Failure:** Unreadable scan or parser failure. **Exception and manual action:** Reviewer enters missing fields.
- **Automation opportunity:** CPU OCR task and field parser. **Requirements:** BPA-002 DOC-003.

## 15. Document validation

- **Trigger:** Accepted output of step 14, or a relevant external event. **Responsible:** Document processing.
- **Input:** Extraction, PO, supplier confirmation. **Precondition:** Required fields extracted.
- **Rule:** Check totals, SKU, quantity, HS reference and units. **Output / success:** Validation result; persist source and decision evidence.
- **Failure:** Low confidence or mismatch. **Exception and manual action:** Reviewer flags exception.
- **Automation opportunity:** Rule engine. **Requirements:** BPA-002 DOC-005 DOC-007 DOC-008.

## 16. Discrepancy resolution

- **Trigger:** Accepted output of step 15, or a relevant external event. **Responsible:** Procurement/finance.
- **Input:** Validation issues and source evidence. **Precondition:** Open discrepancy.
- **Rule:** Record decision and authorized correction without changing source. **Output / success:** Resolved or rejected issue; persist source and decision evidence.
- **Failure:** Unresolved supplier disagreement. **Exception and manual action:** Buyer/finance request amended source.
- **Automation opportunity:** Case routing and audit. **Requirements:** BPA-002 SUP-006.

## 17. Shipment preparation

- **Trigger:** Accepted output of step 16, or a relevant external event. **Responsible:** Logistics.
- **Input:** Confirmed PO, approved documents. **Precondition:** Fulfilment released.
- **Rule:** Check cargo, package, origin and destination data. **Output / success:** Shipment plan; persist source and decision evidence.
- **Failure:** Missing required customs data. **Exception and manual action:** Broker/logistics review.
- **Automation opportunity:** Readiness checklist. **Requirements:** BPA-007 SHP-001 SHP-002.

## 18. Commercial invoice generation

- **Trigger:** Accepted output of step 17, or a relevant external event. **Responsible:** Document processing.
- **Input:** Approved values, seller/buyer details. **Precondition:** Document review complete.
- **Rule:** Decimal totals and required fields reconcile. **Output / success:** Versioned commercial invoice; persist source and decision evidence.
- **Failure:** Missing field or total mismatch. **Exception and manual action:** Document approver blocks release.
- **Automation opportunity:** PDF generation and validation. **Requirements:** BPA-002 DOC-009.

## 19. Packing list generation

- **Trigger:** Accepted output of step 18, or a relevant external event. **Responsible:** Document processing.
- **Input:** Approved PO lines, packages, weights. **Precondition:** Package data confirmed.
- **Rule:** Quantity and package totals reconcile. **Output / success:** Versioned packing list; persist source and decision evidence.
- **Failure:** Missing dimensions or quantity mismatch. **Exception and manual action:** Warehouse/logistics corrects.
- **Automation opportunity:** PDF generation and checks. **Requirements:** BPA-002 DOC-010.

## 20. Freight booking

- **Trigger:** Accepted output of step 19, or a relevant external event. **Responsible:** Logistics.
- **Input:** Shipment plan and carrier terms. **Precondition:** Documents approved.
- **Rule:** Link booking to PO and shipment references. **Output / success:** Booking record; persist source and decision evidence.
- **Failure:** No capacity or invalid reference. **Exception and manual action:** Logistics rebooks.
- **Automation opportunity:** Booking status capture. **Requirements:** BPA-001 SHP-001 SHP-002.

## 21. Shipment dispatch

- **Trigger:** Accepted output of step 20, or a relevant external event. **Responsible:** Logistics.
- **Input:** Booking, pickup and handover proof. **Precondition:** Cargo released.
- **Rule:** Record actual handover UTC and mode. **Output / success:** Dispatch event; persist source and decision evidence.
- **Failure:** No proof or changed cargo. **Exception and manual action:** Logistics verifies manually.
- **Automation opportunity:** Carrier event correlation. **Requirements:** BPA-001 SHP-004.

## 22. Shipment tracking

- **Trigger:** Accepted output of step 21, or a relevant external event. **Responsible:** Logistics.
- **Input:** Carrier event or poll. **Precondition:** Shipment identifier mapped.
- **Rule:** Authenticate, deduplicate, normalize without regressions. **Output / success:** Milestone and ETA history; persist source and decision evidence.
- **Failure:** Missing/duplicate/out-of-order event. **Exception and manual action:** Logistics reviews alert.
- **Automation opportunity:** Webhook and polling fallback. **Requirements:** BPA-001 SHP-003 SHP-004.

## 23. Customs exception handling

- **Trigger:** Accepted output of step 22, or a relevant external event. **Responsible:** Customs coordination.
- **Input:** Hold event, broker request, document package. **Precondition:** Shipment active.
- **Rule:** Preserve hold reason and response evidence. **Output / success:** Exception case and disposition; persist source and decision evidence.
- **Failure:** Missing document or unclear classification. **Exception and manual action:** Broker and authorized owner decide.
- **Automation opportunity:** Hold alert and checklist. **Requirements:** BPA-007 SHP-005.

## 24. Delivery confirmation

- **Trigger:** Accepted output of step 23, or a relevant external event. **Responsible:** Logistics.
- **Input:** Carrier proof of delivery. **Precondition:** Shipment arrived or out for delivery.
- **Rule:** Match shipment and destination. **Output / success:** Delivery record; persist source and decision evidence.
- **Failure:** Missing or disputed proof. **Exception and manual action:** Logistics requests evidence.
- **Automation opportunity:** Delivery reconciliation alert. **Requirements:** BPA-001 SHP-004.

## 25. Financial reconciliation

- **Trigger:** Accepted output of step 24, or a relevant external event. **Responsible:** Finance.
- **Input:** Invoice, PO, rate and payment reference. **Precondition:** Delivery or invoice ready for matching.
- **Rule:** Use dated Decimal FX and variance policy. **Output / success:** Reconciliation decision; persist source and decision evidence.
- **Failure:** Missing/stale rate or mismatch. **Exception and manual action:** Finance resolves and signs off.
- **Automation opportunity:** Calculated variance and exception queue. **Requirements:** BPA-001 FX-001 FX-003.

## 26. Order closure

- **Trigger:** Accepted output of step 25, or a relevant external event. **Responsible:** Procurement.
- **Input:** Delivery, approved docs, reconciliation. **Precondition:** All blocking cases resolved.
- **Rule:** Close once with immutable audit reference. **Output / success:** Closed PO; persist source and decision evidence.
- **Failure:** Open dispute or missing document. **Exception and manual action:** Manager authorizes exception closure if policy allows.
- **Automation opportunity:** Closure gate. **Requirements:** BPA-001 PRC-002.

## 27. Management reporting

- **Trigger:** Accepted output of step 26, or a relevant external event. **Responsible:** Management/reporting.
- **Input:** Completed and open records. **Precondition:** Weekly cut-off reached.
- **Rule:** Show period, currency basis and incomplete data. **Output / success:** Versioned report run; persist source and decision evidence.
- **Failure:** Missing source or calculation failure. **Exception and manual action:** Manager requests rerun.
- **Automation opportunity:** Scheduled digest. **Requirements:** BPA-001 RPT-001 RPT-002 RPT-003.

## 28. Audit record retention

- **Trigger:** Accepted output of step 27, or a relevant external event. **Responsible:** System administration.
- **Input:** Events, documents, policy. **Precondition:** Records created.
- **Rule:** Retain provenance and apply approved schedule. **Output / success:** Auditable retained record; persist source and decision evidence.
- **Failure:** Policy missing or storage failure. **Exception and manual action:** Admin escalates; no silent purge.
- **Automation opportunity:** Immutable audit and retention job. **Requirements:** BPA-001 PRC-003 OPS-003.
