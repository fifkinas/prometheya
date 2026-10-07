"""«Викинуті» and «Стерті» — the two ways a label leaves the roll («П-8», 20.09.2026).

A label nobody stuck on a pack is paper, and the plant has two answers for it.
«Викинути» keeps the row and stamps it: the number stops working at every
bench, the printed card still counts it, and a foreman puts it back with one
button. «Стерти назавжди» deletes the row and leaves a tombstone behind it, so
the printed count of that day does not move while the number itself is gone.

The file runs in that order — the reversible half first, then the one that is
not — because the second only ever reaches what the first has already binned.
"""

import uuid
from datetime import date, datetime, timedelta

import pytest
from sqlalchemy import func, select, text

from core.errors import ConflictError
from core.permissions import Permission
from core.role_registry import BUILTIN_ROLES, SUPERVISOR_RANK
from core.serials import mint_serial
from core.timeutils import now_kyiv, start_of_day_kyiv, to_kyiv, today_kyiv
from database.models import BatteryConfig, BatteryUnit, ErasedLabel, LabelRun, StageEvent, Workplace
from services import production_service as production
from services.production_reads import printed_labels
from services.ws_manager import manager

pytestmark = pytest.mark.db

# The schema's one sequence: two tables minting at once must not collide.
_NEXT_SERIAL = text("SELECT nextval('battery_unit_serial_seq')")

# A label is erasable only once it has lain in the bin longer than this, so
# every date below is counted back from the plant's own today rather than
# pinned to a week in the past.
OLD = production.ERASE_MIN_AGE_DAYS + 1


def at(day: date, hour: int = 9) -> datetime:
    return start_of_day_kyiv(day) + timedelta(hours=hour)


def days_ago(n: int, hour: int = 9) -> datetime:
    return at(today_kyiv() - timedelta(days=n), hour)


@pytest.fixture
def make_card(db):
    async def _make(name: str | None = None) -> BatteryConfig:
        card = BatteryConfig(name=name or f"PRO-BIN-{uuid.uuid4().hex[:8]}", norm=1)
        db.add(card)
        await db.flush()
        return card

    return _make


@pytest.fixture
def make_table(db):
    async def _make(kind: str = "assembly") -> Workplace:
        table = Workplace(
            code=f"{kind[0]}_{uuid.uuid4().hex[:10]}",
            station_kind=kind,
            label_uk=f"Стіл {uuid.uuid4().hex[:4]}",
        )
        db.add(table)
        await db.flush()
        return table

    return _make


@pytest.fixture
def mint(db):
    """Labels off the roll, on a day of their own choosing.

    `printed` is what the mint writes since «П-1»: a serial exists, nothing is
    built, and that is exactly the population the bin may take.
    """

    async def _mint(
        card, when: datetime, worker=None, count: int = 1, stage: str = "printed"
    ) -> list[BatteryUnit]:
        units = []
        for _ in range(count):
            n = (await db.execute(_NEXT_SERIAL)).scalar_one()
            unit = BatteryUnit(
                serial=mint_serial(n),
                battery_id=card.id,
                current_stage=stage,
                created_at=when,
                created_by_id=worker.id if worker is not None else None,
            )
            db.add(unit)
            units.append(unit)
        await db.flush()
        return units

    return _mint


@pytest.fixture
def bin_them(db):
    """Plant a sweep that happened days ago, which no service call can do.

    The service stamps `now_kyiv()`, and the erase fences are measured in days
    — so the only way to test them is to write the bin's own two columns by
    hand at a moment the clock has already passed.
    """

    async def _bin(units, when: datetime, by: str = "Бригадир Тест") -> None:
        for unit in units:
            unit.current_stage = "discarded"
            unit.discarded_at = when
            unit.discarded_by_name = by
        await db.flush()

    return _bin


@pytest.fixture
def make_run(db):
    """A print run with labels it never confirmed — the fourth erase fence."""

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


@pytest.fixture
def make_event(db):
    """One scan against a unit — what makes a binned label unerasable."""

    async def _make(unit: BatteryUnit, stage: str = "welded", when: datetime | None = None):
        event = StageEvent(
            unit_id=unit.id,
            stage=stage,
            pass_no=unit.rework_pass,
            scanned_at=when or now_kyiv(),
            source="station",
        )
        db.add(event)
        await db.flush()
        return event

    return _make


@pytest.fixture(autouse=True)
def quiet_topics(monkeypatch):
    async def swallow(topic: str, reason: str) -> None:
        return None

    monkeypatch.setattr(manager, "notify_topic", swallow)


