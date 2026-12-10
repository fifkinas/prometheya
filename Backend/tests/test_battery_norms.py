"""A battery's norms as dated rows («КЯ-18», 31.10.2026).

The symptom this exists for (the owner on card «В-47»): a norm typed on a card
today re-priced every unpaid day of the norm balance back to the last reset,
and every past day's percent on the board and the timeline, because the day
reads took the card's column live. Pinned here: the day rule (before every row
/ between two / after the newest), the same-day replace, a past-dated
correction moving only the days on and after its date, a paid day staying
frozen, the column as today's cache after every writer, the importer writing
only what moved, the CHECKs and their Ukrainian sentences, the card's read
route and its gate, and the inventory of the column read sites.

«КЯ-18b» (31.10.2026): the day rule is «Щ»'s again -- the greatest «діє з» not
after the day, else the earliest -- and the seed starts at the floor of the
record. Pinned: the slice correction behind a newer change, the column as the
norm in force today rather than the value written, the floor refusal and a
floor row sent as `valid_from: null`.

«КЯ-18c» (01.11.2026): a card's first row for a task runs from the floor when
no date is typed, so a correction typed later reaches today; the card names a
correction a newer dated row shadows (`correction`). Pinned: the creation day
no longer cuts a later-typed correction, the shadowed correction's dates, a
first welding norm on an old card, a typed creation date kept, the import.
"""

import re
import uuid
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError

from api.routers.director import BatteryConfigPayload, _validate_merged_card
from core.errors import ValidationError
from core.permissions import Permission
from core.security import permissions_for
from core.serials import mint_serial
from core.timeutils import now_kyiv, start_of_day_kyiv, today_kyiv
from database.models import (
    AdminActionLog,
    BatteryConfig,
    BatteryNorm,
    BatteryUnit,
    PremiumPaidDay,
    PremiumPayout,
    StageEvent,
)
from main import CONSTRAINT_MESSAGES
from services import battery_import, battery_norms, director_batteries, norm_balance

pytestmark = pytest.mark.db

BACKEND = Path(__file__).resolve().parents[1]


def ago(days: int):
    return today_kyiv() - timedelta(days=days)


async def a_card(db, **norms) -> BatteryConfig:
    card = BatteryConfig(name=f"НОРМ-{uuid.uuid4().hex[:8]}", norm=norms.pop("norm", 1), **norms)
    db.add(card)
    await db.flush()
    return card


async def a_row(db, card, task, norm, valid_days_ago, set_days_ago):
    """A row written `set_days_ago` back, in force from `valid_days_ago` back."""
    db.add(
        BatteryNorm(
            battery_id=card.id,
            task=task,
            norm=norm,
            valid_from=ago(valid_days_ago),
            set_at=now_kyiv() - timedelta(days=set_days_ago),
            set_by_name="тест",
        )
    )
    await db.flush()


async def a_seed(db, card, task, norm):
    """The migration's seed: a row at the floor of the record, signed by nobody."""
    db.add(
        BatteryNorm(
            battery_id=card.id,
            task=task,
            norm=norm,
            valid_from=battery_norms.HISTORY_FLOOR,
            set_at=now_kyiv() - timedelta(days=40),
            set_by_name=battery_norms.SEED_NAME,
            note=battery_norms.SEED_NOTE,
        )
    )
    await db.flush()


async def welding_on(db, card, day) -> int | None:
    return (await battery_norms.norms_on(db, day, [card.id]))[(card.id, "welding")]


async def scans(db, card, person, packs: int, days_ago: int) -> None:
    """`packs` first-pass welding scans before noon `days_ago` back."""
    noon = start_of_day_kyiv(ago(days_ago)) + timedelta(hours=12)
    for i in range(packs):
        n = (await db.execute(text("SELECT nextval('battery_unit_serial_seq')"))).scalar_one()
        unit = BatteryUnit(serial=mint_serial(n), battery_id=card.id, current_stage="welded")
        db.add(unit)
        await db.flush()
        db.add(
            StageEvent(
                unit_id=unit.id,
                stage="welded",
                pass_no=1,
                worker_id=person.id,
                scanned_at=noon - timedelta(minutes=4 * (packs - i)),
                source="station",
            )
        )
    await db.flush()


