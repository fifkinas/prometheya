"""«К-N6»: a post change offers the post's rights instead of wiping them unasked.

Until 11.09.2026 `apply_post_rights` wiped a person's personal exceptions on
every post change, after one `confirm()` that did not say which. The owner's
question 11 was answered (a): «Застосувати права посади» stays the default,
«Залишити персональні винятки» sits beside it, and every right is named. The
server half, pinned here:

- `keep_overrides=true` repoints the bundle and leaves both arrays alone;
- the default — and every older client, by omission — still wipes them;
- `POST /admin/worker/{id}/rights/apply-post-base` is the wipe without a post
  change, behind ASSIGN_ROLES and the rank ladder;
- the dossier payload says `has_custom_rights` — which counts a bundle that is
  not the post's own as well as a personal exception (the «К-N8» review) — and
  `post_base`, which is what that press would actually do, so the panel can
  name the move and warn about the logout on exactly the presses that cause one;
- two clones of one bundle are repointed silently, the branch `apply_post_rights`
  has had since D1: a bundle's NAME may not end a shift's tablet session.
"""

import pytest
from sqlalchemy import select

from core.permissions import PERMISSION_LABELS, Permission, ordered_permissions
from core.role_registry import (
    BUILTIN_ROLES,
    SUPERVISOR_RANK,
    get_role,
    refresh_roles,
    role_label,
)
from core.security import permissions_for
from database.models import Specialization, Worker, WorkerJournalEntry
from services.admin_rights import has_custom_rights, update_post_rights
from services.role_service import KEEP_SECTIONS

pytestmark = pytest.mark.db

GRANTED = Permission.ACCESS_CONTROL_PANEL.value
# A right every worker-grade base carries, so taking it away is a real
# deviation from the base and not a no-op row.
REVOKED = sorted(p.value for p in BUILTIN_ROLES["worker"].permissions)[0]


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
    """Raise a post's own bundle above «Працівник», through the one door that
    may edit a post base. Commits and refreshes the registry snapshot."""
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
        # «Р-16»: the group leader's base arrives narrowed to three sections
        # by its migration, and a bundle of rank 5 and up carries no list —
        # the «Права посади» modal sends null on that walk, so this does too.
        panel_sections=None if rank >= SUPERVISOR_RANK else KEEP_SECTIONS,
    )
    return spec


async def _fresh(db, worker_id: int) -> Worker:
    return (await db.execute(select(Worker).where(Worker.id == worker_id))).scalar_one()


async def _journal(db, worker_id: int) -> list[str]:
    rows = await db.execute(
        select(WorkerJournalEntry.details).where(WorkerJournalEntry.worker_id == worker_id)
    )
    return list(rows.scalars().all())


async def test_keep_keeps_both_arrays_and_repoints_the_bundle(db, client, make_worker, auth_cookie):
    """«Залишити персональні винятки»: the person lands on the new post's base
    with the same deviations on top — the bundle moves, the arrays do not."""
    boss = await make_worker("super_admin")
    spec = await _arm_post(db, boss)
    worker = await make_worker(
        "worker",
        specialization="solderer",
        granted_permissions=[GRANTED],
        revoked_permissions=[REVOKED],
    )

    res = await client.put(
        f"/api/v1/admin/worker/{worker.id}/specialization",
        headers=auth_cookie(boss),
        json={"specialization": "group_leader", "keep_overrides": True},
    )

    assert res.status_code == 200, res.text
    reset = res.json()["data"]["rights_reset"]
    assert reset["new_role"] == spec.default_role_code
    assert reset["kept_overrides"] == 2
    assert reset["removed_overrides"] == 0

    fresh = await _fresh(db, worker.id)
    assert fresh.specialization == "group_leader"
    assert fresh.system_role == spec.default_role_code
    assert fresh.granted_permissions == [GRANTED]
    assert fresh.revoked_permissions == [REVOKED]
    effective = permissions_for(fresh)
    # The new base arrived, and the personal overlay rode across it.
    assert Permission.SUBMIT_REPORTS in effective
    assert Permission.ACCESS_CONTROL_PANEL in effective
    assert Permission(REVOKED) not in effective
    assert "Посада змінена: персональні винятки збережено (2)" in await _journal(db, worker.id)


