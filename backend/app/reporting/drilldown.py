"""Bounded drill-down queries behind each dashboard metric."""

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.models import (
    ApprovalRequest,
    Document,
    DocumentProcessingJob,
    IntegrationConnection,
    IntegrationExecution,
    LogisticsDiscrepancy,
    ProcurementDiscrepancy,
    PurchaseOrder,
    ReconciliationRecord,
    Shipment,
    ShipmentCostLine,
    SupplierDiscrepancy,
)
from backend.app.reporting.aggregations import RESOLVED_DISCREPANCY, Filters, window
from backend.app.reporting.domains import order_filters, shipment_filters
from backend.app.reporting.periods import Period

MAX_LIMIT = 200


class DrilldownError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


@dataclass(frozen=True)
class Drilldown:
    metric: str
    columns: list[str]
    rows: list[dict[str, Any]]
    total: int
    limit: int
    offset: int
    sort: str
    direction: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "metric": self.metric,
            "columns": self.columns,
            "items": self.rows,
            "total": self.total,
            "limit": self.limit,
            "offset": self.offset,
            "sort": self.sort,
            "direction": self.direction,
        }


def result(
    metric: str,
    columns: list[str],
    rows: list[dict[str, Any]],
    total: int,
    limit: int,
    offset: int,
    sort: str,
    direction: str,
) -> Drilldown:
    return Drilldown(metric, columns, rows, int(total), limit, offset, sort, direction)


def paged(
    db: Session, query, column, *, limit: int, offset: int, direction: str
) -> tuple[list[Any], int]:
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    ordered = query.order_by(column.asc() if direction == "asc" else column.desc())
    return list(db.scalars(ordered.limit(limit).offset(offset)).all()), int(total)


def orders(
    db: Session,
    organization_id: uuid.UUID,
    period: Period,
    filters: Filters,
    *,
    limit: int,
    offset: int,
    sort: str,
    direction: str,
) -> Drilldown:
    columns = {
        "order_number": PurchaseOrder.order_number,
        "created_at": PurchaseOrder.created_at,
        "total_amount": PurchaseOrder.total_amount,
        "status": PurchaseOrder.status,
    }
    if sort not in columns:
        raise DrilldownError("invalid_sort", f"sort must be one of {', '.join(columns)}")
    query = select(PurchaseOrder).where(
        PurchaseOrder.organization_id == organization_id,
        window(PurchaseOrder.created_at, period),
        *order_filters(filters),
    )
    rows, total = paged(db, query, columns[sort], limit=limit, offset=offset, direction=direction)
    return result(
        "procurement.orders",
        ["order_number", "status", "currency_code", "total_amount", "created_at"],
        [
            {
                "id": str(row.id),
                "order_number": row.order_number,
                "status": row.status,
                "currency_code": row.currency_code,
                "total_amount": str(row.total_amount),
                "created_at": row.created_at.isoformat(),
            }
            for row in rows
        ],
        total,
        limit,
        offset,
        sort,
        direction,
    )


def pending_approvals(
    db: Session,
    organization_id: uuid.UUID,
    period: Period,
    filters: Filters,
    *,
    limit: int,
    offset: int,
    sort: str,
    direction: str,
) -> Drilldown:
    query = (
        select(ApprovalRequest, PurchaseOrder.order_number)
        .join(
            PurchaseOrder,
            (PurchaseOrder.id == ApprovalRequest.order_id)
            & (PurchaseOrder.organization_id == ApprovalRequest.organization_id),
        )
        .where(
            ApprovalRequest.organization_id == organization_id,
            ApprovalRequest.status == "pending",
            window(PurchaseOrder.created_at, period),
            *order_filters(filters),
        )
    )
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    ordered = query.order_by(
        ApprovalRequest.created_at.asc()
        if direction == "asc"
        else ApprovalRequest.created_at.desc()
    )
    rows = db.execute(ordered.limit(limit).offset(offset)).all()
    return result(
        "procurement.pending_approvals",
        ["order_number", "approvals_count", "required_approvals", "created_at"],
        [
            {
                "id": str(approval.id),
                "order_number": order_number,
                "approvals_count": approval.approvals_count,
                "required_approvals": approval.required_approvals,
                "created_at": approval.created_at.isoformat(),
            }
            for approval, order_number in rows
        ],
        total,
        limit,
        offset,
        sort,
        direction,
    )


