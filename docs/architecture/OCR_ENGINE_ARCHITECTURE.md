# OCR and text extraction architecture — Phase 4

Basis: local CPU execution only. No paid external API and no remote LLM is used for extraction.

## Engine selection

| Decision | Value | Rationale |
|---|---|---|
| Baseline OCR engine | Tesseract 5.5.0 (`pytesseract` 0.3.13) | Apache-2.0, CPU-only, packaged in the backend image, deterministic per version. Installed languages: `eng`, `osd`. |
| Optional engine | PaddleOCR | Not installed. Apache-2.0 but adds a large model download and GPU-focused stack; deferred until a client workflow requires it. |
| Native PDF text | `pypdf` 7.3.0 | BSD-3-Clause; avoids the AGPL obligation of PyMuPDF while providing text and text-matrix positions. |
| Page rasterisation | `pypdfium2` 5.15.2 | Apache-2.0 wrapper around PDFium (BSD); renders scanned pages for OCR and preview. |
| Image preprocessing | Pillow 13.0.0 | MIT-CMU; grayscale, resize, deskew, autocontrast, optional median filter. |

PyMuPDF was rejected because of its AGPL/commercial licensing; the current pairing reproduces the required capability under permissive licences (see ADR-0007).

## Adapter interface

```python
class OcrEngine:
    name: str
    def environment(self) -> dict[str, object]: ...
    def image_to_text(self, page_number: int, png: bytes, config: PreprocessConfig) -> OcrResult: ...
```

`TesseractOcr` implements the interface and reports engine version and installed languages at runtime (`GET /api/v1/documents/ocr-environment`). A different engine only needs to implement the protocol; the pipeline, persistence and review workflow stay unchanged.

## Per-page strategy

1. Read the page with `pypdf` and collect text chunks with their text-matrix positions.
2. Accept native text when it is at least 40 characters and at least 45% alphanumeric.
3. Otherwise rasterise the page (default 300 DPI), preprocess it and run OCR.
4. Record the chosen source per page (`native`, `ocr`, `none`), the character count, OCR confidence, block positions and the stored page image key.
5. Mixed documents are supported: pages independently select native text or OCR, and `document.text_engine` becomes `pdf-native+tesseract`.

Native extraction is never rasterised when embedded text is usable, which keeps clean invoices fast (median ≈ 30 ms) compared with OCR pages (median ≈ 870 ms).

## Preprocessing

Applied only to OCR input; the original file is never modified.

| Step | Default | Notes |
|---|---|---|
| Grayscale | on | Reduces noise for text segmentation. |
| Resolution normalisation | on | Downscale above 2200 px, upscale below 1200 px on the long side. |
| Deskew | on | Projection-profile search in 1° steps across ±8°, applied only when ≥0.5°. |
| Autocontrast | on | Cutoff 1% to stabilise faint scans. |
| Median denoise | off | Available but not enabled by default. |
| Threshold | off | Available; must be validated per layout before enabling. |

Applied steps are returned with width and height and stored on `document_extraction.preprocessing`.

## OCR output handling

- Word boxes are grouped into lines and clustered into cells using an adaptive gap threshold derived from the line's own gap distribution and text height, which keeps table columns separable.
- Confidence is the mean of Tesseract word confidences for the page and is stored as `NUMERIC(5,2)`; the pipeline never fabricates confidence for native text.
- Field-level provenance stores page number and the leading x/y position of the matched line; bounding boxes are approximate for OCR and exact for native text.

## Supported inputs

PDF (native or scanned), PNG, JPEG, TIFF, XLSX and CSV. Limits: 25 MiB per file, 100 pages, 80 megapixels per image, 500 archive members, 120 MiB uncompressed archive, 20 000 CSV rows — all configurable through `TRADEFLOW_DOCUMENT_*` settings.

## Measured behaviour

Measured on 67 synthetic documents (`evidence/phase-04-benchmark-results.json`, 2026-12-08):

| Layout | Documents | Critical field accuracy | Line-item accuracy | Median duration |
|---|---|---|---|---|
| Native PDF | 27 | 100.00% | 94.64% | 30 ms |
| Scanned PDF | 12 | 63.89% | 2.38% | 869 ms |
| Image (PNG/JPEG/TIFF) | 9 | 81.48% | 22.22% | 338 ms |

Scanned and low-resolution variants are intentionally degraded (rotation, downscale to 60–85%, JPEG artefacts); header values survive reasonably while line-item geometry does not. Those documents are routed to manual review by design. No production accuracy claim is made from synthetic data.
