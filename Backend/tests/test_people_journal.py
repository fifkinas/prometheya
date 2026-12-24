"""«Ж-14» (P-239, 18.12.2026): the journal of acts with people, for HR.

The owner asked that the HR manager read who added a person, who changed a
card and who moved somebody to another post, and nothing of the rest of the
journal. Pinned here:

- **the right** `view_people_logs`: where it sits, what it needs, which
  bundles carry it in code and after a7c4e2f9d318;
- **one function** (`worker_journal.journal_reach`) naming the kinds each
  reader receives, and the fail-closed answer for a kind nobody named;
- **both doors** -- the card's tab and «Люди › Журнал» -- behind VIEW_ALL_LOGS
  and one of the two journal rights, the card's three lines by the same rule;
- **the plant's HR officer**: the bundle `hr` as «Ж-13» left it, no panel
  door, opens the list, the card's tab and the card's lines without a 403;
- **the list**: period, bound, kind, person, actor, the deleted card, the
  cursor across a page boundary inside one transaction's stamp;
- **the migration** on a filled database, twice, and down.
"""

import importlib.util
from datetime import timedelta
from pathlib import Path

import pytest
import pytest_asyncio
from sqlalchemy import text

from core.permissions import (
    PERMISSION_GROUPS,
    PERMISSION_LABELS,
    PERMISSION_REQUIRES,
    Permission,
)
from core.role_registry import BUILTIN_ROLES, refresh_roles
from core.security import permissions_for
from core.timeutils import now_kyiv, start_of_day_kyiv, today_kyiv
from database.models import Role, RolePermission, WorkerJournalEntry
from services import people_journal
from services.worker_journal import (
    JOURNAL_ACTION_TYPES,
    PEOPLE_LOG_KINDS,
    journal_reach,
)

pytestmark = [pytest.mark.asyncio, pytest.mark.db]

RIGHT = Permission.VIEW_PEOPLE_LOGS
LIST = "/api/v1/admin/people-journal"
CARD_TAB = "/api/v1/admin/worker/{id}/journal"
PROFILE = "/api/v1/people/{id}/profile"
VERSIONS = Path(__file__).resolve().parent.parent / "alembic" / "versions"


def load_migration():
    path = VERSIONS / "a7c4e2f9d318_people_journal_right.py"
    spec = importlib.util.spec_from_file_location("a7c4e2f9d318_people_journal_right", path)
    assert spec and spec.loader, path
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


MIGRATION = load_migration()


@pytest.fixture
def auth_cookie(auth_cookie):
    """One cookie per person: a request commits and expires every row the test
    holds, and a second cookie would lazy-load the actor outside the loop."""
    minted: dict[int, dict] = {}

    def _cookie(worker):
        if id(worker) not in minted:
            minted[id(worker)] = auth_cookie(worker)
        return minted[id(worker)]

    return _cookie


@pytest_asyncio.fixture
async def plant_hr(db, make_worker, auth_cookie):
    """The plant's HR officer as «Ж-13» left her: the bundle `hr`, no panel door."""
    await refresh_roles(db)
    hr = await make_worker("hr", full_name="Кадровик Ольга")
    auth_cookie(hr)
    return hr


def a_line(person_id: int | None, kind: str, details: str, **kw) -> WorkerJournalEntry:
    return WorkerJournalEntry(
        worker_id=person_id,
        actor_name=kw.pop("actor_name", "Директор Іванов"),
        action_type=kind,
        details=details,
        created_at=kw.pop("created_at", now_kyiv() - timedelta(minutes=10)),
    )


async def every_kind(db, person) -> None:
    """One line of each kind the table knows, ten minutes ago."""
    for kind in JOURNAL_ACTION_TYPES:
        db.add(a_line(person.id, kind, f"Рядок «{kind}» про {person.full_name}"))
    await db.commit()


# ---------------------------------------------------------------------------
# 1. The right
# ---------------------------------------------------------------------------


