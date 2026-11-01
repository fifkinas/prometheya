"""
Who stands at which table («З-4»): the phone's `/bind`, `/release` and the
first read of a table, plus the 23:50 job.

A worker scans the table's QR with his own phone; every station scan there is
credited to him until the binding is released. The phone names the occupant
before it offers to take the table, so an occupied table is an answer and not a
refusal, and nothing is written until the worker chooses.
"""

import asyncio
import contextlib
import uuid

import pytest
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

import services.production_service as production
from core.schemas import post_label
from core.security import FLOOR_PROOF_REFUSAL, create_kiosk_token
from core.timeutils import now_kyiv
from database.config import AsyncSessionLocal
from database.models import Worker, WorkerPhoto, Workplace, WorkplaceBinding
from services.ws_manager import manager

pytestmark = pytest.mark.db

BIND = "/api/v1/production/bind"
RELEASE = "/api/v1/production/release"
PHONE = "/api/v1/production/workplace/{code}"
STATION = "/api/v1/production/station/{code}"
KIOSK_PASSWORD = "correct-horse-battery"
WAN = {"X-Forwarded-For": "203.0.113.7"}


@pytest.fixture(autouse=True)
def quiet_topics(monkeypatch):
    async def swallow(topic: str, reason: str) -> None:
        return None

    monkeypatch.setattr(manager, "notify_topic", swallow)


async def make_workplace(db, kind: str | None = "welding", *, active: bool = True) -> Workplace:
    workplace = Workplace(
        code=f"b_{uuid.uuid4().hex[:10]}",
        station_kind=kind,
        label_uk=f"Стіл {uuid.uuid4().hex[:4]}",
        is_active=active,
    )
    db.add(workplace)
    await db.flush()
    return workplace


async def rows_at(db, workplace: Workplace) -> list[WorkplaceBinding]:
    return list(
        (
            await db.execute(
                select(WorkplaceBinding)
                .where(WorkplaceBinding.workplace_id == workplace.id)
                .order_by(WorkplaceBinding.id)
                .execution_options(populate_existing=True)
            )
        )
        .scalars()
        .all()
    )


# --------------------------------------------------------------------------
# /bind
# --------------------------------------------------------------------------


async def test_a_free_table_is_taken(client, db, make_worker, device_cookie):
    worker = await make_worker("worker", specialization="welder")
    table = await make_workplace(db)

    resp = await client.post(
        BIND, json={"workplace_code": table.code}, headers=await device_cookie(worker)
    )

    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["result"] == "bound"
    assert data["occupant"] is None
    assert data["moved_from"] is None
    assert data["workplace"]["code"] == table.code
    binding = data["binding"]
    assert binding["worker_id"] == worker.id
    assert binding["full_name"] == worker.full_name
    assert "unique_code" not in binding
    assert binding["post_label"] == post_label("welder")
    assert binding["photo_version"] is None
    assert binding["bound_at"]
    [row] = await rows_at(db, table)
    assert row.worker_id == worker.id
    assert row.released_at is None


async def test_the_photo_version_comes_from_the_photo_row(db, make_worker):
    worker = await make_worker("worker")
    db.add(WorkerPhoto(worker_id=worker.id, full=b"f", thumb=b"t", version=4))
    table = await make_workplace(db)

    result = await production.bind_worker(db, worker, table.code)

    assert result["binding"]["photo_version"] == 4


async def test_an_occupied_table_names_the_occupant_and_writes_nothing(
    client, db, make_worker, device_cookie
):
    holder = await make_worker("worker")
    newcomer = await make_worker("worker")
    table = await make_workplace(db)
    await production.bind_worker(db, holder, table.code)

    resp = await client.post(
        BIND, json={"workplace_code": table.code}, headers=await device_cookie(newcomer)
    )

    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["result"] == "occupied"
    assert data["binding"] is None
    assert data["occupant"]["worker_id"] == holder.id
    assert data["occupant"]["full_name"] == holder.full_name
    [row] = await rows_at(db, table)
    assert row.worker_id == holder.id
    assert row.released_at is None


async def test_displacing_releases_the_occupant_as_displaced(
    client, db, make_worker, device_cookie
):
    holder = await make_worker("worker")
    newcomer = await make_worker("worker")
    table = await make_workplace(db)
    await production.bind_worker(db, holder, table.code)

    resp = await client.post(
        BIND,
        json={"workplace_code": table.code, "displace": True},
        headers=await device_cookie(newcomer),
    )

    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["result"] == "bound"
    old, new = await rows_at(db, table)
    assert (old.worker_id, old.release_reason) == (holder.id, "displaced")
    assert old.released_at is not None
    assert (new.worker_id, new.released_at) == (newcomer.id, None)


