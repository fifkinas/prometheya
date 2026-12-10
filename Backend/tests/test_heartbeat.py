"""The pulse out of the plant, and the alarm for the failures that are quiet.

A dead man's switch is only worth having if a pulse means what it says. The
failure it exists for — 24.08.2026, the server unreachable while every
container reported healthy — is one that nothing inside the factory can
report, so the direction is reversed and silence becomes the alarm.

The second half is finding C-8: the rate limiter fails open when Redis is
gone, on purpose, so the plant keeps working — and the protection against
password guessing switches itself off with nothing but a line in a log file
inside a container to say so.
"""

import contextlib
import json
import uuid
from datetime import UTC, datetime, timedelta

import httpx
import pytest
import pytest_asyncio

from core import http
from core.redis_client import redis_client
from database.models import BatteryCell, CatalogMediaJob
from services import (
    health_service,
    heartbeat,
    model_jobs,
    power_watch,
    station_watch,
    table_printer_alert,
)

pytestmark = pytest.mark.db

WATCHDOG_URL = "https://hc.example/ping/abc"

ALL_WELL = {"database": True, "redis": True, "scheduler": True}
REDIS_GONE = {"database": True, "redis": False, "scheduler": True}
DB_GONE = {"database": False, "redis": True, "scheduler": True}


@pytest_asyncio.fixture(autouse=True)
async def live_redis_connection():
    """Same reasoning as in test_health.py: the client pools per event loop."""
    with contextlib.suppress(RuntimeError):
        await redis_client.connection_pool.disconnect()
    yield
    with contextlib.suppress(RuntimeError):
        await redis_client.connection_pool.disconnect()


@pytest.fixture(autouse=True)
def forget_what_was_reported():
    """
    The watch remembers across calls on purpose — that is what stops a message
    a minute. Tests must not inherit each other's memory of it.
    """
    heartbeat._reset_component_watch()
    yield
    heartbeat._reset_component_watch()


@pytest.fixture(autouse=True)
def fresh_vault_copy(tmp_path, monkeypatch):
    """«В-32»: a night's sealed copy an hour old, so only the tests about it hear about it."""
    from core.timeutils import now_kyiv
    from services import vault_backup

    folder = tmp_path / "vault-backups"
    folder.mkdir()
    sealed = (now_kyiv() - timedelta(hours=1)).isoformat(timespec="seconds")
    (folder / vault_backup.LATEST_META).write_text(
        json.dumps({"stamp": "x", "sealed_at": sealed}), encoding="utf-8"
    )
    monkeypatch.setattr(vault_backup, "VAULT_BACKUPS_DIR", folder)
    return folder


class RecordingClient:
    """Stands in for the shared httpx client and remembers what it was asked."""

    def __init__(self, raises: Exception | None = None):
        self.urls: list[str] = []
        self.raises = raises

    async def get(self, url, timeout=None):
        self.urls.append(url)
        if self.raises:
            raise self.raises
        return httpx.Response(200, request=httpx.Request("GET", url))


@pytest.fixture
def watchdog(monkeypatch):
    client = RecordingClient()
    monkeypatch.setattr(http, "get_client", lambda: client)
    return client


@pytest.fixture
def sent(monkeypatch):
    """Every Telegram message this module tries to send."""
    messages: list[str] = []

    async def fake_recipients(code: str) -> set[str]:
        # «К-N17»: the audience is asked for by kind now, and this module sends
        # exactly one. A stub that ignored the argument would hide a caller
        # asking for the wrong kind — and every preference would apply to the
        # wrong message with nothing on screen to say so.
        assert code == "component_down"
        return {"1001"}

    async def fake_notify(chat_ids, text, document=None):
        messages.append(text)

    monkeypatch.setattr(heartbeat, "management_chat_ids", fake_recipients)
    monkeypatch.setattr(heartbeat, "notify_chats", fake_notify)
    return messages


# --- the pulse -------------------------------------------------------------


async def test_nothing_is_pinged_at_all_without_a_url(monkeypatch, watchdog):
    monkeypatch.delenv("HEARTBEAT_URL", raising=False)

    # «И-14»: no ping is None, so the uplink witness runs its own probe.
    assert await heartbeat.send_heartbeat(ALL_WELL) is None

    assert watchdog.urls == []


