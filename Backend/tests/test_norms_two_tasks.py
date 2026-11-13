"""A battery card keeps a norm for welding and soldering only («У-5b», 13.11.2026).

The owner, 07.11.2026: the assembly stage has no norm -- only soldering and
welding do; his marks of 12.11.2026 removed the assembly and the testing
(«ВТК») norms outright. Pinned here: the migration refuses to drop them over
any data that still carries one (both kinds of data, read-only either way),
the schema at head has no columns for them and its task CHECK names the two,
the card's route neither returns nor writes them (an old client sending them
is ignored, never refused), and the dated rows refuse either code.

What follows for a person's day -- a count and no share, the balance and the
premium ignoring it -- is pinned beside the rules it follows:
`test_norms_service.py`, `test_norm_balance.py`, `test_premium.py`,
`test_station_day.py`.
"""

import importlib.util
import uuid
from pathlib import Path
from types import ModuleType

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from api.routers.director import BatteryConfigPayload
from core.errors import ValidationError
from database.models import BATTERY_NORM_TASKS, BatteryConfig
from main import CONSTRAINT_MESSAGES
from services import battery_norms, director_batteries

pytestmark = pytest.mark.db

MIGRATION = (
    Path(__file__).resolve().parents[1]
    / "alembic"
    / "versions"
    / "157880891d9a_norms_welding_and_soldering_only.py"
)


def migration() -> ModuleType:
    spec = importlib.util.spec_from_file_location("norms_two_tasks_migration", MIGRATION)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def a_card(db) -> BatteryConfig:
    card = BatteryConfig(name=f"U5B-{uuid.uuid4().hex[:8]}", norm=12, norm_weld=30)
    db.add(card)
    await db.flush()
    return card


async def columns_of(db, table: str) -> set[str]:
    rows = await db.execute(
        text("SELECT column_name FROM information_schema.columns WHERE table_name = :t"),
        {"t": table},
    )
    return set(rows.scalars())


async def census(db, module: ModuleType) -> tuple[int, int]:
    return await db.run_sync(lambda session: module.census(session.connection()))


async def refusal(db, module: ModuleType) -> str:
    def run(session) -> None:
        module.refuse_if_in_use(session.connection())

    with pytest.raises(module.RetiredNormsInUseError) as refused:
        await db.run_sync(run)
    return str(refused.value)


async def put_the_columns_back(db) -> None:
    """The schema below the migration, inside the test's own transaction (rolled back)."""
    await db.execute(
        text(
            "ALTER TABLE battery_configs ADD COLUMN norm_assemble INTEGER, "
            "ADD COLUMN norm_test INTEGER"
        )
    )
    await db.execute(text("ALTER TABLE battery_norms DROP CONSTRAINT ck_battery_norms_task"))


# --- the migration ------------------------------------------------------------


async def test_the_census_is_zero_over_cards_without_the_retired_norms(db):
    module = migration()
    await a_card(db)
    await put_the_columns_back(db)

    assert await census(db, module) == (0, 0)
    # Nothing to refuse: the migration's check passes and changes nothing itself.
    await db.run_sync(lambda session: module.refuse_if_in_use(session.connection()))


async def test_a_card_carrying_an_assembly_norm_refuses_the_drop_with_both_counts(db):
    module = migration()
    card = await a_card(db)
    await put_the_columns_back(db)
    await db.execute(
        text("UPDATE battery_configs SET norm_assemble = 40 WHERE id = :id"), {"id": card.id}
    )

    message = await refusal(db, module)

    assert "1 battery card(s)" in message
    assert "0 battery_norms row(s)" in message
    assert "owner's word" in message
    # Read-only: the column and its value are still there.
    assert "norm_assemble" in await columns_of(db, "battery_configs")
    kept = await db.execute(
        text("SELECT norm_assemble FROM battery_configs WHERE id = :id"), {"id": card.id}
    )
    assert kept.scalar_one() == 40


async def test_a_dated_testing_row_refuses_the_drop_even_with_a_null_norm(db):
    """A row is somebody's dated act, a NULL norm included."""
    module = migration()
    card = await a_card(db)
    await put_the_columns_back(db)
    await db.execute(
        text(
            "INSERT INTO battery_norms (battery_id, task, norm, valid_from, set_by_name) "
            "VALUES (:b, 'testing', NULL, DATE '2020-01-01', 'тест')"
        ),
        {"b": card.id},
    )

    message = await refusal(db, module)

    assert "0 battery card(s)" in message
    assert "1 battery_norms row(s)" in message


