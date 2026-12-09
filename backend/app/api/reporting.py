"""Organization-scoped reporting API: dashboard, analytics, drill-down and exports."""

import uuid
from datetime import UTC, date, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.api.common import Page
from backend.app.core.database import get_db
from backend.app.models import ReportDefinition, ReportExecution, User
from backend.app.reporting import drilldown as drilldown_service
from backend.app.reporting import exports as export_service
from backend.app.reporting import reports as report_service
from backend.app.reporting import service as reporting_service
from backend.app.reporting.aggregations import Filters
from backend.app.reporting.metrics import metric_catalog
from backend.app.reporting.periods import PeriodError, resolve_period
from backend.app.security.auth import require

router = APIRouter(prefix="/api/v1/reporting", tags=["reporting"])

Reader = Annotated[User, Depends(require("report.read"))]
Exporter = Annotated[User, Depends(require("report.export"))]
Manager = Annotated[User, Depends(require("report.manage"))]

WORKSPACES = (
    "procurement_performance",
    "supplier_performance",
    "shipment_performance",
    "transport_costs",
    "financial_reconciliation",
    "document_processing",
    "integration_reliability",
    "operational_discrepancies",
)


class ReportRequest(BaseModel):
    kind: Literal[
        "dashboard_summary",
        "procurement_performance",
        "supplier_performance",
        "shipment_performance",
        "transport_costs",
        "financial_reconciliation",
        "document_processing",
        "integration_reliability",
        "operational_discrepancies",
    ] = "dashboard_summary"
    export_format: Literal["pdf", "csv", "xlsx", "json"] = "json"
    preset: str | None = None
    start: date | None = None
    end: date | None = None
    supplier_id: uuid.UUID | None = None
    status: str | None = Field(default=None, max_length=40)
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    mode: str | None = Field(default=None, max_length=10)


class DefinitionRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    kind: str = Field(min_length=1, max_length=40)
    export_format: Literal["pdf", "csv", "xlsx", "json"] = "json"
    description: str | None = Field(default=None, max_length=400)
    period_days: int = Field(default=30, ge=1, le=731)
    cron_interval_hours: int | None = Field(default=None, ge=1, le=720)
    schedule_enabled: bool = False
    filters: dict[str, Any] = Field(default_factory=dict)


def _correlation(request: Request) -> str:
    return getattr(request.state, "correlation_id", "unknown")


def _error(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status, detail=f"{code}: {message}")


def _handle(exc: Exception) -> HTTPException:
    if isinstance(
        exc,
        (
            PeriodError,
            export_service.ExportError,
            report_service.ReportError,
            drilldown_service.DrilldownError,
        ),
    ):
        code = exc.code
    else:
        raise exc
    status = 404 if "not_found" in code else 409 if "duplicate" in code else 422
    return _error(status, code, getattr(exc, "message", str(exc)))


def _resolve(start: date | None, end: date | None, preset: str | None):
    try:
        return resolve_period(start=start, end=end, preset=preset)
    except PeriodError as exc:
        raise _handle(exc) from exc


def _filters(
    supplier_id: uuid.UUID | None, status: str | None, currency: str | None, mode: str | None
) -> Filters:
    return Filters(
        supplier_id=supplier_id,
        status=status,
        currency=currency.upper() if currency else None,
        mode=mode,
    )


@router.get("/overview")
def overview(
    db: Annotated[Session, Depends(get_db)],
    user: Reader,
    preset: str | None = "last_30_days",
    start: date | None = None,
    end: date | None = None,
    supplier_id: uuid.UUID | None = None,
    status: str | None = None,
    currency: str | None = None,
    mode: str | None = None,
) -> dict[str, Any]:
    """Authoritative management dashboard with previous-period comparison."""
    period = _resolve(start, end, preset)
    return reporting_service.dashboard(
        db,
        organization_id=user.organization_id,
        period=period,
        filters=_filters(supplier_id, status, currency, mode),
    )


@router.get("/metrics")
def metrics(user: Reader) -> dict[str, Any]:
    """Metric catalogue with explicit definitions used by every screen and export."""
    return {"items": metric_catalog()}


