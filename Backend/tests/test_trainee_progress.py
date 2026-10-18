"""«День N з M» and «Завершити стажування зараз» — batch «Э» (owner, 17.10.2026).

Three screens print where somebody's stage stands: the person's card and the
«Стажування» list (both off the management roster) and the tablet's roster
(«3 з 5»). They read `services/trainee_stage.py`, which is the very query the
night counts with, so these tests ask the payloads and the night the same
question and expect one answer.

The other half is the office's early end: HR opens the question today, with
whatever marks the person has -- none at all is allowed -- and it is refused
while a question is already waiting.
"""

from datetime import timedelta

import pytest
from sqlalchemy import select

from core.timeutils import today_kyiv
from database.models import (
    AdminActionLog,
    Attendance,
    Shift,
    Specialization,
    TraineePromotion,
    WorkerJournalEntry,
)
from services import trainee_promotions

pytestmark = [pytest.mark.asyncio, pytest.mark.db]

ROSTER = "/api/v1/admin/leaderboard"
TABLET_ROSTER = "/api/v1/foreman/workers"
RESOLVE = "/api/v1/foreman/trainee-promotions/{id}/resolve"
END_NOW = "/api/v1/admin/trainees/{id}/end-stage"


class _Handle:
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
    sent: list[tuple[set, str]] = []

    async def capture(chat_ids, text, document=None):
        sent.append((set(chat_ids), text))

    monkeypatch.setattr(trainee_promotions, "notify_chats", capture)
    return sent


@pytest.fixture
def trial_post(db):
    async def _make(code: str = "trial_progress", days: int = 5) -> Specialization:
        spec = Specialization(
            code=code,
            label_uk=f"Стажер {code}",
            display_order=700,
            is_trainee=True,
            trainee_days=days,
        )
        db.add(spec)
        await db.flush()
        return spec

    return _make


@pytest.fixture
def marked(db):
    """Marks somebody present for nine hours on each of the given days ago."""

    async def _marked(foreman, worker, *offsets: int):
        for offset in offsets:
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
                    hours=9,
                    minutes=0,
                    spec_code=worker.specialization,
                )
            )
        await db.flush()

    return _marked


def _day(offset: int) -> str:
    return (today_kyiv() - timedelta(days=offset)).isoformat()


async def _roster_trial(client, auth_cookie, viewer, worker_id):
    res = await client.get(ROSTER, headers=auth_cookie(viewer))
    assert res.status_code == 200, res.text
    [row] = [r for r in res.json()["data"] if r["id"] == worker_id]
    return row["trial"]


async def _tablet_row(client, auth_cookie, viewer, worker_id):
    res = await client.get(TABLET_ROSTER, headers=auth_cookie(viewer))
    assert res.status_code == 200, res.text
    [row] = [r for r in res.json() if r["id"] == worker_id]
    return row


class TestDayNOfM:
    async def test_the_card_list_and_tablet_say_the_same_three_of_five(
        self, client, db, make_worker, trial_post, marked, auth_cookie
    ):
        await trial_post()
        director = await make_worker(role="super_admin")
        foreman = await make_worker(role="sub_admin")
        trainee = await make_worker(specialization="trial_progress")
        await marked(foreman, trainee, 5, 4, 2)
        await db.commit()

        trial = await _roster_trial(client, auth_cookie, director, trainee.id)
        tablet = await _tablet_row(client, auth_cookie, director, trainee.id)

        assert trial["days"] == 3
        assert trial["required"] == 5
        # The dates the card prints, oldest first.
        assert trial["dates"] == [_day(5), _day(4), _day(2)]
        assert trial["waiting"] is False
        assert trial["extended_on"] is None
        assert (tablet["trial_days"], tablet["trial_required"]) == (3, 5)

    async def test_nobody_off_a_trainee_post_carries_a_line(
        self, client, db, make_worker, marked, auth_cookie
    ):
        director = await make_worker(role="super_admin")
        packer = await make_worker(specialization="packer")
        await marked(director, packer, 1, 2)
        await db.commit()

        assert await _roster_trial(client, auth_cookie, director, packer.id) is None
        tablet = await _tablet_row(client, auth_cookie, director, packer.id)
        assert tablet["trial_days"] is None
        assert tablet["trial_required"] is None

    async def test_after_an_extension_the_line_restarts_and_names_the_reason(
        self, client, db, make_worker, trial_post, marked, auth_cookie, job_session, quiet_telegram
    ):
        await trial_post(days=3)
        director = await make_worker(role="super_admin")
        lead = await make_worker(role="shift_lead")
        trainee = await make_worker(specialization="trial_progress")
        await marked(lead, trainee, 10, 9, 8)
        await trainee_promotions.open_promotions()
        [row] = (
            (
                await db.execute(
                    select(TraineePromotion).where(TraineePromotion.worker_id == trainee.id)
                )
            )
            .scalars()
            .all()
        )
        await db.commit()
        waiting = await _roster_trial(client, auth_cookie, director, trainee.id)
        assert waiting["waiting"] is True
        assert waiting["days"] == 3

        res = await client.post(
            RESOLVE.format(id=row.id),
            json={"outcome": "extended", "extended_days": 3, "extension_reason": "Не встигає"},
            headers=auth_cookie(lead),
        )
        assert res.status_code == 200, res.text
        # A day marked while the question waited is not the extension's; today,
        # the answer day, is its first (the «Э» review).
        await marked(lead, trainee, 2, 0)
        await db.commit()

        trial = await _roster_trial(client, auth_cookie, director, trainee.id)
        # «день 1 з 3 · продовжено 18.10.2026: Не встигає»
        assert (trial["days"], trial["required"]) == (1, 3)
        assert trial["dates"] == [_day(0)]
        assert trial["since"] == _day(1)
        assert trial["extended_on"] == today_kyiv().isoformat()
        assert trial["reason"] == "Не встигає"
        assert trial["waiting"] is False
        tablet = await _tablet_row(client, auth_cookie, director, trainee.id)
        assert (tablet["trial_days"], tablet["trial_required"]) == (1, 3)


