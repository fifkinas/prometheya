"""
«Розподіл персоналу» -- the personnel board («И-6», 08.10.2026).

What is pinned here: the door is rank 5 and up and nothing else; the board
reads as an empty version 0 until its first save creates the row, and a second
first save meets the row and is told who saved it; the four board kinds, each
rule with its sentence; a card's name and post are the server's copies, never
the client's; a card already on the board survives its worker; the document
cap; one journal line per person per ten minutes while every save moves the
version; and `updated_at` -- which no save rewrote until now -- moves on the
board and on the hall alike.
"""

import copy
import os
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import select, text

from api.routers.personnel import BOARD_REFUSAL
from core.schemas import post_label
from core.timeutils import now_kyiv as canvas_now
from database.models import AdminActionLog, CanvasDocument
from services import canvas_service

# Every hall save here spends the shared per-address budget: see `hall_save_budget`.
pytestmark = [pytest.mark.db, pytest.mark.usefixtures("hall_save_budget")]

API = "/api/v1/personnel/board"
HALL_API = "/api/v1/production/hall"


@pytest.fixture(autouse=True)
def a_quiet_journal_window_is_forgotten():
    """The throttle lives in Redis, which no test transaction rolls back."""
    import redis as redis_sync

    client = redis_sync.from_url(os.getenv("REDIS_URL", "redis://localhost:6379/0"))
    try:
        for key in client.scan_iter("canvas_journal:*"):
            client.delete(key)
    finally:
        client.close()
    yield


def person(worker_id: int, item_id: str = "p-1", **payload) -> dict:
    return {
        "id": item_id,
        "kind": "person",
        "x": 40,
        "y": 40,
        "w": 160,
        "h": 80,
        "z": 2,
        "payload": {"worker_id": worker_id, **payload},
    }


FRAME = {
    "id": "f-1",
    "kind": "frame",
    "x": 0,
    "y": 0,
    "w": 800,
    "h": 400,
    "z": 0,
    "payload": {"label": "Пайка, зміна 1"},
}
NOTE = {
    "id": "t-1",
    "kind": "text",
    "x": 0,
    "y": 440,
    "w": 320,
    "h": 120,
    "z": 1,
    "payload": {"text": "Бригада А"},
}
TABLE = {
    "id": "tb-1",
    "kind": "table",
    "x": 400,
    "y": 440,
    "w": 320,
    "h": 160,
    "z": 1,
    "payload": {"rows": [["Стіл", "Хто"], ["s1_1", "Іваненко"]]},
}


async def board_version(db) -> int | None:
    row = (
        await db.execute(select(CanvasDocument).where(CanvasDocument.doc_key == "personnel"))
    ).scalar_one_or_none()
    return None if row is None else row.version


async def board_journal(db, name: str) -> list[str]:
    return list(
        (
            await db.execute(
                select(AdminActionLog.description).where(
                    AdminActionLog.admin_name == name, AdminActionLog.action_type == "Розподіл"
                )
            )
        ).scalars()
    )


async def partner_bundle(db) -> str:
    return (
        await db.execute(
            text("SELECT default_role_code FROM specializations WHERE code = 'order_manager'")
        )
    ).scalar_one()


# --------------------------------------------------------------------------
# The door
# --------------------------------------------------------------------------


async def test_the_board_reads_as_an_empty_version_0_until_its_first_save(
    client, db, make_worker, auth_cookie
):
    programmer = await make_worker("programmer")

    resp = await client.get(API, headers=auth_cookie(programmer))

    assert resp.status_code == 200, resp.text
    hall = (
        await db.execute(select(CanvasDocument).where(CanvasDocument.doc_key == "hall"))
    ).scalar_one()
    assert resp.json()["data"] == {
        "key": "personnel",
        "version": 0,
        "items": [],
        "updated_by_name": None,
        "updated_at": None,
        # «Я-1»: the hall's scheme under every plan; no `live` on «Типовий план».
        "scheme": {"version": hall.version, "items": hall.items},
    }
    assert await board_version(db) is None


