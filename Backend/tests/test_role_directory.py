"""
The rights matrix («Системні ролі» in the control panel).

Since batch 10 the endpoint reads `roles`/`role_permissions` rather than a
dictionary in the code, and a freshly migrated database is seeded from exactly
that dictionary. So the thing worth pinning is that the two still agree: every
bundle, every permission code in the same order, and a Ukrainian label for
every Permission member — an unlabeled right renders as its raw English code
in the director's panel.

A divergence here means either the seed in f2a6c9b4d817 drifted from
BUILTIN_ROLES, or somebody edited a bundle in the shared test database and did
not put it back.
"""

import pytest
from sqlalchemy import text

from core.permissions import PERMISSION_LABELS, Permission
from core.role_registry import OFFICE_KEY_PERMISSIONS, refresh_roles
from core.security import ROLE_PERMISSIONS
from database.models import Role, RolePermission

pytestmark = pytest.mark.asyncio


async def test_the_roles_endpoint_mirrors_role_permissions(client, make_worker, auth_cookie):
    director = await make_worker("super_admin")

    res = await client.get("/api/v1/admin/roles", headers=auth_cookie(director))
    assert res.status_code == 200, res.text
    data = res.json()["data"]

    # A superset, not equality: a bundle the plant invented is legitimate
    # data, but every builtin one must still be there and still grant
    # exactly what the fallback map says.
    assert set(data_codes := {row["role"] for row in data}) >= set(ROLE_PERMISSIONS)
    assert data_codes, "the roles table came back empty"
    for row in data:
        if row["role"] not in ROLE_PERMISSIONS:
            continue
        expected = [p.value for p in ROLE_PERMISSIONS[row["role"]]]
        assert [p["code"] for p in row["permissions"]] == expected, row["role"]
        assert all(p["label"] for p in row["permissions"]), (
            f"an unlabeled right leaked into role {row['role']}"
        )


async def test_the_matrix_ships_the_viewers_own_rights(client, make_worker, auth_cookie):
    """The panel greys out a column the viewer may not hand out, and it can
    only do that if the server says which rights the viewer holds — guessing
    from the role code would put the client's copy of the ladder back in play,
    and role_service would answer 403 after the director had already clicked."""
    director = await make_worker("super_admin")

    res = await client.get("/api/v1/admin/roles", headers=auth_cookie(director))
    assert res.status_code == 200, res.text
    body = res.json()

    mine = set(body["viewer_permissions"])
    # And the right the office key gives without its holder having it («Ж-16b»).
    assert mine == {p.value for p in (*ROLE_PERMISSIONS["super_admin"], *OFFICE_KEY_PERMISSIONS)}
    # The columns of the matrix are a superset of the viewer's own rights:
    # anything else would offer a checkbox for a right that does not exist.
    assert mine <= {p["code"] for p in body["all_permissions"]}


async def test_the_rights_viewer_is_managements_only(client, make_worker, auth_cookie):
    foreman = await make_worker("sub_admin")

    res = await client.get("/api/v1/admin/roles", headers=auth_cookie(foreman))
    assert res.status_code == 403, res.text


async def test_every_permission_carries_a_ukrainian_label():
    """Structural: adding a Permission without a PERMISSION_LABELS entry is
    caught here, not by a director squinting at an English code."""
    missing = [p.value for p in Permission if p not in PERMISSION_LABELS]
    assert missing == [], f"permissions without a Ukrainian label: {missing}"


async def test_the_hr_bundle_ships_with_the_posts_dictionary():
    """The shipped map, which is what the plant falls back to with no `roles`.

    Split off MANAGE_SYSTEM on 21.08.2026: adding a post is the HR manager's,
    and the audit log, the printer registry and «скинути явку» are not.
    """
    assert Permission.MANAGE_POSTS in ROLE_PERMISSIONS["hr"]
    assert Permission.MANAGE_SYSTEM not in ROLE_PERMISSIONS["hr"]

    # Nobody who kept the dictionary lost it: the right names a capability the
    # top bundle already had, it does not hand out a new one.
    assert Permission.MANAGE_POSTS in ROLE_PERMISSIONS["super_admin"]


async def test_the_migration_gave_the_dictionary_to_whoever_already_kept_it(db):
    """f7d3a2c8e061 on the database the tests actually ran the migrations on.

    The seed follows the capability rather than the shipped list: a bundle a
    director built with `manage_system` manages posts today, and a migration
    that seeded only the builtins would quietly take that away.
    """
    rows = await db.execute(
        text(
            "SELECT role_code, permission_code FROM role_permissions "
            "WHERE permission_code IN ('manage_system', 'manage_posts')"
        )
    )
    holders: dict[str, set[str]] = {}
    for role_code, permission_code in rows:
        holders.setdefault(permission_code, set()).add(role_code)

    if not holders:
        pytest.skip("роль-таблиці порожні — завод працює на зашитій карті прав")

    assert holders.get("manage_system", set()) <= holders.get("manage_posts", set())
    assert "hr" in holders.get("manage_posts", set())
    assert "hr" not in holders.get("manage_system", set())


