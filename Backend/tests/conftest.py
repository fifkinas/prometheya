"""
Shared fixtures.

The rule this file exists to enforce: **a test may not leave anything behind in
the database**. Checks used to be written as one-off scripts that created a
shift and then deleted it themselves. That works right up until a test fails
halfway -- after which the database keeps the debris, and the next run sees
someone else's data and may pass or fail for reasons unrelated to the code.

So every test runs inside an outer transaction that is rolled back afterwards.
The application is free to call `db.commit()` inside a request -- thanks to
join_transaction_mode="create_savepoint" that releases a SAVEPOINT rather than
committing the outer transaction.
"""

import contextlib
import os
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

# JWT_SECRET_KEY is read when core.security is imported, and without it the
# application deliberately refuses to start. In the container it comes from .env;
# CI has neither a database nor secrets, so a test key is supplied -- it signs
# nothing but tokens inside the tests.
os.environ.setdefault("JWT_SECRET_KEY", "test-key-" + "0" * 32)
# «С-2»: a run into MOCK is refused unless the environment says this is a
# bench. The suite prints into MOCK everywhere; the refusal itself is tested by
# unsetting this per test.
os.environ.setdefault("PRINT_EMULATION_ALLOWED", "true")

from core import security
from core.passwords import hash_secret
from core.role_registry import BUILTIN_ROLES, password_2fa_roles, refresh_roles
from core.security import (
    PASSWORD_2FA_ROLES,
    create_access_token,
    create_session_token,
    session_expire_minutes,
)
from core.sessions import open_session
from core.timeutils import now_kyiv, today_kyiv
from database.config import engine, get_db
from database.models import Role, RolePermission, Worker
from main import app


@pytest.fixture(scope="session", autouse=True)
def a_fresh_rate_limit_budget():
    """
    The database is rolled back between tests. Redis is not.

    Rate-limit counters therefore survive the whole suite and the next run of
    it: run the suite three times inside ten minutes and the login tests start
    failing with a 429 that belongs to nobody, which reads like a broken
    change and is not one. `kiosk_budget` in test_network_policy.py has always
    cleared its own prefix for exactly this reason; this clears the rest, once,
    before the first test.

    Synchronous on purpose. A session-scoped async fixture would want a
    session-scoped event loop, and every async fixture here is function-scoped
    — the module-level redis client pools per loop and this is precisely the
    kind of entanglement that produces «Event loop is closed» a hundred tests
    later.
    """
    import redis as redis_sync

    client = redis_sync.from_url(os.getenv("REDIS_URL", "redis://localhost:6379/0"))
    try:
        # The budgets of numbers nobody holds are keyed by text, not by a row
        # that a new run creates afresh, so they outlive a run the same way.
        for pattern in ("rl:*", "fails:number:*", "rate:number:*", "lockout:number:*"):
            for key in client.scan_iter(pattern):
                client.delete(key)
    finally:
        client.close()


# The one first hex digit every uuid4() of the suite starts with. "a" because it
# is a letter: a tail can then never be all digits, and payroll numbers are
# digits only (`normalized_worker_code`), so no random tail can ever pass for
# one and add an unrelated collision to the one this fixture exists to force.
# It is also the digit the probe used when it found the run-434 family; the
# whole suite was proven green under "a" and under "0" (26.11.2026).
_FORCED_UUID_DIGIT = "a"


@pytest.fixture(scope="session", autouse=True)
def every_uuid_tail_starts_alike():
    """
    Every `uuid.uuid4()` drawn during a test starts with the same hex digit.

    The «similar person» guard («ДЛ-1a», `core/person_match._likely`) calls two
    names one person when the surnames match and the next words start with
    the same character. A test that names two people «Тест Табельний <tail>»
    therefore met the guard whenever two random tails began alike: one run in
    sixteen, and it surfaced first in a deploy gate (run 434, 25.11.2026).
    With the first digit forced, every such pair collides on its author's
    first run. The rest of the UUID stays random, so uniqueness is untouched.

    It patches the attribute, so `uuid.uuid4()` is covered and a name bound
    earlier by `from uuid import uuid4` is not; module-level draws made at
    collection time are not either. Session-scoped and restored at the end.
    """
    real_uuid4 = uuid.uuid4

    def forced_uuid4() -> uuid.UUID:
        return uuid.UUID(hex=_FORCED_UUID_DIGIT + real_uuid4().hex[1:])

    uuid.uuid4 = forced_uuid4  # type: ignore[assignment]
    try:
        yield
    finally:
        uuid.uuid4 = real_uuid4  # type: ignore[assignment]


