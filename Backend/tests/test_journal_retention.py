"""What the action journal forgets, and what it may never forget.

Until 27.08.2026 nothing ever deleted from `admin_action_logs` — there was no
job, no route, no policy. The owner's instruction that day was not «clean it
up»: «журнал целиком не чистится никогда». What may go is the noise that makes
the rest unreadable — a replaced photograph, a corrected telephone number, a
reset password — and only once it is a month old.

Two mechanisms, two different shapes of test below:

* the **monthly pass**, which takes no argument and therefore cannot be aimed;
* the **single deletion**, `DELETE /director/action-logs/{id}`, which can be
  aimed at anything and is held by «Програміст» alone.

The third group is the one that catches the mistake nobody would notice: that
`keep_forever` is computed by PostgreSQL, so no writer anywhere — ORM, raw SQL
in a migration, psql by hand — can produce a row that is purgeable when it
should not be.
"""

from datetime import timedelta

import pytest
from sqlalchemy import select, text

from core.journal_policy import COSMETIC_ACTIONS, COSMETIC_RETENTION_DAYS, KEEP_FOREVER_SQL
from core.timeutils import now_kyiv
from database.models import AdminActionLog
from services import journal_retention
from services.journal_retention import JOURNAL_ACTION, purge_cosmetic_entries

pytestmark = [pytest.mark.asyncio, pytest.mark.db]

ROUTE = "/api/v1/director/action-logs/{id}"


class _Handle:
    """Hands the job the test's session instead of opening its own."""

    def __init__(self, session):
        self._session = session

    async def __aenter__(self):
        return self._session

    async def __aexit__(self, *exc):
        return False


@pytest.fixture
def job_session(db, monkeypatch):
    monkeypatch.setattr(journal_retention, "AsyncSessionLocal", lambda: _Handle(db))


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


# --- the monthly pass --------------------------------------------------------


class TestTheMonthlyPass:
    async def test_an_old_photograph_change_goes(self, db, job_session):
        old = await _write(db, "Фото", days_old=45)

        removed = await purge_cosmetic_entries()

        assert removed >= 1
        assert old.id not in await _survivors(db)

    async def test_a_photograph_changed_this_month_stays(self, db, job_session):
        recent = await _write(db, "Фото", days_old=COSMETIC_RETENTION_DAYS - 1)

        await purge_cosmetic_entries()

        assert recent.id in await _survivors(db), "«що було минулого тижня» лишається цілим"

    async def test_who_got_which_role_is_never_forgotten(self, db, job_session):
        """The reason «Ролі» and «Доступ» are not on the cosmetic list.

        The owner's own list named them beside the telephone numbers, but in
        THIS codebase «Ролі» is «Змінено роль 'Іваненко': Бригадир → Керівник»
        and «Доступ» is «Надано доступ до Панелі керування» — the two lines the
        audit of 26.08.2026 existed to be able to read. A year is not too old
        for the question «коли ми дали цій людині панель».
        """
        role_change = await _write(db, "Ролі", days_old=400)
        access = await _write(db, "Доступ", days_old=400)

        await purge_cosmetic_entries()

        assert {role_change.id, access.id} <= await _survivors(db)

    async def test_an_action_type_nobody_here_has_heard_of_is_kept(self, db, job_session):
        """The safe default, and the reason the column is a NOT IN rather than
        an IN: a kind of entry invented next spring is kept without anybody
        having remembered this file."""
        future = await _write(db, "Транспорт", days_old=999)

        await purge_cosmetic_entries()

        assert future.id in await _survivors(db)

    async def test_attendance_and_production_are_kept_however_old(self, db, job_session):
        kept = [await _write(db, action, days_old=365) for action in ("Явка", "Табель", "Батареї")]

        await purge_cosmetic_entries()

        assert {row.id for row in kept} <= await _survivors(db)

    async def test_the_pass_writes_down_what_it_took(self, db, job_session):
        await _write(db, "Паролі", days_old=90)

        removed = await purge_cosmetic_entries()

        line = (
            (
                await db.execute(
                    select(AdminActionLog)
                    .where(AdminActionLog.action_type == JOURNAL_ACTION)
                    .order_by(AdminActionLog.id.desc())
                )
            )
            .scalars()
            .first()
        )
        assert line is not None, "журнал, який мовчки втрачає рядки, — не журнал"
        assert str(removed) in line.description
        assert line.admin_name == "Система"

    async def test_its_own_record_is_not_cosmetic(self, db, job_session):
        """Otherwise the record of a purge would be purged by the next one."""
        await _write(db, "Профіль", days_old=90)
        await purge_cosmetic_entries()

        line = (
            (
                await db.execute(
                    select(AdminActionLog)
                    .where(AdminActionLog.action_type == JOURNAL_ACTION)
                    .order_by(AdminActionLog.id.desc())
                )
            )
            .scalars()
            .first()
        )
        assert line is not None
        assert line.keep_forever is True

    async def test_a_quiet_month_writes_nothing_at_all(self, db, job_session):
        # Whatever the database arrived with goes first: this asserts the
        # SECOND pass is silent, which is the ordinary month.
        await purge_cosmetic_entries()
        before = len((await db.execute(select(AdminActionLog.id))).scalars().all())

        assert await purge_cosmetic_entries() == 0
        after = len((await db.execute(select(AdminActionLog.id))).scalars().all())
        assert after == before, "порожній прогін не залишає рядка «видалено 0»"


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
        """The one table in this schema that only ever grows, scanned monthly
        for the oldest of a shrinking minority."""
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


