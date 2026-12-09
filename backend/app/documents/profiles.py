"""Reusable parser profiles for supplier document layouts (code-versioned, replaceable)."""

from dataclasses import dataclass, field


@dataclass(frozen=True)
class ParserProfile:
    """Declarative layout knowledge; parsing logic stays shared and generic."""

    name: str
    version: str
    document_types: tuple[str, ...]
    decimal_style: str
    aliases: dict[str, tuple[str, ...]]
    column_aliases: dict[str, tuple[str, ...]]
    markers: tuple[str, ...] = ()
    required_fields: tuple[str, ...] = ("document_number", "document_date", "currency")
    supplier_sku_prefix: str | None = None
    extra: dict[str, str] = field(default_factory=dict)


HEADER_ALIASES: dict[str, tuple[str, ...]] = {
    "document_number": (
        "invoice no",
        "invoice number",
        "invoice #",
        "commercial invoice no",
        "proforma invoice no",
        "packing list no",
        "quotation no",
        "quote no",
        "purchase order no",
        "po no",
        "po number",
        "document no",
        "doc no",
        "no.",
        "reference",
    ),
    "document_date": (
        "invoice date",
        "date of issue",
        "issue date",
        "document date",
        "date",
        "dated",
    ),
    "supplier_name": ("supplier", "seller", "exporter", "shipper", "vendor", "supplier name"),
    "supplier_address": ("supplier address", "seller address", "exporter address", "address"),
    "buyer_name": ("buyer", "consignee", "importer", "customer", "bill to", "buyer name"),
    "buyer_address": ("buyer address", "consignee address", "delivery address"),
    "purchase_order_reference": (
        "po reference",
        "purchase order",
        "po number",
        "p.o. no",
        "order no",
        "your order",
        "our order",
    ),
    "currency": ("currency", "curr", "ccy"),
    "incoterms": ("incoterms", "incoterm", "terms of delivery", "delivery terms", "trade terms"),
    "payment_terms": ("payment terms", "terms of payment", "payment"),
    "country_of_origin": ("country of origin", "origin", "made in"),
    "destination": ("destination", "port of discharge", "delivery to", "final destination"),
    "subtotal": ("subtotal", "sub total", "net amount", "goods value"),
    "freight_charges": ("freight", "freight charges", "freight amount", "shipping cost"),
    "insurance_charges": ("insurance", "insurance charges", "insurance cost"),
    "discount": ("discount", "discount amount", "less discount"),
    "other_charges": ("other charges", "additional charges", "misc charges", "handling"),
    "total_amount": (
        "total",
        "grand total",
        "invoice total",
        "total amount",
        "amount due",
        "total value",
    ),
    "total_packages": ("total packages", "packages", "no of packages", "number of packages"),
    "total_gross_weight": ("total gross weight", "gross weight", "g.w."),
    "total_net_weight": ("total net weight", "net weight", "n.w."),
}

COLUMN_ALIASES: dict[str, tuple[str, ...]] = {
    "line_number": ("#", "no", "item", "line", "s/n", "seq"),
    "internal_sku": ("sku", "internal sku", "product code", "our code", "item code"),
    "supplier_sku": (
        "supplier sku",
        "supplier code",
        "item no",
        "art no",
        "art.-nr",
        "part no",
        "model",
        "catalogue no",
        "cat no",
    ),
    "description": ("description", "description of goods", "goods", "product", "item description"),
    "hs_code": ("hs code", "hs-code", "hts", "tariff code", "customs code", "hs"),
    "quantity": ("qty", "quantity", "qty (pcs)", "pcs", "units"),
    "uom": ("uom", "unit", "u/m", "unit of measure", "meas."),
    "unit_price": ("unit price", "price", "unit cost", "price/unit", "unit price (usd)"),
    "line_amount": ("amount", "line total", "total", "value", "extended price"),
    "country_of_origin": ("origin", "country of origin", "c/o"),
    "package_quantity": ("packages", "pkgs", "cartons", "ctns", "boxes"),
    "gross_weight": ("gross weight", "gross kg", "g.w.", "gw"),
    "net_weight": ("net weight", "net kg", "n.w.", "nw"),
    "dimensions": ("dimensions", "dims", "size", "measurement"),
    "package_type": ("package type", "packing", "package"),
    "currency_code": ("currency", "ccy"),
}

GENERIC = ParserProfile(
    name="generic",
    version="1.0.0",
    document_types=(
        "commercial_invoice",
        "proforma_invoice",
        "packing_list",
        "purchase_order",
        "supplier_quotation",
        "supplier_price_list",
        "bill_of_lading",
        "air_waybill",
        "unknown",
    ),
    decimal_style="international",
    aliases=HEADER_ALIASES,
    column_aliases=COLUMN_ALIASES,
    markers=(),
)

