"""Permission bundles as data: the registry, the guards, and the floor.

Batch 10 moved the access map out of the code and into two tables the director
edits from the panel. That buys the plant a role it can describe itself, and it
buys a way to lock everyone out with a click. Everything here is about the
second half.

The suite runs without `lifespan`, so the registry starts empty in every test
(see the `fresh_role_registry` fixture) and therefore on BUILTIN_ROLES — which
is the fallback under test in `test_an_empty_roles_table_falls_back_to_the_code`
and the reason the rest of the suite is unaffected by this batch at all.
"""

from datetime import timedelta

import pytest

from core import role_registry
from core.permissions import Permission
from core.role_registry import (
    BUILTIN_ROLES,
    permissions_for_role,
    refresh_roles,
    roles_snapshot,
    supervisor_roles,
)
from core.security import create_access_token
from database.models import Role, RolePermission, Specialization, Worker

pytestmark = pytest.mark.asyncio

BUNDLE = "testers"


async def _make_bundle(
    db,
    code: str = BUNDLE,
    label: str = "Контролери якості",
    rank: int = 3,
    permissions=(Permission.VIEW_ALL_LOGS,),
    **flags,
) -> None:
    """A bundle straight into the tables, then into the registry.

    Written directly rather than through the endpoint because most of these
    tests are about what happens to a bundle that already exists; the endpoint
    itself is exercised by the guard tests below.
    """
    db.add(
        Role(
            code=code,
            label_uk=label,
            rank=rank,
            display_order=flags.pop("display_order", 80),
            is_builtin=flags.pop("is_builtin", False),
            is_management=flags.pop("is_management", False),
            long_session=flags.pop("long_session", False),
        )
    )
    for permission in permissions:
        db.add(RolePermission(role_code=code, permission_code=permission.value))
    await db.flush()
    await refresh_roles(db)


def _live_cookie(worker: Worker) -> dict:
    """A cookie carrying the worker's CURRENT token_version.

    The shared `auth_cookie` fixture omits the claim, which reads as version 0 —
    fine everywhere else, useless here, where the whole point is watching a
    version bump invalidate a session that was valid a moment ago.
    """
    token = create_access_token(
        {"sub": worker.unique_code, "ver": worker.token_version or 0},
        expires_delta=timedelta(minutes=30),
    )
    return {"Cookie": f"worker_code={token}"}


async def test_an_empty_roles_table_falls_back_to_the_code(db, monkeypatch):
    """A wiped table is a broken deploy, not a factory nobody can log into."""

    async def nothing(_db):
        return {}

    monkeypatch.setattr(role_registry, "_read_roles", nothing)
    await refresh_roles(db)

    assert roles_snapshot() == BUILTIN_ROLES
    assert Permission.MANAGE_SYSTEM in permissions_for_role("super_admin")
    assert role_registry.loaded_from_database() is False


async def test_a_failed_read_keeps_the_last_good_map(db, monkeypatch):
    """A database hiccup must not demote every manager for one request."""
    await _make_bundle(db, permissions=(Permission.VIEW_ALL_LOGS,))
    assert Permission.VIEW_ALL_LOGS in permissions_for_role(BUNDLE)

    async def boom(_db):
        raise RuntimeError("connection reset")

    monkeypatch.setattr(role_registry, "_read_roles", boom)
    await refresh_roles(db)

    assert Permission.VIEW_ALL_LOGS in permissions_for_role(BUNDLE)


async def test_a_permission_edit_reaches_the_very_next_request(
    client, db, make_worker, auth_cookie
):
    director = await make_worker("super_admin")
    await _make_bundle(db, permissions=(Permission.VIEW_ALL_LOGS,))
    tester = await make_worker(BUNDLE)

    res = await client.get("/api/v1/admin/leaderboard", headers=_live_cookie(tester))
    assert res.status_code == 200, res.text

    res = await client.put(
        f"/api/v1/admin/roles/{BUNDLE}",
        json={"permissions": [Permission.PRINT_LABELS.value]},
        headers=auth_cookie(director),
    )
    assert res.status_code == 200, res.text

    await db.refresh(tester)
    assert Permission.VIEW_ALL_LOGS not in permissions_for_role(BUNDLE)
    assert Permission.PRINT_LABELS in permissions_for_role(BUNDLE)


