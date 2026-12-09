"""Exchange-rate providers and conversion with explicit provenance.

Quote convention: a rate is expressed as *quote units per one base unit*. Direct, inverse and
cross rates are resolved explicitly and the path used is recorded with every conversion.
"""

from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import select

from backend.app.procurement.financial import RATE_SCALE

SUPPORTED_CURRENCIES = ("USD", "HKD", "CNY", "EUR")
# Deterministic synthetic rates: quote units per one EUR (reference provider only).
REFERENCE_EUR_RATES: dict[str, Decimal] = {
    "USD": Decimal("1.0800"),
    "HKD": Decimal("8.4200"),
    "CNY": Decimal("7.7600"),
    "GBP": Decimal("0.8500"),
}


class FxError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


@dataclass
class ProviderResult:
    provider: str
    effective_date: date
    rates: dict[tuple[str, str], Decimal]
    metadata: dict[str, object] = field(default_factory=dict)


@dataclass
class RateResolution:
    base: str
    quote: str
    rate: Decimal
    source: str
    effective_date: date | None
    path: str
    stale: bool
    age_days: int | None
    legs: list[dict[str, object]] = field(default_factory=list)

    def as_snapshot(self) -> dict[str, object]:
        return {
            "base": self.base,
            "quote": self.quote,
            "rate": str(self.rate),
            "source": self.source,
            "effective_date": self.effective_date.isoformat() if self.effective_date else None,
            "path": self.path,
            "stale": self.stale,
            "age_days": self.age_days,
            "legs": self.legs,
        }


class ReferenceRateProvider:
    """Deterministic synthetic provider used for reproducible local verification."""

    name = "reference"

    def fetch(self, effective_date: date, currencies: list[str]) -> ProviderResult:
        rates: dict[tuple[str, str], Decimal] = {}
        factors = {"EUR": Decimal(1), **REFERENCE_EUR_RATES}
        for currency in currencies:
            if currency not in factors:
                raise FxError("unsupported_currency", f"{currency} is not published")
        for left in currencies:
            for right in currencies:
                if left == right:
                    continue
                rates[(left, right)] = (factors[right] / factors[left]).quantize(
                    RATE_SCALE, rounding=ROUND_HALF_UP
                )
        return ProviderResult(
            provider=self.name,
            effective_date=effective_date,
            rates=rates,
            metadata={
                "kind": "synthetic_reference",
                "note": "Deterministic reference rates, not market rates.",
                "eur_base": {code: str(rate) for code, rate in REFERENCE_EUR_RATES.items()},
            },
        )


class EcbRateProvider:
    """ECB daily reference rates with cross-rates derived through the common EUR base."""

    name = "ecb"
    namespace = "{http://www.ecb.int/vocabulary/2002-08-01/eurofxref}"

    def __init__(self, url: str | None = None, timeout: int | None = None) -> None:
        from backend.app.core.config import get_settings

        settings = get_settings()
        self.url = url or settings.fx_ecb_url
        self.timeout = timeout or settings.fx_ingest_timeout_seconds

    def parse(self, payload: bytes, currencies: list[str]) -> ProviderResult:
        """Parse the published ECB XML daily reference file without inventing fields."""
        import xml.etree.ElementTree as ElementTree

        try:
            root = ElementTree.fromstring(payload)
        except ElementTree.ParseError as exc:
            raise FxError("invalid_provider_payload", "ECB response is not valid XML") from exc
        cube = None
        for element in root.iter(f"{self.namespace}Cube"):
            if element.get("time"):
                cube = element
                break
        if cube is None:
            raise FxError("invalid_provider_payload", "ECB response contains no dated cube")
        try:
            effective = date.fromisoformat(str(cube.get("time")))
        except ValueError as exc:
            raise FxError("invalid_provider_payload", "ECB cube date is not ISO format") from exc
        per_eur: dict[str, Decimal] = {"EUR": Decimal(1)}
        for child in cube:
            code = child.get("currency")
            rate = child.get("rate")
            if code and rate:
                per_eur[code] = Decimal(rate)
        rates: dict[tuple[str, str], Decimal] = {}
        for left in currencies:
            for right in currencies:
                if left == right or left not in per_eur or right not in per_eur:
                    continue
                rates[(left, right)] = (per_eur[right] / per_eur[left]).quantize(
                    RATE_SCALE, rounding=ROUND_HALF_UP
                )
        return ProviderResult(
            provider=self.name,
            effective_date=effective,
            rates=rates,
            metadata={
                "kind": "ecb_reference",
                "attribution": "European Central Bank euro foreign exchange reference rates",
                "cross_rate_method": "quote = ECB(quote)/ECB(base) with EUR as common base",
                "published": {code: str(value) for code, value in per_eur.items()},
            },
        )

    def fetch(self, effective_date: date, currencies: list[str]) -> ProviderResult:
        import httpx

        try:
            response = httpx.get(self.url, timeout=self.timeout, follow_redirects=False)
        except httpx.HTTPError as exc:
            raise FxError("provider_unavailable", "ECB endpoint could not be reached") from exc
        if response.status_code != 200:
            raise FxError("provider_unavailable", f"ECB returned {response.status_code}")
        if len(response.content) > 2 * 1024 * 1024:
            raise FxError("provider_payload_too_large", "ECB response exceeded the size limit")
        return self.parse(response.content, currencies)


