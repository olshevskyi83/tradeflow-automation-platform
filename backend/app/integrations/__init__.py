"""Supplier integration framework: connectors, staging, reconciliation and execution."""

from backend.app.integrations.types import (
    ConnectorSpec,
    FetchResult,
    IntegrationError,
    RawCatalogRecord,
)

__all__ = ["ConnectorSpec", "FetchResult", "IntegrationError", "RawCatalogRecord"]