async def test_revoking_a_right_kills_the_holders_live_session(
    client, db, make_worker, auth_cookie
):
    """A right taken away at 16:00 that works until the cookie expires is not
    taken away. The bump is the same mechanism a role change already uses."""
    director = await make_worker("super_admin")
    await _make_bundle(db, permissions=(Permission.VIEW_ALL_LOGS,))
    tester = await make_worker(BUNDLE)
    cookie = _live_cookie(tester)

    assert (await client.get("/api/v1/admin/leaderboard", headers=cookie)).status_code == 200

    res = await client.put(
        f"/api/v1/admin/roles/{BUNDLE}", json={"permissions": []}, headers=auth_cookie(director)
    )
    assert res.json()["data"]["sessions_ended"] == 1

    # The bump is a bulk UPDATE, and every request in production opens its own
    # session that reads the new token_version. Here the test and the app share
    # one (expire_on_commit=False, see conftest), so its identity map would keep
    # handing get_current_user the pre-bump row and the cookie would still pass.
    db.expire_all()

    # 401, not 403: the cookie itself is dead, so the person logs in again and
    # finds out what they may do now.
    assert (await client.get("/api/v1/admin/leaderboard", headers=cookie)).status_code == 401


async def test_a_rename_leaves_the_sessions_alone(client, db, make_worker, auth_cookie):
    """Only a change to what the bundle GRANTS is worth throwing people out for."""
    director = await make_worker("super_admin")
    await _make_bundle(db)
    tester = await make_worker(BUNDLE)
    cookie = _live_cookie(tester)

    res = await client.put(
        f"/api/v1/admin/roles/{BUNDLE}",
        json={"label": "Контроль якості"},
        headers=auth_cookie(director),
    )
    assert res.json()["data"]["sessions_ended"] == 0
    assert (await client.get("/api/v1/admin/leaderboard", headers=cookie)).status_code == 200


async def test_nobody_hands_out_a_right_they_do_not_hold(client, db, make_worker, auth_cookie):
    """Otherwise somebody assembles a bundle stronger than themselves and wears it.

    Unreachable while only the two top roles hold MANAGE_SYSTEM — they hold
    everything else too. It becomes reachable the moment the panel can build a
    bundle like the one below, which is precisely what this batch added.
    """
    await _make_bundle(
        db,
        code="sysadmin_lite",
        label="Адміністратор системи",
        rank=5,
        permissions=(Permission.MANAGE_SYSTEM, Permission.ACCESS_CONTROL_PANEL),
    )
    admin = await make_worker("sysadmin_lite")

    res = await client.post(
        "/api/v1/admin/roles",
        json={
            "code": "quartermaster",
            "label": "Комірник",
            "rank": 2,
            "permissions": [Permission.MANAGE_WAREHOUSE.value],
        },
        headers=_live_cookie(admin),
    )
    assert res.status_code == 403, res.text
    assert "якого немає у вас" in res.json()["detail"]

    # The same person may still build a bundle out of what they do hold.
    res = await client.post(
        "/api/v1/admin/roles",
        json={
            "code": "quartermaster",
            "label": "Комірник",
            "rank": 2,
            "permissions": [Permission.MANAGE_SYSTEM.value],
        },
        headers=_live_cookie(admin),
    )
    assert res.status_code == 201, res.text


async def test_a_director_builds_a_bundle_at_their_own_level(client, make_worker, auth_cookie):
    # Full authority manages its own step — the same rule the ladder already
    # applied to people, and since 21.08.2026 to their bundles too. A second
    # rank-6 bundle is how a deputy is given the same reach.
    director = await make_worker("super_admin")

    res = await client.post(
        "/api/v1/admin/roles",
        json={"code": "shadow_director", "label": "Тіньовий директор", "rank": 6},
        headers=auth_cookie(director),
    )
    assert res.status_code == 201, res.text


