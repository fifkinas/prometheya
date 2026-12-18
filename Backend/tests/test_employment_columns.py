"""«Офіційно/неофіційно», «Працює з», and a start date that waits in the archive.

Three of the owner's requests of 27.08.2026 that are one change to `workers`:
two new columns and a new meaning for a column that was already there.

- `employment_kind` is office information. It rides on EXPORT_SALARY, which is
  the line the plant already drew between the office and the shop floor, and
  the tests below pin that a foreman's roster does not carry it.
- `employed_since` is the first day already worked. Backfilled once from the
  earliest shift somebody was marked present on, and stamped nightly by the
  same rule afterwards — never guessed, and never in the future.
- `starts_on` used to hide a future hire from the foremen's lists while they
  sat in «Штат» and in every export as a blank row. The owner chose variant 2:
  they wait in the ARCHIVE, and a 00:05 job lets them out. That makes «archived»
  two different states, and most of what follows is about keeping them apart.
"""

from datetime import timedelta

import pytest
from sqlalchemy import select

from core.timeutils import now_kyiv, today_kyiv
from database.models import AdminActionLog, Attendance, Worker, WorkerEmploymentKind
from services import employment_dates
from services.admin_incomplete import finished_paper_trainees, list_incomplete_workers
from services.admin_leaderboard import get_leaderboard_data
from services.admin_people import (
    EMPLOYMENT_KIND_REFUSAL,
    KIND_SINCE_AHEAD,
    kind_since_before_start,
)

pytestmark = [pytest.mark.asyncio, pytest.mark.db]

REGISTER = "/api/v1/admin/workers"
CARD = "/api/v1/admin/worker/{id}/specialization"
TRAINEE_LIST = "/api/v1/admin/workers/trainee-employment"
INCOMPLETE = "/api/v1/admin/workers/incomplete"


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
    monkeypatch.setattr(employment_dates, "AsyncSessionLocal", lambda: _Handle(db))


@pytest.fixture
def quiet_telegram(monkeypatch):
    """Captures what the un-archiving job would have sent."""
    sent: list[tuple[set, str]] = []

    async def capture(chat_ids, text, document=None):
        sent.append((set(chat_ids), text))

    monkeypatch.setattr(employment_dates, "notify_chats", capture)
    return sent


async def rows_of(db, code: str) -> Worker:
    return (await db.execute(select(Worker).where(Worker.unique_code == code))).scalar_one()


class TestRegisteringSomebody:
    async def test_the_kind_is_stored_as_it_was_chosen(self, client, db, make_worker, auth_cookie):
        hr = await make_worker(role="hr")
        await db.commit()

        res = await client.post(
            REGISTER,
            json={
                "full_name": "Петренко Іван",
                "unique_code": "5001",
                "employment_kind": "unofficial",
            },
            headers=auth_cookie(hr),
        )

        assert res.status_code == 201, res.text
        assert (await rows_of(db, "5001")).employment_kind == "unofficial"

    async def test_and_is_simply_absent_when_nobody_was_asked(
        self, client, db, make_worker, auth_cookie
    ):
        # The foreman's path. Null is «не вказано», which is a real state and
        # the one «До заповнення» exists to work through — not a refusal.
        foreman = await make_worker(role="sub_admin")
        await db.commit()

        res = await client.post(
            REGISTER,
            json={"full_name": "Петренко Іван", "unique_code": "5002"},
            headers=auth_cookie(foreman),
        )

        assert res.status_code == 201, res.text
        assert (await rows_of(db, "5002")).employment_kind is None

    async def test_a_word_outside_the_vocabulary_is_refused(
        self, client, db, make_worker, auth_cookie
    ):
        # Refused by pydantic before the CHECK constraint is reached, which is
        # the order that produces a message anybody can read. The constraint is
        # the floor under it — see test_the_database_refuses_it_too.
        hr = await make_worker(role="hr")
        await db.commit()

        res = await client.post(
            REGISTER,
            json={
                "full_name": "Петренко Іван",
                "unique_code": "5003",
                "employment_kind": "напівофіційно",
            },
            headers=auth_cookie(hr),
        )

        assert res.status_code == 422

    async def test_the_database_refuses_it_too(self, db, make_worker):
        """Invariant 9: the rule is in the schema, not only in the service."""
        from sqlalchemy.exc import IntegrityError

        worker = await make_worker(role="worker")
        worker.employment_kind = "напівофіційно"

        with pytest.raises(IntegrityError) as raised:
            await db.flush()

        assert "ck_workers_employment_kind" in str(raised.value)
        await db.rollback()

    async def test_a_trainee_is_a_third_answer(self, client, db, make_worker, auth_cookie):
        # D2, the owner 29.08.2026: the office carries a new hire as «стажер»
        # on paper before deciding between the other two. Both the Literal and
        # the CHECK have to let it through — the CHECK is what this asserts, by
        # reaching the database rather than stopping at pydantic.
        hr = await make_worker(role="hr")
        await db.commit()

        res = await client.post(
            REGISTER,
            json={
                "full_name": "Петренко Іван",
                "unique_code": "5004",
                "employment_kind": "trainee",
            },
            headers=auth_cookie(hr),
        )

        assert res.status_code == 201, res.text
        assert (await rows_of(db, "5004")).employment_kind == "trainee"


