"""Import staging: batch creation, parsing, validation, reconciliation and application."""

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.core.config import get_settings
from backend.app.integrations.apply import apply_reconciled, deactivate_missing
from backend.app.integrations.catalog_profiles import get_profile
from backend.app.integrations.discrepancies import (
    CandidateDiscrepancy,
    detect_for_invalid,
    detect_for_record,
    persist,
)
from backend.app.integrations.normalization import normalize_record
from backend.app.integrations.parsers import ParsedCatalog, parse_catalog
from backend.app.integrations.reconciliation import (
    ReconciledRecord,
    existing_internal_skus,
    load_catalog_state,
    reconcile,
)
from backend.app.integrations.storage import checksum, store_import_file
from backend.app.integrations.types import IntegrationError, NormalizedCatalogRecord
from backend.app.models import (
    Currency,
    ImportBatch,
    ImportedCatalogRecord,
    ImportSourceFile,
    ImportValidationResult,
    IntegrationConnection,
    Supplier,
    SupplierDiscrepancy,
    SynchronizationCursor,
)

APPLICABLE_STATUSES = {"ready_to_apply", "review_required"}


@dataclass
class StagingOutcome:
    batch: ImportBatch
    parsed: ParsedCatalog | None = None
    results: list[ReconciledRecord] = field(default_factory=list)
    discrepancies: int = 0
    duplicate_of: uuid.UUID | None = None
    warnings: list[str] = field(default_factory=list)
    error_code: str | None = None


def _now() -> datetime:
    return datetime.now(UTC)


def allowed_currencies(db: Session) -> set[str]:
    return set(db.scalars(select(Currency.code).where(Currency.active.is_(True))).all())


def find_duplicate_file(
    db: Session, *, organization_id: uuid.UUID, sha256: str
) -> ImportSourceFile | None:
    return db.scalar(
        select(ImportSourceFile)
        .join(ImportBatch, ImportBatch.id == ImportSourceFile.batch_id)
        .where(
            ImportSourceFile.organization_id == organization_id,
            ImportSourceFile.sha256 == sha256,
            ImportBatch.status.in_(
                ("ready_to_apply", "review_required", "applied", "partially_applied")
            ),
        )
        .order_by(ImportSourceFile.created_at.desc())
    )


