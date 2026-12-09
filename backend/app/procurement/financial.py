"""Authoritative financial arithmetic for procurement: Decimal only, explicit rounding."""

from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

MONEY_SCALE = Decimal("0.0001")
RATE_SCALE = Decimal("0.0000000001")
QUANTITY_SCALE = Decimal("0.001")
PERCENT_SCALE = Decimal("0.01")
MINOR_UNITS = {"USD": 2, "HKD": 2, "CNY": 2, "EUR": 2, "GBP": 2, "JPY": 0}


class FinancialRuleError(Exception):
    """Stable financial validation failure raised before any persistence."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


def quantize_money(value: Decimal, *, currency: str | None = None) -> Decimal:
    """Quantise to the currency minor unit (half-up) and then to the storage scale."""
    minor = MINOR_UNITS.get((currency or "").upper(), 2)
    quantum = Decimal(1).scaleb(-minor)
    return (
        Decimal(value)
        .quantize(quantum, rounding=ROUND_HALF_UP)
        .quantize(MONEY_SCALE, rounding=ROUND_HALF_UP)
    )


def to_decimal(value: object, *, field: str = "amount") -> Decimal:
    """Convert an incoming value to Decimal, rejecting floats and malformed input."""
    if isinstance(value, bool) or value is None:
        raise FinancialRuleError("invalid_number", f"{field} must be a decimal value")
    if isinstance(value, float):
        raise FinancialRuleError(
            "float_not_permitted", f"{field} must be supplied as a string or Decimal"
        )
    try:
        result = Decimal(str(value).strip())
    except (InvalidOperation, ValueError) as exc:
        raise FinancialRuleError("invalid_number", f"{field} is not a valid decimal") from exc
    if not result.is_finite():
        raise FinancialRuleError("invalid_number", f"{field} must be finite")
    return result


def line_amount(
    quantity: Decimal, unit_price: Decimal, discount_percent: Decimal = Decimal("0")
) -> tuple[Decimal, Decimal, Decimal]:
    """Return (gross, discount, net) for one line using half-up currency rounding."""
    if quantity <= 0:
        raise FinancialRuleError("invalid_quantity", "quantity must be greater than zero")
    if unit_price < 0:
        raise FinancialRuleError("invalid_price", "unit price must not be negative")
    if discount_percent < 0 or discount_percent > 100:
        raise FinancialRuleError("invalid_discount", "discount percent must be 0..100")
    gross = Decimal(quantity) * Decimal(unit_price)
    discount = (gross * Decimal(discount_percent) / Decimal(100)).quantize(
        MONEY_SCALE, rounding=ROUND_HALF_UP
    )
    net = gross - discount
    return (
        gross.quantize(MONEY_SCALE, rounding=ROUND_HALF_UP),
        discount,
        net.quantize(MONEY_SCALE, rounding=ROUND_HALF_UP),
    )


def compute_totals(
    lines: list[dict[str, object]], *, charges: Decimal = Decimal("0")
) -> dict[str, Decimal]:
    """Compute subtotal, discount total, charges and total for a set of lines."""
    if not lines:
        raise FinancialRuleError("empty_order", "a purchase order requires at least one line")
    subtotal = Decimal("0")
    discount_total = Decimal("0")
    net_total = Decimal("0")
    for line in lines:
        quantity = to_decimal(line.get("quantity"), field="quantity")
        unit_price = to_decimal(line.get("unit_price"), field="unit_price")
        discount_percent = to_decimal(line.get("discount_percent") or "0", field="discount_percent")
        gross, discount, net = line_amount(quantity, unit_price, discount_percent)
        subtotal += gross
        discount_total += discount
        net_total += net
    charge_value = to_decimal(charges or "0", field="charges")
    if charge_value < 0:
        raise FinancialRuleError("invalid_charges", "additional charges must not be negative")
    total = net_total + charge_value
    return {
        "subtotal": subtotal.quantize(MONEY_SCALE, rounding=ROUND_HALF_UP),
        "discount_total": discount_total.quantize(MONEY_SCALE, rounding=ROUND_HALF_UP),
        "charges_total": charge_value.quantize(MONEY_SCALE, rounding=ROUND_HALF_UP),
        "total_amount": total.quantize(MONEY_SCALE, rounding=ROUND_HALF_UP),
    }


def convert_amount(amount: Decimal, rate: Decimal, *, currency: str | None = None) -> Decimal:
    """Convert with an explicit quote rate (target per source unit) and round per currency."""
    if rate <= 0:
        raise FinancialRuleError("invalid_rate", "exchange rate must be positive")
    return quantize_money(Decimal(amount) * Decimal(rate), currency=currency)


def percentage_change(previous: Decimal, current: Decimal) -> Decimal:
    """Signed percentage change, quantised to two decimals; zero when previous is zero."""
    if previous == 0:
        return Decimal("0.00")
    change = (Decimal(current) - Decimal(previous)) / Decimal(previous) * Decimal(100)
    return change.quantize(PERCENT_SCALE, rounding=ROUND_HALF_UP)


def within_tolerance(difference: Decimal, base: Decimal, tolerance_percent: Decimal) -> bool:
    """True when the absolute difference is inside the tolerance of the base amount."""
    if base <= 0:
        return difference == 0
    percent = (abs(Decimal(difference)) / Decimal(base) * Decimal(100)).quantize(
        PERCENT_SCALE, rounding=ROUND_HALF_UP
    )
    return percent <= Decimal(tolerance_percent)