@pytest_asyncio.fixture
async def hall_save_budget():
    """A fresh `hall_save` budget before each test that asks for it.

    `PUT /production/hall` counts 60 saves per address per ten minutes, the
    whole backend gate runs inside one such window, and every hall test shares
    127.0.0.1: once the hall and board modules together pass 60 saves, the
    later ones collect a 429 that belongs to nobody (dev CI 384, 24.10.2026).
    The session-wide clear above runs once, so this clears the one prefix per
    test, the way `kiosk_budget` in test_network_policy.py does for its own;
    the product limit stays as it is. Best-effort disconnect either side for
    the reason `kiosk_budget` gives: the module-level pool may hold a
    connection from a loop that has closed.
    """
    from core.redis_client import redis_client

    with contextlib.suppress(RuntimeError):
        await redis_client.connection_pool.disconnect()
    async for key in redis_client.scan_iter("rl:hall_save:*"):
        await redis_client.delete(key)
    yield
    with contextlib.suppress(RuntimeError):
        await redis_client.connection_pool.disconnect()


@pytest.fixture(autouse=True)
def a_redis_pool_that_belongs_to_this_loop():
    """The module-level redis client, emptied around every test.

    `core/redis_client.py` builds one asynchronous client at import time, and
    its pool binds each connection to the loop that first used it. `pytest.ini`
    sets `asyncio_default_fixture_loop_scope = function`, so every test gets a
    new loop and yesterday's connection belongs to one that is closed. Closing
    it raises `RuntimeError: Event loop is closed` -- at SETUP, which is why the
    failure lands on an innocent test and moves to a different one as the suite
    grows. It has been red on dev since 08.09.2026 for this reason alone: one
    error, zero failures, a different test name each week.

    29 test files disconnect the shared pool themselves, each with its own
    autouse copy. Nine wrap the call in `contextlib.suppress(RuntimeError)` and
    twenty do not, which is the whole reason the failure walks: a guarded file
    cannot report it, so it surfaces on the next unguarded one. That is the
    observed history -- `test_complaint_guards.py` on 11.09, then
    `test_kiosk_password_admin.py` on 12.09, with neither test changed in
    between. This fixture runs before all of them (a conftest autouse fixture
    is set up before a module-level one), so every copy, guarded or not, finds
    an already-emptied pool and has nothing left to raise on. The copies can
    then be deleted on their own, which is a separate change so that a green
    run proves this one did it.

    Synchronous, and `reset()` rather than `disconnect()`, for two separate
    reasons. `reset()` drops the pooled connection objects without awaiting and
    without touching the dead transport, so it cannot raise the error it is here
    to prevent. And a synchronous fixture is safe for the suite's many non-async
    tests: pytest-asyncio only awaits an async fixture for an async test, so an
    async one here would be collected but never run for the rest.
    """
    from core.redis_client import redis_client

    redis_client.connection_pool.reset()
    yield
    redis_client.connection_pool.reset()