async def test_the_default_answer_still_wipes_them(db, client, make_worker, auth_cookie):
    """No `keep_overrides` is the default answer — the D1 wipe — and it is also
    what the mobile panel and any older tab send by omission."""
    boss = await make_worker("super_admin")
    await _arm_post(db, boss)
    worker = await make_worker(
        "worker",
        specialization="solderer",
        granted_permissions=[GRANTED],
        revoked_permissions=[REVOKED],
    )

    res = await client.put(
        f"/api/v1/admin/worker/{worker.id}/specialization",
        headers=auth_cookie(boss),
        json={"specialization": "group_leader"},
    )

    assert res.status_code == 200, res.text
    reset = res.json()["data"]["rights_reset"]
    assert reset["removed_overrides"] == 2
    assert reset["kept_overrides"] == 0

    fresh = await _fresh(db, worker.id)
    assert fresh.granted_permissions == []
    assert fresh.revoked_permissions == []
    assert Permission.ACCESS_CONTROL_PANEL not in permissions_for(fresh)
    assert any(
        line.endswith("застосовано права посади, знято винятків: 2")
        for line in await _journal(db, worker.id)
    )


async def test_keeping_nothing_is_the_ordinary_move(db, client, make_worker, auth_cookie):
    """With no deviations the two answers are one act; the journal says the
    ordinary one rather than «збережено (0)»."""
    boss = await make_worker("super_admin")
    await _arm_post(db, boss)
    worker = await make_worker("worker", specialization="solderer")

    res = await client.put(
        f"/api/v1/admin/worker/{worker.id}/specialization",
        headers=auth_cookie(boss),
        json={"specialization": "group_leader", "keep_overrides": True},
    )

    assert res.status_code == 200, res.text
    assert res.json()["data"]["rights_reset"]["kept_overrides"] == 0
    lines = await _journal(db, worker.id)
    assert any(line.endswith("застосовано права посади") for line in lines)
    assert not any("збережено" in line for line in lines)


async def test_apply_post_base_wipes_without_a_post_change(db, client, make_worker, auth_cookie):
    """«Повернути права посади»: the post stays, the exceptions go, and the
    cookie minted with a hand-granted right goes with them."""
    boss = await make_worker("super_admin")
    spec = await _spec(db, "solderer")
    worker = await make_worker(
        spec.default_role_code,
        specialization="solderer",
        granted_permissions=[GRANTED],
        revoked_permissions=[REVOKED],
    )
    version = worker.token_version

    res = await client.post(
        f"/api/v1/admin/worker/{worker.id}/rights/apply-post-base",
        headers=auth_cookie(boss),
    )

    assert res.status_code == 200, res.text
    data = res.json()["data"]
    assert data["changed"] is True
    assert data["removed_overrides"] == 2

    fresh = await _fresh(db, worker.id)
    assert fresh.specialization == "solderer"
    assert fresh.system_role == spec.default_role_code
    assert fresh.granted_permissions == []
    assert fresh.revoked_permissions == []
    assert not await has_custom_rights(db, fresh)
    assert fresh.token_version == version + 1
    assert any(
        line.startswith(f"Повернуто права посади '{fresh.full_name}'")
        and line.endswith("знято винятків: 2")
        for line in await _journal(db, worker.id)
    )


async def test_giving_back_a_revoked_right_ends_no_session(db, client, make_worker, auth_cookie):
    """Only hand-REVOKED rights on the row: the wipe gives back and takes
    nothing, so nobody is logged off the tablet for it."""
    boss = await make_worker("super_admin")
    spec = await _spec(db, "solderer")
    worker = await make_worker(
        spec.default_role_code, specialization="solderer", revoked_permissions=[REVOKED]
    )
    version = worker.token_version

    res = await client.post(
        f"/api/v1/admin/worker/{worker.id}/rights/apply-post-base",
        headers=auth_cookie(boss),
    )

    assert res.status_code == 200, res.text
    assert res.json()["data"]["sessions_ended"] == 0
    fresh = await _fresh(db, worker.id)
    assert fresh.revoked_permissions == []
    assert fresh.token_version == version


