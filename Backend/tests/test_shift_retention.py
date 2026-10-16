"""
The 03:00 job deletes nothing, and still reminds about the days nobody exported.

Until «Ш-1» (owner, 16.10.2026) this slot was `cleanup_old_shifts`: it deleted
every exported shift older than `retention_settings.shift_days` together with
its attendance (payroll) and output (piece rate), and reported the unexported
ones to the supervisors instead. The owner's rule is that the site keeps
everything for all time, so the delete half is gone. The reminder half is
pinned here unchanged: an unexported shift two months old is a payroll day
nobody reconciled, and the person who can fix it does not read the log.
"""

from datetime import timedelta

import pytest
from sqlalchemy import select

from core.timeutils import today_kyiv
from database.models import Attendance, Shift, WorkLog
from services import unexported_shifts as sched

pytestmark = [pytest.mark.asyncio, pytest.mark.db]


class _Handle:
    """Hands the job the test's session instead of opening its own."""

    def __init__(self, session):
        self._session = session

    async def __aenter__(self):
        return self._session

    async def __aexit__(self, *exc):
        return False


@pytest.fixture
def run_cleanup(db, monkeypatch):
    """
    remind_unexported_shifts opens its own session, which would commit outside
    the test's transaction. Pointing it at the test's session keeps the rollback
    fixture honest -- and `commit()` there only releases a savepoint.
    """
    monkeypatch.setattr(sched, "AsyncSessionLocal", lambda: _Handle(db))
    return sched.remind_unexported_shifts


@pytest.fixture
async def old_shift(db, make_worker, make_shift):
    async def _make(status: str, days_old: int = 90):
        foreman = await make_worker("sub_admin")
        shift = await make_shift(foreman, status=status)
        shift.date = today_kyiv() - timedelta(days=days_old)
        worker = await make_worker("worker")
        db.add(
            Attendance(shift_id=shift.id, worker_id=worker.id, is_present=True, hours=9, minutes=0)
        )
        await db.flush()
        return shift

    return _make


async def _exists(db, shift_id: int) -> bool:
    return (
        await db.execute(select(Shift.id).where(Shift.id == shift_id))
    ).scalar_one_or_none() is not None


async def test_an_exported_shift_older_than_any_window_survives(
    db, run_cleanup, old_shift, make_worker
):
    """Ten years old and exported: the night job leaves it, its attendance and
    its output where they are. Before «Ш-1» it went at sixty days."""
    shift = await old_shift("exported", days_old=3650)
    attendance_before = (
        (await db.execute(select(Attendance.id).where(Attendance.shift_id == shift.id)))
        .scalars()
        .all()
    )
    worker = await make_worker("worker")
    db.add(WorkLog(shift_id=shift.id, worker_id=worker.id, amount=5, task_type="solder"))
    await db.flush()

    await run_cleanup()

    assert await _exists(db, shift.id), "an exported shift was deleted by the night job"
    attendance_after = (
        (await db.execute(select(Attendance.id).where(Attendance.shift_id == shift.id)))
        .scalars()
        .all()
    )
    assert attendance_after == attendance_before and attendance_after
    work_logs = (
        (await db.execute(select(WorkLog.id).where(WorkLog.shift_id == shift.id))).scalars().all()
    )
    assert len(work_logs) == 1


async def test_the_module_offers_no_way_to_delete_a_shift():
    """The deleting function and its window constant left with «Ш-1»."""
    assert not hasattr(sched, "cleanup_old_shifts")
    assert not hasattr(sched, "SHIFT_RETENTION_DAYS")
    assert sched.UNEXPORTED_REMINDER_DAYS == 60


async def test_a_shift_that_was_never_exported_is_kept(db, run_cleanup, old_shift):
    """
    The one that mattered. A foreman's tablet dies before the close, or the
    close 500s -- Phase 12 found a live cause of that -- and the day sits in
    `draft` holding attendance and output that no report ever received.
    """
    draft = await old_shift("draft")
    closed = await old_shift("closed")

    await run_cleanup()

    assert await _exists(db, draft.id), "a shift that was never exported was deleted"
    assert await _exists(db, closed.id), "a closed but unexported shift was deleted"


async def test_every_timesheet_stays_with_its_shift(db, run_cleanup, old_shift):
    """The attendance of an unexported shift and of an exported one: both stay."""
    draft = await old_shift("draft")
    exported = await old_shift("exported")

    await run_cleanup()

    remaining = set((await db.execute(select(Attendance.shift_id))).scalars().all())
    assert draft.id in remaining
    assert exported.id in remaining


