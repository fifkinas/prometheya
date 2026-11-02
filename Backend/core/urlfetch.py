"""Reading a shop's product page for «Ж-4d», behind a guard against SSRF.

The storekeeper pastes a link to the thing he is booking in, and the
create-material form fills its name and photo from that page. That is the whole
feature. Everything else in this module is about what the SERVER is made to
fetch on a person's word — server-side request forgery. To a naive fetcher
`http://169.254.169.254/` (a cloud's metadata service), `http://127.0.0.1:6379/`
(our own Redis) and `http://192.168.0.1/` (the plant's router) are pages like
any other, and the answer goes back to whoever pasted the link.

The guard runs on the first URL and again on every redirect, in this order:

1. the scheme is http or https and there is a host (`BadUrlError`); the port is one
   a shop serves pages on (`RefusedError`);
2. `socket.getaddrinfo` resolves the host and EVERY address is checked:
   loopback, private, link-local (169.254.169.254 among them), unique-local,
   site-local, unspecified, multicast, reserved, shared (100.64/10), and the
   IPv4 inside an IPv4-mapped, NAT64, 6to4 or Teredo address. Any one of them
   refuses the whole name (`RefusedError`): a name that answers one public and one
   private address is exactly the name a rebinding attack registers. An address
   typed into the link is checked as typed, with no lookup at all;
3. the connection goes to the address that was checked, never to the name
   again — a second lookup is a second answer (DNS rebinding) — and `Host` and
   the TLS SNI carry the name, so the certificate is verified against the name;
4. at most three redirects, each through 1–3 again; a redirect keeps its
   scheme or upgrades http to https, and anything else is refused;
5. one deadline of ten seconds for everything after the lookup — connect, TLS,
   headers, body — checked before every receive, so a server that sends one
   byte every nine seconds is cut off at ten rather than never. The lookup
   itself cannot be given a timeout by the standard library; the route waits
   for this whole call with its own bound;
6. the bytes are counted as they arrive and the read stops one past the cap
   (1 MiB for a page, 5 MiB for an image). Content-Length only refuses early,
   it is never what decides that a body is small;
7. the Content-Type is HTML for a page and an image for an image.

What is read from a page: `<title>`, `og:title`, `og:description`, `og:image`
and `meta name="description"`, by the standard library's `html.parser`, which
runs nothing. What is never read: prices (decided against, «У-2c»), scripts,
anything a page builds in the browser.

HTTP/1.1 is spoken by hand rather than through `http.client`, because
`http.client` reads the status line and the headers with blocking `readline`
calls that a per-receive timeout cannot bound in total — a slow server could
hold a worker thread for minutes inside one header. Here every receive goes
through `_recv`, which knows the deadline.

Synchronous on purpose: the callers run it through `asyncio.to_thread`
(invariant 21). The standard library only.
"""

from __future__ import annotations

import codecs
import ipaddress
import re
import socket
import ssl
import time
import zlib
from collections.abc import Callable
from dataclasses import dataclass
from html.parser import HTMLParser
from urllib.parse import quote, urljoin, urlsplit

PAGE_MAX_BYTES = 1024 * 1024
IMAGE_MAX_BYTES = 5 * 1024 * 1024
DEADLINE_SECONDS = 10.0
MAX_REDIRECTS = 3
MAX_URL_LENGTH = 2048
# What a page's fields are cut to. Bounds on the answer, not on the page: the
# form shows the title in a 120-character field and the description as a note.
TITLE_MAX_CHARS = 300
DESCRIPTION_MAX_CHARS = 1000

_HEADER_MAX_BYTES = 64 * 1024
_RECV_BYTES = 64 * 1024
# `Connection: close` is asked for, and a server that keeps the socket open
# anyway is given this long after the body is complete before it is closed on.
_CLOSE_GRACE_SECONDS = 1.0
_DEFAULT_PORTS = {"http": 80, "https": 443}
# A shop's product page is on 80 or 443; the two alternates are the only others
# seen in the wild for a storefront. Anything else is a service, not a page.
_PORTS = frozenset({80, 443, 8080, 8443})
_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})
_PAGE_TYPES = frozenset({"text/html", "application/xhtml+xml"})
_USER_AGENT = "Mozilla/5.0 (compatible; PrometheyaERP/1.0)"
_PAGE_ACCEPT = "text/html,application/xhtml+xml"
_IMAGE_ACCEPT = "image/webp,image/png,image/jpeg;q=0.9,image/*;q=0.5"