@pytest.mark.parametrize("role", ["shift_lead", "super_admin"])
async def test_rank_5_and_up_open_the_board(client, make_worker, auth_cookie, role):
    person_ = await make_worker(role)

    resp = await client.get(API, headers=auth_cookie(person_))

    assert resp.status_code == 200, resp.text


@pytest.mark.parametrize("role", ["sub_admin", "senior", "worker"])
@pytest.mark.parametrize(("method", "body"), [("GET", None), ("PUT", {"version": 0, "items": []})])
async def test_below_rank_5_the_board_is_refused_with_the_sentence(
    client, db, make_worker, auth_cookie, role, method, body
):
    person_ = await make_worker(role)

    resp = await client.request(method, API, json=body, headers=auth_cookie(person_))

    assert resp.status_code == 403, resp.text
    assert resp.json()["detail"] == BOARD_REFUSAL
    assert await board_version(db) is None


async def test_a_ticked_right_does_not_open_the_board(client, make_worker, auth_cookie):
    foreman = await make_worker(
        "sub_admin", granted_permissions=["manage_system", "view_all_logs", "assign_roles"]
    )

    resp = await client.get(API, headers=auth_cookie(foreman))

    assert resp.status_code == 403
    assert resp.json()["detail"] == BOARD_REFUSAL


@pytest.mark.parametrize(("method", "body"), [("GET", None), ("PUT", {"version": 0, "items": []})])
async def test_the_board_needs_a_session(client, method, body):
    resp = await client.request(method, API, json=body)

    assert resp.status_code == 401


# --------------------------------------------------------------------------
# The first save and the version lock
# --------------------------------------------------------------------------


async def test_the_first_save_creates_the_board_at_version_1_and_journals_it(
    client, db, make_worker, auth_cookie
):
    lead = await make_worker("shift_lead")
    welder = await make_worker("worker", full_name="Зварюк Петро", specialization="welder")

    resp = await client.put(
        API,
        json={"version": 0, "items": [FRAME, person(welder.id), NOTE, TABLE]},
        headers=auth_cookie(lead),
    )

    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["key"] == "personnel"
    assert data["version"] == 1
    assert data["updated_by_name"] == lead.full_name
    assert data["updated_at"] is not None
    assert [item["id"] for item in data["items"]] == ["f-1", "p-1", "t-1", "tb-1"]
    assert await board_version(db) == 1
    assert await board_journal(db, lead.full_name) == [
        "Змінив дошку розподілу персоналу: версія 1, людей 1, рамок 1, текстів 1, таблиць 1"
    ]


async def test_a_second_first_save_meets_the_row_and_names_who_saved(
    client, db, make_worker, auth_cookie
):
    first = await make_worker("shift_lead")
    second = await make_worker("super_admin")

    await client.put(API, json={"version": 0, "items": [FRAME]}, headers=auth_cookie(first))
    late = await client.put(API, json={"version": 0, "items": [NOTE]}, headers=auth_cookie(second))

    assert late.status_code == 409, late.text
    body = late.json()
    assert body["code"] == "stale_version"
    assert body["detail"].startswith(f"Дошку вже зберіг {first.full_name} о ")
    assert "(версія 1). Ваші зміни не записано" in body["detail"]
    stored = (await client.get(API, headers=auth_cookie(second))).json()["data"]
    assert [item["id"] for item in stored["items"]] == ["f-1"]


async def test_a_save_over_a_board_that_was_never_made_is_refused(
    client, db, make_worker, auth_cookie
):
    lead = await make_worker("shift_lead")

    resp = await client.put(API, json={"version": 3, "items": []}, headers=auth_cookie(lead))

    assert resp.status_code == 409
    assert resp.json()["code"] == "stale_version"
    assert resp.json()["detail"] == canvas_service.BOARD_GONE
    assert await board_version(db) is None


