"""«Ж-4d»: the guard in `core/urlfetch.py`, proven without the network.

A storekeeper's pasted link makes the SERVER fetch something, which is the
whole shape of server-side request forgery: a link to the cloud's metadata
address, to our own Redis on loopback, to the plant's router on 192.168.0.x
is, to a fetcher with no guard, a page like any other — and its answer goes
back to whoever pasted it. These tests pin each step of the guard on a pretend
internet (`urlfetch_fakes.py`):

* every refused address class, before any connection is made;
* the connection goes to the address that was checked, not to a second lookup
  of the name (DNS rebinding), with `Host` and SNI carrying the name;
* redirects: at most three, each re-checked, the scheme only kept or upgraded;
* the 1 MiB cap counted on the bytes, whatever Content-Length says;
* the ten-second deadline, including a server that drips one byte at a time;
* the content type, the status, and what is read from a page — never a price,
  never a script.

The autouse guard below makes the two real calls raise: a test that forgot to
install the fake fails instead of reaching the internet.
"""

from __future__ import annotations

import gzip
import socket
import time
from pathlib import Path
from urllib.parse import unquote

import pytest
from urlfetch_fakes import (
    PUBLIC_V4,
    PUBLIC_V6,
    FakeWeb,
    RealNetworkError,
    image_bytes,
    page,
    redirect,
    refuse_network,
    response,
)

from core import urlfetch
from core.errors import ValidationError
from services import catalog_media_service

FIXTURES = Path(__file__).parent / "fixtures" / "urlfetch"


@pytest.fixture(autouse=True)
def no_real_network(monkeypatch):
    """Any real lookup or connection from this file is a failing test."""
    monkeypatch.setattr(socket, "getaddrinfo", refuse_network)
    monkeypatch.setattr(socket, "create_connection", refuse_network)
    monkeypatch.setattr(socket.socket, "connect", refuse_network)
    monkeypatch.setattr(socket.socket, "connect_ex", refuse_network)


@pytest.fixture
def web(monkeypatch) -> FakeWeb:
    fake = FakeWeb(monkeypatch)
    monkeypatch.setattr(urlfetch, "_wrap_tls", fake.wrap_tls)
    return fake


