"""Business validation rules with stable identifiers for trade documents."""

import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.models import Currency, Product, ProductPrice, SupplierProduct

MONEY = Decimal("0.0001")
ABSOLUTE_TOLERANCE = Decimal("0.02")
RELATIVE_TOLERANCE = Decimal("0.005")
HS_LENGTHS = {6, 8, 10}

SEVERITY_ERROR = "error"
SEVERITY_WARNING = "warning"
SEVERITY_INFO = "info"

REQUIRED_HEADER = ("document_number", "document_date", "supplier_name", "currency")
REQUIRED_BY_TYPE = {
    "commercial_invoice": ("document_number", "document_date", "supplier_name", "currency"),
    "proforma_invoice": ("document_number", "document_date", "supplier_name", "currency"),
    "packing_list": ("document_number", "document_date", "supplier_name"),
    "supplier_quotation": ("document_number", "document_date", "supplier_name", "currency"),
    "purchase_order": ("document_number", "supplier_name"),
    "supplier_price_list": ("currency",),
    "bill_of_lading": ("document_number",),
    "air_waybill": ("document_number",),
    "unknown": ("document_number",),
}


@dataclass
class ValidationIssue:
    rule_id: str
    category: str
    severity: str
    message: str
    field_name: str | None = None
    line_number: int | None = None
    actual_value: str | None = None
    expected_value: str | None = None
    metadata: dict = field(default_factory=dict)


@dataclass
class ValidationContext:
    currencies: set[str]
    products: dict[str, Product]
    mappings: dict[str, list[SupplierProduct]]
    prices: dict[uuid.UUID, ProductPrice]
    supplier_id: uuid.UUID | None

    @classmethod
    def load(
        cls, db: Session, organization_id: uuid.UUID, supplier_id: uuid.UUID | None
    ) -> "ValidationContext":
        currencies = set(db.scalars(select(Currency.code).where(Currency.active.is_(True))).all())
        products = {
            product.sku.upper(): product
            for product in db.scalars(
                select(Product).where(Product.organization_id == organization_id)
            ).all()
        }
        mappings: dict[str, list[SupplierProduct]] = {}
        for mapping in db.scalars(
            select(SupplierProduct).where(SupplierProduct.organization_id == organization_id)
        ).all():
            mappings.setdefault(mapping.supplier_sku.upper(), []).append(mapping)
        prices: dict[uuid.UUID, ProductPrice] = {}
        for price in db.scalars(
            select(ProductPrice)
            .where(ProductPrice.organization_id == organization_id)
            .order_by(ProductPrice.valid_from.asc())
        ).all():
            prices[price.supplier_product_id] = price
        return cls(currencies, products, mappings, prices, supplier_id)


def _money(value: Decimal | None) -> str | None:
    return format(value.quantize(MONEY), "f") if value is not None else None


def _decimal(value: object) -> Decimal | None:
    if value is None or value == "":
        return None
    try:
        return Decimal(str(value))
    except (ArithmeticError, ValueError):
        return None


def _within_tolerance(actual: Decimal, expected: Decimal) -> bool:
    difference = abs(actual - expected)
    if difference <= ABSOLUTE_TOLERANCE:
        return True
    if expected == 0:
        return False
    return difference / abs(expected) <= RELATIVE_TOLERANCE


