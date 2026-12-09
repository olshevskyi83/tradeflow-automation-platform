"""Phase 9 tests: retention policy safety, dry runs, holds and guarded deletion."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from backend.app.core.config import get_settings
from backend.app.documents.storage import get_storage
from backend.app.models import AuditEvent, Document, RetentionEvent
from backend.app.retention import service as retention


def _document(
    db: Session,
    org_id: uuid.UUID,
    *,
    status: str = "approved",
    age_days: int = 400,
    hold: bool = False,
) -> Document:
    key = f"synthetic/{uuid.uuid4()}.pdf"
    get_storage().save(key, b"%PDF-1.4 synthetic retention probe")
    document = Document(
        organization_id=org_id,
        filename="synthetic-retention.pdf",
        content_type="application/pdf",
        extension=".pdf",
        size_bytes=32,
        sha256="0" * 64,
        storage_key=key,
        source="upload",
        document_type="commercial_invoice",
        status=status,
        retention_hold=hold,
        created_at=datetime.now(UTC) - timedelta(days=age_days),
        updated_at=datetime.now(UTC),
    )
    db.add(document)
    db.flush()
    return document


def test_new_policy_is_non_destructive_by_default(client: TestClient, db: Session) -> None:
    org = db.info["org1"].id
    policy = retention.create_policy(
        db,
        organization_id=org,
        name=f"default-{uuid.uuid4().hex[:6]}",
        retain_days=365,
        mode="document_types",
        document_types=["commercial_invoice"],
        actor_id=db.info["user1"].id,
    )
    assert policy.enabled is False
    assert policy.allow_deletion is False


def test_dry_run_reports_candidates_without_deleting(client: TestClient, db: Session) -> None:
    org = db.info["org1"].id
    document = _document(db, org)
    policy = retention.create_policy(
        db,
        organization_id=org,
        name=f"dry-{uuid.uuid4().hex[:6]}",
        retain_days=30,
        mode="document_types",
        document_types=["commercial_invoice"],
        actor_id=db.info["user1"].id,
    )
    result = retention.evaluate(db, policy=policy, dry_run=True)
    assert result["expired"] == 1
    assert result["deleted"] == 0
    assert get_storage().exists(document.storage_key)
    assert document.retention_expires_on is not None
    assert db.query(RetentionEvent).filter_by(policy_id=policy.id).count() == 1


def test_preservation_hold_prevents_deletion(
    client: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "retention_deletion_enabled", True)
    org = db.info["org1"].id
    document = _document(db, org, hold=True)
    policy = retention.create_policy(
        db,
        organization_id=org,
        name=f"hold-{uuid.uuid4().hex[:6]}",
        retain_days=30,
        mode="document_types",
        document_types=["commercial_invoice"],
        actor_id=db.info["user1"].id,
    )
    retention.update_policy(db, policy=policy, enabled=True, allow_deletion=True)
    result = retention.evaluate(db, policy=policy, dry_run=False)
    assert result["preserved"] == 1
    assert result["deleted"] == 0
    assert get_storage().exists(document.storage_key)


def test_runtime_flag_blocks_destructive_retention(
    client: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "retention_deletion_enabled", False)
    org = db.info["org1"].id
    document = _document(db, org)
    policy = retention.create_policy(
        db,
        organization_id=org,
        name=f"flag-{uuid.uuid4().hex[:6]}",
        retain_days=30,
        mode="document_types",
        document_types=["commercial_invoice"],
        actor_id=db.info["user1"].id,
    )
    retention.update_policy(db, policy=policy, enabled=True, allow_deletion=True)
    assert policy.allow_deletion is False
    result = retention.evaluate(db, policy=policy, dry_run=False)
    assert result["deleted"] == 0
    assert get_storage().exists(document.storage_key)


def test_authorized_deletion_removes_file_row_and_audit(
    client: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "retention_deletion_enabled", True)
    org = db.info["org1"].id
    document = _document(db, org)
    storage_key = document.storage_key
    document_id = document.id
    policy = retention.create_policy(
        db,
        organization_id=org,
        name=f"delete-{uuid.uuid4().hex[:6]}",
        retain_days=30,
        mode="document_types",
        document_types=["commercial_invoice"],
        actor_id=db.info["user1"].id,
    )
    retention.update_policy(db, policy=policy, enabled=True, allow_deletion=True)
    result = retention.evaluate(db, policy=policy, dry_run=False, actor_id=db.info["user1"].id)
    assert result["deleted"] == 1
    assert get_storage().exists(storage_key) is False
    assert db.get(Document, document_id) is None
    assert (
        db.query(AuditEvent)
        .filter_by(action="document.retention_deleted", entity_id=document_id)
        .count()
        == 1
    )


def test_unexpired_documents_are_not_candidates(client: TestClient, db: Session) -> None:
    org = db.info["org1"].id
    _document(db, org, age_days=5)
    policy = retention.create_policy(
        db,
        organization_id=org,
        name=f"fresh-{uuid.uuid4().hex[:6]}",
        retain_days=30,
        mode="document_types",
        document_types=["commercial_invoice"],
        actor_id=db.info["user1"].id,
    )
    result = retention.evaluate(db, policy=policy, dry_run=True)
    assert result["expired"] == 0
    assert result["candidates"] == 0