@pytest.fixture(autouse=True)
def no_outbound_telegram(request, monkeypatch):
    """
    Nothing leaves the machine during a test run.

    This is not tidiness. `AUTH_BOT_TOKEN` in the container is the **factory's
    live bot**, and several of the paths under test notify admins in the
    background: closing a shift, syncing one, a login request. The suite was
    posting to api.telegram.org on every run -- the captured logs showed
    "[TG ЗВІТ] Telegram відмовив (400)", a 400 only because the fixtures' chat ids
    are fake. A test that happened to use a real `tg_chat_id` would have messaged
    the plant's management, and a failing CI network would have been
    indistinguishable from a failing test.

    Patched at `send_message`, which is the single point every outbound message
    goes through, including the scheduled ones and the export document.

    Tests marked `own_transport` are exempt: they replace httpx itself, so nothing
    reaches the network there either, and they need the real `send_message` --
    it is the thing under test.

    The stub answers True — "delivered", silently. It used to answer False,
    which was fine while every caller ignored the result; now the 2FA login
    refuses to proceed when its confirmation message fails, so a False here
    would 502 every management login in the suite. A test that needs the
    failure path patches `send_message` to False itself.
    """
    if "own_transport" in request.keywords:
        return

    import services.telegram_service as tg

    async def swallow(*args, **kwargs):
        return True

    monkeypatch.setattr(tg, "send_message", swallow)
    # Modules that imported the name directly hold their own reference.
    for module_name in ("services.scheduler_service", "services.offboarding"):
        module = __import__(module_name, fromlist=["send_message"])
        if hasattr(module, "send_message"):
            monkeypatch.setattr(module, "send_message", swallow)


@pytest.fixture(autouse=True)
def quality_checks_scheduled(monkeypatch):
    """«АВ-1»: the detached quality checks are recorded, never run, unless a test runs them.

    In the application a defect or a refused scan schedules a check that opens
    its own session (`quality_alerts.open_session`). Under the suite that
    session is another connection: it cannot see the rows the test's
    transaction holds, and a task left running past the test would outlive its
    event loop. Each scheduled check lands in this list instead -- `("defect",
    event_id)` or `("streak", workplace_id)` -- and the tests of the checks
    themselves call `check_defect` / `check_streak` with the test's session.
    """
    from services import quality_alerts

    scheduled: list[tuple[str, int]] = []
    monkeypatch.setattr(
        quality_alerts,
        "schedule_defect_check",
        lambda event_id: scheduled.append(("defect", event_id)),
    )
    monkeypatch.setattr(
        quality_alerts,
        "schedule_streak_check",
        lambda workplace_id: scheduled.append(("streak", workplace_id)),
    )
    return scheduled


@pytest.fixture(autouse=True)
def no_outbound_hik(request, monkeypatch):
    """Nothing reaches the Hik-Connect cloud during a test run («ХК-1»).

    The same reason as `no_outbound_telegram`: the container's `.env` holds the
    plant's **live** Hik keys, and every HR save in the suite queues a
    reconcile (`hik_sync.wake`). That run opens its own session, so it reads
    the committed settings -- switched off -- and stops; this makes sure that
    even a run that did go on would talk to an in-memory portal, not the one
    that opens the plant's door.

    `own_transport` tests are exempt: they replace httpx itself and need the
    real factory and the real gateway.
    """
    if "own_transport" in request.keywords:
        return

    from hik_fake import FakeHikGateway

    from services import door_event_source, hik_sync

    monkeypatch.setattr(hik_sync, "gateway_factory", lambda: FakeHikGateway())
    # «ХК-6»: the door's events by the poll go to an in-memory portal too.
    monkeypatch.setattr(
        door_event_source, "source_factory", lambda: door_event_source.FakeDoorEventSource()
    )


@pytest.fixture(autouse=True)
def no_ambient_quarantine(monkeypatch):
    """The suite decides the quarantine flag itself («И-2a»).

    `QUARANTINE=1` is read at every call (core/quarantine.py), so a machine that
    runs the suite with it set -- a laptop holding the plant's `.env`, which is
    exactly where the flag belongs -- would turn every `/health` test into a
    «quarantine» answer and every Telegram test into a refusal, for a reason
    that has nothing to do with the code. test_quarantine.py sets it per test.
    """
    monkeypatch.delenv("QUARANTINE", raising=False)


