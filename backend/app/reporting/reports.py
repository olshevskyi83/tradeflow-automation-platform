"""Report payload construction, durable generation and scheduled execution."""

import hashlib
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.core.config import get_settings
from backend.app.models import ReportDefinition, ReportExecution
from backend.app.reporting import exports, service
from backend.app.reporting.aggregations import Filters
from backend.app.reporting.periods import Period, previous_period

KIND_SECTIONS: dict[str, list[str]] = {
    "dashboard_summary": [
        "procurement",
        "suppliers",
        "logistics",
        "finance",
        "documents",
        "integrations",
        "exceptions",
    ],
    "procurement_performance": ["procurement"],
    "supplier_performance": ["suppliers"],
    "shipment_performance": ["logistics"],
    "transport_costs": ["logistics", "finance"],
    "financial_reconciliation": ["finance"],
    "document_processing": ["documents"],
    "integration_reliability": ["integrations"],
    "operational_discrepancies": ["exceptions", "procurement", "logistics"],
}
KIND_TITLES = {
    "dashboard_summary": "Management summary",
    "procurement_performance": "Procurement performance",
    "supplier_performance": "Supplier performance",
    "shipment_performance": "Shipment performance",
    "transport_costs": "Transport costs",
    "financial_reconciliation": "Financial reconciliation",
    "document_processing": "Document processing",
    "integration_reliability": "Integration reliability",
    "operational_discrepancies": "Operational discrepancies",
}


class ReportError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


def build_payload(
    db: Session,
    *,
    organization_id: uuid.UUID,
    kind: str,
    period: Period,
    filters: Filters,
    export_format: str = "json",
) -> dict[str, Any]:
    """Compose one report payload from the same aggregation path the dashboard uses."""
    if kind not in KIND_SECTIONS:
        raise ReportError("unknown_report_kind", f"kind must be one of {', '.join(KIND_SECTIONS)}")
    composed = service.dashboard(
        db, organization_id=organization_id, period=period, filters=filters
    )
    sections = []
    used_metrics: dict[str, dict[str, str]] = {}
    for name in KIND_SECTIONS[kind]:
        group = composed["groups"][name]
        metrics = []
        for metric_id, metric in group["metrics"].items():
            definition = metric["definition"]
            used_metrics[metric_id] = definition
            metrics.append(
                {
                    "metric": metric_id,
                    "label": definition["label"],
                    "definition": definition["definition"],
                    "value": metric["value"],
                    "previous_value": metric["previous_value"],
                    "change": metric["change"],
                }
            )
        sections.append({"name": group["label"], "metrics": metrics})
    return {
        "report": {
            "kind": kind,
            "title": KIND_TITLES[kind],
            "organization_id": str(organization_id),
            "period": composed["period"],
            "previous_period": composed["previous_period"],
            "completeness": composed["completeness"],
            "filters": composed["filters"],
            "reporting_currency": composed["reporting_currency"]["base"],
            "generated_at_utc": datetime.now(UTC).isoformat(),
            "export_format": export_format,
            "freshness": composed["freshness"],
        },
        "sections": sections,
        "definitions": used_metrics,
    }


def generate(
    db: Session,
    *,
    organization_id: uuid.UUID,
    kind: str,
    period: Period,
    filters: Filters,
    export_format: str,
    actor_id: uuid.UUID | None,
    trigger: str = "manual",
    definition_id: uuid.UUID | None = None,
) -> ReportExecution:
    """Generate a report once, persisting a durable execution record and its artefact."""
    comparison = previous_period(period)
    execution = ReportExecution(
        organization_id=organization_id,
        definition_id=definition_id,
        kind=kind,
        export_format=export_format,
        status="running",
        trigger=trigger,
        period_start=period.start,
        period_end=period.end,
        comparison_start=comparison.start,
        comparison_end=comparison.end,
        reporting_currency=get_settings().procurement_base_currency,
        filters=filters.as_dict(),
        requested_by_id=actor_id,
        started_at=datetime.now(UTC),
    )
    db.add(execution)
    db.flush()
    started = time.perf_counter()
    try:
        payload = build_payload(
            db,
            organization_id=organization_id,
            kind=kind,
            period=period,
            filters=filters,
            export_format=export_format,
        )
        _, rows = exports.flatten(payload)
        content, file_name, content_type = exports.render(export_format, payload, slug=kind)
        execution.status = "succeeded"
        execution.payload = content
        execution.size_bytes = len(content)
        execution.checksum = hashlib.sha256(content).hexdigest()
        execution.file_name = file_name
        execution.content_type = content_type
        execution.row_count = len(rows)
        execution.metric_definitions = payload["definitions"]
    except Exception as exc:
        execution.status = "failed"
        execution.error_code = str(getattr(exc, "code", type(exc).__name__))[:60]
        execution.error_message = str(getattr(exc, "message", exc))[:500]
        execution.completed_at = datetime.now(UTC)
        execution.duration_ms = int((time.perf_counter() - started) * 1000)
        db.flush()
        raise
    execution.completed_at = datetime.now(UTC)
    execution.duration_ms = int((time.perf_counter() - started) * 1000)
    db.flush()
    return execution


