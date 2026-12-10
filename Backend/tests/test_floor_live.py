"""The order partner reads the floor («ЗВ-4», P-127 part 2).

Pinned here: the answer's keys, listed literally at every level, so a new key
is a reviewed diff (the response model is the allowlist, the service builds
each key by name); the two questions at the door -- the right and an outside
partner's bundle -- including an insider whose right was written past the
service, on his card or on his bundle; the stealth mask; the counts and the
article per table; «на зміні» from the statements handed in; the shelf with
what each order lacks; and the three refusals that keep `view_floor` on an
external bundle only.
"""

import json
import uuid
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
import pytest_asyncio
from sqlalchemy import text
from stock_helpers import shelve

from core.errors import ValidationError
from core.permissions import Permission
from core.role_registry import EXTERNAL_ONLY_REFUSAL, refresh_roles
from core.security import permissions_for
from core.serials import mint_serial
from core.stealth import sees_hidden
from core.timeutils import now_kyiv
from database.models import (
    Attendance,
    BatteryConfig,
    BatterySpec,
    BatteryUnit,
    Material,
    ProductionOrder,
    ProductionOrderItem,
    StageEvent,
    Workplace,
    WorkplaceBinding,
)
from services import floor_live
from services.admin_rights import permission_catalog, set_worker_permission
from services.role_service import create_role, update_role

pytestmark = [pytest.mark.asyncio, pytest.mark.db]

LIVE = "/api/v1/floor/live"


@pytest_asyncio.fixture
async def bundle(db) -> str:
    """The partner's bundle as the migration left it, live in the registry."""
    code = (
        await db.execute(
            text("SELECT default_role_code FROM specializations WHERE code = 'order_manager'")
        )
    ).scalar_one()
    await refresh_roles(db)
    return code


async def tick(db, role_code: str, permission: str = "view_floor") -> None:
    """A `role_permissions` row written straight into the table, past the service."""
    await db.execute(
        text("INSERT INTO role_permissions (role_code, permission_code) VALUES (:r, :p)"),
        {"r": role_code, "p": permission},
    )
    await refresh_roles(db)


async def a_partner(make_worker, bundle: str, name: str = "Партнер Із Дніпра"):
    return await make_worker(
        bundle,
        full_name=name,
        specialization="order_manager",
        tg_chat_id="1000000",
        first_password_open_until=now_kyiv() + timedelta(hours=1),
    )


@pytest_asyncio.fixture
async def partner(db, make_worker, bundle):
    await tick(db, bundle)
    return await a_partner(make_worker, bundle)


async def a_table(db, kind: str = "soldering") -> Workplace:
    table = Workplace(
        code=f"zv_{uuid.uuid4().hex[:8]}",
        station_kind=kind,
        label_uk=f"Стіл {uuid.uuid4().hex[:4]}",
        is_active=True,
    )
    db.add(table)
    await db.flush()
    return table


async def a_card(db, name: str | None = None) -> BatteryConfig:
    card = BatteryConfig(name=name or f"PRO-ZV-{uuid.uuid4().hex[:6]}", norm=1)
    db.add(card)
    await db.flush()
    return card


async def a_scan(db, card, table, stage: str, at=None) -> None:
    n = (await db.execute(text("SELECT nextval('battery_unit_serial_seq')"))).scalar_one()
    unit = BatteryUnit(
        serial=mint_serial(int(n)),
        battery_id=card.id,
        current_stage={"reprint": "printed", "tested_ok": "ready"}.get(stage, stage),
        rework_pass=1,
    )
    db.add(unit)
    await db.flush()
    db.add(
        StageEvent(
            unit_id=unit.id,
            stage=stage,
            pass_no=1,
            workplace_id=table.id,
            scanned_at=at or now_kyiv(),
            source="station",
        )
    )
    await db.flush()


# ---------------------------------------------------------------------------
# The allowlist
# ---------------------------------------------------------------------------


