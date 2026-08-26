"""
Real system-role changes and the sessions they kill (Phase 7).

Before this endpoint existed, NOTHING ever wrote workers.system_role: a
"demoted" director kept director access because their row never changed, and
the frontend trusted a stale localStorage role on top of that. The rules
pinned here: MANAGE_SYSTEM only; below the top tier you assign roles STRICTLY
below your own and only to people strictly below you, while full authority
reaches its own tier too — so one «Керівник» may demote another and hand out
«Керівник» itself; never to yourself, in either case; and every change bumps
token_version, so the victim's live cookie answers 401 — not 403 — on its next
request.

Telegram used to be a precondition of the promotion itself and is not any
more; the second factor moved to the door instead of the appointment. What
replaced it lives here too: the notice the person reads on their way back in,
and the temporary password without which a new manager cannot get to the bot
that would link their Telegram in the first place.

The per-person Control Panel grant («елітний бригадир») is tested here too: it
is not a role, but it hands out access, and it is subject to the same ladder.
"""

from datetime import timedelta

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy.future import select

from core.redis_client import redis_client
from core.role_registry import BUILTIN_ROLES, refresh_roles
from core.security import create_session_token
from database.models import AdminActionLog, Role, RolePermission, Worker
from services.admin_service import set_worker_elite, update_worker_role

pytestmark = [pytest.mark.asyncio, pytest.mark.db]


@pytest_asyncio.fixture
async def peer_bundle(db) -> str:
    """A second bundle standing on rank 6, beside «Керівник».

    «Директор» used to be it and was retired as a duplicate (e5b2c8a41f36), so
    the shipped map has exactly one bundle at full authority. The rules that
    only mean something between PEERS at the top -- the sideways move, editing
    an equal -- need a second one, and a bundle the plant invents is what they
    will actually be applied to from now on.
    """
    code = "deputy_director"
    db.add(
        Role(
            code=code,
            label_uk="Заступник керівника",
            rank=6,
            display_order=15,
            is_builtin=False,
            is_management=True,
            long_session=True,
        )
    )
    # The same rights «Керівник» carries. Rank alone decides who may edit whom,
    # but a peer at the top with an empty rights list is not a peer -- anyone
    # moved onto it is holding a cookie that opens nothing, and the tests that
    # follow the cookie afterwards would be measuring the empty bundle rather
    # than the move.
    for permission in BUILTIN_ROLES["super_admin"].permissions:
        db.add(RolePermission(role_code=code, permission_code=permission.value))
    await db.flush()
    await refresh_roles(db)
    return code


@pytest_asyncio.fixture(autouse=True)
async def fresh_redis_connections():
    """
    Each test runs in its own event loop, but the module-level redis client
    pools connections bound to whichever loop used them first. Reusing one
    across loops raises «attached to a different loop». Dropping the pool's
    connections makes every test dial Redis on its own loop. (Same fixture as
    test_auth_deny.py — this file grew a Redis dependency when issuing a
    password started lifting the bot's fifteen-minute lockout.)

    The budget reset is the second half of the same problem. Redis is NOT
    rolled back between tests, the temp-password limiter counts 20 per IP per
    600 s, and every test here arrives from 127.0.0.1 — so the file spends one
    shared budget and the tests at the end got a 429 that belongs to nobody.
    """
    await redis_client.connection_pool.disconnect()
    async for key in redis_client.scan_iter("rl:temp_password:*"):
        await redis_client.delete(key)
    yield
    await redis_client.connection_pool.disconnect()


