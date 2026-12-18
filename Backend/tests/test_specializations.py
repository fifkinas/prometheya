"""
The specializations dictionary (owner decision D-5).

The assignable-posts list used to live in code, so adding a post for the
plant meant a deploy — and the update path never validated at all, so any
string could be written as a specialization. These tests pin the rules that
make the dictionary safe: retirement blocks NEW assignment only, a post code
spelled exactly like a BUNDLE code can never enter it, and a rates-only edit
of a worker holding a retired post still saves.

«Ж-1b» (05.09.2026) changed what the second rule is about. It used to keep
'shift_supervisor' and 'director' out as well, because the application read
management out of the post STRING and a dictionary row spelled that way was a
ladder up. Both are ordinary rows now with their own `post_{id}` bundles, and
what stops a foreman handing one out is the rank ladder — a 403 about the
bundle he may not grant, rather than a 422 about a post that does not exist.
The refusal that remains is narrower and is about nothing but ambiguity:
'sub_admin', 'super_admin' and 'hr' are live bundle codes, and a post spelled
the same makes the handful of places where the two namespaces meet unable to
say which of them they are naming.
"""

import uuid

import pytest
from sqlalchemy.future import select

from core.permissions import Permission
from core.security import permissions_for
from database.models import AdminActionLog, Role, Specialization, Worker
from services.admin_authority import PLAIN_POST_REFUSAL
from services.admin_posts import POST_RATE_REFUSAL
from services.pay_rates import payroll_settings
from services.spec_order import _MANAGEMENT_HEAD

pytestmark = pytest.mark.db

# The non-specialization half of the profile payload. It used to carry the four
# pay rates as well, because omitting them zeroed somebody's pay; they left the
# payload with audit M-6, and the visibility flag is what remains.
PROFILE = {"is_hidden": False}


async def test_the_assignable_list_is_served_from_the_dictionary(client, make_worker, auth_cookie):
    foreman = await make_worker("sub_admin")

    res = await client.get("/api/v1/admin/specializations", headers=auth_cookie(foreman))

    assert res.status_code == 200, res.text
    by_value = {row["value"]: row["label"] for row in res.json()["data"]}
    assert by_value.get("solderer") == "Паяльщик", "посіяні посади мають бути в списку з перекладом"

    # The plant's two top job titles are rows in this list since «Ж-1b»
    # (05.09.2026). They were free-text strings two people carried and the
    # dictionary had no word for, so the dossier's Select could only offer them
    # as «(керівна посада)», greyed out, on the card of the person holding one.
    # Being IN the list is not being assignable by whoever is reading it — the
    # rank ladder decides that on save, which is what the two tests below are.
    assert by_value.get("director") == "Директор"
    assert by_value.get("shift_supervisor") == "Керівник зміни"


async def test_the_list_says_which_posts_are_trainee_posts(client, db, make_worker, auth_cookie):
    """The three people forms suggest «Стажер» for «Оформлення» off this flag
    (owner, 11.09.2026, N2). Without it in the payload the suggestion never
    fires, and the frontend tests would still pass on their mocks."""
    foreman = await make_worker("sub_admin")
    trainee_code = f"trial_{uuid.uuid4().hex[:8]}"
    db.add(
        Specialization(
            code=trainee_code, label_uk="Стажер тест", is_trainee=True, display_order=880
        )
    )
    await db.flush()

    res = await client.get("/api/v1/admin/specializations", headers=auth_cookie(foreman))

    assert res.status_code == 200, res.text
    flags = {row["value"]: row["is_trainee"] for row in res.json()["data"]}
    assert flags[trainee_code] is True
    assert flags["solderer"] is False


async def test_a_new_post_becomes_assignable_and_a_duplicate_is_refused(
    client, make_worker, auth_cookie
):
    director = await make_worker("super_admin")

    created = await client.post(
        "/api/v1/admin/specializations",
        json={"name": "  Фрезерувальник  "},
        headers=auth_cookie(director),
    )
    assert created.status_code == 201, created.text
    # Since f3b8d2c6a917 the typed name is the LABEL and the stored code is its
    # slug, so the trimming this asserts is visible on `label` — leading and
    # trailing spaces in the code would be invisible under the slug rule
    # (they transliterate to nothing) and the defect would come straight back.
    assert created.json()["data"]["label"] == "Фрезерувальник", "зайві пробіли мали зникнути"
    assert created.json()["data"]["value"] == "frezeruvalnyk"

    reg = await client.post(
        "/api/v1/admin/workers",
        json={
            "full_name": f"Фрезерувальник Новий {uuid.uuid4().hex[:6]}",
            "specialization": "frezeruvalnyk",
        },
        headers=auth_cookie(director),
    )
    assert reg.status_code == 201, reg.text

    dup = await client.post(
        "/api/v1/admin/specializations",
        json={"name": "фрезерувальник"},
        headers=auth_cookie(director),
    )
    assert dup.status_code == 409, dup.text


