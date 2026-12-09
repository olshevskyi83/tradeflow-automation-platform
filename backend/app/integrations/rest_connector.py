"""Supplier REST connector: bounded, validated retrieval over real HTTP."""

import asyncio
import base64
import json
import random
import re
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import urlsplit

import httpx

from backend.app.core.config import get_settings
from backend.app.integrations.security import validate_outbound_url
from backend.app.integrations.types import (
    ConnectorSpec,
    FetchResult,
    IntegrationError,
    RawCatalogRecord,
)

SKU_PATTERN = re.compile(r"^[A-Za-z0-9._:-]{1,80}$")
PRICE_PATTERN = re.compile(r"^(0|[1-9][0-9]*)(\.[0-9]+)?$")
MAX_PAGES = 50
MAX_RETRY_AFTER_SECONDS = 10
BASE_BACKOFF_SECONDS = 0.25
CATALOG_PATH = "/reference/catalog"
HEALTH_PATH = "/health"
SUPPORTED_SCHEMA_VERSIONS = {"1.0"}


@dataclass
class PageOutcome:
    payload: dict[str, Any]
    status_code: int
    duration_ms: int
    byte_count: int
    request_url: str


def sanitize_url(url: str) -> str:
    """Keep scheme, host and path for evidence; drop query values that may carry tokens."""
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}{parts.path}"


def retry_delay(attempt: int, retry_after: str | None) -> float:
    """Bounded exponential backoff, honouring a capped Retry-After header."""
    if retry_after:
        seconds: float | None = None
        try:
            seconds = float(retry_after)
        except ValueError:
            try:
                when = parsedate_to_datetime(retry_after)
                if when.tzinfo is None:
                    when = when.replace(tzinfo=UTC)
                seconds = (when - datetime.now(UTC)).total_seconds()
            except (TypeError, ValueError):
                seconds = None
        if seconds is not None and seconds >= 0:
            return min(seconds, MAX_RETRY_AFTER_SECONDS)
    backoff = BASE_BACKOFF_SECONDS * (2 ** (attempt - 1))
    return min(backoff + random.uniform(0, 0.1), MAX_RETRY_AFTER_SECONDS)


def auth_headers(spec: ConnectorSpec, secrets: dict[str, str]) -> dict[str, str]:
    """Build authentication headers from stored credentials only."""
    match spec.auth_method:
        case "bearer":
            token = secrets.get("http_bearer")
            if not token:
                raise IntegrationError("missing_credential", "bearer credential is not stored")
            return {"Authorization": f"Bearer {token}"}
        case "api_key":
            key = secrets.get("http_api_key")
            if not key:
                raise IntegrationError("missing_credential", "API key is not stored")
            return {spec.api_key_header or "X-API-Key": key}
        case "basic":
            password = secrets.get("http_basic")
            if not password or not spec.basic_username:
                raise IntegrationError("missing_credential", "basic credential is incomplete")
            token = base64.b64encode(f"{spec.basic_username}:{password}".encode()).decode()
            return {"Authorization": f"Basic {token}"}
        case _:
            return {}


def validate_catalog_payload(
    payload: object, *, expected_supplier: str, allowed_currencies: set[str]
) -> list[str]:
    """Validate one catalog page against the reference contract; returns error codes."""
    errors: list[str] = []
    if not isinstance(payload, dict):
        return ["payload_not_object"]
    if payload.get("schema_version") not in SUPPORTED_SCHEMA_VERSIONS:
        errors.append("unsupported_schema_version")
    supplier_id = payload.get("supplier_id")
    if not isinstance(supplier_id, str) or not SKU_PATTERN.match(supplier_id):
        errors.append("invalid_supplier_id")
    elif supplier_id != expected_supplier:
        errors.append("supplier_mismatch")
    if not isinstance(payload.get("as_of_utc"), str):
        errors.append("missing_as_of")
    items = payload.get("items")
    if not isinstance(items, list):
        errors.append("items_not_array")
        return errors
    for index, item in enumerate(items, start=1):
        if not isinstance(item, dict):
            errors.append(f"item_{index}_not_object")
            continue
        sku = item.get("supplier_sku")
        if not isinstance(sku, str) or not SKU_PATTERN.match(sku):
            errors.append(f"item_{index}_invalid_sku")
        if not isinstance(item.get("description"), str) or not item.get("description"):
            errors.append(f"item_{index}_missing_description")
        if not isinstance(item.get("unit"), str) or not item.get("unit"):
            errors.append(f"item_{index}_missing_unit")
        price = item.get("unit_price")
        if not isinstance(price, str) or not PRICE_PATTERN.match(price):
            errors.append(f"item_{index}_invalid_price")
        currency = item.get("currency")
        if not isinstance(currency, str):
            errors.append(f"item_{index}_missing_currency")
        elif allowed_currencies and currency not in allowed_currencies:
            errors.append(f"item_{index}_unsupported_currency")
        lead = item.get("lead_days")
        if not isinstance(lead, int) or isinstance(lead, bool) or lead < 0:
            errors.append(f"item_{index}_invalid_lead_days")
        if not isinstance(item.get("effective_date"), str):
            errors.append(f"item_{index}_missing_effective_date")
    return errors


