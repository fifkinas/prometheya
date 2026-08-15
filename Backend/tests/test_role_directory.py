"""
The read-only rights viewer («Системні ролі» in the control panel).

The endpoint derives from ROLE_PERMISSIONS at request time, so the one thing
worth pinning is that it CANNOT drift: every role, every permission code, and
a Ukrainian label for every Permission member — an unlabeled right would
render as its raw English code in the director's panel.
"""

import pytest

from core.security import PERMISSION_LABELS, ROLE_PERMISSIONS, Permission

pytestmark = pytest.mark.asyncio


async def test_the_roles_endpoint_mirrors_role_permissions(client, make_worker, auth_cookie):
    director = await make_worker("super_admin")

    res = await client.get("/api/v1/admin/roles", headers=auth_cookie(director))
    assert res.status_code == 200, res.text
    data = res.json()["data"]

    assert {row["role"] for row in data} == set(ROLE_PERMISSIONS.keys())
    for row in data:
        expected = [p.value for p in ROLE_PERMISSIONS[row["role"]]]
        assert [p["code"] for p in row["permissions"]] == expected, row["role"]
        assert all(p["label"] for p in row["permissions"]), (
            f"an unlabeled right leaked into role {row['role']}"
        )


async def test_the_rights_viewer_is_managements_only(client, make_worker, auth_cookie):
    foreman = await make_worker("sub_admin")

    res = await client.get("/api/v1/admin/roles", headers=auth_cookie(foreman))
    assert res.status_code == 403, res.text


async def test_every_permission_carries_a_ukrainian_label():
    """Structural: adding a Permission without a PERMISSION_LABELS entry is
    caught here, not by a director squinting at an English code."""
    missing = [p.value for p in Permission if p not in PERMISSION_LABELS]
    assert missing == [], f"permissions without a Ukrainian label: {missing}"
