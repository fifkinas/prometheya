"""A post change carries its rights with it — applied, not suggested.

The dictionary's default bundle has been through three eras. Until 26.08.2026
only registration read it (audit M-3: moved onto «Бригадир», still
«Працівник»). Then the save returned a QUESTION (`role_suggestion`) and the
panel asked it — which the owner answered on 29.08.2026 with D1: every post
owns its base bundle (`post_{id}`), moving somebody onto a post APPLIES that
base, and the person's manual checkboxes are reset — «сбрасываются на базовые».
The card warns before sending; the server reports what happened
(`rights_reset`), it does not ask.

What keeps this from being an escalation road: `apply_post_rights` runs the
same three guards as the role route, and a refusal aborts the WHOLE card
save — the post does not change either.
"""

import pytest
from sqlalchemy import select

from core.permissions import Permission
from core.role_registry import BUILTIN_ROLES, get_role, refresh_roles
from core.security import permissions_for
from database.models import AdminActionLog, Specialization, Worker
from services.admin_rights import update_post_rights

pytestmark = pytest.mark.db


class _Draft:
    """PostRightsDraft by duck type — what the «Права посади» modal sends."""

    def __init__(self, rank=None, permissions=None, is_management=None, long_session=None):
        self.rank = rank
        self.permissions = permissions
        self.is_management = is_management
        self.long_session = long_session


async def _spec(db, code: str) -> Specialization:
    return (
        await db.execute(select(Specialization).where(Specialization.code == code))
    ).scalar_one()


async def _arm_post(db, boss, code: str = "group_leader", rank: int = 3) -> Specialization:
    """Raise a post's OWN bundle to a management grade — through the same
    service «Права посади» uses, because that is the only door allowed to
    edit a post base. Commits and refreshes the registry snapshot."""
    spec = await _spec(db, code)
    await update_post_rights(
        db,
        spec.id,
        _Draft(
            rank=rank,
            is_management=True,
            permissions=[p.value for p in BUILTIN_ROLES["worker"].permissions]
            + [Permission.SUBMIT_REPORTS.value],
        ),
        boss,
    )
    return spec


def _save(spec_code: str) -> dict:
    # No is_hidden: the stealth flags are judged on PRESENCE, and sending one
    # from an HR cookie answers «Стелс-режим може змінювати лише «Директор»»
    # before the post change is even looked at.
    return {"specialization": spec_code}


async def _fresh(db, worker_id: int) -> Worker:
    return (await db.execute(select(Worker).where(Worker.id == worker_id))).scalar_one()


async def test_moving_onto_a_foreman_post_applies_its_base(db, client, make_worker, auth_cookie):
    boss = await make_worker("super_admin")
    spec = await _arm_post(db, boss)
    worker = await make_worker("worker", specialization="solderer")

    res = await client.put(
        f"/api/v1/admin/worker/{worker.id}/specialization",
        headers=auth_cookie(boss),
        json=_save("group_leader"),
    )

    assert res.status_code == 200, res.text
    reset = res.json()["data"]["rights_reset"]
    assert reset is not None
    assert reset["old_role"] == "worker"
    assert reset["new_role"] == spec.default_role_code
    assert reset["removed_overrides"] == 0

    fresh = await _fresh(db, worker.id)
    assert fresh.specialization == "group_leader"
    assert fresh.system_role == spec.default_role_code
    # The base arrived, not just the pointer: the armed bundle's extra right
    # is effective without anybody visiting «Системні ролі».
    assert Permission.SUBMIT_REPORTS in permissions_for(fresh)


async def test_the_move_wipes_the_personal_checkboxes(db, client, make_worker, auth_cookie):
    """«Сбрасываются на базовые» — the owner's exact words. The deviations
    belong to the old post's context; the journal counts what was lost so
    the loss is a record, not a surprise."""
    boss = await make_worker("super_admin")
    await _arm_post(db, boss)
    worker = await make_worker(
        "worker",
        specialization="solderer",
        granted_permissions=[Permission.ACCESS_CONTROL_PANEL.value],
    )

    res = await client.put(
        f"/api/v1/admin/worker/{worker.id}/specialization",
        headers=auth_cookie(boss),
        json=_save("group_leader"),
    )

    assert res.status_code == 200, res.text
    assert res.json()["data"]["rights_reset"]["removed_overrides"] == 1

    fresh = await _fresh(db, worker.id)
    assert fresh.granted_permissions == []
    assert Permission.ACCESS_CONTROL_PANEL not in permissions_for(fresh)

    logs = (
        (await db.execute(select(AdminActionLog).where(AdminActionLog.action_type == "Ролі")))
        .scalars()
        .all()
    )
    assert any(
        worker.full_name in log.description and "знято 1 особистих змін" in log.description
        for log in logs
    ), "скинуті галочки не залишили сліду в журналі"


