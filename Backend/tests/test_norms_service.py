"""The percent-norm service reads the right book and hands core/norms the right rows (batch «З», «З-7»).

`tests/test_norms.py` proves the arithmetic on hand-built ticks. This file
proves what the arithmetic is given: which events count (pass 1 only), which
book answers when the scans are silent (the foreman's, through
`consolidate_output`), whose post prices a premium unit (the scan's snapshot),
and that the premium line exists while the toggle that pays it is off.

Everything happens on a fixed past Kyiv day so that no other test's «today»
can land in the figures.
"""

import uuid
from datetime import date, timedelta

import pytest
from sqlalchemy import text

from core.serials import mint_serial
from core.timeutils import start_of_day_kyiv
from database.models import (
    BatteryConfig,
    BatteryRoleBonus,
    BatteryUnit,
    Specialization,
    StageEvent,
    TaskType,
    WorkLog,
)
from services import norms_service
from services.payments import payroll_settings

pytestmark = pytest.mark.db

DAY = date(2026, 9, 2)


def at(minute: int, day: date = DAY):
    """A moment on the test day, `minute` minutes into the morning shift."""
    return start_of_day_kyiv(day) + timedelta(hours=8, minutes=minute)


@pytest.fixture
def make_card(db):
    async def _make(norm: int = 1, norm_weld: int | None = None) -> BatteryConfig:
        card = BatteryConfig(
            name=f"PRO-NORM-{uuid.uuid4().hex[:8]}", norm=norm, norm_weld=norm_weld
        )
        db.add(card)
        await db.flush()
        return card

    return _make


@pytest.fixture
def make_post(db):
    """A post in «Довідник посад»: a premium row's FK is RESTRICT onto a real one."""

    async def _make() -> Specialization:
        post = Specialization(
            code=f"post_{uuid.uuid4().hex[:8]}", label_uk="Посада для норми", display_order=900
        )
        db.add(post)
        await db.flush()
        return post

    return _make


@pytest.fixture
def scan(db):
    """`count` scans by one person, each on its own unit, a minute apart from `first`."""

    async def _scan(worker, card, stage: str, count: int = 1, first: int = 0, spec=...):
        units = []
        for _ in range(count):
            n = (await db.execute(text("SELECT nextval('battery_unit_serial_seq')"))).scalar_one()
            units.append(
                BatteryUnit(serial=mint_serial(n), battery_id=card.id, current_stage=stage)
            )
        db.add_all(units)
        await db.flush()
        db.add_all(
            StageEvent(
                unit_id=unit.id,
                stage=stage,
                pass_no=1,
                worker_id=worker.id,
                specialization_code=worker.specialization if spec is ... else spec,
                scanned_at=at(first + i),
                source="station",
            )
            for i, unit in enumerate(units)
        )
        await db.flush()
        return units

    return _scan


@pytest.fixture
async def bonus_off(db):
    """The shipped settings: threshold 105, premium not paid."""
    settings = await payroll_settings(db)
    settings.piece_bonus_enabled = False
    settings.piece_bonus_threshold = 105
    await db.flush()
    return settings


async def rate(db, card, post, kopecks: int) -> None:
    db.add(
        BatteryRoleBonus(battery_id=card.id, specialization_code=post.code, bonus_kopecks=kopecks)
    )
    await db.flush()


async def foreman_log(db, shift, worker, card_name: str, task: TaskType, amount: int, **kw):
    db.add(
        WorkLog(
            shift_id=shift.id,
            worker_id=worker.id,
            battery_name=card_name,
            task_type=task.value,
            amount=amount,
            **kw,
        )
    )
    await db.flush()


async def test_a_null_welding_norm_reports_no_percentage(db, make_worker, make_card, scan):
    """NULL `norm_weld` is «не задано», never 1 — forty welds are not 4000 %."""
    worker = await make_worker()
    card = await make_card(norm=1, norm_weld=None)
    await scan(worker, card, "welded", 5)

    day = await norms_service.worker_norms(db, worker.id, DAY)

    assert day["source"] == "scans"
    [welding] = day["tasks"]
    assert welding["task"] == "welding"
    assert welding["percent"] is None
    assert welding["without_norm"] == 5
    assert welding["articles"] == [
        {
            "battery_id": card.id,
            "battery_name": card.name,
            "count": 5,
            "norm": None,
            "percent": None,
        }
    ]
    assert (welding["over_norm_units"], welding["bonus_kopecks"]) == (0, 0)


