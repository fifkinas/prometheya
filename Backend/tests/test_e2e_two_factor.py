"""`E2E_2FA_TO_LOG` exists on the e2e stack and nowhere else («CI-2», 18.10.2026).

The browser-flow stack has no bot token, so a management login there answered
502 at the Telegram step, and nothing in CI could sign in as the director.
The switch moves the delivery of the confirm token from Telegram to the
backend's log. These tests hold the two refusals that keep it off the plant
(https, a bot token -- both true there), that the deploy files never name it,
and that under it the token is still the Telegram one: written to the log,
never to the HTTP answer.
"""

import logging
from pathlib import Path

import pytest

from core import e2e_two_factor
from services import telegram_service

SWITCH = e2e_two_factor.SWITCH_ENV


@pytest.fixture
def e2e_stack_env(monkeypatch):
    """The e2e stack's environment: the switch on, plain http, no bot."""
    monkeypatch.setenv(SWITCH, "true")
    monkeypatch.setenv("COOKIE_SECURE", "false")
    monkeypatch.delenv("AUTH_BOT_TOKEN", raising=False)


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
    never += [REPO_ROOT / ".github" / "workflows" / "deploy.yml", REPO_ROOT / "deploy.sh"]
    assert REPO_ROOT / "docker-compose.yml" in never
    for path in never:
        if path.is_file():
            assert SWITCH not in path.read_text(encoding="utf-8"), path.name