def to_raw_record(item: dict[str, Any], row_number: int) -> RawCatalogRecord:
    """Convert one contract item into a raw record, preserving unparsed extras."""
    known = {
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
    }
    moq = item.get("minimum_order_quantity")
    available = item.get("available")
    return RawCatalogRecord(
        supplier_sku=item.get("supplier_sku"),
        description=item.get("description"),
        unit=item.get("unit"),
        unit_price=item.get("unit_price"),
        currency=item.get("currency"),
        lead_days=item.get("lead_days"),
        effective_date=item.get("effective_date"),
        row_number=row_number,
        minimum_order_quantity=str(moq) if moq is not None else None,
        available=available if isinstance(available, bool) else None,
        category=item.get("category"),
        hs_code=item.get("hs_code"),
        status=item.get("status"),
        extras={key: value for key, value in item.items() if key not in known},
    )


async def _request_page(
    client: httpx.AsyncClient,
    *,
    url: str,
    headers: dict[str, str],
    max_bytes: int,
) -> PageOutcome:
    """Fetch one page, enforcing size limits and mapping status codes to stable errors."""
    started = time.perf_counter()
    try:
        async with client.stream("GET", url, headers=headers) as response:
            status = response.status_code
            if status in {301, 302, 303, 307, 308}:
                location = response.headers.get("location", "")
                raise IntegrationError(
                    "blocked_redirect",
                    f"upstream redirected to {sanitize_url(location) or 'an unknown target'}; "
                    "cross-host redirects are not followed",
                )
            if status == 401:
                raise IntegrationError("http_401", "upstream rejected the credential")
            if status == 403:
                raise IntegrationError("http_403", "upstream denied access")
            if status == 429:
                raise IntegrationError(
                    "http_429",
                    "upstream rate limit reached",
                    retry_after=response.headers.get("retry-after"),
                )
            if status >= 500:
                raise IntegrationError(f"http_{status}", f"upstream error {status}")
            if status >= 400:
                raise IntegrationError(f"http_{status}", f"request rejected with {status}")
            chunks: list[bytes] = []
            total = 0
            async for chunk in response.aiter_bytes():
                total += len(chunk)
                if total > max_bytes:
                    raise IntegrationError(
                        "response_too_large", f"response exceeded {max_bytes} bytes"
                    )
                chunks.append(chunk)
            body = b"".join(chunks)
    except httpx.TimeoutException as exc:
        raise IntegrationError("timeout", "upstream request timed out") from exc
    except httpx.HTTPError as exc:
        raise IntegrationError(
            "connection_error", f"upstream connection failed: {type(exc).__name__}"
        ) from exc
    duration_ms = int((time.perf_counter() - started) * 1000)
    try:
        payload = json.loads(body)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise IntegrationError("malformed_json", "upstream returned malformed JSON") from exc
    if not isinstance(payload, dict):
        raise IntegrationError("invalid_response_schema", "upstream payload is not an object")
    return PageOutcome(
        payload=payload,
        status_code=status,
        duration_ms=duration_ms,
        byte_count=len(body),
        request_url=url,
    )


