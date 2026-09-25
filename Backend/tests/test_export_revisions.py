"""
Correcting a day that has already been exported.

An exported day used to be final: a mistake found after 17:40 could only be
fixed by editing the database by hand. Now the day can be unlocked and shipped
again as a numbered correction -- a NEW file on Drive beside the old one, never
on top of it, with the previous one renamed «(застаріло)» (owner decision:
rename, never delete).

Everything that follows from that numbering is pinned here: revision 1 keeps
the historic file names so an ordinary evening export is unchanged, a
correction gets its number in the name, the whole day is consolidated rather
than only the shifts this run claimed, and a backfilled revision with no Drive
file id skips the rename instead of failing the export.
"""

from datetime import timedelta

import pytest
from sqlalchemy import select

from core.timeutils import now_kyiv, today_kyiv
from database.models import DayExport
from services import export_job
from services.gdrive_service import DriveUpload

pytestmark = [pytest.mark.asyncio, pytest.mark.db]


class _Handle:
    def __init__(self, session):
        self._session = session

    async def __aenter__(self):
        return self._session

    async def __aexit__(self, *exc):
        return False


@pytest.fixture
def drive(db, monkeypatch):
    """Runs the export against a Drive that records instead of uploading.

    Returns a dict with the uploads, the renames and the Telegram texts, so a
    test can say what reached the folder without touching the network.
    """
    recorded = {"uploads": [], "renamed": [], "messages": [], "printed": []}

    def fake_upload(buffer, file_name, folder_id, max_retries=3):
        recorded["uploads"].append(file_name)
        return DriveUpload(f"https://drive/{file_name}", f"id-{len(recorded['uploads'])}")

    def fake_rename(file_id, file_name):
        recorded["renamed"].append((file_id, file_name))
        return True

    async def fake_notify(chat_ids, text, document=None):
        recorded["messages"].append(text)

    async def fake_print(buffer, file_name):
        recorded["printed"].append(file_name)

    monkeypatch.setattr(export_job, "AsyncSessionLocal", lambda: _Handle(db))
    monkeypatch.setattr(export_job, "upload_excel_to_drive", fake_upload)
    monkeypatch.setattr(export_job, "mark_file_superseded", fake_rename)
    monkeypatch.setattr(export_job, "notify_chats", fake_notify)
    monkeypatch.setattr(export_job, "_send_print_copy", fake_print)
    monkeypatch.setattr(export_job, "GDRIVE_FOLDER_ID", "folder-reports")
    # Left unset: the worklog file is only produced when a day has output, and
    # the tests that care about it turn it on themselves.
    monkeypatch.setattr(export_job, "GDRIVE_WORKLOG_FOLDER_ID", None)
    return recorded


async def _revisions(db, work_date) -> list[int]:
    res = await db.execute(
        select(DayExport.revision)
        .where(DayExport.work_date == work_date)
        .order_by(DayExport.revision)
    )
    return list(res.scalars().all())


async def _reopen(db, shift):
    """What the unlock endpoints do to a shift, without the HTTP round trip."""
    shift.status = "closed"
    shift.reopened_at = now_kyiv()
    await db.flush()


async def test_the_first_export_is_revision_one_under_the_historic_name(
    db, make_worker, make_shift, drive
):
    """Nothing about an ordinary evening export changes."""
    foreman = await make_worker(role="sub_admin")
    target = today_kyiv() - timedelta(days=3)
    await make_shift(foreman, status="closed", date=target)

    await export_job.execute_export_for_date(target)

    assert drive["uploads"] == [f"Глобальний_Звіт_{target}.xlsx"]
    assert await _revisions(db, target) == [1]

    row = (await db.execute(select(DayExport).where(DayExport.work_date == target))).scalar_one()
    assert row.drive_file_id == "id-1", "the file id must be kept -- the rename needs it"
    assert row.drive_link


async def test_a_correction_gets_a_new_file_and_retires_the_old_one(
    db, make_worker, make_shift, drive
):
    foreman = await make_worker(role="sub_admin")
    target = today_kyiv() - timedelta(days=3)
    shift = await make_shift(foreman, status="closed", date=target)

    await export_job.execute_export_for_date(target)
    await _reopen(db, shift)
    await export_job.execute_export_for_date(target)

    assert drive["uploads"] == [
        f"Глобальний_Звіт_{target}.xlsx",
        f"Глобальний_Звіт_{target}_Корекція_2.xlsx",
    ], "the correction must land beside the original, not overwrite its name"
    assert await _revisions(db, target) == [1, 2]
    assert drive["renamed"] == [("id-1", f"Глобальний_Звіт_{target}.xlsx")]

    await db.refresh(shift)
    assert shift.status == "exported"
    # Cleared by the export: leaving it set would keep the hourly catch-up away
    # from this date for good.
    assert shift.reopened_at is None


async def test_the_correction_names_itself_in_telegram(db, make_worker, make_shift, drive):
    """Whoever gets the message has the previous file open."""
    foreman = await make_worker(role="sub_admin")
    target = today_kyiv() - timedelta(days=3)
    shift = await make_shift(foreman, status="closed", date=target)

    await export_job.execute_export_for_date(target)
    await _reopen(db, shift)
    await export_job.execute_export_for_date(target)

    assert "КОРЕКЦІЯ №2" in drive["messages"][-1]
    assert "застаріло" in drive["messages"][-1]
    assert "КОРЕКЦІЯ" not in drive["messages"][0], "the first export is not a correction"