async def pay(db, person, days_ago: int) -> None:
    """A premium receipt settling one day: what freezes the balance since «ПР-1»."""
    payout = PremiumPayout(
        worker_id=person.id,
        date_from=ago(days_ago),
        date_to=ago(days_ago),
        base_amount=Decimal(100),
        coefficient=Decimal("1.30"),
        amount=Decimal(130),
        percent=Decimal("110.0"),
        days_count=1,
    )
    db.add(payout)
    await db.flush()
    db.add(
        PremiumPaidDay(
            payout_id=payout.id,
            worker_id=person.id,
            day=ago(days_ago),
            percent=Decimal("110.0"),
            hours=Decimal(8),
            rate_amount=Decimal(150),
            delta_amount=Decimal(100),
        )
    )
    await db.flush()


async def rows_of(db, card) -> list[tuple[str, int | None]]:
    return [
        (row.task, row.norm)
        for row in (
            await db.execute(
                select(BatteryNorm)
                .where(BatteryNorm.battery_id == card.id)
                .order_by(BatteryNorm.task, BatteryNorm.valid_from)
            )
        ).scalars()
    ]


async def from_dates(db, card) -> set[date]:
    return set(
        (
            await db.execute(
                select(BatteryNorm.valid_from).where(BatteryNorm.battery_id == card.id)
            )
        ).scalars()
    )


# --- the day rule -----------------------------------------------------------


async def test_a_day_reads_the_norm_in_force_before_between_and_after(db):
    card = await a_card(db, norm_weld=30)
    await a_row(db, card, "welding", 10, valid_days_ago=10, set_days_ago=10)
    await a_row(db, card, "welding", 30, valid_days_ago=5, set_days_ago=5)

    async def on(days):
        return (await battery_norms.norms_on(db, ago(days), [card.id]))[(card.id, "welding")]

    # Before every row: the earliest row, which is the value before the change.
    assert await on(20) == 10
    assert await on(7) == 10
    assert await on(5) == 30
    assert await on(0) == 30
    assert await battery_norms.norm_on(db, card.id, "welding", ago(7)) == 10
    # A task with no row falls back to the column.
    assert await battery_norms.norm_on(db, card.id, "soldering", ago(7)) == 1


async def test_a_correction_behind_a_newer_row_ends_there_and_leaves_the_column(db, make_worker):
    """A correction lasts until the next dated change, as a salary rate does («Щ»)."""
    director = await make_worker("super_admin")
    card = await a_card(db, norm_weld=30)
    await a_seed(db, card, "welding", 10)
    await a_row(db, card, "welding", 30, valid_days_ago=3, set_days_ago=3)

    written = await battery_norms.set_norm(db, card, "welding", 20, ago(8), director)

    assert written == ago(8)
    dated = {d: await welding_on(db, card, ago(d)) for d in (12, 8, 3, 0)}
    assert dated == {12: 10, 8: 20, 3: 30, 0: 30}
    # The column is the norm in force today, not the value just written.
    assert card.norm_weld == 30
    assert await battery_norms.cache_drift(db, [card.id]) == []


async def test_a_slice_correction_typed_after_a_newer_change_never_overrides_it(db, make_worker):
    """The case «КЯ-18b» exists for, the owner's dates moved onto today.

    The seed, then «діє з 10.11» = Z set on 10.11, then on 20.11 a slice of
    October: «діє з 15.10» = X and «діє з 20.10» = Y. Under «the row set last»
    today became Y and the 10.11 change was lost; «Щ»'s rule gives X for
    15-19.10, Y for 20.10-09.11 and Z from 10.11 on.
    """
    director = await make_worker("super_admin")
    card = await a_card(db, norm_weld=10)
    await a_seed(db, card, "welding", 10)
    # Today is 20.11: 10.11 is ten days back, 15.10 thirty-six, 20.10 thirty-one.
    await battery_norms.set_norm(db, card, "welding", 50, ago(10), director)  # Z
    assert card.norm_weld == 50
    await battery_norms.set_norm(db, card, "welding", 30, ago(36), director)  # X
    await battery_norms.set_norm(db, card, "welding", 40, ago(31), director)  # Y

    assert await welding_on(db, card, ago(40)) == 10  # before the slice: the seed
    assert await welding_on(db, card, ago(34)) == 30  # 17.10 -> X
    assert await welding_on(db, card, ago(26)) == 40  # 25.10 -> Y
    assert await welding_on(db, card, ago(11)) == 40  # 09.11 -> still Y
    assert await welding_on(db, card, ago(10)) == 50  # 10.11 -> Z
    assert await welding_on(db, card, today_kyiv()) == 50  # today -> Z
    assert card.norm_weld == 50
    assert await battery_norms.cache_drift(db, [card.id]) == []


