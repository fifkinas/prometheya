"""HR gives plain posts only, the key opens the rest («Ж-13», P-239, 18.12.2026).

The owner: the HR manager appoints the shop-floor posts; a post that hands out
rights in the system is given by the shift lead, the group leader, the director
or the programmer. One function decides every door
(`services/admin_authority.post_grant_refusal`); these tests walk the doors by
actor -- HR shaped as the plant has her (the builtin `hr` after the migration),
a foreman, the group leader (rank 4, with the key), the shift lead, the
director and the programmer -- and by the kind of post on either side.
"""

import importlib.util
from datetime import timedelta
from pathlib import Path

import pytest
import pytest_asyncio
from sqlalchemy import select, text

from core.permissions import PERMISSION_CONDITIONS, PERMISSION_LABELS, Permission
from core.role_registry import BUILTIN_ROLES, refresh_roles
from core.spec_registry import refresh_specs
from core.timeutils import now_kyiv, today_kyiv
from database.models import RolePermission, TraineePromotion, Worker, WorkerSession
from services.admin_authority import (
    PLAIN_PERSON_REFUSAL,
    PLAIN_POST_REFUSAL,
    POST_GROUP_KEY_REFUSAL,
    PRESENT_POST_NOTE,
    PRESENT_POST_REFUSAL,
    UPWARD_GRANTABLE_ROLES,
    is_plain_person,
    is_plain_post,
    post_grant_refusal,
    role_grant_refusal,
)

pytestmark = [pytest.mark.asyncio, pytest.mark.db]

REGISTER = "/api/v1/admin/workers"
CARD = "/api/v1/admin/worker/{id}/specialization"
ROLE = "/api/v1/admin/worker/{id}/role"
PERMISSIONS = "/api/v1/admin/worker/{id}/permissions"
POST_BASE = "/api/v1/admin/worker/{id}/rights/apply-post-base"
ROLES = "/api/v1/admin/roles"
DIRECTORY = "/api/v1/admin/specializations"
POSTS = "/api/v1/admin/specializations"
PROMOTIONS = "/api/v1/admin/trainee-promotions"
RESOLVE = "/api/v1/admin/trainee-promotions/{id}/resolve"

VERSIONS = Path(__file__).resolve().parent.parent / "alembic" / "versions"


def load_migration():
    path = VERSIONS / "f5a2c8e1d473_hr_gives_plain_posts_only.py"
    spec = importlib.util.spec_from_file_location("f5a2c8e1d473_plain_posts", path)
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
    """One cookie per person: a request commits and expires every row the test
    holds, and a second cookie would lazy-load the actor outside the loop."""
    minted: dict[int, dict] = {}

    def _cookie(worker):
        if id(worker) not in minted:
            minted[id(worker)] = auth_cookie(worker)
        return minted[id(worker)]

    return _cookie


@pytest_asyncio.fixture
async def posts(db) -> dict[str, str]:
    """The posts' bundles as the migrations left them, live in both caches."""
    await refresh_roles(db)
    await refresh_specs(db)
    return {
        post: await bundle_of(db, post)
        for post in (
            "solderer",
            "welder",
            "senior_welder",
            "group_leader",
            "hr_manager",
            "accountant",
            "director",
            "programmer",
            "trainee",
        )
    }


@pytest_asyncio.fixture
async def actors(make_worker, posts, auth_cookie):
    people = {
        "hr": await make_worker("hr"),
        "foreman": await make_worker("sub_admin"),
        "group_leader": await make_worker(
            posts["group_leader"], specialization="group_leader", tg_chat_id="1300001"
        ),
        "shift_lead": await make_worker("shift_lead"),
        "director": await make_worker("super_admin"),
        "programmer": await make_worker("programmer"),
    }
    # Minted now, while every row is loaded: a request commits and expires them.
    for person in people.values():
        auth_cookie(person)
    return people


async def on_post(make_worker, posts, post: str, *, bundle: str | None = None, **kw) -> Worker:
    """A person on `post`, wearing its own bundle unless told otherwise; able to
    sign in as themselves, so M2-19-1 is never the reason for an answer."""
    kw.setdefault("password_hash", "fixture-not-a-real-hash")
    kw.setdefault("tg_chat_id", "1300002")
    return await make_worker(bundle or posts[post], specialization=post, **kw)


