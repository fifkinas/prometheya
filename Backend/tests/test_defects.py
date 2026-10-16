"""
Recording scrap, and reading it back.

The plant had one boolean and no way to ask why. These tests pin the two rules
the owner set on 18.08.2026 — the amount is mandatory and everything else is
not, and defects come out of output rather than counting as it — plus the one
thing the quality screen must never do: count the same scrap twice because two
foremen wrote it down.
"""

import pytest
from sqlalchemy import select

from core.defects import DEFECT_STAGES, summarise_reasons, summarise_stages
from core.schemas import WorkLogCreate
from database.models import DefectReason, WorkLog
from services import defect_service


class TestTheStageList:
    def test_every_production_phase_is_a_stage(self):
        """
        Derived from TaskType, not copied from it. A phase renamed in one place
        and not the other would let a foreman file a defect against a stage no
        report knows about.
        """
        from database.models import TaskType

        for task in TaskType:
            assert task.value in DEFECT_STAGES

    def test_the_inspection_bench_is_a_stage_too(self):
        """«ВТК» is where a fault is found rather than where work is done —
        nobody records output against it, so it cannot come from TaskType."""
        assert "ВТК" in DEFECT_STAGES


class TestWhatAForemanMaySend:
    def test_a_defect_needs_only_an_amount(self):
        """The owner's rule, exactly: «главное это колво, остальное не обязательное»."""
        log = WorkLogCreate(worker_id=1, task_type="Паяння", amount=3, is_defect=True)
        assert log.defect_reason is None
        assert log.defect_stage is None

    def test_a_defect_may_carry_both_details(self):
        log = WorkLogCreate(
            worker_id=1,
            task_type="Паяння",
            amount=3,
            is_defect=True,
            defect_reason="Погана пайка",
            defect_stage="ВТК",
        )
        assert (log.defect_reason, log.defect_stage) == ("Погана пайка", "ВТК")

    def test_an_empty_choice_is_no_choice(self):
        """A select cleared back to its placeholder posts «» — that is not a cause."""
        log = WorkLogCreate(
            worker_id=1,
            task_type="Паяння",
            amount=3,
            is_defect=True,
            defect_reason="   ",
            defect_stage="",
        )
        assert log.defect_reason is None
        assert log.defect_stage is None

    def test_good_output_may_not_carry_a_reason(self):
        """
        The same rule the CHECK constraint enforces, refused a step earlier so
        the answer names the field instead of the constraint.
        """
        with pytest.raises(ValueError):
            WorkLogCreate(
                worker_id=1,
                task_type="Паяння",
                amount=40,
                is_defect=False,
                defect_reason="Погана пайка",
            )

    def test_an_invented_stage_is_refused(self):
        with pytest.raises(ValueError):
            WorkLogCreate(
                worker_id=1,
                task_type="Паяння",
                amount=3,
                is_defect=True,
                defect_stage="Десь у цеху",
            )


class TestTheReportSummary:
    def test_counts_ride_with_the_names(self):
        text = summarise_reasons(
            [
                {"amount": 2, "reason": "Погана пайка"},
                {"amount": 1, "reason": "Брак елемента"},
                {"amount": 3, "reason": "Погана пайка"},
            ]
        )
        assert text == "Погана пайка (5), Брак елемента (1)"

    def test_nothing_named_prints_nothing(self):
        """
        Blank, not «Не вказано». A plant that has not started filling the field
        in would otherwise get that phrase stamped down every line of every
        report, which teaches the office to stop reading the column.
        """
        assert summarise_reasons([{"amount": 3, "reason": None}]) == ""
        assert summarise_stages([]) == ""


pytestmark = pytest.mark.db


