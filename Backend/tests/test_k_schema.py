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