async def test_every_save_moves_the_version_and_the_journal_keeps_one_line_per_ten_minutes(
    client, db, make_worker, auth_cookie
):
    lead = await make_worker("shift_lead")

    one = await client.put(API, json={"version": 0, "items": [FRAME]}, headers=auth_cookie(lead))
    two = await client.put(
        API, json={"version": 1, "items": [FRAME, NOTE]}, headers=auth_cookie(lead)
    )

    assert one.status_code == 200, one.text
    assert two.status_code == 200, two.text
    assert two.json()["data"]["version"] == 2
    assert await board_journal(db, lead.full_name) == [
        "Змінив дошку розподілу персоналу: версія 1, людей 0, рамок 1, текстів 0, таблиць 0"
    ]


async def test_updated_at_moves_with_every_save(client, db, make_worker, auth_cookie):
    lead = await make_worker("shift_lead")

    one = await client.put(API, json={"version": 0, "items": [FRAME]}, headers=auth_cookie(lead))
    two = await client.put(API, json={"version": 1, "items": [NOTE]}, headers=auth_cookie(lead))

    assert one.json()["data"]["updated_at"] < two.json()["data"]["updated_at"]


async def test_a_hall_save_rewrites_updated_at_too(client, db, make_worker, auth_cookie):
    lead = await make_worker("shift_lead")
    hall = (
        await db.execute(select(CanvasDocument).where(CanvasDocument.doc_key == "hall"))
    ).scalar_one()
    before = hall.updated_at

    resp = await client.put(
        HALL_API, json={"version": hall.version, "items": []}, headers=auth_cookie(lead)
    )

    assert resp.status_code == 200, resp.text
    await db.refresh(hall)
    assert hall.updated_at > before


# --------------------------------------------------------------------------
# The kinds
# --------------------------------------------------------------------------


async def test_a_card_carries_the_servers_name_and_post_never_the_clients(
    client, make_worker, auth_cookie
):
    lead = await make_worker("shift_lead")
    welder = await make_worker("worker", full_name="Зварюк Петро", specialization="welder")
    forged = person(welder.id, name_copy="Директор", post_copy="Програміст", colour="red")

    resp = await client.put(API, json={"version": 0, "items": [forged]}, headers=auth_cookie(lead))

    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["items"][0]["payload"] == {
        "worker_id": welder.id,
        "name_copy": "Зварюк Петро",
        "post_copy": post_label("welder"),
    }


async def test_an_unknown_worker_is_refused(client, make_worker, auth_cookie):
    lead = await make_worker("shift_lead")

    resp = await client.put(
        API, json={"version": 0, "items": [person(2_000_000)]}, headers=auth_cookie(lead)
    )

    assert resp.status_code == 422
    assert resp.json()["detail"] == (
        "Працівника з карткою №2000000 немає в базі — оновіть сторінку."
    )


async def test_an_external_partner_is_refused(client, db, make_worker, auth_cookie):
    lead = await make_worker("shift_lead")
    partner = await make_worker(
        await partner_bundle(db), full_name="Партнер Із Дніпра", specialization="order_manager"
    )

    resp = await client.put(
        API, json={"version": 0, "items": [person(partner.id)]}, headers=auth_cookie(lead)
    )

    assert resp.status_code == 422
    assert resp.json()["detail"] == "Партнер Із Дніпра — зовнішній партнер, не працівник заводу."


async def test_one_person_twice_is_refused(client, make_worker, auth_cookie):
    lead = await make_worker("shift_lead")
    welder = await make_worker("worker", full_name="Зварюк Петро")

    resp = await client.put(
        API,
        json={"version": 0, "items": [person(welder.id, "p-1"), person(welder.id, "p-2")]},
        headers=auth_cookie(lead),
    )

    assert resp.status_code == 422
    assert resp.json()["detail"] == "Зварюк Петро уже на дошці."


async def test_an_archived_person_may_stand_on_the_board(client, make_worker, auth_cookie):
    from core.timeutils import now_kyiv

    lead = await make_worker("shift_lead")
    gone = await make_worker("worker", full_name="Звільнений Іван", archived_at=now_kyiv())

    resp = await client.put(
        API, json={"version": 0, "items": [person(gone.id)]}, headers=auth_cookie(lead)
    )

    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["items"][0]["payload"]["name_copy"] == "Звільнений Іван"