async def test_the_mixed_article_rule_leaves_the_unmeasured_article_beside_the_figure(
    db, make_worker, make_card, scan
):
    worker = await make_worker()
    measured = await make_card(norm_weld=10)
    unmeasured = await make_card(norm_weld=None)
    await scan(worker, measured, "welded", 5, first=0)
    await scan(worker, unmeasured, "welded", 3, first=10)

    [welding] = (await norms_service.worker_norms(db, worker.id, DAY))["tasks"]

    assert welding["percent"] == 50.0
    assert welding["without_norm"] == 3
    by_card = {a["battery_id"]: a for a in welding["articles"]}
    assert by_card[measured.id]["percent"] == 50.0
    assert by_card[unmeasured.id]["percent"] is None


async def test_the_whole_day_sums_norm_shares_across_both_tasks(db, make_worker, make_card, scan):
    """The board's one bar: every (task, article) pair with a norm, one sum."""
    worker = await make_worker()
    weld_card = await make_card(norm_weld=10)
    unmeasured = await make_card(norm_weld=None)
    solder_card = await make_card(norm=20)
    await scan(worker, weld_card, "welded", 5, first=0)
    await scan(worker, unmeasured, "welded", 3, first=10)
    await scan(worker, solder_card, "soldered", 10, first=20)

    day = await norms_service.worker_norms(db, worker.id, DAY)

    assert [t["task"] for t in day["tasks"]] == ["welding", "soldering"]
    assert [t["percent"] for t in day["tasks"]] == [50.0, 50.0]
    assert norms_service.day_percent(day) == (100.0, 3)


async def test_over_norm_units_are_the_tail_and_priced_by_their_own_article(
    db, make_worker, make_card, make_post, scan, bonus_off
):
    """Exactly 105 % is still the norm; the unit that crosses it is the first premium unit.

    Ten units of a norm-10 card are 100 %, the first unit of a norm-20 card
    brings the day to exactly 105 % (not over), the second to 110 % (over) —
    and it is that card's rate that the one premium unit earns.
    """
    post = await make_post()
    worker = await make_worker(specialization=post.code)
    easy = await make_card(norm_weld=10)
    hard = await make_card(norm_weld=20)
    await rate(db, easy, post, 999)
    await rate(db, hard, post, 2050)
    await scan(worker, easy, "welded", 10, first=0)
    await scan(worker, hard, "welded", 2, first=10)

    [welding] = (await norms_service.worker_norms(db, worker.id, DAY))["tasks"]

    assert welding["percent"] == 110.0
    assert welding["over_norm_units"] == 1
    assert welding["bonus_kopecks"] == 2050


async def test_a_rework_pass_does_not_count(db, make_worker, make_card, scan):
    """A reopened pack welded again is «переробка»: it was counted the first time through."""
    worker = await make_worker()
    card = await make_card(norm_weld=4)
    [reworked] = await scan(worker, card, "welded", 1, first=0)
    await scan(worker, card, "welded", 1, first=1)
    reworked.rework_pass = 2
    db.add(
        StageEvent(
            unit_id=reworked.id,
            stage="welded",
            pass_no=2,
            worker_id=worker.id,
            specialization_code=worker.specialization,
            scanned_at=at(30),
            source="station",
        )
    )
    await db.flush()

    [welding] = (await norms_service.worker_norms(db, worker.id, DAY))["tasks"]

    assert welding["articles"][0]["count"] == 2
    assert welding["percent"] == 50.0


async def test_the_bonus_line_is_computed_while_the_toggle_is_off(
    db, make_worker, make_card, make_post, scan, bonus_off
):
    """Shown in reconciliation first, paid only once the owner switches it on."""
    post = await make_post()
    worker = await make_worker(specialization=post.code)
    card = await make_card(norm_weld=1)
    await rate(db, card, post, 500)
    await scan(worker, card, "welded", 3)

    day = await norms_service.worker_norms(db, worker.id, DAY)

    assert day["bonus_enabled"] is False
    assert day["threshold"] == 105
    # 100 %, 200 %, 300 %: the second and the third are past 105.
    assert day["tasks"][0]["over_norm_units"] == 2
    assert day["tasks"][0]["bonus_kopecks"] == 1000


async def test_the_rate_follows_the_post_the_scan_was_made_under(
    db, make_worker, make_card, make_post, scan, bonus_off
):
    """A promotion after the shift does not reprice the shift."""
    then = await make_post()
    now = await make_post()
    worker = await make_worker(specialization=now.code)
    card = await make_card(norm_weld=1)
    await rate(db, card, then, 700)
    await rate(db, card, now, 5)
    await scan(worker, card, "welded", 2, spec=then.code)

    [welding] = (await norms_service.worker_norms(db, worker.id, DAY))["tasks"]

    assert welding["bonus_kopecks"] == 700


