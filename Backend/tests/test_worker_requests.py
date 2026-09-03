"""The three buttons on a worker's phone, and what the office does with them.

The owner reversed the 25.08.2026 «money stays with accounting» decision on
03.09.2026: the cabinet now shows a person their own days, their own sums and
the whole debt, and gives them three ways to say something about it — pay me,
raise me, this day is wrong.

What is pinned here is the part that costs an argument if it slips:

- **an ask is a worklist row, never a transaction.** Answering one moves no
  money and corrects no day; it records that somebody asked and that somebody
  answered, both dated and both signed;
- **duplicates are the schema's problem.** One open ask per kind per person,
  one open dispute per day — partial uniques, so the second tap of an impatient
  thumb meets a named Ukrainian refusal and no race can open two rows;
- **a refusal must say why.** A decline with no comment is refused outright,
  because «відхилено» alone on a phone screen is the notebook this table
  replaced;
- **the phone and the cash drawer read one function.** `/auth/profile/pay` is
  `payments.worker_payments` minus the plant-wide rates, so the two screens
  cannot name two different sums for one day.

Time is never frozen. Every window here is built from `today_kyiv()` the way
test_payments.py does it, and the two helpers borrowed from that file are what
keep the suite honest on the 1st of a month.
"""

from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from core.errors import ConflictError, ValidationError
from core.timeutils import now_kyiv, today_kyiv
from database.models import (
    AdminActionLog,
    Attendance,
    Shift,
    Specialization,
    WorkerJournalEntry,
    WorkerRequest,
)
from services import payments, worker_requests

pytestmark = [pytest.mark.asyncio, pytest.mark.db]

MY_PAY = "/api/v1/auth/profile/pay"
MY_REQUESTS = "/api/v1/auth/profile/requests"
OFFICE = "/api/v1/director/worker-requests"
STATS = "/api/v1/stats/{code}"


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
    """Marks somebody present on a date, in a shift that has been handed in.

    `status="closed"` for the same reason as in test_payments.py: an open shift
    is a foreman still typing, and a day inside one is not payable.
    """

    async def _worked(foreman, worker, day, *, minutes=480, spec_code=None, **kwargs):
        shift = (
            await db.execute(select(Shift).where(Shift.foreman_id == foreman.id, Shift.date == day))
        ).scalar_one_or_none()
        if shift is None:
            shift = Shift(foreman_id=foreman.id, date=day, status="closed", submitted_at=now_kyiv())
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
                **kwargs,
            )
        )
        await db.flush()
        return shift

    return _worked


def days_ago(n: int):
    return today_kyiv() - timedelta(days=n)


async def an_open_ask(db, worker, *, kind="payout", work_date=None, message=None) -> WorkerRequest:
    """One row straight into the table — for tests about ANSWERING an ask,
    which have no business going through the asking path to get one."""
    req = WorkerRequest(
        worker_id=worker.id,
        worker_name=worker.full_name,
        kind=kind,
        work_date=work_date,
        message=message,
    )
    db.add(req)
    await db.flush()
    return req


