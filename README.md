# TradeFlow Automation Platform v1.0.0 — Reference Implementation

Private, proprietary reference implementation of a cross-border trade administration platform. It
ingests supplier commercial documents, extracts and validates their data, runs purchase-order
procurement with approvals and supplier routing, keeps supplier catalogues and price/lead-time history
current, tracks shipments and raises operational alerts, and reports procurement, shipment and
management metrics.

**Status boundary.** This release is a *reference implementation*. It is not production certified,
it has never been connected to a live supplier, ERP, carrier, FX provider or mail relay, no client
data has been processed, and no client acceptance has taken place. Everything described below is
either verified locally against synthetic data and isolated simulators, or observed on a private,
self-hosted reference environment, as stated per item.

No software license is granted by this repository and no copyright assignment is made here; see
[NOTICE.md](NOTICE.md).

## Contents

- [Implemented functionality](#implemented-functionality)
- [Architecture and technology stack](#architecture-and-technology-stack)
- [Installation](#installation)
- [Deployment](#deployment)
- [Synthetic integration simulators](#synthetic-integration-simulators)
- [Verified test results](#verified-test-results)
- [Known operational limitations](#known-operational-limitations)
- [External integration and acceptance boundaries](#external-integration-and-acceptance-boundaries)
- [Documentation map](#documentation-map)

## Implemented functionality

| Module | Capability |
|---|---|
| Trade process analysis (BPA-001…010) | Reference operating model: as-is/to-be process models, actors and RACI, business rules, state transitions, integration specification, automation blueprint. Reference design, not a client process audit. |
| Document processing (DOC-001…013) | PDF/PNG/JPEG/TIFF/XLSX/CSV ingestion with signature and size validation; native PDF text plus Tesseract OCR with preprocessing; three supplier parser profiles with per-field provenance; validation rules for HS code, SKU, quantity, price and financial reconciliation; manual review, revalidation and audited approval; commercial invoice and packing-list generation (PDF/JSON/CSV/XLSX, SHA-256). |
| Supplier integration, procurement, ERP, FX (SUP-001…006, PRC-001…003, ERP-001…002, FX-001…003) | REST and SFTP connectors with bounded retry, known-hosts enforcement and checksums; catalogue, price-revision and lead-time staging with reconciliation and discrepancy alerts; purchase request/order workflow with approval policies, twelve states and thirty-three transitions; idempotent supplier routing with rejection and lost-response recovery; ERP export with external-identifier mapping; multi-currency reconciliation (USD, HKD, CNY) with frozen rate snapshots, reference and ECB rate ingestion, rounding and stale-rate detection. |
| Logistics and reporting (SHP-001…007, RPT-001…003) | Ocean and air tracking through a carrier adapter with milestone normalisation; customs-hold, delay and ETA-change detection; deduplicated alerts with bounded escalation; weekly procurement and shipment summaries; management dashboard with defined KPIs, period comparison, drill-down and exports. Carrier tracking is pull-based; no webhook endpoint exists. |
| Operations and security (ORC-001…004, SEC-001…003, OBS-001, OPS-001…003) | Three worker roles (document, integration, operations/scheduler) with retry policies, dead-letter handling and idempotent job keys; permission-based RBAC with six roles and organisation-scoped tenancy; connector credentials encrypted at rest; session authentication with CSRF protection; health, readiness and operational metrics; runbooks for local setup, migration, bootstrap, backup and restore. |

## Architecture and technology stack

| Layer | Technology |
|---|---|
| Backend | Python 3.12+, FastAPI, Pydantic, SQLAlchemy 2, Alembic (migrations `0001`–`0009`), Ruff, pytest — 159 API paths / 184 operations under `/api/v1` |
| Data | PostgreSQL 17 with `NUMERIC` money and exchange rates, UTC timestamps, organisation-scoped tenancy; document object storage volume |
| Jobs | PostgreSQL-backed queue with three worker processes, retry policy, dead-letter state, durable idempotency keys and scheduled jobs |
| Frontend | React 19, strict TypeScript, Vite, custom CSS design system, Vitest, Playwright with axe |
| Documents | Native PDF text extraction, Tesseract OCR, reportlab/pypdf generation, SHA-256 checksums |
| Integrations | Supplier REST/SFTP adapters, ERP adapter, carrier adapter, FX providers (reference and ECB), all exercised against isolated simulators |
| Runtime | Docker Compose, nginx TLS front end, non-root service users, loopback-only port publishing |
| Quality gates | Ruff, pytest, Vitest, ESLint, `tsc`, Playwright, axe, pip-audit / `npm audit`, Gitleaks |

The platform is a modular monolith. Domain code lives under
`backend/app/{documents,procurement,logistics,integrations,security,reporting}` with one service
interface per domain; the frontend consumes only `/api/v1`.

## Installation

Local development (Python 3.12–3.14 and Node 24+):

```sh
python3 -m venv .venv
.venv/bin/pip install -e '.[dev]'
cp .env.example .env          # fill in local, non-production values
.venv/bin/uvicorn backend.app.main:app --host 127.0.0.1 --port 3021
```

In a second terminal:

```sh
cd frontend
npm ci
npm run dev
```

The workspace is served at `http://localhost:3020`; health endpoints are
`http://localhost:3021/health/live` and `/health/ready` (versioned aliases under `/api/v1/health/*`).

Checks: `make backend-test backend-lint frontend-check compose-check`.

Container alternative: `docker compose up --build`. Ports bind to localhost only. This configuration is
for local and test use, not for production.

Database schema changes are applied with Alembic (`alembic upgrade head`; see
[docs/runbooks/DATABASE_MIGRATION_RUNBOOK.md](docs/runbooks/DATABASE_MIGRATION_RUNBOOK.md)).

## Deployment

`compose.prod.yaml` (production-oriented stack) and `compose.prod.tls.yaml` (loopback TLS front end) are
the deployment definitions. `deploy/reference/` holds the reference-environment overlay, helper scripts
and operational notes. Deployment-specific values were replaced with placeholders in this publication
copy:

- the deployment host is written as `<deploy-host>`; substitute your own SSH host alias or inventory name;
- the deployment root is `$HOME/tradeflow-reference` and is overridable with `TRADEFLOW_DEPLOY_ROOT`;
- all credentials are generated on the target host by `deploy/reference/provision-secrets.sh` (`openssl
  rand`, mode 0600, never committed or printed) or injected from an approved secret store;
- the reference TLS listener publishes `127.0.0.1:8443` only, with a self-signed certificate, and is
  reached through an SSH tunnel. Database, backend and worker ports are not published.

A managed secret custodian (OpenBao) is **not** deployed in this release; connector credential encryption
is application-managed (TD-014). See [SECURITY.md](SECURITY.md) and
[docs/architecture/DEPLOYMENT_ARCHITECTURE.md](docs/architecture/DEPLOYMENT_ARCHITECTURE.md).

## Synthetic integration simulators

`simulators/` contains isolated reference systems used by the integration tests and the demo dataset:

| Simulator | Purpose |
|---|---|
| `supplier_api` | Supplier catalogue, price and lead-time REST endpoints, order submission and failure scenarios (rejection, lost response, timeout) |
| `erp_api` | Purchase-order export target with external-identifier mapping and conflict responses |
| `carrier_api` | Shipment tracking events and milestone histories |
| `sftp_server` | Supplier catalogue SFTP drop with host-key enforcement |
| `smtp_sink` | Local mail sink for notification delivery tests |

They run as Compose services on an internal Docker network with no published host ports and use synthetic
tokens supplied through environment variables (`TRADEFLOW_SIM_*` in `.env.example`). They are test doubles
only: passing against a simulator is not evidence of live integration. See
[simulators/README.md](simulators/README.md) and
[docs/adr/0010-reference-integration-simulators.md](docs/adr/0010-reference-integration-simulators.md).

## Verified test results

These results were recorded in the source repository's evidence archive, which is **not** part of this
publication copy. They were not re-run for this snapshot; the application code in this snapshot is
unchanged from the recorded source revision.

| Suite | Result | Source revision / record |
|---|---|---|
| Backend (`pytest backend/tests -q`) | 251 passed, 20 warnings | `ba81c54` (reliability fixes after the independent audit) |
| Backend targeted suites (routing, backup recovery, phase 6/7/9) | 35 passed | `ba81c54` |
| Debt register validation (`scripts/validate_debt_register.py`) | passed, 34 entries | `ba81c54` |
| Frontend unit (`vitest run`) | 59 passed in 10 files | Phase 12 verification, report committed at `3b37d43` |
| Frontend static checks | ESLint clean, `tsc --noEmit` clean, production build succeeds | Phase 12 verification, `3b37d43` |
| Browser regression (Playwright, disposable stack, fresh database) | 47 passed, 1 skipped, 0 failed | Phase 12 verification, `3b37d43` |
| Accessibility (axe) | zero violations in the final recorded run | Phase 12 verification, `3b37d43` |
| OCR / extraction benchmark (67 synthetic documents) | 63 processed; classification 90.48%, critical-field 87.5%, exact-field 66.12%, line-item 54.71%, p95 883 ms | Phase 4 evidence |
| Migrations | forward upgrade to `0009_notification_rules` and downgrade roundtrip verified | Phase 6 / Phase 11 records |
| Reference environment (private host) | recorded observations: containers healthy, schema at head, health/readiness 200, scheduler and escalation runs, an injected `SIGKILL` backup-recovery drill (four writers recovered, restart policies reverted) and a disposable restore with 19/19 documents and `ok=true` | remediation records at `0fbc32c` and `ba81c54`; the operator's recorded observations on a single private host, not independently reproduced results and not client acceptance |

The published snapshot is the audited source revision `2ea91de` (`docs`-only commits after `ba81c54`) with
deployment-specific identifiers replaced. The publication gate checks are recorded in
[RELEASE_MANIFEST.md](RELEASE_MANIFEST.md).

## Known operational limitations

- **OCR accuracy (TD-012, retained release limitation).** On degraded scans the recorded benchmark gives
  66.12% exact-field and 87.5% critical-field accuracy with 100% review routing. Low-quality scans require
  human review; no production accuracy is claimed.
- **Secret custody (TD-014).** Connector credentials are encrypted with an application-managed key; a
  managed custodian (OpenBao) is not deployed.
- **Backup and restore.** A failed Docker restart-policy restoration is recorded as a warning and
  `--recover` will not retry it; the restore checker verifies database rows and listed document-file hashes
  but does not compare the whole storage archive against `artifacts.storage.sha256`; per-document page-image
  rows are not verified (TD-035). Operators must inspect journal warnings and verify the archive digest
  independently. Restore was rehearsed once, not continuously.
- **Single reference environment.** One private host, self-signed TLS, loopback-only access. No
  high-availability, autoscaling, capacity or long-duration load claim is made.
- **Synthetic reference values.** Approval thresholds, ERP field mapping and FX tolerance are synthetic
  reference values (TD-019); frontend verification coverage across the whole surface is partial (TD-005);
  OCR is English-only (TD-009); the nginx master process runs as root inside the frontend container
  (TD-024); end-to-end credentials rely on an operator-supplied password (TD-022).
- **Carrier webhooks.** Tracking is pull-based; no push endpoint exists (SHP-003).

The authoritative register, with status and evidence for every entry, is
[docs/specifications/TECHNICAL_DEBT_REGISTER.md](docs/specifications/TECHNICAL_DEBT_REGISTER.md).

## External integration and acceptance boundaries

- No live supplier, ERP, carrier, FX or SMTP integration exists. All integrations were exercised against the
  simulators in `simulators/`; live connectors require client-side endpoints, credentials, network access
  and provider agreements (TD-008).
- No client data has been processed. All data in this repository is synthetic (`datasets/synthetic/`).
- No client acceptance, user acceptance testing, sign-off or production certification has occurred. The
  private reference-environment records in the source archive are the contractor's own environment checks.
- The trade process analysis in `docs/business-analysis/` is a reference operating model; client process
  confirmation remains outstanding.
- Client SMTP policy and external notification delivery approval remain outstanding (TD-025).
- Commercial and effort-allocation questions are held outside this repository.

## Documentation map

| Area | Location |
|---|---|
| Architecture and design decisions | [docs/architecture/](docs/architecture/), [docs/adr/](docs/adr/) |
| Requirements, acceptance criteria, traceability | [docs/specifications/](docs/specifications/) |
| Business analysis and reference operating model | [docs/business-analysis/](docs/business-analysis/) |
| Operational runbooks | [docs/runbooks/](docs/runbooks/) |
| Technical debt register | [docs/specifications/TECHNICAL_DEBT_REGISTER.md](docs/specifications/TECHNICAL_DEBT_REGISTER.md) |
| Release notes and manifest | [RELEASE_NOTES.md](RELEASE_NOTES.md), [RELEASE_MANIFEST.md](RELEASE_MANIFEST.md) |
| Contribution and security policy | [CONTRIBUTING.md](CONTRIBUTING.md), [SECURITY.md](SECURITY.md) |

Internal engineering reports, phase evidence, screenshots, generated PDFs and commercial documents are
intentionally not part of this publication copy; they are retained in a private archive. Some documents
still reference those internal paths, so a few links resolve only in the private archive.