class TestTheKindsDateAtRegistration:
    """«Ж-11» (P-233 D4): the date beside «Оформлення» on the registration form.

    HR was promised the official date of every person, and a new hire is
    registered with the order already signed: without the field the card was
    dated today and the order's day had to be typed in a second time on the
    card, or was not typed at all.
    """

    @staticmethod
    async def dated_rows(db, worker_id: int):
        found = await db.execute(
            select(WorkerEmploymentKind.valid_from, WorkerEmploymentKind.kind)
            .where(WorkerEmploymentKind.worker_id == worker_id)
            .order_by(WorkerEmploymentKind.valid_from)
        )
        return [tuple(row) for row in found.all()]

    async def test_the_typed_date_is_the_card_s_and_the_row_s(
        self, client, db, make_worker, auth_cookie
    ):
        hr = await make_worker(role="hr")
        await db.commit()
        # Inside the week HR may type («Ж-11b»); further back is the director's.
        order_day = today_kyiv() - timedelta(days=5)

        res = await client.post(
            REGISTER,
            json={
                "full_name": "Петренко Іван Петрович",
                "unique_code": "5005",
                "employment_kind": "official",
                "employment_kind_since": order_day.isoformat(),
            },
            headers=auth_cookie(hr),
        )

        assert res.status_code == 201, res.text
        person = await rows_of(db, "5005")
        assert (person.employment_kind, person.employment_kind_since) == ("official", order_day)
        # The dated row says the same day, or a list for a past day would file
        # the person by the old rule while the card says the order's day.
        assert await self.dated_rows(db, person.id) == [(order_day, "official")]
        journal = (
            await db.execute(
                select(AdminActionLog.description).where(
                    AdminActionLog.action_type == "Реєстрація",
                    AdminActionLog.description.contains("5005"),
                )
            )
        ).scalar_one()
        assert f"оформлення: офіційно з {order_day:%d.%m.%Y}" in journal

    async def test_without_it_the_card_counts_from_today(
        self, client, db, make_worker, auth_cookie
    ):
        hr = await make_worker(role="hr")
        await db.commit()

        res = await client.post(
            REGISTER,
            json={
                "full_name": "Петренко Іван",
                "unique_code": "5006",
                "employment_kind": "unofficial",
            },
            headers=auth_cookie(hr),
        )

        assert res.status_code == 201, res.text
        person = await rows_of(db, "5006")
        assert person.employment_kind_since == today_kyiv()
        assert await self.dated_rows(db, person.id) == [(today_kyiv(), "unofficial")]

    async def test_without_it_a_later_hire_counts_from_the_first_day(
        self, client, db, make_worker, auth_cookie
    ):
        hr = await make_worker(role="hr")
        await db.commit()
        monday = today_kyiv() + timedelta(days=4)

        res = await client.post(
            REGISTER,
            json={
                "full_name": "Петренко Іван",
                "unique_code": "5007",
                "employment_kind": "trainee",
                "starts_on": monday.isoformat(),
            },
            headers=auth_cookie(hr),
        )

        assert res.status_code == 201, res.text
        person = await rows_of(db, "5007")
        assert person.employment_kind_since == monday
        assert await self.dated_rows(db, person.id) == [(monday, "trainee")]

    async def test_a_later_day_is_refused_with_the_way_out(
        self, client, db, make_worker, auth_cookie
    ):
        hr = await make_worker(role="hr")
        await db.commit()

        res = await client.post(
            REGISTER,
            json={
                "full_name": "Петренко Іван",
                "unique_code": "5008",
                "employment_kind": "official",
                "employment_kind_since": (today_kyiv() + timedelta(days=1)).isoformat(),
            },
            headers=auth_cookie(hr),
        )

        assert res.status_code == 422
        assert res.json()["detail"] == KIND_SINCE_AHEAD
        assert (
            await db.execute(select(Worker).where(Worker.unique_code == "5008"))
        ).scalar_one_or_none() is None

    async def test_a_date_for_a_hire_still_to_start_is_refused(
        self, client, db, make_worker, auth_cookie
    ):
        # The form never sends it then (the field is not drawn): a hire who
        # waits for Monday is filed from Monday, as the card's act 1 says.
        hr = await make_worker(role="hr")
        await db.commit()
        monday = today_kyiv() + timedelta(days=4)

        res = await client.post(
            REGISTER,
            json={
                "full_name": "Петренко Іван",
                "unique_code": "5009",
                "employment_kind": "official",
                "starts_on": monday.isoformat(),
                "employment_kind_since": today_kyiv().isoformat(),
            },
            headers=auth_cookie(hr),
        )

        assert res.status_code == 422
        assert res.json()["detail"] == kind_since_before_start(monday)

    async def test_a_date_without_a_kind_dates_nothing(self, client, db, make_worker, auth_cookie):
        hr = await make_worker(role="hr")
        await db.commit()

        res = await client.post(
            REGISTER,
            json={
                "full_name": "Петренко Іван",
                "unique_code": "5014",
                "employment_kind_since": (today_kyiv() - timedelta(days=3)).isoformat(),
            },
            headers=auth_cookie(hr),
        )

        assert res.status_code == 201, res.text
        person = await rows_of(db, "5014")
        assert (person.employment_kind, person.employment_kind_since) == (None, None)
        assert await self.dated_rows(db, person.id) == []