SHENZHEN = ParserProfile(
    name="shenzhen-electronics",
    version="1.0.0",
    document_types=("commercial_invoice", "proforma_invoice"),
    decimal_style="international",
    aliases={
        **HEADER_ALIASES,
        "document_number": ("invoice no.", "invoice no", "commercial invoice no."),
        "supplier_name": ("exporter", "seller"),
        "buyer_name": ("consignee", "buyer"),
        "total_amount": ("total amount", "grand total"),
    },
    column_aliases={
        **COLUMN_ALIASES,
        "supplier_sku": (*COLUMN_ALIASES["supplier_sku"], "item no.", "part no."),
        "description": (*COLUMN_ALIASES["description"], "description of goods"),
        "quantity": (*COLUMN_ALIASES["quantity"], "qty (pcs)"),
        "unit_price": (*COLUMN_ALIASES["unit_price"], "unit price (usd)"),
        "line_amount": (*COLUMN_ALIASES["line_amount"], "amount (usd)"),
        "hs_code": (*COLUMN_ALIASES["hs_code"], "hts code"),
    },
    markers=("commercial invoice", "shenzhen", "exporter", "consignee"),
    supplier_sku_prefix="SZ-",
)

HONGKONG = ParserProfile(
    name="hongkong-trading",
    version="1.0.0",
    document_types=("commercial_invoice", "packing_list", "proforma_invoice"),
    decimal_style="european",
    aliases={
        **HEADER_ALIASES,
        "document_number": ("invoice no", "our ref", "ref"),
        "document_date": ("date", "invoice date"),
        "incoterms": ("incoterms", "delivery terms"),
        "total_amount": ("total", "total amount", "balance due"),
    },
    column_aliases={
        **COLUMN_ALIASES,
        "supplier_sku": (*COLUMN_ALIASES["supplier_sku"], "code", "catalogue no"),
        "description": (*COLUMN_ALIASES["description"], "goods"),
        "quantity": (*COLUMN_ALIASES["quantity"],),
        "unit_price": (*COLUMN_ALIASES["unit_price"],),
        "line_amount": (*COLUMN_ALIASES["line_amount"], "amt"),
        "package_quantity": (*COLUMN_ALIASES["package_quantity"], "ctns"),
        "gross_weight": (*COLUMN_ALIASES["gross_weight"], "g.w."),
        "net_weight": (*COLUMN_ALIASES["net_weight"], "n.w."),
        "dimensions": (*COLUMN_ALIASES["dimensions"], "cbm"),
    },
    markers=("hong kong", "hongkong", "balance due", "trading"),
    supplier_sku_prefix="HK-",
)

EUROPEAN = ParserProfile(
    name="european-textile",
    version="1.0.0",
    document_types=("commercial_invoice", "packing_list"),
    decimal_style="european",
    aliases={
        **HEADER_ALIASES,
        "document_number": ("rechnungsnummer", "invoice no", "invoice number"),
        "document_date": ("rechnungsdatum", "datum", "date"),
        "supplier_name": ("lieferant", "verkäufer", "supplier"),
        "buyer_name": ("käufer", "kunde", "buyer"),
        "total_amount": ("gesamtbetrag", "total", "summe"),
        "subtotal": ("zwischensumme", "subtotal", "net amount"),
        "currency": ("währung", "waehrung", "currency"),
        "incoterms": ("lieferbedingungen", "incoterms"),
    },
    column_aliases={
        **COLUMN_ALIASES,
        "supplier_sku": (*COLUMN_ALIASES["supplier_sku"], "art.-nr.", "artikel", "art no"),
        "description": (*COLUMN_ALIASES["description"], "bezeichnung", "ware"),
        "quantity": (*COLUMN_ALIASES["quantity"], "menge"),
        "unit_price": (*COLUMN_ALIASES["unit_price"], "einzelpreis", "preis"),
        "line_amount": (*COLUMN_ALIASES["line_amount"], "gesamt", "betrag"),
        "gross_weight": (*COLUMN_ALIASES["gross_weight"], "bruttogewicht"),
        "net_weight": (*COLUMN_ALIASES["net_weight"], "nettogewicht"),
    },
    markers=("rechnung", "lieferant", "gesamtbetrag", "art.-nr"),
    supplier_sku_prefix="EU-",
)

PROFILES: dict[str, ParserProfile] = {
    profile.name: profile for profile in (GENERIC, SHENZHEN, HONGKONG, EUROPEAN)
}


def get_profile(name: str | None) -> ParserProfile:
    return PROFILES.get(name or "generic", GENERIC)


def profile_catalog() -> list[dict[str, object]]:
    return [
        {
            "name": profile.name,
            "version": profile.version,
            "document_types": list(profile.document_types),
            "decimal_style": profile.decimal_style,
            "header_fields": sorted(profile.aliases),
            "columns": sorted(profile.column_aliases),
            "markers": list(profile.markers),
            "required_fields": list(profile.required_fields),
        }
        for profile in PROFILES.values()
    ]