# --- The soft half: the number is binned, and a foreman brings it back -------


async def test_the_phone_bins_its_own_unused_labels_of_the_day(db, make_worker, make_card, mint):
    packer = await make_worker("worker", specialization="assembler")
    card = await make_card()
    mine = await mint(card, days_ago(0), packer, count=3)
    serials = [unit.serial for unit in mine]

    answer = await production.discard_my_labels(db, packer, today_kyiv(), serials)

    assert answer["discarded"] == 3
    # The list comes back in the order the database handed the rows over —
    # a sweep is a set of numbers, not a sequence.
    assert sorted(answer["serials"]) == sorted(serials)
    assert answer["by_battery"] == [{"battery_id": card.id, "battery_name": card.name, "count": 3}]
    for unit in mine:
        await db.refresh(unit)
        assert unit.current_stage == "discarded"
        assert unit.discarded_by_name == packer.full_name
    # One press of one button is one moment: «Повернути все зі списання 14:32»
    # is a single equality on this column, not a range around it.
    assert len({unit.discarded_at for unit in mine}) == 1


async def test_a_label_read_between_the_look_and_the_tap_is_not_binned(
    db, make_worker, make_card, mint
):
    packer = await make_worker("worker", specialization="assembler")
    card = await make_card()
    mine = await mint(card, days_ago(0), packer, count=3)
    # The middle sticker went onto a holder while the phone was showing the list.
    mine[1].current_stage = "assembled"
    await db.flush()

    with pytest.raises(ConflictError) as refusal:
        await production.discard_my_labels(db, packer, today_kyiv(), [u.serial for u in mine])

    assert refusal.value.detail == production.DISCARD_COUNT_CHANGED_PHONE.format(
        found=2, expected=3
    )
    # Nothing moved: a sweep that cannot take the whole handful takes none of it.
    for unit in mine:
        await db.refresh(unit)
    assert [unit.current_stage for unit in mine] == ["printed", "assembled", "printed"]


async def test_a_day_older_than_yesterday_is_not_the_phones_to_bin(
    db, make_worker, make_card, mint
):
    packer = await make_worker("worker", specialization="assembler")
    card = await make_card()
    old = await mint(card, days_ago(2), packer)

    with pytest.raises(ConflictError) as refusal:
        await production.discard_my_labels(
            db, packer, today_kyiv() - timedelta(days=2), [old[0].serial]
        )

    assert refusal.value.detail == production.DISCARD_TOO_OLD
    await db.refresh(old[0])
    assert old[0].current_stage == "printed"


async def test_the_phone_reaches_only_the_paper_its_owner_printed(db, make_worker, make_card, mint):
    packer = await make_worker("worker", specialization="assembler")
    somebody_else = await make_worker("worker", specialization="assembler")
    card = await make_card()
    theirs = await mint(card, days_ago(0), somebody_else)

    with pytest.raises(ConflictError) as refusal:
        await production.discard_my_labels(db, packer, today_kyiv(), [theirs[0].serial])

    # Not «not found»: the phone was told how many of the numbers it named are
    # still its own to bin, and that answer is none.
    assert refusal.value.detail == production.DISCARD_COUNT_CHANGED_PHONE.format(
        found=0, expected=1
    )
    await db.refresh(theirs[0])
    assert theirs[0].current_stage == "printed"


async def test_the_panel_bins_one_persons_paper_over_a_range(db, make_worker, make_card, mint):
    foreman = await make_worker("sub_admin")
    packer = await make_worker("worker", specialization="assembler")
    card = await make_card()
    mine = await mint(card, days_ago(3), packer, count=2)
    later = await mint(card, days_ago(1), packer)
    # Somebody else's paper of the same days stays where it is.
    other = await mint(card, days_ago(2), await make_worker("worker"))

    answer = await production.discard_labels(
        db,
        foreman,
        start_day=today_kyiv() - timedelta(days=4),
        end_day=today_kyiv(),
        worker_id=packer.id,
        expected=3,
    )

    assert answer["discarded"] == 3
    assert sorted(answer["serials"]) == sorted(u.serial for u in [*mine, *later])
    for unit in [*mine, *later]:
        await db.refresh(unit)
        assert unit.current_stage == "discarded"
        assert unit.discarded_by_name == foreman.full_name
    await db.refresh(other[0])
    assert other[0].current_stage == "printed"


