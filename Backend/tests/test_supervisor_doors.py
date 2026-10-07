"""The doors that were rank 6 and are rank 5 since 07.10.2026 («Х-2»).

The owner: «управляющий смены… должны быть абсолютно такие же права, как и у директора… элементарно управляющая смена не может скинуть пароль». So
«Керівник зміни» opens every door the director opens, and the ladder in front
of each door that names a person keeps the director and the programmer out of
his reach. Each test below pins one door from both sides: the shift lead goes
through over somebody below him and is stopped at somebody above.
"""

import pytest
import pytest_asyncio
from sqlalchemy import select

from core.errors import ForbiddenError
from core.passwords import hash_secret, verify_secret
from core.permissions import Permission
from core.role_registry import refresh_roles
from database.models import Role, RolePermission, Worker
from services.role_service import _assert_top_tier_only
from services.view_as_service import TARGET_ABOVE

pytestmark = [pytest.mark.asyncio, pytest.mark.db]


@pytest_asyncio.fixture(autouse=True)
async def fresh_redis_connections():
    """The reset and view-as routes sit behind the rate limiter, which dirties
    the module-level pool — see test_view_as.py for why it is closed here."""
    from core.redis_client import redis_client

    await redis_client.connection_pool.disconnect()
    yield
    await redis_client.connection_pool.disconnect()


async def _reset(client, headers, worker_id):
    return await client.post(f"/api/v1/admin/worker/{worker_id}/reset-password", headers=headers)


async def _hash_of(db, worker_id):
    row = await db.execute(select(Worker.password_hash).where(Worker.id == worker_id))
    return row.scalar_one()


class TestThePasswordReset:
    async def test_the_shift_lead_resets_a_foremans_password(
        self, client, db, make_worker, auth_cookie
    ):
        lead = await make_worker(role="shift_lead")
        foreman = await make_worker(role="sub_admin", password_hash=hash_secret("забутий-1"))

        res = await _reset(client, auth_cookie(lead), foreman.id)

        assert res.status_code == 200, res.text
        assert await _hash_of(db, foreman.id) is None

    async def test_and_is_stopped_at_the_director(self, client, db, make_worker, auth_cookie):
        lead = await make_worker(role="shift_lead")
        owner = await make_worker(role="super_admin", password_hash=hash_secret("власний-1"))

        res = await _reset(client, auth_cookie(lead), owner.id)

        assert res.status_code == 403, res.text
        assert verify_secret("власний-1", await _hash_of(db, owner.id))

    async def test_and_at_the_programmer(self, client, db, make_worker, auth_cookie):
        lead = await make_worker(role="shift_lead")
        programmer = await make_worker(role="programmer", password_hash=hash_secret("власний-2"))

        res = await _reset(client, auth_cookie(lead), programmer.id)

        assert res.status_code == 403, res.text
        assert verify_secret("власний-2", await _hash_of(db, programmer.id))

    async def test_rank_four_with_the_system_key_reads_the_sentence_that_names_rank_five(
        self, client, db, make_worker, auth_cookie
    ):
        # MANAGE_SYSTEM is editable data, so the narrowing is tested with what
        # it exists for: a plant-invented rank-4 bundle that holds the key.
        db.add(
            Role(
                code="sys_clerk",
                label_uk="Сисадмін-стажер",
                rank=4,
                display_order=90,
                is_builtin=False,
                is_management=True,
                long_session=True,
            )
        )
        db.add(RolePermission(role_code="sys_clerk", permission_code="manage_system"))
        await db.flush()
        await refresh_roles(db)
        clerk = await make_worker(role="sys_clerk", tg_chat_id="1000001")
        target = await make_worker(role="worker", password_hash=hash_secret("забутий-2"))

        res = await _reset(client, auth_cookie(clerk), target.id)

        assert res.status_code == 403, res.text
        assert "керівник зміни, директор і програміст" in res.json()["detail"]
        assert verify_secret("забутий-2", await _hash_of(db, target.id))


class TestViewAs:
    async def test_the_shift_lead_wears_a_seniors_screen(self, client, make_worker, device_cookie):
        lead = await make_worker(role="shift_lead")
        senior = await make_worker(role="senior", full_name="Старший Сергій")

        res = await client.post(
            f"/api/v1/admin/view-as/{senior.id}", headers=await device_cookie(lead)
        )

        assert res.status_code == 200, res.text
        assert res.json()["data"]["name"] == "Старший Сергій"
        assert res.cookies.get("view_as")

    async def test_and_never_the_directors(self, client, make_worker, device_cookie):
        lead = await make_worker(role="shift_lead")
        owner = await make_worker(role="super_admin")

        res = await client.post(
            f"/api/v1/admin/view-as/{owner.id}", headers=await device_cookie(lead)
        )

        assert res.status_code == 403, res.text
        assert res.json()["detail"] == TARGET_ABOVE
        assert res.cookies.get("view_as") is None


class TestTheMaintenanceKeys:
    """`TOP_TIER_ONLY_PERMISSIONS` stands on rank 5 and up now, not on 6."""

    async def test_a_rank_five_bundle_may_hold_them(self):
        _assert_top_tier_only(5, [Permission.VIEW_AS_OTHER, Permission.ERASE_LABELS])

    async def test_a_rank_four_bundle_may_not(self):
        with pytest.raises(ForbiddenError) as e:
            _assert_top_tier_only(4, [Permission.VIEW_AS_OTHER])
        assert "рівня 5 і вище" in str(e.value)
