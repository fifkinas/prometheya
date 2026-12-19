"""The posts of «Інше», the accountant, and the key that assigns them («БХ-1», 13.11.2026).

The owner (07.11.2026): the shift lead and the group leader -- besides the
director and the programmer -- appoint the HR manager, the accountant and
whoever forms the orders; the accountant reads every card, changes none, and
pays a wage or takes it back.

So the HR manager, who registers everybody else, cannot make the accountant
who pays her: the three posts are given by `assign_office_posts`, asked at the
four doors the partner's key is asked at, and that key lifts the rank ladder for
those posts up to its holder's own rank -- the rank-4 group leader gives the
rank-4 «Бухгалтер» and takes it back. The partner's post stays the
programmer's.
"""

import importlib.util
from decimal import Decimal
from pathlib import Path

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import select, text

from core.errors import ForbiddenError
from core.permissions import (
    PERMISSION_CONDITIONS,
    PERMISSION_GROUPS,
    PERMISSION_LABELS,
    Permission,
    ordered_permissions,
)
from core.post_groups import NON_FLOOR_GROUPS, OFFICE_GROUP, POST_GROUP_LABELS, TRADE_GROUPS
from core.role_registry import BUILTIN_ROLES, refresh_roles, role_rank
from core.security import permissions_for
from core.spec_registry import refresh_specs
from core.timeutils import now_kyiv, today_kyiv
from database.models import Attendance, Role, RolePermission, Shift, Worker, WorkerPayRate
from main import CONSTRAINT_MESSAGES
from services import premium
from services.admin_authority import (
    EXTERNAL_POST_REFUSAL,
    OFFICE_POST_REFUSAL,
    PLAIN_POST_REFUSAL,
    SIGN_IN_FIRST_REFUSAL,
    assert_can_manage,
    can_manage,
    office_role_codes,
    role_grant_refusal,
)
from services.admin_posts import (
    OFFICE_DOOR_OFF_OFFICE,
    OFFICE_DOOR_ONLY_OFFICE,
    TRADE_DOOR_ONLY_POST,
)
from services.pay_rates import payroll_settings
from services.self_attendance import default_can_mark_self
from services.spec_order import spec_priority_map

pytestmark = [pytest.mark.asyncio, pytest.mark.db]

CARD = "/api/v1/admin/worker/{id}/specialization"
REGISTER = "/api/v1/admin/workers"
DIRECTORY = "/api/v1/admin/specializations"
PAY = "/api/v1/director/payments/worker/{id}"
VOID = "/api/v1/director/payments/payout/{id}"
PREMIUM = "/api/v1/director/premiums/worker/{id}"
PREMIUM_VOID = "/api/v1/director/premiums/payout/{id}/void"

LADDER_REFUSAL = "Не можна призначити роль, рівну вашій або вищу"
CARD_LADDER_REFUSAL = "Недостатньо прав: не можна редагувати профіль рівного або вищого за посадою"

VERSIONS = Path(__file__).resolve().parent.parent / "alembic" / "versions"


def load_migration():
    path = VERSIONS / "b8d4f2a6c913_office_posts_and_accountant.py"
    spec = importlib.util.spec_from_file_location("b8d4f2a6c913_office_posts", path)
    assert spec and spec.loader, path
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


MIGRATION = load_migration()


async def bundle_of(db, post: str) -> str:
    return (
        await db.execute(
            text("SELECT default_role_code FROM specializations WHERE code = :post"),
            {"post": post},
        )
    ).scalar_one()


@pytest.fixture
def auth_cookie(auth_cookie):
    """The suite's cookie, minted once per person: a request commits and
    expires every row the test holds, and the second cookie for the same
    actor would otherwise lazy-load him outside the event loop's greenlet."""
    minted: dict[int, dict] = {}

    def _cookie(worker):
        key = id(worker)
        if key not in minted:
            minted[key] = auth_cookie(worker)
        return minted[key]

    return _cookie


@pytest_asyncio.fixture
async def office(db) -> dict[str, str]:
    """The posts' bundles as the migration left them, live in both caches."""
    await refresh_roles(db)
    await refresh_specs(db)
    return {
        post: await bundle_of(db, post)
        for post in (
            "accountant",
            "hr_manager",
            "order_clerk",
            "order_manager",
            "group_leader",
            "solderer",
        )
    }


