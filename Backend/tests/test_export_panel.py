"""
The control panel's on-demand merges («Зведення та вивантаження»).

Download-only endpoints stream the same merge the evening export runs --
`final` reads submitted statements only, `preview` folds in drafts -- and
change nothing on the server. POST /export/run-daily IS the evening export on
demand: it needs MANAGE_SYSTEM, refuses a day with nothing closed, and defers
the status flip to export_job's race-safe claim.
"""

import pytest
from sqlalchemy import select

from core.timeutils import today_kyiv
from database.models import AdminActionLog, Attendance, Shift, WorkLog
from services import export_job
from services.admin_service import get_attendance_rows, get_output_rows

pytestmark = [pytest.mark.asyncio, pytest.mark.db]

XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@pytest.fixture
async def mixed_day(db, make_worker, make_shift):
    """One submitted shift and one still-draft shift for the same day."""
    closed_foreman = await make_worker("sub_admin")
    draft_foreman = await make_worker("sub_admin")
    closed_worker = await make_worker("worker", full_name="Зданий Працівник")
    draft_worker = await make_worker("worker", full_name="Чернетковий Працівник")

    closed_shift = await make_shift(closed_foreman, status="closed")
    draft_shift = await make_shift(draft_foreman, status="draft")
    db.add_all(
        [
            Attendance(
                shift_id=closed_shift.id,
                worker_id=closed_worker.id,
                is_present=True,
                hours=9,
                minutes=0,
            ),
            Attendance(
                shift_id=draft_shift.id,
                worker_id=draft_worker.id,
                is_present=True,
                hours=9,
                minutes=0,
            ),
            WorkLog(
                shift_id=draft_shift.id,
                worker_id=draft_worker.id,
                battery_name="PRO-ЧЕРНЕТКА",
                task_type="Паяння",
                amount=5,
                time_period="MORNING",
                is_defect=False,
            ),
        ]
    )
    await db.flush()
    return closed_shift, draft_shift


async def test_final_merge_ignores_drafts_and_preview_includes_them(db, mixed_day):
    final_names = {r["Працівник"] for r in await get_attendance_rows(db, today_kyiv())}
    preview_names = {
        r["Працівник"] for r in await get_attendance_rows(db, today_kyiv(), include_drafts=True)
    }

    assert "Зданий Працівник" in final_names
    assert "Чернетковий Працівник" not in final_names, "a draft leaked into the final merge"
    assert "Чернетковий Працівник" in preview_names, "preview must show the day as it stands"


async def test_preview_output_carries_draft_production(db, mixed_day):
    final_rows = await get_output_rows(db, today_kyiv())
    preview_rows = await get_output_rows(db, today_kyiv(), include_drafts=True)

    assert not any(r["Виріб (Батарея)"] == "PRO-ЧЕРНЕТКА" for r in final_rows)
    assert any(r["Виріб (Батарея)"] == "PRO-ЧЕРНЕТКА" for r in preview_rows)


async def test_download_endpoints_stream_workbooks(client, make_worker, auth_cookie, mixed_day):
    director = await make_worker("super_admin")
    day = today_kyiv().isoformat()

    for path in ("/api/v1/director/export/attendance", "/api/v1/director/export/output"):
        for mode in ("final", "preview"):
            response = await client.get(
                path, headers=auth_cookie(director), params={"date": day, "mode": mode}
            )
            assert response.status_code == 200, f"{path} {mode}: {response.text}"
            assert response.headers["content-type"].startswith(XLSX_MIME)
            # xlsx files are zip archives; PK is the zip magic. An HTML error
            # page with a 200 would fail here, not at the accountant's desk.
            assert response.content[:2] == b"PK"


async def test_final_download_404s_on_a_drafts_only_day(
    client, make_worker, make_shift, auth_cookie
):
    director = await make_worker("super_admin")
    foreman = await make_worker("sub_admin")
    await make_shift(foreman, status="draft")

    response = await client.get(
        "/api/v1/director/export/attendance",
        headers=auth_cookie(director),
        params={"date": today_kyiv().isoformat(), "mode": "final"},
    )
    assert response.status_code == 404, response.text
    assert "Закритих змін" in response.json()["detail"]


async def test_run_daily_needs_manage_system(client, make_worker, auth_cookie, mixed_day):
    """A plain foreman downloads reports but must not trigger the Drive export."""
    foreman = await make_worker("sub_admin")

    response = await client.post(
        "/api/v1/director/export/run-daily",
        headers=auth_cookie(foreman),
        json={"target_date": today_kyiv().isoformat()},
    )
    assert response.status_code == 403, response.text