class TestAsking:
    async def test_a_payout_ask_lands_as_an_open_row_with_the_name_on_it(self, db, make_worker):
        person = await make_worker("worker", full_name="Прохач Тест")

        created = await worker_requests.create_request(
            db, person, kind="payout", work_date=None, message=None
        )

        assert created["status"] == "open"
        assert created["worker_name"] == "Прохач Тест"
        assert created["work_date"] is None
        # Nobody has answered, and the CHECK behind the row insists that an
        # open one carries no signature at all.
        assert created["resolved_at"] is None
        assert created["resolved_by_name"] is None

    async def test_a_dispute_with_no_day_is_refused(self, db, make_worker):
        person = await make_worker("worker")

        with pytest.raises(ValidationError) as raised:
            await worker_requests.create_request(
                db, person, kind="dispute", work_date=None, message="Щось не так"
            )

        assert "Оберіть день" in str(raised.value)

    async def test_a_dispute_with_no_words_is_refused(self, db, make_worker):
        """A bare «день не той» gives the office nothing to check, which is the
        whole reason the message is mandatory on this kind and not the others."""
        person = await make_worker("worker")

        with pytest.raises(ValidationError) as raised:
            await worker_requests.create_request(
                db, person, kind="dispute", work_date=days_ago(1), message="   "
            )

        assert "Опишіть своїми словами" in str(raised.value)

    async def test_a_dispute_about_a_day_that_has_not_happened_is_refused(self, db, make_worker):
        # Disputing tomorrow is not a dispute, it is a prediction.
        person = await make_worker("worker")

        with pytest.raises(ValidationError) as raised:
            await worker_requests.create_request(
                db,
                person,
                kind="dispute",
                work_date=today_kyiv() + timedelta(days=1),
                message="Мене там не буде",
            )

        assert "ще не настав" in str(raised.value)

    async def test_a_payout_may_not_name_a_day(self, db, make_worker):
        person = await make_worker("worker")

        with pytest.raises(ValidationError) as raised:
            await worker_requests.create_request(
                db, person, kind="payout", work_date=days_ago(1), message=None
            )

        assert "лише для оскарження" in str(raised.value)

    async def test_the_schema_refuses_a_dated_payout_even_without_the_service(
        self, db, make_worker
    ):
        """Invariant 9: the rule is in the table, not only in the module above
        it. A second writer — a script, a migration, the next feature — meets
        the CHECK rather than a habit."""
        person = await make_worker("worker")
        db.add(
            WorkerRequest(
                worker_id=person.id,
                worker_name=person.full_name,
                kind="payout",
                work_date=days_ago(1),
            )
        )

        with pytest.raises(IntegrityError) as raised:
            await db.flush()

        assert "ck_worker_requests_dispute_date" in str(raised.value)
        await db.rollback()

    async def test_the_schema_refuses_a_dateless_dispute(self, db, make_worker):
        person = await make_worker("worker")
        db.add(
            WorkerRequest(
                worker_id=person.id,
                worker_name=person.full_name,
                kind="dispute",
                message="Без дня",
            )
        )

        with pytest.raises(IntegrityError) as raised:
            await db.flush()

        assert "ck_worker_requests_dispute_date" in str(raised.value)
        await db.rollback()

    async def test_a_second_open_ask_of_one_kind_is_refused_by_name(self, db, make_worker):
        """The impatient thumb. The refusal comes from the partial unique and
        arrives as a sentence, not as a second row for the office to answer
        twice — and no select-then-insert race can slip between the two."""
        person = await make_worker("worker")
        await an_open_ask(db, person, kind="payout")
        db.add(WorkerRequest(worker_id=person.id, worker_name=person.full_name, kind="payout"))

        with pytest.raises(IntegrityError) as raised:
            await db.flush()

        assert "uq_worker_requests_open_kind" in str(raised.value)
        await db.rollback()

    async def test_one_open_dispute_per_day_and_no_more(self, db, make_worker):
        person = await make_worker("worker")
        day = days_ago(2)
        await an_open_ask(db, person, kind="dispute", work_date=day, message="Перший раз")
        db.add(
            WorkerRequest(
                worker_id=person.id,
                worker_name=person.full_name,
                kind="dispute",
                work_date=day,
                message="Ще раз",
            )
        )

        with pytest.raises(IntegrityError) as raised:
            await db.flush()

        assert "uq_worker_requests_open_dispute" in str(raised.value)
        await db.rollback()

    async def test_another_day_may_be_disputed_while_one_is_open(self, db, make_worker):
        """The unique is per DAY, not per person: two wrong days are two
        arguments, and folding them into one row would lose one of them."""
        person = await make_worker("worker")
        await worker_requests.create_request(
            db, person, kind="dispute", work_date=days_ago(2), message="Був на роботі"
        )

        second = await worker_requests.create_request(
            db, person, kind="dispute", work_date=days_ago(3), message="І тут теж"
        )

        assert second["status"] == "open"
        rows = (await db.execute(select(WorkerRequest))).scalars().all()
        assert len([r for r in rows if r.worker_id == person.id]) == 2

    async def test_the_cabinet_reads_its_own_asks_newest_first(self, db, make_worker):
        person = await make_worker("worker")
        older = await an_open_ask(db, person, kind="payout")
        # Stamped by hand, because the column's default is `now()` and in
        # PostgreSQL that is the TRANSACTION's clock — two rows written inside
        # one test share it to the microsecond, so the order would be the
        # planner's opinion rather than the query's. Every real ask arrives in
        # a request of its own.
        older.created_at = now_kyiv() - timedelta(hours=2)
        await an_open_ask(db, person, kind="raise")
        await db.flush()

        mine = await worker_requests.own_requests(db, person)

        assert [r["kind"] for r in mine][:2] == ["raise", "payout"]

    async def test_one_person_never_sees_another_persons_asks(self, db, make_worker):
        mine = await make_worker("worker")
        theirs = await make_worker("worker")
        await an_open_ask(db, theirs, kind="payout")

        assert await worker_requests.own_requests(db, mine) == []


