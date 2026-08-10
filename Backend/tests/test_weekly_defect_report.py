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
from sqlalchemy.exc import IntegrityError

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


async def test_schema_refuses_a_null_is_defect(db, make_worker, make_shift):
    # The original bug: legacy Core inserts wrote NULL into is_defect and the
    # report counted those rows in neither bucket (A-6). The report now reads
    # NULL as normal output AND migration e7a91b3c5d20 makes the state
    # impossible for new rows — this pins the second half.
    foreman = await make_worker(role="sub_admin")
    worker = await make_worker(role="worker")
    shift = await make_shift(foreman, status="closed")

    with pytest.raises(IntegrityError):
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
    await db.rollback()


async def test_defect_share_counts_every_unit(db, monkeypatch, make_worker, make_shift):
    foreman = await make_worker(role="sub_admin")
    worker = await make_worker(role="worker", full_name="Пайщик Норми")
    shift = await make_shift(foreman, status="closed")

    # One genuine defect against 19 normal units: the share is exactly 5%.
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
    db.add(
        WorkLog(
            shift_id=shift.id,
            worker_id=worker.id,
            battery_name="PRO-6S3P",
            task_type="Пайка",
            amount=19,
            is_defect=False,
        )
    )
    await db.flush()

    captured = {}

    async def capture(chat_ids, text, document=None):
        captured["text"] = text

    monkeypatch.setattr(sched, "AsyncSessionLocal", lambda: _Handle(db))
    monkeypatch.setattr(sched, "_notify_foremen", capture)

    await sched.weekly_defect_report()

    assert "text" in captured, "1 defect out of 20 units - the 5% threshold must fire"
    assert "5.0%" in captured["text"], (
        f"expected exactly 5.0% for 1 defect in 20 units, got: {captured['text']!r}"
    )
