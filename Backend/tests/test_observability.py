"""What leaves the plant when Sentry is switched on.

Error reporting is optional here — without SENTRY_DSN the module reaches for
nothing — but the day somebody sets that variable, every one of these options
decides what a third party is handed. Two of them are the whole file: the PII
switch, and the frame locals nobody thinks about until a backup fails.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from core import observability


@pytest.fixture
def captured_init(monkeypatch):
    """`sentry_sdk.init`'s arguments, without a client ever being built."""
    import sentry_sdk

    captured: dict = {}
    monkeypatch.setattr(sentry_sdk, "init", lambda **kwargs: captured.update(kwargs))
    monkeypatch.setattr(observability, "SENTRY_DSN", "https://public@sentry.invalid/1")
    return captured


def test_nothing_is_initialised_without_a_dsn(monkeypatch):
    monkeypatch.setattr(observability, "SENTRY_DSN", "")

    assert observability.init_sentry() is False


def test_exception_frames_are_sent_without_their_local_variables(captured_init):
    """The finding: sentry-sdk defaults `include_local_variables` to True.

    The backup job holds the encryption passphrase and PGPASSWORD as ordinary
    locals, so a night when pg_dump fell over shipped both to Sentry inside the
    stack frames. `before_send` cannot help — it is handed `request`, and this
    lives in `exception`.
    """
    assert observability.init_sentry() is True

    assert captured_init["include_local_variables"] is False


def test_no_pii_and_a_scrubber_are_still_wired_in(captured_init):
    """Guards the two settings that were already right."""
    assert observability.init_sentry() is True

    assert captured_init["send_default_pii"] is False
    assert captured_init["before_send"] is observability._scrub


def test_the_session_cookie_and_the_authorization_header_are_cut_out():
    """`worker_code` is a valid access token, and Sentry attaches cookies."""
    event = {
        "request": {
            "headers": {
                "Cookie": "worker_code=eyJhbGciOi",
                "Authorization": "Bearer eyJhbGciOi",
                "User-Agent": "Chrome",
            },
            "cookies": {"worker_code": "eyJhbGciOi"},
        }
    }

    scrubbed = observability._scrub(event, {})

    assert scrubbed is not None
    headers = scrubbed["request"]["headers"]
    assert "eyJhbGciOi" not in headers["Cookie"]
    assert "eyJhbGciOi" not in headers["Authorization"]
    # Untouched: an event with no user agent left is an event nobody can read.
    assert headers["User-Agent"] == "Chrome"
    assert "cookies" not in scrubbed["request"]


def test_an_event_without_a_request_survives_the_scrubber():
    """The scheduler's jobs have no request at all, and they are the callers
    this whole module exists for."""
    event = {"exception": {"values": []}}

    assert observability._scrub(event, {}) == event


# ---------------------------------------------------------------------------
# «СК-33»: a person's position does not leave the plant either
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["x-geo", "X-Geo", "X-GEO"])
def test_the_position_header_is_cut_out_whatever_its_case(name):
    """`send_default_pii=False` filters the SDK's own list, and a custom header is not on it."""
    event = {"request": {"headers": {name: "48.4935,35.0462,40,ok", "User-Agent": "Chrome"}}}

    scrubbed = observability._scrub(event, {})

    assert scrubbed is not None
    headers = scrubbed["request"]["headers"]
    assert "48.4935" not in headers[name]
    assert headers["User-Agent"] == "Chrome"


@pytest.mark.parametrize(
    ("raw", "kept"),
    [
        ("session_id=abc&geo_lat=48.4935&geo_lon=35.0462", "session_id=abc"),
        ("geo_state=denied", ""),
        ("geo_lat=48.4935&page=2&geo_accuracy_m=40&q=a%20b", "page=2&q=a%20b"),
        # The name as a browser may encode it, and a parameter with no value.
        ("geo%5Flat=48.4935&page=2&geo_lon", "page=2"),
        # Only `geo_` is the position: a name that merely starts alike stays.
        ("geography=48&page=2", "geography=48&page=2"),
        ("page=2", "page=2"),
        ("", ""),
    ],
)
def test_the_position_is_cut_from_a_query_string_and_nothing_else_is(raw, kept):
    scrubbed = observability._scrub({"request": {"query_string": raw}}, {})

    assert scrubbed is not None
    assert scrubbed["request"]["query_string"] == kept


