"""Batch «К»'s schema refuses what it must, and its repairs do what they say.

One class per migration, in the chain order. Each CHECK is tried against a row
it has to throw out and the refusal is asserted by the constraint's NAME --
that name is what `integrity_error_handler` looks up in CONSTRAINT_MESSAGES, so
a refusal from the wrong constraint puts the wrong sentence on the screen.
Rows go in as raw SQL inside a savepoint: the ORM is not the only writer these
rules exist against, and the test's own transaction has to survive each refusal.

Each repair is run the way the deploy runs it, over rows the CHECK would
refuse: the test drops the constraint inside its own transaction (DDL is
transactional in PostgreSQL, and the fixture rolls everything back), plants
the damage, calls the migration's own `repair()` and reads what is left. A
repair checked only against an empty table proves nothing (invariant 10).
"""

import importlib.util
from pathlib import Path
from types import ModuleType
from typing import ClassVar

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from main import CONSTRAINT_MESSAGES

# asyncio_mode is `auto` (pytest.ini), so async tests need no marker of their own.
pytestmark = pytest.mark.db

VERSIONS = Path(__file__).resolve().parent.parent / "alembic" / "versions"


def load(stem: str) -> ModuleType:
    """A migration as a module, read by path the way test_production_schema.py
    reads a3f7d1c5e982 -- `alembic/versions` is not a package."""
    spec = importlib.util.spec_from_file_location(stem, VERSIONS / f"{stem}.py")
    assert spec and spec.loader, stem
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def refusal(db, sql: str, **params) -> str | None:
    """Run `sql` in a savepoint, expect the database to refuse it, and name
    the constraint that did."""
    with pytest.raises(IntegrityError) as caught:
        async with db.begin_nested():
            await db.execute(text(sql), params)
    diag = getattr(caught.value.orig, "diag", None)
    return getattr(diag, "constraint_name", None)


async def accepted(db, sql: str, **params):
    async with db.begin_nested():
        return await db.execute(text(sql), params)


async def one(db, sql: str, **params):
    return (await db.execute(text(sql), params)).scalar_one()


async def run_repair(db, module: ModuleType) -> None:
    """The migration's own repair, on the test's connection and transaction."""
    await db.run_sync(lambda session: module.repair(session.connection()))


class TestExportSkipRange:
    """f2a8c4e6b391, «К-N1»: a Drive-upload pause of several days."""

    NAME = "ck_export_settings_skip_range"

    @pytest.fixture
    async def row(self, db):
        await db.execute(text("INSERT INTO export_settings (id) VALUES (1) ON CONFLICT DO NOTHING"))
        await db.execute(
            text(
                "UPDATE export_settings SET skip_upload_date = NULL, skip_upload_until = NULL "
                "WHERE id = 1"
            )
        )

    async def test_an_end_before_its_start_is_refused(self, db, row):
        name = await refusal(
            db,
            "UPDATE export_settings SET skip_upload_date = DATE '2026-09-14', "
            "skip_upload_until = DATE '2026-09-13' WHERE id = 1",
        )
        assert name == self.NAME

    async def test_an_end_without_a_start_is_refused(self, db, row):
        name = await refusal(
            db, "UPDATE export_settings SET skip_upload_until = DATE '2026-09-14' WHERE id = 1"
        )
        assert name == self.NAME

    async def test_one_day_a_range_and_no_pause_are_accepted(self, db, row):
        for start, end in (
            ("2026-09-14", "2026-09-14"),
            ("2026-09-14", "2026-09-27"),
            ("2026-09-14", None),
            (None, None),
        ):
            await accepted(
                db,
                "UPDATE export_settings SET skip_upload_date = CAST(:s AS date), "
                "skip_upload_until = CAST(:e AS date) WHERE id = 1",
                s=start,
                e=end,
            )

    async def test_the_message_is_the_plans(self):
        assert CONSTRAINT_MESSAGES[self.NAME] == "Кінець паузи не може бути раніше за її початок"

    @pytest.mark.parametrize(
        ("start", "end", "expected"),
        [
            # The plan's repair: the pause ends on the day it starts.
            ("2026-09-14", None, "2026-09-14"),
            ("2026-09-14", "2026-09-10", "2026-09-14"),
            # A valid longer range typed by hand is somebody's decision.
            ("2026-09-14", "2026-09-20", "2026-09-20"),
            # An end with no start never kept a file off the Drive.
            (None, "2026-09-20", None),
        ],
    )
    async def test_the_repair(self, db, row, start, end, expected):
        await db.execute(text(f"ALTER TABLE export_settings DROP CONSTRAINT {self.NAME}"))
        await db.execute(
            text(
                "UPDATE export_settings SET skip_upload_date = CAST(:s AS date), "
                "skip_upload_until = CAST(:e AS date) WHERE id = 1"
            ),
            {"s": start, "e": end},
        )

        await run_repair(db, load("f2a8c4e6b391_export_skip_range"))

        found = await one(db, "SELECT skip_upload_until::text FROM export_settings WHERE id = 1")
        assert found == expected

    def test_a_hand_typed_date_is_read_both_ways(self):
        migration = load("f2a8c4e6b391_export_skip_range")
        assert str(migration._read_date("2026-09-14")) == "2026-09-14"
        assert str(migration._read_date(" 14.09.2026 ")) == "2026-09-14"
        assert migration._read_date("до понеділка") is None


