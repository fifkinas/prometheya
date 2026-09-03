"""Five days, an hour each, and then somebody has to say what happens next.

The owner's rule of 27.08.2026, and the machinery around it: a trial post is a
flag in «Довідник посад», five DIFFERENT days with at least an hour on each end
the period, and on the sixth day the person is not a trainee any more.

What is worth pinning here is mostly what the rule is NOT. Not five consecutive
days. Not five marks — two foremen marking one date is one day. Not five days
at the plant — five days in THAT post, because attendance stamps the post held
on the day and a packer of two years moved onto a trial post has not served a
trial. And not «present», which is a box a foreman ticks before filling in the
times: an hour, at least, or nobody watched anybody work.

The other half is the question the tablet asks, and since 03.09.2026 it is
always asked — «день 6 всегда спрашивает», the owner. «Стажер зварник» has one
end and is still offered as a question with one button; «Стажер паяльщик» has
two; plain «Стажер» has the whole dictionary minus the posts that hand out
authority. A machine may notice that five days have passed; only a person says
what somebody now is, and whoever answers first answers for every brigade.
"""

from datetime import timedelta

import pytest
from sqlalchemy import delete, select

from core.errors import NotFoundError
from core.timeutils import today_kyiv
from core.trainee_policy import promotion_refusal
from database.models import (
    AdminActionLog,
    Attendance,
    Shift,
    Specialization,
    TraineePromotion,
    Worker,
)
from services import trainee_promotions

pytestmark = [pytest.mark.asyncio, pytest.mark.db]

OPEN = "/api/v1/foreman/trainee-promotions"
RESOLVE = "/api/v1/foreman/trainee-promotions/{id}/resolve"
OFFICE_OPEN = "/api/v1/admin/trainee-promotions"
OFFICE_RESOLVE = "/api/v1/admin/trainee-promotions/{id}/resolve"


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
    monkeypatch.setattr(trainee_promotions, "AsyncSessionLocal", lambda: _Handle(db))


@pytest.fixture
def quiet_telegram(monkeypatch):
    """Captures what the nightly pass would have sent to the foremen."""
    sent: list[tuple[set, str]] = []

    async def capture(chat_ids, text, document=None):
        sent.append((set(chat_ids), text))

    monkeypatch.setattr(trainee_promotions, "notify_chats", capture)
    return sent


@pytest.fixture
def make_post(db):
    """A row in «Довідник посад», named so no other test's row can be it.

    The dictionary is seeded by migrations and edited by the director, so the
    codes in it are not a fixed set. Every post these tests reason about is
    created here with a code of its own — otherwise «choose from every ordinary
    post» would mean «choose from whatever the last migration happened to add».
    """
    made: list[str] = []

    async def _make(code: str, **kwargs) -> Specialization:
        spec = Specialization(
            code=code,
            # `label_uk` is NOT NULL since f3b8d2c6a917 and `code` may hold
            # nothing but an English slug. Nothing here reads the label, so it
            # only has to be Ukrainian and traceable back to the row.
            label_uk=kwargs.pop("label_uk", f"Посада {code}"),
            display_order=kwargs.pop("display_order", 500 + len(made)),
            **kwargs,
        )
        db.add(spec)
        await db.flush()
        made.append(code)
        return spec

    return _make


@pytest.fixture
def worked(db):
    """Marks somebody present on N days, `minutes` of work on each.

    A day is a date and a foreman's timesheet, which is what `uq_shifts_foreman_date`
    says: one shift per foreman per date. So the shift is fetched before it is
    created — two trainees marked by the same foreman on the same day are two
    rows in one timesheet, and a helper that opened a second shift for the
    second of them would be testing a state the plant cannot reach.

    `spec_code` is stamped exactly as the real write paths stamp it — with the
    post held on the day — and that stamp is what the counting query reads.
    """

    async def _worked(
        foreman, worker, days: int, *, minutes: int = 540, spec_code: str | None = None, start=1
    ):
        for offset in range(start, start + days):
            day = today_kyiv() - timedelta(days=offset)
            shift = (
                await db.execute(
                    select(Shift).where(Shift.foreman_id == foreman.id, Shift.date == day)
                )
            ).scalar_one_or_none()
            if shift is None:
                shift = Shift(foreman_id=foreman.id, date=day, status="draft")
                db.add(shift)
                await db.flush()
            db.add(
                Attendance(
                    shift_id=shift.id,
                    worker_id=worker.id,
                    is_present=minutes > 0,
                    hours=minutes // 60,
                    minutes=minutes % 60,
                    spec_code=spec_code if spec_code is not None else worker.specialization,
                )
            )
        await db.flush()

    return _worked


async def open_rows(db) -> list[TraineePromotion]:
    return list(
        (
            await db.execute(
                select(TraineePromotion)
                .where(TraineePromotion.resolved_at.is_(None))
                .order_by(TraineePromotion.id)
            )
        )
        .scalars()
        .all()
    )