async def test_displacing_someone_the_phone_did_not_show_is_answered_occupied(
    client, db, make_worker, device_cookie
):
    shown = await make_worker("worker")
    latecomer = await make_worker("worker")
    newcomer = await make_worker("worker")
    table = await make_workplace(db)
    await production.bind_worker(db, shown, table.code)
    # Between the phone's read and the tap, the table changed hands.
    await production.bind_worker(db, latecomer, table.code, displace=True)

    resp = await client.post(
        BIND,
        json={"workplace_code": table.code, "displace": True, "expected_occupant_id": shown.id},
        headers=await device_cookie(newcomer),
    )

    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["result"] == "occupied"
    assert data["occupant"]["worker_id"] == latecomer.id
    rows = await rows_at(db, table)
    assert [(r.worker_id, r.released_at is None) for r in rows][-1] == (latecomer.id, True)
    assert newcomer.id not in {r.worker_id for r in rows}


async def test_displacing_the_person_the_phone_showed_goes_through(db, make_worker):
    shown = await make_worker("worker")
    newcomer = await make_worker("worker")
    table = await make_workplace(db)
    await production.bind_worker(db, shown, table.code)

    result = await production.bind_worker(
        db, newcomer, table.code, displace=True, expected_occupant_id=shown.id
    )

    assert result["result"] == "bound"
    old, new = await rows_at(db, table)
    assert (old.worker_id, old.release_reason) == (shown.id, "displaced")
    assert (new.worker_id, new.released_at) == (newcomer.id, None)


async def test_binding_elsewhere_moves_the_worker_and_says_from_where(db, make_worker):
    worker = await make_worker("worker")
    first = await make_workplace(db)
    second = await make_workplace(db, "soldering")
    await production.bind_worker(db, worker, first.code)

    result = await production.bind_worker(db, worker, second.code)

    assert result["result"] == "bound"
    assert result["moved_from"] == {"code": first.code, "label_uk": first.label_uk}
    [left] = await rows_at(db, first)
    assert left.release_reason == "moved"
    [now_at] = await rows_at(db, second)
    assert now_at.released_at is None


async def test_binding_the_table_already_held_is_idempotent(db, make_worker):
    worker = await make_worker("worker")
    table = await make_workplace(db)
    first = await production.bind_worker(db, worker, table.code)

    again = await production.bind_worker(db, worker, table.code)

    assert again["result"] == "bound"
    assert again["moved_from"] is None
    assert again["binding"]["bound_at"] == first["binding"]["bound_at"]
    assert len(await rows_at(db, table)) == 1


async def test_a_binding_whose_card_was_deleted_does_not_hold_the_table(db, make_worker):
    """SET NULL leaves an open row naming nobody; it must not occupy the table for good."""
    table = await make_workplace(db)
    db.add(WorkplaceBinding(workplace_id=table.id, worker_id=None, bound_at=now_kyiv()))
    await db.flush()
    worker = await make_worker("worker")

    result = await production.bind_worker(db, worker, table.code)

    assert result["result"] == "bound"
    orphan, mine = await rows_at(db, table)
    assert orphan.release_reason == "displaced"
    assert mine.worker_id == worker.id


async def test_the_open_table_index_answers_a_race_with_its_sentence(
    client, db, make_worker, device_cookie, monkeypatch
):
    """Two phones on one sticker in the same second: the second one's read saw
    a free table, and the partial unique index refuses its insert."""
    holder = await make_worker("worker")
    racer = await make_worker("worker")
    table = await make_workplace(db)
    await production.bind_worker(db, holder, table.code)

    real = production._open_bindings_locked

    async def saw_nobody(session, workplace_id, worker_id):
        occupant, own = await real(session, workplace_id, worker_id)
        return (None if workplace_id == table.id else occupant), own

    monkeypatch.setattr(production, "_open_bindings_locked", saw_nobody)

    resp = await client.post(
        BIND, json={"workplace_code": table.code}, headers=await device_cookie(racer)
    )

    assert resp.status_code == 409
    assert resp.json()["detail"] == "За цим столом уже хтось закріплений — спершу звільніть місце"


async def test_a_switched_off_table_cannot_be_taken(client, db, make_worker, device_cookie):
    worker = await make_worker("worker")
    table = await make_workplace(db, active=False)

    resp = await client.post(
        BIND, json={"workplace_code": table.code}, headers=await device_cookie(worker)
    )

    assert resp.status_code == 409
    assert resp.json()["detail"] == (
        f"Стіл «{table.label_uk}» вимкнено. Попросіть керівника зміни увімкнути його."
    )


# --------------------------------------------------------------------------
# /release
# --------------------------------------------------------------------------


