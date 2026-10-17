"""
The day plan's workbook («И-6f», 16.10.2026): `GET /personnel/board/export.xlsx`.

What is pinned here: three sheets with Ukrainian names and headers; a placed
person is a row with the zone of the frame his table card stands in, his code
and his post; a card that names posts only says «лише: …»; a person of the
roster no card names lands on «Без стола», a hidden one does not; a table that
is on with no card or an empty card lands on «Вільні столи», a switched-off one
does not; a day without its own plan reads as the default under its own title;
a malformed day is a 422 with the sentence; the door is rank 5; the file is
named by the day.
"""

import io
import uuid
from datetime import date
from urllib.parse import quote

import openpyxl
import pytest
from sqlalchemy import select

from api.routers.personnel import BOARD_REFUSAL
from core.schemas import post_label
from core.timeutils import now_kyiv
from database.models import CanvasDocument, Workplace
from services import day_plan

pytestmark = pytest.mark.db

API = "/api/v1/personnel/board/export.xlsx"
DAY = date(2031, 3, 14)


async def make_table(db, *, active: bool = True) -> Workplace:
    workplace = Workplace(
        code=f"x_{uuid.uuid4().hex[:10]}",
        station_kind="soldering",
        label_uk=f"Стіл {uuid.uuid4().hex[:4]}",
        is_active=active,
    )
    db.add(workplace)
    await db.flush()
    return workplace


def card(table: Workplace, *, people=(), posts=(), note=None, x: int = 0, y: int = 0) -> dict:
    return {
        "id": f"wp-{table.id}",
        "kind": "workplace",
        "x": x,
        "y": y,
        "w": 200,
        "h": 200,
        "z": 1,
        "payload": {
            "workplace_id": table.id,
            "people": [p.id for p in people],
            "posts": list(posts),
            "note": note,
        },
    }


FRAME = {
    "id": "f-1",
    "kind": "frame",
    "x": 0,
    "y": 0,
    "w": 1000,
    "h": 600,
    "z": 0,
    "payload": {"label": "Пайка"},
}


async def write_plan(db, key: str, items: list[dict]) -> None:
    row = (
        await db.execute(select(CanvasDocument).where(CanvasDocument.doc_key == key))
    ).scalar_one_or_none()
    if row is None:
        db.add(CanvasDocument(doc_key=key, items=items, version=1, updated_at=now_kyiv()))
    else:
        row.items = items
        row.version += 1
    await db.flush()


def rows_of(sheet) -> list[list]:
    return [list(row) for row in sheet.iter_rows(min_row=3, values_only=True)]


async def fetch(client, headers, day: str | None = None):
    params = {"day": day} if day else None
    resp = await client.get(API, params=params, headers=headers)
    assert resp.status_code == 200, resp.text
    return resp, openpyxl.load_workbook(io.BytesIO(resp.content))