async def fresh(db, worker_id: int) -> Worker:
    db.expire_all()
    return (await db.execute(select(Worker).where(Worker.id == worker_id))).scalar_one()


async def register(client, auth_cookie, actor, post: str, **extra):
    return await client.post(
        REGISTER,
        json={"full_name": f"Новенький Вигаданий {post}", "specialization": post, **extra},
        headers=auth_cookie(actor),
    )


async def move(client, auth_cookie, actor, person_id: int, post: str):
    return await client.put(
        CARD.format(id=person_id), json={"specialization": post}, headers=auth_cookie(actor)
    )


# ---------------------------------------------------------------------------
# 1. Registration
# ---------------------------------------------------------------------------


async def test_hr_registers_onto_a_plain_post(client, db, auth_cookie, posts, actors):
    res = await register(client, auth_cookie, actors["hr"], "solderer")

    assert res.status_code == 201, res.text


@pytest.mark.parametrize("post", ["senior_welder", "hr_manager", "accountant", "director"])
async def test_hr_is_refused_a_senior_office_or_management_post_at_registration(
    client, auth_cookie, posts, actors, post
):
    res = await register(client, auth_cookie, actors["hr"], post, phone="+380671230001")

    assert res.status_code == 403, res.text
    assert res.json()["detail"] == PLAIN_POST_REFUSAL


async def test_a_named_bundle_is_not_a_door_at_registration(client, db, auth_cookie, posts, actors):
    """The registration form has no bundle field: a request naming one is read
    without it, and the person lands on the post's own plain bundle."""
    res = await register(client, auth_cookie, actors["hr"], "welder", system_role="sub_admin")

    assert res.status_code == 201, res.text
    person = await fresh(db, res.json()["worker"]["id"])
    assert person.system_role == posts["welder"]


async def test_the_rule_refuses_her_a_bundle_that_is_not_the_posts_own(db, posts, actors):
    assert (
        post_grant_refusal(actors["hr"], None, new_post="welder", new_role="sub_admin")
        == PLAIN_POST_REFUSAL
    )
    # Another plain bundle is still not the post's own.
    assert (
        post_grant_refusal(actors["hr"], None, new_post="welder", new_role=posts["solderer"])
        == PLAIN_POST_REFUSAL
    )
    assert (
        post_grant_refusal(actors["hr"], None, new_post="welder", new_role=posts["welder"]) is None
    )


# ---------------------------------------------------------------------------
# 2. The card
# ---------------------------------------------------------------------------


async def test_hr_moves_a_welder_to_a_solderer(client, db, make_worker, auth_cookie, posts, actors):
    person = await on_post(make_worker, posts, "welder")

    res = await move(client, auth_cookie, actors["hr"], person.id, "solderer")

    assert res.status_code == 200, res.text
    assert (await fresh(db, person.id)).specialization == "solderer"


async def test_hr_may_not_make_a_welder_senior(client, db, make_worker, auth_cookie, posts, actors):
    person = await on_post(make_worker, posts, "welder")

    res = await move(client, auth_cookie, actors["hr"], person.id, "senior_welder")

    assert res.status_code == 403, res.text
    assert res.json()["detail"] == PLAIN_POST_REFUSAL
    assert (await fresh(db, person.id)).specialization == "welder"


async def test_nor_move_a_senior_down_to_welder(
    client, db, make_worker, auth_cookie, posts, actors
):
    person = await on_post(make_worker, posts, "senior_welder")

    res = await move(client, auth_cookie, actors["hr"], person.id, "welder")

    assert res.status_code == 403, res.text
    assert res.json()["detail"] == PRESENT_POST_REFUSAL
    assert (await fresh(db, person.id)).specialization == "senior_welder"


async def test_nor_move_a_welder_who_wears_a_richer_bundle_by_a_separate_role(
    client, db, make_worker, auth_cookie, posts, actors
):
    person = await on_post(make_worker, posts, "welder", bundle="senior")

    res = await move(client, auth_cookie, actors["hr"], person.id, "solderer")

    assert res.status_code == 403, res.text
    assert res.json()["detail"] == PRESENT_POST_REFUSAL
    assert (await fresh(db, person.id)).system_role == "senior"