class TestAnswering:
    async def test_a_verdict_stamps_the_row_with_who_and_when(self, db, make_worker):
        person = await make_worker("worker")
        boss = await make_worker("super_admin", full_name="Відповідач Тест")
        ask = await an_open_ask(db, person, kind="payout")

        answered = await worker_requests.resolve_request(
            db, ask.id, action="resolve", comment=None, actor=boss
        )

        assert answered["status"] == "resolved"
        assert answered["resolved_by_name"] == "Відповідач Тест"
        assert answered["resolved_at"] is not None

    async def test_a_decline_with_no_reason_is_refused(self, db, make_worker):
        """«Відхилено» on its own is the silence this table exists to end."""
        person = await make_worker("worker")
        boss = await make_worker("super_admin")
        ask = await an_open_ask(db, person, kind="raise")

        with pytest.raises(ValidationError) as raised:
            await worker_requests.resolve_request(
                db, ask.id, action="decline", comment="  ", actor=boss
            )

        assert "причину відмови" in str(raised.value)
        row = (
            await db.execute(select(WorkerRequest).where(WorkerRequest.id == ask.id))
        ).scalar_one()
        assert row.status == "open"

    async def test_a_decline_carries_its_reason_to_the_person_verbatim(self, db, make_worker):
        person = await make_worker("worker")
        boss = await make_worker("super_admin")
        ask = await an_open_ask(db, person, kind="raise")

        answered = await worker_requests.resolve_request(
            db, ask.id, action="decline", comment="Перегляд ставок у жовтні", actor=boss
        )

        assert answered["status"] == "declined"
        assert answered["resolution_comment"] == "Перегляд ставок у жовтні"

    async def test_the_second_verdict_is_refused_and_names_who_answered_first(
        self, db, make_worker
    ):
        person = await make_worker("worker")
        first = await make_worker("super_admin", full_name="Перший Тест")
        second = await make_worker("super_admin", full_name="Другий Тест")
        ask = await an_open_ask(db, person, kind="payout")
        await worker_requests.resolve_request(
            db, ask.id, action="resolve", comment=None, actor=first
        )

        with pytest.raises(ConflictError) as raised:
            await worker_requests.resolve_request(
                db, ask.id, action="decline", comment="Ні", actor=second
            )

        assert "Запит уже закрито" in str(raised.value)
        assert "Перший Тест" in str(raised.value)

    async def test_an_unknown_action_is_refused_before_anything_is_read(self, db, make_worker):
        person = await make_worker("worker")
        boss = await make_worker("super_admin")
        ask = await an_open_ask(db, person, kind="payout")

        with pytest.raises(ValidationError):
            await worker_requests.resolve_request(
                db, ask.id, action="maybe", comment=None, actor=boss
            )

        row = (
            await db.execute(select(WorkerRequest).where(WorkerRequest.id == ask.id))
        ).scalar_one()
        assert row.status == "open"

    async def test_answering_writes_the_plant_log_and_the_persons_own_journal(
        self, db, make_worker
    ):
        """The dual write of batch E7: the plant-wide «Оплати» line keeps it
        forever, the person's own journal keeps it for sixty days, and both
        land in the same transaction as the verdict."""
        person = await make_worker("worker", full_name="Прохач Тест")
        boss = await make_worker("super_admin", full_name="Відповідач Тест")
        ask = await an_open_ask(db, person, kind="payout")

        await worker_requests.resolve_request(
            db, ask.id, action="resolve", comment=None, actor=boss
        )

        entry = (
            (await db.execute(select(AdminActionLog).where(AdminActionLog.action_type == "Оплати")))
            .scalars()
            .all()[-1]
        )
        assert entry.admin_name == "Відповідач Тест"
        assert "Запит працівника" in entry.description
        assert "Прохач Тест" in entry.description

        line = (
            (
                await db.execute(
                    select(WorkerJournalEntry).where(WorkerJournalEntry.worker_id == person.id)
                )
            )
            .scalars()
            .all()[-1]
        )
        # Money kinds file under «Оплата» on the dossier's journal tab.
        assert line.action_type == "payout"
        assert line.actor_name == "Відповідач Тест"

    async def test_a_disputed_day_is_filed_under_other_rather_than_under_pay(self, db, make_worker):
        """A dispute is about a day's mark, and the mark has its own history
        rows — so its verdict belongs under «Інше», not beside the payouts."""
        person = await make_worker("worker")
        boss = await make_worker("super_admin")
        ask = await an_open_ask(
            db, person, kind="dispute", work_date=days_ago(2), message="Був на роботі"
        )

        await worker_requests.resolve_request(
            db, ask.id, action="resolve", comment="Явку виправлено", actor=boss
        )

        line = (
            (
                await db.execute(
                    select(WorkerJournalEntry).where(WorkerJournalEntry.worker_id == person.id)
                )
            )
            .scalars()
            .all()[-1]
        )
        assert line.action_type == "other"
        assert f"{days_ago(2):%d.%m.%Y}" in line.details

    async def test_the_office_list_puts_the_longest_wait_on_top(self, db, make_worker):
        older = await make_worker("worker", full_name="Давній Тест")
        newer = await make_worker("worker", full_name="Свіжий Тест")
        first = await an_open_ask(db, older, kind="payout")
        first.created_at = now_kyiv() - timedelta(days=2)
        await an_open_ask(db, newer, kind="payout")
        await db.flush()

        board = await worker_requests.list_requests(db)

        names = [r["worker_name"] for r in board["open"]]
        assert names.index("Давній Тест") < names.index("Свіжий Тест")

    async def test_an_answered_ask_leaves_the_worklist_for_the_tail(self, db, make_worker):
        person = await make_worker("worker")
        boss = await make_worker("super_admin")
        ask = await an_open_ask(db, person, kind="payout")

        await worker_requests.resolve_request(
            db, ask.id, action="resolve", comment=None, actor=boss
        )

        board = await worker_requests.list_requests(db)
        assert ask.id not in [r["id"] for r in board["open"]]
        assert ask.id in [r["id"] for r in board["closed"]]


