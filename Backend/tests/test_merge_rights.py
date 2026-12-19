"""Who merges duplicate cards («ДЛ-2», P-184 «В-126», 06.12.2026).

The owner: the merge was built to make HR's and the keepers' work easier, and
only the programmer held it. Since d6b3f9a2c847 `merge_workers` is a right like
any other -- the director, the shift lead, HR and the posts «Директор»,
«Керівник зміни», «Груп лідер» and «HR-менеджер» hold it; the seniors,
«Бригадир» and «Бухгалтер» do not.

Two guards make that safe, and both are pinned here: the ladder (the actor
stands above BOTH cards, unchanged since «ДЛ-1b») and the new own-card refusal
(M3) -- the actor's own card on either side is merged by somebody else, with
the same sentence in the preview and at the press. «Програміст» is exempt from
M3: nobody stands above him.
"""

import importlib.util
from pathlib import Path

import pytest
import pytest_asyncio
from sqlalchemy import func, select, text

from core.permissions import (
    PERMISSION_CONDITIONS,
    PERMISSION_GROUPS,
    PERMISSION_LABELS,
    Permission,
)
from core.role_registry import BUILTIN_ROLES, PROGRAMMER_ONLY_PERMISSIONS, refresh_roles
from core.spec_registry import refresh_specs
from database.models import Worker
from services import worker_duplicates, worker_merge
from services.admin_authority import PLAIN_PERSON_REFUSAL
from services.admin_rights import permission_catalog
from services.worker_merge import OWN_CARD, PROGRAMMER_OWN_DUPLICATE

pytestmark = [pytest.mark.asyncio, pytest.mark.db]

ADMIN = "/api/v1/admin"
MERGE = Permission.MERGE_WORKERS
VERSIONS = Path(__file__).resolve().parent.parent / "alembic" / "versions"


def load_migration():
    path = VERSIONS / "d6b3f9a2c847_merge_workers_for_the_keepers.py"
    spec = importlib.util.spec_from_file_location("d6b3f9a2c847_merge_workers", path)
    assert spec and spec.loader, path
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


MIGRATION = load_migration()


async def one(db, sql: str, **params):
    return (await db.execute(text(sql), params)).scalar()


async def bundle_of(db, post: str) -> str:
    return await one(db, "SELECT default_role_code FROM specializations WHERE code = :p", p=post)


async def holders(db) -> set[str]:
    rows = await db.execute(
        text("SELECT role_code FROM role_permissions WHERE permission_code = :r"),
        {"r": MERGE.value},
    )
    return set(rows.scalars())


async def gone(db, worker_id: int) -> bool:
    found = await db.execute(select(func.count()).select_from(Worker).where(Worker.id == worker_id))
    return found.scalar_one() == 0


@pytest_asyncio.fixture
async def posts(db) -> dict[str, str]:
    """The four posts' bundles as the migrations left them, live in both caches."""
    await refresh_roles(db)
    await refresh_specs(db)
    return {
        post: await bundle_of(db, post)
        for post in (*MIGRATION.POST_HOLDERS, "senior_solderer", "senior_welder")
    }


async def preview(client, headers, removed_id: int, kept_id: int):
    return await client.get(
        f"{ADMIN}/workers/{removed_id}/merge-preview", params={"into": kept_id}, headers=headers
    )


async def press(client, headers, removed_id: int, kept_id: int, digest: str):
    return await client.post(
        f"{ADMIN}/workers/{removed_id}/merge",
        json={"into": kept_id, "digest": digest},
        headers=headers,
    )


# ---------------------------------------------------------------------------
# M1 -- the right leaves «Лише програміст»
# ---------------------------------------------------------------------------


async def test_the_merge_is_a_tickable_right_among_the_people_rights():
    assert MERGE not in PROGRAMMER_ONLY_PERMISSIONS
    group = next(g for g in PERMISSION_GROUPS if MERGE in g.members)
    assert group.code == "people"
    members = list(group.members)
    assert members[members.index(Permission.ARCHIVE_WORKERS) + 1] is MERGE
    assert PERMISSION_LABELS[MERGE] == "Об'єднує дублі карток і видаляє порожні картки"
    assert OWN_CARD in PERMISSION_CONDITIONS[MERGE]

    row = next(r for r in permission_catalog()["all_permissions"] if r["code"] == MERGE.value)
    assert (row["group"], row["programmer_only"], row["min_rank"]) == ("people", False, None)