@pytest_asyncio.fixture
async def people(make_worker, office):
    """Everybody who holds the key, HR who does not, and a person who can
    already sign in as himself (M2-19-1) to receive a post."""
    return {
        "director": await make_worker("super_admin"),
        "programmer": await make_worker("programmer"),
        "shift_lead": await make_worker("shift_lead"),
        "group_leader": await make_worker(
            office["group_leader"], specialization="group_leader", tg_chat_id="1000001"
        ),
        "hr": await make_worker("hr"),
    }


async def a_person(make_worker, office, **kwargs) -> Worker:
    kwargs.setdefault("password_hash", "fixture-not-a-real-hash")
    kwargs.setdefault("tg_chat_id", "2000000")
    return await make_worker(office["solderer"], specialization="solderer", **kwargs)


async def fresh(db, worker_id: int) -> Worker:
    db.expire_all()
    return (await db.execute(select(Worker).where(Worker.id == worker_id))).scalar_one()


async def save_post(client, auth_cookie, actor, target_id: int, **body):
    return await client.put(CARD.format(id=target_id), json=body, headers=auth_cookie(actor))


# ---------------------------------------------------------------------------
# What the migration seeded
# ---------------------------------------------------------------------------


async def test_the_sixth_group_and_its_posts(db, office):
    rows = {
        row.code: row
        for row in (
            await db.execute(
                text(
                    "SELECT code, group_code, is_group_default FROM specializations "
                    "WHERE code IN ('accountant', 'hr_manager', 'order_clerk', 'order_manager')"
                )
            )
        ).all()
    }
    assert {code: row.group_code for code, row in rows.items()} == dict.fromkeys(rows, "office")
    assert len(rows) == 4
    # «Інше» has no default post: no internship ends in it.
    assert not any(row.is_group_default for row in rows.values())
    assert POST_GROUP_LABELS[OFFICE_GROUP] == "Інше"
    assert OFFICE_GROUP in NON_FLOOR_GROUPS and OFFICE_GROUP not in TRADE_GROUPS
    assert "«Інше»" in CONSTRAINT_MESSAGES["ck_specializations_group"]
    # The partner's bundle is the other key's; the three are this one's, and
    # since «Ж-13» (f5a2c8e1d473) the two engineers' posts stand in «Інше» too.
    engineers = set(
        (
            await db.execute(
                text(
                    "SELECT default_role_code FROM specializations "
                    "WHERE code IN ('industrial_engineer', 'product_engineer')"
                )
            )
        ).scalars()
    )
    assert len(engineers) == 2
    assert office_role_codes() == {
        office["accountant"],
        office["hr_manager"],
        office["order_clerk"],
        *engineers,
    }
    assert office["accountant"] == "accountant"


async def test_the_accountant_bundle_is_the_one_the_image_ships(db, office):
    record = BUILTIN_ROLES["accountant"]
    row = (
        await db.execute(
            text(
                "SELECT label_uk, rank, display_order, is_builtin, is_management, long_session, "
                "is_post_base, is_external, control_panel_sections FROM roles WHERE code = 'accountant'"
            )
        )
    ).one()
    assert (row.label_uk, row.rank, row.display_order) == (
        record.label_uk,
        record.rank,
        record.display_order,
    )
    assert (row.is_builtin, row.is_management, row.long_session) == (True, True, True)
    assert (row.is_post_base, row.is_external) == (False, False)
    assert (
        list(row.control_panel_sections)
        == list(record.control_panel_sections)
        == ["people", "payments"]
    )
    stored = (
        (
            await db.execute(
                text("SELECT permission_code FROM role_permissions WHERE role_code = 'accountant'")
            )
        )
        .scalars()
        .all()
    )
    shipped = [p.value for p in record.permissions]
    assert sorted(stored) == sorted(shipped) == sorted(MIGRATION.ACCOUNTANT_RIGHTS)
    assert shipped == [p.value for p in ordered_permissions(record.permissions)]
    # Nothing that writes a card.
    for right in (
        Permission.REGISTER_WORKERS,
        Permission.ARCHIVE_WORKERS,
        Permission.DELETE_WORKERS,
        Permission.ASSIGN_ROLES,
        Permission.MANAGE_ACCESSES,
        Permission.MANAGE_POSTS,
        Permission.ASSIGN_OFFICE_POSTS,
    ):
        assert right not in record.permissions


