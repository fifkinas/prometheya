"""
«Здати за бригадира» — submitting somebody else's shift from the control panel.

A tablet dies mid-shift, or a foreman goes home with the day entered and
unsent, and the 17:40 export does not wait. Management can hand the shift in
for him, and that is deliberately NOT the same action as a foreman submitting
his own day: it writes into another person's timesheet, which feeds payroll.

So the two things this file pins are the ones that make the shortcut
accountable rather than convenient — the journal names who submitted for whom,
and the foreman is told in Telegram that his day went in without him.
"""

import pytest
from sqlalchemy import select

from database.models import AdminActionLog, Shift

pytestmark = pytest.mark.db


async def _journal(db) -> list[str]:
    res = await db.execute(select(AdminActionLog.description))
    return [row[0] for row in res.all()]


async def test_supervisor_submits_a_foremans_draft(
    client, db, make_worker, make_shift, auth_cookie
):
    foreman = await make_worker(role="sub_admin", full_name="Погорєлов Іван")
    boss = await make_worker(role="super_admin")
    shift = await make_shift(foreman)

    resp = await client.post(
        f"/api/v1/foreman/shift/{shift.id}/close",
        headers=auth_cookie(boss),
    )
    assert resp.status_code == 200, resp.text

    res = await db.execute(select(Shift).where(Shift.id == shift.id))
    closed = res.scalar_one()
    assert closed.status == "closed"
    assert closed.submitted_at is not None


async def test_the_journal_names_who_submitted_for_whom(
    client, db, make_worker, make_shift, auth_cookie
):
    foreman = await make_worker(role="sub_admin", full_name="Погорєлов Іван")
    boss = await make_worker(role="super_admin", full_name="Свобода Олег")
    shift = await make_shift(foreman)

    await client.post(f"/api/v1/foreman/shift/{shift.id}/close", headers=auth_cookie(boss))

    entries = [d for d in await _journal(db) if "за бригадира" in d]
    assert len(entries) == 1, "здача за бригадира не потрапила в журнал"
    assert "Погорєлов Іван" in entries[0]

    res = await db.execute(
        select(AdminActionLog.admin_name).where(AdminActionLog.description == entries[0])
    )
    assert res.scalar_one() == "Свобода Олег"


async def test_a_foreman_submitting_his_own_shift_writes_no_journal_line(
    client, db, make_worker, make_shift, auth_cookie
):
    """The ordinary path is not an override and must not read as one."""
    foreman = await make_worker(role="sub_admin")
    shift = await make_shift(foreman)

    resp = await client.post(
        f"/api/v1/foreman/shift/{shift.id}/close",
        headers=auth_cookie(foreman),
    )
    assert resp.status_code == 200

    assert [d for d in await _journal(db) if "за бригадира" in d] == []


async def test_the_foreman_is_told_his_day_went_in_without_him(
    client, db, make_worker, make_shift, auth_cookie, monkeypatch
):
    sent: list[tuple] = []

    import services.telegram_service as tg

    async def capture(chat_id, text, *args, **kwargs):
        sent.append((chat_id, text))
        return True

    monkeypatch.setattr(tg, "send_message", capture)

    foreman = await make_worker(role="sub_admin", full_name="Погорєлов Іван")
    boss = await make_worker(role="super_admin", full_name="Свобода Олег")
    shift = await make_shift(foreman)

    await client.post(f"/api/v1/foreman/shift/{shift.id}/close", headers=auth_cookie(boss))

    to_foreman = [text for chat_id, text in sent if chat_id == foreman.tg_chat_id]
    assert to_foreman, "бригадир не дізнався, що його зміну здали"
    assert "Свобода Олег" in to_foreman[0]
    assert "Відкликати звіти" in to_foreman[0]


async def test_a_foreman_hears_nothing_about_his_own_submission(
    client, make_worker, make_shift, auth_cookie, monkeypatch
):
    """Otherwise every ordinary handover pings the person who just pressed the button."""
    sent: list[tuple] = []

    import services.telegram_service as tg

    async def capture(chat_id, text, *args, **kwargs):
        sent.append((chat_id, text))
        return True

    monkeypatch.setattr(tg, "send_message", capture)

    foreman = await make_worker(role="sub_admin")
    shift = await make_shift(foreman)

    await client.post(f"/api/v1/foreman/shift/{shift.id}/close", headers=auth_cookie(foreman))

    assert [t for c, t in sent if c == foreman.tg_chat_id and "ВАШУ ЗМІНУ ЗДАНО" in t] == []