class TestTheDictionary:
    async def test_the_migration_seeded_the_shop_s_own_words(self, db):
        rows = await defect_service.get_defect_reasons(db)
        codes = [r.code for r in rows]
        assert "Погана пайка" in codes
        assert "Інше" in codes

    async def test_a_director_can_add_one(self, db, make_worker):
        director = await make_worker("super_admin")
        created = await defect_service.create_defect_reason(db, "  Тріщина корпусу ", director)
        assert created.code == "Тріщина корпусу"
        assert created.code in [r.code for r in await defect_service.get_defect_reasons(db)]

    async def test_the_same_reason_twice_is_refused_in_ukrainian(self, db, make_worker):
        from core.errors import ConflictError

        director = await make_worker("super_admin")
        await defect_service.create_defect_reason(db, "Тріщина корпусу", director)
        with pytest.raises(ConflictError) as excinfo:
            await defect_service.create_defect_reason(db, "тріщина корпусу", director)
        assert "вже існує" in str(excinfo.value.detail)

    async def test_retiring_hides_it_from_the_dropdown_and_nothing_else(self, db, make_worker):
        """
        The point of recording a cause is comparing this month against last. A
        dictionary edit that reached back into the records would destroy exactly
        that, so retirement touches the list and never the history.
        """
        director = await make_worker("super_admin")
        reason = await defect_service.create_defect_reason(db, "Тріщина корпусу", director)

        await defect_service.set_defect_reason_retired(db, reason.id, True, director)

        assert "Тріщина корпусу" not in [
            r.code for r in await defect_service.get_defect_reasons(db)
        ]
        everything = await defect_service.get_defect_reasons(db, include_retired=True)
        assert "Тріщина корпусу" in [r.code for r in everything]

    async def test_a_retired_reason_can_come_back(self, db, make_worker):
        director = await make_worker("super_admin")
        reason = await defect_service.create_defect_reason(db, "Тріщина корпусу", director)
        await defect_service.set_defect_reason_retired(db, reason.id, True, director)
        await defect_service.set_defect_reason_retired(db, reason.id, False, director)
        assert "Тріщина корпусу" in [r.code for r in await defect_service.get_defect_reasons(db)]

    async def test_the_dictionary_is_not_a_foreign_key(self, db, make_worker, make_shift):
        """
        work_logs stores the chosen text, not a reference. Retiring an entry
        must not be able to orphan or rewrite a record that already names it —
        the record says what was said at the time, permanently.
        """
        director = await make_worker("super_admin")
        foreman = await make_worker("sub_admin")
        worker = await make_worker("worker")
        shift = await make_shift(foreman, status="draft")

        reason = await defect_service.create_defect_reason(db, "Тріщина корпусу", director)
        db.add(
            WorkLog(
                shift_id=shift.id,
                worker_id=worker.id,
                battery_name="6СТ-190",
                task_type="Паяння",
                amount=2,
                is_defect=True,
                defect_reason="Тріщина корпусу",
            )
        )
        await db.flush()

        await defect_service.set_defect_reason_retired(db, reason.id, True, director)

        stored = (
            await db.execute(select(WorkLog).where(WorkLog.shift_id == shift.id))
        ).scalar_one()
        assert stored.defect_reason == "Тріщина корпусу"


