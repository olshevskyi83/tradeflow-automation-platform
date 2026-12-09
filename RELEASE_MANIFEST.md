# Release manifest — TradeFlow Automation Platform v1.0.0 (reference implementation)

Sanitized publication manifest. Contains no credentials, no host addresses and no client identifiers.

## Revisions

| Item | Value |
|---|---|
| Source repository | `tradeflow-automation-platform` (private local development repository) |
| Source revision | `2ea91de8768a7d46b56de944352f6f48e06d94c5` (`main`, audited release baseline `2ea91de`) |
| Publication directory | `/Users/mar3k/Projects/tradeflow-automation-platform-release` |
| Publication snapshot | one root commit with no parent; source history was not copied |
| Publication snapshot revision | recorded in the annotated tag `v1.0.0` and in the release record published with it — a commit cannot contain its own object identifier |
| Source repository state after publication | unchanged: working tree clean, `HEAD` = `2ea91de8768a7d46b56de944352f6f48e06d94c5`, no rewrite, no push |
| Snapshot commit identity | repository-local `TradeFlow Release <release@tradeflow.invalid>` — a neutral release identity, so no personal e-mail address is published in commit metadata |
| Snapshot size | 523 files (521 copied from the source revision, plus `RELEASE_NOTES.md` and this manifest), 32 MB |

Timestamps below are real UTC collection times of the recorded commands; no historical engineering
dates are asserted here.

## Included (521 files copied from the source revision, plus two release documents)

| Area | Files | Notes |
|---|---|---|
| `backend/app` | 115 | FastAPI modular monolith: documents, procurement, logistics, integrations, security, reporting |
| `backend/migrations` | 12 | Alembic environment and revisions `0001`–`0009` |
| `backend/tests` | 32 | pytest suites |
| `frontend` | 50 | React 19 + TypeScript workspace, Vitest config, Playwright/e2e suites, lockfile |
| `simulators` | 13 | Supplier REST, ERP, carrier, SFTP and SMTP sink simulators |
| `connectors` | 4 | Supplier REST/SFTP, ERP and carrier adapters |
| `tests` | 4 | Cross-component e2e, integration, performance and security suites |
| `infrastructure` | 12 | Dockerfiles, nginx, PostgreSQL init, OpenBao/Grafana/Prometheus notes |
| `deploy/reference` | 9 | Reference-environment overlay and operational scripts (sanitized; the original host-specific directory name was replaced) |
| `datasets/synthetic` | 82 | Synthetic documents, fixtures and ground truth |
| `docs` | 161 | ADRs, architecture, reference business analysis, specifications (incl. debt register), runbooks |
| `scripts` | 7 | `backup_stack.py`, `restore_stack.py`, `rotate_integration_secrets.py`, `demo_reference_dataset.py`, `align_e2e_credentials.py`, `redact_compose_evidence.py`, `validate_debt_register.py` |
| Root configuration and release documents | 19 | Compose files, `pyproject.toml`, `uv.lock`, `alembic.ini`, `Makefile`, `README.md`, `NOTICE.md`, `RELEASE_NOTES.md`, `SECURITY.md`, `CONTRIBUTING.md`, `.env.example`, `.gitignore`, `.gitleaks.toml`, `.pre-commit-config.yaml`, `.editorconfig`, `.gitattributes`, `.dockerignore`, `.github/workflows/ci.yml` |

## Excluded (1,213 tracked files, plus all untracked local artefacts)

| Excluded item | Count / detail |
|---|---|
| Verification evidence archive (`evidence/`) | 947 files — historical evidence, screenshots, API samples, database dumps, deployment and benchmark logs |
| Internal engineering reports (`reports/`) | 118 files — phase reports, recovery checkpoints, audit report, evidence index, generated PDFs |
| Phase-specific capture/report scripts (`scripts/`) | 111 files — evidence capture, PDF rendering, manifest builders and debt-recording helpers tied to the internal archive |
| Rendered architecture PDFs (`docs/architecture`) | 7 files — diagram renders only; SVG sources are included |
| Internal engineering process file | `AGENTS.md` |
| Development changelog | `CHANGELOG.md` — contains private deployment specifics; superseded by `RELEASE_NOTES.md` |
| PDF/diagram tooling (`tools/`) | 4 files — build tooling for the non-published PDF reports |
| Stale placeholder | `workers/README.md` — still claims the directory is reserved for a later phase, which contradicts the implemented worker processes |
| Git history | not copied; a single fresh snapshot commit was created |
| Local environment and secrets | `.env`, `.env.*` (except the placeholder `.env.example`), `.venv/`, caches, `backups/`, TLS material, private keys, database dumps |
| Binary and archive formats | no `.pem`, `.key`, `.crt`, `.p12`, `.pfx`, `.sql`, `.dump`, `.bak`, `.zip`, `.tar`, `.gz`, `.db` or `.sqlite` file is present |
| Client and commercial material | agreements, invoices, effort logs and client-confidential documents are not published |