async def test_a_correction_always_prints(db, make_worker, make_shift, drive):
    """Owner decision: the paper copy on the desk is the one being corrected.

    A plain catch-up stays silent — that report is days old and nobody is
    waiting at the printer for it — but a correction has to reach the office.
    """
    foreman = await make_worker(role="sub_admin")
    target = today_kyiv() - timedelta(days=3)
    shift = await make_shift(foreman, status="closed", date=target)

    await export_job.execute_export_for_date(target, is_catchup=True)
    assert drive["printed"] == [], "a plain catch-up does not print"

    await _reopen(db, shift)
    await export_job.execute_export_for_date(target, is_catchup=True)

    assert drive["printed"] == [f"Глобальний_Звіт_{target}_Корекція_2.xlsx"]


async def test_a_correction_consolidates_the_whole_day(
    db, monkeypatch, make_worker, make_shift, drive
):
    """Not only the shifts this run claimed.

    Several foremen own separate shifts per date. If a correction merged the
    reopened one alone, the new file would hold a partial timesheet -- and then
    supersede the complete one.
    """
    foreman_a = await make_worker(role="sub_admin")
    foreman_b = await make_worker(role="sub_admin")
    target = today_kyiv() - timedelta(days=3)
    shift_a = await make_shift(foreman_a, status="closed", date=target)
    shift_b = await make_shift(foreman_b, status="closed", date=target)

    consolidated = []
    original = export_job._consolidate_shift_attendance

    async def spy(session, shift_ids, work_date):
        consolidated.append(sorted(shift_ids))
        return await original(session, shift_ids, work_date)

    monkeypatch.setattr(export_job, "_consolidate_shift_attendance", spy)

    await export_job.execute_export_for_date(target)
    await _reopen(db, shift_a)
    await export_job.execute_export_for_date(target)

    assert consolidated[1] == sorted([shift_a.id, shift_b.id]), (
        "the correction merged only the reopened shift -- the file it supersedes was complete"
    )


async def test_a_backfilled_revision_without_a_file_id_skips_the_rename(
    db, make_worker, make_shift, drive
):
    """What the migration leaves behind for days exported before this table.

    Those rows know their number and nothing else: the links went out in a
    Telegram message and were kept nowhere. The correction must still ship.
    """
    foreman = await make_worker(role="sub_admin")
    target = today_kyiv() - timedelta(days=4)
    shift = await make_shift(foreman, status="exported", date=target)
    db.add(
        DayExport(
            work_date=target,
            revision=1,
            file_name=f"Глобальний_Звіт_{target}.xlsx",
            drive_link=None,
            drive_file_id=None,
        )
    )
    await db.flush()

    await _reopen(db, shift)
    await export_job.execute_export_for_date(target)

    assert drive["uploads"] == [f"Глобальний_Звіт_{target}_Корекція_2.xlsx"]
    assert drive["renamed"] == [], "there is no file id to rename by, and none may be guessed"
    assert await _revisions(db, target) == [1, 2]


async def test_the_hourly_catch_up_leaves_a_reopened_day_alone(
    db, monkeypatch, make_worker, make_shift
):
    """A correction ships when somebody asks, never on a timer.

    The catch-up would otherwise find the date closed again and upload whatever
    state the timesheet happened to be in, mid-fix.
    """
    claimed = []

    async def record(target_date, is_catchup=False):
        claimed.append(target_date)

    monkeypatch.setattr(export_job, "AsyncSessionLocal", lambda: _Handle(db))
    monkeypatch.setattr(export_job, "execute_export_for_date", record)

    foreman = await make_worker(role="sub_admin")
    reopened_date = today_kyiv() - timedelta(days=3)
    plain_date = today_kyiv() - timedelta(days=4)
    reopened = await make_shift(foreman, status="closed", date=reopened_date)
    await make_shift(foreman, status="closed", date=plain_date)
    reopened.reopened_at = now_kyiv()
    await db.flush()

    await export_job.catch_up_missed_exports()

    assert plain_date in claimed, "an ordinary missed day must still be caught up"
    assert reopened_date not in claimed


async def test_a_press_names_its_author_on_the_row_and_in_telegram(
    db, make_worker, make_shift, drive
):
    """«Р-23»: who ran the merge, kept where the panel and the chat read it."""
    foreman = await make_worker(role="sub_admin")
    target = today_kyiv() - timedelta(days=3)
    await make_shift(foreman, status="closed", date=target)

    exported = await export_job.execute_export_for_date(
        target, force_upload=True, triggered_by="Зводимий Директор"
    )

    assert exported is True
    row = (await db.execute(select(DayExport).where(DayExport.work_date == target))).scalar_one()
    assert row.triggered_by_name == "Зводимий Директор"
    assert "Запустив(ла): Зводимий Директор" in drive["messages"][-1]


async def test_the_scheduler_is_named_as_such(db, make_worker, make_shift, drive):
    """NULL on the row is the 17:40 job or the hourly catch-up."""
    foreman = await make_worker(role="sub_admin")
    target = today_kyiv() - timedelta(days=3)
    await make_shift(foreman, status="closed", date=target)

    await export_job.execute_export_for_date(target)

    row = (await db.execute(select(DayExport).where(DayExport.work_date == target))).scalar_one()
    assert row.triggered_by_name is None
    assert "Запущено автоматично." in drive["messages"][-1]
    assert "Запустив(ла)" not in drive["messages"][-1]


async def test_a_day_already_claimed_answers_false(db, make_worker, make_shift, drive):
    """The route turns this into its 409: nothing was exported by this call."""
    foreman = await make_worker(role="sub_admin")
    target = today_kyiv() - timedelta(days=3)
    await make_shift(foreman, status="closed", date=target)

    assert await export_job.execute_export_for_date(target) is True
    assert await export_job.execute_export_for_date(target, triggered_by="Другий") is False
    assert await _revisions(db, target) == [1]
