"""
The hall plan («О-5», 26.09.2026): one drawing of the shop floor, saved whole.

What is pinned here: who may read and who may save; that a save names the
version it was drawn over and a stale one is refused with who saved last;
every rule an item keeps, each with the sentence the constructor shows; that a
table on the plan is a `workplaces` row or a code still on paper, never both;
and the workbook seed -- the committed layout file and what pressing
«Заповнити з книги залу» does to `workplaces`.
"""

import copy
import re

import pytest
from sqlalchemy import select

from database.models import AdminActionLog, CanvasDocument, Workplace
from services import canvas_service
from services.ws_manager import manager

# Every hall save here spends the shared per-address budget: see `hall_save_budget`.
pytestmark = [pytest.mark.db, pytest.mark.usefixtures("hall_save_budget")]

API = "/api/v1/production/hall"

ZONE = {
    "id": "zone-s",
    "kind": "zone",
    "x": 0,
    "y": 0,
    "w": 400,
    "h": 200,
    "z": 0,
    "payload": {"label": "Пайка", "letter": "s", "posts": [], "color": "graphite"},
}
PLANNED = {
    "id": "wp-p1_1",
    "kind": "workplace",
    "x": 40,
    "y": 40,
    "w": 40,
    "h": 40,
    "z": 2,
    "payload": {"planned_code": "p1_1", "label_uk": "Упаковка 1_1", "station_kind": None},
}
WALL = {
    "id": "wall-1",
    "kind": "wall",
    "x": 0,
    "y": 0,
    "w": 0,
    "h": -400,
    "z": 1,
    "payload": {},
}
ROOM = {
    "id": "room-1",
    "kind": "room",
    "x": -40,
    "y": -40,
    "w": 800,
    "h": 400,
    "z": -1,
    "payload": {"label": "Цех 1", "material": "brick", "thickness": "thin"},
}
DOOR = {
    "id": "door-1",
    "kind": "door",
    "x": 0,
    "y": 0,
    "w": 80,
    "h": 0,
    "z": 1,
    "payload": {"label": None, "swing": "right"},
}
WINDOW = {
    "id": "window-1",
    "kind": "window",
    "x": 200,
    "y": -40,
    "w": -120,
    "h": 0,
    "z": 1,
    "payload": {"label": None},
}
FIXTURE = {
    "id": "fixture-1",
    "kind": "fixture",
    "x": 400,
    "y": 40,
    "w": 40,
    "h": 360,
    "z": 1,
    "payload": {"kind": "tunnel", "label": "Тунель 1"},
}
NOTE = {
    "id": "note-1",
    "kind": "text",
    "x": 10,
    "y": 10,
    "w": 120,
    "h": 40,
    "z": 3,
    "payload": {"text": "Вхід з двору"},
}


def table_item(workplace: Workplace, item_id: str = "wp-1") -> dict:
    return {
        "id": item_id,
        "kind": "workplace",
        "x": 80,
        "y": 80,
        "w": 40,
        "h": 40,
        "z": 2,
        "payload": {"workplace_id": workplace.id},
    }


async def make_table(db, code: str, *, active: bool = True) -> Workplace:
    row = Workplace(code=code, station_kind="soldering", label_uk=f"Стіл {code}", is_active=active)
    db.add(row)
    await db.flush()
    return row


async def hall_version(db) -> int:
    row = (
        await db.execute(select(CanvasDocument).where(CanvasDocument.doc_key == "hall"))
    ).scalar_one()
    return row.version


@pytest.fixture
def signals(monkeypatch) -> list[str]:
    log: list[str] = []

    async def notify(topic: str, reason: str) -> None:
        log.append(f"{topic}/{reason}")

    monkeypatch.setattr(manager, "notify_topic", notify)
    return log


# --------------------------------------------------------------------------
# The doors
# --------------------------------------------------------------------------


async def test_the_migration_seeds_an_empty_hall(client, db, make_worker, auth_cookie):
    lead = await make_worker("shift_lead")

    resp = await client.get(API, headers=auth_cookie(lead))

    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["key"] == "hall"
    assert data["items"] == []
    assert data["version"] == await hall_version(db)


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("GET", "", None),
        ("PUT", "", {"version": 1, "items": []}),
        ("POST", "/seed", None),
        ("POST", "/mint-paper", {"version": 1}),
    ],
)
async def test_the_hall_needs_a_session(client, method, path, body):
    resp = await client.request(method, API + path, json=body)

    assert resp.status_code == 401


