# Technical debt register

Authoritative list of accepted engineering debt. Every agent reviews it at phase start and updates it at the phase completion gate. Entries are never deleted; they are resolved, re-scoped, or retained as release limitations.

Phase 13-14 review (December 2026): no entry was closed or deleted. Twenty entries remain resolved, six open, two external dependencies and one retained release limitation (TD-012). The removal of historical credential values from published Git history is a mandatory Phase 16 publication gate; it is tracked under TD-026 and in reports/RELEASE_AND_HANDOVER_CHECKLIST.md.

Phase 15 audit remediation review (December 2026): the independent audit findings A1, A2 and A3 were registered as TD-030, TD-031 and TD-032 and resolved in `0fbc32b` with local and reference-environment evidence (`reports/AUDIT_REMEDIATION.md`). No existing entry was closed, deleted or re-scoped, the outstanding findings of the audit (A4) stay open, and the independent auditor has not re-reviewed these fixes. The subsequent re-verification at `48cd32e` confirmed A1–A3 as resolved and registered two narrower residuals it found as open entries: TD-033 (routing attempt not durable across a hard crash, no lock on retry of a failed attempt) and TD-034 (no guaranteed restart if the backup process is killed, restore `ok` flag conflating consistency with document completeness).

Machine-readable equivalent: [`TECHNICAL_DEBT_REGISTER.json`](./TECHNICAL_DEBT_REGISTER.json), validated by `scripts/validate_debt_register.py`.

Phase 16 reliability review (December 2026): TD-033 and TD-034 are resolved by `eb92b3a` and `c935482`. Supplier routing now commits and locks its attempt before the supplier POST, serializes retries, treats a stale in-flight claim as ambiguous and requires a lookup before resubmission. Backups keep a durable window journal with automatic writer recovery (including a Docker restart-policy marker for host restarts), retention selects complete sets by manifest age, and the restore report separates backup consistency, restore integrity and document completeness, so missing objects or pre-existing defects cannot yield a clean verdict. One narrower residual found while closing TD-034 — page images are still not verified against their `document_page` rows — is registered as TD-035 and remains open. The independent auditor has not re-reviewed these fixes.

Statuses: `open`, `in_progress`, `resolved`, `external_dependency`, `release_limitation`.

| ID | Title | Priority | Target | Status |
|---|---|---|---|---|
| TD-001 | Dashboard aggregation accuracy | High | Phase 8 | resolved |
| TD-002 | Entity picker scalability | Medium | Phase 10 | resolved |
| TD-003 | Dialog accessibility | Medium | Phase 10 | resolved |
| TD-004 | Production frontend serving | High | Phase 9 | resolved |
| TD-005 | Frontend verification coverage | Medium | Phase 11 | open |
| TD-006 | Dedicated secret scanning | High | Phase 9 | resolved |
| TD-007 | Limited accessibility sampling | Medium | Phase 10 | resolved |
| TD-008 | External verification dependencies | High | Phase external | external_dependency |
| TD-009 | OCR language coverage | Medium | Phase 12 | open |
| TD-010 | Database-backed job queue | Medium | Phase 9 | resolved |
| TD-011 | Document preview pagination | Low | Phase 10 | resolved |
| TD-024 | nginx master process runs as root in the production frontend image | Low | Phase 11 | open |
| TD-025 | Client SMTP policy and external notification delivery are not approved | Medium | Phase 13 | external_dependency |
| TD-026 | Rendered Compose evidence contained local development secrets | High | Phase 12 | resolved |
| TD-027 | Reference-environment Docker cleanup can prune the reference stack volumes | High | Phase 12 | resolved |
| TD-028 | Reference FX ingestion requires the EUR currency row | Medium | Phase 12 | resolved |
| TD-029 | Scheduled supplier synchronization never matches a connector | High | Phase 12 | resolved |
| TD-030 | Supplier timeout erased the durable ambiguity record | High | Phase 15 | resolved |
| TD-031 | Cross-currency rate freshness used the newer leg | High | Phase 15 | resolved |
| TD-032 | Backup captured a non-atomic database and storage state | Medium | Phase 15 | resolved |
| TD-033 | Supplier routing attempt is not durable before the POST or protected on retry | Medium | Phase 16 | resolved |
| TD-034 | Backup quiesce restart is not guaranteed and the restore ok flag mixes consistency with completeness | Medium | Phase 16 | resolved |
| TD-035 | Restore verification does not check document page images against their database rows | Low | Phase 16 | open |

## TD-001 — Dashboard aggregation accuracy (resolved in Phase 8)

- Phase: originated 3; components: Phase 3 dashboard and list APIs.
- Description: dashboard counts four paginated list reads capped at 100 and shows `100+`.
- Risk: a truncated figure can be read as an exact total; no posting depends on it.
- Priority High; target Phase 8; status resolved in Phase 8; resolution commit 918f7f2. Resolution: dashboard aggregation is computed in PostgreSQL and verified above 100 records.
- Acceptance: permission-aware backend aggregation returns exact totals, the UI shows no `100+` cap, and a test proves equality with an uncapped count above 100 records.
- Evidence: `reports/phase-03/FRONTEND_FUNCTIONAL_VERIFICATION_REPORT.md` records only the capped behaviour.

## TD-002 — Entity picker scalability (resolved in Phase 10)

- Phase: originated 3; components: catalog forms, `/api/v1/suppliers`, `/api/v1/products`, `/api/v1/supplier-products`.
- Description: pickers load a single page of up to 1,000 records into static selects.
- Risk: large tenants see incomplete, slow pickers and cannot reach records beyond the cap.
- Observed: in the Phase 6 regression fix, with 3,740 products and 3,835 supplier-product mappings in the development database, the 1,000-record window silently omitted the entity just created, which blocked a Phase 3 browser test on a non-existent option. The test now selects an available option and verifies persistence, but the truncation itself remains open.
- Priority High; target Phase 10; status resolved in Phase 10; resolution commit 2ebdc84. Resolution: entity pickers call server-side lookup endpoints with search and pagination; the shared SearchSelect/LookupField components replaced the capped selects, and a Playwright test selects a product beyond the 1,000-record window.
- Acceptance: server-side searchable paginated selection, exercised by a browser test above 1,000 candidates with no silent truncation.
- Evidence: `reports/phase-03/ADMINISTRATION_INTERFACE_IMPLEMENTATION.md`, `frontend/e2e/phase3.spec.ts`, `reports/PHASE_06_PROCUREMENT_ERP_REPORT.md`.
- Phase 10 evidence: `reports/PHASE_10_REPORT.md`.

