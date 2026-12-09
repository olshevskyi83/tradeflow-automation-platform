"""Shared Phase 7 fixtures: confirmed purchase orders and synthetic carrier connections."""

import uuid
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.models import (
    ApprovalPolicy,
    IntegrationConnection,
    Product,
    ProductPrice,
    PurchaseOrder,
    Role,
    Supplier,
    SupplierProduct,
    User,
)
from backend.app.procurement import confirmations as confirmations_service
from backend.app.procurement import orders as order_service
from backend.app.procurement import routing
from backend.app.security.auth import hash_password

PASSWORD = "Strong!TestPassword123"


def carrier_connection(
    db: Session,
    organization_id: uuid.UUID,
    base_url: str,
    *,
    token: str = "synthetic-carrier-token",
    allow_private_network: bool = True,
) -> IntegrationConnection:
    connection = IntegrationConnection(
        organization_id=organization_id,
        name=f"carrier-{uuid.uuid4().hex[:6]}",
        connector_type="carrier_rest",
        kind="carrier_rest",
        partner_id=f"SIM-CARRIER-{uuid.uuid4().hex[:6]}",
        base_url=base_url,
        auth_method="bearer",
        request_timeout_seconds=2,
        max_retries=1,
        allow_private_network=allow_private_network,
        status="enabled",
    )
    db.add(connection)
    db.flush()
    return connection


def supplier_rest_connection(
    db: Session, organization_id: uuid.UUID, base_url: str
) -> IntegrationConnection:
    connection = IntegrationConnection(
        organization_id=organization_id,
        name=f"supplier-rest-{uuid.uuid4().hex[:6]}",
        connector_type="supplier_rest",
        kind="supplier_rest",
        partner_id="SUP-ALPHA-ELEC",
        base_url=base_url,
        auth_method="none",
        request_timeout_seconds=5,
        max_retries=1,
        status="enabled",
    )
    db.add(connection)
    db.flush()
    return connection


def _catalog(db: Session, organization_id: uuid.UUID) -> tuple[Supplier, Product]:
    supplier = Supplier(
        organization_id=organization_id,
        name="Phase7 Logistics Supplier",
        external_id="SUP-ALPHA-ELEC",
        country="HK",
        currency_code="USD",
        active=True,
    )
    product = Product(
        organization_id=organization_id,
        sku=f"SKU7-{uuid.uuid4().hex[:6]}",
        description="Shipped assembly",
        unit="PCS",
        active=True,
    )
    db.add_all([supplier, product])
    db.flush()
    mapping = SupplierProduct(
        organization_id=organization_id,
        supplier_id=supplier.id,
        product_id=product.id,
        supplier_sku="SUP-SKU-1",
        active=True,
    )
    db.add(mapping)
    db.flush()
    db.add(
        ProductPrice(
            organization_id=organization_id,
            supplier_product_id=mapping.id,
            amount=Decimal("25.0000"),
            currency_code="USD",
            valid_from=date(2026, 1, 1),
            minimum_order_quantity=Decimal("1"),
            lead_days=14,
        )
    )
    db.flush()
    return supplier, product


def confirmed_order(
    db: Session,
    organization_id: uuid.UUID,
    actor: User,
    supplier_url: str,
    *,
    quantity: str = "10",
) -> PurchaseOrder:
    """Create a purchase order and drive it to the confirmed state over real HTTP."""
    supplier, product = _catalog(db, organization_id)
    db.add(
        ApprovalPolicy(
            organization_id=organization_id,
            name=f"Logistics policy {uuid.uuid4().hex[:6]}",
            min_amount=Decimal("0"),
            max_amount=None,
            currency_code="USD",
            required_role="Procurement Manager",
            required_approvals=1,
            enforce_separation=True,
            active=True,
        )
    )
    db.flush()
    order = order_service.create_order(
        db,
        organization_id=organization_id,
        actor_id=actor.id,
        payload={
            "supplier_id": supplier.id,
            "currency_code": "USD",
            "order_date": date.today(),
            "requested_delivery_date": date.today(),
            "payment_terms": "Net 30",
            "incoterms": "FOB",
            "shipping_destination": "Hong Kong",
            "charges": "0.00",
            "lines": [
                {
                    "product_id": product.id,
                    "supplier_sku": "SUP-SKU-1",
                    "internal_sku": product.sku,
                    "description": "Shipped assembly",
                    "quantity": quantity,
                    "uom": "PCS",
                    "unit_price": "25.00",
                    "discount_percent": "0",
                }
            ],
        },
    )
    approval = order_service.submit_for_approval(db, order=order, actor_id=actor.id)
    approver, _ = _roles(db, organization_id)
    order_service.decide_approval(
        db,
        approval=approval,
        actor_id=approver.id,
        actor_roles={"Procurement Manager"},
        decision="approve",
        comment="approved for logistics test",
    )
    connection = supplier_rest_connection(db, organization_id, supplier_url)
    routing.submit_order(db, order=order, connection=connection, actor_id=actor.id)
    routing_row = db.scalar(
        select(routing.SupplierOrderRouting).where(
            routing.SupplierOrderRouting.order_id == order.id
        )
    )
    assert routing_row is not None
    confirmations_service.fetch_and_process(
        db,
        order=order,
        routing=routing_row,
        connection=connection,
        actor_id=actor.id,
    )
    assert order.status == "confirmed", order.status
    return order


def _roles(db: Session, organization_id: uuid.UUID) -> tuple[User, User]:
    manager_role = db.scalar(
        select(Role).where(
            Role.organization_id == organization_id, Role.name == "Procurement Manager"
        )
    )
    assert manager_role is not None
    approver = User(
        organization_id=organization_id,
        email=f"p7-approver-{uuid.uuid4().hex[:6]}@example.invalid",
        display_name="Phase 7 Approver",
        password_hash=hash_password(PASSWORD),
    )
    approver.roles = [manager_role]
    db.add(approver)
    db.flush()
    return approver, approver
