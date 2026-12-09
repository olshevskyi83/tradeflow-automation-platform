# ADR-0007: Tesseract OCR with pypdf/pypdfium2 text extraction

Status: Accepted (Phase 4).

## Context

Phase 4 must extract structured data from supplier PDFs, scans and images on CPU-only hardware (macOS Apple Silicon locally, Ubuntu x86_64 with a GTX 1650 later). No paid API and no remote LLM may be required. Phase 0 marked PyMuPDF as needing a licensing decision (AGPL/commercial) and PaddleOCR as optional.

## Decision

- OCR: **Tesseract 5.5.0** through `pytesseract` 0.3.13, CPU only, English (`eng`) traineddata plus `osd`, installed in the backend image (`tesseract-ocr`, `tesseract-ocr-eng`, `tesseract-ocr-osd`).
- Native PDF text: **pypdf 7.3.0** using the visitor API to capture text chunks with text-matrix positions for line and column reconstruction.
- Rasterisation for OCR and preview: **pypdfium2 5.15.2** (Apache-2.0 wrapper around BSD PDFium).
- OCR engines are behind an `OcrEngine` protocol so a different engine can be added without touching the pipeline, persistence or review workflow.

## Consequences

- All licences are permissive (Apache-2.0 / BSD-3-Clause / MIT-CMU) and no copyleft obligation is introduced.
- The OCR path is fully local and reproducible; version and installed languages are captured at runtime for evidence.
- Clean native PDFs avoid OCR entirely, which keeps median processing near 30 ms, while scanned pages cost roughly 0.9 s each on this hardware.
- Accuracy on degraded scans is limited (see the benchmark report); such documents are routed to manual review rather than auto-approved.
- Chinese-language documents are not supported until additional traineddata is installed and benchmarked (TD-009).
- GPU acceleration is optional and never required for correctness.

## Alternatives considered

- PyMuPDF: fastest native extraction, but AGPL distribution/network obligations require client legal agreement; deferred.
- PaddleOCR: strong layout analysis but a heavy model download and GPU-oriented stack; not justified for English trade documents in this phase.
- Cloud OCR or LLM extraction: rejected because a paid external dependency would be introduced and document contents would leave the host.