class TestTheOfficeColumnsAtRegistration:
    """The kind and its date at registration are the office's, as on the card.

    Security review of «Ж-11» (17.12.2026): the route is gated by
    REGISTER_WORKERS alone, which a foreman holds, and the form only hides
    the field from him. The card answers EMPLOYMENT_KIND_REFUSAL without
    EXPORT_SALARY; this door answers the same, before a number is taken. The
    office registering with both is
    `TestTheKindsDateAtRegistration.test_the_typed_date_is_the_card_s_and_the_row_s`.
    """

    async def register(self, client, foreman, auth_cookie, code: str, **office):
        return await client.post(
            REGISTER,
            json={"full_name": "Петренко Іван", "unique_code": code, **office},
            headers=auth_cookie(foreman),
        )

    async def test_a_foreman_may_not_file_a_kind(self, client, db, make_worker, auth_cookie):
        foreman = await make_worker(role="sub_admin")
        await db.commit()

        res = await self.register(client, foreman, auth_cookie, "5015", employment_kind="official")

        assert res.status_code == 403
        assert res.json()["detail"] == EMPLOYMENT_KIND_REFUSAL
        assert (
            await db.execute(select(Worker).where(Worker.unique_code == "5015"))
        ).scalar_one_or_none() is None

    async def test_nor_a_date_alone(self, client, db, make_worker, auth_cookie):
        foreman = await make_worker(role="sub_admin")
        await db.commit()

        res = await self.register(
            client,
            foreman,
            auth_cookie,
            "5016",
            employment_kind=None,
            employment_kind_since=(today_kyiv() - timedelta(days=30)).isoformat(),
        )

        assert res.status_code == 403
        assert res.json()["detail"] == EMPLOYMENT_KIND_REFUSAL
        assert (
            await db.execute(select(Worker).where(Worker.unique_code == "5016"))
        ).scalar_one_or_none() is None

    async def test_but_registers_with_both_null(self, client, db, make_worker, auth_cookie):
        # What the tablet sends: `employment_kind: null` and no date.
        foreman = await make_worker(role="sub_admin")
        await db.commit()

        res = await self.register(
            client,
            foreman,
            auth_cookie,
            "5017",
            employment_kind=None,
            employment_kind_since=None,
        )

        assert res.status_code == 201, res.text
        person = await rows_of(db, "5017")
        assert (person.employment_kind, person.employment_kind_since) == (None, None)

    async def test_the_office_still_files_the_kind_with_its_date(
        self, client, db, make_worker, auth_cookie
    ):
        hr = await make_worker(role="hr")
        await db.commit()
        order_day = today_kyiv() - timedelta(days=3)

        res = await self.register(
            client,
            hr,
            auth_cookie,
            "5018",
            employment_kind="trainee",
            employment_kind_since=order_day.isoformat(),
        )

        assert res.status_code == 201, res.text
        person = await rows_of(db, "5018")
        assert (person.employment_kind, person.employment_kind_since) == ("trainee", order_day)


