"""The same proof for the writes, and for a person asked about outside the path («Ж-15c» step 8).

`tests/test_stealth_walk.py` reads the answers of every GET route; here stand
the routes that NAME a person: in the path, in the query or in a field of the
body. They are found by a rule read from the application itself, so a new route
or a new field with a person in it fails until somebody writes its line.

The proof of a line is one body sent twice, about a hidden person and about an
id nobody has: the same status, the same words, and not one row of the database
moved. A visible person sent through the same body answers otherwise, or the
body never reached the person and the two equal answers prove nothing.

Rows of one person reached by the ROW's id carry no name a rule could find.
They are `ROW_WRITES`, kept by hand.
"""

import asyncio
import re
from collections.abc import Callable, Iterator
from contextlib import asynccontextmanager
from datetime import timedelta
from typing import Any, NamedTuple, get_args

import pytest
import pytest_asyncio
from fastapi.routing import APIRoute
from pydantic import BaseModel
from sqlalchemy import text

from core.role_registry import refresh_roles
from core.spec_registry import refresh_specs
from core.timeutils import today_kyiv
from database.models import Base, TaskType
from main import app
from services import printer_service
from services.post_requests import DECIDE_REFUSAL
from tests import stealth_walk_seed as seed
from tests.stealth_walk_seed import Plant, clear_budgets
from tests.test_stealth_one_person import FACE, nothing_leaves
from tests.test_stealth_walk import (
    API,
    DOER,
    HIK,
    SUBJECT,
    Walker,
    address,
    asks_on_a_shelf_of_our_own,
    finds,
    readable,
    walker,
)

__all__ = ["asks_on_a_shelf_of_our_own", "nothing_leaves", "walker"]

# ---------------------------------------------------------------------------
# The rule that finds a person in a route
# ---------------------------------------------------------------------------

PERSON_WORDS = ("worker", "person", "occupant", "foreman")
# Names a person without one of the words: the kept card of a merge, the number
# of a card, the two cards of a pair, whoever took the goods, a sign-in number.
PERSON_NAMES = ("into", "unique_code", "a", "b", "counterparty_id", "payroll_number")


def names_a_person(name: str) -> bool:
    return name in PERSON_NAMES or any(word in name for word in PERSON_WORDS)


def _fields(annotation: Any, seen: set[type]) -> Iterator[str]:
    """Every field name of a body model, at any depth."""
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        if annotation not in seen:
            seen.add(annotation)
            for name, field in annotation.model_fields.items():
                yield field.alias or name
                yield from _fields(field.annotation, seen)
    else:
        for inner in get_args(annotation):
            yield from _fields(inner, seen)


def _dependants(dependant: Any) -> Iterator[Any]:
    yield dependant
    for inner in dependant.dependencies:
        yield from _dependants(inner)


def _walk(routes: list[Any], prefix: str = "") -> Iterator[tuple[str, APIRoute]]:
    """Every route with its whole path, through the included routers."""
    for route in routes:
        if (context := getattr(route, "include_context", None)) is not None:
            yield from _walk(context.included_router.routes, prefix + context.prefix)
        elif isinstance(route, APIRoute):
            yield prefix + route.path, route


def person_routes() -> tuple[dict[str, set[str]], dict[str, set[str]]]:
    """(writes, GET routes with a person in the query): the line's key to the fields found."""
    writes: dict[str, set[str]] = {}
    queries: dict[str, set[str]] = {}
    for path, route in _walk(app.routes):
        inside: set[str] = set()
        asked: set[str] = set()
        for part in _dependants(route.dependant):
            asked |= {field.alias for field in part.query_params}
            inside |= {field.alias for field in part.path_params}
            for field in part.body_params:
                inside |= {field.alias, *_fields(field.field_info.annotation, set())}
        found = {name for name in inside | asked if names_a_person(name)}
        where = path.removeprefix(API)
        for method in route.methods:
            if method == "GET":
                if hit := {name for name in asked if names_a_person(name)}:
                    queries[where] = hit
            elif found:
                writes[f"{method} {where}"] = found
    return writes, queries


# ---------------------------------------------------------------------------
# The table of the writes
# ---------------------------------------------------------------------------

Body = Callable[[Plant, str], dict[str, Any]]


