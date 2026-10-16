"""Batch «Ш»'s schema: `retention_windows` refuses what it must, and b9d4e2a7c813
adopts what somebody built by hand.

The shape of `test_k_schema.py`: a CHECK is tried against a row it has to throw
out and the refusal is asserted by the constraint's NAME (the key
`integrity_error_handler` looks the sentence up by). The repair is run the way
the deploy runs it -- the migration's own `apply(conn)` and `revert(conn)`, on
the test's connection, inside the test's own transaction -- over damage
planted first. DDL is transactional in PostgreSQL, so the fixture's rollback
puts the head schema back.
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
STEM = "b9d4e2a7c813_retention_windows"
NAME = "ck_retention_windows_days"


def load(stem: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(stem, VERSIONS / f"{stem}.py")
    assert spec and spec.loader, stem
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def run(db, step: str) -> None:
    """`apply` or `revert`, on the test's connection and transaction."""
    module = load(STEM)
    await db.run_sync(lambda session: getattr(module, step)(session.connection()))


async def rows(db, sql: str) -> list[tuple]:
    return [tuple(r) for r in (await db.execute(text(sql))).all()]


async def one(db, sql: str):
    return (await db.execute(text(sql))).scalar_one()


async def refusal(db, sql: str) -> str | None:
    with pytest.raises(IntegrityError) as caught:
        async with db.begin_nested():
            await db.execute(text(sql))
    return getattr(getattr(caught.value.orig, "diag", None), "constraint_name", None)


async def accepted(db, sql: str) -> None:
    async with db.begin_nested():
        await db.execute(text(sql))


class TestTheCheck:
    async def test_a_window_outside_one_to_ten_years_is_refused(self, db):
        for bad in (0, -5, 3651):
            sql = f"INSERT INTO retention_windows (kind, days) VALUES ('probe', {bad})"  # noqa: S608
            assert await refusal(db, sql) == NAME
        for good in ("NULL", "1", "3650"):
            await accepted(
                db,
                f"INSERT INTO retention_windows (kind, days) VALUES ('p{good}', {good})",  # noqa: S608
            )

    def test_the_message_is_the_plans(self):
        assert CONSTRAINT_MESSAGES[NAME] == "Вікно зберігання — від 1 до 3650 днів або назавжди"

    async def test_head_holds_the_two_technical_rows_and_no_business_one(self, db):
        """What the deploy wrote: sessions and devices at what the code ran on,
        no row for any business kind -- «назавжди» by construction."""
        kinds = {kind for (kind,) in await rows(db, "SELECT kind FROM retention_windows")}
        assert {"sessions", "absent_devices"} <= kinds
        business = {"exported_shifts", "attendance_history", "worker_journal", "cosmetic_journal"}
        assert not kinds & business
        assert await one(db, "SELECT to_regclass('public.retention_settings') IS NULL")


class TestTheMigration:
    async def test_the_round_trip_keeps_the_session_window(self, db):
        await db.execute(text("UPDATE retention_windows SET days = 90 WHERE kind = 'sessions'"))

        await run(db, "revert")

        assert await rows(
            db,
            "SELECT shift_days, worker_journal_days, cosmetic_journal_days, "
            "session_history_days FROM retention_settings",
        ) == [(60, 60, 30, 90)]
        assert await one(db, "SELECT to_regclass('public.retention_windows') IS NULL")

        await run(db, "apply")

        assert await rows(
            db, "SELECT kind, days, changed_by_id FROM retention_windows ORDER BY kind"
        ) == [("absent_devices", 30, None), ("sessions", 90, None)]
        assert await one(db, "SELECT to_regclass('public.retention_settings') IS NULL")

    async def test_forever_on_sessions_goes_down_as_the_longest_the_old_card_allowed(self, db):
        await db.execute(text("UPDATE retention_windows SET days = NULL WHERE kind = 'sessions'"))

        await run(db, "revert")

        assert await one(db, "SELECT session_history_days FROM retention_settings") == 365

    async def test_a_database_without_retention_settings_seeds_thirty(self, db):
        await run(db, "revert")
        await db.execute(text("DROP TABLE retention_settings"))
        await db.execute(text("DROP TABLE IF EXISTS retention_windows"))

        await run(db, "apply")

        assert await rows(db, "SELECT kind, days FROM retention_windows ORDER BY kind") == [
            ("absent_devices", 30),
            ("sessions", 30),
        ]

    async def test_a_hand_made_table_is_adopted(self, db, make_worker):
        """A text `days`, a 0, a word, a business window typed by hand, a twin,
        a row with no kind, an author who does not exist, a key on `id`."""
        person = await make_worker("super_admin")
        await run(db, "revert")
        await db.execute(text("UPDATE retention_settings SET session_history_days = 45"))
        await db.execute(
            text(
                "CREATE TABLE retention_windows (id SERIAL PRIMARY KEY, kind TEXT, days TEXT, "
                "changed_by_id TEXT)"
            )
        )
        await db.execute(
            text(
                "INSERT INTO retention_windows (kind, days, changed_by_id) VALUES "
                "('sessions', '90', NULL), "
                "('exported_shifts', '60', :me), "
                "('worker_journal', 'назавжди', NULL), "
                "('cosmetic_journal', '0', '999999'), "
                "(' old_kind ', ' 14 ', :me), "
                "('old_kind', '15', NULL), "
                "(NULL, '7', NULL)"
            ),
            {"me": str(person.id)},
        )

        await run(db, "apply")

        found = await rows(
            db, "SELECT kind, days, changed_by_id FROM retention_windows ORDER BY kind"
        )
        assert found == [
            # The technical two take what the code ran on, not the hand value.
            ("absent_devices", 30, None),
            # Never chosen on the site: «назавжди», the author kept.
            ("cosmetic_journal", None, None),
            ("exported_shifts", None, person.id),
            # Trimmed, read as 14, the twin dropped; unknown to the registry,
            # kept for the log to name.
            ("old_kind", 14, person.id),
            ("sessions", 45, None),
            ("worker_journal", None, None),
        ]
        # And constrained like a table the migration made.
        assert await refusal(db, "UPDATE retention_windows SET days = 0") == NAME
        types = dict(
            await rows(
                db,
                "SELECT column_name, data_type FROM information_schema.columns "
                "WHERE table_name = 'retention_windows'",
            )
        )
        assert types["days"] == "integer"
        assert types["changed_by_id"] == "integer"
        assert types["changed_at"] == "timestamp with time zone"
        assert await one(
            db,
            "SELECT count(*) FROM pg_constraint WHERE conrelid = 'retention_windows'::regclass "
            "AND contype = 'f'",
        )