@pytest.mark.parametrize("role", ["senior", "worker"])
@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("PUT", "", {"version": 1, "items": []}),
        ("POST", "/seed", None),
        ("POST", "/mint-paper", {"version": 1}),
    ],
)
async def test_the_hall_refuses_its_writes_to_a_senior_and_a_line_worker(
    client, make_worker, auth_cookie, role, method, path, body
):
    person = await make_worker(role)

    resp = await client.request(method, API + path, json=body, headers=auth_cookie(person))

    assert resp.status_code == 403, resp.text


async def test_a_line_worker_does_not_read_the_hall(client, make_worker, auth_cookie):
    person = await make_worker("worker")

    resp = await client.get(API, headers=auth_cookie(person))

    assert resp.status_code == 403, resp.text


async def test_a_senior_reads_the_hall_since_he_reads_the_floor(client, make_worker, auth_cookie):
    # «КЯ-4» (25.10.2026): the senior's bundle holds VIEW_PRODUCTION for the
    # section his corrections are drawn in, and the plan is that right's read.
    person = await make_worker("senior")

    resp = await client.get(API, headers=auth_cookie(person))

    assert resp.status_code == 200, resp.text


async def test_whoever_may_read_the_floor_reads_the_plan_and_cannot_save_it(
    client, db, make_worker, auth_cookie
):
    viewer = await make_worker("worker", granted_permissions=["view_production"])
    version = await hall_version(db)

    read = await client.get(API, headers=auth_cookie(viewer))
    saved = await client.put(
        API, json={"version": version, "items": [ZONE]}, headers=auth_cookie(viewer)
    )

    assert read.status_code == 200, read.text
    assert saved.status_code == 403, saved.text
    assert await hall_version(db) == version


# --------------------------------------------------------------------------
# Saving
# --------------------------------------------------------------------------


async def test_a_save_replaces_the_drawing_bumps_the_version_and_is_journaled(
    client, db, make_worker, auth_cookie, signals
):
    lead = await make_worker("shift_lead")
    table = await make_table(db, "s9_1")
    version = await hall_version(db)
    items = [ZONE, table_item(table), PLANNED, WALL, NOTE]

    resp = await client.put(
        API, json={"version": version, "items": items}, headers=auth_cookie(lead)
    )

    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["version"] == version + 1
    assert data["updated_by_name"] == lead.full_name
    assert [item["id"] for item in data["items"]] == [
        "zone-s",
        "wp-1",
        "wp-p1_1",
        "wall-1",
        "note-1",
    ]
    assert data["items"][1]["payload"] == {"workplace_id": table.id}
    journal = (
        await db.execute(
            select(AdminActionLog.description).where(AdminActionLog.admin_name == lead.full_name)
        )
    ).scalar_one()
    assert journal == (
        f"Зберіг схему залу: версія {version + 1}, елементів 5, столів 1, заготовок 1"
    )
    assert signals == ["production/hall"]


async def test_a_save_over_an_older_version_is_refused_and_names_who_saved(
    client, db, make_worker, auth_cookie
):
    first = await make_worker("shift_lead")
    second = await make_worker("shift_lead")
    version = await hall_version(db)

    await client.put(API, json={"version": version, "items": [ZONE]}, headers=auth_cookie(first))
    late = await client.put(
        API, json={"version": version, "items": [NOTE]}, headers=auth_cookie(second)
    )

    assert late.status_code == 409, late.text
    body = late.json()
    assert body["code"] == "stale_version"
    assert body["detail"].startswith(f"Схему вже зберіг {first.full_name} о ")
    assert f"(версія {version + 1}). Ваші зміни не записано" in body["detail"]
    stored = (await client.get(API, headers=auth_cookie(second))).json()["data"]
    assert [item["id"] for item in stored["items"]] == ["zone-s"]


async def test_unknown_payload_keys_are_dropped(client, db, make_worker, auth_cookie):
    lead = await make_worker("shift_lead")
    noisy = copy.deepcopy(ZONE)
    noisy["payload"]["colour"] = "red"
    noisy["extra"] = True

    resp = await client.put(
        API, json={"version": await hall_version(db), "items": [noisy]}, headers=auth_cookie(lead)
    )

    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["items"] == [ZONE]


async def test_the_floor_plan_kinds_keep_their_payload(client, db, make_worker, auth_cookie):
    """«Я-3»: rooms, windows and fixtures; a wall's material, a door's swing."""
    lead = await make_worker("shift_lead")
    wall = copy.deepcopy(WALL)
    wall["payload"] = {"material": "glass", "thickness": "thin", "colour": "red"}
    items = [ROOM, DOOR, WINDOW, FIXTURE, wall]

    resp = await client.put(
        API, json={"version": await hall_version(db), "items": items}, headers=auth_cookie(lead)
    )

    assert resp.status_code == 200, resp.text
    saved = {item["id"]: item for item in resp.json()["data"]["items"]}
    assert saved["room-1"] == ROOM
    assert saved["door-1"] == DOOR
    assert saved["window-1"] == WINDOW
    assert saved["fixture-1"] == FIXTURE
    assert saved["wall-1"]["payload"] == {"label": None, "material": "glass", "thickness": "thin"}