async def test_a_card_already_on_the_board_survives_its_worker(
    client, db, make_worker, auth_cookie
):
    lead = await make_worker("shift_lead")
    welder = await make_worker("worker", full_name="Зварюк Петро", specialization="welder")
    first = await client.put(
        API, json={"version": 0, "items": [person(welder.id)]}, headers=auth_cookie(lead)
    )
    stored = first.json()["data"]["items"]
    await db.delete(welder)
    await db.flush()

    again = await client.put(API, json={"version": 1, "items": stored}, headers=auth_cookie(lead))

    assert again.status_code == 200, again.text
    assert again.json()["data"]["items"][0]["payload"] == stored[0]["payload"]


async def test_a_note_keeps_its_lines_and_drops_the_padding(client, make_worker, auth_cookie):
    lead = await make_worker("shift_lead")
    note = copy.deepcopy(NOTE)
    note["payload"]["text"] = "\n  Бригада   А  \r\n\n\n\n  пайка,  ряд 2 \n\n"

    resp = await client.put(API, json={"version": 0, "items": [note]}, headers=auth_cookie(lead))

    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["items"][0]["payload"] == {"text": "Бригада А\n\nпайка, ряд 2"}


async def test_a_table_is_padded_to_its_widest_row(client, make_worker, auth_cookie):
    lead = await make_worker("shift_lead")
    table = copy.deepcopy(TABLE)
    table["payload"]["rows"] = [["Стіл", "Хто", "Коли"], ["s1_1"], [None, "  Іваненко  "]]

    resp = await client.put(API, json={"version": 0, "items": [table]}, headers=auth_cookie(lead))

    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["items"][0]["payload"] == {
        "rows": [["Стіл", "Хто", "Коли"], ["s1_1", "", ""], ["", "Іваненко", ""]]
    }


def broken(item: dict, field: str, value) -> dict:
    copied = copy.deepcopy(item)
    copied["payload"][field] = value
    return copied


CAPS = "таблиця — до 20 рядків і 10 стовпців, комірка до 200 знаків"


@pytest.mark.parametrize(
    ("item", "why"),
    [
        (broken(NOTE, "text", "т" * 2001), "«text» довший за 2000 символів"),
        (broken(NOTE, "text", "  \n "), "немає «text»"),
        (broken(FRAME, "label", ""), "немає «label»"),
        (broken(TABLE, "rows", []), "«rows» має бути непорожнім списком рядків"),
        (broken(TABLE, "rows", [["а"]] * 21), CAPS),
        (broken(TABLE, "rows", [["а"] * 11]), CAPS),
        (broken(TABLE, "rows", [["я" * 201]]), CAPS),
        (broken(TABLE, "rows", [[7]]), "комірка таблиці має бути текстом"),
        (broken(person(1), "worker_id", "1"), "«worker_id» має бути цілим числом"),
        ({**FRAME, "kind": "zone"}, "невідомий вид «zone»"),
    ],
)
async def test_each_board_rule_is_refused_with_its_sentence(
    client, db, make_worker, auth_cookie, item, why
):
    lead = await make_worker("shift_lead")

    resp = await client.put(
        API, json={"version": 0, "items": [FRAME, item]}, headers=auth_cookie(lead)
    )

    assert resp.status_code == 422, resp.text
    assert resp.json()["detail"] == f"Елемент №2 дошки має неправильну будову: {why}."
    assert await board_version(db) is None


async def test_the_board_must_be_a_list(client, make_worker, auth_cookie):
    lead = await make_worker("shift_lead")

    resp = await client.put(
        API, json={"version": 0, "items": {"frame": FRAME}}, headers=auth_cookie(lead)
    )

    assert resp.status_code == 422
    assert resp.json()["detail"] == "Дошка має надійти списком елементів."


async def test_a_board_over_a_megabyte_is_refused(client, db, make_worker, auth_cookie):
    lead = await make_worker("shift_lead")
    full = [["я" * 200] * 10] * 20
    tables = [
        {**TABLE, "id": f"tb-{n}", "payload": {"rows": copy.deepcopy(full)}} for n in range(15)
    ]

    resp = await client.put(API, json={"version": 0, "items": tables}, headers=auth_cookie(lead))

    assert resp.status_code == 422, resp.text
    assert resp.json()["detail"].startswith("Дошка завелика: ")
    assert resp.json()["detail"].endswith(" КБ понад 1 МБ — зменшіть таблиці або тексти.")
    assert await board_version(db) is None