class Line(NamedTuple):
    """What a route answers about a hidden person, and the body that proves it."""

    verdict: str
    body: Body
    why: str = ""
    # The visible person of the control: somebody at work, or somebody who left.
    visible: str = "seen"


def nothing(plant: Plant, who: str) -> dict[str, Any]:
    return {}


def json_of(**fields: Any) -> Body:
    """The same body for everybody: the person stands in the path."""
    return lambda plant, who: {"json": fields}


def person_in(field: str, /, **fields: Any) -> Body:
    return lambda plant, who: {"json": {**fields, field: plant.ids[who]}}


def day(back: int = 0) -> str:
    return (today_kyiv() - timedelta(days=back)).isoformat()


def a_run(plant: Plant, who: str) -> dict[str, Any]:
    return {
        "json": {
            "workplace_id": plant.rows["workplace_id"],
            "start": f"{day()}T00:00:00",
            "end": f"{day()}T23:59:59",
            "to_worker_id": plant.ids[who],
            "reason": "За столом сиділа інша людина",
            "preview": False,
        }
    }


def a_mark(**fields: Any) -> dict[str, Any]:
    return {"is_present": True, "hours": 7, "minutes": 0, **fields}


def an_output(plant: Plant, who: str) -> dict[str, Any]:
    return {
        "worker_id": plant.ids[who],
        "battery_name": "PRO-WALK-1",
        "task_type": TaskType.WELDING.value,
        "amount": 3,
    }


def a_replay(plant: Plant, who: str) -> dict[str, Any]:
    """A whole day from the tablet: his mark and his output, and the foreman's own mark."""
    own = a_mark(worker_id=plant.ids["below"])
    return {
        "json": {
            "shift_date": day(),
            "foreman_code": plant.codes["below"],
            "attendances": [own, a_mark(worker_id=plant.ids[who])],
            "work_logs": [an_output(plant, who)],
        }
    }


def a_sheet(plant: Plant, who: str) -> dict[str, Any]:
    return {"json": {"worker_ids": [plant.ids["below_plain"], plant.ids[who]]}}


def an_issue(field: str) -> Body:
    """«Видати»: `target_foreman_id` is the field the shipped page sends."""
    return lambda plant, who: {
        "json": {
            "material_id": plant.rows["material_id"],
            "amount": 1,
            "tx_type": "OUT",
            "warehouse_id": plant.rows["warehouse_id"],
            field: plant.ids[who],
        }
    }


SEAT = "the seat protocol, 8.14-2: an expectation, removed not before 08.01.2027"
CARD = "/admin/worker/{worker_id}"
CARDS = "/admin/workers/{worker_id}"

