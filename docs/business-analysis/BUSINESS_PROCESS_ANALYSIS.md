# Business process analysis — reference baseline

**Document ID:** TF-BA-01 · **Revision:** 1.0 · **Status:** Reference design, not an audit of the client organization operations · **Contract module:** 1 · **Requirements:** BPA-001–BPA-010.

## Evidence boundary and method

The contract establishes scope, but no verified client workflow, sample documents, production metrics, or live endpoints have been supplied. This analysis constructs a plausible small-to-medium import/export reference operation from the stated requirements and explicit assumptions A-001–A-014. No interview, observation, transaction sampling, or client acceptance has occurred. Phase 0 health and landing functions are the only implemented application features. The process models below are proposed specifications for later implementation and review.

## Business scope and process boundaries

The reference company receives customer inquiries, sources products from multiple suppliers, purchases in USD/HKD/CNY, manages commercial documents, books ocean or air freight, coordinates customs data, reconciles amounts, and reports to management. The process starts at a customer inquiry or replenishment request and ends when delivery and financial reconciliation are recorded, exceptions are resolved, and audit records enter retention. Customer sales contracting, legal customs classification, tax calculation, payment execution, carrier booking purchase, and accounting posting are external or future interfaces unless confirmed.

The platform boundary includes reference records, validation, approval, PO dispatch, supplier and carrier intake, document review, workflow orchestration, alerts, and reporting. Human roles retain supplier choice, approval, classification sign-off, discrepancy resolution, and exception disposition. External systems remain authoritative for their own records; the client must identify the ERP's authority by field.

## Findings from reference modeling, not client observations

The reference AS-IS model places order and document data in email and spreadsheets. That creates plausible duplicate entry, weak version control, delayed approvals, and fragmented status. These are hypotheses to validate with users. The TO-BE design stores canonical records, validates before external dispatch, preserves source provenance and audit history, and routes exceptions to named owners. A single order correlation key links quotation, PO, documents, shipment, FX, and reports.

| Decision area | Reference recommendation | Client confirmation |
|---|---|---|
| Order authority | TradeFlow owns workflow state; ERP owns accounting state | C-001, C-007 |
| Approval | Dual control above client-set monetary threshold | C-002 |
| Supplier confirmation | Explicit acknowledgement with line-level variance review | C-003 |
| Document sign-off | Human approval of generated invoice/packing list and HS code | C-004, C-005 |
| FX | Store source/effective date/rate; block stale or missing rate | C-006 |
| Shipment | Preserve raw carrier events; normalize without regressing state | C-008 |
| Retention | Immutable audit history, configurable retention | C-009 |

## Scope trace

BPA-001 lifecycle: `TRADE_LIFECYCLE.md`; BPA-002 documents: lifecycle steps 13–19 and document diagrams; BPA-003 approvals: `BUSINESS_ACTORS_AND_RACI.md` and state tables; BPA-004 bottlenecks: AS-IS/TO-BE comparison; BPA-005 quotations: selection process diagram and scenarios; BPA-006 purchase orders: state and integration contract; BPA-007 customs coordination: lifecycle and exception matrix; BPA-008 architecture blueprint: `PROCESS_AUTOMATION_BLUEPRINT.md`; BPA-009 contracts: `INTEGRATION_PROCESS_SPECIFICATION.md`; BPA-010 schedule: existing implementation roadmap plus planning discrepancy in A-014.

## External reference

The [World Customs Organization](https://www.wcoomd.org/en/faq/harmonized_system_faq) describes the internationally harmonized six-digit HS structure; national tariff extensions and legally binding classification remain jurisdiction-specific. Rule validation in this project is a data-quality aid and never a customs classification decision.
