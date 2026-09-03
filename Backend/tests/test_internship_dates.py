"""Three dates on the card, and the doors that stamp them.

Batch «Е6». The trainee machinery already knew when a trial period ENDED —
`trainee_promotions` counts five qualifying days out of attendance. What the
office could not answer was «відколи він стажується?», nor
«з якого числа він так оформлений?» — nothing on the card said, and scrolling
the journal is not an answer to a question payroll asks every month.

So `workers` carries three nullable dates, and the whole subject here is who
writes them and when:

- `internship_started_on` — the day somebody went onto a trainee post, whether
  by registration or by a dossier save.
- `internship_ended_on` — the day somebody came off it. Stamped by the answer
  on the tablet (test_trainee_promotions.py) and by the dossier save that
  assigns a real post, which IS the force-complete the owner asked for (B3).
- `employment_kind_since` — the day the office filed somebody as «офіційно»,
  «неофіційно» or «стажер».

Two things these tests exist to keep true. First, B2: the qualifying-day
counter is derived from attendance and from nothing else, so no post edit can
reset somebody's five days — the days belong to the person. Second, invariant
9: «закінчилось раніше, ніж почалось» is refused by the database, not only by
the service that writes it.
"""

from datetime import timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from core.timeutils import today_kyiv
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

REGISTER = "/api/v1/admin/workers"
CARD = "/api/v1/admin/worker/{id}/specialization"


class _Handle:
    """Hands the nightly job the test's session instead of opening its own."""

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
    """A row in «Довідник посад» with a code no other test can be holding."""

    made: list[str] = []

    async def _make(code: str, **kwargs) -> Specialization:
        spec = Specialization(
            code=code,
            label_uk=kwargs.pop("label_uk", f"Посада {code}"),
            display_order=kwargs.pop("display_order", 700 + len(made)),
            **kwargs,
        )
        db.add(spec)
        await db.flush()
        made.append(code)
        return spec

    return _make


@pytest.fixture
def worked(db):
    """Marks somebody present on N days, an eight-hour shift on each.

    One shift per foreman per date (`uq_shifts_foreman_date`), and `spec_code`
    stamped with the post held on the day — exactly as the real write paths
    stamp it, because that stamp is what the qualifying-day count reads.
    """

    async def _worked(foreman, worker, days: int, *, spec_code: str | None = None, start=1):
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
                    is_present=True,
                    hours=8,
                    minutes=0,
                    spec_code=spec_code if spec_code is not None else worker.specialization,
                )
            )
        await db.flush()

    return _worked


async def open_row_for(db, worker_id: int) -> TraineePromotion | None:
    return (
        await db.execute(
            select(TraineePromotion).where(
                TraineePromotion.worker_id == worker_id,
                TraineePromotion.resolved_at.is_(None),
            )
        )
    ).scalar_one_or_none()


