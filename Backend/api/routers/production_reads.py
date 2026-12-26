"""The production floor's read routes: the board, the reconciliation, one person's day and
norm (batch «З», item «З-4», 11.09.2026).

A router of its own beside `api/routers/production.py` (the station and panel
writes), on the same `/api/v1/production` prefix. Every route here is a
signed-in management read: the board and the reconciliation need
VIEW_PRODUCTION, and the two per-person reads need VIEW_ALL_LOGS, because a
named person's day is the same kind of thing the logs right already opens.

Since «КЯ-16» (30.10.2026) VIEW_PRODUCTION is the door and not the reach:
every figure the TV leaderboard does not show -- the board's people,
«За період», the balance column, the charts' named series, the refusals, the
names on a pack's timeline -- is narrowed to `production_reads.person_scope`
of the reader, his own trade for a senior and the plant for a LEAD_EVERYONE
holder. The flow, the racks, the article counts and the per-table figures
stay the plant's for everybody.

`?date=YYYY-MM-DD` is the Kyiv calendar day; absent means today in Kyiv. The
one route that reads a range takes `?start=` and `?end=`, both Kyiv days and
both inclusive.
"""

from datetime import date, timedelta
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from core.errors import NotFoundError
from core.ratelimit import RateLimit
from core.security import Permission, RequirePermission, get_current_user
from core.serials import SerialRefusedError
from core.stealth import stealth_mask
from core.timeutils import now_kyiv, today_kyiv
from database.config import get_db
from database.models import Worker
from services import (
    excel_service,
    norm_balance,
    norms_service,
    production_charts,
    production_reads,
    productivity,
    scan_refusals,
)
from services import production_service as production

router = APIRouter(prefix="/api/v1/production", tags=["production"])

_view = Depends(RequirePermission(Permission.VIEW_PRODUCTION))
_logs = Depends(RequirePermission(Permission.VIEW_ALL_LOGS))

# `date` as the query name the contract fixes; `day` inside, so the parameter
# does not shadow the type it is annotated with.
_day = Query(None, alias="date")

WORKER_NOT_FOUND = "Картку працівника не знайдено - її могли видалити. Оновіть список людей."
RACK_UNKNOWN = "Стелаж - це «чекає на зварювання», «чекає на паяння» або «чекає на ВТК»."

_start = Query(None, alias="start")
_end = Query(None, alias="end")


async def _named_person(db: AsyncSession, user: Worker, worker_id: int) -> None:
    """The 404 of a per-person read: no such card, or one hidden from this reader.

    The same sentence for both, so the answer never says which («В-29»), as
    `/worker/{id}` has answered since «КЯ-13».
    """
    if not await production_reads.worker_exists(db, worker_id) or (
        await stealth_mask(db, user)
    ).hides(worker_id):
        raise HTTPException(status_code=404, detail=WORKER_NOT_FOUND)


def _own_people(rows: list[dict[str, Any]], scope: set[int] | None) -> list[dict[str, Any]]:
    """The rows of a per-person list the reader may read («КЯ-16»): his people, or all."""
    return [row for row in rows if production_reads.in_scope(scope, row.get("worker_id"))]


@router.get("/dashboard", dependencies=[_view])
async def get_dashboard(
    day: date | None = _day,
    db: AsyncSession = Depends(get_db),
    user: Worker = Depends(get_current_user),
) -> dict[str, Any]:
    """The floor for one day. Its `people` (the «Люди» board: credit, norm %,
    tempo, defects made) are the reader's people («КЯ-16»); the flow, the
    racks, the shelf's packs and the unattributed counts are the plant's, the
    shelf's names (who made, who found) the reader's people. A hidden person
    on it reads «приховано» with no id, post or photo below the stealth gate,
    as on a pack's timeline («КЯ-10», «КЯ-13»); the figures stay."""
    scope = await production_reads.person_scope(db, user)
    mask = await stealth_mask(db, user)
    board = await production_reads.dashboard(db, day or today_kyiv(), scope, mask)
    data = await production.mark_idle(db, board)
    data["people"] = production_reads.masked_people(_own_people(data["people"], scope), mask)
    return {"status": "success", "data": data}


def _period(start: date | None, end: date | None) -> tuple[date, date]:
    """Absent bounds mean this month to today -- the period a pay talk starts from."""
    today = today_kyiv()
    return start or today.replace(day=1), end or today


