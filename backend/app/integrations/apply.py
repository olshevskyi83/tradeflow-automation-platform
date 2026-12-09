"""Transactional catalog application: products, mappings, price history and snapshots."""

import uuid
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.integrations.reconciliation import ReconciledRecord
from backend.app.models import (
    ImportBatch,
    Product,
    ProductPrice,
    SupplierCatalogSnapshot,
    SupplierProduct,
)


@dataclass
class ApplyOutcome:
    inserted: int = 0
    updated: int = 0
    unchanged: int = 0
    skipped: int = 0
    deactivated: int = 0
    snapshots: int = 0
    applied_records: list[ReconciledRecord] = field(default_factory=list)


def _close_open_price(
    db: Session, *, organization_id: uuid.UUID, supplier_product_id: uuid.UUID, until: date
) -> ProductPrice | None:
    current = db.scalar(
        select(ProductPrice)
        .where(
            ProductPrice.organization_id == organization_id,
            ProductPrice.supplier_product_id == supplier_product_id,
            ProductPrice.valid_to.is_(None),
        )
        .order_by(ProductPrice.valid_from.desc())
    )
    if current is None:
        return None
    if current.valid_from >= until:
        return current
    current.valid_to = until - timedelta(days=1)
    db.flush()
    return current


def _write_price(
    db: Session,
    *,
    organization_id: uuid.UUID,
    supplier_product_id: uuid.UUID,
    amount: Decimal,
    currency: str,
    minimum_order_quantity: Decimal,
    lead_days: int,
    effective_date: date,
) -> None:
    """Insert a price revision, reusing the row when the effective date already exists."""
    same_day = db.scalar(
        select(ProductPrice).where(
            ProductPrice.organization_id == organization_id,
            ProductPrice.supplier_product_id == supplier_product_id,
            ProductPrice.valid_from == effective_date,
        )
    )
    if same_day is not None:
        same_day.amount = amount
        same_day.currency_code = currency
        same_day.minimum_order_quantity = minimum_order_quantity
        same_day.lead_days = lead_days
        same_day.valid_to = None
        db.flush()
        return
    _close_open_price(
        db,
        organization_id=organization_id,
        supplier_product_id=supplier_product_id,
        until=effective_date,
    )
    db.add(
        ProductPrice(
            organization_id=organization_id,
            supplier_product_id=supplier_product_id,
            amount=amount,
            currency_code=currency,
            minimum_order_quantity=minimum_order_quantity,
            lead_days=lead_days,
            valid_from=effective_date,
        )
    )
    db.flush()


def record_snapshot(
    db: Session,
    *,
    batch: ImportBatch,
    supplier_product_id: uuid.UUID,
    record_amount: Decimal,
    currency: str,
    minimum_order_quantity: Decimal,
    lead_days: int,
    available: bool,
    effective_date: date,
) -> None:
    """Persist the observed supplier state, including unchanged observations."""
    db.add(
        SupplierCatalogSnapshot(
            organization_id=batch.organization_id,
            batch_id=batch.id,
            execution_id=batch.execution_id,
            supplier_product_id=supplier_product_id,
            amount=record_amount,
            currency_code=currency,
            minimum_order_quantity=minimum_order_quantity,
            lead_days=lead_days,
            available=available,
            effective_date=effective_date,
            source=batch.source_type,
        )
    )
    db.flush()


def apply_reconciled(
    db: Session,
    *,
    batch: ImportBatch,
    results: list[ReconciledRecord],
    supplier_id: uuid.UUID,
) -> ApplyOutcome:
    """Apply approved records inside the caller's transaction."""
    outcome = ApplyOutcome()
    for result in results:
        record = result.record
        if result.outcome == "new":
            product = Product(
                organization_id=batch.organization_id,
                sku=record.supplier_sku,
                description=record.description,
                unit=record.unit,
                hs_code=record.hs_code,
                active=True,
            )
            db.add(product)
            db.flush()
            mapping = SupplierProduct(
                organization_id=batch.organization_id,
                supplier_id=supplier_id,
                product_id=product.id,
                supplier_sku=record.supplier_sku,
                active=True,
            )
            db.add(mapping)
            db.flush()
            _write_price(
                db,
                organization_id=batch.organization_id,
                supplier_product_id=mapping.id,
                amount=record.unit_price,
                currency=record.currency,
                minimum_order_quantity=record.minimum_order_quantity,
                lead_days=record.lead_days,
                effective_date=record.effective_date,
            )
            record_snapshot(
                db,
                batch=batch,
                supplier_product_id=mapping.id,
                record_amount=record.unit_price,
                currency=record.currency,
                minimum_order_quantity=record.minimum_order_quantity,
                lead_days=record.lead_days,
                available=record.available,
                effective_date=record.effective_date,
            )
            result.product_id = product.id
            result.supplier_product_id = mapping.id
            outcome.inserted += 1
            outcome.snapshots += 1
            outcome.applied_records.append(result)
            continue
        if result.outcome in {"update", "discontinued"} and result.supplier_product_id:
            product = db.get(Product, result.product_id) if result.product_id else None
            mapping = db.get(SupplierProduct, result.supplier_product_id)
            if mapping is None or product is None:
                outcome.skipped += 1
                continue
            changed = {str(change["field"]) for change in result.changes}
            if result.outcome == "discontinued":
                mapping.active = False
                product.active = False
                outcome.deactivated += 1
            else:
                if "description" in changed:
                    product.description = record.description
                if "unit" in changed:
                    product.unit = record.unit
                mapping.active = record.available
                _write_price(
                    db,
                    organization_id=batch.organization_id,
                    supplier_product_id=mapping.id,
                    amount=record.unit_price,
                    currency=record.currency,
                    minimum_order_quantity=record.minimum_order_quantity,
                    lead_days=record.lead_days,
                    effective_date=record.effective_date,
                )
                outcome.updated += 1
            record_snapshot(
                db,
                batch=batch,
                supplier_product_id=mapping.id,
                record_amount=record.unit_price,
                currency=record.currency,
                minimum_order_quantity=record.minimum_order_quantity,
                lead_days=record.lead_days,
                available=record.available,
                effective_date=record.effective_date,
            )
            outcome.snapshots += 1
            outcome.applied_records.append(result)
            continue
        if result.outcome == "unchanged" and result.supplier_product_id:
            record_snapshot(
                db,
                batch=batch,
                supplier_product_id=result.supplier_product_id,
                record_amount=record.unit_price,
                currency=record.currency,
                minimum_order_quantity=record.minimum_order_quantity,
                lead_days=record.lead_days,
                available=record.available,
                effective_date=record.effective_date,
            )
            outcome.unchanged += 1
            outcome.snapshots += 1
            outcome.applied_records.append(result)
            continue
        outcome.skipped += 1
    return outcome


def deactivate_missing(
    db: Session, *, organization_id: uuid.UUID, supplier_id: uuid.UUID, keep: set[str]
) -> int:
    """Full snapshots deactivate absent mappings; products are never deleted."""
    mappings = db.scalars(
        select(SupplierProduct).where(
            SupplierProduct.organization_id == organization_id,
            SupplierProduct.supplier_id == supplier_id,
            SupplierProduct.active.is_(True),
        )
    ).all()
    deactivated = 0
    for mapping in mappings:
        if mapping.supplier_sku in keep:
            continue
        mapping.active = False
        product = db.get(Product, mapping.product_id)
        if product is not None:
            product.active = False
        deactivated += 1
    db.flush()
    return deactivated
