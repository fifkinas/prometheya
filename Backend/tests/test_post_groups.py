"""Post groups and «Права як у» («Р-20», 24.09.2026).

Every post belongs to one of five groups — four trades and management — and a
trade has one «типова посада», the post an internship ends on when somebody
picks the group and no post inside it. The mark follows three rules: one per
group (the previous holder loses it in the same save), never on a post without
a group, in management or retired, and it falls off a post that is retired or
moved to another group.

A new post no longer has to start on «Працівник»: «Права як у» copies another
post's bundle or a person's effective set. MANAGE_POSTS on its own must still
not assemble authority, so the copy is bounded by its creator — the source
stands no higher on the ladder, holds nothing the creator lacks beyond
«Працівник»'s own two rights, and carries no maintenance key below rank 6.
"""

import uuid

import pytest
from sqlalchemy import select

from core.post_groups import POST_GROUP_LABELS
from core.role_registry import permissions_for_role
from core.timeutils import now_kyiv
from database.models import AdminActionLog, Role, RolePermission, Specialization

pytestmark = pytest.mark.asyncio


async def _dictionary(client, viewer, auth_cookie) -> dict:
    res = await client.get("/api/v1/admin/specializations/manage", headers=auth_cookie(viewer))
    assert res.status_code == 200, res.text
    return res.json()


async def _row(client, viewer, auth_cookie, value: str) -> dict:
    body = await _dictionary(client, viewer, auth_cookie)
    return next(row for row in body["data"] if row["value"] == value)


async def _create(client, actor, auth_cookie, **extra):
    return await client.post(
        "/api/v1/admin/specializations",
        json={"name": f"Посада {uuid.uuid4().hex[:6]}", **extra},
        headers=auth_cookie(actor),
    )


async def _update(client, actor, auth_cookie, spec_id: int, body: dict):
    return await client.put(
        f"/api/v1/admin/specializations/{spec_id}", json=body, headers=auth_cookie(actor)
    )


async def _bundle_of(db, value: str) -> tuple[Role, set[str]]:
    spec = (
        await db.execute(select(Specialization).where(Specialization.code == value))
    ).scalar_one()
    role = (await db.execute(select(Role).where(Role.code == spec.default_role_code))).scalar_one()
    rights = set(
        (
            await db.execute(
                select(RolePermission.permission_code).where(RolePermission.role_code == role.code)
            )
        ).scalars()
    )
    return role, rights


async def _journal_says(db, fragment: str) -> bool:
    rows = (
        await db.execute(
            select(AdminActionLog.description).where(AdminActionLog.action_type == "Посади")
        )
    ).scalars()
    return any(fragment in row for row in rows)


# --------------------------------------------------------------------- groups


async def test_the_dictionary_ships_each_posts_group_and_the_group_names(
    client, make_worker, auth_cookie
):
    director = await make_worker("super_admin")

    body = await _dictionary(client, director, auth_cookie)

    assert body["groups"] == [{"code": c, "label": n} for c, n in POST_GROUP_LABELS.items()]
    welder = next(row for row in body["data"] if row["value"] == "welder")
    assert welder["group_code"] == "welder"
    assert welder["is_group_default"] is True


async def test_a_new_post_is_created_inside_the_group_it_names(client, make_worker, auth_cookie):
    director = await make_worker("super_admin")

    created = await _create(client, director, auth_cookie, group_code="feeder")

    assert created.status_code == 201, created.text
    row = await _row(client, director, auth_cookie, created.json()["data"]["value"])
    assert row["group_code"] == "feeder"
    assert row["is_group_default"] is False


async def test_an_unknown_group_is_refused_on_create_and_on_edit(client, make_worker, auth_cookie):
    director = await make_worker("super_admin")

    created = await _create(client, director, auth_cookie, group_code="painter")
    assert created.status_code == 422, created.text
    assert "Невідома група посади: painter" in created.json()["detail"]

    welder = await _row(client, director, auth_cookie, "welder")
    edited = await _update(client, director, auth_cookie, welder["id"], {"group_code": "painter"})
    assert edited.status_code == 422, edited.text


