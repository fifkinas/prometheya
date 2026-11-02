"""The kiosk gate fails closed (M2-21a, F9 + F18, plan P-58).

With no kiosk password in force every LAN device used to be a kiosk: it minted
login codes, printed, and passed `station_gate`. The state was reachable three
ways -- never set, cleared, and a startup read that failed with the variable
empty, which nothing ever re-read. Now it locks. The conftest turns on the
development opt-in for the whole suite, so this file takes it off per test.
"""

import logging

import pytest
from sqlalchemy import select

from core import security
from core.netpolicy import KIOSK_UNSET_DETAIL, STATION_LOCKED_DETAIL
from core.passwords import hash_secret
from core.redis_client import redis_client
from core.security import (
    KIOSK_OPEN_FLAG,
    create_kiosk_token,
    kiosk_gate_report,
    kiosk_open_without_password,
    kiosk_password_is_set,
    kiosk_password_matches,
    kiosk_token_is_valid,
    refresh_kiosk_settings,
)
from database.models import KioskSettings, Workplace
from services import kiosk_service

pytestmark = pytest.mark.db

STORED = "пароль-заводу"


@pytest.fixture
def no_opt_in(monkeypatch):
    monkeypatch.delenv(KIOSK_OPEN_FLAG, raising=False)


@pytest.fixture(autouse=True)
async def clean_unlock_budget():
    async for key in redis_client.scan_iter("rl:kiosk_unlock*"):
        await redis_client.delete(key)
    yield


async def _store_row(db, password_hash: str | None, tag: str = "tag-of-the-row") -> None:
    row = (
        await db.execute(select(KioskSettings).where(KioskSettings.id == 1))
    ).scalar_one_or_none()
    if row is None:
        db.add(KioskSettings(id=1, password_hash=password_hash, version_tag=tag))
    else:
        row.password_hash = password_hash
        row.version_tag = tag
    await db.flush()
    await refresh_kiosk_settings(db)


class _BrokenSession:
    """A database that does not answer."""

    async def execute(self, *_args, **_kwargs):
        raise OSError("the database is not there")


# --------------------------------------------------------------------------
# Locked, by each of the three roads
# --------------------------------------------------------------------------


@pytest.mark.usefixtures("no_opt_in")
async def test_a_stack_with_no_password_lets_no_device_through():
    assert not kiosk_password_is_set()
    assert kiosk_token_is_valid(None) is False
    assert kiosk_token_is_valid("anything") is False
    assert kiosk_token_is_valid(create_kiosk_token()) is False


@pytest.mark.usefixtures("no_opt_in")
async def test_a_row_with_no_password_locks_as_well(db):
    await _store_row(db, None)
    assert kiosk_token_is_valid(None) is False
    assert kiosk_token_is_valid(create_kiosk_token()) is False


@pytest.mark.usefixtures("no_opt_in")
async def test_a_startup_read_that_failed_keeps_the_gates_locked():
    await refresh_kiosk_settings(_BrokenSession())
    assert security._kiosk_snapshot is None
    assert kiosk_token_is_valid(None) is False


@pytest.mark.usefixtures("no_opt_in")
async def test_the_station_gate_answers_the_lock_screen(db, client):
    db.add(Workplace(code="fc_1", station_kind="welding", label_uk="Стіл замка"))
    await db.commit()
    resp = await client.get("/api/v1/production/station/fc_1")
    assert resp.status_code == 401
    assert resp.json()["detail"] == STATION_LOCKED_DETAIL


@pytest.mark.usefixtures("no_opt_in")
async def test_the_lock_screen_asks_for_a_password_to_be_set(client):
    """No word opens it, so «невірний пароль» would send a foreman guessing."""
    resp = await client.post("/api/v1/auth/kiosk-unlock", json={"password": "будь-який"})
    assert resp.status_code == 401
    assert resp.json()["detail"] == KIOSK_UNSET_DETAIL
    assert "kiosk_token" not in resp.headers.get("set-cookie", "")


async def test_a_wrong_password_still_says_so_once_one_is_set(db, client):
    await _store_row(db, hash_secret(STORED))
    resp = await client.post("/api/v1/auth/kiosk-unlock", json={"password": "не той"})
    assert resp.status_code == 401
    assert resp.json()["detail"] == "Невірний пароль планшета"


# --------------------------------------------------------------------------
# The development opt-in
# --------------------------------------------------------------------------


async def test_a_development_stack_opts_in_with_the_flag(monkeypatch):
    monkeypatch.setenv(KIOSK_OPEN_FLAG, "1")
    assert kiosk_open_without_password() is True
    assert kiosk_token_is_valid(None) is True
    level, line = kiosk_gate_report()
    assert level == logging.WARNING
    assert KIOSK_OPEN_FLAG in line