async def test_the_hall_refuses_a_person_card(client, db, make_worker, auth_cookie):
    lead = await make_worker("shift_lead")
    welder = await make_worker("worker")
    hall = (
        await db.execute(select(CanvasDocument).where(CanvasDocument.doc_key == "hall"))
    ).scalar_one()

    resp = await client.put(
        HALL_API,
        json={"version": hall.version, "items": [person(welder.id)]},
        headers=auth_cookie(lead),
    )

    assert resp.status_code == 422
    assert resp.json()["detail"] == (
        "Елемент №1 схеми має неправильну будову: невідомий вид «person»."
    )


# --------------------------------------------------------------------------
# Days («И-6d»): a day reads as the default until its first save
# --------------------------------------------------------------------------


async def test_a_day_without_its_own_plan_reads_as_the_default_at_version_0(
    client, db, make_worker, auth_cookie
):
    lead = await make_worker("shift_lead")
    await client.put(API, json={"version": 0, "items": [FRAME, NOTE]}, headers=auth_cookie(lead))

    resp = await client.get(f"{API}?day=2026-11-02", headers=auth_cookie(lead))

    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["key"] == "personnel_2026_11_02"
    assert data["version"] == 0
    assert data["from_default"] is True
    assert [item["id"] for item in data["items"]] == ["f-1", "t-1"]


async def test_a_day_s_first_save_makes_it_its_own_and_leaves_the_default(
    client, db, make_worker, auth_cookie
):
    lead = await make_worker("shift_lead")
    await client.put(API, json={"version": 0, "items": [FRAME]}, headers=auth_cookie(lead))

    day = await client.put(
        f"{API}?day=2026-11-02", json={"version": 0, "items": [NOTE]}, headers=auth_cookie(lead)
    )
    default = (await client.get(API, headers=auth_cookie(lead))).json()["data"]
    again = (await client.get(f"{API}?day=2026-11-02", headers=auth_cookie(lead))).json()["data"]

    assert day.status_code == 200, day.text
    assert day.json()["data"]["key"] == "personnel_2026_11_02"
    assert day.json()["data"]["version"] == 1
    assert [item["id"] for item in default["items"]] == ["f-1"]
    assert [item["id"] for item in again["items"]] == ["t-1"]
    assert "from_default" not in again
    assert await board_journal(db, lead.full_name) == [
        "Змінив дошку розподілу персоналу: версія 1, людей 0, рамок 1, текстів 0, таблиць 0",
        "Змінив план розподілу на 02.11.2026: версія 1, людей 0, рамок 0, текстів 1, таблиць 0",
    ]


async def test_a_day_has_its_own_version_lock(client, db, make_worker, auth_cookie):
    lead = await make_worker("shift_lead")
    await client.put(API, json={"version": 0, "items": [FRAME]}, headers=auth_cookie(lead))
    await client.put(
        f"{API}?day=2026-11-02", json={"version": 0, "items": [NOTE]}, headers=auth_cookie(lead)
    )

    late = await client.put(
        f"{API}?day=2026-11-02", json={"version": 0, "items": [TABLE]}, headers=auth_cookie(lead)
    )

    assert late.status_code == 409
    assert late.json()["code"] == "stale_version"


@pytest.mark.parametrize("role", ["sub_admin", "worker"])
async def test_a_day_is_behind_the_same_door(client, make_worker, auth_cookie, role):
    person_ = await make_worker(role)

    resp = await client.get(f"{API}?day=2026-11-02", headers=auth_cookie(person_))

    assert resp.status_code == 403
    assert resp.json()["detail"] == BOARD_REFUSAL


# --------------------------------------------------------------------------
# «Я-1»: the scheme under the board, today's people, the cards pinned to it
# --------------------------------------------------------------------------


