"""Runs the SYNQ API for the browser smoke test (tests/test_browser_smoke.py).

Same hermetic set-up as the rest of the suite (tests/conftest.py): stub LLM,
test-only API keys, no provider credentials, and every non-loopback socket
connection or DNS lookup refused. Run from a scratch working directory so
the SQLite/FAISS files it writes stay out of the repo.

    python tests/browser_server.py PORT
"""

from __future__ import annotations

import os
import socket
import sys

LOCAL = {"localhost", "127.0.0.1", "::1", "0.0.0.0", ""}


def _block_network() -> None:
    real_connect, real_connect_ex, real_getaddrinfo = (
        socket.socket.connect, socket.socket.connect_ex, socket.getaddrinfo)

    def host(address) -> str:
        return str(address[0]) if isinstance(address, tuple) and address else ""

    def connect(sock, address):
        if host(address) not in LOCAL:
            raise OSError(f"browser test server is hermetic: refused {address!r}")
        return real_connect(sock, address)

    def connect_ex(sock, address):
        if host(address) not in LOCAL:
            raise OSError(f"browser test server is hermetic: refused {address!r}")
        return real_connect_ex(sock, address)

    def getaddrinfo(h, *args, **kwargs):
        if h is not None and str(h) not in LOCAL:
            raise OSError(f"browser test server is hermetic: refused lookup of {h!r}")
        return real_getaddrinfo(h, *args, **kwargs)

    socket.socket.connect, socket.socket.connect_ex, socket.getaddrinfo = connect, connect_ex, getaddrinfo


def main() -> None:
    port = int(sys.argv[1])
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from tests.conftest import _make_hermetic  # same env as the suite

    _make_hermetic()
    _block_network()
    import uvicorn

    from app.api.main import app

    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")


if __name__ == "__main__":
    main()