async def test_a_correction_with_no_later_row_reaches_today_and_the_column(db, make_worker):
    director = await make_worker("super_admin")
    card = await a_card(db, norm_weld=10)
    await a_seed(db, card, "welding", 10)

    await battery_norms.set_norm(db, card, "welding", 20, ago(5), director)

    assert await welding_on(db, card, ago(6)) == 10
    assert await welding_on(db, card, ago(5)) == 20
    assert await welding_on(db, card, today_kyiv()) == 20
    assert card.norm_weld == 20
    assert await battery_norms.cache_drift(db, [card.id]) == []


async def test_a_day_before_every_row_reads_the_seed(db, make_worker):
    director = await make_worker("super_admin")
    card = await a_card(db, norm_weld=10)
    await a_seed(db, card, "welding", 10)
    await battery_norms.set_norm(db, card, "welding", 20, ago(5), director)

    assert await welding_on(db, card, date(2019, 6, 1)) == 10
    assert await welding_on(db, card, battery_norms.HISTORY_FLOOR) == 10


async def test_a_date_before_the_floor_is_refused_and_writes_nothing(db, make_worker):
    director = await make_worker("super_admin")
    card = await a_card(db, norm_weld=10)

    with pytest.raises(ValidationError) as refused:
        await battery_norms.set_norm(db, card, "welding", 20, date(2019, 12, 31), director)
    assert "Дата «діє з» не може бути раніше 01.01.2020" in str(refused.value)
    assert await rows_of(db, card) == []
    assert card.norm_weld == 10
    # The floor itself is a date a row may run from.
    assert battery_norms.check_valid_from(battery_norms.HISTORY_FLOOR) == date(2020, 1, 1)


async def test_a_second_write_on_the_same_day_replaces_that_day_s_row(db, make_worker):
    director = await make_worker("super_admin")
    card = await a_card(db, norm_weld=None)
    # The first row runs from the floor («КЯ-18c»); the two after it are today's.
    await battery_norms.set_norm(db, card, "welding", 12, None, director)
    await battery_norms.set_norm(db, card, "welding", 14, None, director)
    await battery_norms.set_norm(db, card, "welding", 16, None, director)

    assert await rows_of(db, card) == [("welding", 12), ("welding", 16)]
    assert card.norm_weld == 16


# --- the first row and the shadowed correction («КЯ-18c») ------------------


async def test_a_new_card_corrected_from_four_days_back_reads_the_correction(db, make_worker):
    """The defect «КЯ-18c» exists for: the creation day's row cut the correction."""
    director = await make_worker("super_admin")
    name = f"Нова-{uuid.uuid4().hex[:6]}"
    created = await director_batteries.create_battery_config(
        db, BatteryConfigPayload(name=name, norm=20), director
    )
    card = await db.get(BatteryConfig, created["id"])
    assert card is not None

    await director_batteries.update_battery_config(
        db, card.id, BatteryConfigPayload(name=name, norm=24, norm_valid_from=ago(4)), director
    )
    await db.refresh(card)

    assert card.norm == 24
    data = await battery_norms.card_norms(db, card.id)
    assert data["in_force"] == [
        {"task": "soldering", "norm": 24, "valid_from": ago(4).isoformat(), "correction": None}
    ]
    assert await battery_norms.norm_on(db, card.id, "soldering", ago(5)) == 20
    assert await battery_norms.cache_drift(db, [card.id]) == []


