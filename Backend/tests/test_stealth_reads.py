"""What the production reads, the analytics and the workbooks say of a hidden person («Ж-15c»).

A figure somebody made stays in the plant's total, and below the gate the person
behind it is «приховано», with no id, post or number: several hidden people may
be one row. A list of people is another thing -- there the row is absent. The
same read by rank 5 names everybody, which is what each test compares against.

Doers under a `*_by` key and names inside a refusal are the floor's business
(`tests/test_stealth_floor.py`); that no route was forgotten is the walk's
(`tests/test_stealth_walk.py`).
"""

import io
import uuid
from datetime import timedelta

import pandas as pd
import pytest
from sqlalchemy import text

from core.permissions import Permission
from core.serials import mint_serial
from core.stealth import HIDDEN_NAME
from core.timeutils import now_kyiv, start_of_day_kyiv, today_kyiv
from database.models import (
    Attendance,
    BatteryConfig,
    BatteryUnit,
    ErasedLabel,
    LabelRun,
    NormBalanceReset,
    PrintLog,
    ProductionOrder,
    ProductionOrderItem,
    ProductionOrderShipment,
    ProductionOrderTruck,
    ScanRefusal,
    StageEvent,
    TaskType,
    WorkerRequest,
    WorkLog,
)
from services import worker_requests

pytestmark = pytest.mark.db

FIRST = "Вітренко Лідія Омелянівна"
SECOND = "Гайдук Остап Іванович"
DOER = "Дорошенко Северин Панасович"

PRODUCTION = "/api/v1/production"
DIRECTOR = "/api/v1/director"
ADMIN = "/api/v1/admin"
NOBODY = 918273645

READS = [
    right.value
    for right in (
        Permission.VIEW_PRODUCTION,
        Permission.VIEW_ALL_LOGS,
        Permission.DOWNLOAD_EXCEL,
        Permission.CORRECT_PRODUCTION,
        Permission.MANAGE_PRODUCTION,
        Permission.LEAD_EVERYONE,
        Permission.MANAGE_ORDERS,
        Permission.EXPORT_SALARY,
    )
]


@pytest.fixture
async def cast(make_worker):
    """Two hidden workers, a hidden foreman, a visible worker; a reader below and one above."""
    return {
        "first": await make_worker("worker", full_name=FIRST, is_hidden=True),
        "second": await make_worker("worker", full_name=SECOND, is_hidden=True),
        "doer": await make_worker("sub_admin", full_name=DOER, is_hidden=True),
        "seen": await make_worker("worker"),
        "below": await make_worker("hr", granted_permissions=READS),
        "above": await make_worker("shift_lead", granted_permissions=READS),
    }


@pytest.fixture
def read(client, auth_cookie, cast):
    async def _read(who: str, path: str, **params):
        answer = await client.get(path, params=params, headers=auth_cookie(cast[who]))
        assert answer.status_code == 200, (who, path, answer.text)
        return answer

    return _read


@pytest.fixture
async def card(db) -> BatteryConfig:
    row = BatteryConfig(name=f"PRO-HID-{uuid.uuid4().hex[:8]}", norm=1)
    db.add(row)
    await db.flush()
    return row


@pytest.fixture
def mint(db, card):
    async def _mint(worker=None, **fields) -> BatteryUnit:
        number = (await db.execute(text("SELECT nextval('battery_unit_serial_seq')"))).scalar_one()
        unit = BatteryUnit(
            serial=mint_serial(int(number)),
            battery_id=card.id,
            created_by_id=worker.id if worker is not None else None,
            **{"current_stage": "printed", "created_at": now_kyiv(), **fields},
        )
        db.add(unit)
        await db.flush()
        return unit

    return _mint


@pytest.fixture
def scan(db):
    async def _scan(unit, stage: str, worker, **fields) -> None:
        db.add(
            StageEvent(
                unit_id=unit.id,
                stage=stage,
                worker_id=worker.id,
                **{"scanned_at": now_kyiv(), "source": "station", **fields},
            )
        )
        await db.flush()

    return _scan