async def test_the_order_clerk_is_the_partners_post_minus_the_flag(db, office):
    row = (
        await db.execute(
            text(
                "SELECT rank, is_management, long_session, is_post_base, is_external, "
                "control_panel_sections FROM roles WHERE code = :code"
            ),
            {"code": office["order_clerk"]},
        )
    ).one()
    assert tuple(row)[:5] == (0, True, True, True, False)
    assert list(row.control_panel_sections) == ["orders"]
    stored = (
        await db.execute(
            text("SELECT permission_code FROM role_permissions WHERE role_code = :code"),
            {"code": office["order_clerk"]},
        )
    ).scalars()
    assert sorted(stored) == ["access_control_panel", "manage_orders"]


async def test_the_key_is_held_by_the_four_and_by_nobody_else_builtin(db, office):
    holders = set(
        (
            await db.execute(
                text("SELECT role_code FROM role_permissions WHERE permission_code = :right"),
                {"right": Permission.ASSIGN_OFFICE_POSTS.value},
            )
        ).scalars()
    )
    assert {"super_admin", "programmer", "shift_lead", office["group_leader"]} <= holders
    assert "hr" not in holders and office["hr_manager"] not in holders
    assert {
        code
        for code, role in BUILTIN_ROLES.items()
        if Permission.ASSIGN_OFFICE_POSTS in role.permissions
    } == set(MIGRATION.BUILTIN_HOLDERS)
    # A director or a shift lead appointed by post holds what his builtin twin holds.
    assert {await bundle_of(db, "director"), await bundle_of(db, "shift_supervisor")} <= holders


async def test_the_right_is_catalogued_beside_the_other_post_key():
    group = next(g for g in PERMISSION_GROUPS if Permission.ASSIGN_TRADE_POSTS in g.members)
    members = list(group.members)
    assert members[members.index(Permission.ASSIGN_TRADE_POSTS) + 1] == (
        Permission.ASSIGN_OFFICE_POSTS
    )
    assert sum(Permission.ASSIGN_OFFICE_POSTS in g.members for g in PERMISSION_GROUPS) == 1
    # «Ж-13» (P-239) widened the key past «Інше» to every post that is not plain.
    assert PERMISSION_LABELS[Permission.ASSIGN_OFFICE_POSTS] == "Призначає посади з правами"
    assert "поза цехом" in PERMISSION_CONDITIONS[Permission.ASSIGN_OFFICE_POSTS]


async def test_the_new_posts_read_right_after_hr_and_never_mark_themselves(db, office):
    ranks = await spec_priority_map(db)
    assert ranks["hr_manager"] < ranks["accountant"] < ranks["order_clerk"] < ranks["solderer"]
    assert default_can_mark_self("accountant") is False


# ---------------------------------------------------------------------------
# The key: given and taken back, outside the ladder for the three posts
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("giver", ["group_leader", "shift_lead", "director", "programmer"])
@pytest.mark.parametrize("post", ["accountant", "hr_manager", "order_clerk"])
async def test_every_holder_of_the_key_gives_the_post_and_takes_it_back(
    client, db, make_worker, auth_cookie, office, people, giver, post
):
    actor = people[giver]
    person = await a_person(make_worker, office)
    pid = person.id

    given = await save_post(client, auth_cookie, actor, pid, specialization=post)
    assert given.status_code == 200, given.text
    row = await fresh(db, pid)
    assert (row.specialization, row.system_role) == (post, office[post])

    back = await save_post(client, auth_cookie, actor, pid, specialization="solderer")
    assert back.status_code == 200, back.text
    row = await fresh(db, pid)
    assert (row.specialization, row.system_role) == ("solderer", office["solderer"])


