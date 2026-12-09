"""Shipment document association, comparison and shipment summary export."""

import csv
import io
import json
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.logistics.costs import cost_summary
from backend.app.logistics.shipments import (
    ShipmentError,
    audit_event,
    shipment_items,
    shipment_orders,
)
from backend.app.models import (
    Document,
    DocumentExtraction,
    ExtractedField,
    ExtractedLineItem,
    LogisticsDiscrepancy,
    Shipment,
    ShipmentDocument,
    ShipmentStatusEvent,
    ShipmentTrackingEvent,
)

LINK_TYPES = (
    "packing_list",
    "commercial_invoice",
    "bill_of_lading",
    "air_waybill",
    "transport_instruction",
    "internal_reference",
    "other",
)


def _extraction(db: Session, document: Document) -> DocumentExtraction | None:
    return db.scalar(
        select(DocumentExtraction)
        .where(
            DocumentExtraction.organization_id == document.organization_id,
            DocumentExtraction.document_id == document.id,
        )
        .order_by(DocumentExtraction.revision.desc())
    )


def _fields(db: Session, extraction: DocumentExtraction | None) -> dict[str, str]:
    if extraction is None:
        return {}
    rows = db.scalars(
        select(ExtractedField).where(
            ExtractedField.organization_id == extraction.organization_id,
            ExtractedField.extraction_id == extraction.id,
        )
    ).all()
    return {row.field_name: row.normalized_value for row in rows if row.normalized_value}


def _extracted_items(db: Session, extraction: DocumentExtraction | None) -> list[ExtractedLineItem]:
    if extraction is None:
        return []
    return list(
        db.scalars(
            select(ExtractedLineItem)
            .where(
                ExtractedLineItem.organization_id == extraction.organization_id,
                ExtractedLineItem.extraction_id == extraction.id,
            )
            .order_by(ExtractedLineItem.line_number)
        ).all()
    )


def compare(db: Session, *, shipment: Shipment, document: Document) -> dict[str, Any]:
    """Compare extracted transport-document data with the shipment and confirmed orders."""
    findings: list[dict[str, Any]] = []
    extraction = _extraction(db, document)
    fields = _fields(db, extraction)
    orders = shipment_orders(db, shipment=shipment)
    items = shipment_items(db, shipment=shipment)
    expected: dict[str, Decimal] = {}
    for item in items:
        key = item.supplier_sku or ""
        expected[key] = expected.get(key, Decimal("0")) + Decimal(str(item.quantity_allocated))
    reference = (
        fields.get("shipment_reference") or fields.get("bl_number") or fields.get("awb_number")
    )
    if reference and shipment.shipment_number not in reference:
        findings.append(
            {
                "code": "missing_shipment_reference",
                "severity": "medium",
                "expected": shipment.shipment_number,
                "found": reference,
            }
        )
    order_reference = fields.get("po_number") or fields.get("purchase_order_number")
    if order_reference and not any(order.order_number in order_reference for order in orders):
        findings.append(
            {
                "code": "order_reference_mismatch",
                "severity": "high",
                "expected": " ".join(order.order_number for order in orders),
                "found": order_reference,
            }
        )
    supplier_match = document.supplier_id == shipment.supplier_id
    if not supplier_match:
        findings.append(
            {
                "code": "supplier_mismatch",
                "severity": "blocking",
                "expected": str(shipment.supplier_id),
                "found": str(document.supplier_id) if document.supplier_id else None,
            }
        )
    extracted = _extracted_items(db, extraction)
    seen: set[str] = set()
    for item in extracted:
        key = item.supplier_sku or item.internal_sku or ""
        if key not in expected:
            findings.append({"code": "unknown_sku", "severity": "high", "sku": key})
            continue
        seen.add(key)
        if item.quantity is not None and expected[key] != item.quantity:
            findings.append(
                {
                    "code": "quantity_mismatch",
                    "severity": "high",
                    "sku": key,
                    "expected": str(expected[key]),
                    "found": str(item.quantity),
                }
            )
    for key in set(expected) - seen:
        if extracted:
            findings.append(
                {
                    "code": "quantity_mismatch",
                    "severity": "high",
                    "sku": key,
                    "expected": str(expected[key]),
                    "found": "absent",
                }
            )
    findings.extend(_attribute_findings(fields, shipment))
    blocking = [item for item in findings if item["severity"] in {"high", "blocking"}]
    return {
        "findings": findings,
        "blocking_count": len(blocking),
        "supplier_match": supplier_match,
        "extraction_revision": extraction.revision if extraction else None,
        "checked_at_utc": datetime.now(UTC).isoformat(),
    }