class TestTheDossierMovingSomebodyOffTheTrainingPost:
    """B3, the force-complete. There is no separate button, because the action
    the office already has — «постав людині справжню посаду» — is the decision,
    and a question left open on the tablets after it would be asking the plant
    something it has just answered."""

    async def test_a_real_post_ends_the_internship_and_answers_the_question(
        self, client, db, make_worker, make_post, worked, auth_cookie, quiet_telegram, job_session
    ):
        await make_post("solder_end")
        await make_post("connector_end")
        await make_post(
            "trial_solderer",
            is_trainee=True,
            trainee_next_posts=["solder_end", "connector_end"],
        )
        hr = await make_worker(role="hr", full_name="Кадровик Ольга")
        foreman = await make_worker(role="sub_admin")
        trainee = await make_worker(
            specialization="trial_solderer",
            internship_started_on=today_kyiv() - timedelta(days=20),
        )
        await worked(foreman, trainee, 5)
        await trainee_promotions.open_promotions()
        assert await open_row_for(db, trainee.id) is not None
        await db.commit()

        res = await client.put(
            CARD.format(id=trainee.id),
            json={"specialization": "solder_end"},
            headers=auth_cookie(hr),
        )

        assert res.status_code == 200, res.text
        db.expunge_all()
        fresh = (await db.execute(select(Worker).where(Worker.id == trainee.id))).scalar_one()
        assert fresh.specialization == "solder_end"
        assert fresh.internship_ended_on == today_kyiv()
        # The start is evidence somebody stamped; a save about the end does not
        # get to rewrite it.
        assert fresh.internship_started_on == today_kyiv() - timedelta(days=20)

        closed = (
            await db.execute(
                select(TraineePromotion).where(TraineePromotion.worker_id == trainee.id)
            )
        ).scalar_one()
        assert closed.resolved_at is not None
        assert closed.chosen_spec == "solder_end"
        assert closed.resolved_by_name == "Кадровик Ольга"

    async def test_and_the_journal_line_says_the_question_was_closed(
        self, client, db, make_worker, make_post, worked, auth_cookie, quiet_telegram, job_session
    ):
        # One decision, one line — the post change and what it meant for the
        # internship are the same save and read as one sentence.
        await make_post("solder_end")
        await make_post("connector_end")
        await make_post(
            "trial_solderer",
            is_trainee=True,
            trainee_next_posts=["solder_end", "connector_end"],
        )
        hr = await make_worker(role="hr")
        foreman = await make_worker(role="sub_admin")
        trainee = await make_worker(specialization="trial_solderer", full_name="Коваль Петро")
        await worked(foreman, trainee, 5)
        await trainee_promotions.open_promotions()
        await db.commit()

        res = await client.put(
            CARD.format(id=trainee.id),
            json={"specialization": "solder_end"},
            headers=auth_cookie(hr),
        )
        assert res.status_code == 200, res.text

        db.expunge_all()
        line = (
            (
                await db.execute(
                    select(AdminActionLog)
                    .where(AdminActionLog.action_type == "Профіль")
                    .order_by(AdminActionLog.id.desc())
                )
            )
            .scalars()
            .first()
        )
        assert line is not None
        assert "Коваль Петро" in line.description
        assert "стажування закінчено" in line.description

    async def test_clearing_the_post_withdraws_the_question_instead(
        self, client, db, make_worker, make_post, worked, auth_cookie, quiet_telegram, job_session
    ):
        # There is no post to answer with, and a row cannot close without one
        # (ck_trainee_promotions_resolved). The internship still ended.
        await make_post("solder_end")
        await make_post("connector_end")
        await make_post(
            "trial_solderer",
            is_trainee=True,
            trainee_next_posts=["solder_end", "connector_end"],
        )
        hr = await make_worker(role="hr")
        foreman = await make_worker(role="sub_admin")
        trainee = await make_worker(specialization="trial_solderer")
        await worked(foreman, trainee, 5)
        await trainee_promotions.open_promotions()
        await db.commit()

        res = await client.put(
            CARD.format(id=trainee.id),
            json={"specialization": None},
            headers=auth_cookie(hr),
        )

        assert res.status_code == 200, res.text
        db.expunge_all()
        fresh = (await db.execute(select(Worker).where(Worker.id == trainee.id))).scalar_one()
        assert fresh.specialization is None
        assert fresh.internship_ended_on == today_kyiv()
        assert (
            await db.execute(
                select(TraineePromotion).where(TraineePromotion.worker_id == trainee.id)
            )
        ).scalar_one_or_none() is None

    async def test_a_future_hire_taken_off_before_day_one_never_interned(
        self, client, db, make_worker, make_post, auth_cookie
    ):
        # Entered for Monday onto a trainee post, moved onto something else on
        # Friday. An end date before the start date is nonsense, and backdating
        # the start would be inventing a fact — so the pair is cleared.
        await make_post("solder_end")
        await make_post("trial_solderer", is_trainee=True, trainee_next_posts=["solder_end"])
        hr = await make_worker(role="hr")
        hire = await make_worker(
            specialization="trial_solderer",
            internship_started_on=today_kyiv() + timedelta(days=4),
            starts_on=today_kyiv() + timedelta(days=4),
        )
        await db.commit()

        res = await client.put(
            CARD.format(id=hire.id),
            json={"specialization": "solder_end"},
            headers=auth_cookie(hr),
        )

        assert res.status_code == 200, res.text
        db.expunge_all()
        fresh = (await db.execute(select(Worker).where(Worker.id == hire.id))).scalar_one()
        assert fresh.internship_started_on is None
        assert fresh.internship_ended_on is None