# A period read walks every scan of up to 92 days and a norm day per active day.
_period_rate = Depends(RateLimit("productivity", limit=60, window=600))


@router.get("/people/productivity", dependencies=[_view, _period_rate], response_model=None)
async def get_productivity(
    start: date | None = _start,
    end: date | None = _end,
    fmt: Literal["json", "xlsx"] = Query("json", alias="format"),
    db: AsyncSession = Depends(get_db),
    user: Worker = Depends(get_current_user),
) -> dict[str, Any] | StreamingResponse:
    """«Люди» → «За період»: every person × stage of the range («У-3») -- the
    reader's people («КЯ-16»), on screen and in the workbook alike. Below the
    stealth gate a hidden person reads «приховано» in both, as on the board
    (M2-21a, F12, F20); the figures stay, because the output is the plant's."""
    first, last = _period(start, end)
    rows = production_reads.masked_people(
        _own_people(
            await productivity.people(db, first, last),
            await production_reads.person_scope(db, user),
        ),
        await stealth_mask(db, user),
    )
    if fmt == "xlsx":
        headers, lines = productivity.sheet_rows(rows)
        return await excel_service.table_response(
            "Продуктивність", headers, lines, f"Продуктивність_{first:%d.%m}-{last:%d.%m.%Y}"
        )
    return {"status": "success", "data": rows}


@router.get(
    "/people/{worker_id}/productivity", dependencies=[_logs, _period_rate], response_model=None
)
async def get_person_productivity(
    worker_id: int,
    start: date | None = _start,
    end: date | None = _end,
    fmt: Literal["json", "xlsx"] = Query("json", alias="format"),
    db: AsyncSession = Depends(get_db),
    user: Worker = Depends(get_current_user),
) -> dict[str, Any] | StreamingResponse:
    """One person's card across all their trades («У-3b») -- a named person's
    days, so VIEW_ALL_LOGS like `/worker/{id}`, and its stealth gate (M2-21a):
    a hidden person is answered exactly as a card that does not exist. The range
    is judged first, as `productivity.person` judges it, so a bad range cannot
    tell the two apart either."""
    first, last = productivity.bounded(*_period(start, end))
    if (await stealth_mask(db, user)).hides(worker_id):
        raise NotFoundError(productivity.PERSON_NOT_FOUND)
    card = await productivity.person(db, worker_id, first, last)
    # «КЯ-2»: one line on the card -- the refusals at the tables this person
    # held over the same days. Composed here, as the reconciliation's block is.
    card["refusals"] = await scan_refusals.person_summary(db, worker_id, first, last)
    if fmt == "xlsx":
        headers, lines = productivity.person_sheet_rows(card)
        return await excel_service.table_response(
            "Дні",
            headers,
            lines,
            f"Продуктивність_{card['full_name']}_{first:%d.%m}-{last:%d.%m.%Y}",
        )
    return {"status": "success", "data": card}


# «КЯ-5», «КЯ-6»: a norm day per counted day of a period, and the charts' six
# series. A bucket of their own, so the board's column and the tab never eat
# the budget of «За період».
_charts_rate = Depends(RateLimit("production_charts", limit=60, window=600))


@router.get("/people/norm-balance", dependencies=[_view, _charts_rate])
async def get_board_norm_balance(
    day: date | None = _day,
    db: AsyncSession = Depends(get_db),
    user: Worker = Depends(get_current_user),
) -> dict[str, Any]:
    """The «Баланс» column of «Люди» («КЯ-5»): the unpaid days of the window ending on the day.

    The reader's people only («КЯ-16»), as the board it is a column of."""
    data = await norm_balance.board(db, day or today_kyiv(), await stealth_mask(db, user))
    data["people"] = _own_people(data["people"], await production_reads.person_scope(db, user))
    return {"status": "success", "data": data}


@router.get("/people/{worker_id}/norm-balance", dependencies=[_logs, _charts_rate])
async def get_person_norm_balance(
    worker_id: int,
    start: date | None = _start,
    end: date | None = _end,
    db: AsyncSession = Depends(get_db),
    user: Worker = Depends(get_current_user),
) -> dict[str, Any]:
    """One person's norm balance over a period, day by day, paid days frozen («КЯ-5»).

    A named person's days, so VIEW_ALL_LOGS and the stealth gate like
    `/people/{id}/productivity` and `/norms/{id}`; only the board's one figure a
    person sits on VIEW_PRODUCTION."""
    await _named_person(db, user, worker_id)
    first, last = productivity.bounded(*_period(start, end))
    data = await norm_balance.person_balance(
        db, worker_id, first, last, await stealth_mask(db, user)
    )
    return {"status": "success", "data": data}