async def test_the_code_floor_names_the_same_builtins_as_the_migration():
    """`BUILTIN_ROLES` is the access map after a database blip; it and the seed
    must say the same, or a director loses the merge whenever Postgres hiccups."""
    builtin = {code for code, role in BUILTIN_ROLES.items() if MERGE in role.permissions}
    assert builtin == {"super_admin", "programmer", "shift_lead", "hr"}
    assert builtin == set(MIGRATION.BUILTIN_HOLDERS) | {"programmer"}
    assert set(MIGRATION.POST_HOLDERS) == {
        "director",
        "shift_supervisor",
        "group_leader",
        "hr_manager",
    }
    for refused in ("senior", "sub_admin", "accountant", "worker"):
        assert MERGE not in BUILTIN_ROLES[refused].permissions, refused


async def test_the_seed_reaches_the_seven_and_none_below(db, posts):
    held = await holders(db)
    assert {"super_admin", "programmer", "shift_lead", "hr"} <= held
    for post in MIGRATION.POST_HOLDERS:
        assert posts[post] in held, post
    assert not held & {"senior", "sub_admin", "accountant", "worker"}
    for senior_post in ("senior_solderer", "senior_welder"):
        assert posts[senior_post] not in held, senior_post


# ---------------------------------------------------------------------------
# The new holders merge, and the ladder still bounds them (M2)
# ---------------------------------------------------------------------------


async def test_hr_merges_two_floor_cards(db, client, make_worker, auth_cookie):
    hr = await make_worker("hr")
    kept = (await make_worker(full_name="Мельник Ярема Іванович")).id
    removed = (await make_worker(full_name="Мельник Ярема")).id
    headers = auth_cookie(hr)

    seen = await preview(client, headers, removed, kept)
    assert seen.status_code == 200, seen.text
    plan = seen.json()["data"]
    assert plan["blockers"] == []

    done = await press(client, headers, removed, kept, plan["digest"])
    assert done.status_code == 200, done.text
    assert done.json()["data"]["kept_id"] == kept
    assert await gone(db, removed)


async def test_a_group_leader_is_refused_an_hr_card_on_either_side(
    db, client, make_worker, auth_cookie, posts
):
    leader = await make_worker(
        posts["group_leader"], specialization="group_leader", tg_chat_id="1000001"
    )
    hr_card = (await make_worker("hr")).id
    floor = (await make_worker()).id
    headers = auth_cookie(leader)

    as_kept = await preview(client, headers, floor, hr_card)
    as_duplicate = await preview(client, headers, hr_card, floor)
    pressed = await press(client, headers, hr_card, floor, "0" * 64)

    assert (as_kept.status_code, as_duplicate.status_code, pressed.status_code) == (403, 403, 403)
    assert not await gone(db, hr_card) and not await gone(db, floor)


async def test_a_group_leader_previews_two_floor_cards(client, make_worker, auth_cookie, posts):
    """The post bundle holds the right on the plant's own rows, not only in code."""
    leader = await make_worker(
        posts["group_leader"], specialization="group_leader", tg_chat_id="1000002"
    )
    kept = (await make_worker()).id
    removed = (await make_worker()).id

    seen = await preview(client, auth_cookie(leader), removed, kept)

    assert seen.status_code == 200, seen.text
    assert seen.json()["data"]["blockers"] == []


# ---------------------------------------------------------------------------
# M3 -- the actor's own card on neither side
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("side", ["duplicate", "kept"])
async def test_the_own_card_is_refused_with_one_sentence_in_the_preview_and_at_the_press(
    db, client, make_worker, auth_cookie, side
):
    hr = await make_worker("hr", full_name="Ткачук Олеся Петрівна")
    twin = await make_worker(full_name="Ткачук Олеся")
    removed, kept = (hr.id, twin.id) if side == "duplicate" else (twin.id, hr.id)
    headers = auth_cookie(hr)

    seen = await preview(client, headers, removed, kept)
    assert seen.status_code == 200, seen.text
    plan = seen.json()["data"]
    assert OWN_CARD in plan["blockers"]

    pressed = await press(client, headers, removed, kept, plan["digest"])
    assert pressed.status_code == 409, pressed.text
    assert pressed.json()["detail"] == OWN_CARD
    assert not await gone(db, removed)

    # A stale digest does not hide the sentence behind «Дані змінилися».
    stale = await press(client, headers, removed, kept, "0" * 64)
    assert stale.status_code == 409 and stale.json()["detail"] == OWN_CARD