class Clock:
    """`urlfetch._clock`, moved by hand."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def fixture_html(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


# --- the guard itself --------------------------------------------------------


def test_the_guard_reaches_for_nothing_real():
    """The autouse fixture is the precondition of every test below."""
    with pytest.raises(RealNetworkError):
        socket.getaddrinfo("example.com", 80)
    with pytest.raises(RealNetworkError):
        socket.create_connection(("93.184.216.34", 80))


REFUSED = [
    "127.0.0.1",
    "10.1.2.3",
    "172.16.0.1",
    "192.168.0.109",
    "169.254.169.254",
    "::1",
    "fe80::1",
    "fc00::1",
    "::ffff:127.0.0.1",
    "0.0.0.0",  # noqa: S104 — an address under test, not a bind
]


@pytest.mark.parametrize("address", REFUSED)
def test_every_refused_address_class_is_refused_before_a_connection(web, address):
    web.host("shop.example", address)

    with pytest.raises(urlfetch.RefusedError):
        urlfetch.fetch_page_info("http://shop.example/product/1")

    assert web.connects == []


@pytest.mark.parametrize("address", REFUSED)
def test_an_address_typed_into_the_link_is_refused_without_a_lookup(web, address):
    host = f"[{address}]" if ":" in address else address

    with pytest.raises(urlfetch.RefusedError):
        urlfetch.fetch_page_info(f"http://{host}/latest/meta-data/")

    assert web.lookups == []
    assert web.connects == []


def test_a_public_address_typed_into_the_link_is_fetched_from_itself(web):
    web.serve(PUBLIC_V4, "/p", page("<title>Товар</title>"))

    info = urlfetch.fetch_page_info(f"http://{PUBLIC_V4}/p")

    assert info.title == "Товар"
    assert web.lookups == []
    assert web.connects == [(PUBLIC_V4, 80)]


@pytest.mark.parametrize("address", REFUSED)
def test_address_refused_names_each_class(address):
    assert urlfetch.address_refused(address)


@pytest.mark.parametrize(
    "address",
    [
        "100.100.100.200",  # shared space, a cloud's metadata on some providers
        "224.0.0.1",  # multicast
        "fec0::1",  # site-local
        "64:ff9b::7f00:1",  # NAT64 of 127.0.0.1
        "2002:7f00:1::1",  # 6to4 of 127.0.0.1
        "fd00:ec2::254",  # a cloud's IPv6 metadata address
        "not an address",
    ],
)
def test_the_less_obvious_classes_are_refused_too(address):
    assert urlfetch.address_refused(address)


@pytest.mark.parametrize("address", [PUBLIC_V4, PUBLIC_V6, "::ffff:93.184.216.34"])
def test_a_public_address_is_allowed(address):
    assert not urlfetch.address_refused(address)


def test_a_public_address_is_fetched(web):
    web.host("shop.example", PUBLIC_V4)
    web.serve("shop.example", "/product/1", page(fixture_html("og_tags.html")))

    info = urlfetch.fetch_page_info("http://shop.example/product/1")

    assert info.title == "Нікелева стрічка 0,15×8 мм, 1 кг"
    assert web.connects == [(PUBLIC_V4, 80)]


def test_one_private_answer_among_public_ones_refuses_the_name(web):
    """A name answering one public and one private address is the rebinding
    attacker's name; the fetcher must not pick the public one and carry on."""
    web.host("shop.example", PUBLIC_V4, "10.0.0.5")

    with pytest.raises(urlfetch.RefusedError):
        urlfetch.fetch_page_info("http://shop.example/")

    assert web.connects == []


@pytest.mark.parametrize(
    ("url", "resolver_answer"),
    [
        ("http://127.0.0.1/", "127.0.0.1"),
        ("http://[::1]/", "::1"),
        # What the platform resolver makes of the decimal and the octal forms;
        # the guard judges the answer, so the spelling is irrelevant.
        ("http://2130706433/", "127.0.0.1"),
        ("http://0177.0.0.1/", "127.0.0.1"),
        ("http://metadata.google.internal/computeMetadata/v1/", "169.254.169.254"),
        ("http://google.com@169.254.169.254/latest/meta-data/", "169.254.169.254"),
    ],
)
def test_every_spelling_of_an_internal_address_is_refused(web, url, resolver_answer):
    host = urlfetch._target(url).host
    web.host(host, resolver_answer)

    with pytest.raises(urlfetch.RefusedError):
        urlfetch.fetch_page_info(url)

    assert web.connects == []


def test_the_connection_goes_to_the_checked_address_not_a_second_lookup(web):
    """DNS rebinding: the first answer is public, any later one would be
    loopback. The fetcher must look up once and connect to what it checked."""
    answers = iter([[PUBLIC_V4], ["127.0.0.1"], ["127.0.0.1"]])
    web.dns["shop.example"] = lambda: next(answers)
    web.serve("shop.example", "/p", page("<title>Конектор XT60</title>"))

    info = urlfetch.fetch_page_info("http://shop.example/p")

    assert info.title == "Конектор XT60"
    assert web.lookups == ["shop.example"]
    assert web.connects == [(PUBLIC_V4, 80)]
    assert b"Host: shop.example\r\n" in web.conns[0].sent