class TestTheMoneyTheCabinetShows:
    async def test_a_settled_day_counts_at_the_receipt_and_an_open_one_at_its_price(
        self, db, make_worker, make_post, worked
    ):
        """The header over the day list must be the sum of the cells under it.

        A day that was paid counts at what was handed over — not at what it
        would be worth if it were repriced today — because the receipt is the
        true figure the moment the two disagree.
        """
        await make_post("req_t1", is_high_rate=False)
        foreman = await make_worker("sub_admin")
        boss = await make_worker("super_admin")
        person = await make_worker("worker", specialization="req_t1")
        await worked(foreman, person, today_kyiv())
        await worked(foreman, person, days_ago(2))
        # Settled at 160/hour, which is not the 150 the day would be repriced at.
        await payments.pay_days(db, person.id, [days_ago(2)], Decimal(200), Decimal(160), boss)

        data = await payments.worker_payments(db, person.id, today_kyiv())

        assert data["totals"]["today"] == Decimal("1200.00")
        assert data["totals"]["last3"] == Decimal("2480.00")
        assert data["totals"]["week"] == Decimal("2480.00")

    async def test_the_windows_are_closed_on_the_left_where_they_say_they_are(
        self, db, make_worker, make_post, worked
    ):
        """Three days means three days. A day older than the window is in the
        week's total and in neither of the two shorter ones."""
        await make_post("req_t2", is_high_rate=False)
        foreman = await make_worker("sub_admin")
        person = await make_worker("worker", specialization="req_t2")
        await worked(foreman, person, days_ago(4))

        data = await payments.worker_payments(db, person.id, today_kyiv())

        assert data["totals"]["today"] == Decimal(0)
        assert data["totals"]["last3"] == Decimal(0)
        assert data["totals"]["week"] == Decimal("1200.00")

    async def test_a_day_older_than_the_week_is_in_the_debt_and_in_no_window(
        self, db, make_worker, make_post, worked
    ):
        await make_post("req_t3", is_high_rate=False)
        foreman = await make_worker("sub_admin")
        person = await make_worker("worker", specialization="req_t3")
        await worked(foreman, person, today_kyiv() - timedelta(days=40))

        data = await payments.worker_payments(db, person.id, today_kyiv())

        assert data["totals"]["week"] == Decimal(0)
        # The debt is unbounded by design: forgotten money is old money.
        assert data["debt"]["days"] == 1
        assert data["debt"]["amount"] == Decimal("1200.00")