async def test_a_healthy_backend_pings(monkeypatch, watchdog):
    monkeypatch.setenv("HEARTBEAT_URL", WATCHDOG_URL)

    assert await heartbeat.send_heartbeat(ALL_WELL) is True

    assert watchdog.urls == [WATCHDOG_URL]


async def test_a_backend_that_lost_its_database_stays_silent(monkeypatch, watchdog):
    """
    The test this file exists for.

    A pulse sent while the database is unreachable keeps the watchdog quiet
    through exactly the outage it was bought to catch — and it would look fine
    on every screen anyone thought to check.
    """
    monkeypatch.setenv("HEARTBEAT_URL", WATCHDOG_URL)

    await heartbeat.send_heartbeat(DB_GONE)

    assert watchdog.urls == []


async def test_a_flickering_uplink_does_not_raise(monkeypatch):
    """
    The documented exception to invariant 22.

    Re-raising here would reach job_guard, which Telegrams management — every
    minute the plant uplink flickers. The missing ping already tells the
    watchdog everything it needs, so this one is logged and swallowed.
    """
    monkeypatch.setenv("HEARTBEAT_URL", WATCHDOG_URL)
    client = RecordingClient(raises=httpx.ConnectError("network is unreachable"))
    monkeypatch.setattr(http, "get_client", lambda: client)

    # The answer is the minute's uplink look: a ping that did not arrive is «down».
    assert await heartbeat.send_heartbeat(ALL_WELL) is False

    assert client.urls == [WATCHDOG_URL]


# --- the alarm -------------------------------------------------------------


async def test_a_healthy_start_is_not_news(sent):
    await heartbeat.report_component_changes(ALL_WELL)

    assert sent == []


async def test_redis_going_down_is_said_out_loud(sent):
    """C-8. Until now this was a log line inside a container and nothing else."""
    await heartbeat.report_component_changes(ALL_WELL)
    await heartbeat.report_component_changes(REDIS_GONE)

    assert len(sent) == 1
    assert "Redis" in sent[0]
    # Named in terms the owner can act on, not by the component's code name.
    assert "захист від підбору пароля" in sent[0]


async def test_it_does_not_repeat_itself_every_minute(sent):
    """
    The reason this reports transitions and not states. A message a minute is
    a message nobody reads, which would leave the plant where C-8 found it,
    only louder.
    """
    await heartbeat.report_component_changes(ALL_WELL)
    for _ in range(5):
        await heartbeat.report_component_changes(REDIS_GONE)

    assert len(sent) == 1


async def test_coming_back_is_reported_too(sent):
    await heartbeat.report_component_changes(ALL_WELL)
    await heartbeat.report_component_changes(REDIS_GONE)
    await heartbeat.report_component_changes(ALL_WELL)

    assert len(sent) == 2
    assert "відновилося" in sent[1]


async def test_a_second_component_failing_is_a_new_message(sent):
    await heartbeat.report_component_changes(ALL_WELL)
    await heartbeat.report_component_changes(REDIS_GONE)
    await heartbeat.report_component_changes({"database": False, "redis": False, "scheduler": True})

    assert len(sent) == 2
    assert "база даних" in sent[1]


async def test_a_restart_into_a_broken_plant_still_reports(sent):
    """
    No healthy call first: the process has just started and the database is
    already gone. Treating «nothing seen yet» as «nothing was wrong» would
    make a restart erase the alarm.
    """
    await heartbeat.report_component_changes(DB_GONE)

    assert len(sent) == 1
    assert "база даних" in sent[0]


async def test_a_restart_does_not_announce_a_recovery_nobody_heard_about(sent):
    heartbeat._reset_component_watch()

    await heartbeat.report_component_changes(ALL_WELL)

    assert sent == []


# --- the two halves together ----------------------------------------------


async def test_one_look_drives_both_halves(monkeypatch, watchdog, sent):
    """
    `pulse` takes a single snapshot. Two would mean two round trips to Postgres
    and Redis every minute for the same question, and could answer it two
    different ways in one breath.

    The snapshot here is the real one, not a stub: ASGITransport never runs the
    lifespan, so the scheduler genuinely is not running, and both halves must
    act on that — no ping, and one alarm naming the scheduler.
    """
    monkeypatch.setenv("HEARTBEAT_URL", WATCHDOG_URL)
    assert (await health_service.health_snapshot())["scheduler"] is False

    await heartbeat.pulse()

    assert watchdog.urls == []
    assert len(sent) == 1
    assert "планувальник" in sent[0]