# Everything `quote` may leave as it is in a path or a query: the reserved
# characters keep their meaning and an existing `%XX` stays one escape.
_PATH_SAFE = "/%:@!$&'()*+,;=-._~"
_QUERY_SAFE = "/%:@!$&'()*+,;=-._~?"
_HOSTNAME = re.compile(r"[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*")
_STATUS_LINE = re.compile(r"HTTP/\d(?:\.\d)?\s+(\d{3})(?:\s.*)?")
_HEAD_END = re.compile(rb"\r?\n\r?\n")
# One `\s*` around the optional quote: two of them backtrack in O(N²) on a
# remote server's `charset=` + N spaces, on the one worker the plant has (F6).
_CHARSET_PARAM = re.compile(r"""charset\s*=\s*["']?([A-Za-z0-9_.:-]+)""", re.IGNORECASE)
_META_CHARSET = re.compile(rb"""<meta[^>]+charset\s*=\s*["']?([A-Za-z0-9_.:-]+)""", re.IGNORECASE)
# No Content-Type a real server sends comes near either; the regex above runs on
# a value this short, and a head with a longer line is refused outright.
_CONTENT_TYPE_MAX_CHARS = 256
_HEADER_LINE_MAX_BYTES = 8 * 1024
_NAT64 = ipaddress.ip_network("64:ff9b::/96")
# The charsets a page may name, as `codecs.lookup` spells them. A name from the
# shop's header or `<meta>` reaches `bytes.decode` only through this list:
# Python's codec registry also holds `punycode` (quadratic — a megabyte takes
# half a minute, long after the deadline, in a thread `wait_for` cannot stop),
# `zlib`, `base64` and the like, and a hostile page may name any of them.
# Everything else is read as UTF-8 with replacement characters.
_PAGE_CHARSETS = frozenset(
    codecs.lookup(name).name
    for name in (
        "utf-8",
        "utf-16",
        "windows-1251",
        "cp1252",
        "koi8-u",
        "koi8-r",
        "iso-8859-1",
        "iso-8859-5",
    )
)
# A chunk-size line longer than this is not a size line. Without the bound a
# server that never sends the line's end would have it re-scanned on every
# receive.
_CHUNK_LINE_MAX_BYTES = 4096

# The clock every deadline reads; a test replaces it to make time pass.
_clock = time.monotonic

_tls_context: ssl.SSLContext | None = None


# --- refusals -------------------------------------------------------------


class UrlFetchError(Exception):
    """Every refusal of this module. The route turns each class into one sentence.

    The arguments are English and for the log only; nothing in them reaches
    the person, who is told the class and never the reason inside it.
    """


class BadUrlError(UrlFetchError):
    """Not an http or https link with a host in it."""


class RefusedError(UrlFetchError):
    """The address may not be fetched.

    One class for every reason — a private address, a metadata address, a
    port, a redirect to another scheme — on purpose: a person who may paste a
    link must not be able to map the plant's network by reading which refusal
    came back.
    """


class FetchTimeoutError(UrlFetchError):
    """The deadline passed before the answer was complete."""


class TooLargeError(UrlFetchError):
    """More bytes than the cap, whatever Content-Length claimed."""


class WrongTypeError(UrlFetchError):
    """The answer is not the kind of thing that was asked for."""


class BadStatusError(UrlFetchError):
    """The site answered, with a status that is not a page."""

    def __init__(self, status: int):
        super().__init__(f"HTTP {status}")
        self.status = status


class TooManyRedirectsError(UrlFetchError):
    """A fourth redirect."""


class UnreachableError(UrlFetchError):
    """No such host, or no connection to it."""


class LookupFailedError(UnreachableError):
    """The name did not resolve to any address.

    Its own class because of who it must look like: a caller answers it
    exactly as it answers `RefusedError`. «This name does not exist» and
    «this name exists and points inside» told apart would let anybody who may
    paste a link map our own network's names one guess at a time.
    """


class BadResponseError(UrlFetchError):
    """Bytes that are not an HTTP answer this module can read."""


# --- what comes back -------------------------------------------------------


