"""Editing a bundle you stand on, and editing the one that repairs the plant.

The owner, 21.08.2026: «я не могу поставить галочки». Two different refusals
were behind that one sentence.

The first was the ladder. A bundle on rank 6 could only be edited from strictly
above it, and there is nothing above rank 6 — so the person at the top could
not touch the bundle he was wearing, nor any peer bundle beside it. That is one
step stricter than the ladder the same system applies to people, where full
authority manages its own step. (There were two rank-6 bundles in the original
report; e5b2c8a41f36 retired one of them as a duplicate, «Ж-1b» gave the
survivor its name back — it is «Директор» now, code unchanged — and the rule
the report exposed is unchanged too. What the tests below stand on is a peer
bundle the director creates.)

The second was a flat wall: the recovery account's rights «не змінюються».
Removing the wall entirely would let a director untick MANAGE_SYSTEM on the
one bundle that can put it back, so what replaces it is a floor — two rights
and the rank, and everything else is an ordinary checkbox.
"""

import uuid
from types import SimpleNamespace

import pytest

from core.errors import ForbiddenError
from core.role_registry import BUILTIN_ROLES
from services import role_service

pytestmark = pytest.mark.asyncio

FULL_RIGHTS = [p.value for p in BUILTIN_ROLES["super_admin"].permissions]
RECOVERY_RIGHTS = FULL_RIGHTS
FOREMAN_RIGHTS = [p.value for p in BUILTIN_ROLES["sub_admin"].permissions]


def _edit(**over) -> dict:
    """A whole-bundle PUT body, since the matrix has no notion of a partial row."""
    body = {
        "label": "Директор",
        "rank": 6,
        "permissions": FULL_RIGHTS,
        "is_management": True,
        "long_session": True,
    }
    body.update(over)
    return body


async def test_a_director_may_finally_tick_a_box_on_a_bundle_of_their_own_rank(
    client, make_worker, auth_cookie
):
    # A peer bundle on rank 6 -- the position «Директор» held when the owner
    # reported this, reproduced with a bundle the plant could create today.
    director = await make_worker("super_admin")
    code = f"deputy_{uuid.uuid4().hex[:6]}"
    await client.post(
        "/api/v1/admin/roles",
        json={"code": code, "label": "Заступник", "rank": 6, "permissions": FULL_RIGHTS},
        headers=auth_cookie(director),
    )

    res = await client.put(
        f"/api/v1/admin/roles/{code}",
        json=_edit(
            label="Заступник",
            permissions=[p for p in FULL_RIGHTS if p != "print_trainee_labels"],
        ),
        headers=auth_cookie(director),
    )

    assert res.status_code == 200, res.text
    assert res.json()["data"]["changed"] is True


async def test_the_recovery_bundle_is_editable_like_any_other_now(client, make_worker, auth_cookie):
    director = await make_worker("super_admin")

    res = await client.put(
        "/api/v1/admin/roles/super_admin",
        json=_edit(
            label="Директор заводу",
            permissions=[p for p in RECOVERY_RIGHTS if p != "manage_warehouse"],
        ),
        headers=auth_cookie(director),
    )

    assert res.status_code == 200, res.text
    assert res.json()["data"]["changed"] is True


async def test_the_recovery_bundle_keeps_the_two_rights_it_repairs_with(
    client, make_worker, auth_cookie
):
    director = await make_worker("super_admin")

    res = await client.put(
        "/api/v1/admin/roles/super_admin",
        json=_edit(
            label="Директор",
            permissions=[p for p in RECOVERY_RIGHTS if p != "manage_system"],
        ),
        headers=auth_cookie(director),
    )

    assert res.status_code == 403, res.text
    # The refusal names what it is protecting, not just «не можна».
    assert "Директор" in res.json()["detail"]


async def test_the_recovery_bundle_cannot_be_walked_down_the_ladder(
    client, make_worker, auth_cookie
):
    # Rank 3 would leave the account the plant is recovered with below the
    # people it exists to outrank, which is the same lockout by another door.
    director = await make_worker("super_admin")

    res = await client.put(
        "/api/v1/admin/roles/super_admin",
        json=_edit(label="Директор", rank=3, permissions=RECOVERY_RIGHTS),
        headers=auth_cookie(director),
    )

    assert res.status_code == 403, res.text


async def test_the_recovery_bundle_still_cannot_be_deleted(client, make_worker, auth_cookie):
    director = await make_worker("super_admin")

    res = await client.delete("/api/v1/admin/roles/super_admin", headers=auth_cookie(director))

    assert res.status_code == 403, res.text


async def test_a_foreman_reaches_none_of_it(client, make_worker, auth_cookie):
    foreman = await make_worker("sub_admin")

    res = await client.put(
        "/api/v1/admin/roles/sub_admin",
        json=_edit(label="Бригадир", rank=3, permissions=FOREMAN_RIGHTS),
        headers=auth_cookie(foreman),
    )

    assert res.status_code == 403, res.text


async def test_below_full_authority_the_rule_is_still_strictly_downwards(db, make_worker):
    # The relaxation is for rank 6 only. Anyone below it who somehow held
    # MANAGE_SYSTEM must not inherit «edit your own step» along with it.
    supervisor = await make_worker("sub_admin")
    draft = SimpleNamespace(
        label=None, rank=None, permissions=None, is_management=None, long_session=None
    )

    with pytest.raises(ForbiddenError):
        await role_service.update_role(db, "sub_admin", draft, supervisor)


async def test_a_director_creates_a_bundle_on_their_own_step(db, make_worker):
    # The same relaxation on the create path: a director assembling a second
    # rank-6 bundle is exactly how a deputy is given the same reach.
    director = await make_worker("super_admin")
    code = f"deputy_{uuid.uuid4().hex[:6]}"
    draft = SimpleNamespace(
        code=code,
        label="Заступник директора",
        rank=6,
        permissions=FULL_RIGHTS,
        is_management=True,
        long_session=True,
    )

    created = await role_service.create_role(db, draft, director)

    assert created["code"] == code


async def test_the_matrix_names_the_rights_that_cannot_be_unticked(
    client, make_worker, auth_cookie
):
    # Sent, not hardcoded in the panel: the checkbox the director sees greyed
    # out and the check the server runs have to come from the same list.
    director = await make_worker("super_admin")

    res = await client.get("/api/v1/admin/roles", headers=auth_cookie(director))

    assert res.status_code == 200, res.text
    by_code = {row["role"]: row for row in res.json()["data"]}
    assert by_code["super_admin"]["locked_permissions"] == [
        "access_control_panel",
        "manage_system",
    ]
    # Only the break-glass bundle is locked. Everything else, «Бригадир»
    # included, can have any box unticked -- which is the whole reason the
    # locked list is sent rather than assumed.
    assert by_code["sub_admin"]["locked_permissions"] == []
