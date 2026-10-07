"""What `/foreman/check-session` tells a phone about itself.

Every field here exists because a screen used to work the answer out from a
role code, and two screens then disagreed about the same person. `print_for`
was the first of them («Л-1»); `may_end_trial` is the second; `landing`,
`rank`, `role_label`, `admin_view` and `guards` are «Л-2d».

«К-N16b», owner 12.09.2026: «бригадир и выше» may press the tablet's
«Не пройшов стажування» — one step higher since 20.09.2026 («Р-17»), and
`asked_about_trials` beside it says whom the question is put to at all. The rank rule lives in
`trainee_promotions.may_end_a_trial`, so the tablet door (SUBMIT_REPORTS) and
the office door (REGISTER_WORKERS) cannot disagree about it. What is pinned here is that the phone is TOLD that rule
rather than guessing it: a button drawn from a guess is a button that answers
403 in somebody's hand, in front of a trainee, on the shop floor.

The «Л-2d» half is the same argument about a different guess. `MobileAuth`
branched on the literal `'sub_admin'` and the client's rank table has no row
for the post bundle every senior already wears — so the day somebody is moved
onto their post's own base («Л-2c»), a foreman's phone would open the desktop
control panel and every rank comparison would read him as a line worker. The
bundle is what the answer is about, and the bundle lives on the server.
"""

import pytest

from core.permissions import Permission
from core.role_registry import refresh_roles
from database.models import Role, RolePermission

pytestmark = pytest.mark.db

SESSION = "/api/v1/foreman/check-session"

STEALTH_REFUSAL = "Стелс-режим змінюють лише керівник зміни, директор і програміст."


async def session_of(client, auth_cookie, worker) -> dict:
    res = await client.get(SESSION, headers=auth_cookie(worker))
    assert res.status_code == 200, res.text
    return res.json()


async def post_bundle(
    db,
    code: str,
    rights: list[Permission],
    *,
    rank: int,
    label: str = "Груп лідер",
) -> str:
    """The hidden clone a post has owned since D1, live in the registry.

    The shape this whole file is about: `post_12` is not in any client's table
    of role codes, and the answers below are what stops a screen guessing.
    `long_session` is what makes the phone answerable at all — without it
    check-session refuses before it reaches any of these fields — and
    `seed_post_bundle` copies the flag off the bundle being cloned.
    """
    db.add(
        Role(
            code=code,
            label_uk=label,
            rank=rank,
            display_order=912,
            is_builtin=False,
            is_management=True,
            long_session=True,
            is_post_base=True,
        )
    )
    for right in rights:
        db.add(RolePermission(role_code=code, permission_code=right.value))
    await db.flush()
    await refresh_roles(db)
    return code


FOREMAN_RIGHTS = [
    Permission.VIEW_ALL_LOGS,
    Permission.SUBMIT_REPORTS,
    Permission.PRINT_LABELS,
    Permission.PRINT_TRAINEE_LABELS,
    Permission.PRINT_FOR_OTHERS,
    Permission.REGISTER_WORKERS,
]


# --------------------------------------------------------------------------
# Who may end a trial
# --------------------------------------------------------------------------


async def test_a_foreman_is_neither_asked_nor_allowed(client, make_worker, auth_cookie):
    # «Р-17», owner 20.09.2026: «только груп лидер и керівник зміни». The
    # foreman answered from 12.09.2026 until then.
    body = await session_of(client, auth_cookie, await make_worker("sub_admin"))

    assert body["may_end_trial"] is False
    assert body["asked_about_trials"] is False


async def test_a_senior_is_neither_asked_nor_allowed(client, make_worker, auth_cookie):
    body = await session_of(client, auth_cookie, await make_worker("senior"))

    assert body["may_end_trial"] is False
    assert body["asked_about_trials"] is False


async def test_a_shift_lead_is_asked_and_may_answer(client, make_worker, auth_cookie):
    body = await session_of(client, auth_cookie, await make_worker("shift_lead"))

    assert body["may_end_trial"] is True
    assert body["asked_about_trials"] is True


async def test_the_group_leaders_own_base_is_asked(client, db, make_worker, auth_cookie):
    # What the plant's group leader wears since «Л-2c»: her post's own base at
    # rank 4, not a builtin — the rule is a rank, so it reaches her there.
    base = await post_bundle(db, "post_9401", FOREMAN_RIGHTS, rank=4)
    body = await session_of(client, auth_cookie, await make_worker(base, tg_chat_id="1000000"))

    assert body["may_end_trial"] is True
    assert body["asked_about_trials"] is True


async def test_the_director_may_answer_and_is_not_asked(client, make_worker, auth_cookie):
    # Excused, not refused: «Люди → Стажування» still takes his answer.
    body = await session_of(client, auth_cookie, await make_worker("super_admin"))

    assert body["may_end_trial"] is True
    assert body["asked_about_trials"] is False


# --------------------------------------------------------------------------
# «Л-2d», fix 7i — which screen the phone opens on
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "role,landing",
    [
        # Rank 6 and the panel right: the two people the desktop panel is for.
        ("super_admin", "control_panel"),
        ("programmer", "control_panel"),
        # SUPERVISOR_RANK exactly — the ladder is a floor, not a top step.
        ("shift_lead", "control_panel"),
        # Rank 3. He holds VIEW_ALL_LOGS and files his own shifts, so he is
        # neither the panel's audience nor the calendar's: his phone opens his
        # cabinet, with the foreman's whole-plant list inside it.
        ("sub_admin", "cabinet"),
        # Sees every log and files no shift of her own — the HR calendar in
        # one sentence, and the only landing that is not a rank question.
        ("hr", "hr"),
        # No VIEW_ALL_LOGS at all: the cabinet, with his trade's print list.
        ("senior", "cabinet"),
    ],
)
async def test_the_landing_of_each_builtin_bundle(client, make_worker, auth_cookie, role, landing):
    person = await make_worker(role)

    assert (await session_of(client, auth_cookie, person))["landing"] == landing