def test_https_verifies_the_name_on_the_checked_address(web):
    web.host("shop.example", PUBLIC_V6)
    web.serve("shop.example", "/p", page("<title>Балансир 4S</title>"))

    info = urlfetch.fetch_page_info("https://shop.example/p")

    assert info.title == "Балансир 4S"
    assert web.connects == [(PUBLIC_V6, 443)]
    assert web.tls == ["shop.example"]
    assert info.source == "shop.example"


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "ftp://shop.example/catalog",
        "gopher://shop.example/",
        "javascript:alert(1)",
        "shop.example/product/1",
        "http://",
        "",
        "http://shop.example:99999/",
        "http://" + "a" * 2050 + ".example/",
    ],
)
def test_anything_but_an_http_link_is_refused_without_a_lookup(web, url):
    with pytest.raises(urlfetch.BadUrlError):
        urlfetch.fetch_page_info(url)

    assert web.lookups == []


@pytest.mark.parametrize("port", [22, 25, 5432, 6379, 6600, 8000])
def test_a_port_that_serves_no_page_is_refused_without_a_lookup(web, port):
    with pytest.raises(urlfetch.RefusedError):
        urlfetch.fetch_page_info(f"http://shop.example:{port}/")

    assert web.lookups == []


def test_the_request_line_is_escaped_and_carries_one_host(web):
    web.host("shop.example", PUBLIC_V4)

    with pytest.raises(urlfetch.BadStatusError):
        urlfetch.fetch_page_info("http://shop.example/товар з пробілом?колір=чорний")

    request = bytes(web.conns[0].sent).decode("ascii")
    method, target, version = request.split("\r\n", 1)[0].split(" ")
    assert (method, version) == ("GET", "HTTP/1.1")
    assert unquote(target) == "/товар з пробілом?колір=чорний"
    assert request.count("\r\nHost: ") == 1
    assert "Accept-Encoding: identity" in request


# --- redirects ---------------------------------------------------------------


def test_three_redirects_are_followed(web):
    for name in ("a.example", "b.example", "c.example", "d.example"):
        web.host(name, PUBLIC_V4)
    web.serve("a.example", "/", redirect("http://b.example/"))
    web.serve("b.example", "/", redirect("http://c.example/"))
    web.serve("c.example", "/", redirect("http://d.example/item"))
    web.serve("d.example", "/item", page("<title>Провід 12 AWG</title>"))

    info = urlfetch.fetch_page_info("http://a.example/")

    assert info.title == "Провід 12 AWG"
    assert info.source == "d.example"


def test_a_fourth_redirect_is_refused(web):
    for name in ("a.example", "b.example", "c.example", "d.example", "e.example"):
        web.host(name, PUBLIC_V4)
    web.serve("a.example", "/", redirect("http://b.example/"))
    web.serve("b.example", "/", redirect("http://c.example/"))
    web.serve("c.example", "/", redirect("http://d.example/"))
    web.serve("d.example", "/", redirect("http://e.example/"))
    web.serve("e.example", "/", page("<title>Ніколи не прочитано</title>"))

    with pytest.raises(urlfetch.TooManyRedirectsError):
        urlfetch.fetch_page_info("http://a.example/")

    assert "e.example" not in web.lookups
    assert len(web.connects) == 4


def test_a_redirect_whose_third_hop_resolves_private_is_refused(web):
    web.host("a.example", PUBLIC_V4)
    web.host("b.example", PUBLIC_V4)
    web.host("c.example", "192.168.0.109")
    web.serve("a.example", "/", redirect("http://b.example/"))
    web.serve("b.example", "/", redirect("http://c.example/admin"))

    with pytest.raises(urlfetch.RefusedError):
        urlfetch.fetch_page_info("http://a.example/")

    assert web.lookups == ["a.example", "b.example", "c.example"]
    assert len(web.connects) == 2


def test_a_relative_redirect_is_resolved_and_checked_again(web):
    web.host("shop.example", PUBLIC_V4)
    web.serve("shop.example", "/old", redirect("/new?id=7", status=301))
    web.serve("shop.example", "/new?id=7", page("<title>Нове місце</title>"))

    info = urlfetch.fetch_page_info("http://shop.example/old")

    assert info.title == "Нове місце"
    assert web.lookups == ["shop.example", "shop.example"]


