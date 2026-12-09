# Reference AS-IS process model

**Status:** Hypothetical manual/partly automated baseline; not a finding about the client. **Requirements:** BPA-001–BPA-007.

A sales coordinator forwards an inquiry by email. A buyer copies requirements into a spreadsheet and asks suppliers for quotes. Responses arrive as email, PDF, or spreadsheet and are compared manually. A manager approves by email. A buyer creates and sends a PO from a template and follows up for confirmation. Document staff retype supplier invoice and packing values; logistics checks tracking portals and forwards exceptions. Finance uses a separate FX spreadsheet. Management assembles a weekly summary from email and spreadsheets. Audit reconstruction depends on scattered files and inboxes.

![Reference AS-IS workflow](diagrams/reference_as_is.svg)

| Reference bottleneck | Operational impact / likely error source | Proposed automation/component | Measurement target hypothesis and future verification | External dependency |
|---|---|---|---|---|
| Repeated spreadsheet entry | Rework; inconsistent revisions | Canonical order data / procurement | Compare manual touches per order before/after; target requires baseline | Client workflow sample |
| Manual invoice copying | Transcription errors | OCR + document review | Measure corrected fields per document and processing time | Representative documents |
| Inconsistent supplier identifiers | Wrong product mapping | Supplier-product crosswalk | Count unmapped SKUs and mapping rework | Supplier catalog |
| Duplicate documents | Double processing | SHA-256/source-key deduplication | Duplicate acceptance rate target: zero in synthetic tests | Source ID behavior |
| Currency conversion mistakes | Incorrect PO/invoice totals | Decimal FX rate record | Reconcile synthetic USD/HKD/CNY cases exactly | Rate source and policy |
| Delayed PO approval | Late dispatch | Role-based approval queue | Measure median and p90 approval time; target TBD | Approval rules |
| Missing supplier confirmation | Uncertain fulfilment | Confirmation ageing alert | Measure unconfirmed POs past SLA | Supplier channel/SLA |
| Wrong quantities or prices | Discrepancy and rework | Line-level validation | Count discrepancies before dispatch and after response | Tolerance policy |
| Incomplete packing list | Customs or freight delay | Required-field and PO reconciliation | Zero missing mandatory fields in synthetic package | Template/jurisdiction |
| Delayed tracking updates | Late exception response | Webhooks and polling fallback | Event latency from carrier timestamp | Carrier contract |
| Missing customs documents | Hold risk | Checklist and human sign-off | Package completeness rate | Broker/jurisdiction rules |
| Fragmented reporting | Manual consolidation | Scheduled digests | Report preparation duration, completeness | KPI definitions |
| Limited auditability | Hard to reconstruct decisions | Append-only audit trail | Coverage of required transitions in tests | Retention policy |

These are future measurements, not estimated savings or client historical statistics.