async def test_the_programmer_keeps_a_duplicate_on_his_own_card(client, make_worker, auth_cookie):
    """Exempt from M3 -- nobody stands above him -- but his own card is still
    never the one that goes (the «ДЛ-1b» rule)."""
    programmer = await make_worker("programmer")
    own, twin = programmer.id, (await make_worker()).id
    headers = auth_cookie(programmer)

    into_his = await preview(client, headers, twin, own)
    assert into_his.status_code == 200, into_his.text
    assert into_his.json()["data"]["blockers"] == []

    his_away = await preview(client, headers, own, twin)
    assert PROGRAMMER_OWN_DUPLICATE in his_away.json()["data"]["blockers"]
    assert OWN_CARD not in his_away.json()["data"]["blockers"]


async def test_a_senior_is_refused_the_merge_and_the_list(client, make_worker, auth_cookie):
    senior = await make_worker("senior")
    kept = (await make_worker()).id
    removed = (await make_worker()).id
    headers = auth_cookie(senior)

    seen = await preview(client, headers, removed, kept)
    listed = await client.get(f"{ADMIN}/workers/duplicates", headers=headers)

    assert (seen.status_code, listed.status_code) == (403, 403)


# ---------------------------------------------------------------------------
# «Ж-15» D5: below the office key a merge folds only plain people (19.12.2026)
# ---------------------------------------------------------------------------


async def card(make_worker, kind: str) -> int:
    """A floor card: «plain», a «senior» (a bundle above the worker's) or a
    plain post with a right «granted» alone."""
    if kind == "senior":
        return (await make_worker("senior")).id
    if kind == "granted":
        return (await make_worker(granted_permissions=["download_excel"])).id
    return (await make_worker()).id


@pytest.mark.parametrize(
    ("removed_kind", "kept_kind"),
    [("senior", "senior"), ("plain", "senior"), ("plain", "granted"), ("granted", "granted")],
)
async def test_hr_is_refused_a_merge_unless_both_cards_are_plain_people(
    db, client, make_worker, auth_cookie, removed_kind, kept_kind
):
    """A merge removes a card (the archive by another door) and rewrites the
    kept person's records: either card not a plain person refuses HR, with
    the one sentence, in the preview and at the press, before the digest."""
    await refresh_roles(db)
    await refresh_specs(db)
    hr = await make_worker("hr")
    headers = auth_cookie(hr)
    removed = await card(make_worker, removed_kind)
    kept = await card(make_worker, kept_kind)

    seen = await preview(client, headers, removed, kept)
    assert seen.status_code == 200, seen.text
    plan = seen.json()["data"]
    assert PLAIN_PERSON_REFUSAL in plan["blockers"]

    pressed = await press(client, headers, removed, kept, plan["digest"])
    assert pressed.status_code == 403, pressed.text
    assert pressed.json()["detail"] == PLAIN_PERSON_REFUSAL
    stale = await press(client, headers, removed, kept, "0" * 64)
    assert stale.status_code == 403 and stale.json()["detail"] == PLAIN_PERSON_REFUSAL
    assert not await gone(db, removed) and not await gone(db, kept)


async def test_hr_merges_two_plain_people(db, client, make_worker, auth_cookie):
    await refresh_roles(db)
    await refresh_specs(db)
    hr = await make_worker("hr")
    headers = auth_cookie(hr)
    removed, kept = await card(make_worker, "plain"), await card(make_worker, "plain")

    plan = (await preview(client, headers, removed, kept)).json()["data"]
    assert plan["blockers"] == []
    done = await press(client, headers, removed, kept, plan["digest"])

    assert done.status_code == 200, done.text
    assert await gone(db, removed)