@router.get("/charts", dependencies=[_view, _charts_rate])
async def get_charts(
    start: date | None = _start,
    end: date | None = _end,
    db: AsyncSession = Depends(get_db),
    user: Worker = Depends(get_current_user),
) -> dict[str, Any]:
    """«Графіки» («КЯ-6»): every series of the tab for one period, the last 30 days by default.

    The norm per person and the defects per producer are the reader's people («КЯ-16»)."""
    today = today_kyiv()
    first = start or today - timedelta(days=29)
    scope = await production_reads.person_scope(db, user)
    data = await production_charts.charts(db, first, end or today, scope)
    return {"status": "success", "data": data}


@router.get("/reconcile", dependencies=[_view])
async def get_reconcile(
    day: date | None = _day,
    db: AsyncSession = Depends(get_db),
    user: Worker = Depends(get_current_user),
) -> dict[str, Any]:
    """«Звірка»: a hidden person reads «приховано» below the stealth gate (M2-21a, F12)."""
    day = day or today_kyiv()
    data = await production_reads.reconcile(db, day)
    data["rows"] = production_reads.masked_people(data["rows"], await stealth_mask(db, user))
    # Composed here, not in `production_reads`: the refusal classes are the
    # production service's sentences, and the reads import nothing from it.
    data["refusals"] = await scan_refusals.for_day(db, day)
    return {"status": "success", "data": data}


# The period report is a read a person moves a date picker over: room for a
# panel or two behind the plant's one NAT address, a stop for a loop.
_refusals_rate = Depends(RateLimit("scan_refusals_report", limit=120, window=600))
_reason = Query(None, alias="reason")
_worker = Query(None, alias="worker_id")
_workplace = Query(None, alias="workplace_id")


REFUSALS_OUTSIDE_SCOPE = (
    "Ця людина не з вашої ділянки - її відмови бачить той, хто веде її дільницю. "
    "Без вибраної людини звіт показує ваших людей"
)


# No card has this id: what a hidden person's id is asked for as («Ж-15c»).
NOBODYS_ID = 0


async def _person_filter(
    db: AsyncSession, user: Worker, worker_id: int | None
) -> tuple[set[int] | None, int | None]:
    """(the reader's scope, the person asked for), refusing one outside the scope («КЯ-16»).

    Since «КЯ-16» the whole report is narrowed to the reader's people, so the
    filter needs no right of its own: a person inside the scope is one the
    unfiltered report already shows, and one outside it is refused with 403
    rather than answered with an empty list that would read «no refusals».
    Until then the filter asked VIEW_ALL_LOGS while the unfiltered rows named
    everybody -- the 26.10.2026 review's MEDIUM.

    An id hidden from the reader is asked for as an id nobody has, before
    either answer («Ж-15c»): the count of one person's refusals, or a 200 where
    a stranger's id gets the 403, would say there is such a person.
    """
    if worker_id is not None and (await stealth_mask(db, user)).hides(worker_id):
        worker_id = NOBODYS_ID
    scope = await production_reads.person_scope(db, user)
    if worker_id is not None and not production_reads.in_scope(scope, worker_id):
        raise HTTPException(status_code=403, detail=REFUSALS_OUTSIDE_SCOPE)
    return scope, worker_id


def _refusal_period(start: date | None, end: date | None) -> tuple[date, date]:
    """Absent bounds mean the last seven days to today -- the week the counter kept."""
    today = today_kyiv()
    return start or today - timedelta(days=6), end or today


@router.get("/refusals", dependencies=[_view, _refusals_rate])
async def get_refusals(
    start: date | None = _start,
    end: date | None = _end,
    worker_id: int | None = _worker,
    workplace_id: int | None = _workplace,
    reason: str | None = _reason,
    db: AsyncSession = Depends(get_db),
    user: Worker = Depends(get_current_user),
) -> dict[str, Any]:
    """«Звірка» → «Відмови за період» («КЯ-2»): the rows newest first and the totals.

    Bounded at the panel's 92 days (413 past it, 422 reversed); the list is
    cut at `scan_refusals.ROW_CAP` and says so, the totals never are. The rows
    and the totals per person are the reader's people («КЯ-16»).
    """
    scope, worker_id = await _person_filter(db, user, worker_id)
    first, last = _refusal_period(start, end)
    data = await scan_refusals.period(
        db,
        first,
        last,
        viewer=user,
        scope=scope,
        worker_id=worker_id,
        workplace_id=workplace_id,
        reason=reason,
    )
    return {"status": "success", "data": data}