class TestCountingTheDays:
    async def test_four_days_is_not_a_finished_trial(self, db, make_worker, make_post, worked):
        await make_post("trial_welder", is_trainee=True, trainee_next_posts=["welder"])
        foreman = await make_worker(role="sub_admin")
        trainee = await make_worker(specialization="trial_welder")
        await worked(foreman, trainee, 4)

        assert await trainee_promotions.finished_trials(db) == []

    async def test_five_days_of_at_least_an_hour_is(self, db, make_worker, make_post, worked):
        await make_post("trial_welder", is_trainee=True, trainee_next_posts=["welder"])
        foreman = await make_worker(role="sub_admin")
        trainee = await make_worker(specialization="trial_welder")
        # Exactly the minimum, on every day: sixty minutes is enough, and the
        # rule is «at least», not «a shift».
        await worked(foreman, trainee, 5, minutes=60)

        finished = await trainee_promotions.finished_trials(db)

        assert [row.worker_id for row in finished] == [trainee.id]

    async def test_a_day_marked_present_with_no_hours_on_it_does_not_count(
        self, db, make_worker, make_post, worked
    ):
        await make_post("trial_welder", is_trainee=True, trainee_next_posts=["welder"])
        foreman = await make_worker(role="sub_admin")
        trainee = await make_worker(specialization="trial_welder")
        # What a foreman leaves behind after ticking the roster and filling the
        # times in later. Five such days are five days nobody watched.
        await worked(foreman, trainee, 5, minutes=0)
        await worked(foreman, trainee, 4, minutes=540, start=10)

        assert await trainee_promotions.finished_trials(db) == []

    async def test_and_neither_does_fifty_nine_minutes(self, db, make_worker, make_post, worked):
        await make_post("trial_welder", is_trainee=True, trainee_next_posts=["welder"])
        foreman = await make_worker(role="sub_admin")
        trainee = await make_worker(specialization="trial_welder")
        await worked(foreman, trainee, 4, minutes=540)
        await worked(foreman, trainee, 1, minutes=59, start=10)

        assert await trainee_promotions.finished_trials(db) == []

    async def test_two_foremen_marking_one_date_is_one_day(
        self, db, make_worker, make_post, worked
    ):
        await make_post("trial_welder", is_trainee=True, trainee_next_posts=["welder"])
        first = await make_worker(role="sub_admin")
        second = await make_worker(role="sub_admin")
        trainee = await make_worker(specialization="trial_welder")
        await worked(first, trainee, 5)
        # The same five dates again, in the other brigade's shifts. Ten marks,
        # five days — the owner's rule counts days.
        await worked(second, trainee, 5)

        finished = await trainee_promotions.finished_trials(db)

        assert len(finished) == 1
        # And the day it ended is still the fifth DATE — the latest of the five,
        # counted once — not the tenth mark.
        assert finished[0].ended_on == today_kyiv() - timedelta(days=1)

    async def test_the_period_ended_on_the_fifth_day_not_the_latest_one(
        self, db, make_worker, make_post, worked
    ):
        await make_post("trial_welder", is_trainee=True, trainee_next_posts=["welder"])
        foreman = await make_worker(role="sub_admin")
        trainee = await make_worker(specialization="trial_welder")
        await worked(foreman, trainee, 20)

        finished = await trainee_promotions.finished_trials(db)

        # Twenty qualifying days means the trial finished fifteen days ago, and
        # the row written tonight has to say so — the plant has been paying the
        # trainee rate since.
        assert finished[0].ended_on == today_kyiv() - timedelta(days=16)

    async def test_days_worked_in_another_post_do_not_count(
        self, db, make_worker, make_post, worked
    ):
        await make_post("trial_welder", is_trainee=True, trainee_next_posts=["welder"])
        foreman = await make_worker(role="sub_admin")
        # A packer of two years, moved onto a trial post yesterday. Attendance
        # stamps the post held on the day (H-2), and those days were not this.
        trainee = await make_worker(specialization="trial_welder")
        await worked(foreman, trainee, 30, spec_code="packer")

        assert await trainee_promotions.finished_trials(db) == []

    async def test_an_ordinary_post_never_finishes_anything(
        self, db, make_worker, make_post, worked
    ):
        await make_post("plain_packer")
        foreman = await make_worker(role="sub_admin")
        packer = await make_worker(specialization="plain_packer")
        await worked(foreman, packer, 30)

        assert await trainee_promotions.finished_trials(db) == []

    async def test_somebody_in_the_archive_is_nobody_to_promote(
        self, db, make_worker, make_post, worked
    ):
        from core.timeutils import now_kyiv

        await make_post("trial_welder", is_trainee=True, trainee_next_posts=["welder"])
        foreman = await make_worker(role="sub_admin")
        trainee = await make_worker(specialization="trial_welder", archived_at=now_kyiv())
        await worked(foreman, trainee, 10)

        assert await trainee_promotions.finished_trials(db) == []

    async def test_a_second_trial_counts_only_the_days_since_the_first(
        self, db, make_worker, make_post, worked
    ):
        from core.timeutils import now_kyiv

        await make_post("trial_welder", is_trainee=True, trainee_next_posts=["welder"])
        foreman = await make_worker(role="sub_admin")
        # Somebody who served a trial once and was rehired onto one. The days
        # behind the closed row are spent; a fresh trial is a fresh five days,
        # not an instant promotion off last year's evidence.
        trainee = await make_worker(specialization="trial_welder")
        await worked(foreman, trainee, 10, start=20)
        db.add(
            TraineePromotion(
                worker_id=trainee.id,
                worker_name=trainee.full_name,
                spec_code="trial_welder",
                qualifying_days=5,
                ended_on=today_kyiv() - timedelta(days=15),
                resolved_at=now_kyiv(),
                resolved_by_name="Система",
                chosen_spec="welder",
            )
        )
        await db.flush()

        assert await trainee_promotions.finished_trials(db) == []

        await worked(foreman, trainee, 5)
        assert len(await trainee_promotions.finished_trials(db)) == 1