# --- the model worker («Р-25») ----------------------------------------------


class _Handle:
    """`async with AsyncSessionLocal() as db`, handing back the test's session."""

    def __init__(self, session):
        self._session = session

    async def __aenter__(self):
        return self._session

    async def __aexit__(self, *exc):
        return False


@pytest_asyncio.fixture
async def queue(db, monkeypatch):
    """The worker check reads the test's session; no worker has said it is alive."""
    monkeypatch.setattr(model_jobs, "AsyncSessionLocal", lambda: _Handle(db))
    await redis_client.delete(model_jobs.WORKER_ALIVE_KEY)
    yield db
    await redis_client.delete(model_jobs.WORKER_ALIVE_KEY)


@pytest.fixture
def quiet_watches(monkeypatch):
    """The station, table-printer and power watches ride the same pulse, not under test here."""

    async def nothing() -> None:
        return None

    monkeypatch.setattr(station_watch, "watch_stations", nothing)
    monkeypatch.setattr(table_printer_alert, "check_shift_start", nothing)
    monkeypatch.setattr(table_printer_alert, "check_pending", nothing)
    monkeypatch.setattr(power_watch, "watch_power", nothing)


@pytest.fixture
def plant_up(monkeypatch, quiet_watches):
    async def all_well() -> dict[str, bool]:
        return dict(ALL_WELL)

    monkeypatch.setattr(heartbeat, "health_snapshot", all_well)


async def a_job(db, *, status: str = "queued", waited_minutes: int = 0) -> CatalogMediaJob:
    cell = BatteryCell(code=f"H{uuid.uuid4().hex[:6].upper()}", form_factor="21700")
    db.add(cell)
    await db.flush()
    started = {"started_at": datetime.now(UTC)} if status == "processing" else {}
    job = CatalogMediaJob(
        cell_id=cell.id,
        status=status,
        size_in=1024,
        original_name="pack.glb",
        created_at=datetime.now(UTC) - timedelta(minutes=waited_minutes),
        **started,
    )
    db.add(job)
    await db.flush()
    return job


async def test_an_empty_queue_never_asks_about_the_worker(queue):
    assert await model_jobs.worker_check() is None


async def test_a_job_queued_a_moment_ago_is_not_waiting_yet(queue):
    await a_job(queue)

    assert await model_jobs.worker_check() is None


async def test_a_job_being_compressed_is_not_waiting(queue):
    await a_job(queue, status="processing", waited_minutes=10)

    assert await model_jobs.worker_check() is None


async def test_a_job_left_in_the_queue_with_no_worker_is_said_out_loud(queue, plant_up, sent):
    """
    The case the component exists for: the upload went through, the uploader
    read «кілька хвилин», and nothing is running that will ever pick it up.
    """
    await a_job(queue, waited_minutes=3)

    assert await model_jobs.worker_check() is False
    await heartbeat.pulse()

    assert len(sent) == 1
    assert "обробник 3D-моделей" in sent[0]


async def test_a_live_worker_with_a_queue_ahead_of_it_is_quiet(queue, plant_up, sent):
    await a_job(queue, waited_minutes=3)
    await redis_client.set(model_jobs.WORKER_ALIVE_KEY, "1", ex=90)

    await heartbeat.pulse()

    assert sent == []


async def test_the_worker_is_not_asked_while_redis_is_down(monkeypatch, quiet_watches, sent):
    """Its key lives in Redis: the outage is already on the list, once."""
    asked: list[bool] = []

    async def redis_gone() -> dict[str, bool]:
        return dict(REDIS_GONE)

    async def worker_check() -> bool:
        asked.append(True)
        return False

    monkeypatch.setattr(heartbeat, "health_snapshot", redis_gone)
    monkeypatch.setattr(model_jobs, "worker_check", worker_check)

    await heartbeat.pulse()

    assert asked == []
    assert len(sent) == 1
    assert "обробник" not in sent[0]


