"""What `/admin/leaderboard` answers ABOUT each person, beyond their name.

The roster every management screen is built from. Three of its fields are
«Л-2d»'s, and all three exist for one reason: the client answered the question
itself, from the role CODE, and the code stopped carrying the answer the day
a post got a bundle of its own (D1, 29.08.2026).

- `role_rank` — the client's table has a row for each of the seven builtins
  and none for `post_12`, so every rank gate read a foreman as a line worker
  and offered buttons the server then refused (fix 8);
- `runs_a_brigade` — the warehouse's «кому видаємо матеріал» list, which was a
  set holding the single literal `'sub_admin'` (fix 7ii);
- `marks_own_hours` — whether the dossier's «відмічає себе» switch means
  anything, which was answered as «not `worker` and not `hr`» (fix 4).

Each is asserted through the route, because the row on the wire is what the
screens read; and each is asserted on a post bundle, because that is the shape
every one of them was blind to.
"""

import pytest

from core.permissions import Permission
from core.role_registry import refresh_roles
from database.models import Role, RolePermission

pytestmark = pytest.mark.db

ROSTER = "/api/v1/admin/leaderboard"


async def post_bundle(
    db,
    code: str,
    rights: list[Permission],
    *,
    rank: int,
    label: str = "Груп лідер",
) -> str:
    """The hidden clone a post has owned since D1, live in the registry."""
    db.add(
        Role(
            code=code,
            label_uk=label,
            rank=rank,
            display_order=940,
            is_builtin=False,
            is_management=False,
            long_session=False,
            is_post_base=True,
        )
    )
    for right in rights:
        db.add(RolePermission(role_code=code, permission_code=right.value))
    await db.flush()
    await refresh_roles(db)
    return code


async def row_for(client, auth_cookie, viewer, name: str) -> dict:
    res = await client.get(ROSTER, headers=auth_cookie(viewer))
    assert res.status_code == 200, res.text
    [row] = [r for r in res.json()["data"] if r["full_name"] == name]
    return row


# --------------------------------------------------------------------------
# fix 8 — the rank travels with the row
# --------------------------------------------------------------------------


async def test_the_rank_of_a_builtin_bundle_rides_the_row(client, make_worker, auth_cookie):
    boss = await make_worker("super_admin")
    await make_worker("sub_admin", full_name="Бригадир Богдан")

    row = await row_for(client, auth_cookie, boss, "Бригадир Богдан")

    assert row["role_rank"] == 3


async def test_the_rank_of_a_post_bundle_rides_it_too(client, db, make_worker, auth_cookie):
    """The case the field exists for.

    A group leader on her post's own base is rank 4 to the server and rank 0 to
    every client table — so HR was offered an edit on a peer's card, and the
    server answered 403 after the click.
    """
    code = await post_bundle(db, "post_941", [Permission.SUBMIT_REPORTS], rank=4)
    boss = await make_worker("super_admin")
    await make_worker(code, full_name="Лідер Лариса")

    row = await row_for(client, auth_cookie, boss, "Лідер Лариса")

    assert row["system_role"] == code
    assert row["role_rank"] == 4


# --------------------------------------------------------------------------
# fix 7ii — who material is issued to
# --------------------------------------------------------------------------


async def test_a_foreman_runs_a_brigade(client, make_worker, auth_cookie):
    boss = await make_worker("super_admin")
    await make_worker("sub_admin", full_name="Бригадир Борис")

    assert (await row_for(client, auth_cookie, boss, "Бригадир Борис"))["runs_a_brigade"] is True


async def test_a_senior_does_too(client, make_worker, auth_cookie):
    # He receives solder and nickel strip for his own trade and hands it out —
    # owner decision 28, and the half the old literal could never see.
    boss = await make_worker("super_admin")
    await make_worker("senior", full_name="Старший Степан")

    assert (await row_for(client, auth_cookie, boss, "Старший Степан"))["runs_a_brigade"] is True


async def test_a_shift_lead_does_not(client, make_worker, auth_cookie):
    # The panel is in his bundle: he draws material through a foreman rather
    # than in person.
    boss = await make_worker("super_admin")
    await make_worker("shift_lead", full_name="Керівник Кирило")

    assert (await row_for(client, auth_cookie, boss, "Керівник Кирило"))["runs_a_brigade"] is False


async def test_a_plain_worker_does_not(client, make_worker, auth_cookie):
    boss = await make_worker("super_admin")
    await make_worker("worker", full_name="Робітник Роман")

    assert (await row_for(client, auth_cookie, boss, "Робітник Роман"))["runs_a_brigade"] is False