def create_batch(
    db: Session,
    *,
    connection: IntegrationConnection | None,
    supplier: Supplier,
    organization_id: uuid.UUID,
    source_type: str,
    filename: str,
    payload: bytes,
    mode: str = "full",
    created_by_id: uuid.UUID | None = None,
    execution_id: uuid.UUID | None = None,
    source_reference: str | None = None,
    idempotency_suffix: str | None = None,
) -> StagingOutcome:
    """Stage one source file: store, parse, validate, reconcile and detect discrepancies."""
    settings = get_settings()
    profile = get_profile(connection.parser_profile if connection else None)
    digest = checksum(payload)
    key = (
        f"{organization_id}:{source_type}:{digest}:{mode}:"
        f"{idempotency_suffix or uuid.uuid4().hex[:8]}"
    )
    batch = ImportBatch(
        organization_id=organization_id,
        connection_id=connection.id if connection else None,
        supplier_id=supplier.id,
        execution_id=execution_id,
        source_type=source_type,
        status="received",
        parser_profile=profile.name,
        mode=mode,
        created_by_id=created_by_id,
        idempotency_key=key[:200],
    )
    db.add(batch)
    db.flush()
    storage_key = store_import_file(
        organization_id=organization_id, batch_id=batch.id, filename=filename, payload=payload
    )
    duplicate = find_duplicate_file(db, organization_id=organization_id, sha256=digest)
    source_file = ImportSourceFile(
        organization_id=organization_id,
        batch_id=batch.id,
        filename=filename[:255],
        content_type=(
            "text/csv" if filename.lower().endswith(".csv") else "application/octet-stream"
        ),
        byte_size=len(payload),
        sha256=digest,
        storage_key=storage_key,
        source_reference=source_reference,
        retrieved_at=_now(),
        duplicate_of_id=duplicate.id if duplicate else None,
    )
    db.add(source_file)
    db.flush()
    if duplicate is not None:
        batch.status = "cancelled"
        batch.duplicate_of_id = duplicate.batch_id
        batch.error_code = "duplicate_source_file"
        batch.error_message = "an identical source file was already imported"
        db.flush()
        return StagingOutcome(batch=batch, duplicate_of=duplicate.batch_id, warnings=["duplicate"])
    try:
        parsed = parse_catalog(payload, profile, filename=filename)
    except IntegrationError as exc:
        batch.status = "failed"
        batch.error_code = exc.code
        batch.error_message = exc.message[:500]
        db.flush()
        return StagingOutcome(batch=batch, error_code=exc.code, warnings=[exc.message])
    batch.status = "validating"
    db.flush()
    currencies = allowed_currencies(db)
    normalized: list[NormalizedCatalogRecord] = []
    invalid_rows: list[tuple[int, str | None, list[tuple[str, str, str | None, str | None]]]] = []
    for raw in parsed.records:
        outcome = normalize_record(
            raw,
            profile=profile,
            allowed_currencies=currencies,
            default_currency=None,
        )
        if outcome.ok and outcome.record is not None:
            normalized.append(outcome.record)
        else:
            invalid_rows.append((raw.row_number, raw.supplier_sku, outcome.issues))
    state = load_catalog_state(db, organization_id=organization_id, supplier_id=supplier.id)
    internal = existing_internal_skus(db, organization_id=organization_id)
    results, summary, duplicates = reconcile(
        normalized, state=state, internal_skus=internal, mode=mode
    )
    all_results = [*results, *duplicates]
    discrepancy_count = _persist_records(
        db,
        batch=batch,
        connection=connection,
        supplier=supplier,
        results=all_results,
        invalid_rows=invalid_rows,
        parsed=parsed,
        summary=summary,
    )
    high_severity = db.scalar(
        select(SupplierDiscrepancy.id)
        .where(
            SupplierDiscrepancy.organization_id == organization_id,
            SupplierDiscrepancy.batch_id == batch.id,
            SupplierDiscrepancy.severity == "high",
        )
        .limit(1)
    )
    batch.status = "review_required" if high_severity else "ready_to_apply"
    batch.total_records = len(parsed.records)
    batch.valid_records = len(normalized)
    batch.invalid_records = len(invalid_rows)
    batch.discrepancy_count = discrepancy_count
    batch.records_inserted = 0
    batch.records_updated = 0
    batch.records_unchanged = summary["unchanged"]
    batch.records_skipped = summary["duplicate"] + summary["conflict"]
    db.flush()
    if len(parsed.records) > settings.integration_max_records:
        parsed.warnings.append("record limit reached; remaining rows were ignored")
    return StagingOutcome(
        batch=batch,
        parsed=parsed,
        results=all_results,
        discrepancies=discrepancy_count,
        warnings=parsed.warnings,
    )


def _persist_records(
    db: Session,
    *,
    batch: ImportBatch,
    connection: IntegrationConnection | None,
    supplier: Supplier,
    results: list[ReconciledRecord],
    invalid_rows: list[tuple[int, str | None, list[tuple[str, str, str | None, str | None]]]],
    parsed: ParsedCatalog,
    summary: dict[str, int],
) -> int:
    """Persist staged records, validation findings and discrepancies."""
    settings = get_settings()
    discrepancies = 0
    for result in results:
        record = result.record
        db.add(
            ImportedCatalogRecord(
                organization_id=batch.organization_id,
                batch_id=batch.id,
                row_number=record.row_number,
                external_key=record.supplier_sku,
                outcome=result.outcome,
                product_id=result.product_id,
                supplier_product_id=result.supplier_product_id,
                raw_values=dict(record.raw),
                normalized_values=record.normalized_values(),
                change_summary=list(result.changes),
                applied=False,
            )
        )
        db.flush()
        for candidate in detect_for_record(
            result,
            price_threshold_percent=settings.integration_price_threshold_percent,
            lead_time_threshold_days=settings.integration_lead_time_threshold_days,
        ):
            if (
                persist(
                    db,
                    organization_id=batch.organization_id,
                    supplier_id=supplier.id,
                    batch_id=batch.id,
                    connection_id=connection.id if connection else None,
                    candidate=candidate,
                )
                is not None
            ):
                discrepancies += 1
    for row_number, supplier_sku, issues in invalid_rows:
        staged = ImportedCatalogRecord(
            organization_id=batch.organization_id,
            batch_id=batch.id,
            row_number=row_number,
            external_key=supplier_sku,
            outcome="invalid",
            raw_values={"row": row_number, "supplier_sku": supplier_sku},
            normalized_values={},
            change_summary=[],
            applied=False,
            error_code=issues[0][0] if issues else "invalid_record",
        )
        db.add(staged)
        db.flush()
        for rule_id, field_name, message, raw_value in issues:
            db.add(
                ImportValidationResult(
                    organization_id=batch.organization_id,
                    batch_id=batch.id,
                    record_id=staged.id,
                    rule_id=rule_id,
                    severity="error",
                    field_name=field_name,
                    message=message[:300],
                    raw_value=(raw_value or "")[:200] or None,
                )
            )
            candidate = detect_for_invalid(
                supplier_sku=supplier_sku,
                rule_id=rule_id,
                field_name=field_name,
                message=message,
                raw_value=raw_value,
            )
            if candidate is not None and persist(
                db,
                organization_id=batch.organization_id,
                supplier_id=supplier.id,
                batch_id=batch.id,
                connection_id=connection.id if connection else None,
                candidate=candidate,
            ):
                discrepancies += 1
        db.flush()
    return discrepancies