@pytest.fixture
def written(db, card):
    """A line of the foreman's book."""

    async def _written(shift, worker, amount: int, **fields) -> None:
        db.add(
            WorkLog(
                shift_id=shift.id,
                worker_id=worker.id,
                battery_name=card.name,
                task_type=TaskType.WELDING.value,
                amount=amount,
                **fields,
            )
        )
        await db.flush()

    return _written


def nobody_named(answer) -> None:
    """No hidden name, whole or as a surname, anywhere in the answer."""
    for name in (FIRST, SECOND, DOER):
        assert name.split()[0] not in answer.text, name


# --------------------------------------------------------------------------
# «Надруковано етикеток», «Викинуті», «Стерті»
# --------------------------------------------------------------------------


async def test_the_printed_labels_of_hidden_people_are_one_row(db, cast, read, mint):
    for who, count in (("first", 3), ("second", 2), ("seen", 1)):
        for _ in range(count):
            await mint(cast[who])
        db.add(
            LabelRun(
                actor_worker_id=cast[who].id,
                printer_code="spec",
                label_kind="unit_qr",
                requested=count,
                printed=count,
                source="phone",
                created_at=now_kyiv(),
            )
        )
    await db.flush()

    below = await read("below", f"{PRODUCTION}/printed")
    above = (await read("above", f"{PRODUCTION}/printed")).json()["data"]

    nobody_named(below)
    said = below.json()["data"]
    assert said["by_worker"] == [
        {"worker_id": None, "worker_name": HIDDEN_NAME, "count": 5},
        {"worker_id": cast["seen"].id, "worker_name": cast["seen"].full_name, "count": 1},
    ]
    assert (
        (said["total"], said["unattributed"]) == (above["total"], above["unattributed"]) == (6, 0)
    )
    assert [(run["worker_id"], run["worker_name"], run["requested"]) for run in said["runs"]] == [
        (cast["seen"].id, cast["seen"].full_name, 1),
        (None, HIDDEN_NAME, 2),
        (None, HIDDEN_NAME, 3),
    ]
    assert {row["worker_name"] for row in above["by_worker"]} >= {FIRST, SECOND}


async def test_the_bin_and_the_erased_do_not_name_a_hidden_printer(db, cast, read, mint, card):
    await mint(
        cast["first"],
        current_stage="discarded",
        discarded_at=now_kyiv(),
        discarded_by_name=DOER,
    )
    db.add(
        ErasedLabel(
            serial=mint_serial(990001),
            battery_id=card.id,
            battery_name=card.name,
            printed_at=now_kyiv(),
            printed_by_id=cast["second"].id,
            printed_by_name=SECOND,
            discarded_at=now_kyiv(),
            discarded_by_name=DOER,
            erased_at=now_kyiv(),
            erased_by_name=DOER,
            reprints=0,
        )
    )
    await db.flush()

    binned = await read("below", f"{PRODUCTION}/printed/discarded")
    erased = await read("below", f"{PRODUCTION}/printed/erased")

    nobody_named(binned)
    nobody_named(erased)
    [group] = binned.json()["data"]["groups"]
    assert group["discarded_by_name"] == HIDDEN_NAME
    assert [(row["worker_id"], row["worker_name"]) for row in group["labels"]] == [
        (None, HIDDEN_NAME)
    ]
    [gone] = erased.json()["data"]["labels"]
    assert (gone["worker_id"], gone["worker_name"]) == (None, HIDDEN_NAME)
    named = (await read("above", f"{PRODUCTION}/printed/erased")).json()["data"]["labels"]
    assert (named[0]["worker_id"], named[0]["worker_name"]) == (cast["second"].id, SECOND)


# --------------------------------------------------------------------------
# The board's shelf, «Звірка», the foreman's lines, the refusals
# --------------------------------------------------------------------------


async def test_the_defect_shelf_names_neither_the_maker_nor_the_finder(cast, read, mint, scan):
    unit = await mint(None, current_stage="defect", defect_stage="Зварювання", defect_reason="Шов")
    await scan(unit, "welded", cast["first"], scanned_at=now_kyiv() - timedelta(hours=1))
    await scan(unit, "tested_defect", cast["second"])

    below = await read("below", f"{PRODUCTION}/dashboard")
    above = (await read("above", f"{PRODUCTION}/dashboard")).json()["data"]["defect_shelf"]

    nobody_named(below)
    [shelved] = [row for row in below.json()["data"]["defect_shelf"] if row["id"] == unit.id]
    [named] = [row for row in above if row["id"] == unit.id]
    assert (shelved["made_by_name"], shelved["found_by_name"]) == (HIDDEN_NAME, HIDDEN_NAME)
    assert (named["made_by_name"], named["found_by_name"]) == (FIRST, SECOND)