class TestTheDossierMovingSomebodyOntoIt:
    async def test_the_internship_starts_today_and_the_old_end_is_cleared(
        self, client, db, make_worker, make_post, auth_cookie
    ):
        # A packer put back onto a trial post — a new machine, a new trade. The
        # two dates describe the CURRENT internship, so last year's end date
        # would make the card read «стажується з сьогодні по торік».
        await make_post("plain_packer")
        await make_post("trial_solderer", is_trainee=True, trainee_next_posts=["plain_packer"])
        hr = await make_worker(role="hr")
        packer = await make_worker(
            specialization="plain_packer",
            internship_started_on=today_kyiv() - timedelta(days=400),
            internship_ended_on=today_kyiv() - timedelta(days=395),
        )
        await db.commit()

        res = await client.put(
            CARD.format(id=packer.id),
            json={"specialization": "trial_solderer"},
            headers=auth_cookie(hr),
        )

        assert res.status_code == 200, res.text
        db.expunge_all()
        fresh = (await db.execute(select(Worker).where(Worker.id == packer.id))).scalar_one()
        assert fresh.internship_started_on == today_kyiv()
        assert fresh.internship_ended_on is None

    async def test_a_move_between_two_ordinary_posts_says_nothing_about_it(
        self, client, db, make_worker, make_post, auth_cookie
    ):
        await make_post("plain_packer")
        await make_post("plain_feeder")
        hr = await make_worker(role="hr")
        person = await make_worker(specialization="plain_packer")
        await db.commit()

        res = await client.put(
            CARD.format(id=person.id),
            json={"specialization": "plain_feeder"},
            headers=auth_cookie(hr),
        )

        assert res.status_code == 200, res.text
        db.expunge_all()
        fresh = (await db.execute(select(Worker).where(Worker.id == person.id))).scalar_one()
        assert fresh.internship_started_on is None
        assert fresh.internship_ended_on is None


class TestTheCounterBelongsToThePerson:
    """B2. The five qualifying days are derived from attendance and nothing
    else, so no edit of the post — however many times, in whichever direction —
    can take them away from somebody who worked them."""

    async def test_editing_the_post_away_and_back_does_not_reset_the_days(
        self, client, db, make_worker, make_post, worked, auth_cookie
    ):
        await make_post("solder_end")
        await make_post(
            "trial_solderer",
            is_trainee=True,
            trainee_next_posts=["solder_end"],
        )
        hr = await make_worker(role="hr")
        foreman = await make_worker(role="sub_admin")
        trainee = await make_worker(specialization="trial_solderer")
        await worked(foreman, trainee, 5)
        await db.commit()

        assert [row.worker_id for row in await trainee_promotions.finished_trials(db)] == [
            trainee.id
        ]

        off = await client.put(
            CARD.format(id=trainee.id),
            json={"specialization": "solder_end"},
            headers=auth_cookie(hr),
        )
        assert off.status_code == 200, off.text
        back = await client.put(
            CARD.format(id=trainee.id),
            json={"specialization": "trial_solderer"},
            headers=auth_cookie(hr),
        )
        assert back.status_code == 200, back.text

        # The days were worked in this post and stamped as such on the day. A
        # dossier edit is not evidence about what happened on those five dates.
        finished = await trainee_promotions.finished_trials(db)
        assert [row.worker_id for row in finished] == [trainee.id]
        assert finished[0].ended_on == today_kyiv() - timedelta(days=1)


