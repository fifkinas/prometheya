"""What somebody IS, and the two doors that write the reason behind it.

«К-N16», owner 11.09.2026. Three things are pinned here:

- **the rule itself**, case by case, against the copy the screens hold in
  `Frontend/src/lib/workerStatus.ts`. The cases below are named for the ones in
  `workerStatus.test.ts` and assert the same three Ukrainian words, so a change
  to either side turns the other's test red in the same push. That is the whole
  defence against two copies of one rule drifting apart.
- **the failed trial period**, which archives the person with the reason on
  them, stamps the end of the internship and closes the question.
- **the two bugs the item names**: archiving somebody used to leave their open
  trial question blocking every tablet in the plant (bug 1), and the list the
  tablets read did not skip people who had left (bug 2).
"""

from datetime import timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from core.errors import ConflictError, ForbiddenError
from core.timeutils import now_kyiv, today_kyiv
from core.worker_status import status_of
from database.models import (
    AdminActionLog,
    TraineePromotion,
    Worker,
    WorkerJournalEntry,
    WorkerSession,
)
from services import employment_dates, trainee_promotions
from services.admin_archive import (
    list_archived_workers,
    list_failed_trainees,
    remove_worker,
    restore_worker,
)

pytestmark = pytest.mark.db


class _Handle:
    """Hands the 00:05 job the test's session instead of letting it open its own."""

    def __init__(self, session):
        self._session = session

    async def __aenter__(self):
        return self._session

    async def __aexit__(self, *exc):
        return False


@pytest.fixture
def job_session(db, monkeypatch):
    monkeypatch.setattr(employment_dates, "AsyncSessionLocal", lambda: _Handle(db))


@pytest.fixture
def quiet_telegram(monkeypatch):
    """Captures what the un-archiving job would have sent, so no test reaches Telegram."""
    sent: list[tuple[set, str]] = []

    async def capture(chat_ids, text, document=None):
        sent.append((set(chat_ids), text))

    monkeypatch.setattr(employment_dates, "notify_chats", capture)
    return sent


def _device(worker: Worker, jti: str) -> WorkerSession:
    """One signed-in device, the shape every login path writes."""
    return WorkerSession(
        worker_id=worker.id,
        jti=jti,
        device_label="Планшет",
        expires_at=now_kyiv() + timedelta(days=1),
    )


async def _question(db, worker, *, spec_code: str = "trial_solderer") -> TraineePromotion:
    """One unanswered trial-period question, exactly as the nightly pass opens it."""
    row = TraineePromotion(
        worker_id=worker.id,
        worker_name=worker.full_name,
        spec_code=spec_code,
        qualifying_days=5,
        ended_on=today_kyiv(),
    )
    db.add(row)
    await db.flush()
    return row


async def _reload(db, worker_id: int) -> Worker:
    """Read the row back after a service committed, rather than trusting a stale object."""
    return (await db.execute(select(Worker).where(Worker.id == worker_id))).scalar_one()


class TestTheStatusRule:
    """The same three cases `workerStatus.test.ts` asserts, in the same order.

    No database: the rule is two columns in and one word out, and pinning it
    through a session would only test SQLAlchemy.
    """

    def test_somebody_who_is_not_archived_is_working(self):
        assert status_of(None, None) == "Працює"

    def test_a_failed_trial_reads_as_internship_failed(self):
        assert status_of(now_kyiv(), "internship_failed") == "Не пройшов стажування"

    def test_every_other_archived_person_reads_as_dismissed(self):
        assert status_of(now_kyiv(), "dismissed") == "Звільнений"
        # Everybody archived before the column existed. The plant knows they
        # left and not why, and that is what the plain word says.
        assert status_of(now_kyiv(), None) == "Звільнений"

    def test_the_reason_is_read_only_off_somebody_actually_archived(self):
        # `ck_workers_archive_reason_archived` forbids this row, but the rule
        # must not lean on the constraint: a screen holding a stale reason
        # after a restore has to say «Працює».
        assert status_of(None, "internship_failed") == "Працює"