async def test_a_correction_behind_today_s_change_is_named_on_the_card(db, make_worker):
    """A change today to 40, then a correction to 20 from three days back: the rule holds."""
    director = await make_worker("super_admin")
    card = await a_card(db, norm_weld=10)
    await a_seed(db, card, "welding", 10)

    await battery_norms.set_norm(db, card, "welding", 40, None, director)
    await battery_norms.set_norm(db, card, "welding", 20, ago(3), director)

    assert card.norm_weld == 40
    data = await battery_norms.card_norms(db, card.id)
    assert data["in_force"] == [
        {
            "task": "welding",
            "norm": 40,
            "valid_from": today_kyiv().isoformat(),
            "correction": {
                "norm": 20,
                "from": ago(3).isoformat(),
                "to": ago(1).isoformat(),
            },
        }
    ]


async def test_a_shadowed_correction_from_the_floor_has_no_from_date(db, make_worker):
    director = await make_worker("super_admin")
    card = await a_card(db, norm_weld=10)
    await a_row(db, card, "welding", 30, valid_days_ago=5, set_days_ago=5)

    await battery_norms.set_norm(db, card, "welding", 12, battery_norms.HISTORY_FLOOR, director)

    (entry,) = (await battery_norms.card_norms(db, card.id))["in_force"]
    assert entry["norm"] == 30
    assert entry["correction"] == {"norm": 12, "from": None, "to": ago(6).isoformat()}


async def test_an_old_card_s_first_welding_norm_runs_from_the_floor(db, make_worker):
    director = await make_worker("super_admin")
    card = await a_card(db, norm=8, norm_weld=None)
    await a_seed(db, card, "soldering", 8)
    assert await battery_norms.norm_on(db, card.id, "welding", ago(30)) is None

    await director_batteries.update_battery_config(
        db, card.id, BatteryConfigPayload(name=card.name, norm=8, norm_weld=15), director
    )
    await db.refresh(card)

    welding = (
        await db.execute(
            select(BatteryNorm).where(
                BatteryNorm.battery_id == card.id, BatteryNorm.task == "welding"
            )
        )
    ).scalar_one()
    assert welding.valid_from == battery_norms.HISTORY_FLOOR
    assert card.norm_weld == 15
    # A day before the row is priced by the earliest row, as it was under
    # «КЯ-18b» with a row from today: the floor moves no day's price.
    assert await battery_norms.norm_on(db, card.id, "welding", ago(30)) == 15
    (entry,) = [
        row
        for row in (await battery_norms.card_norms(db, card.id))["in_force"]
        if row["task"] == "welding"
    ]
    assert entry["valid_from"] is None
    assert entry["correction"] is None


async def test_a_creation_date_typed_on_the_card_is_kept(db, make_worker):
    director = await make_worker("super_admin")
    name = f"Дата-{uuid.uuid4().hex[:6]}"
    created = await director_batteries.create_battery_config(
        db,
        BatteryConfigPayload(name=name, norm=20, norm_weld=30, norm_weld_valid_from=ago(2)),
        director,
    )
    card = await db.get(BatteryConfig, created["id"])
    assert card is not None
    dated = {
        row.task: row.valid_from
        for row in (
            await db.execute(select(BatteryNorm).where(BatteryNorm.battery_id == card.id))
        ).scalars()
    }
    assert dated == {"soldering": battery_norms.HISTORY_FLOOR, "welding": ago(2)}


async def test_a_future_creation_date_refuses_the_card_before_any_row(db, make_worker):
    director = await make_worker("super_admin")
    name = f"Майб-{uuid.uuid4().hex[:6]}"
    with pytest.raises(ValidationError):
        await director_batteries.create_battery_config(
            db,
            BatteryConfigPayload(
                name=name,
                norm=20,
                norm_weld=30,
                norm_weld_valid_from=today_kyiv() + timedelta(days=1),
            ),
            director,
        )
    count = (
        await db.execute(
            select(func.count(BatteryNorm.id))
            .join(BatteryConfig, BatteryConfig.id == BatteryNorm.battery_id)
            .where(BatteryConfig.name == name)
        )
    ).scalar_one()
    assert count == 0