async def test_the_default_moves_and_the_previous_holder_loses_it(
    client, db, make_worker, auth_cookie
):
    director = await make_worker("super_admin")
    created = await _create(client, director, auth_cookie, group_code="welder")
    new = await _row(client, director, auth_cookie, created.json()["data"]["value"])
    welder = await _row(client, director, auth_cookie, "welder")

    res = await _update(client, director, auth_cookie, new["id"], {"is_group_default": True})

    assert res.status_code == 200, res.text
    assert (await _row(client, director, auth_cookie, new["value"]))["is_group_default"] is True
    assert (await _row(client, director, auth_cookie, "welder"))["is_group_default"] is False
    assert await _journal_says(
        db, f"Типова посада групи «Зварники»: «{welder['label']}» → «{new['label']}»"
    )


async def test_a_default_is_refused_without_a_group_in_management_and_on_a_retired_post(
    client, make_worker, auth_cookie
):
    director = await make_worker("super_admin")

    loose = await _row(
        client,
        director,
        auth_cookie,
        (await _create(client, director, auth_cookie)).json()["data"]["value"],
    )
    res = await _update(client, director, auth_cookie, loose["id"], {"is_group_default": True})
    assert res.status_code == 422, res.text
    assert "Спершу оберіть групу посади" in res.json()["detail"]

    boss = await _row(
        client,
        director,
        auth_cookie,
        (await _create(client, director, auth_cookie, group_code="management")).json()["data"][
            "value"
        ],
    )
    res = await _update(client, director, auth_cookie, boss["id"], {"is_group_default": True})
    assert res.status_code == 422, res.text
    assert "У керівництва немає типової посади" in res.json()["detail"]

    retired = await _row(
        client,
        director,
        auth_cookie,
        (await _create(client, director, auth_cookie, group_code="feeder")).json()["data"]["value"],
    )
    await _update(client, director, auth_cookie, retired["id"], {"is_retired": True})
    res = await _update(client, director, auth_cookie, retired["id"], {"is_group_default": True})
    assert res.status_code == 422, res.text
    assert "Виведену з ужитку посаду не можна зробити типовою" in res.json()["detail"]


async def test_retiring_the_default_takes_the_mark_off_it(client, db, make_worker, auth_cookie):
    director = await make_worker("super_admin")
    welder = await _row(client, director, auth_cookie, "welder")

    res = await _update(client, director, auth_cookie, welder["id"], {"is_retired": True})

    assert res.status_code == 200, res.text
    row = await _row(client, director, auth_cookie, "welder")
    assert row["is_retired"] is True
    assert row["is_group_default"] is False
    assert await _journal_says(db, "виведена з ужитку і більше не типова для групи")


async def test_moving_the_default_to_another_group_takes_the_mark_off_it(
    client, make_worker, auth_cookie
):
    director = await make_worker("super_admin")
    welder = await _row(client, director, auth_cookie, "welder")

    res = await _update(client, director, auth_cookie, welder["id"], {"group_code": "solderer"})

    assert res.status_code == 200, res.text
    row = await _row(client, director, auth_cookie, "welder")
    assert row["group_code"] == "solderer"
    assert row["is_group_default"] is False


async def test_an_absent_group_leaves_it_and_null_clears_it(
    client, make_worker, auth_cookie, pay_rate
):
    director = await make_worker("super_admin")
    post = await _row(
        client,
        director,
        auth_cookie,
        (await _create(client, director, auth_cookie, group_code="handyman")).json()["data"][
            "value"
        ],
    )

    await _update(
        client, director, auth_cookie, post["id"], {"pay_rate_id": await pay_rate(high=True)}
    )
    assert (await _row(client, director, auth_cookie, post["value"]))["group_code"] == "handyman"

    await _update(client, director, auth_cookie, post["id"], {"group_code": None})
    assert (await _row(client, director, auth_cookie, post["value"]))["group_code"] is None


# ------------------------------------------------------------ «Права як у»