async def test_items_drawn_before_the_floor_plan_read_as_the_defaults(
    client, db, make_worker, auth_cookie
):
    """A zone, a wall and a door of 26.09 have none of the new keys."""
    lead = await make_worker("shift_lead")
    zone = copy.deepcopy(ZONE)
    del zone["payload"]["color"]
    door = {**DOOR, "payload": {}}
    room = {**ROOM, "payload": {}}

    resp = await client.put(
        API,
        json={"version": await hall_version(db), "items": [zone, WALL, door, room]},
        headers=auth_cookie(lead),
    )

    assert resp.status_code == 200, resp.text
    saved = {item["id"]: item["payload"] for item in resp.json()["data"]["items"]}
    assert saved["zone-s"]["color"] == "graphite"
    assert saved["wall-1"] == {"label": None, "material": "concrete", "thickness": "thick"}
    assert saved["door-1"] == {"label": None, "swing": "left"}
    assert saved["room-1"] == {"label": None, "material": "concrete", "thickness": "thick"}


def bad(field: str, value, item: dict | None = None) -> dict:
    broken = copy.deepcopy(item or ZONE)
    if field.startswith("payload."):
        broken["payload"][field.split(".", 1)[1]] = value
    elif value is None:
        broken.pop(field)
    else:
        broken[field] = value
    return broken


@pytest.mark.parametrize(
    ("item", "why"),
    [
        (bad("id", None), "ідентифікатор — до 40 латинських літер, цифр, «_» чи «-»"),
        (bad("id", "a b"), "ідентифікатор — до 40 латинських літер, цифр, «_» чи «-»"),
        (bad("kind", "sofa"), "невідомий вид «sofa»"),
        (bad("x", 1.5), "«x» має бути цілим числом"),
        (bad("y", True), "«y» має бути цілим числом"),
        (bad("w", 0), "«w» поза межами 1…20000"),
        (bad("h", -40), "«h» поза межами 1…20000"),
        (bad("x", 100_001), "«x» поза межами -100000…100000"),
        (bad("h", 0, WALL), "лінія без довжини"),
        (bad("payload.label", ""), "немає «label»"),
        (bad("payload.label", "Д" * 61), "«label» довший за 60 символів"),
        (bad("payload.letter", "S"), "літера ділянки — від однієї до трьох малих латинських літер"),
        (
            bad("payload.workplace_id", 7, PLANNED),
            "стіл має або посилатися на стіл із бази, або мати код заготовки",
        ),
        (
            bad("payload.planned_code", None, PLANNED),
            "стіл має або посилатися на стіл із бази, або мати код заготовки",
        ),
        (
            bad("payload.planned_code", "P1-1", PLANNED),
            "код заготовки — латиниця, цифри й підкреслення, до 16 символів",
        ),
        (bad("payload.station_kind", "sewing", PLANNED), "невідомий тип робочого місця"),
        (bad("payload.text", "т" * 301, NOTE), "«text» довший за 300 символів"),
        (bad("payload.color", "red"), "невідомий колір зони «red»"),
        (bad("payload.material", "wood", WALL), "невідомий матеріал стіни «wood»"),
        (bad("payload.thickness", 12, WALL), "невідома товщина стіни «12»"),
        (bad("payload.material", "steel", ROOM), "невідомий матеріал стіни «steel»"),
        (bad("payload.swing", "up", DOOR), "невідомий бік, куди відчиняються двері «up»"),
        (bad("payload.kind", None, FIXTURE), "немає виду обладнання («kind»)"),
        (bad("payload.kind", "robot", FIXTURE), "невідомий вид обладнання «robot»"),
        (bad("payload.label", "Т" * 61, FIXTURE), "«label» довший за 60 символів"),
        (bad("w", 0, ROOM), "«w» поза межами 1…20000"),
        ({**WINDOW, "w": 0, "h": 0}, "лінія без довжини"),
        (bad("payload.posts", "solderer"), "«posts» має бути списком кодів посад"),
        (
            bad("payload.posts", [f"post_{n}" for n in range(21)]),
            "щонайбільше 20 посад на зону",
        ),
    ],
)
async def test_each_item_rule_is_refused_with_its_sentence(
    client, db, make_worker, auth_cookie, item, why
):
    lead = await make_worker("shift_lead")
    version = await hall_version(db)

    resp = await client.put(
        API, json={"version": version, "items": [NOTE, item]}, headers=auth_cookie(lead)
    )

    assert resp.status_code == 422, resp.text
    assert resp.json()["detail"] == f"Елемент №2 схеми має неправильну будову: {why}."
    assert await hall_version(db) == version