class TestRetentionSettings:
    """a4c6e8f1d257, «К-N5»: four retention windows in one row."""

    # column -> (floor, ceiling, the plan's sentence)
    WINDOWS: ClassVar[dict[str, tuple[int, int, str]]] = {
        "shift_days": (30, 3650, "Зміни зберігаються щонайменше 30 днів"),
        "worker_journal_days": (30, 3650, "Журнал працівника зберігається щонайменше 30 днів"),
        "cosmetic_journal_days": (7, 3650, "Косметичні записи журналу — щонайменше 7 днів"),
        "session_history_days": (7, 365, "Історія сеансів — від 7 до 365 днів"),
    }

    @pytest.mark.parametrize("column", list(WINDOWS))
    async def test_each_window_refuses_below_its_floor_and_above_its_ceiling(self, db, column):
        floor, ceiling, sentence = self.WINDOWS[column]
        name = f"ck_retention_settings_{column}"
        # The column name comes from the fixed map above, never from input.
        update = f"UPDATE retention_settings SET {column} = :v WHERE id = 1"  # noqa: S608
        for bad in (floor - 1, ceiling + 1):
            assert await refusal(db, update, v=bad) == name
        for good in (floor, ceiling):
            await accepted(db, update, v=good)
        assert CONSTRAINT_MESSAGES[name] == sentence

    async def test_one_row_only(self, db):
        name = await refusal(db, "INSERT INTO retention_settings (id) VALUES (2)")
        assert name == "ck_retention_settings_singleton"
        assert name in CONSTRAINT_MESSAGES

    async def test_the_row_holds_what_the_code_ran_on(self, db):
        """The deploy changes nothing: the seed is the constants the four
        cleanups read on 11.09.2026, and the env where shift_cleanup reads it."""
        from core.journal_policy import COSMETIC_RETENTION_DAYS, WORKER_JOURNAL_RETENTION_DAYS
        from services.session_cleanup import HISTORY
        from services.shift_cleanup import SHIFT_RETENTION_DAYS

        row = (
            await db.execute(
                text(
                    "SELECT shift_days, worker_journal_days, cosmetic_journal_days, "
                    "session_history_days FROM retention_settings WHERE id = 1"
                )
            )
        ).one()
        assert tuple(row) == (
            SHIFT_RETENTION_DAYS,
            WORKER_JOURNAL_RETENTION_DAYS,
            COSMETIC_RETENTION_DAYS,
            HISTORY.days,
        )

    def test_an_env_below_the_floor_is_clamped_and_nonsense_falls_back(self, monkeypatch):
        migration = load("a4c6e8f1d257_retention_settings")
        monkeypatch.setenv("SHIFT_RETENTION_DAYS", "14")
        assert migration.seeds()["shift_days"] == 30
        monkeypatch.setenv("SHIFT_RETENTION_DAYS", "120")
        assert migration.seeds()["shift_days"] == 120
        monkeypatch.setenv("SHIFT_RETENTION_DAYS", "два місяці")
        assert migration.seeds()["shift_days"] == 60

    async def test_the_repair(self, db):
        await db.execute(
            text(
                "ALTER TABLE retention_settings "
                "DROP CONSTRAINT ck_retention_settings_singleton, "
                "DROP CONSTRAINT ck_retention_settings_shift_days, "
                "DROP CONSTRAINT ck_retention_settings_cosmetic_journal_days, "
                "DROP CONSTRAINT ck_retention_settings_session_history_days, "
                "ALTER COLUMN worker_journal_days DROP NOT NULL"
            )
        )
        await db.execute(
            text(
                "UPDATE retention_settings SET shift_days = 10, worker_journal_days = NULL, "
                "cosmetic_journal_days = 5000, session_history_days = 3 WHERE id = 1"
            )
        )
        await db.execute(text("INSERT INTO retention_settings (id) VALUES (2)"))

        await run_repair(db, load("a4c6e8f1d257_retention_settings"))

        rows = (
            await db.execute(
                text(
                    "SELECT id, shift_days, worker_journal_days, cosmetic_journal_days, "
                    "session_history_days FROM retention_settings ORDER BY id"
                )
            )
        ).all()
        # The second row goes; 10 and 3 rise to their floors, 5000 falls to
        # its ceiling, and the empty journal window takes the seed.
        assert [tuple(r) for r in rows] == [(1, 30, 60, 3650, 7)]