async def test_the_exit_read_does_not_name_the_worst_row(
    cast, read, mint, scan, make_shift, written
):
    yesterday = today_kyiv() - timedelta(days=1)
    unit = await mint(None, current_stage="welded")
    await scan(
        unit,
        "welded",
        cast["first"],
        scanned_at=start_of_day_kyiv(yesterday) + timedelta(hours=9),
    )
    await written(await make_shift(cast["doer"], status="closed", date=yesterday), cast["first"], 9)

    below = await read("below", f"{PRODUCTION}/reconcile/exit")
    above = (await read("above", f"{PRODUCTION}/reconcile/exit")).json()["data"]["days"][0]

    nobody_named(below)
    worst = below.json()["data"]["days"][0]["worst"]
    assert (worst["worker_id"], worst["full_name"]) == (None, HIDDEN_NAME)
    assert worst["delta"] == above["worst"]["delta"]
    assert above["worst"]["full_name"] == FIRST


async def test_the_foremans_lines_of_a_hidden_person_are_nobodys(
    client, auth_cookie, cast, read, make_shift, written
):
    shift = await make_shift(cast["doer"], status="closed")
    await written(shift, cast["seen"], 4)
    await written(shift, cast["first"], 4)

    seen = await read("below", f"{PRODUCTION}/worker/{cast['seen'].id}/foreman-lines")
    nobody_named(seen)
    assert seen.json()["data"][0]["foreman_name"] == HIDDEN_NAME

    cookie = auth_cookie(cast["below"])
    hidden, nobody = [
        await client.get(f"{PRODUCTION}/worker/{who}/foreman-lines", headers=cookie)
        for who in (cast["first"].id, NOBODY)
    ]
    assert hidden.status_code == nobody.status_code == 404
    assert hidden.json() == nobody.json()


@pytest.mark.parametrize("leads", [True, False])
async def test_a_hidden_id_filters_the_refusals_like_an_id_nobody_has(
    client, auth_cookie, db, cast, make_worker, leads
):
    db.add(
        ScanRefusal(
            at=now_kyiv(), route="scan", reason="other", detail="Стіл", worker_id=cast["first"].id
        )
    )
    await db.flush()
    # A senior leads his own trade: a number outside it is refused, not empty.
    reader = (
        cast["below"]
        if leads
        else await make_worker(
            "senior", specialization="senior_solderer", granted_permissions=["view_all_logs"]
        )
    )

    answers = [
        await client.get(
            f"{PRODUCTION}/refusals", params={"worker_id": who}, headers=auth_cookie(reader)
        )
        for who in (cast["first"].id, NOBODY)
    ]

    assert answers[0].status_code == answers[1].status_code == (200 if leads else 403)
    assert answers[0].json() == answers[1].json()


# --------------------------------------------------------------------------
# «Аналітика»
# --------------------------------------------------------------------------


async def test_the_print_analytics_add_the_hidden_people_up(db, cast, read):
    for who, by, amount in (
        ("first", "doer", 5),
        ("second", "doer", 2),
        ("seen", "doer", 1),
        ("first", None, 4),
    ):
        db.add(
            PrintLog(
                worker_id=cast[who].id,
                printed_by_id=cast[by].id if by else None,
                role="assembler",
                amount=amount,
                timestamp=now_kyiv(),
            )
        )
    await db.flush()

    below = await read("below", f"{DIRECTOR}/analytics/prints")

    nobody_named(below)
    said = below.json()
    assert said["worker_totals"][HIDDEN_NAME]["total"] == 11
    assert said["worker_totals"][cast["seen"].full_name]["total"] == 1
    [row] = said["print_matrix"]
    assert (row["author"], row["total_by_author"]) == (HIDDEN_NAME, 12)
    assert (await read("above", f"{DIRECTOR}/analytics/prints")).json()["worker_totals"][FIRST][
        "total"
    ] == 9


