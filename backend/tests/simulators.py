"""Helpers that run the reference supplier simulators on real local sockets."""

import contextlib
import socket
import threading
import time
from collections.abc import Iterator
from types import ModuleType
from typing import Any

import uvicorn


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@contextlib.contextmanager
def running_app(app: Any, *, port: int | None = None, ready_path: str = "/ready") -> Iterator[str]:
    """Run an ASGI app under uvicorn in a background thread and yield its base URL."""
    import httpx

    chosen = port or free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=chosen, log_level="warning", lifespan="off")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{chosen}"
    deadline = time.time() + 20
    while time.time() < deadline:
        try:
            response = httpx.get(f"{base_url}{ready_path}", timeout=1.0)
            if response.status_code < 500:
                break
        except httpx.HTTPError:
            time.sleep(0.05)
    else:  # pragma: no cover - startup failure path
        server.should_exit = True
        raise RuntimeError("simulator did not start")
    try:
        yield base_url
    finally:
        server.should_exit = True
        thread.join(timeout=10)


def load_supplier_api() -> ModuleType:
    from simulators.supplier_api import app as supplier_app

    return supplier_app
