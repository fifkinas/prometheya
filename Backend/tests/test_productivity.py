"""Productivity over a period, per person × stage («У-3», «У-3b», 02.10.2026).

The owner:
«смотреть его продуктивность и эффективность в пайке, сварке и вообще везде»,
«потому что люди могут менять свои профессии». Pinned: a person who welded
one day and soldered the next is two rows of one card; the range is bounded by
the «Р-21» sentence; one scan is no tempo; a day without a scan is absent from
the card, not a row of zeros; the card is a named person's days and needs the
logs right; both reads come as a workbook too.
"""

import io
import uuid
from datetime import timedelta

import openpyxl
import pytest
from sqlalchemy import text

from core.serials import mint_serial
from core.timeutils import start_of_day_kyiv, today_kyiv
from database.models import BatteryConfig, BatteryUnit, StageEvent
from services.productivity import per_hour

pytestmark = pytest.mark.db

PEOPLE = "/api/v1/production/people"


async def a_card(db) -> BatteryConfig:
    card = BatteryConfig(name=f"PRD-{uuid.uuid4().hex[:6]}", norm=1)
    db.add(card)
    await db.flush()
    return card


async def scans(db, card, person, stage: str, packs: int, days_ago: int = 0, minutes: int = 4):
    """`packs` scans at `stage`, `minutes` apart, ending at noon `days_ago` days back."""
    noon = start_of_day_kyiv(today_kyiv() - timedelta(days=days_ago)) + timedelta(hours=12)
    for i in range(packs):
        n = (await db.execute(text("SELECT nextval('battery_unit_serial_seq')"))).scalar_one()
        unit = BatteryUnit(serial=mint_serial(n), battery_id=card.id, current_stage=stage)
        db.add(unit)
        await db.flush()
        db.add(
            StageEvent(
                unit_id=unit.id,
                stage=stage,
                pass_no=1,
                worker_id=person.id,
                scanned_at=noon - timedelta(minutes=minutes * (packs - i)),
                source="station",
            )
        )
    await db.flush()


def period(days_back: int = 3) -> dict[str, str]:
    today = today_kyiv()
    return {"start": (today - timedelta(days=days_back)).isoformat(), "end": today.isoformat()}


async def test_one_person_two_trades_reads_as_two_rows(db, client, auth_cookie, make_worker):
    director = await make_worker("super_admin", tg_chat_id="4420001")
    card = await a_card(db)
    hands = await make_worker("worker", full_name="Змінив Професію")
    await scans(db, card, hands, "welded", 5, days_ago=2)
    await scans(db, card, hands, "soldered", 4, days_ago=1)
    await scans(db, card, hands, "soldered", 4, days_ago=0)

    answer = await client.get(
        f"{PEOPLE}/productivity", params=period(), headers=auth_cookie(director)
    )
    assert answer.status_code == 200
    mine = next(p for p in answer.json()["data"] if p["worker_id"] == hands.id)
    by_stage = {s["stage"]: s for s in mine["stages"]}
    assert set(by_stage) == {"welded", "soldered"}
    assert by_stage["welded"]["packs"] == 5
    assert by_stage["welded"]["days"] == 1
    assert by_stage["soldered"]["packs"] == 8
    assert by_stage["soldered"]["days"] == 2
    assert by_stage["soldered"]["packs_a_day"] == 4.0
    # Each day timed on its own: 3 + 3 intervals of 4 minutes, never the night between.
    assert by_stage["soldered"]["tempo"] == {"median_seconds": 240.0, "n": 6}


async def test_one_scan_is_no_tempo(db, client, auth_cookie, make_worker):
    director = await make_worker("super_admin", tg_chat_id="4420002")
    card = await a_card(db)
    once = await make_worker("worker")
    await scans(db, card, once, "assembled", 1)

    answer = await client.get(
        f"{PEOPLE}/productivity", params=period(0), headers=auth_cookie(director)
    )
    mine = next(p for p in answer.json()["data"] if p["worker_id"] == once.id)
    assert mine["stages"][0]["tempo"] is None
    assert mine["stages"][0]["norm_days"] is None