class TestTheNightlyPass:
    async def test_a_single_ended_trial_is_still_only_asked_about(
        self, db, make_worker, make_post, worked, job_session, quiet_telegram
    ):
        """The owner's decision of 03.09.2026, «день 6 всегда спрашивает».

        Until that day a trial with one possible end was applied by the job
        itself, and the person was a welder by morning without anybody saying
        so. A machine may notice that five days have passed; what somebody now
        IS belongs to whoever watched them work.
        """
        await make_post("welder_end")
        await make_post("trial_welder", is_trainee=True, trainee_next_posts=["welder_end"])
        foreman = await make_worker(role="sub_admin")
        trainee = await make_worker(specialization="trial_welder")
        await worked(foreman, trainee, 5)

        assert await trainee_promotions.open_promotions() == 1

        await db.refresh(trainee)
        assert trainee.specialization == "trial_welder"
        [row] = await open_rows(db)
        assert row.resolved_at is None
        # One button, and it is still a button somebody has to press.
        [question] = await trainee_promotions.list_open_promotions(db)
        assert [c["code"] for c in question["choices"]] == ["welder_end"]

    async def test_the_night_writes_no_journal_line_of_its_own(
        self, db, make_worker, make_post, worked, job_session, quiet_telegram
    ):
        """Nothing happened to anybody, so «Система» has nothing to record.

        The «Посади» line is written when the question is ANSWERED — by the
        name of the person who answered it. See TestAnsweringIt below.
        """
        await make_post("welder_end")
        await make_post("trial_welder", is_trainee=True, trainee_next_posts=["welder_end"])
        foreman = await make_worker(role="sub_admin")
        trainee = await make_worker(specialization="trial_welder", full_name="Коваль Петро")
        await worked(foreman, trainee, 5)

        await trainee_promotions.open_promotions()

        lines = (
            (await db.execute(select(AdminActionLog).where(AdminActionLog.action_type == "Посади")))
            .scalars()
            .all()
        )
        assert [line for line in lines if line.admin_name == "Система"] == []

    async def test_a_solderer_is_asked_about_and_not_moved(
        self, db, make_worker, make_post, worked, job_session, quiet_telegram
    ):
        await make_post("solder_end")
        await make_post("connector_end")
        await make_post(
            "trial_solderer",
            is_trainee=True,
            trainee_next_posts=["solder_end", "connector_end"],
        )
        foreman = await make_worker(role="sub_admin")
        trainee = await make_worker(specialization="trial_solderer")
        await worked(foreman, trainee, 5)

        await trainee_promotions.open_promotions()

        await db.refresh(trainee)
        # Two ends. Only the foreman who watched them for five days knows which,
        # so nothing moves until somebody says.
        assert trainee.specialization == "trial_solderer"
        assert len(await open_rows(db)) == 1

    async def test_running_twice_in_one_night_asks_once(
        self, db, make_worker, make_post, worked, job_session, quiet_telegram
    ):
        await make_post("solder_end")
        await make_post("connector_end")
        await make_post(
            "trial_solderer",
            is_trainee=True,
            trainee_next_posts=["solder_end", "connector_end"],
        )
        foreman = await make_worker(role="sub_admin")
        trainee = await make_worker(specialization="trial_solderer")
        await worked(foreman, trainee, 5)

        assert await trainee_promotions.open_promotions() == 1
        # A restart, a catch-up, two workers racing: the partial unique index is
        # what stops the same question appearing on a tablet twice.
        assert await trainee_promotions.open_promotions() == 0
        assert len(await open_rows(db)) == 1

    async def test_a_quiet_night_writes_nothing_and_says_nothing(
        self, db, make_worker, make_post, worked, job_session, quiet_telegram
    ):
        await make_post("trial_welder", is_trainee=True, trainee_next_posts=["welder"])
        foreman = await make_worker(role="sub_admin")
        trainee = await make_worker(specialization="trial_welder")
        await worked(foreman, trainee, 3)

        assert await trainee_promotions.open_promotions() == 0
        assert quiet_telegram == []

    async def test_the_foremen_are_told_everyone_who_is_waiting(
        self, db, make_worker, make_post, worked, job_session, quiet_telegram
    ):
        # One message a night, naming everybody — the one-ended trial and the
        # two-ended one are the same kind of question now, and the message no
        # longer has a «посаду змінено автоматично» half to put anybody in.
        await make_post("welder_end")
        await make_post("solder_end")
        await make_post("connector_end")
        await make_post("trial_welder", is_trainee=True, trainee_next_posts=["welder_end"])
        await make_post(
            "trial_solderer",
            is_trainee=True,
            trainee_next_posts=["solder_end", "connector_end"],
        )
        foreman = await make_worker(role="sub_admin", tg_chat_id="777001")
        one_ended = await make_worker(specialization="trial_welder", full_name="Зварник Один")
        two_ended = await make_worker(specialization="trial_solderer", full_name="Паяльник Два")
        await worked(foreman, one_ended, 5)
        await worked(foreman, two_ended, 5)

        await trainee_promotions.open_promotions()

        assert len(quiet_telegram) == 1
        chat_ids, text = quiet_telegram[0]
        assert "777001" in chat_ids
        assert "Зварник Один" in text
        assert "Паяльник Два" in text
        assert "планшеті" in text
        assert "автоматично" not in text