async def test_the_ladder_refuses_a_post_base_above_the_actor(db, client, make_worker, auth_cookie):
    """HR holds ASSIGN_ROLES at rank 4. A row can still wear «Працівник» while
    its post's own base was raised to 5 — emptying two arrays must not be the
    road onto that bundle."""
    boss = await make_worker("super_admin")
    await _arm_post(db, boss, rank=5)
    hr = await make_worker("hr")
    worker = await make_worker(
        "worker", specialization="group_leader", granted_permissions=[GRANTED]
    )

    res = await client.post(
        f"/api/v1/admin/worker/{worker.id}/rights/apply-post-base",
        headers=auth_cookie(hr),
    )

    assert res.status_code == 403, res.text
    fresh = await _fresh(db, worker.id)
    assert fresh.system_role == "worker"
    assert fresh.granted_permissions == [GRANTED]


async def test_your_own_rights_are_not_yours_to_give_back(db, client, make_worker, auth_cookie):
    """The same self rule as every checkbox of «Права»."""
    boss = await make_worker("super_admin", revoked_permissions=[REVOKED])

    res = await client.post(
        f"/api/v1/admin/worker/{boss.id}/rights/apply-post-base",
        headers=auth_cookie(boss),
    )

    assert res.status_code == 403, res.text
    assert (await _fresh(db, boss.id)).revoked_permissions == [REVOKED]


async def test_apply_post_base_is_behind_assign_roles(db, client, make_worker, auth_cookie):
    actor = await make_worker("worker")
    worker = await make_worker("worker", granted_permissions=[GRANTED])

    res = await client.post(
        f"/api/v1/admin/worker/{worker.id}/rights/apply-post-base",
        headers=auth_cookie(actor),
    )

    assert res.status_code == 403, res.text


async def test_the_dossier_payload_says_whether_there_is_anything_to_give_back(
    db, client, make_worker, auth_cookie
):
    boss = await make_worker("super_admin")
    spec = await _spec(db, "solderer")
    # Both of them on the post's OWN bundle: since the «К-N8» review the flag
    # also counts a bundle that is not the post's base, and a solderer wearing
    # «Працівник» is exactly that — the case the test below is about.
    plain = await make_worker(spec.default_role_code, specialization="solderer")
    custom = await make_worker(
        spec.default_role_code, specialization="solderer", revoked_permissions=[REVOKED]
    )

    for person, expected in ((plain, False), (custom, True)):
        res = await client.get(
            f"/api/v1/admin/worker/{person.id}/permissions", headers=auth_cookie(boss)
        )
        assert res.status_code == 200, res.text
        assert res.json()["data"]["has_custom_rights"] is expected


async def test_a_bundle_that_is_not_the_posts_own_counts_as_a_custom_right(
    db, client, make_worker, auth_cookie
):
    """The one case «Повернути права посади» exists for (the «К-N8» review,
    11.09.2026): a senior appointed before D1 wears `sub_admin` with both
    arrays empty, so a flag that counted only personal exceptions hid the
    button from exactly the person it was built for. One press puts him on his
    post's own base.
    """
    boss = await make_worker("super_admin")
    spec = await _spec(db, "solderer")
    senior = await make_worker("sub_admin", specialization="solderer")
    assert not senior.granted_permissions and not senior.revoked_permissions
    assert senior.system_role != spec.default_role_code

    res = await client.get(
        f"/api/v1/admin/worker/{senior.id}/permissions", headers=auth_cookie(boss)
    )
    assert res.status_code == 200, res.text
    assert res.json()["data"]["has_custom_rights"] is True

    res = await client.post(
        f"/api/v1/admin/worker/{senior.id}/rights/apply-post-base",
        headers=auth_cookie(boss),
    )

    assert res.status_code == 200, res.text
    # Nothing personal went — the bundle itself was the deviation.
    assert res.json()["data"]["removed_overrides"] == 0
    fresh = await _fresh(db, senior.id)
    assert fresh.system_role == spec.default_role_code
    assert not await has_custom_rights(db, fresh)


