"""Printing labels for somebody else: who may, and how far it reaches.

The owner's item N4, 11.09.2026. The foreman panel's print picker lists exactly
`foreman_service.get_allowed_workers`, so a senior welder saw his welders there
and had every print refused: the route asked for VIEW_ALL_LOGS, a read right a
senior does not hold and should not. The repair is a right of its own,
PRINT_FOR_OTHERS, whose reach depends on what else its holder has:

- without LEAD_EVERYONE, only the caller's own roster — his trade and its
  trainees (management left it with «Р-2», 20.09.2026) — and only on a post
  that has a trade or beside LEAD_OUTSIDE_TRADES: elsewhere the roster is the
  whole visible plant, so such a holder prints for nobody else;
- with it, the whole plant, which is what every holder of PRINT_FOR_OTHERS and
  VIEW_ALL_LOGS could already do the day before the split. VIEW_ALL_LOGS did
  the widening until «Х-6» (07.10.2026); it is a read right again since.

A person no roster can hold — hidden, archived, not started yet — answers as a
code nobody holds, never as a refusal that names them (review, 11.09.2026).

Every refusal is asserted by its exact sentence, because the sentence is the
repair: one tells the worker whom to ask, the other names the person and says
who prints for them. Every refusal is also asserted to have printed nothing — a
403 after the job was queued would be a refusal on the screen and a label on
the roll.
"""

import importlib.util
from datetime import timedelta
from pathlib import Path

import pytest
from sqlalchemy import delete, select

from core.permissions import Permission
from core.role_registry import BUILTIN_ROLES, refresh_roles
from core.timeutils import now_kyiv, today_kyiv
from database.models import PrintLog, Role, RolePermission, Specialization
from services import printer_service

# asyncio_mode is `auto` (pytest.ini), so async tests need no marker of their own.
pytestmark = pytest.mark.db

MOBILE = "/api/v1/print/mobile"

MIGRATION = (
    Path(__file__).resolve().parent.parent
    / "alembic"
    / "versions"
    / "e3a9f6c1b724_print_for_others.py"
)

NO_RIGHT = (
    "Друк за іншого працівника: у вас немає права «Друкує етикетки за інших». "
    "Попросіть директора додати його вашій посаді."
)
NO_TRADE = (
    "Друк за іншого працівника: ваша посада не веде жодної ділянки. "
    "Ділянку задає група на картці посади (Огляд → Посади): посада веде посади "
    "своєї групи нижчого рівня. Попросіть директора вказати групу або додати "
    "вашій посаді право «Веде всіх працівників: явка і друк за всіх»."
)
NOT_FOUND = "Працівника з таким номером не знайдено"
NOBODY = "NOBODY-0000"


def outside_the_roster(full_name: str) -> str:
    return f"{full_name} не з вашої ділянки - етикетки для нього друкує бригадир."


@pytest.fixture(autouse=True)
async def fresh_redis_connections():
    """The print route counts requests in Redis (the shared `label_print`
    limit), and the module-level client pools connections bound to whichever
    event loop dialled first. Each test gets a new loop, so the pool is dropped
    on both sides — the same fixture as test_complaint_guards.py. Without it
    this file left a connection on a dead loop, and the next file to drop the
    pool, test_role_changes.py, erred in its setup closing it (11.09.2026)."""
    from core.redis_client import redis_client

    await redis_client.connection_pool.disconnect()
    yield
    await redis_client.connection_pool.disconnect()


@pytest.fixture(autouse=True)
def queued_jobs():
    """What reached the print queue during this test, and nothing from before.

    The queue is module-level, so it is drained on the way in as well as on
    the way out: a refusal is asserted as an empty queue, and a job some
    earlier test left behind would otherwise read as this test having printed.
    """

    def drain() -> list[dict]:
        jobs = []
        while not printer_service.print_queue.empty():
            jobs.append(printer_service.print_queue.get_nowait())
        return jobs

    drain()
    yield drain
    drain()


@pytest.fixture(scope="module")
def migration():
    """`e3a9f6c1b724` as a module, read by path the way test_org_chart_roles.py
    reads b6e4d9a2c751 — `alembic/versions` is not a package."""
    spec = importlib.util.spec_from_file_location("e3a9f6c1b724_print_for_others", MIGRATION)
    assert spec and spec.loader, MIGRATION
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def print_for(client, device_cookie, caller, target_code, role="welder"):
    body = {"role": role, "amount": 3}
    if target_code is not None:
        body["target_worker_code"] = target_code
    return await client.post(MOBILE, json=body, headers=await device_cookie(caller))