@router.get("/refusals.xlsx", dependencies=[_view, _refusals_rate])
async def export_refusals(
    start: date | None = _start,
    end: date | None = _end,
    worker_id: int | None = _worker,
    workplace_id: int | None = _workplace,
    reason: str | None = _reason,
    db: AsyncSession = Depends(get_db),
    user: Worker = Depends(get_current_user),
) -> StreamingResponse:
    """«Завантажити Excel»: «Відмови сканування», one sheet, one line a refusal, bounded.

    The reader's own rows, as on the panel («КЯ-16»)."""
    scope, worker_id = await _person_filter(db, user, worker_id)
    first, last = _refusal_period(start, end)
    headers, lines = await scan_refusals.sheet(
        db,
        first,
        last,
        viewer=user,
        scope=scope,
        worker_id=worker_id,
        workplace_id=workplace_id,
        reason=reason,
    )
    return await excel_service.table_response(
        "Відмови сканування", headers, lines, f"Відмови_сканування_{first:%d.%m}-{last:%d.%m.%Y}"
    )


@router.get("/reconcile/exit", dependencies=[_view])
async def get_reconcile_exit(
    db: AsyncSession = Depends(get_db), user: Worker = Depends(get_current_user)
) -> dict[str, Any]:
    """«Звірка»'s exit read («З-10»): the last five working days before today, each judged.

    No `?date=`: the question is «may the dual run end now», and it is always
    asked about the days behind today, whatever day the panel is showing.
    """
    data = await production_reads.exit_read(db, today_kyiv(), await stealth_mask(db, user))
    return {"status": "success", "data": data}


@router.get("/worker/{worker_id}", dependencies=[_logs])
async def get_worker_day(
    worker_id: int,
    day: date | None = _day,
    db: AsyncSession = Depends(get_db),
    user: Worker = Depends(get_current_user),
) -> dict[str, Any]:
    """One person's day: the scans and, since «КЯ-15», what the day's strip is drawn against.

    A hidden person is answered as a missing card below the stealth gate.
    """
    data = await production_reads.worker_day(db, worker_id, day or today_kyiv(), user)
    if data is None:
        raise HTTPException(status_code=404, detail=WORKER_NOT_FOUND)
    return {"status": "success", "data": data}


@router.get("/worker/{worker_id}/days", dependencies=[_logs])
async def get_worker_scan_days(
    worker_id: int,
    first: date | None = Query(None, alias="from"),
    last: date | None = Query(None, alias="to"),
    db: AsyncSession = Depends(get_db),
    user: Worker = Depends(get_current_user),
) -> dict[str, Any]:
    """The days with scans in a range («КЯ-15»): where the day picker's ‹ and › go.

    The day read's gate and mask; absent bounds are the 92 days ending today.
    """
    end = last or today_kyiv()
    start, end = productivity.bounded(first or end - timedelta(days=91), end)
    data = await production_reads.worker_scan_days(db, worker_id, start, end, user)
    if data is None:
        raise HTTPException(status_code=404, detail=WORKER_NOT_FOUND)
    return {"status": "success", "data": data}


@router.get("/worker/{worker_id}/foreman-lines", dependencies=[_logs])
async def get_worker_foreman_lines(
    worker_id: int,
    day: date | None = _day,
    db: AsyncSession = Depends(get_db),
    user: Worker = Depends(get_current_user),
) -> dict[str, Any]:
    """What the foreman wrote for this person on the day, line by line — «Звірка»'s drilldown."""
    await _named_person(db, user, worker_id)
    data = await production_reads.foreman_lines(db, worker_id, day or today_kyiv())
    return {"status": "success", "data": data}


@router.get("/norms/{worker_id}", dependencies=[_logs])
async def get_worker_norms(
    worker_id: int,
    day: date | None = _day,
    db: AsyncSession = Depends(get_db),
    user: Worker = Depends(get_current_user),
) -> dict[str, Any]:
    await _named_person(db, user, worker_id)
    data = await norms_service.worker_norms(db, worker_id, day or today_kyiv(), now_kyiv())
    return {"status": "success", "data": data}