@pytest.fixture(autouse=True)
def no_outbound_drive(monkeypatch):
    """Nothing reaches Google Drive during a test run («И-7a»).

    The container mounts `Backend/secrets/` read-only at /app/secrets, and on
    a developer's machine that folder holds real Drive credentials. Every test
    therefore starts with both credential paths pointing at a folder that does
    not exist, so the chooser answers «none» -- and `build` itself refuses, so a
    test that planted a key and forgot to fake the client still gets no client
    (the upload ends with «клієнт Google Диску не створено»), never Google. The
    tests that need a credential plant their own under `tmp_path` and patch
    `build` with a recorder (tests/test_gdrive_service.py).
    """
    from services import gdrive_service

    nowhere = Path(__file__).resolve().parent / "no-such-drive-secrets"
    monkeypatch.setattr(gdrive_service, "SA_FILE", nowhere / "service-account.json")
    monkeypatch.setattr(gdrive_service, "TOKEN_FILE", nowhere / "token.json")

    def refuse(*args, **kwargs):
        raise AssertionError("a test reached gdrive_service.build -- fake the Drive client")

    monkeypatch.setattr(gdrive_service, "build", refuse)


# Long before any frozen clock a test uses.
WITNESSES_SINCE = datetime(2000, 1, 1, tzinfo=UTC)


@pytest.fixture(autouse=True)
def no_uplink_probe(monkeypatch):
    """The uplink probe never connects, and both witnesses start long ago («И-14»).

    `uplink.probe` is a TCP connect to api.telegram.org:443 every minute; under
    the suite it answers «up» without a socket. The witnesses the device watch
    asks before it blames a device (`station_watch`, P-172 D3) are put at
    `WITNESSES_SINCE`, so a test of the watch's own rules sees a server that has
    been on the air all along. The tests of the witnesses set them themselves
    (tests/test_device_witnesses.py).
    """
    from services import station_watch, uplink

    async def answers() -> bool:
        return True

    monkeypatch.setattr(uplink, "probe", answers)
    monkeypatch.setattr(uplink, "_up_since", WITNESSES_SINCE)
    monkeypatch.setattr(uplink, "_down_since", None)
    monkeypatch.setattr(station_watch, "_heard_since", WITNESSES_SINCE)


@pytest.fixture(autouse=True)
def no_outbound_workspace(monkeypatch):
    """Nothing reaches the Google Workspace Directory API during a test run («И-5c»).

    The same shape as `no_outbound_drive`: the key path points at a folder that
    does not exist, the admin subject is unset, and `build` refuses -- so a
    test that planted a key and forgot to fake the client still gets an
    AssertionError, never a password changed on a real mailbox. The tests that
    need a client plant a key under `tmp_path`, set the subject and patch
    `build` and `_load_credentials` with fakes (tests/test_workspace_admin.py).
    """
    from services import workspace_admin

    nowhere = Path(__file__).resolve().parent / "no-such-workspace-secrets"
    monkeypatch.setattr(workspace_admin, "KEY_FILE", nowhere / "workspace.json")
    monkeypatch.delenv(workspace_admin.SUBJECT_ENV, raising=False)

    def refuse(*args, **kwargs):
        raise AssertionError("a test reached workspace_admin.build -- fake the Directory client")

    monkeypatch.setattr(workspace_admin, "build", refuse)


@pytest.fixture(autouse=True)
def no_outbound_anthropic(monkeypatch):
    """Nothing reaches api.anthropic.com during a test run («ПМ-1a»).

    The shape of `no_outbound_drive`: the key path points at a folder that does
    not exist, so the assistant reports itself unconfigured, and `make_client`
    refuses -- a test that planted a key and forgot to fake the client gets an
    answer that failed, never a request to the API. The tests that need answers
    plant a key under `tmp_path` and patch `make_client` with a scripted fake
    (tests/test_assistant.py).
    """
    from services import assistant

    nowhere = Path(__file__).resolve().parent / "no-such-assistant-secrets"
    monkeypatch.setattr(assistant, "KEY_FILE", nowhere / "anthropic_api_key")

    def refuse(*args, **kwargs):
        raise AssertionError("a test reached assistant.make_client -- fake the Claude client")

    monkeypatch.setattr(assistant, "make_client", refuse)