async def test_an_import_onto_a_card_with_no_row_writes_a_floor_row(db, make_worker):
    import io

    import xlsxwriter

    director = await make_worker("super_admin")
    card = await a_card(db, norm=20)
    buffer = io.BytesIO()
    book = xlsxwriter.Workbook(buffer, {"in_memory": True})
    sheet = book.add_worksheet("Ассортимент")
    for col, value in enumerate(["Артикул", "Норма паяння", "Норма зварювання"]):
        sheet.write(0, col, value)
    for col, value in enumerate([card.name, 20, 30]):
        sheet.write(1, col, value)
    book.close()
    await battery_import.apply(
        db,
        battery_import.read_sheet(buffer.getvalue()),
        filename="каталог.xlsx",
        director=director,
        validate=_validate_merged_card,
    )
    await db.refresh(card)

    assert await rows_of(db, card) == [("welding", 30)]
    assert await from_dates(db, card) == {battery_norms.HISTORY_FLOOR}
    assert card.norm_weld == 30


# --- the balance ------------------------------------------------------------


async def test_a_past_correction_reprices_only_the_days_from_its_date(db, make_worker):
    director = await make_worker("super_admin")
    person = await make_worker("worker")
    card = await a_card(db, norm_weld=10)
    await a_row(db, card, "welding", 10, valid_days_ago=9, set_days_ago=9)
    await scans(db, card, person, 10, days_ago=5)
    await scans(db, card, person, 10, days_ago=2)
    await scans(db, card, person, 10, days_ago=1)
    await pay(db, person, days_ago=1)

    async def deltas():
        data = await norm_balance.person_balance(db, person.id, ago(6), ago(0))
        return {d["date"]: (d["delta_percent"], d["paid"]) for d in data["days"]}

    before = await deltas()
    assert before == {
        ago(5).isoformat(): (0.0, False),
        ago(2).isoformat(): (0.0, False),
        ago(1).isoformat(): (0.0, True),
    }

    # A typed norm of today, the way the card writes it, moves nothing in the past.
    await battery_norms.set_norm(db, card, "welding", 40, None, director)
    assert await deltas() == before
    assert card.norm_weld == 40

    # A correction from three days back moves the day after it only; the paid
    # day is still listed paid -- its money is on a receipt -- and stays out.
    await battery_norms.set_norm(db, card, "welding", 20, ago(3), director)
    after = await deltas()
    assert after[ago(5).isoformat()] == (0.0, False)
    assert after[ago(2).isoformat()] == (-50.0, False)
    assert after[ago(1).isoformat()][1] is True
    data = await norm_balance.person_balance(db, person.id, ago(6), ago(0))
    assert data["balance_percent"] == -50.0
    # The correction ends at today's change: the column keeps today's norm.
    assert card.norm_weld == 40


# --- the writers ------------------------------------------------------------


async def test_create_and_update_keep_the_column_as_today_s_cache(db, make_worker):
    director = await make_worker("super_admin")
    name = f"Норми-{uuid.uuid4().hex[:6]}"
    created = await director_batteries.create_battery_config(
        db, BatteryConfigPayload(name=name, norm=20, norm_weld=30), director
    )
    card = await db.get(BatteryConfig, created["id"])
    assert card is not None
    assert await rows_of(db, card) == [("soldering", 20), ("welding", 30)]
    # A new card's rows run from the floor of the record («КЯ-18c»).
    assert await from_dates(db, card) == {battery_norms.HISTORY_FLOOR}
    assert await battery_norms.cache_drift(db, [card.id]) == []

    # Soldering moves from a past date; welding is cleared today. «У-5b»: the
    # assembly and testing norms an old client still sends, with a date, are
    # ignored by the body and write nothing.
    payload = BatteryConfigPayload.model_validate(
        {
            "name": name,
            "norm": 24,
            "norm_valid_from": ago(4),
            "norm_weld": None,
            "norm_assemble": 8,
            "norm_test": None,
            "norm_test_valid_from": ago(2),
        }
    )
    await director_batteries.update_battery_config(db, card.id, payload, director)
    await db.refresh(card)
    # The creation rows run from the floor, so the soldering correction from
    # four days back reaches today and the column («КЯ-18c»).
    assert (card.norm, card.norm_weld) == (24, None)
    assert not hasattr(card, "norm_assemble") and not hasattr(card, "norm_test")
    assert await battery_norms.norm_on(db, card.id, "soldering", ago(5)) == 20
    assert await battery_norms.norm_on(db, card.id, "soldering", ago(1)) == 24
    assert sorted(await rows_of(db, card), key=lambda r: (r[0], r[1] or 0)) == [
        ("soldering", 20),
        ("soldering", 24),
        # Cleared from today; the creation's row still prices the days before.
        ("welding", None),
        ("welding", 30),
    ]
    assert await battery_norms.cache_drift(db, [card.id]) == []

    lines = set(
        (
            await db.execute(
                select(AdminActionLog.description).where(
                    AdminActionLog.description.like(f"Змінив норму % батареї «{name}»%")
                )
            )
        ).scalars()
    )
    assert lines == {
        f"Змінив норму паяння батареї «{name}»: 20 → 24, діє з "
        f"{ago(4).strftime('%d.%m.%Y')} — виправлення заднім числом",
        f"Змінив норму зварювання батареї «{name}»: 30 → не задана, діє з "
        f"{today_kyiv().strftime('%d.%m.%Y')}",
    }


