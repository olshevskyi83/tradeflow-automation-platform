# Release notes — TradeFlow Automation Platform v1.0.0

**Release name:** TradeFlow Automation Platform v1.0.0 — Reference Implementation
**Release type:** private, proprietary reference implementation (first labelled release)
**Snapshot source revision:** `2ea91de8768a7d46b56de944352f6f48e06d94c5` (source repository `main`)
**Publication snapshot:** single root commit in this repository; no development history was copied
**Contents manifest and gate results:** [RELEASE_MANIFEST.md](RELEASE_MANIFEST.md)

## What this release is

A complete, self-contained snapshot of the TradeFlow automation platform as verified at the end of
internal engineering Phase 16, prepared for a private GitHub publication after a sanitisation and secret
scanning gate. The application code is unchanged from the source revision; only deployment-specific
identifiers and non-published artefacts were removed or replaced.

This is a reference implementation: it is not production certified, no live third-party system was
integrated, no client data was processed and no client acceptance occurred.

## Included

- Backend: FastAPI modular monolith (documents, procurement, logistics, integrations, security,
  reporting) with 159 API paths / 184 operations under `/api/v1`.
- Database migrations: Alembic chain `0001`–`0009` (`0009_notification_rules` at head).
- Frontend: React 19 + strict TypeScript + Vite workspace, Vitest unit tests and Playwright/axe suites.
- Three worker processes on a PostgreSQL-backed queue with retry, dead-letter and idempotent job keys.
- Connector adapters for supplier REST/SFTP, ERP, carrier and FX providers.
- Isolated synthetic simulators (supplier REST, ERP, carrier, SFTP, SMTP sink).
- Docker Compose definitions: local stack, production-oriented stack with loopback TLS, and the
  reference-environment overlay (`deploy/reference/`, host-specific values replaced with placeholders).
- Operational scripts: stack backup, restore verification, connector-secret rotation, demo dataset
  seeding, compose evidence redaction and debt-register validation.
- Automated tests: backend pytest suites, cross-component suites, frontend unit and browser suites.
- Documentation: architecture and ADRs, specifications (requirements, acceptance criteria, data
  dictionary, integration contracts, traceability, debt register), business analysis and runbooks.
- Sanitised `NOTICE.md`, `SECURITY.md`, `CONTRIBUTING.md`, `.env.example`, `.gitleaks.toml`.

## Excluded from this release

- Git history of the source repository (single fresh snapshot commit instead).
- Verification evidence archive (947 files), internal phase reports and generated PDFs.
- All credentials, local `.env*` files, TLS material, private keys, database dumps and backups.
- Client-confidential and commercial material (agreements, invoices, effort records).
- Private infrastructure identifiers, host names, SSH access details and operational logs.
- Build caches, virtual environments and dependency directories.

These remain in a private local archive. Because of that, a few cross-references inside the retained
documentation point to internal report or evidence paths that exist only in that archive.

## Verification status at this release

| Check | Result |
|---|---|
| Backend test suite | 251 passed, 20 warnings at `ba81c54` |
| Targeted reliability suites | 35 passed at `ba81c54` |
| Frontend unit tests | 59 passed in 10 files (Phase 12 verification, report at `3b37d43`) |
| Browser regression | 47 passed, 1 skipped, 0 failed on a disposable stack (`3b37d43`) |
| Accessibility (axe) | zero violations in the final recorded run (`3b37d43`) |
| OCR benchmark | 67 synthetic documents: classification 90.48%, critical-field 87.5%, exact-field 66.12%, p95 883 ms |
| Migrations | upgrade to head and downgrade roundtrip verified |
| Publication secret scan | zero findings in the working tree and in the snapshot history (see manifest) |

No regression suite was re-executed for this snapshot; the numbers above are the recorded results from
the source revision family, and the application code is byte-identical to it. Details, scope and
applicable revisions are in [README.md](README.md#verified-test-results).

## Known limitations

Retained release limitation: degraded-scan OCR accuracy (TD-012) — 66.12% exact-field on the benchmark,
so low-quality scans require human review. Open items: application-managed connector-credential
encryption instead of a managed custodian (TD-014), partial frontend verification coverage (TD-005),
English-only OCR (TD-009), synthetic approval/ERP/FX policy values (TD-019), root nginx master in the
frontend image (TD-024), operator-supplied end-to-end credentials (TD-022), pull-only carrier tracking,
and the documented backup/restore recovery edges (failed restart-policy restoration not retried by
`--recover`; storage archive digest not compared by the restore checker; page-image rows unverified).
The full register is [docs/specifications/TECHNICAL_DEBT_REGISTER.md](docs/specifications/TECHNICAL_DEBT_REGISTER.md).

## Boundaries

No production certification, capacity guarantee or service-level commitment is made. No live supplier,
ERP, carrier, FX or SMTP integration exists; every integration was exercised against simulators. Client
acceptance, client process confirmation for Module 1, client SMTP policy approval and client data
processing remain outstanding and are not claimed.

## Licensing

Private and proprietary. No license is granted by this repository and no copyright assignment is made;
see [NOTICE.md](NOTICE.md). Third-party components remain under their own licenses.