async def test_the_journal_records_the_office_post_as_any_post_change(
    client, db, make_worker, auth_cookie, office, people
):
    from database.models import AdminActionLog

    person = await a_person(make_worker, office)
    pid = person.id
    res = await save_post(
        client, auth_cookie, people["group_leader"], pid, specialization="accountant"
    )
    assert res.status_code == 200, res.text
    lines = (
        (
            await db.execute(
                select(AdminActionLog.description).where(
                    AdminActionLog.admin_name == people["group_leader"].full_name
                )
            )
        )
        .scalars()
        .all()
    )
    assert any("Бухгалтер" in line or "accountant" in line for line in lines), lines


async def test_hr_is_refused_the_office_posts_at_the_card_with_the_sentence(
    client, db, make_worker, auth_cookie, office, people
):
    person = await a_person(make_worker, office)
    pid = person.id
    for post in ("accountant", "hr_manager", "order_clerk"):
        res = await save_post(client, auth_cookie, people["hr"], pid, specialization=post)
        assert res.status_code == 403, res.text
        # «Ж-13» (P-239): the rule of who gives which post answers first, with
        # its own sentence; «БХ-1»'s stays for a key-less holder of the rest.
        assert res.json()["detail"] == PLAIN_POST_REFUSAL
    assert (await fresh(db, pid)).specialization == "solderer"
    # Every plain post is still hers.
    res = await save_post(client, auth_cookie, people["hr"], pid, specialization="welder")
    assert res.status_code == 200, res.text


async def test_hr_is_refused_the_office_posts_at_registration_with_the_sentence(
    client, db, auth_cookie, office, people
):
    for post in ("accountant", "order_clerk"):
        res = await client.post(
            REGISTER,
            json={
                "full_name": f"Новий Офісний {post}",
                "specialization": post,
                "phone": "+380671234567",
            },
            headers=auth_cookie(people["hr"]),
        )
        assert res.status_code == 403, res.text
        assert res.json()["detail"] == PLAIN_POST_REFUSAL


async def test_registration_onto_an_equal_rank_office_post_waits_for_the_sign_in(
    client, db, auth_cookie, office, people
):
    """M2-19-1 at registration: a person being registered cannot sign in yet,
    so the rank-4 group leader's key does not mint a rank-4 «Бухгалтер» --
    register onto a floor post, then the post on the card after sign-in."""
    res = await client.post(
        REGISTER,
        json={
            "full_name": "Нова Бухгалтерка",
            "specialization": "accountant",
            "phone": "+380671234568",
        },
        headers=auth_cookie(people["group_leader"]),
    )
    assert res.status_code == 403, res.text
    assert res.json()["detail"] == SIGN_IN_FIRST_REFUSAL
    made = (
        await db.execute(select(Worker).where(Worker.full_name == "Нова Бухгалтерка"))
    ).scalar_one_or_none()
    assert made is None


async def test_strictly_below_the_key_registers_an_accountant(
    client, db, auth_cookie, office, people
):
    res = await client.post(
        REGISTER,
        json={
            "full_name": "Ще Одна Бухгалтерка",
            "specialization": "accountant",
            "phone": "+380671234569",
        },
        headers=auth_cookie(people["shift_lead"]),
    )
    assert res.status_code == 201, res.text
    made = (
        await db.execute(select(Worker).where(Worker.full_name == "Ще Одна Бухгалтерка"))
    ).scalar_one()
    assert made.system_role == "accountant"