class TestWorkerUiToggles:
    """b5d7f9a2c368, «К-N11»: the two roster lists as a person's own setting.

    No named constraint here, so nothing to find in CONSTRAINT_MESSAGES: what
    the schema promises is NOT NULL and a default of «show».
    """

    async def test_a_new_row_shows_both_lists(self, db, make_worker):
        person = await make_worker("sub_admin")
        await accepted(db, "INSERT INTO worker_ui_settings (worker_id) VALUES (:w)", w=person.id)
        row = (
            await db.execute(
                text(
                    "SELECT show_present, show_absent FROM worker_ui_settings WHERE worker_id = :w"
                ),
                {"w": person.id},
            )
        ).one()
        assert tuple(row) == (True, True)

    async def test_an_empty_switch_is_refused(self, db, make_worker):
        person = await make_worker("sub_admin")
        with pytest.raises(IntegrityError):
            async with db.begin_nested():
                await db.execute(
                    text(
                        "INSERT INTO worker_ui_settings (worker_id, show_absent) VALUES (:w, NULL)"
                    ),
                    {"w": person.id},
                )

    async def test_the_repair_fills_empties_and_keeps_a_deliberate_off(self, db, make_worker):
        person = await make_worker("sub_admin")
        await db.execute(
            text(
                "ALTER TABLE worker_ui_settings "
                "ALTER COLUMN show_present DROP NOT NULL, ALTER COLUMN show_absent DROP NOT NULL"
            )
        )
        await db.execute(
            text(
                "INSERT INTO worker_ui_settings (worker_id, show_present, show_absent) "
                "VALUES (:w, NULL, false)"
            ),
            {"w": person.id},
        )

        await run_repair(db, load("b5d7f9a2c368_worker_ui_toggles"))

        row = (
            await db.execute(
                text(
                    "SELECT show_present, show_absent FROM worker_ui_settings WHERE worker_id = :w"
                ),
                {"w": person.id},
            )
        ).one()
        assert tuple(row) == (True, False)


class TestSlotTempo:
    """c7e9b1d3f479, «К-N12»: one announcement read slower than the rest."""

    NAME = "ck_announcement_slots_tempo"

    @pytest.fixture
    async def slot(self, db) -> int:
        return await one(
            db,
            "INSERT INTO announcement_slots (time, text) "
            "VALUES (TIME '10:20', 'Перевірка темпу') RETURNING id",
        )

    @pytest.mark.parametrize("bad", [59, 111, 0, -100])
    async def test_a_tempo_outside_the_range_is_refused(self, db, slot, bad):
        name = await refusal(
            db, "UPDATE announcement_slots SET tempo = :v WHERE id = :i", v=bad, i=slot
        )
        assert name == self.NAME

    @pytest.mark.parametrize("good", [60, 110, 95, None])
    async def test_the_bounds_and_the_general_tempo_are_accepted(self, db, slot, good):
        await accepted(db, "UPDATE announcement_slots SET tempo = :v WHERE id = :i", v=good, i=slot)

    async def test_a_new_slot_asks_for_no_tempo_of_its_own(self, db, slot):
        """NULL is «як загальний», so a slot nobody edited follows the plant-wide
        knob — including when that knob later moves."""
        assert await one(db, "SELECT tempo FROM announcement_slots WHERE id = :i", i=slot) is None

    def test_the_message_is_the_plans(self):
        assert CONSTRAINT_MESSAGES[self.NAME] == (
            "Темп мовлення цього оголошення — від 60 до 110 %, або порожньо (як загальний)"
        )

    async def test_the_repair_clamps_into_the_range_and_leaves_the_rest(self, db, slot):
        await db.execute(text(f"ALTER TABLE announcement_slots DROP CONSTRAINT {self.NAME}"))
        planted = {}
        for label, value in (("надто швидко", 150), ("надто повільно", 30), ("як просили", 90)):
            planted[label] = await one(
                db,
                "INSERT INTO announcement_slots (time, text, tempo) "
                "VALUES (TIME '10:20', :t, :v) RETURNING id",
                t=label,
                v=value,
            )

        await run_repair(db, load("c7e9b1d3f479_slot_tempo"))

        read = "SELECT tempo FROM announcement_slots WHERE id = :i"
        # Somebody wanted the reading changed in that direction; the rule
        # decides only how far it may go. d7a3f9c2e815 clamped the plant-wide
        # knob the same way.
        assert await one(db, read, i=planted["надто швидко"]) == 110
        assert await one(db, read, i=planted["надто повільно"]) == 60
        # A tempo inside the range is somebody's decision, and a slot that
        # asked for nothing keeps asking for nothing.
        assert await one(db, read, i=planted["як просили"]) == 90
        assert await one(db, read, i=slot) is None