## Sanitisation applied to the publication copy only

The source repository was not modified. Text replacements were applied to 19 files (99 token
replacements) covering documentation, Compose overlays and the retained operational scripts:

| Category | Treatment in the publication copy |
|---|---|
| Client organisation name | replaced with "the client organization" / "CLIENT" |
| Contractor personal name and contract reference | replaced with "the contractor" / removed |
| Private deployment host name, host alias and SSH alias | replaced with `<deploy-host>` |
| Private deployment directory naming | the original host-specific `deploy/<host>/` directory renamed to `deploy/reference/`; Compose project and volume names kept as `tradeflow-reference` |
| User account in server paths | replaced with `deployuser` |
| Environment-verification wording | "server acceptance" reworded to "reference-environment verification"; no client-acceptance claim is made |
| `.gitleaks.toml` allowlist | trimmed to paths and non-secret identifiers that exist in this snapshot |
| `README.md`, `NOTICE.md`, `RELEASE_NOTES.md` | written for publication: no commercial terms, no client name, no license grant, no copyright assignment |

All other synthetic identifiers (`.invalid` mailboxes, `example.com` addresses, loopback addresses and
synthetic organisation keys) were left unchanged because they are fictional test data.

## Publication security gate

Tooling: Gitleaks 8.30.1 (`/opt/homebrew/bin/gitleaks`), configuration `.gitleaks.toml` (default rules
plus a narrow allowlist of non-secret identifiers).

| Gate | Command | Collected (UTC) | Result |
|---|---|---|---|
| File inventory | `find . -type f` plus a targeted name scan for keys, certificates, archives, databases, `.env` and logs | 2026-12-09 | 523 files, 32 MB; no key, certificate, archive, database, `.env` or log file present |
| Identifier scan | targeted case-insensitive grep for the client organisation name, contractor name, contract reference, deployment host and host alias, plus IPv4 and e-mail extraction (patterns omitted here so the identifiers are not re-introduced) | 2026-12-09 | no client, contractor, host or private infrastructure identifier; all e-mail addresses are `.invalid` or `example.com` test data; no non-loopback IP address |
| Directory scan | `gitleaks dir . --config .gitleaks.toml --redact --report-format json` | 2026-12-09 | **0 findings** (3.32 MB scanned) |
| History scan | `gitleaks git . --config .gitleaks.toml --redact --report-format json` on the new snapshot commit | 2026-12-09 | **0 findings** (1 commit, 9.37 MB scanned) |

Both scans were repeated after this file and the final file set were in place. Exact per-run UTC
timestamps and the raw JSON reports (empty finding sets) are held in the private publication gate record
outside this repository, because a commit cannot contain the result of scanning itself.

The directory and history scans were repeated after this file and the final file set were in place. No
secret value was printed during the gate: all scans ran with `--redact` and produced no finding.

## Known publication limitations

- Some retained documents still reference internal report, evidence or PDF paths that exist only in the
  private archive; those links do not resolve in this snapshot.
- The snapshot is a single commit, so line-level provenance from the development history is not available
  here; provenance is asserted by the source revision above.
- No application code was changed for this publication and no test suite was re-run for the snapshot.
  Verification results with their applicable source revisions are in
  [README.md](README.md#verified-test-results) and [RELEASE_NOTES.md](RELEASE_NOTES.md).
- This manifest records design, implementation and local verification only. Remote verification on
  GitHub, live integrations and client acceptance are outside its scope and are not claimed.