class TestDeletingAReason:
    """
    Retiring is for a fault the plant stopped seeing; deleting is for the entry
    that should never have been typed. Both leave the records alone, and these
    tests exist to keep the second one that way — a dictionary edit that could
    reach back into filed defects would destroy the only thing recording a
    cause is for.
    """

    async def test_a_reason_that_is_not_there(self, db, make_worker):
        from core.errors import NotFoundError

        director = await make_worker("super_admin")
        with pytest.raises(NotFoundError) as excinfo:
            await defect_service.delete_reason(db, 10_000, director)
        assert excinfo.value.detail == "Причину браку не знайдено"

    async def test_it_leaves_the_dictionary(self, db, make_worker):
        director = await make_worker("super_admin")
        reason = await defect_service.create_defect_reason(db, "Тріщина корпусу", director)

        gone = await defect_service.delete_reason(db, reason.id, director)

        assert gone["code"] == "Тріщина корпусу"
        everything = await defect_service.get_defect_reasons(db, include_retired=True)
        assert "Тріщина корпусу" not in [r.code for r in everything]

    async def test_a_reason_records_name_is_refused_and_keeps_its_records(
        self, db, make_worker, make_shift
    ):
        """
        «Ш-3» (the owner, 16.10.2026: «ничего не удаляется»). `work_logs.defect_reason`
        is the chosen text and not a reference, so the database would let the
        entry go; the service refuses while any record names it and points at
        retirement, and the record keeps its words either way.
        """
        director = await make_worker("super_admin")
        foreman = await make_worker("sub_admin")
        worker = await make_worker("worker")
        shift = await make_shift(foreman, status="draft")
        shift_id = shift.id

        reason = await defect_service.create_defect_reason(db, "Тріщина корпусу", director)
        db.add(
            WorkLog(
                shift_id=shift_id,
                worker_id=worker.id,
                battery_name="6СТ-190",
                task_type="Паяння",
                amount=2,
                is_defect=True,
                defect_reason="Тріщина корпусу",
            )
        )
        await db.flush()

        from core.errors import ConflictError

        with pytest.raises(ConflictError) as exc:
            await defect_service.delete_reason(db, reason.id, director)

        assert "виведіть її з ужитку" in exc.value.detail
        stored = (
            await db.execute(select(WorkLog).where(WorkLog.shift_id == shift_id))
        ).scalar_one()
        assert stored.defect_reason == "Тріщина корпусу"

    async def test_the_journal_says_what_went(self, db, make_worker):
        from database.models import AdminActionLog

        director = await make_worker("super_admin", full_name="Директор Дмитро")
        reason = await defect_service.create_defect_reason(db, "Тріщина корпусу", director)

        await defect_service.delete_reason(db, reason.id, director)

        res = await db.execute(select(AdminActionLog).where(AdminActionLog.action_type == "Якість"))
        entries = res.scalars().all()
        lines = [e.description for e in entries]
        assert any(line.startswith("Видалено причину браку «Тріщина корпусу»") for line in lines)
        assert all(e.admin_name == "Директор Дмитро" for e in entries)


class TestTheDeleteRoute:
    async def test_a_foreman_may_not_edit_the_dictionary(
        self, db, client, auth_cookie, make_worker
    ):
        """
        The route sits behind MANAGE_SYSTEM like the other two writes. A
        foreman picks reasons from this list all shift; nothing about that
        makes the list his to shorten.
        """
        director = await make_worker("super_admin")
        foreman = await make_worker("sub_admin")
        reason = await defect_service.create_defect_reason(db, "Тріщина корпусу", director)

        resp = await client.delete(
            f"/api/v1/director/quality/reasons/{reason.id}", headers=auth_cookie(foreman)
        )

        assert resp.status_code == 403
        assert "Тріщина корпусу" in [
            r.code for r in await defect_service.get_defect_reasons(db, include_retired=True)
        ]

    async def test_a_director_deletes_it(self, db, client, auth_cookie, make_worker):
        director = await make_worker("super_admin")
        reason = await defect_service.create_defect_reason(db, "Тріщина корпусу", director)

        resp = await client.delete(
            f"/api/v1/director/quality/reasons/{reason.id}", headers=auth_cookie(director)
        )

        assert resp.status_code == 200
        assert resp.json()["data"]["code"] == "Тріщина корпусу"

    async def test_deleting_it_twice_answers_in_ukrainian(
        self, db, client, auth_cookie, make_worker
    ):
        director = await make_worker("super_admin")
        reason = await defect_service.create_defect_reason(db, "Тріщина корпусу", director)
        await defect_service.delete_reason(db, reason.id, director)

        resp = await client.delete(
            f"/api/v1/director/quality/reasons/{reason.id}", headers=auth_cookie(director)
        )

        assert resp.status_code == 404
        assert resp.json()["detail"] == "Причину браку не знайдено"


