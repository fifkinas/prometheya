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
from core.serials import mint_serial
from core.timeutils import now_kyiv, start_of_day_kyiv, today_kyiv
from database.models import (
    AdminActionLog,
    BatteryConfig,
    BatteryNorm,
    BatteryUnit,
    PaidDay,
    Payout,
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
    payout = Payout(worker_id=person.id, worker_name=person.full_name, total_amount=Decimal(100))
    db.add(payout)
    await db.flush()
    db.add(
        PaidDay(
            payout_id=payout.id,
            worker_id=person.id,
            work_date=ago(days_ago),
            hours=Decimal(8),
            amount=Decimal(100),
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
    await battery_norms.set_norm(db, card, "welding", 12, None, director)
    await battery_norms.set_norm(db, card, "welding", 14, None, director)

    assert await rows_of(db, card) == [("welding", 14)]
    assert card.norm_weld == 14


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
    assert await battery_norms.cache_drift(db, [card.id]) == []

    # Soldering moves from a past date; welding is cleared today; assembly is
    # set; testing is unchanged with a date beside it, which writes nothing.
    payload = BatteryConfigPayload(
        name=name,
        norm=24,
        norm_valid_from=ago(4),
        norm_weld=None,
        norm_assemble=8,
        norm_test=None,
        norm_test_valid_from=ago(2),
    )
    await director_batteries.update_battery_config(db, card.id, payload, director)
    await db.refresh(card)
    # The soldering correction runs from four days back up to today's row of the
    # create, which stays in force today: the column keeps 20 («КЯ-18b»).
    assert (card.norm, card.norm_weld, card.norm_assemble, card.norm_test) == (20, None, 8, None)
    assert await battery_norms.norm_on(db, card.id, "soldering", ago(1)) == 24
    assert sorted(await rows_of(db, card), key=lambda r: (r[0], r[1] or 0)) == [
        ("assembly", 8),
        ("soldering", 20),
        ("soldering", 24),
        # Set and cleared on the same day: that day's row was replaced.
        ("welding", None),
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
        f"Змінив норму збирання батареї «{name}»: не задана → 8, діє з "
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

    await run(20, 35)  # welding moved, today's row replaced
    await db.refresh(card)
    assert await rows_of(db, card) == [("soldering", 20), ("welding", 35)]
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
    assert summary.endswith("записів норм з сьогодні: 1")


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
    assert data["in_force"] == [{"task": "welding", "norm": 30, "valid_from": ago(5).isoformat()}]
    assert [(row["norm"], row["valid_from"]) for row in data["history"]] == [
        (30, ago(5).isoformat()),
        (10, ago(10).isoformat()),
    ]
    assert (await client.get(url, headers=auth_cookie(worker))).status_code == 403
    missing = await client.get(
        "/api/v1/director/batteries/999999999/norms", headers=auth_cookie(director)
    )
    assert missing.status_code == 404


async def test_a_row_at_the_floor_is_sent_without_a_date(db):
    """«від початку обліку» on the card: the seed's date is the floor, not a real day."""
    card = await a_card(db, norm_weld=30)
    await a_seed(db, card, "welding", 10)

    only_seed = await battery_norms.card_norms(db, card.id)
    assert only_seed["in_force"] == [{"task": "welding", "norm": 10, "valid_from": None}]

    await a_row(db, card, "welding", 30, valid_days_ago=5, set_days_ago=5)
    data = await battery_norms.card_norms(db, card.id)
    assert data["in_force"] == [{"task": "welding", "norm": 30, "valid_from": ago(5).isoformat()}]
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
