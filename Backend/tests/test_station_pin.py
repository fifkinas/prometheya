"""The table PIN («З-5b»): the station's own way in, and who may set it.

A station PC is signed in as nobody. POST /auth/station-login lets a person
take the table there with a payroll number and 4-6 digits; the digits are set
in «Мій профіль» (PUT /auth/station-pin) or from the dossier by whoever holds
`register_workers`, within the rank ladder.

What these tests hold the code to, beyond the happy path: every miss hears the
one sentence, the station gate stands in front of the guess, the counter trips,
a password-and-Telegram post is seated but never signed in by four digits, and
the digits appear nowhere but the hash.
"""

import contextlib
import importlib.util
import logging
import uuid
from datetime import timedelta
from pathlib import Path

import pytest
import pytest_asyncio
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

import core.passwords as passwords
import services.production_service as production
from core.passwords import hash_secret, looks_like_bcrypt, verify_secret
from core.ratelimit import RateLimit
from core.redis_client import redis_client
from core.security import create_kiosk_token
from core.timeutils import now_kyiv
from database.models import (
    AdminActionLog,
    Worker,
    WorkerJournalEntry,
    WorkerSession,
    Workplace,
    WorkplaceBinding,
)
from main import CONSTRAINT_MESSAGES
from services.ws_manager import manager

pytestmark = pytest.mark.db

LOGIN = "/api/v1/auth/station-login"
OWN = "/api/v1/auth/station-pin"
DOSSIER = "/api/v1/admin/worker/{id}/station-pin"

# «Ж-16c»: `register_workers` alone opens none of these routes; the panel's door
# is the second half. A rank-4 card wears it here as a personal grant, as one
# does on the plant, so the ladder above it still has somebody to refuse.
DOOR = {"granted_permissions": ["access_control_panel"]}
WAN = {"X-Forwarded-For": "203.0.113.7"}
KIOSK_PASSWORD = "стіл-пін-тест"

REFUSED = (
    "Номер або пароль невірні. Пароль для столу задається у «Мій профіль» або у відділі кадрів."
)
OFF_LAN = (
    "Цей стіл приймає сканування лише із заводської мережі. Перевірте кабель або Wi-Fi пристрою."
)
LOCKED = "Стіл заблоковано. Введіть пароль планшета."
PAIR_SENTENCE = (
    "Пароль для входу за столом збережено неповно. Задайте пароль заново у картці працівника."
)
PIN_RULE = "Пароль для столу - від 4 до 6 цифр."

# Six digits nothing else in the suite would print, so «not in the log» means it.
PIN = "730519"

MIGRATION = (
    Path(__file__).resolve().parent.parent / "alembic" / "versions" / "e7b3c9d5a216_station_pin.py"
)


@pytest.fixture(autouse=True)
def quiet_topics(monkeypatch):
    async def swallow(topic: str, reason: str) -> None:
        return None

    monkeypatch.setattr(manager, "notify_topic", swallow)


@pytest.fixture(autouse=True)
def kiosk_password(monkeypatch):
    # With no kiosk password configured every LAN device is a kiosk (the
    # documented fail-open), and «no cookie is refused» would test nothing.
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", KIOSK_PASSWORD)


@pytest_asyncio.fixture(autouse=True)
async def fresh_budgets():
    """Every test starts with whole buckets.

    The suite shares one address, so the station_login bucket of ten would be
    spent three tests in. The pool this dials is handed back empty by
    `leave_redis_disconnected` at the end of the file.
    """
    for prefix in ("rl:station_login*", "rl:my_station_pin*", "rl:worker_station_pin*"):
        async for key in redis_client.scan_iter(prefix):
            await redis_client.delete(key)


def station(extra: dict | None = None) -> dict:
    return {"Cookie": f"kiosk_token={create_kiosk_token()}", **(extra or {})}


async def give_pin(db, worker: Worker, pin: str = PIN) -> Worker:
    worker.station_pin_hash = hash_secret(pin)
    worker.station_pin_set_at = now_kyiv()
    await db.flush()
    return worker


async def make_workplace(db, kind: str | None = "welding") -> Workplace:
    workplace = Workplace(
        code=f"p_{uuid.uuid4().hex[:10]}",
        station_kind=kind,
        label_uk=f"Стіл {uuid.uuid4().hex[:4]}",
    )
    db.add(workplace)
    await db.flush()
    return workplace