def create_definition(
    db: Session,
    *,
    organization_id: uuid.UUID,
    actor_id: uuid.UUID | None,
    payload: dict[str, Any],
) -> ReportDefinition:
    """Create a reusable report definition, optionally with a schedule."""
    name = str(payload.get("name") or "").strip()
    if not name:
        raise ReportError("name_required", "report name is required")
    kind = str(payload.get("kind") or "")
    if kind not in KIND_SECTIONS:
        raise ReportError("unknown_report_kind", f"kind must be one of {', '.join(KIND_SECTIONS)}")
    export_format = str(payload.get("export_format") or "json")
    if export_format not in exports.CONTENT_TYPES:
        raise ReportError("unsupported_format", "export format must be pdf, csv, xlsx or json")
    interval = payload.get("cron_interval_hours")
    if interval is not None and int(interval) < 1:
        raise ReportError("invalid_interval", "cron_interval_hours must be at least 1")
    if db.scalar(
        select(ReportDefinition.id).where(
            ReportDefinition.organization_id == organization_id,
            ReportDefinition.name == name,
        )
    ):
        raise ReportError("duplicate_name", "a report definition with this name exists")
    schedule_enabled = bool(payload.get("schedule_enabled"))
    now = datetime.now(UTC)
    definition = ReportDefinition(
        organization_id=organization_id,
        name=name,
        kind=kind,
        description=payload.get("description"),
        export_format=export_format,
        period_days=int(payload.get("period_days") or 30),
        filters=payload.get("filters") or {},
        cron_interval_hours=int(interval) if interval is not None else None,
        schedule_enabled=schedule_enabled,
        next_run_at=(
            now + timedelta(hours=int(interval))
            if interval is not None and schedule_enabled
            else None
        ),
        created_by_id=actor_id,
    )
    db.add(definition)
    db.flush()
    return definition


def run_due(
    db: Session, *, now: datetime | None = None, organization_id: uuid.UUID | None = None
) -> list[ReportExecution]:
    """Generate every due scheduled report; invoked by the API and local verification."""
    moment = now or datetime.now(UTC)
    query = select(ReportDefinition).where(
        ReportDefinition.schedule_enabled.is_(True),
        ReportDefinition.cron_interval_hours.is_not(None),
    )
    if organization_id is not None:
        query = query.where(ReportDefinition.organization_id == organization_id)
    executions: list[ReportExecution] = []
    for definition in db.scalars(query).all():
        if definition.next_run_at is not None and definition.next_run_at > moment:
            continue
        period_days = definition.period_days or 30
        period = Period(
            start=moment.date() - timedelta(days=period_days - 1),
            end=moment.date(),
            label=f"last_{period_days}_days",
        )
        supplier = definition.filters.get("supplier_id")
        filters = Filters(
            supplier_id=uuid.UUID(str(supplier)) if supplier else None,
            status=definition.filters.get("status"),
            currency=definition.filters.get("currency"),
            mode=definition.filters.get("mode"),
        )
        execution = generate(
            db,
            organization_id=definition.organization_id,
            kind=definition.kind,
            period=period,
            filters=filters,
            export_format=definition.export_format,
            actor_id=None,
            trigger="scheduled",
            definition_id=definition.id,
        )
        definition.last_run_at = moment
        definition.next_run_at = moment + timedelta(hours=definition.cron_interval_hours or 24)
        db.flush()
        executions.append(execution)
    return executions