class TestAHireEnteredForNextWeek:
    async def test_waits_in_the_archive(self, client, db, make_worker, auth_cookie):
        hr = await make_worker(role="hr")
        await db.commit()
        monday = today_kyiv() + timedelta(days=4)

        res = await client.post(
            REGISTER,
            json={
                "full_name": "Петренко Іван",
                "unique_code": "5010",
                "starts_on": monday.isoformat(),
            },
            headers=auth_cookie(hr),
        )

        assert res.status_code == 201, res.text
        person = await rows_of(db, "5010")
        assert person.starts_on == monday
        assert person.archived_at is not None
        # «Працює з» is the day they will start: it is the one date the office
        # actually knows, and leaving it blank would put a person who has not
        # started yet on HR's worklist for a fact nobody can supply.
        assert person.employed_since == monday

    async def test_and_is_still_in_the_staff_list(self, db, make_worker):
        """The regression variant 2 could easily have shipped.

        The archive is a mechanism here, not a statement. `/admin/leaderboard`
        is «Штат», and a hire who vanished from it the moment HR pressed save
        would be the feature deleting its own subject.
        """
        await make_worker(
            role="worker",
            unique_code="5011",
            starts_on=today_kyiv() + timedelta(days=4),
            archived_at=now_kyiv(),
        )
        await db.flush()

        rows = await get_leaderboard_data(db)

        assert "5011" in {row["unique_code"] for row in rows}

    async def test_but_not_in_the_list_of_people_who_left(self, db, make_worker):
        from services.admin_archive import list_archived_workers

        leaver = await make_worker(role="worker", unique_code="5012")
        leaver.archived_at = now_kyiv()
        await make_worker(
            role="worker",
            unique_code="5013",
            starts_on=today_kyiv() + timedelta(days=4),
            archived_at=now_kyiv(),
        )
        await db.flush()

        codes = {row["unique_code"] for row in await list_archived_workers(db)}

        assert "5012" in codes
        assert "5013" not in codes


class TestTheMorningTheyStart:
    async def test_the_job_lets_them_out(self, db, make_worker, job_session, quiet_telegram):
        person = await make_worker(
            role="worker",
            full_name="Петренко Іван",
            unique_code="5020",
            starts_on=today_kyiv(),
            archived_at=now_kyiv(),
        )
        await db.flush()

        await employment_dates.unarchive_started()

        await db.refresh(person)
        assert person.archived_at is None
        # Cleared with the stamp: the date described a day in the future and
        # that day is today, so «вийде 27.08» on the card of somebody standing
        # in the shop would be the screen contradicting itself.
        assert person.starts_on is None

    async def test_yesterday_s_backlog_comes_out_too(
        self, db, make_worker, job_session, quiet_telegram
    ):
        # `<=`, not `==`. A day the server was off is a day nobody was let out,
        # and that must not cost somebody their first morning.
        person = await make_worker(
            role="worker",
            unique_code="5021",
            starts_on=today_kyiv() - timedelta(days=3),
            archived_at=now_kyiv(),
        )
        await db.flush()

        await employment_dates.unarchive_started()

        await db.refresh(person)
        assert person.archived_at is None

    async def test_somebody_who_actually_left_is_left_alone(
        self, db, make_worker, job_session, quiet_telegram
    ):
        leaver = await make_worker(role="worker", unique_code="5022")
        leaver.archived_at = now_kyiv()
        await db.flush()

        await employment_dates.unarchive_started()

        await db.refresh(leaver)
        assert leaver.archived_at is not None

    async def test_it_is_written_down(self, db, make_worker, job_session, quiet_telegram):
        await make_worker(
            role="worker",
            full_name="Петренко Іван",
            unique_code="5023",
            starts_on=today_kyiv(),
            archived_at=now_kyiv(),
        )
        await db.flush()

        await employment_dates.unarchive_started()

        lines = (
            (await db.execute(select(AdminActionLog).where(AdminActionLog.action_type == "Архів")))
            .scalars()
            .all()
        )
        assert any("Петренко Іван" in line.description for line in lines)

    async def test_and_hr_is_told(self, db, make_worker, job_session, quiet_telegram):
        # By the right, not by the role code — the audience rule since the
        # audit of 26.08.2026.
        await make_worker(role="hr", tg_chat_id="777001")
        await make_worker(
            role="worker",
            unique_code="5024",
            starts_on=today_kyiv(),
            archived_at=now_kyiv(),
        )
        await db.flush()

        await employment_dates.unarchive_started()

        assert quiet_telegram, "очікували повідомлення в Telegram"
        chats, text = quiet_telegram[0]
        assert "777001" in chats
        assert "СЬОГОДНІ ВИХОДЯТЬ НА РОБОТУ" in text

    async def test_a_quiet_morning_says_nothing(self, db, make_worker, job_session, quiet_telegram):
        await make_worker(role="hr", tg_chat_id="777002")
        await db.flush()

        await employment_dates.unarchive_started()

        assert quiet_telegram == []


