"""«Ш-6»: what the director voids is kept, not deleted.

Three sites «Ш-3» left owing to a migration (the owner's rule of 16.10.2026,
«ничего не удаляется; вся информация за всё время»):

- **both resets** copy the day's marks, with their audit trail, into
  `voided_attendances` before the delete, and the dossier's history line names
  what was there; the live table and the tombstone behave as before;
- **the payout void** is a status: the receipt and its days are stamped, the
  days return to the debt and can be paid again (the partial unique index),
  a second void is refused by name, and the receipt stays listed;
- **the `duplicate` literal** is stored and read back as «Дубль реєстрації»,
  and a pre-registered card archived with a reason is never released by its
  date.

The column-set test here is the guard that keeps `voided_attendances` in step
with `attendances`: a column added to the live table fails it until the voided
table gets the same column.
"""

from datetime import date, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from core.errors import ConflictError
from core.timeutils import now_kyiv, today_kyiv
from core.worker_status import status_of
from database.models import (
    AdminActionLog,
    Attendance,
    AttendanceAudit,
    AttendanceHistory,
    AttendanceReset,
    PaidDay,
    Payout,
    Shift,
    Specialization,
    VoidedAttendance,
    Worker,
    WorkerJournalEntry,
)
from services import employment_dates, payments
from services.admin_archive import list_archived_workers, remove_worker
from services.director_attendance import reset_day_attendance, reset_worker_attendance

pytestmark = pytest.mark.db


@pytest.fixture(autouse=True)
async def payouts_recorded_from_long_ago(db):
    """«БХ-5»: an early «Виплати ведуться з», so every unsettled day in this
    file is a debt exactly as it was before the date existed."""
    (await payments.payroll_settings(db)).payouts_from = date(2000, 1, 1)
    await db.flush()


# The void's own columns — everything `voided_attendances` holds beyond a copy
# of `attendances` minus its `id`. `id` is the voided row's own key.
VOID_COLUMNS = {
    "id",
    "original_id",
    "work_date",
    "shift_foreman_name",
    "audit",
    "voided_at",
    "voided_by_id",
    "voided_by_name",
    "reason",
}


def a_past_day(n: int = 3) -> date:
    return today_kyiv() - timedelta(days=n)


async def mark(db, foreman: Worker, worker: Worker, day: date, **values) -> Attendance:
    """One foreman's mark on somebody, in that foreman's closed shift of the day."""
    shift = (
        await db.execute(select(Shift).where(Shift.foreman_id == foreman.id, Shift.date == day))
    ).scalar_one_or_none()
    if shift is None:
        shift = Shift(foreman_id=foreman.id, date=day, status="closed", submitted_at=now_kyiv())
        db.add(shift)
        await db.flush()
    row = Attendance(shift_id=shift.id, worker_id=worker.id, **values)
    db.add(row)
    await db.flush()
    return row


async def voided_of(db, worker_id: int) -> list[VoidedAttendance]:
    return list(
        (
            await db.execute(
                select(VoidedAttendance)
                .where(VoidedAttendance.worker_id == worker_id)
                .order_by(VoidedAttendance.original_id)
            )
        )
        .scalars()
        .all()
    )


# ==============================================================================
# the structure
# ==============================================================================


class TestTheVoidedTableFollowsTheLiveOne:
    def test_the_model_column_set_is_attendances_minus_id_plus_the_void(self):
        live = {c.name: str(c.type) for c in Attendance.__table__.columns if c.name != "id"}
        voided = {
            c.name: str(c.type)
            for c in VoidedAttendance.__table__.columns
            if c.name not in VOID_COLUMNS
        }
        assert voided == live, (
            "voided_attendances must carry every column of attendances (same name and type) "
            "— add the new column to VoidedAttendance and to a migration"
        )
        assert {c.name for c in VoidedAttendance.__table__.columns} >= VOID_COLUMNS

    async def test_the_database_agrees(self, db):
        rows = (
            await db.execute(
                text(
                    "SELECT table_name, column_name, data_type FROM information_schema.columns "
                    "WHERE table_schema = 'public' AND table_name IN "
                    "('attendances', 'voided_attendances')"
                )
            )
        ).all()
        live = {(c, t) for table, c, t in rows if table == "attendances" and c != "id"}
        voided = {
            (c, t)
            for table, c, t in rows
            if table == "voided_attendances" and c not in VOID_COLUMNS
        }
        assert voided == live


