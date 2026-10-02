"""The order partner's post («У-1», 02.10.2026): the programmer's key, and off the floor.

The owner: «посада, яку може призначати тільки програміст … у людини своя панель».
The post «Менеджер замовлень» is seeded by e5b8c2f7a931 with a rank-0
bundle marked `roles.is_external`. Rank 0 means the ladder alone would let any
foreman register a card into it and any director re-post or re-tick it, so
every door the ladder has asks one more question first -- does the actor hold
`assign_external_posts` -- and every list of the plant's floor leaves the
wearer out, because he is not staff.
"""

from datetime import timedelta
from types import SimpleNamespace

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import text

from core.errors import ForbiddenError
from core.permissions import Permission
from core.role_registry import refresh_roles
from core.timeutils import now_kyiv
from services.admin_authority import (
    EXTERNAL_POST_REFUSAL,
    assert_can_manage,
    can_manage,
    role_grant_refusal,
)
from services.admin_incomplete import list_incomplete_workers
from services.admin_leaderboard import get_leaderboard_data, get_public_leaderboard
from services.admin_posts import assert_registrable_bundle
from services.admin_reports import get_workers_dataframe
from services.foreman_service import get_allowed_workers
from services.role_service import update_role

pytestmark = [pytest.mark.asyncio, pytest.mark.db]

SESSION = "/api/v1/foreman/check-session"


@pytest_asyncio.fixture
async def bundle(db) -> str:
    """The partner's bundle as the migration left it, live in the registry."""
    code = (
        await db.execute(
            text("SELECT default_role_code FROM specializations WHERE code = 'order_manager'")
        )
    ).scalar_one()
    await refresh_roles(db)
    return code


@pytest_asyncio.fixture
async def partner(db, make_worker, bundle):
    return await make_worker(
        bundle,
        full_name="Партнер Із Дніпра",
        specialization="order_manager",
        # A password + Telegram bundle: without the chat the session answers
        # 403 before any field this file is about.
        tg_chat_id="1000000",
        first_password_open_until=now_kyiv() + timedelta(hours=1),
    )


# ---------------------------------------------------------------------------
# The four doors
# ---------------------------------------------------------------------------


async def test_the_grant_is_the_programmers_alone_both_onto_him_and_off_him(
    make_worker, bundle, partner
):
    director = await make_worker("super_admin")
    shift_lead = await make_worker("shift_lead")
    programmer = await make_worker("programmer")
    somebody = await make_worker("worker")

    assert role_grant_refusal(director, somebody, bundle) == EXTERNAL_POST_REFUSAL
    assert role_grant_refusal(shift_lead, somebody, bundle) == EXTERNAL_POST_REFUSAL
    assert role_grant_refusal(director, partner, "worker") == EXTERNAL_POST_REFUSAL
    assert role_grant_refusal(programmer, somebody, bundle) is None
    assert role_grant_refusal(programmer, partner, "worker") is None


async def test_the_card_is_the_programmers_and_his_own(make_worker, partner):
    director = await make_worker("super_admin")
    programmer = await make_worker("programmer")

    with pytest.raises(HTTPException) as refused:
        assert_can_manage(director, partner)
    assert refused.value.status_code == 403
    assert refused.value.detail == EXTERNAL_POST_REFUSAL
    assert not can_manage(director, partner)

    assert_can_manage(programmer, partner)
    # He edits his own profile the way anybody does.
    assert can_manage(partner, partner)


async def test_a_staff_card_reads_the_ladder_sentence_as_before(make_worker, bundle):
    foreman = await make_worker("sub_admin")
    director = await make_worker("super_admin")

    with pytest.raises(HTTPException) as refused:
        assert_can_manage(foreman, director)
    assert refused.value.detail != EXTERNAL_POST_REFUSAL


async def test_registration_into_the_post_needs_the_key(make_worker, bundle):
    foreman = await make_worker("sub_admin")
    programmer = await make_worker("programmer")

    with pytest.raises(ForbiddenError) as refused:
        assert_registrable_bundle(foreman, bundle, has_contact=True)
    assert str(refused.value.detail) == EXTERNAL_POST_REFUSAL

    assert_registrable_bundle(programmer, bundle, has_contact=True)


async def test_the_bundle_cannot_be_re_ticked_without_the_key(db, make_worker, bundle):
    director = await make_worker("super_admin")
    draft = SimpleNamespace(
        label=None,
        rank=None,
        permissions=[Permission.ACCESS_CONTROL_PANEL.value, Permission.VIEW_ALL_LOGS.value],
        is_management=None,
        long_session=None,
    )

    with pytest.raises(ForbiddenError) as refused:
        await update_role(db, bundle, draft, director, allow_post_base=True)
    assert str(refused.value.detail) == EXTERNAL_POST_REFUSAL

    rights = (
        (
            await db.execute(
                text("SELECT permission_code FROM role_permissions WHERE role_code = :c"),
                {"c": bundle},
            )
        )
        .scalars()
        .all()
    )
    assert sorted(rights) == ["access_control_panel", "manage_orders"]


# ---------------------------------------------------------------------------
# Off the floor
# ---------------------------------------------------------------------------


async def test_he_is_on_no_roster_and_no_board(db, make_worker, partner):
    foreman = await make_worker("sub_admin")
    programmer = await make_worker("programmer")
    welder = await make_worker("worker", full_name="Зварник На Місці")

    roster = {w.id for w in await get_allowed_workers(db, foreman)}
    assert partner.id not in roster
    assert welder.id in roster

    board = {row["full_name"] for row in await get_public_leaderboard(db)}
    assert "Партнер Із Дніпра" not in board
    assert "Зварник На Місці" in board

    blanks = {row["id"] for row in await list_incomplete_workers(db, programmer, office=False)}
    assert partner.id not in blanks

    sheet = await get_workers_dataframe(db)
    assert partner.unique_code not in set(sheet["Унікальний код"])


async def test_hr_still_finds_his_card_marked_external(db, make_worker, partner):
    rows = {row["id"]: row for row in await get_leaderboard_data(db, full_authority=True)}

    assert rows[partner.id]["is_external"] is True
    staff = await make_worker("worker")
    rows = {row["id"]: row for row in await get_leaderboard_data(db, full_authority=True)}
    assert rows[staff.id]["is_external"] is False


# ---------------------------------------------------------------------------
# What his phone and his browser are told
# ---------------------------------------------------------------------------


async def test_he_lands_on_the_panel_at_rank_0(client, auth_cookie, partner):
    res = await client.get(SESSION, headers=auth_cookie(partner))
    assert res.status_code == 200, res.text
    answer = res.json()

    assert answer["rank"] == 0
    assert answer["is_external"] is True
    assert answer["landing"] == "control_panel"
    assert answer["sections"] == ["orders"]
    assert sorted(answer["permissions"]) == ["access_control_panel", "manage_orders"]


async def test_staff_is_told_it_is_staff(client, auth_cookie, make_worker, bundle):
    foreman = await make_worker("sub_admin")
    res = await client.get(SESSION, headers=auth_cookie(foreman))

    assert res.json()["is_external"] is False
    assert res.json()["landing"] == "cabinet"