async def test_run_daily_refuses_a_day_with_nothing_closed(
    client, make_worker, make_shift, auth_cookie
):
    director = await make_worker("super_admin")
    foreman = await make_worker("sub_admin")
    await make_shift(foreman, status="draft")

    response = await client.post(
        "/api/v1/director/export/run-daily",
        headers=auth_cookie(director),
        json={"target_date": today_kyiv().isoformat()},
    )
    assert response.status_code == 409, response.text
    assert "Немає закритих змін" in response.json()["detail"]


async def test_run_daily_invokes_the_export_once(
    client, make_worker, auth_cookie, mixed_day, monkeypatch
):
    """
    The route's job is the 409 gate and the summary; the flip itself belongs
    to execute_export_for_date (its claim is pinned by the catch-up tests).
    Stubbed here because the real one opens its own session and talks to
    Drive/Telegram -- neither belongs in this test.
    """
    director = await make_worker("super_admin")
    calls = []

    async def fake_export(target_date, is_catchup=False, force_upload=False, triggered_by=None):
        calls.append((target_date, force_upload, triggered_by))
        return True

    monkeypatch.setattr(export_job, "execute_export_for_date", fake_export)

    response = await client.post(
        "/api/v1/director/export/run-daily",
        headers=auth_cookie(director),
        json={"target_date": today_kyiv().isoformat()},
    )

    assert response.status_code == 200, response.text
    assert calls == [(today_kyiv(), True, director.full_name)], (
        "the export must run exactly once, for the chosen date — with force_upload, "
        "because a person naming a date has overruled the weekday schedule (batch «Д9»), "
        "and with the name of that person («Р-23»)"
    )
    assert "Google Drive" in response.json()["message"]


async def test_run_daily_leaves_draft_shifts_alone(
    db, client, make_worker, auth_cookie, mixed_day, monkeypatch
):
    """The draft shift must survive the on-demand export untouched."""
    _closed_shift, draft_shift = mixed_day
    director = await make_worker("super_admin")

    async def fake_export(target_date, is_catchup=False, force_upload=False, triggered_by=None):
        return True

    monkeypatch.setattr(export_job, "execute_export_for_date", fake_export)
    response = await client.post(
        "/api/v1/director/export/run-daily",
        headers=auth_cookie(director),
        json={"target_date": today_kyiv().isoformat()},
    )
    assert response.status_code == 200, response.text

    res = await db.execute(select(Shift.status).where(Shift.id == draft_shift.id))
    assert res.scalar_one() == "draft"


async def test_run_daily_is_journaled_under_its_author(
    db, client, make_worker, auth_cookie, mixed_day, monkeypatch
):
    """«Р-23»: the press is a decision about the day's payroll document.

    The unlock beside it was already a «Табель» row; the merge that follows it
    was nothing, and «хто зводив» was a question for the chat.
    """
    director = await make_worker("super_admin", full_name="Зводимий Директор")

    async def fake_export(target_date, is_catchup=False, force_upload=False, triggered_by=None):
        return True

    monkeypatch.setattr(export_job, "execute_export_for_date", fake_export)
    response = await client.post(
        "/api/v1/director/export/run-daily",
        headers=auth_cookie(director),
        json={"target_date": today_kyiv().isoformat()},
    )
    assert response.status_code == 200, response.text

    rows = (
        (
            await db.execute(
                select(AdminActionLog).where(AdminActionLog.admin_name == "Зводимий Директор")
            )
        )
        .scalars()
        .all()
    )
    assert [r.action_type for r in rows] == ["Табель"]
    assert rows[0].description == (
        f"Сформував фінальне зведення за {today_kyiv().strftime('%d.%m.%Y')}"
    )


async def test_run_daily_says_so_when_somebody_else_got_there_first(
    db, client, make_worker, auth_cookie, mixed_day, monkeypatch
):
    """The count said «closed», the claim found nothing: the 17:40 job or a
    second press took the day in between. A 200 would tell this person their
    press made the file, and the journal would name the wrong author."""
    director = await make_worker("super_admin", full_name="Запізнілий Директор")

    async def fake_export(target_date, is_catchup=False, force_upload=False, triggered_by=None):
        return False

    monkeypatch.setattr(export_job, "execute_export_for_date", fake_export)
    response = await client.post(
        "/api/v1/director/export/run-daily",
        headers=auth_cookie(director),
        json={"target_date": today_kyiv().isoformat()},
    )
    assert response.status_code == 409, response.text
    assert "щойно звів хтось інший" in response.json()["detail"]
    rows = (
        (
            await db.execute(
                select(AdminActionLog).where(AdminActionLog.admin_name == "Запізнілий Директор")
            )
        )
        .scalars()
        .all()
    )
    assert rows == [], "a press that exported nothing must not be journaled as the merge"
