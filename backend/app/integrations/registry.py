"""Connector specification assembly, credential loading and connectivity dispatch."""

from typing import Any

from sqlalchemy.orm import Session

from backend.app.integrations import rest_connector, sftp_connector
from backend.app.integrations.secrets import load_secret
from backend.app.integrations.types import ConnectorSpec, IntegrationError
from backend.app.models import IntegrationConnection

AUTH_PURPOSES = {
    "api_key": "http_api_key",
    "bearer": "http_bearer",
    "basic": "http_basic",
    "password": "sftp_password",
    "private_key": "sftp_private_key",
}


def build_spec(connection: IntegrationConnection) -> ConnectorSpec:
    """Translate persisted configuration into an immutable connector specification."""
    executable = {"supplier_rest", "supplier_sftp", "carrier_rest"}
    if connection.connector_type not in executable:
        raise IntegrationError(
            "configuration_invalid", "connector type is not executable by the synchronizer"
        )
    return ConnectorSpec(
        connection_id=connection.id,
        organization_id=connection.organization_id,
        supplier_external_id=connection.partner_id,
        connector_type=connection.connector_type,
        base_url=connection.base_url,
        host=connection.host,
        port=connection.port,
        auth_method=connection.auth_method,
        remote_directory=connection.remote_directory,
        file_patterns=tuple(connection.file_patterns or ()),
        parser_profile=connection.parser_profile,
        page_size=connection.page_size,
        request_timeout_seconds=connection.request_timeout_seconds,
        max_retries=connection.max_retries,
        known_hosts_path=connection.known_hosts_path,
        allow_private_network=connection.allow_private_network,
        basic_username=(connection.metadata_safe or {}).get("basic_username"),
        api_key_header=(connection.metadata_safe or {}).get("api_key_header"),
    )


def load_credentials(db: Session, connection: IntegrationConnection) -> dict[str, str]:
    """Decrypt only the credential required by the configured authentication method."""
    purpose = AUTH_PURPOSES.get(connection.auth_method)
    if purpose is None:
        return {}
    value = load_secret(db, connection=connection, purpose=purpose)
    if value is None:
        raise IntegrationError(
            "missing_credential", f"credential {purpose} is not stored for this connector"
        )
    credentials = {purpose: value}
    return credentials


def test_connectivity(db: Session, connection: IntegrationConnection) -> dict[str, Any]:
    """Run a real connectivity check for the configured connector type."""
    if connection.connector_type == "carrier_rest":
        from backend.app.logistics import carrier

        return carrier.test_connection(db, connection=connection)
    spec = build_spec(connection)
    credentials = load_credentials(db, connection)
    if connection.connector_type == "supplier_rest":
        return rest_connector.check_connectivity_sync(spec, secrets=credentials)
    return sftp_connector.check_connectivity(spec, credentials)


def retrieve(
    db: Session,
    connection: IntegrationConnection,
    *,
    mode: str,
    cursor: str | None,
) -> tuple[Any, dict[str, str]]:
    """Retrieve catalog data through the connector matching the configuration."""
    spec = build_spec(connection)
    credentials = load_credentials(db, connection)
    if connection.connector_type == "supplier_rest":
        from sqlalchemy import select

        from backend.app.models import Currency

        allowed = set(db.scalars(select(Currency.code).where(Currency.active.is_(True))).all())
        result = rest_connector.fetch_catalog_sync(
            spec,
            secrets=credentials,
            allowed_currencies=allowed,
            cursor=cursor,
            mode=mode,
        )
        return result, credentials
    if connection.connector_type == "supplier_sftp":
        newest = sftp_connector.newest_supported_file(spec, credentials)
        if newest is None:
            raise IntegrationError(
                "no_matching_file", "no catalogue file matched the configured patterns"
            )
        result = sftp_connector.download_file(spec, credentials, file_name=newest.name)
        return result, credentials
    raise IntegrationError(
        "configuration_invalid", "connector type does not support automatic retrieval"
    )