@pytest.mark.parametrize("keeper", ["shift_lead", "super_admin"])
@pytest.mark.parametrize(
    ("removed_kind", "kept_kind"), [("senior", "senior"), ("plain", "granted")]
)
async def test_a_key_holder_merges_whoever_is_below_him_as_before(
    db, client, make_worker, auth_cookie, keeper, removed_kind, kept_kind
):
    await refresh_roles(db)
    await refresh_specs(db)
    actor = await make_worker(keeper)
    headers = auth_cookie(actor)
    removed = await card(make_worker, removed_kind)
    kept = await card(make_worker, kept_kind)

    plan = (await preview(client, headers, removed, kept)).json()["data"]
    assert PLAIN_PERSON_REFUSAL not in plan["blockers"]
    assert plan["blockers"] == [], plan["blockers"]
    done = await press(client, headers, removed, kept, plan["digest"])

    assert done.status_code == 200, done.text
    assert await gone(db, removed)


@pytest.mark.parametrize("kind", ["senior", "granted"])
async def test_hr_is_refused_removing_the_empty_card_of_a_person_who_is_not_plain(
    db, client, make_worker, auth_cookie, kind
):
    """«Видалити порожню картку» is the other door of «Дублікати» that removes
    a card without `_merge`; it asks the same rule."""
    await refresh_roles(db)
    await refresh_specs(db)
    hr = await make_worker("hr")
    lead = await make_worker("shift_lead")
    target = await card(make_worker, kind)
    plain = await card(make_worker, "plain")

    seen = await client.get(
        f"{ADMIN}/workers/{target}/remove-empty-preview", headers=auth_cookie(hr)
    )
    assert seen.status_code == 200, seen.text
    assert seen.json()["data"]["refusal"] == PLAIN_PERSON_REFUSAL
    refused = await client.post(f"{ADMIN}/workers/{target}/remove-empty", headers=auth_cookie(hr))
    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"] == PLAIN_PERSON_REFUSAL
    assert not await gone(db, target)

    ok = await client.post(f"{ADMIN}/workers/{plain}/remove-empty", headers=auth_cookie(hr))
    assert ok.status_code == 200, ok.text
    by_lead = await client.post(f"{ADMIN}/workers/{target}/remove-empty", headers=auth_cookie(lead))
    assert by_lead.status_code == 200, by_lead.text
    assert await gone(db, target) and await gone(db, plain)


# ---------------------------------------------------------------------------
# The lists follow the ladder: the pairs offered and the removed contacts
# ---------------------------------------------------------------------------


def pair_of(entries, *ids):
    return [e for e in entries if {c["id"] for c in e["cards"]} == set(ids)]


async def test_a_group_leader_is_not_offered_a_pair_that_holds_an_hr_card(db, make_worker, posts):
    leader = await make_worker(
        posts["group_leader"], specialization="group_leader", tg_chat_id="1000003"
    )
    programmer = await make_worker("programmer")
    hr_card = await make_worker("hr", full_name="Шевчишин Тарас Іванович")
    hr_twin = await make_worker(full_name="Шевчишин Тарас")
    floor = await make_worker(full_name="Гнатишин Остап Петрович")
    floor_twin = await make_worker(full_name="Гнатишин Остап")

    for_programmer = await worker_duplicates.open_pairs(db, programmer)
    for_leader = await worker_duplicates.open_pairs(db, leader)

    assert pair_of(for_programmer, hr_card.id, hr_twin.id), "the matcher must pair them"
    assert not [e for e in for_leader if hr_card.id in {c["id"] for c in e["cards"]}]
    assert pair_of(for_leader, floor.id, floor_twin.id)


async def removed_into(db, actor: Worker, removed: Worker, kept: Worker) -> None:
    seen = await worker_merge.preview(db, removed.id, kept.id, actor)
    assert seen["blockers"] == [], seen["blockers"]
    await worker_merge.merge(db, removed.id, kept.id, seen["digest"], actor)


def row_of(rows, full_name: str) -> dict:
    [row] = [r for r in rows if r["full_name"] == full_name]
    return row


