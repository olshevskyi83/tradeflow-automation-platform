"""Phase 5 SFTP connector verification against the real local SSH/SFTP simulator."""

import hashlib
import io
import threading
import uuid
from collections.abc import Iterator
from pathlib import Path

import paramiko
import pytest

from backend.app.core.config import get_settings
from backend.app.integrations.sftp_connector import (
    check_connectivity,
    download_file,
    list_remote_files,
    newest_supported_file,
)
from backend.app.integrations.types import ConnectorSpec, IntegrationError
from backend.tests.simulators import free_port
from simulators.sftp_server.server import (
    generate_host_key,
    load_or_create_host_key,
    serve,
    write_generated_key,
    write_known_hosts,
)

PASSWORD = "sim-sftp-password"
USERNAME = "supplier"


@pytest.fixture(scope="module")
def sftp_server(tmp_path_factory: pytest.TempPathFactory) -> Iterator[dict[str, object]]:
    base = tmp_path_factory.mktemp("sftp-sim")
    port = free_port()
    root = str(base / "files")
    host_key_path = str(base / "ssh" / "host_ed25519")
    known_hosts = str(base / "ssh" / "known_hosts")
    stop = threading.Event()
    ready = threading.Event()
    thread = threading.Thread(
        target=serve,
        kwargs={
            "host": "127.0.0.1",
            "port": port,
            "root": root,
            "host_key_path": host_key_path,
            "known_hosts_path": known_hosts,
            "username": USERNAME,
            "password": PASSWORD,
            "stop": stop,
            "ready": ready,
        },
        daemon=True,
    )
    thread.start()
    assert ready.wait(timeout=20), "reference SFTP simulator did not start"
    yield {
        "port": port,
        "root": root,
        "known_hosts": known_hosts,
        "host_key_path": host_key_path,
    }
    stop.set()
    thread.join(timeout=10)


def spec(server: dict[str, object], **overrides: object) -> ConnectorSpec:
    values: dict[str, object] = {
        "connection_id": uuid.uuid4(),
        "organization_id": uuid.uuid4(),
        "supplier_external_id": "SUP-BETA-TEXT",
        "connector_type": "supplier_sftp",
        "host": "127.0.0.1",
        "port": server["port"],
        "auth_method": "password",
        "basic_username": USERNAME,
        "remote_directory": "/",
        "file_patterns": ("*.csv", "*.xlsx"),
        "request_timeout_seconds": 10,
        "max_retries": 1,
        "known_hosts_path": server["known_hosts"],
        "allow_private_network": True,
    }
    values.update(overrides)
    return ConnectorSpec(**values)  # type: ignore[arg-type]


def test_connectivity_verifies_host_key(sftp_server: dict[str, object]) -> None:
    outcome = check_connectivity(spec(sftp_server), {"sftp_password": PASSWORD})
    assert outcome["status"] == "ok"
    assert outcome["entries"] >= 10
    expected = hashlib.sha256(
        load_or_create_host_key(str(sftp_server["host_key_path"])).asbytes()
    ).hexdigest()
    assert outcome["host_key_sha256"] == expected


def test_lists_only_supported_patterns(sftp_server: dict[str, object]) -> None:
    files = list_remote_files(spec(sftp_server), {"sftp_password": PASSWORD})
    names = {item.name for item in files}
    assert "catalog.csv" in names
    assert "catalog.xlsx" in names
    assert all(name.lower().endswith((".csv", ".xlsx")) for name in names)


def test_download_matches_disk_checksum(sftp_server: dict[str, object]) -> None:
    result = download_file(spec(sftp_server), {"sftp_password": PASSWORD}, file_name="catalog.csv")
    on_disk = Path(str(sftp_server["root"])) / "catalog.csv"
    assert result.payload == on_disk.read_bytes()
    assert result.checksum == hashlib.sha256(on_disk.read_bytes()).hexdigest()
    assert result.byte_count == on_disk.stat().st_size
    assert result.content_type == "text/csv"


def test_duplicate_copy_has_identical_checksum(sftp_server: dict[str, object]) -> None:
    first = download_file(spec(sftp_server), {"sftp_password": PASSWORD}, file_name="catalog.csv")
    second = download_file(
        spec(sftp_server), {"sftp_password": PASSWORD}, file_name="catalog-duplicate.csv"
    )
    assert first.checksum == second.checksum


def test_expected_checksum_mismatch_is_rejected(sftp_server: dict[str, object]) -> None:
    with pytest.raises(IntegrationError) as excinfo:
        download_file(
            spec(sftp_server),
            {"sftp_password": PASSWORD},
            file_name="catalog.csv",
            expected_checksum="0" * 64,
        )
    assert excinfo.value.code == "checksum_mismatch"


def test_unknown_host_key_is_rejected(sftp_server: dict[str, object], tmp_path: Path) -> None:
    other = generate_host_key()
    wrong_known_hosts = tmp_path / "known_hosts"
    write_known_hosts(str(wrong_known_hosts), "127.0.0.1", int(sftp_server["port"]), other)
    with pytest.raises(IntegrationError) as excinfo:
        download_file(
            spec(sftp_server, known_hosts_path=str(wrong_known_hosts)),
            {"sftp_password": PASSWORD},
            file_name="catalog.csv",
        )
    assert excinfo.value.code == "host_key_rejected"