async def test_a_post_clone_of_the_foreman_bundle_runs_one(client, db, make_worker, auth_cookie):
    code = await post_bundle(db, "post_942", [Permission.SUBMIT_REPORTS], rank=4)
    boss = await make_worker("super_admin")
    await make_worker(code, full_name="Лідер Леонід")

    assert (await row_for(client, auth_cookie, boss, "Лідер Леонід"))["runs_a_brigade"] is True


async def test_a_panel_right_ticked_by_hand_does_not_take_him_off_the_list(
    client, db, make_worker, auth_cookie
):
    """The amendment of 14.09.2026, and the plant's one foreman.

    The control panel is handed out per person (decision 26), and «Шпак Жанна»
    carries exactly such a tick. Read through `permissions_for` she would drop
    off the warehouse list because of a right that has nothing to do with
    materials — so the BUNDLE decides, and a right on somebody's card changes
    what they may open, not whose brigade they run.
    """
    boss = await make_worker("super_admin")
    foreman = await make_worker("sub_admin", full_name="Шпак Жанна")
    foreman.granted_permissions = [Permission.ACCESS_CONTROL_PANEL.value]
    await db.flush()

    row = await row_for(client, auth_cookie, boss, "Шпак Жанна")

    assert row["runs_a_brigade"] is True


# --------------------------------------------------------------------------
# fix 4 — whether the «відмічає себе» switch means anything
# --------------------------------------------------------------------------


async def test_the_switch_is_offered_to_a_senior(client, make_worker, auth_cookie):
    # Rank 1 is the floor: from here up, somebody may mark their own hours if
    # the switch on their card is on.
    boss = await make_worker("super_admin")
    await make_worker("senior", full_name="Старший Сергій")

    assert (await row_for(client, auth_cookie, boss, "Старший Сергій"))["marks_own_hours"] is True


async def test_it_is_not_offered_to_the_hr_manager(client, make_worker, auth_cookie):
    # The named exclusion: somebody else marks her day, by a rule older than
    # this field, and the switch on her card would save and then do nothing.
    boss = await make_worker("super_admin")
    await make_worker("hr", full_name="Кадровик Катерина")

    assert (await row_for(client, auth_cookie, boss, "Кадровик Катерина"))[
        "marks_own_hours"
    ] is False


async def test_a_welder_on_his_posts_own_bundle_is_still_a_welder(
    client, db, make_worker, auth_cookie
):
    """The case the old answer got wrong.

    «Not `worker` and not `hr`» reads every post bundle as management, so a
    welder on `post_7` — rank 0, the «Працівник» set — was offered a switch
    that saves and changes nothing. The rank answers it now.
    """
    code = await post_bundle(db, "post_943", [Permission.PRINT_LABELS], rank=0, label="Зварник")
    boss = await make_worker("super_admin")
    await make_worker(code, full_name="Зварник Захар")

    row = await row_for(client, auth_cookie, boss, "Зварник Захар")

    assert row["system_role"] == code
    assert row["marks_own_hours"] is False


async def test_the_switch_itself_is_not_what_decides_it(client, make_worker, auth_cookie):
    """The question asked before the switch is drawn.

    Reading `can_mark_self` to decide whether to draw `can_mark_self` would
    leave the switch off for good — so the field is the rank and the exclusion,
    and nothing else.
    """
    boss = await make_worker("super_admin")
    await make_worker("senior", full_name="Старший Свирид", can_mark_self=False)

    row = await row_for(client, auth_cookie, boss, "Старший Свирид")

    assert row["can_mark_self"] is False
    assert row["marks_own_hours"] is True


async def test_the_row_says_where_the_switch_starts_on_the_post(client, make_worker, auth_cookie):
    """«Ч-1»: «За посадою: увімкнено / вимкнено» beside the switch, from the server."""
    boss = await make_worker("super_admin")
    await make_worker(
        "senior", specialization="senior_welder", can_mark_self=False, full_name="Старший Зиновій"
    )
    await make_worker(
        "shift_lead",
        specialization="shift_supervisor",
        can_mark_self=True,
        full_name="Керівник Кирило",
    )

    senior = await row_for(client, auth_cookie, boss, "Старший Зиновій")
    lead = await row_for(client, auth_cookie, boss, "Керівник Кирило")

    assert senior["self_mark_default"] is True
    assert senior["can_mark_self"] is False
    assert lead["self_mark_default"] is False
    assert lead["can_mark_self"] is True
