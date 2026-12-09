"""Outbound destination validation: scheme, host, address class and redirect policy."""

import ipaddress
import socket
from urllib.parse import urlsplit

from backend.app.core.config import get_settings
from backend.app.integrations.types import IntegrationError

ALLOWED_SCHEMES = {"https", "http"}
MAX_REDIRECTS = 3
BLOCKED_HOSTNAMES = {"localhost", "metadata.google.internal", "instance-data"}


def _blocked_reason(address: str) -> str | None:
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return "unparseable address"
    if ip.is_loopback:
        return "loopback address"
    if ip.is_private:
        return "private address"
    if ip.is_link_local:
        return "link-local address"
    if ip.is_multicast:
        return "multicast address"
    if ip.is_reserved or ip.is_unspecified:
        return "reserved address"
    return None


def resolve_addresses(host: str, port: int | None) -> list[str]:
    try:
        infos = socket.getaddrinfo(host, port or 443, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise IntegrationError("dns_failure", "destination host could not be resolved") from exc
    addresses = {info[4][0] for info in infos}
    if not addresses:
        raise IntegrationError("dns_failure", "destination host resolved to no address")
    return sorted(addresses)


def validate_outbound_url(
    url: str,
    *,
    allow_private_network: bool = False,
    allowed_hosts: list[str] | None = None,
    resolve: bool = True,
) -> str:
    """Validate one outbound HTTP destination and return the normalized URL."""
    settings = get_settings()
    parts = urlsplit(url)
    if parts.scheme not in ALLOWED_SCHEMES:
        raise IntegrationError("blocked_scheme", f"scheme {parts.scheme!r} is not permitted")
    if not parts.hostname:
        raise IntegrationError("blocked_destination", "destination has no host")
    if parts.username or parts.password:
        raise IntegrationError("blocked_destination", "credentials in URL are not permitted")
    if parts.fragment:
        raise IntegrationError("blocked_destination", "URL fragments are not permitted")
    host = parts.hostname.lower()
    permitted_private = allow_private_network or settings.integration_allow_private_networks
    allowlist = {entry.lower() for entry in (allowed_hosts or [])}
    allowlist.update(entry.lower() for entry in settings.integration_allowed_hosts)
    if host in BLOCKED_HOSTNAMES and not permitted_private:
        raise IntegrationError("blocked_destination", f"host {host!r} is not permitted")
    if parts.scheme == "http" and not permitted_private and host not in allowlist:
        raise IntegrationError(
            "blocked_scheme",
            "plain HTTP requires an explicitly allowlisted host or a local simulator",
        )
    if allowlist and host not in allowlist and not permitted_private:
        raise IntegrationError("blocked_destination", "destination host is not allowlisted")
    if not resolve:
        return url
    port = parts.port
    for address in resolve_addresses(host, port):
        reason = _blocked_reason(address)
        if reason and not permitted_private:
            raise IntegrationError("blocked_destination", f"destination resolves to a {reason}")
    return url


def validate_redirect(source_url: str, location: str, *, allow_private_network: bool) -> str:
    """A redirect may not leave the configured host and is re-validated end to end."""
    source = urlsplit(source_url)
    target = urlsplit(location)
    target_host = (target.hostname or "").lower()
    if target_host and target_host != (source.hostname or "").lower():
        raise IntegrationError("blocked_redirect", "redirect to a different host is not permitted")
    absolute = location if target.scheme else f"{source.scheme}://{source.netloc}{location}"
    return validate_outbound_url(absolute, allow_private_network=allow_private_network)


def validate_sftp_host(host: str, *, allow_private_network: bool) -> None:
    settings = get_settings()
    permitted_private = allow_private_network or settings.integration_allow_private_networks
    if host.lower() in BLOCKED_HOSTNAMES and not permitted_private:
        raise IntegrationError("blocked_destination", f"host {host!r} is not permitted")
    for address in resolve_addresses(host, 22):
        reason = _blocked_reason(address)
        if reason and not permitted_private:
            raise IntegrationError("blocked_destination", f"SFTP host resolves to a {reason}")


def validate_remote_path(directory: str | None, name: str) -> str:
    """Reject traversal and absolute names inside a configured remote directory."""
    if name in {"", ".", ".."}:
        raise IntegrationError("invalid_remote_path", "remote file name is not permitted")
    if "/" in name or "\\" in name or name.startswith("~"):
        raise IntegrationError("invalid_remote_path", "remote file name must be a plain name")
    if ".." in name:
        raise IntegrationError("invalid_remote_path", "remote file name contains traversal")
    base = (directory or ".").replace("\\", "/")
    if not base.startswith("/"):
        raise IntegrationError("invalid_remote_path", "remote directory must be absolute")
    if ".." in base.split("/"):
        raise IntegrationError("invalid_remote_path", "remote directory contains traversal")
    return name