async def test_the_key_opens_the_post_of_an_equal_and_nothing_else_on_her_card(
    client, db, make_worker, auth_cookie, office, people
):
    """The rank-4 group leader on a rank-4 accountant's card: the post, alone,
    back to a floor post -- and every other act stays the ladder's."""
    leader = people["group_leader"]
    clerk = await make_worker(
        "accountant",
        specialization="accountant",
        password_hash="fixture-not-a-real-hash",
        tg_chat_id="2000001",
    )
    cid, name = clerk.id, clerk.full_name

    assert not can_manage(leader, clerk)
    with pytest.raises(HTTPException) as refused:
        assert_can_manage(leader, clerk)
    assert refused.value.status_code == 403
    assert refused.value.detail == CARD_LADDER_REFUSAL
    for method, url in (
        ("POST", f"/api/v1/admin/worker/{cid}/reset-password"),
        ("DELETE", f"/api/v1/admin/worker/{cid}"),
        ("PUT", f"/api/v1/admin/worker/{cid}/permissions"),
        ("POST", f"/api/v1/admin/worker/{cid}/rights/apply-post-base"),
        ("DELETE", f"/api/v1/admin/workers/{cid}/photo"),
    ):
        res = await client.request(method, url, json={}, headers=auth_cookie(leader))
        assert res.status_code == 403, (method, url, res.text)

    mixed = await save_post(
        client, auth_cookie, leader, cid, specialization="solderer", full_name="Інше Ім'я"
    )
    assert mixed.status_code == 403, mixed.text
    assert mixed.json()["detail"] == CARD_LADDER_REFUSAL
    row = await fresh(db, cid)
    assert (row.specialization, row.full_name) == ("accountant", name)

    back = await save_post(client, auth_cookie, leader, cid, specialization="solderer")
    assert back.status_code == 200, back.text
    row = await fresh(db, cid)
    assert (row.specialization, row.system_role) == ("solderer", office["solderer"])


async def key_only_holder(db, make_worker, code: str, rank: int) -> Worker:
    """A person whose bundle holds the office key and no other right."""
    db.add(
        Role(
            code=code,
            label_uk="Офісні посади",
            rank=rank,
            display_order=96,
            is_builtin=False,
            is_management=False,
            long_session=False,
            is_post_base=False,
        )
    )
    db.add(RolePermission(role_code=code, permission_code=Permission.ASSIGN_OFFICE_POSTS.value))
    await db.flush()
    await refresh_roles(db)
    return await make_worker(code)


async def test_the_key_alone_assigns_only_the_office_posts(
    client, db, make_worker, auth_cookie, office
):
    holder = await key_only_holder(db, make_worker, "post_9201", rank=2)
    person = await a_person(make_worker, office)
    pid = person.id

    other = await save_post(client, auth_cookie, holder, pid, specialization="welder")
    assert other.status_code == 403, other.text
    assert other.json()["detail"] == OFFICE_DOOR_ONLY_OFFICE

    wider = await save_post(
        client, auth_cookie, holder, pid, specialization="order_clerk", full_name="Інше Ім'я"
    )
    assert wider.status_code == 403, wider.text
    assert wider.json()["detail"] == TRADE_DOOR_ONLY_POST

    office_post = await save_post(client, auth_cookie, holder, pid, specialization="order_clerk")
    assert office_post.status_code == 200, office_post.text
    assert (await fresh(db, pid)).system_role == office["order_clerk"]

    # Off «Інше» the key alone does not reach, even back to a floor post.
    off = await save_post(client, auth_cookie, holder, pid, specialization="welder")
    assert off.status_code == 403, off.text
    assert off.json()["detail"] == OFFICE_DOOR_OFF_OFFICE
    row = await fresh(db, pid)
    assert (row.specialization, row.system_role) == ("order_clerk", office["order_clerk"])


async def test_the_key_alone_cannot_launder_a_post_through_the_office(
    client, db, make_worker, auth_cookie, office
):
    # The two-step path the key alone used to open: a floor person onto an
    # office post, then off it onto any post strictly below the holder's rank.
    # No seeded post wears «Бригадир» (`sub_admin`) itself, so the target is
    # «Груп лідер», the highest-rank non-office post below rank 5.
    holder = await key_only_holder(db, make_worker, "post_9202", rank=5)
    person = await a_person(make_worker, office)
    pid = person.id

    onto = await save_post(client, auth_cookie, holder, pid, specialization="order_clerk")
    assert onto.status_code == 200, onto.text

    between = await save_post(client, auth_cookie, holder, pid, specialization="accountant")
    assert between.status_code == 200, between.text
    row = await fresh(db, pid)
    assert (row.specialization, row.system_role) == ("accountant", office["accountant"])

    off = await save_post(client, auth_cookie, holder, pid, specialization="group_leader")
    assert off.status_code == 403, off.text
    assert off.json()["detail"] == OFFICE_DOOR_OFF_OFFICE
    row = await fresh(db, pid)
    assert (row.specialization, row.system_role) == ("accountant", office["accountant"])


