# Risk register — Phase 0

| ID | Risk | Likelihood / impact | Mitigation | Owner/status |
|---|---|---|---|---|
| R-01 | Client workflow and acceptance rules unavailable | High / High | Confirm process maps and sign-off in internal Phase 1 | Client, open |
| R-02 | Supplier/ERP/carrier contracts and credentials unavailable | High / High | Build simulators, reserve live verification separately | Client, open |
| R-03 | OCR accuracy varies with scans and language | High / Medium | Labeled dataset, benchmark, human review | Engineering, planned |
| R-04 | 49 hours may be insufficient for full scope | High / High | Track actual effort, prioritize and escalate scope gaps | Contractor/client, open |
| R-05 | GTX 1650 runtime incompatibility or low VRAM | Medium / Low | CPU baseline; GPU optional benchmark | Engineering, open |
| R-06 | Financial rounding or stale FX creates wrong totals | Medium / High | Decimal rules, source provenance, edge tests | Engineering/client, planned |
| R-07 | Unauthenticated webhooks or leaked secrets | Medium / High | Signed callbacks, OpenBao, least privilege, scans | Engineering, planned |
| R-08 | Single verification server failure | Medium / High | Tested backup and restore, monitoring | Engineering/client, planned |

## Phase 4 updates

| ID | Risk | Likelihood / impact | Mitigation | Owner/status |
|---|---|---|---|---|
| R-03 | OCR accuracy varies with scans and language | High / Medium | Phase 4 measured it: 100% critical-field accuracy on clean native layouts, 63.89% on deliberately degraded scans, 88.89% on document images; degraded documents are never auto-approved and remain review-required. English only. | Engineering, partially mitigated locally (TD-009 open) |
| R-09 | Malicious or malformed uploads (decompression bombs, macro content, path traversal, oversized files) | Medium / High | Signature and MIME checks, archive member/ratio limits, macro rejection, image pixel limits, page/byte limits, sanitized filenames, server-generated storage keys, unauthenticated access impossible | Engineering, mitigated and tested locally |
| R-10 | Duplicate or replayed documents creating double postings | Medium / High | SHA-256 uniqueness per organization with 409 conflict, `DUP-002` warning for same supplier/number, idempotent job enqueue | Engineering, mitigated locally |
| R-11 | Generated invoice or packing list totals disagree with source lines | Medium / High | Decimal-only arithmetic, independent recomputation at generation, refusal on mismatch, JSON data snapshots and SHA-256 of rendered PDFs | Engineering, mitigated and tested locally |
| R-12 | Background worker crash strands documents | Medium / Medium | Durable queue, atomic claim, lock expiry, stale-job recovery, retry backoff, restart verification | Engineering, mitigated locally (TD-010 open for orchestration replacement) |
| R-13 | Frontend preview of very large documents degrades usability | Low / Medium | One page image at a time, lazy loading, page navigation; large-document tuning deferred (TD-011) | Engineering, open |
| R-14 | A user with a read-only role can see documents outside their responsibility | Low / Low | Organization scoping plus permission checks; `document.read` is granted to Viewer and Auditor roles by policy decision, with tenant isolation tested | Engineering/client, open for client policy |

## Phase 5 integration risks

| Risk | Assessment | Mitigation | Residual |
|---|---|---|---|
| SSRF through connector configuration | High impact if unrestricted | Scheme and host allowlists, private-range and metadata blocking, redirect refusal, explicit simulator opt-in | Low; configuration is an administrator action |
| Credential exposure | High impact | AES-256-GCM at rest, write-only API, no logging of headers or secrets, masked responses | Medium until OpenBao (TD-014) |
| Malicious supplier file | High impact | CSV/XLSX parsing only, formulas never evaluated, size and record caps, content never executed | Low |
| Host-key substitution | High impact | Mandatory known_hosts with RejectPolicy, fingerprint recorded in evidence | Low |
| Duplicate or conflicting imports | Medium impact | Checksum duplicate detection, deterministic reconciliation, transactional application | Low |
| Unreviewed large price changes | Medium impact | Configurable thresholds; high-severity discrepancies force review | Low |
| Reference simulator mistaken for a live supplier | Reputational | Labelling in UI, documentation and evidence; no live claims | Low |
| Supplier-specific mapping gaps | Medium impact | Parser profiles and configurable aliases; client mapping decisions outstanding | Medium |
