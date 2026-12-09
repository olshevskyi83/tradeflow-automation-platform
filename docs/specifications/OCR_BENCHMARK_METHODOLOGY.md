# OCR and extraction benchmark methodology — Phase 4

All measurements are produced by executing the real pipeline against the versioned synthetic dataset. No accuracy figure is estimated by hand.

## Dataset

- Generator: `scripts/generate_phase4_dataset.py` (seed `20260401`), output `datasets/synthetic/phase-04/`.
- 67 documents: 27 native PDFs, 12 scanned PDFs, 9 images (PNG/JPEG/TIFF), 9 spreadsheets (XLSX/CSV), 6 validation-defect documents, 2 malformed, 1 unsupported type, 1 duplicate of another file.
- Three supplier layouts with different aliases, decimal conventions (international vs European) and currencies (USD, HKD), plus multi-page invoices with 10–18 lines.
- Scanned variants are rasterised at 150 DPI, rotated (0°, −2.5°, 1.8°, 3.2°), downscaled (100%, 70%, 85%, 60%), and JPEG-compressed with occasional blur to model low-quality scans.
- Ground truth (`ground_truth.json`) records the expected document type, header values, every line item, the validation rules that must fire, and the expected ingestion failure for malformed inputs.
- A SHA-256 manifest (`manifest.json`) fixes the exact bytes used for the run.

## Execution

```bash
docker compose build backend worker
docker compose run --rm -T -e PYTHONPATH=/app -v "$PWD:/app" backend \
  python scripts/benchmark_phase4.py
```

The script creates or reuses the dedicated organization `SYNTHETIC-04-BENCH`, seeds its catalogue, storage-checksum-checks each file, enqueues a real job, claims it with a worker identifier, runs `process_document`, compares the result with ground truth, cleans the documents afterwards and writes:

- `evidence/phase-04-benchmark-results.json` — per-document records plus aggregates.
- `evidence/phase-04-benchmark-summary.txt` — human-readable summary.

## Metrics

| Metric | Definition |
|---|---|
| Exact header accuracy | Expected header fields that match after trimming and case-folding, divided by expected fields. Missing and incorrect values stay in the denominator. |
| Normalized header accuracy | Same denominator; values compared after normalization (dates ISO, decimals quantized). |
| Critical financial accuracy | Currency exact match plus subtotal and total within 0.05 of the expected value. |
| Line-item accuracy | Expected lines whose SKU, quantity, unit price and amount all match, divided by all expected lines. |
| Line document accuracy | Documents where every expected line matched. |
| Classification accuracy | Documents whose predicted type equals the expected type. |
| Expected rule coverage | Documents where every rule expected for the defect fired. |
| Review-required rate | Processed documents left in `validation_failed` or `ready_for_review`. |
| Latency | `duration_ms` from the pipeline: median, p95 and maximum. |

Comparisons never exclude missing or failed fields, and failures remain listed with their error codes.

## Environment

Recorded in the result file: OCR engine and version (Tesseract 5.5.0, `eng`), render DPI (300), Python version, dataset seed and collection timestamps (UTC). Hardware: macOS Apple Silicon host, Linux arm64 backend container, CPU-only OCR.

## Interpretation limits

- The corpus is synthetic; measured accuracy describes these layouts only.
- Line-item accuracy on degraded scans is low by construction and those documents are routed to review.
- No claim of production accuracy, throughput under concurrency, or client acceptance is derived from this benchmark.