async def test_the_range_is_bounded_by_the_period_sentence(client, auth_cookie, make_worker):
    director = await make_worker("super_admin", tg_chat_id="4420003")
    today = today_kyiv()
    answer = await client.get(
        f"{PEOPLE}/productivity",
        params={"start": (today - timedelta(days=92)).isoformat(), "end": today.isoformat()},
        headers=auth_cookie(director),
    )
    assert answer.status_code == 422
    assert "92 днів" in answer.json()["detail"]


async def test_the_card_lists_the_days_worked_and_needs_the_logs_right(
    db, client, auth_cookie, make_worker
):
    director = await make_worker("super_admin", tg_chat_id="4420004")
    card = await a_card(db)
    hands = await make_worker("worker", full_name="Картка Людини")
    await scans(db, card, hands, "welded", 3, days_ago=3)
    await scans(db, card, hands, "soldered", 2, days_ago=1)

    url = f"{PEOPLE}/{hands.id}/productivity"
    answer = await client.get(url, params=period(), headers=auth_cookie(director))
    assert answer.status_code == 200
    data = answer.json()["data"]
    assert data["full_name"] == "Картка Людини"
    assert [s["stage"] for s in data["stages"]] == ["welded", "soldered"]
    today = today_kyiv()
    assert [d["date"] for d in data["days"]] == [
        (today - timedelta(days=3)).isoformat(),
        (today - timedelta(days=1)).isoformat(),
    ]
    assert data["days"][0]["packs"] == {"welded": 3}
    assert data["defects_made"] == 0

    refused = await client.get(url, params=period(), headers=auth_cookie(hands))
    assert refused.status_code == 403

    gone = await client.get(f"{PEOPLE}/999999999/productivity", headers=auth_cookie(director))
    assert gone.status_code == 404


async def test_both_reads_come_as_a_workbook(db, client, auth_cookie, make_worker):
    director = await make_worker("super_admin", tg_chat_id="4420005")
    card = await a_card(db)
    hands = await make_worker("worker", full_name="Аркуш Перевірка")
    await scans(db, card, hands, "welded", 3)

    table = await client.get(
        f"{PEOPLE}/productivity",
        params={**period(0), "format": "xlsx"},
        headers=auth_cookie(director),
    )
    assert table.status_code == 200
    book = openpyxl.load_workbook(io.BytesIO(table.content))
    assert book.sheetnames == ["Продуктивність"]
    sheet_of_all = book["Продуктивність"]
    headers = [c.value for c in sheet_of_all[1]]
    # «У-3b», P-202: the tempo is packs an hour of work, not minutes a pack.
    assert "За годину роботи, шт" in headers
    assert "Темп, хв/шт" not in headers
    rows = {row[0].value: row for row in sheet_of_all.iter_rows(min_row=2)}
    assert "Аркуш Перевірка" in rows
    # Three scans four minutes apart: a 240 s median, fifteen an hour.
    assert rows["Аркуш Перевірка"][headers.index("За годину роботи, шт")].value == 15

    one = await client.get(
        f"{PEOPLE}/{hands.id}/productivity",
        params={**period(0), "format": "xlsx"},
        headers=auth_cookie(director),
    )
    assert one.status_code == 200
    sheet = openpyxl.load_workbook(io.BytesIO(one.content))["Дні"]
    assert [c.value for c in sheet[1]] == ["Дата", "Збирання", "Зварювання", "Паяння", "ВТК"]
    assert sheet[2][2].value == 3


def test_per_hour_is_whole_from_ten_up_and_one_decimal_below():
    """The sheet says what the panel prints («У-3b», P-202)."""
    assert per_hour(18) == 200
    assert per_hour(480) == 7.5
    assert per_hour(252) == 14
    # A median under a second counts as one: no division by zero.
    assert per_hour(0) == 3600