# --- one line, by hand -------------------------------------------------------


class TestDeletingOneEntry:
    async def test_a_foreman_cannot(self, client, db, make_worker, auth_cookie):
        entry = await _write(db, "Явка", days_old=1)
        foreman = await make_worker(role="sub_admin")

        res = await client.delete(ROUTE.format(id=entry.id), headers=auth_cookie(foreman))

        assert res.status_code == 403, res.text
        assert entry.id in await _survivors(db)

    async def test_not_even_the_owner_of_the_plant(self, client, db, make_worker, auth_cookie):
        """`delete_action_logs` is the single right «Програміст» holds and
        «Керівник» does not — the one thing the top of the ladder cannot do to
        its own audit trail. It is an editable row in «Системні ролі» like
        every other, so this pins the DEFAULT, not a ceiling."""
        entry = await _write(db, "Явка", days_old=1)
        owner = await make_worker(role="super_admin")

        res = await client.delete(ROUTE.format(id=entry.id), headers=auth_cookie(owner))

        assert res.status_code == 403, res.text

    async def test_the_programmer_may(self, client, db, make_worker, auth_cookie):
        entry = await _write(db, "Профіль", days_old=1)
        programmer = await make_worker(role="programmer")

        entry_id = entry.id
        res = await client.delete(ROUTE.format(id=entry_id), headers=auth_cookie(programmer))

        assert res.status_code == 200, res.text
        assert res.json()["deleted_id"] == entry_id
        assert entry_id not in await _survivors(db)

    async def test_it_leaves_a_line_saying_a_line_went(self, client, db, make_worker, auth_cookie):
        entry = await _write(db, "Профіль", days_old=1, description="Телефон: 067… → 050…")
        entry_id = entry.id
        programmer = await make_worker(role="programmer", full_name="Петренко П.")

        await client.delete(ROUTE.format(id=entry_id), headers=auth_cookie(programmer))

        marker = (
            (
                await db.execute(
                    select(AdminActionLog)
                    .where(AdminActionLog.action_type == JOURNAL_ACTION)
                    .order_by(AdminActionLog.id.desc())
                )
            )
            .scalars()
            .first()
        )
        assert marker is not None
        assert f"№{entry_id}" in marker.description
        assert "Профіль" in marker.description
        assert marker.admin_name == "Петренко П."
        # And NOT the text. Keeping it would make the deletion a no-op with
        # extra steps; keeping everything AROUND it is what lets a reader next
        # year see that a line was here and go and ask about it.
        assert "067" not in marker.description

    async def test_a_line_that_is_not_there(self, client, make_worker, auth_cookie):
        programmer = await make_worker(role="programmer")

        res = await client.delete(ROUTE.format(id=999_999_999), headers=auth_cookie(programmer))

        assert res.status_code == 404, res.text

    async def test_the_record_of_a_deletion_cannot_itself_be_deleted(
        self, client, db, make_worker, auth_cookie
    ):
        """One step is refused, not the whole chain: deleting the record of an
        OLDER deletion is allowed and accepted. What is refused is the
        tidy-up-your-own-tracks move — delete a line, then the line about it."""
        entry = await _write(db, "Профіль", days_old=1)
        programmer = await make_worker(role="programmer")
        await client.delete(ROUTE.format(id=entry.id), headers=auth_cookie(programmer))
        db.expunge_all()

        marker = (
            (
                await db.execute(
                    select(AdminActionLog)
                    .where(AdminActionLog.action_type == JOURNAL_ACTION)
                    .order_by(AdminActionLog.id.desc())
                )
            )
            .scalars()
            .first()
        )
        assert marker is not None

        res = await client.delete(ROUTE.format(id=marker.id), headers=auth_cookie(programmer))

        assert res.status_code == 409, res.text
        assert marker.id in await _survivors(db)

    async def test_the_hand_may_reach_what_the_monthly_pass_may_not(
        self, client, db, make_worker, auth_cookie
    ):
        """The whole point of the exception: it works on a `keep_forever` row.
        It exists for the line that should never have been written."""
        entry = await _write(db, "Ролі", days_old=1)
        entry_id = entry.id
        programmer = await make_worker(role="programmer")

        res = await client.delete(ROUTE.format(id=entry_id), headers=auth_cookie(programmer))

        assert res.status_code == 200, res.text
        assert entry_id not in await _survivors(db)
