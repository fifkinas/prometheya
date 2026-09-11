"""Printing labels for somebody else: who may, and how far it reaches.

The owner's item N4, 11.09.2026. The foreman panel's print picker lists exactly
`foreman_service.get_allowed_workers`, so a senior welder saw his welders there
and had every print refused: the route asked for VIEW_ALL_LOGS, a read right a
senior does not hold and should not. The repair is a right of its own,
PRINT_FOR_OTHERS, whose reach depends on what else its holder has:

- without VIEW_ALL_LOGS, only the caller's own roster — his trade, its
  trainees, management — and only on a post that has a trade: elsewhere the
  roster is the whole visible plant, so such a holder prints for nobody else;
- with it, the whole plant, which is what every holder of both could already
  do the day before the split.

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
from sqlalchemy import select

from core.permissions import Permission
from core.role_registry import BUILTIN_ROLES, refresh_roles
from core.timeutils import now_kyiv, today_kyiv
from database.models import PrintLog, Role, RolePermission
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
    "Друк за іншого працівника: ваша посада не прив'язана до жодної ділянки, "
    "а без права «Бачить явку і виробіток усіх» друк за інших можливий лише "
    "для своєї ділянки. Попросіть директора додати це право вашій посаді."
)
NOT_FOUND = "Працівника з таким номером не знайдено"
NOBODY = "NOBODY-0000"


def outside_the_roster(full_name: str) -> str:
    return f"{full_name} не з вашої ділянки — етикетки для нього друкує бригадир."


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


async def print_for(client, auth_cookie, caller, target_code, role="welder"):
    body = {"role": role, "amount": 3}
    if target_code is not None:
        body["target_worker_code"] = target_code
    return await client.post(MOBILE, json=body, headers=auth_cookie(caller))


async def logs_for(db, worker) -> list[PrintLog]:
    rows = await db.execute(
        select(PrintLog).where(PrintLog.worker_id == worker.id).order_by(PrintLog.id)
    )
    return list(rows.scalars().all())


async def bundle_of_the_directors_own(db, code: str, rights: list[Permission]) -> str:
    """A bundle built in «Системні ролі», live in the registry for this test."""
    db.add(
        Role(
            code=code,
            label_uk="Друкарня",
            rank=2,
            display_order=95,
            is_builtin=False,
            is_management=False,
            long_session=False,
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
    client, db, make_worker, auth_cookie, queued_jobs
):
    """The case the owner reported, and the three halves of a print that
    worked: the job on the queue, the journal row against the welder, and the
    senior named as the one who pressed the button."""
    senior = await make_worker("senior", specialization="senior_welder")
    welder = await make_worker("worker", specialization="welder")

    res = await print_for(client, auth_cookie, senior, welder.unique_code)

    assert res.status_code == 200, res.text
    assert [(job["unique_code"], job["role"], job["amount"]) for job in queued_jobs()] == [
        (welder.unique_code, "welder", 3)
    ]
    [log] = await logs_for(db, welder)
    assert log.printed_by_id == senior.id
    assert log.amount == 3


async def test_a_senior_welder_is_refused_a_solderer_by_name(
    client, db, make_worker, auth_cookie, queued_jobs
):
    """A solderer is not on his roster. The refusal says who she is and who
    prints for her, so the senior knows it is not a fault to report."""
    senior = await make_worker("senior", specialization="senior_welder")
    solderer = await make_worker("worker", specialization="solderer", full_name="Паяльниця Тест")

    res = await print_for(client, auth_cookie, senior, solderer.unique_code, role="solderer")

    assert res.status_code == 403, res.text
    assert res.json()["detail"] == outside_the_roster("Паяльниця Тест")
    assert queued_jobs() == []
    assert await logs_for(db, solderer) == []


async def test_a_code_nobody_holds_is_a_404_that_names_nobody(
    client, make_worker, auth_cookie, queued_jobs
):
    """The lookup comes before the roster check, so a mistyped number reads as
    the plain not-found it always has, never as a refusal about a person."""
    senior = await make_worker("senior", specialization="senior_welder")

    res = await print_for(client, auth_cookie, senior, NOBODY)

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
    client, db, make_worker, auth_cookie, queued_jobs, state
):
    """A welder of his own trade, but one the roster leaves out. The refusal
    used to name anybody who exists, so a senior typing short codes read the
    names of the director's hidden people off the 403 — the stealth switch
    undone. Now the answer is the one a code nobody holds gets."""
    senior = await make_worker("senior", specialization="senior_welder")
    welder = await make_worker(
        "worker", specialization="welder", full_name="Невидимий Зварник", **off_the_floor(state)
    )

    res = await print_for(client, auth_cookie, senior, welder.unique_code)

    assert res.status_code == 404, res.text
    assert res.json()["detail"] == NOT_FOUND
    assert "Невидимий" not in res.text
    assert queued_jobs() == []
    assert await logs_for(db, welder) == []


# --------------------------------------------------------------------------
# Everybody else
# --------------------------------------------------------------------------


async def test_a_line_worker_prints_for_nobody_else(
    client, db, make_worker, auth_cookie, queued_jobs
):
    """PRINT_LABELS is every worker's, for their OWN labels. For anybody else
    the refusal names the missing right and who can grant it — and it comes
    before any lookup, so a real code and a made-up one get the same answer and
    nothing is learnt about which numbers exist."""
    worker = await make_worker("worker", specialization="welder")
    colleague = await make_worker("worker", specialization="welder")

    for code in (colleague.unique_code, NOBODY):
        res = await print_for(client, auth_cookie, worker, code)
        assert res.status_code == 403, res.text
        assert res.json()["detail"] == NO_RIGHT

    assert queued_jobs() == []
    assert await logs_for(db, colleague) == []


async def test_printing_for_oneself_needs_nothing_new(
    client, db, make_worker, auth_cookie, queued_jobs
):
    """No target, or one's own number typed in: the same print it always was,
    on nothing but PRINT_LABELS."""
    worker = await make_worker("worker", specialization="welder")

    for code in (None, worker.unique_code):
        res = await print_for(client, auth_cookie, worker, code)
        assert res.status_code == 200, res.text

    assert [job["unique_code"] for job in queued_jobs()] == [worker.unique_code] * 2
    assert [log.printed_by_id for log in await logs_for(db, worker)] == [worker.id] * 2


@pytest.mark.parametrize("bundle", ["sub_admin", "super_admin"])
async def test_the_foreman_and_the_director_print_for_anyone(
    client, make_worker, auth_cookie, queued_jobs, bundle
):
    """Both hold VIEW_ALL_LOGS beside the new right, so nothing narrows them:
    a welder, a solderer and a packer alike, exactly as before the split."""
    caller = await make_worker(bundle, specialization="foreman")
    targets = [
        await make_worker("worker", specialization=post)
        for post in ("welder", "solderer", "packer")
    ]

    for target in targets:
        res = await print_for(client, auth_cookie, caller, target.unique_code)
        assert res.status_code == 200, res.text

    assert [job["unique_code"] for job in queued_jobs()] == [t.unique_code for t in targets]


async def test_a_bundle_holding_both_rights_reaches_the_whole_plant(
    client, db, make_worker, auth_cookie, queued_jobs
):
    """The third arm of e3a9f6c1b724 at work: a bundle the director built with
    PRINT_FOR_OTHERS beside VIEW_ALL_LOGS is not narrowed by the post its
    wearer carries — not even a senior welder's, whose roster is welders."""
    code = await bundle_of_the_directors_own(
        db,
        "print_desk",
        [Permission.PRINT_LABELS, Permission.VIEW_ALL_LOGS, Permission.PRINT_FOR_OTHERS],
    )
    caller = await make_worker(code, specialization="senior_welder")
    solderer = await make_worker("worker", specialization="solderer")

    res = await print_for(client, auth_cookie, caller, solderer.unique_code, role="solderer")

    assert res.status_code == 200, res.text
    assert [job["unique_code"] for job in queued_jobs()] == [solderer.unique_code]


