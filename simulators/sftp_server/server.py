"""Reference SFTP simulator: real SSH/SFTP protocol over synthetic read-only files."""

import argparse
import base64
import io
import os
import socket
import threading
from typing import Any

import paramiko

from simulators.sftp_server.files import write_files

AUTHORIZED_KEYS_ENV = "SIM_SFTP_AUTHORIZED_KEYS"


class AuthServer(paramiko.ServerInterface):
    """Password and public-key authentication for the reference environment."""

    def __init__(self, *, username: str, password: str | None, authorized_keys: list[Any]) -> None:
        self.username = username
        self.password = password
        self.authorized_keys = authorized_keys
        self.event = threading.Event()

    def check_auth_password(self, username: str, password: str) -> int:
        if username != self.username:
            return paramiko.AUTH_FAILED
        if self.password is None or password != self.password:
            return paramiko.AUTH_FAILED
        return paramiko.AUTH_SUCCESSFUL

    def check_auth_publickey(self, username: str, key: Any) -> int:
        if username != self.username:
            return paramiko.AUTH_FAILED
        for candidate in self.authorized_keys:
            if candidate == key:
                return paramiko.AUTH_SUCCESSFUL
        return paramiko.AUTH_FAILED

    def get_allowed_auths(self, username: str) -> str:
        return "password,publickey" if self.authorized_keys else "password"

    def check_channel_request(self, kind: str, chanid: int) -> int:
        if kind == "session":
            return paramiko.OPEN_SUCCEEDED
        return paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED


class ReadOnlyHandle(paramiko.SFTPHandle):
    """SFTP handle exposing reads only; writes and attribute changes are denied."""

    def stat(self) -> Any:
        try:
            return paramiko.SFTPAttributes.from_stat(os.fstat(self.readfile.fileno()))
        except OSError as exc:
            return paramiko.SFTPServer.convert_errno(exc.errno or 1)

    def chattr(self, attr: Any) -> int:
        return paramiko.SFTP_PERMISSION_DENIED


class CatalogSFTPServer(paramiko.SFTPServerInterface):
    """Read-only view over the generated catalogue directory."""

    ROOT = "/tmp/tradeflow-sim-files"

    def _real(self, path: str) -> str:
        canonical = self.canonicalize(path)
        target = os.path.normpath(os.path.join(self.ROOT, canonical.lstrip("/")))
        if not target.startswith(os.path.normpath(self.ROOT)):
            raise PermissionError("path escapes the simulated catalogue root")
        return target

    def list_folder(self, path: str) -> Any:
        try:
            target = self._real(path)
        except PermissionError:
            return paramiko.SFTP_PERMISSION_DENIED
        if not os.path.isdir(target):
            return paramiko.SFTP_NO_SUCH_FILE
        entries = []
        for name in sorted(os.listdir(target)):
            attributes = paramiko.SFTPAttributes.from_stat(os.stat(os.path.join(target, name)))
            attributes.filename = name
            entries.append(attributes)
        return entries

    def stat(self, path: str) -> Any:
        try:
            return paramiko.SFTPAttributes.from_stat(os.stat(self._real(path)))
        except (OSError, PermissionError):
            return paramiko.SFTP_NO_SUCH_FILE

    def lstat(self, path: str) -> Any:
        return self.stat(path)

    def open(self, path: str, flags: int, attr: Any) -> Any:
        if flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND):
            return paramiko.SFTP_PERMISSION_DENIED
        try:
            handle = ReadOnlyHandle(flags)
            handle.readfile = open(self._real(path), "rb")
            return handle
        except (OSError, PermissionError):
            return paramiko.SFTP_NO_SUCH_FILE

    def remove(self, path: str) -> int:
        return paramiko.SFTP_PERMISSION_DENIED

    def rename(self, oldpath: str, newpath: str) -> int:
        return paramiko.SFTP_PERMISSION_DENIED

    def mkdir(self, path: str, attr: Any) -> int:
        return paramiko.SFTP_PERMISSION_DENIED

    def rmdir(self, path: str) -> int:
        return paramiko.SFTP_PERMISSION_DENIED


def generate_host_key() -> paramiko.PKey:
    """Generate an Ed25519 key in memory (paramiko exposes no generator)."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    raw = Ed25519PrivateKey.generate().private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.OpenSSH,
        serialization.NoEncryption(),
    )
    return paramiko.Ed25519Key.from_private_key(io.StringIO(raw.decode()))


def write_generated_key(path: str) -> paramiko.PKey:
    """Write a fresh OpenSSH-format Ed25519 private key and return the loaded key."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    raw = Ed25519PrivateKey.generate().private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.OpenSSH,
        serialization.NoEncryption(),
    )
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "wb") as handle:
        handle.write(raw)
    os.chmod(path, 0o600)
    return paramiko.Ed25519Key.from_private_key_file(path)