async def test_a_foreman_who_was_handed_the_panel_by_hand_keeps_his_cabinet(
    client, db, make_worker, auth_cookie
):
    """«Шпак Жанна», the plant's one foreman, carries exactly this tick.

    The panel is handed out per person (owner decision 26, 12.09.2026), and
    the literal the ladder replaced — `role !== 'sub_admin'` — is what used to
    keep such a person on her phone. Rank is what says it now: the panel is
    for somebody who both runs shifts and may open it, and a foreman is below
    that line however many rights are ticked onto his card.
    """
    foreman = await make_worker("sub_admin")
    foreman.granted_permissions = [Permission.ACCESS_CONTROL_PANEL.value]
    await db.flush()

    answer = await session_of(client, auth_cookie, foreman)

    assert Permission.ACCESS_CONTROL_PANEL.value in answer["permissions"]
    assert answer["landing"] == "cabinet"


async def test_a_post_bundle_lands_by_its_rank_and_not_by_its_code(
    client, db, make_worker, auth_cookie
):
    """«Груп лідер» after «Л-2c»: rank 4, the foreman's whole set, a code no
    client has a row for. Still below SUPERVISOR_RANK, so still the cabinet —
    and the code it is decided on could have been anything."""
    code = await post_bundle(db, "post_912", FOREMAN_RIGHTS, rank=4)
    leader = await make_worker(code, tg_chat_id="1000000")

    answer = await session_of(client, auth_cookie, leader)

    assert answer["landing"] == "cabinet"
    assert answer["rank"] == 4


# --------------------------------------------------------------------------
# «Л-2d», fix 8 — the rank and the bundle's name travel with the answer
# --------------------------------------------------------------------------


async def test_the_rank_and_the_name_of_a_builtin_bundle(client, make_worker, auth_cookie):
    answer = await session_of(client, auth_cookie, await make_worker("hr"))

    assert answer["rank"] == 4
    assert answer["role_label"] == "HR-Менеджер"


async def test_a_post_bundle_is_named_after_its_post(client, db, make_worker, auth_cookie):
    """The header's caption for `post_12` was the empty string.

    Which reads as a broken build to the very people «Л-2c» moves onto such a
    code. The name of a post clone IS the post's name — `seed_post_bundle`
    copies it into `roles.label_uk` — so the server answers with it.
    """
    code = await post_bundle(db, "post_913", FOREMAN_RIGHTS, rank=4, label="Груп лідер")
    leader = await make_worker(code, tg_chat_id="1000000")

    assert (await session_of(client, auth_cookie, leader))["role_label"] == "Груп лідер"


# --------------------------------------------------------------------------
# «Л-2d», fix 7i — which roster the cabinet draws
# --------------------------------------------------------------------------


async def test_a_foreman_gets_the_whole_plant_view(client, make_worker, auth_cookie):
    # The same reach that decides printing decides this: a person who may print
    # for anybody on the plant is the person the plant list is for.
    answer = await session_of(client, auth_cookie, await make_worker("sub_admin"))

    assert answer["print_for"] == "plant"
    assert answer["admin_view"] is True


async def test_a_senior_gets_his_trade_and_not_the_plant(client, make_worker, auth_cookie):
    senior = await make_worker("senior", specialization="senior_welder")

    answer = await session_of(client, auth_cookie, senior)

    assert answer["print_for"] == "trade"
    # The cabinet, with his own list of names inside it — not the whole-plant
    # roster with a «Друк» button on every card.
    assert answer["admin_view"] is False


async def test_a_post_clone_of_the_foreman_bundle_gets_the_plant_too(
    client, db, make_worker, auth_cookie
):
    # The reach is read off the rights, so a bundle nobody has a table for
    # answers the same as the builtin it was cloned from. Since «Х-6»
    # (07.10.2026) that right is LEAD_EVERYONE, which the migration gave every
    # bundle holding VIEW_ALL_LOGS but the group leader's.
    code = await post_bundle(db, "post_914", [*FOREMAN_RIGHTS, Permission.LEAD_EVERYONE], rank=4)
    leader = await make_worker(code, tg_chat_id="1000000")

    answer = await session_of(client, auth_cookie, leader)

    assert answer["print_for"] == "plant"
    assert answer["admin_view"] is True


# --------------------------------------------------------------------------
# «Л-2d», fix 4 — what this session may NOT do, with the sentence to say
# --------------------------------------------------------------------------


async def test_the_director_may_work_the_stealth_switches(client, make_worker, auth_cookie):
    guards = (await session_of(client, auth_cookie, await make_worker("super_admin")))["guards"]

    assert guards["stealth"] == {"editable": True, "refusal": None}


async def test_everybody_below_him_is_told_why_not(client, make_worker, auth_cookie):
    # The switches greyed with no explanation were the «switch that does
    # nothing» half of the owner's complaint. The sentence is the save route's
    # own, so the dossier refuses with exactly what the server would.
    guards = (await session_of(client, auth_cookie, await make_worker("hr")))["guards"]

    assert guards["stealth"] == {"editable": False, "refusal": STEALTH_REFUSAL}