def staged_results(db: Session, *, batch: ImportBatch) -> list[ReconciledRecord]:
    """Rebuild reconcilable results from persisted staging rows."""
    rows = db.scalars(
        select(ImportedCatalogRecord)
        .where(
            ImportedCatalogRecord.organization_id == batch.organization_id,
            ImportedCatalogRecord.batch_id == batch.id,
        )
        .order_by(ImportedCatalogRecord.row_number)
    ).all()
    results: list[ReconciledRecord] = []
    for row in rows:
        if row.outcome in {"invalid", "duplicate", "conflict"}:
            continue
        values = row.normalized_values or {}
        record = NormalizedCatalogRecord(
            supplier_sku=str(values.get("supplier_sku", row.external_key or "")),
            description=str(values.get("description", "")),
            unit=str(values.get("unit", "")),
            unit_price=Decimal(str(values.get("unit_price", "0"))),
            currency=str(values.get("currency", "")),
            lead_days=int(values.get("lead_days", 0)),
            effective_date=datetime.fromisoformat(str(values["effective_date"])).date()
            if values.get("effective_date")
            else datetime.now(UTC).date(),
            minimum_order_quantity=Decimal(str(values.get("minimum_order_quantity", "1"))),
            available=bool(values.get("available", True)),
            row_number=row.row_number,
            category=values.get("category"),
            hs_code=values.get("hs_code"),
            status=str(values.get("status", "active")),
            raw=row.raw_values or {},
        )
        results.append(
            ReconciledRecord(
                record=record,
                outcome=row.outcome,
                product_id=row.product_id,
                supplier_product_id=row.supplier_product_id,
                changes=list(row.change_summary or []),
            )
        )
    return results


@dataclass
class ApprovalOutcome:
    batch: ImportBatch
    inserted: int = 0
    updated: int = 0
    unchanged: int = 0
    deactivated: int = 0
    skipped: int = 0
    status: str = "applied"