@pytest.fixture(autouse=True)
def no_kiosk_password(monkeypatch):
    """
    Every test starts with no kiosk password and the development opt-in on.

    With no password in force every gate is locked (M2-21a), so the suite, which
    is mostly tests of what lies behind those gates, runs as a developer's stack
    does. The lock itself is `test_kiosk_fail_closed.py`, which takes the flag
    off per test.

    The suite runs inside the backend container, against the plant's real
    `.env`. Once TABLET_KIOSK_PASSWORD is set there, every /ws test that asks
    for a QR would start getting `kiosk_locked` instead, and the whole
    WebSocket file would fail on the server while passing in CI, which has no
    .env at all. Tests that exercise the lock set the variable themselves.

    The database snapshot is cleared for the same reason: once one test runs
    `refresh_kiosk_settings`, the module-level snapshot outlives that test and
    would silently override every later monkeypatch of the variable — the
    snapshot is exactly what is DESIGNED to beat the env floor.
    """
    monkeypatch.delenv("TABLET_KIOSK_PASSWORD", raising=False)
    monkeypatch.setenv(security.KIOSK_OPEN_FLAG, "1")
    monkeypatch.delenv("APP_ENV", raising=False)
    monkeypatch.setattr(security, "_kiosk_snapshot", None)


@pytest.fixture(autouse=True)
def fresh_role_registry():
    """Every test starts on the shipped access map, and leaves it that way.

    The registry (core/role_registry.py) is module-level state: `lifespan` fills
    it in production, and ASGITransport does not run `lifespan`, so a test suite
    normally runs on BUILTIN_ROLES — which is the point, since that is the
    fallback everything must keep working on. But a test that edits a bundle
    calls `refresh_roles`, and without this the next test would inherit whatever
    that one left behind, including a role its own rolled-back transaction has
    already deleted.
    """
    from core import role_registry

    role_registry.reset_roles()
    yield
    role_registry.reset_roles()


@pytest.fixture(autouse=True)
def fresh_spec_registry():
    """Every test starts with an empty post-label cache, and leaves it that way.

    `core/spec_registry.py` is the same shape of module-level state as the two
    registries above, and it leaks the same way: `create_specialization` and
    `reload_role_registry` both call `refresh_specs`, so one test that adds a
    post fills the cache with slug→label pairs whose rows are rolled back the
    moment it ends. Without this, `post_label` in the NEXT test would answer
    from a dictionary that no longer exists — «Фрезерувальник» for a code the
    database has never heard of.

    Empty is also the state that matters: an empty cache falls back to
    ROLE_TRANSLATIONS, which is what a fresh process runs on (ASGITransport
    does not run `lifespan`), and that fallback has to keep working.
    """
    from core import spec_registry

    spec_registry.reset_specs()
    yield
    spec_registry.reset_specs()


@pytest.fixture(autouse=True)
def fresh_printer_registry():
    """Every test starts on the printer map that ships in the image.

    Same reasoning as `fresh_role_registry`, and the same failure without it:
    the printer registry is module-level state, every write in
    `printer_admin_service` calls `refresh_printers`, and the row it read was
    rolled back the moment that test ended. The next test would then print onto
    a card that no longer exists in the database.
    """
    from core import printer_registry

    printer_registry.reset_printers()
    yield
    printer_registry.reset_printers()


@pytest.fixture(autouse=True)
def fresh_label_layout_registry():
    """Every test starts with no saved layout, so every label is the code's own («П-9»).

    The same trap as the printer map: a save refreshes the module-level cache,
    the row it read is rolled back with the test, and the next test would
    print with a layout that no longer exists.
    """
    from core import label_layout_registry

    label_layout_registry.reset_label_layouts()
    yield
    label_layout_registry.reset_label_layouts()