async def logs_for(db, worker) -> list[PrintLog]:
    rows = await db.execute(
        select(PrintLog).where(PrintLog.worker_id == worker.id).order_by(PrintLog.id)
    )
    return list(rows.scalars().all())


async def bundle_of_the_directors_own(
    db,
    code: str,
    rights: list[Permission],
    *,
    is_post_base: bool = False,
    long_session: bool = False,
) -> str:
    """A bundle built in «Системні ролі», live in the registry for this test.

    `is_post_base` makes it instead the hidden clone a post has owned since D1
    — the thing every senior appointed after 29.08.2026 actually wears, and
    the reason seeding «Старший» alone reaches none of them. `long_session` is
    what decides whether a phone is answered with a permission list at all
    (`/foreman/check-session`); `seed_post_bundle` copies the flag onto the
    clone, so a clone of «Старший» carries it and a clone of «Працівник» does
    not.
    """
    db.add(
        Role(
            code=code,
            label_uk="Друкарня",
            rank=2,
            display_order=95,
            is_builtin=False,
            is_management=False,
            long_session=long_session,
            is_post_base=is_post_base,
        )
    )
    for right in rights:
        db.add(RolePermission(role_code=code, permission_code=right.value))
    await db.flush()
    await refresh_roles(db)
    return code


# --------------------------------------------------------------------------
# The senior, inside and outside his trade
# --------------------------------------------------------------------------


async def test_a_senior_welder_prints_for_his_welder(
    client, db, make_worker, device_cookie, queued_jobs
):
    """The case the owner reported, and the three halves of a print that
    worked: the job on the queue, the journal row against the welder, and the
    senior named as the one who pressed the button."""
    senior = await make_worker("senior", specialization="senior_welder")
    welder = await make_worker("worker", specialization="welder")

    res = await print_for(client, device_cookie, senior, welder.unique_code)

    assert res.status_code == 200, res.text
    assert [(job["unique_code"], job["role"], job["amount"]) for job in queued_jobs()] == [
        (welder.unique_code, "welder", 3)
    ]
    [log] = await logs_for(db, welder)
    assert log.printed_by_id == senior.id
    assert log.amount == 3


async def test_a_senior_welder_is_refused_a_solderer_by_name(
    client, db, make_worker, device_cookie, queued_jobs
):
    """A solderer is not on his roster. The refusal says who she is and who
    prints for her, so the senior knows it is not a fault to report."""
    senior = await make_worker("senior", specialization="senior_welder")
    solderer = await make_worker("worker", specialization="solderer", full_name="Паяльщиця Тест")

    res = await print_for(client, device_cookie, senior, solderer.unique_code, role="solderer")

    assert res.status_code == 403, res.text
    assert res.json()["detail"] == outside_the_roster("Паяльщиця Тест")
    assert queued_jobs() == []
    assert await logs_for(db, solderer) == []


async def test_a_code_nobody_holds_is_a_404_that_names_nobody(
    client, make_worker, device_cookie, queued_jobs
):
    """The lookup comes before the roster check, so a mistyped number reads as
    the plain not-found it always has, never as a refusal about a person."""
    senior = await make_worker("senior", specialization="senior_welder")

    res = await print_for(client, device_cookie, senior, NOBODY)

    assert res.status_code == 404, res.text
    assert res.json()["detail"] == NOT_FOUND
    assert queued_jobs() == []


def off_the_floor(state: str) -> dict:
    """The three ways a person exists and still sits in nobody's roster."""
    if state == "hidden":
        return {"is_hidden": True}
    if state == "archived":
        return {"archived_at": now_kyiv()}
    return {"starts_on": today_kyiv() + timedelta(days=7)}


