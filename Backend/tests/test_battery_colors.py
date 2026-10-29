"""Battery colours («Ж-8»): the rule, its frontend twin, the schema and the routes.

`fixtures/battery_colors.json` is run here and by `src/lib/batteryColor.ts`,
and one test below asserts the two copies are byte-identical — the pattern of
`battery_articles.json`, for the same reason: two hand-written implementations
of one rule drift unless they both execute one table of cases.

The rest holds what the owner asked for on 29.10.2026: a colour is editable,
deleting a group turns its cards neutral and nothing else, and every payload a
screen draws a battery from carries the colour.
"""

import importlib.util
import json
import uuid
from pathlib import Path

import pytest
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError

from core.battery_colors import FLOOR, MAX_STEPS, STEP, effective_color, shade, text_on
from database.models import (
    AdminActionLog,
    BatteryCell,
    BatteryColorGroup,
    BatteryConfig,
    ProductionSettings,
)
from main import CONSTRAINT_MESSAGES
from services import director_batteries, order_reads, production_reads, production_service

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "battery_colors.json"
DATA = json.loads(FIXTURE.read_text(encoding="utf-8"))
CASES = DATA["cases"]

# Where the frontend keeps its copy. Named, not searched for: a gate that hunted
# for the file would pass the day somebody moved it out of the suite's reach.
MIRROR = "Frontend/src/lib/battery_colors.fixture.json"

BASE = "/api/v1/director/battery-colors"


def _repo_root() -> Path | None:
    for candidate in Path(__file__).resolve().parents:
        if (candidate / "docker-compose.yml").is_file():
            return candidate
    return None


# ---------------------------------------------------------------------------
# The rule
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("case", CASES, ids=[case["reason"] for case in CASES])
def test_the_fixture_case(case):
    assert (
        effective_color(case["group_color"], case["override"], case["revision"])
        == (case["expected"])
    )


def test_the_fixture_constants_are_the_module_constants():
    assert DATA["constants"] == {
        "step": STEP,
        "floor": FLOOR,
        "max_steps": MAX_STEPS,
        "dark_fill": 0.35,
    }


def test_the_frontend_fixture_is_byte_identical():
    """One rule, two implementations, one file of cases."""
    root = _repo_root()
    if root is None:
        pytest.skip("the frontend is not in the backend image -- run pytest from a checkout")
    mirror = root / MIRROR
    assert mirror.is_file(), f"{MIRROR} is missing; the frontend suite runs it"

    ours = FIXTURE.read_bytes()
    theirs = mirror.read_bytes()
    if ours != theirs and ours.replace(b"\r\n", b"\n") == theirs.replace(b"\r\n", b"\n"):
        pytest.fail(f"{MIRROR} differs from {FIXTURE.name} only in line endings; both are LF")
    assert ours == theirs, f"copy {FIXTURE.name} over {MIRROR} (or the other way) byte for byte"


def test_a_revision_past_the_cap_is_the_last_step():
    assert shade("#6cb4ee", 9) == shade("#6cb4ee", 1 + MAX_STEPS)
    assert shade("#6cb4ee", 2) != shade("#6cb4ee", 3)


def test_revision_one_and_none_are_the_group_colour_itself():
    assert shade("#226e36", 1) == "#226e36"
    assert shade("#226e36", None) == "#226e36"


def test_the_text_colour_follows_the_fill():
    assert text_on("#000000") == "#ffffff"
    assert text_on("#ffffff") == "#111111"


def test_nothing_to_colour_is_none():
    assert effective_color(None, None, 3) is None


# ---------------------------------------------------------------------------
# The seeding rule of the migration
# ---------------------------------------------------------------------------