async def test_a_foreman_still_cannot_build_a_bundle_at_their_own_level(
    client, make_worker, auth_cookie
):
    # And below full authority nothing changed: strictly downwards, or the
    # ladder is decorative.
    supervisor = await make_worker("sub_admin")

    res = await client.post(
        "/api/v1/admin/roles",
        json={"code": "shadow_supervisor", "label": "Тіньовий керівник", "rank": 4},
        headers=auth_cookie(supervisor),
    )
    # MANAGE_SYSTEM is the gate on the route itself, so a supervisor never
    # reaches the ladder check — which is the stricter of the two answers.
    assert res.status_code == 403, res.text


async def test_the_break_glass_bundle_keeps_its_floor(client, make_worker, auth_cookie):
    """«Директор» is how the plant is recovered.

    It stopped being read-only on 21.08.2026 — a director could not tick a box
    on it, and asked for that back. What it can never be is emptied, or
    deleted: the rights that reach and use the control panel stay on it, or
    there is nothing left to recover the plant with.
    """
    director = await make_worker("super_admin")

    res = await client.put(
        "/api/v1/admin/roles/super_admin",
        json={"permissions": []},
        headers=auth_cookie(director),
    )
    assert res.status_code == 403, res.text

    res = await client.delete("/api/v1/admin/roles/super_admin", headers=auth_cookie(director))
    assert res.status_code == 403, res.text


async def test_a_builtin_bundle_cannot_be_deleted(client, make_worker, auth_cookie):
    """Their codes are compared against string literals in fourteen places."""
    director = await make_worker("super_admin")

    res = await client.delete("/api/v1/admin/roles/hr", headers=auth_cookie(director))
    assert res.status_code == 403, res.text


async def test_a_bundle_somebody_wears_cannot_be_deleted(client, db, make_worker, auth_cookie):
    director = await make_worker("super_admin")
    await _make_bundle(db)
    await make_worker(BUNDLE)

    res = await client.delete(f"/api/v1/admin/roles/{BUNDLE}", headers=auth_cookie(director))
    assert res.status_code == 409, res.text
    assert "переведіть" in res.json()["detail"]


async def test_a_bundle_a_post_defaults_to_cannot_be_deleted(client, db, make_worker, auth_cookie):
    director = await make_worker("super_admin")
    await _make_bundle(db)
    # Slug in `code`, Ukrainian in `label_uk` — ck_specializations_code_slug
    # since f3b8d2c6a917. The post is here only to point at the bundle.
    db.add(
        Specialization(
            code="miller",
            label_uk="Фрезерувальник",
            display_order=99,
            default_role_code=BUNDLE,
        )
    )
    await db.flush()

    res = await client.delete(f"/api/v1/admin/roles/{BUNDLE}", headers=auth_cookie(director))
    assert res.status_code == 409, res.text


async def test_registering_onto_a_post_applies_its_bundle(client, db, make_worker, auth_cookie):
    """Create a post carrying a bundle, hire onto it, and the rights are already
    there — the owner's own acceptance check for this batch."""
    director = await make_worker("super_admin")
    await _make_bundle(db, permissions=(Permission.PRINT_LABELS,))
    # Slug in `code`, Ukrainian in `label_uk` — ck_specializations_code_slug
    # since f3b8d2c6a917. The registration payload names the CODE: that is
    # what `workers.specialization` stores and what the bundle is looked up by.
    db.add(
        Specialization(
            code="miller",
            label_uk="Фрезерувальник",
            display_order=99,
            default_role_code=BUNDLE,
        )
    )
    await db.flush()

    res = await client.post(
        "/api/v1/admin/workers",
        json={"full_name": "Іван Фрезерувальник", "specialization": "miller"},
        headers=auth_cookie(director),
    )
    assert res.status_code == 201, res.text

    hired = (
        await db.execute(Worker.__table__.select().where(Worker.id == res.json()["worker"]["id"]))
    ).one()
    assert hired.system_role == BUNDLE