@pytest.mark.parametrize("state", ["hidden", "archived", "not_started"])
async def test_a_person_no_roster_holds_is_a_404_that_names_nobody(
    client, db, make_worker, device_cookie, queued_jobs, state
):
    """A welder of his own trade, but one the roster leaves out. The refusal
    used to name anybody who exists, so a senior typing short codes read the
    names of the director's hidden people off the 403 — the stealth switch
    undone. Now the answer is the one a code nobody holds gets."""
    senior = await make_worker("senior", specialization="senior_welder")
    welder = await make_worker(
        "worker", specialization="welder", full_name="Невидимий Зварник", **off_the_floor(state)
    )

    res = await print_for(client, device_cookie, senior, welder.unique_code)

    assert res.status_code == 404, res.text
    assert res.json()["detail"] == NOT_FOUND
    assert "Невидимий" not in res.text
    assert queued_jobs() == []
    assert await logs_for(db, welder) == []


# --------------------------------------------------------------------------
# Everybody else
# --------------------------------------------------------------------------


async def test_a_line_worker_prints_for_nobody_else(
    client, db, make_worker, device_cookie, queued_jobs
):
    """PRINT_LABELS is every worker's, for their OWN labels. For anybody else
    the refusal names the missing right and who can grant it — and it comes
    before any lookup, so a real code and a made-up one get the same answer and
    nothing is learnt about which numbers exist."""
    worker = await make_worker("worker", specialization="welder")
    colleague = await make_worker("worker", specialization="welder")

    for code in (colleague.unique_code, NOBODY):
        res = await print_for(client, device_cookie, worker, code)
        assert res.status_code == 403, res.text
        assert res.json()["detail"] == NO_RIGHT

    assert queued_jobs() == []
    assert await logs_for(db, colleague) == []


async def test_printing_for_oneself_needs_nothing_new(
    client, db, make_worker, device_cookie, queued_jobs
):
    """No target, or one's own number typed in: the same print it always was,
    on nothing but PRINT_LABELS."""
    worker = await make_worker("worker", specialization="welder")

    for code in (None, worker.unique_code):
        res = await print_for(client, device_cookie, worker, code)
        assert res.status_code == 200, res.text

    assert [job["unique_code"] for job in queued_jobs()] == [worker.unique_code] * 2
    assert [log.printed_by_id for log in await logs_for(db, worker)] == [worker.id] * 2


@pytest.mark.parametrize("bundle", ["sub_admin", "super_admin"])
async def test_the_foreman_and_the_director_print_for_anyone(
    client, make_worker, device_cookie, queued_jobs, bundle
):
    """Both hold LEAD_EVERYONE beside the new right, so nothing narrows them:
    a welder, a solderer and a packer alike, exactly as before the split."""
    caller = await make_worker(bundle, specialization="foreman")
    targets = [
        await make_worker("worker", specialization=post)
        for post in ("welder", "solderer", "packer")
    ]

    for target in targets:
        res = await print_for(client, device_cookie, caller, target.unique_code)
        assert res.status_code == 200, res.text

    assert [job["unique_code"] for job in queued_jobs()] == [t.unique_code for t in targets]


async def test_a_bundle_holding_both_rights_reaches_the_whole_plant(
    client, db, make_worker, device_cookie, queued_jobs
):
    """A bundle the director built with PRINT_FOR_OTHERS beside LEAD_EVERYONE
    is not narrowed by the post its wearer carries — not even a senior
    welder's, whose roster is welders. The third arm of e3a9f6c1b724 did this
    with VIEW_ALL_LOGS until «Х-6» (07.10.2026)."""
    code = await bundle_of_the_directors_own(
        db,
        "print_desk",
        [Permission.PRINT_LABELS, Permission.LEAD_EVERYONE, Permission.PRINT_FOR_OTHERS],
    )
    caller = await make_worker(code, specialization="senior_welder")
    solderer = await make_worker("worker", specialization="solderer")

    res = await print_for(client, device_cookie, caller, solderer.unique_code, role="solderer")

    assert res.status_code == 200, res.text
    assert [job["unique_code"] for job in queued_jobs()] == [solderer.unique_code]