async def test_the_answer_carries_exactly_these_keys(db, client, auth_cookie, partner):
    table = await a_table(db)
    await a_scan(db, await a_card(db), table, "soldered")

    res = await client.get(LIVE, headers=auth_cookie(partner))
    assert res.status_code == 200, res.text
    body = res.json()

    assert set(body) == {"as_of", "hall", "today", "shelf"}
    assert set(body["hall"]) == {"items", "tables"}
    row = next(t for t in body["hall"]["tables"] if t["code"] == table.code)
    assert set(row) == {
        "id",
        "code",
        "label_uk",
        "station_kind",
        "is_active",
        "person",
        "article",
        "made",
        "made_word",
    }
    for item in body["hall"]["items"]:
        assert set(item) == {"id", "kind", "x", "y", "w", "h", "z", "payload"}
        assert set(item["payload"]) == {
            "label",
            "letter",
            "workplace_id",
            "planned_code",
            "label_uk",
            "station_kind",
            "color",
            "material",
            "thickness",
            "swing",
            "kind",
        }
    assert set(body["today"]) == {"on_shift", "people", "foremen", "submitted"}
    assert set(body["shelf"]) == {"materials", "orders"}


async def test_the_service_builds_no_key_beyond_the_model(db, partner):
    """The service is an allowlist too: the model would drop an extra key
    silently, and a silent drop is not a review."""
    table = await a_table(db)
    await a_scan(db, await a_card(db), table, "soldered")
    db.add(Material(name=f"Нікель-{uuid.uuid4().hex[:4]}", unit="м", current_stock=Decimal("12")))
    await db.flush()

    answer = await floor_live.floor_live(db)
    assert set(answer) == {"as_of", "hall", "today", "shelf"}
    for row in answer["hall"]["tables"]:
        assert set(row) == {
            "id",
            "code",
            "label_uk",
            "station_kind",
            "is_active",
            "person",
            "article",
            "made",
            "made_word",
        }
    for item in answer["hall"]["items"]:
        assert set(item) == {"id", "kind", "x", "y", "w", "h", "z", "payload"}
        assert "posts" not in item["payload"]
    assert set(answer["today"]) == {"on_shift", "people", "foremen", "submitted"}
    for foreman in answer["today"]["foremen"]:
        assert set(foreman) == {"name", "state", "word"}
    for material in answer["shelf"]["materials"]:
        assert set(material) == {"name", "unit", "quantity", "short"}


# ---------------------------------------------------------------------------
# The door
# ---------------------------------------------------------------------------


async def test_a_partner_without_the_right_is_refused(client, auth_cookie, make_worker, bundle):
    partner = await a_partner(make_worker, bundle)
    assert Permission.VIEW_FLOOR not in permissions_for(partner)

    res = await client.get(LIVE, headers=auth_cookie(partner))
    assert res.status_code == 403


async def test_an_insider_with_a_granted_row_written_past_the_service_is_refused(
    client, auth_cookie, make_worker
):
    director = await make_worker(
        "super_admin",
        granted_permissions=[Permission.VIEW_FLOOR.value],
    )
    assert Permission.VIEW_FLOOR not in permissions_for(director)

    res = await client.get(LIVE, headers=auth_cookie(director))
    assert res.status_code == 403


async def test_a_staff_bundle_row_written_past_the_service_opens_nothing(
    db, client, auth_cookie, make_worker
):
    await tick(db, "sub_admin")
    foreman = await make_worker("sub_admin")
    assert Permission.VIEW_FLOOR not in permissions_for(foreman)

    res = await client.get(LIVE, headers=auth_cookie(foreman))
    assert res.status_code == 403


async def test_the_programmer_and_the_director_never_hold_it(make_worker):
    for role in ("programmer", "super_admin", "shift_lead"):
        assert Permission.VIEW_FLOOR not in permissions_for(await make_worker(role))


# ---------------------------------------------------------------------------
# What he reads
# ---------------------------------------------------------------------------