class TestRegisteringTheCard:
    async def test_a_card_opened_on_a_trainee_post_starts_the_internship_today(
        self, client, db, make_worker, make_post, auth_cookie
    ):
        await make_post("solder_end")
        await make_post("trial_solderer", is_trainee=True, trainee_next_posts=["solder_end"])
        hr = await make_worker(role="hr")
        await db.commit()

        res = await client.post(
            REGISTER,
            json={
                "full_name": "Петренко Іван",
                "unique_code": "6001",
                "specialization": "trial_solderer",
            },
            headers=auth_cookie(hr),
        )

        assert res.status_code == 201, res.text
        person = (await db.execute(select(Worker).where(Worker.unique_code == "6001"))).scalar_one()
        assert person.internship_started_on == today_kyiv()
        assert person.internship_ended_on is None

    async def test_a_hire_entered_for_next_week_starts_interning_that_morning(
        self, client, db, make_worker, make_post, auth_cookie
    ):
        # The internship begins when the person does, not when HR typed the
        # card in: a card entered three weeks early would otherwise finish its
        # five days on paper before anybody had seen the person.
        await make_post("solder_end")
        await make_post("trial_solderer", is_trainee=True, trainee_next_posts=["solder_end"])
        hr = await make_worker(role="hr")
        await db.commit()
        monday = today_kyiv() + timedelta(days=4)

        res = await client.post(
            REGISTER,
            json={
                "full_name": "Петренко Іван",
                "unique_code": "6002",
                "specialization": "trial_solderer",
                "starts_on": monday.isoformat(),
            },
            headers=auth_cookie(hr),
        )

        assert res.status_code == 201, res.text
        person = (await db.execute(select(Worker).where(Worker.unique_code == "6002"))).scalar_one()
        assert person.internship_started_on == monday

    async def test_an_ordinary_post_stamps_no_internship(
        self, client, db, make_worker, make_post, auth_cookie
    ):
        await make_post("plain_packer")
        hr = await make_worker(role="hr")
        await db.commit()

        res = await client.post(
            REGISTER,
            json={
                "full_name": "Петренко Іван",
                "unique_code": "6003",
                "specialization": "plain_packer",
            },
            headers=auth_cookie(hr),
        )

        assert res.status_code == 201, res.text
        person = (await db.execute(select(Worker).where(Worker.unique_code == "6003"))).scalar_one()
        assert person.internship_started_on is None
        assert person.internship_ended_on is None
        assert person.employment_kind_since is None

    async def test_an_employment_kind_is_dated_from_the_same_day(
        self, client, db, make_worker, auth_cookie
    ):
        hr = await make_worker(role="hr")
        await db.commit()

        res = await client.post(
            REGISTER,
            json={
                "full_name": "Петренко Іван",
                "unique_code": "6004",
                "employment_kind": "official",
            },
            headers=auth_cookie(hr),
        )

        assert res.status_code == 201, res.text
        person = (await db.execute(select(Worker).where(Worker.unique_code == "6004"))).scalar_one()
        assert person.employment_kind_since == today_kyiv()

    async def test_a_card_with_neither_carries_all_three_dates_empty(
        self, client, db, make_worker, auth_cookie
    ):
        # The foreman's path: a name and a number. Nothing is guessed on their
        # behalf, and «До заповнення» is where the office picks the card up.
        foreman = await make_worker(role="sub_admin")
        await db.commit()

        res = await client.post(
            REGISTER,
            json={"full_name": "Петренко Іван", "unique_code": "6005"},
            headers=auth_cookie(foreman),
        )

        assert res.status_code == 201, res.text
        person = (await db.execute(select(Worker).where(Worker.unique_code == "6005"))).scalar_one()
        assert person.employment_kind_since is None
        assert person.internship_started_on is None
        assert person.internship_ended_on is None


