"""`E2E_2FA_TO_LOG` exists on the e2e stack and nowhere else («CI-2», 18.10.2026).

The browser-flow stack has no bot token, so a management login there answered
502 at the Telegram step, and nothing in CI could sign in as the director.
The switch moves the delivery of the confirm token from Telegram to the
backend's log. These tests hold the two refusals that keep it off the plant
(https, a bot token -- both true there) and the two that keep it off a
production deploy and the quarantined standby, that the lifespan really asks
them, that the deploy files never name it, and that under it the token is
still the Telegram one: written to the log, never to the HTTP answer.
"""

import logging
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from core import e2e_two_factor
from core.security import parse_cookie_secure
from services import telegram_service

SWITCH = e2e_two_factor.SWITCH_ENV


@pytest.fixture
def e2e_stack_env(monkeypatch):
    """The e2e stack's environment: the switch on, plain http, no bot, no deploy."""
    monkeypatch.setenv(SWITCH, "true")
    monkeypatch.setenv("COOKIE_SECURE", "false")
    monkeypatch.delenv("AUTH_BOT_TOKEN", raising=False)
    monkeypatch.delenv("APP_ENV", raising=False)
    monkeypatch.delenv("QUARANTINE", raising=False)


def test_off_by_default(monkeypatch):
    monkeypatch.delenv(SWITCH, raising=False)
    assert not e2e_two_factor.enabled()
    e2e_two_factor.check_at_startup()


def test_on_in_the_e2e_stacks_environment_and_said_at_startup(e2e_stack_env, caplog):
    assert e2e_two_factor.enabled()
    with caplog.at_level(logging.WARNING):
        e2e_two_factor.check_at_startup()
    assert any(SWITCH in record.getMessage() for record in caplog.records)


def test_refused_behind_https(e2e_stack_env, monkeypatch):
    # The plant sets COOKIE_SECURE=true since 18.09.2026.
    monkeypatch.setenv("COOKIE_SECURE", "true")
    assert not e2e_two_factor.enabled()
    with pytest.raises(RuntimeError, match="COOKIE_SECURE"):
        e2e_two_factor.check_at_startup()


def test_refused_beside_a_bot_token(e2e_stack_env, monkeypatch):
    # The plant has a bot; with it the real delivery exists.
    monkeypatch.setenv("AUTH_BOT_TOKEN", "123:not-a-real-token")
    assert not e2e_two_factor.enabled()
    with pytest.raises(RuntimeError, match="bot token"):
        e2e_two_factor.check_at_startup()


def test_refused_on_a_production_deploy(e2e_stack_env, monkeypatch):
    # deploy.yml writes APP_ENV=production on every deploy.
    monkeypatch.setenv("APP_ENV", "production")
    assert not e2e_two_factor.enabled()
    with pytest.raises(RuntimeError, match="APP_ENV"):
        e2e_two_factor.check_at_startup()


def test_refused_on_the_quarantined_standby(e2e_stack_env, monkeypatch):
    # The standby blanks the bot token and may run with COOKIE_SECURE=false,
    # so the first two refusals alone would not hold there.
    monkeypatch.setenv("QUARANTINE", "1")
    assert not e2e_two_factor.enabled()
    with pytest.raises(RuntimeError, match="QUARANTINE"):
        e2e_two_factor.check_at_startup()


@pytest.mark.parametrize(
    "raw", ["1", "true", "TRUE", "yes", "Yes", "on", " true ", "false", "0", "", "no", "off"]
)
def test_whatever_security_reads_as_https_the_switch_refuses(e2e_stack_env, monkeypatch, raw):
    """The two parsers differ, and only in the safe direction.

    core/security.py (`parse_cookie_secure`) takes 1/true/yes, case-blind and
    NOT stripped: «on» and « true » are off there, so such a plant would set
    no `Secure` flag. core/e2e_two_factor.py strips and also takes «on», so it
    refuses both anyway. Pinned: never may security.py read https where the
    switch would not refuse.
    """
    monkeypatch.setenv("COOKIE_SECURE", raw)
    if parse_cookie_secure(raw):
        assert e2e_two_factor.refusal() is not None


