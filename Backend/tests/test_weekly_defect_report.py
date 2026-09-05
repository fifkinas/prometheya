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
from services import conflict_watch as sched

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
                task_type="Паяння",
                amount=19,
                is_defect=None,
            )
        )
    await db.rollback()


async def test_defect_share_counts_every_unit(db, monkeypatch, make_worker, make_shift):
    foreman = await make_worker(role="sub_admin")
    worker = await make_worker(role="worker", full_name="Паяльщик Норми")
    shift = await make_shift(foreman, status="closed")

    # Twenty recorded, one of them bad: the share is exactly 5%.
    #
    # The defect count is part of what was built, not extra on top of it (owner
    # decision, 18.08.2026: «40 записано, 3 брака → 37 придатних»), so the
    # denominator here is the twenty and the report shows nineteen good.
    db.add(
        WorkLog(
            shift_id=shift.id,
            worker_id=worker.id,
            battery_name="PRO-6S3P",
            task_type="Паяння",
            amount=1,
            is_defect=True,
        )
    )
    db.add(
        WorkLog(
            shift_id=shift.id,
            worker_id=worker.id,
            battery_name="PRO-6S3P",
            task_type="Паяння",
            amount=20,
            is_defect=False,
        )
    )
    await db.flush()

    captured = {}

    async def capture(chat_ids, text, document=None):
        captured["text"] = text

    monkeypatch.setattr(sched, "AsyncSessionLocal", lambda: _Handle(db))
    monkeypatch.setattr(sched, "notify_chats", capture)

    await sched.weekly_defect_report()

    assert "text" in captured, "1 defect out of 20 units - the 5% threshold must fire"
    assert "5.0%" in captured["text"], (
        f"expected exactly 5.0% for 1 defect in 20 units, got: {captured['text']!r}"
    )


async def test_a_deleted_workers_defects_still_count(db, monkeypatch, make_worker, make_shift):
    # WorkLog.worker_id goes SET NULL when the person is deleted; the report
    # used to inner-join Worker and lose those rows entirely (A-12). Deleted
    # workers share one "Видалений працівник" bucket, so the amounts are kept
    # large enough that no real orphan rows in a dev database could dilute the
    # share below the 5% alert threshold.
    foreman = await make_worker(role="sub_admin")
    worker = await make_worker(role="worker", full_name="Звільнений Паяльщик")
    shift = await make_shift(foreman, status="closed")

    db.add(
        WorkLog(
            shift_id=shift.id,
            worker_id=worker.id,
            battery_name="PRO-6S3P",
            task_type="Паяння",
            amount=100,
            is_defect=True,
        )
    )
    db.add(
        WorkLog(
            shift_id=shift.id,
            worker_id=worker.id,
            battery_name="PRO-6S3P",
            task_type="Паяння",
            amount=100,
            is_defect=False,
        )
    )
    await db.flush()

    await db.delete(worker)
    await db.flush()

    captured = {}

    async def capture(chat_ids, text, document=None):
        captured["text"] = text

    monkeypatch.setattr(sched, "AsyncSessionLocal", lambda: _Handle(db))
    monkeypatch.setattr(sched, "notify_chats", capture)

    await sched.weekly_defect_report()

    assert "text" in captured, "the deleted worker's 50% defect share must fire the alert"
    assert "Видалений працівник" in captured["text"], (
        f"a deleted worker's defects vanished from the analytics: {captured['text']!r}"
    )


async def test_the_analytics_reach_whoever_can_open_the_quality_tab(
    db, monkeypatch, make_worker, make_shift
):
    """The audience is derived from the two rights that open «Якість».

    This message is that tab in a Telegram message — the same figure, read
    through the same service, which is what the comment above the query says.
    So the reader has to be somebody who can open it: ACCESS_CONTROL_PANEL for
    «Панель керування» itself and VIEW_ALL_LOGS for the section and the route
    behind it. Anyone else would be holding named people's scrap rates with no
    screen to check a single one against.

    Until «Ж-1b» (05.09.2026) the query read `system_role == "super_admin"`,
    which named the director and the shift supervisor only because both wore
    the top bundle. Both are still here; nobody was added by accident. The
    foreman is out because the pair of rights is what keeps every brigade's
    scrap off every other foreman's phone — the same line `_warn_involved_foremen`
    draws when it writes to exactly the foremen who disagree. The HR manager is
    out because she holds the calendar and not the panel: her bundle carries
    VIEW_ALL_LOGS and no door to the tab this message summarises.
    """
    foreman = await make_worker(role="sub_admin", tg_chat_id="chat-foreman")
    worker = await make_worker(role="worker", full_name="Паяльщик Браку")
    shift = await make_shift(foreman, status="closed")
    await make_worker(role="super_admin", tg_chat_id="chat-director")
    await make_worker(role="programmer", tg_chat_id="chat-programmer")
    await make_worker(role="shift_lead", tg_chat_id="chat-shift-lead")
    await make_worker(role="hr", tg_chat_id="chat-hr")

    # One bad unit in twenty: exactly the 5% that fires the alert.
    db.add(
        WorkLog(
            shift_id=shift.id,
            worker_id=worker.id,
            battery_name="PRO-6S3P",
            task_type="Паяння",
            amount=1,
            is_defect=True,
        )
    )
    db.add(
        WorkLog(
            shift_id=shift.id,
            worker_id=worker.id,
            battery_name="PRO-6S3P",
            task_type="Паяння",
            amount=19,
            is_defect=False,
        )
    )
    await db.flush()

    told: list[set] = []

    async def capture(chat_ids, text, document=None):
        told.append(set(chat_ids))

    monkeypatch.setattr(sched, "AsyncSessionLocal", lambda: _Handle(db))
    monkeypatch.setattr(sched, "notify_chats", capture)

    await sched.weekly_defect_report()

    assert told, "the 5% threshold must fire"
    chats = told[0]
    assert "chat-director" in chats
    assert "chat-shift-lead" in chats, "керівник зміни відкриває вкладку «Якість» — отже, і лист"
    assert "chat-programmer" in chats
    assert "chat-foreman" not in chats, "чужий брак бригадира не стосується"
    assert "chat-hr" not in chats, "HR тримає календар, а не панель"
