"""Which night jobs the scheduler registers — and which it no longer does.

«Ш-1» (owner, 16.10.2026), in his words:
«журнал на сайті повний, абсолютно повний; нічого не видаляється».
The three nightly business purges — exported shifts with
their attendance and output (03:00), the action journal's cosmetic lines
(03:30 on the 1st) and the dossier journal with `attendance_history` (03:35) —
left the code. The 03:00 slot keeps the reminder about unexported days the old
job also sent; the technical sessions purge at 03:10 stays.

Pinned structurally, by the job_guard label each job is registered under: a
purge that came back under its old name, or the reminder that went missing,
fails here before it reaches a night.
"""

import functools

import pytest
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

from services import scheduler_service

REMOVED_PURGES = (
    "Очищення старих змін",
    "Очищення журналу",
    "Очищення журналу працівників",
)


@pytest.fixture
def registered(monkeypatch) -> dict[str, list]:
    """Every job_guard label mapped to the jobs registered under it."""
    fresh = AsyncIOScheduler(timezone=scheduler_service.KYIV_TZ)
    monkeypatch.setattr(scheduler_service, "scheduler", fresh)
    monkeypatch.setattr(fresh, "start", lambda: None)

    labels: dict[int, str] = {}
    real_guard = scheduler_service.job_guard

    def recording_guard(job_name: str):
        def decorator(fn):
            wrapped = real_guard(job_name)(fn)

            @functools.wraps(wrapped)
            async def marker(*args, **kwargs):
                return await wrapped(*args, **kwargs)

            labels[id(marker)] = job_name
            return marker

        return decorator

    monkeypatch.setattr(scheduler_service, "job_guard", recording_guard)

    scheduler_service.start_scheduler()

    by_label: dict[str, list] = {}
    for job in fresh.get_jobs():
        by_label.setdefault(labels.get(id(job.func), "?"), []).append(job)
    return by_label


def _at(job) -> tuple[str, str]:
    trigger = job.trigger
    assert isinstance(trigger, CronTrigger)
    fields = {field.name: str(field) for field in trigger.fields}
    return fields["hour"], fields["minute"]


def test_no_business_purge_is_registered(registered):
    for label in REMOVED_PURGES:
        assert label not in registered, f"«{label}» повернулося в планувальник"


def test_the_unexported_reminder_runs_at_three(registered):
    jobs = registered.get("Нагадування про невивантажені зміни", [])
    assert len(jobs) == 1
    assert jobs[0].func.__name__ == "remind_unexported_shifts"
    assert _at(jobs[0]) == ("3", "0")


def test_the_sessions_purge_still_runs_at_ten_past_three(registered):
    jobs = registered.get("Очищення записів про пристрої", [])
    assert len(jobs) == 1
    assert jobs[0].func.__name__ == "cleanup_old_sessions"
    assert _at(jobs[0]) == ("3", "10")


def test_every_job_is_registered_under_a_label(registered):
    """The mapping above is only as good as the guard: nothing slips past it."""
    assert "?" not in registered