async def test_the_output_of_hidden_people_is_one_nameless_row(cast, read, make_shift, written):
    shift = await make_shift(cast["doer"], status="closed")
    await written(shift, cast["first"], 8)
    await written(shift, cast["second"], 4)
    await written(shift, cast["second"], 3, is_defect=True, defect_reason="Шов")
    await written(shift, cast["seen"], 6)

    below = await read("below", f"{DIRECTOR}/analytics/output")
    above = (await read("above", f"{DIRECTOR}/analytics/output")).json()["data"]

    nobody_named(below)
    rows = below.json()["data"]
    assert [(row["worker_id"], row["full_name"], row["good"]) for row in rows] == [
        (None, HIDDEN_NAME, sum(r["good"] for r in above if r["full_name"] in (FIRST, SECOND))),
        (cast["seen"].id, cast["seen"].full_name, 6),
    ]
    assert rows[0]["defect"] == 3
    assert rows[0]["specialization"] == "-"
    assert {row["full_name"] for row in above} >= {FIRST, SECOND}


async def test_the_quality_analytics_name_no_hidden_person(cast, read, make_shift, written):
    shift = await make_shift(cast["doer"], status="closed")
    for who in ("first", "second"):
        await written(shift, cast[who], 10)
        await written(shift, cast[who], 2, is_defect=True, defect_reason="Шов")

    below = await read("below", f"{DIRECTOR}/analytics/quality")
    above = (await read("above", f"{DIRECTOR}/analytics/quality")).json()["data"]

    nobody_named(below)
    said = below.json()["data"]
    [row] = [row for row in said["by_worker"] if row["full_name"] == HIDDEN_NAME]
    assert row["defect"] == 4
    assert said["totals"] == above["totals"]
    assert {row["full_name"] for row in above["by_worker"]} >= {FIRST, SECOND}


async def test_the_live_shifts_leave_a_hidden_foreman_out(cast, read, db):
    """`show_in_status_when_hidden` is about the readers who may know: the list is people."""
    cast["doer"].show_in_status_when_hidden = True
    await db.flush()

    below = (await read("below", f"{DIRECTOR}/shifts/live")).json()
    above = (await read("above", f"{DIRECTOR}/shifts/live")).json()

    assert cast["doer"].id not in [row["foreman_id"] for row in below["data"]]
    assert cast["doer"].id in [row["foreman_id"] for row in above["data"]]
    assert DOER in str(above)


# --------------------------------------------------------------------------
# The workbooks
# --------------------------------------------------------------------------


def cells(answer) -> pd.DataFrame:
    return pd.read_excel(io.BytesIO(answer.content), dtype=str).fillna("")


async def test_the_roster_workbook_has_no_line_of_a_hidden_person(cast, read):
    below = cells(await read("below", f"{ADMIN}/export/workers"))
    above = cells(await read("above", f"{ADMIN}/export/workers"))

    assert cast["seen"].full_name in set(below["ПІБ"])
    assert not {FIRST, SECOND, DOER, HIDDEN_NAME} & set(below["ПІБ"])
    assert {FIRST, SECOND, DOER} <= set(above["ПІБ"])


async def test_the_print_workbooks_say_hidden_in_the_cell(db, cast, read):
    for who, amount in (("first", 5), ("second", 2), ("seen", 1)):
        db.add(
            PrintLog(worker_id=cast[who].id, role="assembler", amount=amount, timestamp=now_kyiv())
        )
    await db.flush()

    logs = cells(await read("below", f"{ADMIN}/export/logs"))
    stats = cells(await read("below", f"{ADMIN}/export/stats"))

    assert not {FIRST, SECOND} & set(logs["Співробітник"])
    hidden = logs[logs["Співробітник"] == HIDDEN_NAME]
    assert list(hidden["Кількість етикеток"]) == ["5", "2"]
    assert set(hidden["Код співробітника"]) == {"-"}
    assert not {FIRST, SECOND} & set(stats["Співробітник"])
    [total] = stats[stats["Співробітник"] == HIDDEN_NAME]["Всього надруковано (шт)"]
    assert total == "7"
    assert FIRST in set(cells(await read("above", f"{ADMIN}/export/logs"))["Співробітник"])