def validate(
    header: dict[str, str | None],
    lines: list[dict[str, object]],
    context: ValidationContext,
    *,
    document_type: str,
    existing_numbers: set[str] | None = None,
    today: date | None = None,
) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []
    today = today or datetime.now(UTC).date()

    for field_name in REQUIRED_BY_TYPE.get(document_type, REQUIRED_HEADER):
        if not header.get(field_name):
            issues.append(
                ValidationIssue(
                    "DOC-REQ-001",
                    "document_completeness",
                    SEVERITY_ERROR,
                    f"Required field {field_name.replace('_', ' ')} is missing.",
                    field_name=field_name,
                    expected_value="a value",
                )
            )

    document_date = header.get("document_date")
    parsed_date: date | None = None
    if document_date:
        try:
            parsed_date = date.fromisoformat(document_date)
        except ValueError:
            issues.append(
                ValidationIssue(
                    "DOC-DATE-001",
                    "document_completeness",
                    SEVERITY_ERROR,
                    "Document date is not a valid ISO date.",
                    field_name="document_date",
                    actual_value=document_date,
                    expected_value="YYYY-MM-DD",
                )
            )
    if parsed_date is not None:
        if parsed_date > today + timedelta(days=1):
            issues.append(
                ValidationIssue(
                    "DOC-DATE-002",
                    "document_completeness",
                    SEVERITY_ERROR,
                    "Document date is in the future.",
                    field_name="document_date",
                    actual_value=parsed_date.isoformat(),
                    expected_value=f"on or before {today.isoformat()}",
                )
            )
        elif parsed_date < today - timedelta(days=365 * 5):
            issues.append(
                ValidationIssue(
                    "DOC-DATE-003",
                    "document_completeness",
                    SEVERITY_WARNING,
                    "Document date is more than five years old.",
                    field_name="document_date",
                    actual_value=parsed_date.isoformat(),
                )
            )

    currency = header.get("currency")
    if currency and currency not in context.currencies:
        issues.append(
            ValidationIssue(
                "DOC-CUR-001",
                "document_completeness",
                SEVERITY_ERROR,
                f"Currency {currency} is not configured for this organization.",
                field_name="currency",
                actual_value=currency,
                expected_value=", ".join(sorted(context.currencies)),
            )
        )

    if document_type in {"commercial_invoice", "proforma_invoice", "packing_list"} and not lines:
        issues.append(
            ValidationIssue(
                "DOC-LINE-001",
                "document_completeness",
                SEVERITY_ERROR,
                "No line items were extracted from this document.",
                expected_value="at least one line item",
            )
        )

    line_amounts: list[Decimal] = []
    for index, line in enumerate(lines, start=1):
        line_number = int(line.get("line_number") or index)
        issues.extend(
            _validate_line(
                {**line, "document_type": document_type},
                line_number,
                context,
                document_type,
                currency,
                line_amounts,
            )
        )

    issues.extend(_validate_totals(header, line_amounts))
    issues.extend(_validate_duplicate(header, document_type, existing_numbers or set()))
    return issues


def _validate_line(
    line: dict[str, object],
    line_number: int,
    context: ValidationContext,
    document_type: str,
    currency: str | None,
    line_amounts: list[Decimal],
) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []
    quantity = _decimal(line.get("quantity"))
    unit_price = _decimal(line.get("unit_price"))
    line_amount = _decimal(line.get("line_amount"))
    supplier_sku = str(line["supplier_sku"]).upper() if line.get("supplier_sku") else None
    internal_sku = str(line["internal_sku"]).upper() if line.get("internal_sku") else None
    description = line.get("description")

    if not description:
        issues.append(
            ValidationIssue(
                "LINE-REQ-001",
                "line_completeness",
                SEVERITY_WARNING,
                "Line item has no description.",
                line_number=line_number,
            )
        )
    if document_type != "packing_list" and quantity is None:
        issues.append(
            ValidationIssue(
                "LINE-REQ-002",
                "line_completeness",
                SEVERITY_ERROR,
                "Line item has no quantity.",
                line_number=line_number,
                field_name="quantity",
            )
        )
    if document_type != "packing_list" and unit_price is None:
        issues.append(
            ValidationIssue(
                "LINE-REQ-003",
                "line_completeness",
                SEVERITY_WARNING,
                "Line item has no unit price.",
                line_number=line_number,
                field_name="unit_price",
            )
        )

    product = None
    if internal_sku:
        product = context.products.get(internal_sku)
        if product is None:
            issues.append(
                ValidationIssue(
                    "SKU-001",
                    "sku",
                    SEVERITY_ERROR,
                    f"Internal SKU {internal_sku} does not exist in the product catalog.",
                    line_number=line_number,
                    field_name="internal_sku",
                    actual_value=internal_sku,
                    expected_value="an existing catalog SKU",
                )
            )
        elif not product.active:
            issues.append(
                ValidationIssue(
                    "SKU-003",
                    "sku",
                    SEVERITY_WARNING,
                    f"Product {internal_sku} is inactive.",
                    line_number=line_number,
                    field_name="internal_sku",
                    actual_value=internal_sku,
                )
            )
    mapping = None
    if supplier_sku:
        candidates = context.mappings.get(supplier_sku, [])
        if len(candidates) > 1:
            issues.append(
                ValidationIssue(
                    "SKU-004",
                    "sku",
                    SEVERITY_ERROR,
                    f"Supplier SKU {supplier_sku} maps to multiple products.",
                    line_number=line_number,
                    field_name="supplier_sku",
                    actual_value=supplier_sku,
                    expected_value="a unique supplier mapping",
                )
            )
        elif not candidates:
            issues.append(
                ValidationIssue(
                    "SKU-002",
                    "sku",
                    SEVERITY_WARNING,
                    f"Supplier SKU {supplier_sku} is not mapped to an internal SKU.",
                    line_number=line_number,
                    field_name="supplier_sku",
                    actual_value=supplier_sku,
                )
            )
        else:
            mapping = candidates[0]
            if internal_sku and product is not None and mapping.product_id != product.id:
                issues.append(
                    ValidationIssue(
                        "SKU-005",
                        "sku",
                        SEVERITY_WARNING,
                        "Supplier mapping and internal SKU refer to different products.",
                        line_number=line_number,
                        field_name="supplier_sku",
                        actual_value=supplier_sku,
                        expected_value=internal_sku,
                    )
                )
    issues.extend(
        _validate_line_finance(
            line_number,
            line,
            quantity,
            unit_price,
            line_amount,
            currency,
            product,
            mapping,
            context,
            line_amounts,
        )
    )
    return issues