async def test_a_future_date_is_refused_and_writes_nothing(db, make_worker):
    director = await make_worker("super_admin")
    card = await a_card(db, norm=5)
    payload = BatteryConfigPayload(
        name=card.name, norm=6, norm_valid_from=today_kyiv() + timedelta(days=1)
    )
    with pytest.raises(ValidationError) as refused:
        await director_batteries.update_battery_config(db, card.id, payload, director)
    assert "не може бути пізнішою за сьогодні" in str(refused.value)
    assert await rows_of(db, card) == []


async def test_the_import_writes_a_row_only_for_a_norm_that_moved(db, make_worker):
    director = await make_worker("super_admin")
    article = f"Імпорт-{uuid.uuid4().hex[:6]}"

    async def run(norm: int, weld: int) -> None:
        import io

        import xlsxwriter

        buffer = io.BytesIO()
        book = xlsxwriter.Workbook(buffer, {"in_memory": True})
        sheet = book.add_worksheet("Ассортимент")
        for col, value in enumerate(["Артикул", "Норма паяння", "Норма зварювання"]):
            sheet.write(0, col, value)
        for col, value in enumerate([article, norm, weld]):
            sheet.write(1, col, value)
        book.close()
        await battery_import.apply(
            db,
            battery_import.read_sheet(buffer.getvalue()),
            filename="каталог.xlsx",
            director=director,
            validate=_validate_merged_card,
        )

    await run(20, 30)
    card = (
        await db.execute(select(BatteryConfig).where(BatteryConfig.name == article))
    ).scalar_one()
    assert await rows_of(db, card) == [("soldering", 20), ("welding", 30)]

    await run(20, 30)  # nothing moved
    assert await rows_of(db, card) == [("soldering", 20), ("welding", 30)]

    assert await from_dates(db, card) == {battery_norms.HISTORY_FLOOR}  # «КЯ-18c»

    await run(20, 35)  # welding moved: a row from today beside the floor's
    await db.refresh(card)
    assert await rows_of(db, card) == [("soldering", 20), ("welding", 30), ("welding", 35)]
    assert card.norm_weld == 35
    assert await battery_norms.cache_drift(db, [card.id]) == []
    summary = (
        await db.execute(
            select(AdminActionLog.description)
            .where(AdminActionLog.action_type == "Імпорт")
            .order_by(AdminActionLog.id.desc())
            .limit(1)
        )
    ).scalar_one()
    assert summary.endswith("записів норм: 1")


# --- the schema -------------------------------------------------------------


@pytest.mark.parametrize(
    ("constraint", "norm", "starts_in"),
    [("ck_battery_norms_norm", 0, 0), ("ck_battery_norms_valid_from", 5, 1)],
)
async def test_the_schema_refuses_a_zero_norm_and_a_future_date(db, constraint, norm, starts_in):
    card = await a_card(db)
    with pytest.raises(IntegrityError) as refused:
        async with db.begin_nested():
            await db.execute(
                text(
                    "INSERT INTO battery_norms (battery_id, task, norm, valid_from, set_by_name) "
                    "VALUES (:b, 'welding', :n, :d, 'тест')"
                ),
                {"b": card.id, "n": norm, "d": today_kyiv() + timedelta(days=starts_in)},
            )
    assert constraint in str(refused.value)
    assert {
        "ck_battery_norms_norm": "Норма має бути більшою за нуль",
        "ck_battery_norms_valid_from": "Дата «діє з» не може бути пізнішою за сьогодні",
    }[constraint] in CONSTRAINT_MESSAGES[constraint]