async def test_a_table_reads_its_sitter_article_and_count_today(db, make_worker, partner):
    table = await a_table(db, "soldering")
    card = await a_card(db)
    sitter = await make_worker("worker", full_name="Коваль Петро")
    db.add(WorkplaceBinding(workplace_id=table.id, worker_id=sitter.id))
    yesterday = now_kyiv() - timedelta(days=1)
    await a_scan(db, card, table, "soldered", at=yesterday)
    await a_scan(db, card, table, "soldered")
    await a_scan(db, card, table, "soldered")
    await a_scan(db, card, table, "reprint")
    await a_scan(db, card, table, "welded")

    answer = await floor_live.floor_live(db)
    row = next(t for t in answer["hall"]["tables"] if t["code"] == table.code)
    assert row["person"] == "Коваль Петро"
    assert row["made"] == 2
    assert row["made_word"] == "спаяно"
    assert row["article"] == card.name


async def test_a_hidden_sitter_and_a_hidden_name_on_a_statement_read_hidden(
    db, make_worker, make_shift, partner
):
    table = await a_table(db)
    hidden = await make_worker("worker", full_name="Сховано Іван", is_hidden=True)
    db.add(WorkplaceBinding(workplace_id=table.id, worker_id=hidden.id))
    foreman = await make_worker("sub_admin")
    shift = await make_shift(foreman, status="closed")
    db.add(Attendance(shift_id=shift.id, worker_id=hidden.id, is_present=True, hours=9))
    await db.flush()

    answer = await floor_live.floor_live(db)
    row = next(t for t in answer["hall"]["tables"] if t["code"] == table.code)
    assert row["person"] == "приховано"
    assert "приховано" in answer["today"]["people"]
    assert "Сховано Іван" not in str(answer)


async def test_an_archived_person_is_masked_on_the_hall_and_on_shift_alike(
    db, make_worker, make_shift, partner
):
    """«ЗВ-4» S2: one mask for both parts, and no archived name anywhere.

    The hall masks an archived sitter. «На зміні» never reaches the mask for
    him: both director boards it reads leave an archived person out («Р-8»,
    owner 20.09.2026 -- the archive is a fact about employment), so he is
    neither named nor counted there."""
    table = await a_table(db)
    gone = await make_worker("worker", full_name="Звільнений Тарас", archived_at=now_kyiv())
    db.add(WorkplaceBinding(workplace_id=table.id, worker_id=gone.id))
    shift = await make_shift(await make_worker("sub_admin"), status="closed")
    db.add(Attendance(shift_id=shift.id, worker_id=gone.id, is_present=True, hours=9))
    await db.flush()

    answer = await floor_live.floor_live(db)
    row = next(t for t in answer["hall"]["tables"] if t["code"] == table.code)
    assert row["person"] == "приховано"
    assert answer["today"]["people"] == []
    assert answer["today"]["on_shift"] == 0
    assert "Звільнений Тарас" not in str(answer)


async def test_the_plan_carries_zone_names_but_no_free_hall_text(db, partner):
    """«ЗВ-4» S2: a zone's name is the one typed word the partner reads. A
    caption is left out whole, no item carries a `text` key, and the label
    typed on a door or a rack stays home; a table is named by its row."""
    table = await a_table(db)
    items = [
        {
            "id": "zv4-zone",
            "kind": "zone",
            "x": 0,
            "y": 0,
            "w": 800,
            "h": 400,
            "z": 0,
            "payload": {"label": "Пайка", "letter": "p", "posts": ["solderer"], "color": "blue"},
        },
        {
            "id": "zv4-note",
            "kind": "text",
            "x": 10,
            "y": 10,
            "w": 200,
            "h": 40,
            "z": 1,
            "payload": {"text": "Петренко сьогодні на лікарняному"},
        },
        {
            "id": "zv4-door",
            "kind": "door",
            "x": 0,
            "y": 390,
            "w": 80,
            "h": 10,
            "z": 1,
            "payload": {"label": "Склад Ковальчука", "swing": "left"},
        },
        {
            "id": "zv4-table",
            "kind": "workplace",
            "x": 100,
            "y": 100,
            "w": 120,
            "h": 60,
            "z": 2,
            "payload": {"workplace_id": table.id},
        },
    ]
    await db.execute(
        text(
            "INSERT INTO canvas_documents (doc_key, items) VALUES ('hall', CAST(:items AS jsonb)) "
            "ON CONFLICT (doc_key) DO UPDATE SET items = EXCLUDED.items"
        ),
        {"items": json.dumps(items, ensure_ascii=False)},
    )
    await db.flush()

    hall = (await floor_live.floor_live(db))["hall"]
    by_id = {item["id"]: item for item in hall["items"]}
    assert set(by_id) == {"zv4-zone", "zv4-door", "zv4-table"}
    assert by_id["zv4-zone"]["payload"]["label"] == "Пайка"
    assert "posts" not in by_id["zv4-zone"]["payload"]
    assert "label" not in by_id["zv4-door"]["payload"]
    assert all("text" not in item["payload"] for item in hall["items"])
    assert "Петренко" not in str(hall)
    assert "Ковальчука" not in str(hall)
    row = next(t for t in hall["tables"] if t["code"] == table.code)
    assert row["label_uk"] == table.label_uk


