"""
What the session settings cost, said in the deploy log on every start.

`COOKIE_SECURE=false` is the correct setting while the plant runs on plain
HTTP — a `secure` cookie is never sent over HTTP at all, so switching it on
early would lock every manager out. It is also the setting under which every
management cookie crosses the factory network in clear text on every request.
Both are true at once, which is exactly why the runtime has to say which trade
it is making rather than leaving it to a document.

The second line is about the lifetime, and since 22.08.2026 the shipped default
(seven days) sits exactly on the threshold, so it stays silent unless a plant
raises the variable. These tests monkeypatch the number rather than reading it,
which is why they say the same thing either side of that change.
"""

import pytest

from core import security


@pytest.fixture
def plain_http(monkeypatch):
    monkeypatch.setattr(security, "COOKIE_SECURE", False)


def test_https_silences_it(monkeypatch):
    monkeypatch.setattr(security, "COOKIE_SECURE", True)

    assert security.session_security_warnings() == []


def test_plain_http_is_said_out_loud(plain_http):
    lines = security.session_security_warnings()

    assert lines, "the one setting that decides whether cookies travel in the clear said nothing"
    assert "COOKIE_SECURE" in lines[0]


def test_a_month_long_session_without_https_is_named_separately(plain_http, monkeypatch):
    monkeypatch.setattr(security, "MANAGEMENT_SESSION_EXPIRE_MINUTES", 60 * 24 * 30)

    lines = security.session_security_warnings()

    assert len(lines) == 2
    assert "30" in lines[1]


def test_a_week_is_not_worth_a_second_line(plain_http, monkeypatch):
    # The number the runbook proposes for the day HTTPS arrives. A warning that
    # fires at the value somebody was told to use teaches people to ignore it.
    monkeypatch.setattr(
        security, "MANAGEMENT_SESSION_EXPIRE_MINUTES", 60 * 24 * security.LONG_SESSION_WARNING_DAYS
    )

    assert len(security.session_security_warnings()) == 1