async def test_a_new_post_seeds_its_own_worker_clone(client, db, make_worker, auth_cookie):
    """Since D1 the post OWNS its bundle: `post_{id}`, flagged is_post_base,
    born as a clone of «Працівник». Rank 0 is the security half — MANAGE_POSTS
    on its own must not assemble authority, so a fresh post grants exactly
    what no post granted until MANAGE_SYSTEM raises it from «Права посади»."""
    director = await make_worker("super_admin")

    res = await client.post(
        "/api/v1/admin/specializations",
        json={"name": "Фрезерувальник"},
        headers=auth_cookie(director),
    )
    assert res.status_code == 201, res.text

    # Found by the name the director typed, not by it as a code: since
    # f3b8d2c6a917 the typed name is `label_uk` and `code` is its slug.
    stored = (
        await db.execute(
            Specialization.__table__.select().where(Specialization.label_uk == "Фрезерувальник")
        )
    ).one()
    assert stored.code == "frezeruvalnyk"
    assert stored.default_role_code == f"post_{stored.id}"

    bundle = (
        await db.execute(Role.__table__.select().where(Role.code == stored.default_role_code))
    ).one()
    assert bundle.is_post_base is True
    assert bundle.is_builtin is False
    assert bundle.rank == 0
    assert bundle.long_session is False

    granted = {
        row.permission_code
        for row in (
            await db.execute(
                RolePermission.__table__.select().where(RolePermission.role_code == bundle.code)
            )
        ).all()
    }
    assert granted == {p.value for p in BUILTIN_ROLES["worker"].permissions}


async def test_the_old_default_role_payload_is_dead(client, db, make_worker, auth_cookie):
    """`default_role_code` in the creation payload was the door batch-10
    registration climbed through; D1 removed the field. A client still
    sending it must get a post that ignores it — its own worker clone, not
    the bundle named in the payload."""
    director = await make_worker("super_admin")

    res = await client.post(
        "/api/v1/admin/specializations",
        json={"name": "Технолог", "default_role_code": "sub_admin"},
        headers=auth_cookie(director),
    )
    assert res.status_code == 201, res.text

    stored = (
        await db.execute(
            Specialization.__table__.select().where(Specialization.label_uk == "Технолог")
        )
    ).one()
    assert stored.default_role_code == f"post_{stored.id}"


async def test_the_shift_audience_is_the_rank_and_the_step_is_staffed(db):
    """The notification audience moved off a hardcoded triple and onto the rank
    ladder, so a bundle the director invents can supervise shifts.

    Three shipped bundles stand at SUPERVISOR_RANK or above: «Директор» and
    «Програміст» at rank 6, and «Керівник зміни» standing exactly on the
    threshold since «Ж-1b» (05.09.2026). The step used to be empty — c8f3d1a7b264
    moved the threshold 4 → 5 so that raising the HR manager to rank 4 would not
    also make her a supervisor of shifts, and nothing stood on 5 afterwards. This
    test used to invent a bundle at rank 5 to prove the step could be reached at
    all; it is staffed now, by the bundle the number was written for, and the
    demonstration has become the shipped map.

    What still has to be proved is the other half: the threshold is a threshold
    and not a list of codes, so a bundle the plant invents one step lower stays
    outside the audience with no edit anywhere."""
    assert set(supervisor_roles()) == {"super_admin", "programmer", "shift_lead"}

    # Rank 4 is where the HR manager stands, and the whole reason the threshold
    # moved: authority over people and authority over shifts are different axes.
    await _make_bundle(db, code="day_boss", label="Денний керівник", rank=4)
    assert "day_boss" not in supervisor_roles()


async def test_a_new_bundle_can_be_assigned_to_a_person(client, db, make_worker, auth_cookie):
    """The reason the closed set had to stop being a Literal in the router."""
    director = await make_worker("super_admin")
    await _make_bundle(db, permissions=(Permission.PRINT_LABELS,))
    worker = await make_worker("worker")

    res = await client.put(
        f"/api/v1/admin/worker/{worker.id}/role",
        json={"system_role": BUNDLE},
        headers=auth_cookie(director),
    )
    assert res.status_code == 200, res.text
    await db.refresh(worker)
    assert worker.system_role == BUNDLE


async def test_an_unknown_bundle_is_still_refused(client, make_worker, auth_cookie):
    director = await make_worker("super_admin")
    worker = await make_worker("worker")

    res = await client.put(
        f"/api/v1/admin/worker/{worker.id}/role",
        json={"system_role": "warlord"},
        headers=auth_cookie(director),
    )
    assert res.status_code == 422, res.text