async def test_release_closes_the_binding_as_left(client, db, make_worker, device_cookie):
    worker = await make_worker("worker")
    table = await make_workplace(db)
    await production.bind_worker(db, worker, table.code)

    resp = await client.post(RELEASE, headers=await device_cookie(worker))

    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["released"] is True
    assert data["workplace"]["code"] == table.code
    [row] = await rows_at(db, table)
    assert row.release_reason == "left"

    again = await client.post(RELEASE, headers=await device_cookie(worker))
    assert again.json()["data"] == {"released": False, "workplace": None}


# --------------------------------------------------------------------------
# The gate
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("POST", BIND, {"workplace_code": "any_table"}),
        ("POST", RELEASE, None),
        ("GET", PHONE.format(code="any_table"), None),
    ],
)
async def test_a_phone_no_table_code_proved_today_is_told_to_scan_one(
    client, make_worker, unproved_cookie, method, path, body
):
    """«СК-24»: the LAN stopped being the proof; a fresh table's code is."""
    worker = await make_worker("worker")

    resp = await client.request(
        method, path, json=body, headers={**await unproved_cookie(worker), **WAN}
    )

    assert resp.status_code == 403
    assert resp.json()["detail"] == FLOOR_PROOF_REFUSAL


async def test_a_phone_with_no_session_is_asked_to_sign_in(client, db):
    table = await make_workplace(db)

    resp = await client.post(BIND, json={"workplace_code": table.code})

    assert resp.status_code == 401


# --------------------------------------------------------------------------
# The phone's first read
# --------------------------------------------------------------------------


async def test_the_phone_sees_who_holds_the_table_and_where_it_is_itself(
    client, db, make_worker, device_cookie
):
    holder = await make_worker("worker")
    visitor = await make_worker("worker")
    scanned = await make_workplace(db)
    own = await make_workplace(db, "soldering")
    await production.bind_worker(db, holder, scanned.code)
    await production.bind_worker(db, visitor, own.code)

    resp = await client.get(PHONE.format(code=scanned.code), headers=await device_cookie(visitor))

    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["workplace"]["code"] == scanned.code
    assert data["occupant"]["worker_id"] == holder.id
    assert data["own_binding"] == {"code": own.code, "label_uk": own.label_uk}

    mine = await client.get(PHONE.format(code=scanned.code), headers=await device_cookie(holder))
    assert mine.json()["data"]["occupant"]["worker_id"] == holder.id
    assert mine.json()["data"]["own_binding"] is None


def payroll_leaks(payload, number: str, path: str = "$") -> list[str]:
    """Every place in a JSON answer that carries a payroll number: the key, or the value itself."""
    found: list[str] = []
    if isinstance(payload, dict):
        for key, value in payload.items():
            if key == "unique_code":
                found.append(f"{path}.{key}")
            found.extend(payroll_leaks(value, number, f"{path}.{key}"))
    elif isinstance(payload, list):
        for index, value in enumerate(payload):
            found.extend(payroll_leaks(value, number, f"{path}[{index}]"))
    elif isinstance(payload, str) and payload == number:
        found.append(path)
    return found


async def test_the_station_view_never_carries_the_occupants_payroll_number(
    client, db, make_worker, monkeypatch
):
    """«И-6h»: the number is half of the table-PIN login and is issued in sequence."""
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", KIOSK_PASSWORD)
    holder = await make_worker("worker")
    table = await make_workplace(db)
    await production.bind_worker(db, holder, table.code)

    resp = await client.get(
        STATION.format(code=table.code),
        headers={"Cookie": f"kiosk_token={create_kiosk_token()}"},
    )

    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["binding"]["worker_id"] == holder.id
    assert payroll_leaks(data, holder.unique_code) == []


async def test_the_phones_table_view_never_carries_the_occupants_payroll_number(
    client, db, make_worker, device_cookie
):
    """«И-6h»: a colleague's phone at the sticker is shown who, never the number."""
    holder = await make_worker("worker")
    visitor = await make_worker("worker")
    table = await make_workplace(db)
    await production.bind_worker(db, holder, table.code)

    for reader in (visitor, holder):
        resp = await client.get(PHONE.format(code=table.code), headers=await device_cookie(reader))
        assert resp.status_code == 200, resp.text
        data = resp.json()["data"]
        assert data["occupant"]["worker_id"] == holder.id
        assert payroll_leaks(data, holder.unique_code) == []


async def test_the_phone_is_told_an_unknown_table_and_shown_a_switched_off_one(
    client, db, make_worker, device_cookie
):
    worker = await make_worker("worker")
    off = await make_workplace(db, active=False)

    unknown = await client.get(PHONE.format(code="no_such"), headers=await device_cookie(worker))
    assert unknown.status_code == 404
    assert unknown.json()["detail"] == "Стіл «no_such» не знайдено. Перевірте QR на столі."

    shown = await client.get(PHONE.format(code=off.code), headers=await device_cookie(worker))
    assert shown.status_code == 200
    assert shown.json()["data"]["workplace"]["is_active"] is False