# ==============================================================================
# the resets
# ==============================================================================


class TestTheResetsKeepTheMarks:
    async def test_one_persons_reset_copies_the_marks_with_their_audit(self, db, make_worker):
        first = await make_worker("sub_admin", full_name="Бригадир Перший")
        second = await make_worker("sub_admin", full_name="Бригадир Другий")
        director = await make_worker("super_admin", full_name="Директор Скидач")
        person = await make_worker("worker")
        bystander = await make_worker("worker")
        day = a_past_day()

        present = await mark(db, first, person, day, is_present=True, hours=9, comment="вчасно")
        await mark(db, second, person, day, is_present=False, hours=0, absence_reason="sick")
        await mark(db, first, bystander, day, is_present=True, hours=8)
        db.add(
            AttendanceAudit(
                attendance_id=present.id,
                director_id=director.id,
                old_is_present=False,
                new_is_present=True,
                old_hours=0,
                new_hours=9,
            )
        )
        await db.flush()
        present_id = present.id

        removed = await reset_worker_attendance(db, person.id, day, director)

        assert removed == 2
        kept = await voided_of(db, person.id)
        assert [(v.shift_foreman_name, v.is_present, v.hours, v.absence_reason) for v in kept] == [
            ("Бригадир Перший", True, 9, None),
            ("Бригадир Другий", False, 0, "sick"),
        ]
        assert {v.reason for v in kept} == {"reset_worker"}
        assert {v.work_date for v in kept} == {day}
        assert {v.voided_by_name for v in kept} == {"Директор Скидач"}
        assert {v.voided_by_id for v in kept} == {director.id}
        assert kept[0].original_id == present_id
        assert kept[0].comment == "вчасно"
        assert len(kept[0].audit) == 1
        assert kept[0].audit[0]["new_hours"] == 9
        assert kept[0].audit[0]["director_id"] == director.id
        assert kept[1].audit == []

        # The live table loses them as before, the bystander keeps his, and
        # the tombstone stands.
        live = (
            (await db.execute(select(Attendance).where(Attendance.worker_id == person.id)))
            .scalars()
            .all()
        )
        assert live == []
        assert await voided_of(db, bystander.id) == []
        tombstone = (
            await db.execute(select(AttendanceReset).where(AttendanceReset.worker_id == person.id))
        ).scalar_one()
        assert tombstone.work_date == day

        line = (
            await db.execute(
                select(AttendanceHistory).where(AttendanceHistory.worker_id == person.id)
            )
        ).scalar_one()
        assert line.details == (
            "скинув явку - було: Бригадир Перший: присутній 9 год; "
            "Бригадир Другий: відсутній (Лікарняний)"
        )

    async def test_the_history_line_names_five_and_counts_the_rest(self, db, make_worker):
        director = await make_worker("super_admin")
        person = await make_worker("worker")
        day = a_past_day(4)
        for n in range(7):
            foreman = await make_worker("sub_admin", full_name=f"Бригадир {n}")
            await mark(db, foreman, person, day, is_present=True, hours=8)

        await reset_worker_attendance(db, person.id, day, director)

        line = (
            await db.execute(
                select(AttendanceHistory).where(AttendanceHistory.worker_id == person.id)
            )
        ).scalar_one()
        assert line.details.count("присутній 8 год") == 5
        assert line.details.endswith(" та ще 2")

    async def test_a_reset_with_nothing_marked_says_so(self, db, make_worker):
        director = await make_worker("super_admin")
        person = await make_worker("worker")

        await reset_worker_attendance(db, person.id, a_past_day(5), director)

        line = (
            await db.execute(
                select(AttendanceHistory).where(AttendanceHistory.worker_id == person.id)
            )
        ).scalar_one()
        assert line.details == "скинув явку - відміток не було"

    async def test_a_day_reset_copies_every_mark_as_reset_day(self, db, make_worker):
        foreman = await make_worker("sub_admin", full_name="Бригадир Денний")
        director = await make_worker("super_admin")
        one = await make_worker("worker")
        two = await make_worker("worker")
        day = a_past_day(6)
        await mark(db, foreman, one, day, is_present=True, hours=9)
        await mark(db, foreman, two, day, is_present=True, hours=7, minutes=30)
        other_day = await mark(db, foreman, one, a_past_day(7), is_present=True, hours=9)

        removed = await reset_day_attendance(db, day, director)

        assert removed == 2
        kept = (
            (await db.execute(select(VoidedAttendance).where(VoidedAttendance.work_date == day)))
            .scalars()
            .all()
        )
        assert {(v.worker_id, v.reason) for v in kept} == {
            (one.id, "reset_day"),
            (two.id, "reset_day"),
        }
        # Another date is nobody's business here.
        assert (
            await db.execute(select(Attendance).where(Attendance.id == other_day.id))
        ).scalar_one_or_none() is not None
        lines = {
            h.worker_id: h.details
            for h in (
                await db.execute(
                    select(AttendanceHistory).where(AttendanceHistory.work_date == day)
                )
            )
            .scalars()
            .all()
        }
        assert lines[two.id] == (
            "скинув явку всім за день - було: Бригадир Денний: присутній 7 год 30 хв"
        )

    async def test_the_reason_check_refuses_a_third_button(self, db, make_worker):
        director = await make_worker("super_admin")
        with pytest.raises(IntegrityError) as caught:
            async with db.begin_nested():
                await db.execute(
                    text(
                        "INSERT INTO voided_attendances (original_id, work_date, voided_by_name, "
                        "reason) VALUES (1, CURRENT_DATE, :n, 'deleted')"
                    ),
                    {"n": director.full_name},
                )
        assert caught.value.orig.diag.constraint_name == "ck_voided_attendances_reason"


