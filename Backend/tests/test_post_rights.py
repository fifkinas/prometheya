"""The post owns its bundle: who may edit it, and what a post move does.

Batch D1, the machinery half. The route-level behaviour of a post change
lives in test_post_role_suggestion.py; here are the pieces around it:

- a reset is a real revocation — the old cookie dies with the old rights;
- the nightly promotion pass (actor=None) resets without a ladder, because
  its choices were pre-filtered by `promotion_refusal`;
- «Без посади» is the «Працівник» base, as it always was;
- editing a post's base reaches the people wearing it (holder bump);
- the post bundles are machinery: the roles CRUD refuses them and the panel
  list never shows them.
"""

import pytest
from sqlalchemy import select

from core.permissions import Permission
from core.role_registry import BUILTIN_ROLES
from database.models import AdminActionLog, Specialization
from services.admin_rights import apply_post_rights, update_post_rights

pytestmark = pytest.mark.db


class _Draft:
    def __init__(self, rank=None, permissions=None, is_management=None, long_session=None):
        self.rank = rank
        self.permissions = permissions
        self.is_management = is_management
        self.long_session = long_session


async def _spec(db, code: str) -> Specialization:
    return (
        await db.execute(select(Specialization).where(Specialization.code == code))
    ).scalar_one()


async def test_a_reset_kills_the_cookie_minted_under_the_old_rights(
    db, client, make_worker, auth_cookie
):
    """The cookie's lifetime is fixed when it is minted, so a demoted foreman
    would otherwise carry a 30-day session into a rank-0 post. The version
    bump is what makes the reset true."""
    boss = await make_worker("super_admin")
    foreman = await make_worker("sub_admin", specialization="solderer")
    old_cookie = auth_cookie(foreman)

    alive = await client.get("/api/v1/foreman/workers", headers=old_cookie)
    assert alive.status_code == 200, alive.text

    res = await client.put(
        f"/api/v1/admin/worker/{foreman.id}/specialization",
        headers=auth_cookie(boss),
        json={"specialization": "welder", "is_hidden": False},
    )
    assert res.status_code == 200, res.text
    assert res.json()["data"]["rights_reset"] is not None

    dead = await client.get("/api/v1/foreman/workers", headers=old_cookie)
    assert dead.status_code == 401, "стара кука мала померти разом зі старими правами"


async def test_the_nightly_pass_resets_without_a_ladder(db, make_worker):
    """actor=None is the promotion job: nobody signed the request, and the
    choices were already filtered through `promotion_refusal`. The wipe and
    the journal still happen — «Система» is an honest author."""
    worker = await make_worker(
        "worker",
        specialization="welder",
        granted_permissions=[Permission.ACCESS_CONTROL_PANEL.value],
    )
    spec = await _spec(db, "welder")

    result = await apply_post_rights(
        db,
        worker,
        new_spec="welder",
        old_spec_label="Стажер зварник",
        new_spec_label="Зварник",
        actor=None,
    )

    assert result is not None
    assert result["new_role"] == spec.default_role_code
    assert result["removed_overrides"] == 1
    assert worker.granted_permissions == []
    assert worker.system_role == spec.default_role_code

    lines = (
        (await db.execute(select(AdminActionLog).where(AdminActionLog.action_type == "Ролі")))
        .scalars()
        .all()
    )
    assert any(
        line.admin_name == "Система" and worker.full_name in line.description for line in lines
    )


async def test_no_post_means_the_worker_base(db, make_worker):
    """«Без посади» has always meant «Працівник» — the reset formula keeps it
    that way instead of leaving the old bundle behind."""
    boss = await make_worker("super_admin")
    senior = await make_worker("senior", specialization=None)

    result = await apply_post_rights(
        db,
        senior,
        new_spec=None,
        old_spec_label="Старший зварник",
        new_spec_label="Без посади",
        actor=boss,
    )

    assert result is not None
    assert result["new_role"] == "worker"
    assert senior.system_role == "worker"


async def test_narrowing_a_post_base_reaches_its_wearers(db, make_worker):
    """The bundle edit and the people wearing it are one change: a right the
    post lost at 16:00 must not keep working on the shop floor until every
    cookie expires on its own."""
    boss = await make_worker("super_admin")
    spec = await _spec(db, "packer")
    wearer = await make_worker(spec.default_role_code, specialization="packer")
    assert (wearer.token_version or 0) == 0

    result = await update_post_rights(
        db,
        spec.id,
        _Draft(permissions=[Permission.VIEW_OWN_LOGS.value]),
        boss,
    )

    assert result["changed"] is True
    await db.refresh(wearer)
    assert (wearer.token_version or 0) == 1, "звуження бази мало бампнути носіїв"


