"""PostgreSQL constraints and transaction semantics."""

import uuid
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.models import Product, ProductPrice, Supplier, SupplierProduct


def test_composite_foreign_key_blocks_cross_org_mapping(db: Session) -> None:
    org1 = uuid.uuid4()
    org2 = uuid.uuid4()
    from backend.app.models import Currency, Organization

    if not db.get(Currency, "USD"):
        db.add(Currency(code="USD", name="US Dollar", minor_units=2))
    db.add_all(
        [
            Organization(id=org1, name="A", legal_id=str(org1)),
            Organization(id=org2, name="B", legal_id=str(org2)),
        ]
    )
    db.flush()
    supplier = Supplier(
        organization_id=org1, name="S", external_id="S", country="HK", currency_code="USD"
    )
    product = Product(organization_id=org2, sku="P", description="P", unit="pcs")
    db.add_all([supplier, product])
    db.flush()
    db.add(
        SupplierProduct(
            organization_id=org1, supplier_id=supplier.id, product_id=product.id, supplier_sku="X"
        )
    )
    with pytest.raises(IntegrityError):
        db.flush()
    db.rollback()


def test_database_price_positive_check_and_rollback(client, db: Session) -> None:
    org = db.info["org1"]
    supplier = Supplier(
        organization_id=org.id, name="S", external_id="S", country="HK", currency_code="USD"
    )
    product = Product(organization_id=org.id, sku="P", description="P", unit="pcs")
    db.add_all([supplier, product])
    db.flush()
    mapping = SupplierProduct(
        organization_id=org.id, supplier_id=supplier.id, product_id=product.id, supplier_sku="X"
    )
    db.add(mapping)
    db.flush()
    db.add(
        ProductPrice(
            organization_id=org.id,
            supplier_product_id=mapping.id,
            amount=Decimal("-1"),
            currency_code="USD",
            minimum_order_quantity=Decimal("1"),
            lead_days=1,
            valid_from=date(2026, 1, 1),
        )
    )
    with pytest.raises(IntegrityError):
        db.flush()
    db.rollback()
    assert (
        db.scalar(select(ProductPrice).where(ProductPrice.supplier_product_id == mapping.id))
        is None
    )