PERSON_WRITES: dict[str, Line] = {
    "POST /accesses": Line(
        "GONE",
        person_in("owner_worker_id", name="Пошта обходу", kind="service", rotation="manual"),
    ),
    "PATCH /accesses/{access_id}": Line("GONE", person_in("owner_worker_id")),
    "POST /accesses/{access_id}/holders": Line("GONE", person_in("worker_id")),
    "POST /admin/badges/sheet": Line("GONE", a_sheet),
    "POST /admin/specializations": Line(
        "GONE", person_in("rights_from_worker", name="Посада обходу")
    ),
    "POST /admin/trainees/{worker_id}/end-stage": Line("GONE", json_of(reason="закінчив раніше")),
    f"DELETE {CARD}": Line("GONE", nothing),
    f"POST {CARD}/badge": Line("GONE", nothing),
    f"DELETE {CARD}/badge": Line("GONE", nothing),
    f"POST {CARD}/change-password": Line(
        "GONE", json_of(current_password="old-one-2026", new_password="new-one-2026")
    ),
    f"POST {CARD}/clear-telegram": Line("GONE", nothing),
    f"POST {CARD}/lift-locks": Line("GONE", nothing),
    f"PUT {CARD}/permissions": Line("GONE", json_of(permission="view_own_logs", enabled=False)),
    f"POST {CARD}/reopen-first-password": Line("GONE", nothing),
    f"POST {CARD}/reset-password": Line("GONE", nothing),
    f"POST {CARD}/restore": Line("GONE", nothing, visible="former"),
    f"POST {CARD}/rights/apply-post-base": Line("GONE", nothing),
    f"PUT {CARD}/role": Line("GONE", json_of(system_role="senior")),
    # `unique_code` in this body is a number GIVEN to the card, no other person.
    f"PUT {CARD}/specialization": Line("GONE", json_of(specialization="solderer")),
    f"PUT {CARD}/station-pin": Line("GONE", json_of(pin="480157")),
    f"POST {CARDS}/employment-kind/undo": Line("GONE", nothing),
    f"POST {CARDS}/merge": Line(
        "GONE",
        lambda plant, who: {"json": {"into": plant.ids["below_plain"], "digest": "walk"}},
    ),
    f"POST {CARDS}/remove-empty": Line("GONE", nothing),
    "POST /admin/workers/distinct-pairs": Line("GONE", person_in("a", b=seed.FORMER_ID)),
    "DELETE /admin/workers/distinct-pairs": Line(
        "GONE", lambda plant, who: {"params": {"a": plant.ids[who], "b": seed.FORMER_ID}}
    ),
    "POST /director/attendance/reset": Line("GONE", person_in("worker_id", target_date=day())),
    "POST /director/transaction": Line("GONE", an_issue("target_foreman_id")),
    "POST /director/warehouses": Line("GONE", person_in("keeper_worker_id", name="Склад обходу 2")),
    "PUT /director/warehouses/{warehouse_id}": Line("GONE", person_in("keeper_worker_id")),
    "PUT /foreman/shift/{shift_id}/attendance/{worker_id}": Line(
        "GONE", lambda plant, who: {"json": a_mark()}
    ),
    "DELETE /foreman/shift/{shift_id}/attendance/{worker_id}": Line("GONE", nothing),
    "POST /foreman/shift/{shift_id}/conflict-notice": Line(
        "GONE", person_in("worker_id", is_present=False, absence_reason="sick")
    ),
    "POST /foreman/shift/{shift_id}/log": Line(
        "GONE", lambda plant, who: {"json": an_output(plant, who)}
    ),
    # `foreman_code` in this body decides nothing: the foreman is the cookie.
    "POST /foreman/sync-shift": Line("GONE", a_replay),
    "POST /print/badge/{worker_id}": Line("GONE", nothing),
    "POST /print/mobile": Line(
        "GONE",
        lambda plant, who: {
            "json": {"role": "welder", "amount": 1, "target_worker_code": plant.codes[who]}
        },
    ),
    "POST /production/events/{event_id}/recredit": Line(
        "GONE", person_in("worker_id", reason="За столом сиділа інша людина")
    ),
    "POST /production/people/{worker_id}/norm-balance/reset": Line(
        "GONE",
        lambda plant, who: {"json": {"reset_from": day(), "reason": "Новий відлік балансу"}},
    ),
    "POST /production/printed/discard": Line(
        "GONE", person_in("worker_id", start=day(), end=day(), expected=1)
    ),
    "POST /production/unattributed/recredit": Line("GONE", a_run),
    # `expected_occupant_id` beside `worker_id` is the seat protocol's, below.
    "POST /production/workplaces/{code}/seat": Line("GONE", person_in("worker_id", displace=True)),
    # Pay names a hidden person to whoever pays (kind f of the rule).
    "PUT /director/attendance/override-day": Line(
        "NAMED_PAY",
        lambda plant, who: {
            "json": a_mark(worker_id=plant.ids[who], target_date=day(), hours=6),
        },
        "«Оплати» names him and offers this write, 8.15-4",
    ),
    "POST /director/payments/worker/{worker_id}": Line(
        "NAMED_PAY",
        lambda plant, who: {"json": {"work_dates": [day()]}},
        "the officer pays everybody",
    ),
    "POST /director/premiums/worker/{worker_id}": Line(
        "NAMED_PAY", lambda plant, who: {"json": {"date_to": day(1)}}, "the officer pays everybody"
    ),
    f"POST {CARD}/pay-rate": Line(
        "NAMED_PAY",
        lambda plant, who: {"json": {"amount": "150", "valid_from": day()}},
        "his rate is set where his pay is read",
    ),
    f"DELETE {CARD}/pay-rate/{{valid_from}}": Line(
        "NAMED_PAY", nothing, "his rate is set where his pay is read"
    ),
    # The photo right, 8.12 D2; for a reader without it the doors are GONE.
    f"POST {CARDS}/photo": Line(
        "PHOTO",
        lambda plant, who: {"files": {"photo": ("face.jpg", FACE, "image/jpeg")}},
        "the photo right, 8.12 D2",
    ),
    f"PATCH {CARDS}/photo/crop": Line(
        "PHOTO", json_of(x=0, y=0, size=200), "the photo right, 8.12 D2"
    ),
    f"DELETE {CARDS}/photo": Line("PHOTO", nothing, "the photo right, 8.12 D2"),
    # Nobody below the gate passes the door, whoever is named.
    "POST /admin/view-as/{worker_id}": Line("REFUSED", nothing, "view_as_other"),
    "POST /director/hik/persons/{row_id}/link": Line("REFUSED", person_in("worker_id"), HIK),
    "POST /production/printed/erase": Line(
        "REFUSED",
        person_in("worker_id", discarded_from=day(), discarded_to=day(), expected=1),
        "erase_labels",
    ),
    # The field looks up no other person.
    "POST /admin/workers": Line(
        "NOT_A_PERSON",
        lambda plant, who: {
            "json": {"full_name": "Новенький Іван Петрович", "unique_code": plant.codes[who]}
        },
        "the number a new card is given",
    ),
    "POST /print/preview": Line(
        "NOT_A_PERSON",
        lambda plant, who: {"json": {"kind": "people", "worker_code": plant.codes[who]}},
        "the number is drawn and never looked up",
    ),
    "POST /foreman/request-auth": Line(
        "NOT_A_PERSON",
        lambda plant, who: {"json": {"foreman_code": plant.codes[who], "pin_code": "walk-2026"}},
        "the person names himself",
    ),
    "POST /auth/station-badge": Line("NOT_A_PERSON", nothing, SEAT),
    "POST /auth/station-login": Line("NOT_A_PERSON", nothing, SEAT),
    "POST /production/bind": Line("NOT_A_PERSON", nothing, SEAT),
    "POST /production/units": Line("NOT_A_PERSON", nothing, SEAT),
}

