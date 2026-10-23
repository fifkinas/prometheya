"""«Ж-4e»: a bill of material has one key, the card's id.

`battery_specs` carried two keys since «Ж-1» — `battery_name`, the string the
warehouse screen and the foreman book read a line by, and `battery_id`, the
card the editor and the scans read it by — and a rename had to rewrite the
string or the card's materials stopped being charged. d6a2f8c4b519 dropped the
string. Pinned here: the schema holds one key and says so in Ukrainian; the
warehouse's `/specs` takes a card id, refuses one that names no card, writes
one line per (card, material) and shows the card's current name. The
migration's repair and refusal are rehearsed by
`scripts/check_migration_repairs.py` ([31/60] and [58/60]); the book after a
rename by `test_auto_spend.py`.
"""

import uuid
from decimal import Decimal

import pytest
from sqlalchemy import func, select, text, update
from sqlalchemy.exc import IntegrityError

from database.models import BatteryConfig, BatterySpec, Material
from main import CONSTRAINT_MESSAGES

pytestmark = pytest.mark.db

SPECS = "/api/v1/director/specs"


async def a_card_and_a_material(db) -> tuple[BatteryConfig, Material]:
    card = BatteryConfig(name=f"PRO-КЛЮЧ-{uuid.uuid4().hex[:6]}", norm=1)
    material = Material(name=f"Нікель {uuid.uuid4().hex[:6]}", unit="м", current_stock=Decimal(0))
    db.add_all([card, material])
    await db.flush()
    return card, material


async def test_the_schema_holds_one_key(db):
    one = lambda sql: db.execute(text(sql))  # noqa: E731

    columns = (
        await one(
            "SELECT column_name, is_nullable FROM information_schema.columns "
            "WHERE table_name = 'battery_specs'"
        )
    ).all()
    assert dict(columns).get("battery_name") is None, "the name column came back"
    assert dict(columns)["battery_id"] == "NO", "a line without a card is possible again"

    constraints = set(
        (
            await one(
                "SELECT conname FROM pg_constraint "
                "WHERE conrelid = 'battery_specs'::regclass AND contype = 'u'"
            )
        ).scalars()
    )
    assert constraints == {"uq_battery_specs_battery_material"}

    # The sentence a director reads when two saves race onto one pair; the
    # old name unique has no sentence left because it has no constraint left.
    assert CONSTRAINT_MESSAGES["uq_battery_specs_battery_material"] == (
        "Для цієї батареї такий матеріал уже є у специфікації"
    )
    assert "uq_battery_specs_name_material" not in CONSTRAINT_MESSAGES


async def test_the_schema_refuses_a_line_with_no_card(db):
    _, material = await a_card_and_a_material(db)
    with pytest.raises(IntegrityError):
        async with db.begin_nested():
            db.add(BatterySpec(material_id=material.id, quantity_per_unit=Decimal(1)))
            await db.flush()


async def test_a_line_is_written_by_the_card_and_shown_under_its_name(
    client, db, make_worker, auth_cookie
):
    card, material = await a_card_and_a_material(db)
    director = auth_cookie(await make_worker("super_admin"))

    for quantity in ("2.5", "3"):
        response = await client.post(
            SPECS,
            json={"battery_id": card.id, "material_id": material.id, "quantity_per_unit": quantity},
            headers=director,
        )
        assert response.status_code == 200, response.text

    rows = (
        await db.execute(
            select(BatterySpec.quantity_per_unit).where(BatterySpec.battery_id == card.id)
        )
    ).scalars()
    assert list(rows) == [Decimal("3")], "a second save made a second line, not a new norm"

    # A rename moves nothing in the bill of material and the screen shows the
    # card under the name it has now.
    renamed = f"{card.name}-Н"
    await db.execute(update(BatteryConfig).where(BatteryConfig.id == card.id).values(name=renamed))
    await db.flush()
    listed = await client.get(SPECS, headers=director)
    assert listed.status_code == 200, listed.text
    mine = [row for row in listed.json()["data"] if row["battery_id"] == card.id]
    assert [(row["battery_name"], row["material_name"]) for row in mine] == [
        (renamed, material.name)
    ]


async def test_a_card_id_that_names_no_card_is_refused_in_words(
    client, db, make_worker, auth_cookie
):
    _, material = await a_card_and_a_material(db)
    nowhere = (await db.execute(select(func.coalesce(func.max(BatteryConfig.id), 0)))).scalar()

    response = await client.post(
        SPECS,
        json={"battery_id": nowhere + 1000, "material_id": material.id, "quantity_per_unit": "1"},
        headers=auth_cookie(await make_worker("super_admin")),
    )

    assert response.status_code == 422, response.text
    assert (
        response.json()["detail"] == "Картки батареї з таким id немає — оберіть батарею зі списку"
    )
    written = await db.execute(
        select(func.count()).select_from(BatterySpec).where(BatterySpec.material_id == material.id)
    )
    assert written.scalar() == 0


async def test_a_name_is_no_longer_a_key(client, db, make_worker, auth_cookie):
    """A tab opened before the deploy still posts the old shape: refused, not guessed."""
    card, material = await a_card_and_a_material(db)

    response = await client.post(
        SPECS,
        json={"battery_name": card.name, "material_id": material.id, "quantity_per_unit": "1"},
        headers=auth_cookie(await make_worker("super_admin")),
    )

    assert response.status_code == 422, response.text
    written = await db.execute(
        select(func.count()).select_from(BatterySpec).where(BatterySpec.battery_id == card.id)
    )
    assert written.scalar() == 0