async def fetch_catalog(
    spec: ConnectorSpec,
    *,
    secrets: dict[str, str],
    allowed_currencies: set[str],
    cursor: str | None = None,
    mode: str = "full",
) -> FetchResult:
    """Retrieve a catalog with pagination, bounded retry and explicit partial reporting."""
    settings = get_settings()
    if not spec.base_url:
        raise IntegrationError("configuration_invalid", "connector has no base URL")
    headers = {"Accept": "application/json", **auth_headers(spec, secrets)}
    records: list[RawCatalogRecord] = []
    warnings: list[str] = []
    pages = 0
    requests = 0
    byte_count = 0
    next_cursor: str | None = None
    complete = False
    started = time.perf_counter()
    deadline = started + settings.integration_execution_timeout_seconds
    current_cursor = cursor
    base = spec.base_url.rstrip("/")
    timeout = httpx.Timeout(
        spec.request_timeout_seconds, connect=min(10, spec.request_timeout_seconds)
    )
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
        while pages < MAX_PAGES:
            if time.perf_counter() > deadline:
                raise IntegrationError(
                    "execution_timeout", "synchronization exceeded its execution deadline"
                )
            query = [f"limit={spec.page_size}", f"mode={mode}"]
            if current_cursor:
                query.append(f"cursor={current_cursor}")
            url = f"{base}{CATALOG_PATH}?{'&'.join(query)}"
            validate_outbound_url(url, allow_private_network=spec.allow_private_network)
            attempt = 0
            while True:
                attempt += 1
                requests += 1
                try:
                    page = await _request_page(
                        client,
                        url=url,
                        headers=headers,
                        max_bytes=settings.integration_max_response_bytes,
                    )
                    break
                except IntegrationError as exc:
                    if not exc.retryable or attempt > spec.max_retries:
                        if pages > 0:
                            raise IntegrationError(
                                "interrupted_pagination",
                                f"page {pages + 1} failed after {pages} successful page(s): "
                                f"{exc.code}",
                                retryable=exc.retryable,
                            ) from exc
                        raise
                    warnings.append(f"retry_{attempt}_{exc.code}")
                    await asyncio.sleep(retry_delay(attempt, exc.retry_after))
            pages += 1
            byte_count += page.byte_count
            errors = validate_catalog_payload(
                page.payload,
                expected_supplier=spec.supplier_external_id,
                allowed_currencies=allowed_currencies,
            )
            if errors:
                summary = ", ".join(sorted(set(errors))[:5])
                if pages == 1:
                    raise IntegrationError(
                        "invalid_response_schema",
                        f"upstream payload failed the reference contract: {summary}",
                    )
                raise IntegrationError(
                    "interrupted_pagination",
                    f"page {pages} failed schema validation: {summary}",
                )
            for item in page.payload.get("items") or []:
                records.append(to_raw_record(item, len(records) + 1))
                if len(records) >= settings.integration_max_records:
                    break
            if len(records) >= settings.integration_max_records:
                warnings.append("record_limit_reached")
                break
            next_cursor = page.payload.get("next_cursor")
            if not next_cursor:
                complete = True
                break
            if str(next_cursor) == current_cursor:
                raise IntegrationError(
                    "interrupted_pagination", "upstream repeated the pagination cursor"
                )
            current_cursor = str(next_cursor)
    duration_ms = int((time.perf_counter() - started) * 1000)
    if not complete and pages <= MAX_PAGES:
        warnings.append("pagination_incomplete")
    return FetchResult(
        records=records,
        pages=pages,
        requests=requests,
        byte_count=byte_count,
        duration_ms=duration_ms,
        complete=complete,
        next_cursor=next_cursor if complete else None,
        warnings=warnings,
        source_reference=f"{sanitize_url(spec.base_url)}{CATALOG_PATH}",
    )


async def check_connectivity(spec: ConnectorSpec, *, secrets: dict[str, str]) -> dict[str, Any]:
    """Verify reachability and credential acceptance without retrieving the catalog."""
    settings = get_settings()
    if not spec.base_url:
        raise IntegrationError("configuration_invalid", "connector has no base URL")
    url = f"{spec.base_url.rstrip('/')}{HEALTH_PATH}"
    validate_outbound_url(url, allow_private_network=spec.allow_private_network)
    headers = {"Accept": "application/json", **auth_headers(spec, secrets)}
    started = time.perf_counter()
    timeout = httpx.Timeout(min(10, spec.request_timeout_seconds))
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
        try:
            response = await client.get(url, headers=headers)
        except httpx.TimeoutException as exc:
            raise IntegrationError("timeout", "connectivity test timed out") from exc
        except httpx.HTTPError as exc:
            raise IntegrationError(
                "connection_error", f"connectivity test failed: {type(exc).__name__}"
            ) from exc
    duration_ms = int((time.perf_counter() - started) * 1000)
    if response.status_code in {401, 403}:
        raise IntegrationError(f"http_{response.status_code}", "upstream rejected the credential")
    if response.status_code >= 400:
        raise IntegrationError(
            f"http_{response.status_code}", f"connectivity test returned {response.status_code}"
        )
    if len(response.content) > settings.integration_max_response_bytes:
        raise IntegrationError("response_too_large", "health response exceeded the size limit")
    return {
        "status_code": response.status_code,
        "duration_ms": duration_ms,
        "endpoint": sanitize_url(url),
    }


def fetch_catalog_sync(spec: ConnectorSpec, **kwargs: Any) -> FetchResult:
    """Synchronous facade used by the pipeline and worker."""
    return asyncio.run(fetch_catalog(spec, **kwargs))


def check_connectivity_sync(spec: ConnectorSpec, **kwargs: Any) -> dict[str, Any]:
    """Synchronous facade used by the connectivity endpoint."""
    return asyncio.run(check_connectivity(spec, **kwargs))