async def test_the_right_reads_people_and_needs_the_people_list_not_the_door():
    assert PERMISSION_LABELS[RIGHT] == "Читає журнал дій з людьми"
    (people,) = [group for group in PERMISSION_GROUPS if group.code == "people"]
    assert RIGHT in people.members
    assert PERMISSION_REQUIRES[RIGHT] == (Permission.VIEW_ALL_LOGS,)
    # Last until «Ж-16b» (24.12.2026) appended `edit_any_photo` behind it.
    assert list(Permission)[-2:] == [RIGHT, Permission.EDIT_ANY_PHOTO]


async def test_every_builtin_journal_reader_and_hr_carry_it_in_code():
    holders = {code for code, role in BUILTIN_ROLES.items() if RIGHT in role.permissions}
    readers = {
        code
        for code, role in BUILTIN_ROLES.items()
        if Permission.VIEW_ACTION_LOGS in role.permissions
    }
    assert holders == readers | {"hr"}
    assert "sub_admin" not in holders


# ---------------------------------------------------------------------------
# 2. One function names the kinds
# ---------------------------------------------------------------------------


async def test_no_reach_without_both_halves_of_the_gate():
    assert journal_reach([]) is None
    assert journal_reach([Permission.VIEW_ALL_LOGS]) is None
    assert journal_reach([RIGHT]) is None
    assert journal_reach([Permission.VIEW_ACTION_LOGS]) is None


async def test_the_people_right_never_reads_rights_nor_a_kind_nobody_named():
    reach = journal_reach([Permission.VIEW_ALL_LOGS, RIGHT])
    assert reach is not None
    assert not reach.admits("rights")
    assert not reach.admits("a_kind_from_tomorrow")
    assert {"post", "archive", "other"} <= reach.kinds
    # The office lines need the office's rights on either journal right.
    assert reach.kinds.isdisjoint({"payout", "registration", "profile", "access"})

    office = journal_reach(
        [Permission.VIEW_ALL_LOGS, RIGHT, Permission.EXPORT_SALARY, Permission.MANAGE_ACCESSES]
    )
    assert office is not None
    assert office.kinds == set(PEOPLE_LOG_KINDS)
    assert not office.admits("rights")


async def test_the_whole_journal_reads_every_kind_an_unknown_one_included():
    reach = journal_reach(
        [
            Permission.VIEW_ALL_LOGS,
            Permission.VIEW_ACTION_LOGS,
            Permission.EXPORT_SALARY,
            Permission.MANAGE_ACCESSES,
        ]
    )
    assert reach is not None
    assert reach.kinds == set(JOURNAL_ACTION_TYPES)
    assert reach.admits("a_kind_from_tomorrow")
    without_money = journal_reach([Permission.VIEW_ALL_LOGS, Permission.VIEW_ACTION_LOGS])
    assert without_money is not None
    assert without_money.admits("rights")
    assert not without_money.admits("payout")
    assert not without_money.admits("access")


# ---------------------------------------------------------------------------
# 3. The plant's HR officer: no door, no 403
# ---------------------------------------------------------------------------


async def test_the_plant_hr_holds_the_right_and_not_the_door(plant_hr):
    held = permissions_for(plant_hr)
    assert RIGHT in held
    assert Permission.VIEW_ALL_LOGS in held
    assert Permission.ACCESS_CONTROL_PANEL not in held
    assert Permission.VIEW_ACTION_LOGS not in held


async def test_the_plant_hr_opens_the_list_without_the_rights_lines(
    client, db, make_worker, auth_cookie, plant_hr
):
    person = await make_worker("worker", full_name="Коваль Петро")
    await every_kind(db, person)

    res = await client.get(LIST, params={"worker_id": person.id}, headers=auth_cookie(plant_hr))

    assert res.status_code == 200, res.text
    body = res.json()
    kinds = {row["kind"] for row in body["data"]}
    # She holds EXPORT_SALARY; MANAGE_ACCESSES is not hers.
    assert kinds == {"registration", "post", "profile", "archive", "payout", "other"}
    assert "rights" not in body["kinds"]
    assert body["data"][0]["worker_name"] == "Коваль Петро"
    assert body["from"] == (today_kyiv() - timedelta(days=29)).isoformat()
    assert body["to"] == today_kyiv().isoformat()


