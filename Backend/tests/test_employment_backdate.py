"""A date of «Оформлення» in the past, and one's own card («Ж-11b», «Ж-11c», P-239 D3).

The owner's pick «C» of 18.12.2026: below full authority (the director and the
programmer) a date of «Оформлення» may be set, or a run reach back, at most 7
calendar days before today, the first fill included; nobody changes their own
«Оформлення», full authority included. One function decides it,
`admin_authority.employment_backdate_refusal`, and the first block below reads
the source for every writer of the kind's history and fails on one that does
not ask it before its first write.

The rest walks every act (registration, act 1 a change from a day, act 2 a
date moved earlier or later, act 3 the cancel and the cancel inside act 1) for
every actor (HR, the shift lead, the director, the programmer) on today, the
floor, the day before it and a day far back, then the own card, the two
sentences, what the screens are told, and «Ж-11c»: a trainee's stage starts on
the date of the trainee kind.
"""

import ast
import uuid
from datetime import date, timedelta
from pathlib import Path

import pytest
from sqlalchemy import select

from core.timeutils import today_kyiv
from database.models import Specialization, Worker, WorkerEmploymentKind
from services import employment_history, worker_merge
from services.admin_authority import (
    EMPLOYMENT_BACKDATE_DAYS,
    OWN_EMPLOYMENT_REFUSAL,
    employment_backdate_refusal,
    employment_floor,
)

pytestmark = pytest.mark.db

REGISTER = "/api/v1/admin/workers"
CARD = "/api/v1/admin/worker/{id}/specialization"
UNDO = "/api/v1/admin/workers/{id}/employment-kind/undo"
SESSION = "/api/v1/foreman/check-session"
ROSTER = "/api/v1/admin/leaderboard"
BACKEND = Path(__file__).resolve().parent.parent

BELOW = ("hr", "shift_lead")
TOP = ("super_admin", "programmer")
ACTORS = BELOW + TOP


def typed_refusal(floor: date) -> str:
    """The sentence for a typed date before the floor, word for word."""
    return (
        f"Дату оформлення раніше ніж {floor:%d.%m.%Y} ставить директор або програміст. "
        f"Ви можете поставити дату від {floor:%d.%m.%Y} до сьогодні; для давнішої "
        "напишіть їм, кого і з якого дня."
    )


def reach_back_refusal(started: date) -> str:
    """The sentence for a change that reaches back into a run started before the floor."""
    return (
        f"Це оформлення діє з {started:%d.%m.%Y}, давніше ніж 7 днів тому, тому таку "
        "зміну робить директор або програміст. Напишіть їм, що саме виправити."
    )


def days() -> dict[str, date]:
    t = today_kyiv()
    return {
        "today": t,
        "floor": t - timedelta(days=7),
        "before": t - timedelta(days=8),
        "far": t - timedelta(days=40),
    }


async def rows_of(db, worker_id: int) -> list[tuple[date, str | None]]:
    found = await db.execute(
        select(WorkerEmploymentKind.valid_from, WorkerEmploymentKind.kind)
        .where(WorkerEmploymentKind.worker_id == worker_id)
        .order_by(WorkerEmploymentKind.valid_from)
    )
    return [tuple(row) for row in found.all()]


async def filed(db, person, *rows: tuple[date, str | None]) -> None:
    """Rows as given, oldest first; the card carries the newest from its date."""
    for valid_from, kind in rows:
        await employment_history.record(db, person, kind, valid_from, None)
    person.employment_kind = rows[-1][1]
    person.employment_kind_since = rows[-1][0] if rows[-1][1] else None
    await db.commit()


async def fresh(db, worker_id: int) -> Worker:
    return (
        await db.execute(
            select(Worker).where(Worker.id == worker_id).execution_options(populate_existing=True)
        )
    ).scalar_one()


# --- the source: every writer asks the rule first ------------------------------

WRITES = frozenset({"record", "refile"})
GATES = frozenset({"employment_backdate_refusal", "assert_employment_backdate"})
# (module path relative to Backend/, function name) -> why it may write the
# history without asking the rule itself. Each reason names the caller that asks.
ALLOWED: dict[tuple[str, str], str] = {}