# A second field of a route that names a person as well.
SECOND_FIELDS: list[tuple[str, Line]] = [
    (
        f"POST {CARDS}/merge",
        Line(
            "GONE",
            lambda plant, who: {
                "asked": {"worker_id": plant.ids["below_plain"]},
                "json": {"into": plant.ids[who], "digest": "walk"},
            },
        ),
    ),
    ("POST /director/transaction", Line("GONE", an_issue("counterparty_id"))),
]


def lines(*verdicts: str) -> list[tuple[str, Line]]:
    every = [*PERSON_WRITES.items(), *SECOND_FIELDS]
    return [(key, line) for key, line in every if line.verdict in verdicts and line.why != SEAT]


# The parameters of a path that no row of the plant is named after.
WRITE_VALUES: dict[str, dict[str, Any]] = {
    f"DELETE {CARD}/pay-rate/{{valid_from}}": {"valid_from": day()},
    "POST /director/hik/persons/{row_id}/link": {"row_id": "hik_row_id"},
}
# A foreman writes into a shift of his own.
OWN_SHIFT = {
    "PUT /foreman/shift/{shift_id}/attendance/{worker_id}",
    "DELETE /foreman/shift/{shift_id}/attendance/{worker_id}",
    "POST /foreman/shift/{shift_id}/conflict-notice",
    "POST /foreman/shift/{shift_id}/log",
}

# A person asked about in the address of a GET: the answer of an id nobody has.
PERSON_QUERY = {
    "/admin/devices/phones": "worker_id",
    "/admin/people-journal": "worker_id",
    "/admin/workers/{worker_id}/merge-preview": "into",
    "/production/printed/erasable": "worker_id",
    "/production/refusals": "worker_id",
    "/production/refusals.xlsx": "worker_id",
}

# ---------------------------------------------------------------------------
# The calls
# ---------------------------------------------------------------------------

HIDDEN = ("marker", "leaver", "failed", "bare")


