# -*- coding: utf-8 -*-
"""
Схема бази проти моделей.

Міграції колись створювали таблицю `attendance`, а модель оголошувала
`attendances`. Base.metadata.create_all тихо створював другу поруч, і
мігрована стояла порожньою: дані йшли в одну таблицю, міграції — в іншу.
Ще шести таблиць у міграціях не було взагалі.
"""
import pytest
from sqlalchemy import inspect, text

from database.config import engine
from database.models import Base

pytestmark = pytest.mark.db

# Таблиця-двійник із зіпсованого baseline. Її поява означає, що хтось
# повернув create_all або згенерував міграцію зі старих моделей.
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
    """Порожня alembic_version означає, що prestart.sh не відпрацював."""
    async with engine.connect() as conn:
        result = await conn.execute(text("SELECT version_num FROM alembic_version"))
        versions = [row[0] for row in result]
    assert len(versions) == 1, f"очікували одну ревізію, отримали {versions}"


async def test_columns_the_application_writes_actually_exist():
    """
    Колонки, яких колись бракувало в міграціях. Без них панель бригадира
    падає не на старті, а в середині зміни — на першому ж записі.
    """
    expected = {
        "workers": {"pin_code", "tg_chat_id", "hourly_rate", "is_hidden", "password_hash"},
        "attendances": {"hours", "minutes", "absence_reason", "edited_by_id"},
        "work_logs": {"battery_name", "is_defect", "time_period"},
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
    Два різні ondelete, і плутати їх не можна.

    WorkLog.shift_id — CASCADE: без нього нічне прибирання старих змін
    (cleanup_old_shifts) падало з ForeignKeyViolation щоночі.
    WorkLog.worker_id — SET NULL: виробіток звільненого працівника має
    лишитися у звітах, за нього нараховували зарплату.
    """
    async with engine.connect() as conn:
        fks = await conn.run_sync(lambda sync: inspect(sync).get_foreign_keys("work_logs"))

    rules = {
        fk["constrained_columns"][0]: (fk["options"] or {}).get("ondelete", "").upper()
        for fk in fks
    }

    assert rules.get("shift_id") == "CASCADE", f"work_logs.shift_id: {rules.get('shift_id')!r}"
    assert rules.get("worker_id") == "SET NULL", f"work_logs.worker_id: {rules.get('worker_id')!r}"