def load_or_create_host_key(path: str) -> paramiko.PKey:
    """Reuse the generated host key so the recorded fingerprint stays stable."""
    if os.path.exists(path):
        return paramiko.Ed25519Key(filename=path)
    return write_generated_key(path)


def known_hosts_line(host: str, port: int, key: paramiko.PKey) -> str:
    entry = f"[{host}]:{port}" if port != 22 else host
    return f"{entry} {key.get_name()} {key.get_base64()}\n"


def write_known_hosts(path: str, host: str, port: int, key: paramiko.PKey) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(known_hosts_line(host, port, key))


def _handle_client(
    client: socket.socket,
    host_key: paramiko.PKey,
    username: str,
    password: str | None,
    authorized_keys: list[Any],
    root: str,
) -> None:
    CatalogSFTPServer.ROOT = root
    transport = paramiko.Transport(client)
    transport.add_server_key(host_key)
    transport.set_subsystem_handler("sftp", paramiko.SFTPServer, CatalogSFTPServer)
    server = AuthServer(username=username, password=password, authorized_keys=authorized_keys)
    try:
        transport.start_server(server=server)
        channel = transport.accept(timeout=30)
        if channel is None:
            return
        while transport.is_active():
            threading.Event().wait(0.2)
    except (paramiko.SSHException, OSError):
        return
    finally:
        transport.close()


def serve(
    *,
    host: str = "127.0.0.1",
    port: int = 4022,
    root: str = "/tmp/tradeflow-sim-files",
    host_key_path: str = "/tmp/tradeflow-sim-ssh/host_ed25519",
    known_hosts_path: str | None = None,
    host_entry: str = "127.0.0.1",
    username: str = "supplier",
    password: str | None = None,
    authorized_keys: list[Any] | None = None,
    stop: threading.Event | None = None,
    ready: threading.Event | None = None,
) -> None:
    """Serve SFTP until `stop` is set, generating files and host key as needed."""
    write_files(root)
    host_key = load_or_create_host_key(host_key_path)
    if known_hosts_path:
        write_known_hosts(known_hosts_path, host_entry, port, host_key)
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind((host, port))
    listener.listen(16)
    listener.settimeout(0.5)
    if ready is not None:
        ready.set()
    try:
        while stop is None or not stop.is_set():
            try:
                client, _ = listener.accept()
            except TimeoutError:
                continue
            except OSError:
                break
            threading.Thread(
                target=_handle_client,
                args=(client, host_key, username, password, authorized_keys or [], root),
                daemon=True,
            ).start()
    finally:
        listener.close()


def load_authorized_key_file(path: str | None) -> list[Any]:
    """Parse an OpenSSH public-key line (authorized_keys format) into a paramiko key."""
    if not path or not os.path.isfile(path):
        return []
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            parts = line.split()
            if len(parts) < 2:
                continue
            try:
                blob = base64.b64decode(parts[1], validate=True)
                return [paramiko.PKey.from_type_string(parts[0], blob)]
            except (ValueError, paramiko.SSHException):
                return []
    return []


def _load_authorized_keys(path: str | None) -> list[Any]:
    return load_authorized_key_file(path)


def main() -> int:
    parser = argparse.ArgumentParser(description="TradeFlow reference SFTP simulator")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=4022)
    parser.add_argument(
        "--root", default=os.environ.get("SIM_SFTP_ROOT", "/var/lib/tradeflow-sim/files")
    )
    parser.add_argument(
        "--host-key",
        default=os.environ.get("SIM_SFTP_HOST_KEY", "/var/lib/tradeflow-sim/ssh/host_ed25519"),
    )
    parser.add_argument(
        "--known-hosts",
        default=os.environ.get("SIM_SFTP_KNOWN_HOSTS", "/var/lib/tradeflow-sim/ssh/known_hosts"),
    )
    parser.add_argument("--username", default=os.environ.get("SIM_SFTP_USERNAME", "supplier"))
    args = parser.parse_args()
    serve(
        host=args.host,
        port=args.port,
        root=args.root,
        host_key_path=args.host_key,
        known_hosts_path=args.known_hosts,
        host_entry=os.environ.get("SIM_SFTP_HOST_ENTRY", "supplier-sftp-sim"),
        username=args.username,
        password=os.environ.get("SIM_SFTP_PASSWORD"),
        authorized_keys=_load_authorized_keys(os.environ.get(AUTHORIZED_KEYS_ENV)),
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