def test_missing_known_hosts_is_rejected(sftp_server: dict[str, object], tmp_path: Path) -> None:
    with pytest.raises(IntegrationError) as excinfo:
        list_remote_files(
            spec(sftp_server, known_hosts_path=str(tmp_path / "absent")),
            {"sftp_password": PASSWORD},
        )
    assert excinfo.value.code == "known_hosts_missing"


def test_wrong_password_is_rejected(sftp_server: dict[str, object]) -> None:
    with pytest.raises(IntegrationError) as excinfo:
        list_remote_files(spec(sftp_server), {"sftp_password": "wrong-password"})
    assert excinfo.value.code == "authentication_failed"


def test_missing_credential_is_rejected(sftp_server: dict[str, object]) -> None:
    with pytest.raises(IntegrationError) as excinfo:
        list_remote_files(spec(sftp_server), {})
    assert excinfo.value.code == "missing_credential"


def test_remote_path_traversal_is_rejected(sftp_server: dict[str, object]) -> None:
    for name in ("../etc/passwd", "sub/dir/catalog.csv", "..", ""):
        with pytest.raises(IntegrationError) as excinfo:
            download_file(spec(sftp_server), {"sftp_password": PASSWORD}, file_name=name)
        assert excinfo.value.code == "invalid_remote_path"


def test_downloads_xlsx(sftp_server: dict[str, object]) -> None:
    result = download_file(spec(sftp_server), {"sftp_password": PASSWORD}, file_name="catalog.xlsx")
    assert result.payload is not None
    assert result.payload.startswith(b"PK")
    assert "spreadsheet" in str(result.content_type)


def test_oversized_file_is_rejected(
    sftp_server: dict[str, object], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TRADEFLOW_INTEGRATION_MAX_FILE_BYTES", "2048")
    get_settings.cache_clear()
    try:
        with pytest.raises(IntegrationError) as excinfo:
            download_file(spec(sftp_server), {"sftp_password": PASSWORD}, file_name="catalog.csv")
        assert excinfo.value.code == "file_too_large"
    finally:
        monkeypatch.delenv("TRADEFLOW_INTEGRATION_MAX_FILE_BYTES", raising=False)
        get_settings.cache_clear()


def test_simulator_is_read_only(sftp_server: dict[str, object]) -> None:
    transport = paramiko.Transport(("127.0.0.1", int(sftp_server["port"])))
    transport.connect(username=USERNAME, password=PASSWORD)
    try:
        sftp = paramiko.SFTPClient.from_transport(transport)
        with pytest.raises(IOError):
            sftp.open("/catalog.csv", "wb")
        with pytest.raises(IOError):
            sftp.remove("/catalog.csv")
        sftp.close()
    finally:
        transport.close()


def test_newest_file_selection(sftp_server: dict[str, object]) -> None:
    newest = newest_supported_file(spec(sftp_server), {"sftp_password": PASSWORD})
    assert newest is not None
    assert newest.is_supported()


def test_payload_is_never_executed(sftp_server: dict[str, object]) -> None:
    result = download_file(
        spec(sftp_server), {"sftp_password": PASSWORD}, file_name="formula-probe.xlsx"
    )
    assert isinstance(result.payload, bytes)
    assert result.payload.startswith(b"PK")


def test_corrupt_xlsx_is_returned_as_opaque_bytes(sftp_server: dict[str, object]) -> None:
    from zipfile import BadZipFile

    from openpyxl import load_workbook

    result = download_file(spec(sftp_server), {"sftp_password": PASSWORD}, file_name="corrupt.xlsx")
    assert result.checksum == hashlib.sha256(result.payload or b"").hexdigest()
    with pytest.raises((BadZipFile, OSError, KeyError)):
        load_workbook(io.BytesIO(result.payload or b""), read_only=True)


def test_private_key_authentication(tmp_path: Path) -> None:
    port = free_port()
    key_path = tmp_path / "client_ed25519"
    key = write_generated_key(str(key_path))
    public_path = tmp_path / "client_ed25519.pub"
    public_path.write_text(f"{key.get_name()} {key.get_base64()}\n")
    known_hosts = str(tmp_path / "hosts" / "known_hosts")
    stop = threading.Event()
    ready = threading.Event()
    thread = threading.Thread(
        target=serve,
        kwargs={
            "host": "127.0.0.1",
            "port": port,
            "root": str(tmp_path / "files"),
            "host_key_path": str(tmp_path / "ssh" / "host_ed25519"),
            "known_hosts_path": known_hosts,
            "username": USERNAME,
            "password": None,
            "authorized_keys": [key],
            "stop": stop,
            "ready": ready,
        },
        daemon=True,
    )
    thread.start()
    assert ready.wait(timeout=20), "reference SFTP simulator did not start"
    try:
        server = {"port": port, "known_hosts": known_hosts}
        result = download_file(
            spec(server, auth_method="private_key"),
            {"sftp_private_key": key_path.read_text()},
            file_name="new-products.csv",
        )
        assert result.byte_count > 0
        with pytest.raises(IntegrationError) as excinfo:
            download_file(
                spec(server, auth_method="private_key"),
                {"sftp_private_key": "not-a-key"},
                file_name="new-products.csv",
            )
        assert excinfo.value.code == "invalid_credential"
    finally:
        stop.set()
        thread.join(timeout=10)