async def test_the_plant_hr_opens_the_card_tab(client, db, make_worker, auth_cookie, plant_hr):
    """The tab of the card page. The drawer's card above it (`/people/{id}/
    profile`) asks for SUBMIT_REPORTS, which she has none of, and the page
    does not draw it for her («Р-27k»): no 403 is drawn there either."""
    person = await make_worker("worker")
    await every_kind(db, person)

    tab = await client.get(CARD_TAB.format(id=person.id), headers=auth_cookie(plant_hr))

    assert tab.status_code == 200, tab.text
    kinds = [row["action_type"] for row in tab.json()["data"] if row["kind"] == "journal"]
    assert set(kinds) == {"registration", "post", "profile", "archive", "payout", "other"}


async def test_the_cards_three_lines_are_drawn_for_the_people_right_too(
    client, db, make_worker, auth_cookie
):
    """A director whose whole journal was revoked keeps the card's last three
    lines through `view_people_logs`, by the tab's own rule: no «Права» line."""
    director = await make_worker(
        "super_admin", revoked_permissions=[Permission.VIEW_ACTION_LOGS.value]
    )
    person = await make_worker("worker")
    db.add(a_line(person.id, "rights", "Права змінено", created_at=now_kyiv()))
    db.add(a_line(person.id, "post", "Посаду змінено"))
    await db.commit()

    card = await client.get(PROFILE.format(id=person.id), headers=auth_cookie(director))

    assert card.status_code == 200, card.text
    assert [line["text"] for line in card.json()["journal"]] == ["Посаду змінено"]


async def test_a_foreman_has_neither_door_and_a_line_worker_neither(
    client, make_worker, auth_cookie
):
    foreman = await make_worker("sub_admin")
    welder = await make_worker("worker")
    person = await make_worker("worker")

    for reader in (foreman, welder):
        res = await client.get(LIST, headers=auth_cookie(reader))
        assert res.status_code == 403, res.text
        res = await client.get(CARD_TAB.format(id=person.id), headers=auth_cookie(reader))
        assert res.status_code == 403, res.text


async def test_a_foreman_given_the_people_right_reads_people_and_no_money(
    client, db, make_worker, auth_cookie
):
    foreman = await make_worker("sub_admin", granted_permissions=[RIGHT.value])
    person = await make_worker("worker")
    await every_kind(db, person)

    res = await client.get(LIST, params={"worker_id": person.id}, headers=auth_cookie(foreman))

    assert res.status_code == 200, res.text
    assert {row["kind"] for row in res.json()["data"]} == {"post", "archive", "other"}


# ---------------------------------------------------------------------------
# 4. The list
# ---------------------------------------------------------------------------


async def test_the_default_period_is_the_last_thirty_days(
    client, db, make_worker, auth_cookie, plant_hr
):
    person = await make_worker("worker")
    db.add(a_line(person.id, "post", "Свіжий рядок"))
    db.add(
        a_line(
            person.id,
            "post",
            "Рядок сорокаденної давності",
            created_at=start_of_day_kyiv(today_kyiv() - timedelta(days=40)) + timedelta(hours=9),
        )
    )
    await db.commit()
    cookie = auth_cookie(plant_hr)

    recent = await client.get(LIST, params={"worker_id": person.id}, headers=cookie)
    assert [row["details"] for row in recent.json()["data"]] == ["Свіжий рядок"]

    old_day = (today_kyiv() - timedelta(days=40)).isoformat()
    old = await client.get(
        LIST,
        params={"worker_id": person.id, "date_from": old_day, "date_to": old_day},
        headers=cookie,
    )
    assert [row["details"] for row in old.json()["data"]] == ["Рядок сорокаденної давності"]


