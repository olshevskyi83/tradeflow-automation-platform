# Document processing recovery runbook

Scope: uploaded documents, processing jobs, generated trade documents. Authentication, sessions and catalog data are covered by `ADMINISTRATOR_BOOTSTRAP.md` and `LOCAL_DEVELOPMENT_SETUP.md`.

## Health signals

- `GET /health/ready` — database reachable and Alembic revision at head (the head is resolved from the migrations directory, not hardcoded).
- `GET /api/v1/documents/summary` — totals by status, active jobs, open blocking issues.
- `GET /api/v1/documents/jobs?status=failed` — failed processing jobs with error codes.
- `GET /api/v1/documents/ocr-environment` — OCR engine availability, version and installed languages.
- Worker logs: structured JSON with `document_id`, `job_id`, `type`, `pages`, `lines`, `issues`, `duration_ms`.

## Common failures

| Symptom | Cause | Action |
|---|---|---|
| Upload returns 409 `duplicate_document` | Same SHA-256 already stored for the organization | Open the existing document; delete it first only if it is genuinely obsolete (no delete endpoint is exposed, so use an administrative database action with audit). |
| Upload returns 422 `malformed_document` / `signature_mismatch` | Truncated or mislabelled file | Re-export the file from the source system and retry. |
| Document `failed` with `ocr_unavailable` | Tesseract missing in the worker image | Rebuild the image (`docker compose build backend`) and confirm `ocr-environment` reports `available: true`. |
| Document `failed` with `storage_unavailable` or `integrity_failed` | Document volume not mounted or file changed | Check the `document_data` volume mount and the stored SHA-256; re-upload if the file is corrupt. |
| Job stuck in `running` | Worker crashed or was restarted mid-job | The next claim cycle recovers expired locks (`recover_stale`); wait one poll interval or restart the worker. |
| Document queued but nothing happens | Worker container down | `docker compose up -d worker`; verify with `docker compose logs worker`. |
| Approval blocked with `blocking_validation_issues` | Open error-severity results | Correct the field or line and revalidate, or approve with a written override justification. |
| Packing list generation returns 422 `missing_package_data` | Source data has no carton/package quantity | Complete the package quantity through a manual record or use a packing list document; shipping measurements are never invented. |
| Invoice generation returns 422 `line_amount_mismatch` | Stored line amount disagrees with quantity × unit price | Correct the line, revalidate, then generate again. |

## Restart and recovery procedure

1. `docker compose restart worker` — in-flight jobs are recovered from expired locks; no document is lost.
2. `docker compose restart backend` — sessions remain valid (stored in PostgreSQL), queued jobs continue.
3. `docker compose restart db` — the API returns 503 `database_unavailable` until PostgreSQL is healthy; queued jobs stay queued.
4. After any restart, confirm `GET /health/ready` returns 200 and `GET /api/v1/documents/summary` matches the pre-restart counts.

## Data protection

- Never run `docker compose down -v`; it deletes `postgres_data` and `document_data`.
- Back up both volumes together so documents and their metadata remain consistent.
- Generated PDFs are reproducible from the stored extraction plus the generation inputs; the stored PDF, its SHA-256 and the JSON data snapshot are retained for audit.

## Reprocessing

`POST /api/v1/documents/{id}/process` queues a new attempt and cancels other active jobs for the document. Reprocessing creates a new extraction revision; previous revisions, corrections and review decisions remain queryable, and the audit trail records `document.reprocessing_requested` followed by `document.processed`.
