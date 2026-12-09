# Proprietary notice and third-party software

This repository is private and proprietary. All rights are reserved. No license — open source or
otherwise — is granted by this repository, and this publication does not grant, transfer or assign
copyright or any other right. Ownership and licensing terms are governed by the applicable agreement
between the parties; where such an agreement exists, it prevails over this note.

Third-party components remain under their own licenses, and their license texts and notices remain with
their distributions. The runtime depends on FastAPI (MIT), Uvicorn (BSD-3-Clause), Pydantic Settings
(MIT), Python JSON Logger (BSD-2-Clause), SQLAlchemy (MIT), Alembic (MIT), psycopg (LGPL), argon2-cffi,
pypdf, reportlab, Pillow, pypdfium2, pytesseract, openpyxl, python-multipart, httpx and paramiko; the
frontend depends on React and React DOM (MIT), Vite (MIT), TypeScript, Vitest, Playwright, axe-core and
ESLint. Tesseract OCR is installed outside this repository, and the PostgreSQL and nginx container images
referenced by the Compose files are not redistributed here. Review exact installed transitive dependencies,
license metadata and security advisories before redistribution — `uv.lock` and
`frontend/package-lock.json` pin the resolved set. No legal review of the dependency set is asserted by
this note.

Synthetic test documents under `datasets/synthetic/` are generated test data; they contain fictional
parties, addresses and amounts and are not real commercial documents.