@pytest.mark.parametrize(
    "location",
    [
        "file:///etc/passwd",
        "gopher://shop.example/",
        "ftp://shop.example/x",
        "http://shop.example/",
    ],
)
def test_a_redirect_to_another_scheme_is_refused(web, location):
    """From https: only https. `http://` there is a downgrade, the rest are not
    the web at all."""
    web.host("shop.example", PUBLIC_V4)
    web.serve("shop.example", "/p", redirect(location))

    with pytest.raises(urlfetch.RefusedError):
        urlfetch.fetch_page_info("https://shop.example/p")

    assert len(web.connects) == 1


def test_a_redirect_from_http_up_to_https_is_followed(web):
    web.host("shop.example", PUBLIC_V4)
    # The same Host and path on both schemes, so the connections answer in turn.
    replies = iter([[redirect("https://shop.example/p", status=308)], [page("<title>Так</title>")]])

    def serve_in_turn(conn):
        if conn.replies is None:
            conn.replies = next(replies)

    web.on_recv = serve_in_turn

    info = urlfetch.fetch_page_info("http://shop.example/p")

    assert info.title == "Так"
    assert web.connects == [(PUBLIC_V4, 80), (PUBLIC_V4, 443)]
    assert web.tls == ["shop.example"]


# --- size, time, type, status ------------------------------------------------


def test_a_body_past_the_cap_is_refused_whatever_content_length_says(web):
    """The server declares 500 bytes and keeps sending. The read stops one
    past the cap and does not drain the rest."""
    piece = b"<p>" + b"x" * (64 * 1024 - 3)
    head = b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nContent-Length: 500\r\n\r\n"
    web.host("shop.example", PUBLIC_V4)
    web.serve("shop.example", "/big", head, *([piece] * 24))

    with pytest.raises(urlfetch.TooLargeError):
        urlfetch.fetch_page_info("http://shop.example/big")

    left = web.conns[0].replies
    assert left, "the fetcher drained the whole stream instead of stopping at the cap"
    read = 24 - len(left)
    assert read * len(piece) <= urlfetch.PAGE_MAX_BYTES + 2 * len(piece)


def test_a_body_with_no_length_past_the_cap_is_refused(web):
    piece = b"y" * (64 * 1024)
    web.host("shop.example", PUBLIC_V4)
    web.serve(
        "shop.example",
        "/stream",
        response(200, b"", content_type="text/html", length=False),
        *([piece] * 20),
    )

    with pytest.raises(urlfetch.TooLargeError):
        urlfetch.fetch_page_info("http://shop.example/stream")


def test_a_declared_length_over_the_cap_is_refused_before_the_body(web):
    web.host("shop.example", PUBLIC_V4)
    web.serve(
        "shop.example",
        "/huge",
        b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nContent-Length: 50000000\r\n\r\n",
        b"<title>never</title>",
    )

    with pytest.raises(urlfetch.TooLargeError):
        urlfetch.fetch_page_info("http://shop.example/huge")

    assert web.conns[0].replies == [b"<title>never</title>"]


def test_a_compressed_body_is_capped_after_inflating(web):
    """`Accept-Encoding: identity` is asked for; a server that gzips anyway is
    inflated with the cap on what comes out — a 5 MB bomb in 5 KB."""
    bomb = gzip.compress(b"<p>" + b"0" * (5 * 1024 * 1024))
    web.host("shop.example", PUBLIC_V4)
    web.serve(
        "shop.example",
        "/gz",
        response(200, bomb, {"Content-Encoding": "gzip"}, content_type="text/html"),
    )

    with pytest.raises(urlfetch.TooLargeError):
        urlfetch.fetch_page_info("http://shop.example/gz")


def test_a_small_compressed_page_is_read(web):
    body = gzip.compress("<title>Стиснута сторінка</title>".encode())
    web.host("shop.example", PUBLIC_V4)
    web.serve(
        "shop.example",
        "/gz",
        response(200, body, {"Content-Encoding": "gzip"}, content_type="text/html"),
    )

    assert urlfetch.fetch_page_info("http://shop.example/gz").title == "Стиснута сторінка"