# ==============================================================================
# the payout void
# ==============================================================================


@pytest.fixture
async def paid_twice(db, make_worker):
    """A person with two worked days, paid on one receipt."""
    db.add(Specialization(code="sh6_pay", label_uk="Посада Ш-6", display_order=690))
    await db.flush()
    foreman = await make_worker("sub_admin")
    boss = await make_worker("super_admin", full_name="Касир Скасувальник")
    person = await make_worker("worker", specialization="sh6_pay")
    days = [a_past_day(3), a_past_day(2)]
    for day in days:
        await mark(db, foreman, person, day, is_present=True, hours=8, spec_code="sh6_pay")
    paid = await payments.pay_days(db, person.id, days, boss)
    return boss, person, days, paid


class TestThePayoutVoidIsAStatus:
    async def test_a_void_stamps_the_receipt_and_its_days(self, db, paid_twice):
        boss, _person, _days, paid = paid_twice

        result = await payments.void_payout(db, paid["payout_id"], boss)

        assert result["days"] == 2
        payout = (
            await db.execute(select(Payout).where(Payout.id == paid["payout_id"]))
        ).scalar_one()
        assert payout.voided_at is not None
        assert payout.voided_by_id == boss.id
        assert payout.voided_by_name == "Касир Скасувальник"
        lines = (
            (await db.execute(select(PaidDay).where(PaidDay.payout_id == payout.id)))
            .scalars()
            .all()
        )
        assert len(lines) == 2
        assert {line.voided_at for line in lines} == {payout.voided_at}

    async def test_the_days_return_to_the_debt_and_can_be_paid_again(self, db, paid_twice):
        boss, person, days, paid = paid_twice
        await payments.void_payout(db, paid["payout_id"], boss)

        data = await payments.worker_payments(db, person.id, today_kyiv())
        assert data["debt"]["days"] == 2
        grid = await payments.period_grid(db, days[0], days[-1])
        row = next(r for r in grid["people"] if r["worker_id"] == person.id)
        assert row["debt_days"] == 2
        assert not any(cell["paid"] for cell in row["cells"].values())

        again = await payments.pay_days(db, person.id, days, boss)

        assert again["days"] == 2
        data = await payments.worker_payments(db, person.id, today_kyiv())
        assert data["debt"]["days"] == 0

    async def test_a_second_void_is_refused_by_name(self, db, paid_twice):
        boss, _person, _days, paid = paid_twice
        await payments.void_payout(db, paid["payout_id"], boss)

        with pytest.raises(ConflictError) as caught:
            await payments.void_payout(db, paid["payout_id"], boss)

        assert str(caught.value) == (
            f"Виплату вже скасовано: Касир Скасувальник, {today_kyiv():%d.%m.%Y}"
        )

    async def test_the_live_unique_still_refuses_a_second_live_line(self, db, paid_twice):
        _boss, person, days, paid = paid_twice
        with pytest.raises(IntegrityError) as caught:
            async with db.begin_nested():
                await db.execute(
                    text(
                        "INSERT INTO paid_days (payout_id, worker_id, work_date, hours, amount) "
                        "VALUES (:p, :w, :d, 8, 1)"
                    ),
                    {"p": paid["payout_id"], "w": person.id, "d": days[0]},
                )
        assert caught.value.orig.diag.constraint_name == "uq_paid_days_worker_date_live"

    async def test_the_list_carries_the_void(self, db, paid_twice):
        boss, person, days, paid = paid_twice
        await payments.void_payout(db, paid["payout_id"], boss)

        data = await payments.worker_payments(db, person.id, today_kyiv())

        day = next(d for d in data["unpaid"] if d["date"] == days[0].isoformat())
        assert day["paid"] is False
        assert len(day["voided_receipts"]) == 1
        voided = day["voided_receipts"][0]
        assert voided["payout_id"] == paid["payout_id"]
        assert voided["voided_by_name"] == "Касир Скасувальник"
        assert voided["voided_at"]
        assert voided["amount"] == Decimal("1200.00")

    async def test_the_journal_lines_stay_as_they_were(self, db, paid_twice):
        boss, _person, _days, paid = paid_twice
        await payments.void_payout(db, paid["payout_id"], boss)

        entry = (
            (
                await db.execute(
                    # Ordered by id: without ORDER BY Postgres may return the pay line last (run 702).
                    select(AdminActionLog)
                    .where(AdminActionLog.action_type == "Оплати")
                    .order_by(AdminActionLog.id)
                )
            )
            .scalars()
            .all()[-1]
        )
        assert entry.description.startswith(f"Скасував виплату №{paid['payout_id']}")
        assert "дні повернуто в борг" in entry.description