async def test_only_the_programmer_gives_the_partners_post(
    client, db, make_worker, auth_cookie, office, people
):
    person = await a_person(make_worker, office)
    pid = person.id
    for giver in ("group_leader", "shift_lead", "director"):
        res = await save_post(
            client, auth_cookie, people[giver], pid, specialization="order_manager"
        )
        assert res.status_code == 403, (giver, res.text)
        assert res.json()["detail"] == EXTERNAL_POST_REFUSAL
    res = await save_post(
        client, auth_cookie, people["programmer"], pid, specialization="order_manager"
    )
    assert res.status_code == 200, res.text


async def test_the_ladder_still_refuses_the_group_leader_everything_else_at_his_rank(
    client, db, make_worker, auth_cookie, office, people
):
    leader = people["group_leader"]
    person = await a_person(make_worker, office)
    pid = person.id

    # «HR-Менеджер» the builtin bundle is no office post's: the ladder answers.
    assert role_grant_refusal(leader, person, "hr") == LADDER_REFUSAL
    for post in ("director", "shift_supervisor"):
        res = await save_post(client, auth_cookie, leader, pid, specialization=post)
        assert res.status_code == 403, res.text
    # A card at his rank that wears no office post stays closed to him.
    assert not can_manage(leader, people["hr"])


async def test_the_key_never_reaches_above_its_holders_own_rank(db, make_worker, office, people):
    person = await a_person(make_worker, office)
    assert role_grant_refusal(people["group_leader"], person, "accountant") is None

    await db.execute(text("UPDATE roles SET rank = 5 WHERE code = 'accountant'"))
    await refresh_roles(db)
    assert role_rank("accountant") == 5
    assert role_grant_refusal(people["group_leader"], person, "accountant") == LADDER_REFUSAL
    assert role_grant_refusal(people["shift_lead"], person, "accountant") is None


async def test_an_equal_grant_lands_only_on_somebody_who_can_sign_in(
    db, make_worker, office, people
):
    newcomer = await make_worker(office["solderer"], specialization="solderer")
    refusal = role_grant_refusal(people["group_leader"], newcomer, "accountant")
    assert refusal is not None and refusal.startswith("Спершу людина має")
    # Strictly below, the shift lead's grant is the ordinary one.
    assert role_grant_refusal(people["shift_lead"], newcomer, "accountant") is None


TELEGRAM_FIRST_REFUSAL = "Спершу людина має прив'язати Telegram - лише тоді їй можна дати цю роль"


async def test_an_equal_office_post_waits_for_telegram_on_a_person_with_a_password(
    client, db, make_worker, auth_cookie, office, people
):
    """«Ж-15» D4: M2-19-1's second half, on the card. A person who signs in with
    a password and has no Telegram bound cannot be moved by the rank-4 group
    leader onto the rank-4 «Бухгалтер»: the key's reach asks `sign_in_refusal`,
    whose second sentence says to bind Telegram first, and nothing is written."""
    leader = people["group_leader"]
    person = await a_person(make_worker, office, tg_chat_id=None)
    pid = person.id
    assert person.password_hash and not person.tg_chat_id
    assert role_grant_refusal(leader, person, "accountant") == TELEGRAM_FIRST_REFUSAL

    res = await save_post(client, auth_cookie, leader, pid, specialization="accountant")

    assert res.status_code == 403, res.text
    assert res.json()["detail"] == TELEGRAM_FIRST_REFUSAL
    row = await fresh(db, pid)
    assert (row.specialization, row.system_role) == ("solderer", office["solderer"])


async def test_the_bundles_rights_are_the_keys_too(db, make_worker, office):
    from types import SimpleNamespace

    from services.role_service import update_role

    await refresh_roles(db)
    keyless = await make_worker("super_admin")
    keyless.revoked_permissions = [Permission.ASSIGN_OFFICE_POSTS.value]
    await db.flush()
    with pytest.raises(ForbiddenError) as refused:
        await update_role(
            db,
            office["order_clerk"],
            SimpleNamespace(
                label="Інша назва",
                rank=None,
                permissions=None,
                is_management=None,
                long_session=None,
            ),
            keyless,
            allow_post_base=True,
        )
    assert str(refused.value.detail) == OFFICE_POST_REFUSAL