def _attribute_findings(fields: dict[str, str], shipment: Shipment) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    packages = fields.get("package_count")
    if packages and shipment.package_count is not None and str(shipment.package_count) != packages:
        findings.append(
            {
                "code": "package_count_mismatch",
                "severity": "medium",
                "expected": str(shipment.package_count),
                "found": packages,
            }
        )
    weight = fields.get("gross_weight_kg") or fields.get("total_weight_kg")
    if weight and shipment.total_weight_kg is not None:
        if Decimal(weight) != Decimal(str(shipment.total_weight_kg)):
            findings.append(
                {
                    "code": "weight_mismatch",
                    "severity": "medium",
                    "expected": str(shipment.total_weight_kg),
                    "found": weight,
                }
            )
    container = fields.get("container_number")
    if container and shipment.container_number and container != shipment.container_number:
        findings.append(
            {
                "code": "container_mismatch",
                "severity": "high",
                "expected": shipment.container_number,
                "found": container,
            }
        )
    tracking = fields.get("tracking_number")
    if tracking and shipment.tracking_number and tracking != shipment.tracking_number:
        findings.append(
            {
                "code": "tracking_mismatch",
                "severity": "medium",
                "expected": shipment.tracking_number,
                "found": tracking,
            }
        )
    return findings


def link_document(
    db: Session,
    *,
    shipment: Shipment,
    document: Document,
    link_type: str,
    actor_id: uuid.UUID | None,
    correlation_id: str | None = None,
) -> ShipmentDocument:
    """Associate a processed document with a shipment and record the comparison result."""
    if link_type not in LINK_TYPES:
        raise ShipmentError(
            "invalid_link_type", f"link type must be one of {', '.join(LINK_TYPES)}"
        )
    if document.organization_id != shipment.organization_id:
        raise ShipmentError("document_not_found", "document was not found")
    result = compare(db, shipment=shipment, document=document)
    blocking = int(result["blocking_count"]) > 0
    link = db.scalar(
        select(ShipmentDocument).where(
            ShipmentDocument.organization_id == shipment.organization_id,
            ShipmentDocument.shipment_id == shipment.id,
            ShipmentDocument.document_id == document.id,
        )
    )
    if link is None:
        link = ShipmentDocument(
            organization_id=shipment.organization_id,
            shipment_id=shipment.id,
            document_id=document.id,
            link_type=link_type,
            linked_by_id=actor_id,
        )
        db.add(link)
    else:
        link.link_type = link_type
    link.status = "discrepancies" if blocking else "verified"
    link.supplier_match = bool(result["supplier_match"])
    link.comparison = result
    link.document_checksum = document.sha256
    link.verified_at = datetime.now(UTC)
    db.flush()
    for finding in result["findings"]:
        if finding["severity"] not in {"high", "blocking"}:
            continue
        raise_document_discrepancy(
            db,
            shipment=shipment,
            link=link,
            finding=finding,
        )
    audit_event(
        db,
        organization_id=shipment.organization_id,
        actor_id=actor_id,
        action="logistics.document.linked",
        entity_type="shipment",
        entity_id=shipment.id,
        correlation_id=correlation_id,
        metadata={
            "document_id": str(document.id),
            "link_type": link_type,
            "status": link.status,
            "blocking": result["blocking_count"],
        },
    )
    return link


def raise_document_discrepancy(
    db: Session, *, shipment: Shipment, link: ShipmentDocument, finding: dict[str, Any]
) -> None:
    from backend.app.logistics.tracking import raise_discrepancy

    raise_discrepancy(
        db,
        shipment=shipment,
        category="document_mismatch",
        summary=f"{finding['code']} on linked {link.link_type}",
        original={"expected": finding.get("expected")},
        observed={"found": finding.get("found"), "code": finding["code"]},
        severity="blocking" if finding["severity"] == "blocking" else "high",
        dedupe_suffix=f"{link.document_id}:{finding['code']}:{finding.get('sku') or ''}",
    )


def list_links(db: Session, *, shipment: Shipment) -> list[ShipmentDocument]:
    return list(
        db.scalars(
            select(ShipmentDocument)
            .where(
                ShipmentDocument.organization_id == shipment.organization_id,
                ShipmentDocument.shipment_id == shipment.id,
            )
            .order_by(ShipmentDocument.created_at)
        ).all()
    )