async def test_retirement_blocks_new_assignment_but_never_mutates_holders(
    client, db, make_worker, auth_cookie
):
    director = await make_worker("super_admin")
    holder = await make_worker("worker", specialization="solderer")
    other = await make_worker("worker", specialization="welder")

    manage = await client.get("/api/v1/admin/specializations/manage", headers=auth_cookie(director))
    assert manage.status_code == 200, manage.text
    solderer_id = next(r["id"] for r in manage.json()["data"] if r["value"] == "solderer")

    retired = await client.put(
        f"/api/v1/admin/specializations/{solderer_id}",
        json={"is_retired": True},
        headers=auth_cookie(director),
    )
    assert retired.status_code == 200, retired.text

    # Gone from the assignable list...
    listing = await client.get("/api/v1/admin/specializations", headers=auth_cookie(director))
    assert "solderer" not in {r["value"] for r in listing.json()["data"]}

    # ...cannot be handed to anyone else...
    refused = await client.put(
        f"/api/v1/admin/worker/{other.id}/specialization",
        json={"specialization": "solderer", **PROFILE},
        headers=auth_cookie(director),
    )
    assert refused.status_code == 422, refused.text

    # ...but the worker already holding it can still be saved, post and all.
    kept = await client.put(
        f"/api/v1/admin/worker/{holder.id}/specialization",
        json={"specialization": "solderer", **PROFILE, "phone": "+380501112233"},
        headers=auth_cookie(director),
    )
    assert kept.status_code == 200, kept.text
    holder_row = (await db.execute(select(Worker).where(Worker.id == holder.id))).scalar_one()
    assert holder_row.specialization == "solderer", (
        "виведення з ужитку не сміє чіпати власників посади"
    )

    # Restored: assignable again.
    restored = await client.put(
        f"/api/v1/admin/specializations/{solderer_id}",
        json={"is_retired": False},
        headers=auth_cookie(director),
    )
    assert restored.status_code == 200, restored.text
    allowed = await client.put(
        f"/api/v1/admin/worker/{other.id}/specialization",
        json={"specialization": "solderer", **PROFILE},
        headers=auth_cookie(director),
    )
    assert allowed.status_code == 200, allowed.text


async def test_a_post_nobody_added_still_cannot_be_assigned(client, make_worker, auth_cookie):
    """
    The update path used to accept ANY string. 422 is the dictionary saying it
    has no such row, and since «Ж-1b» that is the only thing it says
    here: 'shift_supervisor' stood beside «космонавт» in this list until
    05.09.2026 because the application read management out of the post string,
    so writing that word onto a card was a self-promotion route. It is a row
    now, and the rank ladder guards it instead — the next test.
    """
    director = await make_worker("super_admin")
    worker = await make_worker("worker")

    res = await client.put(
        f"/api/v1/admin/worker/{worker.id}/specialization",
        json={"specialization": "космонавт", **PROFILE},
        headers=auth_cookie(director),
    )
    assert res.status_code == 422, res.text


async def test_the_top_of_the_ladder_hands_out_the_top_job_titles(
    client, db, make_worker, auth_cookie
):
    """«Керівник зміни» is a post a director assigns, and the bundle follows it.

    This is the whole shape of «Ж-1b» in one save. The post owns its rights
    (`default_role_code = post_{id}`, a CI gate), so appointing somebody to it
    IS giving them the bundle — no second screen, no bundle picker, which is
    the machinery D1 put in place and this batch finally has a job title to
    put through it.
    """
    director = await make_worker("super_admin")
    worker = await make_worker("worker")
    post_bundle = (
        await db.execute(
            select(Specialization.default_role_code).where(
                Specialization.code == "shift_supervisor"
            )
        )
    ).scalar_one()

    res = await client.put(
        f"/api/v1/admin/worker/{worker.id}/specialization",
        json={"specialization": "shift_supervisor", **PROFILE},
        headers=auth_cookie(director),
    )

    assert res.status_code == 200, res.text
    row = (await db.execute(select(Worker).where(Worker.id == worker.id))).scalar_one()
    assert row.specialization == "shift_supervisor"
    assert row.system_role == post_bundle


