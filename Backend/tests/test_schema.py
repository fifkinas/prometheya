"""
The database schema against the models.

The migrations once created a table called `attendance` while the model
declared `attendances`. Base.metadata.create_all quietly created the second one
alongside, and the migrated one stood empty: the data went to one table and the
migrations to the other. Six further tables were not in the migrations at all.
"""

import pytest
from sqlalchemy import inspect, text

from database.config import engine
from database.models import Base

pytestmark = pytest.mark.db

# The twin table from the broken baseline. Its reappearance means somebody has
# brought back create_all or generated a migration from the old models.
GHOST_TABLES = {"attendance"}


async def _table_names() -> set[str]:
    async with engine.connect() as conn:
        return set(await conn.run_sync(lambda sync: inspect(sync).get_table_names()))


async def test_every_model_has_a_table():
    actual = await _table_names()
    declared = set(Base.metadata.tables)

    missing = declared - actual
    assert not missing, f"моделі є, таблиць немає: {sorted(missing)}"


async def test_the_ghost_attendance_table_is_gone():
    actual = await _table_names()
    assert not (GHOST_TABLES & actual), (
        f"у базі знову з'явився двійник: {sorted(GHOST_TABLES & actual)}"
    )


async def test_alembic_is_stamped():
    """An empty alembic_version means prestart.sh did not run."""
    async with engine.connect() as conn:
        result = await conn.execute(text("SELECT version_num FROM alembic_version"))
        versions = [row[0] for row in result]
    assert len(versions) == 1, f"очікували одну ревізію, отримали {versions}"


async def test_columns_the_application_writes_actually_exist():
    """
    Columns the migrations once lacked. Without them the foreman panel fails not at
    startup but mid-shift, on the very first entry.
    """
    expected = {
        "workers": {
            "pin_code",
            "tg_chat_id",
            # Unread since audit M-6 took the rate boxes off every screen, and
            # pinned here on purpose: what the plant typed into it stays until
            # somebody decides out loud to drop it.
            "hourly_rate",
            "is_hidden",
            "password_hash",
            # A promotion writes these three while the person is signed out,
            # and every one of them is read on their way back in.
            "must_change_password",
            "role_notice_from",
            "role_notice_at",
            # And this one, for the same reason: it is the difference between
            # the two ways an account can be sitting there with no password,
            # and the login screen has a different sentence for each.
            "password_reset_required",
            # The hour those two states are allowed to last. Without the column
            # /auth/set-first-password has no clock to read, and the state it
            # tests for is as true six months after a promotion as on the day.
            "first_password_open_until",
        },
        "attendances": {"hours", "minutes", "absence_reason", "edited_by_id"},
        "work_logs": {
            "battery_name",
            "is_defect",
            "time_period",
            "defect_reason",
            "defect_stage",
        },
        "shifts": {"submitted_at", "status"},
    }

    async with engine.connect() as conn:
        for table, columns in expected.items():
            actual = await conn.run_sync(
                lambda sync, t=table: {c["name"] for c in inspect(sync).get_columns(t)}
            )
            missing = columns - actual
            assert not missing, f"{table}: бракує колонок {sorted(missing)}"


async def test_worklog_rows_survive_worker_deletion_but_not_shift_deletion():
    """
    Two different ondelete rules, and they must not be confused.

    WorkLog.shift_id -- CASCADE: without it the nightly cleanup of old shifts
    (cleanup_old_shifts) died with a ForeignKeyViolation every night.
    WorkLog.worker_id -- SET NULL: a departed worker's output has to stay in the
    reports, because they were paid for it.
    """
    async with engine.connect() as conn:
        fks = await conn.run_sync(lambda sync: inspect(sync).get_foreign_keys("work_logs"))

    rules = {
        fk["constrained_columns"][0]: (fk["options"] or {}).get("ondelete", "").upper()
        for fk in fks
    }

    assert rules.get("shift_id") == "CASCADE", f"work_logs.shift_id: {rules.get('shift_id')!r}"
    assert rules.get("worker_id") == "SET NULL", f"work_logs.worker_id: {rules.get('worker_id')!r}"