async def test_the_drawing_must_be_a_list(client, db, make_worker, auth_cookie):
    lead = await make_worker("shift_lead")

    resp = await client.put(
        API,
        json={"version": await hall_version(db), "items": {"zone": ZONE}},
        headers=auth_cookie(lead),
    )

    assert resp.status_code == 422
    assert resp.json()["detail"] == "Схема має надійти списком елементів."


async def test_two_items_with_one_id_are_refused(client, db, make_worker, auth_cookie):
    lead = await make_worker("shift_lead")
    twin = {**NOTE, "x": 400}

    resp = await client.put(
        API,
        json={"version": await hall_version(db), "items": [NOTE, twin]},
        headers=auth_cookie(lead),
    )

    assert resp.status_code == 422
    assert resp.json()["detail"] == "Два елементи схеми мають однаковий ідентифікатор «note-1»."


async def test_a_table_that_does_not_exist_is_refused(client, db, make_worker, auth_cookie):
    lead = await make_worker("shift_lead")
    ghost = {**table_item(await make_table(db, "s9_2")), "payload": {"workplace_id": 2_000_000}}

    resp = await client.put(
        API, json={"version": await hall_version(db), "items": [ghost]}, headers=auth_cookie(lead)
    )

    assert resp.status_code == 422
    assert resp.json()["detail"] == (
        "Стола №2000000 немає — оновіть сторінку, його могли вимкнути чи змінити."
    )


async def test_a_table_placed_twice_is_refused(client, db, make_worker, auth_cookie):
    lead = await make_worker("shift_lead")
    table = await make_table(db, "s9_3")

    resp = await client.put(
        API,
        json={
            "version": await hall_version(db),
            "items": [table_item(table, "wp-a"), table_item(table, "wp-b")],
        },
        headers=auth_cookie(lead),
    )

    assert resp.status_code == 422
    assert resp.json()["detail"] == "Стіл «Стіл s9_3» стоїть на схемі двічі — залиште одне місце."


async def test_one_planned_code_twice_is_refused(client, db, make_worker, auth_cookie):
    lead = await make_worker("shift_lead")
    twin = {**PLANNED, "id": "wp-other"}

    resp = await client.put(
        API,
        json={"version": await hall_version(db), "items": [PLANNED, twin]},
        headers=auth_cookie(lead),
    )

    assert resp.status_code == 422
    assert resp.json()["detail"] == "Код «p1_1» на схемі двічі — у кожного стола свій код."


async def test_a_planned_code_that_has_since_got_a_row_is_linked_to_it(
    client, db, make_worker, auth_cookie
):
    lead = await make_worker("shift_lead")
    row = await make_table(db, "p1_1")

    resp = await client.put(
        API, json={"version": await hall_version(db), "items": [PLANNED]}, headers=auth_cookie(lead)
    )

    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["items"][0]["payload"] == {"workplace_id": row.id}


async def test_a_planned_code_whose_row_already_stands_on_the_plan_is_refused(
    client, db, make_worker, auth_cookie
):
    lead = await make_worker("shift_lead")
    row = await make_table(db, "p1_1")

    resp = await client.put(
        API,
        json={"version": await hall_version(db), "items": [table_item(row), PLANNED]},
        headers=auth_cookie(lead),
    )

    assert resp.status_code == 422
    assert resp.json()["detail"] == (
        "Код «p1_1» уже має стіл «Стіл p1_1», і він стоїть на схемі — "
        "у заготовки має бути інший код."
    )


# --------------------------------------------------------------------------
# The workbook seed
# --------------------------------------------------------------------------

CODE = re.compile(r"[0-9a-z_]{1,16}")
# The six welders the workbook named on 19.09.2026 keep their benches: the
# lower half of the two rows nearest the assembly output.
NAMED_WELDERS = ("w1_4", "w1_5", "w1_6", "w2_4", "w2_5", "w2_6")


# The codes the 26.09 layout gave, kept by the 17.10 one («Я-5b»): the plant's
# seed links rows by code, so a code once seeded never changes. The two tunnels
# were tables then and are equipment now (`fixture`), their seats the stubs.
RETIRED = {"u1", "u2"}
ADDED = {"u1_l", "u1_r", "u2_l", "u2_r", *(f"u_s{n}" for n in range(1, 7))}


def layout_counts(items: list[dict]) -> dict[str, int]:
    by_kind: dict[str, int] = {}
    for item in items:
        by_kind[item["kind"]] = by_kind.get(item["kind"], 0) + 1
    return by_kind