# --------------------------------------------------------------------------
# The 23:50 job
# --------------------------------------------------------------------------


async def test_the_shift_end_job_releases_every_open_binding(db, make_worker):
    first = await make_worker("worker")
    second = await make_worker("worker")
    one = await make_workplace(db)
    two = await make_workplace(db, "soldering")
    await production.bind_worker(db, first, one.code)
    await production.bind_worker(db, second, two.code)

    released = await production.close_open_bindings(db)

    assert released >= 2
    for table in (one, two):
        [row] = await rows_at(db, table)
        assert row.release_reason == "shift_end"
        assert row.released_at is not None


# --------------------------------------------------------------------------
# Two phones at once
# --------------------------------------------------------------------------


async def test_two_workers_swapping_tables_at_once_both_get_their_table(monkeypatch):
    """A holds X and takes Y while B holds Y and takes X, in the same instant.

    Each transaction needs both open rows. Taken one statement at a time, each
    would hold the row the other wants next and Postgres would abort one phone
    with a deadlock (a 500). Locked together in id order, the second waits for
    the first, then finds both rows closed and simply binds.

    The barrier makes the worst interleaving certain rather than lucky: after
    its first binding lock each session waits (at most half a second) for the
    other to take one too. Against the two-statement lock that is a deadlock
    every run; against the one-statement lock the second session is still
    blocked in Postgres, so the first times out and carries on.
    """
    racing: set[int] = set()
    both_locked = asyncio.Event()
    real_execute = AsyncSession.execute

    async def execute(self, statement, *args, **kwargs):
        result = await real_execute(self, statement, *args, **kwargs)
        descriptions = getattr(statement, "column_descriptions", None) or [{}]
        if (
            getattr(statement, "_for_update_arg", None) is not None
            and descriptions[0].get("entity") is WorkplaceBinding
            and len(racing) < 2
            and id(self) not in racing
            and self.info.get("racer")
        ):
            racing.add(id(self))
            if len(racing) == 2:
                both_locked.set()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(both_locked.wait(), 0.5)
        return result

    monkeypatch.setattr(AsyncSession, "execute", execute)

    async with AsyncSessionLocal() as setup:
        first, second = (
            Worker(
                full_name=f"Тест {uuid.uuid4().hex[:8]}",
                unique_code=f"T{uuid.uuid4().hex[:8]}",
                system_role="worker",
                specialization="solderer",
            )
            for _ in range(2)
        )
        x, y = (
            Workplace(
                code=f"b_{uuid.uuid4().hex[:10]}",
                station_kind=kind,
                label_uk=f"Стіл {uuid.uuid4().hex[:4]}",
                is_active=True,
            )
            for kind in ("welding", "soldering")
        )
        setup.add_all([first, second, x, y])
        await setup.flush()
        first_id, second_id, x_id, y_id = first.id, second.id, x.id, y.id
        x_code, y_code = x.code, y.code
        await setup.commit()

    async def bind(worker_id: int, code: str, *, racer: bool = False) -> dict:
        async with AsyncSessionLocal() as session:
            session.info["racer"] = racer
            worker = await session.get(Worker, worker_id)
            assert worker is not None
            return await production.bind_worker(session, worker, code, displace=racer)

    try:
        await bind(first_id, x_code)
        await bind(second_id, y_code)

        outcomes = await asyncio.gather(
            bind(first_id, y_code, racer=True),
            bind(second_id, x_code, racer=True),
            return_exceptions=True,
        )

        assert [o["result"] if isinstance(o, dict) else repr(o) for o in outcomes] == [
            "bound",
            "bound",
        ]
        async with AsyncSessionLocal() as check:
            held = (
                await check.execute(
                    select(WorkplaceBinding.worker_id, WorkplaceBinding.workplace_id).where(
                        WorkplaceBinding.workplace_id.in_([x_id, y_id]),
                        WorkplaceBinding.released_at.is_(None),
                    )
                )
            ).tuples()
            assert sorted(held) == sorted([(first_id, y_id), (second_id, x_id)])
    finally:
        async with AsyncSessionLocal() as cleaner:
            await cleaner.execute(
                delete(WorkplaceBinding).where(WorkplaceBinding.workplace_id.in_([x_id, y_id]))
            )
            await cleaner.execute(delete(Workplace).where(Workplace.id.in_([x_id, y_id])))
            await cleaner.execute(delete(Worker).where(Worker.id.in_([first_id, second_id])))
            await cleaner.commit()