def _name(call: ast.Call) -> str | None:
    callee = call.func
    return callee.id if isinstance(callee, ast.Name) else getattr(callee, "attr", None)


def _is_write(node: ast.AST) -> bool:
    """`employment_history.record(...)` / `.refile(...)`, the history's two moves."""
    if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
        return False
    owner = node.func.value
    return (
        node.func.attr in WRITES
        and isinstance(owner, ast.Name)
        and owner.id == "employment_history"
    )


def _innermost(func: ast.AST, node: ast.AST) -> bool:
    for inner in ast.walk(func):
        if inner is func or not isinstance(inner, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if any(child is node for child in ast.walk(inner)):
            return False
    return True


def _writers() -> dict[tuple[str, str], bool]:
    """Every function that writes the history -> whether a gate call precedes its first write."""
    found: dict[tuple[str, str], bool] = {}
    for folder in ("services", "api"):
        for path in sorted((BACKEND / folder).rglob("*.py")):
            rel = path.relative_to(BACKEND).as_posix()
            if rel == "services/employment_history.py":
                continue  # the module that defines the two moves
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for func in ast.walk(tree):
                if not isinstance(func, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                writes = [n for n in ast.walk(func) if _is_write(n) and _innermost(func, n)]
                if not writes:
                    continue
                gates = [
                    n
                    for n in ast.walk(func)
                    if isinstance(n, ast.Call) and _name(n) in GATES and _innermost(func, n)
                ]
                first_write = min(n.lineno for n in writes)
                found[(rel, func.name)] = any(g.lineno < first_write for g in gates)
    return found


def test_every_writer_of_the_history_asks_the_floor_before_it_writes():
    unchecked = sorted(key for key, gated in _writers().items() if not gated and key not in ALLOWED)
    assert not unchecked, (
        "These functions call employment_history.record or refile without asking "
        "admin_authority.employment_backdate_refusal (or assert_employment_backdate) "
        f"before the first write: {unchecked}. Ask the rule first, or add the function "
        "to ALLOWED with the caller that asks it."
    )


def test_the_known_writers_are_found_and_gated():
    """The scan is not vacuous: the three writers the design names are here."""
    writers = _writers()
    for door in (
        ("services/admin_people.py", "create_worker_manually"),
        ("services/admin_people.py", "_employment_change"),
        ("services/admin_people.py", "_cancel_last_change"),
    ):
        assert writers.get(door) is True, door


def test_every_allowed_writer_still_writes():
    writers = _writers()
    stale = sorted(key for key in ALLOWED if key not in writers)
    assert not stale, f"ALLOWED names functions that no longer write: {stale}"


# --- the rule as a function ----------------------------------------------------


class TestTheRuleItself:
    async def test_the_floor_is_seven_days_back_inclusive(self, db, make_worker):
        t = today_kyiv()
        for role in BELOW:
            actor = await make_worker(role)
            assert employment_floor(actor) == t - timedelta(days=EMPLOYMENT_BACKDATE_DAYS)
            assert employment_backdate_refusal(actor, t - timedelta(days=7)) is None
            assert employment_backdate_refusal(actor, t - timedelta(days=8)) == typed_refusal(
                t - timedelta(days=7)
            )

    async def test_full_authority_has_no_floor(self, db, make_worker):
        for role in TOP:
            actor = await make_worker(role)
            assert employment_floor(actor) is None
            assert employment_backdate_refusal(actor, date(2001, 1, 1)) is None

    async def test_a_write_that_changes_no_day_is_never_refused(self, db, make_worker):
        hr = await make_worker("hr")
        assert employment_backdate_refusal(hr, None) is None

    async def test_the_reach_back_sentence_names_when_the_run_started(self, db, make_worker):
        hr = await make_worker("hr")
        started = today_kyiv() - timedelta(days=30)
        assert employment_backdate_refusal(hr, started, run_started=started) == reach_back_refusal(
            started
        )


# --- registration ----------------------------------------------------------------


@pytest.mark.parametrize("role", ACTORS)
@pytest.mark.parametrize("which", ["today", "floor", "before", "far"])
async def test_registration_with_a_typed_date(client, db, make_worker, auth_cookie, role, which):
    actor = await make_worker(role)
    await db.commit()
    day = days()[which]
    name = f"Тест {uuid.uuid4().hex[:8]}"

    res = await client.post(
        REGISTER,
        json={
            "full_name": name,
            "employment_kind": "official",
            "employment_kind_since": day.isoformat(),
            "allow_duplicate_name": True,
        },
        headers=auth_cookie(actor),
    )

    refused = role in BELOW and which in ("before", "far")
    if refused:
        assert res.status_code == 403, res.text
        assert res.json()["detail"] == typed_refusal(days()["floor"])
        found = await db.execute(select(Worker.id).where(Worker.full_name == name))
        assert found.scalar_one_or_none() is None
    else:
        assert res.status_code in (200, 201), res.text
        person = (await db.execute(select(Worker).where(Worker.full_name == name))).scalar_one()
        assert person.employment_kind_since == day
        assert await rows_of(db, person.id) == [(day, "official")]


# --- act 1: a change of kind from a day ------------------------------------------


@pytest.mark.parametrize("role", ACTORS)
@pytest.mark.parametrize("which", ["today", "floor", "before", "far"])
async def test_act_one_a_change_from_a_day(client, db, make_worker, auth_cookie, role, which):
    actor = await make_worker(role)
    person = await make_worker("worker", specialization="solderer")
    t = today_kyiv()
    await filed(db, person, (t - timedelta(days=100), "unofficial"))
    day = days()[which]

    res = await client.put(
        CARD.format(id=person.id),
        json={
            "specialization": "solderer",
            "employment_kind": "official",
            "employment_kind_since": day.isoformat(),
        },
        headers=auth_cookie(actor),
    )

    if role in BELOW and which in ("before", "far"):
        assert res.status_code == 403, res.text
        assert res.json()["detail"] == typed_refusal(days()["floor"])
        assert await rows_of(db, person.id) == [(t - timedelta(days=100), "unofficial")]
        assert (await fresh(db, person.id)).employment_kind == "unofficial"
    else:
        assert res.status_code == 200, res.text
        assert await rows_of(db, person.id) == [
            (t - timedelta(days=100), "unofficial"),
            (day, "official"),
        ]


async def test_act_one_without_a_date_counts_from_today_for_everybody(
    client, db, make_worker, auth_cookie
):
    for role in BELOW:
        actor = await make_worker(role)
        person = await make_worker("worker", specialization="solderer")
        t = today_kyiv()
        await filed(db, person, (t - timedelta(days=100), "unofficial"))

        res = await client.put(
            CARD.format(id=person.id),
            json={"specialization": "solderer", "employment_kind": "official"},
            headers=auth_cookie(actor),
        )

        assert res.status_code == 200, res.text
        assert (await rows_of(db, person.id))[-1] == (t, "official")


# --- act 2: the date of the current kind moved --------------------------------------


@pytest.mark.parametrize("role", ACTORS)
@pytest.mark.parametrize("which", ["floor", "before", "far"])
async def test_act_two_moved_earlier(client, db, make_worker, auth_cookie, role, which):
    """Every day from the typed one takes the current kind: the typed day decides."""
    actor = await make_worker(role)
    person = await make_worker("worker", specialization="solderer")
    t = today_kyiv()
    await filed(
        db, person, (t - timedelta(days=100), "unofficial"), (t - timedelta(days=3), "official")
    )
    day = days()[which]

    res = await client.put(
        CARD.format(id=person.id),
        json={"specialization": "solderer", "employment_kind_since": day.isoformat()},
        headers=auth_cookie(actor),
    )

    if role in BELOW and which in ("before", "far"):
        assert res.status_code == 403, res.text
        assert res.json()["detail"] == typed_refusal(days()["floor"])
        assert (await fresh(db, person.id)).employment_kind_since == t - timedelta(days=3)
    else:
        assert res.status_code == 200, res.text
        assert (await fresh(db, person.id)).employment_kind_since == day


@pytest.mark.parametrize("role", ACTORS)
async def test_act_two_moved_later_within_a_fresh_run(client, db, make_worker, auth_cookie, role):
    """A run that started inside the week hands its days back to anybody's hand."""
    actor = await make_worker(role)
    person = await make_worker("worker", specialization="solderer")
    t = today_kyiv()
    await filed(
        db, person, (t - timedelta(days=100), "unofficial"), (t - timedelta(days=3), "official")
    )

    res = await client.put(
        CARD.format(id=person.id),
        json={"specialization": "solderer", "employment_kind_since": t.isoformat()},
        headers=auth_cookie(actor),
    )

    assert res.status_code == 200, res.text
    assert (await fresh(db, person.id)).employment_kind_since == t


@pytest.mark.parametrize("role", ACTORS)
@pytest.mark.parametrize("which", ["today", "floor", "before", "far"])
async def test_act_two_moved_later_reaches_back(client, db, make_worker, auth_cookie, role, which):
    """The run started 50 days ago and an earlier kind exists: moving its date
    later hands days before the floor back to that kind."""
    actor = await make_worker(role)
    person = await make_worker("worker", specialization="solderer")
    t = today_kyiv()
    started = t - timedelta(days=50)
    await filed(db, person, (t - timedelta(days=100), "unofficial"), (started, "official"))
    day = days()[which]

    res = await client.put(
        CARD.format(id=person.id),
        json={"specialization": "solderer", "employment_kind_since": day.isoformat()},
        headers=auth_cookie(actor),
    )

    if role in BELOW:
        assert res.status_code == 403, res.text
        expected = (
            typed_refusal(days()["floor"])
            if which in ("before", "far")
            else reach_back_refusal(started)
        )
        assert res.json()["detail"] == expected
        assert await rows_of(db, person.id) == [
            (t - timedelta(days=100), "unofficial"),
            (started, "official"),
        ]
    else:
        assert res.status_code == 200, res.text
        assert (await fresh(db, person.id)).employment_kind_since == day


async def test_act_two_moved_later_with_no_earlier_kind_changes_no_day(
    client, db, make_worker, auth_cookie
):
    """One run and nothing before it: every earlier day already resolves to it."""
    hr = await make_worker("hr")
    person = await make_worker("worker", specialization="solderer")
    t = today_kyiv()
    await filed(db, person, (t - timedelta(days=50), "official"))

    res = await client.put(
        CARD.format(id=person.id),
        json={"specialization": "solderer", "employment_kind_since": t.isoformat()},
        headers=auth_cookie(hr),
    )

    assert res.status_code == 200, res.text
    assert (await fresh(db, person.id)).employment_kind_since == t


# --- act 3: the cancel, and the cancel inside act 1 -----------------------------------


@pytest.mark.parametrize("role", ACTORS)
@pytest.mark.parametrize("which", ["today", "floor", "before", "far"])
async def test_act_three_the_cancel(client, db, make_worker, auth_cookie, role, which):
    actor = await make_worker(role)
    person = await make_worker("worker", specialization="solderer")
    t = today_kyiv()
    started = days()[which]
    await filed(db, person, (t - timedelta(days=100), "unofficial"), (started, "official"))

    res = await client.post(UNDO.format(id=person.id), headers=auth_cookie(actor))

    if role in BELOW and which in ("before", "far"):
        assert res.status_code == 403, res.text
        assert res.json()["detail"] == reach_back_refusal(started)
        assert (await fresh(db, person.id)).employment_kind == "official"
    else:
        assert res.status_code == 200, res.text
        assert (await fresh(db, person.id)).employment_kind == "unofficial"


@pytest.mark.parametrize("role", ACTORS)
@pytest.mark.parametrize("which", ["today", "floor", "before", "far"])
async def test_the_cancel_inside_act_one(client, db, make_worker, auth_cookie, role, which):
    """The previous kind on the same date is a cancel; its date was typed, so a
    date before the floor is refused as a typed date."""
    actor = await make_worker(role)
    person = await make_worker("worker", specialization="solderer")
    t = today_kyiv()
    started = days()[which]
    await filed(db, person, (t - timedelta(days=100), "unofficial"), (started, "official"))

    res = await client.put(
        CARD.format(id=person.id),
        json={
            "specialization": "solderer",
            "employment_kind": "unofficial",
            "employment_kind_since": started.isoformat(),
        },
        headers=auth_cookie(actor),
    )

    if role in BELOW and which in ("before", "far"):
        assert res.status_code == 403, res.text
        assert res.json()["detail"] == typed_refusal(days()["floor"])
        assert (await fresh(db, person.id)).employment_kind == "official"
    else:
        assert res.status_code == 200, res.text
        assert (await fresh(db, person.id)).employment_kind == "unofficial"


# --- one's own card ----------------------------------------------------------------


@pytest.mark.parametrize("role", ACTORS)
async def test_nobody_changes_their_own_kind(client, db, make_worker, auth_cookie, role):
    me = await make_worker(role)
    t = today_kyiv()
    await filed(
        db, me, (t - timedelta(days=100), "unofficial"), (t - timedelta(days=2), "official")
    )
    before = await rows_of(db, me.id)

    change = await client.put(
        CARD.format(id=me.id),
        json={
            "specialization": "solderer",
            "employment_kind": "unofficial",
            "employment_kind_since": t.isoformat(),
        },
        headers=auth_cookie(me),
    )
    move = await client.put(
        CARD.format(id=me.id),
        json={
            "specialization": "solderer",
            "employment_kind_since": (t - timedelta(days=1)).isoformat(),
        },
        headers=auth_cookie(me),
    )
    cancel = await client.post(UNDO.format(id=me.id), headers=auth_cookie(me))

    for res in (change, move, cancel):
        assert res.status_code == 403, res.text
        assert res.json()["detail"] == OWN_EMPLOYMENT_REFUSAL
    assert await rows_of(db, me.id) == before
    mine = await fresh(db, me.id)
    assert (mine.employment_kind, mine.employment_kind_since) == (
        "official",
        t - timedelta(days=2),
    )


async def test_the_rest_of_ones_own_card_still_saves(client, db, make_worker, auth_cookie):
    """The lock is on «Оформлення» alone: a save that leaves it as it is passes."""
    me = await make_worker("super_admin")
    t = today_kyiv()
    await filed(db, me, (t - timedelta(days=2), "official"))

    res = await client.put(
        CARD.format(id=me.id),
        json={
            "specialization": "solderer",
            "employment_kind": "official",
            "employment_kind_since": (t - timedelta(days=2)).isoformat(),
            "phone": f"066{uuid.uuid4().int % 10_000_000:07d}",
        },
        headers=auth_cookie(me),
    )

    assert res.status_code == 200, res.text


# --- what the screens are told ---------------------------------------------------------


class TestWhatTheScreensAreTold:
    async def test_the_session_names_the_floor(self, client, db, make_worker, auth_cookie):
        t = today_kyiv()
        for role in ACTORS:
            actor = await make_worker(role)
            await db.commit()
            res = await client.get(SESSION, headers=auth_cookie(actor))
            assert res.status_code == 200, res.text
            expected = None if role in TOP else (t - timedelta(days=7)).isoformat()
            assert res.json()["guards"]["employment"] == {"earliest_since": expected}, role

    async def test_the_roster_names_the_floor_and_locks_the_readers_row(
        self, client, db, make_worker, auth_cookie
    ):
        hr = await make_worker("hr")
        boss = await make_worker("super_admin")
        person = await make_worker("worker", specialization="solderer")
        await db.commit()
        floor = (today_kyiv() - timedelta(days=7)).isoformat()

        hers = {
            row["id"]: row
            for row in (await client.get(ROSTER, headers=auth_cookie(hr))).json()["data"]
        }
        his = {
            row["id"]: row
            for row in (await client.get(ROSTER, headers=auth_cookie(boss))).json()["data"]
        }

        assert hers[person.id]["employment_earliest_since"] == floor
        assert hers[person.id]["employment_locked_reason"] is None
        assert hers[hr.id]["employment_locked_reason"] == OWN_EMPLOYMENT_REFUSAL
        assert his[person.id]["employment_earliest_since"] is None
        assert his[boss.id]["employment_locked_reason"] == OWN_EMPLOYMENT_REFUSAL

    async def test_the_save_and_the_cancel_answer_both_keys(
        self, client, db, make_worker, auth_cookie
    ):
        hr = await make_worker("hr")
        person = await make_worker("worker", specialization="solderer")
        t = today_kyiv()
        await filed(
            db, person, (t - timedelta(days=100), "unofficial"), (t - timedelta(days=2), "official")
        )
        floor = (t - timedelta(days=7)).isoformat()

        saved = await client.put(
            CARD.format(id=person.id),
            json={
                "specialization": "solderer",
                "employment_kind_since": (t - timedelta(days=1)).isoformat(),
            },
            headers=auth_cookie(hr),
        )
        undone = await client.post(UNDO.format(id=person.id), headers=auth_cookie(hr))

        assert saved.status_code == 200, saved.text
        assert undone.status_code == 200, undone.text
        for block in (saved.json()["data"]["employment"], undone.json()["data"]):
            assert block["employment_earliest_since"] == floor
            assert block["employment_locked_reason"] is None


# --- «Ж-11c»: a trainee's stage starts on the date of the trainee kind --------------------


async def _trainee_post(db) -> str:
    code = f"trial_{uuid.uuid4().hex[:6]}"
    db.add(Specialization(code=code, label_uk=f"Посада {code}", display_order=790, is_trainee=True))
    await db.commit()
    return code


class TestTheStageAndTheKindShareOneStart:
    async def test_registration_with_a_typed_date_starts_the_stage_that_day(
        self, client, db, make_worker, auth_cookie
    ):
        post = await _trainee_post(db)
        hr = await make_worker("hr")
        await db.commit()
        day = today_kyiv() - timedelta(days=2)
        name = f"Тест {uuid.uuid4().hex[:8]}"

        res = await client.post(
            REGISTER,
            json={
                "full_name": name,
                "specialization": post,
                "employment_kind": "trainee",
                "employment_kind_since": day.isoformat(),
                "allow_duplicate_name": True,
            },
            headers=auth_cookie(hr),
        )

        assert res.status_code in (200, 201), res.text
        person = (await db.execute(select(Worker).where(Worker.full_name == name))).scalar_one()
        assert person.internship_started_on == person.employment_kind_since == day

    async def test_moving_the_trainee_date_moves_the_stage(
        self, client, db, make_worker, auth_cookie
    ):
        post = await _trainee_post(db)
        hr = await make_worker("hr")
        t = today_kyiv()
        person = await make_worker(
            "worker", specialization=post, internship_started_on=t - timedelta(days=3)
        )
        await filed(db, person, (t - timedelta(days=3), "trainee"))

        for moved in (t - timedelta(days=5), t - timedelta(days=1)):
            res = await client.put(
                CARD.format(id=person.id),
                json={"specialization": post, "employment_kind_since": moved.isoformat()},
                headers=auth_cookie(hr),
            )
            assert res.status_code == 200, res.text
            again = await fresh(db, person.id)
            assert again.internship_started_on == again.employment_kind_since == moved

    async def test_off_a_trainee_post_the_stage_stays(self, client, db, make_worker, auth_cookie):
        hr = await make_worker("hr")
        t = today_kyiv()
        person = await make_worker(
            "worker", specialization="solderer", internship_started_on=t - timedelta(days=20)
        )
        await filed(db, person, (t - timedelta(days=3), "trainee"))

        res = await client.put(
            CARD.format(id=person.id),
            json={
                "specialization": "solderer",
                "employment_kind_since": (t - timedelta(days=5)).isoformat(),
            },
            headers=auth_cookie(hr),
        )

        assert res.status_code == 200, res.text
        assert (await fresh(db, person.id)).internship_started_on == t - timedelta(days=20)


# --- «Ж-15» D3: the card merge is a writer of the history too (19.12.2026) -------

MERGE_PREVIEW = "/api/v1/admin/workers/{removed}/merge-preview"
MERGE = "/api/v1/admin/workers/{removed}/merge"
HISTORY_TABLE = "worker_employment_kinds"


def _merge_function(name: str) -> ast.AsyncFunctionDef:
    tree = ast.parse((BACKEND / "services" / "worker_merge.py").read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.AsyncFunctionDef) and node.name == name:
            return node
    raise AssertionError(f"services/worker_merge.py has no {name}")


def _calls(func: ast.AST, names: frozenset[str] | set[str]) -> list[ast.Call]:
    return [n for n in ast.walk(func) if isinstance(n, ast.Call) and _name(n) in names]


def test_every_merge_rule_that_moves_the_history_is_asked_about():
    """The merge moves rows through its generic rule engine, not through
    `employment_history`, so the scan above cannot see it. Each rule key on the
    history table that lands rows on the kept card (anything but REPOINT, which
    only re-points «who changed it») must stand in EMPLOYMENT_HISTORY_KEYS, the
    tuple `employment_refusal` walks."""
    moving = {
        key
        for key, rule in worker_merge.MERGE_RULES.items()
        if key.split(".", 1)[0] == HISTORY_TABLE and rule.kind != worker_merge.Kind.REPOINT
    }
    assert moving == set(worker_merge.EMPLOYMENT_HISTORY_KEYS), moving


def test_the_merge_asks_the_floor_before_its_first_write():
    """`employment_refusal` asks the gate; `build_plan` asks `employment_refusal`;
    `_merge` raises its sentence before the first row is touched."""
    assert _calls(_merge_function("employment_refusal"), GATES)
    assert _calls(_merge_function("build_plan"), {"employment_refusal"})
    merge = _merge_function("_merge")
    refusal_raised = [
        n.lineno
        for n in ast.walk(merge)
        if isinstance(n, ast.Raise)
        and any(
            isinstance(a, ast.Attribute) and a.attr == "employment_refusal" for a in ast.walk(n)
        )
    ]
    first_write = min(
        n.lineno
        for n in _calls(merge, {"_apply_rule", "_fill_card_gaps", "revoke_all", "_delete_card"})
    )
    assert refusal_raised and min(refusal_raised) < first_write


async def _floor_cards(db, make_worker, *rows: tuple[date, str | None]) -> tuple[int, int]:
    """Two floor cards of one person: the duplicate carries `rows`, the kept
    card has no «Оформлення» of its own, so the merge fills the gap with them."""
    kept = await make_worker("worker", full_name="Савчук Роман Ілліч")
    removed = await make_worker("worker", full_name="Савчук Роман")
    if rows:
        await filed(db, removed, *rows)
    return removed.id, kept.id


async def _preview(client, headers, removed_id: int, kept_id: int) -> dict:
    res = await client.get(
        MERGE_PREVIEW.format(removed=removed_id), params={"into": kept_id}, headers=headers
    )
    assert res.status_code == 200, res.text
    return res.json()["data"]


async def _press(client, headers, removed_id: int, kept_id: int, digest: str):
    return await client.post(
        MERGE.format(removed=removed_id), json={"into": kept_id, "digest": digest}, headers=headers
    )


async def test_an_hr_merge_carrying_a_month_old_kind_is_refused(
    client, db, make_worker, auth_cookie
):
    hr = await make_worker("hr")
    headers = auth_cookie(hr)
    started = today_kyiv() - timedelta(days=30)
    removed_id, kept_id = await _floor_cards(db, make_worker, (started, "official"))

    plan = await _preview(client, headers, removed_id, kept_id)
    assert reach_back_refusal(started) in plan["blockers"]
    res = await _press(client, headers, removed_id, kept_id, plan["digest"])

    assert res.status_code == 403, res.text
    assert res.json()["detail"] == reach_back_refusal(started)
    # A stale digest does not hide the sentence behind «Дані змінилися».
    stale = await _press(client, headers, removed_id, kept_id, "0" * 64)
    assert stale.status_code == 403 and stale.json()["detail"] == reach_back_refusal(started)
    assert await rows_of(db, removed_id) == [(started, "official")]
    assert await rows_of(db, kept_id) == []


@pytest.mark.parametrize("role", TOP)
async def test_full_authority_merges_the_same_cards(client, db, make_worker, auth_cookie, role):
    actor = await make_worker(role)
    headers = auth_cookie(actor)
    started = today_kyiv() - timedelta(days=30)
    removed_id, kept_id = await _floor_cards(db, make_worker, (started, "official"))

    plan = await _preview(client, headers, removed_id, kept_id)
    assert plan["blockers"] == []
    res = await _press(client, headers, removed_id, kept_id, plan["digest"])

    assert res.status_code == 200, res.text
    assert await rows_of(db, kept_id) == [(started, "official")]


@pytest.mark.parametrize("case", ["nothing", "inside", "kept_has_its_own"])
async def test_an_hr_merge_that_moves_no_old_kind_goes_through(
    client, db, make_worker, auth_cookie, case
):
    hr = await make_worker("hr")
    headers = auth_cookie(hr)
    t = today_kyiv()
    if case == "nothing":
        removed_id, kept_id = await _floor_cards(db, make_worker)
    elif case == "inside":
        removed_id, kept_id = await _floor_cards(
            db, make_worker, (t - timedelta(days=7), "trainee"), (t - timedelta(days=2), "official")
        )
    else:
        # The kept card has a history: FILL_GAP leaves it whole, the old rows stay behind.
        removed_id, kept_id = await _floor_cards(
            db, make_worker, (t - timedelta(days=60), "official")
        )
        kept = await fresh(db, kept_id)
        await filed(db, kept, (t - timedelta(days=90), "unofficial"))

    plan = await _preview(client, headers, removed_id, kept_id)
    assert plan["blockers"] == [], plan["blockers"]
    res = await _press(client, headers, removed_id, kept_id, plan["digest"])

    assert res.status_code == 200, res.text
    if case == "inside":
        assert await rows_of(db, kept_id) == [
            (t - timedelta(days=7), "trainee"),
            (t - timedelta(days=2), "official"),
        ]
    if case == "kept_has_its_own":
        assert await rows_of(db, kept_id) == [(t - timedelta(days=90), "unofficial")]


async def test_an_hr_merge_touching_her_own_card_is_refused(client, db, make_worker, auth_cookie):
    """The «ДЛ-2» own-card rule, on either side, before the floor is asked."""
    hr = await make_worker("hr", full_name="Гнатюк Ірина Петрівна")
    twin = await make_worker("worker", full_name="Гнатюк Ірина")
    hr_id, twin_id = hr.id, twin.id
    headers = auth_cookie(hr)

    for removed_id, kept_id in ((hr_id, twin_id), (twin_id, hr_id)):
        plan = await _preview(client, headers, removed_id, kept_id)
        assert worker_merge.OWN_CARD in plan["blockers"]
        res = await _press(client, headers, removed_id, kept_id, plan["digest"])
        assert res.status_code == 409, res.text
        assert res.json()["detail"] == worker_merge.OWN_CARD


async def test_the_programmer_carries_no_kind_onto_his_own_card(
    client, db, make_worker, auth_cookie
):
    """«Ж-11c» on the merge: he keeps a duplicate on his own card («ДЛ-2» M3
    exempts him), but rows of «Оформлення» moving onto it change his own."""
    me = await make_worker("programmer", full_name="Литвин Захар Олегович")
    me_id = me.id
    twin = await make_worker("worker", full_name="Литвин Захар")
    twin_id = twin.id
    await filed(db, twin, (today_kyiv() - timedelta(days=2), "official"))
    headers = auth_cookie(me)

    plan = await _preview(client, headers, twin_id, me_id)
    assert OWN_EMPLOYMENT_REFUSAL in plan["blockers"]
    res = await _press(client, headers, twin_id, me_id, plan["digest"])

    assert res.status_code == 403, res.text
    assert res.json()["detail"] == OWN_EMPLOYMENT_REFUSAL
    assert await rows_of(db, me_id) == []