def test_the_layout_file_is_the_workbook_v2_plan():
    items = canvas_service.load_hall_layout()
    tables = [i for i in items if i["kind"] == "workplace"]
    minted = [t["payload"]["planned_code"] for t in tables if t["payload"].get("mint")]
    stubs = [t for t in tables if not t["payload"].get("mint")]
    codes = [t["payload"]["planned_code"] for t in tables]

    assert len(items) == 140
    assert layout_counts(items) == {
        "room": 2,
        "zone": 7,
        "workplace": 100,
        "feeder": 8,
        "rack": 16,
        "fixture": 7,
    }
    # 32 soldering benches (4 rows of 8) and 24 welding benches (4 rows of 6).
    assert len(minted) == 56
    assert sum(code.startswith("s") for code in minted) == 32
    assert sum(code.startswith("w") for code in minted) == 24
    assert set(NAMED_WELDERS) <= set(minted)
    assert len(stubs) >= 36
    assert len(set(codes)) == len(codes)
    assert all(CODE.fullmatch(code) for code in codes)
    assert len({item["id"] for item in items}) == len(items)
    assert {i["payload"]["letter"] for i in items if i["kind"] == "zone"} == {
        "s",
        "w",
        "a",
        "b",
        "l",
        "u",
        "p",
    }


def test_the_refreshed_layout_keeps_every_earlier_code():
    """92 codes of 26.09 less the two tunnels, plus the tunnels' and racks' seats."""
    codes = {
        i["payload"]["planned_code"]
        for i in canvas_service.load_hall_layout()
        if i["kind"] == "workplace"
    }
    earlier = (
        {f"s{r}_{p}" for r in range(1, 5) for p in range(1, 9)}
        | {f"w{r}_{p}" for r in range(1, 5) for p in range(1, 7)}
        | {f"a1_{p}" for p in range(1, 9)}
        | {f"a2_{p}" for p in range(1, 5)}
        | {"a3_1", "a3_2"}
        | {f"b1_{n}" for n in range(1, 5)}
        | {f"l1_{n}" for n in range(1, 5)}
        | {f"p{r}_{p}" for r in range(1, 4) for p in range(1, 5)}
        | RETIRED
    )
    assert len(earlier) == 92
    assert codes == (earlier - RETIRED) | ADDED


def test_the_layout_paints_every_zone_and_draws_two_rooms():
    items = canvas_service.load_hall_layout()
    colors = {i["payload"]["label"]: i["payload"]["color"] for i in items if i["kind"] == "zone"}
    assert colors == {
        "Пайка": "amber",
        "Зварка": "sky",
        "Збирання (холдери)": "green",
        "Балансир": "sand",
        "Стрічка": "lavender",
        "Тунель": "graphite",
        "Упаковка": "coral",
    }
    rooms = [i for i in items if i["kind"] == "room"]
    assert [r["payload"]["material"] for r in rooms] == ["concrete", "concrete"]
    left, right = sorted(rooms, key=lambda r: r["x"])
    # Side by side with a six-cell corridor between.
    assert right["x"] - (left["x"] + left["w"]) == 6 * 40
    for item in items:
        if item["kind"] == "room":
            continue
        room = left if item["x"] < right["x"] else right
        assert room["x"] <= item["x"] and item["x"] + item["w"] <= room["x"] + room["w"]
        assert room["y"] <= item["y"] and item["y"] + item["h"] <= room["y"] + room["h"]
    fixtures = {i["id"]: i["payload"] for i in items if i["kind"] == "fixture"}
    assert fixtures["fixture-u1"] == {"kind": "tunnel", "label": "Тунель 1"}
    assert fixtures["fixture-b"] == {"kind": "belt", "label": "Балансир"}
    assert fixtures["fixture-l"] == {"kind": "belt", "label": "Стрічка"}
    assert sum(p == {"kind": "other"} for p in fixtures.values()) == 3
    tables = [i for i in items if i["kind"] == "workplace"]
    assert {(t["w"], t["h"]) for t in tables} == {(80, 40)}
    stubs = {t["payload"]["planned_code"]: t["payload"]["label_uk"] for t in tables}
    assert stubs["u1_l"] == "Тунель 1, ліворуч"
    assert stubs["u2_r"] == "Тунель 2, праворуч"
    assert stubs["u_s1"] == "Стелаж, місце 1"


def test_the_layout_tables_never_overlap():
    boxes = [
        i
        for i in canvas_service.load_hall_layout()
        if i["kind"] in ("workplace", "feeder", "rack", "fixture")
    ]
    for n, a in enumerate(boxes):
        for b in boxes[n + 1 :]:
            apart = (
                a["x"] + a["w"] <= b["x"]
                or b["x"] + b["w"] <= a["x"]
                or a["y"] + a["h"] <= b["y"]
                or b["y"] + b["h"] <= a["y"]
            )
            assert apart, (a["id"], b["id"])


