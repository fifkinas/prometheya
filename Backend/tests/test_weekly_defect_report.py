"""
The weekly defect analytics must count rows whose is_defect was never set.

is_defect is nullable with only a client-side default, so history written by
anything but this ORM can hold NULL. In SQL `NULL = false` is NULL, and the
report's case() used `== False` / `== True` — a NULL row fell out of BOTH the
good and the bad bucket. With the good output missing, one real defect against
an invisible pile of normal work read as a 100% defect rate.
"""

import pytest
from sqlalchemy import insert

from database.models import WorkLog
from services import scheduler_service as sched

pytestmark = [pytest.mark.asyncio, pytest.mark.db]


class _Handle:
    """Hands the job the test's session instead of opening its own."""

    def __init__(self, session):
        self._session = session

    async def __aenter__(self):
        return self._session

    async def __aexit__(self, *exc):
        return False


async def test_null_is_defect_counts_as_normal_output(db, monkeypatch, make_worker, make_shift):
    foreman = await make_worker(role="sub_admin")
    worker = await make_worker(role="worker", full_name="Пайщик Норми")
    shift = await make_shift(foreman, status="closed")

    # One genuine defect...
    db.add(
        WorkLog(
            shift_id=shift.id,
            worker_id=worker.id,
            battery_name="PRO-6S3P",
            task_type="Пайка",
            amount=1,
            is_defect=True,
        )
    )
    await db.flush()
    # ...against 19 units whose is_defect is genuinely NULL. A Core insert, not
    # the ORM: the ORM applies the client-side default to a None attribute, so
    # only this writes the NULL that legacy history actually holds.
    await db.execute(
        insert(WorkLog).values(
            shift_id=shift.id,
            worker_id=worker.id,
            battery_name="PRO-6S3P",
            task_type="Пайка",
            amount=19,
            is_defect=None,
        )
    )

    captured = {}

    async def capture(chat_ids, text, document=None):
        captured["text"] = text

    monkeypatch.setattr(sched, "AsyncSessionLocal", lambda: _Handle(db))
    monkeypatch.setattr(sched, "_notify_foremen", capture)

    await sched.weekly_defect_report()

    assert "text" in captured, "1 брак із 20 одиниць — поріг 5% має спрацювати"
    assert "5.0%" in captured["text"], (
        "NULL-рядки випали з підрахунку — 1 брак на тлі невидимих 19 одиниць "
        f"порахувався як інший відсоток: {captured['text']!r}"
    )