class TestEndingItNow:
    async def test_with_no_marked_day_at_all(
        self, client, db, make_worker, trial_post, auth_cookie, quiet_telegram
    ):
        await trial_post()
        hr = await make_worker(role="hr", full_name="Кадровик Ольга")
        await make_worker(role="shift_lead", tg_chat_id="779001")
        trainee = await make_worker(specialization="trial_progress", full_name="Новенька Оля")
        await db.commit()

        res = await client.post(
            END_NOW.format(id=trainee.id),
            json={"reason": "Переведена на іншу ділянку"},
            headers=auth_cookie(hr),
        )

        assert res.status_code == 200, res.text
        assert res.json()["qualifying_days"] == 0
        db.expunge_all()
        [row] = (
            (
                await db.execute(
                    select(TraineePromotion).where(TraineePromotion.worker_id == trainee.id)
                )
            )
            .scalars()
            .all()
        )
        assert row.resolved_at is None
        assert row.qualifying_days == 0
        assert row.ended_on == today_kyiv()
        line = (
            "Стажування Новенька Оля завершено достроково (Кадровик Ольга): "
            "Переведена на іншу ділянку"
        )
        assert (
            await db.execute(select(AdminActionLog).where(AdminActionLog.description == line))
        ).scalar_one_or_none() is not None
        journal = (
            (
                await db.execute(
                    select(WorkerJournalEntry.details).where(
                        WorkerJournalEntry.worker_id == trainee.id
                    )
                )
            )
            .scalars()
            .all()
        )
        assert journal == [line]
        # The tablets are told exactly as the night tells them.
        [(chat_ids, text)] = quiet_telegram
        assert "779001" in chat_ids
        assert "Новенька Оля" in text
        assert (await _roster_trial(client, auth_cookie, hr, trainee.id))["waiting"] is True

    async def test_with_three_marked_days(
        self, client, db, make_worker, trial_post, marked, auth_cookie, quiet_telegram
    ):
        await trial_post()
        hr = await make_worker(role="hr")
        foreman = await make_worker(role="sub_admin")
        trainee = await make_worker(specialization="trial_progress")
        await marked(foreman, trainee, 6, 3, 1)
        await db.commit()

        res = await client.post(
            END_NOW.format(id=trainee.id), json={"reason": "Готова"}, headers=auth_cookie(hr)
        )

        assert res.status_code == 200, res.text
        assert res.json()["qualifying_days"] == 3
        [question] = await trainee_promotions.list_open_promotions(db)
        assert question["worker_id"] == trainee.id
        assert question["qualifying_days"] == 3

    async def test_refused_while_a_question_is_open(
        self, client, db, make_worker, trial_post, marked, auth_cookie, quiet_telegram
    ):
        await trial_post()
        hr = await make_worker(role="hr")
        trainee = await make_worker(specialization="trial_progress", full_name="Чекає Рішення")
        await db.commit()
        first = await client.post(
            END_NOW.format(id=trainee.id), json={"reason": "Раз"}, headers=auth_cookie(hr)
        )
        assert first.status_code == 200, first.text

        again = await client.post(
            END_NOW.format(id=trainee.id), json={"reason": "Два"}, headers=auth_cookie(hr)
        )

        assert again.status_code == 409
        assert "чекає на рішення" in again.json()["detail"]
        count = (
            (
                await db.execute(
                    select(TraineePromotion.id).where(TraineePromotion.worker_id == trainee.id)
                )
            )
            .scalars()
            .all()
        )
        assert len(count) == 1

    async def test_a_reason_a_trainee_post_and_the_right_are_required(
        self, client, db, make_worker, trial_post, auth_cookie, quiet_telegram
    ):
        await trial_post()
        hr = await make_worker(role="hr")
        outsider = await make_worker()
        trainee = await make_worker(specialization="trial_progress")
        packer = await make_worker(specialization="packer")
        await db.commit()

        no_reason = await client.post(
            END_NOW.format(id=trainee.id), json={"reason": " "}, headers=auth_cookie(hr)
        )
        not_a_trainee = await client.post(
            END_NOW.format(id=packer.id), json={"reason": "Так"}, headers=auth_cookie(hr)
        )
        no_right = await client.post(
            END_NOW.format(id=trainee.id), json={"reason": "Так"}, headers=auth_cookie(outsider)
        )

        assert no_reason.status_code == 422
        assert not_a_trainee.status_code == 409
        assert "не на стажерській посаді" in not_a_trainee.json()["detail"]
        assert no_right.status_code == 403
        assert await trainee_promotions.list_open_promotions(db) == []