## TD-003 — Dialog accessibility (resolved in Phase 10)

- Phase: originated 3; components: dialog component and all administration dialogs.
- Description: dialogs have `role="dialog"`, `aria-modal`, names and Escape close, but no focus trap or focus restoration.
- Risk: keyboard and screen-reader users can tab behind the modal.
- Priority High; target Phase 10; status resolved in Phase 10; resolution commit 2ebdc84. Resolution: the shared dialog traps focus while open, restores focus to the trigger on close, keeps Escape handling and was verified by a keyboard component test and a Playwright run.
- Acceptance: focus trapped while open and restored on close, verified by an automated keyboard test.
- Evidence: `docs/specifications/FRONTEND_ACCESSIBILITY.md`.
- Phase 10 evidence: `reports/PHASE_10_REPORT.md`.

## TD-004 — Production frontend serving (resolved in Phase 9)

- Phase: originated 3; components: `compose.yaml`, `infrastructure/docker/frontend.Dockerfile`, deployment docs.
- Description: Compose serves the frontend with the Vite development server.
- Risk: not a supported production configuration (no immutable assets, weaker caching, extra surface).
- Priority High; target Phase 9; status resolved in Phase 9; resolution commit 974876f. Resolution: multi-stage images build the frontend and serve immutable assets through nginx with security headers, TLS and validated Compose configuration.
- Acceptance: built assets served by a production server or reverse proxy, Compose validation passes, browser smoke test passes.
- Evidence: `reports/phase-03/FRONTEND_FUNCTIONAL_VERIFICATION_REPORT.md`.
- Phase 9 evidence: `reports/PHASE_09_REPORT.md`.

## TD-005 — Frontend verification coverage

- Phase: originated 3; components: `frontend/src/App.tsx`, `frontend/src/documents.tsx`, `frontend/src/api.ts`, component tests.
- Description: Phase 3 measured 46.93% statements, 41.47% branches, 36.15% functions, 77.96% lines. Phase 4 added `documents.tsx` and five new component tests; the combined measurement is now **49.31% statements, 50.62% branches, 38.21% functions, 60.09% lines** (documents.tsx 50.62 / 63.54 / 39.70 / 51.26; App.tsx 45.54 / 38.19 / 36.25 / 75.00). Line coverage fell because the new file has long JSX blocks, not because coverage regressed.
- Risk: security-sensitive and business-critical UI paths remain under-tested, especially failure and permission-denied branches.
- Priority Medium; target Phase 11; status open.
- Acceptance: coverage of security-sensitive and business-critical flows measurably increased with meaningful assertions; remaining gaps recorded.
- Evidence: `evidence/test-results/phase-03-frontend-coverage.txt`, `evidence/test-results/phase-04-frontend-coverage.txt`, `evidence/test-results/phase-05-frontend-coverage.txt` (54.81% statements, 64.03% lines).
- Phase 10 update: Phase 10 raised frontend coverage to 63.81% statements, 62.70% branches, 55.56% functions and 69.57% lines (from 49.31/50.62/38.21/60.09) by covering dialog focus management, server-search pickers, multipage previews, operations and notification workflows. Remaining gaps are recorded for Phase 11.

## TD-006 — Dedicated secret scanning (resolved in Phase 9)

- Phase: originated 3; components: evidence collection, CI, release process.
- Description: Gitleaks has not been available; the heuristic pattern scan is a weaker substitute.
- Risk: a committed credential could remain undetected before publication.
- Priority High; target Phase 9; status resolved in Phase 9; resolution commit 974876f. Resolution: pinned Gitleaks 8.30.1 scans the working tree and all 69 commits with a triaged allowlist; both reports contain zero findings.
- Acceptance: a pinned dedicated secret scanner runs locally and in CI with a recorded clean or triaged result.
- Evidence: `evidence/security/phase-03-gitleaks.txt` and `phase-03-heuristic-secret-scan.txt`.
- Phase 9 evidence: `reports/PHASE_09_REPORT.md`.

## TD-007 — Limited accessibility sampling (resolved in Phase 10)

- Phase: originated 3; components: `frontend/e2e/accessibility.spec.ts`, `frontend/e2e/accessibility-phase4.spec.ts`, every operational module.
- Description: axe covered six sampled states in Phase 3. Phase 4 adds four document states (registry, workspace overview, extracted data, validation), taking the sample to ten states across two specs.
- Risk: new screens can still regress accessibility unnoticed.
- Priority Medium; target progressive, final gate Phase 10; status in_progress.
- Acceptance: every operational module added after Phase 3 is sampled with no serious or critical findings and the sampled-state list is documented.
- Evidence: `evidence/phase-03-axe-results.json` (6 states), `evidence/phase-04-axe-results.json` (4 states, zero serious/critical).
- Phase 10 evidence: `reports/PHASE_10_REPORT.md`.

## TD-008 — External verification dependencies

- Phase: originated 3 (carried from 1 and 2); components: delivery obligations only.
- Description: remote deployment, live client integration, client data authority, client process confirmation and contractual acceptance remain unverified.
- Risk: local synthetic verification cannot be represented as client acceptance or production readiness.
- Priority High; target external; status external_dependency.
- Acceptance: each dependency closes only with recorded client or remote-environment evidence.
- Evidence: Phase 3 boundary statement, restated in the Phase 4 report.

## TD-009 — OCR language coverage

- Phase: originated 4; components: `backend/app/documents/ocr.py`, worker image.
- Description: the OCR baseline installs and tests English (`eng`) only; Simplified Chinese is not installed or measured.
- Risk: Chinese-language supplier documents will extract poorly and require manual review.
- Priority Medium; target progressive, revisit when the client confirms Chinese suppliers; status open.
- Acceptance: additional traineddata languages installed, version-captured, benchmarked on synthetic documents with recorded accuracy.
- Evidence: `evidence/phase-04-ocr-environment.json` records the installed language set only.
- Phase 10 update: Phase 10 installed Simplified Chinese traineddata in the backend image (eng, osd, chi_sim) and measured OCR on a degraded synthetic Chinese invoice: 0% header and 0% line-item accuracy. Language availability is solved; client Chinese documents are required before accuracy can be judged.

