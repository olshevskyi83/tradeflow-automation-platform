"""Supplier SFTP connector: strict host-key verification and read-only retrieval."""

import contextlib
import fnmatch
import hashlib
import io
import os
import tempfile
import time
from dataclasses import dataclass
from typing import Any

import paramiko

from backend.app.core.config import get_settings
from backend.app.integrations.security import validate_remote_path, validate_sftp_host
from backend.app.integrations.types import ConnectorSpec, FetchResult, IntegrationError

SUPPORTED_SUFFIXES = (".csv", ".xlsx", ".xls")
MIN_STABLE_AGE_SECONDS = 2


@dataclass
class RemoteFile:
    name: str
    size: int
    modified_at: float

    def is_supported(self) -> bool:
        return self.name.lower().endswith(SUPPORTED_SUFFIXES)


def _load_private_key(spec: ConnectorSpec, secrets: dict[str, str]) -> paramiko.PKey:
    """Parse a stored private key through a short-lived 0600 temporary file."""
    material = secrets.get("sftp_private_key")
    if not material:
        raise IntegrationError("missing_credential", "SFTP private key is not stored")
    passphrase = secrets.get("sftp_key_passphrase")
    handle = tempfile.NamedTemporaryFile("w", suffix=".key", delete=False)
    try:
        handle.write(material if material.endswith("\n") else f"{material}\n")
        handle.close()
        os.chmod(handle.name, 0o600)
        try:
            return paramiko.PKey.from_path(handle.name, passphrase)
        except (paramiko.SSHException, ValueError, OSError) as exc:
            raise IntegrationError(
                "invalid_credential", "SFTP private key could not be parsed"
            ) from exc
    finally:
        with contextlib.suppress(OSError):
            os.unlink(handle.name)


def _connect(spec: ConnectorSpec, secrets: dict[str, str]) -> paramiko.SSHClient:
    """Open an SFTP session with known-hosts verification and rejected unknown keys."""
    if not spec.host:
        raise IntegrationError("configuration_invalid", "connector has no SFTP host")
    if not spec.known_hosts_path or not os.path.isfile(spec.known_hosts_path):
        raise IntegrationError(
            "known_hosts_missing",
            "host-key verification requires a readable known_hosts file",
        )
    validate_sftp_host(spec.host, allow_private_network=spec.allow_private_network)
    client = paramiko.SSHClient()
    client.get_host_keys().load(spec.known_hosts_path)
    client.set_missing_host_key_policy(paramiko.RejectPolicy())
    port = spec.port or 22
    timeout = min(spec.request_timeout_seconds, 60)
    credentials: dict[str, Any] = {"username": spec.basic_username or "supplier"}
    if spec.auth_method == "private_key":
        credentials["pkey"] = _load_private_key(spec, secrets)
    elif spec.auth_method == "password":
        password = secrets.get("sftp_password")
        if not password:
            raise IntegrationError("missing_credential", "SFTP password is not stored")
        credentials["password"] = password
    else:
        raise IntegrationError(
            "configuration_invalid", "SFTP requires password or private-key authentication"
        )
    try:
        client.connect(
            spec.host,
            port=port,
            timeout=timeout,
            banner_timeout=timeout,
            auth_timeout=timeout,
            allow_agent=False,
            look_for_keys=False,
            **credentials,
        )
    except paramiko.BadHostKeyException as exc:
        client.close()
        raise IntegrationError(
            "host_key_rejected", "server host key does not match the known_hosts entry"
        ) from exc
    except paramiko.AuthenticationException as exc:
        client.close()
        raise IntegrationError("authentication_failed", "SFTP authentication was rejected") from exc
    except (TimeoutError, OSError) as exc:
        client.close()
        raise IntegrationError(
            "connection_error", f"SFTP connection failed: {type(exc).__name__}"
        ) from exc
    except paramiko.SSHException as exc:
        client.close()
        message = str(exc)
        if "known_hosts" in message or "Host key" in message or "not found in" in message:
            raise IntegrationError(
                "host_key_rejected", "server host key is not present in known_hosts"
            ) from exc
        raise IntegrationError(
            "connection_error", f"SFTP negotiation failed: {type(exc).__name__}"
        ) from exc
    return client


def host_key_fingerprint(client: paramiko.SSHClient) -> str | None:
    transport = client.get_transport()
    if transport is None:
        return None
    return hashlib.sha256(transport.get_remote_server_key().asbytes()).hexdigest()


def _open_sftp(client: paramiko.SSHClient) -> paramiko.SFTPClient:
    try:
        return client.open_sftp()
    except paramiko.SSHException as exc:
        client.close()
        raise IntegrationError("connection_error", "SFTP subsystem unavailable") from exc


