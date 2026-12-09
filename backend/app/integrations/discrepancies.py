"""Supplier discrepancy detection with configurable price and lead-time thresholds."""

import hashlib
import uuid
from dataclasses import dataclass, field
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.integrations.reconciliation import ReconciledRecord
from backend.app.models import SupplierDiscrepancy

SEVERITIES = ("info", "low", "medium", "high")


@dataclass
class CandidateDiscrepancy:
    category: str
    severity: str
    supplier_sku: str | None
    product_id: uuid.UUID | None
    original_value: dict[str, object] = field(default_factory=dict)
    proposed_value: dict[str, object] = field(default_factory=dict)

    def dedupe_key(self, supplier_id: uuid.UUID) -> str:
        material = "|".join(
            [
                str(supplier_id),
                self.category,
                self.supplier_sku or "",
                repr(sorted(self.original_value.items())),
                repr(sorted(self.proposed_value.items())),
            ]
        )
        digest = hashlib.sha256(material.encode()).hexdigest()[:32]
        return f"{self.category}:{self.supplier_sku or 'none'}:{digest}"


def _percentage_change(previous: Decimal, proposed: Decimal) -> Decimal:
    if previous <= 0:
        return Decimal("0")
    return ((proposed - previous) / previous * 100).quantize(Decimal("0.01"))


def _price_candidates(result: ReconciledRecord, threshold: Decimal) -> list[CandidateDiscrepancy]:
    record = result.record
    raw_previous = result.previous.get("amount")
    if raw_previous is None:
        return []
    previous_amount = Decimal(str(raw_previous))
    delta = _percentage_change(previous_amount, record.unit_price)
    payload = {
        "amount": str(record.unit_price),
        "change_percent": str(delta),
        "threshold_percent": str(threshold),
    }
    if delta > threshold:
        category, severity = "unexpected_price_increase", "high"
    elif delta < -threshold:
        category, severity = "unexpected_price_decrease", "medium"
    else:
        return []
    return [
        CandidateDiscrepancy(
            category=category,
            severity=severity,
            supplier_sku=record.supplier_sku,
            product_id=result.product_id,
            original_value={"amount": str(previous_amount)},
            proposed_value=payload,
        )
    ]


def _lead_time_candidates(
    result: ReconciledRecord, threshold_days: int
) -> list[CandidateDiscrepancy]:
    record = result.record
    raw_lead = result.previous.get("lead_days")
    if not isinstance(raw_lead, int):
        return []
    if record.lead_days - raw_lead <= threshold_days:
        return []
    return [
        CandidateDiscrepancy(
            category="unexpected_lead_time_increase",
            severity="medium",
            supplier_sku=record.supplier_sku,
            product_id=result.product_id,
            original_value={"lead_days": raw_lead},
            proposed_value={"lead_days": record.lead_days, "threshold_days": threshold_days},
        )
    ]


def detect_for_record(
    result: ReconciledRecord,
    *,
    price_threshold_percent: Decimal,
    lead_time_threshold_days: int,
) -> list[CandidateDiscrepancy]:
    """Derive discrepancies for one reconciled record."""
    record = result.record
    if result.outcome == "conflict":
        return [
            CandidateDiscrepancy(
                category="conflicting_mapping",
                severity="high",
                supplier_sku=record.supplier_sku,
                product_id=result.product_id,
                original_value={"internal_sku": record.supplier_sku},
                proposed_value={"supplier_sku": record.supplier_sku},
            )
        ]
    if result.outcome == "duplicate":
        return [
            CandidateDiscrepancy(
                category="duplicate_supplier_sku",
                severity="high",
                supplier_sku=record.supplier_sku,
                product_id=None,
                original_value=dict(result.previous),
                proposed_value=record.normalized_values(),
            )
        ]
    if result.outcome not in {"update", "discontinued"}:
        return []
    candidates: list[CandidateDiscrepancy] = []
    changed = {str(change["field"]) for change in result.changes}
    if "currency" in changed:
        candidates.append(
            CandidateDiscrepancy(
                category="currency_change",
                severity="high",
                supplier_sku=record.supplier_sku,
                product_id=result.product_id,
                original_value={"currency": result.previous.get("currency")},
                proposed_value={"currency": record.currency},
            )
        )
        candidates.append(
            CandidateDiscrepancy(
                category="conflicting_source_data",
                severity="medium",
                supplier_sku=record.supplier_sku,
                product_id=result.product_id,
                original_value={"currency": result.previous.get("currency")},
                proposed_value={"currency": record.currency},
            )
        )
    if "unit_price" in changed:
        candidates.extend(_price_candidates(result, price_threshold_percent))
    if "lead_days" in changed:
        candidates.extend(_lead_time_candidates(result, lead_time_threshold_days))
    if result.outcome == "discontinued":
        candidates.append(
            CandidateDiscrepancy(
                category="invalid_product_status",
                severity="low",
                supplier_sku=record.supplier_sku,
                product_id=result.product_id,
                original_value={"status": result.previous.get("status", "active")},
                proposed_value={"status": "discontinued"},
            )
        )
    return candidates


RULE_CATEGORIES: dict[str, tuple[str, str]] = {
    "invalid_price": ("invalid_price", "high"),
    "missing_currency": ("missing_currency", "high"),
    "unsupported_currency": ("missing_currency", "high"),
    "invalid_lead_time": ("invalid_lead_time", "medium"),
    "invalid_minimum_order_quantity": ("invalid_minimum_order_quantity", "medium"),
    "missing_description": ("missing_required_field", "high"),
    "missing_supplier_sku": ("missing_required_field", "high"),
    "missing_unit": ("missing_required_field", "high"),
    "invalid_effective_date": ("missing_required_field", "medium"),
    "invalid_product_status": ("invalid_product_status", "low"),
}


def detect_for_invalid(
    *,
    supplier_sku: str | None,
    rule_id: str,
    field_name: str | None,
    message: str,
    raw_value: str | None,
) -> CandidateDiscrepancy | None:
    """Map a rejected record to a discrepancy category when one applies."""
    target = RULE_CATEGORIES.get(rule_id)
    if target is None:
        return None
    category, severity = target
    return CandidateDiscrepancy(
        category=category,
        severity=severity,
        supplier_sku=supplier_sku,
        product_id=None,
        original_value={},
        proposed_value={"field": field_name, "message": message, "raw_value": raw_value},
    )


def persist(
    db: Session,
    *,
    organization_id: uuid.UUID,
    supplier_id: uuid.UUID,
    batch_id: uuid.UUID,
    connection_id: uuid.UUID | None,
    candidate: CandidateDiscrepancy,
) -> SupplierDiscrepancy | None:
    """Insert a discrepancy once; repeated detection does not duplicate it."""
    key = candidate.dedupe_key(supplier_id)
    existing = db.scalar(
        select(SupplierDiscrepancy).where(
            SupplierDiscrepancy.organization_id == organization_id,
            SupplierDiscrepancy.dedupe_key == key,
        )
    )
    if existing is not None:
        return None
    discrepancy = SupplierDiscrepancy(
        organization_id=organization_id,
        batch_id=batch_id,
        connection_id=connection_id,
        supplier_id=supplier_id,
        product_id=candidate.product_id,
        supplier_sku=candidate.supplier_sku,
        category=candidate.category,
        severity=candidate.severity,
        original_value=candidate.original_value,
        proposed_value=candidate.proposed_value,
        status="open",
        dedupe_key=key,
    )
    db.add(discrepancy)
    db.flush()
    return discrepancy