class TestWhatTheTabletIsOffered:
    async def test_one_named_end_reaches_the_screen_as_one_button(
        self, db, make_worker, make_post, worked, job_session, quiet_telegram
    ):
        await make_post("welder_end")
        await make_post("trial_welder", is_trainee=True, trainee_next_posts=["welder_end"])
        foreman = await make_worker(role="sub_admin")
        trainee = await make_worker(specialization="trial_welder")
        await worked(foreman, trainee, 5)
        await trainee_promotions.open_promotions()

        [question] = await trainee_promotions.list_open_promotions(db)

        assert [c["code"] for c in question["choices"]] == ["welder_end"]
        assert question["worker_id"] == trainee.id
        assert question["spec_code"] == "trial_welder"

    async def test_two_named_ends_are_offered_and_nothing_else(
        self, db, make_worker, make_post, worked, job_session, quiet_telegram
    ):
        await make_post("solder_end")
        await make_post("connector_end")
        await make_post("some_other_post")
        await make_post(
            "trial_solderer",
            is_trainee=True,
            trainee_next_posts=["solder_end", "connector_end"],
        )
        foreman = await make_worker(role="sub_admin")
        trainee = await make_worker(specialization="trial_solderer")
        await worked(foreman, trainee, 5)
        await trainee_promotions.open_promotions()

        [question] = await trainee_promotions.list_open_promotions(db)

        assert [c["code"] for c in question["choices"]] == ["solder_end", "connector_end"]
        assert question["qualifying_days"] == 5

    async def test_a_named_end_that_has_since_been_retired_drops_out(
        self, db, make_worker, make_post, worked, job_session, quiet_telegram
    ):
        # No foreign key on the array's elements — PostgreSQL has none for
        # array members — so the guard is that the dictionary is read at the
        # moment of asking rather than at the moment of writing.
        await make_post("solder_end")
        await make_post("connector_end", is_retired=True)
        await make_post(
            "trial_solderer",
            is_trainee=True,
            trainee_next_posts=["solder_end", "connector_end"],
        )
        foreman = await make_worker(role="sub_admin")
        trainee = await make_worker(specialization="trial_solderer")
        await worked(foreman, trainee, 5)
        await trainee_promotions.open_promotions()

        [question] = await trainee_promotions.list_open_promotions(db)

        # The retired post is gone from the offer; the survivor is offered
        # alone, and is still offered rather than applied.
        assert [c["code"] for c in question["choices"]] == ["solder_end"]
        await db.refresh(trainee)
        assert trainee.specialization == "trial_solderer"

    async def test_a_plain_trainee_may_become_any_ordinary_post(
        self, db, make_worker, make_post, worked, job_session, quiet_telegram
    ):
        await make_post("plain_packer")
        await make_post("plain_feeder")
        await make_post("trial_generic", is_trainee=True)
        foreman = await make_worker(role="sub_admin")
        trainee = await make_worker(specialization="trial_generic")
        await worked(foreman, trainee, 5)
        await trainee_promotions.open_promotions()

        [question] = await trainee_promotions.list_open_promotions(db)
        offered = {c["code"] for c in question["choices"]}

        assert {"plain_packer", "plain_feeder"} <= offered
        # Never another trial period, whatever the dictionary holds.
        assert "trial_generic" not in offered

    async def test_and_never_a_post_that_hands_out_authority(
        self, db, make_worker, make_post, worked, job_session, quiet_telegram
    ):
        await make_post("plain_packer")
        await make_post("floor_lead", default_role_code="sub_admin")
        await make_post("trial_generic", is_trainee=True)
        foreman = await make_worker(role="sub_admin")
        trainee = await make_worker(specialization="trial_generic")
        await worked(foreman, trainee, 5)
        await trainee_promotions.open_promotions()

        [question] = await trainee_promotions.list_open_promotions(db)

        # «Груп лідер» is an ordinary dictionary row whose default bundle makes
        # foremen. Registering somebody onto it is how the plant appoints one,
        # and a blocking modal on a tablet is not where that is decided.
        assert "floor_lead" not in {c["code"] for c in question["choices"]}