class TestAFailedTrialPeriod:
    """What the second ending writes, answered by «Керівник зміни».

    A foreman answered it here until 20.09.2026; «Р-17» moved the question one
    step up the ladder, so the actor below is the rank that is asked now.
    """

    async def test_it_archives_the_person_with_the_reason_and_closes_the_question(
        self, db, make_worker
    ):
        lead = await make_worker(role="shift_lead")
        trainee = await make_worker(role="worker", specialization="trial_solderer")
        trainee_id = trainee.id
        question = await _question(db, trainee)

        await trainee_promotions.resolve_promotion(db, question.id, None, lead, outcome="failed")

        person = await _reload(db, trainee_id)
        assert person.archived_at is not None
        assert person.archive_reason == "internship_failed"
        # The internship ended the day somebody said so, like a promotion.
        assert person.internship_ended_on == today_kyiv()
        assert status_of(person.archived_at, person.archive_reason) == "Не пройшов стажування"

    async def test_the_question_closes_as_failed_and_names_who_answered(self, db, make_worker):
        lead = await make_worker(role="shift_lead", full_name="Керівник Перший")
        trainee = await make_worker(role="worker", specialization="trial_solderer")
        question = await _question(db, trainee)
        question_id = question.id

        await trainee_promotions.resolve_promotion(db, question_id, None, lead, outcome="failed")

        closed = (
            await db.execute(select(TraineePromotion).where(TraineePromotion.id == question_id))
        ).scalar_one()
        assert closed.resolved_at is not None
        assert closed.resolved_by_name == "Керівник Перший"
        assert closed.outcome == "failed"
        # No post, and the CHECK is written so a failed row may carry none.
        assert closed.chosen_spec is None

    async def test_the_person_is_listed_apart_from_the_archive(self, db, make_worker):
        # «К-N16b», owner 12.09.2026: «не должны в архив попадать», and
        # «отдельная колонка, отдельный фильтр, в отдельном всём». Until that
        # evening this list WAS the archive filtered by reason. The two are one
        # predicate apart now, and neither may ever hold the other's people.
        lead = await make_worker(role="shift_lead")
        trainee = await make_worker(
            role="worker", specialization="trial_solderer", full_name="Стажер Степан"
        )
        question = await _question(db, trainee)

        await trainee_promotions.resolve_promotion(db, question.id, None, lead, outcome="failed")

        assert await list_archived_workers(db) == []
        [row] = await list_failed_trainees(db)
        assert row["full_name"] == "Стажер Степан"
        # The code stays on the row although this list holds one reason: the
        # badge is derived from the pair by one rule, and a row carrying only a
        # stamp would make the screen guess which word to print.
        assert row["archive_reason"] == "internship_failed"

    async def test_one_line_is_written_about_it_and_it_never_says_archive(self, db, make_worker):
        # `admin_archive.archive` writes nothing for this ending, so the trial's
        # own door is the only writer. Two lines would be two sentences about
        # one event, and the one from the archive would call it archiving.
        lead = await make_worker(role="shift_lead", full_name="Керівник Перший")
        trainee = await make_worker(
            role="worker", specialization="trial_solderer", full_name="Стажер Степан"
        )
        trainee_id = trainee.id
        question = await _question(db, trainee)

        await trainee_promotions.resolve_promotion(db, question.id, None, lead, outcome="failed")

        logged = (
            (
                await db.execute(
                    select(AdminActionLog).where(
                        AdminActionLog.description.contains("Стажер Степан")
                    )
                )
            )
            .scalars()
            .all()
        )
        journalled = (
            (
                await db.execute(
                    select(WorkerJournalEntry).where(WorkerJournalEntry.worker_id == trainee_id)
                )
            )
            .scalars()
            .all()
        )
        assert len(logged) == 1
        assert len(journalled) == 1
        assert "Стажування не пройдено" in logged[0].description
        for text in (logged[0].description, journalled[0].details):
            assert "архів" not in text.lower()

    async def test_it_ends_every_device_the_person_was_signed_in_on(self, db, make_worker):
        # The two lines `admin_archive.archive` exists to hold, and the whole
        # difference between «в архіві» and an account that still signs in from
        # anywhere. Asserted on THIS path because it is the newer of the two
        # doors: the dossier's has had them since the archive shipped.
        lead = await make_worker(role="shift_lead")
        trainee = await make_worker(role="worker", specialization="trial_solderer")
        trainee_id = trainee.id
        before = trainee.token_version or 0
        db.add(_device(trainee, "failed-trial-tablet"))
        question = await _question(db, trainee)

        await trainee_promotions.resolve_promotion(db, question.id, None, lead, outcome="failed")

        person = await _reload(db, trainee_id)
        # The bump reaches cookies minted before `sid` existed; the revoke is
        # what stops «Пристрої» insisting the phone is still signed in.
        assert person.token_version == before + 1
        live = (
            (
                await db.execute(
                    select(WorkerSession).where(
                        WorkerSession.worker_id == trainee_id,
                        WorkerSession.revoked_at.is_(None),
                    )
                )
            )
            .scalars()
            .all()
        )
        assert live == []

    async def test_a_second_press_is_told_how_the_trial_ended(self, db, make_worker):
        lead = await make_worker(role="shift_lead", full_name="Керівник Перший")
        trainee = await make_worker(role="worker", specialization="trial_solderer")
        question = await _question(db, trainee)
        question_id = question.id
        await trainee_promotions.resolve_promotion(db, question_id, None, lead, outcome="failed")

        with pytest.raises(ConflictError) as refusal:
            await trainee_promotions.resolve_promotion(
                db, question_id, None, lead, outcome="failed"
            )

        # A closed failed row carries no post, so the sentence names the ending.
        # Without this the wording regresses to an empty post label and the
        # second person to answer reads «Це вже вирішив(ла) Петро: «»».
        assert "Не пройшов стажування" in refusal.value.detail
        assert "Керівник Перший" in refusal.value.detail