def test_the_two_values_only_the_switch_reads_as_on(e2e_stack_env, monkeypatch):
    for raw in ("on", " true "):
        assert parse_cookie_secure(raw) is False
        monkeypatch.setenv("COOKIE_SECURE", raw)
        assert e2e_two_factor.refusal() is not None


def test_the_lifespan_refuses_to_start(e2e_stack_env, monkeypatch):
    """main.py's lifespan really asks: the app does not come up at all."""
    from main import app

    monkeypatch.setenv("COOKIE_SECURE", "true")
    with pytest.raises(RuntimeError, match=SWITCH), TestClient(app):
        pass


async def test_the_login_answer_carries_no_confirm_token(
    e2e_stack_env, client, make_worker, caplog
):
    """Under the switch the HTTP answer is the one the plant gives: the poll
    token alone. The confirm token is in the log and nowhere in the body."""
    senior = await make_worker(role="senior", pin_code="12345678")
    with caplog.at_level(logging.WARNING):
        resp = await client.post(
            "/api/v1/foreman/request-auth",
            json={"foreman_code": senior.unique_code, "pin_code": "12345678"},
        )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert set(body) == {"status", "poll_token", "expires_at"}, body
    lines = [r.getMessage() for r in caplog.records if e2e_two_factor.LOG_MARKER in r.getMessage()]
    tokens = [line.rsplit("confirm_token=", 1)[1] for line in lines if "confirm_token=" in line]
    assert len(tokens) == 1
    assert tokens[0] != body["poll_token"]
    assert tokens[0] not in resp.text


async def test_the_confirm_token_goes_to_the_log_and_not_to_telegram(
    e2e_stack_env, monkeypatch, caplog
):
    sent: list[tuple] = []

    async def record(*args, **kwargs):
        sent.append(args)
        return True

    monkeypatch.setattr(telegram_service, "send_message", record)
    with caplog.at_level(logging.WARNING):
        delivered = await telegram_service.send_tg_confirmation("1000901", "tok-123_abc")
    assert delivered is True
    assert sent == []
    assert any(
        "[E2E 2FA] chat=1000901 confirm_token=tok-123_abc" in record.getMessage()
        for record in caplog.records
    )


async def test_without_the_switch_the_confirmation_goes_to_telegram(monkeypatch, caplog):
    monkeypatch.delenv(SWITCH, raising=False)
    sent: list[tuple] = []

    async def record(*args, **kwargs):
        sent.append(args)
        return True

    monkeypatch.setattr(telegram_service, "send_message", record)
    with caplog.at_level(logging.WARNING):
        await telegram_service.send_tg_confirmation("1000901", "tok-123_abc")
    assert len(sent) == 1
    assert not any("tok-123_abc" in record.getMessage() for record in caplog.records)


def _repo_root() -> Path | None:
    for candidate in Path(__file__).resolve().parents:
        if (candidate / "docker-compose.e2e.yml").is_file():
            return candidate
    return None


REPO_ROOT = _repo_root()


@pytest.mark.skipif(
    REPO_ROOT is None,
    reason="the compose files are not in the backend image -- run from a checkout",
)
def test_only_the_e2e_stack_names_the_switch():
    assert REPO_ROOT is not None
    assert SWITCH in (REPO_ROOT / "docker-compose.e2e.yml").read_text(encoding="utf-8")
    # Every other compose file (the plant's, staging's, the standby's) and the
    # two deploy paths.
    never = [p for p in REPO_ROOT.glob("docker-compose*.yml") if p.name != "docker-compose.e2e.yml"]
    never += [
        REPO_ROOT / ".github" / "workflows" / "deploy.yml",
        REPO_ROOT / ".github" / "workflows" / "pr.yml",
        REPO_ROOT / "deploy.sh",
        REPO_ROOT / "Backend" / ".env.example",
    ]
    assert REPO_ROOT / "docker-compose.yml" in never
    assert (REPO_ROOT / "Backend" / ".env.example").is_file()
    for path in never:
        if path.is_file():
            assert SWITCH not in path.read_text(encoding="utf-8"), path.name