class TestAnsweringIt:
    async def test_the_post_changes_and_the_question_closes(
        self,
        client,
        db,
        make_worker,
        make_post,
        worked,
        auth_cookie,
        job_session,
        quiet_telegram,
    ):
        await make_post("solder_end")
        await make_post("connector_end")
        await make_post(
            "trial_solderer",
            is_trainee=True,
            trainee_next_posts=["solder_end", "connector_end"],
        )
        foreman = await make_worker(role="sub_admin")
        trainee = await make_worker(specialization="trial_solderer")
        await worked(foreman, trainee, 5)
        await trainee_promotions.open_promotions()
        [row] = await open_rows(db)
        await db.commit()

        res = await client.post(
            RESOLVE.format(id=row.id),
            json={"chosen_spec": "connector_end"},
            headers=auth_cookie(foreman),
        )

        assert res.status_code == 200, res.text
        db.expunge_all()
        refreshed = (
            await db.execute(select(TraineePromotion).where(TraineePromotion.id == row.id))
        ).scalar_one()
        assert refreshed.resolved_at is not None
        assert refreshed.chosen_spec == "connector_end"
        assert refreshed.resolved_by_name == foreman.full_name

    async def test_the_journal_says_who_did_it_and_out_of_what(
        self,
        client,
        db,
        make_worker,
        make_post,
        worked,
        auth_cookie,
        job_session,
        quiet_telegram,
    ):
        """The «Посади» line carries the answerer's name, never «Система».

        The nightly pass writes nothing (it decides nothing); the line belongs
        to whoever pressed the button, and it names the post the person came
        out of — the trial is what the plant was paying for.
        """
        await make_post("solder_end")
        await make_post("connector_end")
        await make_post(
            "trial_solderer",
            is_trainee=True,
            trainee_next_posts=["solder_end", "connector_end"],
        )
        foreman = await make_worker(role="sub_admin", full_name="Бригадир Перший")
        trainee = await make_worker(specialization="trial_solderer", full_name="Коваль Петро")
        await worked(foreman, trainee, 5)
        await trainee_promotions.open_promotions()
        [row] = await open_rows(db)
        await db.commit()

        res = await client.post(
            RESOLVE.format(id=row.id),
            json={"chosen_spec": "solder_end"},
            headers=auth_cookie(foreman),
        )
        assert res.status_code == 200, res.text

        db.expunge_all()
        line = (
            (
                await db.execute(
                    select(AdminActionLog)
                    .where(AdminActionLog.action_type == "Посади")
                    .order_by(AdminActionLog.id.desc())
                )
            )
            .scalars()
            .first()
        )
        assert line is not None
        assert line.admin_name == "Бригадир Перший"
        assert "Коваль Петро" in line.description
        assert "trial_solderer" in line.description
        assert "solder_end" in line.description

    async def test_the_answer_stamps_the_internship_closed(
        self,
        client,
        db,
        make_worker,
        make_post,
        worked,
        auth_cookie,
        job_session,
        quiet_telegram,
    ):
        """The internship ends the day somebody said so, not the fifth shift.

        The gap between the two is real time the card should not erase, and
        the start is left exactly as evidence stamped it — a resolution is not
        evidence about beginnings.
        """
        await make_post("solder_end")
        await make_post("connector_end")
        await make_post(
            "trial_solderer",
            is_trainee=True,
            trainee_next_posts=["solder_end", "connector_end"],
        )
        foreman = await make_worker(role="sub_admin")
        started = today_kyiv() - timedelta(days=20)
        trainee = await make_worker(specialization="trial_solderer", internship_started_on=started)
        await worked(foreman, trainee, 5)
        await trainee_promotions.open_promotions()
        [row] = await open_rows(db)
        await db.commit()

        res = await client.post(
            RESOLVE.format(id=row.id),
            json={"chosen_spec": "solder_end"},
            headers=auth_cookie(foreman),
        )
        assert res.status_code == 200, res.text

        db.expunge_all()
        fresh = (await db.execute(select(Worker).where(Worker.id == trainee.id))).scalar_one()
        assert fresh.internship_started_on == started
        assert fresh.internship_ended_on == today_kyiv()

    async def test_the_move_resets_hand_written_rights(
        self,
        client,
        db,
        make_worker,
        make_post,
        worked,
        auth_cookie,
        job_session,
        quiet_telegram,
    ):
        """A promotion is a post change like any other since D1: the manual
        checkboxes belong to the trainee post's context and do not survive
        the move onto the real one — the same reset, the same journal line."""
        await make_post("solder_end")
        await make_post("connector_end")
        await make_post(
            "trial_solderer",
            is_trainee=True,
            trainee_next_posts=["solder_end", "connector_end"],
        )
        foreman = await make_worker(role="sub_admin")
        trainee = await make_worker(
            specialization="trial_solderer",
            granted_permissions=["export_salary"],
        )
        await worked(foreman, trainee, 5)
        await trainee_promotions.open_promotions()
        [row] = await open_rows(db)
        await db.commit()

        res = await client.post(
            RESOLVE.format(id=row.id),
            json={"chosen_spec": "solder_end"},
            headers=auth_cookie(foreman),
        )
        assert res.status_code == 200, res.text

        db.expunge_all()
        fresh = (await db.execute(select(Worker).where(Worker.id == trainee.id))).scalar_one()
        assert fresh.specialization == "solder_end"
        assert fresh.granted_permissions == []

        lines = (
            (await db.execute(select(AdminActionLog).where(AdminActionLog.action_type == "Ролі")))
            .scalars()
            .all()
        )
        assert any(
            fresh.full_name in line.description and "знято 1 особистих змін" in line.description
            for line in lines
        )

    async def test_the_second_brigade_no_longer_sees_it(
        self,
        client,
        db,
        make_worker,
        make_post,
        worked,
        auth_cookie,
        job_session,
        quiet_telegram,
    ):
        await make_post("solder_end")
        await make_post("connector_end")
        await make_post(
            "trial_solderer",
            is_trainee=True,
            trainee_next_posts=["solder_end", "connector_end"],
        )
        first = await make_worker(role="sub_admin")
        second = await make_worker(role="sub_admin")
        trainee = await make_worker(specialization="trial_solderer")
        await worked(first, trainee, 5)
        await trainee_promotions.open_promotions()
        [row] = await open_rows(db)
        await db.commit()

        # Both tablets are showing it before anybody presses.
        seen = await client.get(OPEN, headers=auth_cookie(second))
        assert [q["id"] for q in seen.json()] == [row.id]

        await client.post(
            RESOLVE.format(id=row.id),
            json={"chosen_spec": "solder_end"},
            headers=auth_cookie(first),
        )

        # Whoever answers first answers for all of them; the other tablet's
        # poll is what makes the modal disappear.
        after = await client.get(OPEN, headers=auth_cookie(second))
        assert after.json() == []

    async def test_answering_a_second_time_says_who_already_did(
        self,
        client,
        db,
        make_worker,
        make_post,
        worked,
        auth_cookie,
        job_session,
        quiet_telegram,
    ):
        await make_post("solder_end")
        await make_post("connector_end")
        await make_post(
            "trial_solderer",
            is_trainee=True,
            trainee_next_posts=["solder_end", "connector_end"],
        )
        first = await make_worker(role="sub_admin", full_name="Бригадир Перший")
        second = await make_worker(role="sub_admin")
        trainee = await make_worker(specialization="trial_solderer")
        await worked(first, trainee, 5)
        await trainee_promotions.open_promotions()
        [row] = await open_rows(db)
        await db.commit()

        await client.post(
            RESOLVE.format(id=row.id),
            json={"chosen_spec": "solder_end"},
            headers=auth_cookie(first),
        )
        late = await client.post(
            RESOLVE.format(id=row.id),
            json={"chosen_spec": "connector_end"},
            headers=auth_cookie(second),
        )

        assert late.status_code == 409
        assert "Бригадир Перший" in late.json()["detail"]

    async def test_a_post_outside_the_offer_is_refused(
        self,
        client,
        db,
        make_worker,
        make_post,
        worked,
        auth_cookie,
        job_session,
        quiet_telegram,
    ):
        await make_post("solder_end")
        await make_post("connector_end")
        await make_post("some_other_post")
        await make_post(
            "trial_solderer",
            is_trainee=True,
            trainee_next_posts=["solder_end", "connector_end"],
        )
        foreman = await make_worker(role="sub_admin")
        trainee = await make_worker(specialization="trial_solderer")
        await worked(foreman, trainee, 5)
        await trainee_promotions.open_promotions()
        [row] = await open_rows(db)
        await db.commit()

        res = await client.post(
            RESOLVE.format(id=row.id),
            json={"chosen_spec": "some_other_post"},
            headers=auth_cookie(foreman),
        )

        assert res.status_code == 422
        assert "переліку" in res.json()["detail"]

    async def test_a_management_post_is_refused_by_name(
        self,
        client,
        db,
        make_worker,
        make_post,
        worked,
        auth_cookie,
        job_session,
        quiet_telegram,
    ):
        await make_post("plain_packer")
        await make_post("floor_lead", default_role_code="sub_admin")
        await make_post("trial_generic", is_trainee=True)
        foreman = await make_worker(role="sub_admin")
        trainee = await make_worker(specialization="trial_generic")
        await worked(foreman, trainee, 5)
        await trainee_promotions.open_promotions()
        [row] = await open_rows(db)
        await db.commit()

        res = await client.post(
            RESOLVE.format(id=row.id),
            json={"chosen_spec": "floor_lead"},
            headers=auth_cookie(foreman),
        )

        assert res.status_code == 422
        # The refusal names the rule it broke rather than «невідома посада» to
        # somebody who picked a post that really exists.
        assert "керівник" in res.json()["detail"].lower()

    async def test_a_worker_may_not_answer_at_all(
        self,
        client,
        db,
        make_worker,
        make_post,
        worked,
        auth_cookie,
        job_session,
        quiet_telegram,
    ):
        await make_post("solder_end")
        await make_post("connector_end")
        await make_post(
            "trial_solderer",
            is_trainee=True,
            trainee_next_posts=["solder_end", "connector_end"],
        )
        foreman = await make_worker(role="sub_admin")
        outsider = await make_worker()
        trainee = await make_worker(specialization="trial_solderer")
        await worked(foreman, trainee, 5)
        await trainee_promotions.open_promotions()
        [row] = await open_rows(db)
        await db.commit()

        assert (await client.get(OPEN, headers=auth_cookie(outsider))).status_code == 403
        refused = await client.post(
            RESOLVE.format(id=row.id),
            json={"chosen_spec": "solder_end"},
            headers=auth_cookie(outsider),
        )
        assert refused.status_code == 403