def test_a_chunked_page_is_read(web):
    html = "<title>Частинами</title>".encode()
    chunked = b"%x\r\n%s\r\n0\r\n\r\n" % (len(html), html)
    head = (
        b"HTTP/1.1 200 OK\r\nContent-Type: text/html; charset=utf-8\r\n"
        b"Transfer-Encoding: chunked\r\n\r\n"
    )
    web.host("shop.example", PUBLIC_V4)
    web.serve("shop.example", "/c", head, chunked[:5], chunked[5:])

    assert urlfetch.fetch_page_info("http://shop.example/c").title == "Частинами"


def test_many_small_chunks_are_parsed_once_each(web):
    """Thirty thousand one-byte chunks, each its own receive. Re-parsing the
    whole stream after every receive was quadratic — this took past the
    deadline; parsed incrementally it is a fraction of a second."""
    html = b"<title>" + b"x" * 30_000 + b"</title>"
    pieces = [b"1\r\n%s\r\n" % html[i : i + 1] for i in range(len(html))]
    head = (
        b"HTTP/1.1 200 OK\r\nContent-Type: text/html; charset=utf-8\r\n"
        b"Transfer-Encoding: chunked\r\n\r\n"
    )
    web.host("shop.example", PUBLIC_V4)
    web.serve("shop.example", "/drip", head, *pieces, b"0\r\n\r\n")

    started = time.perf_counter()
    info = urlfetch.fetch_page_info("http://shop.example/drip")
    elapsed = time.perf_counter() - started

    assert info.title == "x" * urlfetch.TITLE_MAX_CHARS
    assert elapsed < 5, f"{elapsed:.1f} s"


def test_the_dechunker_gives_one_body_however_the_stream_is_cut():
    body = "Нікелева стрічка, 0,15 мм".encode()
    stream = b"".join(b"%x;ext=1\r\n%s\r\n" % (len(part), part) for part in (body[:7], body[7:]))
    stream += b"0\r\n\r\n"

    whole = urlfetch._Dechunker()
    assert whole.feed(stream)

    dripped = urlfetch._Dechunker()
    seen = bytearray()
    for byte in stream:
        seen.append(byte)
        dripped.feed(seen)

    assert dripped.complete
    assert bytes(whole.body) == bytes(dripped.body) == body


def test_a_size_line_that_never_ends_is_refused():
    dechunker = urlfetch._Dechunker()
    with pytest.raises(urlfetch.BadResponseError):
        dechunker.feed(b"f" * 5000)


def test_a_complete_body_on_a_connection_kept_open_is_not_a_timeout(web):
    """`Connection: close` asked for and ignored: the body is complete by its
    length, and the silence after it ends the read, not the deadline."""
    web.host("shop.example", PUBLIC_V4)
    web.serve("shop.example", "/keep", page("<title>Тримає з'єднання</title>"), TimeoutError())

    info = urlfetch.fetch_page_info("http://shop.example/keep")

    assert info.title == "Тримає з'єднання"


def test_a_server_that_stalls_is_a_timeout(web):
    web.host("shop.example", PUBLIC_V4)
    web.serve("shop.example", "/slow", b"HTTP/1.1 200 OK\r\nContent-Ty", TimeoutError())

    with pytest.raises(urlfetch.FetchTimeoutError):
        urlfetch.fetch_page_info("http://shop.example/slow")