def _migration():
    path = (
        Path(__file__).resolve().parents[1]
        / "alembic"
        / "versions"
        / "e2b7c4f9a531_battery_colors.py"
    )
    spec = importlib.util.spec_from_file_location("battery_colors_migration", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_seed_puts_every_eve_code_in_one_group_and_samsung_in_another():
    migration = _migration()

    assert migration.group_of("EVE50E") == "EVE"
    assert migration.group_of("EVE50PL") == "EVE"
    for code in ("50S", "50E", "40T", "30T", "35E", "48G", "50G"):
        assert migration.group_of(code) == "Samsung", code
    assert migration.group_of("P42A") == "P42A"


def test_the_seed_colours_named_groups_and_hands_the_rest_the_palette_in_turn():
    migration = _migration()

    wanted = migration.plan(["29AH", "50S", "EVE50E", "EVE50PL", "P42A", "35E"])

    assert wanted == {
        "29AH": migration.REST[0],
        "Samsung": migration.GREEN,
        "EVE": migration.GRAPHITE,
        "P42A": migration.REST[1],
    }


def test_the_palette_cycles_past_its_sixth_colour():
    migration = _migration()
    codes = [f"C{index}" for index in range(len(migration.REST) + 1)]

    wanted = migration.plan(codes)

    assert wanted[codes[-1]] == migration.REST[0]
    assert all(effective_color(color, None, 1) for color in wanted.values())


def test_every_colour_constraint_has_its_sentence():
    for name in (
        "ck_battery_color_groups_color",
        "ck_battery_color_groups_name_not_blank",
        "uq_battery_color_groups_name",
        "ck_battery_configs_color_override",
        "fk_battery_configs_color_group",
    ):
        assert CONSTRAINT_MESSAGES.get(name), name
    assert CONSTRAINT_MESSAGES["ck_battery_color_groups_color"] == (
        "Колір групи задається як #rrggbb"
    )
    assert CONSTRAINT_MESSAGES["ck_battery_configs_color_override"] == (
        "Свій колір картки задається як #rrggbb"
    )
    assert CONSTRAINT_MESSAGES["uq_battery_color_groups_name"] == (
        "Колірна група з такою назвою вже є"
    )


# ---------------------------------------------------------------------------
# The schema
# ---------------------------------------------------------------------------


async def _card(db, name: str | None = None, **fields) -> BatteryConfig:
    card = BatteryConfig(name=name or f"COLOR-{uuid.uuid4().hex[:8]}", norm=1, **fields)
    db.add(card)
    await db.flush()
    return card


async def _cell(db, code: str) -> BatteryCell:
    found = (
        await db.execute(select(BatteryCell).where(BatteryCell.code == code))
    ).scalar_one_or_none()
    if found is not None:
        return found
    cell = BatteryCell(code=code, form_factor="21700", is_active=True)
    db.add(cell)
    await db.flush()
    return cell


async def _article(db, revision: int, cell: str = "EVE50E") -> BatteryConfig:
    await _cell(db, cell)
    return await _card(
        db,
        name=f"PRO-7S3P-21700-{cell}-{revision:02d}",
        cells_series=7,
        cells_parallel=3,
        form_factor="21700",
        cell_code=cell,
        revision=revision,
    )


async def _group(db, name: str | None = None, color: str = "#226e36") -> BatteryColorGroup:
    group = BatteryColorGroup(name=name or f"Група {uuid.uuid4().hex[:6]}", color=color)
    db.add(group)
    await db.flush()
    return group


@pytest.mark.db
async def test_a_group_colour_must_be_lower_case_hex(db):
    db.add(BatteryColorGroup(name=f"Bad {uuid.uuid4().hex[:6]}", color="#ABCDEF"))
    with pytest.raises(IntegrityError) as refusal:
        await db.flush()
    assert "ck_battery_color_groups_color" in str(refusal.value)


@pytest.mark.db
async def test_a_group_name_is_unique_ignoring_case(db):
    name = f"Samsung-{uuid.uuid4().hex[:6]}"
    await _group(db, name)
    db.add(BatteryColorGroup(name=name.upper(), color="#52525b"))
    with pytest.raises(IntegrityError) as refusal:
        await db.flush()
    assert "uq_battery_color_groups_name" in str(refusal.value)


@pytest.mark.db
async def test_a_blank_group_name_is_refused(db):
    db.add(BatteryColorGroup(name="   ", color="#52525b"))
    with pytest.raises(IntegrityError) as refusal:
        await db.flush()
    assert "ck_battery_color_groups_name_not_blank" in str(refusal.value)


@pytest.mark.db
async def test_a_card_colour_must_be_lower_case_hex(db):
    card = await _card(db)
    with pytest.raises(IntegrityError) as refusal:
        await db.execute(
            update(BatteryConfig).where(BatteryConfig.id == card.id).values(color_override="red")
        )
    assert "ck_battery_configs_color_override" in str(refusal.value)


# ---------------------------------------------------------------------------
# The routes
# ---------------------------------------------------------------------------


@pytest.mark.db
async def test_a_worker_may_neither_read_nor_write_the_groups(client, make_worker, auth_cookie):
    worker = await make_worker()
    headers = auth_cookie(worker)

    assert (await client.get(BASE, headers=headers)).status_code == 403
    created = await client.post(BASE, json={"name": "X", "color": "#226e36"}, headers=headers)
    assert created.status_code == 403
    assert (await client.patch(f"{BASE}/1", json={"name": "Y"}, headers=headers)).status_code == 403
    assert (await client.delete(f"{BASE}/1", headers=headers)).status_code == 403
    assert (
        await client.patch(f"{BASE}/cards/1", json={"color_group_id": None}, headers=headers)
    ).status_code == 403


@pytest.mark.db
async def test_create_rename_recolour_and_delete_a_group(db, client, make_worker, auth_cookie):
    director = await make_worker(role="super_admin")
    headers = auth_cookie(director)
    name = f"Samsung {uuid.uuid4().hex[:6]}"

    created = await client.post(
        BASE, json={"name": f"  {name} ", "color": "#226E36"}, headers=headers
    )
    assert created.status_code == 200, created.text
    group = created.json()["data"]
    assert group["name"] == name and group["color"] == "#226e36"

    twice = await client.post(
        BASE, json={"name": name.lower(), "color": "#52525b"}, headers=headers
    )
    assert twice.status_code == 409
    assert twice.json()["detail"] == "Колірна група з такою назвою вже є"

    bad = await client.post(BASE, json={"name": "Z", "color": "green"}, headers=headers)
    assert bad.status_code == 422
    assert "#rrggbb" in bad.text

    card_a = await _article(db, 1)
    card_b = await _article(db, 2)
    for card in (card_a, card_b):
        answer = await client.patch(
            f"{BASE}/cards/{card.id}", json={"color_group_id": group["id"]}, headers=headers
        )
        assert answer.status_code == 200, answer.text

    renamed = await client.patch(
        f"{BASE}/{group['id']}", json={"name": f"{name} SDI", "color": "#6cb4ee"}, headers=headers
    )
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["data"] == {"id": group["id"], "name": f"{name} SDI", "color": "#6cb4ee"}

    listed = (await client.get(BASE, headers=headers)).json()["data"]
    mine = next(row for row in listed if row["id"] == group["id"])
    shades = {card["revision"]: card["color"]["bg"] for card in mine["cards"]}
    assert shades == {1: "#6cb4ee", 2: "#47a1ea"}, "revision 02 is one step deeper"

    gone = await client.delete(f"{BASE}/{group['id']}", headers=headers)
    assert gone.status_code == 200, gone.text
    assert gone.json()["data"]["cards"] == 2

    left = (
        (
            await db.execute(
                select(BatteryConfig.color_group_id).where(
                    BatteryConfig.id.in_([card_a.id, card_b.id])
                )
            )
        )
        .scalars()
        .all()
    )
    assert left == [None, None], "the cards go neutral; the key is ON DELETE SET NULL"
    assert (await db.get(BatteryConfig, card_a.id)) is not None, "a card is never deleted with it"

    journal = (
        await db.execute(
            select(AdminActionLog.action_type, AdminActionLog.description).where(
                AdminActionLog.admin_name == director.full_name
            )
        )
    ).all()
    kinds = [kind for kind, _ in journal]
    assert "Створення" in kinds and "Видалення" in kinds
    assert any("без кольору лишилось: 2 картки" in text for _, text in journal)


@pytest.mark.db
async def test_a_rename_onto_another_group_is_refused_in_ukrainian(
    db, client, make_worker, auth_cookie
):
    director = await make_worker(role="super_admin")
    headers = auth_cookie(director)
    taken = await _group(db)
    other = await _group(db)

    answer = await client.patch(f"{BASE}/{other.id}", json={"name": taken.name}, headers=headers)

    assert answer.status_code == 409
    assert answer.json()["detail"] == "Колірна група з такою назвою вже є"


@pytest.mark.db
async def test_the_card_colour_patch_sets_both_halves(db, client, make_worker, auth_cookie):
    director = await make_worker(role="super_admin")
    headers = auth_cookie(director)
    group = await _group(db, color="#6cb4ee")
    card = await _article(db, 3)

    grouped = await client.patch(
        f"{BASE}/cards/{card.id}", json={"color_group_id": group.id}, headers=headers
    )
    assert grouped.status_code == 200, grouped.text
    assert grouped.json()["data"]["color"] == {"bg": "#238fe6", "fg": "#ffffff"}
    assert grouped.json()["data"]["color_group"] == {"id": group.id, "name": group.name}

    own = await client.patch(
        f"{BASE}/cards/{card.id}",
        json={"color_group_id": group.id, "color_override": "#F0B54A"},
        headers=headers,
    )
    assert own.status_code == 200, own.text
    assert own.json()["data"]["color"] == {"bg": "#f0b54a", "fg": "#111111"}
    assert own.json()["data"]["color_override"] == "#f0b54a"

    cleared = await client.patch(
        f"{BASE}/cards/{card.id}",
        json={"color_group_id": None, "color_override": None},
        headers=headers,
    )
    assert cleared.json()["data"]["color"] is None

    missing = await client.patch(
        f"{BASE}/cards/{card.id}", json={"color_group_id": 987654321}, headers=headers
    )
    assert missing.status_code == 404
    assert missing.json()["detail"]

    journal = (
        await db.execute(
            select(func.count())
            .select_from(AdminActionLog)
            .where(AdminActionLog.description.like(f"%Змінив колір батареї «{card.name}»%"))
        )
    ).scalar_one()
    assert journal == 3


# ---------------------------------------------------------------------------
# Every payload a screen draws a battery from
# ---------------------------------------------------------------------------


async def _coloured_card(db) -> BatteryConfig:
    group = await _group(db, color="#6cb4ee")
    card = await _article(db, 2, cell="EVE40P")
    card.color_group_id = group.id
    await db.flush()
    # Read back as a screen's request would: the group joined into the card's SELECT.
    reread = select(BatteryConfig).where(BatteryConfig.id == card.id)
    return (await db.execute(reread.execution_options(populate_existing=True))).scalar_one()


SHADE = {"bg": "#47a1ea", "fg": "#ffffff"}


@pytest.mark.db
async def test_the_scan_card_and_the_station_list_carry_the_colour(db):
    card = await _coloured_card(db)

    cards = await production_service.battery_cards(db, [card])
    assert cards[card.id]["color"] == SHADE

    rows = await production_service.station_batteries(db)
    assert next(row for row in rows if row["id"] == str(card.id))["color"] == SHADE


@pytest.mark.db
async def test_the_current_battery_carries_the_colour(db):
    card = await _coloured_card(db)
    await production_service.ensure_settings(db)
    await db.execute(
        update(ProductionSettings)
        .where(ProductionSettings.id == 1)
        .values(current_battery_id=card.id)
    )

    read = await production_reads.current_battery(db)
    assert read is not None and read["color"] == SHADE
    assert production_service.battery_dict(card)["color"] == SHADE


@pytest.mark.db
async def test_the_catalogue_the_orders_and_the_foreman_book_carry_the_colour(
    db, client, make_worker, auth_cookie
):
    card = await _coloured_card(db)

    catalogue = await director_batteries.list_battery_configs(db)
    row = next(row for row in catalogue if row["id"] == card.id)
    assert row["color"] == SHADE
    assert row["color_group"] == {"id": card.color_group_id, "name": card.color_group.name}
    assert row["color_override"] is None

    articles = await order_reads.articles(db)
    assert next(a for a in articles if a["id"] == card.id)["color"] == SHADE

    director = await make_worker(role="super_admin")
    book = await client.get("/api/v1/foreman/batteries/active", headers=auth_cookie(director))
    assert book.status_code == 200, book.text
    assert next(b for b in book.json() if b["id"] == str(card.id))["color"] == SHADE


@pytest.mark.db
async def test_a_card_with_no_colour_reads_null_everywhere(db):
    card = await _card(db)
    assert production_service.battery_dict(card)["color"] is None
    catalogue = await director_batteries.list_battery_configs(db)
    row = next(row for row in catalogue if row["id"] == card.id)
    assert row["color"] is None and row["color_group"] is None