async def test_a_foreman_is_refused_the_top_job_titles_by_the_ladder(
    client, db, make_worker, auth_cookie
):
    """403 about the bundle, not 422 about the post.

    The two answers mean different things and the difference is the point of
    the change. Until «Ж-1b» a foreman aiming «Керівник зміни» at somebody was
    told the post did not exist, which was true and was also the only thing
    standing between him and a promotion he had written himself. Now the post
    exists, he can see it in the dropdown, and what refuses him is the rule
    that refuses every other over-reach: the post's bundle stands at rank 5 and
    he stands at rank 3.

    `refresh_roles` first, deliberately. The suite runs on BUILTIN_ROLES (see
    `fresh_role_registry`), which holds no `post_{id}` bundle at all — every
    post clone floors to «Працівник» there, so without this the ladder would
    be asked about rank 0 and would let him through. Production runs the
    registry loaded from the table, and that is the state under test.
    """
    from core.role_registry import refresh_roles

    foreman = await make_worker("sub_admin")
    worker = await make_worker("worker")
    await refresh_roles(db)

    res = await client.put(
        f"/api/v1/admin/worker/{worker.id}/specialization",
        json={"specialization": "shift_supervisor", **PROFILE},
        headers=auth_cookie(foreman),
    )

    assert res.status_code == 403, res.text
    # «Ж-13» (P-239): a post that hands out rights is the key's, and the
    # foreman holds no key, so that rule answers before the ladder does; its
    # sentence says who gives the post, which is the repair.
    assert res.json()["detail"] == PLAIN_POST_REFUSAL
    row = (await db.execute(select(Worker).where(Worker.id == worker.id))).scalar_one()
    assert row.specialization != "shift_supervisor", "відмова все одно записала посаду"


@pytest.mark.parametrize("code", ["sub_admin", "super_admin", "hr"])
async def test_a_post_named_like_a_bundle_never_enters_the_dictionary(
    client, make_worker, auth_cookie, code
):
    """Three codes, and they are refused for ambiguity rather than for rank.

    `workers.specialization` and `workers.system_role` are different namespaces
    that meet in a handful of places — the label maps, the pinned sort head —
    and a post code spelled exactly like a live bundle makes those places
    unable to say which of the two they are naming. 'director' and
    'shift_supervisor' came off this list in «Ж-1b» because they are not bundle
    codes: one never was, and the other stopped being one in e5b2c8a41f36.
    """
    director = await make_worker("super_admin")

    res = await client.post(
        "/api/v1/admin/specializations",
        json={"name": code},
        headers=auth_cookie(director),
    )
    assert res.status_code == 422, res.text


# Dictionary rows whose rank is pinned in services/spec_order.py rather than
# taken from display_order. They still occupy a slot in the drag-order, so a
# test that computes an expected DICT_ORDER_BASE offset has to count them.
#
# «Директор» and «Керівник зміни» became rows in «Ж-1b» (05.09.2026) and kept
# the pin they already had as free-text strings, for the same reason
# «Програміст» has one — the plant reads its top names first in every roster
# and every sheet, and a director who drags his own row down «Довідник посад»
# must not thereby move himself to the bottom of every timesheet.
#
# DERIVED, never hand-copied. It was a hand-copy until «Л-2c» (17.09.2026)
# pinned 'hr_manager' in the module and not here: the drag test below then
# read the head-ranked post as a dragged one and failed on the drift — which
# is the very defect `spec_order`'s own docstring is written about. Three of
# the map's codes are bundles that never enter the dictionary, so they never
# appear in a payload and widening the tuple past them costs nothing.
PINNED_POSTS = tuple(_MANAGEMENT_HEAD)


def test_the_pinned_head_is_written_out_here_so_a_new_pin_is_deliberate():
    """Pinning a code moves a person, so it may not happen as a refactor.

    A code in `_MANAGEMENT_HEAD` stops taking its rank from the dictionary the
    director drags, and starts reading in this fixed order in every roster,
    every timesheet and every sheet the plant prints. That is a decision about
    where a named human appears, so the set is written out once here and any
    addition fails this test until somebody says which name moved and why.
    `PINNED_POSTS` above is derived rather than copied, so this is the only
    place the list is typed twice — on purpose.
    """
    assert set(_MANAGEMENT_HEAD) == {
        "programmer",
        "director",
        "super_admin",
        "shift_supervisor",
        "sub_admin",
        # «HR-Менеджер» the bundle, and «HR-менеджер» the post seeded by
        # «c7e3a1d9b620» — the same person read from two columns, which is why
        # they sit next to each other.
        "hr",
        "hr_manager",
        # «БХ-1» (13.11.2026): «Бухгалтер» -- bundle and post share the code --
        # and the plant's order clerk read right after HR, with the office.
        "accountant",
        "order_clerk",
    }


async def _manage_ids(client, headers) -> list[int]:
    res = await client.get("/api/v1/admin/specializations/manage", headers=headers)
    assert res.status_code == 200, res.text
    return [row["id"] for row in res.json()["data"]]


