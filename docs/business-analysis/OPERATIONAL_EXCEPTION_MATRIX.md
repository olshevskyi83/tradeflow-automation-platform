# Operational exception matrix

**Status:** Proposed response playbook; no jobs or alerts are implemented. Retry budgets and SLAs await client and integration contracts. Every case keeps source, UTC detection, owner, disposition and correlation ID.

| ID | Exception | Severity | Detection | Automated response | Retry | Escalation | Business owner | Audit event | Recovery | Scenario |
|---|---|---|---|---|---|---|---|---|---|---|
| EX-001 | Supplier API unavailable | high | Timeout/5xx | Bounded exponential backoff; queue visible | yes | After retry budget or SLA | Procurement | integration.failure | Restore endpoint then replay idempotently | SC-001 |
| EX-002 | SFTP connection failure | high | Host-key/auth/connect error | Quarantine job; do not bypass host key | transient only | Immediate for host-key mismatch | Administrator | integration.security_failure | Verify key/credential, replay | SC-012 |
| EX-003 | Invalid supplier spreadsheet | medium | Schema/parse validation | Quarantine file with row errors | no | Supplier management review | Supplier management | catalog.rejected | Correct source and re-import new revision | SC-012 |
| EX-004 | Duplicate catalog import | low | Source ID/hash match | Return prior receipt; no new rows | no | None unless hash conflict | Supplier management | catalog.duplicate | Inspect prior import | SC-012 |
| EX-005 | Unknown SKU | medium | Crosswalk lookup miss | Hold line and mapping task | no | Product owner | Supplier management | product.mapping_missing | Approve mapping then replay line | SC-006 |
| EX-006 | Invalid price | high | Negative/nondecimal/unsupported currency | Block line | no | Immediate owner review | Finance | price.invalid | Obtain corrected source | SC-004 |
| EX-007 | Currency mismatch | high | Quote/PO/invoice currency conflict | Hold comparison/reconciliation | no | Immediate owner review | Finance | currency.mismatch | Confirm currency and rate | SC-003 |
| EX-008 | Missing exchange rate | high | Pair/date absent | Block conversion and queue finance | provider transient | After provider SLA | Finance | fx.rate_missing | Fetch approved historical rate | SC-003 |
| EX-009 | OCR extraction failure | medium | Parser exception/no fields | Quarantine source; keep bytes | yes if transient | Owner queue review | Document reviewer | document.extraction_failed | Manual capture or corrected scan | SC-009 |
| EX-010 | Low OCR confidence | medium | Below approved field threshold | Require human review | no | Owner queue review | Document reviewer | document.review_required | Correct fields and approve | SC-009 |
| EX-011 | Invalid invoice total | high | Independent Decimal recomputation | Block release | no | Immediate owner review | Finance/document reviewer | invoice.total_mismatch | Correct source or draft and reapprove | SC-011 |
| EX-012 | Purchase order discrepancy | high | Confirmation line variance | Hold affected line; notify owner | no | Immediate owner review | Procurement and finance | po.discrepancy | Amend PO or supplier confirmation | SC-004 |
| EX-013 | Missing supplier confirmation | medium | SLA timer expiry | Send reminder and open case | scheduled reminder | Escalate after client SLA | Procurement | po.confirmation_overdue | Contact supplier and record response | SC-005 |
| EX-014 | ERP synchronization failure | high | Timeout/5xx | Retain outbox event and retry | yes | After budget | Administrator/finance | erp.sync_failed | Restore ERP then replay | SC-013 |
| EX-015 | Conflicting ERP state | high | Version/field authority mismatch | Quarantine conflict; no overwrite | no | Immediate owner review | ERP owner | erp.conflict | Reconcile authoritative fields | SC-013 |
| EX-016 | Invalid webhook signature | critical | HMAC/timestamp check | Reject; no business event | no | Immediate owner review | Security administrator | webhook.auth_rejected | Rotate/verify credential with carrier | SC-018 |
| EX-017 | Duplicate carrier event | low | Carrier ID/tracking unique key | Acknowledge existing receipt | no | None | Logistics | shipment.event_duplicate | Inspect original event | SC-018 |
| EX-018 | Delayed shipment | high | ETA/elapsed policy breach | Open delay case and notify | polling only | Immediate owner review | Logistics manager | shipment.delayed | Contact carrier; update plan | SC-017 |
| EX-019 | Customs hold | critical | Normalized hold event | Block closure; notify customs/logistics | no | Management if unresolved | Customs coordinator | shipment.customs_hold | Broker resolution and clearance proof | SC-016 |
| EX-020 | Missing tracking update | medium | No event in policy window | Poll fallback and open monitoring case | yes | After second window | Logistics | shipment.tracking_stale | Contact carrier and record evidence | SC-014 |
| EX-021 | Report generation failure | medium | Job exception/empty data anomaly | Retry and flag undelivered run | yes | Management after cut-off | Administrator | report.failed | Repair source then rerun same period | SC-020 |
| EX-022 | Notification delivery failure | medium | SMTP transient/permanent response | Retry transient; record failed delivery | transient only | Business owner after budget | Administrator | notification.failed | Correct address/SMTP and replay | SC-020 |
| EX-023 | Worker interruption | high | Heartbeat lease expiry | Requeue idempotent work | yes | Administrator after repeated crash | Administrator | workflow.interrupted | Inspect execution then replay | SC-021 |
| EX-024 | Exhausted retry attempts | high | Retry counter reaches policy | Dead-letter and alert | manual only | Immediate owner review | Administrator/business owner | workflow.dead_letter | Resolve root cause, authorized replay | SC-021 |

Source: `exceptions.json`.
