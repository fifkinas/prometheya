"""Nobody excluded from self-marking edits their own hours or pay (M2-21a, F7).

«HR never marks herself» (the owner, 28.08 and 16.10.2026) held at the self-mark
and nowhere else: the same person could rewrite and lock her own day through the
dossier's override, reset it, settle it to herself at a typed rate and set her
own personal rate. Six routes and their one sibling; everybody else's card, and
a director's own, stay as they were.
"""

from datetime import timedelta

import pytest

from core.timeutils import now_kyiv, today_kyiv
from database.models import Attendance, Payout, Shift
from services.self_attendance import OWN_HOURS_REFUSAL

pytestmark = pytest.mark.db

DIRECTOR_API = "/api/v1/director"
ADMIN_API = "/api/v1/admin"


@pytest.fixture(params=["bundle", "post"])
async def hr(request, make_worker):
    """HR by the builtin bundle, and by the post on any bundle (16.10.2026)."""
    if request.param == "bundle":
        return await make_worker("hr", full_name="Кадри Ганна")
    return await make_worker("super_admin", full_name="Кадри Ганна", specialization="hr_manager")


async def _a_mark(db, worker, foreman) -> Attendance:
    shift = Shift(date=today_kyiv(), foreman_id=foreman.id, status="draft")
    db.add(shift)
    await db.flush()
    mark = Attendance(shift_id=shift.id, worker_id=worker.id, is_present=True, hours=8, minutes=0)
    db.add(mark)
    await db.flush()
    return mark


def _refused(resp) -> None:
    assert resp.status_code == 403, resp.text
    assert resp.json()["detail"] == OWN_HOURS_REFUSAL


def _day_body(worker_id: int) -> dict:
    return {
        "worker_id": worker_id,
        "target_date": today_kyiv().isoformat(),
        "is_present": True,
        "hours": 24,
    }


async def test_her_own_day_is_not_overwritten(client, hr, auth_cookie):
    resp = await client.put(
        f"{DIRECTOR_API}/attendance/override-day",
        json=_day_body(hr.id),
        headers=auth_cookie(hr),
    )
    _refused(resp)


async def test_her_own_mark_is_not_overwritten(client, db, hr, make_worker, auth_cookie):
    foreman = await make_worker("sub_admin")
    mark = await _a_mark(db, hr, foreman)
    await db.commit()
    resp = await client.put(
        f"{DIRECTOR_API}/attendance/{mark.id}/override",
        json={"is_present": True, "hours": 24},
        headers=auth_cookie(hr),
    )
    _refused(resp)


async def test_her_own_day_is_not_reset(client, hr, auth_cookie):
    resp = await client.post(
        f"{DIRECTOR_API}/attendance/reset",
        json={"worker_id": hr.id, "target_date": today_kyiv().isoformat()},
        headers=auth_cookie(hr),
    )
    _refused(resp)


async def test_she_does_not_pay_herself(client, hr, auth_cookie):
    resp = await client.post(
        f"{DIRECTOR_API}/payments/worker/{hr.id}",
        json={"work_dates": [today_kyiv().isoformat()], "rate_override": "1000.00"},
        headers=auth_cookie(hr),
    )
    _refused(resp)


async def test_she_does_not_void_her_own_receipt(client, db, hr, make_worker, auth_cookie):
    payer = await make_worker("super_admin")
    payout = Payout(
        worker_id=hr.id,
        worker_name=hr.full_name,
        paid_by_id=payer.id,
        paid_by_name=payer.full_name,
        total_amount=100,
        paid_at=now_kyiv(),
    )
    db.add(payout)
    await db.commit()
    resp = await client.delete(
        f"{DIRECTOR_API}/payments/payout/{payout.id}", headers=auth_cookie(hr)
    )
    _refused(resp)
    await db.refresh(payout)
    assert payout.voided_at is None


async def test_she_does_not_set_her_own_rate(client, hr, auth_cookie):
    tomorrow = today_kyiv() + timedelta(days=1)
    resp = await client.post(
        f"{ADMIN_API}/worker/{hr.id}/pay-rate",
        json={"amount": "999.00", "valid_from": tomorrow.isoformat()},
        headers=auth_cookie(hr),
    )
    _refused(resp)


async def test_she_does_not_withdraw_her_own_rate(client, hr, auth_cookie):
    """The sibling of `set_personal`: taking a low entry away is a raise too."""
    tomorrow = today_kyiv() + timedelta(days=1)
    resp = await client.delete(
        f"{ADMIN_API}/worker/{hr.id}/pay-rate/{tomorrow.isoformat()}",
        headers=auth_cookie(hr),
    )
    _refused(resp)


# --------------------------------------------------------------------------
# Everybody else's card, and whoever is not excluded
# --------------------------------------------------------------------------


async def test_she_keeps_the_calendar_for_everybody_else(client, make_worker, auth_cookie):
    hr = await make_worker("hr")
    colleague = await make_worker("worker")
    resp = await client.put(
        f"{DIRECTOR_API}/attendance/override-day",
        json=_day_body(colleague.id) | {"hours": 8},
        headers=auth_cookie(hr),
    )
    assert resp.status_code == 200, resp.text


async def test_a_director_still_corrects_his_own_day(client, make_worker, auth_cookie):
    """A director marks himself, so the rule does not reach him (28.08.2026)."""
    director = await make_worker("super_admin")
    resp = await client.put(
        f"{DIRECTOR_API}/attendance/override-day",
        json=_day_body(director.id) | {"hours": 8},
        headers=auth_cookie(director),
    )
    assert resp.status_code == 200, resp.text


async def test_the_payments_panel_is_told_whose_card_is_locked(client, make_worker, auth_cookie):
    """The panel opens from three screens: one answer, or the three would drift."""
    hr = await make_worker("hr")
    colleague = await make_worker("worker")
    director = await make_worker("super_admin")
    month = today_kyiv().isoformat()

    async def flag(reader, subject) -> bool:
        resp = await client.get(
            f"{DIRECTOR_API}/payments/worker/{subject.id}",
            params={"month": month},
            headers=auth_cookie(reader),
        )
        assert resp.status_code == 200, resp.text
        return resp.json()["data"]["worker"]["own_hours_locked"]

    assert await flag(hr, hr) is True
    assert await flag(hr, colleague) is False
    assert await flag(director, director) is False
