# ADR 0002: CPU OCR baseline

Status: Accepted as Phase 0 design baseline, 2026-12-07.

Decision: Establish Tesseract/PyMuPDF CPU processing and a labeled regression set first. Evaluate PaddleOCR and GTX 1650 acceleration only after reproducible accuracy, latency, memory, driver, and license review. No OCR engine is installed in Phase 0.

Rationale: CPU operation supports macOS Apple Silicon development and Ubuntu Xeon verification without GPU runtime coupling. Engine choice may change after document samples and measurable benchmarks.