def test_every_layout_item_keeps_the_item_rules():
    for n, item in enumerate(canvas_service.load_hall_layout(), start=1):
        clean = canvas_service._item(n, item)
        assert clean["id"] == item["id"]


async def test_the_seed_fills_an_empty_hall_and_mints_the_benches_switched_off(
    client, db, make_worker, auth_cookie, signals
):
    lead = await make_worker("shift_lead")
    before = set((await db.execute(select(Workplace.code))).scalars())
    version = await hall_version(db)

    resp = await client.post(f"{API}/seed", headers=auth_cookie(lead))

    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["version"] == version + 1
    assert len(data["items"]) == 140
    seeded = data["seeded"]
    assert seeded["created"] + seeded["linked"] == 56
    assert seeded["tables"] == 56
    assert seeded["planned"] == 44
    rows = {
        row.code: row
        for row in (
            await db.execute(select(Workplace).where(Workplace.code.not_in(before)))
        ).scalars()
    }
    assert len(rows) == seeded["created"]
    assert all(not row.is_active for row in rows.values())
    assert {row.station_kind for row in rows.values()} <= {"soldering", "welding"}
    if "w1_4" in rows:
        assert rows["w1_4"].label_uk == "Зварка 1_4"
    assert not any("mint" in item["payload"] for item in data["items"])
    assert signals == ["production/workplaces"]


async def test_the_seed_links_a_bench_that_already_has_a_row_and_leaves_it_alone(
    client, db, make_worker, auth_cookie
):
    lead = await make_worker("shift_lead")
    existing = (
        await db.execute(select(Workplace).where(Workplace.code == "s1_1"))
    ).scalar_one_or_none() or await make_table(db, "s1_1", active=True)
    label = existing.label_uk
    active = existing.is_active

    resp = await client.post(f"{API}/seed", headers=auth_cookie(lead))

    assert resp.status_code == 200, resp.text
    items = resp.json()["data"]["items"]
    placed = next(item for item in items if item["id"] == "wp-s1_1")
    assert placed["payload"] == {"workplace_id": existing.id}
    await db.refresh(existing)
    assert (existing.label_uk, existing.is_active) == (label, active)


async def test_the_seed_refuses_a_plan_that_is_not_empty(client, db, make_worker, auth_cookie):
    lead = await make_worker("shift_lead")
    await client.put(
        API, json={"version": await hall_version(db), "items": [ZONE]}, headers=auth_cookie(lead)
    )
    version = await hall_version(db)

    resp = await client.post(f"{API}/seed", headers=auth_cookie(lead))

    assert resp.status_code == 409
    assert resp.json()["detail"] == (
        "Схема залу вже не порожня: 1 елемент. З книги залу її заповнюють лише порожньою."
    )
    assert await hall_version(db) == version


async def test_the_seed_replaces_a_drawing_on_request_naming_the_version(
    client, db, make_worker, auth_cookie
):
    """«Перезаповнити зі схеми заводу» («Я-2»): the workbook's whole, nothing merged."""
    lead = await make_worker("shift_lead")
    await client.put(
        API, json={"version": await hall_version(db), "items": [NOTE]}, headers=auth_cookie(lead)
    )
    version = await hall_version(db)

    stale = await client.post(
        f"{API}/seed", json={"replace": True, "version": version - 1}, headers=auth_cookie(lead)
    )
    assert stale.status_code == 409
    assert stale.json()["code"] == "stale_version"

    resp = await client.post(
        f"{API}/seed", json={"replace": True, "version": version}, headers=auth_cookie(lead)
    )

    assert resp.status_code == 200, resp.text
    items = resp.json()["data"]["items"]
    assert len(items) == 140
    assert "note-1" not in {item["id"] for item in items}
    journal = (
        await db.execute(
            select(AdminActionLog.description).where(AdminActionLog.admin_name == lead.full_name)
        )
    ).scalars()
    assert any(line.startswith("Перезаповнив схему залу з книги залу") for line in journal)


async def test_a_zone_keeps_its_default_posts_once_each(client, db, make_worker, auth_cookie):
    """«Я-4»: «Посади за замовчуванням», codes of the directory, trimmed and once each."""
    lead = await make_worker("shift_lead")
    zone = copy.deepcopy(ZONE)
    zone["payload"]["posts"] = ["solderer", " solderer ", "welder"]

    resp = await client.put(
        API, json={"version": await hall_version(db), "items": [zone]}, headers=auth_cookie(lead)
    )

    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["items"][0]["payload"]["posts"] == ["solderer", "welder"]


