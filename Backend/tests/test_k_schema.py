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

from core.permissions import PERMISSION_LABELS, Permission
from core.role_registry import BUILTIN_ROLES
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
        """The deploy changed nothing: the seed is the values the four cleanups
        read on 11.09.2026. Three of those constants left the code with «Ш-1»
        (16.10.2026), so the migration's own spelled-out seeds stand in for
        them; the sessions window is still the constant its purge falls back to."""
        from services.session_cleanup import HISTORY

        seeds = load("a4c6e8f1d257_retention_settings").seeds()

        row = (
            await db.execute(
                text(
                    "SELECT shift_days, worker_journal_days, cosmetic_journal_days, "
                    "session_history_days FROM retention_settings WHERE id = 1"
                )
            )
        ).one()
        assert tuple(row) == (
            seeds["shift_days"],
            seeds["worker_journal_days"],
            seeds["cosmetic_journal_days"],
            HISTORY.days,
        )
        assert seeds["session_history_days"] == HISTORY.days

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


class TestArchiveReasonAndTrialOutcome:
    """d8f1a3c5e580, «К-N16»: why somebody is in the archive, and how a trial ended.

    The one non-additive migration of the batch — `ck_trainee_promotions_resolved`
    is dropped and written again — so what is pinned here is the rule it
    installs: a closed trial names its foreman and its moment, and names a post
    only when there is a post to name.
    """

    REASON = "ck_workers_archive_reason"
    REASON_ARCHIVED = "ck_workers_archive_reason_archived"
    OUTCOME = "ck_trainee_promotions_outcome"
    RESOLVED = "ck_trainee_promotions_resolved"

    async def _archived(self, db, make_worker, reason=None):
        person = await make_worker("worker")
        await db.execute(
            text("UPDATE workers SET archived_at = now(), archive_reason = :r WHERE id = :i"),
            {"r": reason, "i": person.id},
        )
        return person

    async def _question(self, db, make_worker, **answered):
        """A trial question on somebody, open unless `answered` says otherwise."""
        person = await make_worker("worker")
        columns = {
            "resolved_at": None,
            "resolved_by_name": None,
            "chosen_spec": None,
            "outcome": None,
        } | answered
        row_id = await one(
            db,
            "INSERT INTO trainee_promotions (worker_id, worker_name, spec_code, "
            "qualifying_days, ended_on, resolved_at, resolved_by_name, chosen_spec, outcome) "
            "VALUES (:w, :n, 'trainee', 5, DATE '2026-09-01', :resolved_at, :resolved_by_name, "
            ":chosen_spec, :outcome) RETURNING id",
            w=person.id,
            n=person.full_name,
            **columns,
        )
        return row_id, person

    async def _unconstrain(self, db):
        """The four rules off, so the repair can be run over what they refuse."""
        await db.execute(
            text(
                "ALTER TABLE workers DROP CONSTRAINT ck_workers_archive_reason, "
                "DROP CONSTRAINT ck_workers_archive_reason_archived"
            )
        )
        await db.execute(
            text(
                "ALTER TABLE trainee_promotions "
                "DROP CONSTRAINT ck_trainee_promotions_resolved, "
                "DROP CONSTRAINT ck_trainee_promotions_outcome"
            )
        )

    async def test_a_third_reason_for_the_archive_is_refused(self, db, make_worker):
        person = await self._archived(db, make_worker)
        name = await refusal(
            db, "UPDATE workers SET archive_reason = 'пішов сам' WHERE id = :i", i=person.id
        )
        assert name == self.REASON

    async def test_both_reasons_are_accepted_for_an_archived_person(self, db, make_worker):
        person = await self._archived(db, make_worker)
        for code in ("dismissed", "internship_failed"):
            await accepted(
                db, "UPDATE workers SET archive_reason = :c WHERE id = :i", c=code, i=person.id
            )

    async def test_a_reason_for_somebody_still_at_work_is_refused(self, db, make_worker):
        person = await make_worker("worker")
        name = await refusal(
            db, "UPDATE workers SET archive_reason = 'dismissed' WHERE id = :i", i=person.id
        )
        assert name == self.REASON_ARCHIVED

    async def test_a_failed_trial_closes_with_no_post(self, db, make_worker):
        row, _ = await self._question(db, make_worker)
        await accepted(
            db,
            "UPDATE trainee_promotions SET resolved_at = now(), "
            "resolved_by_name = 'Бригадир Зразковий', outcome = 'failed' WHERE id = :i",
            i=row,
        )

    async def test_a_promotion_still_names_its_post(self, db, make_worker):
        row, _ = await self._question(db, make_worker)
        name = await refusal(
            db,
            "UPDATE trainee_promotions SET resolved_at = now(), "
            "resolved_by_name = 'Бригадир Зразковий', outcome = 'promoted' WHERE id = :i",
            i=row,
        )
        assert name == self.RESOLVED

    async def test_a_question_nobody_answered_carries_no_result(self, db, make_worker):
        row, _ = await self._question(db, make_worker)
        name = await refusal(
            db, "UPDATE trainee_promotions SET outcome = 'failed' WHERE id = :i", i=row
        )
        assert name == self.RESOLVED

    async def test_an_unknown_result_is_refused(self, db, make_worker):
        row, _ = await self._question(db, make_worker)
        # Closed properly in every other respect, so the only rule left to
        # break is the one about the word itself.
        name = await refusal(
            db,
            "UPDATE trainee_promotions SET resolved_at = now(), "
            "resolved_by_name = 'Бригадир Зразковий', chosen_spec = 'welder', "
            "outcome = 'провалив' WHERE id = :i",
            i=row,
        )
        assert name == self.OUTCOME

    def test_the_messages_are_the_plans(self):
        assert CONSTRAINT_MESSAGES[self.REASON] == (
            "Причина архівації — «звільнено» або «не пройшов стажування»"
        )
        assert CONSTRAINT_MESSAGES[self.REASON_ARCHIVED] == (
            "Причину архівації вказують лише для архівованого працівника"
        )
        assert CONSTRAINT_MESSAGES[self.OUTCOME] == "Невідомий результат стажування"
        assert CONSTRAINT_MESSAGES[self.RESOLVED] == (
            "Стажування закривають разом: хто, коли і результат; посаду вказують, "
            "якщо стажера підвищено"
        )

    async def test_the_repair_reads_the_words_a_person_types(self, db, make_worker):
        await self._unconstrain(db)
        spoken = await self._archived(db, make_worker, "звільнено")
        puzzling = await self._archived(db, make_worker, "пішов сам")
        working = await make_worker("worker")
        await db.execute(
            text("UPDATE workers SET archive_reason = 'dismissed' WHERE id = :i"),
            {"i": working.id},
        )
        closed, _ = await self._question(
            db,
            make_worker,
            resolved_at="2026-09-02 09:00+03",
            resolved_by_name="Бригадир Зразковий",
            chosen_spec="welder",
        )
        asked, _ = await self._question(db, make_worker, outcome="не пройшов")

        await run_repair(db, load("d8f1a3c5e580_archive_reason"))

        reason = "SELECT archive_reason FROM workers WHERE id = :i"
        assert await one(db, reason, i=spoken.id) == "dismissed"
        assert await one(db, reason, i=puzzling.id) is None
        # The reason goes and the person stays at work: archiving them is a
        # decision nobody pressed.
        assert await one(db, reason, i=working.id) is None
        assert await one(db, "SELECT archived_at FROM workers WHERE id = :i", i=working.id) is None
        result = "SELECT outcome FROM trainee_promotions WHERE id = :i"
        assert await one(db, result, i=closed) == "promoted"
        assert await one(db, result, i=asked) is None

    async def test_a_closed_question_nobody_can_read_goes_back_on_the_tablet(self, db, make_worker):
        await self._unconstrain(db)
        # Closed with nobody's name on it and no post: the migration cannot
        # invent who decided or what was decided, so it asks again.
        half, _ = await self._question(db, make_worker, resolved_at="2026-09-02 09:00+03")
        # The same, for somebody who already has an open question. One open row
        # per person is the partial unique index's rule, so this one goes.
        twice, crowded = await self._question(db, make_worker, resolved_at="2026-09-02 09:00+03")
        await db.execute(
            text(
                "INSERT INTO trainee_promotions (worker_id, worker_name, spec_code, "
                "qualifying_days, ended_on) VALUES (:w, :n, 'trainee', 5, DATE '2026-09-03')"
            ),
            {"w": crowded.id, "n": crowded.full_name},
        )

        await run_repair(db, load("d8f1a3c5e580_archive_reason"))

        assert (
            await one(db, "SELECT resolved_at FROM trainee_promotions WHERE id = :i", i=half)
            is None
        )
        assert await one(db, "SELECT count(*) FROM trainee_promotions WHERE id = :i", i=twice) == 0
        assert (
            await one(
                db, "SELECT count(*) FROM trainee_promotions WHERE worker_id = :w", w=crowded.id
            )
            == 1
        )


