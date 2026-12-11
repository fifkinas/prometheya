"""
Setting somebody else's password, with their consent and without it.

Until 28.08.2026 there was one way and it was a temporary six-digit code: a
director generated it, read it aloud, and a whole screen existed to force it out
again on the person's first login. The owner's verdict on the idea was «бред» —
the credential spent its life known to two people and travelling by voice across
a workshop. It is gone, and two narrower acts replaced it.

  change   the person's current password goes in the form, so they are standing
           there, and their devices survive it: this is consent rather than a
           seizure. Changing your OWN password is the other shape and lives in
           test_own_password.py — since «Р-10» it ends every other device,
           because a person replacing their own credential is usually replacing
           it for a reason.
  reset    «Директор» and «Програміст» only. The password is taken without
           knowing it, so everything goes with it (the hash, the legacy pin,
           every session, the lockout), and since «СК-54» (P-187.4) the same
           press opens the hour and answers the code the keeper reads out.

What each one refuses is as much the design as what it does, so both halves are
here.
"""

from datetime import timedelta

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import select, text

from core.passwords import hash_secret, verify_secret
from core.permissions import Permission
from core.redis_client import redis_client
from core.role_registry import refresh_roles
from core.timeutils import as_aware, now_kyiv
from database.models import AdminActionLog, Role, RolePermission, Worker
from services.admin_roles import WINDOW_KEEPER_REFUSAL
from services.admin_service import (
    change_worker_password,
    reopen_first_password_window,
    reset_worker_password,
)
from services.auth_service import spend_first_password_code

pytestmark = pytest.mark.db


async def _log_lines(db) -> list[str]:
    rows = await db.execute(select(AdminActionLog.description))
    return list(rows.scalars().all())


@pytest_asyncio.fixture(autouse=True)
async def fresh_redis_connections():
    """Each test runs on its own event loop, and the module-level client pools
    connections bound to whichever loop reached them first — reusing one raises
    «attached to a different loop». The disconnect makes every test dial Redis
    on its own loop, and a reset touches Redis to lift the lockout.

    The budget reset is the second half of the same problem: Redis is not
    rolled back between tests, both routes share one limiter of 20 per address
    per ten minutes, and every test here arrives from 127.0.0.1 — so the file
    would spend one budget between them and whichever test runs last would
    collect a 429 that belongs to nobody.
    """
    await redis_client.connection_pool.disconnect()
    async for key in redis_client.scan_iter("rl:worker_password:*"):
        await redis_client.delete(key)
    yield
    await redis_client.connection_pool.disconnect()


@pytest_asyncio.fixture
async def deputy_with_manage_system(db) -> str:
    """A bundle a director could invent this morning: the run of the system,
    at rank 4. It is the only way to tell the permission and the rank apart —
    every bundle that ships with MANAGE_SYSTEM stands at rank 5 or 6 (rank 5
    since «Х-1», 07.10.2026)."""
    code = "system_deputy"
    db.add(
        Role(
            code=code,
            label_uk="Заступник з системи",
            rank=4,
            display_order=25,
            is_builtin=False,
            is_management=True,
            long_session=True,
        )
    )
    for permission in (
        Permission.MANAGE_SYSTEM,
        Permission.ASSIGN_ROLES,
        Permission.REGISTER_WORKERS,
        Permission.VIEW_ALL_LOGS,
    ):
        db.add(RolePermission(role_code=code, permission_code=permission.value))
    await db.flush()
    await refresh_roles(db)
    return code


@pytest_asyncio.fixture
async def partner(db, make_worker):
    """«Менеджер замовлень», the one account that keeps the first-password hour
    since «Х-4» (08.10.2026): he signs in from Dnipro, where no plant tablet
    stands. Only «Програміст» may act on him («У-1»), so the tests below that
    use him act as the programmer."""
    bundle = (
        await db.execute(
            text("SELECT default_role_code FROM specializations WHERE code = 'order_manager'")
        )
    ).scalar_one()
    await refresh_roles(db)

    async def _make(**kwargs):
        kwargs.setdefault("specialization", "order_manager")
        kwargs.setdefault("phone", "+380501113344")
        return await make_worker(bundle, **kwargs)

    return _make