async def test_a_zone_post_outside_the_directory_is_refused(client, db, make_worker, auth_cookie):
    lead = await make_worker("shift_lead")
    zone = copy.deepcopy(ZONE)
    zone["payload"]["posts"] = ["solderer", "astronaut"]
    version = await hall_version(db)

    resp = await client.put(
        API, json={"version": version, "items": [zone]}, headers=auth_cookie(lead)
    )

    assert resp.status_code == 422, resp.text
    assert resp.json()["detail"] == (
        "Посади «astronaut» немає в довіднику — оберіть посаду зі списку."
    )
    assert await hall_version(db) == version


async def test_a_refill_over_a_seeded_scheme_links_every_row_and_duplicates_none(
    client, db, make_worker, auth_cookie
):
    """«Я-5b»: the refill replaces the drawing and links the rows the first seed made."""
    lead = await make_worker("shift_lead")
    first = await client.post(f"{API}/seed", headers=auth_cookie(lead))
    assert first.status_code == 200, first.text
    # A stub made real between the two seeds: the refill links it by its code.
    made = await make_table(db, "p1_1")
    await db.commit()
    rows_before = (await db.execute(select(Workplace.code))).scalars().all()

    again = await client.post(
        f"{API}/seed",
        json={"replace": True, "version": await hall_version(db)},
        headers=auth_cookie(lead),
    )

    assert again.status_code == 200, again.text
    data = again.json()["data"]
    assert data["seeded"]["created"] == 0
    assert data["seeded"]["linked"] == 56
    rows_after = (await db.execute(select(Workplace.code))).scalars().all()
    assert sorted(rows_after) == sorted(rows_before)
    assert len(set(rows_after)) == len(rows_after)
    items = {item["id"]: item for item in data["items"]}
    assert items["wp-p1_1"]["payload"] == {"workplace_id": made.id}
    linked = [i["payload"]["workplace_id"] for i in data["items"] if "workplace_id" in i["payload"]]
    assert len(linked) == len(set(linked)) == 57


async def test_a_zone_takes_exactly_twenty_posts(client, db, make_worker, auth_cookie):
    """«Я-4»: the cap is 20 -- the twenty-first is refused (above), twenty are kept."""
    from database.models import Specialization

    lead = await make_worker("shift_lead")
    codes = [f"ya_post_{n:02d}" for n in range(20)]
    for code in codes:
        db.add(Specialization(code=code, label_uk=f"Посада {code}"))
    await db.flush()
    zone = copy.deepcopy(ZONE)
    zone["payload"]["posts"] = codes

    resp = await client.put(
        API, json={"version": await hall_version(db), "items": [zone]}, headers=auth_cookie(lead)
    )

    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["items"][0]["payload"]["posts"] == codes


# --------------------------------------------------------------------------
# «Створити всі заготовки» («Я-7», 24.10.2026)
# --------------------------------------------------------------------------


def paper(code: str, label: str | None, kind: str | None, x: int = 40) -> dict:
    return {
        "id": f"wp-{code}",
        "kind": "workplace",
        "x": x,
        "y": 40,
        "w": 80,
        "h": 40,
        "z": 2,
        "payload": {"planned_code": code, "label_uk": label, "station_kind": kind},
    }


PAPER = [
    paper("ya7_a1", "Збирання 1", "assembly", 40),
    paper("ya7_p1", "Пакування 1", None, 200),
    paper("ya7_r1", None, None, 360),
]


async def drawn(client, db, lead, auth_cookie, items: list[dict]) -> int:
    resp = await client.put(
        API, json={"version": await hall_version(db), "items": items}, headers=auth_cookie(lead)
    )
    assert resp.status_code == 200, resp.text
    return int(resp.json()["data"]["version"])


async def test_mint_turns_every_paper_table_into_a_row_switched_off(
    client, db, make_worker, auth_cookie, signals
):
    lead = await make_worker("shift_lead")
    version = await drawn(client, db, lead, auth_cookie, [ZONE, *PAPER])

    resp = await client.post(
        f"{API}/mint-paper", json={"version": version}, headers=auth_cookie(lead)
    )

    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["version"] == version + 1
    assert data["minted"] == {"created": 3, "linked": 0, "skipped": []}
    rows = {
        row.code: row
        for row in (
            await db.execute(select(Workplace).where(Workplace.code.like("ya7_%")))
        ).scalars()
    }
    assert set(rows) == {"ya7_a1", "ya7_p1", "ya7_r1"}
    assert not any(row.is_active for row in rows.values())
    assert rows["ya7_a1"].station_kind == "assembly"
    assert rows["ya7_p1"].station_kind is None
    assert rows["ya7_p1"].label_uk == "Пакування 1"
    # A paper table without a name takes its code, as «Створити стіл» does.
    assert rows["ya7_r1"].label_uk == "ya7_r1"
    items = {item["id"]: item for item in data["items"]}
    for code, row in rows.items():
        assert items[f"wp-{code}"]["payload"] == {"workplace_id": row.id}
    assert items["zone-s"] == ZONE
    journal = (
        (
            await db.execute(
                select(AdminActionLog.description).where(
                    AdminActionLog.admin_name == lead.full_name,
                    AdminActionLog.description.like("Створив столи із заготовок%"),
                )
            )
        )
        .scalars()
        .all()
    )
    assert journal == [
        "Створив столи із заготовок схеми залу: "
        "створено вимкнених столів 3, прив'язано наявних 0, пропущено 0"
    ]
    assert "production/workplaces" in signals