async def test_a_foreman_without_the_key_is_narrowed_exactly_as_she_is(
    client, db, make_worker, auth_cookie, posts, actors
):
    person = await on_post(make_worker, posts, "welder")

    res = await move(client, auth_cookie, actors["foreman"], person.id, "senior_welder")

    assert res.status_code == 403, res.text
    assert res.json()["detail"] == PLAIN_POST_REFUSAL


# ---------------------------------------------------------------------------
# 3. The doors behind assign_roles are closed to her
# ---------------------------------------------------------------------------


async def test_assign_roles_left_her_bundle():
    assert Permission.ASSIGN_ROLES not in BUILTIN_ROLES["hr"].permissions


async def test_hr_is_refused_every_door_behind_assign_roles(
    client, db, make_worker, auth_cookie, posts, actors
):
    person = await on_post(make_worker, posts, "welder")
    hr = auth_cookie(actors["hr"])

    answers = [
        await client.put(ROLE.format(id=person.id), json={"system_role": "worker"}, headers=hr),
        await client.put(
            PERMISSIONS.format(id=person.id),
            json={"permission": "print_labels", "enabled": True},
            headers=hr,
        ),
        await client.post(POST_BASE.format(id=person.id), headers=hr),
        await client.get(ROLES, headers=hr),
        await client.get(PERMISSIONS.format(id=person.id), headers=hr),
    ]

    assert [a.status_code for a in answers] == [403] * 5, [a.text for a in answers]
    assert (await fresh(db, person.id)).system_role == posts["welder"]


async def test_the_role_route_asks_the_rule_of_a_holder_without_the_key(
    client, db, make_worker, auth_cookie, posts
):
    """ASSIGN_ROLES ticked by hand onto a bundle without the key opens the
    route, and the route still refuses a bundle that is not plain."""
    keeper = await make_worker("sub_admin", granted_permissions=["assign_roles"])
    person = await on_post(make_worker, posts, "welder")

    res = await client.put(
        ROLE.format(id=person.id), json={"system_role": "senior"}, headers=auth_cookie(keeper)
    )

    assert res.status_code == 403, res.text
    assert res.json()["detail"] == PLAIN_POST_REFUSAL


# ---------------------------------------------------------------------------
# 4. The key and the ladder
# ---------------------------------------------------------------------------


async def test_the_group_leader_gives_a_senior_post(
    client, db, make_worker, auth_cookie, posts, actors
):
    person = await on_post(make_worker, posts, "welder")

    res = await move(client, auth_cookie, actors["group_leader"], person.id, "senior_welder")

    assert res.status_code == 200, res.text
    assert (await fresh(db, person.id)).system_role == posts["senior_welder"]


@pytest.mark.parametrize("post", ["hr_manager", "accountant"])
async def test_the_group_leader_is_refused_a_rank_four_post_by_the_ladder(
    client, db, make_worker, auth_cookie, posts, actors, post
):
    """Rank 4 is his own. At registration the ladder refuses it outright; on a
    card «БХ-1»'s reach lets an equal office post land only on somebody who
    can already sign in as themselves (M2-19-1), so a card that cannot is
    refused."""
    res = await register(client, auth_cookie, actors["group_leader"], post, phone="+380671230002")
    assert res.status_code == 403, res.text

    newcomer = await make_worker(posts["solderer"], specialization="solderer")
    res = await move(client, auth_cookie, actors["group_leader"], newcomer.id, post)
    assert res.status_code == 403, res.text
    assert (await fresh(db, newcomer.id)).specialization == "solderer"


async def test_the_shift_lead_gives_the_hr_post(
    client, db, make_worker, auth_cookie, posts, actors
):
    person = await on_post(make_worker, posts, "solderer")

    res = await move(client, auth_cookie, actors["shift_lead"], person.id, "hr_manager")

    assert res.status_code == 200, res.text
    assert (await fresh(db, person.id)).system_role == posts["hr_manager"]


@pytest.mark.parametrize("actor", ["director", "programmer"])
async def test_the_top_gives_a_senior_post(
    client, db, make_worker, auth_cookie, posts, actors, actor
):
    person = await on_post(make_worker, posts, "solderer")

    res = await move(client, auth_cookie, actors[actor], person.id, "senior_welder")

    assert res.status_code == 200, res.text


