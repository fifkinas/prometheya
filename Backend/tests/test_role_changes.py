"""
Real system-role changes and the sessions they kill (Phase 7).

Before this endpoint existed, NOTHING ever wrote workers.system_role: a
"demoted" director kept director access because their row never changed, and
the frontend trusted a stale localStorage role on top of that. The rules
pinned here: MANAGE_SYSTEM only; you assign roles STRICTLY below your own,
only to people strictly below you, never to yourself; management promotion
requires Telegram (the second factor); and every change bumps token_version,
so the victim's live cookie answers 401 — not 403 — on its next request.
"""

import pytest
from sqlalchemy.future import select

from database.models import AdminActionLog

pytestmark = [pytest.mark.asyncio, pytest.mark.db]


async def _change_role(client, actor_cookie, worker_id: int, role: str):
    return await client.put(
        f"/api/v1/admin/worker/{worker_id}/role",
        json={"system_role": role},
        headers=actor_cookie,
    )


async def test_director_demotes_a_foreman_and_it_is_audited(client, db, make_worker, auth_cookie):
    director = await make_worker("director")
    victim = await make_worker("sub_admin")

    resp = await _change_role(client, auth_cookie(director), victim.id, "worker")
    assert resp.status_code == 200, resp.text

    await db.refresh(victim)
    assert victim.system_role == "worker"
    assert victim.token_version == 1, "зміна ролі має вбити стару сесію"

    logs = (
        (await db.execute(select(AdminActionLog).where(AdminActionLog.action_type == "Ролі")))
        .scalars()
        .all()
    )
    assert any(victim.full_name in log.description for log in logs)


async def test_the_victims_old_cookie_dies_with_the_old_role(client, make_worker, auth_cookie):
    """
    The end-to-end demoted-director bug: the old cookie must answer 401
    (session gone), not 403 (role too small) — the browser then falls back to
    login instead of silently keeping whatever the cookie still claims.
    """
    director = await make_worker("director")
    victim = await make_worker("sub_admin")
    victim_cookie = auth_cookie(victim)

    before = await client.get("/api/v1/foreman/workers", headers=victim_cookie)
    assert before.status_code == 200, "до зміни ролі сесія мала працювати"

    resp = await _change_role(client, auth_cookie(director), victim.id, "worker")
    assert resp.status_code == 200, resp.text

    after = await client.get("/api/v1/foreman/workers", headers=victim_cookie)
    assert after.status_code == 401, "стара сесія пережила зміну ролі"


async def test_a_foreman_cannot_change_roles(client, make_worker, auth_cookie):
    foreman = await make_worker("sub_admin")
    target = await make_worker("worker", tg_chat_id="1000000")

    resp = await _change_role(client, auth_cookie(foreman), target.id, "sub_admin")
    assert resp.status_code == 403, resp.text


async def test_nobody_mints_an_equal_or_higher_role(client, make_worker, auth_cookie):
    """A director may not create another director — strictly below only."""
    director = await make_worker("director")
    target = await make_worker("sub_admin")

    for role in ("director", "super_admin"):
        resp = await _change_role(client, auth_cookie(director), target.id, role)
        assert resp.status_code == 403, f"{role}: {resp.text}"
        assert "рівну вашій або вищу" in resp.json()["detail"]


async def test_a_superiors_role_cannot_be_touched(client, make_worker, auth_cookie):
    """The target must also be strictly below the actor, not only the new role."""
    director = await make_worker("director")
    boss = await make_worker("super_admin")

    resp = await _change_role(client, auth_cookie(director), boss.id, "worker")
    assert resp.status_code == 403, resp.text


async def test_own_role_is_off_limits(client, make_worker, auth_cookie):
    director = await make_worker("director")

    resp = await _change_role(client, auth_cookie(director), director.id, "worker")
    assert resp.status_code == 403, resp.text
    assert "власну роль" in resp.json()["detail"]


async def test_promotion_into_management_requires_telegram(client, make_worker, auth_cookie):
    """tg_chat_id is the second factor — without it the new manager could
    never sign in, and get_current_user would 403 every request anyway."""
    director = await make_worker("director")
    target = await make_worker("worker")
    assert target.tg_chat_id is None

    resp = await _change_role(client, auth_cookie(director), target.id, "sub_admin")
    assert resp.status_code == 409, resp.text
    assert "Telegram" in resp.json()["detail"]


async def test_promotion_to_senior_requires_telegram(client, make_worker, auth_cookie):
    """
    Seniors sign in with password + Telegram like management (PASSWORD_2FA_ROLES),
    so the same second-factor guard applies to their promotion: without a linked
    account the new senior could never complete a login.
    """
    director = await make_worker("director")
    target = await make_worker("worker")
    assert target.tg_chat_id is None

    resp = await _change_role(client, auth_cookie(director), target.id, "senior")
    assert resp.status_code == 409, resp.text
    assert "Telegram" in resp.json()["detail"]


async def test_a_worker_becomes_a_senior_once_telegram_is_linked(
    client, db, make_worker, auth_cookie
):
    director = await make_worker("director")
    target = await make_worker("worker", tg_chat_id="1000001")

    resp = await _change_role(client, auth_cookie(director), target.id, "senior")
    assert resp.status_code == 200, resp.text

    await db.refresh(target)
    assert target.system_role == "senior"


async def test_assigning_the_same_role_is_a_quiet_no_op(client, db, make_worker, auth_cookie):
    """No version bump — re-saving the dossier must not log anyone out."""
    director = await make_worker("director")
    target = await make_worker("sub_admin")

    resp = await _change_role(client, auth_cookie(director), target.id, "sub_admin")
    assert resp.status_code == 200, resp.text

    await db.refresh(target)
    assert target.token_version == 0


async def test_an_unknown_role_is_a_validation_error(client, make_worker, auth_cookie):
    director = await make_worker("director")
    target = await make_worker("worker", tg_chat_id="1000000")

    resp = await _change_role(client, auth_cookie(director), target.id, "космонавт")
    assert resp.status_code == 422, resp.text


async def test_a_missing_worker_is_404(client, make_worker, auth_cookie):
    director = await make_worker("director")

    resp = await _change_role(client, auth_cookie(director), 999_999_999, "worker")
    assert resp.status_code == 404, resp.text
