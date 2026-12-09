# Internal engineering roadmap

Contractual milestone **Phase 1 — Trade Process & Workflow Automation** contains five modules. The phases below are internal execution stages, not contractual milestone labels. Planned active engineering effort is **49 hours** for 7–31 December 2026; actual effort is tracked separately in `reports/EFFORT_LOG.md` and begins at zero until recorded. The allocation below is provisional and must be reconciled with scope after Phase 1 discovery.

| Phase | Prerequisite | Expected deliverable | Verification procedure | Exit criterion | Dependency | Planned h |
|---|---|---|---|---|---|---:|
| 0 Initialization | Empty project | Standards, architecture, traceability, executable shell | Local lint, tests, startup, Compose config, doc audit | Phase 0 report with evidence | Local toolchain | 5 |
| 1 Business analysis | Phase 0 | Audited maps, blueprint, client decisions | Client review of process maps and assumptions | Approved baseline or documented gaps | Client interviews | 4 |
| 2 Backend, DB, auth | Phase 1 | Schema, migrations, auth and API | Migration roundtrip, RBAC tests, API contracts | Secure core passes tests | Identity choice | 5 |
| 3 Frontend foundation | Phase 2 | Navigation and administration | Browser smoke, accessibility, type check | Approved shell flows | UI requirements | 3 |
| 4 Documents/OCR | Phase 2 | Ingestion, extraction, generation, review | Labeled OCR benchmark, PDF comparisons | Thresholds met | Samples/templates | 5 |
| 5 Supplier connectors | Phase 2 | REST/SFTP catalog adapters and simulators | Protocol and failure tests | Idempotent imports | Supplier contracts | 3 |
| 6 Procurement/ERP | Phases 2,5 | PO routing, status, FX reconciliation | Simulated ERP and money edge tests | End-to-end PO path | ERP/FX source | 4 |
| 7 Logistics | Phase 2 | Carrier events, exception detection | Duplicate/hold/delay webhook tests | Alert path verified | Carrier contracts | 3 |
| 8 Reporting | Phases 6,7 | Weekly digests and management views | Scheduled job and output checks | Reports reconcile | Reporting definitions | 2 |
| 9 Infrastructure/security | Phases 2–8 | Workers, OpenBao, metrics, hardened Compose | Threat review, backup, monitoring checks | Security gate passes | Secret policies | 3 |
| 10 Local QA | Phases 2–9 | Integrated local test results | Full suite, failure injection, performance | No critical defects | Stable build | 3 |
| 11 Remote deployment | Phase 10 | Ubuntu verification deployment | Install and health checks | Remote stack healthy | Server access | 2 |
| 12 Server acceptance/recovery | Phase 11 | Restore and failure testing | Recovery, load, uptime probes | Criteria met | Server and client | 2 |
| 13 Evidence | Phases 10–12 | Manifested artifacts | SHA-256 and traceability audit | Evidence complete | Test outputs | 1 |
| 14 Final documentation/PDF | Phase 13 | Technical and executive reports | Rendered page inspection and cross-links | Reports accurate | Evidence | 1 |
| 15 Independent audit | Phase 14 | Gap assessment | Independent review against contract | Findings resolved or disclosed | Reviewer | 1 |
| 16 Private publication | Phase 15 | Private repository and release | Access, revision, release verification | Handover recorded | Approval | 2 |
| **Total** | | | | | | **49** |

A phase may be blocked by missing client data. Do not mark live integration, remote verification, or acceptance complete on simulator evidence. Replan effort transparently if the scope exceeds this allocation.

## Phase 1 planning reconciliation (2026-12-07)

The Phase 1 task brief assigns contractual Module 1 **8.5 planned active hours** and **USD 1,100**. The pre-existing internal roadmap allocates **4 planned hours** to internal engineering Phase 1 within a 49-hour total. These are different accounting views, and the overlap has not been reconciled. Neither number is actual recorded effort. Client/contractor decision C-012 must allocate the 8.5 hours across internal phases or revise the 49-hour baseline before schedule acceptance. The reference analysis is locally complete but client process validation is pending.

## Phase 2 engineering update