class TestChangingAPasswordYouWereShown:
    async def test_the_new_password_opens_the_door_and_the_old_one_stops(self, db, make_worker):
        director = await make_worker("super_admin")
        manager = await make_worker("hr", password_hash=hash_secret("старий-пароль"))

        await change_worker_password(db, manager.id, "старий-пароль", "новий-пароль", director)

        assert verify_secret("новий-пароль", manager.password_hash)
        assert not verify_secret("старий-пароль", manager.password_hash)

    async def test_the_wrong_current_password_changes_nothing(self, db, make_worker):
        director = await make_worker("super_admin")
        manager = await make_worker("hr", password_hash=hash_secret("старий-пароль"))
        before = manager.password_hash

        with pytest.raises(Exception) as refused:
            await change_worker_password(db, manager.id, "навмання", "новий-пароль", director)

        assert getattr(refused.value, "status_code", None) == 403
        assert manager.password_hash == before

    async def test_the_session_survives_because_the_person_agreed(self, db, make_worker):
        """The difference from a reset, and the reason there are two routes.

        They typed their own password into the form; throwing them off their
        own phone afterwards would be punishing them for co-operating.
        """
        director = await make_worker("super_admin")
        manager = await make_worker("hr", password_hash=hash_secret("старий-пароль"))
        before = manager.token_version or 0

        await change_worker_password(db, manager.id, "старий-пароль", "новий-пароль", director)

        assert (manager.token_version or 0) == before

    async def test_a_legacy_pin_is_accepted_once_and_then_replaced(self, db, make_worker):
        """`pin_code` may still hold a plaintext from before bcrypt. It has to
        count as the current password here, or those accounts are unreachable —
        and it must not survive beside the new hash."""
        director = await make_worker("super_admin")
        manager = await make_worker("hr", pin_code="1234")

        await change_worker_password(db, manager.id, "1234", "новий-пароль", director)

        assert manager.pin_code is None
        assert verify_secret("новий-пароль", manager.password_hash)

    async def test_the_same_password_twice_is_refused(self, db, make_worker):
        director = await make_worker("super_admin")
        manager = await make_worker("hr", password_hash=hash_secret("той-самий"))

        with pytest.raises(Exception) as refused:
            await change_worker_password(db, manager.id, "той-самий", "той-самий", director)

        assert getattr(refused.value, "status_code", None) == 400

    async def test_your_own_password_is_changed_in_your_own_cabinet(self, db, make_worker):
        director = await make_worker("super_admin", password_hash=hash_secret("мій-пароль"))

        with pytest.raises(Exception) as refused:
            await change_worker_password(db, director.id, "мій-пароль", "інший", director)

        assert getattr(refused.value, "status_code", None) == 400

    async def test_a_foreman_cannot_reach_over_a_director(self, db, make_worker):
        foreman = await make_worker("sub_admin")
        director = await make_worker("super_admin", password_hash=hash_secret("директорський"))

        with pytest.raises(Exception) as refused:
            await change_worker_password(db, director.id, "директорський", "новий", foreman)

        assert getattr(refused.value, "status_code", None) == 403
        assert verify_secret("директорський", director.password_hash)

    async def test_a_qr_only_worker_has_no_password_to_change(self, db, make_worker):
        director = await make_worker("super_admin")
        worker = await make_worker("worker")

        with pytest.raises(Exception) as refused:
            await change_worker_password(db, worker.id, "будь-що", "новий", director)

        assert getattr(refused.value, "status_code", None) == 409
        assert worker.password_hash is None

    async def test_the_journal_names_who_and_for_whom(self, db, make_worker):
        director = await make_worker("super_admin", full_name="Директор Петро")
        manager = await make_worker(
            "hr", full_name="Кадровик Ольга", password_hash=hash_secret("старий-пароль")
        )

        await change_worker_password(db, manager.id, "старий-пароль", "новий-пароль", director)

        lines = await _log_lines(db)
        written = [line for line in lines if "Змінив пароль" in line]
        assert written, "the journal must record the change"
        assert "Кадровик Ольга" in written[0]
        assert all("новий-пароль" not in line for line in lines), "the password reached the log"
        authors = await db.execute(select(AdminActionLog.admin_name))
        assert "Директор Петро" in list(authors.scalars().all())