class TestStampingWhenSomebodyStarted:
    async def test_from_the_earliest_shift_they_were_present_on(
        self, db, make_worker, make_shift, job_session
    ):
        foreman = await make_worker(role="sub_admin")
        person = await make_worker(role="worker", unique_code="5030")
        first = await make_shift(foreman, status="closed", date=today_kyiv() - timedelta(days=9))
        later = await make_shift(foreman, status="closed", date=today_kyiv() - timedelta(days=2))
        for shift in (first, later):
            db.add(Attendance(shift_id=shift.id, worker_id=person.id, is_present=True, hours=8))
        await db.flush()

        filled = await employment_dates.stamp_employed_since()

        await db.refresh(person)
        assert filled >= 1
        assert person.employed_since == today_kyiv() - timedelta(days=9)

    async def test_a_day_marked_absent_is_not_a_first_day(
        self, db, make_worker, make_shift, job_session
    ):
        foreman = await make_worker(role="sub_admin")
        person = await make_worker(role="worker", unique_code="5031")
        absent = await make_shift(foreman, status="closed", date=today_kyiv() - timedelta(days=9))
        present = await make_shift(foreman, status="closed", date=today_kyiv() - timedelta(days=2))
        db.add(Attendance(shift_id=absent.id, worker_id=person.id, is_present=False, hours=0))
        db.add(Attendance(shift_id=present.id, worker_id=person.id, is_present=True, hours=8))
        await db.flush()

        await employment_dates.stamp_employed_since()

        await db.refresh(person)
        assert person.employed_since == today_kyiv() - timedelta(days=2)

    async def test_somebody_never_marked_stays_unknown(self, db, make_worker, job_session):
        # And therefore stays in «До заповнення», which is right: for them the
        # database genuinely does not know, and the tab exists so HR can say.
        person = await make_worker(role="worker", unique_code="5032")
        await db.flush()

        await employment_dates.stamp_employed_since()

        await db.refresh(person)
        assert person.employed_since is None

    async def test_an_answer_already_given_is_not_overwritten(
        self, db, make_worker, make_shift, job_session
    ):
        # HR typed a date the attendance table cannot know — a rehire, or a
        # month worked before the plant had this system. The job fills blanks;
        # it does not correct people.
        foreman = await make_worker(role="sub_admin")
        typed = today_kyiv() - timedelta(days=400)
        person = await make_worker(role="worker", unique_code="5033", employed_since=typed)
        shift = await make_shift(foreman, status="closed", date=today_kyiv() - timedelta(days=9))
        db.add(Attendance(shift_id=shift.id, worker_id=person.id, is_present=True, hours=8))
        await db.flush()

        await employment_dates.stamp_employed_since()

        await db.refresh(person)
        assert person.employed_since == typed


class TestEditingTheCard:
    async def test_hr_can_set_both_columns(self, client, db, make_worker, auth_cookie):
        hr = await make_worker(role="hr")
        person = await make_worker(role="worker", specialization="solderer")
        await db.commit()

        res = await client.put(
            CARD.format(id=person.id),
            json={
                "specialization": "solderer",
                "employment_kind": "official",
                "employed_since": (today_kyiv() - timedelta(days=30)).isoformat(),
            },
            headers=auth_cookie(hr),
        )

        assert res.status_code == 200, res.text
        await db.refresh(person)
        assert person.employment_kind == "official"
        assert person.employed_since == today_kyiv() - timedelta(days=30)

    async def test_a_first_day_in_the_future_is_refused(self, client, db, make_worker, auth_cookie):
        hr = await make_worker(role="hr")
        person = await make_worker(role="worker", specialization="solderer")
        await db.commit()

        res = await client.put(
            CARD.format(id=person.id),
            json={
                "specialization": "solderer",
                "employed_since": (today_kyiv() + timedelta(days=1)).isoformat(),
            },
            headers=auth_cookie(hr),
        )

        assert res.status_code == 422
        assert "дата виходу" in res.json()["detail"]

    async def test_a_save_that_does_not_mention_them_leaves_them_alone(
        self, client, db, make_worker, auth_cookie
    ):
        # The model_fields_set contract. A posts-only save from a form that
        # never showed these fields must not blank them by omission.
        hr = await make_worker(role="hr")
        person = await make_worker(
            role="worker",
            specialization="solderer",
            employment_kind="official",
            employed_since=today_kyiv() - timedelta(days=5),
        )
        await db.commit()

        res = await client.put(
            CARD.format(id=person.id),
            json={"specialization": "welder"},
            headers=auth_cookie(hr),
        )

        assert res.status_code == 200, res.text
        await db.refresh(person)
        assert person.employment_kind == "official"
        assert person.employed_since == today_kyiv() - timedelta(days=5)

    async def test_the_name_can_be_corrected(self, client, db, make_worker, auth_cookie):
        # «До заповнення» lists «ПІБ повністю» as something to go and fix, and
        # until 27.08.2026 there was nowhere to fix it.
        hr = await make_worker(role="hr")
        person = await make_worker(role="worker", specialization="solderer", full_name="Іван")
        await db.commit()

        res = await client.put(
            CARD.format(id=person.id),
            json={"specialization": "solderer", "full_name": "Петренко  Іван "},
            headers=auth_cookie(hr),
        )

        assert res.status_code == 200, res.text
        await db.refresh(person)
        # Collapsed and trimmed by the one normaliser registration uses.
        assert person.full_name == "Петренко Іван"

    async def test_but_not_into_one_word(self, client, db, make_worker, auth_cookie):
        hr = await make_worker(role="hr")
        person = await make_worker(role="worker", specialization="solderer")
        await db.commit()

        res = await client.put(
            CARD.format(id=person.id),
            json={"specialization": "solderer", "full_name": "Іван"},
            headers=auth_cookie(hr),
        )

        assert res.status_code == 422