# ---------------------------------------------------------------------------
# 5. The exception of 27.08.2026 is gone
# ---------------------------------------------------------------------------


async def test_nobody_grants_upward_any_more():
    assert UPWARD_GRANTABLE_ROLES == {}


async def test_no_path_lets_hr_give_the_programmer(
    client, db, make_worker, auth_cookie, posts, actors
):
    engineer = await on_post(make_worker, posts, "solderer")
    hr = actors["hr"]

    assert role_grant_refusal(hr, engineer, "programmer") is not None
    by_role = await client.put(
        ROLE.format(id=engineer.id), json={"system_role": "programmer"}, headers=auth_cookie(hr)
    )
    by_card = await move(client, auth_cookie, hr, engineer.id, "programmer")
    by_form = await register(client, auth_cookie, hr, "programmer", phone="+380671230003")

    assert [by_role.status_code, by_card.status_code, by_form.status_code] == [403, 403, 403]
    assert by_card.json()["detail"] == PLAIN_POST_REFUSAL
    assert (await fresh(db, engineer.id)).system_role == posts["solderer"]


# ---------------------------------------------------------------------------
# 6. The trainee promotions
# ---------------------------------------------------------------------------


async def test_hr_promotes_a_trainee_onto_plain_posts_only(
    client, db, make_worker, auth_cookie, posts, actors
):
    # A floor post whose bundle carries a right above the worker's set: rank 0,
    # in a trade group, and still not plain.
    made = await client.post(
        POSTS,
        json={"name": "Контролер якості", "group_code": "welder", "rights_from_post": "welder"},
        headers=auth_cookie(actors["director"]),
    )
    assert made.status_code == 201, made.text
    inspector = made.json()["data"]["value"]
    db.add(
        RolePermission(role_code=await bundle_of(db, inspector), permission_code="view_production")
    )
    await db.execute(
        text(
            "UPDATE specializations SET trainee_next_posts = ARRAY['welder', :p] WHERE code = 'trainee'"
        ),
        {"p": inspector},
    )
    trainee = await make_worker(posts["trainee"], specialization="trainee")
    promotion = TraineePromotion(
        worker_id=trainee.id,
        worker_name=trainee.full_name,
        spec_code="trainee",
        qualifying_days=5,
        ended_on=today_kyiv() - timedelta(days=1),
    )
    db.add(promotion)
    await db.flush()
    await refresh_roles(db)
    # Read now: every request below commits and expires the rows held here.
    promotion_id, trainee_id = promotion.id, trainee.id

    async def offered(actor) -> list[str]:
        res = await client.get(PROMOTIONS, headers=auth_cookie(actor))
        assert res.status_code == 200, res.text
        row = next(r for r in res.json() if r["id"] == promotion_id)
        return [c["code"] for c in row["choices"]]

    assert await offered(actors["hr"]) == ["welder"]
    assert inspector in await offered(actors["director"])

    refused = await client.post(
        RESOLVE.format(id=promotion_id),
        json={"chosen_spec": inspector},
        headers=auth_cookie(actors["hr"]),
    )
    assert refused.status_code in (403, 422), refused.text
    assert (await fresh(db, trainee_id)).specialization == "trainee"

    done = await client.post(
        RESOLVE.format(id=promotion_id),
        json={"chosen_spec": "welder"},
        headers=auth_cookie(actors["hr"]),
    )
    assert done.status_code == 200, done.text
    assert (await fresh(db, trainee_id)).specialization == "welder"


# ---------------------------------------------------------------------------
# 7. The directory the pickers read
# ---------------------------------------------------------------------------


async def test_the_directory_says_what_each_reader_may_give(client, auth_cookie, posts, actors):
    def assignable(res) -> dict[str, bool]:
        assert res.status_code == 200, res.text
        return {row["value"]: row["assignable"] for row in res.json()["data"]}

    hr = assignable(await client.get(DIRECTORY, headers=auth_cookie(actors["hr"])))
    leader = assignable(await client.get(DIRECTORY, headers=auth_cookie(actors["group_leader"])))

    assert hr["solderer"] is True and hr["welder"] is True
    for post in ("senior_welder", "group_leader", "hr_manager", "accountant", "director"):
        assert hr[post] is False, post
    # Every post is still NAMED for her: rosters draw their labels from here.
    assert set(hr) == set(leader)
    assert all(leader.values())
    res = await client.get(DIRECTORY, headers=auth_cookie(actors["hr"]))
    assert res.json()["present_post_note"] == PRESENT_POST_NOTE