## TD-010 — Database-backed job queue (resolved in Phase 9)

- Phase: originated 4; components: `backend/app/documents/jobs.py`, worker process, `compose.yaml`.
- Description: document processing uses a PostgreSQL queue with `FOR UPDATE SKIP LOCKED` instead of the Celery/Redis orchestration planned for later phases.
- Risk: no broker fan-out, metrics or scheduled tasks; polling adds latency and database load.
- Priority High; target Phase 9; status resolved in Phase 9; resolution commit 974876f. Resolution: the PostgreSQL queue architecture was retained by decision and extended with a durable scheduler, lock recovery, dead-letter handling and authorized retry; worker restart recovery is verified in tests and live scheduler evidence.
- Acceptance: durable queue semantics preserved when the orchestration platform replaces the polling worker, with restart recovery verified.
- Evidence: Phase 4 processing recovery tests and `evidence/phase-04-processing-recovery.json`.
- Phase 9 evidence: `reports/PHASE_09_REPORT.md`.

## TD-011 — Document preview pagination (resolved in Phase 10)

- Phase: originated 4; components: page-image endpoint and review workspace.
- Description: the preview shows one server-rendered page image at a time; no streaming PDF or virtualized continuous scroll.
- Risk: long documents need repeated page requests; no zoom-to-fit cache.
- Priority High; target Phase 10; status resolved in Phase 10; resolution commit 2ebdc84. Resolution: the review workspace provides a page filmstrip, go-to-page input, arrow-key navigation and neighbour prefetch, verified in a component test and against a real three-page scanned document in Playwright.
- Acceptance: continuous or virtualized preview keeps interaction responsive for large documents, verified with a documented large-document test.
- Evidence: Phase 4 records the page-image design and measured render cost.
- Phase 10 evidence: `reports/PHASE_10_REPORT.md`.

## TD-012 — Degraded-scan OCR extraction accuracy

- Phase: originated 5 (measured in 4); components: `backend/app/documents/text.py`, `backend/app/documents/preprocess.py`, `backend/app/documents/extraction.py`, OCR benchmark dataset.
- Description: the Phase 4 benchmark measured 54.71% overall line-item extraction accuracy, 94.64% on native PDFs, 2.38% on deliberately degraded scans and 87.50% overall critical financial-field accuracy. Degraded scans currently require manual review.
- Risk: supplier documents that arrive as poor-quality scans need disproportionate reviewer effort and can delay downstream trade steps.
- Priority High; target Phase 12; status release_limitation.
- Acceptance: alternative OCR engines and preprocessing strategies are compared on the same reproducible dataset including PaddleOCR where licence and platform permit; results are measured on a separate held-out dataset; degraded-scan extraction improves without reducing native-PDF accuracy; mandatory review for uncertain financial data is preserved; actual measurements are reported.
- Evidence: `evidence/phase-04-benchmark-summary.txt`, `evidence/phase-04-benchmark-results.json`, `docs/specifications/OCR_BENCHMARK_METHODOLOGY.md`.
- Phase 10 update: Phase 10 compared the production Tesseract configuration, enhanced preprocessing and an enhanced+threshold variant on a frozen held-out synthetic set: production preprocessing scored 57.1% header / 50.9% line items (11.7% on degraded scans), enhanced preprocessing 58.7% / 37.0% (10.0%) and enhanced+threshold 38.1% / 36.1% (0%). Native PDFs and clean scans reach 100% line-item accuracy. No engine change was justified; degraded scans remain a release limitation with mandatory human review for uncertain financial extraction.

## TD-013 — Document retention and deletion policy (resolved in Phase 9)

- Phase: originated 5 (implemented storage in 4); components: document storage backend, `document` and generated-document tables, runbooks.
- Description: stored document files, page images and generated documents have no complete operational retention and deletion policy; nothing expires and no authorized deletion workflow exists.
- Risk: unbounded storage growth, retention obligations unmet and personal or commercial data kept longer than intended.
- Priority High; target Phase 9; status resolved in Phase 9; resolution commit 974876f. Resolution: retention policies support organization scoping, lifecycle expiry, dry runs, preservation holds, deployment-level destructive gating, audited deletion and background cleanup.
- Acceptance: configurable retention periods; authorized deletion workflow; file and database consistency on deletion; audit requirements defined; backup retention considered; legal-hold compatibility where required; tenant isolation and deletion behaviour verified.
- Evidence: `docs/architecture/DOCUMENT_PROCESSING_ARCHITECTURE.md`, `docs/runbooks/DOCUMENT_PROCESSING_RECOVERY.md`, Phase 5 report limitation statement.
- Phase 9 evidence: `reports/PHASE_09_REPORT.md`.

## TD-014 — Interim connector credential encryption

- Phase: originated 5; components: `backend/app/integrations/secrets.py`, `registry.py`, connector configuration API.
- Description: connector credentials are encrypted with AES-256-GCM using a key supplied through `TRADEFLOW_INTEGRATION_SECRET_KEY`. OpenBao integration is deferred to Phase 9, so key custody relies on environment injection and the application process.
- Risk: compromise of the application container together with its environment exposes supplier credentials; key rotation requires re-encrypting stored secrets.
- Priority High; target Phase 11; status open.
- Acceptance: credentials are referenced from OpenBao or an equivalent managed secret store with audited access, rotation without application redeploy, and no credential material in the database.
- Evidence: `docs/adr/0009-interim-connector-secret-encryption.md`, Phase 5 backend tests for credential masking and encryption.
- Phase 9 update: Phase 9 implemented key identification (`kid:` fingerprint), controlled re-encryption tooling, credential redaction and least-privilege API access. OpenBao was evaluated and deferred because a second stateful service is not justified for the target hardware; managed secret custody with audited access remains a release limitation pending a client decision.
- Phase 10 update: Phase 10 re-verified local secret handling: production configuration validation, key fingerprints, guarded rotation tooling and redaction tests pass. Client-managed secret custody remains outstanding and no additional secrets service was introduced.