@router.get("/printed", dependencies=[_view])
async def get_printed_labels(
    start: date | None = _start,
    end: date | None = _end,
    db: AsyncSession = Depends(get_db),
    user: Worker = Depends(get_current_user),
) -> dict[str, Any]:
    """How many unit labels were printed over a range, by whom, for what, run by run.

    «П-0», 19.09.2026. Behind VIEW_PRODUCTION like the board, because it is the
    same floor read — it is only kept off the board, where the word «Зібрано»
    over a count of printed stickers told the owner thirteen packs existed.

    Either end absent means today in Kyiv, so the bare route answers for the
    current day. A range longer than the ceiling is refused with the sentence
    the service writes, not silently truncated — a card that quietly shows
    less than it was asked for is worse than one that says no.
    """
    today = today_kyiv()
    mask = await stealth_mask(db, user)
    try:
        data = await production_reads.printed_labels(db, start or today, end or today, mask)
    except ValueError as too_long:
        raise HTTPException(status_code=422, detail=str(too_long)) from too_long
    return {"status": "success", "data": data}


@router.get("/printed/discarded", dependencies=[_view])
async def get_discarded_labels(
    start: date | None = _start,
    end: date | None = _end,
    db: AsyncSession = Depends(get_db),
    user: Worker = Depends(get_current_user),
) -> dict[str, Any]:
    """The bin: labels thrown away over a range, newest sweep first («П-8», 20.09.2026).

    The range is on the discard clock, not the printer's — a person asking
    «what did I bin this morning» means this morning, whatever day the paper
    came off the roll. Rows are grouped by the sweep that binned them, which
    is what «Повернути все зі списання 14:32» takes back in one tap.
    """
    today = today_kyiv()
    mask = await stealth_mask(db, user)
    try:
        data = await production_reads.discarded_labels(db, start or today, end or today, mask)
    except ValueError as too_long:
        raise HTTPException(status_code=422, detail=str(too_long)) from too_long
    return {"status": "success", "data": data}


@router.get("/printed/erased", dependencies=[_view])
async def get_erased_labels(
    start: date | None = _start,
    end: date | None = _end,
    db: AsyncSession = Depends(get_db),
    user: Worker = Depends(get_current_user),
) -> dict[str, Any]:
    """What was erased for good, and everything the rows still say about it.

    Behind VIEW_PRODUCTION, not the erase right: erasing is rank 6, reading
    what was erased is the floor's business. This list is the whole reason
    «надруковано» for a past day does not move when the bin is emptied.
    """
    today = today_kyiv()
    mask = await stealth_mask(db, user)
    try:
        data = await production_reads.erased_labels(db, start or today, end or today, mask)
    except ValueError as too_long:
        raise HTTPException(status_code=422, detail=str(too_long)) from too_long
    return {"status": "success", "data": data}


@router.get("/rack", dependencies=[_view])
async def get_rack(
    stage: str = Query(...),
    battery_id: int = Query(...),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """The packs on one rack of one article, oldest first («П-2», 26.09.2026)."""
    if stage not in production_reads.RACK_STAGES:
        raise HTTPException(status_code=422, detail=RACK_UNKNOWN)
    data = await production_reads.rack_units(db, stage, battery_id)
    return {"status": "success", "data": data}


@router.get("/units/{serial}/timeline", dependencies=[_view])
async def get_unit_timeline(
    serial: str, db: AsyncSession = Depends(get_db), user: Worker = Depends(get_current_user)
) -> dict[str, Any]:
    """«Знайти виріб»: one pack's whole history by its serial («О-8», built with «П-2»).

    Every step is shown to every reader; a person outside the reader's people
    reads «інша дільниця» («КЯ-16»)."""
    scope = await production_reads.person_scope(db, user)
    try:
        data = await production_reads.unit_timeline(db, serial, user, scope)
    except ValueError as refusal:
        # A typed number that is not one (`pad_serial`) is the request's fault.
        status = 422 if isinstance(refusal, SerialRefusedError) else 404
        raise HTTPException(status_code=status, detail=str(refusal)) from refusal
    # «КЯ-2»: the pack's own refusals, which the panel draws among its steps.
    # Composed here for the reconciliation's reason: the reads import nothing
    # from the production service, and the refusals do.
    unit = data.get("unit")
    # «КЯ-10»: a person in stealth is «приховано» below the stealth gate.
    data["refusals"] = (
        await scan_refusals.unit_rows(db, unit["serial"], user, scope) if unit else []
    )
    return {"status": "success", "data": data}