class Writer:
    """A write sent over the plant, and the database put back after it."""

    def __init__(self, walker: Walker) -> None:
        self.walker, self.plant = walker, walker.plant
        self.client, self.db = walker.client, walker.db

    @asynccontextmanager
    async def undone(self):
        """Whatever happens inside is rolled back, the commits of the route too."""
        await self.db.commit()
        await self.db.bind.exec_driver_sql("SAVEPOINT the_write")
        try:
            yield
        finally:
            await self.db.rollback()
            await self.db.bind.exec_driver_sql("ROLLBACK TO SAVEPOINT the_write")
            await self.db.bind.exec_driver_sql("RELEASE SAVEPOINT the_write")
            self.db.expire_all()
            await refresh_roles(self.db)
            await refresh_specs(self.db)
            await self.db.commit()

    async def picture(self, about: int = 0) -> dict[str, tuple[int, str | None]]:
        """Every table: how many rows, and one digest of them all; his own book beside it."""
        parts = [
            # The names are the models' own.
            f"SELECT '{table.name}' AS name, count(*) AS n, "  # noqa: S608
            f"md5(string_agg(t::text, '|' ORDER BY t::text)) AS digest FROM \"{table.name}\" t"
            for table in Base.metadata.sorted_tables
        ]
        parts += [
            f"SELECT 'his {name}', count(*), '' FROM {name} WHERE worker_id = :about"  # noqa: S608
            for name in ("attendances", "work_logs")
        ]
        rows = await self.db.execute(text(" UNION ALL ".join(parts)), {"about": about})
        return {row.name: (row.n, row.digest) for row in rows}

    async def send(self, key: str, body: dict[str, Any], reader: str, **asked: Any):
        method, path = key.split(" ", 1)
        await clear_budgets()
        return await self.client.request(
            method,
            address(path, self.plant, **asked),
            headers=self.plant.cookies[reader],
            **body,
        )

    async def about(self, key: str, line: Line, who: str, reader: str):
        """The write of this line about this person, its answer and the tables it moved."""
        asked: dict[str, Any] = {"worker_id": self.plant.ids[who]}
        for name, value in WRITE_VALUES.get(key, {}).items():
            asked[name] = self.plant.rows.get(value, value)
        if key in OWN_SHIFT:
            asked["shift_id"] = self.plant.rows[f"{reader}_shift_id"]
        body = line.body(self.plant, who)
        asked |= body.pop("asked", {})
        async with self.undone():
            before = await self.picture(self.plant.ids[who])
            res = await self.send(key, body, reader, **asked)
            await self.db.rollback()
            after = await self.picture(self.plant.ids[who])
        moved = [name for name in after if after[name] != before[name]]
        # A replay replaces the whole output of a book: an entry of his that went
        # with it is not an entry somebody wrote about him.
        return res, sorted(
            name for name in moved if not name.startswith("his ") or after[name] > before[name]
        )

    def said(self, res, who: str) -> tuple[int, str]:
        """The answer without the id or the number the reader himself sent."""
        words = readable(res).replace(str(self.plant.ids[who]), "·")
        return res.status_code, words.replace(self.plant.codes[who], "·")


@pytest_asyncio.fixture
async def writer(walker, monkeypatch) -> Writer:
    # A queue of our own: a label left on the module's one is the next test's.
    monkeypatch.setattr(printer_service, "print_queue", asyncio.Queue())
    return Writer(walker)


# ---------------------------------------------------------------------------
# The tests
# ---------------------------------------------------------------------------


def test_every_route_that_names_a_person_has_a_line():
    writes, queries = person_routes()

    assert sorted(set(writes) - set(PERSON_WRITES)) == [], "a write that names a person, no line"
    assert sorted(set(PERSON_WRITES) - set(writes)) == [], "a line that matches no route"
    assert {path: {name} for path, name in PERSON_QUERY.items()} == queries


# A tablet's replay is a whole day: the entry of somebody off the roster is
# dropped and the rest of the day is written, for him as for nobody.
DROPS_HIM = {"POST /foreman/sync-shift"}