async def test_the_day_workbook_has_the_plan_the_unplaced_and_the_free_tables(
    client, db, make_worker, auth_cookie
):
    lead = await make_worker("shift_lead", full_name="Керівник Зміни")
    placed = await make_worker("worker", full_name="Паяльченко Олег", specialization="solderer")
    loose = await make_worker("worker", full_name="Безстольний Іван", specialization="welder")
    hidden = await make_worker("worker", full_name="Схований Петро", is_hidden=True)
    seated_table = await make_table(db)
    posts_table = await make_table(db)
    empty_card_table = await make_table(db)
    no_card_table = await make_table(db)
    off_table = await make_table(db, active=False)
    await write_plan(
        db,
        day_plan.day_key(DAY),
        [
            FRAME,
            card(seated_table, people=[placed], note="до обіду", x=100, y=100),
            card(posts_table, posts=["solderer", "welder"], x=2000, y=2000),
            card(empty_card_table, x=300, y=100),
        ],
    )

    resp, book = await fetch(client, auth_cookie(lead), DAY.isoformat())

    assert book.sheetnames == ["План 14.03.2031", "Без стола", "Вільні столи"]
    plan = book["План 14.03.2031"]
    title = plan["A1"].value
    assert title.startswith("План на 14.03.2031. Сформовано ")
    assert title.endswith("— Керівник Зміни")
    assert [c.value for c in plan[2]] == [
        "№",
        "Зона",
        "Стіл",
        "Код",
        "ПІБ",
        "Табельний",
        "Посада сьогодні",
        "Примітка",
    ]
    assert plan.freeze_panes == "A3"
    rows = rows_of(plan)
    assert [
        "Пайка",
        seated_table.label_uk,
        seated_table.code,
        "Паяльченко Олег",
        placed.unique_code,
        post_label("solderer"),
        "до обіду",
    ] in [row[1:] for row in rows]
    lishe = f"лише: {post_label('solderer')}, {post_label('welder')}"
    assert [None, posts_table.label_uk, posts_table.code, lishe, None, None, None] in [
        row[1:] for row in rows
    ]
    assert all(row[2] != empty_card_table.label_uk for row in rows)

    unplaced = rows_of(book["Без стола"])
    names = [row[1] for row in unplaced]
    assert [loose.full_name, loose.unique_code, post_label("welder")] in [
        row[1:] for row in unplaced
    ]
    assert placed.full_name not in names
    assert hidden.full_name not in names
    assert [c.value for c in book["Без стола"][2]] == ["№", "ПІБ", "Табельний", "Посада"]

    free = [row[1:] for row in rows_of(book["Вільні столи"])]
    assert [empty_card_table.label_uk, empty_card_table.code, "Пайка"] in free
    assert [no_card_table.label_uk, no_card_table.code, None] in free
    labels = [row[0] for row in free]
    assert seated_table.label_uk not in labels
    assert posts_table.label_uk not in labels
    assert off_table.label_uk not in labels

    assert quote("План_2031-03-14.xlsx") in resp.headers["content-disposition"]


async def test_a_day_without_its_own_plan_reads_as_the_default(
    client, db, make_worker, auth_cookie
):
    lead = await make_worker("shift_lead")
    placed = await make_worker("worker", full_name="Типовенко Іван")
    table = await make_table(db)
    await write_plan(db, "personnel", [card(table, people=[placed])])

    _resp, book = await fetch(client, auth_cookie(lead), "2031-03-15")

    plan = book["План 15.03.2031"]
    assert plan["A1"].value.startswith("План на 15.03.2031 (за типовим планом). Сформовано ")
    assert "Типовенко Іван" in [row[4] for row in rows_of(plan)]


async def test_without_a_day_the_workbook_is_the_default_plan(client, db, make_worker, auth_cookie):
    lead = await make_worker("super_admin")
    placed = await make_worker("worker", full_name="Звичайненко Іван")
    table = await make_table(db)
    await write_plan(db, "personnel", [card(table, people=[placed])])

    resp, book = await fetch(client, auth_cookie(lead))

    assert book.sheetnames[0] == "Типовий план"
    assert "Звичайненко Іван" in [row[4] for row in rows_of(book["Типовий план"])]
    assert quote("План_типовий.xlsx") in resp.headers["content-disposition"]


async def test_a_malformed_day_is_refused_with_the_sentence(client, make_worker, auth_cookie):
    lead = await make_worker("shift_lead")

    resp = await client.get(API, params={"day": "14.03.2031"}, headers=auth_cookie(lead))

    assert resp.status_code == 422
    assert resp.json()["detail"] == day_plan.BAD_DAY


async def test_below_rank_5_the_workbook_is_refused(client, make_worker, auth_cookie):
    foreman = await make_worker("sub_admin")

    resp = await client.get(API, headers=auth_cookie(foreman))

    assert resp.status_code == 403
    assert resp.json()["detail"] == BOARD_REFUSAL