async def test_a_period_backwards_or_too_long_is_refused_in_words(client, auth_cookie, plant_hr):
    cookie = auth_cookie(plant_hr)
    backwards = await client.get(
        LIST, params={"date_from": "2026-12-10", "date_to": "2026-12-01"}, headers=cookie
    )
    assert backwards.status_code == 422, backwards.text

    too_long = await client.get(
        LIST, params={"date_from": "2025-01-01", "date_to": "2026-12-01"}, headers=cookie
    )
    assert too_long.status_code == 422, too_long.text
    assert too_long.json()["detail"] == people_journal.PERIOD_TOO_LONG

    a_year = await client.get(
        LIST, params={"date_from": "2025-12-01", "date_to": "2026-12-01"}, headers=cookie
    )
    assert a_year.status_code == 200, a_year.text


async def test_a_kind_narrows_inside_the_reach_and_outside_it_is_refused(
    client, db, make_worker, auth_cookie, plant_hr
):
    person = await make_worker("worker")
    await every_kind(db, person)
    cookie = auth_cookie(plant_hr)

    posts = await client.get(LIST, params={"worker_id": person.id, "kind": "post"}, headers=cookie)
    assert {row["kind"] for row in posts.json()["data"]} == {"post"}

    rights = await client.get(LIST, params={"kind": "rights"}, headers=cookie)
    assert rights.status_code == 403, rights.text
    assert rights.json()["detail"] == "Записи «Права» відкриває право «Читає журнал дій»."

    nonsense = await client.get(LIST, params={"kind": "nonsense"}, headers=cookie)
    assert nonsense.status_code == 422, nonsense.text


async def test_the_actor_is_found_by_part_of_the_name_in_any_case(
    client, db, make_worker, auth_cookie, plant_hr
):
    person = await make_worker("worker")
    db.add(a_line(person.id, "post", "Перша", actor_name="Кадровик Ольга"))
    db.add(a_line(person.id, "post", "Друга", actor_name="Директор Іванов"))
    db.add(a_line(person.id, "post", "Третя", actor_name="Хтось 100%_"))
    await db.commit()
    cookie = auth_cookie(plant_hr)

    res = await client.get(LIST, params={"worker_id": person.id, "actor": "ольга"}, headers=cookie)
    assert [row["details"] for row in res.json()["data"]] == ["Перша"]
    # «%» and «_» are letters here, not wildcards.
    res = await client.get(LIST, params={"worker_id": person.id, "actor": "0%_"}, headers=cookie)
    assert [row["details"] for row in res.json()["data"]] == ["Третя"]


async def test_a_deleted_cards_line_keeps_its_words_without_a_name(
    client, db, auth_cookie, plant_hr
):
    marker = "Рядок про видалену картку Ж-14"
    db.add(a_line(None, "registration", marker))
    await db.commit()

    res = await client.get(LIST, params={"actor": "Директор"}, headers=auth_cookie(plant_hr))

    rows = [row for row in res.json()["data"] if row["details"] == marker]
    assert len(rows) == 1
    assert rows[0]["worker_id"] is None and rows[0]["worker_name"] is None


async def test_an_archived_person_is_named_and_marked(
    client, db, make_worker, auth_cookie, plant_hr
):
    leaver = await make_worker("worker", full_name="Мельник Тарас", archived_at=now_kyiv())
    db.add(a_line(leaver.id, "archive", "Переведено в архів"))
    await db.commit()

    res = await client.get(LIST, params={"worker_id": leaver.id}, headers=auth_cookie(plant_hr))

    row = res.json()["data"][0]
    assert row["worker_name"] == "Мельник Тарас" and row["worker_archived"] is True


