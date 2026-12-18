"""
Real system-role changes and the sessions they kill (Phase 7).

Before this endpoint existed, NOTHING ever wrote workers.system_role: a
"demoted" director kept director access because their row never changed, and
the frontend trusted a stale localStorage role on top of that. The rules
pinned here: MANAGE_SYSTEM only; below the top tier you assign roles STRICTLY
below your own and only to people strictly below you, while full authority
reaches its own tier too — so one «Директор» may demote another and hand out
«Директор» itself; never to yourself, in either case; and a change that takes
something away bumps token_version, so the victim's live cookie answers 401 —
not 403 — on its next request. Since «Х-4» (08.10.2026) a change that only adds
bumps nothing: the person's phone stays signed in, and a password post they
have no password for holds them on the promotion screen
(tests/test_promotion_pending.py).

Telegram used to be a precondition of the promotion itself and is not any
more; the second factor moved to the door instead of the appointment. The
notice the person reads on their way back in lives here too. The password does
not: since 28.08.2026 a promotion deliberately leaves the account without one
and the person invents their own at the login screen, which is
tests/test_first_password.py — what is pinned here is that the promotion leaves
it that way and that both doors still refuse the account until it is repaired.

The per-person Control Panel grant is tested here too: since D1 it is one
checkbox of the rights overlay rather than the is_elite switch, but it still
hands out access and is still subject to the same ladder. The full overlay
semantics live in tests/test_worker_permissions.py; what stays here is the
pair the elite switch used to pin — the grant lands, and the ladder holds.
"""

import contextlib
from datetime import timedelta

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import delete
from sqlalchemy.future import select

from core.passwords import hash_secret
from core.permissions import Permission
from core.redis_client import redis_client
from core.role_registry import refresh_roles
from core.security import create_session_token
from core.sessions import open_session
from database.models import AdminActionLog, Role, RolePermission, Worker
from services.admin_authority import PLAIN_POST_REFUSAL
from services.admin_rights import set_worker_permission
from services.admin_service import update_worker_role
from services.role_service import PROGRAMMER_RANK_REFUSAL

pytestmark = [pytest.mark.asyncio, pytest.mark.db]


@pytest_asyncio.fixture(autouse=True)
async def fresh_redis_connections():
    """
    Each test runs in its own event loop, but the module-level redis client
    pools connections bound to whichever loop used them first. Reusing one
    across loops raises «attached to a different loop». Dropping the pool's
    connections makes every test dial Redis on its own loop. (Same fixture as
    test_auth_deny.py — this file grew a Redis dependency when issuing a
    password started lifting the bot's fifteen-minute lockout.)

    Best-effort, as in test_worker_sessions.py: a connection left by an earlier
    file belongs to a loop that has closed, and dropping it raises «Event loop
    is closed» from inside that dead loop. Every connection reached is still
    marked disconnected and reopened on the live one. The batch «З» tests of
    the public TV route, a few files up, were the first neighbour to leave one.

    The budget reset is the second half of the same problem. Redis is NOT
    rolled back between tests, the password limiter counts 20 per IP per 600 s,
    and every test here arrives from 127.0.0.1 — so the file spends one shared
    budget and the tests at the end got a 429 that belongs to nobody.
    """
    with contextlib.suppress(RuntimeError):
        await redis_client.connection_pool.disconnect()
    async for key in redis_client.scan_iter("rl:worker_password:*"):
        await redis_client.delete(key)
    yield
    with contextlib.suppress(RuntimeError):
        await redis_client.connection_pool.disconnect()


def _cookie_after_the_bump(worker: Worker) -> dict:
    """The cookie the person gets by signing in again after their role moved.

    The `auth_cookie` fixture mints a version-less token, which reads as
    version 0 — right for everything that asserts the OLD session died, wrong
    for anything the person does afterwards.
    """
    return {"Cookie": f"worker_code={create_session_token(worker, timedelta(minutes=30))}"}