async def test_without_view_all_logs_the_reach_is_the_roster_whatever_the_bundle(
    client, db, make_worker, auth_cookie, queued_jobs
):
    """The narrowing belongs to the missing read right, not to the code
    `senior`: a bundle of the director's own without VIEW_ALL_LOGS, on the same
    post, prints for the welder and is refused the solderer."""
    code = await bundle_of_the_directors_own(
        db, "print_bench", [Permission.PRINT_LABELS, Permission.PRINT_FOR_OTHERS]
    )
    caller = await make_worker(code, specialization="senior_welder")
    welder = await make_worker("worker", specialization="welder")
    solderer = await make_worker("worker", specialization="solderer", full_name="Паяльник Тест")

    assert (await print_for(client, auth_cookie, caller, welder.unique_code)).status_code == 200
    res = await print_for(client, auth_cookie, caller, solderer.unique_code, role="solderer")

    assert res.status_code == 403, res.text
    assert res.json()["detail"] == outside_the_roster("Паяльник Тест")
    assert [job["unique_code"] for job in queued_jobs()] == [welder.unique_code]


async def test_without_view_all_logs_a_post_with_no_trade_prints_for_nobody_else(
    client, db, make_worker, auth_cookie, queued_jobs
):
    """The right ticked on a bundle worn on a post outside SENIOR_TRADES. There
    the roster is the whole visible plant, so letting it through would put
    labels into anybody's statistics. Refused before any lookup — a real code
    and a made-up one read the same — while printing for oneself is untouched."""
    code = await bundle_of_the_directors_own(
        db, "pack_bench", [Permission.PRINT_LABELS, Permission.PRINT_FOR_OTHERS]
    )
    caller = await make_worker(code, specialization="packer")
    packer = await make_worker("worker", specialization="packer")

    for target in (packer.unique_code, NOBODY):
        res = await print_for(client, auth_cookie, caller, target)
        assert res.status_code == 403, res.text
        assert res.json()["detail"] == NO_TRADE

    assert queued_jobs() == []
    assert await logs_for(db, packer) == []

    res = await print_for(client, auth_cookie, caller, None)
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