@dataclass(frozen=True)
class PageInfo:
    """What the form is filled from. Empty strings, never None: an empty field
    is the screen's ordinary state, and one way of saying «nothing» is enough."""

    title: str
    description: str
    image_url: str
    source: str


@dataclass(frozen=True)
class _Target:
    scheme: str
    host: str
    port: int
    request_path: str

    @property
    def host_header(self) -> str:
        host = f"[{self.host}]" if ":" in self.host else self.host
        if self.port == _DEFAULT_PORTS[self.scheme]:
            return host
        return f"{host}:{self.port}"


@dataclass(frozen=True)
class _Fetched:
    url: str
    host: str
    media_type: str
    charset: str
    body: bytes


# --- the address check -----------------------------------------------------


def address_refused(text: str) -> bool:
    """True when the server must not connect to this address.

    Every flag `ipaddress` has is asked, and `is_global` as well, because the
    flags moved between Python versions (3.12.4 and 3.13 rewrote `is_private`)
    and the image and a developer's machine do not run the same one. An
    address that does not parse is refused: an answer we cannot classify is
    not an answer we connect to.
    """
    try:
        address = ipaddress.ip_address(text.split("%", 1)[0])
    except ValueError:
        return True
    return _refused(address)


def _refused(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(address, ipaddress.IPv6Address):
        # `::ffff:127.0.0.1` IS 127.0.0.1 to a dual-stack socket, so it is
        # judged as that address and nothing else — the IPv6 flags of the
        # mapped range differ between Python versions.
        if address.ipv4_mapped is not None:
            return _refused(address.ipv4_mapped)
        embedded = _embedded_ipv4(address)
        if embedded is not None and _refused(embedded):
            return True
        if address.is_site_local:
            return True
    return (
        address.is_loopback
        or address.is_private
        or address.is_link_local
        or address.is_multicast
        or address.is_reserved
        or address.is_unspecified
        or not address.is_global
    )


def _embedded_ipv4(address: ipaddress.IPv6Address) -> ipaddress.IPv4Address | None:
    """The IPv4 a translating range would deliver this address to."""
    if address in _NAT64:
        return ipaddress.IPv4Address(int(address) & 0xFFFFFFFF)
    if address.sixtofour is not None:
        return address.sixtofour
    if address.teredo is not None:
        return address.teredo[1]
    return None


# --- the URL ---------------------------------------------------------------


def _ascii_host(hostname: str) -> str:
    """The host as it goes on the wire: an IP literal, or IDNA for a name."""
    try:
        ipaddress.ip_address(hostname.split("%", 1)[0])
    except ValueError:
        pass
    else:
        return hostname
    try:
        ascii_host = hostname.encode("idna").decode("ascii").rstrip(".")
    except UnicodeError as exc:
        raise BadUrlError(f"host {hostname!r}") from exc
    if not _HOSTNAME.fullmatch(ascii_host):
        raise BadUrlError(f"host {hostname!r}")
    return ascii_host.lower()


def _target(url: str) -> _Target:
    """Step 1 of the guard: what may be asked for at all."""
    if len(url) > MAX_URL_LENGTH:
        raise BadUrlError("too long")
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError as exc:
        raise BadUrlError(str(exc)) from exc
    scheme = parts.scheme.lower()
    if scheme not in _DEFAULT_PORTS or not parts.hostname:
        raise BadUrlError(f"scheme {scheme!r}")
    host = _ascii_host(parts.hostname)
    port = _DEFAULT_PORTS[scheme] if port is None else port
    if port not in _PORTS:
        raise RefusedError(f"port {port}")
    # Percent-encoded here, so a Cyrillic path and a pasted space travel as
    # escapes, and a CR or LF can never end the request line early.
    path = quote(parts.path or "/", safe=_PATH_SAFE)
    if parts.query:
        path = f"{path}?{quote(parts.query, safe=_QUERY_SAFE)}"
    return _Target(scheme=scheme, host=host, port=port, request_path=path)


def _redirect_target(previous: _Target, url: str) -> _Target:
    """A redirect's target, through the same step 1, and only up or sideways."""
    try:
        target = _target(url)
    except BadUrlError as exc:
        raise RefusedError(f"redirect to {url!r}") from exc
    upgrade = previous.scheme == "http" and target.scheme == "https"
    if target.scheme != previous.scheme and not upgrade:
        raise RefusedError(f"redirect {previous.scheme} -> {target.scheme}")
    return target


def _resolve(target: _Target) -> list[str]:
    """Step 2: every address the name answers, each one allowed, or a refusal."""
    try:
        literal = ipaddress.ip_address(target.host.split("%", 1)[0])
    except ValueError:
        literal = None
    if literal is not None:
        # An address typed into the link is checked as typed, with no lookup
        # to ask. A zone id is dropped: every scoped address is link-local,
        # and those are refused anyway.
        if address_refused(str(literal)):
            raise RefusedError(f"literal {literal}")
        return [str(literal)]
    try:
        infos = socket.getaddrinfo(target.host, target.port, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError) as exc:
        raise LookupFailedError(f"lookup {target.host}: {exc}") from exc
    addresses: list[str] = []
    for family, _type, _proto, _canonical, sockaddr in infos:
        if family not in (socket.AF_INET, socket.AF_INET6):
            raise RefusedError(f"{target.host}: address family {family}")
        ip = str(sockaddr[0])
        if address_refused(ip):
            raise RefusedError(f"{target.host} -> {ip}")
        if ip not in addresses:
            addresses.append(ip)
    if not addresses:
        raise LookupFailedError(f"lookup {target.host}: no address")
    return addresses


# --- the wire --------------------------------------------------------------


def _remaining(deadline: float) -> float:
    left = deadline - _clock()
    if left <= 0:
        raise FetchTimeoutError("deadline")
    return left


def _tls() -> ssl.SSLContext:
    # One context, built on first use: loading the CA store is not free.
    global _tls_context
    if _tls_context is None:
        _tls_context = ssl.create_default_context()
    return _tls_context


def _wrap_tls(sock: socket.socket, host: str) -> socket.socket:
    """TLS over the connection to the checked address, verified against the NAME."""
    return _tls().wrap_socket(sock, server_hostname=host)


def _close(sock: socket.socket) -> None:
    try:
        sock.close()
    except OSError:
        return


def _open(target: _Target, addresses: list[str], deadline: float) -> socket.socket:
    """Step 3: a connection to one of the checked addresses — never the name."""
    timed_out = False
    sock: socket.socket | None = None
    for ip in addresses:
        try:
            sock = socket.create_connection((ip, target.port), timeout=_remaining(deadline))
            break
        except TimeoutError:
            timed_out = True
        except OSError:
            continue
    if sock is None:
        if timed_out:
            raise FetchTimeoutError(f"connect {target.host}")
        raise UnreachableError(f"connect {target.host}")
    if target.scheme != "https":
        return sock
    try:
        sock.settimeout(_remaining(deadline))
        return _wrap_tls(sock, target.host)
    except TimeoutError as exc:
        _close(sock)
        raise FetchTimeoutError(f"tls {target.host}") from exc
    except OSError as exc:
        _close(sock)
        raise UnreachableError(f"tls {target.host}: {exc}") from exc
    except FetchTimeoutError:
        _close(sock)
        raise


def _request(target: _Target, accept: str) -> bytes:
    lines = (
        f"GET {target.request_path} HTTP/1.1",
        f"Host: {target.host_header}",
        f"User-Agent: {_USER_AGENT}",
        f"Accept: {accept}",
        "Accept-Language: uk,en;q=0.5",
        # Asked for so the cap counts the bytes the page is made of; a server
        # that compresses anyway is inflated with the same cap (`_inflate`).
        "Accept-Encoding: identity",
        "Connection: close",
    )
    return ("\r\n".join(lines) + "\r\n\r\n").encode("ascii")


def _send(sock: socket.socket, data: bytes, deadline: float) -> None:
    sock.settimeout(_remaining(deadline))
    try:
        sock.sendall(data)
    except TimeoutError as exc:
        raise FetchTimeoutError("send") from exc
    except OSError as exc:
        raise UnreachableError(f"send: {exc}") from exc


def _recv(sock: socket.socket, deadline: float, wait: float | None = None) -> bytes:
    """One receive, never past the deadline (step 5)."""
    left = _remaining(deadline)
    sock.settimeout(left if wait is None else min(wait, left))
    try:
        return sock.recv(_RECV_BYTES)
    except TimeoutError as exc:
        raise FetchTimeoutError("recv") from exc
    except OSError as exc:
        raise UnreachableError(f"recv: {exc}") from exc


def _parse_head(head: bytes) -> tuple[int, dict[str, str]]:
    lines = head.decode("latin-1").split("\n")
    match = _STATUS_LINE.fullmatch(lines[0].rstrip("\r"))
    if match is None:
        raise BadResponseError("status line")
    headers: dict[str, str] = {}
    for raw in lines[1:]:
        # latin-1: one character is one byte of what the server sent.
        if len(raw) > _HEADER_LINE_MAX_BYTES:
            raise BadResponseError("header line too long")
        line = raw.rstrip("\r")
        # A folded continuation line is dropped: none of the four headers read
        # here is ever folded by a real server.
        if not line or line[0] in " \t":
            continue
        name, colon, value = line.partition(":")
        if colon:
            headers.setdefault(name.strip().lower(), value.strip())
    return int(match.group(1)), headers


def _read_head(sock: socket.socket, deadline: float) -> tuple[int, dict[str, str], bytes]:
    """The status and headers, and whatever of the body arrived with them."""
    buffer = b""
    while True:
        end = _HEAD_END.search(buffer)
        if end is not None:
            status, headers = _parse_head(buffer[: end.start()])
            buffer = buffer[end.end() :]
            # An interim answer (103 Early Hints, 100 Continue) is followed by
            # the real one on the same connection.
            if 100 <= status < 200 and status != 101:
                continue
            return status, headers, buffer
        if len(buffer) > _HEADER_MAX_BYTES:
            raise BadResponseError("headers too long")
        chunk = _recv(sock, deadline)
        if not chunk:
            raise BadResponseError("closed before the headers")
        buffer += chunk


class _Dechunker:
    """A chunked body parsed as it arrives, each byte once.

    `feed` is handed the whole raw stream so far and starts where it stopped:
    parsing it all again after every receive was quadratic, and a server
    sending one-byte chunks kept the worker busy until the deadline.
    """

    def __init__(self) -> None:
        self.body = bytearray()
        self.complete = False
        self._position = 0  # the next byte of the raw stream not yet parsed
        self._owed = 0  # data bytes the current chunk still owes
        self._crlf = False  # the CRLF after a chunk's data is still owed

    def feed(self, raw: bytes | bytearray) -> bool:
        """Parse what of `raw` is new; True once the last chunk has arrived."""
        while not self.complete:
            if self._owed:
                take = min(self._owed, len(raw) - self._position)
                if take <= 0:
                    return False
                self.body += raw[self._position : self._position + take]
                self._position += take
                self._owed -= take
                if self._owed:
                    return False
                self._crlf = True
            if self._crlf:
                if len(raw) - self._position < 2:
                    return False
                self._position += 2
                self._crlf = False
            line_end = raw.find(b"\r\n", self._position, self._position + _CHUNK_LINE_MAX_BYTES)
            if line_end < 0:
                if len(raw) - self._position >= _CHUNK_LINE_MAX_BYTES:
                    raise BadResponseError("chunk size line")
                return False
            size_text = bytes(raw[self._position : line_end]).split(b";", 1)[0].strip()
            try:
                size = int(size_text, 16)
            except ValueError:
                raise BadResponseError("chunk size") from None
            if size < 0:
                raise BadResponseError("chunk size")
            self._position = line_end + 2
            if size == 0:
                self.complete = True
            else:
                self._owed = size
        return True


def _inflate(body: bytes, encoding: str, cap: int) -> bytes:
    """A compressed body inflated with the cap applied to what comes OUT of it."""
    if encoding in ("", "identity"):
        return body
    if encoding not in ("gzip", "x-gzip", "deflate"):
        raise BadResponseError(f"content-encoding {encoding}")
    # 47 reads a gzip or a zlib header; a bare deflate stream is the fallback
    # some servers send for «deflate».
    for wbits in (47, -15):
        inflater = zlib.decompressobj(wbits)
        try:
            out = inflater.decompress(body, cap + 1)
        except zlib.error:
            continue
        if len(out) > cap or inflater.unconsumed_tail:
            raise TooLargeError(f"inflated past {cap}")
        return out
    raise BadResponseError("compressed body")


def _read_body(
    sock: socket.socket, start: bytes, headers: dict[str, str], cap: int, deadline: float
) -> bytes:
    """Step 6: the body, counted as it arrives, refused one byte past the cap."""
    chunked = "chunked" in headers.get("transfer-encoding", "").lower()
    length: int | None = None
    if not chunked and "content-length" in headers:
        try:
            length = int(headers["content-length"])
        except ValueError:
            raise BadResponseError("content-length") from None
        if length < 0:
            raise BadResponseError("content-length")
        if length > cap:
            raise TooLargeError(f"content-length {length}")
    # The chunk-size lines are framing, not body; they get the header budget.
    raw_cap = cap + (_HEADER_MAX_BYTES if chunked else 0)
    data = bytearray(start)
    dechunker = _Dechunker() if chunked else None
    while True:
        if len(data) > raw_cap:
            raise TooLargeError(f"past {cap}")
        if dechunker is not None:
            complete = dechunker.feed(data)
        else:
            complete = length is not None and len(data) >= length
        # Complete by the framing is not the end of reading: a server that
        # declared 500 bytes and keeps sending is a server whose Content-Length
        # lies, and it is still refused at the cap. Only silence or the close
        # ends a complete body.
        try:
            chunk = _recv(sock, deadline, _CLOSE_GRACE_SECONDS if complete else None)
        except FetchTimeoutError:
            if complete:
                break
            raise
        if not chunk:
            break
        data += chunk
    if dechunker is not None:
        dechunker.feed(data)
        body = bytes(dechunker.body)
    elif length is not None:
        body = bytes(data[:length])
    else:
        body = bytes(data)
    if len(body) > cap:
        raise TooLargeError(f"past {cap}")
    return _inflate(body, headers.get("content-encoding", "").strip().lower(), cap)


def _location(headers: dict[str, str]) -> str:
    """The redirect's target. Headers are read as latin-1; a server that put
    UTF-8 letters in it unescaped meant UTF-8, and `_target` escapes them."""
    location = headers.get("location", "")
    try:
        return location.encode("latin-1").decode("utf-8")
    except UnicodeError:
        return location


def _media_type(headers: dict[str, str]) -> tuple[str, str]:
    value = headers.get("content-type", "")[:_CONTENT_TYPE_MAX_CHARS]
    media, _semicolon, params = value.partition(";")
    charset = _CHARSET_PARAM.search(params)
    return media.strip().lower(), charset.group(1) if charset else ""


def _fetch(
    url: str,
    *,
    accept: str,
    cap: int,
    wanted: Callable[[str], bool],
    deadline_seconds: float,
) -> _Fetched:
    """The guard and the request, hop by hop, until a body or a refusal."""
    deadline = _clock() + deadline_seconds
    current = url.strip()
    target = _target(current)
    for hop in range(MAX_REDIRECTS + 1):
        addresses = _resolve(target)
        sock = _open(target, addresses, deadline)
        try:
            _send(sock, _request(target, accept), deadline)
            status, headers, start = _read_head(sock, deadline)
            location = _location(headers)
            if status in _REDIRECT_STATUSES and location:
                if hop == MAX_REDIRECTS:
                    raise TooManyRedirectsError(f"more than {MAX_REDIRECTS}")
                current = urljoin(current, location)
                target = _redirect_target(target, current)
                continue
            if not 200 <= status < 300:
                raise BadStatusError(status)
            media_type, charset = _media_type(headers)
            if not wanted(media_type):
                raise WrongTypeError(media_type or "no content-type")
            body = _read_body(sock, start, headers, cap, deadline)
            return _Fetched(
                url=current, host=target.host, media_type=media_type, charset=charset, body=body
            )
        finally:
            _close(sock)
    raise TooManyRedirectsError(f"more than {MAX_REDIRECTS}")


# --- the page --------------------------------------------------------------


class _HeadParser(HTMLParser):
    """Collects the page's title and the four meta fields; runs nothing."""

    _WANTED = frozenset({"og:title", "og:description", "og:image", "description"})

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title_parts: list[str] = []
        self.meta: dict[str, str] = {}
        self._in_title = False
        self._title_done = False
        # An inline SVG icon has a <title> of its own, and it is not the page's.
        self._svg_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "svg":
            self._svg_depth += 1
        elif tag == "title" and not self._title_done and self._svg_depth == 0:
            self._in_title = True
        elif tag == "meta":
            values = {name.lower(): value or "" for name, value in attrs}
            # `property` is the Open Graph spelling; `name="og:title"` is a
            # common mistake that means the same thing.
            key = (values.get("property") or values.get("name") or "").strip().lower()
            content = values.get("content", "").strip()
            if key in self._WANTED and content and key not in self.meta:
                self.meta[key] = content

    def handle_endtag(self, tag: str) -> None:
        if tag == "svg" and self._svg_depth:
            self._svg_depth -= 1
        elif tag == "title" and self._in_title:
            self._in_title = False
            self._title_done = True

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title_parts.append(data)


def _clean(text: str, limit: int) -> str:
    return " ".join(text.split())[:limit].rstrip()


def _absolute_image(base_url: str, value: str) -> str:
    """og:image against the page's final URL; http or https or nothing."""
    if not value:
        return ""
    url = urljoin(base_url, value.strip())
    parts = urlsplit(url)
    if parts.scheme.lower() not in _DEFAULT_PORTS or not parts.netloc:
        return ""
    if len(url) > MAX_URL_LENGTH:
        return ""
    return url


def _display_host(host: str) -> str:
    """`xn--…` back to the letters a person typed, when it decodes."""
    try:
        return host.encode("ascii").decode("idna")
    except UnicodeError:
        return host


def parse_page(html: str, *, base_url: str, source: str) -> PageInfo:
    """The four fields of a page, as text. Public for the fixture tests."""
    parser = _HeadParser()
    try:
        parser.feed(html)
        parser.close()
    except (AssertionError, ValueError, IndexError):
        # What older `html.parser`s raised on a malformed marked section; the
        # fields collected before it are still the page's.
        pass
    meta = parser.meta
    title = meta.get("og:title") or "".join(parser.title_parts)
    description = meta.get("og:description") or meta.get("description", "")
    return PageInfo(
        title=_clean(title, TITLE_MAX_CHARS),
        description=_clean(description, DESCRIPTION_MAX_CHARS),
        image_url=_absolute_image(base_url, meta.get("og:image", "")),
        source=_display_host(source),
    )


def _page_codec(name: str) -> str | None:
    """A declared charset as the codec to decode with, or None when it is not
    one a page is written in (`_PAGE_CHARSETS`)."""
    try:
        codec = codecs.lookup(name.strip()).name
    except LookupError:
        return None
    return codec if codec in _PAGE_CHARSETS else None


def _decode_text(body: bytes, charset: str) -> str:
    """The page as text: the BOM, the header's charset, the page's meta, UTF-8.

    A declared charset is used only when it is on the allowlist; anything
    else falls through to the next candidate and, at the end, to UTF-8.
    """
    if body.startswith(codecs.BOM_UTF8):
        return body[len(codecs.BOM_UTF8) :].decode("utf-8", "replace")
    sniffed = _META_CHARSET.search(body[:4096])
    candidates = (charset, sniffed.group(1).decode("ascii") if sniffed else "")
    for candidate in candidates:
        codec = _page_codec(candidate) if candidate else None
        if codec is None:
            continue
        try:
            return body.decode(codec, "replace")
        except UnicodeError:
            continue
    return body.decode("utf-8", "replace")


def _is_page(media_type: str) -> bool:
    return media_type in _PAGE_TYPES


def _is_image(media_type: str) -> bool:
    return media_type.startswith("image/")


def fetch_page_info(url: str, *, deadline_seconds: float = DEADLINE_SECONDS) -> PageInfo:
    """A product page's title, description, picture and site — or a refusal."""
    page = _fetch(
        url,
        accept=_PAGE_ACCEPT,
        cap=PAGE_MAX_BYTES,
        wanted=_is_page,
        deadline_seconds=deadline_seconds,
    )
    return parse_page(_decode_text(page.body, page.charset), base_url=page.url, source=page.host)


def fetch_image(
    url: str, max_bytes: int = IMAGE_MAX_BYTES, *, deadline_seconds: float = DEADLINE_SECONDS
) -> bytes:
    """An image's bytes through the same guard. Decoding them is the caller's —
    `photo_service._decode`, which opens JPEG, PNG and WebP and nothing else."""
    image = _fetch(
        url,
        accept=_IMAGE_ACCEPT,
        cap=max_bytes,
        wanted=_is_image,
        deadline_seconds=deadline_seconds,
    )
    return image.body