class TestResettingAPasswordNobodyRemembers:
    async def test_the_account_lands_back_where_a_promotion_leaves_it(self, db, make_worker):
        director = await make_worker("super_admin")
        manager = await make_worker("hr", password_hash=hash_secret("забутий"), pin_code=None)

        await reset_worker_password(db, manager.id, director)

        assert manager.password_hash is None
        assert manager.pin_code is None
        assert manager.password_reset_required is True

    async def test_the_reset_opens_the_hour_the_partner_needs_to_repair_it(
        self, db, partner, make_worker
    ):
        """The reset leaves the account exactly where a promotion does, and
        since d1a8c5f2b703 that state has a clock on it. For the partner the
        clock is still the door: without it the password comes off and the
        route that lets him set a new one refuses because no window was ever
        stamped."""
        programmer = await make_worker("programmer")
        manager = await partner(
            password_hash=hash_secret("забутий"), first_password_open_until=None
        )

        await reset_worker_password(db, manager.id, programmer)

        assert manager.first_password_open_until is not None
        remaining = as_aware(manager.first_password_open_until) - now_kyiv()
        assert timedelta(minutes=55) < remaining <= timedelta(minutes=60)

    async def test_the_reset_of_a_plant_account_opens_the_same_hour(self, db, make_worker):
        """«СК-54» (P-187.4): one road for every account. The hall's tablet
        door («Х-4») is gone, so a plant account gets the hour and the code
        exactly as a partner does; the code, not the bundle, guards it."""
        director = await make_worker("super_admin")
        manager = await make_worker("hr", password_hash=hash_secret("забутий"))

        hour = await reset_worker_password(db, manager.id, director)

        remaining = as_aware(manager.first_password_open_until) - now_kyiv()
        assert timedelta(minutes=55) < remaining <= timedelta(minutes=60)
        assert len(hour.code) == 6 and hour.code.isdigit()
        assert await redis_client.exists(f"first_pw_code:{manager.id}")

    async def test_the_flag_is_what_tells_the_two_empty_states_apart(self, db, make_worker):
        """A promotion and a reset both leave `password_hash IS NULL`, and the
        login screen owes them different sentences. Only this column knows."""
        promoted = await make_worker("hr")

        assert promoted.password_reset_required is False

    async def test_every_session_dies_with_the_password(self, db, make_worker):
        director = await make_worker("super_admin")
        manager = await make_worker("hr", password_hash=hash_secret("забутий"))
        before = manager.token_version or 0

        await reset_worker_password(db, manager.id, director)

        assert (manager.token_version or 0) == before + 1

    async def test_nothing_is_left_to_force_out_on_first_use(self, db, make_worker):
        """`must_change_password` holds the panel shut behind a change form.
        Raised on an account with no password at all, it is a form asking for a
        current password that does not exist."""
        director = await make_worker("super_admin")
        manager = await make_worker(
            "hr", password_hash=hash_secret("забутий"), must_change_password=True
        )

        await reset_worker_password(db, manager.id, director)

        assert manager.must_change_password is False

    async def test_the_permission_opens_the_route_and_the_rank_decides_the_act(
        self, db, make_worker, deputy_with_manage_system
    ):
        """Every builtin holder of MANAGE_SYSTEM stands at rank 5 or 6, so this
        guard means nothing until a director invents a bundle, which is a thing
        he can do from «Системні ролі» any morning. That is the case: the
        permission is editable data and the owner named the bundles that may,
        so the floor lives in the service. The target stands below the deputy,
        so it is the floor that refuses and not the ladder."""
        deputy = await make_worker(deputy_with_manage_system)
        manager = await make_worker("sub_admin", password_hash=hash_secret("чужий"))

        with pytest.raises(HTTPException) as refused:
            await reset_worker_password(db, manager.id, deputy)

        assert refused.value.status_code == 403
        assert "керівник зміни, директор і програміст" in refused.value.detail
        assert verify_secret("чужий", manager.password_hash)

    async def test_that_same_bundle_may_still_change_a_password_it_was_shown(
        self, db, make_worker, deputy_with_manage_system
    ):
        """The floor is on the reset alone. A change needs the current password,
        which is proof enough on its own — narrowing that one to rank 6 would
        stop a foreman's own supervisor from helping them at their desk."""
        deputy = await make_worker(deputy_with_manage_system)
        manager = await make_worker("sub_admin", password_hash=hash_secret("старий-пароль"))

        await change_worker_password(db, manager.id, "старий-пароль", "новий-пароль", deputy)

        assert verify_secret("новий-пароль", manager.password_hash)

    async def test_a_director_may(self, db, make_worker):
        director = await make_worker("super_admin")
        manager = await make_worker("hr", password_hash=hash_secret("забутий"))

        await reset_worker_password(db, manager.id, director)

        assert manager.password_hash is None

    async def test_you_cannot_lock_yourself_out_of_your_own_account(self, db, make_worker):
        director = await make_worker("super_admin", password_hash=hash_secret("мій"))

        with pytest.raises(Exception) as refused:
            await reset_worker_password(db, director.id, director)

        assert getattr(refused.value, "status_code", None) == 400
        assert director.password_hash is not None

    async def test_a_missing_person_is_a_404_not_a_silent_no_op(self, db, make_worker):
        director = await make_worker("super_admin")

        with pytest.raises(Exception) as refused:
            await reset_worker_password(db, 10_000_000, director)

        assert getattr(refused.value, "status_code", None) == 404

    async def test_the_journal_records_a_reset_as_a_reset(self, db, make_worker):
        director = await make_worker("super_admin")
        manager = await make_worker(
            "hr", full_name="Кадровик Ольга", password_hash=hash_secret("забутий")
        )

        await reset_worker_password(db, manager.id, director)

        lines = await _log_lines(db)
        assert any("Скинув пароль" in line and "Кадровик Ольга" in line for line in lines)


