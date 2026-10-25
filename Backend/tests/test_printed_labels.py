"""«Надруковано етикеток» — the card that took the printed count off the board («П-0», 19.09.2026).

The board used to carry this number in its first column under the word
«Зібрано», and the owner read thirteen printed stickers as thirteen assembled
packs. The count is the same; what changed is that it now stands on a card of
its own, over a range the director picks, and says in its own words what it
counts.

Two sources answer two questions. `battery_units` is the labels: every minted
serial, split by article and by whoever held the table. `label_runs` is the
presses of the button: how many were asked for, on which machine, from which
screen, and how many the machine acknowledged.
"""

import uuid
from datetime import date, datetime, timedelta

import pytest
from sqlalchemy import text

from core.serials import mint_serial
from core.timeutils import start_of_day_kyiv
from database.models import BatteryConfig, BatteryUnit, LabelRun, Workplace
from services.production_reads import PRINTED_MAX_DAYS, printed_labels

pytestmark = pytest.mark.db

BASE = "/api/v1/production/printed"

# A fixed past week, so a test never straddles midnight in Kyiv.
MONDAY = date(2026, 9, 7)
TUESDAY = date(2026, 9, 8)

# The schema's one sequence: two tables minting at once must not collide.
_NEXT_SERIAL = text("SELECT nextval('battery_unit_serial_seq')")


def at(day: date, hour: int = 9) -> datetime:
    return start_of_day_kyiv(day) + timedelta(hours=hour)


@pytest.fixture
def make_card(db):
    async def _make(name: str | None = None) -> BatteryConfig:
        card = BatteryConfig(name=name or f"PRO-PRN-{uuid.uuid4().hex[:8]}", norm=1)
        db.add(card)
        await db.flush()
        return card

    return _make


@pytest.fixture
def make_table(db):
    async def _make() -> Workplace:
        table = Workplace(
            code=f"a_{uuid.uuid4().hex[:10]}",
            station_kind="assembly",
            label_uk=f"Збирання {uuid.uuid4().hex[:4]}",
        )
        db.add(table)
        await db.flush()
        return table

    return _make


@pytest.fixture
def mint(db):
    """One label, on a day of its own choosing — `created_at` is what the card reads.

    A minted label stands at `printed` until the assembly bench scans it
    («П-1», 20.09.2026), so that is the fixture's default; a test that needs
    a pack somebody has already built asks for the stage it wants.
    """

    async def _mint(
        card, when: datetime, worker=None, count: int = 1, stage: str = "printed"
    ) -> None:
        for _ in range(count):
            n = (await db.execute(_NEXT_SERIAL)).scalar_one()
            db.add(
                BatteryUnit(
                    serial=mint_serial(n),
                    battery_id=card.id,
                    current_stage=stage,
                    created_at=when,
                    created_by_id=worker.id if worker is not None else None,
                )
            )
        await db.flush()

    return _mint


@pytest.fixture
def make_run(db):
    async def _make(when: datetime, **kw) -> LabelRun:
        run = LabelRun(
            workplace_id=kw.pop("workplace_id", None),
            actor_worker_id=kw.pop("actor_worker_id", None),
            printer_code=kw.pop("printer_code", "spec"),
            label_kind=kw.pop("label_kind", "unit_qr"),
            requested=kw.pop("requested", 1),
            printed=kw.pop("printed", None),
            unprinted=kw.pop("unprinted", None),
            source=kw.pop("source", "phone"),
            created_at=when,
        )
        db.add(run)
        await db.flush()
        return run

    return _make


async def test_the_labels_of_a_day_are_counted_split_and_credited(db, make_worker, make_card, mint):
    packer = await make_worker("worker", specialization="assembler")
    one = await make_card("PRO-PRN-AAA")
    two = await make_card("PRO-PRN-BBB")
    await mint(one, at(MONDAY), packer, count=3)
    await mint(two, at(MONDAY, hour=14), packer, count=1, stage="assembled")
    # The day before and the day after are outside the range on purpose.
    await mint(one, at(MONDAY - timedelta(days=1)), packer)
    await mint(one, at(TUESDAY), packer)

    data = await printed_labels(db, MONDAY, MONDAY)

    assert data["start"] == MONDAY.isoformat()
    assert data["end"] == MONDAY.isoformat()
    assert data["total"] == 4
    assert data["by_battery"] == [
        {"battery_id": one.id, "battery_name": one.name, "count": 3},
        {"battery_id": two.id, "battery_name": two.name, "count": 1},
    ]
    assert data["by_worker"] == [
        {"worker_id": packer.id, "worker_name": packer.full_name, "count": 4}
    ]
    assert data["unattributed"] == 0
    # Three of the four are still paper: one holder was filled and scanned.
    assert data["unscanned"] == 3


