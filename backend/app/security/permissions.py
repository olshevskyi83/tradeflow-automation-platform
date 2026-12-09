"""Versioned permission catalog and default role policy."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.models import Permission, Role

CATALOG = {
    "organization.read": "Read organization metadata",
    "user.read": "Read organization users",
    "user.write": "Manage organization users",
    "role.read": "Read roles and permissions",
    "role.write": "Manage role assignments",
    "supplier.read": "Read suppliers and contacts",
    "supplier.write": "Manage suppliers and contacts",
    "product.read": "Read products, mappings, and prices",
    "product.write": "Manage products, mappings, and prices",
    "currency.read": "Read reference currencies and rates",
    "currency.write": "Manage reference currencies and rates",
    "integration.read": "Read integration configuration, executions and imports",
    "integration.write": "Manage integration connections and credentials",
    "integration.execute": "Test connectivity, run and retry synchronizations",
    "integration.import.review": "Preview staged imports and proposed changes",
    "integration.import.approve": "Approve and apply staged catalog imports",
    "integration.discrepancy.resolve": "Review and resolve supplier discrepancies",
    "workflow.read": "Monitor workflows (future)",
    "audit.read": "Read organization audit events",
    "document.read": "Read documents, extractions and generated documents",
    "document.ingest": "Ingest, process and correct documents",
    "document.review": "Review, approve and reject documents",
    "document.generate": "Generate commercial invoices and packing lists",
    "purchase_order.read": "Read purchase orders and requests",
    "purchase_order.write": "Manage purchase requests and purchase orders",
    "purchase_order.approve": "Approve or reject purchase orders",
    "purchase_order.route": "Route approved purchase orders to suppliers",
    "procurement.confirmation.process": "Process supplier confirmations",
    "procurement.discrepancy.resolve": "Resolve procurement discrepancies",
    "erp.read": "Read ERP configuration, mappings and synchronization history",
    "erp.write": "Manage ERP connections",
    "erp.execute": "Test ERP connectivity and run ERP synchronization",
    "reconciliation.read": "Read exchange rates and reconciliation records",
    "reconciliation.write": "Ingest exchange rates and create reconciliations",
    "shipment.read": "Read shipments (future)",
    "shipment.write": "Manage shipments (future)",
    "report.read": "Read dashboards, analytics and report history",
    "report.export": "Generate and download report exports",
    "report.manage": "Manage reusable report definitions and schedules",
    "system.admin": "System administration (future)",
    "notification.read": "Read the notification inbox and delivery history",
    "notification.manage": "Acknowledge escalations and manage notification rules",
    "operations.read": "Read scheduler, job and system health information",
    "operations.manage": "Run, retry and configure background schedules and jobs",
    "retention.read": "Read document retention policies and evaluation history",
    "retention.manage": "Configure retention policies and authorized deletion",
}

ROLE_POLICY = {
    "Administrator": set(CATALOG),
    "Procurement Manager": {
        "notification.read",
        "organization.read",
        "supplier.read",
        "supplier.write",
        "product.read",
        "product.write",
        "currency.read",
        "purchase_order.read",
        "purchase_order.write",
        "purchase_order.approve",
        "purchase_order.route",
        "procurement.confirmation.process",
        "procurement.discrepancy.resolve",
        "erp.read",
        "erp.execute",
        "reconciliation.read",
        "reconciliation.write",
        "document.read",
        "document.ingest",
        "document.generate",
        "integration.read",
        "integration.write",
        "integration.execute",
        "integration.import.review",
        "integration.import.approve",
        "integration.discrepancy.resolve",
    },
    "Logistics Operator": {
        "notification.read",
        "organization.read",
        "supplier.read",
        "product.read",
        "currency.read",
        "purchase_order.read",
        "shipment.read",
        "shipment.write",
        "reconciliation.read",
        "document.read",
        "document.generate",
        "integration.read",
    },
    "Document Reviewer": {
        "notification.read",
        "organization.read",
        "supplier.read",
        "product.read",
        "purchase_order.read",
        "document.read",
        "document.ingest",
        "document.review",
        "document.generate",
        "integration.read",
    },
    "Management Viewer": {
        "retention.read",
        "operations.read",
        "notification.read",
        "organization.read",
        "supplier.read",
        "product.read",
        "currency.read",
        "report.read",
        "purchase_order.read",
        "shipment.read",
        "reconciliation.read",
        "document.read",
        "integration.read",
    },
    "Auditor": {
        "retention.read",
        "operations.read",
        "notification.read",
        "organization.read",
        "supplier.read",
        "product.read",
        "currency.read",
        "audit.read",
        "report.read",
        "report.export",
        "purchase_order.read",
        "reconciliation.read",
        "document.read",
        "integration.read",
    },
}


def ensure_catalog(db: Session, organization_id: object) -> None:
    existing = {p.code: p for p in db.scalars(select(Permission)).all()}
    for code, description in CATALOG.items():
        if code not in existing:
            db.add(Permission(code=code, description=description))
    db.flush()
    permissions = {p.code: p for p in db.scalars(select(Permission)).all()}
    roles = {
        r.name: r
        for r in db.scalars(select(Role).where(Role.organization_id == organization_id)).all()
    }
    for name, codes in ROLE_POLICY.items():
        if name not in roles:
            role = Role(organization_id=organization_id, name=name)
            role.permissions = [permissions[code] for code in sorted(codes)]
            db.add(role)
            continue
        role = roles[name]
        assigned = {permission.code for permission in role.permissions}
        missing = [code for code in sorted(codes) if code not in assigned]
        if missing:
            role.permissions = [*role.permissions, *(permissions[code] for code in missing)]
    db.flush()
