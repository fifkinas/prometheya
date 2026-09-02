"""Days the plant does not want a file on Google Drive.

The owner, 29.08.2026, asked for two controls: a way to say «not today» before
the evening export runs, and a standing choice of the weekdays that upload at
all. Batch «Д9».

The dangerous half of this feature is what it must NOT skip. The evening merge
does five things and only the last one is optional, so every test here asserts
the other four still happened on a skipped day — the claim `closed → exported`
above all, because the hourly catch-up hunts for shifts left at `closed` and
would ship the day at 18:20 from whatever state it was in by then, which is the
exact opposite of what the button was pressed for.
"""

from datetime import timedelta

import pytest
import pytest_asyncio
from sqlalchemy import select

from core.errors import ValidationError
from core.timeutils import today_kyiv
from database.models import AdminActionLog, DayExport, ExportSettings, Shift
from services import export_job, export_settings
from services.gdrive_service import DriveUpload

pytestmark = [pytest.mark.asyncio, pytest.mark.db]

SETTINGS = "/api/v1/director/export-settings"


@pytest_asyncio.fixture(autouse=True)
async def fresh_redis_connections():
    """See test_worker_sessions.py: the settings route goes through the rate
    limiter, so this file dirties the module-level pool — and the next file
    with a fixture like this one would open on connections bound to a closed
    loop."""
    from core.redis_client import redis_client

    await redis_client.connection_pool.disconnect()
    yield
    await redis_client.connection_pool.disconnect()


class _Handle:
    def __init__(self, session):
        self._session = session

    async def __aenter__(self):
        return self._session

    async def __aexit__(self, *exc):
        return False


@pytest.fixture
def drive(db, monkeypatch):
    """The same recording Drive `test_export_revisions.py` uses."""
    recorded = {"uploads": [], "messages": [], "printed": []}

    def fake_upload(buffer, file_name, folder_id, max_retries=3):
        recorded["uploads"].append(file_name)
        return DriveUpload(f"https://drive/{file_name}", f"id-{len(recorded['uploads'])}")

    async def fake_notify(chat_ids, text, document=None):
        recorded["messages"].append(text)

    async def fake_print(buffer, file_name):
        recorded["printed"].append(file_name)

    monkeypatch.setattr(export_job, "AsyncSessionLocal", lambda: _Handle(db))
    monkeypatch.setattr(export_job, "upload_excel_to_drive", fake_upload)
    monkeypatch.setattr(export_job, "notify_chats", fake_notify)
    monkeypatch.setattr(export_job, "_send_print_copy", fake_print)
    monkeypatch.setattr(export_job, "GDRIVE_FOLDER_ID", "folder-reports")
    monkeypatch.setattr(export_job, "GDRIVE_WORKLOG_FOLDER_ID", None)
    return recorded


async def _settings(db) -> ExportSettings:
    return await export_settings.get_settings(db)


async def _turn_off_weekday(db, target_date):
    row = await _settings(db)
    setattr(row, export_settings.DAY_FIELDS[target_date.weekday()], False)
    await db.flush()


async def _assert_the_day_was_still_closed_and_recorded(db, target_date, drive, printed=True):
    """Everything except the upload. Four assertions, and they are the point.

    `printed` is False only for a plain catch-up, which has never printed: that
    report is days old and nobody is waiting at the printer for it.
    """
    statuses = (await db.execute(select(Shift.status).where(Shift.date == target_date))).scalars()
    assert set(statuses) == {"exported"}, "the claim must run, or the catch-up ships the day"

    row = (
        await db.execute(select(DayExport).where(DayExport.work_date == target_date))
    ).scalar_one()
    assert row.revision == 1, "the revision has to be recorded, or the next correction collides"
    assert row.drive_link is None, "and it must not claim a link to a file nobody uploaded"
    assert bool(drive["printed"]) is printed, "skipping Drive must not move the office copy"


async def test_a_weekday_that_is_switched_off_uploads_nothing(db, make_worker, make_shift, drive):
    foreman = await make_worker(role="sub_admin")
    target = today_kyiv() - timedelta(days=3)
    await make_shift(foreman, status="closed", date=target)
    await _turn_off_weekday(db, target)

    await export_job.execute_export_for_date(target)

    assert drive["uploads"] == []
    await _assert_the_day_was_still_closed_and_recorded(db, target, drive)


async def test_skipping_today_uploads_nothing_either(db, make_worker, make_shift, drive):
    foreman = await make_worker(role="sub_admin")
    target = today_kyiv() - timedelta(days=3)
    await make_shift(foreman, status="closed", date=target)
    row = await _settings(db)
    row.skip_upload_date = target
    await db.flush()

    await export_job.execute_export_for_date(target)

    assert drive["uploads"] == []
    await _assert_the_day_was_still_closed_and_recorded(db, target, drive)


async def test_a_skip_for_another_date_does_not_touch_this_one(db, make_worker, make_shift, drive):
    """The column holds one date and means exactly that date.

    A boolean would have needed a nightly job to clear it, and a job that fails
    is a plant that quietly stops uploading for a week.
    """
    foreman = await make_worker(role="sub_admin")
    target = today_kyiv() - timedelta(days=3)
    await make_shift(foreman, status="closed", date=target)
    row = await _settings(db)
    row.skip_upload_date = target - timedelta(days=1)
    await db.flush()

    await export_job.execute_export_for_date(target)

    assert drive["uploads"] == [f"Глобальний_Звіт_{target}.xlsx"]


