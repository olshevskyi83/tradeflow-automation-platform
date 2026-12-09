"""Local storage for retrieved and uploaded import source files."""

import hashlib
import re
import uuid
from pathlib import Path

from backend.app.core.config import get_settings

SAFE_NAME = re.compile(r"[^A-Za-z0-9._-]+")


def import_root() -> Path:
    return Path(get_settings().integration_root) / "imports"


def safe_filename(name: str) -> str:
    cleaned = SAFE_NAME.sub("_", (name or "source").strip())[:120]
    cleaned = cleaned.lstrip(".") or "source"
    return cleaned


def store_import_file(
    *, organization_id: uuid.UUID, batch_id: uuid.UUID, filename: str, payload: bytes
) -> str:
    """Write the source file under an organization- and batch-scoped key."""
    directory = import_root() / str(organization_id) / str(batch_id)
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / safe_filename(filename)
    target.write_bytes(payload)
    return str(target.relative_to(import_root()))


def resolve_key(key: str) -> Path:
    """Resolve a stored key, refusing anything outside the import root."""
    root = import_root().resolve()
    candidate = (root / key).resolve()
    if not str(candidate).startswith(str(root)):
        raise ValueError("stored key escapes the import root")
    return candidate


def read_import_file(key: str) -> bytes:
    return resolve_key(key).read_bytes()


def checksum(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()
