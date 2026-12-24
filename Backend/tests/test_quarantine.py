"""`QUARANTINE=1`: a backend that reads and answers and sends nothing («И-2a»).

The warm standby starts the whole stack every night against a copy of the
plant's database, holding the plant's `.env` -- the bot token, the Drive token,
the watchdog's URL. Started as it is, that backend would run the 17:40 export
and the 04:00 backup a second time against a stale copy and write the results
to the real Drive and the real Telegram (docs/staging.md: the reason staging
has no backend at all). The flag is what makes the nightly start harmless, so
every door it shuts is pinned here, one by one, and so is the other half: with
the flag unset nothing changes.
"""

import asyncio
import contextlib
import io
import json
import logging
import os
from pathlib import Path

import httpx
import pytest
import pytest_asyncio
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from core import observability
from core.quarantine import QUARANTINE_BANNER, QuarantineRefusalError, is_quarantined
from core.redis_client import redis_client
from services import export_job, gdrive_service, health_service, heartbeat
from services import telegram_service as tg

# The bot module exits at import without a token (auth_bot.py:45-47); the
# value is never used to reach Telegram -- `bot.polling` is replaced below.
os.environ.setdefault("AUTH_BOT_TOKEN", "123456:TEST-TOKEN")

import auth_bot

# The real `send_message` is the thing under test, so the suite-wide stub in
# conftest steps aside; every HTTP client below is a recording fake, so nothing
# reaches the network either way.
pytestmark = [pytest.mark.db, pytest.mark.own_transport]


@pytest.fixture
def quarantined(monkeypatch):
    monkeypatch.setenv("QUARANTINE", "1")


@pytest.fixture
def not_quarantined(monkeypatch):
    monkeypatch.delenv("QUARANTINE", raising=False)


@pytest_asyncio.fixture(autouse=True)
async def live_redis_connection():
    """Same reasoning as in test_health.py: the client pools per event loop."""
    with contextlib.suppress(RuntimeError):
        await redis_client.connection_pool.disconnect()
    yield
    with contextlib.suppress(RuntimeError):
        await redis_client.connection_pool.disconnect()


class RecordingClient:
    """Stands in for the shared httpx client and remembers every request."""

    def __init__(self) -> None:
        self.requests: list[tuple[str, str]] = []

    async def get(self, url, **_kwargs):
        self.requests.append(("GET", url))
        return httpx.Response(200, request=httpx.Request("GET", url))

    async def post(self, url, **_kwargs):
        self.requests.append(("POST", url))
        return httpx.Response(200, request=httpx.Request("POST", url))


@pytest.fixture
def outbound(monkeypatch) -> RecordingClient:
    """Every module here takes the process-wide client from core.http."""
    from core import http

    client = RecordingClient()
    monkeypatch.setattr(http, "get_client", lambda: client)
    return client


# --- the flag itself ---------------------------------------------------------


@pytest.mark.parametrize("value", ["1", "true", "yes", "on", "TRUE", " 1 ", "standby"])
def test_any_set_value_but_an_explicit_off_is_on(monkeypatch, value):
    """
    Fails toward silence: a typo in the override («ture») must not be the
    night the standby sends the export. Only the five spellings of «off» and
    an empty value mean off.
    """
    monkeypatch.setenv("QUARANTINE", value)
    assert is_quarantined() is True


@pytest.mark.parametrize("value", ["", "0", "false", "no", "off", "OFF", " 0 "])
def test_the_spellings_of_off_are_off(monkeypatch, value):
    monkeypatch.setenv("QUARANTINE", value)
    assert is_quarantined() is False


def test_unset_is_off(not_quarantined):
    assert is_quarantined() is False


def test_the_flag_is_read_at_every_call_not_at_import(monkeypatch):
    """One process, both states: nothing caches it at import time."""
    monkeypatch.delenv("QUARANTINE", raising=False)
    assert is_quarantined() is False
    monkeypatch.setenv("QUARANTINE", "1")
    assert is_quarantined() is True


# --- Telegram ----------------------------------------------------------------


