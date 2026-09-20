"""The scan book against the foreman's book, row by row (batch «З», «З-4»).

Rows meet on `worker_id` and the article's name, never on a person's name;
the foreman's side is the consolidated `net`, never a raw sum; a rework pass
is never scanned twice; and a day with nothing scanned has no bind rate
rather than a rate of zero.
"""

import uuid
from datetime import date, timedelta

import pytest
from sqlalchemy import text

from core.serials import mint_serial
from core.timeutils import start_of_day_kyiv
from database.models import BatteryConfig, BatteryUnit, StageEvent, TaskType, WorkLog
from services import production_reads

pytestmark = pytest.mark.db

DAY = date(2026, 9, 4)


def at(minute: int):
    return start_of_day_kyiv(DAY) + timedelta(hours=9, minutes=minute)


@pytest.fixture
async def card(db) -> BatteryConfig:
    row = BatteryConfig(name=f"PRO-RECON-{uuid.uuid4().hex[:8]}", norm=1)
    db.add(row)
    await db.flush()
    return row


@pytest.fixture
def scan(db):
    """`count` events of one stage, each on its own unit; `worker=None` is an unbound table."""

    async def _scan(card, stage: str, worker=None, count: int = 1, **kw) -> list[BatteryUnit]:
        units = []
        for _ in range(count):
            n = (await db.execute(text("SELECT nextval('battery_unit_serial_seq')"))).scalar_one()
            units.append(BatteryUnit(serial=mint_serial(n), battery_id=card.id))
        db.add_all(units)
        await db.flush()
        db.add_all(
            StageEvent(
                unit_id=unit.id,
                stage=stage,
                worker_id=worker.id if worker is not None else None,
                scanned_at=at(i),
                source=kw.get("source", "station"),
            )
            for i, unit in enumerate(units)
        )
        await db.flush()
        return units

    return _scan


@pytest.fixture
def foreman_book(db, make_worker, make_shift):
    """A foreman's shift on the test day with one output row per call."""

    async def _log(worker, card, task: TaskType, amount: int, shift=None):
        shift = shift or await make_shift(await make_worker(role="sub_admin"), date=DAY)
        db.add(
            WorkLog(
                shift_id=shift.id,
                worker_id=worker.id,
                battery_name=card.name,
                task_type=task.value,
                amount=amount,
            )
        )
        await db.flush()
        return shift

    return _log


def rows_for(data, card):
    return [r for r in data["rows"] if r["battery_name"] == card.name]


async def test_namesakes_stay_two_rows(client, make_worker, auth_cookie, card, scan, foreman_book):
    """Two Ivanenkos are two ids; a join on the name would merge their days into one."""
    first = await make_worker(full_name="Іваненко Іван")
    second = await make_worker(full_name="Іваненко Іван")
    await scan(card, "welded", first, 3)
    await scan(card, "welded", second, 3)
    await foreman_book(first, card, TaskType.WELDING, 3)
    await foreman_book(second, card, TaskType.WELDING, 5)

    resp = await client.get(
        f"/api/v1/production/reconcile?date={DAY.isoformat()}",
        headers=auth_cookie(await make_worker(role="sub_admin")),
    )

    rows = rows_for(resp.json()["data"], card)
    assert [(r["worker_id"], r["scanned"], r["foreman"], r["delta"]) for r in rows] == [
        (second.id, 3, 5, -2),
        (first.id, 3, 3, 0),
    ]
    assert {r["task"] for r in rows} == {"welding"}


async def test_the_drilldown_lists_each_foremans_lines_as_written(
    client, make_worker, auth_cookie, card, foreman_book
):
    """«Звірка» shows the consolidated figure; the drilldown shows what it was made of.

    Two foremen's ten and nine solders are one row of nine in the reconciliation
    and two lines here, each under its foreman. Assembly is no task a scan
    stands for, so it is left out.
    """
    worker = await make_worker()
    await foreman_book(worker, card, TaskType.SOLDERING, 10)
    await foreman_book(worker, card, TaskType.SOLDERING, 9)
    await foreman_book(worker, card, TaskType.ASSEMBLY, 4)
    headers = auth_cookie(await make_worker(role="sub_admin"))

    resp = await client.get(
        f"/api/v1/production/worker/{worker.id}/foreman-lines?date={DAY.isoformat()}",
        headers=headers,
    )

    assert resp.status_code == 200, resp.text
    lines = resp.json()["data"]
    assert [(line["task"], line["amount"], line["battery_name"]) for line in lines] == [
        ("soldering", 10, card.name),
        ("soldering", 9, card.name),
    ]
    assert len({line["foreman_name"] for line in lines}) == 2
    assert all(line["foreman_name"] for line in lines)

    missing = await client.get(
        f"/api/v1/production/worker/999999999/foreman-lines?date={DAY.isoformat()}",
        headers=headers,
    )
    assert missing.status_code == 404
    senior = await make_worker(role="senior")
    refused = await client.get(
        f"/api/v1/production/worker/{worker.id}/foreman-lines", headers=auth_cookie(senior)
    )
    assert refused.status_code == 403