async def test_the_cursor_crosses_a_page_inside_one_stamp_without_a_repeat(
    client, db, make_worker, auth_cookie, plant_hr
):
    """One transaction stamps all its lines with one `now()`: a merge or an
    import writes hundreds at the same microsecond."""
    person = await make_worker("worker")
    stamp = now_kyiv() - timedelta(minutes=5)
    total = people_journal.PAGE + 7
    for n in range(total):
        db.add(a_line(person.id, "other", f"Рядок {n}", created_at=stamp))
    await db.commit()
    cookie = auth_cookie(plant_hr)

    first = await client.get(LIST, params={"worker_id": person.id}, headers=cookie)
    body = first.json()
    assert len(body["data"]) == people_journal.PAGE
    assert body["next"]
    second = await client.get(
        LIST, params={"worker_id": person.id, "cursor": body["next"]}, headers=cookie
    )
    rest = second.json()
    assert rest["next"] is None
    ids = [row["id"] for row in body["data"]] + [row["id"] for row in rest["data"]]
    assert len(ids) == total == len(set(ids))
    assert ids == sorted(ids, reverse=True)

    broken = await client.get(LIST, params={"cursor": "x.y"}, headers=cookie)
    assert broken.status_code == 422, broken.text
    assert broken.json()["detail"] == people_journal.BAD_CURSOR


# ---------------------------------------------------------------------------
# 5. The migration on a filled database
# ---------------------------------------------------------------------------


async def upgrade(db) -> None:
    await db.run_sync(lambda session: MIGRATION.run_upgrade(session.connection()))


async def downgrade(db) -> None:
    await db.run_sync(lambda session: MIGRATION.run_downgrade(session.connection()))


async def one(db, sql: str, **params):
    return (await db.execute(text(sql), params)).scalar()


async def holders(db) -> set[str]:
    rows = await db.execute(
        text("SELECT role_code FROM role_permissions WHERE permission_code = :r"),
        {"r": RIGHT.value},
    )
    return set(rows.scalars())


async def index_exists(db) -> bool:
    return bool(
        await one(db, "SELECT count(*) FROM pg_indexes WHERE indexname = :i", i=MIGRATION.INDEX)
    )


async def test_the_seed_reaches_hr_her_post_and_every_journal_reader(db):
    readers = set(
        (
            await db.execute(
                text("SELECT role_code FROM role_permissions WHERE permission_code = :r"),
                {"r": Permission.VIEW_ACTION_LOGS.value},
            )
        ).scalars()
    )
    post_bundle = await one(
        db, "SELECT default_role_code FROM specializations WHERE code = 'hr_manager'"
    )
    assert await holders(db) == readers | {"hr", post_bundle}
    assert await index_exists(db)


async def test_a_hand_made_reader_a_personal_grant_and_a_personal_revoke(db, make_worker):
    db.add(
        Role(
            code="journal_desk",
            label_uk="Стіл журналу",
            rank=4,
            display_order=962,
            is_builtin=False,
            is_management=True,
            long_session=True,
        )
    )
    await db.flush()
    for code in (Permission.VIEW_ALL_LOGS, Permission.VIEW_ACTION_LOGS):
        db.add(RolePermission(role_code="journal_desk", permission_code=code.value))
    await db.flush()
    reader = await make_worker("sub_admin", granted_permissions=[Permission.VIEW_ACTION_LOGS.value])
    refused = await make_worker(
        "super_admin", revoked_permissions=[Permission.VIEW_ACTION_LOGS.value]
    )

    await downgrade(db)
    assert await holders(db) == set()
    assert not await index_exists(db)
    await upgrade(db)

    assert "journal_desk" in await holders(db)
    granted = await one(db, "SELECT granted_permissions FROM workers WHERE id = :i", i=reader.id)
    assert granted == [Permission.VIEW_ACTION_LOGS.value, RIGHT.value]
    revoked = await one(db, "SELECT revoked_permissions FROM workers WHERE id = :i", i=refused.id)
    assert revoked == [Permission.VIEW_ACTION_LOGS.value, RIGHT.value]
    assert await index_exists(db)


