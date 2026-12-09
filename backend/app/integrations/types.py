"""Shared connector contracts: validated specification, raw records and outcomes."""

import uuid
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

RETRYABLE_CODES = {
    "http_429",
    "http_500",
    "http_502",
    "http_503",
    "http_504",
    "timeout",
    "connection_error",
    "interrupted_pagination",
}


class IntegrationError(Exception):
    """Stable connector failure with a sanitized message and retry classification."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        retryable: bool | None = None,
        retry_after: str | None = None,
    ) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
        self.retryable = code in RETRYABLE_CODES if retryable is None else retryable
        self.retry_after = retry_after


@dataclass(frozen=True)
class ConnectorSpec:
    """Immutable, validated snapshot of a connector configuration."""

    connection_id: uuid.UUID
    organization_id: uuid.UUID
    supplier_external_id: str
    connector_type: str
    base_url: str | None = None
    host: str | None = None
    port: int | None = None
    auth_method: str = "none"
    remote_directory: str | None = None
    file_patterns: tuple[str, ...] = ()
    parser_profile: str = "supplier_catalog_v1"
    page_size: int = 100
    request_timeout_seconds: int = 30
    max_retries: int = 3
    known_hosts_path: str | None = None
    allow_private_network: bool = False
    basic_username: str | None = None
    api_key_header: str | None = None


@dataclass
class RawCatalogRecord:
    """One incoming supplier record exactly as received, before normalization."""

    supplier_sku: str | None
    description: str | None
    unit: str | None
    unit_price: str | None
    currency: str | None
    lead_days: int | None
    effective_date: str | None
    row_number: int
    minimum_order_quantity: str | None = None
    available: bool | None = None
    category: str | None = None
    hs_code: str | None = None
    status: str | None = None
    extras: dict[str, object] = field(default_factory=dict)

    def raw_values(self) -> dict[str, object]:
        return {
            "supplier_sku": self.supplier_sku,
            "description": self.description,
            "unit": self.unit,
            "unit_price": self.unit_price,
            "currency": self.currency,
            "lead_days": self.lead_days,
            "effective_date": self.effective_date,
            "minimum_order_quantity": self.minimum_order_quantity,
            "available": self.available,
            "category": self.category,
            "hs_code": self.hs_code,
            "status": self.status,
            "extras": self.extras,
        }


@dataclass
class NormalizedCatalogRecord:
    """Validated and normalized record ready for reconciliation."""

    supplier_sku: str
    description: str
    unit: str
    unit_price: Decimal
    currency: str
    lead_days: int
    effective_date: date
    minimum_order_quantity: Decimal
    available: bool
    row_number: int
    category: str | None = None
    hs_code: str | None = None
    status: str = "active"
    raw: dict[str, object] = field(default_factory=dict)

    def normalized_values(self) -> dict[str, object]:
        return {
            "supplier_sku": self.supplier_sku,
            "description": self.description,
            "unit": self.unit,
            "unit_price": str(self.unit_price),
            "currency": self.currency,
            "lead_days": self.lead_days,
            "effective_date": self.effective_date.isoformat(),
            "minimum_order_quantity": str(self.minimum_order_quantity),
            "available": self.available,
            "category": self.category,
            "hs_code": self.hs_code,
            "status": self.status,
        }


@dataclass
class FetchResult:
    """Outcome of a data retrieval, including partial-failure reporting."""

    records: list[RawCatalogRecord]
    pages: int
    requests: int
    byte_count: int
    duration_ms: int
    complete: bool
    next_cursor: str | None = None
    warnings: list[str] = field(default_factory=list)
    source_reference: str | None = None
    file_name: str | None = None
    content_type: str | None = None
    payload: bytes | None = None
    checksum: str | None = None