# ---------------------------------------------------------------------------
# 8. The dictionary cannot open what the rule closed
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("group", ["management", "office"])
async def test_hr_creates_no_post_in_management_or_office(client, auth_cookie, actors, group):
    res = await client.post(
        POSTS,
        json={"name": f"Нова посада {group}", "group_code": group},
        headers=auth_cookie(actors["hr"]),
    )

    assert res.status_code == 403, res.text
    assert res.json()["detail"] == POST_GROUP_KEY_REFUSAL


async def test_hr_moves_no_post_into_or_out_of_office(client, db, auth_cookie, actors):
    def spec_id(code: str):
        return text("SELECT id FROM specializations WHERE code = :c").bindparams(c=code)

    welder_id = (await db.execute(spec_id("welder"))).scalar_one()
    accountant_id = (await db.execute(spec_id("accountant"))).scalar_one()
    hr = auth_cookie(actors["hr"])

    into = await client.put(f"{POSTS}/{welder_id}", json={"group_code": "office"}, headers=hr)
    out = await client.put(f"{POSTS}/{accountant_id}", json={"group_code": "welder"}, headers=hr)

    assert into.status_code == 403, into.text
    assert out.status_code == 403, out.text
    assert into.json()["detail"] == POST_GROUP_KEY_REFUSAL


async def test_a_trade_post_cloned_from_a_plain_one_is_hers(client, db, auth_cookie, posts, actors):
    made = await client.post(
        POSTS,
        json={"name": "Зварник другий", "group_code": "welder", "rights_from_post": "welder"},
        headers=auth_cookie(actors["hr"]),
    )
    assert made.status_code == 201, made.text
    code = made.json()["data"]["value"]
    await refresh_roles(db)
    await refresh_specs(db)

    assert is_plain_post(code)
    res = await register(client, auth_cookie, actors["hr"], code)
    assert res.status_code == 201, res.text


async def test_a_post_cloned_from_a_richer_one_is_not(client, db, auth_cookie, posts, actors):
    made = await client.post(
        POSTS,
        json={
            "name": "Зварник старший другий",
            "group_code": "welder",
            "rights_from_post": "senior_welder",
        },
        headers=auth_cookie(actors["director"]),
    )
    assert made.status_code == 201, made.text
    code = made.json()["data"]["value"]
    await refresh_roles(db)
    await refresh_specs(db)

    assert not is_plain_post(code)
    res = await register(client, auth_cookie, actors["hr"], code)
    assert res.status_code == 403, res.text


async def test_a_right_ticked_onto_a_floor_post_takes_it_out_of_her_hands(
    client, db, auth_cookie, posts, actors
):
    db.add(RolePermission(role_code=posts["solderer"], permission_code="view_production"))
    await db.flush()

    res = await register(client, auth_cookie, actors["hr"], "solderer")

    assert res.status_code == 403, res.text
    assert res.json()["detail"] == PLAIN_POST_REFUSAL


# ---------------------------------------------------------------------------
# 9. The key's words and the migration
# ---------------------------------------------------------------------------


async def test_the_key_is_relabelled_with_its_condition():
    assert PERMISSION_LABELS[Permission.ASSIGN_OFFICE_POSTS] == "Призначає посади з правами"
    assert PERMISSION_CONDITIONS[Permission.ASSIGN_OFFICE_POSTS] == (
        "Усі посади поза цехом і ті, чий набір прав більший за робітничий; "
        "не вище за власний рівень."
    )


async def upgrade(db) -> None:
    await db.run_sync(lambda session: MIGRATION.run_upgrade(session.connection()))


async def downgrade(db) -> None:
    await db.run_sync(lambda session: MIGRATION.run_downgrade(session.connection()))