@pytest.mark.parametrize("word", ["", "0", "true", "yes"])
async def test_only_the_exact_word_opts_in(monkeypatch, word):
    monkeypatch.setenv(KIOSK_OPEN_FLAG, word)
    assert kiosk_open_without_password() is False
    assert kiosk_token_is_valid(None) is False


@pytest.mark.parametrize("env", ["production", "PRODUCTION", " production "])
async def test_production_refuses_the_flag_with_a_line_and_a_locked_gate(monkeypatch, env):
    monkeypatch.setenv(KIOSK_OPEN_FLAG, "1")
    monkeypatch.setenv("APP_ENV", env)

    assert kiosk_open_without_password() is False
    assert kiosk_token_is_valid(None) is False
    level, line = kiosk_gate_report()
    assert level == logging.CRITICAL
    assert "refused" in line


async def test_the_flag_opens_nothing_on_a_stack_with_a_password(db, monkeypatch):
    monkeypatch.setenv(KIOSK_OPEN_FLAG, "1")
    await _store_row(db, hash_secret(STORED))
    assert kiosk_token_is_valid(None) is False
    assert kiosk_token_is_valid("anything") is False
    assert kiosk_token_is_valid(create_kiosk_token()) is True


@pytest.mark.usefixtures("no_opt_in")
async def test_the_boot_says_the_gates_are_locked_and_nothing_once_a_password_is_set(db):
    level, line = kiosk_gate_report()
    assert level == logging.CRITICAL
    assert "locked" in line

    await _store_row(db, hash_secret(STORED))
    assert kiosk_gate_report() is None


# --------------------------------------------------------------------------
# The plant: a stored password keeps working, whatever the re-read does
# --------------------------------------------------------------------------


@pytest.mark.usefixtures("no_opt_in")
async def test_a_stored_password_survives_a_failed_and_a_successful_re_read(db):
    await _store_row(db, hash_secret(STORED))
    cookie = create_kiosk_token()
    assert kiosk_token_is_valid(cookie) is True

    await refresh_kiosk_settings(_BrokenSession())
    assert kiosk_password_is_set()
    assert kiosk_password_matches(STORED)
    assert kiosk_token_is_valid(cookie) is True
    assert kiosk_token_is_valid(None) is False

    await refresh_kiosk_settings(db)
    assert kiosk_password_matches(STORED)
    assert kiosk_token_is_valid(cookie) is True
    assert kiosk_token_is_valid(None) is False


class _Sessions:
    """`AsyncSessionLocal()` handing out the test's own session."""

    def __init__(self, session):
        self.session = session

    def __call__(self):
        return self

    async def __aenter__(self):
        return self.session

    async def __aexit__(self, *_exc):
        return False


@pytest.mark.usefixtures("no_opt_in")
async def test_the_timer_unlocks_what_a_failed_startup_read_locked(db, monkeypatch):
    row = (
        await db.execute(select(KioskSettings).where(KioskSettings.id == 1))
    ).scalar_one_or_none()
    if row is None:
        db.add(KioskSettings(id=1, password_hash=hash_secret(STORED), version_tag="tag-timer"))
    else:
        row.password_hash = hash_secret(STORED)
        row.version_tag = "tag-timer"
    await db.flush()

    await refresh_kiosk_settings(_BrokenSession())
    assert not kiosk_password_is_set()

    monkeypatch.setattr(kiosk_service, "AsyncSessionLocal", _Sessions(db))
    await kiosk_service.reload_kiosk_settings()

    assert kiosk_password_is_set()
    assert kiosk_password_matches(STORED)
    assert kiosk_token_is_valid(create_kiosk_token()) is True


@pytest.mark.usefixtures("no_opt_in")
async def test_the_timer_keeps_the_last_password_through_a_bad_read(db, monkeypatch):
    await _store_row(db, hash_secret(STORED))
    cookie = create_kiosk_token()

    monkeypatch.setattr(kiosk_service, "AsyncSessionLocal", _Sessions(_BrokenSession()))
    await kiosk_service.reload_kiosk_settings()

    assert kiosk_token_is_valid(cookie) is True


async def test_the_timer_re_raises_what_it_did_not_expect(monkeypatch):
    """Invariant 22: a job that swallows its exception defeats `job_guard`."""

    def no_session():
        raise RuntimeError("no session factory")

    monkeypatch.setattr(kiosk_service, "AsyncSessionLocal", no_session)
    with pytest.raises(RuntimeError):
        await kiosk_service.reload_kiosk_settings()