def approve_batch(
    db: Session,
    *,
    batch: ImportBatch,
    supplier: Supplier,
    actor_id: uuid.UUID | None,
    cursor_resource: str | None = None,
    cursor_value: str | None = None,
) -> ApprovalOutcome:
    """Apply a staged batch transactionally and advance the cursor on success."""
    if batch.status not in APPLICABLE_STATUSES:
        raise IntegrationError(
            "invalid_batch_state", f"batch in state {batch.status} cannot be applied"
        )
    batch.status = "applying"
    db.flush()
    results = staged_results(db, batch=batch)
    outcome = apply_reconciled(db, batch=batch, results=results, supplier_id=supplier.id)
    deactivated = 0
    if batch.mode == "full":
        keep = {result.record.supplier_sku for result in results}
        deactivated = deactivate_missing(
            db, organization_id=batch.organization_id, supplier_id=supplier.id, keep=keep
        )
    batch.records_inserted = outcome.inserted
    batch.records_updated = outcome.updated + outcome.deactivated
    batch.records_unchanged = outcome.unchanged
    batch.records_skipped = outcome.skipped
    batch.applied_at = _now()
    batch.applied_by_id = actor_id
    batch.status = "applied" if not outcome.skipped else "partially_applied"
    for row in db.scalars(
        select(ImportedCatalogRecord).where(
            ImportedCatalogRecord.organization_id == batch.organization_id,
            ImportedCatalogRecord.batch_id == batch.id,
            ImportedCatalogRecord.outcome.in_(("new", "update", "unchanged", "discontinued")),
        )
    ).all():
        row.applied = True
    if cursor_resource and cursor_value is not None and batch.connection_id:
        cursor = db.scalar(
            select(SynchronizationCursor).where(
                SynchronizationCursor.organization_id == batch.organization_id,
                SynchronizationCursor.connection_id == batch.connection_id,
                SynchronizationCursor.resource == cursor_resource,
            )
        )
        if cursor is None:
            db.add(
                SynchronizationCursor(
                    organization_id=batch.organization_id,
                    connection_id=batch.connection_id,
                    resource=cursor_resource,
                    cursor_value=str(cursor_value),
                    last_execution_id=batch.execution_id,
                    advanced_at=_now(),
                )
            )
        else:
            cursor.cursor_value = str(cursor_value)
            cursor.last_execution_id = batch.execution_id
            cursor.advanced_at = _now()
    db.flush()
    return ApprovalOutcome(
        batch=batch,
        inserted=outcome.inserted,
        updated=outcome.updated,
        unchanged=outcome.unchanged,
        deactivated=deactivated + outcome.deactivated,
        skipped=outcome.skipped,
        status=batch.status,
    )


def preview(db: Session, *, batch: ImportBatch, limit: int = 50) -> dict[str, object]:
    """Server-side summary of proposed changes grouped by outcome."""
    rows = db.scalars(
        select(ImportedCatalogRecord)
        .where(
            ImportedCatalogRecord.organization_id == batch.organization_id,
            ImportedCatalogRecord.batch_id == batch.id,
        )
        .order_by(ImportedCatalogRecord.row_number)
        .limit(limit)
    ).all()
    counts: dict[str, int] = {}
    for outcome_name, _row_id in db.execute(
        select(ImportedCatalogRecord.outcome, ImportedCatalogRecord.id).where(
            ImportedCatalogRecord.organization_id == batch.organization_id,
            ImportedCatalogRecord.batch_id == batch.id,
        )
    ).all():
        counts[outcome_name] = counts.get(outcome_name, 0) + 1
    issues = db.scalars(
        select(ImportValidationResult)
        .where(
            ImportValidationResult.organization_id == batch.organization_id,
            ImportValidationResult.batch_id == batch.id,
        )
        .limit(200)
    ).all()
    return {
        "counts": counts,
        "sample": [
            {
                "row_number": row.row_number,
                "supplier_sku": row.external_key,
                "outcome": row.outcome,
                "changes": row.change_summary or [],
                "applied": row.applied,
            }
            for row in rows
        ],
        "issues": [
            {
                "rule_id": issue.rule_id,
                "severity": issue.severity,
                "field_name": issue.field_name,
                "message": issue.message,
                "raw_value": issue.raw_value,
                "record_id": issue.record_id,
            }
            for issue in issues
        ],
    }


def discrepancy_summary(
    db: Session, *, organization_id: uuid.UUID, batch_id: uuid.UUID
) -> dict[str, int]:
    counts: dict[str, int] = {}
    for category, _row_id in db.execute(
        select(SupplierDiscrepancy.category, SupplierDiscrepancy.id).where(
            SupplierDiscrepancy.organization_id == organization_id,
            SupplierDiscrepancy.batch_id == batch_id,
        )
    ).all():
        counts[category] = counts.get(category, 0) + 1
    return counts


def open_discrepancy_count(db: Session, *, organization_id: uuid.UUID) -> int:
    return len(
        db.scalars(
            select(SupplierDiscrepancy.id).where(
                SupplierDiscrepancy.organization_id == organization_id,
                SupplierDiscrepancy.status == "open",
            )
        ).all()
    )


def candidate_payload(candidate: CandidateDiscrepancy) -> dict[str, object]:
    """Sanitized discrepancy payload used by evidence collection and tests."""
    return {
        "category": candidate.category,
        "severity": candidate.severity,
        "supplier_sku": candidate.supplier_sku,
        "original_value": candidate.original_value,
        "proposed_value": candidate.proposed_value,
    }