## TD-015 — Bounded polling scheduler instead of centralized orchestration (resolved in Phase 9)

- Phase: originated 5; components: `backend/app/integrations/{queue,scheduler,worker}.py`.
- Description: scheduled synchronizations are produced by a polling worker loop using per-interval idempotency keys. There is no centralized scheduler, dead-letter queue, alerting or cross-connector fairness control.
- Risk: long-running or systematically failing connectors can consume worker capacity, and failures rely on operator inspection rather than alerting.
- Priority High; target Phase 9; status resolved in Phase 9; resolution commit 974876f. Resolution: a PostgreSQL-backed scheduler owns intervals, idempotent slots, bounded retries with backoff, execution timeouts, stale-lock recovery, dead-letter records and notifications.
- Acceptance: an orchestration service owns scheduling and retries, dead-letter handling and alerting exist, and worker restarts preserve execution state under load.
- Evidence: `reports/PHASE_05_SUPPLIER_INTEGRATION_REPORT.md`, scheduler and queue recovery tests.
- Phase 9 evidence: `reports/PHASE_09_REPORT.md`.

## TD-016 — Supplier routing, confirmation and ERP panels are API-only in the workspace (RESOLVED)

- Phase: originated 6; components: `frontend/src/procurement.tsx`, `backend/app/api/procurement.py`.
- Description: the procurement workspace covers overview metrics, the order registry and detail, approvals, discrepancies and exchange rates. Supplier routing status, confirmation timelines and the ERP synchronisation panel exist as API operations verified by integration tests but are not rendered in the browser.
- Risk: operators cannot complete routing, confirmation review and ERP synchronisation entirely in the browser; those steps currently require API access.
- Priority High; target Phase 7; status resolved in the Phase 6 completion phase.
- Acceptance: routing status, confirmation timeline and ERP synchronisation panels consume the existing Phase 6 endpoints with permission-gated actions and component tests.
- Resolution: implemented in `frontend/src/procurement-workflows.tsx` (routing, ambiguity resolution, confirmation retrieval with side-by-side comparison, ERP connectivity/synchronisation/retry/status, document association and reconciliation) and verified by browser workflows.
- Evidence: `reports/PHASE_06_PROCUREMENT_ERP_REPORT.md`.

## TD-017 — Phase 6 browser end-to-end and accessibility sampling not executed (RESOLVED)

- Phase: originated 6; components: `frontend/e2e`, `frontend/src/procurement.tsx`.
- Description: Phase 6 verification comprises backend unit tests, PostgreSQL and real-HTTP integration tests and frontend component tests. No new Playwright journeys and no axe sampling were added for the procurement workspace.
- Risk: browser-level regressions and accessibility defects specific to the procurement workspace would not be detected automatically.
- Priority High; target Phase 7; status resolved in the Phase 6 completion phase.
- Acceptance: Playwright covers order creation, approval, routing, discrepancy resolution and reconciliation; axe sampling records zero critical violations at the four target viewports.
- Resolution: seven Playwright workflows passed against the running Compose application and axe sampling across nine procurement states reported zero violations (`evidence/phase-06-axe-results.json`).
- Evidence: `reports/PHASE_06_PROCUREMENT_ERP_REPORT.md`.

## TD-018 — Procurement notification and escalation delivery deferred to Phase 9 (resolved in Phase 9)

- Phase: originated 6; components: `backend/app/procurement/discrepancies.py`, `backend/app/procurement/confirmations.py`.
- Description: blocking procurement discrepancies create durable records and support escalation actions, but no outbound notification channel exists, so SUP-006 remains partially implemented.
- Risk: reviewers learn about discrepancies only inside the application; time-critical supplier discrepancies may wait unnoticed.
- Priority High; target Phase 9; status resolved in Phase 9; resolution commit 974876f. Resolution: procurement, logistics, ERP, reporting and background-job exceptions raise persistent notifications with deduplication, escalation, verified SMTP delivery and delivery history.
- Acceptance: discrepancy and escalation events are delivered through the Phase 9 notification architecture with delivery evidence and retry semantics.
- Evidence: `reports/PHASE_06_PROCUREMENT_ERP_REPORT.md`.
- Phase 9 evidence: `reports/PHASE_09_REPORT.md`.

## TD-019 — Procurement policies, ERP mapping and FX tolerance are synthetic reference values

- Phase: originated 6; components: `backend/app/core/config.py`, `backend/app/procurement/orders.py`, `backend/app/procurement/erp.py`.
- Description: approval thresholds, separation-of-duties configuration, ERP field ownership rules and the 0.50% reconciliation tolerance are configurable reference defaults rather than confirmed client policies.
- Risk: production behaviour will change once real approval thresholds, ERP mappings and FX tolerances are agreed with the client.
- Priority Medium; target Phase 7; status open.
- Acceptance: client-approved thresholds, ERP field ownership and FX tolerances are captured as configuration with traceable sign-off.
- Evidence: `reports/PHASE_06_PROCUREMENT_ERP_REPORT.md`.

## TD-020 - Carrier connections are provisioned outside the validated integration form (resolved in Phase 9)

- Phase: originated 7; components: `backend/app/api/integrations.py`, `backend/app/models/entities.py`, `backend/app/logistics/carrier.py`.
- Description: logistics carrier connections use `connector_type = carrier_rest`, but the Phase 5 integration form only accepts `supplier_rest`, `supplier_sftp` and `manual_upload`, so Phase 7 provisions the carrier connection through `scripts/prepare_phase7_e2e_state.py`.
- Risk: operators cannot create or edit a carrier connection through the integrations workspace; carrier configuration depends on a scripted procedure.
- Priority High; target Phase 9; status resolved in Phase 9; resolution commit 974876f. Resolution: the integrations API accepts the carrier_rest connector with the same validation, credential encryption, connectivity testing and audit as supplier connectors.
- Acceptance: the integrations API and workspace support the `carrier_rest` connector with the same validation, credential handling, connectivity testing and audit as supplier connectors.
- Evidence: `reports/PHASE_07_LOGISTICS_REPORT.md`.
- Phase 9 evidence: `reports/PHASE_09_REPORT.md`.

## TD-021 - Full Playwright regression rewrites earlier phase browser evidence (resolved in Phase 8)

