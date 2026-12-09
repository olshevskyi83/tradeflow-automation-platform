"""Deterministic normalization for dates, decimals, currencies and identifiers."""

import re
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation

CURRENCY_ALIASES = {
    "US$": "USD",
    "$": "USD",
    "USD": "USD",
    "DOLLAR": "USD",
    "DOLLARS": "USD",
    "HKD": "HKD",
    "HK$": "HKD",
    "CNY": "CNY",
    "RMB": "CNY",
    "¥": "CNY",
    "CN¥": "CNY",
    "EURO": "EUR",
    "€": "EUR",
    "EUR": "EUR",
    "GBP": "GBP",
    "£": "GBP",
}
SPACE = re.compile(r"\s+")
NON_NUMERIC = re.compile(r"[^0-9,.\-]")


class NormalizationError(ValueError):
    """Raised when a raw value cannot be normalized deterministically."""


def _strip(value: str) -> str:
    return SPACE.sub(" ", (value or "").strip())


def normalize_text(value: str | None, limit: int = 500) -> str | None:
    if value is None:
        return None
    cleaned = _strip(str(value))
    return cleaned[:limit] or None


def normalize_decimal(raw: str | None, *, scale: int = 4) -> Decimal | None:
    """Parse European and international decimals without float arithmetic.

    Rules: surrounding currency symbols are dropped, a single separator followed by exactly
    three digits is a thousands separator unless it is the only separator and the value has no
    other separators, both separators present means the last one is the decimal separator.
    """
    if raw is None:
        return None
    text = _strip(str(raw)).replace("\u00a0", "")
    if not text:
        return None
    negative = text.startswith("(") and text.endswith(")")
    text = NON_NUMERIC.sub("", text)
    if not text or text in {"-", ".", ","}:
        raise NormalizationError(f"not a number: {raw!r}")
    has_dot = "." in text
    has_comma = "," in text
    if has_dot and has_comma:
        if text.rfind(",") > text.rfind("."):
            text = text.replace(".", "").replace(",", ".")
        else:
            text = text.replace(",", "")
    elif has_comma:
        parts = text.split(",")
        if len(parts) == 2 and len(parts[1]) in {1, 2}:
            text = text.replace(",", ".")
        elif len(parts) == 2 and len(parts[1]) == 3:
            text = text.replace(",", "") if len(parts[0]) <= 3 else text.replace(",", ".")
        else:
            text = text.replace(",", "")
    elif text.count(".") > 1:
        head, _, tail = text.rpartition(".")
        text = head.replace(".", "") + "." + tail
    elif has_dot:
        head, _, tail = text.rpartition(".")
        if len(tail) == 3 and len(head) <= 3 and head.isdigit():
            text = head + tail
    try:
        value = Decimal(text)
    except InvalidOperation as exc:
        raise NormalizationError(f"not a number: {raw!r}") from exc
    if negative:
        value = -value
    return value.quantize(Decimal(1).scaleb(-scale))


DATE_FORMATS = (
    "%Y-%m-%d",
    "%d/%m/%Y",
    "%d-%m-%Y",
    "%d.%m.%Y",
    "%d %b %Y",
    "%d %B %Y",
    "%b %d, %Y",
    "%B %d, %Y",
    "%m/%d/%Y",
    "%Y/%m/%d",
    "%d/%m/%y",
)


def normalize_date(raw: str | None) -> date | None:
    if raw is None:
        return None
    text = _strip(str(raw))
    if not text:
        return None
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=UTC).date()
        except ValueError:
            continue
    raise NormalizationError(f"unrecognized date: {raw!r}")


def normalize_currency(raw: str | None) -> str | None:
    if raw is None:
        return None
    text = _strip(str(raw)).upper().replace(" ", "")
    if not text:
        return None
    if text in CURRENCY_ALIASES:
        return CURRENCY_ALIASES[text]
    for alias, code in sorted(
        CURRENCY_ALIASES.items(), key=lambda item: len(item[0]), reverse=True
    ):
        if text.startswith(alias) or text.endswith(alias):
            return code
    if len(text) == 3 and text.isalpha():
        return text
    raise NormalizationError(f"unrecognized currency: {raw!r}")


def normalize_hs_code(raw: str | None) -> str | None:
    """Return digits only, without asserting customs validity."""
    if raw is None:
        return None
    digits = re.sub(r"[^0-9]", "", str(raw))
    if not digits:
        return None
    return digits[:10]


def normalize_sku(raw: str | None) -> str | None:
    if raw is None:
        return None
    text = _strip(str(raw)).upper()
    text = re.sub(r"[\s]+", "-", text)
    return text[:100] or None


def normalize_uom(raw: str | None) -> str | None:
    if raw is None:
        return None
    text = _strip(str(raw)).upper().replace(".", "")
    aliases = {
        "PCS": "EA",
        "PC": "EA",
        "PIECE": "EA",
        "PIECES": "EA",
        "EACH": "EA",
        "KGS": "KG",
        "KILOGRAM": "KG",
        "KILOGRAMS": "KG",
        "SETS": "SET",
        "BOXES": "BOX",
        "CARTONS": "CTN",
        "CTNS": "CTN",
        "PALLETS": "PLT",
    }
    return aliases.get(text, text[:20] or None)