async def holds_assign_roles(db, code: str) -> bool:
    return bool(
        (
            await db.execute(
                text(
                    "SELECT count(*) FROM role_permissions "
                    "WHERE role_code = :c AND permission_code = 'assign_roles'"
                ),
                {"c": code},
            )
        ).scalar_one()
    )


async def test_the_migration_ends_her_sessions_once_and_moves_the_engineers(db, make_worker, posts):
    await downgrade(db)
    assert await holds_assign_roles(db, "hr")
    assert await holds_assign_roles(db, posts["hr_manager"])
    hr = await make_worker("hr", token_version=2)
    officer = await make_worker(posts["hr_manager"], specialization="hr_manager")
    floor = await make_worker(posts["solderer"], specialization="solderer", token_version=7)
    for person in (hr, officer, floor):
        db.add(
            WorkerSession(
                worker_id=person.id,
                jti=f"zh13t{person.id}",
                device_label="Телефон",
                created_at=now_kyiv(),
                last_seen_at=now_kyiv(),
                expires_at=now_kyiv() + timedelta(days=30),
            )
        )
    await db.execute(
        text("UPDATE specializations SET group_code = 'welder' WHERE code = 'product_engineer'")
    )
    await db.flush()

    await upgrade(db)

    assert not await holds_assign_roles(db, "hr")
    assert not await holds_assign_roles(db, posts["hr_manager"])
    versions = dict(
        (
            await db.execute(
                text("SELECT id, token_version FROM workers WHERE id = ANY(:ids)"),
                {"ids": [hr.id, officer.id, floor.id]},
            )
        ).all()
    )
    assert versions == {hr.id: 3, officer.id: 1, floor.id: 7}
    open_rows = (
        (
            await db.execute(
                text(
                    "SELECT worker_id FROM worker_sessions WHERE jti LIKE 'zh13t%' "
                    "AND revoked_at IS NULL"
                )
            )
        )
        .scalars()
        .all()
    )
    assert open_rows == [floor.id]
    groups = dict(
        (
            await db.execute(
                text(
                    "SELECT code, group_code FROM specializations "
                    "WHERE code IN ('industrial_engineer', 'product_engineer')"
                )
            )
        ).all()
    )
    assert groups == {"industrial_engineer": "office", "product_engineer": "welder"}

    # A second run finds nothing to take, so it logs nobody out.
    await upgrade(db)
    again = (
        await db.execute(text("SELECT token_version FROM workers WHERE id = :i"), {"i": hr.id})
    ).scalar_one()
    assert again == 3


# ---------------------------------------------------------------------------
# «Ж-15» D2: one predicate «plain person» for the archive, the restore and a
# post change below the office key (19.12.2026)
# ---------------------------------------------------------------------------

ARCHIVE = "/api/v1/admin/worker/{id}"
RESTORE = "/api/v1/admin/worker/{id}/restore"


async def archived(db, person: Worker) -> int:
    """`person` put into the archive directly, so the restore is what is tested."""
    person.archived_at = now_kyiv()
    person.archive_reason = "dismissed"
    await db.flush()
    return person.id


async def test_a_plain_person_is_a_plain_post_a_plain_bundle_and_no_right_alone(
    make_worker, posts
):
    plain = await on_post(make_worker, posts, "solderer")
    granted = await on_post(make_worker, posts, "solderer", granted_permissions=["download_excel"])
    revoked = await on_post(make_worker, posts, "solderer", revoked_permissions=["print_labels"])
    senior = await make_worker("senior", specialization="solderer")

    assert is_plain_person(plain)
    assert not is_plain_person(granted)
    # A right taken away gives the person nothing to carry.
    assert is_plain_person(revoked)
    assert not is_plain_person(senior)


async def test_hr_cannot_archive_or_restore_a_senior(
    client, db, make_worker, auth_cookie, posts, actors
):
    hr = actors["hr"]
    senior = await make_worker("senior", specialization="solderer")
    senior_id = senior.id

    res = await client.delete(ARCHIVE.format(id=senior_id), headers=auth_cookie(hr))
    assert res.status_code == 403, res.text
    assert res.json()["detail"] == PLAIN_PERSON_REFUSAL
    assert (await fresh(db, senior_id)).archived_at is None

    away = await make_worker("senior", specialization="solderer")
    away_id = await archived(db, away)
    await db.commit()
    res = await client.post(RESTORE.format(id=away_id), headers=auth_cookie(hr))
    assert res.status_code == 403, res.text
    assert res.json()["detail"] == PLAIN_PERSON_REFUSAL
    assert (await fresh(db, away_id)).archived_at is not None