# ==============================================================================
# the duplicate literal and the newcomer rule
# ==============================================================================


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

    async def quiet(chat_ids, text_, document=None):
        return None

    monkeypatch.setattr(employment_dates, "notify_chats", quiet)


class TestTheDuplicateLiteral:
    async def test_the_check_takes_duplicate_and_still_refuses_a_fourth_word(self, db, make_worker):
        person = await make_worker("worker", archived_at=now_kyiv())
        async with db.begin_nested():
            await db.execute(
                text("UPDATE workers SET archive_reason = 'duplicate' WHERE id = :i"),
                {"i": person.id},
            )
        with pytest.raises(IntegrityError) as caught:
            async with db.begin_nested():
                await db.execute(
                    text("UPDATE workers SET archive_reason = 'пішов сам' WHERE id = :i"),
                    {"i": person.id},
                )
        assert caught.value.orig.diag.constraint_name == "ck_workers_archive_reason"

    async def test_the_archive_door_stores_it_and_the_list_names_it(self, db, make_worker):
        boss = await make_worker("super_admin")
        twice = await make_worker("worker", full_name="Двічі Внесений")
        twice_id = twice.id

        await remove_worker(db, twice_id, boss, reason="duplicate")

        row = (await db.execute(select(Worker).where(Worker.id == twice_id))).scalar_one()
        assert row.archive_reason == "duplicate"
        assert status_of(row.archived_at, row.archive_reason) == "Дубль реєстрації"
        listed = next(r for r in await list_archived_workers(db) if r["id"] == twice_id)
        assert listed["archive_reason"] == "duplicate"