# ---------------------------------------------------------------------------
# The picker's payload
# ---------------------------------------------------------------------------


async def test_the_directory_ships_the_headings_the_key_and_the_reason(
    client, auth_cookie, office, people
):
    hr = await client.get(DIRECTORY, headers=auth_cookie(people["hr"]))
    assert hr.status_code == 200, hr.text
    body = hr.json()
    assert [h["key"] for h in body["headings"]] == [
        "solderer",
        "welder",
        "handyman",
        "feeder",
        "trainee",
        "management",
        "office",
        "none",
    ]
    assert body["assigns_office"] is False
    assert body["office_note"] == "призначає керівник зміни або груп-лідер"
    posts = {row["value"]: row for row in body["data"]}
    assert (posts["accountant"]["heading"], posts["accountant"]["office"]) == ("office", True)
    assert (posts["order_manager"]["heading"], posts["order_manager"]["office"]) == (
        "office",
        False,
    )
    assert posts["solderer"]["office"] is False

    leader = await client.get(DIRECTORY, headers=auth_cookie(people["group_leader"]))
    assert leader.json()["assigns_office"] is True


# ---------------------------------------------------------------------------
# The accountant: reads every card, pays and takes back, writes no card
# ---------------------------------------------------------------------------


@pytest_asyncio.fixture
async def accountant(make_worker, office):
    return await make_worker("accountant", specialization="accountant")


async def test_the_accountant_reads_the_people_and_a_card(
    client, make_worker, auth_cookie, office, accountant
):
    person = await a_person(make_worker, office)
    for url in (
        "/api/v1/admin/leaderboard",
        f"/api/v1/admin/worker/{person.id}/pay-rate",
    ):
        res = await client.get(url, headers=auth_cookie(accountant))
        assert res.status_code == 200, (url, res.text)
    # «Ж-14»: the card's journal asks for a journal right beside VIEW_ALL_LOGS,
    # and her bundle holds neither; the card never drew her that tab.
    res = await client.get(
        f"/api/v1/admin/worker/{person.id}/journal", headers=auth_cookie(accountant)
    )
    assert res.status_code == 403, res.text


async def test_the_accountant_is_refused_every_people_write(
    client, make_worker, auth_cookie, office, accountant
):
    person = await a_person(make_worker, office)
    for method, url in (
        ("POST", REGISTER),
        ("PUT", CARD.format(id=person.id)),
        ("PUT", f"/api/v1/admin/worker/{person.id}/role"),
        ("PUT", f"/api/v1/admin/worker/{person.id}/permissions"),
        ("POST", f"/api/v1/admin/worker/{person.id}/rights/apply-post-base"),
        ("DELETE", f"/api/v1/admin/worker/{person.id}"),
        ("POST", f"/api/v1/admin/worker/{person.id}/restore"),
        ("DELETE", f"/api/v1/admin/workers/{person.id}/photo"),
    ):
        res = await client.request(method, url, json={}, headers=auth_cookie(accountant))
        assert res.status_code == 403, (method, url, res.text)
    rights = permissions_for(accountant)
    assert Permission.EXPORT_SALARY in rights and Permission.REGISTER_WORKERS not in rights


async def test_the_accountant_pays_a_day_and_takes_it_back(
    client, db, make_worker, auth_cookie, office, accountant
):
    foreman = await make_worker("sub_admin")
    person = await make_worker("worker", specialization="solderer")
    day = today_kyiv().fromordinal(today_kyiv().toordinal() - 2)
    shift = Shift(foreman_id=foreman.id, date=day, status="closed", submitted_at=now_kyiv())
    db.add(shift)
    await db.flush()
    db.add(
        Attendance(
            shift_id=shift.id,
            worker_id=person.id,
            is_present=True,
            hours=8,
            minutes=0,
            spec_code="solderer",
        )
    )
    await db.flush()

    paid = await client.post(
        PAY.format(id=person.id),
        json={"work_dates": [day.isoformat()]},
        headers=auth_cookie(accountant),
    )
    assert paid.status_code == 200, paid.text
    voided = await client.delete(
        VOID.format(id=paid.json()["payout_id"]), headers=auth_cookie(accountant)
    )
    assert voided.status_code == 200, voided.text


