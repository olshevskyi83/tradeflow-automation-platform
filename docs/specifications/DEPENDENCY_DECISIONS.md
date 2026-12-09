# Dependency and platform review — Phase 0

The Phase 0 runtime was installed on macOS Apple Silicon with Python 3.14.6 and Node 26.14.0, and built in Linux ARM64 containers. Ubuntu x86_64 production and the full planned stack remain unverified. Direct runtime versions in `pyproject.toml` and the npm lockfile are the chosen Phase 0 baseline. License names below are project license families, not a legal opinion; preserve full notices from installed distributions.

| Technology | Phase 0 / later | License family | Compatibility and resource decision |
|---|---|---|---|
| FastAPI 0.165.2, Uvicorn 0.38.0 | Installed | MIT, BSD-3-Clause | Python 3.14 and Linux ARM64 build verified; light API process |
| Pydantic Settings 2.14.2, Python JSON Logger 4.0.0 | Installed | MIT, BSD-2-Clause | Patched Settings release selected after local advisory scan |
| React 19.3.1, Vite 8.4.1, TypeScript | Installed | MIT, MIT, Apache-2.0 | Node 26 and Linux ARM64 build verified; static shell |
| PostgreSQL, SQLAlchemy, Alembic | Planned | PostgreSQL, MIT, MIT | Ubuntu x86_64/Apple Silicon images and migration behavior to verify; reserve RAM/disk for indexes and backups |
| Redis, Celery | Planned | BSD-3-Clause, BSD-3-Clause | Separate bounded workers; queue memory and retry volume to size |
| Tesseract, PyMuPDF, openpyxl | Planned | Apache-2.0, AGPL/commercial, MIT | CPU baseline; PyMuPDF licensing requires legal/commercial decision before redistribution; benchmark OCR memory and accuracy |
| PaddleOCR | Optional | Apache-2.0 | GPU stack and GTX 1650 4 GB viability must be verified separately |
| Paramiko, HTTPX, ReportLab | Planned | LGPL-2.1, BSD-3-Clause, BSD-style | Review Paramiko transitive notices and ReportLab PDF fonts; network and PDF limits to measure |
| MinIO, OpenBao | Planned | AGPL-3.0, MPL-2.0 | Legal review for distribution/network service obligations; allocate object storage and secret backup/unseal process |
| Prometheus, Grafana | Planned | Apache-2.0, AGPL-3.0 | Limit metrics retention and dashboard memory on 32 GB host |
| Docker Compose, GitHub Actions | Planned/Compose verified | Apache-2.0, platform service | Local Compose validated; remote Ubuntu deployment and CI execution pending |
| Tailwind CSS, shadcn/ui, Playwright | Planned | MIT, MIT, Apache-2.0 | Add only with UI/E2E scope; browser binaries and CI resources to size |

At Phase 0, no dependency in the planned column had been installed by the application. Resolve copyleft obligations and client distribution model before adopting PyMuPDF, MinIO, or Grafana. CPU OCR remains the only baseline design; no GPU claims are made.

## Phase 2 implemented runtime

PostgreSQL 17.7 (PostgreSQL License), SQLAlchemy 2.0.59 (MIT), Alembic 1.20.1 (MIT), Psycopg 3.3.9 (LGPL-3.0 with exception), and argon2-cffi 25.1.0 (MIT) are installed/pinned in `uv.lock`; pytest-cov 7.1.0 is development-only. The Linux arm64 backend container and macOS arm64 host tests passed. Linux amd64 remains unverified. Argon2id uses 64 MiB per password operation; PostgreSQL and API resource observations are in `evidence/performance/phase-02-baseline.json`. Python advisory audit found no known published-package vulnerabilities; the unpublished project is skipped. Confirm Psycopg binary packaging and full third-party notices before external distribution.

## Phase 1 documentation toolchain

Documentation-only dependencies are pinned in `tools/requirements-docs.txt` (ReportLab 5.1.3, pypdf 7.3.0, Markdown 3.11.4, jsonschema 4.26.0, lxml 6.2.1, svglib 2.5.0, Pillow 13.0.0) and `tools/diagrams/package-lock.json` (Mermaid CLI 12.2.0). ReportLab's bundled Vera TTF fonts are embedded in PDFs; no contractor logo is assumed. The CLI uses the locally installed Chrome/Chromium, and its executable path can be configured. These tools are not application runtime dependencies. The local Python, frontend npm, and Mermaid npm advisory scans on 2026-12-07 reported no known vulnerabilities; the unpublished local project package is skipped by pip-audit. Third-party notices and environment compatibility should be rechecked before distributing the document build toolchain.

## Phase 5 implemented runtime

`paramiko` 5.1.0 (LGPL-2.1) provides SSH/SFTP transport and `cryptography` 51.0.1 (Apache-2.0 and
BSD-3-Clause components) provides AES-256-GCM credential encryption; `httpx` 0.29.0 (BSD-3-Clause),
previously development-only, is now a runtime dependency for the REST connector. All three are
pinned in `pyproject.toml`. LGPL obligations for paramiko are met by importing the unmodified library
dynamically from Python; no static linking or bundled binaries are introduced. The reference
simulator image installs FastAPI, uvicorn, paramiko and openpyxl only, so simulator code never ships
in the backend image. Phase 5 dependency audits reported no known vulnerabilities for installed
packages.