class TestWhoSeesTheOfficeColumns:
    async def test_the_office_does(self, db, make_worker):
        await make_worker(role="worker", unique_code="5040", employment_kind="official")
        await db.flush()

        rows = await get_leaderboard_data(db, office=True)
        row = next(r for r in rows if r["unique_code"] == "5040")

        assert row["employment_kind"] == "official"
        assert "employed_since" in row

    async def test_and_the_shop_floor_does_not(self, db, make_worker):
        # Not «is null» — ABSENT. A field the screen does not draw is still a
        # field in the browser, and the network tab is one keystroke away.
        await make_worker(role="worker", unique_code="5041", employment_kind="official")
        await db.flush()

        rows = await get_leaderboard_data(db, office=False)
        row = next(r for r in rows if r["unique_code"] == "5041")

        assert "employment_kind" not in row
        assert "employed_since" not in row


class TestTheWorklist:
    async def test_a_finished_card_is_not_on_it(self, db, make_worker):
        hr = await make_worker(role="hr")
        await make_worker(
            role="worker",
            full_name="Петренко Іван",
            unique_code="5050",
            phone="+380501112233",
            employment_kind="official",
            employment_kind_since=today_kyiv() - timedelta(days=5),
            employed_since=today_kyiv() - timedelta(days=5),
        )
        await db.flush()

        rows = await list_incomplete_workers(db, hr, office=True)

        # The photograph is the one thing the fixture cannot supply, so the
        # card is on the list for exactly that and nothing else.
        row = next(r for r in rows if r["unique_code"] == "5050")
        assert row["missing"] == ["photo"]

    async def test_the_office_is_asked_two_more_questions(self, db, make_worker):
        hr = await make_worker(role="hr")
        foreman = await make_worker(role="sub_admin")
        await make_worker(role="worker", full_name="Петренко Іван", unique_code="5051")
        await db.flush()

        for_hr = await list_incomplete_workers(db, hr, office=True)
        for_foreman = await list_incomplete_workers(db, foreman, office=False)

        hr_row = next(r for r in for_hr if r["unique_code"] == "5051")
        foreman_row = next(r for r in for_foreman if r["unique_code"] == "5051")
        assert set(hr_row["missing"]) - set(foreman_row["missing"]) == {
            "employment_kind",
            "employed_since",
        }

    async def test_the_worst_card_is_first(self, db, make_worker):
        hr = await make_worker(role="hr")
        await make_worker(
            role="worker",
            full_name="Петренко Іван",
            unique_code="5052",
            phone="+380501112233",
            employment_kind="official",
            employment_kind_since=today_kyiv() - timedelta(days=5),
            employed_since=today_kyiv() - timedelta(days=5),
        )
        await make_worker(role="worker", full_name="Іван", unique_code="Х5053")
        await db.flush()

        rows = await list_incomplete_workers(db, hr, office=True)
        codes = [r["unique_code"] for r in rows]

        assert codes.index("Х5053") < codes.index("5052")

    async def test_a_leaver_is_not_on_it(self, db, make_worker):
        hr = await make_worker(role="hr")
        leaver = await make_worker(role="worker", full_name="Іван", unique_code="5054")
        leaver.archived_at = now_kyiv()
        await db.flush()

        rows = await list_incomplete_workers(db, hr, office=True)

        assert "5054" not in {r["unique_code"] for r in rows}

    async def test_but_a_hire_who_has_not_started_is(self, db, make_worker):
        # Their card is exactly the one with nothing in it yet, and waiting for
        # the first day to ask for a photograph wastes the week HR has.
        hr = await make_worker(role="hr")
        await make_worker(
            role="worker",
            full_name="Іван",
            unique_code="5055",
            starts_on=today_kyiv() + timedelta(days=4),
            archived_at=now_kyiv(),
        )
        await db.flush()

        rows = await list_incomplete_workers(db, hr, office=True)

        assert "5055" in {r["unique_code"] for r in rows}

    async def test_a_stealth_card_is_not_on_it(self, db, make_worker):
        # The route is open to every foreman, and a worklist naming a hidden
        # person would be the one screen the stealth does not cover.
        hr = await make_worker(role="hr")
        await make_worker(role="worker", full_name="Іван", unique_code="5056", is_hidden=True)
        await db.flush()

        rows = await list_incomplete_workers(db, hr, office=True)

        assert "5056" not in {r["unique_code"] for r in rows}

    async def test_nor_is_a_card_this_viewer_could_not_save(self, db, make_worker):
        # The ladder, the same one the save enforces. A row that opens a card
        # and then answers 403 is a task somebody is being asked to fail at.
        foreman = await make_worker(role="sub_admin")
        await make_worker(role="super_admin", full_name="Іван", unique_code="5057")
        await db.flush()

        rows = await list_incomplete_workers(db, foreman, office=False)

        assert "5057" not in {r["unique_code"] for r in rows}

    async def test_a_kind_without_its_date_is_asked_of_the_office(
        self, client, db, make_worker, auth_cookie
    ):
        """«Ж-11» (P-233 D3): «дата оформлення», by the route, for each caller.

        The office is asked for the date; the foreman is not told the card has
        a kind at all, which is what asking him for its date would do.
        """
        hr = await make_worker(role="hr")
        foreman = await make_worker(role="sub_admin")
        await make_worker(
            role="worker",
            full_name="Петренко Іван",
            unique_code="5058",
            employment_kind="official",
            employment_kind_since=None,
        )
        await db.commit()

        for_hr = await client.get(INCOMPLETE, headers=auth_cookie(hr))
        for_foreman = await client.get(INCOMPLETE, headers=auth_cookie(foreman))

        assert for_hr.status_code == 200, for_hr.text
        assert for_foreman.status_code == 200, for_foreman.text
        hr_row = next(r for r in for_hr.json()["data"] if r["unique_code"] == "5058")
        # In the card's order: the kind's date, then «перший робочий день».
        assert hr_row["missing"] == ["photo", "phone", "employment_kind_since", "employed_since"]
        foreman_row = next(r for r in for_foreman.json()["data"] if r["unique_code"] == "5058")
        assert "employment_kind_since" not in foreman_row["missing"]

    async def test_a_kind_with_its_date_is_not_asked_about(self, db, make_worker):
        hr = await make_worker(role="hr")
        await make_worker(
            role="worker",
            full_name="Петренко Іван",
            unique_code="5059",
            employment_kind="unofficial",
            employment_kind_since=today_kyiv() - timedelta(days=20),
        )
        await db.flush()

        rows = await list_incomplete_workers(db, hr, office=True)

        row = next(r for r in rows if r["unique_code"] == "5059")
        assert "employment_kind_since" not in row["missing"]

    async def test_no_kind_is_one_question_not_two(self, db, make_worker):
        # With no kind there is nothing to date: «оформлення» is asked, and
        # «дата оформлення» would only repeat it.
        hr = await make_worker(role="hr")
        await make_worker(role="worker", full_name="Петренко Іван", unique_code="5070")
        await db.flush()

        rows = await list_incomplete_workers(db, hr, office=True)

        row = next(r for r in rows if r["unique_code"] == "5070")
        assert "employment_kind" in row["missing"]
        assert "employment_kind_since" not in row["missing"]


