"""Deterministic reconciliation between incoming records and the current catalog."""

import uuid
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.integrations.types import NormalizedCatalogRecord
from backend.app.models import Product, ProductPrice, SupplierProduct


@dataclass
class CatalogState:
    """Current authoritative state for one supplier SKU mapping."""

    supplier_product_id: uuid.UUID
    product_id: uuid.UUID
    supplier_sku: str
    internal_sku: str
    description: str
    unit: str
    amount: Decimal | None
    currency: str | None
    minimum_order_quantity: Decimal | None
    lead_days: int | None
    effective_date: date | None
    mapping_active: bool
    product_active: bool

    def snapshot(self) -> dict[str, object]:
        return {
            "description": self.description,
            "unit": self.unit,
            "amount": str(self.amount) if self.amount is not None else None,
            "currency": self.currency,
            "minimum_order_quantity": (
                str(self.minimum_order_quantity)
                if self.minimum_order_quantity is not None
                else None
            ),
            "lead_days": self.lead_days,
            "available": self.mapping_active,
            "status": "active" if self.mapping_active else "discontinued",
        }


@dataclass
class ReconciledRecord:
    record: NormalizedCatalogRecord
    outcome: str
    product_id: uuid.UUID | None = None
    supplier_product_id: uuid.UUID | None = None
    changes: list[dict[str, object]] = field(default_factory=list)
    previous: dict[str, object] = field(default_factory=dict)


def load_catalog_state(
    db: Session, *, organization_id: uuid.UUID, supplier_id: uuid.UUID
) -> dict[str, CatalogState]:
    """Load mappings and open prices for one supplier keyed by supplier SKU."""
    rows = db.execute(
        select(SupplierProduct, Product)
        .join(
            Product,
            (Product.id == SupplierProduct.product_id)
            & (Product.organization_id == SupplierProduct.organization_id),
        )
        .where(
            SupplierProduct.organization_id == organization_id,
            SupplierProduct.supplier_id == supplier_id,
        )
    ).all()
    open_price: dict[uuid.UUID, ProductPrice] = {}
    if rows:
        for price in db.scalars(
            select(ProductPrice).where(
                ProductPrice.organization_id == organization_id,
                ProductPrice.supplier_product_id.in_([row[0].id for row in rows]),
                ProductPrice.valid_to.is_(None),
            )
        ).all():
            open_price[price.supplier_product_id] = price
    state: dict[str, CatalogState] = {}
    for supplier_product, product in rows:
        price = open_price.get(supplier_product.id)
        state[supplier_product.supplier_sku] = CatalogState(
            supplier_product_id=supplier_product.id,
            product_id=product.id,
            supplier_sku=supplier_product.supplier_sku,
            internal_sku=product.sku,
            description=product.description,
            unit=product.unit,
            amount=price.amount if price else None,
            currency=price.currency_code if price else None,
            minimum_order_quantity=price.minimum_order_quantity if price else None,
            lead_days=price.lead_days if price else None,
            effective_date=price.valid_from if price else None,
            mapping_active=supplier_product.active,
            product_active=product.active,
        )
    return state


def existing_internal_skus(db: Session, *, organization_id: uuid.UUID) -> dict[str, uuid.UUID]:
    """Map internal SKU to product id so new supplier SKUs cannot silently claim one."""
    rows = db.execute(
        select(Product.sku, Product.id).where(Product.organization_id == organization_id)
    ).all()
    return {sku: product_id for sku, product_id in rows}


def _diff(state: CatalogState, record: NormalizedCatalogRecord) -> list[dict[str, object]]:
    changes: list[dict[str, object]] = []
    if state.description != record.description:
        changes.append(
            {"field": "description", "from": state.description, "to": record.description}
        )
    if state.unit != record.unit:
        changes.append({"field": "unit", "from": state.unit, "to": record.unit})
    if state.amount is None or state.amount != record.unit_price:
        changes.append(
            {
                "field": "unit_price",
                "from": str(state.amount) if state.amount is not None else None,
                "to": str(record.unit_price),
            }
        )
    if state.currency is None or state.currency != record.currency:
        changes.append({"field": "currency", "from": state.currency, "to": record.currency})
    if (
        state.minimum_order_quantity is None
        or state.minimum_order_quantity != record.minimum_order_quantity
    ):
        changes.append(
            {
                "field": "minimum_order_quantity",
                "from": str(state.minimum_order_quantity)
                if state.minimum_order_quantity is not None
                else None,
                "to": str(record.minimum_order_quantity),
            }
        )
    if state.lead_days is None or state.lead_days != record.lead_days:
        changes.append({"field": "lead_days", "from": state.lead_days, "to": record.lead_days})
    if state.mapping_active != record.available:
        changes.append({"field": "available", "from": state.mapping_active, "to": record.available})
    return changes


def reconcile(
    records: list[NormalizedCatalogRecord],
    *,
    state: dict[str, CatalogState],
    internal_skus: dict[str, uuid.UUID],
    mode: str,
) -> tuple[list[ReconciledRecord], dict[str, int], list[ReconciledRecord]]:
    """Classify each record; returns results, counters and duplicate rows."""
    results: list[ReconciledRecord] = []
    duplicates: list[ReconciledRecord] = []
    seen: dict[str, NormalizedCatalogRecord] = {}
    summary = {
        "new": 0,
        "update": 0,
        "unchanged": 0,
        "conflict": 0,
        "duplicate": 0,
        "discontinued": 0,
    }
    for record in records:
        previous = seen.get(record.supplier_sku)
        if previous is not None:
            duplicates.append(
                ReconciledRecord(record=record, outcome="duplicate", previous=previous.raw)
            )
            summary["duplicate"] += 1
            continue
        seen[record.supplier_sku] = record
        current = state.get(record.supplier_sku)
        if current is None:
            conflicting = internal_skus.get(record.supplier_sku)
            if conflicting is not None:
                results.append(
                    ReconciledRecord(record=record, outcome="conflict", product_id=conflicting)
                )
                summary["conflict"] += 1
                continue
            results.append(ReconciledRecord(record=record, outcome="new"))
            summary["new"] += 1
            continue
        changes = _diff(current, record)
        if record.status == "discontinued":
            results.append(
                ReconciledRecord(
                    record=record,
                    outcome="discontinued",
                    product_id=current.product_id,
                    supplier_product_id=current.supplier_product_id,
                    changes=changes,
                    previous=current.snapshot(),
                )
            )
            summary["discontinued"] += 1
            continue
        if not changes:
            results.append(
                ReconciledRecord(
                    record=record,
                    outcome="unchanged",
                    product_id=current.product_id,
                    supplier_product_id=current.supplier_product_id,
                    previous=current.snapshot(),
                )
            )
            summary["unchanged"] += 1
            continue
        results.append(
            ReconciledRecord(
                record=record,
                outcome="update",
                product_id=current.product_id,
                supplier_product_id=current.supplier_product_id,
                changes=changes,
                previous=current.snapshot(),
            )
        )
        summary["update"] += 1
    missing = [sku for sku in state if sku not in seen]
    summary["missing_in_full_snapshot"] = len(missing) if mode == "full" else 0
    return results, summary, duplicates