class TestTheOfficeDoor:
    """The same list, opened from «Штат» instead of a tablet («Е6»).

    HR sits in the panel all day and the foremen are on the floor; a question
    that only a tablet could answer would wait for somebody to walk to one.
    The office door is REGISTER_WORKERS — the right that already covers putting
    somebody onto a post — and it calls the very same service, so the two
    doors cannot drift into disagreeing about what may be chosen.
    """

    async def test_hr_sees_the_same_questions_the_tablets_do(
        self,
        client,
        db,
        make_worker,
        make_post,
        worked,
        auth_cookie,
        job_session,
        quiet_telegram,
    ):
        await make_post("solder_end")
        await make_post("connector_end")
        await make_post(
            "trial_solderer",
            is_trainee=True,
            trainee_next_posts=["solder_end", "connector_end"],
        )
        foreman = await make_worker(role="sub_admin")
        hr = await make_worker(role="hr")
        trainee = await make_worker(specialization="trial_solderer", full_name="Коваль Петро")
        await worked(foreman, trainee, 5)
        await trainee_promotions.open_promotions()
        [row] = await open_rows(db)
        await db.commit()

        office = await client.get(OFFICE_OPEN, headers=auth_cookie(hr))
        tablet = await client.get(OPEN, headers=auth_cookie(foreman))

        assert office.status_code == 200, office.text
        assert office.json() == tablet.json()
        [question] = office.json()
        assert question["id"] == row.id
        assert question["worker_name"] == "Коваль Петро"
        assert [c["code"] for c in question["choices"]] == ["solder_end", "connector_end"]

    async def test_hr_may_answer_and_the_tablets_stop_asking(
        self,
        client,
        db,
        make_worker,
        make_post,
        worked,
        auth_cookie,
        job_session,
        quiet_telegram,
    ):
        await make_post("solder_end")
        await make_post("connector_end")
        await make_post(
            "trial_solderer",
            is_trainee=True,
            trainee_next_posts=["solder_end", "connector_end"],
        )
        foreman = await make_worker(role="sub_admin")
        hr = await make_worker(role="hr", full_name="Кадровик Ольга")
        trainee = await make_worker(specialization="trial_solderer")
        await worked(foreman, trainee, 5)
        await trainee_promotions.open_promotions()
        [row] = await open_rows(db)
        await db.commit()

        res = await client.post(
            OFFICE_RESOLVE.format(id=row.id),
            json={"chosen_spec": "connector_end"},
            headers=auth_cookie(hr),
        )

        assert res.status_code == 200, res.text
        assert res.json()["chosen_spec"] == "connector_end"
        db.expunge_all()
        fresh = (await db.execute(select(Worker).where(Worker.id == trainee.id))).scalar_one()
        assert fresh.specialization == "connector_end"
        assert fresh.internship_ended_on == today_kyiv()
        assert (await client.get(OPEN, headers=auth_cookie(foreman))).json() == []

    async def test_a_management_post_is_refused_at_this_door_too(
        self,
        client,
        db,
        make_worker,
        make_post,
        worked,
        auth_cookie,
        job_session,
        quiet_telegram,
    ):
        # Answering the tablet's question is answering the tablet's question,
        # whoever presses it. The dossier stays the door for anything the list
        # may not offer.
        await make_post("plain_packer")
        await make_post("floor_lead", default_role_code="sub_admin")
        await make_post("trial_generic", is_trainee=True)
        foreman = await make_worker(role="sub_admin")
        hr = await make_worker(role="hr")
        trainee = await make_worker(specialization="trial_generic")
        await worked(foreman, trainee, 5)
        await trainee_promotions.open_promotions()
        [row] = await open_rows(db)
        await db.commit()

        res = await client.post(
            OFFICE_RESOLVE.format(id=row.id),
            json={"chosen_spec": "floor_lead"},
            headers=auth_cookie(hr),
        )

        assert res.status_code == 422
        assert "керівник" in res.json()["detail"].lower()

    async def test_a_plain_worker_gets_neither_half(
        self,
        client,
        db,
        make_worker,
        make_post,
        worked,
        auth_cookie,
        job_session,
        quiet_telegram,
    ):
        await make_post("solder_end")
        await make_post("connector_end")
        await make_post(
            "trial_solderer",
            is_trainee=True,
            trainee_next_posts=["solder_end", "connector_end"],
        )
        foreman = await make_worker(role="sub_admin")
        outsider = await make_worker()
        trainee = await make_worker(specialization="trial_solderer")
        await worked(foreman, trainee, 5)
        await trainee_promotions.open_promotions()
        [row] = await open_rows(db)
        await db.commit()

        assert (await client.get(OFFICE_OPEN, headers=auth_cookie(outsider))).status_code == 403
        refused = await client.post(
            OFFICE_RESOLVE.format(id=row.id),
            json={"chosen_spec": "solder_end"},
            headers=auth_cookie(outsider),
        )
        assert refused.status_code == 403