def _cookie_after_the_bump(worker: Worker) -> dict:
    """The cookie the person gets by signing in again after their role moved.

    The `auth_cookie` fixture mints a version-less token, which reads as
    version 0 — right for everything that asserts the OLD session died, wrong
    for anything the person does afterwards.
    """
    return {"Cookie": f"worker_code={create_session_token(worker, timedelta(minutes=30))}"}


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
    The strictly-below rule as it still stands for everyone under «Керівник».

    Called on the service directly, not over HTTP: no bundle short of full
    authority carries MANAGE_SYSTEM today, so a foreman is stopped by the route
    guard long before this line and the rule would go untested. It is what
    keeps a middle role from minting its own peers the day one of them is
    granted the right to touch roles at all.
    """
    supervisor = await make_worker("sub_admin")
    target = await make_worker("worker", tg_chat_id="1000010")

    with pytest.raises(HTTPException) as exc:
        await update_worker_role(db, target.id, "sub_admin", supervisor)
    assert exc.value.status_code == 403
    assert "рівну вашій або вищу" in exc.value.detail


async def test_the_top_tier_demotes_its_own(client, db, make_worker, auth_cookie):
    """
    The complaint this batch answers: with a strictly-below ladder at the top,
    a plant with two «Керівники» had nobody able to correct either of them.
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

    Refusing it outright left the plant's only «Керівник» unable to move to the
    peer bundle beside him — there was nobody senior enough to do it for him,
    because nobody is (owner report, 19.08.2026). The peer was «Директор» then;
    it is created here, because e5b2c8a41f36 retired that duplicate and the
    rule now serves the bundles the plant invents.
    """
    boss = await make_worker("super_admin")

    resp = await _change_role(client, auth_cookie(boss), boss.id, peer_bundle)
    assert resp.status_code == 200, resp.text

    await db.refresh(boss)
    assert boss.system_role == peer_bundle
    # The counter still moves, so every OTHER copy of his cookie dies. The
    # browser that asked for the change is handed a replacement in the same
    # response — see the own-cookie tests at the end of this file.
    assert boss.token_version == 1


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
    assert target.token_version == 1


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
    target_cookie = _cookie_after_the_bump(target)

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
# Nothing in the system could write another person's password before this: the
# managers on the plant got theirs typed straight into the database by hand.
# That is why the Telegram precondition above was unfollowable — the bot asks
# for a password before it will link a chat.
# ---------------------------------------------------------------------------


async def _issue(client, actor_cookie, worker_id: int):
    return await client.post(
        f"/api/v1/admin/worker/{worker_id}/temp-password", headers=actor_cookie
    )


async def test_the_issued_password_is_the_one_that_opens_the_account(
    client, db, make_worker, auth_cookie
):
    from core.passwords import verify_and_upgrade_secret

    director = await make_worker("super_admin")
    manager = await make_worker("hr", tg_chat_id="1000030")

    resp = await _issue(client, auth_cookie(director), manager.id)
    assert resp.status_code == 200, resp.text
    code = resp.json()["temp_password"]
    assert code.isdigit() and len(code) == 6, code

    await db.refresh(manager)
    assert await verify_and_upgrade_secret(db, manager, code) is True
    # The legacy column is where an unsalted hash or an outright plaintext
    # password may still sit; a fresh credential must not leave it usable.
    assert manager.pin_code is None
    assert manager.must_change_password is True
    # Issuing a password is a credential reset, and it revokes like one.
    assert manager.token_version == 1


async def test_the_password_is_never_written_down(client, db, make_worker, auth_cookie):
    """The plaintext exists in one HTTP response and nowhere else."""
    director = await make_worker("super_admin")
    manager = await make_worker("hr", tg_chat_id="1000031")

    resp = await _issue(client, auth_cookie(director), manager.id)
    code = resp.json()["temp_password"]

    logs = (
        (await db.execute(select(AdminActionLog).where(AdminActionLog.action_type == "Паролі")))
        .scalars()
        .all()
    )
    assert logs, "видача пароля має лишити слід в журналі"
    assert any(manager.full_name in log.description for log in logs)
    assert not any(code in log.description for log in logs), "код потрапив у журнал"


async def test_issuing_a_password_lifts_the_lockout(client, db, make_worker, auth_cookie):
    """
    The line that makes the whole scheme work rather than merely compile.

    The usual way somebody needs a password issued is three failed guesses in
    the bot with a password they were never given — which leaves the account
    locked for fifteen minutes. A new password behind that wall is not a
    repair, it is the same dead end with an extra step.
    """
    director = await make_worker("super_admin")
    manager = await make_worker("hr", tg_chat_id="1000032")

    await redis_client.set(f"lockout:{manager.id}", "1", ex=900)
    await redis_client.set(f"fails:{manager.id}", "3", ex=900)

    resp = await _issue(client, auth_cookie(director), manager.id)
    assert resp.status_code == 200, resp.text

    assert await redis_client.get(f"lockout:{manager.id}") is None
    assert await redis_client.get(f"fails:{manager.id}") is None


async def test_a_plain_worker_gets_no_password(client, make_worker, auth_cookie):
    """A worker scans a QR code. A password would be a credential nothing checks."""
    director = await make_worker("super_admin")
    worker = await make_worker("worker")

    resp = await _issue(client, auth_cookie(director), worker.id)
    assert resp.status_code == 409, resp.text
    assert "керівну роль" in resp.json()["detail"]


async def test_nobody_issues_themselves_a_password(client, make_worker, auth_cookie):
    """Otherwise MANAGE_SYSTEM mints itself a credential without proving it
    holds the old one — /foreman/change-pin is the door for your own."""
    director = await make_worker("super_admin")

    resp = await _issue(client, auth_cookie(director), director.id)
    assert resp.status_code == 400, resp.text


async def test_the_ladder_applies_to_passwords_too(client, make_worker, auth_cookie, peer_bundle):
    """Resetting somebody's password is a write to their access.

    Full authority may demote a peer, and may therefore also reset one — the
    point is that the answer is the ladder's, not a separate rule invented for
    credentials. The peer stands on a second rank-6 bundle, which is what the
    plant has instead of «Директор» since e5b2c8a41f36.
    """
    director = await make_worker("super_admin")
    peer = await make_worker(peer_bundle)

    resp = await _issue(client, auth_cookie(director), peer.id)
    assert resp.status_code == 200, resp.text


async def test_a_foreman_cannot_reset_anybodys_password(client, make_worker, auth_cookie):
    foreman = await make_worker("sub_admin")
    manager = await make_worker("hr", tg_chat_id="1000033")

    resp = await _issue(client, auth_cookie(foreman), manager.id)
    assert resp.status_code == 403, resp.text


async def test_a_missing_worker_has_no_password_to_issue(client, make_worker, auth_cookie):
    director = await make_worker("super_admin")
    resp = await _issue(client, auth_cookie(director), 999_999_999)
    assert resp.status_code == 404, resp.text


async def test_changing_the_password_lifts_the_forced_change(client, db, make_worker, auth_cookie):
    """The one exit from `must_change_password`, and the one door out of the
    gate the frontend holds every panel shut behind."""
    director = await make_worker("super_admin")
    manager = await make_worker("hr", tg_chat_id="1000034")

    issued = await _issue(client, auth_cookie(director), manager.id)
    code = issued.json()["temp_password"]

    await db.refresh(manager)
    resp = await client.post(
        "/api/v1/foreman/change-pin",
        json={"current_pin": code, "new_pin": "своя-таємниця"},
        headers=_cookie_after_the_bump(manager),
    )
    assert resp.status_code == 200, resp.text

    await db.refresh(manager)
    assert manager.must_change_password is False


async def test_the_session_answer_carries_the_forced_change(client, db, make_worker, auth_cookie):
    """`check-session` is what every panel reads on mount, so it is where the
    flag has to ride — the gate needs no route of its own."""
    director = await make_worker("super_admin")
    manager = await make_worker("hr", tg_chat_id="1000035")
    await _issue(client, auth_cookie(director), manager.id)

    await db.refresh(manager)
    resp = await client.get(
        "/api/v1/foreman/check-session", headers=_cookie_after_the_bump(manager)
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "success", body
    assert body["must_change_password"] is True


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

    signed_in = await client.get("/api/v1/foreman/workers", headers=_cookie_after_the_bump(target))
    assert signed_in.status_code == 403, signed_in.text
    assert "Telegram" in signed_in.json()["detail"]


async def test_the_login_asks_for_the_password_before_the_bot(client, db, make_worker, auth_cookie):
    """
    Order is the whole of this fix.

    The person was sent to the bot first, and the bot then asked for a
    password they had never been given — three guesses later the account was
    locked for fifteen minutes. Being told «пароль ще не видано» is a sentence
    a director can act on; the binding screen was not.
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
    assert "Пароль ще не видано" in detail
    assert "Telegram" not in detail

    # And the refusal is not a failed guess: nothing was counted against them.
    assert await redis_client.get(f"fails:{target.id}") is None


