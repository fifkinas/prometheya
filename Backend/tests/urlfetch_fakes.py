"""A pretend internet for `core/urlfetch.py` («Ж-4d»): names, addresses, pages.

No test of the fetcher may open a socket to anything — the guard exists to
decide which addresses may be reached, and a test that reached a real one
would be proving nothing about the guard and something about the network the
suite happened to run on. So the two calls the fetcher makes to the outside,
`getaddrinfo` and `create_connection`, are replaced by this module's, and the
"server" on the other end is a list of byte strings the test wrote.

A connection answers by what it was asked: on its first `recv` it reads the
request line and the `Host` header the fetcher sent and looks the pair up in
`FakeWeb.routes`. So a test can assert both what the fetcher asked for and
where it connected to, which is the whole point for the DNS-rebinding case: the
address connected to must be the one the guard checked.
"""

from __future__ import annotations

import io
import socket
from collections.abc import Callable
from typing import Any

from PIL import Image

PUBLIC_V4 = "93.184.216.34"
PUBLIC_V6 = "2606:2800:220:1:248:1893:25c8:1946"


class RealNetworkError(Exception):
    """Raised by the guard fixtures when anything reaches for the real network."""


def refuse_network(*args: Any, **kwargs: Any) -> Any:
    raise RealNetworkError(f"urlfetch test reached for the real network: {args!r} {kwargs!r}")


def response(
    status: int = 200,
    body: bytes = b"",
    headers: dict[str, str] | None = None,
    *,
    content_type: str | None = "text/html; charset=utf-8",
    length: bool = True,
) -> bytes:
    """One HTTP/1.1 answer as bytes."""
    lines = [f"HTTP/1.1 {status} Reason"]
    if content_type:
        lines.append(f"Content-Type: {content_type}")
    if length:
        lines.append(f"Content-Length: {len(body)}")
    for name, value in (headers or {}).items():
        lines.append(f"{name}: {value}")
    return ("\r\n".join(lines) + "\r\n\r\n").encode("latin-1") + body


def redirect(location: str, status: int = 302) -> bytes:
    return response(status, b"", {"Location": location}, content_type=None)


def image_bytes(fmt: str) -> bytes:
    """A real 8x8 picture in `fmt`, for the decode the fetched photo goes through."""
    buffer = io.BytesIO()
    Image.new("RGB", (8, 8), (200, 40, 40)).save(buffer, format=fmt)
    return buffer.getvalue()


def page(html: str, *, charset: str = "utf-8") -> bytes:
    body = html.encode(charset)
    return response(200, body, content_type=f"text/html; charset={charset}")


class FakeConn:
    """A connected socket, as far as the fetcher uses one."""

    def __init__(self, web: FakeWeb, address: tuple[str, int]):
        self.web = web
        self.address = address
        self.sent = bytearray()
        self.timeouts: list[float | None] = []
        self.replies: list[Any] | None = None
        self.closed = False

    def settimeout(self, value: float | None) -> None:
        self.timeouts.append(value)

    def sendall(self, data: bytes) -> None:
        self.sent += data

    def request(self) -> tuple[str, str]:
        """(Host header, request target) of what the fetcher sent."""
        head = bytes(self.sent).split(b"\r\n\r\n", 1)[0].decode("ascii")
        lines = head.split("\r\n")
        target = lines[0].split(" ")[1]
        host = next(line.split(":", 1)[1].strip() for line in lines if line.startswith("Host:"))
        return host, target

    def recv(self, size: int) -> bytes:
        if self.web.on_recv is not None:
            self.web.on_recv(self)
        if self.replies is None:
            self.replies = list(self.web.routes.get(self.request(), [response(404)]))
        if not self.replies:
            return b""
        item = self.replies.pop(0)
        if isinstance(item, BaseException):
            raise item
        if len(item) > size:
            self.replies.insert(0, item[size:])
            item = item[:size]
        return item

    def close(self) -> None:
        self.closed = True


class FakeWeb:
    """Names → addresses, (Host, path) → the bytes the server sends back."""

    def __init__(self, monkeypatch: Any, net: Any = socket):
        self.dns: dict[str, list[str] | Callable[[], list[str]]] = {}
        self.routes: dict[tuple[str, str], list[Any]] = {}
        self.lookups: list[str] = []
        self.connects: list[tuple[str, int]] = []
        self.conns: list[FakeConn] = []
        self.tls: list[str] = []
        self.on_recv: Callable[[FakeConn], None] | None = None
        monkeypatch.setattr(net, "getaddrinfo", self._getaddrinfo)
        monkeypatch.setattr(net, "create_connection", self._create_connection)

    def host(self, name: str, *addresses: str) -> None:
        self.dns[name] = list(addresses) or [PUBLIC_V4]

    def serve(self, host: str, path: str, *replies: Any) -> None:
        self.routes[(host, path)] = list(replies)

    def _getaddrinfo(self, host: str, port: int, *args: Any, **kwargs: Any) -> list[tuple]:
        self.lookups.append(host)
        answer = self.dns.get(host)
        if answer is None:
            raise socket.gaierror(socket.EAI_NONAME, "Name or service not known")
        addresses = answer() if callable(answer) else answer
        infos: list[tuple] = []
        for ip in addresses:
            if ":" in ip:
                infos.append((socket.AF_INET6, socket.SOCK_STREAM, 6, "", (ip, port, 0, 0)))
            else:
                infos.append((socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port)))
        return infos

    def _create_connection(self, address: tuple[str, int], *args: Any, **kwargs: Any) -> FakeConn:
        self.connects.append(address)
        conn = FakeConn(self, address)
        self.conns.append(conn)
        return conn

    def wrap_tls(self, sock: FakeConn, host: str) -> FakeConn:
        """Stands in for `urlfetch._wrap_tls`: records the SNI name, adds no TLS."""
        self.tls.append(host)
        return sock