async def ya_table(db, *, active: bool = True):
    from database.models import Workplace

    row = Workplace(
        code=f"y_{uuid.uuid4().hex[:10]}",
        station_kind="soldering",
        label_uk=f"Стіл {uuid.uuid4().hex[:4]}",
        is_active=active,
    )
    db.add(row)
    await db.flush()
    return row


async def ya_scheme(db, items: list[dict]) -> None:
    row = (
        await db.execute(select(CanvasDocument).where(CanvasDocument.doc_key == "hall"))
    ).scalar_one()
    row.items = items
    row.version += 1
    await db.flush()


def hall_table(item_id: str, x: int, y: int, **payload) -> dict:
    return {
        "id": item_id,
        "kind": "workplace",
        "x": x,
        "y": y,
        "w": 40,
        "h": 40,
        "z": 2,
        "payload": payload,
    }


def desk(item_id: str = "wp-1", x: int = 1000, y: int = 1000, **payload) -> dict:
    return {
        "id": item_id,
        "kind": "workplace",
        "x": x,
        "y": y,
        "w": 200,
        "h": 200,
        "z": 0,
        "payload": {"people": [], "posts": [], "note": None, **payload},
    }


async def test_today_s_plan_says_who_sits_where_now_and_other_plans_do_not(
    client, db, make_worker, auth_cookie
):
    import services.production_service as production
    from core.timeutils import today_kyiv

    lead = await make_worker("shift_lead")
    sitter = await make_worker("worker", full_name="Сидоренко Ольга")
    table = await ya_table(db)
    await production.bind_worker(db, sitter, table.code)
    today = today_kyiv()

    now = (await client.get(f"{API}?day={today.isoformat()}", headers=auth_cookie(lead))).json()
    tomorrow = (
        await client.get(
            f"{API}?day={(today + timedelta(days=1)).isoformat()}", headers=auth_cookie(lead)
        )
    ).json()
    default = (await client.get(API, headers=auth_cookie(lead))).json()

    live = now["data"]["live"]
    assert live[str(table.id)]["full_name"] == "Сидоренко Ольга"
    assert live[str(table.id)]["since"]
    assert "live" not in tomorrow["data"]
    assert "live" not in default["data"]
    assert "scheme" in tomorrow["data"]


async def test_a_card_takes_its_box_from_the_scheme_on_save(client, db, make_worker, auth_cookie):
    lead = await make_worker("shift_lead")
    on_scheme = await ya_table(db)
    off_scheme = await ya_table(db)
    await ya_scheme(db, [hall_table("h-1", 120, 240, workplace_id=on_scheme.id)])

    resp = await client.put(
        API,
        json={
            "version": 0,
            "items": [
                desk("wp-1", workplace_id=on_scheme.id),
                desk("wp-2", x=1600, y=40, workplace_id=off_scheme.id),
            ],
        },
        headers=auth_cookie(lead),
    )

    assert resp.status_code == 200, resp.text
    pinned, kept = resp.json()["data"]["items"]
    assert (pinned["x"], pinned["y"], pinned["w"], pinned["h"]) == (120, 240, 40, 40)
    # Off the scheme: the box it had, and its rule.
    assert (kept["x"], kept["y"], kept["w"], kept["h"]) == (1600, 40, 200, 200)


async def test_a_card_for_a_table_on_paper_is_kept_by_its_code(
    client, db, make_worker, auth_cookie
):
    lead = await make_worker("shift_lead")
    person_ = await make_worker("worker")
    await ya_scheme(db, [hall_table("h-p", 80, 80, planned_code="p9_9", label_uk="Упаковка 9_9")])

    resp = await client.put(
        API,
        json={"version": 0, "items": [desk(planned_code="p9_9", people=[person_.id])]},
        headers=auth_cookie(lead),
    )

    assert resp.status_code == 200, resp.text
    (stub,) = resp.json()["data"]["items"]
    assert stub["payload"] == {
        "planned_code": "p9_9",
        "people": [person_.id],
        "posts": [],
        "note": None,
        "assigned_by_id": {str(person_.id): lead.id},
    }
    assert (stub["x"], stub["y"]) == (80, 80)