class TestTheConstraint:
    async def test_the_database_refuses_a_reason_on_good_output(self, db, make_worker, make_shift):
        """
        The backstop for anything that reaches the table without going through
        the schema — a raw insert, a future writer, a migration. Invariant 9:
        the rule lives in the schema, not only in the service layer.
        """
        from sqlalchemy.exc import IntegrityError

        foreman = await make_worker("sub_admin")
        worker = await make_worker("worker")
        shift = await make_shift(foreman, status="draft")

        db.add(
            WorkLog(
                shift_id=shift.id,
                worker_id=worker.id,
                battery_name="6СТ-190",
                task_type="Паяння",
                amount=40,
                is_defect=False,
                defect_reason="Погана пайка",
            )
        )
        with pytest.raises(IntegrityError) as excinfo:
            await db.flush()
        assert "ck_work_logs_defect_fields" in str(excinfo.value)
        await db.rollback()

    async def test_the_constraint_has_a_ukrainian_message(self):
        """Invariant 9: a named constraint with no message answers a foreman in
        English, through a 500-shaped page, about a column he has never heard of."""
        from main import CONSTRAINT_MESSAGES

        assert "ck_work_logs_defect_fields" in CONSTRAINT_MESSAGES
        assert "uq_defect_reasons_code" in CONSTRAINT_MESSAGES


def _log(shift, worker, amount, defect=False, reason=None, stage=None, task="Паяння"):
    return WorkLog(
        shift_id=shift.id,
        worker_id=worker.id,
        battery_name="6СТ-190",
        task_type=task,
        amount=amount,
        is_defect=defect,
        defect_reason=reason,
        defect_stage=stage,
    )


