"""
Invariant 22: a scheduler job that fails must let the exception escape.

job_guard is the only thing standing between a broken nightly job and a night
that looks successful — it reports to Telegram and Sentry, but only if the
exception reaches it. Three jobs used to catch-and-log instead: the 17:30 draft
reminder, the conflict detector (the last warning before 18:00 conflicts are
auto-resolved), and the weekly defect report. Each failed silently, and silence
is also what a working job looks like.
"""

from datetime import datetime

import pytest

from services import conflict_watch, export_job

pytestmark = [pytest.mark.asyncio, pytest.mark.db]


class _ExplodingSelect:
    """Stands in for sqlalchemy.select: the first query attempt blows up."""

    def __call__(self, *args, **kwargs):
        raise RuntimeError("БД недоступна (тестова аварія)")


class _Frozen17(datetime):
    """datetime whose now() always lands inside the 17:00 window."""

    @classmethod
    def now(cls, tz=None):
        return super().now(tz).replace(hour=17, minute=5)


class _ExplodingDefectService:
    """Stands in for services.defect_service: reading the scrap blows up.

    The defect report used to run its own query and could be broken by
    exploding `select`. It now reads through defect_service, so `select` is no
    longer on its path at all — and a job that quietly stopped being covered by
    this test is exactly the silence the test exists to prevent.
    """

    UNSPECIFIED = "Не вказано"

    async def get_quality_analytics(self, *args, **kwargs):
        raise RuntimeError("БД недоступна (тестова аварія)")


@pytest.mark.parametrize(
    ("module", "job_name", "broken_attr", "explosive"),
    [
        (export_job, "draft_reminder_to_foremen", "select", _ExplodingSelect),
        (conflict_watch, "check_and_spam_conflicts", "select", _ExplodingSelect),
        (conflict_watch, "weekly_defect_report", "defect_service", _ExplodingDefectService),
    ],
)
async def test_job_reraises_so_job_guard_can_report_it(
    monkeypatch, module, job_name, broken_attr, explosive
):
    monkeypatch.setattr(module, broken_attr, explosive())
    # The conflict detector returns early outside 17:00-18:00; pin the clock there.
    monkeypatch.setattr(module, "datetime", _Frozen17, raising=False)

    job = getattr(module, job_name)

    with pytest.raises(RuntimeError):
        await job()