async def test_the_order_rights_reached_whoever_runs_the_plant(db):
    """a4e9c1d7b528, batch «Ж-0», on the migrated database.

    Neither capability existed before that migration, so the seed had no prior
    holder to follow and takes `manage_system` as its floor instead. What this
    pins is that the floor was actually laid: a right nobody holds is a feature
    nobody can reach, and the orders panel would open empty on the plant.
    """
    rows = await db.execute(
        text(
            "SELECT role_code, permission_code FROM role_permissions "
            "WHERE permission_code IN ('manage_system', 'manage_orders', 'approve_orders')"
        )
    )
    holders: dict[str, set[str]] = {}
    for role_code, permission_code in rows:
        holders.setdefault(permission_code, set()).add(role_code)

    if not holders:
        pytest.skip("роль-таблиці порожні — завод працює на зашитій карті прав")

    runs_the_plant = holders.get("manage_system", set())
    assert runs_the_plant <= holders.get("manage_orders", set())
    assert runs_the_plant <= holders.get("approve_orders", set())


# --------------------------------------------------------------------------
# «Л-2d», fix 2 — the posts' own bundles, read-only, when asked for
# --------------------------------------------------------------------------


async def a_post_bundle(db, code: str = "post_931") -> str:
    """The hidden clone a post has owned since D1, live for this test."""
    db.add(
        Role(
            code=code,
            label_uk="Груп лідер",
            rank=4,
            display_order=931,
            is_builtin=False,
            is_management=True,
            long_session=True,
            is_post_base=True,
        )
    )
    db.add(RolePermission(role_code=code, permission_code=Permission.SUBMIT_REPORTS.value))
    await db.flush()
    await refresh_roles(db)
    return code


async def test_the_posts_own_bundles_are_left_out_unless_asked_for(
    client, db, make_worker, auth_cookie
):
    """Their screen is «Права посади» on the dictionary row that owns them.

    Listing them beside the seven builtins by default would offer every post
    twice under two names — the «Директор» the bundle and the «Директор» the
    post, which is the collision fix 3's badge exists for.
    """
    code = await a_post_bundle(db, "post_931")
    director = await make_worker("super_admin")

    res = await client.get("/api/v1/admin/roles", headers=auth_cookie(director))

    assert res.status_code == 200, res.text
    assert code not in {row["role"] for row in res.json()["data"]}


async def test_asking_for_them_brings_them_back(client, db, make_worker, auth_cookie):
    """Most of the plant wears one.

    A director who opens «Системні ролі», finds «Бригадир» with nobody in it
    and every foreman on a bundle the screen does not list is reading a map
    missing the roads people drive on.
    """
    code = await a_post_bundle(db, "post_932")
    director = await make_worker("super_admin")

    res = await client.get("/api/v1/admin/roles?include_posts=true", headers=auth_cookie(director))

    assert res.status_code == 200, res.text
    [row] = [row for row in res.json()["data"] if row["role"] == code]
    assert row["is_post_base"] is True
    assert row["label"] == "Груп лідер"


async def test_the_posts_bundles_need_the_right_that_edits_them(
    client, db, make_worker, auth_cookie
):
    """ASSIGN_ROLES reads the list; these rows need MANAGE_SYSTEM.

    They are «Права посади»'s subject, and that screen is the one place they
    are edited — the refusal names the right rather than answering with a
    shorter list, which would read as «this plant has no post bundles».
    """
    await a_post_bundle(db, "post_933")
    # HR was this reader until «Ж-13» took ASSIGN_ROLES off her bundle; a
    # foreman handed the right by name is the same shape today.
    keeper = await make_worker("sub_admin", granted_permissions=["assign_roles"])

    res = await client.get("/api/v1/admin/roles?include_posts=true", headers=auth_cookie(keeper))

    assert res.status_code == 403, res.text
    assert res.json()["detail"] == "Набори посад бачить той, хто має право «Керує системою»."


async def test_every_row_says_which_kind_it_is(client, make_worker, auth_cookie):
    """Shipped whether or not the post bundles were asked for.

    A client that asked for them tells the two groups apart by this field; one
    that did not sees it constantly false and needs no second code path.
    """
    director = await make_worker("super_admin")

    res = await client.get("/api/v1/admin/roles", headers=auth_cookie(director))

    assert res.status_code == 200, res.text
    assert all(row["is_post_base"] is False for row in res.json()["data"])