async def test_only_the_panel_can_reach_the_labels_no_table_was_holding(
    db, make_worker, make_card, mint
):
    """A table nobody held mints under no name — and that bucket needs an owner too."""
    foreman = await make_worker("sub_admin")
    card = await make_card()
    nobodys = await mint(card, days_ago(1), None, count=2)
    somebodys = await mint(card, days_ago(1), await make_worker("worker"))

    answer = await production.discard_labels(
        db,
        foreman,
        start_day=today_kyiv() - timedelta(days=2),
        end_day=today_kyiv(),
        worker_id="unattributed",
        expected=2,
    )

    assert answer["discarded"] == 2
    assert sorted(answer["serials"]) == sorted(u.serial for u in nobodys)
    await db.refresh(somebodys[0])
    assert somebodys[0].current_stage == "printed"


async def test_a_confirm_that_went_stale_bins_nothing(db, make_worker, make_card, mint):
    foreman = await make_worker("sub_admin")
    packer = await make_worker("worker", specialization="assembler")
    card = await make_card()
    mine = await mint(card, days_ago(1), packer, count=2)

    # The screen was drawn when there were three; one was scanned since.
    with pytest.raises(ConflictError) as refusal:
        await production.discard_labels(
            db,
            foreman,
            start_day=today_kyiv() - timedelta(days=2),
            end_day=today_kyiv(),
            worker_id=packer.id,
            expected=3,
        )

    assert refusal.value.detail == production.DISCARD_COUNT_CHANGED.format(found=2, expected=3)
    for unit in mine:
        await db.refresh(unit)
        assert unit.current_stage == "printed"


async def test_a_range_with_no_unused_paper_says_there_is_nothing_to_bin(
    db, make_worker, make_card, mint
):
    foreman = await make_worker("sub_admin")
    packer = await make_worker("worker", specialization="assembler")
    card = await make_card()
    # Every label of the range reached a holder, so the bin has no business here.
    await mint(card, days_ago(1), packer, count=2, stage="assembled")

    with pytest.raises(ConflictError) as refusal:
        await production.discard_labels(
            db,
            foreman,
            start_day=today_kyiv() - timedelta(days=2),
            end_day=today_kyiv(),
            worker_id=packer.id,
            expected=2,
        )

    assert refusal.value.detail == production.DISCARD_NOTHING


async def test_a_number_comes_back_exactly_as_it_left(db, make_worker, make_card, mint, bin_them):
    foreman = await make_worker("sub_admin")
    packer = await make_worker("worker", specialization="assembler")
    card = await make_card()
    mine = await mint(card, days_ago(1), packer, count=2)
    await bin_them(mine, days_ago(1, 17))

    answer = await production.restore_labels(db, foreman, [u.serial for u in mine])

    assert answer["restored"] == 2
    for unit in mine:
        await db.refresh(unit)
        assert unit.current_stage == "printed"
        assert unit.discarded_at is None
        assert unit.discarded_by_name is None
        # Nothing was reworked and nothing was scanned: the row is where it was,
        # and the pass number a future weld will carry has not moved.
        assert unit.rework_pass == 1
    scans = (
        await db.execute(
            select(func.count())
            .select_from(StageEvent)
            .where(StageEvent.unit_id.in_([u.id for u in mine]))
        )
    ).scalar_one()
    assert scans == 0


async def test_putting_back_what_is_already_back_says_so(
    db, make_worker, make_card, mint, bin_them
):
    foreman = await make_worker("sub_admin")
    card = await make_card()
    mine = await mint(card, days_ago(1), await make_worker("worker"))
    await bin_them(mine, days_ago(1, 17))
    await production.restore_labels(db, foreman, [mine[0].serial])

    # A second tap on «Повернути» is harmless, and says why nothing happened.
    with pytest.raises(ConflictError) as refusal:
        await production.restore_labels(db, foreman, [mine[0].serial])

    assert refusal.value.detail == production.RESTORE_NOTHING