async def test_the_migration_is_chained_after_the_part_rules():
    module = migration()
    assert (module.revision, module.down_revision) == ("157880891d9a", "c2e8a4f6b913")


# --- the schema at head -------------------------------------------------------


async def test_the_card_has_no_assembly_or_testing_column(db):
    columns = await columns_of(db, "battery_configs")
    assert {"norm", "norm_weld"} <= columns
    assert not {"norm_assemble", "norm_test"} & columns
    assert "ck_battery_configs_norm_assemble" not in CONSTRAINT_MESSAGES
    assert "ck_battery_configs_norm_test" not in CONSTRAINT_MESSAGES


@pytest.mark.parametrize("task", ["assembly", "testing"])
async def test_a_dated_row_for_a_task_without_a_norm_is_refused(db, task):
    card = await a_card(db)
    with pytest.raises(IntegrityError) as refused:
        async with db.begin_nested():
            await db.execute(
                text(
                    "INSERT INTO battery_norms (battery_id, task, norm, valid_from, set_by_name) "
                    "VALUES (:b, :task, 5, CURRENT_DATE - 1, 'тест')"
                ),
                {"b": card.id, "task": task},
            )
    assert "ck_battery_norms_task" in str(refused.value)
    assert CONSTRAINT_MESSAGES["ck_battery_norms_task"]
    assert BATTERY_NORM_TASKS == ("welding", "soldering")


@pytest.mark.parametrize("task", ["assembly", "testing"])
async def test_the_service_refuses_a_norm_for_a_task_without_one(db, make_worker, task):
    director = await make_worker("super_admin")
    card = await a_card(db)
    with pytest.raises(ValidationError) as refused:
        await battery_norms.set_norm(db, card, task, 10, None, director)
    assert str(refused.value) == battery_norms.UNKNOWN_TASK_REFUSAL
    assert await battery_norms.history(db, card.id) == []


# --- the card's route ---------------------------------------------------------


async def test_the_route_neither_returns_nor_writes_the_retired_norms(
    db, client, auth_cookie, make_worker
):
    director = await make_worker("super_admin", tg_chat_id="5513001")
    name = f"U5B-{uuid.uuid4().hex[:8]}"
    headers = auth_cookie(director)
    body = {
        "name": name,
        "norm": 12,
        "norm_weld": 30,
        # What a panel built before «У-5b» still sends: ignored, never refused.
        "norm_assemble": 40,
        "norm_test": 50,
        "norm_assemble_valid_from": None,
        "norm_test_valid_from": None,
    }

    created = await client.post("/api/v1/director/batteries", json=body, headers=headers)
    assert created.status_code == 200, created.text
    card = created.json()["data"]
    assert (card["norm"], card["norm_weld"]) == (12, 30)
    assert not {"norm_assemble", "norm_test"} & set(card)

    listed = await client.get("/api/v1/director/batteries", headers=headers)
    assert listed.status_code == 200, listed.text
    [mine] = [row for row in listed.json()["data"] if row["name"] == name]
    assert not {"norm_assemble", "norm_test"} & set(mine)

    norms = await client.get(f"/api/v1/director/batteries/{card['id']}/norms", headers=headers)
    assert norms.status_code == 200, norms.text
    tasks = {row["task"] for row in norms.json()["data"]["history"]}
    assert tasks == {"soldering", "welding"}


async def test_welding_and_soldering_still_save_date_and_read(db, make_worker):
    director = await make_worker("super_admin")
    name = f"U5B-{uuid.uuid4().hex[:8]}"
    created = await director_batteries.create_battery_config(
        db, BatteryConfigPayload(name=name, norm=20, norm_weld=30), director
    )
    payload = BatteryConfigPayload(name=name, norm=22, norm_weld=35)
    await director_batteries.update_battery_config(db, created["id"], payload, director)

    data = await battery_norms.card_norms(db, created["id"])
    assert {(row["task"], row["norm"]) for row in data["in_force"]} == {
        ("soldering", 22),
        ("welding", 35),
    }
    assert await battery_norms.cache_drift(db, [created["id"]]) == []