class TestArchivingSomebodyWithAnOpenQuestion:
    async def test_it_closes_the_question(self, db, make_worker):
        # Bug 1: the question used to stay open, blocking every tablet with
        # «ким тепер буде ця людина?» about somebody who had left.
        boss = await make_worker(role="super_admin")
        trainee = await make_worker(role="worker", specialization="trial_solderer")
        question = await _question(db, trainee)
        question_id = question.id

        await remove_worker(db, trainee.id, boss, mode="archive")

        closed = (
            await db.execute(select(TraineePromotion).where(TraineePromotion.id == question_id))
        ).scalar_one()
        assert closed.resolved_at is not None
        assert closed.outcome == "failed"

    async def test_the_dossier_button_still_files_them_as_dismissed(self, db, make_worker):
        # The row closes as `failed` because that is the only shape the CHECK
        # allows without a post — but the PERSON was dismissed, and the status
        # everybody reads comes from the reason on the card, not from the row.
        boss = await make_worker(role="super_admin")
        trainee = await make_worker(role="worker", specialization="trial_solderer")
        trainee_id = trainee.id
        await _question(db, trainee)

        await remove_worker(db, trainee_id, boss, mode="archive")

        person = await _reload(db, trainee_id)
        assert person.archive_reason == "dismissed"
        assert status_of(person.archived_at, person.archive_reason) == "Звільнений"


class TestTheListTheTabletsRead:
    async def test_it_skips_people_who_are_archived(self, db, make_worker):
        # Bug 2: a question about somebody who had left could not be answered
        # — the resolve path promotes a person, and there was nobody to
        # promote — so it sat on every tablet until the card was deleted.
        working = await make_worker(role="worker", specialization="trial_solderer")
        left = await make_worker(role="worker", specialization="trial_solderer")
        await _question(db, working)
        await _question(db, left)
        left.archived_at = now_kyiv()
        left.archive_reason = "dismissed"
        await db.flush()

        listed = await trainee_promotions.list_open_promotions(db)

        assert [row["worker_id"] for row in listed] == [working.id]