async def test_a_binned_number_is_refused_at_every_bench(
    db, make_worker, make_card, make_table, mint, bin_them
):
    """The point of the soft half: the paper is in the bin, so the number is too.

    Each bench refuses for its own reason today — not welded, not assembled,
    a blank — and every one of those sentences would send a person looking for
    a pack that does not exist. The bin answers first, with the date and the
    name, so the next question is «who threw it away», not «where is it».
    """
    card = await make_card()
    unit = (await mint(card, days_ago(1), await make_worker("worker")))[0]
    await bin_them([unit], days_ago(1, 16))
    refusal = production.DISCARDED_SERIAL.format(
        serial=unit.serial,
        date=to_kyiv(unit.discarded_at).strftime("%d.%m"),
        name="Бригадир Тест",
    )
    welding = await make_table("welding")
    testing = await make_table("testing")

    with pytest.raises(ConflictError) as scan:
        await production.record_scan(db, unit.serial, welding.code)
    assert scan.value.detail == refusal

    with pytest.raises(ConflictError) as verdict:
        await production.record_test_result(db, unit.serial, testing.code, "ok")
    assert verdict.value.detail == refusal

    with pytest.raises(ConflictError) as defect:
        await production.mark_defect(db, unit.serial, None, None, await make_worker("sub_admin"))
    assert defect.value.detail == refusal

    with pytest.raises(ConflictError) as again:
        await production.reprint_unit(db, unit.serial, welding.code)
    assert again.value.detail == refusal

    # Nothing moved: four refusals, one stage.
    await db.refresh(unit)
    assert unit.current_stage == "discarded"


# «Стерти назавжди» — the half that does not come back.


async def test_the_dry_run_counts_what_an_erase_takes_and_what_holds_the_rest(
    db, make_worker, make_card, mint, bin_them, make_event, make_run
):
    """The button's number is worked out here, or it is wrong on every press.

    Two of the four fences — a scan against the label, a run that still owes
    its paper — are invisible to anybody reading the bin by date. A panel
    counting by age alone would put three on the button and get the count
    sentence back every time, for every person.
    """
    packer = await make_worker("worker", specialization="assembler")
    card = await make_card()
    clean, scanned, owed = await mint(card, days_ago(OLD + 1), packer, count=3)
    await bin_them([clean, scanned, owed], days_ago(OLD, 10))
    await make_event(scanned, when=days_ago(OLD + 1, 12))
    await make_run(days_ago(OLD + 1), unprinted=[owed.serial])

    answer = await production.erasable_labels(
        db,
        discarded_from=today_kyiv() - timedelta(days=OLD + 2),
        discarded_to=today_kyiv() - timedelta(days=OLD),
        worker_id=packer.id,
    )

    assert answer["erasable"] == 1
    assert answer["blocked_scanned"] == 1
    assert answer["blocked_owed"] == 1
    assert answer["refusal"] is None
    # The three dates the panel draws: the range it asked for, and the newest
    # day it is allowed to ask for.
    assert answer["start"] == (today_kyiv() - timedelta(days=OLD + 2)).isoformat()
    assert answer["end"] == (today_kyiv() - timedelta(days=OLD)).isoformat()
    assert answer["safe_end"] == (today_kyiv() - timedelta(days=OLD)).isoformat()


async def test_a_range_that_reaches_this_week_is_refused_by_both_doors(
    db, make_worker, make_card, mint, bin_them
):
    """Yesterday's bin is not erasable, and the refusal names the day it will be.

    The dry run and the write share the fence on purpose: a screen that drew a
    button over a range the write refuses would teach people that the button
    lies.
    """
    director = await make_worker("super_admin")
    packer = await make_worker("worker", specialization="assembler")
    card = await make_card()
    fresh = await mint(card, days_ago(2), packer)
    await bin_them(fresh, days_ago(1, 9))
    safe_end = today_kyiv() - timedelta(days=OLD)
    refusal = production.ERASE_RANGE_TOO_YOUNG.format(
        days=production.ERASE_MIN_AGE_DAYS, date=safe_end.strftime("%d.%m.%Y")
    )
    window = {
        "discarded_from": today_kyiv() - timedelta(days=3),
        "discarded_to": today_kyiv(),
        "worker_id": packer.id,
    }

    answer = await production.erasable_labels(db, **window)

    assert answer["refusal"] == refusal
    # Counts are not attempted at all: a range nobody may erase has no number.
    assert (answer["erasable"], answer["blocked_scanned"], answer["blocked_owed"]) == (0, 0, 0)

    with pytest.raises(ConflictError) as refused:
        await production.erase_labels(db, director, expected=1, **window)

    assert refused.value.detail == refusal