async def test_without_lead_everyone_the_reach_is_the_roster_whatever_the_bundle(
    client, db, make_worker, device_cookie, queued_jobs
):
    """The narrowing belongs to the missing right, not to the code `senior`: a
    bundle of the director's own without LEAD_EVERYONE, on the same post,
    prints for the welder and is refused the solderer."""
    code = await bundle_of_the_directors_own(
        db, "print_bench", [Permission.PRINT_LABELS, Permission.PRINT_FOR_OTHERS]
    )
    caller = await make_worker(code, specialization="senior_welder")
    welder = await make_worker("worker", specialization="welder")
    solderer = await make_worker("worker", specialization="solderer", full_name="Паяльщик Тест")

    assert (await print_for(client, device_cookie, caller, welder.unique_code)).status_code == 200
    res = await print_for(client, device_cookie, caller, solderer.unique_code, role="solderer")

    assert res.status_code == 403, res.text
    assert res.json()["detail"] == outside_the_roster("Паяльщик Тест")
    assert [job["unique_code"] for job in queued_jobs()] == [welder.unique_code]


async def test_without_lead_everyone_a_post_with_no_trade_prints_for_nobody_else(
    client, db, make_worker, device_cookie, queued_jobs
):
    """The right ticked on a bundle worn on a post that leads no trade (since
    «Л-2a», a post with no trade group or nothing below it in that group). There
    the roster is the whole visible plant, so letting it through would put
    labels into anybody's statistics. Refused before any lookup — a real code
    and a made-up one read the same — while printing for oneself is untouched."""
    code = await bundle_of_the_directors_own(
        db, "pack_bench", [Permission.PRINT_LABELS, Permission.PRINT_FOR_OTHERS]
    )
    caller = await make_worker(code, specialization="packer")
    packer = await make_worker("worker", specialization="packer")

    for target in (packer.unique_code, NOBODY):
        res = await print_for(client, device_cookie, caller, target)
        assert res.status_code == 403, res.text
        assert res.json()["detail"] == NO_TRADE

    assert queued_jobs() == []
    assert await logs_for(db, packer) == []

    res = await print_for(client, device_cookie, caller, None)
    assert res.status_code == 200, res.text
    assert [job["unique_code"] for job in queued_jobs()] == [caller.unique_code]


# --------------------------------------------------------------------------
# The shipped map and the migration, which must not drift
# --------------------------------------------------------------------------


def test_the_image_and_the_migration_name_the_same_five_bundles(migration):
    """`e3a9f6c1b724` spells its five codes out and imports nothing from
    `core.*`; this is where the two copies are held against each other."""
    shipped = {
        code
        for code, record in BUILTIN_ROLES.items()
        if Permission.PRINT_FOR_OTHERS in record.permissions
    }

    assert shipped == set(migration.BUILTIN_HOLDERS)
    assert Permission.PRINT_FOR_OTHERS.value == migration.PRINT_FOR_OTHERS


def test_the_split_took_nothing_away_and_gave_the_line_nothing():
    """Every shipped bundle that could print for others the day before —
    PRINT_LABELS with VIEW_ALL_LOGS — still can; the line worker and HR, who
    could not, still cannot."""
    for code, record in BUILTIN_ROLES.items():
        if {Permission.PRINT_LABELS, Permission.VIEW_ALL_LOGS} <= set(record.permissions):
            assert Permission.PRINT_FOR_OTHERS in record.permissions, code
    for code in ("worker", "hr"):
        assert Permission.PRINT_FOR_OTHERS not in BUILTIN_ROLES[code].permissions, code


# --------------------------------------------------------------------------
# «Л-1»: one reach rule, answered by the server
# --------------------------------------------------------------------------
# Two screens print for somebody else and both used to work out for themselves
# how far that reached — one from the rights, one from the post. These are the
# cases where the two used to disagree, plus the two things the server now says
# out loud so neither screen has to guess: `print_for` on the session, and the
# sticker each post suggests on every roster row.

SENIOR_CLONE = "post_9001"


async def trainee_post(db, code: str, next_posts: list[str] | None, label: str) -> None:
    """A trainee row in «Довідник посад», replacing any seeded one for the code."""
    await db.execute(delete(Specialization).where(Specialization.code == code))
    db.add(
        Specialization(code=code, label_uk=label, is_trainee=True, trainee_next_posts=next_posts)
    )
    await db.flush()


