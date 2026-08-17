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
  manager's name took over their row — password_hash and tg_chat_id survive
  the merge, and the rewritten unique_code broke the real person's session.

Neither needed anything secret: management names and numbers are in the
workers export and the leaderboard is public.
"""

import uuid

import pytest
from fastapi import HTTPException

from core.schemas import WorkerRegistration
from core.security import PASSWORD_2FA_ROLES
from services.auth_service import process_login, process_registration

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


async def test_registering_under_a_managers_name_does_not_take_over_the_account(db, make_worker):
    name = f"Директор Тезка {uuid.uuid4().hex[:6]}"
    boss = await make_worker("director", full_name=name, phone=None, email=None)
    original_code, original_chat = boss.unique_code, boss.tg_chat_id

    with pytest.raises(HTTPException) as refused:
        await process_registration(
            WorkerRegistration(
                session_id="",
                full_name=name.lower(),  # the match was case-insensitive
                email=f"{uuid.uuid4().hex[:8]}@example.com",
                phone=f"05033{uuid.uuid4().int % 100000:05d}",
                role="solderer",
            ),
            db,
        )

    assert refused.value.status_code == 400
    await db.refresh(boss)
    assert boss.unique_code == original_code, "the payroll number must not be rewritten"
    assert boss.tg_chat_id == original_chat, "the second factor must stay where it was"


async def test_a_foremans_draft_worker_still_merges(db, make_worker):
    # The feature this protects: a foreman types a name into the dashboard,
    # the person later registers from their own phone and the rows join.
    name = f"Робітник Чернетка {uuid.uuid4().hex[:6]}"
    draft = await make_worker("worker", full_name=name, phone=None, email=None)

    merged = await process_registration(
        WorkerRegistration(
            session_id="",
            full_name=name,
            email=f"{uuid.uuid4().hex[:8]}@example.com",
            phone=f"05044{uuid.uuid4().int % 100000:05d}",
            role="solderer",
        ),
        db,
    )

    assert merged.id == draft.id


async def test_registration_refuses_a_management_specialization(db):
    # specialization == 'shift_supervisor' is read as management elsewhere
    # (director_service), and this was the one writer taking it as free text.
    with pytest.raises(Exception) as refused:
        await process_registration(
            WorkerRegistration(
                session_id="",
                full_name=f"Самозванець {uuid.uuid4().hex[:6]}",
                email=f"{uuid.uuid4().hex[:8]}@example.com",
                phone=f"05055{uuid.uuid4().int % 100000:05d}",
                role="shift_supervisor",
            ),
            db,
        )

    assert "посада" in str(refused.value).lower() or "Невідома посада" in str(refused.value)