async def test_a_shift_reopened_for_a_correction_is_kept(
    db, run_cleanup, old_shift, make_worker, monkeypatch
):
    """
    Its corrected figures exist in no file yet: the day was unlocked after
    export and has not been shipped again, so `closed` here means "waiting for
    a correction", not "waiting for the first export". The advice in the alert
    has to say so — closing it is not what is missing.
    """
    from core.timeutils import now_kyiv

    sent = []

    async def record(chat_ids, text, **kwargs):
        sent.append(text)
        return True

    monkeypatch.setattr(sched, "notify_chats", record)
    await make_worker("super_admin")

    shift = await old_shift("closed")
    shift.reopened_at = now_kyiv()
    await db.flush()

    await run_cleanup()

    assert await _exists(db, shift.id), "a correction in progress was deleted"
    assert len(sent) == 1, "the reminder goes once per night"
    assert "СТАРІ ЗМІНИ БЕЗ ВИВАНТАЖЕННЯ" in sent[0]
    assert "відкрито для виправлення" in sent[0]
    assert "«Фінальне зведення дня»" in sent[0]


async def test_a_recent_shift_is_not_touched(db, run_cleanup, old_shift):
    shift = await old_shift("exported", days_old=1)

    await run_cleanup()

    assert await _exists(db, shift.id)


async def test_the_admins_are_told_about_a_shift_nothing_else_holds(
    db, run_cleanup, old_shift, make_worker, monkeypatch
):
    """
    Keeping the data is only half of it: an unexported shift two months old is
    a payroll day nobody reconciled, and the person who can fix it does not read
    the container log.
    """
    sent = []

    async def record(chat_id, text, **kwargs):
        sent.append(text)
        return True

    monkeypatch.setattr(sched, "notify_chats", record)
    await make_worker("super_admin")  # somebody has to be on the receiving end
    await old_shift("draft")

    await run_cleanup()

    assert len(sent) == 1, "the reminder goes once per night"
    assert "СТАРІ ЗМІНИ БЕЗ ВИВАНТАЖЕННЯ" in sent[0]
    assert "старших за 60 дн." in sent[0]
    assert "Закрийте зміну, щоб вона потрапила у звіт." in sent[0]
    assert "відкрито для виправлення" not in sent[0]


async def test_only_exported_old_days_send_no_reminder(
    db, run_cleanup, old_shift, make_worker, monkeypatch
):
    """An old exported day is in a report already: nothing to remind about."""
    sent = []

    async def record(chat_ids, text, **kwargs):
        sent.append(text)
        return True

    monkeypatch.setattr(sched, "notify_chats", record)
    await make_worker("super_admin")
    shift = await old_shift("exported")

    await run_cleanup()

    assert sent == []
    assert await _exists(db, shift.id)


async def test_the_shift_lead_is_told_and_a_foreman_is_not(
    db, run_cleanup, old_shift, make_worker, monkeypatch
):
    """The audience is the rank ladder, and «Ж-1b» is why it had to be.

    The message ends «Закрийте зміну, щоб вона потрапила у звіт», which is an
    instruction aimed at somebody who may close another brigade's day — that
    is SUPERVISOR_RANK, and «Керівник зміни» stands exactly on it. Until
    05.09.2026 this query read `system_role == "super_admin"`, a literal that
    happened to name the shift supervisor only because he wore the top bundle;
    the migration moved him onto his own, and the alarm written for his job
    would have stopped reaching him with nothing said anywhere.

    A foreman is on the other side of the line for the reason
    `director_day_export` gives about the same threshold: another brigade's
    unexported day is not his to close.
    """
    sent: list[set] = []

    async def record(chat_ids, text, **kwargs):
        sent.append(set(chat_ids))
        return True

    monkeypatch.setattr(sched, "notify_chats", record)
    await make_worker("super_admin", tg_chat_id="chat-director")
    await make_worker("shift_lead", tg_chat_id="chat-shift-lead")
    await make_worker("sub_admin", tg_chat_id="chat-foreman")
    await old_shift("draft")

    await run_cleanup()

    assert sent, "nobody was told"
    told = sent[0]
    assert "chat-director" in told
    assert "chat-shift-lead" in told, "керівник зміни закриває зміни — отже, він і в списку"
    assert "chat-foreman" not in told, "чужа незакрита зміна бригадира не стосується"


async def test_the_reminder_reports_its_own_failure(db, run_cleanup, old_shift, monkeypatch):
    """
    It used to end in `except Exception: logger.error(...)` with no re-raise, so
    job_guard -- which is what turns a failed job into a Telegram message and a
    Sentry event -- never saw it. A job that fails silently looks exactly like
    a quiet night.
    """
    await old_shift("draft")

    async def explode(*args, **kwargs):
        raise RuntimeError("no connection")

    monkeypatch.setattr(db, "execute", explode)

    with pytest.raises(RuntimeError):
        await run_cleanup()