async def test_a_failing_worker_check_does_not_stop_the_pulse(
    monkeypatch, watchdog, plant_up, sent
):
    """The worker never decides whether the watchdog hears that the plant is up."""
    monkeypatch.setenv("HEARTBEAT_URL", WATCHDOG_URL)

    async def broken() -> bool:
        raise RuntimeError("the queue could not be read")

    monkeypatch.setattr(model_jobs, "worker_check", broken)

    await heartbeat.pulse()

    assert watchdog.urls == [WATCHDOG_URL]
    assert sent == []


# --- the table printer's queue («ПГ-7») ---------------------------------------


async def test_the_pending_printer_pass_runs_after_the_shift_check_and_never_stops_the_pulse(
    monkeypatch, watchdog, plant_up, sent
):
    """A seat due the same minute as the morning list finds the list's keys already written."""
    monkeypatch.setenv("HEARTBEAT_URL", WATCHDOG_URL)
    order: list[str] = []

    async def shift_check() -> int:
        order.append("shift")
        return 0

    async def broken_pending() -> int:
        order.append("pending")
        raise ConnectionError("redis is down")

    async def power() -> None:
        order.append("power")

    monkeypatch.setattr(table_printer_alert, "check_shift_start", shift_check)
    monkeypatch.setattr(table_printer_alert, "check_pending", broken_pending)
    monkeypatch.setattr(power_watch, "watch_power", power)

    await heartbeat.pulse()

    assert order == ["shift", "pending", "power"]
    assert watchdog.urls == [WATCHDOG_URL]
    assert sent == []


# --- the password vault («И-5a») ----------------------------------------------

VAULT_URL = "http://vault/vault/alive"


class VaultClient(RecordingClient):
    """The watchdog answers 200; the vault answers what the test says, or raises."""

    def __init__(self, vault_status: int | None):
        super().__init__()
        self.vault_status = vault_status

    async def get(self, url, timeout=None):
        if url != VAULT_URL:
            return await super().get(url, timeout)
        self.urls.append(url)
        if self.vault_status is None:
            raise httpx.ConnectError("Name or service not known")
        return httpx.Response(self.vault_status, request=httpx.Request("GET", url))


async def test_no_vault_url_never_asks_the_vault(monkeypatch, plant_up, sent):
    client = VaultClient(502)
    monkeypatch.setattr(http, "get_client", lambda: client)
    monkeypatch.delenv("VAULT_ALIVE_URL", raising=False)
    monkeypatch.delenv("HEARTBEAT_URL", raising=False)

    await heartbeat.pulse()

    assert client.urls == []
    assert sent == []


async def test_a_live_vault_is_quiet(monkeypatch, plant_up, sent):
    client = VaultClient(200)
    monkeypatch.setattr(http, "get_client", lambda: client)
    monkeypatch.setenv("VAULT_ALIVE_URL", VAULT_URL)

    await heartbeat.pulse()

    assert VAULT_URL in client.urls
    assert sent == []


@pytest.mark.parametrize("status", [502, None], ids=["502", "unreachable"])
async def test_a_vault_that_is_down_is_said_and_the_plant_still_pings(
    monkeypatch, plant_up, sent, status
):
    """The vault decides a Telegram line, never the watchdog's «the plant is up»."""
    client = VaultClient(status)
    monkeypatch.setattr(http, "get_client", lambda: client)
    monkeypatch.setenv("VAULT_ALIVE_URL", VAULT_URL)
    monkeypatch.setenv("HEARTBEAT_URL", WATCHDOG_URL)

    await heartbeat.pulse()

    assert WATCHDOG_URL in client.urls, "a vault that is down must not silence the watchdog"
    assert len(sent) == 1
    assert "сховище паролів" in sent[0]


async def test_a_vault_check_that_breaks_never_stops_the_pulse(monkeypatch, plant_up, sent):
    class Broken(RecordingClient):
        async def get(self, url, timeout=None):
            if url == VAULT_URL:
                raise RuntimeError("the client is closed")
            return await super().get(url, timeout)

    client = Broken()
    monkeypatch.setattr(http, "get_client", lambda: client)
    monkeypatch.setenv("VAULT_ALIVE_URL", VAULT_URL)
    monkeypatch.setenv("HEARTBEAT_URL", WATCHDOG_URL)

    await heartbeat.pulse()

    assert client.urls == [WATCHDOG_URL]
    assert len(sent) == 1 and "сховище паролів" in sent[0]


