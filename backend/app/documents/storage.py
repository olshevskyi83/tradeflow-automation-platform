"""Organization-scoped document storage abstraction with a local filesystem backend."""

import hashlib
import os
import re
import uuid
from functools import lru_cache
from pathlib import Path
from typing import Protocol

from backend.app.core.config import get_settings

SAFE_SEGMENT = re.compile(r"^[A-Za-z0-9._-]{1,120}$")


class StorageError(Exception):
    """Raised when a storage key or object is invalid."""

    def __init__(self, code: str, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


class DocumentStorage(Protocol):
    """Minimal object-store interface; an S3-compatible backend can replace the local one."""

    def save(self, key: str, content: bytes) -> str: ...

    def read(self, key: str) -> bytes: ...

    def exists(self, key: str) -> bool: ...

    def delete(self, key: str) -> None: ...


def validate_key(key: str) -> str:
    """Reject absolute paths, traversal, separators inside segments and control characters."""
    if not key or len(key) > 500 or "\x00" in key or key.startswith("/") or "\\" in key:
        raise StorageError("invalid_storage_key", "invalid storage key")
    segments = key.split("/")
    if len(segments) < 2:
        raise StorageError("invalid_storage_key", "invalid storage key")
    for segment in segments:
        if segment in {"", ".", ".."} or not SAFE_SEGMENT.match(segment):
            raise StorageError("invalid_storage_key", "invalid storage key")
    return key


def document_key(organization_id: uuid.UUID, document_id: uuid.UUID, extension: str) -> str:
    suffix = extension if extension.startswith(".") else f".{extension}"
    if not re.fullmatch(r"\.[a-z0-9]{2,5}", suffix):
        raise StorageError("invalid_storage_key", "invalid document extension")
    return validate_key(f"documents/{organization_id}/{document_id}{suffix}")


def page_image_key(organization_id: uuid.UUID, document_id: uuid.UUID, page: int) -> str:
    if page < 1 or page > 1000:
        raise StorageError("invalid_storage_key", "invalid page number")
    return validate_key(f"pages/{organization_id}/{document_id}/{page}.png")


def generated_key(
    organization_id: uuid.UUID, kind: str, entity_id: uuid.UUID, extension: str
) -> str:
    if kind not in {"invoices", "packing-lists"}:
        raise StorageError("invalid_storage_key", "invalid generated document kind")
    return validate_key(f"generated/{organization_id}/{kind}/{entity_id}{extension}")


class LocalStorage:
    """Persistent local filesystem storage rooted at a configured directory."""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        path = (self.root / validate_key(key)).resolve()
        if not path.is_relative_to(self.root):
            raise StorageError("invalid_storage_key", "storage key escapes the document root")
        return path

    def save(self, key: str, content: bytes) -> str:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
        try:
            with temporary.open("wb") as handle:
                handle.write(content)
                handle.flush()
                os.fsync(handle.fileno())
            temporary.replace(path)
        finally:
            if temporary.exists():
                temporary.unlink()
        return key

    def read(self, key: str) -> bytes:
        path = self._path(key)
        if not path.is_file():
            raise StorageError("document_missing", "stored object not found", status_code=404)
        return path.read_bytes()

    def exists(self, key: str) -> bool:
        return self._path(key).is_file()

    def delete(self, key: str) -> None:
        path = self._path(key)
        if path.is_file():
            path.unlink()

    def checksum(self, key: str) -> str:
        return hashlib.sha256(self.read(key)).hexdigest()


@lru_cache
def get_storage() -> LocalStorage:
    return LocalStorage(get_settings().document_root)
