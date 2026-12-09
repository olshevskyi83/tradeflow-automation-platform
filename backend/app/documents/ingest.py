"""Upload validation: extension, signature, size, page and archive safety checks."""

import csv
import hashlib
import io
import re
import unicodedata
import zipfile
from dataclasses import dataclass

from PIL import Image
from pypdf import PdfReader

from backend.app.core.config import get_settings

ALLOWED_MIME = {
    ".pdf": {"application/pdf", "application/octet-stream"},
    ".png": {"image/png", "application/octet-stream"},
    ".jpg": {"image/jpeg", "application/octet-stream"},
    ".jpeg": {"image/jpeg", "application/octet-stream"},
    ".tif": {"image/tiff", "application/octet-stream"},
    ".tiff": {"image/tiff", "application/octet-stream"},
    ".xlsx": {
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "application/zip",
        "application/octet-stream",
    },
    ".csv": {
        "text/csv",
        "application/csv",
        "text/plain",
        "application/vnd.ms-excel",
        "application/octet-stream",
    },
}
SPREADSHEET_EXTENSIONS = {".xlsx", ".csv"}
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".tif", ".tiff"}
MAX_IMAGE_PIXELS = 80_000_000
MAX_IMAGE_SIDE = 20_000
MAX_ZIP_MEMBERS = 500
MAX_ZIP_UNCOMPRESSED = 120 * 1024 * 1024
MAX_COMPRESSION_RATIO = 200
MAX_CSV_ROWS = 20_000
UNSAFE_FILENAME = re.compile(r"[^A-Za-z0-9._-]+")


class IngestError(Exception):
    """Stable ingestion failure with an HTTP mapping."""

    def __init__(self, code: str, message: str, status_code: int = 422) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


@dataclass(frozen=True)
class ValidatedUpload:
    filename: str
    extension: str
    content_type: str
    size_bytes: int
    sha256: str
    page_count: int
    content: bytes


def sanitize_filename(raw: str, extension: str) -> str:
    name = unicodedata.normalize("NFKD", raw or "")
    name = name.replace("\\", "/").split("/")[-1]
    if extension and name.lower().endswith(extension.lower()):
        name = name[: -len(extension)]
    name = UNSAFE_FILENAME.sub("_", name).strip(" ._")
    stem = name[: 120 - len(extension)] or "document"
    return f"{stem}{extension}"


def _signature(data: bytes) -> str:
    if data.startswith(b"%PDF-"):
        return "pdf"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if data.startswith(b"II*\x00") or data.startswith(b"MM\x00*"):
        return "tiff"
    if data.startswith(b"PK\x03\x04"):
        return "zip"
    return "text" if b"\x00" not in data[:4096] else "binary"


def _expected_signatures(extension: str) -> set[str]:
    return {
        ".pdf": {"pdf"},
        ".png": {"png"},
        ".jpg": {"jpeg"},
        ".jpeg": {"jpeg"},
        ".tif": {"tiff"},
        ".tiff": {"tiff"},
        ".xlsx": {"zip"},
        ".csv": {"text"},
    }[extension]


def _check_zip_safety(data: bytes) -> None:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            members = archive.infolist()
            if len(members) > MAX_ZIP_MEMBERS:
                raise IngestError("archive_too_complex", "spreadsheet archive has too many members")
            total = 0
            for member in members:
                if ".." in member.filename or member.filename.startswith("/"):
                    raise IngestError("archive_unsafe_path", "spreadsheet archive has unsafe paths")
                lowered = member.filename.lower()
                if lowered.endswith((".bin", ".vba", ".exe", ".dll", ".js")):
                    raise IngestError(
                        "macro_content_rejected", "macro or executable content rejected"
                    )
                total += member.file_size
                if total > MAX_ZIP_UNCOMPRESSED:
                    raise IngestError(
                        "archive_too_large", "spreadsheet expands beyond the allowed size"
                    )
                if member.compress_size and member.file_size > 1024 * 1024:
                    if member.file_size / member.compress_size > MAX_COMPRESSION_RATIO:
                        raise IngestError(
                            "archive_compression_ratio",
                            "spreadsheet compression ratio indicates a decompression bomb",
                        )
            if "xl/workbook.xml" not in {member.filename for member in members}:
                raise IngestError("malformed_document", "file is not a readable XLSX workbook")
    except zipfile.BadZipFile as exc:
        raise IngestError("malformed_document", "spreadsheet archive is corrupt") from exc


