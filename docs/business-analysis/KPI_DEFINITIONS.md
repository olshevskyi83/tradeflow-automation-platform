# Operational KPI definitions

**Status:** Proposed measurement dictionary; no operational data, baseline, dashboard or accepted targets exist. **Requirements:** RPT-001–RPT-003, OBS-001. All periods use a client-approved UTC cut-off and expose a data-completeness flag. Money is reported in original currency; cross-currency totals require a named dated FX basis. Null denominator yields `N/A`, never zero. Exclude synthetic/test records from live reports.

| KPI | Business definition and formula | Required source data | Period / aggregation | Incomplete data handling | Candidate target |
|---|---|---|---|---|---|
| Total procurement value | Sum approved PO line amount plus explicit charges, grouped by currency | PO revisions/lines, charges, currency | Weekly/monthly; sum by currency | Exclude unapproved/unknown currency, disclose count | Baseline then agree |
| Purchase order count | Count distinct approved PO IDs, not revisions | PO approval events | Weekly/monthly; count | Missing approval event excluded and flagged | Baseline then agree |
| Average approval time | Mean(approved/rejected UTC minus submitted UTC) for completed requests | Request and decision timestamps | Weekly cohort by decision date; mean and p90 | Open requests excluded from mean, separately aged | Baseline then agree |
| Supplier confirmation time | Mean(first valid confirmation UTC minus sent UTC) | Dispatch and confirmation events | Weekly cohort; mean and p90 | Unconfirmed POs separately counted | Confirm SLA |
| Supplier discrepancy rate | Confirmations with material variance / confirmations reviewed | Confirmation and discrepancy records | Weekly/monthly; ratio | Unknown confirmation status excluded, flagged | Baseline then agree |
| Document processing time | Approved/rejected UTC minus upload UTC | Document lifecycle timestamps | Weekly cohort; median and p90 | Open documents separately aged | Baseline then agree |
| OCR field accuracy | Exact normalized field matches / labeled ground-truth fields | OCR outputs and labeled dataset | Per engine/version/document class; ratio | Unlabeled fields excluded, sample size shown | Agree per-field threshold |
| Document review rate | Documents requiring human review / processed documents | Document validation/review state | Weekly; ratio | Failed extraction counted in denominator and separately | Baseline then agree |
| Active shipment count | Shipments not delivered/cancelled at cut-off | Shipment state snapshot | Point-in-time count by ocean/air | Unknown state flagged, not counted | Operational only |
| Delayed shipment count | Active shipments with open delay exception at cut-off | Shipment and exception records | Point-in-time count by mode | Missing ETA separately reported | Baseline then agree |
| On-time delivery rate | Delivered by agreed ETA / delivered with agreed ETA | ETA version and delivery proof UTC | Monthly delivery cohort; ratio | Missing ETA excluded and disclosed | Baseline then agree |
| Customs exception count | Distinct customs-hold cases opened | Logistics exception records | Weekly/monthly; count | Unclassified hold reason flagged | Operational only |
| Integration success rate | Successful terminal executions / terminal executions | Integration execution records | Daily/weekly by connection; ratio | Running/retrying shown separately | Agree per partner |
| Workflow failure rate | Failed/dead-letter executions / terminal executions | Workflow execution records | Daily/weekly by workflow; ratio | Pending/retrying shown separately | Agree after baseline |
| Retry recovery rate | Retried executions eventually succeeded / executions that entered retry | Attempt and final states | Weekly cohort; ratio | Still retrying excluded and shown | Agree after baseline |
| Report generation duration | Generated UTC minus run-start UTC | Report execution timestamps | Weekly; median and p95 | Failed runs shown separately | Agree after baseline |

Never compare ratios across periods without consistent source coverage, definition version and cut-off. Recomputed reports store formula version, snapshot ID and source completeness. Finance must approve any currency-converted management total and its rate basis.
