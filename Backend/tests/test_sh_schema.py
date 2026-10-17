"""Batch «Ш»'s schema: `retention_windows` refuses what it must, and b9d4e2a7c813
adopts what somebody built by hand; f3a8c6d2e914 («Ш-6») does the same for
`voided_attendances`, the payout void and the archive reason.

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


# ==============================================================================
# f3a8c6d2e914 («Ш-6»): voided history, the payout void, the `duplicate` literal
# ==============================================================================

VOIDED_STEM = "f3a8c6d2e914_voided_history"
LIVE_UNIQUE = "uq_paid_days_worker_date_live"


async def run_voided(db, step: str) -> None:
    module = load(VOIDED_STEM)
    await db.run_sync(lambda session: getattr(module, step)(session.connection()))


async def a_receipt(db, worker_id: int, day: str, *, voided: bool = False) -> int:
    """One payout with one day line, voided or live, by plain SQL."""
    payout_id = (
        await db.execute(
            text(
                "INSERT INTO payouts (worker_id, worker_name, rate_high, rate_low, total_amount, "
                "voided_at, voided_by_name) VALUES (:w, 'Отримувач', 200, 160, 1280, "
                "CASE WHEN :v THEN now() END, :by) RETURNING id"
            ),
            {"w": worker_id, "v": voided, "by": "Касир" if voided else None},
        )
    ).scalar_one()
    await db.execute(
        text(
            "INSERT INTO paid_days (payout_id, worker_id, work_date, hours, amount, voided_at) "
            "VALUES (:p, :w, CAST(:d AS date), 8, 1280, CASE WHEN :v THEN now() END)"
        ),
        {"p": payout_id, "w": worker_id, "d": day, "v": voided},
    )
    return payout_id


class TestTheVoidedHistoryMigration:
    async def test_the_round_trip(self, db, make_worker, capsys):
        """Down: the marks and the voided receipts go (named), the constraint
        and the two-word CHECK come back. Up: the duplicate is read back from
        its journal line and the partial index is in place again."""
        person = await make_worker("worker")
        twice = await make_worker("worker", archived_at=None)
        await db.execute(
            text(
                "UPDATE workers SET archived_at = now(), archive_reason = 'duplicate' WHERE id = :i"
            ),
            {"i": twice.id},
        )
        await db.execute(
            text(
                "INSERT INTO worker_journal (worker_id, actor_name, action_type, details) "
                "VALUES (:i, 'Кадровик', 'archive', 'Архівовано як дубль реєстрації: ''X'' (№1).')"
            ),
            {"i": twice.id},
        )
        await db.execute(
            text(
                "INSERT INTO voided_attendances (worker_id, original_id, work_date, "
                "voided_by_name, reason) VALUES (:w, 7, DATE '2026-10-01', 'Директор', "
                "'reset_worker')"
            ),
            {"w": person.id},
        )
        await a_receipt(db, person.id, "2026-10-01", voided=True)
        live = await a_receipt(db, person.id, "2026-10-01")

        await run_voided(db, "revert")

        log = capsys.readouterr().out
        assert "Буде втрачено скинутих відміток: 1" in log
        assert "Буде видалено скасованих виплат: 1" in log
        assert await one(db, "SELECT to_regclass('public.voided_attendances') IS NULL")
        receipts = (
            await db.execute(text("SELECT id FROM payouts WHERE worker_id = :w"), {"w": person.id})
        ).all()
        assert [r[0] for r in receipts] == [live]
        assert await one(
            db, "SELECT count(*) FROM pg_constraint WHERE conname = 'uq_paid_days_worker_date'"
        )
        assert (
            await one(
                db,
                "SELECT count(*) FROM information_schema.columns WHERE column_name = 'voided_at' "
                "AND table_name IN ('payouts', 'paid_days')",
            )
            == 0
        )
        reason = (
            await db.execute(
                text("SELECT archive_reason FROM workers WHERE id = :i"), {"i": twice.id}
            )
        ).scalar_one()
        assert reason is None

        await run_voided(db, "apply")

        reason = (
            await db.execute(
                text("SELECT archive_reason FROM workers WHERE id = :i"), {"i": twice.id}
            )
        ).scalar_one()
        assert reason == "duplicate"
        assert await one(
            db,
            f"SELECT count(*) FROM pg_indexes WHERE indexname = '{LIVE_UNIQUE}' "  # noqa: S608
            "AND indexdef LIKE '%WHERE (voided_at IS NULL)%'",
        )
        assert await one(
            db,
            "SELECT convalidated FROM pg_constraint WHERE conname = 'ck_workers_archive_reason'",
        )

    async def test_a_hand_made_voided_table_with_a_text_audit_is_adopted(self, db, capsys):
        await run_voided(db, "revert")
        await db.execute(
            text(
                "CREATE TABLE voided_attendances (original_id INTEGER, work_date DATE, "
                "audit TEXT, voided_by_name TEXT, reason TEXT)"
            )
        )
        await db.execute(
            text(
                "INSERT INTO voided_attendances (original_id, work_date, audit, voided_by_name, "
                "reason) VALUES "
                "(1, DATE '2026-10-01', 'не json', 'Директор', 'reset_day'), "
                "(2, DATE '2026-10-01', '{\"new_hours\": 9}', 'Директор', NULL), "
                "(3, NULL, NULL, NULL, 'reset_worker')"
            )
        )

        await run_voided(db, "apply")

        log = capsys.readouterr().out
        assert "слід правок «не json» не є JSON" in log
        assert "причина порожньо невідома" in log
        found = await rows(
            db,
            "SELECT original_id, audit::text, reason, work_date IS NOT NULL, voided_by_name "
            "FROM voided_attendances ORDER BY original_id",
        )
        assert found == [
            (1, "[]", "reset_day", True, "Директор"),
            (2, '[{"new_hours": 9}]', "reset_worker", True, "Директор"),
            (3, "[]", "reset_worker", True, ""),
        ]
        types = dict(
            await rows(
                db,
                "SELECT column_name, data_type FROM information_schema.columns "
                "WHERE table_name = 'voided_attendances'",
            )
        )
        assert types["audit"] == "jsonb"
        assert types["hours"] == "integer"
        assert (
            await refusal(
                db,
                "INSERT INTO voided_attendances (original_id, work_date, voided_by_name, reason) "
                "VALUES (4, CURRENT_DATE, 'x', 'deleted')",
            )
            == "ck_voided_attendances_reason"
        )

    async def test_a_text_voided_at_on_payouts_is_read_and_the_days_follow(
        self, db, make_worker, capsys
    ):
        person = await make_worker("worker")
        await run_voided(db, "revert")
        await db.execute(text("ALTER TABLE payouts ADD COLUMN voided_at TEXT"))
        ids = []
        for day, stamp in (
            ("2026-10-01", "2026-10-02 10:00"),
            ("2026-10-03", "так"),
            ("2026-10-04", None),
        ):
            payout_id = (
                await db.execute(
                    text(
                        "INSERT INTO payouts (worker_id, worker_name, rate_high, rate_low, "
                        "total_amount, voided_at) VALUES (:w, 'Отримувач', 200, 160, 1280, :s) "
                        "RETURNING id"
                    ),
                    {"w": person.id, "s": stamp},
                )
            ).scalar_one()
            await db.execute(
                text(
                    "INSERT INTO paid_days (payout_id, worker_id, work_date, hours, amount) "
                    "VALUES (:p, :w, CAST(:d AS date), 8, 1280)"
                ),
                {"p": payout_id, "w": person.id, "d": day},
            )
            ids.append(payout_id)

        await run_voided(db, "apply")

        log = capsys.readouterr().out
        assert "позначка скасування «так» не є датою" in log
        stamps = await rows(
            db,
            "SELECT p.id, p.voided_at IS NOT NULL, d.voided_at = p.voided_at "
            "FROM payouts p JOIN paid_days d ON d.payout_id = p.id ORDER BY p.id",
        )
        assert [(s[1], s[2]) for s in stamps if s[0] in ids] == [
            (True, True),
            (True, True),
            (False, None),
        ]
        first = (
            await db.execute(
                text("SELECT to_char(voided_at, 'YYYY-MM-DD') FROM payouts WHERE id = :i"),
                {"i": ids[0]},
            )
        ).scalar_one()
        assert first == "2026-10-02"

    async def test_a_check_already_holding_duplicate_and_a_hand_made_index_are_adopted(self, db):
        await run_voided(db, "revert")
        await db.execute(
            text(
                "ALTER TABLE workers DROP CONSTRAINT ck_workers_archive_reason, "
                "ADD CONSTRAINT ck_workers_archive_reason CHECK (archive_reason IS NULL OR "
                "archive_reason IN ('dismissed', 'internship_failed', 'duplicate'))"
            )
        )
        await db.execute(text("ALTER TABLE paid_days ADD COLUMN voided_at TIMESTAMPTZ"))
        await db.execute(
            text(
                f"CREATE UNIQUE INDEX {LIVE_UNIQUE} ON paid_days (worker_id, work_date) "
                "WHERE voided_at IS NULL"
            )
        )
        before = await one(db, f"SELECT '{LIVE_UNIQUE}'::regclass::oid")

        await run_voided(db, "apply")

        assert await one(db, f"SELECT '{LIVE_UNIQUE}'::regclass::oid") == before
        assert (
            await one(
                db, "SELECT count(*) FROM pg_constraint WHERE conname = 'uq_paid_days_worker_date'"
            )
            == 0
        )

    async def test_an_unknown_archive_reason_is_named_and_left_unvalidated(
        self, db, make_worker, capsys
    ):
        person = await make_worker("worker")
        await run_voided(db, "revert")
        await db.execute(text("ALTER TABLE workers DROP CONSTRAINT ck_workers_archive_reason"))
        await db.execute(
            text(
                "UPDATE workers SET archived_at = now(), archive_reason = 'пішов сам' WHERE id = :i"
            ),
            {"i": person.id},
        )

        await run_voided(db, "apply")

        assert "причина архівації «пішов сам» невідома" in capsys.readouterr().out
        assert (
            await one(
                db,
                "SELECT convalidated FROM pg_constraint WHERE conname = 'ck_workers_archive_reason'",
            )
            is False
        )
        # Not valid for the old row, but it bites on every new write.
        assert (
            await refusal(
                db, "UPDATE workers SET archive_reason = 'інше' WHERE archived_at IS NOT NULL"
            )
            == "ck_workers_archive_reason"
        )

    def test_the_messages_are_the_plans(self):
        assert CONSTRAINT_MESSAGES["ck_workers_archive_reason"] == (
            "Причина архівації — «звільнено», «не пройшов стажування» або «дубль реєстрації»"
        )
        assert CONSTRAINT_MESSAGES[LIVE_UNIQUE] == "Цей день уже оплачено — оновіть сторінку"


class TestThePayRatesList:
    """c5e8a2f4d716 («Щ»): the list refuses by name, and each name has its sentence."""

    async def test_an_amount_of_nought_and_a_twin_date_are_refused(self, db):
        rate = await one(db, "SELECT default_pay_rate_id FROM payroll_settings WHERE id = 1")
        started = await one(
            db,
            f"SELECT min(valid_from) FROM pay_rate_amounts WHERE rate_id = {rate}",  # noqa: S608
        )
        zero = f"INSERT INTO pay_rate_amounts (rate_id, amount, valid_from) VALUES ({rate}, 0, DATE '2099-01-01')"  # noqa: S608
        twin = f"INSERT INTO pay_rate_amounts (rate_id, amount, valid_from) VALUES ({rate}, 1, DATE '{started}')"  # noqa: S608
        assert await refusal(db, zero) == "ck_pay_rate_amounts_amount"
        assert await refusal(db, twin) == "uq_pay_rate_amounts_from"
        assert await refusal(db, "INSERT INTO pay_rates (label_uk) VALUES ('ЗВИЧАЙНА')") == (
            "uq_pay_rates_label"
        )

    async def test_a_receipt_carries_both_rates_or_none(self, db):
        half = (
            "INSERT INTO payouts (worker_name, rate_high, total_amount) VALUES ('Пів пари', 200, 0)"
        )
        assert await refusal(db, half) == "ck_payouts_rates"
        await accepted(db, "INSERT INTO payouts (worker_name, total_amount) VALUES ('Без пари', 0)")

    def test_the_messages_are_the_plans(self):
        assert (
            CONSTRAINT_MESSAGES["ck_pay_rate_amounts_amount"] == "Ставка має бути більшою за нуль"
        )
        assert CONSTRAINT_MESSAGES["uq_pay_rates_label"] == "Ставка з такою назвою вже є"
        assert CONSTRAINT_MESSAGES["uq_pay_rate_amounts_from"] == (
            "На цю дату сума для цієї ставки вже задана"
        )
        assert CONSTRAINT_MESSAGES["uq_worker_pay_rates_from"] == (
            "На цю дату особиста ставка вже задана"
        )
        assert "ck_payroll_settings_rate_high" not in CONSTRAINT_MESSAGES