async def test_the_foreman_side_is_consolidated_never_summed(
    db, make_worker, card, scan, foreman_book
):
    """Two foremen filing the same ten solders is ten, as the evening export says."""
    worker = await make_worker()
    await scan(card, "soldered", worker, 10)
    await foreman_book(worker, card, TaskType.SOLDERING, 10)
    await foreman_book(worker, card, TaskType.SOLDERING, 10)

    [row] = rows_for(await production_reads.reconcile(db, DAY), card)

    assert (row["task"], row["scanned"], row["foreman"], row["delta"]) == ("soldering", 10, 10, 0)


async def test_a_rework_pass_is_never_scanned_twice(db, make_worker, card, scan, foreman_book):
    worker = await make_worker()
    [unit] = await scan(card, "welded", worker, 1)
    unit.rework_pass = 2
    db.add(
        StageEvent(
            unit_id=unit.id,
            stage="welded",
            pass_no=2,
            worker_id=worker.id,
            scanned_at=at(30),
            source="station",
        )
    )
    await db.flush()
    await foreman_book(worker, card, TaskType.WELDING, 1)

    [row] = rows_for(await production_reads.reconcile(db, DAY), card)

    assert (row["scanned"], row["foreman"], row["delta"]) == (1, 1, 0)


async def test_a_deleted_workers_rows_say_the_card_is_gone(db, make_worker, card, foreman_book):
    worker = await make_worker()
    await foreman_book(worker, card, TaskType.WELDING, 7)
    await db.execute(text("DELETE FROM workers WHERE id = :id"), {"id": worker.id})

    [row] = rows_for(await production_reads.reconcile(db, DAY), card)

    assert row == {
        "worker_id": None,
        "full_name": "картку видалено",
        "battery_name": card.name,
        "task": "welding",
        "scanned": 0,
        "foreman": 7,
        "delta": -7,
    }


async def test_rows_are_sorted_by_the_size_of_the_disagreement(
    db, make_worker, card, scan, foreman_book
):
    agrees, short, over = await make_worker(), await make_worker(), await make_worker()
    await scan(card, "welded", agrees, 2)
    await foreman_book(agrees, card, TaskType.WELDING, 2)
    await scan(card, "welded", short, 1)
    await foreman_book(short, card, TaskType.WELDING, 3)
    await scan(card, "welded", over, 6)

    rows = rows_for(await production_reads.reconcile(db, DAY), card)

    assert [(r["worker_id"], r["delta"]) for r in rows] == [
        (over.id, 6),
        (short.id, -2),
        (agrees.id, 0),
    ]


async def test_bind_rate_is_null_on_a_day_nobody_scanned(db):
    data = await production_reads.reconcile(db, date(2020, 1, 6))

    assert data["rows"] == []
    assert data["totals"] == {"scanned": 0, "foreman": 0, "unattributed": 0, "bind_rate": None}


async def test_bind_rate_is_the_share_of_scans_somebody_was_bound_for(db, make_worker, card, scan):
    """A reprint is a label, not a scan at a table, and stays out of both halves."""
    worker = await make_worker()
    await scan(card, "welded", worker, 2)
    await scan(card, "tested_ok", worker, 1)
    await scan(card, "welded", None, 1)
    await scan(card, "reprint", None, 1)

    totals = (await production_reads.reconcile(db, DAY))["totals"]

    assert totals["unattributed"] == 1
    assert totals["bind_rate"] == 0.75
    assert totals["scanned"] == 2


async def test_an_assembly_scan_moves_the_rate_and_adds_no_row(db, make_worker, card, scan):
    """Since «П-1» the assembly bench scans, so its scans are work somebody is bound for.

    They are not a paid task, though: the foreman's book has no assembly line to
    meet, so the scan counts in the rate and stays out of the rows. A board that
    added it as a row would show a delta of +N against a book that can never
    hold it.
    """
    worker = await make_worker()
    await scan(card, "assembled", worker, 1)
    await scan(card, "assembled", None, 1)
    await scan(card, "welded", worker, 1)

    totals = (await production_reads.reconcile(db, DAY))["totals"]

    assert totals["unattributed"] == 1
    assert totals["bind_rate"] == round(2 / 3, 4)
    assert totals["scanned"] == 1