async def test_a_range_with_nothing_old_enough_says_when_the_oldest_ripens(
    db, make_worker, make_card, mint, bin_them
):
    """«Нічого стирати» on its own sends a person back tomorrow, and the next day.

    The bin is not empty — it holds paper binned two days ago — so the sentence
    carries the date that paper becomes erasable. The date is read from the
    whole bin, not from the range on screen: the answer to «коли?» is not
    inside a range that has nothing in it.
    """
    packer = await make_worker("worker", specialization="assembler")
    card = await make_card()
    young = await mint(card, days_ago(3), packer)
    await bin_them(young, days_ago(2, 9))

    answer = await production.erasable_labels(
        db,
        discarded_from=today_kyiv() - timedelta(days=OLD + 4),
        discarded_to=today_kyiv() - timedelta(days=OLD + 2),
        worker_id=packer.id,
    )

    ripens = today_kyiv() - timedelta(days=2) + timedelta(days=production.ERASE_MIN_AGE_DAYS)
    assert answer["erasable"] == 0
    assert answer["refusal"] == production.ERASE_NOTHING.format(
        days=production.ERASE_MIN_AGE_DAYS,
        next_one=production.ERASE_NEXT_ONE.format(date=ripens.strftime("%d.%m.%Y")),
    )


async def test_an_erased_label_leaves_a_tombstone_and_takes_its_reprints_with_it(
    db, make_worker, make_card, mint, bin_them, make_event
):
    """The row goes; what the row was is kept.

    A reprint is a print, not a scan, so a label reprinted once is still
    erasable — but its `reprint` rows cannot outlive the unit they point at.
    They are deleted with it, and the tombstone carries their count: the one
    place in the schema where a stage event is allowed to disappear.
    """
    director = await make_worker("super_admin")
    packer = await make_worker("worker", specialization="assembler")
    card = await make_card()
    unit = (await mint(card, days_ago(OLD + 1), packer))[0]
    unit_id, serial = unit.id, unit.serial
    await make_event(unit, stage="reprint", when=days_ago(OLD + 1, 11))
    await bin_them([unit], days_ago(OLD, 10))

    answer = await production.erase_labels(
        db,
        director,
        discarded_from=today_kyiv() - timedelta(days=OLD + 1),
        discarded_to=today_kyiv() - timedelta(days=OLD),
        worker_id=packer.id,
        expected=1,
    )

    assert answer["erased"] == 1
    assert answer["serials"] == [serial]
    assert answer["by_battery"] == [{"battery_id": card.id, "battery_name": card.name, "count": 1}]
    # The bulk deletes leave the identity map stale, so both are counted afresh.
    units_left = (
        await db.execute(
            select(func.count()).select_from(BatteryUnit).where(BatteryUnit.id == unit_id)
        )
    ).scalar_one()
    events_left = (
        await db.execute(
            select(func.count()).select_from(StageEvent).where(StageEvent.unit_id == unit_id)
        )
    ).scalar_one()
    assert (units_left, events_left) == (0, 0)

    tomb = (await db.execute(select(ErasedLabel).where(ErasedLabel.serial == serial))).scalar_one()
    assert tomb.battery_name == card.name
    assert tomb.printed_by_id == packer.id
    assert tomb.printed_by_name == packer.full_name
    assert tomb.discarded_by_name == "Бригадир Тест"
    assert tomb.erased_by_name == director.full_name
    assert tomb.reprints == 1
    assert to_kyiv(tomb.printed_at).date() == today_kyiv() - timedelta(days=OLD + 1)
    assert to_kyiv(tomb.discarded_at).date() == today_kyiv() - timedelta(days=OLD)


async def test_a_confirm_that_counted_one_label_too_many_erases_nothing(
    db, make_worker, make_card, mint, bin_them
):
    """The number on the button is part of the act, not a caption on it.

    Somebody opened the list when there were three, and by the time they
    pressed there were two — a restore, or a scan that took one out. The
    erase does not take «as many as it finds»: it refuses, says both numbers,
    and sends them back to the list.
    """
    director = await make_worker("super_admin")
    packer = await make_worker("worker", specialization="assembler")
    card = await make_card()
    pair = await mint(card, days_ago(OLD + 1), packer, count=2)
    await bin_them(pair, days_ago(OLD, 10))
    serials = [unit.serial for unit in pair]

    with pytest.raises(ConflictError) as refusal:
        await production.erase_labels(
            db,
            director,
            discarded_from=today_kyiv() - timedelta(days=OLD + 1),
            discarded_to=today_kyiv() - timedelta(days=OLD),
            worker_id=packer.id,
            expected=3,
        )

    assert refusal.value.detail == production.ERASE_COUNT_CHANGED.format(found=2, expected=3)
    alive = (
        await db.execute(
            select(func.count()).select_from(BatteryUnit).where(BatteryUnit.serial.in_(serials))
        )
    ).scalar_one()
    tombs = (
        await db.execute(
            select(func.count()).select_from(ErasedLabel).where(ErasedLabel.serial.in_(serials))
        )
    ).scalar_one()
    assert (alive, tombs) == (2, 0)


