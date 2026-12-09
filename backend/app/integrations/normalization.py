"""Value normalization: exact decimal parsing, date formats, units and currencies."""

from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation

from backend.app.integrations.catalog_profiles import ImportProfile
from backend.app.integrations.types import NormalizedCatalogRecord, RawCatalogRecord

MAX_PRICE = Decimal("1000000000")
MAX_MOQ = Decimal("1000000")
MAX_LEAD_DAYS = 3650
PRICE_SCALE = Decimal("0.0001")
MOQ_SCALE = Decimal("0.001")


@dataclass
class NormalizationResult:
    """Normalized record plus field-level issues as (rule, field, message, raw) tuples."""

    record: NormalizedCatalogRecord | None
    issues: list[tuple[str, str, str | None, str | None]] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.record is not None


def parse_decimal(raw: str | None, *, style: str = "auto") -> Decimal | None:
    """Parse a decimal without binary floating point and honour regional grouping."""
    if raw is None:
        return None
    text = raw.strip().replace("\u00a0", "").replace(" ", "")
    if not text:
        return None
    if text.startswith("(") and text.endswith(")"):
        return None
    for symbol in ("$", "€", "£", "¥"):
        text = text.replace(symbol, "")
    if "," in text and "." in text:
        if text.rfind(",") > text.rfind("."):
            text = text.replace(".", "").replace(",", ".")
        else:
            text = text.replace(",", "")
    elif "," in text:
        decimals = text.split(",")[-1]
        if style == "eu" or (style == "auto" and len(decimals) != 3):
            text = text.replace(",", ".")
        elif len(decimals) == 3:
            text = text.replace(",", "")
        else:
            text = text.replace(",", ".")
    elif text.count(".") > 1:
        text = text.replace(".", "")
    try:
        return Decimal(text)
    except (InvalidOperation, ValueError):
        return None


def parse_date(raw: str | None, profile: ImportProfile) -> date | None:
    if raw is None:
        return None
    text = raw.strip()
    if not text:
        return None
    if text.isdigit() and len(text) in {5, 6}:
        return date(1899, 12, 30) + timedelta(days=int(text))
    for fmt in profile.date_formats:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(text).date()
    except ValueError:
        return None


def normalize_record(
    raw: RawCatalogRecord,
    *,
    profile: ImportProfile,
    allowed_currencies: set[str],
    default_currency: str | None,
) -> NormalizationResult:
    """Normalize one raw record, collecting field-level issues instead of raising."""
    issues: list[tuple[str, str, str | None, str | None]] = []

    def issue(rule: str, field_name: str, message: str, value: str | None) -> None:
        issues.append((rule, field_name, message, value))

    sku = (raw.supplier_sku or "").strip()
    if not sku:
        issue("missing_supplier_sku", "supplier_sku", "supplier SKU is required", None)
    elif len(sku) > 80 or any(character.isspace() for character in sku):
        issue(
            "invalid_supplier_sku",
            "supplier_sku",
            "supplier SKU must be 1-80 characters without spaces",
            sku,
        )
    description = (raw.description or "").strip()
    if not description:
        issue("missing_description", "description", "description is required", None)
    elif len(description) > 500:
        issue("invalid_description", "description", "description exceeds 500 characters", None)
    unit = (raw.unit or "").strip().upper()
    if not unit:
        issue("missing_unit", "unit", "unit of measure is required", None)
    elif len(unit) > 20:
        issue("invalid_unit", "unit", "unit of measure exceeds 20 characters", unit)

    price = parse_decimal(raw.unit_price, style=profile.decimal_style)
    if price is None:
        issue("invalid_price", "unit_price", "unit price could not be parsed", raw.unit_price)
    elif price <= 0:
        issue("invalid_price", "unit_price", "unit price must be greater than zero", raw.unit_price)
    elif price > MAX_PRICE:
        issue("invalid_price", "unit_price", "unit price exceeds the supported maximum", None)
    elif price != price.quantize(PRICE_SCALE):
        issue(
            "invalid_price",
            "unit_price",
            "unit price has more than four decimal places",
            raw.unit_price,
        )

    currency = (raw.currency or default_currency or "").strip().upper()
    if not currency:
        issue("missing_currency", "currency", "currency is required", None)
    elif currency not in allowed_currencies:
        issue("unsupported_currency", "currency", "currency is not configured", currency)

    lead_days = raw.lead_days
    if lead_days is None:
        issue("invalid_lead_time", "lead_days", "lead time could not be parsed", None)
    elif lead_days < 0 or lead_days > MAX_LEAD_DAYS:
        issue("invalid_lead_time", "lead_days", "lead time is out of range", str(lead_days))

    effective = parse_date(raw.effective_date, profile)
    if effective is None:
        issue(
            "invalid_effective_date",
            "effective_date",
            "effective date could not be parsed",
            raw.effective_date,
        )
    else:
        today = datetime.now(UTC).date()
        upper = date(today.year + 5, today.month, min(today.day, 28))
        if effective.year < 2000 or effective > upper:
            issue(
                "invalid_effective_date",
                "effective_date",
                "effective date is implausible",
                raw.effective_date,
            )

    moq_raw = raw.minimum_order_quantity
    moq = parse_decimal(moq_raw, style=profile.decimal_style) if moq_raw else Decimal("1")
    if moq is None:
        issue(
            "invalid_minimum_order_quantity",
            "minimum_order_quantity",
            "minimum order quantity could not be parsed",
            moq_raw,
        )
    elif moq <= 0:
        issue(
            "invalid_minimum_order_quantity",
            "minimum_order_quantity",
            "minimum order quantity must be greater than zero",
            moq_raw,
        )
    elif moq > MAX_MOQ:
        issue(
            "invalid_minimum_order_quantity",
            "minimum_order_quantity",
            "minimum order quantity exceeds the supported maximum",
            moq_raw,
        )
    elif moq != moq.quantize(MOQ_SCALE):
        issue(
            "invalid_minimum_order_quantity",
            "minimum_order_quantity",
            "minimum order quantity has more than three decimal places",
            moq_raw,
        )

    status = (raw.status or "active").strip().lower()
    if status in {"discontinued", "obsolete", "inactive"}:
        status = "discontinued"
    elif status not in {"active", "discontinued"}:
        issue("invalid_product_status", "status", "product status is not recognized", raw.status)
        status = "active"
    available = raw.available if raw.available is not None else status != "discontinued"

    hs_code = (raw.hs_code or "").strip() or None
    if hs_code and (not hs_code.isdigit() or len(hs_code) not in {6, 8, 10}):
        issue("invalid_hs_code", "hs_code", "HS code must be 6, 8 or 10 digits", hs_code)
        hs_code = None

    category = (raw.category or "").strip() or None
    if issues:
        return NormalizationResult(record=None, issues=issues)
    return NormalizationResult(
        record=NormalizedCatalogRecord(
            supplier_sku=sku,
            description=description,
            unit=unit,
            unit_price=price,  # type: ignore[arg-type]
            currency=currency,
            lead_days=int(lead_days),  # type: ignore[arg-type]
            effective_date=effective,  # type: ignore[arg-type]
            minimum_order_quantity=moq,  # type: ignore[arg-type]
            available=bool(available),
            row_number=raw.row_number,
            category=category,
            hs_code=hs_code,
            status=status,
            raw=raw.raw_values(),
        ),
        issues=issues,
    )