def test_a_server_that_drips_is_cut_at_the_deadline(web, monkeypatch):
    """One byte every three seconds: each receive is quick, the whole is not.
    A per-receive timeout alone would never fire; the deadline does."""
    clock = Clock()
    monkeypatch.setattr(urlfetch, "_clock", clock)

    def three_seconds_pass(_conn):
        clock.now += 3

    web.on_recv = three_seconds_pass
    web.host("shop.example", PUBLIC_V4)
    web.serve("shop.example", "/drip", *[bytes([c]) for c in b"HTTP/1.1 200 OK\r\n" * 50])

    with pytest.raises(urlfetch.FetchTimeoutError):
        urlfetch.fetch_page_info("http://shop.example/drip")

    conn = web.conns[0]
    received = 50 * 17 - len(conn.replies or [])
    assert received <= 4
    # Every socket timeout was the time LEFT, never a fresh ten seconds.
    assert all(t is not None and t <= urlfetch.DEADLINE_SECONDS for t in conn.timeouts)
    assert conn.timeouts[-1] < conn.timeouts[0]


@pytest.mark.parametrize(
    "content_type", ["application/pdf", "image/jpeg", "application/json", None]
)
def test_an_answer_that_is_not_a_page_is_refused(web, content_type):
    web.host("shop.example", PUBLIC_V4)
    web.serve("shop.example", "/f", response(200, b"%PDF-1.7", content_type=content_type))

    with pytest.raises(urlfetch.WrongTypeError):
        urlfetch.fetch_page_info("http://shop.example/f")


@pytest.mark.parametrize("status", [403, 404, 500, 503])
def test_an_error_status_is_named(web, status):
    web.host("shop.example", PUBLIC_V4)
    web.serve("shop.example", "/x", response(status, "<title>Помилка</title>".encode()))

    with pytest.raises(urlfetch.BadStatusError) as raised:
        urlfetch.fetch_page_info("http://shop.example/x")

    assert raised.value.status == status


def test_an_unknown_name_is_its_own_class(web):
    """A failed lookup is `LookupFailedError` — still an `UnreachableError`,
    but the class the routes answer exactly like a refused address."""
    with pytest.raises(urlfetch.LookupFailedError):
        urlfetch.fetch_page_info("http://no-such-shop.example/")

    assert issubclass(urlfetch.LookupFailedError, urlfetch.UnreachableError)
    assert not issubclass(urlfetch.LookupFailedError, urlfetch.RefusedError)


def test_a_failed_connection_to_a_public_address_is_not_a_failed_lookup(web, monkeypatch):
    def nobody_home(address, *args, **kwargs):
        web.connects.append(address)
        raise ConnectionRefusedError("refused")

    web.host("shop.example", PUBLIC_V4)
    monkeypatch.setattr(socket, "create_connection", nobody_home)

    with pytest.raises(urlfetch.UnreachableError) as raised:
        urlfetch.fetch_page_info("http://shop.example/")

    assert not isinstance(raised.value, urlfetch.LookupFailedError)
    assert web.connects == [(PUBLIC_V4, 80)]


def test_an_interim_answer_is_skipped(web):
    web.host("shop.example", PUBLIC_V4)
    web.serve(
        "shop.example",
        "/hints",
        b"HTTP/1.1 103 Early Hints\r\nLink: </a.css>; rel=preload\r\n\r\n",
        page("<title>Після підказок</title>"),
    )

    assert urlfetch.fetch_page_info("http://shop.example/hints").title == "Після підказок"


def test_bytes_that_are_not_http_are_refused(web):
    web.host("shop.example", PUBLIC_V4)
    web.serve("shop.example", "/", b"SSH-2.0-OpenSSH_9.6\r\n\r\n")

    with pytest.raises(urlfetch.BadResponseError):
        urlfetch.fetch_page_info("http://shop.example/")


# --- what is read from a page -----------------------------------------------


def test_open_graph_wins_and_nothing_else_is_read():
    info = urlfetch.parse_page(
        fixture_html("og_tags.html"),
        base_url="https://shop.example/catalog/nickel?ref=1",
        source="shop.example",
    )

    assert info.title == "Нікелева стрічка 0,15×8 мм, 1 кг"
    assert info.description == (
        "Чистий нікель 99,6 %, ширина 8 мм, товщина 0,15 мм. "
        "Для точкового зварювання & збирання батарей."
    )
    assert info.image_url == "https://shop.example/media/catalog/nickel-0-15x8.jpg"
    assert info.source == "shop.example"
    # No price reaches the answer — not the meta, not the JSON-LD, not the page.
    assert not any("1450" in value or "1 450" in value for value in vars(info).values())
    assert "JavaScript" not in info.title