async def test_telegram_sends_nothing_and_says_so(quarantined, outbound, monkeypatch, caplog):
    monkeypatch.setattr(tg, "BOT_TOKEN", "test-token")
    text = "Звіт за 03.10 надіслано на Drive. " + "Довгий хвіст, якого в журналі бути не має. " * 3

    with caplog.at_level(logging.WARNING, logger="prometheya"):
        assert await tg.send_message("4242", text, context="EXPORT") is False

    assert outbound.requests == []
    line = next(r.getMessage() for r in caplog.records if "[КАРАНТИН]" in r.getMessage())
    assert "4242" in line
    assert "[EXPORT]" in line
    # The first 60 characters, so the log says what would have gone -- and no
    # more, so a whole report never lands in a log file.
    assert text[:60] in line
    assert text[:61] not in line


async def test_telegram_sends_as_today_without_the_flag(not_quarantined, outbound, monkeypatch):
    monkeypatch.setattr(tg, "BOT_TOKEN", "test-token")

    assert await tg.send_message("4242", "Зміну закрито") is True

    assert len(outbound.requests) == 1
    assert outbound.requests[0][1].endswith("/sendMessage")


# --- Google Drive --------------------------------------------------------------


# A real-shaped folder id: the prune checks the id before anything else it does.
DRIVE_FOLDER = "1AbCdEfGhIjKlMnOpQrStUv"


@pytest.fixture
def drive_never_built(monkeypatch):
    """A refusal that came after `build` would already have read the key or the token."""

    def refuse(*_args, **_kwargs):
        raise AssertionError("the Drive client was built under QUARANTINE")

    monkeypatch.setattr(gdrive_service, "build", refuse)
    monkeypatch.setattr(gdrive_service.Credentials, "from_authorized_user_file", refuse)
    monkeypatch.setattr(
        gdrive_service.service_account.Credentials, "from_service_account_file", refuse
    )


DRIVE_CALLS = pytest.mark.parametrize(
    "call",
    [
        lambda: gdrive_service.upload_excel_to_drive(io.BytesIO(b"PK"), "zvit.xlsx", DRIVE_FOLDER),
        lambda: gdrive_service.mark_file_superseded("file-id", "zvit.xlsx"),
        lambda: gdrive_service.upload_backup_to_drive(io.BytesIO(b"x"), "b.sql.enc", DRIVE_FOLDER),
        # Before its `try` on purpose: inside it the broad `except` would turn
        # the refusal into «0 removed» and the caller would log a success.
        lambda: gdrive_service.prune_old_backups(DRIVE_FOLDER),
    ],
    ids=["upload_excel", "mark_superseded", "upload_backup", "prune"],
)


@DRIVE_CALLS
def test_every_drive_call_is_refused_before_a_byte_leaves(quarantined, drive_never_built, call):
    with pytest.raises(QuarantineRefusalError, match="QUARANTINE"):
        call()


@DRIVE_CALLS
def test_a_planted_key_is_never_read_under_quarantine(
    quarantined, drive_never_built, monkeypatch, tmp_path, call
):
    """«И-7a»: with the account's key in place the refusal still comes first."""
    key = tmp_path / "service-account.json"
    key.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(gdrive_service, "SA_FILE", key)

    with pytest.raises(QuarantineRefusalError, match="QUARANTINE"):
        call()