class TestDatingTheEmploymentKind:
    async def test_the_office_choosing_a_kind_dates_it_today(
        self, client, db, make_worker, auth_cookie
    ):
        hr = await make_worker(role="hr")
        person = await make_worker(specialization="solderer")
        await db.commit()

        res = await client.put(
            CARD.format(id=person.id),
            json={"specialization": "solderer", "employment_kind": "official"},
            headers=auth_cookie(hr),
        )

        assert res.status_code == 200, res.text
        await db.refresh(person)
        assert person.employment_kind == "official"
        assert person.employment_kind_since == today_kyiv()

    async def test_changing_it_re_dates_it(self, client, db, make_worker, auth_cookie):
        # «Стажер» on paper became «офіційно» today, and that is the date
        # payroll needs — not the day the card was first filled in.
        hr = await make_worker(role="hr")
        person = await make_worker(
            specialization="solderer",
            employment_kind="trainee",
            employment_kind_since=today_kyiv() - timedelta(days=30),
        )
        await db.commit()

        res = await client.put(
            CARD.format(id=person.id),
            json={"specialization": "solderer", "employment_kind": "official"},
            headers=auth_cookie(hr),
        )

        assert res.status_code == 200, res.text
        await db.refresh(person)
        assert person.employment_kind_since == today_kyiv()

    async def test_clearing_the_kind_clears_the_date_with_it(
        self, client, db, make_worker, auth_cookie
    ):
        # «Не вказано з 12.09» is not a sentence.
        hr = await make_worker(role="hr")
        person = await make_worker(
            specialization="solderer",
            employment_kind="official",
            employment_kind_since=today_kyiv() - timedelta(days=30),
        )
        await db.commit()

        res = await client.put(
            CARD.format(id=person.id),
            json={"specialization": "solderer", "employment_kind": None},
            headers=auth_cookie(hr),
        )

        assert res.status_code == 200, res.text
        await db.refresh(person)
        assert person.employment_kind is None
        assert person.employment_kind_since is None

    async def test_a_save_that_does_not_mention_it_leaves_the_date_alone(
        self, client, db, make_worker, auth_cookie
    ):
        # The model_fields_set contract: a posts-only save from a form that
        # never showed the field must not re-date somebody's paperwork.
        hr = await make_worker(role="hr")
        stamped = today_kyiv() - timedelta(days=30)
        person = await make_worker(
            specialization="solderer",
            employment_kind="official",
            employment_kind_since=stamped,
        )
        await db.commit()

        res = await client.put(
            CARD.format(id=person.id),
            json={"specialization": "welder"},
            headers=auth_cookie(hr),
        )

        assert res.status_code == 200, res.text
        await db.refresh(person)
        assert person.employment_kind_since == stamped


class TestWhoSeesTheDates:
    async def test_the_office_row_carries_all_three(self, db, make_worker):
        from services.admin_leaderboard import get_leaderboard_data

        await make_worker(
            unique_code="6040",
            employment_kind="official",
            employment_kind_since=today_kyiv() - timedelta(days=10),
            internship_started_on=today_kyiv() - timedelta(days=40),
            internship_ended_on=today_kyiv() - timedelta(days=30),
        )
        await db.flush()

        rows = await get_leaderboard_data(db, office=True)
        row = next(r for r in rows if r["unique_code"] == "6040")

        assert row["employment_kind_since"] == (today_kyiv() - timedelta(days=10)).isoformat()
        assert row["internship_started_on"] == (today_kyiv() - timedelta(days=40)).isoformat()
        assert row["internship_ended_on"] == (today_kyiv() - timedelta(days=30)).isoformat()

    async def test_and_the_shop_floor_row_carries_none_of_them(self, db, make_worker):
        # Not «is null» — ABSENT, the same rule `employment_kind` follows: a
        # field the screen does not draw is still a field in the browser.
        from services.admin_leaderboard import get_leaderboard_data

        await make_worker(
            unique_code="6041",
            internship_started_on=today_kyiv() - timedelta(days=40),
        )
        await db.flush()

        rows = await get_leaderboard_data(db, office=False)
        row = next(r for r in rows if r["unique_code"] == "6041")

        assert "employment_kind_since" not in row
        assert "internship_started_on" not in row
        assert "internship_ended_on" not in row


class TestTheDatabaseUnderIt:
    """Invariant 9: the rule about what the data may be lives in the schema."""

    async def test_an_internship_cannot_end_before_it_began(self, db, make_worker):
        person = await make_worker()
        person.internship_started_on = today_kyiv()
        person.internship_ended_on = today_kyiv() - timedelta(days=1)

        with pytest.raises(IntegrityError) as raised:
            await db.flush()

        assert "ck_workers_internship_dates" in str(raised.value)
        await db.rollback()

    async def test_but_it_may_end_on_the_day_it_began(self, db, make_worker):
        # Somebody taken off a trial post the same day they were put on it —
        # a mistyped post, corrected within the hour. A legal row.
        person = await make_worker()
        person.internship_started_on = today_kyiv()
        person.internship_ended_on = today_kyiv()

        await db.flush()

        assert person.internship_ended_on == person.internship_started_on

    async def test_and_either_half_may_stand_alone(self, db, make_worker):
        # An internship in progress has no end; a card carried over from before
        # the columns existed may have neither.
        person = await make_worker()
        person.internship_started_on = today_kyiv()

        await db.flush()

        assert person.internship_ended_on is None