async def test_the_fallback_goes_through_consolidate_output_and_two_foremen_do_not_double(
    db, make_worker, make_shift, make_card, monkeypatch
):
    """No scans that day: the foreman's book, merged — forty filed twice is forty."""
    seen: list[int] = []
    original = norms_service.consolidate_output

    def spy(rows):
        seen.append(len(rows))
        return original(rows)

    monkeypatch.setattr(norms_service, "consolidate_output", spy)
    worker = await make_worker()
    card = await make_card(norm=40)
    for _ in range(2):
        shift = await make_shift(await make_worker(role="sub_admin"), date=DAY)
        await foreman_log(db, shift, worker, card.name, TaskType.SOLDERING, 40)

    day = await norms_service.worker_norms(db, worker.id, DAY)

    assert seen == [2]
    assert day["source"] == "foreman"
    [soldering] = day["tasks"]
    assert soldering["articles"][0]["count"] == 40
    assert soldering["percent"] == 100.0


async def test_the_fallback_is_net_of_defects(db, make_worker, make_shift, make_card):
    worker = await make_worker()
    card = await make_card(norm_weld=37)
    shift = await make_shift(await make_worker(role="sub_admin"), date=DAY)
    await foreman_log(db, shift, worker, card.name, TaskType.WELDING, 40)
    await foreman_log(
        db, shift, worker, card.name, TaskType.WELDING, 3, is_defect=True, defect_stage="ВТК"
    )

    [welding] = (await norms_service.worker_norms(db, worker.id, DAY))["tasks"]

    assert welding["articles"][0]["count"] == 37
    assert welding["percent"] == 100.0


async def test_the_fallback_prices_premium_units_by_the_current_post(
    db, make_worker, make_shift, make_card, make_post, bonus_off
):
    """The foreman's book has no post snapshot; the approximation says whose post it used."""
    post = await make_post()
    worker = await make_worker(specialization=post.code)
    card = await make_card(norm=1)
    await rate(db, card, post, 300)
    shift = await make_shift(await make_worker(role="sub_admin"), date=DAY)
    await foreman_log(db, shift, worker, card.name, TaskType.SOLDERING, 3)

    day = await norms_service.worker_norms(db, worker.id, DAY)

    assert day["source"] == "foreman"
    assert day["tasks"][0]["over_norm_units"] == 2
    assert day["tasks"][0]["bonus_kopecks"] == 600


async def test_a_day_with_scans_ignores_the_foreman_book(
    db, make_worker, make_shift, make_card, scan
):
    worker = await make_worker()
    card = await make_card(norm=10, norm_weld=10)
    await scan(worker, card, "welded", 1)
    shift = await make_shift(await make_worker(role="sub_admin"), date=DAY)
    await foreman_log(db, shift, worker, card.name, TaskType.SOLDERING, 40)

    day = await norms_service.worker_norms(db, worker.id, DAY)

    assert day["source"] == "scans"
    assert [t["task"] for t in day["tasks"]] == ["welding"]


async def test_an_article_no_card_carries_counts_without_a_norm(db, make_worker, make_shift):
    worker = await make_worker()
    shift = await make_shift(await make_worker(role="sub_admin"), date=DAY)
    await foreman_log(
        db, shift, worker, f"НЕМАЄ-КАРТКИ-{uuid.uuid4().hex[:6]}", TaskType.WELDING, 4
    )

    [welding] = (await norms_service.worker_norms(db, worker.id, DAY))["tasks"]

    assert welding["percent"] is None
    assert welding["without_norm"] == 4
    assert welding["articles"][0]["battery_id"] < 0


async def test_a_person_with_nothing_on_the_day_has_no_tasks(db, make_worker):
    worker = await make_worker()

    day = await norms_service.worker_norms(db, worker.id, DAY)

    assert day["tasks"] == []
    assert norms_service.day_percent(day) == (None, 0)


async def test_without_ids_the_day_holds_scanners_and_the_foreman_book_people(
    db, make_worker, make_shift, make_card, scan
):
    scanner = await make_worker()
    paper = await make_worker()
    card = await make_card(norm=5, norm_weld=5)
    await scan(scanner, card, "welded", 1)
    shift = await make_shift(await make_worker(role="sub_admin"), date=DAY)
    await foreman_log(db, shift, paper, card.name, TaskType.SOLDERING, 5)

    days = await norms_service.day_norms(db, DAY)

    assert days[scanner.id]["source"] == "scans"
    assert days[paper.id]["source"] == "foreman"
    assert days[paper.id]["tasks"][0]["percent"] == 100.0