async def test_the_zone_column_reads_the_scheme_and_a_card_on_paper_is_listed_by_its_code(
    client, db, make_worker, auth_cookie
):
    """«Я-1», «Я-4»: the scheme's zone first, the board's frame after; «(заготовка)»."""
    lead = await make_worker("shift_lead")
    placed = await make_worker("worker", full_name="Зонний Павло", specialization="solderer")
    planned = await make_worker("worker", full_name="Майбутній Степан", specialization="welder")
    in_zone = await make_table(db)
    free_in_zone = await make_table(db)
    scheme = [
        {
            "id": "zone-w",
            "kind": "zone",
            "x": 3000,
            "y": 3000,
            "w": 800,
            "h": 400,
            "z": 0,
            "payload": {"label": "Зварка", "letter": "w", "posts": []},
        },
        {
            "id": "h-1",
            "kind": "workplace",
            "x": 3040,
            "y": 3040,
            "w": 40,
            "h": 40,
            "z": 1,
            "payload": {"workplace_id": in_zone.id},
        },
        {
            "id": "h-2",
            "kind": "workplace",
            "x": 3120,
            "y": 3040,
            "w": 40,
            "h": 40,
            "z": 1,
            "payload": {"workplace_id": free_in_zone.id},
        },
        {
            "id": "h-p",
            "kind": "workplace",
            "x": 3200,
            "y": 3040,
            "w": 40,
            "h": 40,
            "z": 1,
            "payload": {"planned_code": "w9_9", "label_uk": "Зварка 9_9", "station_kind": None},
        },
    ]
    await write_plan(db, "hall", scheme)
    stub = {
        "id": "wp-stub",
        "kind": "workplace",
        "x": 3200,
        "y": 3040,
        "w": 40,
        "h": 40,
        "z": 1,
        "payload": {"planned_code": "w9_9", "people": [planned.id], "posts": [], "note": None},
    }
    # The card stands inside the board's frame too: the scheme's zone wins.
    await write_plan(
        db,
        day_plan.day_key(DAY),
        [FRAME, card(in_zone, people=[placed], x=100, y=100), stub],
    )

    _resp, book = await fetch(client, auth_cookie(lead), DAY.isoformat())

    rows = [row[1:5] for row in rows_of(book["План 14.03.2031"])]
    assert ["Зварка", in_zone.label_uk, in_zone.code, "Зонний Павло"] in rows
    assert ["Зварка", "Зварка 9_9", "w9_9 (заготовка)", "Майбутній Степан"] in rows
    unplaced = [row[1] for row in rows_of(book["Без стола"])]
    assert "Майбутній Степан" not in unplaced
    free = [row[1:] for row in rows_of(book["Вільні столи"])]
    assert [free_in_zone.label_uk, free_in_zone.code, "Зварка"] in free


def _zone_item(posts: list[str]) -> dict:
    return {
        "id": "zone-s",
        "kind": "zone",
        "x": 5000,
        "y": 5000,
        "w": 800,
        "h": 400,
        "z": 0,
        "payload": {"label": "Пайка", "letter": "s", "posts": posts},
    }


def _on_scheme(table: Workplace, x: int) -> dict:
    return {
        "id": f"h-{table.id}",
        "kind": "workplace",
        "x": x,
        "y": 5040,
        "w": 80,
        "h": 40,
        "z": 1,
        "payload": {"workplace_id": table.id},
    }


async def test_a_switched_off_bench_of_the_scheme_exports_with_its_state(
    client, db, make_worker, auth_cookie
):
    """Review D1: planned ahead of its PC, listed with «(вимкнено)» after the code."""
    lead = await make_worker("shift_lead")
    sitter = await make_worker("worker", full_name="Наперед Іван")
    off = await make_table(db, active=False)
    await write_plan(db, "hall", [_zone_item([]), _on_scheme(off, 5040)])
    await write_plan(db, day_plan.day_key(DAY), [card(off, people=[sitter], x=5040, y=5040)])

    _resp, book = await fetch(client, auth_cookie(lead), DAY.isoformat())

    rows = [row[1:5] for row in rows_of(book["План 14.03.2031"])]
    assert ["Пайка", off.label_uk, f"{off.code} (вимкнено)", "Наперед Іван"] in rows
    free = [row[2] for row in rows_of(book["Вільні столи"])]
    assert off.code not in free


async def test_a_table_held_only_by_its_zone_s_posts_is_listed_free(
    client, db, make_worker, auth_cookie
):
    """«Я-4»: a zone's default posts reserve nobody -- the table is free, in its zone."""
    lead = await make_worker("shift_lead")
    table = await make_table(db)
    await write_plan(db, "hall", [_zone_item(["solderer"]), _on_scheme(table, 5040)])
    await write_plan(db, day_plan.day_key(DAY), [])

    _resp, book = await fetch(client, auth_cookie(lead), DAY.isoformat())

    free = [row[1:] for row in rows_of(book["Вільні столи"])]
    assert [table.label_uk, table.code, "Пайка"] in free
    plan_codes = [row[3] for row in rows_of(book["План 14.03.2031"])]
    assert table.code not in plan_codes