async def test_a_trade_swap_between_equal_posts_is_silent(db, client, make_worker, auth_cookie):
    """Solderer to welder: two worker-clone bundles. The pointer moves to the
    new post's bundle, but nobody is logged off the tablet mid-shift and
    nothing lands in the journal — no right changed hands."""
    boss = await make_worker("super_admin")
    worker = await make_worker("worker", specialization="solderer")
    spec = await _spec(db, "welder")

    res = await client.put(
        f"/api/v1/admin/worker/{worker.id}/specialization",
        headers=auth_cookie(boss),
        json=_save("welder"),
    )

    assert res.status_code == 200, res.text
    assert res.json()["data"]["rights_reset"] is None

    fresh = await _fresh(db, worker.id)
    assert fresh.system_role == spec.default_role_code
    assert (fresh.token_version or 0) == 0, "нікого не мало розлогінити"

    logs = (
        (await db.execute(select(AdminActionLog).where(AdminActionLog.action_type == "Ролі")))
        .scalars()
        .all()
    )
    assert not any(worker.full_name in log.description for log in logs)


async def test_no_reset_when_the_post_did_not_change(db, client, make_worker, auth_cookie):
    """A contacts-only save carries the post back unchanged; resetting the
    person's rights over a phone edit would make every small correction a
    logout."""
    boss = await make_worker("super_admin")
    spec = await _spec(db, "solderer")
    worker = await make_worker(spec.default_role_code, specialization="solderer")

    res = await client.put(
        f"/api/v1/admin/worker/{worker.id}/specialization",
        headers=auth_cookie(boss),
        json={**_save("solderer"), "phone": "+380501112233"},
    )

    assert res.status_code == 200, res.text
    assert res.json()["data"]["rights_reset"] is None
    fresh = await _fresh(db, worker.id)
    assert fresh.system_role == spec.default_role_code


async def test_nobody_moves_their_own_card_onto_a_lesser_post(db, client, make_worker, auth_cookie):
    """The self-change rule, now enforced by the save itself: a director
    moving their own card onto a rank-3 post would demote the account that
    has to be demotable only by another director. The refusal aborts the
    whole save — the post does not change either."""
    boss = await make_worker("super_admin")
    await _arm_post(db, boss)
    # The refusal rolls the session back; setup must be durable to survive it.
    await db.commit()

    res = await client.put(
        f"/api/v1/admin/worker/{boss.id}/specialization",
        headers=auth_cookie(boss),
        json=_save("group_leader"),
    )

    assert res.status_code == 403
    fresh = await _fresh(db, boss.id)
    assert fresh.specialization == "solderer", "відмова мала скасувати все збереження"
    assert fresh.system_role == "super_admin"


async def test_a_refused_base_aborts_the_whole_card_save(db, client, make_worker, auth_cookie):
    """MANAGE_POSTS + REGISTER_WORKERS must not assemble into ASSIGN_ROLES:
    HR (rank 4) moving somebody onto a post whose base stands at her own
    rank is the same grant the role route would refuse — so the card save
    is refused whole, post included."""
    boss = await make_worker("super_admin")
    await _arm_post(db, boss, code="packer", rank=4)
    hr = await make_worker("hr")
    worker = await make_worker("worker", specialization="solderer")
    # The refusal rolls the session back; setup must be durable to survive it.
    await db.commit()

    res = await client.put(
        f"/api/v1/admin/worker/{worker.id}/specialization",
        headers=auth_cookie(hr),
        json=_save("packer"),
    )

    assert res.status_code == 403
    fresh = await _fresh(db, worker.id)
    assert fresh.specialization == "solderer"
    assert fresh.system_role == "worker"


async def test_the_senior_trades_carry_their_senior_clones(db, client, make_worker, auth_cookie):
    """The two posts that used to live in SENIOR_POST_BUNDLES — an overlay
    map bolted on because a long-session bundle could not be a dictionary
    default. D1 closed it: their post bundles were cloned from «Старший» by
    the migration, so the ordinary reset hands over the password login and
    the trainee series with no special case left in the code."""
    await refresh_roles(db)
    boss = await make_worker("super_admin")
    worker = await make_worker("worker", specialization="welder")
    spec = await _spec(db, "senior_welder")

    res = await client.put(
        f"/api/v1/admin/worker/{worker.id}/specialization",
        headers=auth_cookie(boss),
        json=_save("senior_welder"),
    )

    assert res.status_code == 200, res.text
    reset = res.json()["data"]["rights_reset"]
    assert reset is not None
    assert reset["new_role"] == spec.default_role_code

    record = get_role(spec.default_role_code)
    assert record is not None and record.long_session, "старша посада несе парольний вхід"
    fresh = await _fresh(db, worker.id)
    assert Permission.PRINT_TRAINEE_LABELS in permissions_for(fresh)
