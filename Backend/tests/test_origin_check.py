"""A write made by a page of another site is refused («M2-20e», 03.10.2026)."""

from types import SimpleNamespace

from api.routers.websocket import websocket_endpoint
from core.origin import FOREIGN_ORIGIN_DETAIL, foreign_origin

ALLOWED = ["http://localhost:5173"]


class TestTheRule:
    def test_no_origin_is_not_a_browser_page_and_passes(self):
        assert foreign_origin(None, "svarog.net.ua", ALLOWED) is False

    def test_the_plant_s_own_pages_pass(self):
        assert foreign_origin("https://svarog.net.ua", "svarog.net.ua", ALLOWED) is False
        assert foreign_origin("http://192.168.0.109", "192.168.0.109", ALLOWED) is False

    def test_a_port_on_the_same_machine_is_the_same_owner(self):
        """nginx forwards `Host: $host` without the port the page was served on."""
        assert foreign_origin("http://192.168.0.109:3000", "192.168.0.109", ALLOWED) is False
        assert foreign_origin("http://192.168.0.109", "192.168.0.109:8000", ALLOWED) is False

    def test_an_allowed_cors_origin_passes_whatever_the_host(self):
        """The Vite dev proxy rewrites Host to the backend's."""
        assert foreign_origin("http://localhost:5173/", "backend:8000", ALLOWED) is False

    def test_another_site_is_foreign(self):
        assert foreign_origin("https://evil.example", "svarog.net.ua", ALLOWED) is True
        assert foreign_origin("https://svarog.net.ua.evil.example", "svarog.net.ua", ALLOWED)

    def test_a_null_origin_is_foreign(self):
        assert foreign_origin("null", "svarog.net.ua", ALLOWED) is True

    def test_case_does_not_make_a_host_foreign(self):
        assert foreign_origin("https://SVAROG.net.ua", "svarog.NET.ua", ALLOWED) is False


async def test_a_foreign_write_is_refused_before_the_route(client):
    resp = await client.post(
        "/api/v1/auth/login",
        json={"contact": "x", "password": "y"},
        headers={"Origin": "https://evil.example"},
    )

    assert resp.status_code == 403
    assert resp.json() == {"detail": FOREIGN_ORIGIN_DETAIL}
    assert resp.headers["X-Content-Type-Options"] == "nosniff"
    assert "X-Request-ID" in resp.headers


async def test_the_same_write_from_this_host_reaches_the_route(client):
    resp = await client.post(
        "/api/v1/auth/login",
        json={"contact": "x", "password": "y"},
        headers={"Origin": "http://test"},
    )

    assert resp.json() != {"detail": FOREIGN_ORIGIN_DETAIL}


async def test_a_foreign_read_is_left_to_cors(client):
    resp = await client.get("/", headers={"Origin": "https://evil.example"})

    assert resp.status_code == 200


async def test_the_preflight_admits_only_the_header_the_frontend_sends(client):
    asked = {
        "Origin": "http://localhost:5173",
        "Access-Control-Request-Method": "POST",
    }

    ok = await client.options(
        "/api/v1/auth/login", headers={**asked, "Access-Control-Request-Headers": "content-type"}
    )
    other = await client.options(
        "/api/v1/auth/login", headers={**asked, "Access-Control-Request-Headers": "x-anything"}
    )

    assert ok.status_code == 200
    assert other.status_code == 400


class _ForeignPage:
    """The handshake of a page on another site; the scripted-socket idiom of test_websocket_endpoint.py."""

    def __init__(self):
        self.headers = {"origin": "https://evil.example", "host": "svarog.net.ua"}
        self.cookies: dict[str, str] = {}
        self.client = SimpleNamespace(host="192.168.0.50", port=4242)
        self.accepted = False
        self.closed_with: int | None = None

    async def accept(self):
        self.accepted = True

    async def close(self, code: int = 1000):
        self.closed_with = code


async def test_a_foreign_page_cannot_open_the_socket():
    page = _ForeignPage()

    await websocket_endpoint(page)  # type: ignore[arg-type]

    assert page.closed_with == 1008
    assert page.accepted is False