def procurement_discrepancies(
    db: Session,
    organization_id: uuid.UUID,
    period: Period,
    filters: Filters,
    *,
    limit: int,
    offset: int,
    sort: str,
    direction: str,
) -> Drilldown:
    query = select(ProcurementDiscrepancy).where(
        ProcurementDiscrepancy.organization_id == organization_id,
        window(ProcurementDiscrepancy.created_at, period),
        ProcurementDiscrepancy.status.not_in(RESOLVED_DISCREPANCY),
    )
    rows, total = paged(
        db,
        query,
        ProcurementDiscrepancy.detected_at,
        limit=limit,
        offset=offset,
        direction=direction,
    )
    return result(
        "procurement.open_discrepancies",
        ["category", "severity", "supplier_sku", "status", "detected_at"],
        [
            {
                "id": str(row.id),
                "order_id": str(row.order_id),
                "category": row.category,
                "severity": row.severity,
                "supplier_sku": row.supplier_sku,
                "status": row.status,
                "detected_at": row.detected_at.isoformat(),
            }
            for row in rows
        ],
        total,
        limit,
        offset,
        sort,
        direction,
    )


def shipments(
    db: Session,
    organization_id: uuid.UUID,
    period: Period,
    filters: Filters,
    *,
    limit: int,
    offset: int,
    sort: str,
    direction: str,
) -> Drilldown:
    query = select(Shipment).where(
        Shipment.organization_id == organization_id,
        window(Shipment.created_at, period),
        *shipment_filters(filters),
    )
    rows, total = paged(
        db, query, Shipment.created_at, limit=limit, offset=offset, direction=direction
    )
    return result(
        "logistics.active_shipments",
        ["shipment_number", "status", "mode", "planned_arrival", "transport_cost"],
        [
            {
                "id": str(row.id),
                "shipment_number": row.shipment_number,
                "status": row.status,
                "mode": row.mode,
                "planned_arrival": (
                    row.planned_arrival.isoformat() if row.planned_arrival else None
                ),
                "actual_arrival": (row.actual_arrival.isoformat() if row.actual_arrival else None),
                "currency_code": row.currency_code,
                "transport_cost": str(row.transport_cost),
                "created_at": row.created_at.isoformat(),
            }
            for row in rows
        ],
        total,
        limit,
        offset,
        sort,
        direction,
    )


def logistics_discrepancies(
    db: Session,
    organization_id: uuid.UUID,
    period: Period,
    filters: Filters,
    *,
    limit: int,
    offset: int,
    sort: str,
    direction: str,
) -> Drilldown:
    query = select(LogisticsDiscrepancy).where(
        LogisticsDiscrepancy.organization_id == organization_id,
        window(LogisticsDiscrepancy.created_at, period),
        LogisticsDiscrepancy.status.not_in(RESOLVED_DISCREPANCY),
    )
    rows, total = paged(
        db,
        query,
        LogisticsDiscrepancy.detected_at,
        limit=limit,
        offset=offset,
        direction=direction,
    )
    return result(
        "logistics.open_discrepancies",
        ["category", "severity", "status", "summary", "detected_at"],
        [
            {
                "id": str(row.id),
                "shipment_id": str(row.shipment_id),
                "category": row.category,
                "severity": row.severity,
                "status": row.status,
                "summary": row.summary,
                "detected_at": row.detected_at.isoformat(),
            }
            for row in rows
        ],
        total,
        limit,
        offset,
        sort,
        direction,
    )


