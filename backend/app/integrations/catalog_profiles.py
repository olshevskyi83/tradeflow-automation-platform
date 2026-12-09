"""Catalog import profiles: header aliases, date formats and decimal conventions."""

from dataclasses import dataclass

FIELDS = (
    "supplier_sku",
    "description",
    "unit",
    "unit_price",
    "currency",
    "lead_days",
    "effective_date",
    "minimum_order_quantity",
    "available",
    "category",
    "hs_code",
    "status",
)


@dataclass(frozen=True)
class ImportProfile:
    name: str
    version: str
    column_aliases: dict[str, tuple[str, ...]]
    date_formats: tuple[str, ...]
    decimal_style: str
    delimiter_candidates: tuple[str, ...] = (",", ";", "\t", "|")

    def alias_map(self) -> dict[str, str]:
        mapping: dict[str, str] = {}
        for field_name, aliases in self.column_aliases.items():
            for alias in aliases:
                mapping[" ".join(alias.lower().split())] = field_name
        return mapping


COMMON_ALIASES: dict[str, tuple[str, ...]] = {
    "supplier_sku": (
        "supplier_sku",
        "supplier sku",
        "sku",
        "article",
        "article number",
        "item code",
        "artikelnummer",
        "artikel",
    ),
    "description": ("description", "product description", "name", "product name", "bezeichnung"),
    "unit": ("unit", "uom", "unit of measure", "unit of measurement", "einheit"),
    "unit_price": (
        "unit_price",
        "unit price",
        "price",
        "price per unit",
        "list price",
        "preis",
        "ek-preis",
    ),
    "currency": ("currency", "currency_code", "ccy", "waehrung", "währung"),
    "lead_days": ("lead_days", "lead time", "leadtime", "delivery days", "lieferzeit"),
    "effective_date": ("effective_date", "valid from", "effective", "gueltig ab", "gültig ab"),
    "minimum_order_quantity": (
        "minimum_order_quantity",
        "moq",
        "min order",
        "minimum order",
        "mindestbestellmenge",
    ),
    "available": ("available", "availability", "in stock", "verfuegbar", "verfügbar"),
    "category": ("category", "product group", "group", "kategorie"),
    "hs_code": ("hs_code", "hs code", "tariff code", "commodity code", "zolltarif"),
    "status": ("status", "product status", "state"),
}

PROFILES: dict[str, ImportProfile] = {
    "supplier_catalog_v1": ImportProfile(
        name="supplier_catalog_v1",
        version="1.0",
        column_aliases=COMMON_ALIASES,
        date_formats=("%Y-%m-%d", "%d/%m/%Y", "%d.%m.%Y", "%Y/%m/%d"),
        decimal_style="auto",
    ),
    "supplier_catalog_eu": ImportProfile(
        name="supplier_catalog_eu",
        version="1.0",
        column_aliases=COMMON_ALIASES,
        date_formats=("%d.%m.%Y", "%d/%m/%Y", "%Y-%m-%d"),
        decimal_style="eu",
    ),
    "supplier_catalog_us": ImportProfile(
        name="supplier_catalog_us",
        version="1.0",
        column_aliases=COMMON_ALIASES,
        date_formats=("%m/%d/%Y", "%Y-%m-%d", "%d/%m/%Y"),
        decimal_style="us",
    ),
}
DEFAULT_PROFILE = "supplier_catalog_v1"


def get_profile(name: str | None) -> ImportProfile:
    return PROFILES.get(name or DEFAULT_PROFILE, PROFILES[DEFAULT_PROFILE])


def profile_catalog() -> list[dict[str, object]]:
    return [
        {
            "name": profile.name,
            "version": profile.version,
            "decimal_style": profile.decimal_style,
            "date_formats": list(profile.date_formats),
            "fields": sorted(profile.column_aliases),
        }
        for profile in PROFILES.values()
    ]
