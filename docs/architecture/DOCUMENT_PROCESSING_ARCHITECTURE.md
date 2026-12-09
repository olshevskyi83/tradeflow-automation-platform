# Document processing architecture — Phase 4

Status: implemented and locally verified against synthetic documents. Only the capabilities listed below exist; supplier connectors, purchase order orchestration and shipment modules remain future phases.

## Pipeline

```mermaid
flowchart LR
  UP[Upload] --> VAL[Security validation]
  VAL --> STO[(Document storage)]
  STO --> JOB[(Processing job queue)]
  JOB --> WK[Worker process]
  WK --> CLS[Classification]
  WK --> TXT[Native PDF text]
  WK --> OCR[OCR adapter]
  WK --> SHT[Spreadsheet parser]
  CLS --> EXT[Structured extraction]
  TXT --> EXT
  OCR --> EXT
  SHT --> EXT
  EXT --> NRM[Normalization]
  NRM --> VALD[Business validation]
  VALD --> REV[Manual review]
  REV --> GEN[Invoice and packing list generation]
  VALD --> AUD[(Audit events)]
  REV --> AUD
  GEN --> AUD
```

Every stage is an isolated module under `backend/app/documents/`; the API layer only orchestrates them:

| Module | Responsibility |
|---|---|
| `ingest.py` | Extension allow-list, declared MIME check, file-signature check, size/page/archive limits, filename sanitization, SHA-256 checksum. |
| `storage.py` | Storage abstraction with a local filesystem backend, organization-scoped keys, traversal protection, atomic writes, integrity verification. |
| `state.py` | Explicit document status machine; invalid transitions raise a stable `invalid_transition` conflict. |
| `classification.py` | Deterministic weighted marker scoring across nine reference types with an `unknown` fallback. |
| `text.py` | Native PDF text and block positions (pypdf), page rasterisation (pypdfium2), pluggable OCR adapter, per-page engine selection. |
| `preprocess.py` | Non-destructive grayscale, resolution normalisation, deskew estimation, contrast and optional thresholding for OCR only. |
| `spreadsheet.py` | XLSX/CSV ingestion with header detection, column mapping, skipped-row reporting, no formula or macro execution. |
| `extraction.py` | Shared header and line-item parser driven by declarative profiles with page and bounding-box provenance. |
| `normalization.py` | Dates, European/international decimals, currencies, HS digits, SKU and unit normalization using exact `Decimal` arithmetic. |
| `validation.py` | Stable rule identifiers across completeness, SKU, HS, quantity, price, financial and duplicate categories. |
| `jobs.py` | PostgreSQL queue with `FOR UPDATE SKIP LOCKED`, atomic claim, lock expiry, retries, stale-job recovery. |
| `pipeline.py` | Orchestration that persists pages, extraction revisions, fields, line items, validation results and status. |
| `generation.py` | Deterministic invoice and packing list totals, PDF rendering, JSON/CSV/XLSX export, data snapshots. |
| `worker.py` | Long-running worker loop with graceful shutdown and restart recovery. |

## Document lifecycle

```mermaid
stateDiagram-v2
  [*] --> uploaded
  uploaded --> queued
  uploaded --> processing
  queued --> processing
  processing --> extracted
  processing --> failed
  processing --> queued: retry
  extracted --> ready_for_review
  extracted --> validation_failed
  validation_failed --> ready_for_review: after corrections
  validation_failed --> approved: authorised override
  ready_for_review --> approved
  ready_for_review --> rejected
  validation_failed --> rejected
  approved --> processing: reprocess
  rejected --> processing: reprocess
  failed --> queued: retry
```

Statuses live on `document.status`; every change is audited. Approval is normal from `ready_for_review`. Approval from `validation_failed` requires an explicit justification, is stored with `override_used`, and is audited.

## Persistence model

Migration `0002_document_processing` adds twelve organization-scoped tables:

`document`, `document_page`, `document_extraction`, `extracted_field`, `extracted_line_item`, `document_validation_result`, `document_review`, `document_processing_job`, `commercial_invoice`, `commercial_invoice_line`, `packing_list`, `packing_list_item`.

Key properties:

- UUID keys and `(organization_id, id)` uniqueness so child tables can use composite tenant foreign keys.
- `document` is unique per organization on `sha256`, making uploads idempotent and duplicate detection authoritative.
- Extraction revisions are append-only (`document_extraction.document_id, revision`), so corrections and reprocessing retain history.
- Raw and normalized values are stored separately on `extracted_field` and `extracted_line_item`.
- Monetary columns are `NUMERIC(18,4)`; the API converts to float only for display.
- `document_page` keeps extracted text, block positions, OCR confidence and the rendered page-image key.

## Storage decision

`LocalStorage` writes under `TRADEFLOW_DOCUMENT_ROOT` with keys `documents/<org>/<document>.<ext>`, `pages/<org>/<document>/<page>.png` and `generated/<org>/<kind>/<id>.pdf`. Keys are validated (no absolute paths, separators or traversal), writes are atomic with `fsync`, reads verify existence. Compose mounts the named volume `document_data`, so documents survive restarts without touching `postgres_data`.

The interface (`save`, `read`, `exists`, `delete`) is minimal so an S3-compatible backend can replace it; MinIO is deferred (ADR-0006).

## Background processing

Processing is queued in `document_processing_job`, never in the request thread. Each worker claims one job at a time with `FOR UPDATE SKIP LOCKED`, renews a lock during stages, and records stage progress. Failures store a stable error code and message; retryable failures return to `queued` with backoff and exhausted jobs become `failed`. A worker that dies leaves an expired lock that the next claim cycle recovers, so restarts cannot strand a document.

Operators can request inline processing (`POST /documents/{id}/process?run_inline=true`) for immediate feedback; job records and audits are identical.

## Security boundaries

- Every endpoint requires `document.read`, `document.ingest`, `document.review` or `document.generate`.
- All queries filter by `organization_id`; foreign identifiers return 404, including stored files and page images.
- Uploads are untrusted: signature verification, archive-bomb and macro rejection, image-dimension limits, CSV row limits, page limits and configurable byte limits.
- Documents are never executed and never resolved from caller-supplied paths; only server-generated storage keys are read.
- File responses set `X-Content-Type-Options: nosniff` and `Cache-Control: no-store`; errors use the JSON envelope.
- Audits record upload, duplicate detection, processing, corrections, validation, review, generation, download and export without document contents.

## Explicit limits

- OCR language coverage is English (`eng`) only; Simplified Chinese is not installed (TD-009).
- Queue orchestration is PostgreSQL polling, not Celery/Redis (TD-010).
- Preview renders one page image at a time; continuous scrolling is not implemented (TD-011).
- Classification and extraction support the three implemented supplier layouts plus a generic fallback; unsupported layouts require review.