class TestWhoMayEndATrialThisWay:
    """The tablet door writes what the dossier door writes, so it asks the same three questions.

    Answering «Не пройшов стажування» archives: the `token_version` bump, the
    session revoke, the refusal in `get_current_user`. The route is behind
    SUBMIT_REPORTS — which «Старший» holds at rank 1, deliberately not
    management — and the list of open questions is plant-wide rather than the
    answering foreman's own roster, so the refusals below are what stop the
    lowest bundle that can mark attendance from archiving anybody who has a
    trial open. The promoted ending runs the same ladder inside
    `apply_post_rights`.

    Since 12.09.2026 there is a fourth question, asked first: the owner's
    «бригадир и выше», moved one step up on 20.09.2026 («Р-17») to
    «груп лідер и выше». SUBMIT_REPORTS is what opens the tablet's list, and «Старший»
    holds it at rank 1 — so the right alone cannot decide this, and
    `may_end_a_trial` asks the rank instead. It lives in the service rather
    than in either route, because the tablet door and the office door would
    otherwise be free to answer differently about the same person.
    """

    async def test_a_senior_may_not_end_a_trial_any_more(self, db, make_worker):
        # Reversed by the owner on 12.09.2026: «бригадир и выше». A senior
        # stands at rank 1 — he watches the trainee all shift and may still
        # PROMOTE him, but the ending that closes somebody's access to the
        # plant is not his to press. The refusal names who to call, because a
        # senior alone on a shift otherwise has no way forward at all.
        senior = await make_worker(role="senior")
        trainee = await make_worker(role="worker", specialization="trial_solderer")
        trainee_id = trainee.id
        question = await _question(db, trainee)

        with pytest.raises(ForbiddenError) as refusal:
            await trainee_promotions.resolve_promotion(
                db, question.id, None, senior, outcome="failed"
            )

        assert "груп лідер або вище" in refusal.value.detail
        # Nothing is re-read after a refusal here, and the three refusals below
        # do not either: `resolve_promotion` rolls the session back before it
        # re-raises, and this suite's session joins the fixture's transaction
        # as a savepoint — so the rollback unwinds the test's own inserts and
        # there is no row left to look at. That the trial really does end when
        # the rank is right is the test underneath.
        assert trainee_id is not None

    async def test_a_foreman_may_not_end_one_any_more(self, db, make_worker):
        # «Р-17», owner 20.09.2026: «только груп лидер и керівник зміни». The
        # foreman answered this from 12.09.2026 until today; the refusal says
        # the question is already waiting for the two who answer it now.
        foreman = await make_worker(role="sub_admin")
        trainee = await make_worker(role="worker", specialization="trial_solderer")
        question = await _question(db, trainee)

        with pytest.raises(ForbiddenError) as refusal:
            await trainee_promotions.resolve_promotion(
                db, question.id, None, foreman, outcome="failed"
            )

        assert refusal.value.detail == trainee_promotions.TRIAL_ENDING_REFUSAL

    @pytest.mark.parametrize("role", ["hr", "shift_lead"])
    async def test_rank_four_and_five_end_one(self, db, make_worker, role):
        # The two ranks the rule names. «HR-Менеджер» stands on rank 4 too: she
        # is not ASKED (she holds no SUBMIT_REPORTS), but the office door is
        # hers and she may still answer there.
        actor = await make_worker(role=role)
        trainee = await make_worker(role="worker", specialization="trial_solderer")
        trainee_id = trainee.id
        question = await _question(db, trainee)

        await trainee_promotions.resolve_promotion(db, question.id, None, actor, outcome="failed")

        assert (await _reload(db, trainee_id)).archive_reason == "internship_failed"

    async def test_the_director_is_excused_not_refused(self, db, make_worker):
        # «Р-17»: the question stops chasing the director, and he may still
        # close a trial by hand from «Люди → Стажування».
        director = await make_worker(role="super_admin")
        trainee = await make_worker(role="worker", specialization="trial_solderer")
        trainee_id = trainee.id
        question = await _question(db, trainee)

        await trainee_promotions.resolve_promotion(
            db, question.id, None, director, outcome="failed"
        )

        assert (await _reload(db, trainee_id)).archive_reason == "internship_failed"
        assert trainee_promotions.asked_about_trials(director) is False

    async def test_nobody_archives_themselves_with_it(self, db, make_worker):
        # A senior on a trial post sees his OWN question on the plant-wide list.
        senior = await make_worker(role="senior", specialization="trial_solderer")
        question = await _question(db, senior)

        with pytest.raises(ForbiddenError) as refusal:
            await trainee_promotions.resolve_promotion(
                db, question.id, None, senior, outcome="failed"
            )

        assert "самого себе" in refusal.value.detail

    async def test_a_peer_or_a_superior_is_refused(self, db, make_worker):
        senior = await make_worker(role="senior")
        foreman = await make_worker(role="sub_admin", specialization="trial_solderer")
        question = await _question(db, foreman)

        with pytest.raises(HTTPException) as refusal:
            await trainee_promotions.resolve_promotion(
                db, question.id, None, senior, outcome="failed"
            )

        assert refusal.value.status_code == 403

    async def test_management_leaves_the_roster_only_from_the_top_tier(self, db, make_worker):
        # HR outranks a foreman and still may not archive one — the same line
        # the dossier door has held since ARCHIVE_WORKERS reached her.
        hr = await make_worker(role="hr")
        foreman = await make_worker(role="sub_admin", specialization="trial_solderer")
        question = await _question(db, foreman)

        with pytest.raises(ForbiddenError) as refusal:
            await trainee_promotions.resolve_promotion(db, question.id, None, hr, outcome="failed")

        assert "архівувати керівництво" in refusal.value.detail