class TestTheQualityAnalytics:
    async def test_defects_subtract_and_the_rate_is_of_everything_built(
        self, db, make_worker, make_shift
    ):
        """The owner's arithmetic end to end: 40 made, 3 bad, 37 and 7.5%."""
        from core.timeutils import today_kyiv

        foreman = await make_worker("sub_admin")
        worker = await make_worker("worker", full_name="Струмілова Л. О.")
        shift = await make_shift(foreman, status="closed")
        db.add_all(
            [
                _log(shift, worker, 40),
                _log(shift, worker, 3, defect=True, reason="Погана пайка", stage="ВТК"),
            ]
        )
        await db.flush()

        data = await defect_service.get_quality_analytics(db, today_kyiv(), today_kyiv())

        assert data["totals"] == {"good": 37, "defect": 3, "defect_rate": 7.5}
        assert data["by_worker"][0]["full_name"] == "Струмілова Л. О."
        assert data["by_worker"][0]["defect"] == 3
        assert data["by_reason"][0] == {
            "reason": "Погана пайка",
            "good": 0,
            "defect": 3,
            "defect_rate": 100.0,
        }
        assert data["by_stage"][0]["stage"] == "ВТК"

    async def test_two_foremen_recording_the_same_scrap_do_not_double_it(
        self, db, make_worker, make_shift
    ):
        """
        The defect this batch was raised on, in the screen built to watch for
        it. A GROUP BY here would have reported six scrapped batteries where
        three exist, in the one report whose job is to be believed.
        """
        from core.timeutils import today_kyiv

        shpak = await make_worker("sub_admin", full_name="Шпак Ж.")
        brazhnyk = await make_worker("sub_admin", full_name="Бражник С.")
        worker = await make_worker("worker")
        shift_a = await make_shift(shpak, status="closed")
        shift_b = await make_shift(brazhnyk, status="closed")

        db.add_all(
            [
                _log(shift_a, worker, 40),
                _log(shift_a, worker, 3, defect=True, reason="Погана пайка"),
                _log(shift_b, worker, 40),
                _log(shift_b, worker, 3, defect=True, reason="Погана пайка"),
            ]
        )
        await db.flush()

        data = await defect_service.get_quality_analytics(db, today_kyiv(), today_kyiv())

        assert data["totals"]["defect"] == 3
        assert data["totals"]["good"] == 37

    async def test_the_causes_add_up_to_the_total_above_them(self, db, make_worker, make_shift):
        """
        The breakdown is attributed to the shift whose count survived the merge.
        Adding up every foreman's rows instead would print causes summing to six
        under a headline figure of three — a table that visibly does not add up.
        """
        from core.timeutils import today_kyiv

        shpak = await make_worker("sub_admin")
        brazhnyk = await make_worker("sub_admin")
        worker = await make_worker("worker")
        shift_a = await make_shift(shpak, status="closed")
        shift_b = await make_shift(brazhnyk, status="closed")

        db.add_all(
            [
                _log(shift_a, worker, 40),
                _log(shift_a, worker, 2, defect=True, reason="Погана пайка"),
                _log(shift_b, worker, 40),
                _log(shift_b, worker, 2, defect=True, reason="Брак елемента"),
            ]
        )
        await db.flush()

        data = await defect_service.get_quality_analytics(db, today_kyiv(), today_kyiv())

        assert data["totals"]["defect"] == 2
        assert sum(row["defect"] for row in data["by_reason"]) == 2

    async def test_scrap_with_no_cause_is_counted_and_named_as_such(
        self, db, make_worker, make_shift
    ):
        """
        The field is optional, so «не вказано» is a real and expected answer.
        Dropping those rows would make the shop's quality look better the less
        it wrote down.
        """
        from core.timeutils import today_kyiv

        foreman = await make_worker("sub_admin")
        worker = await make_worker("worker")
        shift = await make_shift(foreman, status="closed")
        db.add_all([_log(shift, worker, 20), _log(shift, worker, 5, defect=True)])
        await db.flush()

        data = await defect_service.get_quality_analytics(db, today_kyiv(), today_kyiv())

        assert data["totals"]["defect"] == 5
        assert data["by_reason"][0]["reason"] == defect_service.UNSPECIFIED
        assert data["by_reason"][0]["defect"] == 5

    async def test_two_days_add_up_but_two_foremen_do_not(self, db, make_worker, make_shift):
        """
        The date is part of the merge key. Without it, yesterday's forty and
        today's forty would be read as two foremen disagreeing about one day and
        the week's output would collapse to a single day's.
        """
        from datetime import timedelta

        from core.timeutils import today_kyiv

        foreman = await make_worker("sub_admin")
        worker = await make_worker("worker")
        yesterday = today_kyiv() - timedelta(days=1)
        shift_today = await make_shift(foreman, status="closed")
        shift_yesterday = await make_shift(foreman, status="closed", date=yesterday)

        db.add_all(
            [
                _log(shift_today, worker, 40),
                _log(shift_today, worker, 1, defect=True),
                _log(shift_yesterday, worker, 40),
                _log(shift_yesterday, worker, 1, defect=True),
            ]
        )
        await db.flush()

        data = await defect_service.get_quality_analytics(db, yesterday, today_kyiv())

        assert data["totals"]["defect"] == 2
        assert data["totals"]["good"] == 78

    async def test_a_period_with_no_scrap_has_no_leading_cause(self, db, make_worker, make_shift):
        """The Friday message must not print «головна причина» for a clean week."""
        from core.timeutils import today_kyiv

        foreman = await make_worker("sub_admin")
        worker = await make_worker("worker")
        shift = await make_shift(foreman, status="closed")
        db.add(_log(shift, worker, 40))
        await db.flush()

        assert await defect_service.top_defect_reason(db, today_kyiv(), today_kyiv()) is None

    async def test_scrap_nobody_explained_has_no_leading_cause_either(
        self, db, make_worker, make_shift
    ):
        """«Головна причина тижня: не вказано» is a line that teaches a reader
        to skip the paragraph it sits in."""
        from core.timeutils import today_kyiv

        foreman = await make_worker("sub_admin")
        worker = await make_worker("worker")
        shift = await make_shift(foreman, status="closed")
        db.add_all([_log(shift, worker, 40), _log(shift, worker, 5, defect=True)])
        await db.flush()

        assert await defect_service.top_defect_reason(db, today_kyiv(), today_kyiv()) is None

    async def test_a_deleted_worker_keeps_their_scrap_in_the_history(
        self, db, make_worker, make_shift
    ):
        """Invariant 3. An inner join would let the plant's defect rate improve
        by deleting the people who caused it."""
        from core.timeutils import today_kyiv

        foreman = await make_worker("sub_admin")
        worker = await make_worker("worker")
        shift = await make_shift(foreman, status="closed")
        db.add_all([_log(shift, worker, 40), _log(shift, worker, 4, defect=True)])
        await db.flush()

        await db.delete(worker)
        await db.flush()

        data = await defect_service.get_quality_analytics(db, today_kyiv(), today_kyiv())
        assert data["totals"]["defect"] == 4
        assert data["by_worker"][0]["full_name"] == "Видалений працівник"