class TestThroughTheRoutes:
    async def test_a_change_answers_success_and_writes_the_hash(
        self, client, db, make_worker, auth_cookie
    ):
        director = await make_worker("super_admin")
        manager = await make_worker("hr", password_hash=hash_secret("старий-пароль"))

        res = await client.post(
            f"/api/v1/admin/worker/{manager.id}/change-password",
            headers=auth_cookie(director),
            json={"current_password": "старий-пароль", "new_password": "новий-пароль"},
        )

        assert res.status_code == 200, res.text
        fresh = (await db.execute(select(Worker).where(Worker.id == manager.id))).scalar_one()
        assert verify_secret("новий-пароль", fresh.password_hash)

    async def test_a_new_password_under_eight_is_refused_with_the_sentence(
        self, client, db, make_worker, auth_cookie
    ):
        """Eight characters («M2-20k»), the floor every password set or changed
        meets; the service answers it with a sentence, and nothing reaches the row."""
        director = await make_worker("super_admin")
        manager = await make_worker("hr", password_hash=hash_secret("старий-пароль"))

        res = await client.post(
            f"/api/v1/admin/worker/{manager.id}/change-password",
            headers=auth_cookie(director),
            json={"current_password": "старий-пароль", "new_password": "1234567"},
        )

        assert res.status_code == 400, res.text
        assert res.json()["detail"] == "Пароль має містити щонайменше 8 символів."
        await db.refresh(manager)
        assert verify_secret("старий-пароль", manager.password_hash)

    async def test_a_reset_answers_success_and_empties_the_columns(
        self, client, db, make_worker, auth_cookie
    ):
        director = await make_worker("super_admin")
        manager = await make_worker("hr", password_hash=hash_secret("забутий"))

        res = await client.post(
            f"/api/v1/admin/worker/{manager.id}/reset-password",
            headers=auth_cookie(director),
        )

        assert res.status_code == 200, res.text
        fresh = (await db.execute(select(Worker).where(Worker.id == manager.id))).scalar_one()
        assert fresh.password_hash is None
        assert fresh.password_reset_required is True

    async def test_a_foreman_does_not_reach_either_route(self, client, make_worker, auth_cookie):
        """MANAGE_SYSTEM, not the rank ladder: the ladder is the second gate."""
        foreman = await make_worker("sub_admin")
        manager = await make_worker("hr", password_hash=hash_secret("старий-пароль"))

        change = await client.post(
            f"/api/v1/admin/worker/{manager.id}/change-password",
            headers=auth_cookie(foreman),
            json={"current_password": "старий-пароль", "new_password": "новий-пароль"},
        )
        reset = await client.post(
            f"/api/v1/admin/worker/{manager.id}/reset-password",
            headers=auth_cookie(foreman),
        )

        assert change.status_code == 403, change.text
        assert reset.status_code == 403, reset.text

    async def test_the_temporary_password_route_is_gone(self, client, make_worker, auth_cookie):
        """Pinned rather than merely deleted: the shape of the old feature was
        «here is a credential, carry it to somebody», and it must not come back
        as a convenience."""
        director = await make_worker("super_admin")
        manager = await make_worker("hr")

        res = await client.post(
            f"/api/v1/admin/worker/{manager.id}/temp-password",
            headers=auth_cookie(director),
        )

        assert res.status_code == 404, res.text