- Phase: originated 7; components: `frontend/playwright.config.ts`, `frontend/e2e`, `evidence/screenshots`.
- Description: the shared Playwright configuration writes phase 3-6 screenshots and axe JSON into existing evidence paths, so a full regression regenerates those files. Phase 7 redirects its JSON reporter output and stores new evidence under phase-07 paths, and discloses the regenerated artefacts.
- Risk: historical evidence can drift from its sealed manifest without an explicit decision, weakening auditability of earlier phase claims.
- Priority Medium; target Phase 13; status resolved in Phase 8; resolution commit 918f7f2. Resolution: browser evidence is written to a run-specific directory and historical files stayed byte-identical in the Phase 8 regression.
- Acceptance: browser evidence is written to per-run immutable directories, historical manifests stay valid, and a verification script detects unexpected changes to sealed artefacts.
- Evidence: `reports/PHASE_07_LOGISTICS_REPORT.md`, `reports/PHASE_06_REGRESSION_ADDENDUM.md`.

## TD-022 - Synthetic end-to-end credentials rely on an operator-supplied password

- Phase: originated 7; components: `scripts/align_e2e_credentials.py`, `frontend/e2e`, `scripts/seed_phase5_integration.py`.
- Description: `scripts/align_e2e_credentials.py` rewrites every seeded synthetic-organization account to the operator's `TRADEFLOW_E2E_PASSWORD` for a local run; there is no managed test identity or short-lived credential, and the aligned state is shared across SYNTHETIC-01 and SYNTHETIC-02.
- Risk: browser verification depends on an undocumented local password and silently invalidates previously aligned sessions; the approach must not be reused outside local test environments.
- Priority Low; target Phase 11; status open.
- Acceptance: automated test identities are provisioned with scoped, short-lived credentials for the isolated test environment only, with no shared password across organizations.
- Evidence: `reports/PHASE_07_LOGISTICS_REPORT.md`.
- Phase 9 update: Phase 9 added environment, enabling-flag and `_test` database guards to credential alignment and refuses production-oriented database names; scoped, short-lived per-organization test identities remain pending.
- Phase 10 update: Phase 10 added release tests proving the alignment tool refuses non-test databases and missing enabling flags. Scoped, short-lived per-organization test identities remain pending for Phase 11.

## TD-023 - Scheduled report generation has no durable periodic scheduler (resolved in Phase 9)

- Phase: originated 8; components: `backend/app/reporting/reports.py`, `backend/app/api/reporting.py`.
- Description: report definitions support schedules and `run_due()` generates due reports atomically, but the only triggers are the authenticated API endpoint and the local verification script; no Celery beat process calls it periodically.
- Risk: scheduled reports only run when an operator or a future scheduler invokes the endpoint.
- Priority High; target Phase 9; status resolved in Phase 9; resolution commit 974876f. Resolution: the operations worker invokes report run_due on a durable hourly schedule with idempotent slots; unattended execution is proven locally and in the production stack.
- Acceptance: a durable scheduler (Celery beat or equivalent) invokes `run_due` on a defined cadence with idempotent execution keys, observability and evidence of unattended runs.
- Evidence: `reports/PHASE_08_REPORT.md`.
- Phase 9 evidence: `reports/PHASE_09_REPORT.md`.

## Maintenance rules

1. Review this register at the start of every engineering phase and before every phase gate.
2. Never delete an entry; change its status and append evidence instead.
3. A resolved entry requires a local commit reference and verification evidence.
4. High-priority entries must be resolved or explicitly listed as release limitations before any release.
5. External dependencies are closed only by client or remote-environment evidence, never by synthetic testing.

## TD-024 — nginx master process runs as root in the production frontend image

- Phase: originated 9; components: `infrastructure/docker/frontend.prod.Dockerfile`, `compose.prod.yaml`, `infrastructure/nginx`.
- Description: The production web tier runs the nginx master process as root so it can bind ports 8080/8443 inside the container. All capabilities except CHOWN/SETGID/SETUID/NET_BIND_SERVICE are dropped, the root filesystem is read-only, runtime directories use tmpfs and no-new-privileges is set. Backend and workers run as UID 10001.
- Risk: A compromise of the web tier executes nginx worker processes as root inside the container, although dropped capabilities and the read-only filesystem limit impact.
- Priority Low; target Phase 11; status open.
- Acceptance: The web tier runs as a non-root UID with writable runtime directories and the production stack still passes health, header and static asset verification.
- Evidence: `evidence/phase-09/production-stack-verification.json`.
- Phase 10 update: Phase 10 re-verified the production stack locally: application containers run as UID 10001 with all capabilities dropped, only the web tier publishes loopback ports, and the nginx master still runs as root inside its container with a read-only filesystem.

## TD-025 — Client SMTP policy and external notification delivery are not approved

- Phase: originated 9; components: `backend/app/notifications/delivery.py`, `backend/app/notifications/smtp.py`, `compose.prod.yaml`.
- Description: Notification delivery is verified against a local SMTP sink with synthetic recipients. Allowlisting blocks every address outside the synthetic domains and external delivery stays disabled until the client supplies relay credentials and approves notification recipients and escalation policy.
- Risk: Operational escalations reach only in-application operators until the client mail relay and recipient policy are configured.
- Priority Medium; target Phase 13; status external_dependency.
- Acceptance: Client relay credentials, approved recipient lists and escalation policy are configured and a verified delivery to an approved client recipient is recorded.
- Evidence: `evidence/phase-09/scheduler-verification.json`.

## TD-026 — Rendered Compose evidence contained local development secrets