def shipment_export(db: Session, *, shipment: Shipment) -> dict[str, Any]:
    """Structured shipment data used by the JSON, CSV and PDF exports."""
    items = shipment_items(db, shipment=shipment)
    orders = shipment_orders(db, shipment=shipment)
    timeline = list(
        db.scalars(
            select(ShipmentStatusEvent)
            .where(
                ShipmentStatusEvent.organization_id == shipment.organization_id,
                ShipmentStatusEvent.shipment_id == shipment.id,
            )
            .order_by(ShipmentStatusEvent.sequence)
        ).all()
    )
    tracking = list(
        db.scalars(
            select(ShipmentTrackingEvent)
            .where(
                ShipmentTrackingEvent.organization_id == shipment.organization_id,
                ShipmentTrackingEvent.shipment_id == shipment.id,
            )
            .order_by(ShipmentTrackingEvent.event_at_utc)
        ).all()
    )
    discrepancies = list(
        db.scalars(
            select(LogisticsDiscrepancy)
            .where(
                LogisticsDiscrepancy.organization_id == shipment.organization_id,
                LogisticsDiscrepancy.shipment_id == shipment.id,
            )
            .order_by(LogisticsDiscrepancy.detected_at)
        ).all()
    )
    links = list_links(db, shipment=shipment)
    files = {link.id: db.get(Document, link.document_id) for link in links}
    return {
        "shipment_number": shipment.shipment_number,
        "status": shipment.status,
        "mode": shipment.mode,
        "external_reference": shipment.external_reference,
        "carrier_name": shipment.carrier_name,
        "carrier_reference": shipment.carrier_reference,
        "tracking_number": shipment.tracking_number,
        "container_number": shipment.container_number,
        "bill_of_lading": shipment.bill_of_lading,
        "air_waybill": shipment.air_waybill,
        "incoterms": shipment.incoterms,
        "origin_location": shipment.origin_location,
        "destination_location": shipment.destination_location,
        "package_count": shipment.package_count,
        "total_weight_kg": _decimal(shipment.total_weight_kg),
        "total_volume_m3": _decimal(shipment.total_volume_m3),
        "currency_code": shipment.currency_code,
        "transport_cost": str(shipment.transport_cost),
        "planned_departure": _iso(shipment.planned_departure),
        "planned_arrival": _iso(shipment.planned_arrival),
        "actual_departure": _iso(shipment.actual_departure),
        "actual_arrival": _iso(shipment.actual_arrival),
        "estimated_delivery": _iso(shipment.estimated_delivery),
        "tracking_synced_at": _iso(shipment.tracking_synced_at),
        "orders": [{"order_number": o.order_number, "status": o.status} for o in orders],
        "items": [
            {
                "order_line_id": str(item.order_line_id),
                "supplier_sku": item.supplier_sku,
                "description": item.description,
                "uom": item.uom,
                "quantity_allocated": str(item.quantity_allocated),
                "package_count": item.package_count,
            }
            for item in items
        ],
        "timeline": [
            {
                "sequence": row.sequence,
                "status": row.status,
                "source": row.source,
                "occurred_at_utc": row.occurred_at.isoformat(),
                "location": row.location,
                "note": row.note,
            }
            for row in timeline
        ],
        "tracking_events": [
            {
                "provider_event_id": row.provider_event_id,
                "event_code": row.event_code,
                "normalized_status": row.normalized_status,
                "event_at_utc": row.event_at_utc.isoformat(),
                "retrieved_at_utc": row.retrieved_at.isoformat(),
                "location": row.location,
                "out_of_order": row.out_of_order,
            }
            for row in tracking
        ],
        "discrepancies": [
            {
                "category": row.category,
                "severity": row.severity,
                "status": row.status,
                "summary": row.summary,
            }
            for row in discrepancies
        ],
        "documents": [
            {
                "link_type": link.link_type,
                "status": link.status,
                "filename": files[link.id].filename if files.get(link.id) is not None else None,
                "findings": (link.comparison or {}).get("findings", []),
            }
            for link in links
        ],
        "costs": cost_summary(db, shipment=shipment),
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "document_class": "internal_reference_summary",
    }


def _iso(value: Any) -> str | None:
    return value.isoformat() if value is not None else None


def _decimal(value: Decimal | None) -> str | None:
    return str(value) if value is not None else None


def shipment_json(payload: dict[str, Any]) -> bytes:
    return json.dumps(payload, indent=2, sort_keys=True).encode("utf-8")


def shipment_csv(payload: dict[str, Any]) -> bytes:
    """Flatten the allocation, timeline and cost rows into one reviewable CSV file."""
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["section", "key", "value"])
    for key in (
        "shipment_number",
        "status",
        "mode",
        "carrier_reference",
        "tracking_number",
        "container_number",
        "transport_cost",
        "currency_code",
        "estimated_delivery",
    ):
        writer.writerow(["shipment", key, payload.get(key)])
    for item in payload["items"]:
        writer.writerow(
            [
                "allocation",
                item["supplier_sku"] or item["order_line_id"],
                f"{item['quantity_allocated']} {item['uom'] or ''}".strip(),
            ]
        )
    for event in payload["timeline"]:
        writer.writerow(
            ["timeline", f"{event['sequence']} {event['status']}", event["occurred_at_utc"]]
        )
    for line in payload["costs"]["lines"]:
        writer.writerow(["cost", line["cost_type"], f"{line['amount']} {line['currency_code']}"])
    return buffer.getvalue().encode("utf-8")