async def senior_on_his_posts_own_bundle(db, make_worker, post: str = "senior_welder"):
    """A senior wearing the hidden clone his post owns, which is the live shape.

    The five rights are «Старший» as the image ships it, minus the one this
    file never reads. `tg_chat_id` by hand: `make_worker` fills it in for the
    builtin bundles it knows, and a clone is by definition not one of those —
    without it `check-session` answers «Telegram не прив'язано» and says
    nothing about printing at all.
    """
    code = await bundle_of_the_directors_own(
        db,
        SENIOR_CLONE,
        [
            Permission.PRINT_LABELS,
            Permission.PRINT_TRAINEE_LABELS,
            Permission.PRINT_FOR_OTHERS,
            Permission.SUBMIT_REPORTS,
        ],
        is_post_base=True,
        long_session=True,
    )
    return await make_worker(code, specialization=post, tg_chat_id="1000000")


async def session_of(client, device_cookie, worker) -> dict:
    res = await client.get("/api/v1/foreman/check-session", headers=await device_cookie(worker))
    assert res.status_code == 200, res.text
    return res.json()


async def test_a_senior_on_his_posts_own_bundle_prints_for_his_welder(
    client, db, make_worker, device_cookie, queued_jobs
):
    """The man the owner was actually asking about.

    Every senior appointed since D1 wears his post's `post_{id}` clone rather
    than the builtin «Старший», so every test above that dresses a senior in
    the builtin proves the rule on a bundle the plant may no longer have
    anybody in. This one wears what he wears.
    """
    senior = await senior_on_his_posts_own_bundle(db, make_worker)
    welder = await make_worker("worker", specialization="welder")
    solderer = await make_worker("worker", specialization="solderer", full_name="Паяльщиця Клон")

    assert (await print_for(client, device_cookie, senior, welder.unique_code)).status_code == 200
    refused = await print_for(client, device_cookie, senior, solderer.unique_code, role="solderer")

    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"] == outside_the_roster("Паяльщиця Клон")
    assert [job["unique_code"] for job in queued_jobs()] == [welder.unique_code]


async def test_a_lead_everyone_holder_on_a_senior_post_is_listed_the_plant(
    client, make_worker, device_cookie, queued_jobs
):
    """The senior appointed BEFORE D1, still wearing «Бригадир».

    The roster used to narrow him to welders while the print route, reading
    the rights first, let him print for the whole plant — the same man given
    two different answers to «whose people are these» by two halves of one
    feature. Both read `reach_of` now, so the list he is shown is the list he
    may print for. The right read first is LEAD_EVERYONE since «Х-6»
    (07.10.2026); the foreman's bundle holds it.
    """
    pre_d1 = await make_worker("sub_admin", specialization="senior_welder")
    solderer = await make_worker("worker", specialization="solderer")

    listed = await client.get("/api/v1/foreman/workers", headers=await device_cookie(pre_d1))

    assert listed.status_code == 200, listed.text
    assert solderer.id in {row["id"] for row in listed.json()}
    printed = await print_for(client, device_cookie, pre_d1, solderer.unique_code, role="solderer")
    assert printed.status_code == 200, printed.text
    assert [job["unique_code"] for job in queued_jobs()] == [solderer.unique_code]


async def test_check_session_says_how_far_this_person_prints(
    client, db, make_worker, device_cookie
):
    """The one flag both print screens read, in its three states.

    The alternative is what the two screens did before: each decided from a
    role code, so the same person was offered a list of names on one and
    nothing at all on the other.
    """
    senior = await senior_on_his_posts_own_bundle(db, make_worker)
    foreman = await make_worker("sub_admin", specialization="foreman")
    # The right held on a post with no trade: the roster there is the whole
    # visible plant, so the honest answer is nobody rather than everybody.
    no_trade = await make_worker("senior", specialization="packer")

    assert (await session_of(client, device_cookie, senior))["print_for"] == "trade"
    assert (await session_of(client, device_cookie, foreman))["print_for"] == "plant"
    assert (await session_of(client, device_cookie, no_trade))["print_for"] == "nobody"


