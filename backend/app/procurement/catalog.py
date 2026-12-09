"""Supplier selection and catalog search with currency-normalised comparison."""

import uuid
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from backend.app.core.config import get_settings
from backend.app.models import Product, ProductPrice, Supplier, SupplierDiscrepancy, SupplierProduct
from backend.app.procurement import fx
from backend.app.procurement.financial import quantize_money


def search_suppliers(
    db: Session, *, organization_id: uuid.UUID, term: str | None, limit: int, offset: int
) -> tuple[list[dict[str, Any]], int]:
    """Server-side supplier search for accessible pickers (no fixed record cap)."""
    query = select(Supplier).where(
        Supplier.organization_id == organization_id, Supplier.active.is_(True)
    )
    if term:
        pattern = f"%{term.lower()}%"
        query = query.where(
            or_(
                func.lower(Supplier.name).like(pattern),
                func.lower(Supplier.external_id).like(pattern),
            )
        )
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = db.scalars(query.order_by(Supplier.name).limit(limit).offset(offset)).all()
    return (
        [
            {
                "id": row.id,
                "name": row.name,
                "external_id": row.external_id,
                "country": row.country,
                "currency_code": row.currency_code,
            }
            for row in rows
        ],
        total,
    )


def search_supplier_products(
    db: Session, *, organization_id: uuid.UUID, term: str | None, limit: int, offset: int
) -> tuple[list[dict[str, Any]], int]:
    """Server-side supplier-product search so mapping pickers never truncate."""
    query = (
        select(SupplierProduct, Supplier, Product)
        .join(Supplier, Supplier.id == SupplierProduct.supplier_id)
        .join(Product, Product.id == SupplierProduct.product_id)
        .where(
            SupplierProduct.organization_id == organization_id,
            SupplierProduct.active.is_(True),
            Supplier.active.is_(True),
            Product.active.is_(True),
        )
    )
    if term:
        pattern = f"%{term.lower()}%"
        query = query.where(
            or_(
                func.lower(SupplierProduct.supplier_sku).like(pattern),
                func.lower(Product.sku).like(pattern),
                func.lower(Product.description).like(pattern),
                func.lower(Supplier.name).like(pattern),
            )
        )
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = db.execute(
        query.order_by(Supplier.name, SupplierProduct.supplier_sku).limit(limit).offset(offset)
    ).all()
    return (
        [
            {
                "id": mapping.id,
                "supplier_product_id": mapping.id,
                "supplier_id": supplier.id,
                "supplier_name": supplier.name,
                "supplier_sku": mapping.supplier_sku,
                "product_id": product.id,
                "product_sku": product.sku,
                "description": product.description,
            }
            for mapping, supplier, product in rows
        ],
        total,
    )


def search_products(
    db: Session, *, organization_id: uuid.UUID, term: str | None, limit: int, offset: int
) -> tuple[list[dict[str, Any]], int]:
    """Server-side product search for accessible pickers."""
    query = select(Product).where(
        Product.organization_id == organization_id, Product.active.is_(True)
    )
    if term:
        pattern = f"%{term.lower()}%"
        query = query.where(
            or_(
                func.lower(Product.sku).like(pattern),
                func.lower(Product.description).like(pattern),
            )
        )
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = db.scalars(query.order_by(Product.sku).limit(limit).offset(offset)).all()
    return (
        [
            {
                "id": row.id,
                "sku": row.sku,
                "description": row.description,
                "unit": row.unit,
                "hs_code": row.hs_code,
            }
            for row in rows
        ],
        total,
    )


def supplier_options(
    db: Session,
    *,
    organization_id: uuid.UUID,
    product_id: uuid.UUID,
    quantity: Decimal,
    on_date: date,
) -> list[dict[str, Any]]:
    """Deterministic supplier comparison using normalised currency values where rates exist."""
    report_currency = get_settings().procurement_base_currency
    rows = db.execute(
        select(SupplierProduct, Supplier, ProductPrice)
        .join(
            Supplier,
            (Supplier.id == SupplierProduct.supplier_id)
            & (Supplier.organization_id == SupplierProduct.organization_id),
        )
        .join(
            ProductPrice,
            (ProductPrice.supplier_product_id == SupplierProduct.id)
            & (ProductPrice.organization_id == SupplierProduct.organization_id),
        )
        .where(
            SupplierProduct.organization_id == organization_id,
            SupplierProduct.product_id == product_id,
            SupplierProduct.active.is_(True),
            Supplier.active.is_(True),
            ProductPrice.valid_to.is_(None),
        )
    ).all()
    options: list[dict[str, Any]] = []
    for mapping, supplier, price in rows:
        if price.valid_from > on_date:
            continue
        normalized: Decimal | None = None
        rate_snapshot: dict[str, Any] = {"path": "identity"}
        rate_available = True
        stale = False
        if price.currency_code == report_currency:
            normalized = price.amount
        else:
            try:
                normalized, resolution = fx.convert(
                    db,
                    amount=price.amount,
                    base=price.currency_code,
                    quote=report_currency,
                    on_date=on_date,
                )
                rate_snapshot = resolution.as_snapshot()
                stale = resolution.stale
            except fx.FxError as exc:
                rate_available = False
                rate_snapshot = {"path": "missing_rate", "error": exc.code}
        open_discrepancies = (
            db.scalar(
                select(func.count(SupplierDiscrepancy.id)).where(
                    SupplierDiscrepancy.organization_id == organization_id,
                    SupplierDiscrepancy.supplier_id == supplier.id,
                    SupplierDiscrepancy.status == "open",
                )
            )
            or 0
        )
        options.append(
            {
                "supplier_id": supplier.id,
                "supplier_name": supplier.name,
                "supplier_external_id": supplier.external_id,
                "supplier_product_id": mapping.id,
                "supplier_sku": mapping.supplier_sku,
                "currency_code": price.currency_code,
                "unit_price": price.amount,
                "minimum_order_quantity": price.minimum_order_quantity,
                "lead_days": price.lead_days,
                "valid_from": price.valid_from,
                "meets_minimum_order_quantity": Decimal(quantity) >= price.minimum_order_quantity,
                "normalized_unit_price": normalized,
                "reporting_currency": report_currency,
                "normalized_price": (
                    quantize_money(normalized * Decimal(quantity), currency=report_currency)
                    if normalized is not None
                    else None
                ),
                "rate_available": rate_available,
                "rate_stale": stale,
                "rate": rate_snapshot,
                "open_discrepancies": open_discrepancies,
            }
        )
    options.sort(
        key=lambda item: (
            not item["meets_minimum_order_quantity"],
            item["normalized_unit_price"] is None,
            item["normalized_unit_price"] or Decimal("0"),
            item["lead_days"] or 0,
        )
    )
    return options