def transport_costs(
    db: Session,
    organization_id: uuid.UUID,
    period: Period,
    filters: Filters,
    *,
    limit: int,
    offset: int,
    sort: str,
    direction: str,
) -> Drilldown:
    query = (
        select(ShipmentCostLine, Shipment.shipment_number)
        .join(
            Shipment,
            (Shipment.id == ShipmentCostLine.shipment_id)
            & (Shipment.organization_id == ShipmentCostLine.organization_id),
        )
        .where(
            ShipmentCostLine.organization_id == organization_id,
            window(ShipmentCostLine.created_at, period),
        )
    )
    if filters.currency:
        query = query.where(ShipmentCostLine.currency_code == filters.currency)
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    ordered = query.order_by(
        ShipmentCostLine.amount.asc() if direction == "asc" else ShipmentCostLine.amount.desc()
    )
    rows = db.execute(ordered.limit(limit).offset(offset)).all()
    return result(
        "logistics.transport_cost_by_currency",
        ["shipment_number", "cost_type", "amount", "currency_code", "rate_source"],
        [
            {
                "id": str(line.id),
                "shipment_number": shipment_number,
                "cost_type": line.cost_type,
                "amount": str(line.amount),
                "currency_code": line.currency_code,
                "exchange_rate": str(line.exchange_rate) if line.exchange_rate else None,
                "rate_source": line.rate_source,
                "base_amount": str(line.base_amount) if line.base_amount else None,
            }
            for line, shipment_number in rows
        ],
        total,
        limit,
        offset,
        sort,
        direction,
    )


def reconciliation_records(
    db: Session,
    organization_id: uuid.UUID,
    period: Period,
    filters: Filters,
    *,
    limit: int,
    offset: int,
    sort: str,
    direction: str,
) -> Drilldown:
    query = select(ReconciliationRecord).where(
        ReconciliationRecord.organization_id == organization_id,
        window(ReconciliationRecord.created_at, period),
    )
    rows, total = paged(
        db,
        query,
        ReconciliationRecord.created_at,
        limit=limit,
        offset=offset,
        direction=direction,
    )
    return result(
        "finance.financial_discrepancies",
        ["reconciliation_number", "status", "order_total", "difference", "report_currency"],
        [
            {
                "id": str(row.id),
                "reconciliation_number": row.reconciliation_number,
                "status": row.status,
                "order_total": str(row.order_total),
                "difference": str(row.difference),
                "report_currency": row.report_currency,
                "rate_date": row.rate_date.isoformat() if row.rate_date else None,
            }
            for row in rows
        ],
        total,
        limit,
        offset,
        sort,
        direction,
    )


def document_rows(
    db: Session,
    organization_id: uuid.UUID,
    period: Period,
    filters: Filters,
    *,
    limit: int,
    offset: int,
    sort: str,
    direction: str,
) -> Drilldown:
    query = select(Document).where(
        Document.organization_id == organization_id,
        window(Document.created_at, period),
    )
    if filters.status:
        query = query.where(Document.status == filters.status)
    rows, total = paged(
        db, query, Document.created_at, limit=limit, offset=offset, direction=direction
    )
    return result(
        "documents.processed",
        ["filename", "document_type", "status", "created_at"],
        [
            {
                "id": str(row.id),
                "filename": row.filename,
                "document_type": row.document_type,
                "status": row.status,
                "created_at": row.created_at.isoformat(),
            }
            for row in rows
        ],
        total,
        limit,
        offset,
        sort,
        direction,
    )


def failed_jobs(
    db: Session,
    organization_id: uuid.UUID,
    period: Period,
    filters: Filters,
    *,
    limit: int,
    offset: int,
    sort: str,
    direction: str,
) -> Drilldown:
    query = select(DocumentProcessingJob).where(
        DocumentProcessingJob.organization_id == organization_id,
        DocumentProcessingJob.status == "failed",
        window(DocumentProcessingJob.created_at, period),
    )
    rows, total = paged(
        db,
        query,
        DocumentProcessingJob.created_at,
        limit=limit,
        offset=offset,
        direction=direction,
    )
    return result(
        "documents.failed_jobs",
        ["document_id", "stage", "attempts", "error_code", "created_at"],
        [
            {
                "id": str(row.id),
                "document_id": str(row.document_id),
                "stage": row.stage,
                "attempts": row.attempts,
                "error_code": row.error_code,
                "created_at": row.created_at.isoformat(),
            }
            for row in rows
        ],
        total,
        limit,
        offset,
        sort,
        direction,
    )