@pytest.mark.db
@pytest.mark.asyncio
@pytest.mark.parametrize("verdict", ["GONE", "NAMED_PAY", "PHOTO", "REFUSED", "NOT_A_PERSON"])
async def test_a_write_that_names_a_hidden_person(writer, verdict):
    """`below` holds every right of his rank: only the person is left to answer."""
    for key, line in lines(verdict):

        def judge(ok: bool, said: str, key: str = key) -> None:
            writer.walker.judge(key, "below", ok, said)

        async def answer(who: str, key: str = key, line: Line = line):
            res, moved = await writer.about(key, line, who, "below")
            doer = finds(readable(res), DOER)
            writer.walker.judge(key, "below", not doer, f"names the hidden doer: {sorted(doer)}")
            return writer.said(res, who), moved, finds(readable(res), SUBJECT)

        nobody, untouched, _ = await answer("nobody")
        judge(not untouched or key in DROPS_HIM, f"a write about nobody moved {untouched}")
        judge('"loc"' not in nobody[1], f"a bad body: {nobody}")
        for who in HIDDEN if verdict == "GONE" else ("marker",):
            said, moved, named = await answer(who)
            if verdict in ("GONE", "REFUSED"):
                judge(said == nobody, f"{who}: {said} is not {nobody}")
                judge(moved == untouched, f"{who}: the refused write moved {moved}")
            if verdict == "REFUSED":
                judge(said[0] == 403 and line.why in said[1], f"another refusal: {said}")
            elif verdict == "NOT_A_PERSON":
                judge(not named - {"number"}, f"{said[0]} names {sorted(named)}")
            elif verdict != "GONE":
                judge(said != nobody, f"named on purpose, and answers {said}")
        if verdict == "GONE":
            said, moved, _ = await answer(line.visible)
            judge((said, moved) != (nobody, untouched), f"a visible person is nobody too: {said}")
    writer.walker.report()


@pytest.mark.db
@pytest.mark.asyncio
async def test_a_write_by_a_reader_with_nothing_granted(writer):
    """The shipped bundle: whatever the line says, the answer about him is nobody's.

    A right he lacks refuses both alike. Where he holds the right, the line is
    `GONE` for him, the photo doors and the day override included.
    """
    for key, line in lines("GONE", "NAMED_PAY", "PHOTO", "REFUSED"):
        res, untouched = await writer.about(key, line, "nobody", "below_plain")
        nobody = writer.said(res, "nobody")
        for who in ("marker", "leaver"):
            res, moved = await writer.about(key, line, who, "below_plain")
            said = writer.said(res, who)
            writer.walker.judge(key, "below_plain", said == nobody, f"{who}: {said}, not {nobody}")
            writer.walker.judge(key, "below_plain", moved == untouched, f"{who}: moved {moved}")
    writer.walker.report()


@pytest.mark.db
@pytest.mark.asyncio
@pytest.mark.parametrize("reader", ["below", "below_plain"])
async def test_a_question_about_a_hidden_person(walker, reader):
    plant = walker.plant

    async def ask(path: str, name: str, who: str) -> tuple[int, str]:
        res = await walker.get(path, reader, {name: plant.ids[who]}, worker_id=plant.ids["seen"])
        return res.status_code, readable(res).replace(str(plant.ids[who]), "·")

    for path, name in PERSON_QUERY.items():
        nobody = await ask(path, name, "nobody")
        for who in HIDDEN:
            got = await ask(path, name, who)
            walker.judge(path, reader, got == nobody, f"{who}: {got} is not {nobody}")
    walker.report()


# ---------------------------------------------------------------------------
# Rows that belong to one person
# ---------------------------------------------------------------------------


class Row(NamedTuple):
    """A write keyed by the id of a row: whose row the plant holds, and the answer.

    `GONE`: the reader sees no such row, and by its number it is a row nobody
    has. `MASKED`: he works with the row and reads «приховано» in it.
    `NAMED_PAY`: pay names the person, never the hidden doer.
    """

    verdict: str
    row: str
    body: dict[str, Any] | Callable[[Plant], dict[str, Any]] | None = None
    why: str = ""


PROMOTED = {"json": {"chosen_spec": "welder"}}
DENIED = {"json": {"answer": "deny"}}