class TestReopeningTheWindow:
    """The door beside the wall the hour builds.

    The hour may run out before the person reaches a computer, and a promotion
    by somebody who is not a keeper opens none. Without this route the only
    answer would be a password reset, which an account with no password has
    nothing to give. Since «СК-54» (P-187.4) it is the same act for every
    password account: the keeper (rank 5 and up holding MANAGE_SYSTEM) opens
    the hour and reads the code; the tablet's fifteen minutes («Х-4b») and
    HR's partner hour («Х-4c») are gone.
    """

    async def test_it_opens_another_hour_and_answers_the_code(self, db, partner, make_worker):
        programmer = await make_worker("programmer")
        manager = await partner(password_hash=None, first_password_open_until=None)

        answer = await reopen_first_password_window(db, manager.id, programmer)

        remaining = as_aware(manager.first_password_open_until) - now_kyiv()
        assert timedelta(minutes=55) < remaining <= timedelta(minutes=60)
        assert answer["open_until"]
        assert len(answer["code"]) == 6 and answer["code"].isdigit()

    async def test_a_plant_account_gets_the_same_hour(self, db, make_worker):
        director = await make_worker("super_admin")
        for chat in (None, "1000601"):
            manager = await make_worker(
                "hr", password_hash=None, tg_chat_id=chat, first_password_open_until=None
            )

            answer = await reopen_first_password_window(db, manager.id, director)

            remaining = as_aware(manager.first_password_open_until) - now_kyiv()
            assert timedelta(minutes=55) < remaining <= timedelta(minutes=60)
            assert answer["code"]

    async def test_a_live_code_is_replaced_and_the_old_one_dies(self, db, make_worker):
        """«СК-54» review F1: a lost or misread code is replaced at once; one
        code ever works, so the old one is refused from that moment."""
        director = await make_worker("super_admin")
        manager = await make_worker("hr", password_hash=None, first_password_open_until=None)
        first = await reopen_first_password_window(db, manager.id, director)
        wrong = f"{(int(first['code']) + 1) % 1_000_000:06d}"
        assert await spend_first_password_code(manager.id, wrong) is False
        assert await redis_client.get(f"first_pw_code_fails:{manager.id}")

        second = await reopen_first_password_window(db, manager.id, director)

        assert second["code"]
        # The re-mint clears the miss count with the old digest.
        assert await redis_client.get(f"first_pw_code_fails:{manager.id}") is None
        if second["code"] != first["code"]:
            assert await spend_first_password_code(manager.id, first["code"]) is False
        assert await spend_first_password_code(manager.id, second["code"]) is True

    async def test_the_journal_says_the_old_code_was_cancelled_only_when_one_was_live(
        self, db, make_worker
    ):
        director = await make_worker("super_admin")
        manager = await make_worker(
            "hr", full_name="Кадри Леся", password_hash=None, first_password_open_until=None
        )

        await reopen_first_password_window(db, manager.id, director)
        lines = [line for line in await _log_lines(db) if "Кадри Леся" in line]
        assert lines and all("попередній скасовано" not in line for line in lines)

        await reopen_first_password_window(db, manager.id, director)
        lines = [line for line in await _log_lines(db) if "Кадри Леся" in line]
        assert any(
            line.startswith("Дав новий код для пароля") and "(попередній скасовано)" in line
            for line in lines
        )

    async def test_a_dead_code_is_replaced(self, db, make_worker):
        director = await make_worker("super_admin")
        manager = await make_worker("hr", password_hash=None, first_password_open_until=None)
        first = await reopen_first_password_window(db, manager.id, director)
        await redis_client.delete(f"first_pw_code:{manager.id}")

        second = await reopen_first_password_window(db, manager.id, director)

        assert second["code"]
        assert second["open_until"] >= first["open_until"]

    async def test_an_account_that_already_has_a_password_is_refused(self, db, make_worker):
        """409, and the sentence names the right repair: «скиньте пароль»."""
        director = await make_worker("super_admin")
        manager = await make_worker("hr", password_hash=hash_secret("памʼятає"))

        with pytest.raises(HTTPException) as raised:
            await reopen_first_password_window(db, manager.id, director)

        assert raised.value.status_code == 409
        assert "скиньте пароль" in raised.value.detail

    async def test_a_qr_only_worker_has_no_window_to_open(self, db, make_worker):
        director = await make_worker("super_admin")
        worker = await make_worker("worker")

        with pytest.raises(HTTPException) as raised:
            await reopen_first_password_window(db, worker.id, director)

        assert raised.value.status_code == 409
        assert worker.first_password_open_until is None

    async def test_your_own_is_refused_for_the_reason_a_reset_is(self, db, make_worker):
        # The way in through this door is a phone number and a code read out;
        # opening it on yourself reads the code to nobody but you.
        director = await make_worker("super_admin", first_password_open_until=None)

        with pytest.raises(HTTPException) as raised:
            await reopen_first_password_window(db, director.id, director)

        assert raised.value.status_code == 400
        assert director.first_password_open_until is None

    async def test_a_foreman_is_no_keeper(self, db, make_worker):
        foreman = await make_worker("sub_admin")
        director = await make_worker("super_admin", first_password_open_until=None)

        with pytest.raises(HTTPException) as raised:
            await reopen_first_password_window(db, director.id, foreman)

        assert raised.value.status_code == 403
        assert director.first_password_open_until is None

    async def test_the_journal_says_who_opened_it(self, db, partner, make_worker):
        programmer = await make_worker("programmer", full_name="Програміст Іван")
        manager = await partner(
            full_name="Партнер Ольга", password_hash=None, first_password_open_until=None
        )

        await reopen_first_password_window(db, manager.id, programmer)

        lines = await _log_lines(db)
        written = [line for line in lines if "Відкрив вікно для пароля" in line]
        assert written, "opening a credential's door must be written down"
        assert "Партнер Ольга" in written[0]

    async def test_hr_opens_no_hour_for_anybody(self, db, partner, make_worker):
        """«СК-54»: HR holds ASSIGN_ROLES and is not a keeper; the code is read
        to the person by the shift lead or the director, so the door says so."""
        chief = await make_worker("hr")
        manager = await make_worker(
            "sub_admin", password_hash=None, tg_chat_id=None, first_password_open_until=None
        )

        with pytest.raises(HTTPException) as raised:
            await reopen_first_password_window(db, manager.id, chief)

        assert raised.value.status_code == 403
        assert raised.value.detail == WINDOW_KEEPER_REFUSAL
        assert manager.first_password_open_until is None

    async def test_the_route_refuses_hr_with_the_permission(
        self, client, db, make_worker, auth_cookie
    ):
        chief = await make_worker("hr")
        manager = await make_worker(
            "sub_admin", password_hash=None, tg_chat_id=None, first_password_open_until=None
        )

        opened = await client.post(
            f"/api/v1/admin/worker/{manager.id}/reopen-first-password",
            headers=auth_cookie(chief),
        )

        assert opened.status_code == 403, opened.text
        fresh = (await db.execute(select(Worker).where(Worker.id == manager.id))).scalar_one()
        assert fresh.first_password_open_until is None

    async def test_the_shift_lead_opens_the_hour_through_the_route(
        self, client, db, make_worker, auth_cookie
    ):
        lead = await make_worker("shift_lead")
        manager = await make_worker(
            "sub_admin", password_hash=None, tg_chat_id=None, first_password_open_until=None
        )

        opened = await client.post(
            f"/api/v1/admin/worker/{manager.id}/reopen-first-password",
            headers=auth_cookie(lead),
        )

        assert opened.status_code == 200, opened.text
        assert len(opened.json()["data"]["code"]) == 6
        fresh = (await db.execute(select(Worker).where(Worker.id == manager.id))).scalar_one()
        assert fresh.first_password_open_until is not None