@pytest.mark.parametrize(
    "path",
    [
        f"{ADMIN}/export/daily_shift",
        f"{DIRECTOR}/export/attendance",
        f"{DIRECTOR}/export/attendance-by-employment",
        f"{DIRECTOR}/export/day-book",
        f"{DIRECTOR}/export/day-book-by-employment",
    ],
)
async def test_a_timesheet_names_the_people_and_not_a_hidden_author(
    db, cast, client, auth_cookie, make_shift, path
):
    """The timesheet stays whole («Ж-15b»): only who wrote the comment is a doer."""
    shift = await make_shift(cast["doer"], status="closed")
    shift.submitted_at = now_kyiv()
    db.add(
        Attendance(
            shift_id=shift.id,
            worker_id=cast["first"].id,
            is_present=True,
            hours=8,
            minutes=0,
            comment="спізнення",
        )
    )
    await db.flush()
    today = today_kyiv().isoformat()
    params = {
        **dict.fromkeys(("target_date", "date", "start_date", "end_date"), today),
        "employment": ["none", "official", "unofficial", "trainee"],
    }

    said = {}
    for who in ("below", "above"):
        answer = await client.get(path, params=params, headers=auth_cookie(cast[who]))
        assert answer.status_code == 200, answer.text
        sheets = pd.read_excel(
            io.BytesIO(answer.content), sheet_name=None, header=None, dtype=str
        ).values()
        said[who] = " ".join(str(cell) for sheet in sheets for cell in sheet.to_numpy().ravel())

    assert FIRST in said["below"]
    assert f"{HIDDEN_NAME}: спізнення" in said["below"]
    assert DOER not in said["below"]
    assert f"{DOER}: спізнення" in said["above"]


# --------------------------------------------------------------------------
# «Баланс норми»
# --------------------------------------------------------------------------


async def test_the_balance_does_not_say_who_reset_it(db, cast, read):
    db.add(
        NormBalanceReset(
            worker_id=cast["seen"].id,
            reset_from=today_kyiv(),
            reason="Перший місяць",
            by_id=cast["doer"].id,
            by_name=DOER,
        )
    )
    await db.flush()
    path = f"{PRODUCTION}/people/{cast['seen'].id}/norm-balance"

    below = await read("below", path)
    board = await read("below", f"{PRODUCTION}/people/norm-balance")
    above = (await read("above", path)).json()["data"]

    nobody_named(below)
    nobody_named(board)
    said = below.json()["data"]
    assert said["reset_by"] == HIDDEN_NAME
    assert f", {HIDDEN_NAME}: Перший місяць" in said["reset_note"]
    assert above["reset_by"] == DOER
    assert ", Дорошенко С.: Перший місяць" in above["reset_note"]


# --------------------------------------------------------------------------
# «Звернення»
# --------------------------------------------------------------------------


@pytest.fixture
def ask(db, cast):
    async def _ask(kind: str) -> WorkerRequest:
        request = WorkerRequest(
            worker_id=cast["first"].id,
            worker_name=FIRST,
            worker_post="Паяльник",
            kind=kind,
            message="Прошу подивитись",
        )
        db.add(request)
        await db.flush()
        return request

    return _ask


def asker(row: dict) -> tuple:
    return row["worker_id"], row["worker_name"], row["worker_post"]


MASKED_ASKER = (None, HIDDEN_NAME, None)


async def test_an_ask_names_the_hidden_asker_only_where_it_is_about_pay(
    client, auth_cookie, cast, make_worker, ask
):
    other, pay = await ask("other"), await ask("payout")
    officer = await make_worker("hr")
    path = f"{DIRECTOR}/worker-requests"

    def by_id(answer) -> dict:
        assert answer.status_code == 200, answer.text
        return {row["id"]: row for row in answer.json()["data"]["open"]}

    below = by_id(await client.get(path, headers=auth_cookie(officer)))
    above = by_id(await client.get(path, headers=auth_cookie(await make_worker("super_admin"))))

    assert asker(below[other.id]) == MASKED_ASKER
    assert below[other.id]["message"] == "Прошу подивитись"
    assert asker(below[pay.id]) == (cast["first"].id, FIRST, "Паяльник")
    assert asker(above[other.id]) == (cast["first"].id, FIRST, "Паяльник")