@pytest.mark.parametrize(
    "payload",
    [{"workplace_id": 1, "planned_code": "p9_9"}, {}],
    ids=["both", "neither"],
)
async def test_a_card_names_its_table_by_one_key_only(client, make_worker, auth_cookie, payload):
    lead = await make_worker("shift_lead")

    resp = await client.put(
        API, json={"version": 0, "items": [desk(**payload)]}, headers=auth_cookie(lead)
    )

    assert resp.status_code == 422, resp.text
    assert resp.json()["detail"] == (
        "Елемент №1 дошки має неправильну будову: стіл має або посилатися на стіл із бази, "
        "або мати код заготовки."
    )


async def test_a_board_save_never_re_keys_a_card_on_paper(client, db, make_worker, auth_cookie):
    """Review D3: the board keeps the stub while the scheme still holds it."""
    from database.models import Workplace

    lead = await make_worker("shift_lead")
    code = f"p_{uuid.uuid4().hex[:8]}"
    await ya_scheme(db, [hall_table("h-p", 80, 80, planned_code=code, label_uk="Нова")])
    first = await client.put(
        API, json={"version": 0, "items": [desk(planned_code=code)]}, headers=auth_cookie(lead)
    )
    assert first.status_code == 200, first.text
    db.add(Workplace(code=code, station_kind=None, label_uk="Упаковка нова", is_active=False))
    await db.flush()

    resp = await client.put(
        API, json={"version": 1, "items": [desk(planned_code=code)]}, headers=auth_cookie(lead)
    )

    assert resp.status_code == 200, resp.text
    (stub,) = resp.json()["data"]["items"]
    assert stub["payload"]["planned_code"] == code
    assert "workplace_id" not in stub["payload"]
    assert (stub["x"], stub["y"]) == (80, 80)


async def test_the_hall_save_that_makes_a_stub_a_table_re_keys_every_plan(
    client, db, make_worker, auth_cookie
):
    """Review D3: «Типовий план» and every day's plan follow the stub to its row."""
    from database.models import Workplace

    lead = await make_worker("shift_lead")
    sitter = await make_worker("worker")
    code = f"p_{uuid.uuid4().hex[:8]}"
    stub_item = hall_table("h-p", 80, 80, planned_code=code, label_uk="Нова", station_kind=None)
    await ya_scheme(db, [stub_item])
    day_key = "personnel_2031_03_14"
    for key in ("personnel", day_key):
        row = (
            await db.execute(select(CanvasDocument).where(CanvasDocument.doc_key == key))
        ).scalar_one_or_none()
        items = [desk(planned_code=code, people=[sitter.id] if key == day_key else [])]
        if row is None:
            db.add(CanvasDocument(doc_key=key, items=items, version=1, updated_at=canvas_now()))
        else:
            row.items = items
            row.version += 1
    await db.flush()
    versions = {
        key: (
            await db.execute(select(CanvasDocument.version).where(CanvasDocument.doc_key == key))
        ).scalar_one()
        for key in ("personnel", day_key)
    }
    made = Workplace(code=code, station_kind=None, label_uk="Нова", is_active=True)
    db.add(made)
    await db.flush()
    hall = (
        await db.execute(select(CanvasDocument).where(CanvasDocument.doc_key == "hall"))
    ).scalar_one()

    resp = await client.put(
        HALL_API,
        json={
            "version": hall.version,
            "items": [{**stub_item, "payload": {"workplace_id": made.id}}],
        },
        headers=auth_cookie(lead),
    )

    assert resp.status_code == 200, resp.text
    for key in ("personnel", day_key):
        row = (
            await db.execute(
                select(CanvasDocument)
                .where(CanvasDocument.doc_key == key)
                .execution_options(populate_existing=True)
            )
        ).scalar_one()
        (card,) = row.items
        assert card["payload"]["workplace_id"] == made.id
        assert "planned_code" not in card["payload"]
        assert row.version == versions[key] + 1
        assert row.updated_by_name == lead.full_name
    day = (
        await db.execute(select(CanvasDocument.items).where(CanvasDocument.doc_key == day_key))
    ).scalar_one()
    assert day[0]["payload"]["people"] == [sitter.id]