@router.get("/analytics/{workspace}")
def analytics(
    workspace: str,
    db: Annotated[Session, Depends(get_db)],
    user: Reader,
    preset: str | None = "last_30_days",
    start: date | None = None,
    end: date | None = None,
    supplier_id: uuid.UUID | None = None,
    status: str | None = None,
    currency: str | None = None,
    mode: str | None = None,
) -> dict[str, Any]:
    """Workspace view: metrics, breakdowns, series and definitions for one reporting area."""
    if workspace not in WORKSPACES:
        raise _error(404, "workspace_not_found", f"unknown workspace {workspace!r}")
    period = _resolve(start, end, preset)
    filters = _filters(supplier_id, status, currency, mode)
    payload = reporting_service.dashboard(
        db, organization_id=user.organization_id, period=period, filters=filters
    )
    domain = reporting_service.WORKSpace_DOMAIN[workspace]
    if domain is None:
        groups = payload["groups"]
    else:
        groups = {domain: payload["groups"][domain]}
    if workspace == "transport_costs":
        groups = {"finance": payload["groups"]["finance"], **groups}
    return {
        "workspace": workspace,
        "generated_at_utc": payload["generated_at_utc"],
        "period": payload["period"],
        "previous_period": payload["previous_period"],
        "completeness": payload["completeness"],
        "filters": payload["filters"],
        "freshness": payload["freshness"],
        "groups": groups,
    }


@router.get("/drilldown")
def drilldown(
    db: Annotated[Session, Depends(get_db)],
    user: Reader,
    metric: str,
    preset: str | None = "last_30_days",
    start: date | None = None,
    end: date | None = None,
    supplier_id: uuid.UUID | None = None,
    status: str | None = None,
    currency: str | None = None,
    mode: str | None = None,
    sort: str = "created_at",
    direction: Literal["asc", "desc"] = "desc",
    page: Annotated[Page, Depends()] = Page(limit=25),
) -> dict[str, Any]:
    """Record-level drill-down for one metric, bounded and organization-scoped."""
    period = _resolve(start, end, preset)
    limit = min(page.limit, drilldown_service.MAX_LIMIT)
    try:
        builder = drilldown_service.resolve(metric)
        outcome = builder(
            db,
            user.organization_id,
            period,
            _filters(supplier_id, status, currency, mode),
            limit=limit,
            offset=page.offset,
            sort=sort,
            direction=direction,
        )
    except (drilldown_service.DrilldownError, PeriodError) as exc:
        raise _handle(exc) from exc
    return outcome.as_dict()


@router.post("/reports", status_code=201)
def generate_report(
    payload: ReportRequest,
    db: Annotated[Session, Depends(get_db)],
    user: Exporter,
) -> dict[str, Any]:
    """Generate a report, persist the execution and return its metadata."""
    period = _resolve(payload.start, payload.end, payload.preset)
    try:
        execution = report_service.generate(
            db,
            organization_id=user.organization_id,
            kind=payload.kind,
            period=period,
            filters=_filters(payload.supplier_id, payload.status, payload.currency, payload.mode),
            export_format=payload.export_format,
            actor_id=user.id,
            trigger="manual",
        )
        db.commit()
    except Exception as exc:
        db.rollback()
        raise _handle(exc) from exc
    return _execution_view(execution)


@router.get("/reports/executions")
def executions(
    db: Annotated[Session, Depends(get_db)],
    user: Reader,
    kind: str | None = None,
    status: str | None = None,
    page: Annotated[Page, Depends()] = Page(),
) -> dict[str, Any]:
    query = select(ReportExecution).where(ReportExecution.organization_id == user.organization_id)
    if kind:
        query = query.where(ReportExecution.kind == kind)
    if status:
        query = query.where(ReportExecution.status == status)
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = db.scalars(
        query.order_by(ReportExecution.created_at.desc()).limit(page.limit).offset(page.offset)
    ).all()
    return {"items": [_execution_view(row) for row in rows], "total": total}


@router.get("/reports/executions/{execution_id}/download")
def download(
    execution_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    user: Exporter,
) -> Response:
    execution = db.scalar(
        select(ReportExecution).where(
            ReportExecution.organization_id == user.organization_id,
            ReportExecution.id == execution_id,
        )
    )
    if execution is None:
        raise _error(404, "execution_not_found", "report execution was not found")
    if execution.status != "succeeded" or execution.payload is None:
        raise _error(409, "execution_incomplete", "report artefact is not available")
    return Response(
        content=execution.payload,
        media_type=execution.content_type or "application/octet-stream",
        headers={
            "Content-Disposition": f'attachment; filename="{execution.file_name or "report"}"',
            "X-Report-Checksum": execution.checksum or "",
            "X-Report-Generated-At": execution.generated_at.isoformat(),
        },
    )