async def test_a_removed_cards_contacts_follow_the_ladder(db, make_worker, posts):
    """Live contacts go through `assert_can_manage`; the stored card's role
    answers the same question. Below it the row stays, the two fields are null."""
    leader = await make_worker(
        posts["group_leader"], specialization="group_leader", tg_chat_id="1000004"
    )
    hr = await make_worker("hr")
    programmer = await make_worker("programmer")
    hr_gone = await make_worker(
        "hr", full_name="Кравчишин Зоя", phone="+380000000201", email="z.dup@example.test"
    )
    hr_kept = await make_worker("hr", full_name="Кравчишин Зоя Ігорівна")
    floor_gone = await make_worker(
        full_name="Савчишин Лев", phone="+380000000202", email="l.dup@example.test"
    )
    floor_kept = await make_worker(full_name="Савчишин Лев Романович")
    await removed_into(db, programmer, hr_gone, hr_kept)
    await removed_into(db, programmer, floor_gone, floor_kept)

    by_leader = await worker_duplicates.removals(db, leader)
    by_hr = await worker_duplicates.removals(db, hr)
    by_programmer = await worker_duplicates.removals(db, programmer)

    hidden = row_of(by_leader, "Кравчишин Зоя")
    assert (hidden["phone"], hidden["email"]) == (None, None)
    assert hidden["kind"] == "merged" and hidden["number"]
    assert row_of(by_leader, "Савчишин Лев")["phone"] == "+380000000202"
    assert row_of(by_hr, "Савчишин Лев")["phone"] == "+380000000202"
    assert row_of(by_hr, "Кравчишин Зоя")["phone"] is None
    for name, phone, email in (
        ("Кравчишин Зоя", "+380000000201", "z.dup@example.test"),
        ("Савчишин Лев", "+380000000202", "l.dup@example.test"),
    ):
        row = row_of(by_programmer, name)
        assert (row["phone"], row["email"]) == (phone, email)


async def test_a_removed_card_without_a_stored_role_is_read_only_at_full_authority(db, make_worker):
    gone = await make_worker(full_name="Луцишин Ганна", phone="+380000000203")
    kept = await make_worker(full_name="Луцишин Ганна Василівна")
    await removed_into(db, await make_worker("programmer"), gone, kept)
    await db.execute(
        text(
            "UPDATE worker_removals SET plan = jsonb_set(plan, '{card,system_role}', 'null') "
            "WHERE full_name = :n"
        ),
        {"n": "Луцишин Ганна"},
    )
    shift_lead = await make_worker("shift_lead")
    director = await make_worker("super_admin")

    assert (
        row_of(await worker_duplicates.removals(db, shift_lead), "Луцишин Ганна")["phone"] is None
    )
    assert (
        row_of(await worker_duplicates.removals(db, director), "Луцишин Ганна")["phone"]
        == "+380000000203"
    )


# ---------------------------------------------------------------------------
# The migration on a filled database: twice, and down and up
# ---------------------------------------------------------------------------


async def upgrade(db) -> None:
    await db.run_sync(lambda session: MIGRATION.run_upgrade(session.connection()))


async def downgrade(db) -> None:
    await db.run_sync(lambda session: MIGRATION.run_downgrade(session.connection()))


async def test_a_second_run_on_a_filled_database_adds_nothing(db, posts):
    before = await holders(db)

    await upgrade(db)

    assert await holders(db) == before
    builtin = {"right": MERGE.value, "codes": MIGRATION.BUILTIN_HOLDERS}
    post = {"right": MERGE.value, "posts": MIGRATION.POST_HOLDERS}
    assert await one(db, MIGRATION.BUILTIN_ARM, **builtin) == 0
    assert await one(db, MIGRATION.POST_ARM, **post) == 0


async def test_down_and_up_again(db, make_worker, posts):
    before = await holders(db)
    held = await make_worker()
    programmer = await make_worker("programmer")
    for worker in (held, programmer):
        await db.execute(
            text("UPDATE workers SET granted_permissions = ARRAY[:r] WHERE id = :id"),
            {"r": MERGE.value, "id": worker.id},
        )

    await downgrade(db)
    assert await holders(db) == {"programmer"}
    grants = dict(
        (await db.execute(text("SELECT id, granted_permissions FROM workers"))).tuples().all()
    )
    assert MERGE.value not in (grants[held.id] or [])
    assert grants[programmer.id] == [MERGE.value]

    await upgrade(db)
    assert await holders(db) == before

    await upgrade(db)
    assert await holders(db) == before
