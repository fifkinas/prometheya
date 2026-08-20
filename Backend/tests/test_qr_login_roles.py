"""
The QR path must never mint a management session.

A worker's whole credential is «scan the tablet's QR, then type your phone
number». That is deliberately cheap — the tablet is bolted to a wall inside
the plant. Two holes let the same cheap credential produce a DIRECTOR session:

- login accepted any phone/email, including a manager's, and the router then
  minted the cookie with session_expire_minutes(worker.system_role) — 30 days,
  exempt from the LAN check, revoked by nothing;
- registration «smart merge» keyed on a case-insensitive full-name match plus
  «no contacts stored» and never looked at system_role, so registering under a
  manager's name took over their row.

Neither needed anything secret: management names and numbers are in the
workers export and the leaderboard is public.

The second hole is now closed by removal — there is no self-registration from a
phone at all — so what is left to hold is the login half, plus the fact that the
registration door stays shut.
"""

import uuid

import pytest
from fastapi import HTTPException

from core.security import PASSWORD_2FA_ROLES
from services import auth_service
from services.auth_service import process_login

pytestmark = [pytest.mark.asyncio, pytest.mark.db]


@pytest.mark.parametrize("role", sorted(PASSWORD_2FA_ROLES))
async def test_a_management_phone_is_refused_at_the_qr_login(db, make_worker, role):
    boss = await make_worker(role, phone=f"05011{uuid.uuid4().int % 100000:05d}")

    with pytest.raises(HTTPException) as refused:
        await process_login(boss.phone, db)

    assert refused.value.status_code == 403
    assert "керівництва" in refused.value.detail


async def test_a_worker_still_logs_in_with_their_phone(db, make_worker):
    worker = await make_worker("worker", phone=f"05022{uuid.uuid4().int % 100000:05d}")

    assert (await process_login(worker.phone, db)).id == worker.id


async def test_the_service_has_no_registration_entry_point_left():
    """
    Guards the removal itself, not a behaviour.

    A reinstated `process_registration` would be a route away from
    admin_service.create_worker_manually — where the payroll number is assigned
    and REGISTER_WORKERS decides who may hand out an account — and back to the
    name-matching merge that could be aimed at somebody else's row.
    """
    assert not hasattr(auth_service, "process_registration")