async def test_reorder_persists_and_drives_the_priority_map(client, db, make_worker, auth_cookie):
    """The dragged order must survive a reload AND feed the report sort:
    spec_priority_map is what the salary sheet, the live board and the
    export sheet all rank by."""
    from services.spec_order import DICT_ORDER_BASE, spec_priority_map

    director = await make_worker("super_admin")
    ids = await _manage_ids(client, auth_cookie(director))
    reversed_ids = list(reversed(ids))

    res = await client.put(
        "/api/v1/admin/specializations/reorder",
        json={"ordered_ids": reversed_ids},
        headers=auth_cookie(director),
    )
    assert res.status_code == 200, res.text

    assert await _manage_ids(client, auth_cookie(director)) == reversed_ids, (
        "the dragged order did not persist"
    )

    manage = await client.get("/api/v1/admin/specializations/manage", headers=auth_cookie(director))
    codes = [row["value"] for row in manage.json()["data"]]
    priorities = await spec_priority_map(db)

    # Position N in the drag-order means rank DICT_ORDER_BASE + N. Read off the
    # payload rather than assuming position 1: «Програміст» occupies a slot in
    # the dictionary like any other post, but takes its rank from
    # _MANAGEMENT_HEAD, so it is not the row this assertion is about.
    dragged = [(i + 1, c) for i, c in enumerate(codes) if c not in PINNED_POSTS]
    position, first_code = dragged[0]
    assert priorities[first_code] == DICT_ORDER_BASE + position, (
        "the report sort does not follow the dragged order"
    )
    # Every dragged post keeps the order the panel shows.
    assert [c for _, c in dragged] == sorted((c for _, c in dragged), key=priorities.__getitem__)
    # Management heads outrank every dictionary post no matter the drag.
    assert priorities["Директор"] < priorities[first_code]


async def test_reorder_refuses_partial_lists_and_foremen(client, make_worker, auth_cookie):
    """A partial id list means a stale panel — refused, not guessed; and
    ordering the dictionary is MANAGE_SYSTEM, not a foreman's call."""
    director = await make_worker("super_admin")
    foreman = await make_worker("sub_admin")
    ids = await _manage_ids(client, auth_cookie(director))

    partial = await client.put(
        "/api/v1/admin/specializations/reorder",
        json={"ordered_ids": ids[:-1]},
        headers=auth_cookie(director),
    )
    assert partial.status_code == 422, partial.text

    refused = await client.put(
        "/api/v1/admin/specializations/reorder",
        json={"ordered_ids": ids},
        headers=auth_cookie(foreman),
    )
    assert refused.status_code == 403, refused.text


async def test_a_new_post_appends_to_the_end_of_the_order(client, make_worker, auth_cookie):
    director = await make_worker("super_admin")

    created = await client.post(
        "/api/v1/admin/specializations",
        json={"name": "Шліфувальник"},
        headers=auth_cookie(director),
    )
    assert created.status_code == 201, created.text

    listing = await client.get("/api/v1/admin/specializations", headers=auth_cookie(director))
    values = [row["value"] for row in listing.json()["data"]]
    assert values[-1] == "shlifuvalnyk", "a new post must land at the end of the drag-order"


async def test_the_merged_trainee_post_is_seeded_on_the_low_rate(client, make_worker, auth_cookie):
    """One «Стажер», assignable and priced LOW — and no trade-flavoured twin.

    The trial used to be seeded per trade — «Стажер паяльщик» beside
    «Стажер зварник» — both typed in by hand and therefore both Cyrillic codes.
    f3b8d2c6a917 merged them into the single English `trainee` row, because
    the five-day trial belongs to the PERSON and not to a solder/weld flavour
    of being new (owner, 03.09.2026).

    The rate is the half the merge could have broken silently: `day_amount`
    prices a historic day off the post stamped on it, so a trainee row that
    came out of the merge on the HIGH rate would reprice everybody's trial
    retroactively.
    """
    director = await make_worker("super_admin")

    manage = await client.get("/api/v1/admin/specializations/manage", headers=auth_cookie(director))
    assert manage.status_code == 200, manage.text
    rows = {r["value"]: r for r in manage.json()["data"]}

    assert "trainee" in rows, "посада «Стажер» має бути посіяна міграцією"
    assert rows["trainee"]["label"] == "Стажер"
    assert rows["trainee"]["pay_rate_label"] == "Звичайна", "«Стажер» не сміє мати високу ставку"
    assert rows["trainee"]["is_retired"] is False

    # The merged-away rows, named by what they read as: neither may survive,
    # under a Cyrillic code or a slugged one.
    survivors = {r["label"] for r in rows.values()} | set(rows)
    assert "Стажер паяльщик" not in survivors
    assert "Стажер зварник" not in survivors

    # The backfill half of the same migration: real solder/weld posts ARE high.
    for post in ("solderer", "welder", "senior_solderer", "senior_welder"):
        assert rows[post]["pay_rate_label"] == "Висока", f"«{post}» має бути на високій ставці"