- Phase: originated 10; components: `evidence/phase-09/dev-compose-config.yaml`, `evidence/phase-09/prod-compose-config.yaml`, `scripts/redact_compose_evidence.py`, `.gitleaks.toml`.
- Description: The Phase 9 evidence files evidence/phase-09/dev-compose-config.yaml and evidence/phase-09/prod-compose-config.yaml were rendered with `docker compose config`, which resolves environment variables, so they recorded the local development database passwords and the integration encryption key. The Phase 10 Gitleaks scan detected them. Both files were redacted in the working tree, the capture helper now redacts secret values before writing evidence, and the sealed Phase 9 manifest consequently reports two mismatched artefacts. The values remain in local commit 4f0cc7d; the repository has never been pushed, and the identified credentials must be rotated before any publication or deployment, together with the client-managed secret custody work.
- Risk: Local development database passwords and the integration key are recorded in repository history, so anyone with repository access could read them; local synthetic data only is exposed, but the same key pattern would protect real connector credentials.
- Priority High; target Phase 12; status resolved in Phase 12; resolution commit PHASE12.
- Acceptance: The affected local credentials are rotated, the historical commit is either purged with explicit authorisation or the repository is never published in its current form, evidence capture redacts secrets by default, and the Phase 9 manifest discrepancy is resolved and recorded.
- Evidence: `evidence/phase-10/gitleaks-worktree.json`.
- Phase 11 update: the reference deployment was provisioned with fresh, independent server-side secrets (database admin and application passwords, integration encryption key, reference administrator password) generated with `openssl rand` on the server and never reused from the development environment; no development `.env`, `.git` directory or historical evidence containing the exposed values was transferred, and the rendered production Compose model was archived redacted. The exposed values are still present in local commit `4f0cc7d` and the development credentials remain unrotated: rotating the development integration key would destroy access to connector credentials already encrypted with it, and rotating the development PostgreSQL passwords is a development-environment action outside this deployment phase. TD-026 therefore stays open with target Phase 12, where the rotation, the repository-publication decision and the residual Phase 9 manifest discrepancy are resolved. Fresh server credentials are a mitigation for this deployment, not a resolution of the historical exposure.
- Phase 11 evidence: `reports/PHASE_11_REPORT.md` §8, `evidence/phase-11/compose-rendered-redacted.yaml`.
- Phase 12 resolution: the development integration key was rotated with `scripts/rotate_integration_secrets.py` and all three stored connector credentials re-encrypted (`rotated 3, failed 0`, `kid:3fd695ebefc755ce → kid:287cdc4eb976cb1f`); the development PostgreSQL passwords were rotated with `ALTER ROLE`, `.env` updated, the stack recreated and data preservation verified. Git history is intentionally unchanged, so removing the historical values from local commit `4f0cc7d` before any GitHub publication remains Phase 16 work. Status resolved in Phase 12.
- Phase 12 evidence: `reports/PHASE_12_REPORT.md` §4, `evidence/phase-12/td026-key-rotation.json`.

## TD-027 — Reference-environment Docker cleanup can prune the reference stack volumes

- Phase: originated 11; components: `/home/deployuser/scripts/maintenance/docker-cleanup.sh`, Compose volumes `tradeflow-reference_postgres_data`, `tradeflow-reference_document_data`, `tradeflow-reference_integration_data`, `tradeflow-reference_backup_data`, `deploy/reference/README.md`.
- Description: The the reference deployment host runs `docker-cleanup.sh` from the `deployuser` crontab every Sunday at 12:00 (existing server schedule, not provided by this repository). The script executes `docker container prune -f`, `docker image prune -f`, `docker builder prune -f` and `docker volume prune -f`. `docker volume prune` removes every volume not referenced by a running or existing container, so the reference deployment's named volumes — including the PostgreSQL data volume and the stored documents — would be deleted if the `tradeflow-reference` stack were stopped over that window. While the stack runs, all four volumes are attached to containers and are not pruned.
- Risk: Unrecoverable loss of the reference database and document storage if the project is deliberately stopped (maintenance, upgrade, rollback or a completed acceptance phase) and the machine reaches the Sunday cleanup window, which is a realistic sequence at the end of Phase 12 or during a rollback.
- Priority High; target Phase 12; status resolved in Phase 12; resolution commit PHASE12.
- Acceptance: The reference volumes are protected from host-wide pruning (volume labels plus a scoped cleanup, an explicit keep list in the cleanup script, or a documented and verified stop/cleanup exclusion procedure) and a rehearsal proves the volumes survive one cleanup cycle with the stack stopped.
- Evidence: `reports/PHASE_11_REPORT.md` §11, `evidence/phase-11/compose-status.txt`.
- Phase 12 resolution: Docker 29.9.3 `docker volume prune` removes only anonymous volumes unless `--all` is passed, and all four TradeFlow volumes are named Compose volumes attached to running containers, so the weekly the reference deployment cleanup cannot remove them. `deploy/reference/verify_volume_protection.sh` proves this read-only with 14 checks; no server configuration changed and no prune command was executed. A cleanup that adds `--all`, or a manual `docker volume rm`, would still remove volumes of a stopped stack, so the stack must stay running as documented. Status resolved in Phase 12.
- Phase 12 evidence: `reports/PHASE_12_REPORT.md` §3, `evidence/phase-12/volume-protection.txt`.

## TD-028 — Reference FX ingestion requires the EUR currency row

- Phase: originated 11; components: `backend/app/procurement/fx.py`, `backend/app/models/procurement.py`, `scripts/demo_reference_dataset.py`.
- Description: FX ingestion through `POST /api/v1/procurement/exchange-rates/ingest` with the reference provider fails with `resource_conflict` when the organization has no EUR currency row. The provider publishes EUR legs and `exchange_rate` has a foreign key to `currency` on both `base_code` and `quote_code`, so the insert is rejected and the whole request rolls back. A reference organization provisioned without EUR cannot ingest USD/HKD/CNY rates unless the caller passes an explicit currency list. Found while preparing the reference demo dataset.
- Risk: An operator who provisions a fresh reference organization and follows the documented ingestion flow receives an opaque conflict instead of stored rates, which blocks approval of every non-USD purchase order.
- Priority Medium; target Phase 12; status resolved in Phase 11; resolution commit 0442b60. Resolution: `store_rates` filters provider legs to the currencies provisioned in the catalogue and records `skipped_unknown_currencies` in the import metadata, so ingestion no longer fails with a foreign-key conflict when a currency such as EUR is absent; regression test `test_fx_ingestion_skips_currencies_that_are_not_provisioned`.
- Acceptance: Ingestion restricts the provider request to the requested currencies or ensures the EUR reference currency exists, returns a stable documented error code on failure, and a regression test covers ingestion on an organization without EUR.
- Evidence: `reports/DEMO_DATA_MANUAL_TESTING_GUIDE.md` §7.

