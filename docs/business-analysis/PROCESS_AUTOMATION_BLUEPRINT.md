# Process automation blueprint

**Status:** Proposed architecture-to-process mapping. **Requirements:** BPA-008, BPA-009 plus referenced downstream IDs.

![Proposed TO-BE trade workflow](diagrams/proposed_to_be.svg)

| Process boundary | Trigger and canonical command | Planned component | Data and control | Verification gate |
|---|---|---|---|---|
| Quote intake | Supplier response received | `integrations` → `procurement` | Raw receipt hash, schema version, SKU crosswalk, currency | Duplicate, malformed, stale quote scenarios |
| Approval | Purchase request submitted | `procurement` + `security` | Role/threshold, version lock, duty separation | Unauthorized and concurrent approval tests |
| PO dispatch | Approved PO revision committed | Outbox + `workers` + supplier adapter | Idempotency key, retry schedule, response correlation | Timeout/retry without duplicate order |
| Confirmation | Supplier acknowledgement received | `procurement` | Line-level variance, approval gate, alert | Partial and discrepant confirmation |
| Document intake | PDF/XLSX uploaded or fetched | `documents` + object storage | Immutable source, MIME/size/hash, OCR provenance | Malformed/duplicate/low-confidence documents |
| Invoice and packing list | Reviewed source + confirmed PO | `documents` | Decimal totals, units, package counts, version | Reconciliation and approval tests |
| ERP sync | Accepted PO/status changed | `integrations` + outbox | Field authority, external IDs, conflict queue | Outage, conflict, duplicate replay |
| Carrier intake | Authenticated event/poll | `logistics` | Signature, raw event, normalized state, ETA | Duplicate/out-of-order/hold/delay tests |
| FX reconciliation | Rate publication or invoice | `procurement` / `reporting` | Source, effective UTC, Decimal precision | Missing/stale/rounding tests |
| Weekly digest | Scheduled UTC job | `reporting` + `workers` | Snapshot boundary, incomplete data labels, delivery ID | Reproducible totals and retry |
| Operations | Failure/threshold event | `workers` + `security` + observability | Correlation ID, dead-letter, authorized replay | Recovery and audit tests |

**Implementation order:** internal Phases 2–9 follow `docs/specifications/IMPLEMENTATION_ROADMAP.md`; Phase 1 only specifies behavior. Keep the modular monolith, PostgreSQL transaction boundary, durable outbox, isolated protocol simulators, and CPU OCR baseline from the Phase 0 ADRs. No service is added in this phase.

**Nonfunctional design targets (not agreed SLAs):** all business writes idempotent; all timestamps UTC; money Decimal; 100% of authorized state changes audited in synthetic tests; failed integrations visible in an operator queue; reports explicitly mark incomplete source data. Throughput, latency, OCR accuracy, retention, and availability targets require client confirmation and representative samples.

**Decision gates:** confirm order authority and tenant scope before Phase 2 schema; confirm identity/approval policy before auth; confirm templates and jurisdiction before document implementation; confirm external API specifications before live connectors; confirm measured workload before worker sizing and remote deployment.