class TestTheDoors:
    async def test_the_cabinet_reads_its_own_pay_without_the_plant_wide_rates(
        self, client, db, make_worker, make_post, worked, auth_cookie
    ):
        """The M-6 lesson: a number the screen never draws has no business in
        its payload. The office needs the rate pair to price a payment; the
        phone draws days and sums and nothing else."""
        await make_post("req_d1", is_high_rate=False)
        foreman = await make_worker("sub_admin")
        person = await make_worker("worker", specialization="req_d1")
        await worked(foreman, person, days_ago(2))

        res = await client.get(MY_PAY, headers=auth_cookie(person))

        assert res.status_code == 200, res.text
        data = res.json()["data"]
        assert "rates" not in data
        assert "rates" not in res.text
        assert set(data["totals"]) == {"today", "last3", "week", "month"}
        assert data["debt"]["days"] == 1

    async def test_the_month_defaults_to_the_one_being_lived_in(
        self, client, make_worker, auth_cookie
    ):
        person = await make_worker("worker")

        res = await client.get(MY_PAY, headers=auth_cookie(person))

        assert res.status_code == 200, res.text
        assert res.json()["data"]["month"] == f"{today_kyiv():%Y-%m}"

    async def test_any_day_of_a_month_asks_for_that_month(self, client, make_worker, auth_cookie):
        person = await make_worker("worker")
        some_day = today_kyiv().replace(day=1) - timedelta(days=5)

        res = await client.get(
            MY_PAY, params={"month": some_day.isoformat()}, headers=auth_cookie(person)
        )

        assert res.status_code == 200, res.text
        assert res.json()["data"]["month"] == f"{some_day:%Y-%m}"

    async def test_asking_and_reading_back_over_the_wire(self, client, make_worker, auth_cookie):
        person = await make_worker("worker")

        made = await client.post(MY_REQUESTS, json={"kind": "payout"}, headers=auth_cookie(person))
        assert made.status_code == 200, made.text
        assert made.json()["request"]["status"] == "open"

        mine = await client.get(MY_REQUESTS, headers=auth_cookie(person))
        assert mine.status_code == 200
        assert [r["kind"] for r in mine.json()["requests"]] == ["payout"]

    async def test_the_second_identical_ask_comes_back_as_a_sentence(
        self, client, db, make_worker, auth_cookie
    ):
        """Through the route, because the named refusal is the whole point.

        The IntegrityError has to reach the person as a sentence they can act
        on — «У вас вже є відкритий запит цього типу» — rather than as a 500.
        """
        person = await make_worker("worker")
        body = {"kind": "payout"}
        first = await client.post(MY_REQUESTS, json=body, headers=auth_cookie(person))
        assert first.status_code == 200, first.text

        again = await client.post(MY_REQUESTS, json=body, headers=auth_cookie(person))

        assert again.status_code == 409
        assert again.json()["detail"] == "У вас вже є відкритий запит цього типу"
        # The failed commit left the shared session needing one.
        await db.rollback()

    async def test_a_kind_nobody_has_a_button_for_is_refused_by_the_route(
        self, client, make_worker, auth_cookie
    ):
        person = await make_worker("worker")

        res = await client.post(MY_REQUESTS, json={"kind": "bonus"}, headers=auth_cookie(person))

        assert res.status_code == 422

    async def test_a_foreman_may_not_read_the_office_worklist(
        self, client, make_worker, auth_cookie
    ):
        # EXPORT_SALARY, like the whole payments block: the asks are about
        # money and days, and that is the right which already opens both.
        foreman = await make_worker("sub_admin")

        res = await client.get(OFFICE, headers=auth_cookie(foreman))

        assert res.status_code == 403

    async def test_a_foreman_may_not_answer_an_ask_either(
        self, client, db, make_worker, auth_cookie
    ):
        foreman = await make_worker("sub_admin")
        person = await make_worker("worker")
        ask = await an_open_ask(db, person, kind="payout")

        res = await client.put(
            f"{OFFICE}/{ask.id}", json={"action": "resolve"}, headers=auth_cookie(foreman)
        )

        assert res.status_code == 403
        row = (
            await db.execute(select(WorkerRequest).where(WorkerRequest.id == ask.id))
        ).scalar_one()
        assert row.status == "open"

    async def test_the_office_reads_and_answers(self, client, db, make_worker, auth_cookie):
        boss = await make_worker("super_admin")
        person = await make_worker("worker")
        ask = await an_open_ask(db, person, kind="payout")

        board = await client.get(OFFICE, headers=auth_cookie(boss))
        assert board.status_code == 200, board.text
        assert ask.id in [r["id"] for r in board.json()["data"]["open"]]

        answered = await client.put(
            f"{OFFICE}/{ask.id}", json={"action": "resolve"}, headers=auth_cookie(boss)
        )
        assert answered.status_code == 200, answered.text
        assert answered.json()["request"]["status"] == "resolved"

    async def test_a_decline_over_the_wire_still_needs_its_reason(
        self, client, db, make_worker, auth_cookie
    ):
        boss = await make_worker("super_admin")
        person = await make_worker("worker")
        ask = await an_open_ask(db, person, kind="raise")

        res = await client.put(
            f"{OFFICE}/{ask.id}", json={"action": "decline"}, headers=auth_cookie(boss)
        )

        assert res.status_code == 422
        assert "причину відмови" in res.json()["detail"]

    async def test_answering_twice_over_the_wire_is_a_409_a_person_can_read(
        self, client, db, make_worker, auth_cookie
    ):
        boss = await make_worker("super_admin")
        person = await make_worker("worker")
        ask = await an_open_ask(db, person, kind="payout")
        body = {"action": "resolve"}
        await client.put(f"{OFFICE}/{ask.id}", json=body, headers=auth_cookie(boss))

        again = await client.put(f"{OFFICE}/{ask.id}", json=body, headers=auth_cookie(boss))

        assert again.status_code == 409
        assert "Запит уже закрито" in again.json()["detail"]