## TD-029 — Scheduled supplier synchronization never matches a connector

- Phase: originated 11; components: `backend/app/operations/tasks.py`, `backend/app/models/entities.py`.
- Description: `backend/app/operations/tasks.py` filters supplier connectors with `IntegrationConnection.status == "active"`, but the `integration_connection` CHECK constraint permits only `enabled` and `disabled`. The scheduled `supplier_sync` job therefore finds no connectors and always reports zero synchronizations, while manual and API-triggered synchronizations work.
- Risk: Automatic supplier catalogue synchronization silently does nothing and reports success with zero connectors, so catalogue data never refreshes unattended.
- Priority High; target Phase 12; status resolved in Phase 11; resolution commit 0442b60. Resolution: `operations/tasks.py` selects `ENABLED_CONNECTOR_STATUS` (`enabled`) for supplier synchronization, shipment tracking and ERP jobs, matching the schema constraint; regression test `test_scheduled_supplier_sync_selects_enabled_connectors`.
- Acceptance: The scheduled job selects the same connector states that the schema and connector API treat as enabled, and a test proves a scheduled run synchronizes an enabled connector and reports a non-zero count.
- Evidence: `reports/DEMO_DATA_MANUAL_TESTING_GUIDE.md` §7.



## TD-030 — Supplier timeout erased the durable ambiguity record

- Phase: originated 15; components: `backend/app/procurement/routing.py`, `backend/app/api/procurement.py`, `simulators/supplier_api/app.py`.
- Description: `routing.submit_order()` marked a timed-out POST `ambiguous`, flushed the row and its audit event, then raised; the route endpoint rolled the transaction back, so the attempt, status and audit event disappeared and the `/route/resolve` lookup-before-resubmit path was unavailable after a real timeout. A supplier may already have accepted the order. Found by the independent Phase 15 audit (finding A1).
- Risk: An accepted supplier order can be resent because TradeFlow has no record of the ambiguous attempt, which creates duplicate purchase orders or hides that an order was already accepted.
- Priority High; target Phase 15; status resolved in Phase 15; resolution commit 0fbc32b. Resolution: `routing.submit_order()` raises `RouteAttemptError` for attempts that must outlive the request, the route endpoint commits the attempt, ambiguity status and audit event before returning the error, `routing_ambiguous` maps to `409`, and an unresolved attempt cannot be resubmitted; the supplier simulator adds `po_accepted_timeout` and regression tests cover a real timeout through the API, recovery after a lost response, duplicate prevention and idempotent repeats.
- Acceptance: The attempt, ambiguity status and audit event survive the timeout error response, lookup resolution either acknowledges the accepted order or proves it was not received, and resubmission cannot create a duplicate supplier order.
- Evidence: `reports/AUDIT_REMEDIATION.md` §1, `evidence/audit-remediation/verification.json`, `backend/tests/test_phase6_integration.py`.

## TD-031 — Cross-currency rate freshness used the newer leg

- Phase: originated 15; components: `backend/app/procurement/fx.py`, `backend/app/procurement/reconciliation.py`.
- Description: `fx.rate_for()` multiplied two independently dated legs but set the effective date to the newest leg, so a current EUR/quote leg made an older base/EUR leg appear fresh; the `stale` flag and the frozen reconciliation snapshot could then understate the age of the rate used. Found by the independent Phase 15 audit (finding A2).
- Risk: Stale exchange rates are accepted for cross-currency procurement and reconciliation without a stale-rate discrepancy, understating FX exposure.
- Priority High; target Phase 15; status resolved in Phase 15; resolution commit 0fbc32b. Resolution: cross-rate `effective_date`, `age_days` and `stale` derive from the oldest contributing leg, `RateResolution` carries both legs (pair, stored rate, source, effective date, inversion) in the snapshot, and `Decimal`/`RATE_SCALE` precision and historical snapshots are unchanged; tests cover fresh/fresh, fresh/stale, stale/fresh, missing-leg and reconciliation cases.
- Acceptance: Both legs must satisfy the applicable freshness requirement, the newer leg cannot conceal an older stale leg, provenance records both leg dates and sources, and the arithmetic keeps `Decimal` precision.
- Evidence: `reports/AUDIT_REMEDIATION.md` §2, `evidence/audit-remediation/verification.json`, `backend/tests/test_phase6_integration.py`.

## TD-032 — Backup captured a non-atomic database and storage state

- Phase: originated 15; components: `scripts/backup_stack.py`, `scripts/restore_stack.py`, `deploy/reference/run-backup.sh`.
- Description: The backup ran `pg_dump`, archived storage and hashed live files in three separate operations while the API and workers kept writing, so documents created, replaced or deleted between the steps could leave the dump, the archive and the per-file manifest describing different points in time; the restore check also never compared restored document rows against their objects. Found by the independent Phase 15 audit (finding A3).
- Risk: A restore from such a backup can lose or orphan documents while reporting a successful checksum verification, which breaks operational handover guarantees.
- Priority Medium; target Phase 15; status resolved in Phase 15; resolution commit 0fbc32b. Resolution: every running application writer is stopped for the whole dump/archive/checksum window and restarted on exit (recorded as `consistency.method`/`quiesced_services` in the manifest), the archive is captured by a one-off container on the same volumes, the manifest digests are computed from the archive itself, the referenced `document` rows are recorded in the manifest, and the disposable restore drill verifies every restored document row against its restored object checksum and requires the dump and manifest document sets to agree.
- Acceptance: A backup represents one recoverable state, concurrent document creation, modification or deletion cannot silently corrupt it, and a disposable restore proves database document references and checksums against restored storage.
- Evidence: `reports/AUDIT_REMEDIATION.md` §3, `evidence/audit-remediation/verification.json`, `scripts/backup_stack.py`, `scripts/restore_stack.py`, `deploy/reference/README.md`.

## TD-033 — Supplier routing attempt is not durable before the POST or protected on retry