async def test_the_roster_carries_the_sticker_each_post_suggests(
    client, db, make_worker, device_cookie
):
    """So the picker starts on a series instead of blank.

    A trainee inherits from the trade the dictionary says they feed — the
    same column the roster reads to decide whose list they are on. A post that
    does neither trade answers nothing, which the screen says out loud rather
    than guessing.
    """
    await trainee_post(
        db, "trainee_solderer", ["solderer", "connector_solderer"], "Стажер паяльщик"
    )
    foreman = await make_worker("sub_admin", specialization="foreman")
    welder = await make_worker("worker", specialization="welder")
    connectors = await make_worker("worker", specialization="connector_solderer")
    trainee = await make_worker("worker", specialization="trainee_solderer")
    packer = await make_worker("worker", specialization="packer")

    listed = await client.get("/api/v1/foreman/workers", headers=await device_cookie(foreman))

    assert listed.status_code == 200, listed.text
    rows = {row["id"]: row["print_role"] for row in listed.json()}
    assert rows[welder.id] == "welder"
    assert rows[connectors.id] == "solderer"
    assert rows[trainee.id] == "solderer"
    assert rows[packer.id] is None


async def test_a_label_role_that_is_not_the_targets_post_is_still_printed(
    client, make_worker, device_cookie, queued_jobs
):
    """The sticker series is a suggestion, never a rule.

    A solderer sent to the welding bench for a morning is ordinary, and a
    senior cannot change anybody's post himself — so a refusal here would name
    a cause its reader has no way to repair. The post fills the picker in; the
    person doing the printing decides.
    """
    senior = await make_worker("senior", specialization="senior_welder")
    welder = await make_worker("worker", specialization="welder")

    res = await print_for(client, device_cookie, senior, welder.unique_code, role="solderer")

    assert res.status_code == 200, res.text
    assert [(job["unique_code"], job["role"]) for job in queued_jobs()] == [
        (welder.unique_code, "solderer")
    ]


@pytest.mark.parametrize(
    "bundle,state",
    [("sub_admin", "not_started"), ("shift_lead", "not_started"), ("shift_lead", "hidden")],
)
async def test_the_whole_plant_branch_still_prints_for_somebody_off_the_roster(
    client, make_worker, device_cookie, queued_jobs, bundle, state
):
    """Unchanged by «Л-1», and pinned because it looks like an oversight.

    The `plant` branch runs no `on_the_floor_today` filter of its own. The
    control panel's leaderboard lists not-yet-started people, and hidden ones
    for a reader at the stealth gate, with a print button on each card, so a
    filter here would put a 404 under a button its reader is looking at. Below
    the gate a hidden number is nobody's («Ж-15c»): the list has no such card,
    and `test_stealth_one_person` holds the answer.
    """
    boss = await make_worker(bundle, specialization="foreman")
    welder = await make_worker("worker", specialization="welder", **off_the_floor(state))

    res = await print_for(client, device_cookie, boss, welder.unique_code)

    assert res.status_code == 200, res.text
    assert [job["unique_code"] for job in queued_jobs()] == [welder.unique_code]


# --------------------------------------------------------------------------
# «Р-2»: the print list is not the attendance list
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bundle,post,name",
    [
        ("sub_admin", "foreman", "Бригадир Тест"),
        ("super_admin", "director", "Директор Тест"),
        ("shift_lead", "shift_supervisor", "Керівник Зміни"),
        ("programmer", "programmer", "Програміст Тест"),
    ],
)
async def test_a_senior_is_refused_management_by_name(
    client, db, make_worker, device_cookie, queued_jobs, bundle, post, name
):
    """The owner, 20.09.2026: «старший паяльщик может распечатать только паяльщикам или себе».

    «Р-2» took management off his print list and left it on his attendance
    roster, so that somebody could mark the director's day (owner, 19.08.2026).
    «Х-5» (07.10.2026) took it off the roster too —
    `test_senior_trade_roster.test_a_senior_never_sees_management` pins that —
    and the refusal here is the same sentence whichever list it is read from.
    """
    senior = await make_worker("senior", specialization="senior_welder")
    boss = await make_worker(bundle, specialization=post, full_name=name)

    res = await print_for(client, device_cookie, senior, boss.unique_code)

    assert res.status_code == 403, res.text
    assert res.json()["detail"] == outside_the_roster(name)
    assert queued_jobs() == []
    assert await logs_for(db, boss) == []


async def test_a_senior_still_prints_for_himself(
    client, db, make_worker, device_cookie, queued_jobs
):
    """«или себе» — the half of the owner's sentence that must not move. His
    own row is not in `get_allowed_workers` unless `can_mark_self` is on, so
    narrowing on the roster is exactly how it would have been lost."""
    senior = await make_worker("senior", specialization="senior_welder")

    res = await print_for(client, device_cookie, senior, senior.unique_code)

    assert res.status_code == 200, res.text
    assert [job["unique_code"] for job in queued_jobs()] == [senior.unique_code]
    [log] = await logs_for(db, senior)
    assert log.printed_by_id == senior.id