def integration_failures(
    db: Session,
    organization_id: uuid.UUID,
    period: Period,
    filters: Filters,
    *,
    limit: int,
    offset: int,
    sort: str,
    direction: str,
) -> Drilldown:
    query = (
        select(IntegrationExecution, IntegrationConnection.name, IntegrationConnection.kind)
        .join(
            IntegrationConnection,
            (IntegrationConnection.id == IntegrationExecution.connection_id)
            & (IntegrationConnection.organization_id == IntegrationExecution.organization_id),
        )
        .where(
            IntegrationExecution.organization_id == organization_id,
            IntegrationExecution.outcome == "failed",
            window(IntegrationExecution.created_at, period),
        )
    )
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    ordered = query.order_by(
        IntegrationExecution.created_at.asc()
        if direction == "asc"
        else IntegrationExecution.created_at.desc()
    )
    rows = db.execute(ordered.limit(limit).offset(offset)).all()
    return result(
        "integrations.recent_failures",
        ["connection", "mode", "outcome", "error_code", "created_at"],
        [
            {
                "id": str(execution.id),
                "connection": name or kind,
                "mode": execution.mode,
                "outcome": execution.outcome,
                "error_code": execution.error_code,
                "created_at": execution.created_at.isoformat(),
            }
            for execution, name, kind in rows
        ],
        total,
        limit,
        offset,
        sort,
        direction,
    )


def supplier_discrepancies(
    db: Session,
    organization_id: uuid.UUID,
    period: Period,
    filters: Filters,
    *,
    limit: int,
    offset: int,
    sort: str,
    direction: str,
) -> Drilldown:
    query = select(SupplierDiscrepancy).where(
        SupplierDiscrepancy.organization_id == organization_id,
        window(SupplierDiscrepancy.created_at, period),
    )
    rows, total = paged(
        db,
        query,
        SupplierDiscrepancy.detected_at,
        limit=limit,
        offset=offset,
        direction=direction,
    )
    return result(
        "suppliers.discrepancies",
        ["category", "severity", "supplier_sku", "status", "detected_at"],
        [
            {
                "id": str(row.id),
                "supplier_id": str(row.supplier_id) if row.supplier_id else None,
                "category": row.category,
                "severity": row.severity,
                "supplier_sku": row.supplier_sku,
                "status": row.status,
                "detected_at": row.detected_at.isoformat(),
            }
            for row in rows
        ],
        total,
        limit,
        offset,
        sort,
        direction,
    )


BUILDERS = {
    "procurement.orders": orders,
    "procurement.pending_approvals": pending_approvals,
    "procurement.open_discrepancies": procurement_discrepancies,
    "suppliers.discrepancies": supplier_discrepancies,
    "logistics.active_shipments": shipments,
    "logistics.delayed_shipments": shipments,
    "logistics.shipments_by_status": shipments,
    "logistics.shipments_by_mode": shipments,
    "logistics.open_discrepancies": logistics_discrepancies,
    "logistics.transport_cost_by_currency": transport_costs,
    "finance.financial_discrepancies": reconciliation_records,
    "finance.reconciled_orders": reconciliation_records,
    "documents.processed": document_rows,
    "documents.failed_jobs": failed_jobs,
    "integrations.recent_failures": integration_failures,
}


def resolve(metric: str):
    """Return the builder for a metric identifier or raise a stable error."""
    builder = BUILDERS.get(metric)
    if builder is None:
        raise DrilldownError(
            "drilldown_unavailable",
            f"metric {metric!r} has no record-level drill-down; available metrics: "
            + ", ".join(sorted(BUILDERS)),
        )
    return builder