async def test_deleting_an_unused_card_takes_its_norm_rows(db, make_worker):
    director = await make_worker("super_admin")
    name = f"Видал-{uuid.uuid4().hex[:6]}"
    created = await director_batteries.create_battery_config(
        db, BatteryConfigPayload(name=name, norm=3), director
    )
    await director_batteries.delete_battery_config(db, created["id"], director)
    left = (
        await db.execute(
            select(func.count(BatteryNorm.id)).where(BatteryNorm.battery_id == created["id"])
        )
    ).scalar_one()
    assert left == 0


# --- the route --------------------------------------------------------------


async def test_the_card_reads_its_norms_behind_the_card_s_own_gate(
    db, client, auth_cookie, make_worker
):
    director = await make_worker("super_admin", tg_chat_id="5518001")
    worker = await make_worker("worker")
    card = await a_card(db, norm_weld=30)
    await a_row(db, card, "welding", 10, valid_days_ago=10, set_days_ago=10)
    await a_row(db, card, "welding", 30, valid_days_ago=5, set_days_ago=5)

    url = f"/api/v1/director/batteries/{card.id}/norms"
    answer = await client.get(url, headers=auth_cookie(director))
    assert answer.status_code == 200, answer.text
    data = answer.json()["data"]
    assert data["in_force"] == [
        {"task": "welding", "norm": 30, "valid_from": ago(5).isoformat(), "correction": None}
    ]
    assert [(row["norm"], row["valid_from"]) for row in data["history"]] == [
        (30, ago(5).isoformat()),
        (10, ago(10).isoformat()),
    ]
    assert (await client.get(url, headers=auth_cookie(worker))).status_code == 403
    missing = await client.get(
        "/api/v1/director/batteries/999999999/norms", headers=auth_cookie(director)
    )
    assert missing.status_code == 404


# --- «БХ-2c»: a norm is a pay rule ------------------------------------------
#
# The premium is output over the norm, so a norm write asks for the rules'
# right beside the card's own `manage_system`. The keeper below holds the card
# and had the rules taken away personally; nobody on the plant is in that state.

CARDS = "/api/v1/director/batteries"


async def a_card_keeper_without_the_rules(make_worker):
    keeper = await make_worker("super_admin", revoked_permissions=["manage_pay_rates"])
    held = permissions_for(keeper)
    assert Permission.MANAGE_SYSTEM in held
    assert Permission.MANAGE_PAY_RATES not in held
    return keeper


async def test_a_card_save_that_moves_a_norm_is_refused_whole(
    db, client, auth_cookie, make_worker
):
    keeper = await a_card_keeper_without_the_rules(make_worker)
    card = await a_card(db, norm=5, display_name="Стара назва")

    refused = await client.put(
        f"{CARDS}/{card.id}",
        json={"name": card.name, "norm": 6, "display_name": "Нова назва"},
        headers=auth_cookie(keeper),
    )

    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"] == battery_norms.NORM_RIGHT_REFUSAL
    await db.refresh(card)
    assert card.norm == 5
    assert card.display_name == "Стара назва", "відмовлене збереження змінило картку"
    assert await rows_of(db, card) == []


async def test_a_card_save_with_the_norms_untouched_needs_no_rules(
    db, client, auth_cookie, make_worker
):
    keeper = await a_card_keeper_without_the_rules(make_worker)
    card = await a_card(db, norm=5, display_name="Стара назва")

    saved = await client.put(
        f"{CARDS}/{card.id}",
        json={"name": card.name, "norm": 5, "display_name": "Нова назва"},
        headers=auth_cookie(keeper),
    )

    assert saved.status_code == 200, saved.text
    await db.refresh(card)
    assert card.display_name == "Нова назва"
    assert await rows_of(db, card) == []