async def test_the_accountant_pays_a_premium_and_takes_it_back(
    client, db, make_worker, auth_cookie, office, accountant
):
    from test_premium import a_day, ago

    person = await make_worker("worker", specialization="welder")
    foreman = await make_worker("sub_admin")
    db.add(WorkerPayRate(worker_id=person.id, amount=Decimal("150"), valid_from=ago(90)))
    row = await payroll_settings(db)
    row.premium_from = ago(30)
    row.premium_coefficient = Decimal("1.30")
    row.piece_bonus_threshold = 105
    await db.flush()
    await a_day(db, foreman, person, ago(1), norm=10, packs=12)
    expected = (await premium.person(db, person.id, ago(1)))["period"]["amount"]

    paid = await client.post(
        PREMIUM.format(id=person.id),
        json={"date_to": ago(1).isoformat(), "expected_amount": expected},
        headers=auth_cookie(accountant),
    )
    assert paid.status_code == 200, paid.text
    receipt = paid.json()["data"]["receipt"]["id"]
    voided = await client.post(
        PREMIUM_VOID.format(id=receipt),
        json={"reason": "не той день"},
        headers=auth_cookie(accountant),
    )
    assert voided.status_code == 200, voided.text


# ---------------------------------------------------------------------------
# The migration: down, up again, and the refusal
# ---------------------------------------------------------------------------


async def downgrade(db) -> None:
    await db.run_sync(lambda session: MIGRATION.run_downgrade(session.connection()))


async def upgrade(db) -> None:
    await db.run_sync(lambda session: MIGRATION.run_upgrade(session.connection()))


async def one(db, sql: str, **params):
    return (await db.execute(text(sql), params)).scalar()


async def test_the_migration_goes_down_and_up_again(db):
    await downgrade(db)
    assert (
        await one(db, "SELECT group_code FROM specializations WHERE code = 'hr_manager'")
        == "management"
    )
    assert (
        await one(db, "SELECT group_code FROM specializations WHERE code = 'order_manager'") is None
    )
    assert (
        await one(
            db, "SELECT count(*) FROM specializations WHERE code IN ('accountant', 'order_clerk')"
        )
        == 0
    )
    assert await one(db, "SELECT count(*) FROM roles WHERE code = 'accountant'") == 0
    assert (
        await one(
            db,
            "SELECT count(*) FROM role_permissions WHERE permission_code = 'assign_office_posts'",
        )
        == 0
    )
    with pytest.raises(Exception, match="ck_specializations_group"):
        async with db.begin_nested():
            await db.execute(
                text("UPDATE specializations SET group_code = 'office' WHERE code = 'packer'")
            )

    await upgrade(db)
    assert (
        await one(db, "SELECT group_code FROM specializations WHERE code = 'hr_manager'")
        == "office"
    )
    assert (
        await one(db, "SELECT default_role_code FROM specializations WHERE code = 'accountant'")
        == "accountant"
    )
    assert await one(db, "SELECT count(*) FROM specializations WHERE code = 'order_clerk'") == 1
    assert (
        await one(
            db,
            "SELECT count(*) FROM role_permissions WHERE permission_code = 'assign_office_posts'",
        )
        >= 4
    )
    # A second run changes nothing.
    await upgrade(db)
    assert await one(db, "SELECT count(*) FROM specializations WHERE code = 'order_clerk'") == 1


async def test_the_downgrade_refuses_while_somebody_wears_the_accountant(db, make_worker, office):
    await make_worker("accountant", specialization="accountant")
    with pytest.raises(RuntimeError, match=r"1 worker\(s\) wear"):
        await downgrade(db)
    assert await one(db, "SELECT count(*) FROM roles WHERE code = 'accountant'") == 1