class TestTheNewcomerRule:
    async def test_a_due_starter_without_a_reason_is_released(self, db, make_worker, job_session):
        starter = await make_worker("worker", starts_on=today_kyiv(), archived_at=now_kyiv())

        await employment_dates.unarchive_started()

        await db.refresh(starter)
        assert starter.archived_at is None

    async def test_a_due_card_archived_with_a_reason_stays(self, db, make_worker, job_session):
        kept = await make_worker("worker", starts_on=today_kyiv(), archived_at=now_kyiv())
        kept.archive_reason = "duplicate"
        released = await make_worker("worker", starts_on=today_kyiv(), archived_at=now_kyiv())
        await db.flush()

        await employment_dates.unarchive_started()

        await db.refresh(kept)
        await db.refresh(released)
        assert kept.archived_at is not None
        assert kept.archive_reason == "duplicate"
        assert released.archived_at is None

    async def test_the_archive_route_takes_a_reason_on_a_future_newcomer(
        self, client, db, make_worker, auth_cookie
    ):
        director = await make_worker("super_admin", tg_chat_id="2000606")
        newcomer = await make_worker(
            "worker",
            full_name="Ще Не Вийшов",
            starts_on=today_kyiv() + timedelta(days=5),
            archived_at=now_kyiv(),
        )
        newcomer_id = newcomer.id
        headers = auth_cookie(director)

        res = await client.delete(
            f"/api/v1/admin/worker/{newcomer_id}?mode=archive&reason=duplicate",
            headers=headers,
        )

        assert res.status_code == 200, res.text
        db.expire_all()
        row = (await db.execute(select(Worker).where(Worker.id == newcomer_id))).scalar_one()
        assert row.archive_reason == "duplicate"
        assert row.archived_at is not None
        journal = (
            (
                await db.execute(
                    select(WorkerJournalEntry).where(WorkerJournalEntry.worker_id == newcomer_id)
                )
            )
            .scalars()
            .all()
        )
        assert any(
            line.details.startswith("Архівовано як дубль реєстрації (до дати виходу)")
            for line in journal
        )
        # A reasoned card is a leaver's card now: «Архів» lists it, «Штат» does not.
        assert any(r["id"] == newcomer_id for r in await list_archived_workers(db))

        # Archived with a reason now, so a second press is the ordinary 409.
        again = await client.delete(
            f"/api/v1/admin/worker/{newcomer_id}?mode=archive&reason=dismissed",
            headers=headers,
        )
        assert again.status_code == 409, again.text

    async def test_an_archived_leaver_keeps_the_409(self, client, make_worker, auth_cookie):
        director = await make_worker("super_admin", tg_chat_id="2000607")
        leaver = await make_worker("worker", full_name="Давно Пішов", archived_at=now_kyiv())

        res = await client.delete(
            f"/api/v1/admin/worker/{leaver.id}?mode=archive&reason=duplicate",
            headers=auth_cookie(director),
        )

        assert res.status_code == 409, res.text
        assert res.json()["detail"] == "Давно Пішов вже в архіві"