def _execution_view(execution: ReportExecution) -> dict[str, Any]:
    return {
        "id": str(execution.id),
        "definition_id": str(execution.definition_id) if execution.definition_id else None,
        "kind": execution.kind,
        "export_format": execution.export_format,
        "status": execution.status,
        "trigger": execution.trigger,
        "period_start": execution.period_start.isoformat(),
        "period_end": execution.period_end.isoformat(),
        "comparison_start": (
            execution.comparison_start.isoformat() if execution.comparison_start else None
        ),
        "comparison_end": (
            execution.comparison_end.isoformat() if execution.comparison_end else None
        ),
        "reporting_currency": execution.reporting_currency,
        "filters": execution.filters,
        "file_name": execution.file_name,
        "content_type": execution.content_type,
        "size_bytes": execution.size_bytes,
        "row_count": execution.row_count,
        "duration_ms": execution.duration_ms,
        "checksum": execution.checksum,
        "error_code": execution.error_code,
        "generated_at": execution.generated_at.isoformat(),
    }


@router.get("/definitions")
def list_definitions(
    db: Annotated[Session, Depends(get_db)],
    user: Reader,
) -> dict[str, Any]:
    rows = db.scalars(
        select(ReportDefinition)
        .where(ReportDefinition.organization_id == user.organization_id)
        .order_by(ReportDefinition.name)
    ).all()
    return {"items": [_definition_view(row) for row in rows], "total": len(rows)}


@router.post("/definitions", status_code=201)
def create_definition(
    payload: DefinitionRequest,
    db: Annotated[Session, Depends(get_db)],
    user: Manager,
) -> dict[str, Any]:
    try:
        definition = report_service.create_definition(
            db,
            organization_id=user.organization_id,
            actor_id=user.id,
            payload=payload.model_dump(),
        )
        db.commit()
    except Exception as exc:
        db.rollback()
        raise _handle(exc) from exc
    return _definition_view(definition)


@router.post("/definitions/{definition_id}/run", status_code=201)
def run_definition(
    definition_id: uuid.UUID,
    db: Annotated[Session, Depends(get_db)],
    user: Exporter,
) -> dict[str, Any]:
    """Run a saved report definition immediately with its stored filters."""
    definition = db.scalar(
        select(ReportDefinition).where(
            ReportDefinition.organization_id == user.organization_id,
            ReportDefinition.id == definition_id,
        )
    )
    if definition is None:
        raise _error(404, "definition_not_found", "report definition was not found")
    period = _resolve(None, None, f"last_{definition.period_days}_days")
    filters = _filters(
        uuid.UUID(str(definition.filters["supplier_id"]))
        if definition.filters.get("supplier_id")
        else None,
        definition.filters.get("status"),
        definition.filters.get("currency"),
        definition.filters.get("mode"),
    )
    try:
        execution = report_service.generate(
            db,
            organization_id=user.organization_id,
            kind=definition.kind,
            period=period,
            filters=filters,
            export_format=definition.export_format,
            actor_id=user.id,
            trigger="manual",
            definition_id=definition.id,
        )
        definition.last_run_at = datetime.now(UTC)
        db.commit()
    except Exception as exc:
        db.rollback()
        raise _handle(exc) from exc
    return _execution_view(execution)


@router.post("/schedules/run")
def run_schedules(
    db: Annotated[Session, Depends(get_db)],
    user: Manager,
) -> dict[str, Any]:
    """Generate all due scheduled reports for this organization and advance their next run."""
    try:
        executions = report_service.run_due(db, organization_id=user.organization_id)
        db.commit()
    except Exception as exc:
        db.rollback()
        raise _handle(exc) from exc
    return {"generated": len(executions), "items": [_execution_view(row) for row in executions]}


def _definition_view(definition: ReportDefinition) -> dict[str, Any]:
    return {
        "id": str(definition.id),
        "name": definition.name,
        "kind": definition.kind,
        "description": definition.description,
        "export_format": definition.export_format,
        "period_days": definition.period_days,
        "filters": definition.filters,
        "cron_interval_hours": definition.cron_interval_hours,
        "schedule_enabled": definition.schedule_enabled,
        "last_run_at": definition.last_run_at.isoformat() if definition.last_run_at else None,
        "next_run_at": definition.next_run_at.isoformat() if definition.next_run_at else None,
    }