async def test_up_twice_adds_nothing_and_down_strips_both_arrays(db, make_worker):
    before = await holders(db)
    holder = await make_worker("worker", granted_permissions=[RIGHT.value])
    refuser = await make_worker("hr", revoked_permissions=[RIGHT.value])

    await upgrade(db)
    assert await holders(db) == before
    bundle = {
        "right": RIGHT.value,
        "hr": MIGRATION.HR_BUNDLE,
        "post": MIGRATION.HR_POST,
        "reads": Permission.VIEW_ACTION_LOGS.value,
    }
    assert await one(db, MIGRATION.BUNDLE_ARM, **bundle) == 0
    person = {"right": RIGHT.value, "reads": Permission.VIEW_ACTION_LOGS.value}
    assert await one(db, MIGRATION.GRANT_ARM, **person) == 0
    assert await one(db, MIGRATION.REVOKE_ARM, **person) == 0

    await downgrade(db)
    assert await holders(db) == set()
    assert await one(db, "SELECT granted_permissions FROM workers WHERE id = :i", i=holder.id) == []
    assert (
        await one(db, "SELECT revoked_permissions FROM workers WHERE id = :i", i=refuser.id) == []
    )
    assert not await index_exists(db)


# ---------------------------------------------------------------------------
# 6. Rule 10: «Права посади» says who gives the post
# ---------------------------------------------------------------------------

POST_RIGHTS = "/api/v1/admin/specializations/{id}/permissions"


async def spec_id(db, code: str) -> int:
    return await one(db, "SELECT id FROM specializations WHERE code = :c", c=code)


async def test_a_plain_post_is_given_by_hr_and_says_how_many_wear_it(
    client, db, make_worker, auth_cookie
):
    director = await make_worker("super_admin")
    await make_worker("worker", specialization="welder")
    await make_worker("worker", specialization="welder", archived_at=now_kyiv())
    expected = await one(
        db,
        "SELECT count(*) FROM workers WHERE specialization = 'welder' AND archived_at IS NULL",
    )

    res = await client.get(
        POST_RIGHTS.format(id=await spec_id(db, "welder")), headers=auth_cookie(director)
    )

    assert res.status_code == 200, res.text
    data = res.json()["data"]
    assert data["appointed_by"] == {"plain": True, "text": "Призначає кадровик"}
    assert data["on_post"] == expected
    assert set(data["plain_rights"]) == {"print_labels", "view_own_logs"}


async def test_a_post_with_rights_names_them_and_one_without_names_its_group(
    client, db, make_worker, auth_cookie
):
    director = await make_worker("super_admin")
    cookie = auth_cookie(director)

    res = await client.get(POST_RIGHTS.format(id=await spec_id(db, "hr_manager")), headers=cookie)
    hr_post = res.json()["data"]["appointed_by"]
    assert hr_post["plain"] is False
    assert hr_post["text"].startswith("Призначають лише керівники: посада дає права «")
    assert "«Читає журнал дій з людьми»" in hr_post["text"]
    # The worker's own two rights are not «rights the post gives».
    assert "Друкує" not in hr_post["text"]

    res = await client.get(
        POST_RIGHTS.format(id=await spec_id(db, "industrial_engineer")), headers=cookie
    )
    assert res.json()["data"]["appointed_by"] == {
        "plain": False,
        "text": "Призначають лише керівники: посада в групі «Інше»",
    }


async def test_the_line_and_the_door_ask_one_test(db):
    """`who_gives_post` is `is_plain_post` with words: they never disagree."""
    from services.admin_authority import is_plain_post, refresh_post_facts, who_gives_post

    await refresh_post_facts(db)
    codes = (await db.execute(text("SELECT code FROM specializations"))).scalars().all()
    assert codes
    for code in codes:
        assert who_gives_post(code)["plain"] is is_plain_post(code), code