def test_a_page_with_only_a_title_gives_the_title_and_empty_strings():
    info = urlfetch.parse_page(
        fixture_html("title_only.html"), base_url="http://shop.example/", source="shop.example"
    )

    assert info.title == "Термоусадка 12 мм чорна, 1 м"
    assert info.description == ""
    assert info.image_url == ""


def test_a_page_with_nothing_usable_gives_empty_strings_never_none():
    info = urlfetch.parse_page(
        fixture_html("no_tags.html"), base_url="http://shop.example/", source="shop.example"
    )

    assert (info.title, info.description, info.image_url) == ("", "", "")
    assert all(isinstance(value, str) for value in vars(info).values())


def test_a_windows_1251_page_is_read_by_its_meta_charset(web):
    html = '<meta charset="windows-1251"><title>Акумуляторна збірка</title>'
    web.host("shop.example", PUBLIC_V4)
    web.serve(
        "shop.example",
        "/cp",
        response(200, html.encode("cp1251"), content_type="text/html"),
    )

    assert urlfetch.fetch_page_info("http://shop.example/cp").title == "Акумуляторна збірка"


def test_a_windows_1251_page_is_read_by_its_header_charset(web):
    html = "<title>Нікелева стрічка</title>"
    web.host("shop.example", PUBLIC_V4)
    web.serve(
        "shop.example",
        "/cp",
        response(200, html.encode("cp1251"), content_type="text/html; charset=windows-1251"),
    )

    assert urlfetch.fetch_page_info("http://shop.example/cp").title == "Нікелева стрічка"


@pytest.mark.parametrize("declared", ["punycode", "zip", "base64", "rot13", "no-such-charset"])
def test_a_charset_off_the_allowlist_is_read_as_utf8_at_once(declared):
    """A page may name any codec Python has; `punycode` alone decodes a
    megabyte in half a minute, past the deadline, in a thread nothing stops."""
    body = ("<title>Стрічка</title>" + "a" * (1024 * 1024 - 40)).encode("utf-8")

    started = time.perf_counter()
    in_header = urlfetch._decode_text(body, declared)
    in_meta = urlfetch._decode_text(f'<meta charset="{declared}">'.encode() + body, "")
    elapsed = time.perf_counter() - started

    assert in_header == body.decode("utf-8")
    assert in_meta.endswith(body.decode("utf-8"))
    assert elapsed < 2, f"{declared} took {elapsed:.1f} s"


@pytest.mark.parametrize(
    ("declared", "codec"),
    [("windows-1251", "cp1251"), ("CP1251", "cp1251"), ("koi8-u", "koi8-u"), ("utf8", "utf-8")],
)
def test_the_charsets_pages_are_written_in_are_kept(declared, codec):
    text = "Нікель"
    assert urlfetch._decode_text(text.encode(codec), declared) == text


def test_an_idn_source_is_shown_in_letters(web):
    host = "магазин.укр".encode("idna").decode("ascii")
    web.host(host, PUBLIC_V4)
    web.serve(host, "/", page("<title>Літера</title>"))

    info = urlfetch.fetch_page_info("http://магазин.укр/")

    assert info.source == "магазин.укр"


# --- the image ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("fmt", "content_type"),
    [("JPEG", "image/jpeg"), ("PNG", "image/png"), ("WEBP", "image/webp")],
)
def test_a_jpeg_png_or_webp_is_fetched_and_decodes(web, fmt, content_type):
    raw = image_bytes(fmt)
    web.host("cdn.shop.example", PUBLIC_V4)
    web.serve("cdn.shop.example", "/i", response(200, raw, content_type=content_type))

    fetched = urlfetch.fetch_image("http://cdn.shop.example/i")
    prepared = catalog_media_service.prepare_photo(fetched)

    assert fetched == raw
    assert prepared.thumb[:4] == b"RIFF"