ROW_WRITES: dict[str, Row] = {
    "PUT /director/attendance/{att_id}/override": Row(
        "GONE", "att_id", {"json": a_mark(hours=5)}, "his mark"
    ),
    "DELETE /foreman/shift/log/{log_id}": Row(
        "GONE", "{reader}_log_id", why="his output, left out of the shift its foreman reads"
    ),
    "POST /admin/trainee-promotions/{promotion_id}/resolve": Row("GONE", "promotion_id", PROMOTED),
    "POST /foreman/trainee-promotions/{promotion_id}/resolve": Row(
        "GONE", "promotion_id", PROMOTED
    ),
    "DELETE /admin/devices/phones/{phone_id}": Row("GONE", "device_id", why="his phone"),
    "POST /admin/devices/phones/requests/{request_id}": Row("GONE", "request_id", DENIED),
    "POST /foreman/device-requests/{request_id}": Row("GONE", "request_id", DENIED),
    "POST /director/hik/persons/{row_id}/ignore": Row("REFUSED", "hik_row_id", why=HIK),
    "POST /director/hik/persons/{row_id}/retry": Row("REFUSED", "hik_row_id", why=HIK),
    "POST /admin/post-requests/{request_id}/decide": Row(
        "REFUSED", "post_request_id", {"json": {"accept": True}}, DECIDE_REFUSAL
    ),
    "POST /accesses/holders/{holder_id}/close": Row("MASKED", "holder_id", why="the registry"),
    "POST /accesses/steps/{step_id}/done": Row("MASKED", "step_id", why="the worklist"),
    "POST /accesses/steps/{step_id}/skip": Row(
        "MASKED", "step_id", {"json": {"note": "Сховища немає"}}, "the worklist"
    ),
    "POST /production/workplaces/{code}/release": Row("MASKED", "code", why="the table"),
    "POST /production/events/{event_id}/recredit": Row(
        "MASKED",
        "event_id",
        lambda plant: {
            "json": {"worker_id": plant.ids["seen"], "reason": "За столом сиділа інша людина"}
        },
        "his scan, moved to somebody visible",
    ),
    "POST /director/worker-requests/{request_id}/seen": Row("MASKED", "ask_other", why="the ask"),
    "POST /director/worker-requests/{request_id}/handover": Row(
        "MASKED", "ask_other", {"json": {"to": "bug"}}, "the ask"
    ),
    "PUT /director/worker-requests/{request_id}": Row(
        "MASKED",
        "ask_other",
        {"json": {"action": "decline", "comment": "Не цього разу"}},
        "the ask",
    ),
    "DELETE /director/payments/payout/{payout_id}": Row("NAMED_PAY", "payout_id"),
    "POST /director/premiums/payout/{payout_id}/void": Row(
        "NAMED_PAY", "premium_payout_id", {"json": {"reason": "Помилкова виплата"}}
    ),
}

NO_ROW = 2_000_000_011


def test_every_row_write_is_a_route():
    written = {
        f"{method} {path.removeprefix(API)}"
        for path, route in _walk(app.routes)
        for method in route.methods
    }
    assert sorted(set(ROW_WRITES) - written) == [], "a line that matches no route"


@pytest.mark.db
@pytest.mark.asyncio
@pytest.mark.parametrize("reader", ["below", "below_plain"])
async def test_a_write_to_a_row_of_a_hidden_person(writer, reader):
    async def send(key: str, line: Row, row: Any) -> tuple[tuple[int, str], list[str]]:
        name = re.findall(r"\{(\w+)\}", key)[-1]
        body = line.body(writer.plant) if callable(line.body) else line.body or {}
        async with writer.undone():
            before = await writer.picture()
            res = await writer.send(key, body, reader, **{name: row})
            await writer.db.rollback()
            after = await writer.picture()
        return (res.status_code, readable(res)), [t for t in after if after[t] != before[t]]

    for key, line in ROW_WRITES.items():

        def judge(ok: bool, said: str, key: str = key) -> None:
            writer.walker.judge(key, reader, ok, said)

        said, moved = await send(key, line, writer.plant.rows[line.row.format(reader=reader)])
        none, _ = await send(key, line, NO_ROW)
        named = finds(said[1], DOER if line.verdict == "NAMED_PAY" else SUBJECT | DOER)
        judge(not named, f"{said[0]} names {sorted(named)}")
        if line.verdict in ("MASKED", "NAMED_PAY"):
            # The other reader may lack the right to the row, as to anybody's.
            taken = said[0] == 200 and bool(moved)
            judge(taken or reader == "below_plain", f"the row is his to work with: {said}")
            continue
        if line.verdict == "REFUSED" and reader == "below":
            judge(said[0] == 403 and line.why in said[1], f"another refusal: {said}")
        judge(said == none, f"{said} is not {none}")
        judge(not moved, f"moved {moved}")
    writer.walker.report()