async def test_the_rate_moves_without_touching_retirement(
    client, make_worker, auth_cookie, pay_rate
):
    """
    A partial payload changes only what it names: a pay_rate_id-only PUT
    must not restore a retired post, and a retire-only PUT must not reset the
    rate — the same None-means-unchanged contract as the worker profile.
    """
    director = await make_worker("super_admin")

    manage = await client.get("/api/v1/admin/specializations/manage", headers=auth_cookie(director))
    packer = next(r for r in manage.json()["data"] if r["value"] == "packer")
    assert packer["pay_rate_label"] == "Звичайна"
    high = await pay_rate(high=True)

    # Move the rate alone…
    raised = await client.put(
        f"/api/v1/admin/specializations/{packer['id']}",
        json={"pay_rate_id": high},
        headers=auth_cookie(director),
    )
    assert raised.status_code == 200, raised.text

    # …then retire with a payload that stays silent about the rate.
    retired = await client.put(
        f"/api/v1/admin/specializations/{packer['id']}",
        json={"is_retired": True},
        headers=auth_cookie(director),
    )
    assert retired.status_code == 200, retired.text

    manage = await client.get("/api/v1/admin/specializations/manage", headers=auth_cookie(director))
    row = next(r for r in manage.json()["data"] if r["value"] == "packer")
    assert row["pay_rate_id"] == high, "тихий payload скинув ставку"
    assert row["pay_rate_label"] == "Висока"
    assert row["is_retired"] is True


async def test_a_director_rewrites_another_directors_post(client, db, make_worker, auth_cookie):
    """
    The complaint this rule change answers: a director could not move a peer
    off «Директор» onto a shop-floor post, because _assert_can_manage refused
    equals. The top tier manages its own now; everyone below still cannot.
    """
    director = await make_worker("super_admin")
    peer = await make_worker("super_admin", specialization="director")

    resp = await client.put(
        f"/api/v1/admin/worker/{peer.id}/specialization",
        json={"specialization": "solderer", **PROFILE},
        headers=auth_cookie(director),
    )
    assert resp.status_code == 200, resp.text

    row = (await db.execute(select(Worker).where(Worker.id == peer.id))).scalar_one()
    assert row.specialization == "solderer"


async def test_a_foreman_still_cannot_rewrite_a_peers_post(client, make_worker, auth_cookie):
    """
    The reason the strictly-below rule survives below the top tier: a post
    hands out its own bundle since D1, so writing somebody's post is writing
    their rights, and letting foremen edit each other's post was a ladder to
    self-promotion. It used to be argued from the post STRING — 'shift_supervisor'
    was read as management wherever it appeared — and that reading is gone with
    «Ж-1b»; the rule it justified is not, because the bundle is the ladder now.
    """
    foreman = await make_worker("sub_admin")
    peer = await make_worker("sub_admin", specialization="solderer")

    resp = await client.put(
        f"/api/v1/admin/worker/{peer.id}/specialization",
        json={"specialization": "welder", **PROFILE},
        headers=auth_cookie(foreman),
    )
    assert resp.status_code == 403, resp.text


async def test_a_foreman_cannot_manage_the_dictionary(client, make_worker, auth_cookie):
    foreman = await make_worker("sub_admin")

    created = await client.post(
        "/api/v1/admin/specializations",
        json={"name": "Шліфувальник"},
        headers=auth_cookie(foreman),
    )
    assert created.status_code == 403, created.text

    manage = await client.get("/api/v1/admin/specializations/manage", headers=auth_cookie(foreman))
    assert manage.status_code == 403, manage.text