def list_remote_files(spec: ConnectorSpec, secrets: dict[str, str]) -> list[RemoteFile]:
    """List candidate catalogue files in the configured remote directory."""
    client = _connect(spec, secrets)
    sftp = _open_sftp(client)
    try:
        directory = spec.remote_directory or "."
        try:
            entries = sftp.listdir_attr(directory)
        except OSError as exc:
            raise IntegrationError(
                "remote_path_invalid", "remote directory could not be listed"
            ) from exc
        patterns = spec.file_patterns or ("*.csv", "*.xlsx")
        files: list[RemoteFile] = []
        for entry in entries:
            name = entry.filename
            if name.startswith("."):
                continue
            try:
                validate_remote_path(directory, name)
            except IntegrationError:
                continue
            if not any(fnmatch.fnmatch(name.lower(), pattern.lower()) for pattern in patterns):
                continue
            files.append(
                RemoteFile(
                    name=name,
                    size=int(entry.st_size or 0),
                    modified_at=float(entry.st_mtime or 0),
                )
            )
        return sorted(files, key=lambda item: (item.modified_at, item.name))
    finally:
        sftp.close()
        client.close()


def download_file(
    spec: ConnectorSpec,
    secrets: dict[str, str],
    *,
    file_name: str,
    expected_checksum: str | None = None,
) -> FetchResult:
    """Download one remote file with size limits and SHA-256 integrity verification."""
    settings = get_settings()
    directory = spec.remote_directory or "/"
    validate_remote_path(directory, file_name)
    client = _connect(spec, secrets)
    started = time.perf_counter()
    sftp = _open_sftp(client)
    try:
        remote_path = f"{directory.rstrip('/')}/{file_name}"
        try:
            attributes = sftp.stat(remote_path)
        except OSError as exc:
            raise IntegrationError("file_missing", "remote file is not available") from exc
        size = int(attributes.st_size or 0)
        if size > settings.integration_max_file_bytes:
            raise IntegrationError(
                "file_too_large",
                f"remote file exceeds {settings.integration_max_file_bytes} bytes",
            )
        warnings: list[str] = []
        if time.time() - float(attributes.st_mtime or 0) < MIN_STABLE_AGE_SECONDS:
            warnings.append("file_recently_modified")
        digest = hashlib.sha256()
        buffer = io.BytesIO()
        try:
            with sftp.open(remote_path, "rb") as handle:
                handle.prefetch()
                while True:
                    chunk = handle.read(65536)
                    if not chunk:
                        break
                    buffer.write(chunk)
                    digest.update(chunk)
                    if buffer.tell() > settings.integration_max_file_bytes:
                        raise IntegrationError(
                            "file_too_large",
                            "remote file exceeded the size limit while streaming",
                        )
        except OSError as exc:
            raise IntegrationError("retrieval_failed", "remote file could not be read") from exc
        payload = buffer.getvalue()
        checksum = digest.hexdigest()
        if expected_checksum and expected_checksum != checksum:
            raise IntegrationError(
                "checksum_mismatch", "downloaded content did not match the expected checksum"
            )
        content_type = (
            "text/csv"
            if file_name.lower().endswith(".csv")
            else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        )
        return FetchResult(
            records=[],
            pages=1,
            requests=1,
            byte_count=len(payload),
            duration_ms=int((time.perf_counter() - started) * 1000),
            complete=True,
            warnings=warnings,
            source_reference=f"sftp://{spec.host}{remote_path}",
            file_name=file_name,
            content_type=content_type,
            payload=payload,
            checksum=checksum,
        )
    finally:
        sftp.close()
        client.close()


def check_connectivity(spec: ConnectorSpec, secrets: dict[str, str]) -> dict[str, Any]:
    """Verify host key, authentication and remote directory access."""
    started = time.perf_counter()
    client = _connect(spec, secrets)
    try:
        fingerprint = host_key_fingerprint(client)
        sftp = _open_sftp(client)
        try:
            directory = spec.remote_directory or "."
            try:
                entries = sftp.listdir(directory)
            except OSError as exc:
                raise IntegrationError(
                    "remote_path_invalid", "remote directory is not readable"
                ) from exc
        finally:
            sftp.close()
    finally:
        client.close()
    return {
        "status": "ok",
        "host": spec.host,
        "port": spec.port or 22,
        "directory": spec.remote_directory,
        "entries": len(entries),
        "host_key_sha256": fingerprint,
        "duration_ms": int((time.perf_counter() - started) * 1000),
    }


def newest_supported_file(spec: ConnectorSpec, secrets: dict[str, str]) -> RemoteFile | None:
    """Select the newest supported catalogue file for a manual or scheduled import."""
    supported = [item for item in list_remote_files(spec, secrets) if item.is_supported()]
    return supported[-1] if supported else None