async def test_a_partner_bundle_raised_to_rank_six_still_reads_hidden(
    db, client, auth_cookie, make_worker, make_shift, bundle
):
    """S1: the mask never follows the reader's rank. `sees_hidden` is rank 5
    and up, so a partner's bundle a programmer raised to rank 6 would read
    hidden names if the answer were masked through the caller."""
    await db.execute(text("UPDATE roles SET rank = 6 WHERE code = :c"), {"c": bundle})
    await tick(db, bundle)
    partner = await a_partner(make_worker, bundle, name="Партнер Із Рангом")
    assert Permission.VIEW_FLOOR in permissions_for(partner)
    # The case is real: through the caller this reader would see hidden names.
    assert sees_hidden(partner)

    table = await a_table(db)
    hidden = await make_worker("worker", full_name="Сховано Степан", is_hidden=True)
    db.add(WorkplaceBinding(workplace_id=table.id, worker_id=hidden.id))
    shift = await make_shift(await make_worker("sub_admin"), status="closed")
    db.add(Attendance(shift_id=shift.id, worker_id=hidden.id, is_present=True, hours=9))
    await db.flush()

    res = await client.get(LIVE, headers=auth_cookie(partner))
    assert res.status_code == 200, res.text
    body = res.json()
    row = next(t for t in body["hall"]["tables"] if t["code"] == table.code)
    assert row["person"] == "приховано"
    assert "приховано" in body["today"]["people"]
    assert "Сховано Степан" not in res.text


async def test_on_shift_is_the_handed_in_statements_in_house_order(
    db, make_worker, make_shift, partner
):
    closed_by = await make_worker("sub_admin", full_name="Бригадир Андрій")
    drafting = await make_worker("sub_admin", full_name="Бригадир Борис")
    shift = await make_shift(closed_by, status="closed")
    draft = await make_shift(drafting, status="draft")
    yevhen = await make_worker("worker", full_name="Яременко Євген", specialization="solderer")
    ivan = await make_worker("worker", full_name="Іваненко Іван", specialization="solderer")
    away = await make_worker("worker", full_name="Відсутній Олег", specialization="solderer")
    in_draft = await make_worker("worker", full_name="Чернетка Марко", specialization="solderer")
    db.add(Attendance(shift_id=shift.id, worker_id=yevhen.id, is_present=True, hours=9))
    db.add(Attendance(shift_id=shift.id, worker_id=ivan.id, is_present=True, hours=9))
    db.add(Attendance(shift_id=shift.id, worker_id=away.id, is_present=False, hours=0))
    db.add(Attendance(shift_id=draft.id, worker_id=in_draft.id, is_present=True, hours=9))
    await db.flush()

    today = (await floor_live.floor_live(db))["today"]
    assert today["people"] == ["Іваненко Іван", "Яременко Євген"]
    assert today["on_shift"] == 2
    words = {f["name"]: f["word"] for f in today["foremen"]}
    assert words["Бригадир Андрій"] == "здав"
    assert words["Бригадир Борис"] == "не здав"