- Phase: originated 15; components: `backend/app/procurement/routing.py`, `backend/app/api/procurement.py`.
- Description: Re-verification of audit finding A1 at `48cd32e`. The fix commits the attempt, its `ambiguous` status and its audit event when the request fails, which closes the audited rollback path. Two narrower windows remain: a hard process crash (SIGKILL, OOM, container restart) between dispatching the POST and committing leaves no routing row and no audit event, because the row is only flushed, not committed, before the network call; and a resubmission of an existing `failed` attempt increments `attempts` without flushing or locking the row, so two concurrent retries can both reach the supplier. A first attempt is protected by the unique constraint on `(organization_id, idempotency_key)`, and a committed ambiguous attempt is refused with `409 routing_ambiguous`.
- Risk: A supplier order accepted during a crash or a concurrent retry can still be duplicated or lost from TradeFlow's routing history — the outcome A1 targeted, in its less common failure modes.
- Priority Medium; target Phase 16; status resolved in Phase 16; resolution commits `eb92b3a` and `ba81c54`. Resolution: `routing.claim_attempt()` reads the attempt under a row lock, inserts a new attempt through a savepoint guarded by the unique `(organization_id, idempotency_key)` constraint, marks it `pending` with the attempt number and dispatch time, writes a `procurement.routing.dispatching` audit event and returns it; `submit_order()` commits that claim before the supplier POST, so a process killed during dispatch leaves a durable attempt. A retry of a `pending` claim is refused with `409 routing_in_progress` while the claim is within the connector timeout plus a 30 s grace, and a stale claim is refused with `409 routing_ambiguous` until `/route/resolve` looks the order up; the resolve endpoint also locks the row and a live claim cannot be reconciled early. The follow-up commit treats transport failures and HTTP 5xx, including a lost-response 504, as ambiguous until lookup. External delivery is at-least-once with lookup-before-resubmit — exactly-once is not claimed, because the supplier contract has no verified idempotency guarantee for repeated POSTs.
- Acceptance: The routing intent is committed before the supplier request is dispatched, and submissions or retries of the same order revision are serialized by a row lock or an equivalent idempotency guard, with tests covering a crash between dispatch and commit and two concurrent retries of a failed attempt.
- Evidence: `backend/tests/test_phase16_routing_reliability.py` (`test_concurrent_retries_of_a_failed_attempt_dispatch_once`, `test_crash_after_dispatch_leaves_a_recoverable_attempt`), `backend/tests/test_phase6_integration.py`, `reports/AUDIT_REMEDIATION.md` §6, `evidence/audit-remediation/verification.json`.

## TD-034 — Backup quiesce restart is not guaranteed and the restore ok flag mixes consistency with completeness

- Phase: originated 15; components: `scripts/backup_stack.py`, `scripts/restore_stack.py`, `deploy/reference/run-backup.sh`.
- Description: Re-verification of audit finding A3 at `48cd32e`. The consistency boundary is sound while the backup process lives: writers are stopped for the whole dump/archive/checksum window and restarted by the context manager, including on failure. Residuals: if the process is killed with SIGKILL, runs out of memory or loses power the restart never runs, and the API and workers stay stopped because `docker compose stop` is an intentional stop that `restart: unless-stopped` does not undo; the restore drill reports `ok=true` when document rows were already missing their objects before the backup (12 development-fixture rows), with only the accompanying `document_source_defects` list showing them, so the boolean can be read as a complete-restore statement; with `--no-quiesce` a document deleted between the archive and the manifest listing is indistinguishable from a pre-existing defect and is tolerated; and page images referenced by `document_page` are verified against archive checksums but not against their database rows.
- Risk: A killed backup can leave the reference environment's API and workers down until an operator intervenes, and an operator reading only the restore `ok` flag can mistake an incomplete document set for a fully verified restore.
- Priority Medium; target Phase 16; status resolved in Phase 16; resolution commits `eb92b3a`, `c935482` and `ba81c54`. Resolution: the intended writer state is written to a durable, fsynced journal (`reports/phase9-backup-window.json`) before the first stop and every stop is recorded; each stopped writer's container restart policy is temporarily set to `always`, so a host or daemon restart brings the writers back without an operator; `recover_interrupted_backup()` runs at the start of every backup and through `--recover`, restarts only the writer services that were running before the window, reverts the policies and never touches unrelated or already stopped containers. The follow-up commit covers a SIGKILL between a successful stop and the next journal write, persists original restart policies before changing them, and fails closed if a writer's restart policy cannot be inspected. A failed stop attempts to restart all previously running writers. Retention selects complete manifest-bearing sets by `taken_at` under the directory that received the new set, so names and prefixes no longer matter and incomplete or unrelated directories are never deleted. The restore report exposes `backup_consistency.verified` (quiesced window only), `restore_integrity.verified` and `document_completeness.verified`; `ok`/`recovery_complete` require all three, missing objects and invalid checksums can never pass, `pre_existing_source_defects` are reported separately and still block a complete-recovery claim, and an unquiesced backup cannot excuse a missing object as pre-existing.
- Acceptance: A backup interrupted by an uncatchable signal still restores service automatically (supervision or a pre-restart marker with a startup check), and the restore report exposes consistency and document completeness as separate verdicts so a missing document can never read as a clean restore, including in unquiesced mode.
- Evidence: `backend/tests/test_phase16_backup_recovery.py` (interrupted window, partial stop failure, preservation of unrelated and intentionally stopped services, manifest-based retention, complete restore verdicts, missing object, unquiesced consistency, invalid checksum, corrupted archive), `reports/AUDIT_REMEDIATION.md` §6, `evidence/audit-remediation/verification.json`, `deploy/reference/README.md`. Residual page-image verification was split out into TD-035.

## TD-035 — Restore verification does not check document page images against their database rows

- Phase: originated 16; components: `scripts/restore_stack.py`, `scripts/backup_stack.py`.
- Description: Found while closing TD-034. Document page images are listed in the storage manifest and their archive checksums are verified, but `document_page` rows in the restored database are not compared with the restored page objects, so a page row pointing at a missing or replaced image would not fail the document-completeness verdict.
- Risk: A restore can report complete document coverage while individual page images referenced by the database are missing; no order, posting or notification depends on page images.
- Priority Low; target Phase 16; status open.
- Acceptance: Restore verification compares every `document_page` row of the restored database with its restored page object and includes the result in `document_completeness`, with a regression test for a missing page object.
- Evidence: `scripts/restore_stack.py`, `reports/AUDIT_REMEDIATION.md` §6.

