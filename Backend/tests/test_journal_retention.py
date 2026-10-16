"""The action journal forgets nothing, and what the schema still computes.

Until 27.08.2026 nothing ever deleted from `admin_action_logs`. From then a
monthly pass removed the rows the database marks cosmetic (a replaced
photograph, a corrected telephone number, a reset password) once they were
thirty days old. «Ш-1» (owner, 16.10.2026, in his words
«журнал на сайті повний, абсолютно повний; нічого не видаляється»)
removed that pass and its module
`services/journal_retention.py`, so the journal is back to never forgetting.

What is pinned here:

* the pass and its module are **gone**, and a year-old cosmetic line stands;
* `keep_forever` is still computed by PostgreSQL, so no writer anywhere — ORM,
  raw SQL in a migration, psql by hand — can mislabel a row;
* `DELETE /director/action-logs/{id}`, closed by «Р-9» (owner 20.09.2026),
  still answers nothing, for anybody.
"""

import importlib.util
import inspect
from datetime import timedelta

import pytest
from sqlalchemy import select, text

from core.journal_policy import COSMETIC_ACTIONS, KEEP_FOREVER_SQL
from core.timeutils import now_kyiv
from database.models import AdminActionLog

pytestmark = [pytest.mark.asyncio, pytest.mark.db]

ROUTE = "/api/v1/director/action-logs/{id}"


async def _write(db, action: str, *, days_old: int, description: str = "Щось сталося"):
    entry = AdminActionLog(
        admin_name="Директор",
        action_type=action,
        description=description,
        timestamp=now_kyiv() - timedelta(days=days_old),
    )
    db.add(entry)
    await db.flush()
    return entry


async def _survivors(db) -> set[int]:
    rows = (await db.execute(select(AdminActionLog.id))).scalars().all()
    return set(rows)


# --- nothing is purged («Ш-1») ----------------------------------------------


class TestNothingIsPurged:
    def test_the_monthly_pass_and_its_module_are_gone(self):
        assert importlib.util.find_spec("services.journal_retention") is None

    def test_the_scheduler_registers_no_journal_purge(self):
        from services import scheduler_service

        source = inspect.getsource(scheduler_service)
        assert "purge_cosmetic_entries" not in source
        assert "journal_retention" not in source

    async def test_a_year_old_cosmetic_line_still_stands(self, db):
        """«Фото» is cosmetic by class, and a year old: it is still here."""
        entry_id = (await _write(db, "Фото", days_old=365)).id
        db.expire_all()

        assert entry_id in await _survivors(db)
        assert (await db.get(AdminActionLog, entry_id)).keep_forever is False


# --- what the database computes, and nobody may write ------------------------


class TestTheGeneratedColumn:
    async def test_the_database_decides_and_not_the_writer(self, db):
        """Forty-six places write a journal row and migrations write them in raw
        SQL. None of them sets this column, and none of them can."""
        cosmetic_id = (await _write(db, "Фото", days_old=0)).id
        kept_id = (await _write(db, "Архів", days_old=0)).id
        # Read back from the database rather than off the instances: the point
        # is what PostgreSQL computed, not what SQLAlchemy remembered.
        db.expire_all()

        assert (await db.get(AdminActionLog, cosmetic_id)).keep_forever is False
        assert (await db.get(AdminActionLog, kept_id)).keep_forever is True

    async def test_a_row_inserted_past_the_orm_is_marked_too(self, db):
        """`e5b2c8a41f36` writes journal rows in raw SQL from inside a
        migration. A column the ORM filled in would leave those blank."""
        await db.execute(
            text(
                "INSERT INTO admin_action_logs (admin_name, action_type, description) "
                "VALUES ('Міграція', 'Фото', 'Вставлено в обхід ORM')"
            )
        )

        marked = (
            await db.execute(
                text(
                    "SELECT keep_forever FROM admin_action_logs "
                    "WHERE description = 'Вставлено в обхід ORM'"
                )
            )
        ).scalar_one()
        assert marked is False

    async def test_the_policy_module_and_the_schema_say_the_same_thing(self, db):
        """`core/journal_policy.py` holds the predicate as text and the schema
        holds it as a generated column. Nothing keeps them in step except this.

        The comparison is against what PostgreSQL stored, not against the
        migration file: the file could be edited after it ran, the column could
        not."""
        stored = (
            await db.execute(
                text(
                    "SELECT pg_get_expr(d.adbin, d.adrelid) "
                    "FROM pg_attrdef d "
                    "JOIN pg_attribute a ON a.attrelid = d.adrelid AND a.attnum = d.adnum "
                    "WHERE d.adrelid = 'admin_action_logs'::regclass AND a.attname = 'keep_forever'"
                )
            )
        ).scalar_one()

        # PostgreSQL rewrites `NOT IN (…)` as `<> ALL (ARRAY[…])` and casts
        # every literal, so the two are compared by the names they mention
        # rather than character by character.
        for action in COSMETIC_ACTIONS:
            assert action in stored, f"«{action}» косметичний тут, але не в базі"
            assert action in KEEP_FOREVER_SQL
        assert "NOT IN" in KEEP_FOREVER_SQL, "список — це те, що МОЖНА видалити"

    async def test_the_partial_index_covers_exactly_the_purgeable_rows(self, db):
        """The index the monthly pass read stays in the schema until a
        migration drops it; «Ш-1» changed no schema."""
        definition = (
            await db.execute(
                text(
                    "SELECT indexdef FROM pg_indexes "
                    "WHERE indexname = 'ix_admin_action_logs_purgeable'"
                )
            )
        ).scalar_one_or_none()

        assert definition is not None, "індекс має бути в схемі, а не тільки в моделі"
        assert "WHERE" in definition and "keep_forever" in definition
        assert "timestamp" in definition


# --- the door that was closed ------------------------------------------------


class TestDeletingOneEntryIsGone:
    """«Записи из журнала не должны удаляться» (the owner, 20.09.2026).

    The route, `journal_retention.delete_entry` (the whole module went with
    «Ш-1», 16.10.2026) and the bin on every row of
    «Журнал дій» went together. `DELETE_ACTION_LOGS` stays in the registry
    because it is the one right that separates «Програміст» from «Директор»
    and two structural tests read it as that marker, but it now opens nothing:
    a holder of it is refused exactly like everybody else.
    """

    async def test_the_route_does_not_exist_even_for_the_programmer(
        self, client, db, make_worker, auth_cookie
    ):
        entry = await _write(db, "Явка", days_old=1)
        entry_id = entry.id
        programmer = await make_worker(role="programmer")

        res = await client.delete(ROUTE.format(id=entry_id), headers=auth_cookie(programmer))

        assert res.status_code in (404, 405), res.text
        assert entry_id in await _survivors(db)

    async def test_the_service_no_longer_offers_a_way_to_delete_one_row(self):
        assert importlib.util.find_spec("services.journal_retention") is None
