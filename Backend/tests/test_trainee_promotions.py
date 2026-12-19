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
from sqlalchemy import delete, select, update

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
from services.admin_archive import restore_worker
from services.admin_authority import PLAIN_PERSON_REFUSAL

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

    async def test_an_open_panel_is_told_to_count_again(
        self, db, make_worker, make_post, worked, job_session, quiet_telegram, monkeypatch
    ):
        # «Р-17»: the badge on «Люди» counts the open questions, and a night
        # that opened one says so to every open panel — a signal, not the rows.
        reasons: list[str] = []

        async def record(reason: str) -> None:
            reasons.append(reason)

        monkeypatch.setattr(trainee_promotions.manager, "notify_dashboard", record)
        await make_post("trial_welder", is_trainee=True, trainee_next_posts=["welder"])
        foreman = await make_worker(role="sub_admin")
        trainee = await make_worker(specialization="trial_welder")
        await worked(foreman, trainee, 5)

        assert await trainee_promotions.open_promotions() == 1
        assert reasons == ["trainees"]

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
        # «Р-17», owner 20.09.2026: the question is put to «Груп лідер» and
        # «Керівник зміни», and so is the message about it. The foreman who
        # marked the five days and the director are no longer told.
        foreman = await make_worker(role="sub_admin", tg_chat_id="777001")
        lead = await make_worker(role="shift_lead", tg_chat_id="777002")
        await make_worker(role="super_admin", tg_chat_id="777003")
        one_ended = await make_worker(specialization="trial_welder", full_name="Зварник Один")
        two_ended = await make_worker(specialization="trial_solderer", full_name="Паяльщик Два")
        await worked(foreman, one_ended, 5)
        await worked(foreman, two_ended, 5)

        await trainee_promotions.open_promotions()

        assert len(quiet_telegram) == 1
        chat_ids, text = quiet_telegram[0]
        assert lead.tg_chat_id in chat_ids
        assert "777001" not in chat_ids
        assert "777003" not in chat_ids
        assert "Зварник Один" in text
        assert "Паяльщик Два" in text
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
        the move onto the real one, the same reset, the same journal line.
        Since «Ж-15» D2 a right granted alone is wiped by a key holder only:
        the foreman's answer is refused and leaves the person and the
        question as they were; a revoked deviation he still resets."""
        await make_post("solder_end")
        await make_post("connector_end")
        await make_post(
            "trial_solderer",
            is_trainee=True,
            trainee_next_posts=["solder_end", "connector_end"],
        )
        foreman = await make_worker(role="sub_admin")
        lead = await make_worker(role="shift_lead")
        trainee = await make_worker(
            specialization="trial_solderer",
            granted_permissions=["export_salary"],
        )
        other = await make_worker(
            specialization="trial_solderer",
            revoked_permissions=["submit_reports"],
        )
        trainee_id, other_id = trainee.id, other.id
        foreman_cookie, lead_cookie = auth_cookie(foreman), auth_cookie(lead)
        await worked(foreman, trainee, 5)
        await worked(foreman, other, 5)
        await trainee_promotions.open_promotions()
        rows = {row.worker_id: row.id for row in await open_rows(db)}
        await db.commit()

        refused = await client.post(
            RESOLVE.format(id=rows[trainee_id]),
            json={"chosen_spec": "solder_end"},
            headers=foreman_cookie,
        )
        assert refused.status_code == 403, refused.text
        assert refused.json()["detail"] == PLAIN_PERSON_REFUSAL
        db.expunge_all()
        kept = (await db.execute(select(Worker).where(Worker.id == trainee_id))).scalar_one()
        assert kept.specialization == "trial_solderer"
        assert kept.granted_permissions == ["export_salary"]
        assert {row.worker_id for row in await open_rows(db)} == {trainee_id, other_id}

        for person_id, answerer in ((trainee_id, lead_cookie), (other_id, foreman_cookie)):
            res = await client.post(
                RESOLVE.format(id=rows[person_id]),
                json={"chosen_spec": "solder_end"},
                headers=answerer,
            )
            assert res.status_code == 200, res.text

        db.expunge_all()
        lines = (
            (await db.execute(select(AdminActionLog).where(AdminActionLog.action_type == "Ролі")))
            .scalars()
            .all()
        )
        for person_id in (trainee_id, other_id):
            fresh = (await db.execute(select(Worker).where(Worker.id == person_id))).scalar_one()
            assert fresh.specialization == "solder_end"
            assert fresh.granted_permissions == []
            assert fresh.revoked_permissions == []
            assert any(
                fresh.full_name in line.description and "знято винятків: 1" in line.description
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
    """A card taken off the roster under an open question. The question has to
    leave the tablets — closed, never deleted («Ш-3»: a person is archived)."""

    async def test_archiving_the_card_closes_the_open_question_and_keeps_it(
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
            f"/api/v1/admin/worker/{trainee.id}",
            headers=auth_cookie(boss),
        )

        assert res.status_code == 200, res.text
        db.expunge_all()
        assert await open_rows(db) == []
        kept = (
            await db.execute(select(TraineePromotion).where(TraineePromotion.id == row.id))
        ).scalar_one()
        assert kept.resolved_at is not None
        assert kept.outcome == "failed"

    async def test_a_resolved_row_survives_the_archive_as_history(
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
        # What the plant decided about somebody is not undone by their card
        # leaving the roster a year later: the archive keeps the row and its key.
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

        trainee_id = trainee.id
        res = await client.delete(
            f"/api/v1/admin/worker/{trainee_id}",
            headers=auth_cookie(boss),
        )
        assert res.status_code == 200, res.text

        db.expunge_all()
        kept = (
            await db.execute(select(TraineePromotion).where(TraineePromotion.id == row.id))
        ).scalar_one()
        assert kept.worker_id == trainee_id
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


# The shape `specializations.default_role_code` actually holds: one `post_{id}`
# clone per dictionary row since D1, with a CI gate asserting every post owns
# one. The numbers are arbitrary and the SHAPE is the point — a bare bundle code
# like «sub_admin» has not sat in that column since D1, so asking the rule about
# one tests a question production never puts to it.
POST_PACKER = "post_101"
POST_GROUP_LEADER = "post_102"
POST_DIRECTOR = "post_103"
POST_SHIFT_SUPERVISOR = "post_104"


@pytest.fixture
def loaded_registry(monkeypatch):
    """The registry as a running process holds it: the shipped bundles plus the
    post clones.

    The suite otherwise runs on BUILTIN_ROLES, where no `post_{id}` bundle can
    ever appear — that is what `fresh_role_registry` in conftest guarantees, and
    it is the right default for almost everything. It is the wrong default here:
    `promotion_refusal` is asked about post bundles and nothing else, so without
    this the class would only ever exercise the unresolvable branch.

    `_ROLES` is what `refresh_roles` fills and what `roles_snapshot()` prefers,
    so setting it is the same state the API process reaches a moment after
    startup.
    """
    from core import role_registry
    from core.role_registry import BUILTIN_ROLES, RoleRecord

    def clone(code: str, source: str) -> RoleRecord:
        base = BUILTIN_ROLES[source]
        return RoleRecord(
            code=code,
            label_uk=base.label_uk,
            rank=base.rank,
            display_order=900 + base.display_order,
            permissions=base.permissions,
            is_builtin=False,
            is_management=base.is_management,
            long_session=base.long_session,
            is_post_base=True,
        )

    snapshot = dict(BUILTIN_ROLES)
    snapshot[POST_PACKER] = clone(POST_PACKER, "worker")
    snapshot[POST_GROUP_LEADER] = clone(POST_GROUP_LEADER, "sub_admin")
    snapshot[POST_DIRECTOR] = clone(POST_DIRECTOR, "super_admin")
    snapshot[POST_SHIFT_SUPERVISOR] = clone(POST_SHIFT_SUPERVISOR, "shift_lead")
    monkeypatch.setattr(role_registry, "_ROLES", snapshot)
    return snapshot


class TestComingBackToAnUnfinishedTrial:
    """The way back from a failed trial, and the day the next question counts from.

    «К-N16b», owner 12.09.2026: the restore button says
    «Повернути на стажування», and the sentence beside it promises the next
    question after five working days from the END of the previous trial. That
    promise is not made by the button — it is made by `_finished_trials_query`,
    which floors every count on `max(TraineePromotion.ended_on)`. These two pin
    the promise against the machinery, because the wording is what HR reads and
    believes.
    """

    async def test_the_days_that_ended_the_trial_do_not_open_it_again(
        self, db, make_worker, make_post, worked, job_session, quiet_telegram
    ):
        # Without the floor, the restore hands somebody a post the morning
        # after they failed: the same five days are still on the timesheet, and
        # the next nightly pass would count them a second time.
        await make_post("solder_end")
        await make_post("trial_solderer", is_trainee=True, trainee_next_posts=["solder_end"])
        boss = await make_worker(role="super_admin")
        foreman = await make_worker(role="sub_admin")
        trainee = await make_worker(specialization="trial_solderer")
        trainee_id = trainee.id
        await worked(foreman, trainee, 5, start=20)
        await trainee_promotions.open_promotions()
        [row] = await open_rows(db)
        await trainee_promotions.resolve_promotion(db, row.id, None, boss, outcome="failed")
        await restore_worker(db, trainee_id, boss)

        assert await trainee_promotions.open_promotions() == 0
        assert await open_rows(db) == []

    async def test_five_working_days_after_it_the_question_comes_back(
        self, db, make_worker, make_post, worked, job_session, quiet_telegram
    ):
        # And the other half of the sentence: the trial really is running, so a
        # second one ends the same way the first did — five days, then somebody
        # is asked. `internship_started_on` is untouched throughout; the day
        # that decides this is the previous trial's `ended_on`.
        await make_post("solder_end")
        await make_post("trial_solderer", is_trainee=True, trainee_next_posts=["solder_end"])
        boss = await make_worker(role="super_admin")
        foreman = await make_worker(role="sub_admin")
        trainee = await make_worker(specialization="trial_solderer")
        trainee_id = trainee.id
        await worked(foreman, trainee, 5, start=20)
        await trainee_promotions.open_promotions()
        [row] = await open_rows(db)
        await trainee_promotions.resolve_promotion(db, row.id, None, boss, outcome="failed")
        await restore_worker(db, trainee_id, boss)

        await worked(foreman, trainee, 5, start=1)

        assert await trainee_promotions.open_promotions() == 1


class TestTheGroupComesFirst:
    """«Р-20», 24.09.2026: the end of a trial is picked group first, post second.

    The post may be left empty, and then the trial ends on the group's
    «типова посада». Management is never on offer. A post nobody has filed
    under a group is still on offer, in a bucket of its own with no default —
    the narrowing a director typed into `trainee_next_posts` is not quietly
    shortened by a column he has not filled in yet.
    """

    async def _a_welders_trial(self, db, make_worker, make_post, worked):
        # One default per group (a partial unique index): the seeded
        # «Зварник» steps aside so this test's own post can carry the mark.
        await db.execute(
            update(Specialization)
            .where(Specialization.group_code == "welder")
            .values(is_group_default=False)
        )
        await make_post("g_weld_a", group_code="welder")
        await make_post("g_weld_b", group_code="welder", is_group_default=True)
        await make_post("g_solder_a", group_code="solderer")
        await make_post(
            "trial_weld",
            is_trainee=True,
            trainee_next_posts=["g_weld_a", "g_weld_b", "g_solder_a"],
        )
        foreman = await make_worker(role="sub_admin")
        trainee = await make_worker(specialization="trial_weld")
        await worked(foreman, trainee, 5)
        await trainee_promotions.open_promotions()
        [row] = await open_rows(db)
        await db.commit()
        return foreman, trainee, row

    async def test_the_offer_is_grouped_and_management_is_left_out(
        self, db, make_worker, make_post, worked, job_session, quiet_telegram
    ):
        await make_post("g_solder_a", group_code="solderer")
        await make_post("g_boss", group_code="management")
        await make_post("g_loose")
        await make_post(
            "trial_mixed",
            is_trainee=True,
            trainee_next_posts=["g_solder_a", "g_boss", "g_loose"],
        )
        foreman = await make_worker(role="sub_admin")
        trainee = await make_worker(specialization="trial_mixed")
        await worked(foreman, trainee, 5)
        await trainee_promotions.open_promotions()

        [question] = await trainee_promotions.list_open_promotions(db)

        assert [(c["code"], c["group_code"]) for c in question["choices"]] == [
            ("g_solder_a", "solderer"),
            ("g_loose", None),
        ]
        # Whatever the group's default is, it is not on this trial's offer,
        # so the group has none to fall back to and the screen asks for a post.
        assert question["groups"] == [
            {"code": "solderer", "label": "Паяльщики", "default_code": None},
            {"code": None, "label": "Інші посади", "default_code": None},
        ]

    async def test_the_groups_name_the_default_that_is_on_offer(
        self, db, make_worker, make_post, worked, job_session, quiet_telegram
    ):
        await self._a_welders_trial(db, make_worker, make_post, worked)

        [question] = await trainee_promotions.list_open_promotions(db)

        assert question["groups"] == [
            {"code": "solderer", "label": "Паяльщики", "default_code": None},
            {"code": "welder", "label": "Зварники", "default_code": "g_weld_b"},
        ]

    async def test_a_group_alone_ends_the_trial_on_its_default_post(
        self, client, db, make_worker, make_post, worked, auth_cookie, job_session, quiet_telegram
    ):
        foreman, trainee, row = await self._a_welders_trial(db, make_worker, make_post, worked)

        res = await client.post(
            RESOLVE.format(id=row.id),
            json={"chosen_group": "welder"},
            headers=auth_cookie(foreman),
        )

        assert res.status_code == 200, res.text
        assert res.json()["chosen_spec"] == "g_weld_b"
        db.expunge_all()
        moved = (await db.execute(select(Worker).where(Worker.id == trainee.id))).scalar_one()
        assert moved.specialization == "g_weld_b"

    async def test_a_post_picked_inside_the_group_wins_over_the_default(
        self, client, db, make_worker, make_post, worked, auth_cookie, job_session, quiet_telegram
    ):
        foreman, _, row = await self._a_welders_trial(db, make_worker, make_post, worked)

        res = await client.post(
            RESOLVE.format(id=row.id),
            json={"chosen_group": "welder", "chosen_spec": "g_weld_a"},
            headers=auth_cookie(foreman),
        )

        assert res.status_code == 200, res.text
        assert res.json()["chosen_spec"] == "g_weld_a"

    async def test_a_group_without_a_default_asks_for_the_post(
        self, client, db, make_worker, make_post, worked, auth_cookie, job_session, quiet_telegram
    ):
        foreman, _, row = await self._a_welders_trial(db, make_worker, make_post, worked)

        res = await client.post(
            RESOLVE.format(id=row.id),
            json={"chosen_group": "solderer"},
            headers=auth_cookie(foreman),
        )

        assert res.status_code == 422, res.text
        assert "У групі «Паяльщики» немає типової посади" in res.json()["detail"]
        assert (await open_rows(db))[0].id == row.id

    async def test_a_post_from_another_group_is_refused(
        self, client, db, make_worker, make_post, worked, auth_cookie, job_session, quiet_telegram
    ):
        foreman, _, row = await self._a_welders_trial(db, make_worker, make_post, worked)

        res = await client.post(
            RESOLVE.format(id=row.id),
            json={"chosen_group": "welder", "chosen_spec": "g_solder_a"},
            headers=auth_cookie(foreman),
        )

        assert res.status_code == 422, res.text
        assert "не з групи «Зварники»" in res.json()["detail"]

    async def test_a_group_with_nothing_on_offer_is_refused(
        self, client, db, make_worker, make_post, worked, auth_cookie, job_session, quiet_telegram
    ):
        foreman, _, row = await self._a_welders_trial(db, make_worker, make_post, worked)

        for group in ("feeder", "management"):
            res = await client.post(
                RESOLVE.format(id=row.id),
                json={"chosen_group": group},
                headers=auth_cookie(foreman),
            )
            assert res.status_code == 422, res.text
            assert "немає посади для цього стажування" in res.json()["detail"]

        res = await client.post(
            RESOLVE.format(id=row.id),
            json={"chosen_group": "painter"},
            headers=auth_cookie(foreman),
        )
        assert res.status_code == 422, res.text
        assert "Невідома група посади: painter" in res.json()["detail"]

    async def test_a_management_post_sent_by_hand_is_refused_by_its_group(
        self, client, db, make_worker, make_post, worked, auth_cookie, job_session, quiet_telegram
    ):
        # A management post cloned from «Працівник» passes the bundle rule;
        # the group is what keeps it off the internship's end.
        await make_post("g_boss", group_code="management")
        await make_post("trial_generic_boss", is_trainee=True)
        foreman = await make_worker(role="sub_admin")
        trainee = await make_worker(specialization="trial_generic_boss")
        await worked(foreman, trainee, 5)
        await trainee_promotions.open_promotions()
        [row] = await open_rows(db)
        await db.commit()

        res = await client.post(
            RESOLVE.format(id=row.id),
            json={"chosen_spec": "g_boss"},
            headers=auth_cookie(foreman),
        )

        assert res.status_code == 422, res.text
        assert "Посади керівництва не призначають на виході зі стажування" in res.json()["detail"]

    async def test_the_office_door_takes_the_group_too(
        self, client, db, make_worker, make_post, worked, auth_cookie, job_session, quiet_telegram
    ):
        _, _, row = await self._a_welders_trial(db, make_worker, make_post, worked)
        hr = await make_worker(role="hr")
        await db.commit()

        res = await client.post(
            OFFICE_RESOLVE.format(id=row.id),
            json={"chosen_group": "welder"},
            headers=auth_cookie(hr),
        )

        assert res.status_code == 200, res.text
        assert res.json()["chosen_spec"] == "g_weld_b"


class TestTheRuleOnItsOwn:
    """`promotion_refusal` — the floor under both the list and the request."""

    def test_an_ordinary_post_is_allowed(self, loaded_registry):
        assert (
            promotion_refusal(
                "packer",
                is_trainee_post=False,
                is_retired=False,
                default_role_code=POST_PACKER,
            )
            is None
        )

    def test_a_retired_post_is_not(self, loaded_registry):
        assert promotion_refusal(
            "packer",
            is_trainee_post=False,
            is_retired=True,
            default_role_code=POST_PACKER,
        )

    def test_a_trial_post_is_not(self, loaded_registry):
        assert promotion_refusal(
            "trainee",
            is_trainee_post=True,
            is_retired=False,
            default_role_code=POST_PACKER,
        )

    def test_a_post_whose_dictionary_entry_grants_rank_is_not(self, loaded_registry):
        assert promotion_refusal(
            "group_leader",
            is_trainee_post=False,
            is_retired=False,
            default_role_code=POST_GROUP_LEADER,
        )

    def test_the_two_top_job_titles_are_refused_by_what_they_grant(self, loaded_registry):
        """«Директор» and «Керівник зміни», refused for the true reason.

        Both used to be refused by NAME: they were the two job titles that
        predated «Довідник посад», so `promotion_refusal` carried a literal
        pair beside the check that reads bundle codes. «Ж-1b» (05.09.2026) made
        them dictionary rows whose `post_{id}` bundles stand at rank 6 and rank
        5, and both name checks went — a post is not management because
        somebody spelled it a particular way, it is management because of what
        its bundle hands out, and that is the one thing a trial period ending
        on a tablet may never do.

        Which is why the codes here are the post clones and not «super_admin»
        and «shift_lead»: the column the rule reads has held `post_{id}` on
        every row since D1, and a test that fed it the source bundle would have
        been asserting the refusal on data the plant does not store.
        """
        for code, base in (
            ("director", POST_DIRECTOR),
            ("shift_supervisor", POST_SHIFT_SUPERVISOR),
        ):
            refusal = promotion_refusal(
                code,
                is_trainee_post=False,
                is_retired=False,
                default_role_code=base,
            )
            assert refusal == "Ця посада дає права керівника - призначає її панель керування", code

    def test_and_a_post_that_grants_nothing_is_allowed_however_it_is_spelled(self, loaded_registry):
        """The other half of dropping the name checks, said out loud.

        A post code spelled like a bundle no longer refuses on sight. Nothing
        opens: `admin_posts.MANAGEMENT_SPECIALIZATIONS` still refuses to CREATE
        a dictionary row named after a live bundle, `default_role_code` is NOT
        NULL and is always the post's own clone (a CI gate), and every caller
        of this function reads a real dictionary row. What is gone is a second,
        weaker guard that answered a question about authority by looking at
        spelling — and answered it wrong in both directions the moment anybody
        renamed anything.
        """
        assert (
            promotion_refusal(
                "sub_admin",
                is_trainee_post=False,
                is_retired=False,
                default_role_code=POST_PACKER,
            )
            is None
        )

    def test_a_bundle_the_registry_cannot_name_refuses_instead_of_guessing(self):
        """Fail closed — and no `loaded_registry` here, on purpose.

        This is the process that has not read the database yet, which is the
        state «Ж-1b» made dangerous. `role_rank` answers through `get_role`,
        and `get_role` floors a `post_{id}` code it cannot find to «Працівник»
        — deliberately, so that a process on the shipped fallback map still
        lets the plant log in. Rank 0 is also exactly what an ordinary post
        hands out, so the rank check alone would wave «Директор» through, and
        the name check that used to stand beside it and would have caught that
        is gone.

        A bundle code that is not a post code takes the other road to the same
        zero: `get_role` returns nothing and `role_rank` reports 0.

        The refusal has to be the registry's and not the rank one — they are
        different repairs. «спробуйте ще раз за хвилину» is a wait, and the
        minute is ROLE_CACHE_TTL_SECONDS; «призначає її панель керування» is an
        instruction to go and use another screen, and it would be a lie here.
        """
        for code in (POST_DIRECTOR, "a_bundle_that_was_deleted"):
            refusal = promotion_refusal(
                "director",
                is_trainee_post=False,
                is_retired=False,
                default_role_code=code,
            )
            assert refusal, f"невідомий набір прав мусить відмовляти: {code}"
            assert "за хвилину" in refusal, code

    def test_a_retired_post_still_says_it_is_retired_when_the_registry_is_cold(self):
        """The order of the checks, pinned.

        The registry guard sits BELOW the two the person can act on. A post
        somebody withdrew from the dictionary is withdrawn whether or not this
        process has read `roles` yet, and telling that foreman to wait a minute
        would send him back to press the same button on the same dead post.
        """
        assert (
            promotion_refusal(
                "packer",
                is_trainee_post=False,
                is_retired=True,
                default_role_code=POST_PACKER,
            )
            == "Ця посада виведена з ужитку - оберіть чинну"
        )


class TestDaysPerPost:
    """«Э-1», owner 17.10.2026: every trainee post carries its own number of days.

    The constant five went; `specializations.trainee_days` is what the night
    compares against. The rest of the rule -- an hour, a distinct date, the
    post stamped on the mark -- is unchanged and pinned above.
    """

    async def test_a_three_day_post_ends_on_the_third_mark(
        self, db, make_worker, make_post, worked
    ):
        await make_post("trial_short", is_trainee=True, trainee_days=3)
        foreman = await make_worker(role="sub_admin")
        trainee = await make_worker(specialization="trial_short")
        await worked(foreman, trainee, 2, start=2)

        assert await trainee_promotions.finished_trials(db) == []

        await worked(foreman, trainee, 1, start=1)
        [finished] = await trainee_promotions.finished_trials(db)
        assert finished.worker_id == trainee.id
        assert finished.ended_on == today_kyiv() - timedelta(days=1)

    async def test_a_seven_day_post_does_not_end_on_the_fifth(
        self, db, make_worker, make_post, worked, job_session, quiet_telegram
    ):
        await make_post("trial_long", is_trainee=True, trainee_days=7)
        foreman = await make_worker(role="sub_admin")
        trainee = await make_worker(specialization="trial_long")
        await worked(foreman, trainee, 5, start=3)

        assert await trainee_promotions.open_promotions() == 0

        await worked(foreman, trainee, 2, start=1)
        assert await trainee_promotions.open_promotions() == 1
        [row] = await open_rows(db)
        # The row says how long the stage was, not the old constant.
        assert row.qualifying_days == 7
        assert row.ended_on == today_kyiv() - timedelta(days=1)

    async def test_changing_the_number_moves_everybody_already_on_the_post(
        self, db, make_worker, make_post, worked
    ):
        # Owner rule B2: the days are the person's marks, not a counter, so a
        # shorter stage ends at once for somebody who already has the days.
        spec = await make_post("trial_short", is_trainee=True, trainee_days=6)
        foreman = await make_worker(role="sub_admin")
        trainee = await make_worker(specialization="trial_short")
        await worked(foreman, trainee, 4)
        assert await trainee_promotions.finished_trials(db) == []

        spec.trainee_days = 4
        await db.flush()

        assert [r.worker_id for r in await trainee_promotions.finished_trials(db)] == [trainee.id]


class TestTheThirdAnswer:
    """«Продовжити стажування» («Э-2»): the question closes, the person stays a trainee.

    The row closes with `outcome = 'extended'`, the number of days and the
    reason; the next stage counts the marks after that row's `ended_on`
    against the number, and when it is reached the question comes back --
    which may be extended again, with no limit.
    """

    async def _ended(self, db, make_worker, make_post, worked, *, name="Стажер Подовжений"):
        await make_post("solder_end")
        await make_post(
            "trial_solderer", is_trainee=True, trainee_days=5, trainee_next_posts=["solder_end"]
        )
        foreman = await make_worker(role="sub_admin")
        lead = await make_worker(role="shift_lead", tg_chat_id="778002")
        trainee = await make_worker(specialization="trial_solderer", full_name=name)
        await worked(foreman, trainee, 5, start=20)
        await trainee_promotions.open_promotions()
        [row] = await open_rows(db)
        await db.commit()
        return foreman, lead, trainee, row

    async def _answered_days_ago(self, db, row_id: int, days: int) -> None:
        """Moves an answer into the past, so marks can fall on either side of it."""
        await db.execute(
            update(TraineePromotion)
            .where(TraineePromotion.id == row_id)
            .values(resolved_at=TraineePromotion.resolved_at - timedelta(days=days))
        )
        await db.commit()

    async def test_extending_closes_the_row_and_keeps_the_post(
        self, client, db, make_worker, make_post, worked, auth_cookie, job_session, quiet_telegram
    ):
        _, lead, trainee, row = await self._ended(db, make_worker, make_post, worked)

        res = await client.post(
            RESOLVE.format(id=row.id),
            json={"outcome": "extended", "extended_days": 3, "extension_reason": "Повільно паяє"},
            headers=auth_cookie(lead),
        )

        assert res.status_code == 200, res.text
        assert res.json()["chosen_label"] == "продовжено на 3 дні"
        db.expunge_all()
        closed = (
            await db.execute(select(TraineePromotion).where(TraineePromotion.id == row.id))
        ).scalar_one()
        assert closed.outcome == "extended"
        assert closed.extended_days == 3
        assert closed.extension_reason == "Повільно паяє"
        assert closed.resolved_at is not None
        assert closed.resolved_by_id == lead.id
        assert closed.resolved_by_name == lead.full_name
        fresh = (await db.execute(select(Worker).where(Worker.id == trainee.id))).scalar_one()
        assert fresh.specialization == "trial_solderer"
        assert fresh.archived_at is None
        # And the tablets stop asking.
        assert (await client.get(OPEN, headers=auth_cookie(lead))).json() == []

    async def test_the_next_count_starts_on_the_answer_day_against_the_extension(
        self, client, db, make_worker, make_post, worked, auth_cookie, job_session, quiet_telegram
    ):
        foreman, lead, trainee, row = await self._ended(db, make_worker, make_post, worked)
        res = await client.post(
            RESOLVE.format(id=row.id),
            json={"outcome": "extended", "extended_days": 3, "extension_reason": "Ще тиждень"},
            headers=auth_cookie(lead),
        )
        assert res.status_code == 200, res.text
        # The stage ended 20 days ago and the answer came 12 days ago.
        await self._answered_days_ago(db, row.id, 12)

        # The five days that ended the stage are spent: nothing opens tonight.
        assert await trainee_promotions.open_promotions() == 0
        # Days marked while the question waited are not the extension's: the
        # extension counts from the answer (the «Э» review).
        await worked(foreman, trainee, 4, start=13)
        assert await trainee_promotions.open_promotions() == 0
        await worked(foreman, trainee, 2, start=10)
        assert await trainee_promotions.open_promotions() == 0
        # The third mark after the ended stage ends the extension -- three, not five.
        await worked(foreman, trainee, 1, start=3)
        assert await trainee_promotions.open_promotions() == 1
        [again] = await open_rows(db)
        assert again.id != row.id
        assert again.qualifying_days == 3
        assert again.ended_on == today_kyiv() - timedelta(days=3)

    async def test_a_second_extension_is_allowed_and_counts_its_own_number(
        self, client, db, make_worker, make_post, worked, auth_cookie, job_session, quiet_telegram
    ):
        from services.trainee_stage import trial_progress

        foreman, lead, trainee, row = await self._ended(db, make_worker, make_post, worked)
        hr = await make_worker(role="hr")
        await client.post(
            RESOLVE.format(id=row.id),
            json={"outcome": "extended", "extended_days": 2, "extension_reason": "Перша"},
            headers=auth_cookie(lead),
        )
        await self._answered_days_ago(db, row.id, 10)
        await worked(foreman, trainee, 2, start=5)
        assert await trainee_promotions.open_promotions() == 1
        [second] = await open_rows(db)
        await db.commit()

        res = await client.post(
            OFFICE_RESOLVE.format(id=second.id),
            json={"outcome": "extended", "extended_days": 4, "extension_reason": "Друга"},
            headers=auth_cookie(hr),
        )

        assert res.status_code == 200, res.text
        db.expunge_all()
        progress = await trial_progress(db, trainee.id)
        assert progress is not None
        assert (progress.days, progress.required) == (0, 4)
        assert progress.reason == "Друга"
        # Answered today, so the stage runs from today: «0 з 4».
        assert progress.since == today_kyiv() - timedelta(days=1)
        closed = (
            (
                await db.execute(
                    select(TraineePromotion.outcome).where(TraineePromotion.worker_id == trainee.id)
                )
            )
            .scalars()
            .all()
        )
        assert closed == ["extended", "extended"]

    async def test_the_journal_and_telegram_say_who_by_how_much_and_why(
        self, client, db, make_worker, make_post, worked, auth_cookie, job_session, quiet_telegram
    ):
        from database.models import WorkerJournalEntry

        _, lead, trainee, row = await self._ended(
            db, make_worker, make_post, worked, name="Коваль Ірина"
        )
        quiet_telegram.clear()

        await client.post(
            RESOLVE.format(id=row.id),
            json={"outcome": "extended", "extended_days": 5, "extension_reason": "Мало практики"},
            headers=auth_cookie(lead),
        )

        line = "Стажування Коваль Ірина продовжено на 5 днів: Мало практики"
        logged = (
            (
                await db.execute(
                    select(AdminActionLog).where(
                        AdminActionLog.action_type == "Посади",
                        AdminActionLog.description == line,
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(logged) == 1
        assert logged[0].admin_name == lead.full_name
        journal = (
            (
                await db.execute(
                    select(WorkerJournalEntry).where(WorkerJournalEntry.worker_id == trainee.id)
                )
            )
            .scalars()
            .all()
        )
        assert [(e.action_type, e.details) for e in journal] == [("post", line)]
        [(chat_ids, text)] = quiet_telegram
        assert lead.tg_chat_id in chat_ids
        assert text == (
            f"Стажування Коваль Ірина продовжено на 5 днів ({lead.full_name}): Мало практики"
        )

    async def test_a_reason_and_a_number_in_range_are_required(
        self, client, db, make_worker, make_post, worked, auth_cookie, job_session, quiet_telegram
    ):
        _, lead, _, row = await self._ended(db, make_worker, make_post, worked)

        no_reason = await client.post(
            RESOLVE.format(id=row.id),
            json={"outcome": "extended", "extended_days": 3, "extension_reason": "  "},
            headers=auth_cookie(lead),
        )
        too_long = await client.post(
            RESOLVE.format(id=row.id),
            json={"outcome": "extended", "extended_days": 31, "extension_reason": "Так"},
            headers=auth_cookie(lead),
        )

        assert no_reason.status_code == 422
        assert "причину" in no_reason.json()["detail"]
        assert too_long.status_code == 422
        assert "1-30" in too_long.json()["detail"]
        assert [r.id for r in await open_rows(db)] == [row.id]

    async def test_a_foreman_below_the_question_is_refused_on_the_tablet(
        self, client, db, make_worker, make_post, worked, auth_cookie, job_session, quiet_telegram
    ):
        foreman, _, _, row = await self._ended(db, make_worker, make_post, worked)
        outsider = await make_worker()

        tablet = await client.post(
            RESOLVE.format(id=row.id),
            json={"outcome": "extended", "extended_days": 3, "extension_reason": "Так"},
            headers=auth_cookie(foreman),
        )
        office = await client.post(
            OFFICE_RESOLVE.format(id=row.id),
            json={"outcome": "extended", "extended_days": 3, "extension_reason": "Так"},
            headers=auth_cookie(outsider),
        )

        assert tablet.status_code == 403
        assert tablet.json()["detail"] == trainee_promotions.EXTENSION_TABLET_REFUSAL
        assert office.status_code == 403
        assert [r.id for r in await open_rows(db)] == [row.id]


EXTEND_BODY = {"outcome": "extended", "extended_days": 3, "extension_reason": "Ще тиждень"}


class TestWhoMayExtend:
    """The extension runs the actor guards the other two endings run (the «Э» review).

    Before the fix a group leader extended his own stage and a shift lead's,
    both answered 200, while «Не пройшов» on that shift lead was a 403: one
    question with answers that disagreed about who may give them.
    """

    @pytest.fixture(autouse=True)
    async def _posts(self, make_post):
        await make_post("solder_end")
        await make_post("trial_solderer", is_trainee=True, trainee_next_posts=["solder_end"])

    async def _question(self, db, worker) -> TraineePromotion:
        row = TraineePromotion(
            worker_id=worker.id,
            worker_name=worker.full_name,
            spec_code="trial_solderer",
            qualifying_days=5,
            ended_on=today_kyiv(),
        )
        db.add(row)
        await db.commit()
        return row

    async def test_nobody_extends_their_own_stage(
        self, client, db, make_worker, auth_cookie, quiet_telegram
    ):
        lead = await make_worker(role="shift_lead", specialization="trial_solderer")
        row = await self._question(db, lead)

        res = await client.post(
            RESOLVE.format(id=row.id), json=EXTEND_BODY, headers=auth_cookie(lead)
        )

        assert res.status_code == 403
        assert "самому собі" in res.json()["detail"]
        assert [r.id for r in await open_rows(db)] == [row.id]

    async def test_a_peer_is_refused_on_the_tablet(
        self, client, db, make_worker, auth_cookie, quiet_telegram
    ):
        lead = await make_worker(role="shift_lead")
        peer = await make_worker(role="shift_lead", specialization="trial_solderer")
        row = await self._question(db, peer)

        res = await client.post(
            RESOLVE.format(id=row.id), json=EXTEND_BODY, headers=auth_cookie(lead)
        )

        assert res.status_code == 403
        assert [r.id for r in await open_rows(db)] == [row.id]

    async def test_management_is_extended_only_from_the_top_tier(
        self, client, db, make_worker, auth_cookie, quiet_telegram
    ):
        # HR holds REGISTER_WORKERS and outranks a foreman, and still may not
        # decide about a manager's trial -- the line `_fail_promotion` holds.
        hr = await make_worker(role="hr")
        foreman = await make_worker(role="sub_admin", specialization="trial_solderer")
        row = await self._question(db, foreman)

        res = await client.post(
            OFFICE_RESOLVE.format(id=row.id), json=EXTEND_BODY, headers=auth_cookie(hr)
        )

        assert res.status_code == 403
        assert "керівництву" in res.json()["detail"]
        assert [r.id for r in await open_rows(db)] == [row.id]

    async def test_the_director_extends_a_shift_lead(
        self, client, db, make_worker, auth_cookie, quiet_telegram
    ):
        director = await make_worker(role="super_admin")
        lead = await make_worker(role="shift_lead", specialization="trial_solderer")
        row = await self._question(db, lead)

        res = await client.post(
            OFFICE_RESOLVE.format(id=row.id), json=EXTEND_BODY, headers=auth_cookie(director)
        )

        assert res.status_code == 200, res.text
        assert await open_rows(db) == []
