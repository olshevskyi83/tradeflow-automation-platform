"""Native PDF text extraction, page rendering and pluggable OCR adapters."""

import io
import re
from dataclasses import dataclass, field
from functools import lru_cache

import pypdfium2 as pdfium
import pytesseract
from PIL import Image
from pypdf import PdfReader

from backend.app.core.config import get_settings
from backend.app.documents.preprocess import PreprocessConfig, preprocess_image

MIN_NATIVE_CHARS = 40
MIN_ALNUM_RATIO = 0.45
WORDS = re.compile(r"\S+")


@dataclass
class TextBlock:
    text: str
    page: int
    x: float = 0.0
    y: float = 0.0
    width: float = 0.0
    height: float = 0.0

    def as_dict(self) -> dict:
        return {
            "text": self.text,
            "x": round(self.x, 2),
            "y": round(self.y, 2),
            "width": round(self.width, 2),
            "height": round(self.height, 2),
        }


@dataclass
class PageText:
    page_number: int
    text: str
    source: str
    blocks: list[TextBlock] = field(default_factory=list)
    confidence: float | None = None
    image_png: bytes | None = None
    width: float | None = None
    height: float | None = None


@dataclass
class ExtractionOutcome:
    pages: list[PageText]
    engine: str
    engine_version: str
    ocr_languages: str
    warnings: list[str] = field(default_factory=list)


class OcrError(RuntimeError):
    """Raised when the OCR engine fails or times out."""


@dataclass
class OcrResult:
    text: str
    confidence: float | None
    blocks: list[TextBlock]


class OcrEngine:
    """Adapter interface so OCR engines can be replaced without touching the pipeline."""

    name = "base"

    def environment(self) -> dict[str, object]:
        raise NotImplementedError

    def image_to_text(self, page_number: int, png: bytes, config: PreprocessConfig) -> OcrResult:
        raise NotImplementedError


class TesseractOcr(OcrEngine):
    name = "tesseract"

    def __init__(self, languages: list[str] | None = None, timeout: int | None = None) -> None:
        settings = get_settings()
        self.languages = languages or settings.document_ocr_languages
        self.timeout = timeout or settings.document_ocr_timeout_seconds

    def environment(self) -> dict[str, object]:
        try:
            version = str(pytesseract.get_tesseract_version())
        except Exception as exc:  # noqa: BLE001 - report unavailability instead of crashing
            return {"engine": self.name, "available": False, "error": str(exc), "languages": []}
        try:
            languages = sorted(pytesseract.get_languages(config=""))
        except Exception:  # noqa: BLE001 - language listing is optional metadata
            languages = []
        return {
            "engine": self.name,
            "available": True,
            "version": version,
            "languages": languages,
            "configured_languages": self.languages,
        }

    def image_to_text(self, page_number: int, png: bytes, config: PreprocessConfig) -> OcrResult:
        prepared, _ = preprocess_image(png, config)
        with Image.open(io.BytesIO(prepared)) as image:
            try:
                data = pytesseract.image_to_data(
                    image,
                    lang="+".join(self.languages),
                    config="--psm 6",
                    output_type=pytesseract.Output.DICT,
                    timeout=self.timeout,
                )
            except RuntimeError as exc:
                raise OcrError(f"OCR failed: {exc}") from exc
        words = data.get("text", [])
        confidences = [
            float(value)
            for value in data.get("conf", [])
            if value not in {"-1", -1, ""} and str(value).replace(".", "").isdigit()
        ]
        lines: dict[tuple[int, int, int], list[tuple[str, dict]]] = {}
        for index, word in enumerate(words):
            if not word.strip():
                continue
            key = (
                int(data["block_num"][index]),
                int(data["par_num"][index]),
                int(data["line_num"][index]),
            )
            lines.setdefault(key, []).append(
                (
                    word,
                    {
                        "x": float(data["left"][index]),
                        "y": float(data["top"][index]),
                        "width": float(data["width"][index]),
                        "height": float(data["height"][index]),
                    },
                )
            )
        blocks: list[TextBlock] = []
        texts: list[str] = []
        for key in sorted(lines):
            ordered = sorted(lines[key], key=lambda item: item[1]["x"])
            texts.append(" ".join(word for word, _ in ordered))
            for word, box in ordered:
                blocks.append(
                    TextBlock(
                        text=word,
                        page=page_number,
                        x=box["x"],
                        y=box["y"],
                        width=box["width"],
                        height=box["height"],
                    )
                )
        confidence = round(sum(confidences) / len(confidences), 2) if confidences else None
        return OcrResult(text="\n".join(texts), confidence=confidence, blocks=blocks)


@lru_cache
def get_ocr_engine() -> TesseractOcr:
    return TesseractOcr()