class TestAQuestionAboutSomebodyWhoIsGone:
    """A card deleted under an open question. The question has to go too."""

    async def test_deleting_the_card_takes_the_open_question_with_it(
        self,
        client,
        db,
        make_worker,
        make_post,
        worked,
        auth_cookie,
        job_session,
        quiet_telegram,
    ):
        await make_post("solder_end")
        await make_post("connector_end")
        await make_post(
            "trial_solderer",
            is_trainee=True,
            trainee_next_posts=["solder_end", "connector_end"],
        )
        boss = await make_worker(role="super_admin")
        foreman = await make_worker(role="sub_admin")
        trainee = await make_worker(specialization="trial_solderer")
        await worked(foreman, trainee, 5)
        await trainee_promotions.open_promotions()
        [row] = await open_rows(db)
        await db.commit()

        res = await client.delete(
            f"/api/v1/admin/worker/{trainee.id}?mode=delete",
            headers=auth_cookie(boss),
        )

        assert res.status_code == 200, res.text
        db.expunge_all()
        assert await open_rows(db) == []
        assert (
            await db.execute(select(TraineePromotion).where(TraineePromotion.id == row.id))
        ).scalar_one_or_none() is None

    async def test_a_resolved_row_survives_the_delete_as_history(
        self,
        client,
        db,
        make_worker,
        make_post,
        worked,
        auth_cookie,
        job_session,
        quiet_telegram,
    ):
        # SET NULL on the foreign key, on purpose: what the plant decided about
        # somebody is not undone by their card being removed a year later. Only
        # the OPEN row is deleted, because an open row is a live question.
        await make_post("solder_end")
        await make_post("connector_end")
        await make_post(
            "trial_solderer",
            is_trainee=True,
            trainee_next_posts=["solder_end", "connector_end"],
        )
        boss = await make_worker(role="super_admin")
        foreman = await make_worker(role="sub_admin")
        trainee = await make_worker(specialization="trial_solderer", full_name="Коваль Петро")
        await worked(foreman, trainee, 5)
        await trainee_promotions.open_promotions()
        [row] = await open_rows(db)
        await db.commit()
        await client.post(
            RESOLVE.format(id=row.id),
            json={"chosen_spec": "solder_end"},
            headers=auth_cookie(foreman),
        )

        res = await client.delete(
            f"/api/v1/admin/worker/{trainee.id}?mode=delete",
            headers=auth_cookie(boss),
        )
        assert res.status_code == 200, res.text

        db.expunge_all()
        kept = (
            await db.execute(select(TraineePromotion).where(TraineePromotion.id == row.id))
        ).scalar_one()
        assert kept.worker_id is None
        assert kept.worker_name == "Коваль Петро"
        assert kept.chosen_spec == "solder_end"

    async def test_an_orphaned_question_is_withdrawn_rather_than_answered(
        self, db, make_worker, make_post, worked, job_session, quiet_telegram
    ):
        """Rows orphaned before the delete path learned to clear them.

        There is nobody to promote, and a question about nobody would sit on
        every tablet forever. The refusal names what happened and the row goes
        with it — that is the repair, and it needs no second press.
        """
        await make_post("solder_end")
        await make_post("connector_end")
        await make_post(
            "trial_solderer",
            is_trainee=True,
            trainee_next_posts=["solder_end", "connector_end"],
        )
        foreman = await make_worker(role="sub_admin")
        trainee = await make_worker(specialization="trial_solderer")
        await worked(foreman, trainee, 5)
        await trainee_promotions.open_promotions()
        [row] = await open_rows(db)
        question_id = row.id
        # Straight out of the table, so the FK's SET NULL fires and the row is
        # left exactly as the old delete path used to leave it.
        await db.execute(delete(Attendance).where(Attendance.worker_id == trainee.id))
        await db.delete(trainee)
        await db.commit()

        with pytest.raises(NotFoundError) as raised:
            await trainee_promotions.resolve_promotion(db, question_id, "solder_end", foreman)

        assert "питання знято" in str(raised.value)
        db.expunge_all()
        assert (
            await db.execute(select(TraineePromotion).where(TraineePromotion.id == question_id))
        ).scalar_one_or_none() is None


class TestTheRuleOnItsOwn:
    """`promotion_refusal` — the floor under both the list and the request."""

    def test_an_ordinary_post_is_allowed(self):
        assert promotion_refusal("packer", is_trainee_post=False, is_retired=False) is None

    def test_a_retired_post_is_not(self):
        assert promotion_refusal("packer", is_trainee_post=False, is_retired=True)

    def test_a_trial_post_is_not(self):
        assert promotion_refusal("trainee", is_trainee_post=True, is_retired=False)

    def test_a_bundle_code_is_not(self):
        assert promotion_refusal("sub_admin", is_trainee_post=False, is_retired=False)

    def test_and_neither_are_the_two_posts_that_were_bundles_once(self):
        for code in ("director", "shift_supervisor"):
            assert promotion_refusal(code, is_trainee_post=False, is_retired=False)

    def test_a_post_whose_dictionary_entry_grants_rank_is_not(self):
        assert promotion_refusal(
            "group_leader",
            is_trainee_post=False,
            is_retired=False,
            default_role_code="sub_admin",
        )
