"""Which night jobs the scheduler registers — and which it no longer does.

«Ш-1» (owner, 16.10.2026), in his words:
«журнал на сайті повний, абсолютно повний; нічого не видаляється».
The three nightly business purges — exported shifts with
their attendance and output (03:00), the action journal's cosmetic lines
(03:30 on the 1st) and the dossier journal with `attendance_history` (03:35) —
left the code. The 03:00 slot keeps the reminder about unexported days the old
job also sent; the technical sessions purge at 03:10 stays.

«Ш-5» (the owner, the same day ≈ 12:25) gave the windows back as a choice per
kind, «назавжди» the business default: ONE job at 03:10 reads them all
(`retention_job.apply_retention_windows`), under its own label. The three old
labels stay absent — a window is not a job of its own.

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
    # The 03:10 label until «Ш-5»: the sessions and devices pass alone.
    "Очищення записів про пристрої",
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


def test_the_kiosk_password_is_re_read_on_the_role_registrys_clock(registered):
    """M2-21a, F18: a startup read that failed must not lock the plant until a restart."""
    from apscheduler.triggers.interval import IntervalTrigger

    jobs = registered["Оновлення пароля планшетів"]
    assert len(jobs) == 1
    assert isinstance(jobs[0].trigger, IntervalTrigger)
    roles = registered["Оновлення наборів прав"][0].trigger
    assert jobs[0].trigger.interval == roles.interval


def test_no_business_purge_is_registered(registered):
    for label in REMOVED_PURGES:
        assert label not in registered, f"«{label}» повернулося в планувальник"


def test_the_unexported_reminder_runs_at_three(registered):
    jobs = registered.get("Нагадування про невивантажені зміни", [])
    assert len(jobs) == 1
    assert jobs[0].func.__name__ == "remind_unexported_shifts"
    assert _at(jobs[0]) == ("3", "0")


def test_the_retention_windows_run_at_ten_past_three(registered):
    from services.retention_windows import NIGHT_AT

    jobs = registered.get("Очищення за вікнами зберігання", [])
    assert len(jobs) == 1
    assert jobs[0].func.__name__ == "apply_retention_windows"
    assert _at(jobs[0]) == ("3", "10")
    # The card prints the time; it must be the time the job runs at.
    assert NIGHT_AT == "03:10"


def test_the_assistant_conversations_are_purged_at_a_quarter_past_three(registered):
    """«ПМ-1a» D8: the one named exception to «Ш» -- the questions people typed
    to an outside service are kept for «Зберігати розмови» days, then removed."""
    jobs = registered.get("Очищення розмов з асистентом", [])
    assert len(jobs) == 1
    assert jobs[0].func.__name__ == "purge_old_conversations"
    assert _at(jobs[0]) == ("3", "15")


def test_stale_assistant_answers_are_swept_every_five_minutes(registered):
    """«ПМ-1a»: an answer orphaned by a deploy must not block its thread until 03:15."""
    jobs = registered.get("Завершення завислих відповідей асистента", [])
    assert len(jobs) == 1
    assert jobs[0].func.__name__ == "sweep_stale_answers"
    assert jobs[0].trigger.interval.total_seconds() == 300


def test_a_newer_assistant_model_is_looked_for_once_a_morning(registered):
    """«ПМ-3d»: one free request to the Models API a day; nothing moves by itself."""
    jobs = registered.get("Асистент: нові моделі", [])
    assert len(jobs) == 1
    assert jobs[0].func.__name__ == "check_new_models"
    assert _at(jobs[0]) == ("7", "20")


def test_every_job_is_registered_under_a_label(registered):
    """The mapping above is only as good as the guard: nothing slips past it."""
    assert "?" not in registered


def test_the_panels_sealed_copies_are_swept_every_five_minutes(registered):
    """«И-1»: a sealed copy nobody fetched leaves /tmp within the TTL plus five
    minutes, not at the next press or the next deploy."""
    from apscheduler.triggers.interval import IntervalTrigger

    jobs = registered.get("Прибирання незавантажених копій бази", [])
    assert len(jobs) == 1
    assert jobs[0].func.__name__ == "sweep_sealed_copies_job"
    assert isinstance(jobs[0].trigger, IntervalTrigger)
    assert jobs[0].trigger.interval.total_seconds() == 300


def test_a_kept_copy_is_retried_every_minute(registered):
    """«И-13»: the copy Drive did not take is tried from the spool, under job_guard."""
    from apscheduler.triggers.interval import IntervalTrigger

    jobs = registered.get("Довантаження копії бази", [])
    assert len(jobs) == 1
    assert jobs[0].func.__name__ == "retry_kept_copies_job"
    assert isinstance(jobs[0].trigger, IntervalTrigger)
    assert jobs[0].trigger.interval.total_seconds() == 60


def test_the_offboarding_reminder_runs_at_nine(registered):
    """«И-5b», decision 7: one morning pass over the leavers' overdue steps."""
    jobs = registered.get("Нагадування про офбординг", [])
    assert len(jobs) == 1
    assert jobs[0].func.__name__ == "remind_overdue"
    assert _at(jobs[0]) == ("9", "0")


def _days(job) -> str:
    return {field.name: str(field) for field in job.trigger.fields}["day_of_week"]


def test_the_day_digest_runs_at_six_monday_to_saturday(registered):
    """«АВ-3»: twenty minutes after the 17:40 export, never on Sunday."""
    jobs = registered.get("Підсумок дня", [])
    assert len(jobs) == 1
    assert jobs[0].func.__name__ == "send_day_digest"
    assert _at(jobs[0]) == ("18", "0")
    assert _days(jobs[0]) == "mon-sat"
    assert jobs[0].misfire_grace_time == 600


def test_the_week_digest_runs_on_monday_at_eight(registered):
    jobs = registered.get("Підсумок тижня", [])
    assert len(jobs) == 1
    assert jobs[0].func.__name__ == "send_week_digest"
    assert _at(jobs[0]) == ("8", "0")
    assert _days(jobs[0]) == "mon"
    assert jobs[0].misfire_grace_time == 600