def _usable_native_text(text: str) -> bool:
    stripped = (text or "").strip()
    if len(stripped) < MIN_NATIVE_CHARS:
        return False
    alnum = sum(character.isalnum() for character in stripped)
    return alnum / max(len(stripped), 1) >= MIN_ALNUM_RATIO


def _native_page_blocks(
    pdf_page: object, page_number: int
) -> tuple[str, list[TextBlock], float, float]:
    chunks: list[tuple[str, float, float, float]] = []

    def visitor(text: str, cm: object, tm: object, font_dict: object, font_size: float) -> None:
        cleaned = (text or "").strip()
        if cleaned:
            chunks.append((cleaned, float(tm[4]), float(tm[5]), float(font_size or 0)))

    text = pdf_page.extract_text(visitor_text=visitor) or ""
    box = getattr(pdf_page, "mediabox", None)
    width = float(box.width) if box is not None else 0.0
    height = float(box.height) if box is not None else 0.0
    blocks = [
        TextBlock(
            text=chunk[0],
            page=page_number,
            x=chunk[1],
            y=(height - chunk[2]) if height else chunk[2],
            width=max(1.0, len(chunk[0]) * chunk[3] * 0.5),
            height=chunk[3],
        )
        for chunk in chunks
    ]
    return text, blocks, width, height


def render_pdf_page(data: bytes, page_index: int, dpi: int | None = None) -> bytes:
    """Render one PDF page to PNG using PDFium (Apache-2.0 wrapper around BSD PDFium)."""
    settings = get_settings()
    scale = (dpi or settings.document_ocr_render_dpi) / 72
    document = pdfium.PdfDocument(data)
    try:
        if page_index < 0 or page_index >= len(document):
            raise ValueError("page index out of range")
        page = document[page_index]
        bitmap = page.render(scale=scale)
        image = bitmap.to_pil()
        buffer = io.BytesIO()
        image.save(buffer, format="PNG", optimize=True)
        return buffer.getvalue()
    finally:
        document.close()


def extract_pdf(
    data: bytes,
    *,
    ocr: OcrEngine,
    preprocess: PreprocessConfig,
    render_dpi: int | None = None,
    max_pages: int | None = None,
) -> ExtractionOutcome:
    settings = get_settings()
    reader = PdfReader(io.BytesIO(data))
    page_limit = min(len(reader.pages), max_pages or settings.document_max_pages)
    pages: list[PageText] = []
    warnings: list[str] = []
    native_pages = 0
    ocr_pages = 0
    environment = ocr.environment()
    for index in range(page_limit):
        page_number = index + 1
        text, blocks, width, height = _native_page_blocks(reader.pages[index], page_number)
        if _usable_native_text(text):
            native_pages += 1
            pages.append(
                PageText(
                    page_number=page_number,
                    text=text,
                    source="native",
                    blocks=blocks,
                    width=width,
                    height=height,
                )
            )
            continue
        try:
            png = render_pdf_page(data, index, render_dpi)
            result = ocr.image_to_text(page_number, png, preprocess)
        except (OcrError, ValueError, RuntimeError) as exc:
            warnings.append(f"page {page_number}: OCR unavailable ({exc})")
            pages.append(PageText(page_number=page_number, text=text, source="none"))
            continue
        ocr_pages += 1
        pages.append(
            PageText(
                page_number=page_number,
                text=result.text,
                source="ocr",
                blocks=result.blocks,
                confidence=result.confidence,
                image_png=png,
                width=float(width) or None,
                height=float(height) or None,
            )
        )
    if native_pages and ocr_pages:
        engine = "pdf-native+tesseract"
    elif ocr_pages:
        engine = "tesseract"
    else:
        engine = "pdf-native"
    return ExtractionOutcome(
        pages=pages,
        engine=engine,
        engine_version=str(environment.get("version", "")),
        ocr_languages="+".join(str(item) for item in environment.get("configured_languages", [])),
        warnings=warnings,
    )


def extract_image(
    data: bytes, *, ocr: OcrEngine, preprocess: PreprocessConfig
) -> ExtractionOutcome:
    environment = ocr.environment()
    languages = "+".join(str(item) for item in environment.get("configured_languages", []))
    try:
        result = ocr.image_to_text(1, data, preprocess)
    except (OcrError, RuntimeError) as exc:
        return ExtractionOutcome(
            pages=[PageText(page_number=1, text="", source="none")],
            engine="tesseract",
            engine_version=str(environment.get("version", "")),
            ocr_languages=languages,
            warnings=[f"page 1: OCR unavailable ({exc})"],
        )
    return ExtractionOutcome(
        pages=[
            PageText(
                page_number=1,
                text=result.text,
                source="ocr",
                blocks=result.blocks,
                confidence=result.confidence,
                image_png=data,
            )
        ],
        engine="tesseract",
        engine_version=str(environment.get("version", "")),
        ocr_languages=languages,
    )