def get_provider(name: str | None = None) -> ReferenceRateProvider | EcbRateProvider:
    from backend.app.core.config import get_settings

    chosen = name or get_settings().fx_provider
    return EcbRateProvider() if chosen == "ecb" else ReferenceRateProvider()


def store_rates(
    db,
    *,
    organization_id,
    provider: str,
    effective_date: date,
    rates: dict[tuple[str, str], Decimal],
    metadata: dict[str, object],
    mode: str,
    actor_id=None,
):
    """Persist provider rates idempotently and record the retrieval event.

    Provider feeds publish legs for currencies the organization may not have provisioned yet (the
    reference provider always publishes EUR legs). ``exchange_rate`` has a foreign key to
    ``currency`` on both sides, so unknown currencies are skipped instead of failing the whole
    retrieval with an integrity error.
    """
    from backend.app.models import Currency, ExchangeRate, ExchangeRateImport

    known = {code for code in db.scalars(select(Currency.code)).all()}
    created = 0
    skipped_unknown = 0
    for (base, quote), rate in sorted(rates.items()):
        if base not in known or quote not in known:
            skipped_unknown += 1
            continue
        if rate <= 0:
            raise FxError("invalid_rate", f"{base}/{quote} rate must be positive")
        existing = db.scalar(
            select(ExchangeRate).where(
                ExchangeRate.base_code == base,
                ExchangeRate.quote_code == quote,
                ExchangeRate.effective_date == effective_date,
                ExchangeRate.source == provider,
            )
        )
        if existing is not None:
            continue
        db.add(
            ExchangeRate(
                base_code=base,
                quote_code=quote,
                rate=rate,
                effective_date=effective_date,
                source=provider,
            )
        )
        created += 1
    metadata = {**metadata, "skipped_unknown_currencies": skipped_unknown}
    record = ExchangeRateImport(
        organization_id=organization_id,
        provider=provider,
        effective_date=effective_date,
        base_code="EUR",
        quote_codes=sorted({quote for _base, quote in rates}),
        rate_count=created,
        status="succeeded" if created else "skipped",
        retrieval_mode=mode,
        source_metadata=metadata,
        created_by_id=actor_id,
    )
    db.add(record)
    db.flush()
    return record


def ingest(
    db,
    *,
    organization_id,
    effective_date: date | None,
    provider_name: str | None,
    currencies: list[str] | None = None,
    mode: str = "manual",
    actor_id=None,
):
    """Retrieve one effective date from the configured provider and persist the rates."""
    from backend.app.models import ExchangeRateImport

    provider = get_provider(provider_name)
    target_date = effective_date or date.today()
    wanted = currencies or list(SUPPORTED_CURRENCIES)
    unknown = [code for code in wanted if code not in {"USD", "HKD", "CNY", "EUR", "GBP"}]
    if unknown:
        raise FxError("unsupported_currency", f"unsupported currencies: {', '.join(unknown)}")
    try:
        result = provider.fetch(target_date, wanted)
    except FxError as exc:
        db.add(
            ExchangeRateImport(
                organization_id=organization_id,
                provider=provider.name,
                effective_date=target_date,
                base_code="EUR",
                quote_codes=wanted,
                rate_count=0,
                status="failed",
                retrieval_mode=mode,
                source_metadata={"error": exc.code},
                created_by_id=actor_id,
                error_code=exc.code,
                error_message=exc.message,
            )
        )
        db.flush()
        raise
    return store_rates(
        db,
        organization_id=organization_id,
        provider=result.provider,
        effective_date=result.effective_date,
        rates=result.rates,
        metadata=result.metadata,
        mode=mode,
        actor_id=actor_id,
    )


