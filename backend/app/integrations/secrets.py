"""Interim connector secret storage: AES-256-GCM ciphertext with an environment key.

OpenBao integration is deferred to Phase 9 (TD-014). Until then the key is supplied by
`TRADEFLOW_INTEGRATION_SECRET_KEY` and is never written to the database, logs or the
repository; only ciphertext and nonce are persisted.
"""

import os
import uuid
from base64 import b64encode
from datetime import UTC, datetime

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.core.config import get_settings
from backend.app.integrations.types import IntegrationError
from backend.app.models import IntegrationConnection, IntegrationSecret

KEY_VERSION = 1
NONCE_BYTES = 12


class SecretUnavailableError(IntegrationError):
    def __init__(self, message: str) -> None:
        super().__init__("secret_unavailable", message, retryable=False)


def _key() -> bytes:
    settings = get_settings()
    try:
        return settings.decoded_secret_key()
    except ValueError as exc:
        raise SecretUnavailableError(
            "integration secret key is not configured for this environment"
        ) from exc


def _aad(connection: IntegrationConnection, purpose: str) -> bytes:
    return f"{connection.organization_id}:{connection.id}:{purpose}".encode()


def store_secret(
    db: Session,
    *,
    connection: IntegrationConnection,
    purpose: str,
    plaintext: str,
    actor_id: uuid.UUID | None,
) -> IntegrationSecret:
    """Create or rotate the ciphertext for one connector credential."""
    if not plaintext:
        raise SecretUnavailableError("secret value must not be empty")
    nonce = os.urandom(NONCE_BYTES)
    ciphertext = AESGCM(_key()).encrypt(nonce, plaintext.encode(), _aad(connection, purpose))
    existing = db.scalar(
        select(IntegrationSecret).where(
            IntegrationSecret.organization_id == connection.organization_id,
            IntegrationSecret.connection_id == connection.id,
            IntegrationSecret.purpose == purpose,
        )
    )
    if existing is None:
        existing = IntegrationSecret(
            organization_id=connection.organization_id,
            connection_id=connection.id,
            purpose=purpose,
            ciphertext=ciphertext,
            nonce=nonce,
            key_version=KEY_VERSION,
            created_by_id=actor_id,
        )
        db.add(existing)
    else:
        existing.ciphertext = ciphertext
        existing.nonce = nonce
        existing.key_version = KEY_VERSION
        existing.rotated_at = datetime.now(UTC)
    connection.secret_ref = b64encode(ciphertext[:12]).decode()
    db.flush()
    return existing


def load_secret(db: Session, *, connection: IntegrationConnection, purpose: str) -> str | None:
    """Decrypt one credential for connector use; never returned through the API."""
    secret = db.scalar(
        select(IntegrationSecret).where(
            IntegrationSecret.organization_id == connection.organization_id,
            IntegrationSecret.connection_id == connection.id,
            IntegrationSecret.purpose == purpose,
        )
    )
    if secret is None:
        return None
    try:
        plaintext = AESGCM(_key()).decrypt(
            secret.nonce, secret.ciphertext, _aad(connection, purpose)
        )
    except Exception as exc:  # noqa: BLE001 - any failure is a configuration error
        raise SecretUnavailableError("stored credential could not be decrypted") from exc
    return plaintext.decode()


def key_fingerprint(key: bytes | None = None) -> str:
    """Stable, non-reversible identifier for the active encryption key."""
    from hashlib import sha256

    material = key if key is not None else _key()
    return "kid:" + sha256(material).hexdigest()[:16]


def reencrypt_all(
    db: Session,
    *,
    old_key: bytes,
    new_key: bytes,
    organization_id: uuid.UUID | None = None,
    actor_id: uuid.UUID | None = None,
) -> dict[str, int | str]:
    """Re-encrypt every stored credential from the old key to the new key."""
    query = select(IntegrationSecret)
    if organization_id is not None:
        query = query.where(IntegrationSecret.organization_id == organization_id)
    secrets = db.scalars(query).all()
    rotated = 0
    failed = 0
    for secret in secrets:
        connection = db.get(IntegrationConnection, secret.connection_id)
        if connection is None:
            failed += 1
            continue
        aad = _aad(connection, secret.purpose)
        try:
            plaintext = AESGCM(old_key).decrypt(secret.nonce, secret.ciphertext, aad)
        except Exception:  # noqa: BLE001 - an undecryptable row must stop the rotation report
            failed += 1
            continue
        nonce = os.urandom(NONCE_BYTES)
        secret.ciphertext = AESGCM(new_key).encrypt(nonce, plaintext, aad)
        secret.nonce = nonce
        secret.rotated_at = datetime.now(UTC)
        connection.secret_ref = b64encode(secret.ciphertext[:12]).decode()
        rotated += 1
    db.flush()
    return {
        "rotated": rotated,
        "failed": failed,
        "total": len(secrets),
        "from_key": key_fingerprint(old_key),
        "to_key": key_fingerprint(new_key),
        "actor_id": str(actor_id) if actor_id else "unknown",
    }


def secret_purposes(connection: IntegrationConnection) -> dict[str, bool]:
    """Report which credential purposes exist without revealing values."""
    return {
        "http_api_key": bool(connection.secret_ref and connection.auth_method == "api_key"),
        "http_bearer": bool(connection.secret_ref and connection.auth_method == "bearer"),
        "http_basic": bool(connection.secret_ref and connection.auth_method == "basic"),
        "sftp_password": bool(connection.secret_ref and connection.auth_method == "password"),
        "sftp_private_key": bool(connection.secret_ref and connection.auth_method == "private_key"),
    }


def delete_secret(db: Session, *, connection: IntegrationConnection, purpose: str) -> bool:
    secret = db.scalar(
        select(IntegrationSecret).where(
            IntegrationSecret.organization_id == connection.organization_id,
            IntegrationSecret.connection_id == connection.id,
            IntegrationSecret.purpose == purpose,
        )
    )
    if secret is None:
        return False
    db.delete(secret)
    connection.secret_ref = None
    db.flush()
    return True
