"""
Late-closed shifts reach the report without waiting for a redeploy.

The 17:40 export takes what is closed at 17:40. The catch-up used to run only
at boot (`trigger='date'`), so a shift closed at 17:41 stayed unexported —
silently — until the next restart, and that day's payroll report was missing a
crew. The catch-up is now an hourly job; these tests pin its trigger and its
date-selection rules.
"""

from datetime import datetime, timedelta

import pytest
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

from core.timeutils import today_kyiv
from services import export_job as sched
from services import scheduler_service

pytestmark = [pytest.mark.asyncio, pytest.mark.db]


class _Handle:
    def __init__(self, session):
        self._session = session

    async def __aenter__(self):
        return self._session

    async def __aexit__(self, *exc):
        return False


def _frozen_at(hour: int):
    class _Frozen(datetime):
        @classmethod
        def now(cls, tz=None):
            return super().now(tz).replace(hour=hour, minute=30)

    return _Frozen


@pytest.fixture
def exported_dates(db, monkeypatch):
    """Runs the catch-up with the export recorded instead of performed."""
    calls = []

    async def record(target_date, is_catchup=False):
        calls.append(target_date)

    monkeypatch.setattr(sched, "AsyncSessionLocal", lambda: _Handle(db))
    monkeypatch.setattr(sched, "execute_export_for_date", record)
    return calls


async def test_catch_up_is_a_repeating_job_with_an_immediate_first_run(monkeypatch):
    fresh = AsyncIOScheduler(timezone=sched.KYIV_TZ)
    monkeypatch.setattr(scheduler_service, "scheduler", fresh)
    monkeypatch.setattr(fresh, "start", lambda: None)

    scheduler_service.start_scheduler()

    jobs = [j for j in fresh.get_jobs() if j.func.__name__ == "catch_up_missed_exports"]
    assert len(jobs) == 1, "the catch-up must be registered exactly once"
    assert isinstance(jobs[0].trigger, CronTrigger), (
        "a 'date' trigger runs once at boot — a shift closed after 17:40 then waits for a redeploy"
    )
    assert jobs[0].next_run_time is not None, "the boot recovery run must survive"


async def test_yesterdays_closed_shift_is_caught_up(
    db, monkeypatch, make_worker, make_shift, exported_dates
):
    monkeypatch.setattr(sched, "datetime", _frozen_at(12))
    foreman = await make_worker(role="sub_admin")
    yesterday = today_kyiv() - timedelta(days=1)
    await make_shift(foreman, status="closed", date=yesterday)

    await sched.catch_up_missed_exports()

    assert yesterday in exported_dates


async def test_today_is_left_to_the_1740_export_before_18(
    db, monkeypatch, make_worker, make_shift, exported_dates
):
    monkeypatch.setattr(sched, "datetime", _frozen_at(12))
    foreman = await make_worker(role="sub_admin")
    await make_shift(foreman, status="closed", date=today_kyiv())

    await sched.catch_up_missed_exports()

    assert exported_dates == [], "before 18:00 today belongs to the 17:40 export"


async def test_today_is_caught_up_after_18(
    db, monkeypatch, make_worker, make_shift, exported_dates
):
    monkeypatch.setattr(sched, "datetime", _frozen_at(19))
    foreman = await make_worker(role="sub_admin")
    today = today_kyiv()
    await make_shift(foreman, status="closed", date=today)

    await sched.catch_up_missed_exports()

    assert today in exported_dates, (
        "a shift closed after the 17:40 export must reach the report the same evening"
    )


async def test_a_second_export_of_the_same_date_finds_nothing(
    db, monkeypatch, make_worker, make_shift
):
    # The claim (UPDATE ... WHERE status='closed' RETURNING) flips the shifts
    # before any report work happens, so a second runner — the 17:40 job vs the
    # hourly catch-up — claims zero rows and sends nothing (ledger A-10). Row
    # locks close the truly-concurrent window; this pins the observable half.
    from services import export_job

    notifications = []

    async def record(chat_ids, text, document=None):
        notifications.append(text)

    monkeypatch.setattr(export_job, "AsyncSessionLocal", lambda: _Handle(db))
    monkeypatch.setattr(export_job, "notify_chats", record)
    monkeypatch.setattr(export_job, "GDRIVE_FOLDER_ID", None)
    monkeypatch.setattr(export_job, "GDRIVE_WORKLOG_FOLDER_ID", None)

    foreman = await make_worker(role="sub_admin")
    target = today_kyiv() - timedelta(days=2)
    shift = await make_shift(foreman, status="closed", date=target)

    await export_job.execute_export_for_date(target, is_catchup=True)
    first_round = len(notifications)
    assert first_round >= 1, "the first export must report itself"

    await db.refresh(shift)
    assert shift.status == "exported"

    await export_job.execute_export_for_date(target, is_catchup=True)
    assert len(notifications) == first_round, (
        "a second export of the same date must find nothing to claim"
    )