@pytest_asyncio.fixture
async def db() -> AsyncSession:
    """A session inside a transaction that will be rolled back."""
    connection = await engine.connect()
    transaction = await connection.begin()
    session = AsyncSession(
        bind=connection,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )
    try:
        yield session
    finally:
        await session.close()
        await transaction.rollback()
        await connection.close()


@pytest_asyncio.fixture
async def client(db: AsyncSession) -> AsyncClient:
    """
    An HTTP client to the application, sharing the test's transaction.

    ASGITransport deliberately does not run the lifespan: otherwise every test
    would start the nightly job scheduler and the print queue worker.
    """

    async def override_get_db():
        yield db

    async def forget_the_cookie_jar(response) -> None:
        """Nothing the server sets is carried into the next request.

        `auth_cookie` says why: one test acts as several different people, and
        the client is shared by all of them. It used not to matter, because
        almost nothing set a cookie -- and then `get_current_user` began
        adopting pre-sessions cookies, which puts a Set-Cookie on the
        answer to an ordinary GET. httpx keeps that, and any later request
        WITHOUT an explicit `Cookie` header would then be signed in as whoever
        made the earlier one -- turning «signed out» tests green for the worst
        possible reason.

        Requests that do pass a header are unaffected either way:
        `http.cookiejar.add_cookie_header` leaves an explicit `Cookie` alone.
        """
        ac.cookies.clear()

    @contextlib.asynccontextmanager
    async def refusal_session():
        """«КЯ-2»: the refusal row's own session, on the test's connection.

        In the application it is a fresh session from the pool; here a commit
        on a second connection would outlive the rollback and could not see
        the table or the pack the test created, so the row goes into the same
        transaction under a savepoint of its own.
        """
        session = AsyncSession(
            bind=db.bind, expire_on_commit=False, join_transaction_mode="create_savepoint"
        )
        try:
            yield session
        finally:
            await session.close()

    from core import stealth_floor
    from services import announce_service, assistant, label_run, scan_refusals

    app.dependency_overrides[get_db] = override_get_db
    kept_session = scan_refusals.open_session
    scan_refusals.open_session = refusal_session  # type: ignore[assignment]
    # «ДР-1»: a run printed in the background opens its own session the same
    # way; a test awaits `label_run.wait(run_id)` before it reads the result.
    kept_run_session = label_run.open_session
    label_run.open_session = refusal_session  # type: ignore[assignment]
    # «ПМ-1a»: an answer made in the background, the same way; a test awaits
    # `assistant.wait(answer_id)` before it reads the answer.
    kept_answer_session = assistant.open_session
    assistant.open_session = refusal_session  # type: ignore[assignment]
    # «ОГ-1»: the journal row of a play, the same way.
    kept_play_session = announce_service.open_session
    announce_service.open_session = refusal_session  # type: ignore[assignment]
    # «Ж-15c»: the floor on the wire reads who is hidden, and in a test somebody
    # is hidden by the fixture and not by a write that drops the kept list.
    kept_hidden_session, kept_for = stealth_floor.open_session, stealth_floor.KEPT_FOR
    stealth_floor.open_session = refusal_session  # type: ignore[assignment]
    stealth_floor.KEPT_FOR = 0.0
    stealth_floor.forget_hidden()
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as ac:
            ac.event_hooks["response"] = [forget_the_cookie_jar]
            yield ac
    finally:
        scan_refusals.open_session = kept_session
        label_run.open_session = kept_run_session  # type: ignore[assignment]
        assistant.open_session = kept_answer_session  # type: ignore[assignment]
        announce_service.open_session = kept_play_session
        stealth_floor.open_session = kept_hidden_session
        stealth_floor.KEPT_FOR = kept_for
        stealth_floor.forget_hidden()
        app.dependency_overrides.pop(get_db, None)


# --------------------------------------------------------------------------
# Factories
# --------------------------------------------------------------------------