async def test_the_payload_says_what_giving_the_rights_back_would_do(
    db, client, make_worker, auth_cookie
):
    """Both sentences under «Повернути права посади» are written from here.

    The person the «К-N8» review widened the button for has no marked checkbox
    to point at, so the panel names the bundle he leaves instead — and the move
    ends his sessions with both of his arrays empty, which is the one press the
    warning used to be silent about.
    """
    boss = await make_worker("super_admin")
    spec = await _spec(db, "solderer")
    senior = await make_worker("sub_admin", specialization="solderer")

    res = await client.get(
        f"/api/v1/admin/worker/{senior.id}/permissions", headers=auth_cookie(boss)
    )

    assert res.status_code == 200, res.text
    data = res.json()["data"]
    # The post's own base, not the bundle the person is wearing.
    assert data["post_base"]["label"] == role_label(spec.default_role_code)
    assert data["post_base"]["label"] != data["role_label"]
    assert data["post_base"]["moves_bundle"] is True
    assert data["post_base"]["ends_sessions"] is True


async def test_two_clones_of_one_bundle_are_repointed_without_logging_anybody_off(
    db, client, make_worker, auth_cookie
):
    """A solderer wearing the WELDER post's base: two «Працівник» clones, so
    the codes differ and the rights do not. The pointer moves and nothing else
    does — no bump, no journal, nobody off the tablet — and the payload says so
    before the press, so the panel does not warn about a logout that never comes.
    """
    boss = await make_worker("super_admin")
    solderer = await _spec(db, "solderer")
    welder = await _spec(db, "welder")
    worker = await make_worker(welder.default_role_code, specialization="solderer")
    version = worker.token_version
    assert await has_custom_rights(db, worker)

    res = await client.get(
        f"/api/v1/admin/worker/{worker.id}/permissions", headers=auth_cookie(boss)
    )
    assert res.status_code == 200, res.text
    assert res.json()["data"]["post_base"]["moves_bundle"] is True
    assert res.json()["data"]["post_base"]["ends_sessions"] is False

    res = await client.post(
        f"/api/v1/admin/worker/{worker.id}/rights/apply-post-base",
        headers=auth_cookie(boss),
    )

    assert res.status_code == 200, res.text
    assert res.json()["data"]["sessions_ended"] == 0
    fresh = await _fresh(db, worker.id)
    assert fresh.system_role == solderer.default_role_code
    assert fresh.token_version == version
    assert await _journal(db, worker.id) == []
    assert not await has_custom_rights(db, fresh)


async def test_a_retired_code_is_named_beside_the_arrays_and_counted_in_the_wipe(
    db, client, make_worker, auth_cookie
):
    """A right dropped from the code leaves its value on the row.

    `granted` carries the known codes only — the matrix has no row to badge for
    a retired one — so it travels in `unknown_overrides` instead. Both counts
    are of the same thing: a dialog that named one exception while the journal
    reported two would be offering an answer about somebody else's rights.
    """
    boss = await make_worker("super_admin")
    spec = await _spec(db, "solderer")
    worker = await make_worker(
        spec.default_role_code,
        specialization="solderer",
        granted_permissions=["zeta_retired"],
    )

    res = await client.get(
        f"/api/v1/admin/worker/{worker.id}/permissions", headers=auth_cookie(boss)
    )
    assert res.status_code == 200, res.text
    data = res.json()["data"]
    assert data["granted"] == []
    assert data["unknown_overrides"] == {"granted": ["zeta_retired"], "revoked": []}
    assert data["has_custom_rights"] is True

    res = await client.post(
        f"/api/v1/admin/worker/{worker.id}/rights/apply-post-base",
        headers=auth_cookie(boss),
    )

    assert res.status_code == 200, res.text
    assert res.json()["data"]["removed_overrides"] == 1
    fresh = await _fresh(db, worker.id)
    assert fresh.granted_permissions == []
    assert any(line.endswith("знято винятків: 1") for line in await _journal(db, worker.id))


def _bundle(code: str) -> set[Permission]:
    """A bundle's rights from the registry snapshot the payload itself reads.

    The snapshot has to be warm for a `post_{id}` row — `refresh_roles` is what
    warms it, and the two tests below call it for the same reason the payload
    needs it. A miss is not a crash in production: `post_base_plan` reads the
    registry the way `_base_permissions` does, so an unknown target bundle
    over-warns (everything lost, the password with it) rather than under-warns.
    In a live process the 60 s refresh and the startup load mean the row is
    there; in a test process nothing has asked for it yet.
    """
    role = get_role(code)
    assert role is not None, code
    return set(role.permissions)