async def test_the_roles_crud_refuses_post_bundles(db, client, make_worker, auth_cookie):
    """One row edited from two screens is one change under two names in the
    journal — the post's bundle is edited from «Права посади» and nowhere
    else, and it lives and dies with the post."""
    boss = await make_worker("super_admin")
    spec = await _spec(db, "solderer")

    edited = await client.put(
        f"/api/v1/admin/roles/{spec.default_role_code}",
        json={"rank": 1},
        headers=auth_cookie(boss),
    )
    assert edited.status_code == 403, edited.text
    assert "Довіднику посад" in edited.json()["detail"]

    deleted = await client.delete(
        f"/api/v1/admin/roles/{spec.default_role_code}",
        headers=auth_cookie(boss),
    )
    assert deleted.status_code == 403, deleted.text


async def test_the_panel_list_never_shows_the_machinery(db, client, make_worker, auth_cookie):
    """«Системні ролі» is for bundles a person hands out. Nineteen auto-managed
    post rows would bury the six that matter — and invite exactly the edits
    the CRUD above refuses."""
    boss = await make_worker("super_admin")

    res = await client.get("/api/v1/admin/roles", headers=auth_cookie(boss))

    assert res.status_code == 200, res.text
    codes = {row["role"] for row in res.json()["data"]}
    assert "worker" in codes
    assert not any(code.startswith("post_") for code in codes), codes


async def test_a_fresh_post_clones_the_worker_permission_set(db, make_worker):
    """The clone is exact — permissions too, not only the flags. Guarded here
    because seed_post_bundle copies from the registry record, and a drift
    between BUILTIN_ROLES and the seeded rows would surface as a post that
    silently grants more or less than «Працівник»."""
    import uuid

    from services.admin_posts import create_specialization

    boss = await make_worker("super_admin")
    spec = await create_specialization(db, f"Посада {uuid.uuid4().hex[:6]}", boss)

    from database.models import RolePermission

    granted = set(
        (
            await db.execute(
                select(RolePermission.permission_code).where(
                    RolePermission.role_code == spec.default_role_code
                )
            )
        )
        .scalars()
        .all()
    )
    assert granted == {p.value for p in BUILTIN_ROLES["worker"].permissions}


async def test_a_seeded_post_gets_a_bundle_named_in_ukrainian(db, make_worker):
    """`roles.label_uk` is read out loud — it may not hold an English code.

    D1 filled it with `specializations.code` on the reasoning that a post's
    code IS its display string. That holds for the rows a director types in
    and not for the seeded ones, so seventeen bundles reached production
    labelled `solderer`, `handyman`, `trainee`, and the dossier's rights tab
    told the plant «База — за посадою: trainee» about one of its trainees.
    """
    from database.models import Role

    for code, expected in (
        ("welder", "Зварник"),
        ("solderer", "Паяльник"),
        ("packer", "Пакувальник"),
    ):
        spec = await _spec(db, code)
        role = (
            await db.execute(select(Role).where(Role.code == spec.default_role_code))
        ).scalar_one()
        assert role.label_uk == expected, f"{code}: {role.label_uk}"


async def test_a_post_the_director_typed_in_is_its_own_label(db, make_worker):
    """The other half of the dictionary, and the reason the fix is a lookup
    with a fallback rather than a translation table that has to be complete:
    a post named from the panel has no entry and needs none."""
    from database.models import Role
    from services.admin_posts import create_specialization

    boss = await make_worker("super_admin")
    spec = await create_specialization(db, "Стажер пакувальник", boss)

    role = (await db.execute(select(Role).where(Role.code == spec.default_role_code))).scalar_one()
    assert role.label_uk == "Стажер пакувальник"


async def test_seeding_a_bundle_translates_the_code_it_is_named_for(db):
    """The line the migration above repairs after the fact.

    Every post a director creates today is typed in Ukrainian, so the two
    tests above cannot tell `post_label(spec.code)` from `spec.code` on the
    creation path — which is exactly how the bug got past its own batch. This
    drives `seed_post_bundle` with a seeded English code directly.
    """
    from core.role_registry import post_role_code
    from core.schemas import ROLE_TRANSLATIONS
    from database.models import Role
    from services.admin_rights import seed_post_bundle

    taken = set((await db.execute(select(Specialization.code))).scalars().all())
    code = next(c for c in ROLE_TRANSLATIONS if c not in taken)

    # The label the dictionary would hold for a seeded code since
    # f3b8d2c6a917 — `label_uk` is NOT NULL, and this row must be the one the
    # migration would have written, or the assertion below would be comparing
    # the bundle's name against a label nothing ever stored.
    spec = Specialization(code=code, label_uk=ROLE_TRANSLATIONS[code], display_order=71)
    db.add(spec)
    await db.flush()
    await seed_post_bundle(db, spec)
    await db.flush()

    role = (await db.execute(select(Role).where(Role.code == post_role_code(spec.id)))).scalar_one()
    assert role.label_uk == ROLE_TRANSLATIONS[code]
    assert role.label_uk != code