async def test_the_catch_up_respects_the_skip_too(db, make_worker, make_shift, drive):
    """The hourly runner is where a half-built feature would leak.

    It calls the same function, so the check has to sit inside the upload and
    not at the caller — that is the whole reason it does.
    """
    foreman = await make_worker(role="sub_admin")
    target = today_kyiv() - timedelta(days=3)
    await make_shift(foreman, status="closed", date=target)
    await _turn_off_weekday(db, target)

    await export_job.execute_export_for_date(target, is_catchup=True)

    assert drive["uploads"] == []
    await _assert_the_day_was_still_closed_and_recorded(db, target, drive, printed=False)


async def test_a_person_pressing_the_button_uploads_anyway(db, make_worker, make_shift, drive):
    """«Зробити зведення зараз» names one date out loud.

    The schedule exists to stop the automatic runs. Refusing a human who asked
    for this date, on this day, and then saying nothing about why, is how a
    setting becomes a bug report.
    """
    foreman = await make_worker(role="sub_admin")
    target = today_kyiv() - timedelta(days=3)
    await make_shift(foreman, status="closed", date=target)
    await _turn_off_weekday(db, target)
    row = await _settings(db)
    row.skip_upload_date = target
    await db.flush()

    await export_job.execute_export_for_date(target, force_upload=True)

    assert drive["uploads"] == [f"Глобальний_Звіт_{target}.xlsx"]


async def test_the_notice_says_skipped_and_never_says_error(db, make_worker, make_shift, drive):
    """A quiet folder is not a broken one.

    Every missing link used to fall into «⚠️ Помилка Google Drive!», so a plant
    that had asked for Sunday off would have been told its uploads were failing
    every Sunday evening — and the message that means a real failure would have
    stopped meaning anything.
    """
    foreman = await make_worker(role="sub_admin")
    target = today_kyiv() - timedelta(days=3)
    await make_shift(foreman, status="closed", date=target)
    await _turn_off_weekday(db, target)

    await export_job.execute_export_for_date(target)

    text = "\n".join(drive["messages"])
    assert "Помилка Google Drive" not in text
    assert "пропущено" in text
    assert export_settings.DAY_LABELS[target.weekday()] in text, "which rule stopped it"


async def test_the_schedule_names_what_moved_in_the_journal(db, make_worker):
    boss = await make_worker(role="super_admin")

    answer = await export_settings.set_schedule(db, {"upload_sun": False}, boss)
    await db.flush()

    assert answer["days"]["upload_sun"] is False
    assert answer["days"]["upload_mon"] is True, "an omitted day is left where it is"
    line = (
        (
            await db.execute(
                select(AdminActionLog).where(AdminActionLog.action_type == "Вивантаження")
            )
        )
        .scalars()
        .all()
    )
    assert len(line) == 1
    assert "нд вимкнено" in line[0].description


async def test_saving_a_day_that_did_not_move_writes_no_journal_line(db, make_worker):
    """Every day ships on, so this is the ordinary state of the panel."""
    boss = await make_worker(role="super_admin")

    answer = await export_settings.set_schedule(db, {"upload_mon": True}, boss)
    await db.flush()

    assert answer["changed"] is False
    lines = (
        (
            await db.execute(
                select(AdminActionLog).where(AdminActionLog.action_type == "Вивантаження")
            )
        )
        .scalars()
        .all()
    )
    assert lines == []


async def test_an_unknown_day_is_refused_by_name(db, make_worker):
    boss = await make_worker(role="super_admin")

    with pytest.raises(ValidationError) as refusal:
        await export_settings.set_schedule(db, {"upload_funday": False}, boss)

    assert "upload_funday" in str(refusal.value)


async def test_the_skip_is_set_for_today_and_taken_back(db, make_worker):
    boss = await make_worker(role="super_admin")

    on = await export_settings.set_skip_today(db, True, boss)
    assert on["skip_upload_date"] == today_kyiv().isoformat()
    assert await export_settings.upload_blocked_reason(db, today_kyiv()) == "вимкнено на сьогодні"

    off = await export_settings.set_skip_today(db, False, boss)
    assert off["skip_upload_date"] is None
    assert await export_settings.upload_blocked_reason(db, today_kyiv()) is None


async def test_the_routes_are_gated_on_the_same_right_as_closing_a_day(
    client, make_worker, auth_cookie
):
    """MANAGE_SYSTEM, the gate on the fold this block is drawn inside.

    Whoever may close a day is who may say where its file goes; a foreman who
    can submit a shift has no business changing the plant's upload schedule.
    """
    foreman = await make_worker(role="sub_admin")

    refused = await client.get(SETTINGS, headers=auth_cookie(foreman))
    also_refused = await client.put(
        SETTINGS, json={"skip_today": True}, headers=auth_cookie(foreman)
    )

    assert refused.status_code == 403, refused.text
    assert also_refused.status_code == 403, also_refused.text


async def test_the_route_saves_both_halves_in_one_request(client, make_worker, auth_cookie):
    boss = await make_worker(role="super_admin", tg_chat_id="6300001")

    answer = await client.put(
        SETTINGS,
        json={"days": {"upload_sat": False}, "skip_today": True},
        headers=auth_cookie(boss),
    )

    assert answer.status_code == 200, answer.text
    data = answer.json()["data"]
    assert data["days"]["upload_sat"] is False
    assert data["skip_upload_date"] == data["today"]

    # And it reads back the same, because the panel draws from the GET on mount.
    again = await client.get(SETTINGS, headers=auth_cookie(boss))
    assert again.json()["data"]["days"]["upload_sat"] is False


async def test_a_request_that_changes_nothing_still_answers_with_the_schedule(
    client, make_worker, auth_cookie
):
    """An empty body is what a panel sends when somebody opens and closes it."""
    boss = await make_worker(role="super_admin", tg_chat_id="6300002")

    answer = await client.put(SETTINGS, json={}, headers=auth_cookie(boss))

    assert answer.status_code == 200, answer.text
    assert answer.json()["data"]["days"]["upload_mon"] is True