async def test_the_shelf_names_what_each_order_lacks(db, partner):
    nickel = Material(name=f"Нікель-{uuid.uuid4().hex[:4]}", unit="м", current_stock=Decimal("5"))
    db.add(nickel)
    await db.flush()
    await shelve(db, nickel)
    card = await a_card(db)
    db.add(BatterySpec(battery_id=card.id, material_id=nickel.id, quantity_per_unit=Decimal("2")))
    order = ProductionOrder(order_number=f"ORD-ZV{uuid.uuid4().hex[:4]}", status="placed")
    db.add(order)
    await db.flush()
    db.add(ProductionOrderItem(order_id=order.id, battery_id=card.id, quantity=10))
    await db.flush()

    shelf = (await floor_live.floor_live(db))["shelf"]
    material = next(m for m in shelf["materials"] if m["name"] == nickel.name)
    assert material["quantity"] == 5
    assert material["short"] == [{"order_number": order.order_number, "quantity": 15}]
    stock = next(o for o in shelf["orders"] if o["order_number"] == order.order_number)
    assert stock["status"] == "short"
    assert stock["short"] == [{"name": nickel.name, "unit": "м", "quantity": 15}]


# ---------------------------------------------------------------------------
# External bundles only
# ---------------------------------------------------------------------------


def draft(permissions: list[str]) -> SimpleNamespace:
    return SimpleNamespace(
        label=None, rank=None, permissions=permissions, is_management=None, long_session=None
    )


async def test_the_right_is_refused_on_a_staff_bundle(db, make_worker):
    programmer = await make_worker("programmer")
    rights = [Permission.ACCESS_CONTROL_PANEL.value, Permission.VIEW_FLOOR.value]

    with pytest.raises(ValidationError) as refused:
        await update_role(db, "sub_admin", draft(rights), programmer)
    assert str(refused.value.detail) == EXTERNAL_ONLY_REFUSAL

    made = SimpleNamespace(
        code="zv_bundle",
        label="Набір ЗВ",
        rank=1,
        permissions=rights,
        is_management=False,
        long_session=False,
    )
    with pytest.raises(ValidationError) as refused:
        await create_role(db, made, programmer)
    assert str(refused.value.detail) == EXTERNAL_ONLY_REFUSAL


async def test_the_programmer_ticks_it_onto_the_partner_bundle(db, make_worker, bundle):
    programmer = await make_worker("programmer")
    assert Permission.VIEW_FLOOR not in permissions_for(programmer)
    stored = (
        (
            await db.execute(
                text("SELECT permission_code FROM role_permissions WHERE role_code = :c"),
                {"c": bundle},
            )
        )
        .scalars()
        .all()
    )

    await update_role(
        db, bundle, draft([*stored, Permission.VIEW_FLOOR.value]), programmer, allow_post_base=True
    )
    await refresh_roles(db)
    partner = await a_partner(make_worker, bundle)
    assert Permission.VIEW_FLOOR in permissions_for(partner)


async def test_the_right_is_never_a_persons_deviation(db, make_worker, bundle):
    programmer = await make_worker("programmer")
    partner = await a_partner(make_worker, bundle)
    worker = await make_worker("worker")

    for target in (partner, worker):
        with pytest.raises(ValidationError) as refused:
            await set_worker_permission(
                db, target.id, Permission.VIEW_FLOOR.value, True, programmer
            )
        assert str(refused.value.detail) == EXTERNAL_ONLY_REFUSAL


async def test_the_catalog_flags_it_external_only():
    catalog = permission_catalog()
    flagged = {r["code"] for r in catalog["all_permissions"] if r["external_only"]}
    assert flagged == {Permission.VIEW_FLOOR.value}
    assert catalog["external_only_refusal"] == EXTERNAL_ONLY_REFUSAL