async def test_the_hr_manager_keeps_the_dictionary_without_the_rights_matrix(
    client, make_worker, auth_cookie
):
    """The owner, 21.08.2026: «когда бригадир добавит специальность hr».

    She registers everybody, so she is the one who finds out a post is missing,
    usually with the person standing in front of her. The dictionary used to sit
    under MANAGE_SYSTEM, which is also the audit log, the printer registry and
    «скинути явку за день» — not a trade anybody would make so that
    somebody may type a job title. MANAGE_POSTS is that trade split in two.
    """
    hr = await make_worker("hr")

    created = await client.post(
        "/api/v1/admin/specializations",
        json={"name": "Шліфувальник"},
        headers=auth_cookie(hr),
    )
    assert created.status_code == 201, created.text

    manage = await client.get("/api/v1/admin/specializations/manage", headers=auth_cookie(hr))
    assert manage.status_code == 200, manage.text

    # What did NOT come with it. From 27.08.2026 she read the bundles, because
    # she assigned them; «Ж-13» (P-239) took ASSIGN_ROLES off her bundle, so
    # the list is closed to her again. The matrix, the screen for EDITING
    # what a bundle contains, stayed behind MANAGE_SYSTEM throughout.
    matrix = await client.get("/api/v1/admin/roles", headers=auth_cookie(hr))
    assert matrix.status_code == 403, matrix.text

    rewritten = await client.put(
        "/api/v1/admin/roles/sub_admin",
        json={"permissions": ["print_labels"]},
        headers=auth_cookie(hr),
    )
    assert rewritten.status_code == 403, rewritten.text

    invented = await client.post(
        "/api/v1/admin/roles",
        json={"code": "shlifuvalnyk", "label": "Шліфувальники", "rank": 1, "permissions": []},
        headers=auth_cookie(hr),
    )
    assert invented.status_code == 403, invented.text


async def test_the_hr_manager_cannot_arm_a_post_with_a_management_bundle(
    client, db, make_worker, auth_cookie
):
    """The split hands out no new capability: she may name a post, not arm one.

    Before D1 the danger was the creation payload's default bundle; now a new
    post is born as a worker clone whoever adds it, and the only door that
    raises it — «Права посади» — is MANAGE_SYSTEM, refused to HR since
    21.08.2026. So the post lands harmless, and her attempt to arm it lands
    on the closed door.
    """
    hr = await make_worker("hr")

    created = await client.post(
        "/api/v1/admin/specializations",
        json={"name": "Начальник цеху"},
        headers=auth_cookie(hr),
    )
    assert created.status_code == 201, created.text
    post = created.json()["data"]

    armed = await client.put(
        f"/api/v1/admin/specializations/{post['id']}/permissions",
        json={"rank": 3, "is_management": True, "long_session": True},
        headers=auth_cookie(hr),
    )
    assert armed.status_code == 403, armed.text

    stored = (
        await db.execute(Specialization.__table__.select().where(Specialization.id == post["id"]))
    ).one()
    bundle = (
        await db.execute(Role.__table__.select().where(Role.code == stored.default_role_code))
    ).one()
    assert bundle.is_management is False
    assert bundle.long_session is False
    assert bundle.rank == 0


async def test_the_programmer_post_reads_first_and_hr_stops_sinking(db):
    """Owner instruction, 22.08.2026: «програміст» above the lot, then the rest.

    Both halves of the same defect. «Програміст» had to become a post that no
    drag can push down; HR had to stop falling through UNKNOWN_ORDER, which
    put the HR manager below every worker in the plant in every report.
    """
    from services.spec_order import DICT_ORDER_BASE, UNKNOWN_ORDER, spec_priority_map

    ranks = await spec_priority_map(db)

    assert ranks["programmer"] == 1, "«Програміст» має бути найпершим"
    assert ranks["Програміст"] == 1, "мітка й код мають ранжуватися однаково"

    # Post codes and bundle codes in one map, on purpose: `spec_rank` reads the
    # post first and falls back to the bundle, because a management account may
    # carry its identity in either column. 'director' and 'shift_supervisor'
    # are the post half — dictionary rows since «Ж-1b» (05.09.2026), free-text
    # strings before it, and pinned here through both.
    for below in ("director", "super_admin", "shift_supervisor", "sub_admin", "hr"):
        assert ranks["programmer"] < ranks[below], f"{below} не може бути вище програміста"

    assert ranks["hr"] < DICT_ORDER_BASE, "HR-менеджер має стояти над посадами довідника"
    assert ranks["hr"] != UNKNOWN_ORDER, "HR-менеджер більше не падає в кінець списку"
    assert ranks["sub_admin"] < ranks["hr"], "бригадир лишається вище HR"


async def test_one_label_for_two_heads_and_the_retired_word_is_left_unranked(db):
    """«Ж-1b» (05.09.2026) gave the post `director` and the bundle `super_admin`
    the same Ukrainian name, and this pins what the label space does about it.

    The map is keyed by codes AND by labels, so «Директор» is now claimed
    twice. The first head to claim it keeps it, and `_MANAGEMENT_HEAD` is
    written in the order the plant reads its people — so the label lands on the
    post, above the bundle, and above every dictionary row either way.

    The old word is deliberately absent. Nothing renders «Керівник» any more
    and this map is rebuilt from the live registry on every call, so there is
    no stale caller for an alias to rescue. `excel_service._ROLE_PRIORITY_FALLBACK`
    keeps both words for the opposite reason: it is a frozen snapshot for
    callers that have no database, and a row labelled the old way must still
    land in its old place rather than at the bottom of the sheet.
    """
    from services.spec_order import DICT_ORDER_BASE, UNKNOWN_ORDER, spec_priority_map

    ranks = await spec_priority_map(db)

    assert ranks["Директор"] == ranks["director"], "мітка має стояти там, де посада"
    assert ranks["Директор"] < ranks["super_admin"], "посада читається перед набором прав"
    assert ranks["Директор"] < DICT_ORDER_BASE
    assert ranks.get("Керівник", UNKNOWN_ORDER) == UNKNOWN_ORDER, (
        "стару назву навмисно не ранжуємо — її вже ніде не друкують"
    )