class TestComingBackOutOfTheArchive:
    async def test_the_reason_goes_with_the_archive_it_explains(self, db, make_worker):
        boss = await make_worker(role="super_admin")
        leaver = await make_worker(role="worker")
        leaver_id = leaver.id
        await remove_worker(db, leaver_id, boss, mode="archive")

        await restore_worker(db, leaver_id, boss)

        person = await _reload(db, leaver_id)
        # Leaving it behind would break `ck_workers_archive_reason_archived`
        # and would put «Звільнений» on somebody standing in the shop.
        assert person.archive_reason is None
        assert status_of(person.archived_at, person.archive_reason) == "Працює"

    async def test_the_00_05_job_leaves_a_reasoned_card_and_releases_the_rest(
        self, db, make_worker, job_session, quiet_telegram
    ):
        # A card carrying a reason AND a due `starts_on` — a leaver whose card
        # was given a return date before «К-N16b» froze the field. Until «Ш-6»
        # the job released it and had to clear the reason in the same UPDATE,
        # or `ck_workers_archive_reason_archived` rolled back the whole batch.
        # Since «Ш-6» a reason means the card was archived on purpose and the
        # date never undoes that: it stays, and the batch beside it still
        # comes out.
        reasoned = await make_worker(
            role="worker",
            unique_code="N16RET",
            starts_on=today_kyiv(),
            archived_at=now_kyiv(),
        )
        reasoned.archive_reason = "dismissed"
        starter = await make_worker(
            role="worker", unique_code="N16NEW", starts_on=today_kyiv(), archived_at=now_kyiv()
        )
        await db.flush()

        await employment_dates.unarchive_started()

        # `refresh`, not a second select: the job releases the backlog with one
        # UPDATE carrying `synchronize_session=False`, so the row in the
        # session's identity map still holds the pre-job values and a plain
        # query would hand back that object unchanged.
        await db.refresh(reasoned)
        await db.refresh(starter)
        assert reasoned.archived_at is not None
        assert reasoned.archive_reason == "dismissed"
        assert status_of(reasoned.archived_at, reasoned.archive_reason) == "Звільнений"
        assert starter.archived_at is None
        assert status_of(starter.archived_at, starter.archive_reason) == "Працює"