# One hash for the whole run. A management fixture is somebody who signs in
# with a password — see `make_worker` — and twelve bcrypt rounds per fixture
# would add minutes to the suite for a value almost no test reads.
FIXTURE_PASSWORD = "fixture-password"
FIXTURE_PASSWORD_HASH = hash_secret(FIXTURE_PASSWORD)


@pytest_asyncio.fixture
def make_worker(db: AsyncSession):
    """
    Creates a worker with a unique payroll number.

    tg_chat_id is set on management roles for a reason: get_current_user returns
    403 for a manager with no Telegram link (the second factor), so without this
    field every management test would fail on a 403 instead of testing anything.

    Nothing is filled in for stealth any more: ck_workers_stealth_reason was
    dropped in a4e7c2b9f513, so `is_hidden=True` alone is a legal row and a
    fixture that quietly typed a reason into it would hide the very case the
    owner asked for. Pass `stealth_reason` when the paperwork IS the subject.

    password_hash is defaulted on management roles for the same shape of
    reason, since «Х-4» (08.10.2026). Until then a fixture manager had no
    credential at all — nobody passed one, because almost no test is about it —
    which made every one of them, in the columns, a person promoted a moment
    ago and not yet signed in. That state now holds the session to the
    promotion screen (`core.security.promotion_step`), so a passwordless
    fixture would answer `promotion_pending` on every route a test is about.
    `FIXTURE_PASSWORD` is the plain text, for the tests that sign in with it.

    Tests that ARE about the passwordless state pass `password_hash=None`, and
    for them first_password_open_until still defaults open — a promoted
    partner's hour (`/auth/identify` answers a row with the clock at NULL
    exactly as it answers a stranger). Tests about the window pass that field
    explicitly — `None` for a shut one, a past datetime for an expired one.
    """

    async def _make(role: str = "worker", **kwargs) -> Worker:
        suffix = uuid.uuid4().hex[:8]
        # Everyone in PASSWORD_2FA_ROLES (management AND seniors) needs the
        # linked Telegram account, or get_current_user answers 403. The live
        # registry joins the builtins so a post bundle the test seeded (the
        # partner's «Менеджер замовлень») is dressed the same way.
        management = role in PASSWORD_2FA_ROLES or role in password_2fa_roles()
        # A test that passes either credential is about that credential, and a
        # second one quietly standing beside it would answer for it.
        if management and "password_hash" not in kwargs and not kwargs.get("pin_code"):
            kwargs["password_hash"] = FIXTURE_PASSWORD_HASH
        credential = kwargs.get("password_hash") or kwargs.get("pin_code")
        kwargs.setdefault(
            "first_password_open_until",
            now_kyiv() + timedelta(hours=1) if management and not credential else None,
        )
        worker = Worker(
            full_name=kwargs.pop("full_name", f"Тест {suffix}"),
            unique_code=kwargs.pop("unique_code", f"T{suffix}"),
            system_role=role,
            specialization=kwargs.pop("specialization", "solderer"),
            tg_chat_id=kwargs.pop("tg_chat_id", "1000000" if management else None),
            **kwargs,
        )
        db.add(worker)
        await db.flush()
        return worker

    return _make


@pytest_asyncio.fixture
def pay_rate(db: AsyncSession):
    """The id of a rate of the list by its name — «Висока» and «Звичайна» are
    seeded by c5e8a2f4d716 («Щ»); `high=` maps the old flag onto them."""
    from sqlalchemy import select

    from database.models import PayRate

    async def _id(label: str | None = None, *, high: bool | None = None) -> int:
        name = label or ("Висока" if high else "Звичайна")
        found = await db.execute(select(PayRate.id).where(PayRate.label_uk == name))
        return found.scalar_one()

    return _id