def test_the_position_is_cut_from_a_query_string_in_the_dict_shape():
    event = {
        "request": {
            "query_string": {
                "session_id": "abc",
                "geo_lat": "48.4935",
                "geo_lon": "35.0462",
                "geography": "48",
            }
        }
    }

    scrubbed = observability._scrub(event, {})

    assert scrubbed is not None
    assert scrubbed["request"]["query_string"] == {"session_id": "abc", "geography": "48"}


@pytest.mark.parametrize(
    ("raw", "kept"),
    [
        (
            "https://erp.test/api/v1/auth/check?session_id=abc&geo_lat=48.4935&geo_lon=35.0462",
            "https://erp.test/api/v1/auth/check?session_id=abc",
        ),
        ("https://erp.test/check?geo_state=denied", "https://erp.test/check"),
        ("https://erp.test/check?geo_lat=48.4935&a=1#top", "https://erp.test/check?a=1#top"),
        ("https://erp.test/check?geo_lat=48.4935#top", "https://erp.test/check#top"),
        ("https://erp.test/check", "https://erp.test/check"),
    ],
)
def test_the_position_is_cut_from_the_url(raw, kept):
    scrubbed = observability._scrub({"request": {"url": raw}}, {})

    assert scrubbed is not None
    assert scrubbed["request"]["url"] == kept


def test_transactions_go_through_the_scrubber_too(captured_init):
    """`before_send` is never called for a transaction, and a transaction carries the request."""
    assert observability.init_sentry() is True

    assert captured_init["before_send_transaction"] is observability._scrub


# Run apart from the suite: `StarletteIntegration` patches Starlette for the whole
# process, and a client left behind would see every other test's requests. The
# transport keeps what would be sent; nothing here has a network to reach.
_REAL_SDK = """
import json

import sentry_sdk
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sentry_sdk.transport import Transport

from core import observability

sent = []


class Keep(Transport):
    def capture_envelope(self, envelope):
        sent.extend(
            {"type": item.type, "payload": item.payload.json}
            for item in envelope.items
            if item.payload.json
        )

    def flush(self, *args, **kwargs):
        return None

    def kill(self):
        return None


real_init = sentry_sdk.init
sentry_sdk.init = lambda **options: real_init(
    **{**options, "transport": Keep, "traces_sample_rate": 1.0}
)
observability.SENTRY_DSN = "https://public@sentry.invalid/1"
assert observability.init_sentry() is True

app = FastAPI()


@app.get("/boom")
async def boom():
    raise RuntimeError("boom")


client = TestClient(app, raise_server_exceptions=False)
client.get(
    "/boom?session_id=kept&geo_lat=48.4935&geo_lon=35.0462&geo_accuracy_m=40",
    headers={"X-Geo": "48.4935,35.0462,40,ok"},
)
sentry_sdk.flush()
print("SENT" + json.dumps(sent))
"""


def test_the_installed_sdk_sends_no_position_on_an_error_or_a_transaction():
    """The whole road, not the function: the SDK's own event, the hook it really calls."""
    env = {k: v for k, v in os.environ.items() if k not in ("QUARANTINE", "SENTRY_DSN")}
    done = subprocess.run(  # noqa: S603 -- our own interpreter, our own literal script
        [sys.executable, "-c", _REAL_SDK],
        cwd=Path(observability.__file__).resolve().parents[1],
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
        check=False,
    )
    assert done.returncode == 0, done.stderr[-2000:]
    [line] = [out for out in done.stdout.splitlines() if out.startswith("SENT")]
    items = json.loads(line.removeprefix("SENT"))
    events = [item["payload"] for item in items if item["type"] in ("event", "transaction")]

    kinds = {event.get("type", "error") for event in events}
    assert kinds == {"error", "transaction"}
    for event in events:
        # Not vacuous: the request is there, with the parameter that is not a position.
        assert event["request"]["query_string"] == "session_id=kept"
    # Every item, not only those two: the SDK's session aggregate has no request, and no position.
    text = json.dumps(items)
    assert "48.4935" not in text
    assert "35.0462" not in text