def _count_pdf_pages(data: bytes) -> int:
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise IngestError("encrypted_document", "encrypted PDF documents are not supported")
        return len(reader.pages)
    except IngestError:
        raise
    except Exception as exc:  # noqa: BLE001 - any parser failure means a malformed document
        raise IngestError("malformed_document", "PDF document is unreadable") from exc


def _check_image_safety(data: bytes) -> None:
    try:
        with Image.open(io.BytesIO(data)) as image:
            width, height = image.size
            image.verify()
    except Exception as exc:  # noqa: BLE001 - any decoder failure means a malformed image
        raise IngestError("malformed_document", "image document is unreadable") from exc
    if width > MAX_IMAGE_SIDE or height > MAX_IMAGE_SIDE or width * height > MAX_IMAGE_PIXELS:
        raise IngestError("image_too_large", "image dimensions exceed the allowed limit")


def _check_csv(data: bytes) -> None:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        try:
            text = data.decode("cp1252")
        except UnicodeDecodeError as exc:
            raise IngestError("malformed_document", "CSV must be UTF-8 or CP1252 text") from exc
    rows = list(csv.reader(io.StringIO(text)))
    if not rows or not any(cell.strip() for row in rows for cell in row):
        raise IngestError("empty_document", "CSV document has no data rows")
    if len(rows) > MAX_CSV_ROWS:
        raise IngestError("spreadsheet_too_large", "CSV row count exceeds the allowed limit")


def validate_upload(filename: str, content_type: str | None, data: bytes) -> ValidatedUpload:
    settings = get_settings()
    if not data:
        raise IngestError("empty_document", "uploaded file is empty")
    if len(data) > settings.document_max_bytes:
        raise IngestError(
            "file_too_large",
            f"file exceeds the {settings.document_max_bytes} byte limit",
            status_code=413,
        )
    raw_extension = ("." + filename.rsplit(".", 1)[-1].lower()) if "." in (filename or "") else ""
    if raw_extension not in settings.document_allowed_extensions:
        raise IngestError(
            "unsupported_extension", f"extension {raw_extension or '(none)'} not allowed"
        )
    extension = raw_extension
    declared = (content_type or "").split(";")[0].strip().lower()
    if declared and declared not in ALLOWED_MIME[extension]:
        raise IngestError("mime_mismatch", f"declared content type {declared} is not allowed")
    if _signature(data) not in _expected_signatures(extension):
        raise IngestError(
            "signature_mismatch", "file content does not match the declared document type"
        )

    page_count = 0
    if extension == ".pdf":
        page_count = _count_pdf_pages(data)
        if page_count < 1:
            raise IngestError("empty_document", "PDF document has no pages")
        if page_count > settings.document_max_pages:
            raise IngestError("page_limit_exceeded", "PDF page count exceeds the allowed limit")
    elif extension in IMAGE_EXTENSIONS:
        _check_image_safety(data)
        page_count = 1
    elif extension == ".xlsx":
        _check_zip_safety(data)
    elif extension == ".csv":
        _check_csv(data)

    return ValidatedUpload(
        filename=sanitize_filename(filename or "document", extension),
        extension=extension,
        content_type=declared or sorted(ALLOWED_MIME[extension])[0],
        size_bytes=len(data),
        sha256=hashlib.sha256(data).hexdigest(),
        page_count=page_count,
        content=data,
    )