async def _post_base(client, auth_cookie, boss, worker_id: int) -> dict:
    res = await client.get(
        f"/api/v1/admin/worker/{worker_id}/permissions", headers=auth_cookie(boss)
    )
    assert res.status_code == 200, res.text
    return res.json()["data"]["post_base"]


async def test_the_payload_names_every_right_a_foreman_would_lose_and_the_password_with_it(
    client, make_worker, auth_cookie
):
    """«Л-0» (12.09.2026): the press is honest about the one row it can ruin.

    The foreman's post has no row in «Довідник посад» — `c9d5e7f3a8b2` left
    `sub_admin` out of it — so «the post's base» is «Працівник» by fallback,
    and giving the rights back would take the plant, the roster tools and the
    export from him and end his password login. The dialog used to name a move
    between two bundles and nothing else; every right and the password are
    named now, and so is why the base is not the post he reads on his card.
    """
    boss = await make_worker("super_admin")
    foreman = await make_worker("sub_admin", specialization="sub_admin")

    base = await _post_base(client, auth_cookie, boss, foreman.id)

    assert base["post_in_dictionary"] is False
    assert base["label"] == role_label("worker")
    assert base["moves_bundle"] is True
    expected = ordered_permissions(_bundle("sub_admin") - _bundle("worker"))
    assert [row["code"] for row in base["losing"]] == [p.value for p in expected]
    assert Permission.VIEW_ALL_LOGS.value in [row["code"] for row in base["losing"]]
    assert all(
        row["label_uk"] == PERMISSION_LABELS[Permission(row["code"])] for row in base["losing"]
    )
    assert base["loses_password_login"] is True
    assert base["ends_sessions"] is True


async def test_a_senior_on_his_posts_own_base_has_nothing_to_lose(
    db, client, make_worker, auth_cookie
):
    """The post-D1 shape: the clone IS the post's base, so the press is a no-op
    and the payload says so with three empty answers — nothing lost, no
    password ended, the post found in the dictionary."""
    await refresh_roles(db)
    boss = await make_worker("super_admin")
    spec = await _spec(db, "senior_welder")
    senior = await make_worker(spec.default_role_code, specialization="senior_welder")

    base = await _post_base(client, auth_cookie, boss, senior.id)

    assert base["post_in_dictionary"] is True
    assert base["post_label"] == spec.label_uk
    assert base["moves_bundle"] is False
    assert base["losing"] == []
    assert base["loses_password_login"] is False


async def test_a_pre_d1_senior_keeps_his_password_and_loses_the_plant(
    db, client, make_worker, auth_cookie
):
    """The «К-N8» person once more, now with the list: a senior welder still
    wearing «Бригадир». His post's own base is a clone of «Старший», which is
    `long_session`, so the password stays — what goes is the plant-wide part
    of «Бригадир». The plant census of 14.09.2026 found nobody in this shape,
    so «c7e3a1d9b620» moves no senior and this button is the only thing that
    does: the table below is what the director reads before pressing it.

    The registry is warmed first: the target here is a `post_{id}` row seeded by
    a migration, and a cold snapshot would make the payload over-warn about a
    password that is not going anywhere — which is the answer a live process,
    refreshed at startup and every 60 s, never gives.
    """
    await refresh_roles(db)
    boss = await make_worker("super_admin")
    spec = await _spec(db, "senior_welder")
    senior = await make_worker("sub_admin", specialization="senior_welder")

    base = await _post_base(client, auth_cookie, boss, senior.id)

    assert base["post_in_dictionary"] is True
    assert base["moves_bundle"] is True
    assert base["loses_password_login"] is False
    losing = {row["code"] for row in base["losing"]}
    assert losing == {p.value for p in _bundle("sub_admin") - _bundle(spec.default_role_code)}
    assert Permission.VIEW_ALL_LOGS.value in losing
    assert Permission.PRINT_LABELS.value not in losing


# ── «Ч-1»: the self-mark switch follows the post ─────────────────────────────


async def _profile_lines(db, worker_id: int) -> list[str]:
    return [line for line in await _journal(db, worker_id) if "може відмічати себе" in line]