class TestTheDailyReport:
    async def test_the_output_sheet_carries_the_causes(self, db, make_worker, make_shift):
        """
        The end the office reads. «Брак 3» beside a blank cause is a different
        conversation from «Брак 3 — Погана пайка (3)», and the file is where
        that conversation happens.
        """
        from services.export_job import consolidate_shift_logs

        foreman = await make_worker("sub_admin")
        worker = await make_worker("worker", full_name="Струмілова Л. О.")
        shift = await make_shift(foreman, status="closed")
        db.add_all(
            [
                _log(shift, worker, 40),
                _log(shift, worker, 2, defect=True, reason="Погана пайка", stage="ВТК"),
                _log(shift, worker, 1, defect=True, reason="Брак елемента", stage="ВТК"),
            ]
        )
        await db.flush()

        rows = await consolidate_shift_logs(db, [shift.id])

        assert len(rows) == 1
        row = rows[0]
        assert row["Придатних (шт)"] == 37
        assert row["Брак (шт)"] == 3
        assert row["% браку"] == 7.5
        assert row["Причина браку"] == "Погана пайка (2), Брак елемента (1)"
        assert row["Етап виявлення"] == "ВТК (3)"

    async def test_the_manual_download_is_the_same_arithmetic(self, db, make_worker, make_shift):
        """
        admin_service kept a third private copy of the merge, so the director's
        «Виробіток» download could disagree with the file the plant was sent.
        Both now call one implementation; this is the test that keeps it that way.
        """
        from core.timeutils import today_kyiv
        from services import admin_service
        from services.export_job import consolidate_shift_logs

        shpak = await make_worker("sub_admin")
        brazhnyk = await make_worker("sub_admin")
        worker = await make_worker("worker")
        shift_a = await make_shift(shpak, status="closed")
        shift_b = await make_shift(brazhnyk, status="closed")
        db.add_all([_log(shift_a, worker, 40), _log(shift_b, worker, 30)])
        await db.flush()

        manual = await admin_service.get_output_rows(db, today_kyiv())
        exported = await consolidate_shift_logs(db, [shift_a.id, shift_b.id])

        assert manual == exported
        assert manual[0]["Придатних (шт)"] == 30


class TestTheSeed:
    async def test_the_seeded_reasons_are_usable_and_not_retired(self, db):
        rows = (await db.execute(select(DefectReason))).scalars().all()
        assert rows, "the migration seeded nothing"
        assert all(r.is_retired is False for r in rows)
        assert len({r.display_order for r in rows}) == len(rows), "the seed order is ambiguous"