def test_the_cards_drive_identity_answers_under_quarantine(
    quarantined, drive_never_built, monkeypatch, tmp_path
):
    """identity() reads a file and reaches nothing, so the standby's card says what it holds."""
    key = tmp_path / "service-account.json"
    # A key made for this run: identity() runs the loader on the file (parsing
    # only), so an address alone would read as unreadable.
    pem = (
        rsa.generate_private_key(public_exponent=65537, key_size=2048)
        .private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        .decode("ascii")
    )
    key.write_text(
        json.dumps(
            {
                "client_email": "backup@plant.iam.gserviceaccount.com",
                "private_key": pem,
                "token_uri": "https://oauth2.googleapis.com/token",
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(gdrive_service, "SA_FILE", key)

    assert gdrive_service.identity()["email"] == "backup@plant.iam.gserviceaccount.com"


def test_the_refusal_is_a_runtime_error(quarantined, drive_never_built):
    """The design's word: callers that catch RuntimeError still stop."""
    with pytest.raises(RuntimeError):
        gdrive_service.prune_old_backups(DRIVE_FOLDER)


def test_drive_is_reached_as_today_without_the_flag(not_quarantined, monkeypatch, tmp_path):
    """No credential on a test machine: the old early return, not the refusal."""
    monkeypatch.setattr(gdrive_service, "SA_FILE", tmp_path / "absent-key.json")
    monkeypatch.setattr(gdrive_service, "TOKEN_FILE", tmp_path / "absent.json")
    assert gdrive_service.prune_old_backups(DRIVE_FOLDER) == 0


# --- the watchdog ----------------------------------------------------------------

ALL_WELL = {"database": True, "redis": True, "scheduler": True}


async def test_the_watchdog_is_never_pinged(quarantined, outbound, monkeypatch):
    """The standby carries the plant's URL; its ping would hide the plant's death."""
    monkeypatch.setenv("HEARTBEAT_URL", "https://hc.example/ping/abc")

    await heartbeat.send_heartbeat(ALL_WELL)

    assert outbound.requests == []


async def test_the_watchdog_is_pinged_as_today_without_the_flag(
    not_quarantined, outbound, monkeypatch
):
    monkeypatch.setenv("HEARTBEAT_URL", "https://hc.example/ping/abc")

    await heartbeat.send_heartbeat(ALL_WELL)

    assert outbound.requests == [("GET", "https://hc.example/ping/abc")]


# --- the office paper copy, removed («M2-33») ------------------------------------------


def test_the_export_pushes_no_paper_copy_anywhere():
    """The 17:40 plain-HTTP push of the workbook to `PRINT_AGENT_URL` is gone.

    Removed at the owner's word on 14.11.2026 (finding F19): nobody printed it,
    and the address was whatever LAN box held it by DHCP. Pinned so the push
    cannot come back quietly -- neither the function, the setting, nor the route.
    """
    assert not hasattr(export_job, "_send_print_copy")
    assert not hasattr(export_job, "PRINT_AGENT_URL")
    source = Path(export_job.__file__).read_text(encoding="utf-8")
    assert "print_excel" not in source
    assert "PRINT_AGENT_URL" not in source


# --- Sentry -------------------------------------------------------------------------


@pytest.fixture
def sentry_calls(monkeypatch):
    import sentry_sdk

    calls: list[str] = []
    monkeypatch.setattr(sentry_sdk, "init", lambda **_kwargs: calls.append("init"))
    monkeypatch.setattr(sentry_sdk, "capture_exception", lambda *_a, **_k: calls.append("capture"))
    monkeypatch.setattr(observability, "SENTRY_DSN", "https://public@sentry.invalid/1")
    return calls


def test_sentry_is_not_initialised(quarantined, sentry_calls):
    """A standby's errors would land in the plant's project as the plant's."""
    assert observability.init_sentry() is False
    assert sentry_calls == []


def test_a_job_failure_is_not_reported(quarantined, sentry_calls):
    observability.report(RuntimeError("копія впала"), job="backup")
    assert sentry_calls == []


def test_sentry_starts_as_today_without_the_flag(not_quarantined, sentry_calls):
    assert observability.init_sentry() is True
    assert sentry_calls == ["init"]


# --- /health ----------------------------------------------------------------------------


async def test_health_is_200_and_names_the_quarantine(quarantined, client):
    """
    No `scheduler_running` fixture: the scheduler is off on purpose, and a
    stack that cannot start it on purpose is healthy on purpose -- the
    rehearsal's `curl -sf /health` depends on this 200.
    """
    resp = await client.get("/health")

    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["checks"] == {"database": "ok", "redis": "ok", "scheduler": "quarantine"}


async def test_a_refused_database_is_still_503_in_quarantine(quarantined, client, monkeypatch):
    """The flag excuses the scheduler and nothing else."""

    async def refused() -> bool:
        raise OSError("connection refused")

    monkeypatch.setattr(health_service, "_database_answers", refused)

    resp = await client.get("/health")

    assert resp.status_code == 503
    assert resp.json()["checks"] == {"database": "fail", "redis": "ok", "scheduler": "quarantine"}


async def test_a_missing_scheduler_is_still_503_without_the_flag(not_quarantined, client):
    resp = await client.get("/health")

    assert resp.status_code == 503
    assert resp.json()["checks"]["scheduler"] == "fail"


# --- the lifespan: no scheduler, no printer poller, a CRITICAL line -------------------


@pytest.fixture
def lifespan_parts(monkeypatch):
    """
    The lifespan with its database reads stubbed out: what is under test is
    which background work it starts, not the registries it fills (those are
    pinned elsewhere, and filling them here would leak into the next test).
    """
    import main

    started: list[str] = []

    async def nothing(*_args, **_kwargs):
        return None

    async def idle_print_worker():
        await asyncio.Event().wait()

    async def recorded_condition_poller():
        started.append("condition_poller")
        await asyncio.Event().wait()

    for name in (
        "refresh_roles",
        "refresh_specs",
        "refresh_printers",
        "refresh_kiosk_settings",
        "close_stale_bindings",
        "record_backend_start",
    ):
        monkeypatch.setattr(main, name, nothing)
    monkeypatch.setattr(main, "kiosk_gate_report", lambda: None)
    monkeypatch.setattr(main, "print_worker", idle_print_worker)
    monkeypatch.setattr(main, "condition_poller", recorded_condition_poller)
    monkeypatch.setattr(main, "start_scheduler", lambda: started.append("scheduler"))
    return main, started


async def _run_lifespan(main) -> None:
    async with main.lifespan(main.app):
        # One turn of the loop, so a task created at startup has begun.
        await asyncio.sleep(0)


async def test_the_lifespan_starts_neither_the_scheduler_nor_the_poller(
    quarantined, lifespan_parts, caplog
):
    main, started = lifespan_parts

    with caplog.at_level(logging.CRITICAL, logger="prometheya"):
        await _run_lifespan(main)

    assert started == []
    # Said on every start, and at CRITICAL: a plant box started with the flag
    # by mistake must not be quiet about it.
    assert any(
        r.levelno == logging.CRITICAL and r.getMessage() == QUARANTINE_BANNER
        for r in caplog.records
    )


async def test_the_lifespan_starts_both_as_today_without_the_flag(
    not_quarantined, lifespan_parts, caplog
):
    main, started = lifespan_parts

    with caplog.at_level(logging.CRITICAL, logger="prometheya"):
        await _run_lifespan(main)

    assert sorted(started) == ["condition_poller", "scheduler"]
    assert not any(r.getMessage() == QUARANTINE_BANNER for r in caplog.records)


# --- the bot -------------------------------------------------------------------------------


def test_the_bot_stays_dormant_without_polling(quarantined, monkeypatch, caplog):
    """
    Dormant, not exited: `restart: unless-stopped` would turn an exit into a
    loop writing the same line every second. The standby never starts the bot
    at all (docker-compose.standby.yml); this is the floor under a laptop.
    """
    dormant: list[bool] = []

    def refuse(*_args, **_kwargs):
        raise AssertionError("the bot reached Telegram under QUARANTINE")

    monkeypatch.setattr(auth_bot, "_stay_dormant", lambda: dormant.append(True))
    monkeypatch.setattr(auth_bot, "set_commands", refuse)
    monkeypatch.setattr(auth_bot.bot, "polling", refuse)

    with caplog.at_level(logging.CRITICAL, logger="prometheya"):
        auth_bot.run()

    assert dormant == [True]
    assert any(QUARANTINE_BANNER in r.getMessage() for r in caplog.records)


def _run_to_completion(coro):
    """`asyncio.run` without a real loop: every stub finishes in one step."""
    try:
        coro.send(None)
    except StopIteration as done:
        return done.value
    raise AssertionError("a stub awaited something")


def test_the_bot_polls_as_today_without_the_flag(not_quarantined, monkeypatch):
    ran: list[str] = []

    async def set_commands():
        ran.append("set_commands")

    async def polling(**_kwargs):
        ran.append("polling")

    monkeypatch.setattr(auth_bot, "_stay_dormant", lambda: ran.append("dormant"))
    monkeypatch.setattr(auth_bot, "set_commands", set_commands)
    monkeypatch.setattr(auth_bot.bot, "polling", polling)
    monkeypatch.setattr(auth_bot.asyncio, "run", _run_to_completion)

    auth_bot.run()

    assert ran == ["set_commands", "polling"]


def test_the_client_outwaits_telegrams_long_poll(not_quarantined, monkeypatch):
    """06.10.2026: a request timeout equal to the long-poll timeout cut every
    idle getUpdates at the second Telegram answered."""
    seen: dict = {}

    async def set_commands():
        pass

    async def polling(**kwargs):
        seen.update(kwargs)

    monkeypatch.setattr(auth_bot, "set_commands", set_commands)
    monkeypatch.setattr(auth_bot.bot, "polling", polling)
    monkeypatch.setattr(auth_bot.asyncio, "run", _run_to_completion)

    auth_bot.run()

    assert seen["timeout"] == auth_bot.LONG_POLL_SECONDS
    assert seen["request_timeout"] > seen["timeout"]