class TestNotificationPrefs:
    """e9a2b4d6f691, «К-N17»: which notifications one person wants."""

    NAME = "ck_worker_notification_prefs_mode"

    async def _unconstrain(self, db):
        """The key, the foreign key and the CHECK off, for the repair's sake."""
        await db.execute(
            text(
                "ALTER TABLE worker_notification_prefs "
                "DROP CONSTRAINT worker_notification_prefs_pkey, "
                "DROP CONSTRAINT fk_worker_notification_prefs_worker_id, "
                "DROP CONSTRAINT ck_worker_notification_prefs_mode, "
                "ALTER COLUMN mode DROP NOT NULL, ALTER COLUMN muted_kinds DROP NOT NULL"
            )
        )

    async def test_a_fourth_mode_is_refused(self, db, make_worker):
        person = await make_worker("sub_admin")
        name = await refusal(
            db,
            "INSERT INTO worker_notification_prefs (worker_id, mode) VALUES (:w, 'колись')",
            w=person.id,
        )
        assert name == self.NAME

    async def test_the_three_modes_are_accepted(self, db, make_worker):
        person = await make_worker("sub_admin")
        await accepted(
            db, "INSERT INTO worker_notification_prefs (worker_id) VALUES (:w)", w=person.id
        )
        for mode in ("all", "important", "off"):
            await accepted(
                db,
                "UPDATE worker_notification_prefs SET mode = :m WHERE worker_id = :w",
                m=mode,
                w=person.id,
            )

    async def test_a_row_nobody_made_is_everything_unmuted(self, db, make_worker):
        person = await make_worker("sub_admin")
        await accepted(
            db, "INSERT INTO worker_notification_prefs (worker_id) VALUES (:w)", w=person.id
        )
        row = (
            await db.execute(
                text(
                    "SELECT mode, muted_kinds FROM worker_notification_prefs WHERE worker_id = :w"
                ),
                {"w": person.id},
            )
        ).one()
        assert tuple(row) == ("all", [])

    async def test_the_preference_goes_with_the_card(self, db, make_worker):
        person = await make_worker("sub_admin")
        await db.execute(
            text("INSERT INTO worker_notification_prefs (worker_id) VALUES (:w)"),
            {"w": person.id},
        )
        await db.execute(text("DELETE FROM workers WHERE id = :w"), {"w": person.id})
        assert (
            await one(
                db,
                "SELECT count(*) FROM worker_notification_prefs WHERE worker_id = :w",
                w=person.id,
            )
            == 0
        )

    def test_the_message_is_the_plans(self):
        assert CONSTRAINT_MESSAGES[self.NAME] == (
            "Режим сповіщень — «усі», «лише важливі» або «вимкнено»"
        )

    async def test_the_repair(self, db, make_worker):
        await self._unconstrain(db)
        person = await make_worker("sub_admin")
        other = await make_worker("sub_admin")
        empty = await make_worker("sub_admin")
        await db.execute(
            text(
                "INSERT INTO worker_notification_prefs "
                "(worker_id, mode, muted_kinds, updated_at) VALUES "
                "(:p, 'вимкнено', ARRAY['draft_reminder'], TIMESTAMPTZ '2026-09-01 10:00+03'), "
                "(:p, 'усі', NULL, TIMESTAMPTZ '2026-09-05 10:00+03'), "
                "(:o, 'колись', ARRAY['low_stock'], TIMESTAMPTZ '2026-09-02 10:00+03'), "
                "(:e, NULL, ARRAY['shift_closed'], TIMESTAMPTZ '2026-09-04 10:00+03'), "
                "(999999, 'off', ARRAY['backup_ok'], TIMESTAMPTZ '2026-09-03 10:00+03')"
            ),
            {"p": person.id, "o": other.id, "e": empty.id},
        )

        await run_repair(db, load("e9a2b4d6f691_notification_prefs"))

        rows = {
            worker_id: (mode, muted)
            for worker_id, mode, muted in (
                await db.execute(
                    text("SELECT worker_id, mode, muted_kinds FROM worker_notification_prefs")
                )
            ).all()
        }
        # The row for a card that is gone would have failed the foreign key and
        # taken the whole deploy with it.
        assert 999999 not in rows
        # Two rows for one person collapse to the one saved last, «усі» read as
        # the code it means, and an undefined list becomes an empty one.
        assert rows[person.id] == ("all", [])
        # A mode nothing recognises becomes what that account was already
        # getting, rather than a silence nobody asked for -- and so does no
        # mode at all, which the NOT NULL below would otherwise stop on.
        assert rows[other.id] == ("all", ["low_stock"])
        assert rows[empty.id] == ("all", ["shift_closed"])