async def test_every_write_on_an_ask_answers_by_the_same_rule(
    client, auth_cookie, make_worker, ask
):
    """Handed to pay, the row changes its kind and the reader's rights do not."""
    reader = await make_worker(
        "hr",
        granted_permissions=[Permission.ANSWER_STAFF_REQUESTS.value],
        revoked_permissions=[Permission.EXPORT_SALARY.value],
    )
    cookie = auth_cookie(reader)
    path = f"{DIRECTOR}/worker-requests"
    handed, answered = await ask("other"), await ask("other")

    answers = [
        await client.post(f"{path}/{handed.id}/seen", headers=cookie),
        await client.post(f"{path}/{handed.id}/handover", json={"to": "pay"}, headers=cookie),
        await client.put(
            f"{path}/{answered.id}",
            json={"action": "resolve", "comment": "Зроблено"},
            headers=cookie,
        ),
    ]

    for answer in answers:
        assert answer.status_code == 200, answer.text
        assert asker(answer.json()["request"]) == MASKED_ASKER
    assert answers[1].json()["request"]["kind"] == "pay"
    await worker_requests.wait_for_notifications()


async def test_the_askers_own_list_keeps_his_name(client, auth_cookie, cast, ask):
    await ask("other")
    mine = await client.get("/api/v1/auth/profile/requests", headers=auth_cookie(cast["first"]))
    assert mine.status_code == 200, mine.text
    assert FIRST in mine.text


# --------------------------------------------------------------------------
# The hall's drawing and the trucks
# --------------------------------------------------------------------------


async def test_a_stale_drawing_does_not_name_a_hidden_saver(client, auth_cookie, cast, make_worker):
    path = f"{PRODUCTION}/hall"
    chief = await make_worker("super_admin", full_name="Шульга Клим Петрович", is_hidden=True)
    drawn = (await client.get(path, headers=auth_cookie(chief))).json()["data"]
    body = {"version": drawn["version"], "items": drawn["items"]}
    saved = await client.put(path, json=body, headers=auth_cookie(chief))
    assert saved.status_code == 200, saved.text

    stale = {**body, "version": saved.json()["data"]["version"] + 7}
    below = await client.put(path, json=stale, headers=auth_cookie(cast["below"]))
    above = await client.put(path, json=stale, headers=auth_cookie(cast["above"]))

    assert below.status_code == above.status_code == 409, (below.text, above.text)
    assert "Шульга" not in below.text
    assert HIDDEN_NAME not in below.json()["detail"], "the nameless sentence, not a masked name"
    assert "Шульга Клим Петрович" in above.json()["detail"]


async def test_the_trucks_search_does_not_answer_a_hidden_name(db, cast, read):
    """The row says «приховано»: a count under the surname would say who it was."""
    order = ProductionOrder(customer="Дніпро")
    db.add(order)
    await db.flush()
    battery = BatteryConfig(name=f"PRO-HID-{uuid.uuid4().hex[:8]}", norm=1)
    db.add(battery)
    await db.flush()
    item = ProductionOrderItem(order_id=order.id, battery_id=battery.id, quantity=5)
    truck = ProductionOrderTruck(order_id=order.id, number=1, sent_at=now_kyiv())
    db.add_all([item, truck])
    await db.flush()
    db.add(
        ProductionOrderShipment(
            order_id=order.id,
            truck_id=truck.id,
            item_id=item.id,
            quantity=5,
            shipped_at=now_kyiv(),
            shipped_by_name=DOER,
        )
    )
    await db.flush()

    async def found(who: str, word: str) -> tuple[int, int]:
        said = (await read(who, "/api/v1/shipments", q=word)).json()["data"]
        return len(said["trucks"]), said["summary"]["trucks"]

    assert await found("below", "Дорошенко") == (0, 0)
    assert await found("below", "Дніпро") == (1, 1)
    assert await found("above", "Дорошенко") == (1, 1)
