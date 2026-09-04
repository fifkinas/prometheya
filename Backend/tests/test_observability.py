"""What leaves the plant when Sentry is switched on.

Error reporting is optional here — without SENTRY_DSN the module reaches for
nothing — but the day somebody sets that variable, every one of these options
decides what a third party is handed. Two of them are the whole file: the PII
switch, and the frame locals nobody thinks about until a backup fails.
"""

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