class TestTheDayThePhoneIsShowing:
    async def test_a_past_day_moves_the_whole_block_to_that_day(
        self, client, db, make_worker, make_shift, auth_cookie
    ):
        """«Дані за день» is not a label over today's counters: every window
        the payload carries is computed as of the day that was picked."""
        person = await make_worker("worker")
        foreman = await make_worker("sub_admin")
        day = days_ago(3)
        shift = await make_shift(foreman, date=day)
        db.add(
            Attendance(shift_id=shift.id, worker_id=person.id, is_present=True, hours=7, minutes=30)
        )
        await db.flush()

        res = await client.get(
            STATS.format(code=person.unique_code),
            params={"date": day.isoformat()},
            headers=auth_cookie(person),
        )

        assert res.status_code == 200, res.text
        block = res.json()["data"]["work"]["today"]
        assert block["state"] == "present"
        assert (block["hours"], block["minutes"]) == (7, 30)

    async def test_today_is_what_the_route_answers_when_no_day_is_named(
        self, client, db, make_worker, make_shift, auth_cookie
    ):
        person = await make_worker("worker")
        foreman = await make_worker("sub_admin")
        day = days_ago(3)
        shift = await make_shift(foreman, date=day)
        db.add(
            Attendance(shift_id=shift.id, worker_id=person.id, is_present=True, hours=7, minutes=30)
        )
        await db.flush()

        res = await client.get(STATS.format(code=person.unique_code), headers=auth_cookie(person))

        assert res.status_code == 200, res.text
        # Nobody has marked today, and a day three days back must not be read
        # as if it were this morning.
        assert res.json()["data"]["work"]["today"]["state"] == "unmarked"

    async def test_a_day_that_has_not_happened_is_refused_in_words(
        self, client, make_worker, auth_cookie
    ):
        person = await make_worker("worker")

        res = await client.get(
            STATS.format(code=person.unique_code),
            params={"date": (today_kyiv() + timedelta(days=1)).isoformat()},
            headers=auth_cookie(person),
        )

        assert res.status_code == 422
        assert res.json()["detail"] == "Цей день ще не настав"
