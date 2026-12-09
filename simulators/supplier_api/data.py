"""Deterministic synthetic supplier catalog used by the REST and SFTP simulators.

Fictional business identities only. Values are derived from stable hashes so every run
produces identical data without random state.
"""

import hashlib
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

SUPPLIERS = (
    {
        "supplier_id": "SUP-ALPHA-ELEC",
        "name": "Alpha Electronics Trading",
        "currency": "USD",
        "country": "HK",
        "units": ("PCS", "SET", "BOX"),
        "categories": ("Connectors", "Passive Components", "Power Modules"),
    },
    {
        "supplier_id": "SUP-BETA-TEXT",
        "name": "Beta Textile Manufacturing",
        "currency": "CNY",
        "country": "CN",
        "units": ("MTR", "ROLL", "PCS"),
        "categories": ("Woven Fabric", "Knitted Fabric", "Trims"),
    },
)
CURRENCY_BY_INDEX = ("USD", "HKD", "CNY")
EFFECTIVE_BASE = date(2026, 8, 1)


@dataclass(frozen=True)
class Product:
    supplier_id: str
    supplier_sku: str
    description: str
    unit: str
    unit_price: Decimal
    currency: str
    lead_days: int
    minimum_order_quantity: Decimal
    effective_date: date
    available: bool
    category: str
    hs_code: str
    status: str
    sequence: int

    def item(self, *, price_factor: Decimal = Decimal("1")) -> dict[str, object]:
        price = (self.unit_price * price_factor).quantize(Decimal("0.0001"))
        return {
            "supplier_sku": self.supplier_sku,
            "description": self.description,
            "unit": self.unit,
            "unit_price": f"{price:.4f}",
            "currency": self.currency,
            "lead_days": self.lead_days,
            "effective_date": self.effective_date.isoformat(),
            "minimum_order_quantity": f"{self.minimum_order_quantity:.3f}",
            "available": self.available,
            "category": self.category,
            "hs_code": self.hs_code,
            "status": self.status,
        }


def _digest(value: str) -> int:
    return int(hashlib.sha256(value.encode()).hexdigest()[:12], 16)


def _price(sku: str) -> Decimal:
    cents = 150 + _digest(f"price:{sku}") % 980_000
    return (Decimal(cents) / Decimal(100)).quantize(Decimal("0.0001"))


def build_catalog(supplier_id: str, count: int = 150) -> list[Product]:
    supplier = next(item for item in SUPPLIERS if item["supplier_id"] == supplier_id)
    prefix = "AE" if supplier_id == "SUP-ALPHA-ELEC" else "BT"
    products: list[Product] = []
    for index in range(1, count + 1):
        sku = f"{prefix}-{index:05d}"
        seed = _digest(f"{supplier_id}:{sku}")
        products.append(
            Product(
                supplier_id=supplier_id,
                supplier_sku=sku,
                description=f"{supplier['categories'][index % len(supplier['categories'])]} "
                f"item {index:04d}",
                unit=supplier["units"][seed % len(supplier["units"])],
                unit_price=_price(sku),
                currency=CURRENCY_BY_INDEX[seed % len(CURRENCY_BY_INDEX)]
                if index % 7 == 0
                else str(supplier["currency"]),
                lead_days=seed % 45,
                minimum_order_quantity=Decimal((seed % 500) + 1).quantize(Decimal("0.001")),
                effective_date=EFFECTIVE_BASE + timedelta(days=seed % 30),
                available=index % 23 != 0,
                category=supplier["categories"][index % len(supplier["categories"])],
                hs_code=f"85{seed % 10000:04d}" if prefix == "AE" else f"52{seed % 10000:04d}",
                status="active",
                sequence=index,
            )
        )
    return products


def catalog_items(
    supplier_id: str,
    *,
    cursor: int = 0,
    limit: int = 50,
    mode: str = "full",
    price_factor: Decimal = Decimal("1"),
) -> tuple[list[dict[str, object]], int | None]:
    """Return one page of contract items plus the next cursor (None when finished)."""
    products = build_catalog(supplier_id)
    if mode == "incremental":
        products = [product for product in products if product.sequence % 7 == 0]
    window = products[cursor : cursor + limit]
    items = [product.item(price_factor=price_factor) for product in window]
    next_cursor = cursor + limit
    return items, (next_cursor if next_cursor < len(products) else None)


def price_projection(supplier_id: str) -> list[dict[str, object]]:
    return [
        {
            "supplier_sku": product.supplier_sku,
            "unit_price": f"{product.unit_price:.4f}",
            "currency": product.currency,
            "effective_date": product.effective_date.isoformat(),
        }
        for product in build_catalog(supplier_id)
    ]


def availability_projection(supplier_id: str) -> list[dict[str, object]]:
    return [
        {"supplier_sku": product.supplier_sku, "available": product.available}
        for product in build_catalog(supplier_id)
    ]


def lead_time_projection(supplier_id: str) -> list[dict[str, object]]:
    return [
        {"supplier_sku": product.supplier_sku, "lead_days": product.lead_days}
        for product in build_catalog(supplier_id)
    ]


def dataset_digest(supplier_id: str) -> str:
    items = [product.item() for product in build_catalog(supplier_id)]
    payload = repr(items).encode()
    return hashlib.sha256(payload).hexdigest()