async def _plan_holding(db, key: str, items: list[dict]) -> int:
    """The plan document `key` with exactly these items; its version after the write."""
    row = (
        await db.execute(select(CanvasDocument).where(CanvasDocument.doc_key == key))
    ).scalar_one_or_none()
    if row is None:
        row = CanvasDocument(doc_key=key, items=items, version=1, updated_at=canvas_now())
        db.add(row)
    else:
        row.items = items
        row.version += 1
    await db.flush()
    return row.version


async def _plan_now(db, key: str) -> CanvasDocument:
    return (
        await db.execute(
            select(CanvasDocument)
            .where(CanvasDocument.doc_key == key)
            .execution_options(populate_existing=True)
        )
    ).scalar_one()


async def test_the_refill_re_keys_a_plan_card_whose_stub_the_workbook_mints(
    client, db, make_worker, auth_cookie
):
    """Review D3, the refill's path: a stub the workbook makes a bench follows it to its row."""
    from database.models import Workplace

    lead = await make_worker("shift_lead")
    # `s4_8` is a soldering bench in `hall_layout.json`: the seed links or mints its row.
    await ya_scheme(db, [hall_table("h-p", 80, 80, planned_code="s4_8", label_uk="Пайка 4_8")])
    before = await _plan_holding(db, "personnel", [desk(planned_code="s4_8")])
    hall = await _plan_now(db, "hall")

    resp = await client.post(
        f"{HALL_API}/seed",
        json={"replace": True, "version": hall.version},
        headers=auth_cookie(lead),
    )

    assert resp.status_code == 200, resp.text
    bench = (await db.execute(select(Workplace).where(Workplace.code == "s4_8"))).scalar_one()
    plan = await _plan_now(db, "personnel")
    (card,) = plan.items
    assert card["payload"]["workplace_id"] == bench.id
    assert "planned_code" not in card["payload"]
    assert plan.version == before + 1
    assert plan.updated_by_name == lead.full_name


async def test_the_re_key_leaves_a_plan_that_already_names_the_row(
    client, db, make_worker, auth_cookie
):
    """Two cards for one table would refuse the plan's next save: the stub card stays as it is."""
    from database.models import Workplace

    lead = await make_worker("shift_lead")
    sitter = await make_worker("worker")
    code = f"p_{uuid.uuid4().hex[:8]}"
    stub_item = hall_table("h-p", 80, 80, planned_code=code, label_uk="Нова", station_kind=None)
    await ya_scheme(db, [stub_item])
    made = Workplace(code=code, station_kind=None, label_uk="Нова", is_active=True)
    db.add(made)
    await db.flush()
    items = [
        desk("wp-1", workplace_id=made.id, people=[sitter.id]),
        desk("wp-2", x=1400, planned_code=code),
    ]
    before = await _plan_holding(db, "personnel", items)
    hall = await _plan_now(db, "hall")

    resp = await client.put(
        HALL_API,
        json={
            "version": hall.version,
            "items": [{**stub_item, "payload": {"workplace_id": made.id}}],
        },
        headers=auth_cookie(lead),
    )

    assert resp.status_code == 200, resp.text
    plan = await _plan_now(db, "personnel")
    assert plan.version == before
    named, stub = plan.items
    assert named["payload"] == {**items[0]["payload"]}
    assert stub["payload"]["planned_code"] == code
    assert "workplace_id" not in stub["payload"]


async def test_one_code_on_paper_twice_is_refused(client, make_worker, auth_cookie):
    lead = await make_worker("shift_lead")

    resp = await client.put(
        API,
        json={
            "version": 0,
            "items": [desk("wp-1", planned_code="p9_9"), desk("wp-2", planned_code="p9_9")],
        },
        headers=auth_cookie(lead),
    )

    assert resp.status_code == 422, resp.text
    assert resp.json()["detail"] == "Заготовка «p9_9» стоїть на дошці двічі — залиште одну картку."