def _validate_line_finance(
    line_number: int,
    line: dict[str, object],
    quantity: Decimal | None,
    unit_price: Decimal | None,
    line_amount: Decimal | None,
    currency: str | None,
    product: Product | None,
    mapping: SupplierProduct | None,
    context: ValidationContext,
    line_amounts: list[Decimal],
) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []
    hs_code = line.get("hs_code")
    if hs_code:
        digits = str(hs_code)
        if not digits.isdigit() or len(digits) not in HS_LENGTHS:
            issues.append(
                ValidationIssue(
                    "HS-001",
                    "hs_code",
                    SEVERITY_ERROR,
                    "HS code must contain 6, 8 or 10 digits.",
                    line_number=line_number,
                    field_name="hs_code",
                    actual_value=digits,
                    expected_value="6, 8 or 10 digits",
                )
            )
        elif product is not None and product.hs_code and product.hs_code != digits:
            issues.append(
                ValidationIssue(
                    "HS-002",
                    "hs_code",
                    SEVERITY_WARNING,
                    "HS code differs from the catalog product reference.",
                    line_number=line_number,
                    field_name="hs_code",
                    actual_value=digits,
                    expected_value=product.hs_code,
                )
            )
    elif line.get("document_type") != "packing_list":
        issues.append(
            ValidationIssue(
                "HS-003",
                "hs_code",
                SEVERITY_WARNING,
                "HS code is missing; this is a format check only, not a customs classification.",
                line_number=line_number,
                field_name="hs_code",
            )
        )

    if quantity is not None:
        if quantity <= 0:
            issues.append(
                ValidationIssue(
                    "QTY-001",
                    "quantity",
                    SEVERITY_ERROR,
                    "Quantity must be positive.",
                    line_number=line_number,
                    field_name="quantity",
                    actual_value=_money(quantity),
                    expected_value="> 0",
                )
            )
        uom = str(line.get("uom") or "").upper()
        if product is not None and uom and uom != product.unit.upper():
            issues.append(
                ValidationIssue(
                    "QTY-002",
                    "quantity",
                    SEVERITY_WARNING,
                    "Unit of measure differs from the catalog product unit.",
                    line_number=line_number,
                    field_name="uom",
                    actual_value=uom,
                    expected_value=product.unit.upper(),
                )
            )
    gross = _decimal(line.get("gross_weight"))
    net = _decimal(line.get("net_weight"))
    if gross is not None and net is not None and gross < net:
        issues.append(
            ValidationIssue(
                "QTY-003",
                "quantity",
                SEVERITY_ERROR,
                "Gross weight is lower than net weight.",
                line_number=line_number,
                field_name="gross_weight",
                actual_value=_money(gross),
                expected_value=f">= {_money(net)}",
            )
        )
    package_quantity = _decimal(line.get("package_quantity"))
    if package_quantity is not None and package_quantity < 0:
        issues.append(
            ValidationIssue(
                "QTY-004",
                "quantity",
                SEVERITY_ERROR,
                "Package quantity cannot be negative.",
                line_number=line_number,
                field_name="package_quantity",
                actual_value=_money(package_quantity),
                expected_value=">= 0",
            )
        )
    issues.extend(
        _validate_line_price(
            line_number, unit_price, line_amount, quantity, currency, mapping, context, line_amounts
        )
    )
    return issues