@pytest.mark.parametrize(("fmt", "content_type"), [("GIF", "image/gif"), ("TIFF", "image/tiff")])
def test_a_gif_or_tiff_is_fetched_but_never_decoded(web, fmt, content_type):
    """M2-25: only the JPEG, PNG and WebP decoders see bytes from outside."""
    web.host("cdn.shop.example", PUBLIC_V4)
    web.serve("cdn.shop.example", "/i", response(200, image_bytes(fmt), content_type=content_type))

    fetched = urlfetch.fetch_image("http://cdn.shop.example/i")

    with pytest.raises(ValidationError, match="JPEG, PNG або WebP"):
        catalog_media_service.prepare_photo(fetched)


def test_an_image_link_that_answers_a_page_is_refused(web):
    web.host("cdn.shop.example", PUBLIC_V4)
    web.serve("cdn.shop.example", "/i", page("<title>Не фото</title>"))

    with pytest.raises(urlfetch.WrongTypeError):
        urlfetch.fetch_image("http://cdn.shop.example/i")


def test_an_image_past_five_megabytes_is_refused(web):
    piece = b"\xff" * (256 * 1024)
    web.host("cdn.shop.example", PUBLIC_V4)
    web.serve(
        "cdn.shop.example",
        "/i",
        response(200, b"", content_type="image/jpeg", length=False),
        *([piece] * 24),
    )

    with pytest.raises(urlfetch.TooLargeError):
        urlfetch.fetch_image("http://cdn.shop.example/i")


def test_the_image_goes_through_the_same_guard(web):
    web.host("cdn.shop.example", "169.254.169.254")

    with pytest.raises(urlfetch.RefusedError):
        urlfetch.fetch_image("http://cdn.shop.example/latest/meta-data/iam")

    assert web.connects == []


# --- M2-21a, F6: a remote server's header cannot hold the one worker -------


HOSTILE_WHITESPACE = " " * 120_000


def test_a_content_type_with_a_long_run_of_spaces_is_answered_at_once():
    started = time.perf_counter()
    urlfetch._media_type({"content-type": f"text/html; charset={HOSTILE_WHITESPACE}!"})
    assert time.perf_counter() - started < 0.05


def test_the_content_type_is_read_only_up_to_its_cap():
    media, charset = urlfetch._media_type(
        {"content-type": f"text/html; {'x' * 300}; charset=utf-8"}
    )
    assert media == "text/html"
    assert charset == ""


@pytest.mark.parametrize(
    "value",
    [
        "text/html; charset=utf-8",
        "text/html;charset=UTF-8",
        'text/html; charset="utf-8"',
        "text/html; charset = utf-8",
        "text/html; charset= 'utf-8'",
    ],
)
def test_the_charsets_real_servers_send_still_read(value):
    assert urlfetch._media_type({"content-type": value})[1].lower() == "utf-8"


def test_a_meta_charset_with_a_long_run_of_spaces_is_answered_at_once():
    body = b"<meta charset=" + b" " * 4000 + b"!"
    started = time.perf_counter()
    urlfetch._decode_text(body, "")
    assert time.perf_counter() - started < 0.05


def test_a_header_line_past_eight_kilobytes_is_refused():
    head = b"HTTP/1.1 200 OK\r\nX-Long: " + b"a" * 9000
    with pytest.raises(urlfetch.BadResponseError):
        urlfetch._parse_head(head)


def test_a_header_line_of_ordinary_length_is_read():
    head = b"HTTP/1.1 200 OK\r\nX-Long: " + b"a" * 4000 + b"\r\nContent-Type: text/html"
    status, headers = urlfetch._parse_head(head)
    assert status == 200
    assert headers["content-type"] == "text/html"