class TestViewAsOther:
    """f1b3c5e7a802, «К-N15»: two bundles may see the site as somebody else.

    One when the file was written, two since the owner answered on the evening
    of 12.09.2026 («К-N15b»): «Директор» holds the key as well, which is also
    what lets him untick it.
    """

    RIGHT = "view_as_other"

    def migration(self) -> ModuleType:
        return load("f1b3c5e7a802_view_as_other")

    def test_the_migration_names_the_bundle_the_image_ships(self):
        """The migration spells its strings out and imports nothing from
        `core.*`, which is the doctrine -- and exactly the arrangement in
        which two copies drift apart without a word."""
        migration = self.migration()

        assert Permission.VIEW_AS_OTHER.value == migration.VIEW_AS_OTHER
        assert migration.BUILTIN_HOLDERS == ["super_admin", "programmer"]
        holders = {
            code
            for code, record in BUILTIN_ROLES.items()
            if Permission.VIEW_AS_OTHER in record.permissions
        }
        # The file is frozen at what the image shipped on 12.09.2026; the
        # third holder came with d4a8f2c6e917 («Х-1», 07.10.2026), when
        # «Керівник зміни» took the director's keys one rung lower.
        assert holders == {*migration.BUILTIN_HOLDERS, "shift_lead"}

    def test_the_right_carries_the_plans_label(self):
        assert PERMISSION_LABELS[Permission.VIEW_AS_OTHER] == "Дивиться сайт очима іншого"

    def test_the_right_was_appended_and_keeps_its_column(self):
        """PERMISSION_ORDER is declaration order and that order is the column
        order of the rights matrix: appended, every column the director
        already knows stays where he last saw it.

        This right was the last column until «П-8» (20.09.2026) appended
        `erase_labels` behind it, batch «Р» appended three more on 24.09.2026,
        batch «С» one on 27.09.2026, batch «У» one on 02.10.2026 and batch «Х»
        two on 07.10.2026 — the same rule applied every time. So
        the pin is no longer «view-as is last» but «view-as kept its column and
        nothing was inserted in front of it»: every right added since is behind
        it, each where the day it was added put it.
        """
        assert list(Permission)[-9:] == [
            Permission.VIEW_AS_OTHER,
            Permission.ERASE_LABELS,
            Permission.ASSIGN_TRADE_POSTS,
            Permission.MANAGE_PRINTERS,
            Permission.VIEW_ACTION_LOGS,
            Permission.MANAGE_DEVICES,
            Permission.ASSIGN_EXTERNAL_POSTS,
            Permission.LEAD_EVERYONE,
            Permission.LEAD_OUTSIDE_TRADES,
        ]

    async def test_only_the_bundles_of_rank_five_and_up_hold_it(self, db):
        """Rank 6 when this file was written, rank 5 and up since d4a8f2c6e917
        («Х-1», 07.10.2026): `role_service` refuses to put this code on a bundle
        below rank 5, so seeding one would plant a row nobody can use."""
        rows = await db.execute(
            text("SELECT role_code FROM role_permissions WHERE permission_code = :r"),
            {"r": self.RIGHT},
        )
        assert set(rows.scalars().all()) == {"super_admin", "programmer", "shift_lead"}

    async def test_the_seed_may_run_twice(self, db):
        """ON CONFLICT DO NOTHING: a re-run, or a director who ticked the right
        himself between a deploy and a rollback, must not meet
        uq_role_permissions_role_perm and stop the backend from starting."""
        migration = self.migration()
        arm = {"rights": migration.RIGHTS, "codes": migration.BUILTIN_HOLDERS}

        assert await one(db, migration.BUILTIN_ARM, **arm) == 0

        await db.execute(
            text("DELETE FROM role_permissions WHERE permission_code = :r"), {"r": self.RIGHT}
        )
        assert await one(db, migration.BUILTIN_ARM, **arm) == 2

    async def test_the_arm_passes_over_a_code_that_is_no_longer_builtin(self, db):
        """A row under a builtin code that is not the image's is somebody's own
        bundle -- the guard a3f7d1c5e982 put on its own arm, and the reason a
        migration may not hand full authority to whoever happens to wear it."""
        migration = self.migration()
        await db.execute(
            text("DELETE FROM role_permissions WHERE permission_code = :r"), {"r": self.RIGHT}
        )
        await db.execute(
            text("UPDATE roles SET is_builtin = false WHERE code = ANY(:codes)"),
            {"codes": migration.BUILTIN_HOLDERS},
        )

        added = await one(
            db, migration.BUILTIN_ARM, rights=migration.RIGHTS, codes=migration.BUILTIN_HOLDERS
        )

        assert added == 0
        assert (
            await one(
                db,
                "SELECT count(*) FROM role_permissions WHERE permission_code = :r",
                r=self.RIGHT,
            )
            == 0
        )