async def test_an_erased_number_sends_the_bench_for_a_new_sticker(
    db, make_worker, make_card, make_table, mint, bin_them
):
    """A number with no row would otherwise read as «немає такого виробу».

    That sentence is true and useless: it sends a welder holding a real pack
    looking for a typing mistake. The tombstone is read before the 404 is
    raised, so the answer names the day, the name, and the one repair — take
    a fresh label at the assembly bench.
    """
    director = await make_worker("super_admin")
    packer = await make_worker("worker", specialization="assembler")
    card = await make_card()
    unit = (await mint(card, days_ago(OLD + 1), packer))[0]
    serial = unit.serial
    await bin_them([unit], days_ago(OLD, 10))
    await production.erase_labels(
        db,
        director,
        discarded_from=today_kyiv() - timedelta(days=OLD + 1),
        discarded_to=today_kyiv() - timedelta(days=OLD),
        worker_id=packer.id,
        expected=1,
    )
    tomb = (await db.execute(select(ErasedLabel).where(ErasedLabel.serial == serial))).scalar_one()
    refusal = production.ERASED_SERIAL.format(
        serial=serial,
        date=to_kyiv(tomb.erased_at).strftime("%d.%m"),
        name=director.full_name,
    )
    welding = await make_table("welding")

    with pytest.raises(ConflictError) as scan:
        await production.record_scan(db, serial, welding.code)
    assert scan.value.detail == refusal

    with pytest.raises(ConflictError) as again:
        await production.reprint_unit(db, serial, welding.code)
    assert again.value.detail == refusal


async def test_erasing_a_label_never_changes_how_much_paper_that_day_spent(
    db, make_worker, make_card, mint, bin_them
):
    """The tombstone exists so that emptying the bin cannot rewrite a past day.

    «Надруковано» is a fact about paper: the roll spent it whatever became of
    the sticker afterwards. So an erase moves a label between the three fates
    beside the total and never the total itself, and the article and person
    splits keep counting it from the tombstone.
    """

    def row_for(answer, rows_key, id_key, value):
        return next(row for row in answer[rows_key] if row[id_key] == value)

    director = await make_worker("super_admin")
    packer = await make_worker("worker", specialization="assembler")
    card = await make_card()
    units = await mint(card, days_ago(OLD + 1), packer, count=3)
    await bin_them(units[:2], days_ago(OLD, 10))
    window = (today_kyiv() - timedelta(days=OLD + 2), today_kyiv() - timedelta(days=OLD))

    before = await printed_labels(db, *window)
    answer = await production.erase_labels(
        db,
        director,
        discarded_from=today_kyiv() - timedelta(days=OLD + 1),
        discarded_to=today_kyiv() - timedelta(days=OLD),
        worker_id=packer.id,
        expected=2,
    )
    after = await printed_labels(db, *window)

    assert answer["erased"] == 2
    assert after["total"] == before["total"]
    assert after["erased"] == before["erased"] + 2
    assert after["discarded"] == before["discarded"] - 2
    assert after["unscanned"] == before["unscanned"]
    assert after["unattributed"] == before["unattributed"]
    assert row_for(after, "by_battery", "battery_id", card.id) == row_for(
        before, "by_battery", "battery_id", card.id
    )
    assert row_for(after, "by_worker", "worker_id", packer.id) == row_for(
        before, "by_worker", "worker_id", packer.id
    )


def test_the_key_to_the_erase_is_held_by_the_bundles_that_run_the_plant():
    """«Викинути» is a brigadier's act; «Стерти назавжди» is not.

    Owner, 19.09.2026: the key sits on «Директор» and «Програміст» and
    nowhere lower, because the act deletes a row and no screen anywhere
    hands it back. Owner, 07.10.2026 («Х-1»): «Керівник зміни» holds every
    right the director holds, so the floor is rank 5 now. The tier is what
    `TOP_TIER_ONLY_PERMISSIONS` then bounds, so nobody can tick this right
    onto a brigade's bundle.
    """
    holders = {
        code for code, role in BUILTIN_ROLES.items() if Permission.ERASE_LABELS in role.permissions
    }

    assert holders == {"super_admin", "programmer", "shift_lead"}
    assert min(BUILTIN_ROLES[code].rank for code in holders) == SUPERVISOR_RANK