async def test_mint_links_a_code_that_already_has_a_row_and_leaves_it_alone(
    client, db, make_worker, auth_cookie
):
    lead = await make_worker("shift_lead")
    version = await drawn(client, db, lead, auth_cookie, PAPER)
    # Created on «Столи» while the scheme stood open: on, with its own name and stage.
    existing = await make_table(db, "ya7_p1", active=True)

    resp = await client.post(
        f"{API}/mint-paper", json={"version": version}, headers=auth_cookie(lead)
    )

    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["minted"] == {"created": 2, "linked": 1, "skipped": []}
    items = {item["id"]: item for item in data["items"]}
    assert items["wp-ya7_p1"]["payload"] == {"workplace_id": existing.id}
    await db.refresh(existing)
    assert (existing.is_active, existing.label_uk, existing.station_kind) == (
        True,
        "Стіл ya7_p1",
        "soldering",
    )
    codes = (
        (await db.execute(select(Workplace.code).where(Workplace.code == "ya7_p1"))).scalars().all()
    )
    assert codes == ["ya7_p1"]


async def test_mint_over_an_older_version_is_refused_and_creates_nothing(
    client, db, make_worker, auth_cookie
):
    lead = await make_worker("shift_lead")
    version = await drawn(client, db, lead, auth_cookie, PAPER)

    resp = await client.post(
        f"{API}/mint-paper", json={"version": version - 1}, headers=auth_cookie(lead)
    )

    assert resp.status_code == 409
    assert resp.json()["code"] == "stale_version"
    assert resp.json()["detail"].startswith("Схему вже зберіг")
    assert await hall_version(db) == version
    left = (await db.execute(select(Workplace.code).where(Workplace.code.like("ya7_%")))).all()
    assert left == []


async def test_mint_with_nothing_on_paper_writes_nothing(client, db, make_worker, auth_cookie):
    lead = await make_worker("shift_lead")
    version = await drawn(client, db, lead, auth_cookie, [ZONE, NOTE])

    resp = await client.post(
        f"{API}/mint-paper", json={"version": version}, headers=auth_cookie(lead)
    )

    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["version"] == version
    assert data["minted"] == {"created": 0, "linked": 0, "skipped": []}
    assert await hall_version(db) == version


async def test_mint_re_keys_a_plan_card_standing_on_a_paper_table(
    client, db, make_worker, auth_cookie
):
    """Review D3, the third path: a typical-plan card on a stub follows it to its new row."""
    lead = await make_worker("shift_lead")
    version = await drawn(client, db, lead, auth_cookie, PAPER)
    card = {
        "id": "wp-1",
        "kind": "workplace",
        "x": 1000,
        "y": 1000,
        "w": 200,
        "h": 200,
        "z": 0,
        "payload": {"planned_code": "ya7_a1", "people": [], "posts": [], "note": None},
    }
    plan = (
        await db.execute(select(CanvasDocument).where(CanvasDocument.doc_key == "personnel"))
    ).scalar_one_or_none()
    if plan is None:
        plan = CanvasDocument(
            doc_key="personnel", items=[card], version=1, updated_at=canvas_service.now_kyiv()
        )
        db.add(plan)
    else:
        plan.items = [card]
        plan.version += 1
    await db.flush()
    plan_version = plan.version

    resp = await client.post(
        f"{API}/mint-paper", json={"version": version}, headers=auth_cookie(lead)
    )

    assert resp.status_code == 200, resp.text
    row = (await db.execute(select(Workplace).where(Workplace.code == "ya7_a1"))).scalar_one()
    plan = (
        await db.execute(
            select(CanvasDocument)
            .where(CanvasDocument.doc_key == "personnel")
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    (moved,) = plan.items
    assert moved["payload"]["workplace_id"] == row.id
    assert "planned_code" not in moved["payload"]
    assert plan.version == plan_version + 1
