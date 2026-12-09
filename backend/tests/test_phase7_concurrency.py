"""Phase 7 concurrency test: two transactions racing for the same confirmed quantity."""

import threading
import uuid
from datetime import date
from decimal import Decimal

from sqlalchemy import create_engine, delete, select
from sqlalchemy.orm import Session

from backend.app.core.config import get_settings
from backend.app.logistics import shipments as shipment_service
from backend.app.models import (
    AuditEvent,
    Currency,
    Organization,
    ProcurementCounter,
    Product,
    PurchaseOrder,
    PurchaseOrderLine,
    Shipment,
    ShipmentItem,
    ShipmentStatusEvent,
    Supplier,
)
from backend.app.security.permissions import ensure_catalog


def _seed(engine) -> dict[str, uuid.UUID]:
    with Session(bind=engine) as setup:
        if not setup.get(Currency, "USD"):
            setup.add(Currency(code="USD", name="US Dollar", minor_units=2))
        org = Organization(name=f"Race org {uuid.uuid4().hex[:8]}", legal_id=f"RACE-{uuid.uuid4()}")
        setup.add(org)
        setup.flush()
        ensure_catalog(setup, org.id)
        supplier = Supplier(
            organization_id=org.id,
            name="Race supplier",
            external_id=f"RACE-SUP-{uuid.uuid4().hex[:6]}",
            country="HK",
            currency_code="USD",
            active=True,
        )
        product = Product(
            organization_id=org.id,
            sku=f"RACE-{uuid.uuid4().hex[:6]}",
            description="Racing item",
            unit="PCS",
            active=True,
        )
        setup.add_all([supplier, product])
        setup.flush()
        order = PurchaseOrder(
            organization_id=org.id,
            order_number=f"PO-RACE-{uuid.uuid4().hex[:6]}",
            supplier_id=supplier.id,
            status="confirmed",
            currency_code="USD",
            order_date=date.today(),
            subtotal=Decimal("0"),
            discount_total=Decimal("0"),
            charges_total=Decimal("0"),
            total_amount=Decimal("0"),
            revision=1,
        )
        setup.add(order)
        setup.flush()
        line = PurchaseOrderLine(
            organization_id=org.id,
            order_id=order.id,
            line_number=1,
            supplier_sku="RACE-SKU",
            description="Racing item",
            quantity=Decimal("10"),
            confirmed_quantity=Decimal("10"),
            uom="PCS",
            unit_price=Decimal("10"),
            discount_percent=Decimal("0"),
            line_amount=Decimal("100"),
            discount_amount=Decimal("0"),
        )
        setup.add(line)
        setup.commit()
        return {"org": org.id, "order": order.id, "line": line.id}


def _cleanup(engine, org_id: uuid.UUID) -> None:
    from backend.app.models import Role, RolePermission

    with Session(bind=engine) as cleanup:
        role_ids = [
            row
            for row in cleanup.scalars(select(Role.id).where(Role.organization_id == org_id)).all()
        ]
        if role_ids:
            cleanup.execute(delete(RolePermission).where(RolePermission.role_id.in_(role_ids)))
            cleanup.execute(delete(Role).where(Role.organization_id == org_id))
        cleanup.execute(delete(AuditEvent).where(AuditEvent.organization_id == org_id))
        cleanup.execute(
            delete(ShipmentStatusEvent).where(ShipmentStatusEvent.organization_id == org_id)
        )
        cleanup.execute(delete(ShipmentItem).where(ShipmentItem.organization_id == org_id))
        cleanup.execute(delete(Shipment).where(Shipment.organization_id == org_id))
        cleanup.execute(
            delete(PurchaseOrderLine).where(PurchaseOrderLine.organization_id == org_id)
        )
        cleanup.execute(delete(PurchaseOrder).where(PurchaseOrder.organization_id == org_id))
        cleanup.execute(delete(Supplier).where(Supplier.organization_id == org_id))
        cleanup.execute(delete(Product).where(Product.organization_id == org_id))
        cleanup.execute(
            delete(ProcurementCounter).where(ProcurementCounter.organization_id == org_id)
        )
        cleanup.execute(delete(Organization).where(Organization.id == org_id))
        cleanup.commit()


def test_concurrent_allocation_never_exceeds_confirmed_quantity() -> None:
    settings = get_settings()
    if not settings.database_url or not settings.database_url.endswith("/tradeflow_test"):
        import pytest

        pytest.skip("requires the isolated tradeflow_test database")
    engine = create_engine(settings.database_url)
    ids = _seed(engine)
    outcomes: list[str] = []
    try:

        def attempt() -> None:
            with Session(bind=engine) as session:
                try:
                    shipment_service.create_shipment(
                        session,
                        organization_id=ids["org"],
                        actor_id=None,
                        payload={
                            "mode": "ocean",
                            "order_ids": [str(ids["order"])],
                            "lines": [
                                {
                                    "order_id": str(ids["order"]),
                                    "order_line_id": str(ids["line"]),
                                    "quantity": "6",
                                }
                            ],
                        },
                    )
                    session.commit()
                    outcomes.append("committed")
                except shipment_service.ShipmentError as exc:
                    session.rollback()
                    outcomes.append(exc.code)
                except Exception as exc:  # pragma: no cover - unexpected database error
                    session.rollback()
                    outcomes.append(type(exc).__name__)

        threads = [threading.Thread(target=attempt) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)
        assert outcomes.count("committed") == 1, outcomes
        assert "quantity_exceeds_confirmed" in outcomes, outcomes
        with Session(bind=engine) as check:
            assert shipment_service.allocated_quantity(check, order_line_id=ids["line"]) == Decimal(
                "6"
            )
    finally:
        _cleanup(engine, ids["org"])
        engine.dispose()