@pytest.fixture
def auth_cookie():
    """
    The session cookie -- exactly what the backend sets after a login.

    A header is returned rather than a cookies= parameter: per-request cookies are
    deprecated in httpx, and they cannot be kept on the client either, because one
    test acts as several different people.

    The lifetime is the role's own, not a flat half hour, because since the
    sliding renewal landed the remaining life of the cookie is behaviour: a
    management cookie past halfway is re-minted by `get_current_user`, and a
    fixture that always handed out a nearly-dead one would put a Set-Cookie on
    the answer to every management request in the suite. No «ver» claim, which
    reads as version 0 — the backfilled value, so a test that bumps
    token_version still sees the cookie it bumped die.
    """

    def _headers(worker: Worker) -> dict:
        minutes = session_expire_minutes(worker.system_role)
        token = create_access_token(
            {"sub": worker.unique_code}, expires_delta=timedelta(minutes=minutes)
        )
        return {"Cookie": f"worker_code={token}"}

    return _headers


@pytest_asyncio.fixture
def device_cookie(db: AsyncSession):
    """A cookie that names a row in `worker_sessions` -- what a login mints.

    `auth_cookie` deliberately mints the other kind, the one the plant was
    holding the day before 26.08.2026: no `sid` at all. Most of the suite has
    no opinion about devices, and the older shape is the harder case to keep
    working, so that stayed the default.

    Use this one where the SUBJECT of the test is the cookie on the response.
    A sid-less cookie is now adopted on sight (`core.security.get_current_user`)
    and the Set-Cookie that comes with the adoption is indistinguishable, to an
    assertion, from one the route itself minted.
    """

    async def _headers(worker: Worker) -> dict:
        minutes = session_expire_minutes(worker.system_role)
        # «СК-24»: a login spends or takes a fresh code at a live screen, so
        # the device it mints is proved at the plant from that moment.
        jti = await open_session(db, worker, None, timedelta(minutes=minutes), proved=True)
        await db.flush()
        token = create_session_token(worker, timedelta(minutes=minutes), session_id=jti)
        return {"Cookie": f"worker_code={token}"}

    return _headers


@pytest_asyncio.fixture
def unproved_cookie(db: AsyncSession):
    """`device_cookie`'s device with no floor proof («СК-24»): a cookie carried off the plant.

    What a stolen or a day-old cookie looks like to `require_floor_proof` --
    it names a live device row, and no table's code has proved that row today.
    """

    async def _headers(worker: Worker) -> dict:
        minutes = session_expire_minutes(worker.system_role)
        jti = await open_session(db, worker, None, timedelta(minutes=minutes))
        await db.flush()
        token = create_session_token(worker, timedelta(minutes=minutes), session_id=jti)
        return {"Cookie": f"worker_code={token}"}

    return _headers


@pytest_asyncio.fixture
async def peer_bundle(db) -> str:
    """A second bundle standing on rank 6, beside «Директор».

    There were two of them once and one was retired as a duplicate
    (e5b2c8a41f36); «Ж-1b» gave the survivor the retired one's name, so the
    shipped map still has exactly one bundle at full authority and it is now
    called «Директор». The rules that only mean something between PEERS at the
    top -- the sideways move, editing an equal -- need a second one, and a
    bundle the plant invents is what they will actually be applied to from now
    on.
    """
    code = "deputy_director"
    db.add(
        Role(
            code=code,
            label_uk="Заступник керівника",
            rank=6,
            display_order=15,
            is_builtin=False,
            is_management=True,
            long_session=True,
        )
    )
    # The same rights «Директор» carries. Rank alone decides who may edit whom,
    # but a peer at the top with an empty rights list is not a peer -- anyone
    # moved onto it is holding a cookie that opens nothing, and the tests that
    # follow the cookie afterwards would be measuring the empty bundle rather
    # than the move.
    for permission in BUILTIN_ROLES["super_admin"].permissions:
        db.add(RolePermission(role_code=code, permission_code=permission.value))
    await db.flush()
    await refresh_roles(db)
    return code


@pytest_asyncio.fixture
def make_shift(db: AsyncSession):
    from database.models import Shift

    async def _make(foreman: Worker, status: str = "draft", date=None) -> Shift:
        shift = Shift(foreman_id=foreman.id, date=date or today_kyiv(), status=status)
        db.add(shift)
        await db.flush()
        return shift

    return _make