def _validate_line_price(
    line_number: int,
    unit_price: Decimal | None,
    line_amount: Decimal | None,
    quantity: Decimal | None,
    currency: str | None,
    mapping: SupplierProduct | None,
    context: ValidationContext,
    line_amounts: list[Decimal],
) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []
    if unit_price is not None and unit_price < 0:
        issues.append(
            ValidationIssue(
                "PRICE-001",
                "price",
                SEVERITY_ERROR,
                "Unit price is negative.",
                line_number=line_number,
                field_name="unit_price",
                actual_value=_money(unit_price),
                expected_value=">= 0",
            )
        )
    if mapping is not None and unit_price is not None:
        reference = context.prices.get(mapping.id)
        if reference is not None:
            if currency and reference.currency_code and currency != reference.currency_code:
                issues.append(
                    ValidationIssue(
                        "PRICE-003",
                        "price",
                        SEVERITY_ERROR,
                        "Document currency differs from the stored supplier price currency.",
                        line_number=line_number,
                        field_name="currency",
                        actual_value=currency,
                        expected_value=reference.currency_code,
                    )
                )
            if not _within_tolerance(unit_price, reference.amount):
                issues.append(
                    ValidationIssue(
                        "PRICE-002",
                        "price",
                        SEVERITY_WARNING,
                        "Unit price differs from the stored supplier price beyond tolerance.",
                        line_number=line_number,
                        field_name="unit_price",
                        actual_value=_money(unit_price),
                        expected_value=_money(reference.amount),
                    )
                )
    if quantity is not None and unit_price is not None:
        computed = (quantity * unit_price).quantize(MONEY)
        if line_amount is None:
            issues.append(
                ValidationIssue(
                    "FIN-001",
                    "financial",
                    SEVERITY_WARNING,
                    "Line amount is missing; quantity multiplied by unit price was computed.",
                    line_number=line_number,
                    field_name="line_amount",
                    expected_value=_money(computed),
                )
            )
            line_amounts.append(computed)
        elif not _within_tolerance(line_amount, computed):
            issues.append(
                ValidationIssue(
                    "FIN-002",
                    "financial",
                    SEVERITY_ERROR,
                    "Line amount does not equal quantity multiplied by unit price.",
                    line_number=line_number,
                    field_name="line_amount",
                    actual_value=_money(line_amount),
                    expected_value=_money(computed),
                )
            )
            line_amounts.append(line_amount)
        else:
            line_amounts.append(line_amount)
    elif line_amount is not None:
        line_amounts.append(line_amount)
    return issues


def _validate_totals(
    header: dict[str, str | None], line_amounts: list[Decimal]
) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []
    subtotal = _decimal(header.get("subtotal"))
    total = _decimal(header.get("total_amount"))
    freight = _decimal(header.get("freight_charges")) or Decimal("0")
    insurance = _decimal(header.get("insurance_charges")) or Decimal("0")
    discount = _decimal(header.get("discount")) or Decimal("0")
    other = _decimal(header.get("other_charges")) or Decimal("0")
    computed_subtotal = sum(line_amounts, Decimal("0")).quantize(MONEY) if line_amounts else None
    if subtotal is not None and computed_subtotal is not None:
        if not _within_tolerance(subtotal, computed_subtotal):
            issues.append(
                ValidationIssue(
                    "FIN-003",
                    "financial",
                    SEVERITY_ERROR,
                    "Subtotal does not equal the sum of line amounts.",
                    field_name="subtotal",
                    actual_value=_money(subtotal),
                    expected_value=_money(computed_subtotal),
                )
            )
    if total is None:
        if computed_subtotal is not None:
            issues.append(
                ValidationIssue(
                    "FIN-004",
                    "financial",
                    SEVERITY_WARNING,
                    "Document total is missing.",
                    field_name="total_amount",
                )
            )
        return issues
    base = subtotal if subtotal is not None else computed_subtotal
    if base is not None:
        expected = (base + freight + insurance + other - discount).quantize(MONEY)
        if not _within_tolerance(total, expected):
            issues.append(
                ValidationIssue(
                    "FIN-005",
                    "financial",
                    SEVERITY_ERROR,
                    "Document total does not reconcile with subtotal and charges.",
                    field_name="total_amount",
                    actual_value=_money(total),
                    expected_value=_money(expected),
                )
            )
    return issues


def _validate_duplicate(
    header: dict[str, str | None], document_type: str, existing_numbers: set[str]
) -> list[ValidationIssue]:
    number = header.get("document_number")
    if number and f"{document_type}:{number}".upper() in existing_numbers:
        return [
            ValidationIssue(
                "DUP-002",
                "duplicate",
                SEVERITY_WARNING,
                "A document of the same type and number already exists.",
                field_name="document_number",
                actual_value=number,
            )
        ]
    return []
