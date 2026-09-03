"""
The specializations dictionary (owner decision D-5).

The assignable-posts list used to live in code, so adding a post for the
plant meant a deploy — and the update path never validated at all, so any
string could be written as a specialization, including 'shift_supervisor',
which is treated as a management role elsewhere. These tests pin the rules
that make the dictionary safe: retirement blocks NEW assignment only,
management role codes can never enter it, and a rates-only edit of a worker
holding a retired post still saves.
"""

import uuid

import pytest
from sqlalchemy.future import select

from database.models import Role, Specialization, Worker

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
    assert by_value.get("solderer") == "Паяльник", "посіяні посади мають бути в списку з перекладом"
    assert "shift_supervisor" not in by_value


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


async def test_neither_unknown_nor_management_posts_can_be_assigned(
    client, make_worker, auth_cookie
):
    """
    The update path used to accept ANY string — including 'shift_supervisor',
    which director_service treats as management: a self-promotion route.
    """
    director = await make_worker("super_admin")
    worker = await make_worker("worker")

    for value in ("космонавт", "shift_supervisor"):
        res = await client.put(
            f"/api/v1/admin/worker/{worker.id}/specialization",
            json={"specialization": value, **PROFILE},
            headers=auth_cookie(director),
        )
        assert res.status_code == 422, f"'{value}': {res.text}"


async def test_management_codes_never_enter_the_dictionary(client, make_worker, auth_cookie):
    director = await make_worker("super_admin")

    res = await client.post(
        "/api/v1/admin/specializations",
        json={"name": "shift_supervisor"},
        headers=auth_cookie(director),
    )
    assert res.status_code == 422, res.text


# Dictionary rows whose rank is pinned in services/spec_order.py rather than
# taken from display_order. They still occupy a slot in the drag-order, so a
# test that computes an expected DICT_ORDER_BASE offset has to count them.
PINNED_POSTS = ("programmer",)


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
    assert rows["trainee"]["is_high_rate"] is False, "«Стажер» не сміє мати високу ставку"
    assert rows["trainee"]["is_retired"] is False

    # The merged-away rows, named by what they read as: neither may survive,
    # under a Cyrillic code or a slugged one.
    survivors = {r["label"] for r in rows.values()} | set(rows)
    assert "Стажер паяльщик" not in survivors
    assert "Стажер зварник" not in survivors

    # The backfill half of the same migration: real solder/weld posts ARE high.
    for post in ("solderer", "welder", "senior_solderer", "senior_welder"):
        assert rows[post]["is_high_rate"] is True, f"«{post}» має бути на високій ставці"


async def test_the_rate_flag_flips_without_touching_retirement(client, make_worker, auth_cookie):
    """
    A partial payload changes only what it names: an is_high_rate-only PUT
    must not restore a retired post, and a retire-only PUT must not reset the
    rate — the same None-means-unchanged contract as the worker profile.
    """
    director = await make_worker("super_admin")

    manage = await client.get("/api/v1/admin/specializations/manage", headers=auth_cookie(director))
    packer = next(r for r in manage.json()["data"] if r["value"] == "packer")
    assert packer["is_high_rate"] is False

    # Flip the rate alone…
    raised = await client.put(
        f"/api/v1/admin/specializations/{packer['id']}",
        json={"is_high_rate": True},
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
    assert row["is_high_rate"] is True, "тихий payload скинув ставку"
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
    The reason the strictly-below rule survives below the top tier: a
    specialization of 'shift_supervisor' is read as management elsewhere, so
    letting foremen edit each other's post was a ladder to self-promotion.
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

    # What did NOT come with it. She may now READ the bundles — since
    # 27.08.2026 she assigns them, and a Select cannot be filled from a list
    # she is refused — but the matrix is a screen for EDITING what a bundle
    # contains, and that stayed behind MANAGE_SYSTEM.
    matrix = await client.get("/api/v1/admin/roles", headers=auth_cookie(hr))
    assert matrix.status_code == 200, matrix.text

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

    # Post codes, not bundles: 'director' and 'shift_supervisor' are job titles
    # four people carry and no longer «набори прав» (e5b2c8a41f36), and
    # spec_order still has to rank them or their holders sink to the bottom.
    for below in ("director", "super_admin", "shift_supervisor", "sub_admin", "hr"):
        assert ranks["programmer"] < ranks[below], f"{below} не може бути вище програміста"

    assert ranks["hr"] < DICT_ORDER_BASE, "HR-менеджер має стояти над посадами довідника"
    assert ranks["hr"] != UNKNOWN_ORDER, "HR-менеджер більше не падає в кінець списку"
    assert ranks["sub_admin"] < ranks["hr"], "бригадир лишається вище HR"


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