async def test_hr_cannot_archive_restore_or_move_a_person_with_a_right_granted_alone(
    client, db, make_worker, auth_cookie, posts, actors
):
    hr = actors["hr"]
    person = await on_post(make_worker, posts, "solderer", granted_permissions=["download_excel"])
    pid = person.id
    away = await on_post(make_worker, posts, "solderer", granted_permissions=["download_excel"])
    away_id = await archived(db, away)
    await db.commit()

    moved = await client.put(
        CARD.format(id=pid), json={"specialization": "welder"}, headers=auth_cookie(hr)
    )
    assert moved.status_code == 403, moved.text
    assert moved.json()["detail"] == PLAIN_PERSON_REFUSAL
    gone = await client.delete(ARCHIVE.format(id=pid), headers=auth_cookie(hr))
    assert gone.status_code == 403, gone.text
    assert gone.json()["detail"] == PLAIN_PERSON_REFUSAL
    back = await client.post(RESTORE.format(id=away_id), headers=auth_cookie(hr))
    assert back.status_code == 403, back.text
    assert back.json()["detail"] == PLAIN_PERSON_REFUSAL

    row = await fresh(db, pid)
    assert (row.specialization, row.archived_at) == ("solderer", None)
    assert (await fresh(db, away_id)).archived_at is not None


async def test_hr_moves_archives_and_restores_a_plain_person(
    client, db, make_worker, auth_cookie, posts, actors
):
    hr = actors["hr"]
    person = await on_post(make_worker, posts, "solderer")
    pid = person.id
    await db.commit()

    moved = await client.put(
        CARD.format(id=pid), json={"specialization": "welder"}, headers=auth_cookie(hr)
    )
    assert moved.status_code == 200, moved.text
    assert (await fresh(db, pid)).specialization == "welder"
    gone = await client.delete(ARCHIVE.format(id=pid), headers=auth_cookie(hr))
    assert gone.status_code == 200, gone.text
    assert (await fresh(db, pid)).archived_at is not None
    back = await client.post(RESTORE.format(id=pid), headers=auth_cookie(hr))
    assert back.status_code == 200, back.text
    assert (await fresh(db, pid)).archived_at is None


@pytest.mark.parametrize("keeper", ["shift_lead", "group_leader"])
async def test_the_key_holders_do_all_three_as_before(
    client, db, make_worker, auth_cookie, posts, actors, keeper
):
    actor = actors[keeper]
    senior = await make_worker("senior", specialization="solderer")
    senior_id = senior.id
    granted = await on_post(make_worker, posts, "solderer", granted_permissions=["download_excel"])
    granted_id = granted.id
    await db.commit()

    moved = await client.put(
        CARD.format(id=granted_id), json={"specialization": "welder"}, headers=auth_cookie(actor)
    )
    assert moved.status_code == 200, moved.text
    for pid in (senior_id, granted_id):
        gone = await client.delete(ARCHIVE.format(id=pid), headers=auth_cookie(actor))
        assert gone.status_code == 200, (pid, gone.text)
        back = await client.post(RESTORE.format(id=pid), headers=auth_cookie(actor))
        assert back.status_code == 200, (pid, back.text)
        assert (await fresh(db, pid)).archived_at is None


async def test_the_answer_is_read_from_the_row_not_from_the_actors_copy(
    client, db, make_worker, auth_cookie, posts, actors
):
    """A right granted after the HR officer's page was drawn still stops her:
    the door reads the row inside its own transaction."""
    hr = actors["hr"]
    person = await on_post(make_worker, posts, "solderer")
    pid = person.id
    await db.commit()
    await db.execute(
        text("UPDATE workers SET granted_permissions = ARRAY['download_excel'] WHERE id = :i"),
        {"i": pid},
    )
    await db.commit()

    res = await client.delete(ARCHIVE.format(id=pid), headers=auth_cookie(hr))

    assert res.status_code == 403, res.text
    assert res.json()["detail"] == PLAIN_PERSON_REFUSAL
