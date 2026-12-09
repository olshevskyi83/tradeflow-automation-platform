"""Multi-currency procurement reconciliation with reproducible rate snapshots."""

import uuid
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.core.config import get_settings
from backend.app.models import (
    ERPRecordMapping,
    PurchaseOrder,
    ReconciliationLine,
    ReconciliationRecord,
    SupplierConfirmation,
    SupplierConfirmationLine,
)
from backend.app.procurement import fx
from backend.app.procurement.discrepancies import raise_discrepancy
from backend.app.procurement.financial import percentage_change, quantize_money, to_decimal
from backend.app.procurement.orders import order_lines
from backend.app.procurement.service import audit, next_number, utc_now


def _totals(db: Session, order: PurchaseOrder):
    snapshot = order.approved_snapshot or {}
    order_total = Decimal(str(snapshot.get("total_amount", order.total_amount)))
    confirmation = db.scalar(
        select(SupplierConfirmation)
        .where(
            SupplierConfirmation.organization_id == order.organization_id,
            SupplierConfirmation.order_id == order.id,
        )
        .order_by(SupplierConfirmation.received_at.desc())
    )
    confirmed_total = (
        Decimal(str(confirmation.total_amount))
        if confirmation is not None and confirmation.total_amount is not None
        else None
    )
    mapping = db.scalar(
        select(ERPRecordMapping).where(
            ERPRecordMapping.organization_id == order.organization_id,
            ERPRecordMapping.order_id == order.id,
        )
    )
    return order_total, confirmation, confirmed_total, mapping


def create_reconciliation(
    db: Session,
    *,
    order: PurchaseOrder,
    actor_id: uuid.UUID | None,
    report_currency: str | None = None,
    rate_date: date | None = None,
    tolerance_percent: Decimal | str | None = None,
    correlation_id: str | None = None,
) -> ReconciliationRecord:
    """Reconcile order, confirmation and ERP totals in one frozen, reproducible snapshot."""
    settings = get_settings()
    report = (report_currency or settings.procurement_base_currency).upper()
    on_date = rate_date or utc_now().date()
    tolerance = (
        to_decimal(tolerance_percent, field="tolerance_percent")
        if tolerance_percent is not None
        else settings.procurement_tolerance_percent
    )
    order_total, confirmation, confirmed_total, mapping = _totals(db, order)
    status = "balanced"
    difference = Decimal("0")
    difference_percent = Decimal("0")
    converted_total = order_total
    rate_snapshot: dict[str, Any] = {}
    try:
        converted_total, resolution = fx.convert(
            db, amount=order_total, base=order.currency_code, quote=report, on_date=on_date
        )
        rate_snapshot = resolution.as_snapshot()
        if resolution.stale:
            status = "stale_rate"
    except fx.FxError as exc:
        status = "missing_rate"
        rate_snapshot = {"path": "missing_rate", "error": exc.code}
    if confirmation is not None:
        if confirmation.currency_code and confirmation.currency_code != order.currency_code:
            status = "currency_mismatch"
        if confirmed_total is not None:
            difference = quantize_money(confirmed_total - order_total, currency=order.currency_code)
            difference_percent = percentage_change(order_total, confirmed_total)
    if status in {"balanced", "stale_rate"} and difference != 0:
        status = "within_tolerance" if abs(difference_percent) <= tolerance else "breach"
    record = ReconciliationRecord(
        organization_id=order.organization_id,
        order_id=order.id,
        reconciliation_number=next_number(
            db, organization_id=order.organization_id, kind="reconciliation", prefix="REC"
        ),
        base_currency=order.currency_code,
        report_currency=report,
        rate_date=on_date,
        status=status,
        order_total=order_total,
        confirmed_total=confirmed_total,
        erp_total=order_total if mapping else None,
        converted_total=converted_total,
        expected_total=order_total,
        difference=difference,
        difference_percent=difference_percent,
        tolerance_percent=tolerance,
        rate_snapshot=rate_snapshot,
        created_by_id=actor_id,
    )
    db.add(record)
    db.flush()
    _build_lines(db, record, order, confirmation, mapping, rate_snapshot, report)
    if status in {"missing_rate", "stale_rate"}:
        raise_discrepancy(
            db,
            order=order,
            category=(
                "missing_exchange_rate" if status == "missing_rate" else "stale_exchange_rate"
            ),
            severity="high",
            original={"currency": order.currency_code, "report": report},
            confirmed={"status": status, "rate_date": on_date.isoformat()},
        )
    elif status == "breach":
        raise_discrepancy(
            db,
            order=order,
            category="total_mismatch",
            severity="blocking",
            original={"order_total": str(order_total)},
            confirmed={"confirmed_total": str(confirmed_total)},
            difference=difference,
            requires_reapproval=True,
        )
    db.flush()
    audit(
        db,
        organization_id=order.organization_id,
        actor_id=actor_id,
        action="procurement.reconciliation.created",
        entity_type="reconciliation_record",
        entity_id=record.id,
        correlation_id=correlation_id,
        metadata={
            "status": status,
            "base_currency": order.currency_code,
            "report_currency": report,
            "difference": str(difference),
        },
    )
    return record


def _build_lines(
    db: Session,
    record: ReconciliationRecord,
    order: PurchaseOrder,
    confirmation: SupplierConfirmation | None,
    mapping: ERPRecordMapping | None,
    rate_snapshot: dict[str, Any],
    report_currency: str,
) -> None:
    """Persist per-line reconciliation values with the exact rate used."""
    rate = Decimal(str(rate_snapshot["rate"])) if rate_snapshot.get("rate") else None
    confirmed = {}
    if confirmation is not None:
        for line in db.scalars(
            select(SupplierConfirmationLine).where(
                SupplierConfirmationLine.organization_id == order.organization_id,
                SupplierConfirmationLine.confirmation_id == confirmation.id,
            )
        ).all():
            confirmed[line.supplier_sku] = line
    for index, line in enumerate(order_lines(db, order), start=1):
        confirmed_line = confirmed.get(line.supplier_sku)
        difference = (
            quantize_money(
                confirmed_line.line_amount - line.line_amount, currency=order.currency_code
            )
            if confirmed_line is not None
            else None
        )
        db.add(
            ReconciliationLine(
                organization_id=order.organization_id,
                reconciliation_id=record.id,
                line_number=index,
                supplier_sku=line.supplier_sku,
                source_currency=order.currency_code,
                original_amount=line.line_amount,
                rate=rate,
                converted_amount=(
                    quantize_money(Decimal(line.line_amount) * rate, currency=report_currency)
                    if rate is not None
                    else None
                ),
                expected_amount=line.line_amount,
                confirmed_amount=confirmed_line.line_amount if confirmed_line else None,
                erp_amount=line.line_amount if mapping else None,
                difference=difference,
                status="difference" if difference else "matched",
            )
        )
    db.flush()


def reconciliation_history(db: Session, *, organization_id: uuid.UUID, order_id=None):
    query = select(ReconciliationRecord).where(
        ReconciliationRecord.organization_id == organization_id
    )
    if order_id is not None:
        query = query.where(ReconciliationRecord.order_id == order_id)
    return list(db.scalars(query.order_by(ReconciliationRecord.created_at.desc())).all())