async def test_labels_minted_at_a_table_nobody_held_belong_to_nobody(
    db, make_worker, make_card, mint
):
    """The same rule an unattributed scan follows: counted in the totals, in nobody's column."""
    packer = await make_worker("worker", specialization="assembler")
    card = await make_card()
    await mint(card, at(MONDAY), packer, count=2)
    await mint(card, at(MONDAY, hour=11), None, count=5)

    data = await printed_labels(db, MONDAY, MONDAY)

    assert data["total"] == 7
    assert data["by_worker"] == [
        {"worker_id": packer.id, "worker_name": packer.full_name, "count": 2}
    ]
    assert data["unattributed"] == 5
    # The article split keeps every label: it counts labels, not people.
    assert sum(row["count"] for row in data["by_battery"]) == 7


async def test_a_range_is_inclusive_at_both_ends_and_reversed_ends_are_swapped(
    db, make_worker, make_card, mint
):
    """A director who picks the ends the wrong way round gets the range, not an error."""
    packer = await make_worker("worker", specialization="assembler")
    card = await make_card()
    await mint(card, at(MONDAY), packer)
    await mint(card, at(TUESDAY, hour=23), packer)

    forwards = await printed_labels(db, MONDAY, TUESDAY)
    backwards = await printed_labels(db, TUESDAY, MONDAY)

    assert forwards["total"] == 2
    assert backwards == forwards


async def test_a_range_past_the_ceiling_is_refused_with_its_sentence(db):
    with pytest.raises(ValueError) as refusal:
        await printed_labels(db, MONDAY, MONDAY + timedelta(days=PRINTED_MAX_DAYS))

    assert str(PRINTED_MAX_DAYS) in str(refusal.value)
    assert "коротший" in str(refusal.value)


async def test_the_runs_carry_who_where_and_what_the_machine_confirmed(
    db, make_worker, make_table, make_run
):
    packer = await make_worker("worker", specialization="assembler")
    table = await make_table()
    await make_run(
        at(MONDAY, hour=8),
        workplace_id=table.id,
        actor_worker_id=packer.id,
        printer_code="st_a1_1",
        requested=5,
        printed=3,
        unprinted=["0000000011", "0000000012"],
        source="phone",
    )
    # A run on a server printer is never acknowledged, so `printed` stays null.
    await make_run(at(MONDAY, hour=10), requested=2, source="station")
    # A badge run is not a unit label and must not be counted here. Its source
    # is `panel`, not `tablet`: «tablet» joins the CHECK only with «О-7», and
    # this card must not wait on another batch's migration to be tested.
    await make_run(at(MONDAY, hour=11), label_kind="people", requested=40, source="panel")

    data = await printed_labels(db, MONDAY, MONDAY)

    assert data["runs_total"] == 2
    assert data["requested_total"] == 7
    assert data["runs_shown"] == 2
    newest, oldest = data["runs"]
    assert newest["worker_name"] is None
    assert newest["printed"] is None
    assert newest["unprinted"] == 0
    assert oldest["worker_id"] == packer.id
    assert oldest["worker_name"] == packer.full_name
    assert oldest["workplace_code"] == table.code
    assert oldest["printer_code"] == "st_a1_1"
    assert oldest["printed"] == 3
    assert oldest["unprinted"] == 2


async def test_a_run_whose_worker_card_is_gone_is_credited_to_nobody(db, make_run):
    """`actor_worker_id` is SET NULL, so a deleted card and a free table look the same.

    The card writes «нікому не зараховано» over both rather than claiming a
    card was deleted when nobody was standing at the table.
    """
    await make_run(at(MONDAY), actor_worker_id=None, requested=1)

    [run] = (await printed_labels(db, MONDAY, MONDAY))["runs"]

    assert run["worker_id"] is None
    assert run["worker_name"] is None


async def test_the_card_needs_view_production_and_answers_today_by_default(
    client, make_worker, auth_cookie
):
    # A line worker, not «Старший»: the senior reads the floor since «КЯ-4»
    # (25.10.2026), VIEW_PRODUCTION in his bundle.
    line_worker = await make_worker(role="worker")
    foreman = await make_worker(role="sub_admin")

    assert (await client.get(BASE, headers=auth_cookie(line_worker))).status_code == 403

    resp = await client.get(BASE, headers=auth_cookie(foreman))

    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["start"] == data["end"]
    assert set(data) == {
        "start",
        "end",
        "total",
        "unscanned",
        "discarded",
        "erased",
        "unattributed",
        "runs_total",
        "requested_total",
        "runs_shown",
        "runs_limit",
        "by_battery",
        "by_worker",
        "runs",
    }


async def test_the_route_refuses_a_range_past_the_ceiling_in_ukrainian(
    client, make_worker, auth_cookie
):
    foreman = await make_worker(role="sub_admin")
    far = MONDAY + timedelta(days=PRINTED_MAX_DAYS)

    resp = await client.get(
        f"{BASE}?start={MONDAY.isoformat()}&end={far.isoformat()}", headers=auth_cookie(foreman)
    )

    assert resp.status_code == 422, resp.text
    assert "коротший" in resp.json()["detail"]