async def test_telegram_is_still_demanded_once_a_password_exists(
    client, db, make_worker, auth_cookie
):
    """The second factor did not become optional — it moved to the door."""
    director = await make_worker("super_admin")
    target = await make_worker("worker")
    await _change_role(client, auth_cookie(director), target.id, "hr")
    await _issue(client, auth_cookie(director), target.id)
    await db.refresh(target)

    resp = await client.post(
        "/api/v1/foreman/request-auth",
        json={"foreman_code": target.unique_code, "pin_code": "000000"},
    )
    assert resp.status_code == 403, resp.text
    assert "Telegram" in resp.json()["detail"]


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

    # The old one is dead — the revocation itself is untouched.
    stale = await client.get("/api/v1/foreman/workers", headers=old_cookie)
    assert stale.status_code == 401

    # And the replacement works without anybody typing a password.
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
    client, db, make_worker, auth_cookie
):
    """The actor's own session is untouched, and the victim's still dies."""
    director = await make_worker("super_admin")
    victim = await make_worker("sub_admin")

    resp = await _change_role(client, auth_cookie(director), victim.id, "worker")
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

    The two rights left standing are the floor «Керівник» may not drop below,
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


async def test_a_rename_touches_nobodys_session(client, make_worker, auth_cookie):
    # Only a revocation bumps the counter. A bundle that merely changed its
    # name has taken nothing from anyone, so nobody is logged out and no
    # replacement cookie is owed -- not even the actor, who is wearing the
    # bundle being renamed and would be the first to notice.
    director = await make_worker("super_admin")

    resp = await client.put(
        "/api/v1/admin/roles/super_admin",
        json={"label": "Керівник виробництва"},
        headers=auth_cookie(director),
    )

    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["session_refreshed"] is False
    assert _session_cookie(resp) is None