async def test_a_post_copied_from_a_post_wears_that_posts_bundle(
    client, db, make_worker, auth_cookie
):
    director = await make_worker("super_admin")
    source_role, source_rights = await _bundle_of(db, "senior_welder")

    created = await _create(
        client, director, auth_cookie, group_code="welder", rights_from_post="senior_welder"
    )

    assert created.status_code == 201, created.text
    role, rights = await _bundle_of(db, created.json()["data"]["value"])
    assert rights == source_rights
    assert role.rank == source_role.rank
    assert role.long_session == source_role.long_session
    assert role.is_management == source_role.is_management
    assert role.is_post_base is True
    assert await _journal_says(db, "права як у посади «Старший зварник»; група: Зварники")


async def test_a_post_copied_from_a_person_takes_their_effective_set(
    client, db, make_worker, auth_cookie
):
    director = await make_worker("super_admin")
    person = await make_worker(
        "senior", specialization="senior_welder", granted_permissions=["view_warehouse"]
    )
    created = await _create(client, director, auth_cookie, rights_from_worker=person.id)

    assert created.status_code == 201, created.text
    role, rights = await _bundle_of(db, created.json()["data"]["value"])
    # The personal tick travels with the copy; the rank is the bundle's.
    assert rights == {p.value for p in permissions_for_role("senior")} | {"view_warehouse"}
    assert role.rank == 1
    assert await _journal_says(db, f"права як у «{person.full_name}»")


async def test_both_sources_at_once_are_refused(client, make_worker, auth_cookie):
    director = await make_worker("super_admin")
    person = await make_worker("worker")

    res = await _create(
        client,
        director,
        auth_cookie,
        rights_from_post="welder",
        rights_from_worker=person.id,
    )

    assert res.status_code == 422, res.text
    assert "Оберіть одне джерело прав" in res.json()["detail"]


async def test_an_unknown_post_and_an_archived_person_are_not_sources(
    client, make_worker, auth_cookie
):
    director = await make_worker("super_admin")
    gone = await make_worker("worker", archived_at=now_kyiv())

    assert (
        await _create(client, director, auth_cookie, rights_from_post="nobody")
    ).status_code == 404
    assert (
        await _create(client, director, auth_cookie, rights_from_worker=gone.id)
    ).status_code == 404


async def test_the_hr_manager_may_not_copy_a_peer_or_anyone_above_her(
    client, db, make_worker, auth_cookie
):
    hr = await make_worker("hr")
    peer = await make_worker("hr", specialization="hr_manager")
    boss = await make_worker("shift_lead", specialization="shift_supervisor")

    for source in (peer, boss):
        name = f"Посада {uuid.uuid4().hex[:6]}"
        res = await client.post(
            "/api/v1/admin/specializations",
            json={"name": name, "rights_from_worker": source.id},
            headers=auth_cookie(hr),
        )
        assert res.status_code == 403, res.text
        assert "не нижче за ваш" in res.json()["detail"]
        # A refused source leaves no half-made post behind.
        written = (
            await db.execute(select(Specialization).where(Specialization.label_uk == name))
        ).scalar_one_or_none()
        assert written is None


async def test_the_hr_manager_may_not_copy_rights_she_does_not_hold(
    client, make_worker, auth_cookie
):
    hr = await make_worker("hr")

    res = await _create(client, hr, auth_cookie, rights_from_post="senior_welder")

    assert res.status_code == 403, res.text
    assert "є права, яких немає у вас" in res.json()["detail"]


async def test_the_workers_two_rights_are_the_floor_of_that_rule(
    client, db, make_worker, auth_cookie
):
    """HR holds no `print_labels`, yet every post created without a source
    receives it — so a copy of a line post granting the same two rights passes.
    """
    hr = await make_worker("hr")

    created = await _create(client, hr, auth_cookie, rights_from_post="welder")

    assert created.status_code == 201, created.text
    _, rights = await _bundle_of(db, created.json()["data"]["value"])
    assert "print_labels" in rights


async def test_a_maintenance_key_never_lands_below_rank_six(client, make_worker, auth_cookie):
    director = await make_worker("super_admin")
    # Planted by hand: every door that grants the key refuses it below rank 6,
    # so only a row written around them can carry it — and a copy must not
    # launder it into a post.
    person = await make_worker("sub_admin", granted_permissions=["view_as_other"])

    res = await _create(client, director, auth_cookie, rights_from_worker=person.id)

    assert res.status_code == 403, res.text
    assert "ключ обслуговування" in res.json()["detail"]