# --- the vault's sealed copy («В-32») -----------------------------------------


async def test_a_missing_vault_copy_is_said_by_name(monkeypatch, plant_up, sent, fresh_vault_copy):
    """A sidecar that ran (its «sidecar.started» there) and left no copy is down."""
    from services import vault_backup

    client = VaultClient(200)
    monkeypatch.setattr(http, "get_client", lambda: client)
    monkeypatch.setenv("VAULT_ALIVE_URL", VAULT_URL)
    (fresh_vault_copy / "latest.meta.json").unlink()
    (fresh_vault_copy / vault_backup.SIDECAR_STARTED).write_text(
        "2026-10-24T15:47:00+03:00\n", encoding="ascii"
    )

    await heartbeat.pulse()

    assert len(sent) == 1
    assert "копії сховища паролів немає" in sent[0]
    assert "docker logs prometheya_vault_backup" in sent[0]
    assert heartbeat.vault_copy_state() == ("down", heartbeat._vault_copy_words)


async def test_no_key_yet_is_not_configured_and_never_an_alarm(
    monkeypatch, plant_up, sent, fresh_vault_copy
):
    """«И-5a-quiet»: before «Ш-15» the sidecar never ran -- yellow on the card, no Telegram."""
    client = VaultClient(200)
    monkeypatch.setattr(http, "get_client", lambda: client)
    monkeypatch.setenv("VAULT_ALIVE_URL", VAULT_URL)
    (fresh_vault_copy / "latest.meta.json").unlink()
    assert list(fresh_vault_copy.iterdir()) == [], "the volume of a sidecar that never ran"
    heartbeat._vault_copy_words = "left over from an earlier look"

    await heartbeat.pulse()

    assert sent == []
    assert heartbeat.vault_copy_check() is None
    assert heartbeat._vault_copy_words is None
    state, words = heartbeat.vault_copy_state() or ("", "")
    assert state == "not_configured"
    assert words == heartbeat.VAULT_COPY_NOT_CONFIGURED
    assert "не налаштовано" in words and "Ш-15" in words and "VAULT_BACKUP_PUBLIC_KEY" in words


async def test_a_fresh_copy_is_ok_with_its_time(monkeypatch, fresh_vault_copy):
    monkeypatch.setenv("VAULT_ALIVE_URL", VAULT_URL)
    state, words = heartbeat.vault_copy_state() or ("", "")
    assert state == "ok" and words.startswith("остання копія сховища паролів: ")
    assert heartbeat.vault_copy_check() is True
    assert heartbeat._vault_copy_words is None


async def test_a_stale_vault_copy_names_its_last_night(
    monkeypatch, plant_up, sent, fresh_vault_copy
):
    from core.timeutils import now_kyiv

    client = VaultClient(200)
    monkeypatch.setattr(http, "get_client", lambda: client)
    monkeypatch.setenv("VAULT_ALIVE_URL", VAULT_URL)
    old = (now_kyiv() - timedelta(hours=27)).replace(second=0, microsecond=0)
    (fresh_vault_copy / "latest.meta.json").write_text(
        json.dumps({"stamp": "x", "sealed_at": old.isoformat()}), encoding="utf-8"
    )

    await heartbeat.pulse()
    await heartbeat.pulse()

    assert len(sent) == 1, "a transition, not a message a minute"
    assert f"копія сховища не робилася з {old:%d.%m.%Y %H:%M}" in sent[0]
    assert heartbeat.vault_copy_state() == (
        "down",
        f"копія сховища не робилася з {old:%d.%m.%Y %H:%M}",
    )


async def test_no_vault_url_never_watches_the_copy(monkeypatch, plant_up, sent, fresh_vault_copy):
    monkeypatch.delenv("VAULT_ALIVE_URL", raising=False)
    (fresh_vault_copy / "latest.meta.json").unlink()

    assert heartbeat.vault_copy_state() is None
    assert heartbeat.vault_copy_check() is None
    await heartbeat.pulse()

    assert sent == []