async def _proved_cookie_after_the_bump(db, worker: Worker) -> dict:
    """The same sign-in, on a device a table's code proved today («СК-24»).

    A person promoted with no password yet still holds the worker's cookie,
    and its only credential is the plant floor: `get_current_user` asks the
    device for the floor proof before anything else.
    """
    jti = await open_session(db, worker, None, timedelta(minutes=30), proved=True)
    await db.flush()
    token = create_session_token(worker, timedelta(minutes=30), session_id=jti)
    return {"Cookie": f"worker_code={token}"}


async def _change_role(client, actor_cookie, worker_id: int, role: str):
    return await client.put(
        f"/api/v1/admin/worker/{worker_id}/role",
        json={"system_role": role},
        headers=actor_cookie,
    )


async def test_director_demotes_a_foreman_and_it_is_audited(client, db, make_worker, auth_cookie):
    director = await make_worker("super_admin")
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
    director = await make_worker("super_admin")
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
    The strictly-below rule as it still stands for everyone under «Директор».

    Called on the service directly, not over HTTP: no bundle short of full
    authority carries MANAGE_SYSTEM today, so a foreman is stopped by the route
    guard long before this line and the rule would go untested. It is what
    keeps a middle role from minting its own peers the day one of them is
    granted the right to touch roles at all.
    """
    # «Ж-13» (P-239): a bundle that is not plain is the key's to give, so a
    # key-less foreman meets that rule first, and the ladder is now the key
    # holder's: the shift lead may not mint another shift lead.
    foreman = await make_worker("sub_admin")
    supervisor = await make_worker("shift_lead")
    target = await make_worker("worker", tg_chat_id="1000010")

    with pytest.raises(HTTPException) as exc:
        await update_worker_role(db, target.id, "sub_admin", foreman)
    assert exc.value.status_code == 403
    assert exc.value.detail == PLAIN_POST_REFUSAL

    with pytest.raises(HTTPException) as exc:
        await update_worker_role(db, target.id, "shift_lead", supervisor)
    assert exc.value.status_code == 403
    assert "рівну вашій або вищу" in exc.value.detail


async def test_the_top_tier_demotes_its_own(client, db, make_worker, auth_cookie):
    """
    The complaint this batch answers: with a strictly-below ladder at the top,
    a plant with two «Директори» had nobody able to correct either of them.
    """
    director = await make_worker("super_admin")
    peer = await make_worker("super_admin")

    resp = await _change_role(client, auth_cookie(director), peer.id, "worker")
    assert resp.status_code == 200, resp.text

    await db.refresh(peer)
    assert peer.system_role == "worker"
    assert peer.token_version == 1, "демотований директор не має доїжджати на старій сесії"


async def test_a_director_hands_out_the_top_tier(client, db, make_worker, auth_cookie):
    """Up to their own rank, inclusive."""
    director = await make_worker("super_admin")
    target = await make_worker("worker", tg_chat_id="1000011")

    resp = await _change_role(client, auth_cookie(director), target.id, "super_admin")
    assert resp.status_code == 200, resp.text

    await db.refresh(target)
    assert target.system_role == "super_admin"


async def test_nobody_lowers_their_own_role(client, make_worker, auth_cookie):
    """Downward is the direction that can leave the plant with no one in charge."""
    director = await make_worker("super_admin")

    resp = await _change_role(client, auth_cookie(director), director.id, "worker")
    assert resp.status_code == 403, resp.text
    assert "Власну роль" in resp.json()["detail"]


async def test_a_middle_role_gets_no_sideways_move_of_its_own(db, make_worker):
    """The sideways allowance below is for full authority and no one else.

    On the service directly, for the same reason as the strictly-below test
    above: no bundle short of full authority carries MANAGE_SYSTEM today, so
    the route guard would stop a foreman long before this line. It is what
    keeps a middle role from re-badging itself the day one of them is allowed
    near roles at all.
    """
    supervisor = await make_worker("sub_admin")

    with pytest.raises(HTTPException) as exc:
        await update_worker_role(db, supervisor.id, "sub_admin", supervisor)
    assert exc.value.status_code == 403
    assert "Власну роль" in exc.value.detail


async def test_the_top_tier_moves_sideways_on_its_own(
    client, db, make_worker, auth_cookie, peer_bundle
):
    """Two bundles on rank 6 gain nothing from the swap, so it is allowed.

    Refusing it outright left the plant's only full-authority holder unable to
    move to the peer bundle beside him — there was nobody senior enough to do
    it for him, because nobody is (owner report, 19.08.2026). The peer in that
    report was the duplicate bundle e5b2c8a41f36 retired, so the one here is
    created by the fixture: the rule serves the bundles the plant invents now.
    """
    boss = await make_worker("super_admin")

    resp = await _change_role(client, auth_cookie(boss), boss.id, peer_bundle)
    assert resp.status_code == 200, resp.text

    await db.refresh(boss)
    assert boss.system_role == peer_bundle
    # The peer carries the director's rights, so nothing was taken and, since
    # «Х-4», no copy of his cookie dies. A sideways move onto fewer rights still
    # bumps — see the own-cookie tests at the end of this file.
    assert boss.token_version == 0


@pytest.mark.parametrize("role", ["sub_admin", "senior", "hr"])
async def test_promotion_without_telegram_goes_through(client, db, make_worker, auth_cookie, role):
    """
    The wall this batch pulled down.

    Promoting somebody with no `tg_chat_id` used to 409, and the advice in the
    message — link Telegram first — could not be followed: the bot proves who
    you are by asking for a password, and a shop-floor worker has none. The
    plant could not appoint an HR manager at all (owner report, 19.08.2026).

    The second factor did not become optional; it moved. `get_current_user`
    and `process_auth_request` still refuse the account without it, which is
    tested below and is where refusing actually keeps somebody out.
    """
    director = await make_worker("super_admin")
    target = await make_worker("worker")
    assert target.tg_chat_id is None

    resp = await _change_role(client, auth_cookie(director), target.id, role)
    assert resp.status_code == 200, resp.text
    # The half of the promotion the dossier still has to finish: a role that
    # signs in with a password, held by somebody who has never had one.
    assert resp.json()["needs_password"] is True

    await db.refresh(target)
    assert target.system_role == role
    # Whether the session survives is the rights arithmetic of `move_facts`
    # («Х-4») and is pinned in tests/test_promotion_pending.py — here the point
    # is only that the promotion lands at all.


async def test_a_promotion_that_needs_no_password_says_so(client, make_worker, auth_cookie):
    """`needs_password` is about the credential, not about the promotion.

    A manager who already holds a password keeps it — re-issuing one on every
    role change would log people out of accounts that were working fine.
    """
    director = await make_worker("super_admin")
    target = await make_worker("sub_admin", password_hash="$2b$12$" + "x" * 53)

    resp = await _change_role(client, auth_cookie(director), target.id, "senior")
    assert resp.status_code == 200, resp.text
    assert resp.json()["needs_password"] is False


async def test_a_demotion_never_asks_for_a_password(client, make_worker, auth_cookie):
    """Back to the QR code: a worker has no password login to hand one to."""
    director = await make_worker("super_admin")
    target = await make_worker("sub_admin")

    resp = await _change_role(client, auth_cookie(director), target.id, "worker")
    assert resp.status_code == 200, resp.text
    assert resp.json()["needs_password"] is False


# ---------------------------------------------------------------------------
# The notice the person reads on their way back in.
# ---------------------------------------------------------------------------


async def test_the_change_is_stamped_for_the_person_to_read_later(
    client, db, make_worker, auth_cookie
):
    """A toast cannot carry this: the bump on the line above it has already
    killed the session the toast would have been drawn in."""
    director = await make_worker("super_admin")
    target = await make_worker("worker")

    resp = await _change_role(client, auth_cookie(director), target.id, "hr")
    assert resp.status_code == 200, resp.text

    await db.refresh(target)
    assert target.role_notice_from == "worker"
    assert target.role_notice_at is not None


async def test_moving_your_own_role_stamps_nothing(
    client, db, make_worker, auth_cookie, peer_bundle
):
    """You do not need to be told about the thing you just did."""
    boss = await make_worker("super_admin")

    resp = await _change_role(client, auth_cookie(boss), boss.id, peer_bundle)
    assert resp.status_code == 200, resp.text

    await db.refresh(boss)
    assert boss.role_notice_from is None
    assert boss.role_notice_at is None


async def test_the_notice_is_read_once_and_acknowledged(client, db, make_worker, auth_cookie):
    director = await make_worker("super_admin")
    target = await make_worker("worker", tg_chat_id="1000020")
    await _change_role(client, auth_cookie(director), target.id, "hr")

    # Minted AFTER the bump, because the promotion killed every cookie older
    # than it — which is precisely why the notice has to wait in a column.
    await db.refresh(target)
    target_cookie = await _proved_cookie_after_the_bump(db, target)

    resp = await client.get("/api/v1/auth/role-notice", headers=target_cookie)
    assert resp.status_code == 200, resp.text
    notice = resp.json()["notice"]
    assert notice["from"] == "worker"
    assert notice["to"] == "hr"
    assert notice["from_label"] and notice["to_label"]

    ack = await client.post("/api/v1/auth/role-notice/ack", headers=target_cookie)
    assert ack.status_code == 200, ack.text

    again = await client.get("/api/v1/auth/role-notice", headers=target_cookie)
    assert again.json()["notice"] is None


async def test_no_notice_is_the_ordinary_answer(client, make_worker, auth_cookie):
    worker = await make_worker("worker")
    resp = await client.get("/api/v1/auth/role-notice", headers=auth_cookie(worker))
    assert resp.status_code == 200, resp.text
    assert resp.json()["notice"] is None


# ---------------------------------------------------------------------------
# The first password of somebody's management life.
#
# Nothing in the system could write another person's password before August
# 2026: the managers on the plant got theirs typed straight into the database
# by hand. That is why the Telegram precondition above was unfollowable — the
# bot asks for a password before it will link a chat.
#
# The route that filled the gap issued a temporary six-digit code, and it went
# on 28.08.2026: the person chooses their own at the login screen now
# (tests/test_first_password.py), and the two routes that touch somebody else's
# live in tests/test_worker_passwords.py. What stays here is the pair of rules
# a role change owes: that a promotion leaves the account credential-less on
# purpose, and that the two doors still refuse it until it is repaired.
# ---------------------------------------------------------------------------


async def test_a_promotion_leaves_no_credential_behind_it(client, db, make_worker, auth_cookie):
    """Deliberately, and it is the answer `needs_password` is about.

    Nothing in the dossier fills this in any more. The person types their phone
    number at the login screen and invents a password there, which is the whole
    of the repair.
    """
    director = await make_worker("super_admin")
    target = await make_worker("worker", tg_chat_id="1000030")

    resp = await _change_role(client, auth_cookie(director), target.id, "hr")
    assert resp.status_code == 200, resp.text
    assert resp.json()["needs_password"] is True

    await db.refresh(target)
    assert target.password_hash is None
    assert target.pin_code is None
    # A promotion, not a reset — the two look identical in the columns and the
    # login screen owes them different sentences.
    assert target.password_reset_required is False
    # And no forced-change gate: there is no password to force out.
    assert target.must_change_password is False


async def test_a_keepers_promotion_of_a_plant_worker_opens_the_hour_with_a_code(
    client, db, make_worker, auth_cookie
):
    """The credential-less state above used to have no clock on it at all, and
    then it had an hour (d1a8c5f2b703) in which whoever knew the phone number
    could set the password. From «Х-4» (08.10.2026) a plant worker set it on
    his phone or at the tablet, with no hour. Since «СК-54» (P-187.4) there is
    one road: a keeper's promotion opens a fresh hour and answers the code, so
    the number alone still sets nothing.
    """
    director = await make_worker("super_admin")
    target = await make_worker("worker", tg_chat_id="1000038", first_password_open_until=None)

    resp = await _change_role(client, auth_cookie(director), target.id, "hr")
    assert resp.status_code == 200, resp.text

    await db.refresh(target)
    assert target.first_password_open_until is not None
    assert len(resp.json()["first_password"]["code"]) == 6


async def test_a_move_to_a_qr_role_opens_nothing(client, db, make_worker, auth_cookie):
    """«Працівник» signs in by scanning the tablet and has no password door.

    A date on that row would be a promise about a screen the person never
    reaches, and it reads on the card as noise.
    """
    director = await make_worker("super_admin")
    manager = await make_worker("hr", tg_chat_id="1000039")

    resp = await _change_role(client, auth_cookie(director), manager.id, "worker")
    assert resp.status_code == 200, resp.text

    await db.refresh(manager)
    assert manager.first_password_open_until is None


async def test_the_temporary_password_route_no_longer_exists(client, make_worker, auth_cookie):
    """Pinned rather than merely deleted. The shape of the old feature was
    «here is a credential, carry it to somebody», and the owner threw that out
    by name — it must not come back as a convenience."""
    director = await make_worker("super_admin")
    manager = await make_worker("hr", tg_chat_id="1000031")

    resp = await client.post(
        f"/api/v1/admin/worker/{manager.id}/temp-password", headers=auth_cookie(director)
    )
    assert resp.status_code == 404, resp.text


async def test_the_forced_change_gate_still_works_for_the_passwords_that_predate_this(
    client, db, make_worker, auth_cookie
):
    """`must_change_password` outlived the feature that set it.

    Accounts issued a temporary password before 28.08.2026 and not signed into
    since still hold one a second person knows, and those people must still be
    made to replace it. `change_own_pin` is the one exit, and the flag rides
    `check-session`, which every panel reads on mount.
    """
    manager = await make_worker(
        "hr",
        tg_chat_id="1000034",
        pin_code="481902",
        must_change_password=True,
    )

    session = await client.get(
        "/api/v1/foreman/check-session", headers=_cookie_after_the_bump(manager)
    )
    assert session.status_code == 200, session.text
    assert session.json()["must_change_password"] is True

    changed = await client.post(
        "/api/v1/foreman/change-pin",
        json={"current_pin": "481902", "new_pin": "своя-таємниця"},
        headers=_cookie_after_the_bump(manager),
    )
    assert changed.status_code == 200, changed.text

    await db.refresh(manager)
    assert manager.must_change_password is False


# ---------------------------------------------------------------------------
# «Строго заставлять человека зарегать бота, иначе не пускать в акк».
#
# This is the requirement the dropped 409 must not have weakened. It was never
# the promotion that kept somebody out — it is these two, and they still do.
# ---------------------------------------------------------------------------


async def test_a_manager_without_telegram_is_refused_at_every_door(
    client, db, make_worker, auth_cookie
):
    director = await make_worker("super_admin")
    target = await make_worker("worker")
    await _change_role(client, auth_cookie(director), target.id, "hr")
    await db.refresh(target)
    assert target.tg_chat_id is None

    signed_in = await client.get(
        "/api/v1/foreman/workers", headers=await _proved_cookie_after_the_bump(db, target)
    )
    assert signed_in.status_code == 403, signed_in.text
    assert "Telegram" in signed_in.json()["detail"]


async def test_the_login_asks_for_the_password_before_the_bot(client, db, make_worker, auth_cookie):
    """
    Order is the whole of this fix.

    The person was sent to the bot first, and the bot then asked for a
    password they had never been given; three guesses later the account was
    locked for fifteen minutes. Being told there is no password yet, and where
    to go and make one, is a sentence they can act on; the binding screen was
    not.
    """
    director = await make_worker("super_admin")
    target = await make_worker("worker")
    await _change_role(client, auth_cookie(director), target.id, "hr")
    await db.refresh(target)

    resp = await client.post(
        "/api/v1/foreman/request-auth",
        json={"foreman_code": target.unique_code, "pin_code": "0000"},
    )
    assert resp.status_code == 403, resp.text
    detail = resp.json()["detail"]
    assert "Пароля ще немає" in detail
    # The road is named: the keeper's window and code, then the login page.
    assert "номер телефону" in detail
    assert "Telegram" not in detail

    # And the refusal is not a failed guess: nothing was counted against them.
    assert await redis_client.get(f"fails:{target.id}") is None


async def test_telegram_is_still_demanded_once_a_password_exists(
    client, db, make_worker, auth_cookie
):
    """The second factor did not become optional - it moved to the door.

    Since «СК-53» the right password of an unbound account starts no
    confirmation: it answers the bind link, and no cookie comes of it.
    """
    director = await make_worker("super_admin")
    target = await make_worker("worker")
    await _change_role(client, auth_cookie(director), target.id, "hr")
    await db.refresh(target)
    # The state the person leaves /auth/set-first-password in: a password of
    # their own, and a Telegram chat still unbound.
    target.password_hash = hash_secret("своя-таємниця")
    await db.flush()

    resp = await client.post(
        "/api/v1/foreman/request-auth",
        json={"foreman_code": target.unique_code, "pin_code": "своя-таємниця"},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "bind_telegram"
    assert "set-cookie" not in resp.headers


async def test_a_worker_becomes_a_senior_once_telegram_is_linked(
    client, db, make_worker, auth_cookie
):
    director = await make_worker("super_admin")
    target = await make_worker("worker", tg_chat_id="1000001")

    resp = await _change_role(client, auth_cookie(director), target.id, "senior")
    assert resp.status_code == 200, resp.text

    await db.refresh(target)
    assert target.system_role == "senior"


async def test_assigning_the_same_role_is_a_quiet_no_op(client, db, make_worker, auth_cookie):
    """No version bump — re-saving the dossier must not log anyone out."""
    director = await make_worker("super_admin")
    target = await make_worker("sub_admin")

    resp = await _change_role(client, auth_cookie(director), target.id, "sub_admin")
    assert resp.status_code == 200, resp.text

    await db.refresh(target)
    assert target.token_version == 0


async def test_an_unknown_role_is_a_validation_error(client, make_worker, auth_cookie):
    director = await make_worker("super_admin")
    target = await make_worker("worker", tg_chat_id="1000000")

    resp = await _change_role(client, auth_cookie(director), target.id, "космонавт")
    assert resp.status_code == 422, resp.text


async def test_a_missing_worker_is_404(client, make_worker, auth_cookie):
    director = await make_worker("super_admin")

    resp = await _change_role(client, auth_cookie(director), 999_999_999, "worker")
    assert resp.status_code == 404, resp.text


async def test_a_director_grants_the_control_panel_to_a_foreman(
    client, db, make_worker, auth_cookie
):
    director = await make_worker("super_admin")
    foreman = await make_worker("sub_admin")

    resp = await client.put(
        f"/api/v1/admin/worker/{foreman.id}/permissions",
        json={"permission": "access_control_panel", "enabled": True},
        headers=auth_cookie(director),
    )
    assert resp.status_code == 200, resp.text

    await db.refresh(foreman)
    assert "access_control_panel" in (foreman.granted_permissions or [])


async def test_the_panel_checkbox_obeys_the_same_ladder(db, make_worker):
    """
    Granting the panel is a write to another person's access, and the old
    elite switch was the one such write that skipped _assert_can_manage.

    Called on the service directly, like the strictly-below test above: only the
    top tier carries ASSIGN_ROLES today, so the route guard stops a foreman long
    before the ladder runs, and the rule would go untested. It stops being
    theoretical the moment a role holding ASSIGN_ROLES can exist further down —
    handing a peer the control panel is exactly the sideways promotion the ladder
    exists to refuse.
    """
    foreman = await make_worker("sub_admin")
    peer = await make_worker("sub_admin")

    with pytest.raises(HTTPException) as exc:
        await set_worker_permission(db, peer.id, "access_control_panel", True, foreman)
    assert exc.value.status_code == 403
    assert "рівного або вищого" in exc.value.detail

    await db.refresh(peer)
    assert "access_control_panel" not in (peer.granted_permissions or [])


# ---------------------------------------------------------------------------
# Changing your OWN role without being signed out.
#
# The bump is right for everybody else: a cookie's lifetime is fixed when it is
# minted, so a demoted foreman would otherwise carry a 30-day session into a
# role entitled to twelve hours and only from the factory LAN. Against yourself
# it protects nothing — the request arrived signed by a live cookie, and the
# server is the party that changed the role. The owner moved himself between
# two bundles of the same rank and watched every panel empty out (report,
# 19.08.2026), which is what these pin shut.
# ---------------------------------------------------------------------------


def _session_cookie(resp) -> str | None:
    """The replacement `worker_code` the response set, if it set one."""
    return resp.cookies.get("worker_code")


# Where the assertion is «and no cookie came back», the actor signs in with
# `device_cookie` rather than `auth_cookie`: a sid-less cookie is adopted by
# `get_current_user` since 27.08.2026, and the adoption sets a cookie of its
# own, which reads here as the route having minted one.


async def test_moving_your_own_role_hands_back_a_working_cookie(
    client, make_worker, auth_cookie, peer_bundle
):
    boss = await make_worker("super_admin")
    old_cookie = auth_cookie(boss)

    resp = await _change_role(client, old_cookie, boss.id, peer_bundle)
    assert resp.status_code == 200, resp.text
    assert resp.json()["session_refreshed"] is True

    fresh = _session_cookie(resp)
    assert fresh, "зміна власної ролі має повернути нову куку"

    # The peer holds the director's rights, so nothing was taken and the old
    # cookie lives on too (since «Х-4»; the next test is the move that takes).
    kept = await client.get("/api/v1/foreman/workers", headers=old_cookie)
    assert kept.status_code == 200, kept.text

    # And the replacement works without anybody typing a password.
    renewed = await client.get(
        "/api/v1/foreman/workers", headers={"Cookie": f"worker_code={fresh}"}
    )
    assert renewed.status_code == 200, renewed.text


async def test_a_sideways_move_onto_fewer_rights_still_ends_the_old_cookie(
    client, db, make_worker, auth_cookie, peer_bundle
):
    """The revocation is untouched where something goes: a peer at the same
    rank that lacks one right the director holds is a loss, and every cookie
    minted before dies — this device gets its replacement as before."""
    await db.execute(
        delete(RolePermission).where(
            RolePermission.role_code == peer_bundle,
            RolePermission.permission_code == Permission.MANAGE_DEVICES.value,
        )
    )
    await db.flush()
    await refresh_roles(db)
    boss = await make_worker("super_admin")
    old_cookie = auth_cookie(boss)

    resp = await _change_role(client, old_cookie, boss.id, peer_bundle)
    assert resp.status_code == 200, resp.text
    fresh = _session_cookie(resp)
    assert fresh, "зміна власної ролі має повернути нову куку"

    stale = await client.get("/api/v1/foreman/workers", headers=old_cookie)
    assert stale.status_code == 401

    renewed = await client.get(
        "/api/v1/foreman/workers", headers={"Cookie": f"worker_code={fresh}"}
    )
    assert renewed.status_code == 200, renewed.text


async def test_the_replacement_cookie_carries_the_new_roles_lifetime(
    client, make_worker, auth_cookie
):
    """A bundle can drop `long_session` at runtime, and then the cookie has to
    shorten with the rights rather than keep the lifetime of the role left."""
    from core.security import session_expire_minutes

    boss = await make_worker("super_admin")

    resp = await _change_role(client, auth_cookie(boss), boss.id, "super_admin")
    assert resp.status_code == 200, resp.text

    expected = session_expire_minutes("super_admin") * 60
    raw = "; ".join(resp.headers.get_list("set-cookie"))
    assert f"Max-Age={expected}" in raw, raw


async def test_demoting_somebody_else_mints_no_cookie_for_the_actor(
    client, db, make_worker, device_cookie
):
    """The actor's own session is untouched, and the victim's still dies."""
    director = await make_worker("super_admin")
    victim = await make_worker("sub_admin")

    resp = await _change_role(client, await device_cookie(director), victim.id, "worker")
    assert resp.status_code == 200, resp.text
    assert resp.json()["session_refreshed"] is False
    assert _session_cookie(resp) is None

    await db.refresh(victim)
    assert victim.token_version == 1


async def test_a_bundle_edit_that_reaches_the_actor_hands_back_a_cookie(
    client, make_worker, auth_cookie
):
    """The second revocation path, now that it can reach the actor.

    A bundle at your own rank used to be off limits, so nobody could edit the
    bundle they were wearing and the bump could never land on them. Since
    21.08.2026 full authority edits its own step — the owner could not tick a
    box on the bundle he was wearing — so the bump does land, and the answer
    has to carry a replacement cookie or the director watches every panel
    empty out.

    The two rights left standing are the floor «Директор» may not drop below,
    which is why the list reads this short: everything else about the bundle
    can go, and the break-glass account still opens the panel that puts it
    back.
    """
    director = await make_worker("super_admin")

    resp = await client.put(
        "/api/v1/admin/roles/super_admin",
        json={"permissions": ["print_labels", "manage_system", "access_control_panel"]},
        headers=auth_cookie(director),
    )

    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["session_refreshed"] is True
    assert _session_cookie(resp) is not None


async def test_the_view_as_key_is_refused_on_a_bundle_below_the_top(
    client, make_worker, auth_cookie
):
    """«К-N15b», owner 12.09.2026. Ticking a maintenance key onto «Бригадир»
    would put a screen in front of somebody whose own bundle refuses it."""
    director = await make_worker("super_admin")

    resp = await client.put(
        "/api/v1/admin/roles/sub_admin",
        json={"permissions": ["print_labels", "view_as_other"]},
        headers=auth_cookie(director),
    )

    assert resp.status_code == 403, resp.text
    assert "ключ обслуговування" in resp.json()["detail"]


async def test_a_bundle_holding_the_key_may_not_be_walked_down_the_ladder(
    client, make_worker, auth_cookie
):
    """The other direction of the same question, which is why the guard reads
    the rank and the rights together instead of watching the checkbox. Rank 5
    holds the keys since «Х-2» (07.10.2026), so the walk that is refused is the
    one to 4."""
    director = await make_worker("super_admin")

    resp = await client.put(
        "/api/v1/admin/roles/programmer",
        json={"rank": 4},
        headers=auth_cookie(director),
    )

    assert resp.status_code == 403, resp.text
    assert "ключ обслуговування" in resp.json()["detail"]


async def test_a_director_does_not_walk_the_programmer_bundle_down(
    client, db, make_worker, auth_cookie
):
    """M2-21a, F17: rank 5 may hold the keys, so the only refusal used to be the walk to 4.

    At 5 `can_manage(director, programmer)` answers yes before the «Х-3» rule is
    asked: he resets, archives and edits the programmers, and walks it back.
    """
    director = await make_worker("super_admin")

    resp = await client.put(
        "/api/v1/admin/roles/programmer",
        json={"rank": 5},
        headers=auth_cookie(director),
    )

    assert resp.status_code == 403, resp.text
    assert resp.json()["detail"] == PROGRAMMER_RANK_REFUSAL
    row = (await db.execute(select(Role).where(Role.code == "programmer"))).scalar_one()
    assert row.rank == 6


async def test_a_programmer_moves_his_own_bundles_rank(client, db, make_worker, auth_cookie):
    programmer = await make_worker("programmer", tg_chat_id="7170301")

    resp = await client.put(
        "/api/v1/admin/roles/programmer",
        json={"rank": 5},
        headers=auth_cookie(programmer),
    )

    assert resp.status_code == 200, resp.text


async def test_the_director_may_untick_the_view_as_key(client, db, make_worker, auth_cookie):
    """«Отключить можно в настройках» is this checkbox and no other switch.

    A one-way door per bundle: the row that unticks it can no longer tick it
    back, because the panel greys out a right the viewer does not hold. The
    other holder puts it back.
    """
    director = await make_worker("super_admin")

    resp = await client.put(
        "/api/v1/admin/roles/programmer",
        json={"permissions": ["print_labels", "manage_system", "access_control_panel"]},
        headers=auth_cookie(director),
    )

    assert resp.status_code == 200, resp.text
    rows = await db.execute(
        select(RolePermission).where(
            RolePermission.role_code == "programmer",
            RolePermission.permission_code == "view_as_other",
        )
    )
    assert rows.scalars().all() == []


async def test_a_rename_touches_nobodys_session(client, make_worker, device_cookie):
    # Only a revocation bumps the counter. A bundle that merely changed its
    # name has taken nothing from anyone, so nobody is logged out and no
    # replacement cookie is owed -- not even the actor, who is wearing the
    # bundle being renamed and would be the first to notice.
    director = await make_worker("super_admin")

    resp = await client.put(
        "/api/v1/admin/roles/super_admin",
        json={"label": "Керівник виробництва"},
        headers=await device_cookie(director),
    )

    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["session_refreshed"] is False
    assert _session_cookie(resp) is None