async def test_a_new_card_without_the_rules_is_refused_before_its_row(
    db, client, auth_cookie, make_worker
):
    keeper = await a_card_keeper_without_the_rules(make_worker)
    name = f"Без-права-{uuid.uuid4().hex[:6]}"

    refused = await client.post(CARDS, json={"name": name, "norm": 20}, headers=auth_cookie(keeper))

    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"] == battery_norms.NORM_RIGHT_REFUSAL
    left = (
        await db.execute(select(func.count(BatteryConfig.id)).where(BatteryConfig.name == name))
    ).scalar_one()
    assert left == 0


async def test_a_holder_of_both_rights_writes_the_norm_and_its_dated_row(
    db, client, auth_cookie, make_worker
):
    lead = await make_worker("shift_lead")
    assert {Permission.MANAGE_SYSTEM, Permission.MANAGE_PAY_RATES} <= set(permissions_for(lead))
    card = await a_card(db, norm=5)

    saved = await client.put(
        f"{CARDS}/{card.id}", json={"name": card.name, "norm": 6}, headers=auth_cookie(lead)
    )

    assert saved.status_code == 200, saved.text
    await db.refresh(card)
    assert card.norm == 6
    assert await rows_of(db, card) == [("soldering", 6)]
    assert await from_dates(db, card) == {battery_norms.HISTORY_FLOOR}


def test_set_norm_itself_checks_no_rights():
    """The migration, the seeds and scripts call it: the check is the callers'."""
    import inspect

    source = inspect.getsource(battery_norms.set_norm)
    assert "assert_may_set" not in source.split('"""')[-1]
    assert "permissions_for" not in source


async def test_a_row_at_the_floor_is_sent_without_a_date(db):
    """«від початку обліку» on the card: the seed's date is the floor, not a real day."""
    card = await a_card(db, norm_weld=30)
    await a_seed(db, card, "welding", 10)

    only_seed = await battery_norms.card_norms(db, card.id)
    assert only_seed["in_force"] == [
        {"task": "welding", "norm": 10, "valid_from": None, "correction": None}
    ]

    await a_row(db, card, "welding", 30, valid_days_ago=5, set_days_ago=5)
    data = await battery_norms.card_norms(db, card.id)
    assert data["in_force"] == [
        {"task": "welding", "norm": 30, "valid_from": ago(5).isoformat(), "correction": None}
    ]
    # The latest «діє з» first; the seed last, without a date.
    assert [(row["norm"], row["valid_from"]) for row in data["history"]] == [
        (30, ago(5).isoformat()),
        (10, None),
    ]


# --- the read sites ---------------------------------------------------------

# Every backend file that reads a norm column, and how: «today» shows today's
# norm and keeps the column (the cache); «a day» prices a past day and reads the
# rows; «cache» is a writer of the column. `battery_import` compares a file
# with the columns through its `WRITABLE` names (getattr) -- «today», marked in
# its source -- so it is not in this attribute census.
COLUMN_READ_SITES = {
    "services/battery_norms.py": "cache",
    "services/director_batteries.py": "cache",
    "services/norms_service.py": "a day",
    "services/production_reads.py": "today",
    "services/production_service.py": "today",
    "api/routers/foreman.py": "today",
}
COLUMN_READ = re.compile(
    r"BatteryConfig\.norm(_weld|_assemble|_test)?\b|\b(bat|battery|row)\.norm(_weld|_assemble|_test)?\b"
)


def test_every_norm_column_read_is_classed():
    found = set()
    for path in [
        *BACKEND.glob("services/*.py"),
        *BACKEND.glob("api/**/*.py"),
        *BACKEND.glob("core/*.py"),
    ]:
        source = path.read_text(encoding="utf-8")
        if COLUMN_READ.search(source):
            found.add(path.relative_to(BACKEND).as_posix())
    assert found == set(COLUMN_READ_SITES), (
        "a new reader of a battery norm column: class it «today» (the column) or "
        "«a day» (battery_norms.norms_on) and list it here"
    )
    for name, kind in COLUMN_READ_SITES.items():
        if kind == "today":
            assert "«КЯ-18»: today" in (BACKEND / name).read_text(encoding="utf-8"), name