async def test_a_move_onto_a_senior_post_turns_the_switch_on_and_says_so(
    db, client, make_worker, auth_cookie
):
    boss = await make_worker("super_admin")
    worker = await make_worker("worker", specialization="solderer", can_mark_self=False)

    res = await client.put(
        f"/api/v1/admin/worker/{worker.id}/specialization",
        headers=auth_cookie(boss),
        json={"specialization": "senior_solderer"},
    )

    assert res.status_code == 200, res.text
    fresh = await _fresh(db, worker.id)
    assert fresh.can_mark_self is True
    lines = await _profile_lines(db, worker.id)
    assert len(lines) == 1 and lines[0].endswith("може відмічати себе: Так")


async def test_a_move_off_it_turns_the_switch_off_and_says_so(db, client, make_worker, auth_cookie):
    boss = await make_worker("super_admin")
    senior = await make_worker(
        "senior", specialization="senior_solderer", can_mark_self=True, phone="+380501110011"
    )

    res = await client.put(
        f"/api/v1/admin/worker/{senior.id}/specialization",
        headers=auth_cookie(boss),
        json={"specialization": "solderer"},
    )

    assert res.status_code == 200, res.text
    fresh = await _fresh(db, senior.id)
    assert fresh.can_mark_self is False
    lines = await _profile_lines(db, senior.id)
    assert len(lines) == 1 and lines[0].endswith("може відмічати себе: Ні")


async def test_a_move_between_two_default_on_posts_writes_no_switch_line(
    db, client, make_worker, auth_cookie
):
    boss = await make_worker("super_admin")
    senior = await make_worker(
        "senior", specialization="senior_welder", can_mark_self=True, phone="+380501110012"
    )

    res = await client.put(
        f"/api/v1/admin/worker/{senior.id}/specialization",
        headers=auth_cookie(boss),
        json={"specialization": "senior_solderer"},
    )

    assert res.status_code == 200, res.text
    assert (await _fresh(db, senior.id)).can_mark_self is True
    assert await _profile_lines(db, senior.id) == []


async def test_a_hand_on_the_switch_in_the_same_save_wins_over_the_default(
    db, client, make_worker, auth_cookie
):
    boss = await make_worker("super_admin")
    worker = await make_worker("worker", specialization="solderer", can_mark_self=False)

    res = await client.put(
        f"/api/v1/admin/worker/{worker.id}/specialization",
        headers=auth_cookie(boss),
        json={"specialization": "senior_solderer", "can_mark_self": False},
    )

    assert res.status_code == 200, res.text
    assert (await _fresh(db, worker.id)).can_mark_self is False


async def test_apply_post_base_returns_the_switch_to_the_posts_default(
    db, client, make_worker, auth_cookie
):
    """«Повернути права посади» puts the switch back where the post starts it."""
    boss = await make_worker("super_admin")
    spec = await _spec(db, "senior_solderer")
    senior = await make_worker(
        spec.default_role_code,
        specialization="senior_solderer",
        granted_permissions=[GRANTED],
        can_mark_self=False,
        phone="+380501110013",
    )

    res = await client.post(
        f"/api/v1/admin/worker/{senior.id}/rights/apply-post-base",
        headers=auth_cookie(boss),
    )

    assert res.status_code == 200, res.text
    assert res.json()["data"]["changed"] is True
    fresh = await _fresh(db, senior.id)
    assert fresh.can_mark_self is True
    assert any(
        line.startswith(f"Повернуто права посади '{fresh.full_name}'")
        and line.endswith("може відмічати себе: Так")
        for line in await _journal(db, senior.id)
    )


async def test_apply_post_base_leaves_an_unmoved_switch_out_of_the_line(
    db, client, make_worker, auth_cookie
):
    boss = await make_worker("super_admin")
    spec = await _spec(db, "solderer")
    worker = await make_worker(
        spec.default_role_code,
        specialization="solderer",
        granted_permissions=[GRANTED],
        can_mark_self=False,
    )

    res = await client.post(
        f"/api/v1/admin/worker/{worker.id}/rights/apply-post-base",
        headers=auth_cookie(boss),
    )

    assert res.status_code == 200, res.text
    assert (await _fresh(db, worker.id)).can_mark_self is False
    assert await _profile_lines(db, worker.id) == []