class TestTheTraineePaperworkReminder:
    """«Стажування закінчено — змініть оформлення» (D2, the owner 29.08.2026).

    The paper status «стажер» has no end of its own: the office types it in and
    the office has to type something else in when the trial is over. Until this
    list existed nobody was told the day had come, which is the same defect the
    trainee POSTS had before 27.08.2026 — and it costs the same thing, because
    the post is what prices the day.

    The rule is the owner's five qualifying days, shared with that other pass
    through `core.trainee_policy.qualifying_mark` so the two counts cannot
    drift apart.
    """

    @staticmethod
    async def worked(db, make_shift, foreman, person, days: int, *, minutes: int = 480) -> None:
        """`days` different dates with one mark each, `minutes` long."""
        for offset in range(1, days + 1):
            shift = await make_shift(
                foreman, status="closed", date=today_kyiv() - timedelta(days=offset)
            )
            db.add(
                Attendance(
                    shift_id=shift.id,
                    worker_id=person.id,
                    is_present=True,
                    hours=minutes // 60,
                    minutes=minutes % 60,
                )
            )
        await db.flush()

    async def test_five_days_of_paper_trainee_is_a_reminder(self, db, make_worker, make_shift):
        hr = await make_worker(role="hr")
        foreman = await make_worker(role="sub_admin")
        person = await make_worker(
            role="worker",
            full_name="Петренко Іван",
            unique_code="5060",
            employment_kind="trainee",
        )
        await self.worked(db, make_shift, foreman, person, 5)

        rows = await finished_paper_trainees(db, hr)

        row = next(r for r in rows if r["unique_code"] == "5060")
        assert row["days"] == 5
        assert row["full_name"] == "Петренко Іван"

    async def test_four_days_is_not_yet(self, db, make_worker, make_shift):
        hr = await make_worker(role="hr")
        foreman = await make_worker(role="sub_admin")
        person = await make_worker(role="worker", unique_code="5061", employment_kind="trainee")
        await self.worked(db, make_shift, foreman, person, 4)

        rows = await finished_paper_trainees(db, hr)

        assert "5061" not in {r["unique_code"] for r in rows}

    async def test_half_hour_days_do_not_count(self, db, make_worker, make_shift):
        # The same half of the rule the nightly pass applies: present with no
        # time on the card is what a foreman leaves behind after ticking the
        # roster, and nobody watched anybody work on such a day.
        hr = await make_worker(role="hr")
        foreman = await make_worker(role="sub_admin")
        person = await make_worker(role="worker", unique_code="5062", employment_kind="trainee")
        await self.worked(db, make_shift, foreman, person, 6, minutes=30)

        rows = await finished_paper_trainees(db, hr)

        assert "5062" not in {r["unique_code"] for r in rows}

    async def test_two_marks_on_one_date_are_one_day(self, db, make_worker, make_shift):
        # Two foremen may both mark the same person on the same date, in two
        # shift rows. The owner counts days, so the count is DISTINCT dates.
        hr = await make_worker(role="hr")
        first = await make_worker(role="sub_admin")
        second = await make_worker(role="sub_admin")
        person = await make_worker(role="worker", unique_code="5063", employment_kind="trainee")
        await self.worked(db, make_shift, first, person, 4)
        for foreman in (first, second):
            shift = await make_shift(
                foreman, status="closed", date=today_kyiv() - timedelta(days=9)
            )
            db.add(
                Attendance(
                    shift_id=shift.id, worker_id=person.id, is_present=True, hours=8, minutes=0
                )
            )
        await db.flush()

        rows = await finished_paper_trainees(db, hr)

        row = next(r for r in rows if r["unique_code"] == "5063")
        assert row["days"] == 5

    async def test_somebody_already_on_the_books_is_not_reminded_about(
        self, db, make_worker, make_shift
    ):
        # The whole subject is the paperwork. Somebody filed as «офіційно» is
        # finished business however many days they have worked.
        hr = await make_worker(role="hr")
        foreman = await make_worker(role="sub_admin")
        person = await make_worker(role="worker", unique_code="5064", employment_kind="official")
        await self.worked(db, make_shift, foreman, person, 7)

        rows = await finished_paper_trainees(db, hr)

        assert "5064" not in {r["unique_code"] for r in rows}

    async def test_the_longest_overdue_is_first(self, db, make_worker, make_shift):
        hr = await make_worker(role="hr")
        foreman = await make_worker(role="sub_admin")
        fresh = await make_worker(
            role="worker", full_name="Аленко Іван", unique_code="5065", employment_kind="trainee"
        )
        overdue = await make_worker(
            role="worker", full_name="Яременко Іван", unique_code="5066", employment_kind="trainee"
        )
        await self.worked(db, make_shift, foreman, fresh, 5)
        second = await make_worker(role="sub_admin")
        await self.worked(db, make_shift, second, overdue, 11)

        rows = await finished_paper_trainees(db, hr)
        codes = [r["unique_code"] for r in rows]

        assert codes.index("5066") < codes.index("5065")

    async def test_a_stealth_card_is_not_on_it(self, db, make_worker, make_shift):
        hr = await make_worker(role="hr")
        foreman = await make_worker(role="sub_admin")
        person = await make_worker(
            role="worker", unique_code="5067", employment_kind="trainee", is_hidden=True
        )
        await self.worked(db, make_shift, foreman, person, 5)

        rows = await finished_paper_trainees(db, hr)

        assert "5067" not in {r["unique_code"] for r in rows}

    async def test_nor_is_a_card_this_viewer_could_not_save(self, db, make_worker, make_shift):
        viewer = await make_worker(role="hr")
        foreman = await make_worker(role="sub_admin")
        boss = await make_worker(role="super_admin", unique_code="5068", employment_kind="trainee")
        await self.worked(db, make_shift, foreman, boss, 5)

        rows = await finished_paper_trainees(db, viewer)

        assert "5068" not in {r["unique_code"] for r in rows}

    async def test_the_route_answers_the_office(
        self, client, db, make_worker, make_shift, auth_cookie
    ):
        hr = await make_worker(role="hr")
        foreman = await make_worker(role="sub_admin")
        person = await make_worker(role="worker", unique_code="5069", employment_kind="trainee")
        await self.worked(db, make_shift, foreman, person, 5)
        await db.commit()

        res = await client.get(TRAINEE_LIST, headers=auth_cookie(hr))

        assert res.status_code == 200, res.text
        assert "5069" in {row["unique_code"] for row in res.json()["data"]}

    async def test_and_refuses_the_shop_floor(self, client, db, make_worker, auth_cookie):
        # EXPORT_SALARY, the line the plant already drew: a list that exists
        # only to name paper trainees would tell a foreman how people are
        # employed, which is exactly what the roster payload refuses to do.
        foreman = await make_worker(role="sub_admin")
        await db.commit()

        res = await client.get(TRAINEE_LIST, headers=auth_cookie(foreman))

        assert res.status_code == 403
