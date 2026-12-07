"""What nginx says on every answer, and what it never serves («M2-20b», «M2-20j», 03.10.2026).

The two configs are read as text from the checkout: the backend image does not
carry the frontend, so in the container these tests skip. The CSP string is
pinned word for word — it is never widened by an edit that was about something
else. The flood guard is pinned to every API location of the TLS server, because
the upload locations are regexes that inherit nothing from `/api/`.
"""

import re
from pathlib import Path

import pytest


def _frontend() -> Path | None:
    for candidate in Path(__file__).resolve().parents:
        folder = candidate / "Frontend"
        if (folder / "nginx.conf").is_file():
            return folder
    return None


FRONTEND = _frontend()
pytestmark = pytest.mark.skipif(
    FRONTEND is None, reason="the frontend is not in the backend image -- run from a checkout"
)

CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob:; media-src 'self' blob:; font-src 'self' data:; "
    "connect-src 'self' wss: https://*.sentry.io; worker-src 'self'; "
    "frame-ancestors 'none'; base-uri 'self'"
)

BASELINE = (
    'add_header X-Content-Type-Options "nosniff" always;',
    'add_header X-Frame-Options "DENY" always;',
    'add_header Referrer-Policy "strict-origin-when-cross-origin" always;',
    'add_header Permissions-Policy "camera=(self), microphone=(), geolocation=(self), payment=()" always;',
    "proxy_hide_header X-Content-Type-Options;",
    "proxy_hide_header X-Frame-Options;",
    "proxy_hide_header Referrer-Policy;",
    "server_tokens off;",
)


def _read(name: str) -> str:
    assert FRONTEND is not None
    text = (FRONTEND / name).read_text(encoding="utf-8")
    return "\n".join(line.split("#", 1)[0].rstrip() for line in text.splitlines())


def _blocks(text: str, opener: str) -> list[str]:
    """The bodies of every `opener {…}` block, braces balanced."""
    found = []
    for match in re.finditer(opener, text):
        start = text.index("{", match.end() - 1) + 1
        depth, i = 1, start
        while depth:
            depth += {"{": 1, "}": -1}.get(text[i], 0)
            i += 1
        found.append(text[start : i - 1])
    return found


def _server(conf: str, marker: str) -> str:
    [body] = [s for s in _blocks(_read(conf), r"\bserver\s*\{") if marker in s]
    return body


def _own_lines(server: str) -> list[str]:
    """The server's own directives: everything outside its location blocks."""
    outside = server
    for body in _blocks(server, r"\blocation\b[^{]*\{"):
        outside = outside.replace(body, "")
    return [line.strip() for line in outside.splitlines() if line.strip()]


CONTENT_SERVERS = (
    ("nginx.conf", "listen 80 default_server;"),
    ("nginx-ssl.conf", "listen 443 ssl;"),
)


@pytest.mark.parametrize(("conf", "marker"), CONTENT_SERVERS)
def test_every_answer_carries_the_baseline_headers(conf, marker):
    own = _own_lines(_server(conf, marker))

    for line in BASELINE:
        assert line in own, f"{conf}: «{line}» is not a server-level directive"


# The password vault («И-5a») is a different application on this origin: the
# ERP's CSP (no 'wasm-unsafe-eval') and X-Frame-Options DENY would break it, and
# Vaultwarden sends its own CSP, X-Frame-Options and Referrer-Policy. So its
# locations are the one place that declares headers of its own -- pinned below.
VAULT_LOCATION = re.compile(r"\blocation\s+\S*\s*/vault\b")


def _locations(server: str) -> list[tuple[str, str]]:
    opener = r"\blocation\b[^{]*\{"
    return list(zip(re.findall(opener, server), _blocks(server, opener), strict=True))


@pytest.mark.parametrize(("conf", "marker"), CONTENT_SERVERS)
def test_no_location_drops_the_servers_headers(conf, marker):
    # One add_header inside a location and nginx forgets every server-level one
    # there -- the CSP and HSTS included.
    for opener, body in _locations(_server(conf, marker)):
        if VAULT_LOCATION.search(opener):
            continue
        assert "add_header" not in body, body.strip()[:80]