async def test_a_senior_still_prints_for_a_trainee_of_his_trade(
    client, make_worker, device_cookie, queued_jobs, db
):
    """The trade is the trade and its trainees, as `_trade_posts` reads it —
    narrowing management away must not narrow them away with it."""
    db.add(
        Specialization(
            code="trainee_welder_r2",
            label_uk="Стажер зварника",
            is_trainee=True,
            trainee_next_posts=["welder"],
        )
    )
    await db.flush()
    senior = await make_worker("senior", specialization="senior_welder")
    trainee = await make_worker("worker", specialization="trainee_welder_r2")

    res = await print_for(client, device_cookie, senior, trainee.unique_code)

    assert res.status_code == 200, res.text
    assert [job["unique_code"] for job in queued_jobs()] == [trainee.unique_code]


async def test_a_whole_plant_holder_still_prints_for_management(
    client, make_worker, device_cookie, queued_jobs
):
    """The narrowing is the senior's, not everybody's: a foreman printing a
    badge for the director is the case «Р-2» must leave alone."""
    foreman = await make_worker("sub_admin", specialization="foreman")
    director = await make_worker("super_admin", specialization="director")

    res = await print_for(client, device_cookie, foreman, director.unique_code)

    assert res.status_code == 200, res.text
    assert [job["unique_code"] for job in queued_jobs()] == [director.unique_code]


async def test_the_roster_flags_which_rows_this_caller_may_print_for(
    client, make_worker, device_cookie
):
    """The picker draws the flag, so the list and the route cannot come apart.

    A senior's roster is his trade alone since «Х-5» (07.10.2026) — the
    director's card stood on it for the attendance tab until then — so every
    row he is shown is one he may print for. The flag still divides a list
    where the roster is wider than the print reach: the right worn on a post
    that leads no trade lists the whole visible plant and prints for nobody.
    """
    senior = await make_worker("senior", specialization="senior_welder")
    no_trade = await make_worker("senior", specialization="packer")
    welder = await make_worker("worker", specialization="welder")
    director = await make_worker("super_admin", specialization="director")

    res = await client.get("/api/v1/foreman/workers", headers=await device_cookie(senior))

    assert res.status_code == 200, res.text
    flags = {row["unique_code"]: row["can_print_for"] for row in res.json()}
    assert flags[welder.unique_code] is True
    assert director.unique_code not in flags

    wider = await client.get("/api/v1/foreman/workers", headers=await device_cookie(no_trade))

    assert wider.status_code == 200, wider.text
    flags = {row["unique_code"]: row["can_print_for"] for row in wider.json()}
    assert flags[welder.unique_code] is False
    assert flags[director.unique_code] is False


async def test_the_roster_of_a_whole_plant_holder_flags_every_row(
    client, make_worker, device_cookie
):
    """Nothing is hidden from the picker of somebody who may print for all."""
    foreman = await make_worker("sub_admin", specialization="foreman")
    director = await make_worker("super_admin", specialization="director")

    res = await client.get("/api/v1/foreman/workers", headers=await device_cookie(foreman))

    assert res.status_code == 200, res.text
    flags = {row["unique_code"]: row["can_print_for"] for row in res.json()}
    assert flags[director.unique_code] is True


@pytest.mark.parametrize(
    ("post", "expected"),
    [("senior_solderer", "solderer"), ("senior_welder", "welder"), ("shift_supervisor", None)],
)
async def test_the_session_says_which_sticker_ones_own_post_suggests(
    client, make_worker, device_cookie, post, expected
):
    """«Ч-4»: the «Друк» tab's «Я — …» row prefills «Роль» from the session,
    since the roster drops the holder unless «Може відмічати себе» is on."""
    holder = await make_worker("senior", specialization=post, can_mark_self=False)

    res = await client.get("/api/v1/foreman/check-session", headers=await device_cookie(holder))

    assert res.status_code == 200, res.text
    body = res.json()
    assert body["worker_id"] == holder.unique_code
    assert body["full_name"] == holder.full_name
    assert body["print_role"] == expected
