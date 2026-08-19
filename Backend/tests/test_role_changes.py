"""
Real system-role changes and the sessions they kill (Phase 7).

Before this endpoint existed, NOTHING ever wrote workers.system_role: a
"demoted" director kept director access because their row never changed, and
the frontend trusted a stale localStorage role on top of that. The rules
pinned here: MANAGE_SYSTEM only; below the top tier you assign roles STRICTLY
below your own and only to people strictly below you, while a director or
«Керівник» reaches their own tier too — they are level with each other, so one
director may demote another and hand out «Директор» itself; never to yourself,
in either case; management promotion requires Telegram (the second factor); and
every change bumps token_version, so the victim's live cookie answers 401 — not
403 — on its next request.

The per-person Control Panel grant («елітний бригадир») is tested here too: it
is not a role, but it hands out access, and it is subject to the same ladder.
"""

import pytest
from fastapi import HTTPException
from sqlalchemy.future import select

from database.models import AdminActionLog
from services.admin_service import set_worker_elite, update_worker_role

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


async def test_below_the_top_tier_nobody_mints_an_equal_role(db, make_worker):
    """
    The strictly-below rule as it still stands for everyone under a director.

    Called on the service directly, not over HTTP: no role short of director
    carries MANAGE_SYSTEM today, so a shift supervisor is stopped by the route
    guard long before this line and the rule would go untested. It is what
    keeps a middle role from minting its own peers the day one of them is
    granted the right to touch roles at all.
    """
    supervisor = await make_worker("shift_supervisor")
    target = await make_worker("worker", tg_chat_id="1000010")

    with pytest.raises(HTTPException) as exc:
        await update_worker_role(db, target.id, "shift_supervisor", supervisor)
    assert exc.value.status_code == 403
    assert "рівну вашій або вищу" in exc.value.detail


async def test_a_director_demotes_another_director(client, db, make_worker, auth_cookie):
    """
    The complaint this batch answers: with a strictly-below ladder at the top,
    a plant with two directors had nobody able to correct either of them.
    """
    director = await make_worker("director")
    peer = await make_worker("director")

    resp = await _change_role(client, auth_cookie(director), peer.id, "worker")
    assert resp.status_code == 200, resp.text

    await db.refresh(peer)
    assert peer.system_role == "worker"
    assert peer.token_version == 1, "демотований директор не має доїжджати на старій сесії"


async def test_a_director_demotes_a_kerivnyk(client, db, make_worker, auth_cookie):
    """«Керівник» is level with «Директор», not above it — owner decision."""
    director = await make_worker("director")
    boss = await make_worker("super_admin")

    resp = await _change_role(client, auth_cookie(director), boss.id, "worker")
    assert resp.status_code == 200, resp.text

    await db.refresh(boss)
    assert boss.system_role == "worker"


@pytest.mark.parametrize("role", ["director", "super_admin"])
async def test_a_director_hands_out_the_top_tier(client, db, make_worker, auth_cookie, role):
    """Up to their own rank, inclusive — «Директор» and «Керівник» both."""
    director = await make_worker("director")
    target = await make_worker("worker", tg_chat_id="1000011")

    resp = await _change_role(client, auth_cookie(director), target.id, role)
    assert resp.status_code == 200, resp.text

    await db.refresh(target)
    assert target.system_role == role


async def test_nobody_lowers_their_own_role(client, make_worker, auth_cookie):
    """Downward is the direction that can leave the plant with no one in charge."""
    director = await make_worker("director")

    resp = await _change_role(client, auth_cookie(director), director.id, "worker")
    assert resp.status_code == 403, resp.text
    assert "Власну роль" in resp.json()["detail"]


async def test_a_middle_role_gets_no_sideways_move_of_its_own(db, make_worker):
    """The sideways allowance below is for full authority and no one else.

    On the service directly, for the same reason as the strictly-below test
    above: no role short of director carries MANAGE_SYSTEM today, so the route
    guard would stop a supervisor long before this line. It is what keeps a
    middle role from re-badging itself the day one of them is allowed near
    roles at all.
    """
    supervisor = await make_worker("shift_supervisor")

    with pytest.raises(HTTPException) as exc:
        await update_worker_role(db, supervisor.id, "shift_supervisor", supervisor)
    assert exc.value.status_code == 403
    assert "Власну роль" in exc.value.detail


@pytest.mark.parametrize(
    ("mine", "theirs"), [("super_admin", "director"), ("director", "super_admin")]
)
async def test_the_top_tier_moves_sideways_on_its_own(
    client, db, make_worker, auth_cookie, mine, theirs
):
    """«Директор» and «Керівник» share rank 6, so the swap gains nothing.

    Refusing it outright left the plant's only «Керівник» unable to become
    «Директор» — there was nobody senior enough to do it for him, because
    nobody is (owner report, 19.08.2026).
    """
    boss = await make_worker(mine)

    resp = await _change_role(client, auth_cookie(boss), boss.id, theirs)
    assert resp.status_code == 200, resp.text

    await db.refresh(boss)
    assert boss.system_role == theirs
    # The cookie in his browser still carries the old version, so the move
    # signs him out — the same revocation every other role change performs.
    assert boss.token_version == 1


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


async def test_a_director_grants_the_control_panel_to_a_foreman(
    client, db, make_worker, auth_cookie
):
    director = await make_worker("director")
    foreman = await make_worker("sub_admin")

    resp = await client.put(
        f"/api/v1/admin/worker/{foreman.id}/elite",
        json={"is_elite": True},
        headers=auth_cookie(director),
    )
    assert resp.status_code == 200, resp.text

    await db.refresh(foreman)
    assert foreman.is_elite is True


async def test_the_elite_switch_obeys_the_same_ladder(db, make_worker):
    """
    Granting the panel is a write to another person's access, and it was the
    one such write that skipped _assert_can_manage.

    Called on the service directly, like the strictly-below test above: only the
    top tier carries MANAGE_SYSTEM today, so the route guard stops a foreman long
    before the ladder runs, and the rule would go untested. It stops being
    theoretical the moment a role holding MANAGE_SYSTEM can exist further down —
    handing a peer the control panel is exactly the sideways promotion the ladder
    exists to refuse.
    """
    foreman = await make_worker("sub_admin")
    peer = await make_worker("sub_admin")

    with pytest.raises(HTTPException) as exc:
        await set_worker_elite(db, peer.id, True, foreman)
    assert exc.value.status_code == 403
    assert "рівного або вищого" in exc.value.detail

    await db.refresh(peer)
    assert not peer.is_elite