def test_the_vault_keeps_its_own_headers_and_ours_hsts():
    vault = [
        body
        for opener, body in _locations(_server("nginx-ssl.conf", "listen 443 ssl;"))
        if VAULT_LOCATION.search(opener) and "proxy_pass" in body
    ]
    assert len(vault) == 2, "the hub and the vault itself"
    for body in vault:
        lines = [line.strip() for line in body.splitlines() if line.strip()]
        headers = [line for line in lines if line.startswith(("add_header", "proxy_hide_header"))]
        assert headers == [
            "proxy_hide_header X-Powered-By;",
            'add_header Strict-Transport-Security "max-age=31536000" always;',
        ], "only HSTS is ours; the CSP and the frame rule are Vaultwarden's own"


def test_the_csp_is_word_for_word_and_only_on_the_tls_server():
    ssl = _own_lines(_server("nginx-ssl.conf", "listen 443 ssl;"))
    http = _read("nginx.conf")

    assert f'add_header Content-Security-Policy "{CSP}" always;' in ssl
    assert "Content-Security-Policy" not in http
    assert "Strict-Transport-Security" not in http


def test_the_public_http_name_hides_its_version_too():
    assert "server_tokens off;" in _own_lines(_server("nginx.conf", "listen 80;"))


@pytest.mark.parametrize(("conf", "marker"), CONTENT_SERVERS)
def test_a_dotted_path_is_never_served(conf, marker):
    server = _server(conf, marker)

    assert re.search(r"location ~ /\\\. \{\s*return 404;\s*\}", server), conf
    for line in server.splitlines():
        if "acme-challenge" in line and "location" in line:
            assert "^~" in line, (
                f"{conf}: the ACME block must stop the regex search -- {line.strip()}"
            )


def test_the_flood_guard_covers_both_api_locations():
    text = _read("nginx-ssl.conf")
    server = _server("nginx-ssl.conf", "listen 443 ssl;")

    assert re.search(r"^limit_req_zone \$binary_remote_addr zone=api_per_address:", text, re.M)
    api = [
        body
        for opener, body in zip(
            re.findall(r"\blocation\b[^{]*\{", server),
            _blocks(server, r"\blocation\b[^{]*\{"),
            strict=True,
        )
        # A location that only answers 404 reaches no backend and needs no guard.
        if "/api/" in opener and "proxy_pass" in body
    ]
    assert len(api) == 4, (
        "the /api/ prefix and the three upload regexes (instructions, «Р-25», «ЗК-1»)"
    )
    for body in api:
        assert "limit_req zone=api_per_address" in body
    assert "limit_req_status 429;" in _own_lines(server)
    assert "limit_req" not in _read("nginx.conf"), "the plain-http LAN path stays unguarded"


@pytest.mark.parametrize("conf", ["nginx.conf", "nginx-ssl.conf"])
def test_the_floor_quiet_probe_is_not_served_from_outside(conf):
    # «СК-20»: the deploy asks the backend on the host's 127.0.0.1:8000; from
    # outside the path does not exist (the security review of 30.10.2026).
    probe = [
        body
        for opener, body in _locations(_read(conf))
        if opener.startswith("location = /api/v1/health/floor-quiet")
    ]
    assert len(probe) == 1 and probe[0].strip() == "return 404;"


def test_no_source_map_reaches_the_docroot():
    assert FRONTEND is not None
    vite = (FRONTEND / "vite.config.ts").read_text(encoding="utf-8")
    dockerfile = (FRONTEND / "Dockerfile").read_text(encoding="utf-8")

    assert re.search(r"sourcemap:\s*'hidden'", vite)
    assert "find /usr/share/nginx/html -name '*.map' -delete" in dockerfile
    assert dockerfile.index("-name '*.map' -delete") > dockerfile.index(
        "COPY --from=build-stage /app/dist /usr/share/nginx/html"
    )