The persistent backend foundation, initial migration, local RBAC and catalog APIs, synthetic seed, and technical verification are internal Phase 2 deliverables. The earlier **5-hour Phase 2 estimate** is a planning allocation, not measured effort. No actual active work duration has been recorded. Contractual Module 1's 8.5-hour plan and USD 1,100 remain separate and unresolved under C-012. Phase 3 may plan frontend administration against the locally verified API, subject to client identity and data-authority confirmation. This update does not mark any contractual module complete.

## Phase 3 engineering update

Internal Phase 3 delivered a locally verified administration interface on the Phase 2 API: authenticated shell, permission-aware navigation and route guards, supplier/product/mapping/price administration, currency reference, user and role administration, read-only audit logs, health and settings. Backend regression, frontend lint/typecheck/component tests/build, Playwright browser workflows against local Compose, six-state axe checks, dependency audits, restart persistence and a SHA-256 evidence manifest are recorded under `reports/PHASE_03_FRONTEND_REPORT.md` and `reports/phase-03/`.

Two residual roadmap items stay open and unclaimed: the 3-hour Phase 3 allocation was not measured as actual effort, and the deferred business screens (documents, purchase orders, shipments, exceptions, integrations, workflow monitoring, reports) remain planned placeholders rather than implemented functional modules. Phase 4 has not begun.

## Phase 4 engineering update

Internal Phase 4 delivered the document processing module: secure ingestion for PDF/PNG/JPEG/TIFF/XLSX/CSV, local object storage, native PDF text extraction, Tesseract OCR with preprocessing, three supplier parser profiles plus a generic fallback, structured header and line-item extraction with provenance, a business validation engine with stable rule identifiers, a manual review and approval workflow with audited overrides, commercial invoice and packing list generation with deterministic totals and exports, a database-backed processing queue with a separate worker, and a functional Documents workspace in the frontend.

Local verification is recorded in `reports/PHASE_04_DOCUMENT_PROCESSING_REPORT.md` and `reports/module-02/`: 17 Phase 4 backend tests plus the full regression suite, 12 frontend component tests, 10 passing Playwright workflows including real OCR and cross-organization denial, seven axe states, a 67-document synthetic benchmark with measured per-layout accuracy, dependency and secret scans, and a SHA-256 manifest.

Unclaimed or open after Phase 4: the 12.5-hour contractual Module 2 allocation (USD 1,650) is planned effort, not measured effort; OCR language coverage remains English-only (TD-009); the queue is PostgreSQL-backed rather than Celery/Redis (TD-010); supplier connectors, procurement orchestration, ERP synchronisation, carrier tracking and scheduled reporting remain future phases. Phase 5 has not begun.

## Phase 5 status (supplier integration)

Engineering Phase 5 is complete for its local acceptance gate: connectors, staging, reconciliation,
discrepancies, execution management, frontend workspace, verification, documentation and evidence
are delivered for the supplier integration half of Contractual Module 3. Phase 6 (procurement order
routing, ERP synchronization, supplier order confirmations, full multi-currency reconciliation)
remains outstanding, so Module 3 is not complete. Live supplier integration, remote deployment and
client acceptance remain external dependencies.

## Phases 6–14 status (consolidated, Phases 13–14)

Internal engineering Phases 6–12 are complete for their local and reference-environment gates: procurement
with ERP synchronisation, supplier order confirmations and multi-currency reconciliation (Phase 6); logistics
tracking, exceptions and escalation (Phase 7); reporting and the management dashboard (Phase 8); workers,
scheduling, notifications, hardening, backup and monitoring (Phase 9); integrated local QA including failure
injection (Phase 10); the reference deployment (Phase 11); and reference-environment verification, credential rotation
and volume-protection verification (Phase 12). Phase 13 consolidated the evidence (2021 artifacts re-hashed:
1703 byte-identical, 0 missing, 0 unexplained) and Phase 14 produced the final implementation report and
handover package.

Still open and unclaimed: the 49-hour allocation remains planning data with **no measured effort recorded**
(the C-012 reconciliation of the contractual 8.5 hours is unresolved), live supplier/ERP/carrier integration,
client policy decisions, client data and client acceptance. Phases 15–16 have not begun; Phase 16 carries a
mandatory publication gate — the removal of historical credential values from published history before any
push, publication or handover of the repository.