def rate_for(
    db,
    *,
    base: str,
    quote: str,
    on_date: date,
    allow_stale: bool = True,
) -> RateResolution:
    """Resolve a rate for a currency pair using direct, inverse or cross paths."""
    from backend.app.core.config import get_settings
    from backend.app.models import ExchangeRate

    settings = get_settings()
    base, quote = base.upper(), quote.upper()
    if base == quote:
        return RateResolution(base, quote, Decimal(1), "identity", on_date, "identity", False, 0)

    def latest(left: str, right: str):
        return db.scalar(
            select(ExchangeRate)
            .where(
                ExchangeRate.base_code == left,
                ExchangeRate.quote_code == right,
                ExchangeRate.effective_date <= on_date,
            )
            .order_by(ExchangeRate.effective_date.desc())
        )

    def build(
        rate: Decimal,
        source: str,
        effective: date,
        path: str,
        legs: list[dict[str, object]] | None = None,
    ) -> RateResolution:
        age = (on_date - effective).days
        return RateResolution(
            base=base,
            quote=quote,
            rate=rate.quantize(RATE_SCALE, rounding=ROUND_HALF_UP),
            source=source,
            effective_date=effective,
            path=path,
            stale=age > settings.procurement_rate_stale_days,
            age_days=age,
            legs=legs or [],
        )

    def checked(resolution: RateResolution) -> RateResolution:
        """Honour ``allow_stale`` on every path; a stale rate is never returned silently."""
        if resolution.stale and not allow_stale:
            raise FxError("stale_rate", f"rate for {base}/{quote} is stale")
        return resolution

    direct = latest(base, quote)
    if direct is not None:
        return checked(build(direct.rate, direct.source, direct.effective_date, "direct"))
    inverse = latest(quote, base)
    if inverse is not None and inverse.rate > 0:
        return checked(
            build(Decimal(1) / inverse.rate, inverse.source, inverse.effective_date, "inverse")
        )
    rate = Decimal(1)
    legs: list[tuple[str, str, object, bool]] = []
    for left, right in ((base, "EUR"), ("EUR", quote)):
        if left == right:
            continue
        leg = latest(left, right)
        if leg is not None:
            legs.append((left, right, leg, True))
            continue
        inverse_leg = latest(right, left)
        if inverse_leg is not None and inverse_leg.rate > 0:
            legs.append((left, right, inverse_leg, False))
    if len(legs) == 2:
        leg_snapshots: list[dict[str, object]] = []
        for left, right, leg, is_direct in legs:
            rate *= leg.rate if is_direct else (Decimal(1) / leg.rate)
            leg_snapshots.append(
                {
                    "pair": f"{left}/{right}",
                    "rate": str(leg.rate),
                    "source": leg.source,
                    "effective_date": leg.effective_date.isoformat(),
                    "inverted": not is_direct,
                }
            )
        # Freshness is bounded by the oldest contributing leg: a current leg must never make an
        # older stale leg appear fresh, so both legs are kept in the provenance snapshot.
        oldest = min(leg.effective_date for _l, _r, leg, _d in legs)
        source = sorted({leg.source for _l, _r, leg, _d in legs})[0]
        path = "cross:" + "+".join(f"{left}/{right}" for left, right, _leg, _d in legs)
        resolution = build(rate, source, oldest, path, leg_snapshots)
        return checked(resolution)
    raise FxError("missing_rate", f"no rate available for {base}/{quote} on {on_date}")


def convert(db, *, amount: Decimal, base: str, quote: str, on_date: date):
    """Convert an amount and return the value with its full rate provenance."""
    from backend.app.procurement.financial import convert_amount

    resolution = rate_for(db, base=base, quote=quote, on_date=on_date)
    return convert_amount(amount, resolution.rate, currency=quote), resolution


def provider_catalog() -> list[dict[str, object]]:
    """Describe the available providers without contacting them."""
    from backend.app.core.config import get_settings

    settings = get_settings()
    return [
        {
            "name": "reference",
            "kind": "synthetic_reference",
            "description": "Deterministic synthetic rates for reproducible verification",
            "currencies": ["USD", "HKD", "CNY", "EUR"],
            "production_use": False,
        },
        {
            "name": "ecb",
            "kind": "public_reference",
            "description": "European Central Bank daily reference rates, cross via EUR",
            "currencies": ["USD", "HKD", "CNY", "EUR"],
            "url": settings.fx_ecb_url,
            "production_use": "reference only; not an executable bank rate",
        },
    ]