async def test_no_drag_can_move_the_programmer_post(client, db, make_worker, auth_cookie):
    """The pin is the whole point: the row is draggable, its rank is not."""
    from services.spec_order import spec_priority_map

    director = await make_worker("super_admin")
    ids = await _manage_ids(client, auth_cookie(director))

    res = await client.put(
        "/api/v1/admin/specializations/reorder",
        json={"ordered_ids": list(reversed(ids))},
        headers=auth_cookie(director),
    )
    assert res.status_code == 200, res.text

    ranks = await spec_priority_map(db)
    assert ranks["programmer"] == 1
    assert all(ranks["programmer"] <= rank for rank in ranks.values())


async def test_the_programmer_post_can_be_assigned_like_any_other(
    client, db, make_worker, auth_cookie
):
    """A pinned rank must not turn it into a management role by accident: it is
    an ordinary dictionary post and the profile route has to accept it."""
    director = await make_worker("super_admin")
    worker = await make_worker("worker")

    res = await client.put(
        f"/api/v1/admin/worker/{worker.id}/specialization",
        json={"specialization": "programmer", **PROFILE},
        headers=auth_cookie(director),
    )
    assert res.status_code == 200, res.text
    row = (await db.execute(select(Worker).where(Worker.id == worker.id))).scalar_one()
    assert row.specialization == "programmer"


async def test_the_days_field_is_a_trainee_posts_alone(client, db, make_worker, auth_cookie):
    """«Э-1»: «Днів стажування» shows and saves on a trainee post only."""

    director = await make_worker("super_admin")
    code = f"trial_{uuid.uuid4().hex[:8]}"
    db.add(Specialization(code=code, label_uk="Стажер днів", is_trainee=True, display_order=881))
    await db.commit()

    manage = await client.get("/api/v1/admin/specializations/manage", headers=auth_cookie(director))
    rows = {r["value"]: r for r in manage.json()["data"]}
    assert (rows[code]["is_trainee"], rows[code]["trainee_days"]) == (True, 5)
    assert rows["packer"]["is_trainee"] is False

    saved = await client.put(
        f"/api/v1/admin/specializations/{rows[code]['id']}",
        json={"trainee_days": 8},
        headers=auth_cookie(director),
    )
    refused = await client.put(
        f"/api/v1/admin/specializations/{rows['packer']['id']}",
        json={"trainee_days": 8},
        headers=auth_cookie(director),
    )
    out_of_range = await client.put(
        f"/api/v1/admin/specializations/{rows[code]['id']}",
        json={"trainee_days": 61},
        headers=auth_cookie(director),
    )

    assert saved.status_code == 200, saved.text
    assert refused.status_code == 422
    assert "не стажерська" in refused.json()["detail"]
    assert out_of_range.status_code == 422
    assert out_of_range.json()["detail"] == "Днів стажування - від 1 до 60"
    db.expunge_all()
    spec = (
        await db.execute(select(Specialization).where(Specialization.code == code))
    ).scalar_one()
    assert spec.trainee_days == 8
    line = "Днів стажування: посада «Стажер днів»: 5 → 8"
    assert (
        await db.execute(select(AdminActionLog).where(AdminActionLog.description == line))
    ).scalar_one_or_none() is not None


async def test_the_schema_holds_the_days_to_one_through_sixty(db):
    """The CHECK, and the sentence `CONSTRAINT_MESSAGES` turns it into."""
    from sqlalchemy.exc import IntegrityError

    from main import CONSTRAINT_MESSAGES

    assert CONSTRAINT_MESSAGES["ck_specializations_trainee_days"] == "Днів стажування - від 1 до 60"
    db.add(
        Specialization(
            code=f"trial_{uuid.uuid4().hex[:8]}",
            label_uk="Стажер нуль",
            is_trainee=True,
            trainee_days=0,
            display_order=882,
        )
    )
    with pytest.raises(IntegrityError, match="ck_specializations_trainee_days"):
        await db.flush()
    await db.rollback()