def login_body(worker: Worker | None, table: Workplace, pin: str = PIN, **extra) -> dict:
    number = worker.unique_code if worker is not None else "НЕМАЄ-ТАКОГО"
    return {"payroll_number": number, "pin": pin, "workplace_code": table.code, **extra}


async def sessions_of(db, worker: Worker) -> list[WorkerSession]:
    return list(
        (
            await db.execute(
                select(WorkerSession)
                .where(WorkerSession.worker_id == worker.id)
                .execution_options(populate_existing=True)
            )
        )
        .scalars()
        .all()
    )


async def open_binding(db, table: Workplace) -> WorkplaceBinding | None:
    return (
        await db.execute(
            select(WorkplaceBinding)
            .where(
                WorkplaceBinding.workplace_id == table.id,
                WorkplaceBinding.released_at.is_(None),
            )
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()


# --------------------------------------------------------------------------
# The schema: the pair, and the repair that comes before it
# --------------------------------------------------------------------------


async def test_the_check_refuses_either_half_alone(db, make_worker):
    worker = await give_pin(db, await make_worker("worker"))

    for sql in (
        "UPDATE workers SET station_pin_set_at = NULL WHERE id = :id",
        "UPDATE workers SET station_pin_hash = NULL WHERE id = :id",
    ):
        with pytest.raises(IntegrityError) as caught:
            async with db.begin_nested():
                await db.execute(text(sql), {"id": worker.id})
        assert caught.value.orig.diag.constraint_name == "ck_workers_station_pin_pair"

    # What the person who tripped it reads: the plan's sentence, which names
    # the repair.
    assert CONSTRAINT_MESSAGES["ck_workers_station_pin_pair"] == PAIR_SENTENCE


async def test_the_migration_repairs_both_halves_before_the_check(db, make_worker, capsys):
    """e7b3c9d5a216's upgrade, run again over a table that lost its CHECK.

    A hash without a date keeps the hash and gains a date; a date without a
    hash loses the date; digits typed in clear are cleared and never printed.
    Then the CHECK is back and bites. The full hand-made rehearsal, with the
    wrong column types, is stage [23/27] of scripts/check_migration_repairs.py.
    """
    spec = importlib.util.spec_from_file_location("e7b3c9d5a216_station_pin", MIGRATION)
    assert spec and spec.loader, MIGRATION
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)

    undated = await make_worker("worker")
    dated = await make_worker("worker")
    in_clear = await make_worker("worker")
    await db.execute(text("ALTER TABLE workers DROP CONSTRAINT ck_workers_station_pin_pair"))
    bcrypt_value = hash_secret("4821")
    await db.execute(
        text("UPDATE workers SET station_pin_hash = :h WHERE id = :id"),
        {"h": bcrypt_value, "id": undated.id},
    )
    await db.execute(
        text("UPDATE workers SET station_pin_set_at = now() WHERE id = :id"), {"id": dated.id}
    )
    await db.execute(
        text("UPDATE workers SET station_pin_hash = :h, station_pin_set_at = now() WHERE id = :id"),
        {"h": PIN, "id": in_clear.id},
    )

    def run(sync_conn) -> None:
        with Operations.context(MigrationContext.configure(sync_conn)):
            migration.upgrade()

    conn = await db.connection()
    await conn.run_sync(run)

    rows = {
        row.id: row
        for row in (
            await db.execute(
                text(
                    "SELECT id, station_pin_hash, station_pin_set_at FROM workers "
                    "WHERE id IN (:a, :b, :c)"
                ),
                {"a": undated.id, "b": dated.id, "c": in_clear.id},
            )
        ).all()
    }
    assert rows[undated.id].station_pin_hash == bcrypt_value
    assert rows[undated.id].station_pin_set_at is not None
    assert rows[dated.id].station_pin_hash is None and rows[dated.id].station_pin_set_at is None
    assert rows[in_clear.id].station_pin_hash is None
    assert rows[in_clear.id].station_pin_set_at is None

    printed = capsys.readouterr().out
    assert f"#{in_clear.id}" in printed and f"#{dated.id}" in printed
    assert PIN not in printed

    with pytest.raises(IntegrityError) as caught:
        async with db.begin_nested():
            await db.execute(
                text("UPDATE workers SET station_pin_set_at = NULL WHERE id = :id"),
                {"id": undated.id},
            )
    assert caught.value.orig.diag.constraint_name == "ck_workers_station_pin_pair"


# --------------------------------------------------------------------------
# POST /auth/station-login: the gate and the refusal
# --------------------------------------------------------------------------


async def test_a_login_from_outside_the_plant_is_refused_before_anything(client, db, make_worker):
    worker = await give_pin(db, await make_worker("worker"))
    table = await make_workplace(db)

    resp = await client.post(LOGIN, json=login_body(worker, table), headers=station(WAN))

    assert resp.status_code == 403
    assert resp.json()["detail"] == OFF_LAN
    assert await open_binding(db, table) is None


async def test_a_device_without_the_kiosk_cookie_is_refused(client, db, make_worker):
    worker = await give_pin(db, await make_worker("worker"))
    table = await make_workplace(db)

    resp = await client.post(LOGIN, json=login_body(worker, table))

    assert resp.status_code == 401
    assert resp.json()["detail"] == LOCKED
    assert await open_binding(db, table) is None


async def test_every_miss_hears_the_same_sentence(client, db, make_worker):
    with_pin = await give_pin(db, await make_worker("worker"))
    without_pin = await make_worker("worker")
    archived = await give_pin(db, await make_worker("worker", archived_at=now_kyiv()))
    table = await make_workplace(db)

    misses = {
        "unknown number": login_body(None, table),
        "no PIN on the card": login_body(without_pin, table),
        "wrong PIN": login_body(with_pin, table, pin="000000"),
        "archived, right PIN": login_body(archived, table),
        "not digits at all": login_body(with_pin, table, pin="12"),
        "nothing typed": {"workplace_code": table.code},
    }
    for case, body in misses.items():
        resp = await client.post(LOGIN, json=body, headers=station())
        assert resp.status_code == 401, (case, resp.text)
        assert resp.json()["detail"] == REFUSED, case
        assert "set-cookie" not in resp.headers, case

    assert await open_binding(db, table) is None


async def test_the_counter_trips_after_ten(client, db, make_worker):
    worker = await give_pin(db, await make_worker("worker"))
    table = await make_workplace(db)
    limit = RateLimit("station_login", limit=10, window=600).limit

    for _ in range(limit):
        resp = await client.post(
            LOGIN, json=login_body(worker, table, pin="000000"), headers=station()
        )
        assert resp.status_code == 401
    # The eleventh is refused by the counter, even with the right digits.
    resp = await client.post(LOGIN, json=login_body(worker, table), headers=station())

    assert resp.status_code == 429
    assert await open_binding(db, table) is None


async def test_every_miss_costs_exactly_one_bcrypt_check(client, db, make_worker, monkeypatch):
    """The stopwatch half of «the same refusal» (review of 11.09.2026).

    An empty PIN against a number that has one used to skip bcrypt entirely
    and come back a quarter-second early, which is an answer to «does this
    number carry a PIN». Counting the checks proves every miss pays the same.
    """
    with_pin = await give_pin(db, await make_worker("worker"))
    without_pin = await make_worker("worker")
    archived = await give_pin(db, await make_worker("worker", archived_at=now_kyiv()))
    table = await make_workplace(db)

    checks: list[int] = []
    real_checkpw = passwords.bcrypt.checkpw

    def counting(plain: bytes, hashed: bytes) -> bool:
        checks.append(1)
        return real_checkpw(plain, hashed)

    monkeypatch.setattr(passwords.bcrypt, "checkpw", counting)

    misses = {
        "unknown number": login_body(None, table),
        "no PIN on the card": login_body(without_pin, table),
        "wrong PIN": login_body(with_pin, table, pin="000000"),
        "empty PIN, number with a PIN": login_body(with_pin, table, pin=""),
        "no PIN field, number with a PIN": {
            "payroll_number": with_pin.unique_code,
            "workplace_code": table.code,
        },
        "archived, right PIN": login_body(archived, table),
        "not digits at all": login_body(with_pin, table, pin="12"),
        "nothing typed": {"workplace_code": table.code},
    }
    for case, body in misses.items():
        # Eight requests, several on one number: both buckets start whole.
        async for key in redis_client.scan_iter("rl:station_login*"):
            await redis_client.delete(key)
        checks.clear()
        resp = await client.post(LOGIN, json=body, headers=station())
        assert resp.status_code == 401, (case, resp.text)
        assert len(checks) == 1, case


async def test_an_empty_pin_never_matches_a_real_0000(client, db, make_worker):
    # The burn path checks an empty field as "0000" against the dummy hash;
    # it must not be checked as "0000" against the person's own.
    worker = await give_pin(db, await make_worker("worker"), pin="0000")
    table = await make_workplace(db)

    resp = await client.post(LOGIN, json=login_body(worker, table, pin=""), headers=station())

    assert resp.status_code == 401
    assert resp.json()["detail"] == REFUSED
    assert await open_binding(db, table) is None


async def test_the_number_counter_trips_whichever_machine_types(client, db, make_worker):
    """Ten guesses per payroll number per hour, however many stations send them."""
    target = await give_pin(db, await make_worker("worker"))
    bystander = await give_pin(db, await make_worker("worker"))
    table = await make_workplace(db)
    limit = RateLimit("station_login_number", limit=10, window=3600).limit

    async def fresh_address() -> None:
        # Stands in for the next station PC: the address bucket starts whole,
        # the number bucket carries on.
        async for key in redis_client.scan_iter("rl:station_login:*"):
            await redis_client.delete(key)

    for _ in range(limit):
        await fresh_address()
        resp = await client.post(
            LOGIN, json=login_body(target, table, pin="000000"), headers=station()
        )
        assert resp.status_code == 401
    await fresh_address()
    resp = await client.post(LOGIN, json=login_body(target, table), headers=station())
    assert resp.status_code == 429
    assert await open_binding(db, table) is None

    # Somebody else's number is untouched by it.
    await fresh_address()
    resp = await client.post(LOGIN, json=login_body(bystander, table), headers=station())
    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["result"] == "bound"


async def fresh_address() -> None:
    """The next station PC: the address bucket starts whole, the number's carries on."""
    async for key in redis_client.scan_iter("rl:station_login:*"):
        await redis_client.delete(key)


async def test_the_number_counter_lets_the_right_digits_in_after_nine_misses(
    client, db, make_worker
):
    """«СК-55» E2: a right entry is no guess, so misses under the limit refuse nothing."""
    worker = await give_pin(db, await make_worker("worker"))
    table = await make_workplace(db)
    limit = RateLimit("station_login_number", limit=10, window=3600).limit

    for _ in range(limit - 1):
        await fresh_address()
        resp = await client.post(
            LOGIN, json=login_body(worker, table, pin="000000"), headers=station()
        )
        assert resp.status_code == 401
    await fresh_address()
    resp = await client.post(LOGIN, json=login_body(worker, table), headers=station())

    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["result"] == "bound"
    # The right entry handed its hit back: nine misses stand, not ten.
    assert await redis_client.get(f"rl:station_login_number:number:{worker.unique_code}") == str(
        limit - 1
    )


async def test_right_digits_alone_never_lock_the_number(client, db, make_worker):
    """«СК-55» E2: a person who signs in many times an hour is never refused for it."""
    worker = await give_pin(db, await make_worker("worker"))
    table = await make_workplace(db)
    limit = RateLimit("station_login_number", limit=10, window=3600).limit

    for _ in range(limit + 3):
        await fresh_address()
        resp = await client.post(LOGIN, json=login_body(worker, table), headers=station())
        assert resp.status_code == 200, resp.text


async def test_misses_still_lock_the_number_after_right_entries(client, db, make_worker):
    """«СК-55» E2: right entries neither charge the counter nor lift the misses."""
    worker = await give_pin(db, await make_worker("worker"))
    table = await make_workplace(db)
    limit = RateLimit("station_login_number", limit=10, window=3600).limit

    for _ in range(3):
        await fresh_address()
        resp = await client.post(LOGIN, json=login_body(worker, table), headers=station())
        assert resp.status_code == 200, resp.text
    for _ in range(limit):
        await fresh_address()
        resp = await client.post(
            LOGIN, json=login_body(worker, table, pin="000000"), headers=station()
        )
        assert resp.status_code == 401
    await fresh_address()
    resp = await client.post(LOGIN, json=login_body(worker, table), headers=station())

    assert resp.status_code == 429
    # The refusal sentence is the house one, unchanged.
    assert resp.json()["detail"].startswith("Забагато запитів із цього пристрою.")


# --------------------------------------------------------------------------
# POST /auth/station-login: success, and the table's own semantics
# --------------------------------------------------------------------------


async def test_a_login_seats_the_person_signs_them_in_and_labels_the_device(
    client, db, make_worker
):
    worker = await give_pin(db, await make_worker("worker"))
    table = await make_workplace(db)

    resp = await client.post(LOGIN, json=login_body(worker, table), headers=station())

    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["result"] == "bound"
    assert data["binding"]["worker_id"] == worker.id
    assert data["workplace"]["code"] == table.code

    binding = await open_binding(db, table)
    assert binding is not None and binding.worker_id == worker.id

    [session] = await sessions_of(db, worker)
    assert session.device_label == f"Стіл {table.code}"
    lifetime = session.expires_at - now_kyiv()
    assert timedelta(hours=11, minutes=58) < lifetime <= timedelta(hours=12)

    cookie_header = resp.headers["set-cookie"]
    assert cookie_header.startswith("worker_code=")
    assert "Max-Age=43200" in cookie_header
    token = resp.cookies.get("worker_code")
    assert token
    # And it is a cookie that works: the person's own PIN state reads with it.
    mine = await client.get(OWN, headers={"Cookie": f"worker_code={token}"})
    assert mine.status_code == 200, mine.text
    assert mine.json()["data"]["is_set"] is True


async def test_an_occupied_table_names_the_occupant_and_signs_nobody_in(client, db, make_worker):
    holder = await make_worker("worker")
    newcomer = await give_pin(db, await make_worker("worker"))
    table = await make_workplace(db)
    await production.bind_worker(db, holder, table.code)

    resp = await client.post(LOGIN, json=login_body(newcomer, table), headers=station())

    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["result"] == "occupied"
    assert data["occupant"]["worker_id"] == holder.id
    # «Скасувати» on the station must leave no session on a shared PC.
    assert "set-cookie" not in resp.headers
    assert await sessions_of(db, newcomer) == []
    assert (await open_binding(db, table)).worker_id == holder.id

    # The station shows who, and «Пересісти сюди» sends the digits again.
    resp = await client.post(
        LOGIN,
        json=login_body(newcomer, table, displace=True, expected_occupant_id=holder.id),
        headers=station(),
    )

    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["result"] == "bound"
    assert (await open_binding(db, table)).worker_id == newcomer.id
    assert "set-cookie" in resp.headers


async def test_a_displace_that_names_the_wrong_occupant_is_answered_occupied(
    client, db, make_worker
):
    shown = await make_worker("worker")
    actually_there = await make_worker("worker")
    newcomer = await give_pin(db, await make_worker("worker"))
    table = await make_workplace(db)
    await production.bind_worker(db, actually_there, table.code)

    resp = await client.post(
        LOGIN,
        json=login_body(newcomer, table, displace=True, expected_occupant_id=shown.id),
        headers=station(),
    )

    data = resp.json()["data"]
    assert data["result"] == "occupied"
    assert data["occupant"]["worker_id"] == actually_there.id
    assert (await open_binding(db, table)).worker_id == actually_there.id


@pytest.mark.parametrize("how", ["released", "displaced", "moved", "shift_end"])
async def test_the_tables_device_ends_with_the_seat(client, db, make_worker, how):
    """The PIN login's cookie lives in a shared PC's browser; it must not outlive the person's seat.

    Whichever way the seat ends — «Звільнити стіл» on the phone, a colleague
    taking the table, a move to another one, the 23:50 close — the device
    labelled «Стіл {code}» is revoked, and the cookie on the station stops working.
    """
    worker = await give_pin(db, await make_worker("worker"))
    table = await make_workplace(db)
    resp = await client.post(LOGIN, json=login_body(worker, table), headers=station())
    assert resp.json()["data"]["result"] == "bound"
    token = resp.cookies.get("worker_code")

    if how == "released":
        await production.release_binding(db, worker)
    elif how == "displaced":
        await production.bind_worker(db, await make_worker("worker"), table.code, displace=True)
    elif how == "moved":
        await production.bind_worker(db, worker, (await make_workplace(db)).code)
    else:
        await production.close_open_bindings(db)

    [session] = await sessions_of(db, worker)
    assert session.revoked_at is not None
    assert session.revoked_reason == production.STATION_SESSION_ENDED
    mine = await client.get(OWN, headers={"Cookie": f"worker_code={token}"})
    assert mine.status_code == 401, mine.text


async def test_a_password_post_is_seated_but_never_signed_in_by_digits(client, db, make_worker):
    senior = await give_pin(db, await make_worker("senior"))
    table = await make_workplace(db)

    resp = await client.post(LOGIN, json=login_body(senior, table), headers=station())

    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["result"] == "bound"
    assert (await open_binding(db, table)).worker_id == senior.id
    # A senior signs in with a password and Telegram. Four digits at a shared
    # table are neither, so no cookie and no device row.
    assert "set-cookie" not in resp.headers
    assert await sessions_of(db, senior) == []


# --------------------------------------------------------------------------
# PUT /auth/station-pin: one's own
# --------------------------------------------------------------------------


async def test_a_person_sets_and_clears_their_own_pin(client, db, make_worker, auth_cookie):
    worker = await make_worker("worker")

    before = await client.get(OWN, headers=auth_cookie(worker))
    assert before.json()["data"] == {"is_set": False, "set_at": None}

    resp = await client.put(OWN, json={"pin": "4821"}, headers=auth_cookie(worker))

    assert resp.status_code == 200, resp.text
    state = resp.json()["data"]
    assert state["is_set"] is True and state["set_at"]
    await db.refresh(worker)
    assert looks_like_bcrypt(worker.station_pin_hash)
    assert verify_secret("4821", worker.station_pin_hash)
    assert worker.station_pin_set_at is not None

    resp = await client.put(OWN, json={"pin": None}, headers=auth_cookie(worker))

    assert resp.json()["data"] == {"is_set": False, "set_at": None}
    await db.refresh(worker)
    assert worker.station_pin_hash is None and worker.station_pin_set_at is None


async def test_a_pin_is_four_to_six_ascii_digits(client, make_worker, auth_cookie):
    worker = await make_worker("worker")

    for bad in ("123", "1234567", "12a4", "12 34", "٤٥٦٧", ""):
        resp = await client.put(OWN, json={"pin": bad}, headers=auth_cookie(worker))
        assert resp.status_code == 422, (bad, resp.text)
        assert resp.json()["detail"] == PIN_RULE, bad

    for good in ("1234", "12345", "123456"):
        resp = await client.put(OWN, json={"pin": good}, headers=auth_cookie(worker))
        assert resp.status_code == 200, (good, resp.text)


async def test_setting_ones_own_pin_needs_a_session(client):
    resp = await client.put(OWN, json={"pin": "4821"})

    assert resp.status_code == 401


# --------------------------------------------------------------------------
# The dossier: register_workers and the panel's door, within the rank ladder
# --------------------------------------------------------------------------


async def test_the_dossier_sets_a_workers_pin_and_both_journals_say_so(
    client, db, make_worker, auth_cookie
):
    keeper = await make_worker("hr", **DOOR)
    worker = await make_worker("worker")

    resp = await client.put(
        DOSSIER.format(id=worker.id), json={"pin": "5512"}, headers=auth_cookie(keeper)
    )

    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["is_set"] is True
    await db.refresh(worker)
    assert verify_secret("5512", worker.station_pin_hash)

    sentence = f"Задав пароль для входу за столом: {worker.full_name} (№{worker.unique_code})"
    logged = (
        (await db.execute(select(AdminActionLog).where(AdminActionLog.description == sentence)))
        .scalars()
        .all()
    )
    assert [(row.admin_name, row.action_type) for row in logged] == [(keeper.full_name, "Паролі")]
    entries = (
        (
            await db.execute(
                select(WorkerJournalEntry).where(WorkerJournalEntry.worker_id == worker.id)
            )
        )
        .scalars()
        .all()
    )
    assert [entry.details for entry in entries] == [sentence]
    # «Ж-15» D1c: a sign-in secret is a «Права» line, never «Інше».
    assert [entry.action_type for entry in entries] == ["rights"]

    # Clearing is its own line, and the state reads back empty.
    resp = await client.put(
        DOSSIER.format(id=worker.id), json={"pin": None}, headers=auth_cookie(keeper)
    )
    assert resp.json()["data"]["is_set"] is False
    kinds = (
        (
            await db.execute(
                select(WorkerJournalEntry.action_type).where(
                    WorkerJournalEntry.worker_id == worker.id
                )
            )
        )
        .scalars()
        .all()
    )
    assert sorted(kinds) == ["rights", "rights"]
    read = await client.get(DOSSIER.format(id=worker.id), headers=auth_cookie(keeper))
    assert read.json()["data"] == {"is_set": False, "set_at": None, "editable": True}


async def test_the_rank_ladder_keeps_the_dossier_off_a_superiors_pin(
    client, db, make_worker, auth_cookie
):
    keeper = await make_worker("hr", **DOOR)
    lead = await give_pin(db, await make_worker("shift_lead"))
    before = lead.station_pin_hash

    read = await client.get(DOSSIER.format(id=lead.id), headers=auth_cookie(keeper))
    assert read.status_code == 200, read.text
    assert read.json()["data"]["editable"] is False

    for body in ({"pin": "9999"}, {"pin": None}):
        resp = await client.put(DOSSIER.format(id=lead.id), json=body, headers=auth_cookie(keeper))
        assert resp.status_code == 403, resp.text

    await db.refresh(lead)
    assert lead.station_pin_hash == before


async def test_the_dossier_route_needs_register_workers(client, make_worker, auth_cookie):
    plain = await make_worker("worker")
    colleague = await make_worker("worker")

    resp = await client.put(
        DOSSIER.format(id=colleague.id), json={"pin": "4821"}, headers=auth_cookie(plain)
    )

    assert resp.status_code == 403


async def test_hr_without_the_panels_door_reaches_no_table_password(
    client, db, make_worker, auth_cookie
):
    """«Ж-16c»: neither the state nor the digits, and what is set stays set."""
    hr = await make_worker("hr")
    worker = await give_pin(db, await make_worker("worker"))
    before = worker.station_pin_hash
    url = DOSSIER.format(id=worker.id)

    for answer in (
        await client.get(url, headers=auth_cookie(hr)),
        await client.put(url, json={"pin": "9999"}, headers=auth_cookie(hr)),
        await client.put(url, json={"pin": None}, headers=auth_cookie(hr)),
    ):
        assert answer.status_code == 403, answer.text
        assert "access_control_panel" in answer.json()["detail"]

    await db.refresh(worker)
    assert worker.station_pin_hash == before


async def test_an_unknown_card_is_named_as_such(client, make_worker, auth_cookie):
    keeper = await make_worker("hr", **DOOR)

    resp = await client.put(
        DOSSIER.format(id=987654321), json={"pin": "4821"}, headers=auth_cookie(keeper)
    )

    assert resp.status_code == 404
    assert resp.json()["detail"] == "Співробітника не знайдено"


# --------------------------------------------------------------------------
# The digits live in the hash and nowhere else
# --------------------------------------------------------------------------


async def test_the_pin_never_reaches_a_journal_a_log_or_an_answer(
    client, db, make_worker, auth_cookie, caplog
):
    caplog.set_level(logging.DEBUG)
    keeper = await make_worker("hr", **DOOR)
    worker = await make_worker("worker")
    table = await make_workplace(db)
    answers: list[str] = []

    answers.append((await client.put(OWN, json={"pin": PIN}, headers=auth_cookie(worker))).text)
    answers.append(
        (
            await client.put(
                DOSSIER.format(id=worker.id), json={"pin": PIN}, headers=auth_cookie(keeper)
            )
        ).text
    )
    answers.append(
        (
            await client.post(
                LOGIN, json=login_body(worker, table, pin="000000"), headers=station()
            )
        ).text
    )
    success = await client.post(LOGIN, json=login_body(worker, table), headers=station())
    assert success.status_code == 200, success.text
    answers.append(success.text)

    journal = (await db.execute(select(AdminActionLog.description))).scalars().all()
    details = (await db.execute(select(WorkerJournalEntry.details))).scalars().all()
    assert all(PIN not in line for line in journal)
    assert all(PIN not in line for line in details)
    assert PIN not in caplog.text
    assert all(PIN not in answer for answer in answers)
    # And the journal did get its lines -- the absence above is not silence.
    assert any("пароль для входу за столом" in line for line in journal)


@pytest_asyncio.fixture(autouse=True)
async def leave_redis_disconnected():
    """Hand the next file a pool with nothing live in it.

    Every route here goes through a limiter, so every test dials the
    module-level Redis pool on its own event loop, which closes with the test.
    A connection left in the pool makes the next file that drops the pool raise
    «Event loop is closed» in its own fixture. The test_worker_journal.py
    remedy, best-effort as in test_public_production_today.py.
    """
    yield
    with contextlib.suppress(RuntimeError):
        await redis_client.connection_pool.disconnect()