# --- «БХ-2c»: a post's rate link is a pay rule ---------------------------------
#
# Moving a post to another rate reprices every unpaid day of everybody on it,
# so `manage_posts` alone no longer opens it: the rules' right must stand
# beside it. The keeper below is a shift lead whose rules were taken away
# personally: rank 5, so retirement is his, and `manage_posts` from the bundle.

POSTS = "/api/v1/admin/specializations"


async def _keeper_without_the_rules(make_worker) -> Worker:
    keeper = await make_worker("shift_lead", revoked_permissions=["manage_pay_rates"])
    held = permissions_for(keeper)
    assert Permission.MANAGE_POSTS in held
    assert Permission.MANAGE_PAY_RATES not in held
    return keeper


async def _post(client, headers, value: str) -> dict:
    manage = await client.get(f"{POSTS}/manage", headers=headers)
    assert manage.status_code == 200, manage.text
    return next(r for r in manage.json()["data"] if r["value"] == value)


async def test_a_rate_move_without_the_rules_is_refused_and_saves_nothing(
    client, make_worker, auth_cookie, pay_rate
):
    keeper = await _keeper_without_the_rules(make_worker)
    headers = auth_cookie(keeper)
    packer = await _post(client, headers, "packer")
    high = await pay_rate(high=True)
    assert packer["pay_rate_id"] != high
    assert packer["is_retired"] is False

    refused = await client.put(
        f"{POSTS}/{packer['id']}",
        json={"pay_rate_id": high, "is_retired": True},
        headers=headers,
    )

    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"] == POST_RATE_REFUSAL
    after = await _post(client, headers, "packer")
    assert after["pay_rate_id"] == packer["pay_rate_id"]
    assert after["is_retired"] is False, "відмовлений запит зберіг виведення з ужитку"


async def test_a_retirement_alone_or_beside_the_same_rate_still_saves(
    client, make_worker, auth_cookie
):
    keeper = await _keeper_without_the_rules(make_worker)
    headers = auth_cookie(keeper)
    packer = await _post(client, headers, "packer")

    retired = await client.put(
        f"{POSTS}/{packer['id']}", json={"is_retired": True}, headers=headers
    )
    assert retired.status_code == 200, retired.text
    # The panel's row sends the rate it already shows: unchanged, so no right.
    restored = await client.put(
        f"{POSTS}/{packer['id']}",
        json={"is_retired": False, "pay_rate_id": packer["pay_rate_id"]},
        headers=headers,
    )
    assert restored.status_code == 200, restored.text
    after = await _post(client, headers, "packer")
    assert after["is_retired"] is False
    assert after["pay_rate_id"] == packer["pay_rate_id"]


async def test_a_new_post_without_the_rules_lands_on_the_default_rate_only(
    client, db, make_worker, auth_cookie, pay_rate
):
    keeper = await _keeper_without_the_rules(make_worker)
    headers = auth_cookie(keeper)
    default = (await payroll_settings(db)).default_pay_rate_id
    other = await pay_rate(high=True)
    if other == default:
        other = await pay_rate()
    assert other != default
    suffix = uuid.uuid4().hex[:6]

    plain = await client.post(POSTS, json={"name": f"Оператор А{suffix}"}, headers=headers)
    assert plain.status_code == 201, plain.text
    assert (await _post(client, headers, plain.json()["data"]["value"]))["pay_rate_id"] == default
    # The default named outright is no price written: it passes too.
    named = await client.post(
        POSTS, json={"name": f"Оператор Б{suffix}", "pay_rate_id": default}, headers=headers
    )
    assert named.status_code == 201, named.text

    label = f"Оператор В{suffix}"
    refused = await client.post(POSTS, json={"name": label, "pay_rate_id": other}, headers=headers)
    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"] == POST_RATE_REFUSAL
    left = (
        await db.execute(select(Specialization).where(Specialization.label_uk == label))
    ).scalar_one_or_none()
    assert left is None, "відмовлений запит лишив посаду"


async def test_a_holder_of_both_rights_moves_the_rate_and_it_is_journalled(
    client, db, make_worker, auth_cookie, pay_rate
):
    director = await make_worker("super_admin")
    held = permissions_for(director)
    assert {Permission.MANAGE_POSTS, Permission.MANAGE_PAY_RATES} <= set(held)
    headers = auth_cookie(director)
    packer = await _post(client, headers, "packer")
    high = await pay_rate(high=True)

    moved = await client.put(f"{POSTS}/{packer['id']}", json={"pay_rate_id": high}, headers=headers)

    assert moved.status_code == 200, moved.text
    assert (await _post(client, headers, "packer"))["pay_rate_id"] == high
    line = f"Ставка: посада «{packer['label']}»: {packer['pay_rate_label']} → Висока"
    journal = await db.execute(select(AdminActionLog).where(AdminActionLog.description == line))
    assert journal.scalar_one_or_none() is not None
