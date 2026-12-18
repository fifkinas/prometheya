"""A unit-label run as numbered labels, each with its own state («ДР-1», P-166).

24.11.2026: five runs, seventeen labels, every one acknowledged by the table's
PC -- and one label on the table. A run was one row with two numbers and an
open transaction around the whole print; nothing said which label was where
when it stopped, and the order item stayed locked until the last label.

From «ДР-1» a unit run is minted first and printed after (P-166 D2):

* `create_units` mints the serials, the units, the run (`state = 'printing'`)
  and one `label_run_items` row per label (`queued`) in one short transaction
  and commits. `claim_printer` refuses a second table on a printer that is
  already printing (D8) under an advisory lock on the printer's code.
* `execute` prints. `unit_labels.queue_unit_labels` keeps its signature; the
  progress comes through `unit_labels.RUN_OBSERVER`, and every label's state
  is committed the moment it changes: `sent` when it is the one in the
  printer's hands, then `printed` (`confirmed_by = 'ack'` until «ДР-3» -- the
  completed write or the agent's ack is all this wave knows), `failed` (the
  transport refused it: no paper for certain), `unconfirmed` (it was in the
  printer when the fault came: maybe paper), or back to `queued` (the run was
  aborted before it was sent). A run ends `done` or `stopped`.
* `stop_run` stops after the label in hand: the queue's own abort refuses the
  labels still waiting, and the one in the printer finishes (D6).
* `continue_run` sends the SAME run's owed labels again -- no second run row.
  An `unconfirmed` label is answered first: «вийшла цілою» makes it printed
  (`confirmed_by = 'person'`), «ні» makes it owed.
* `close_run` decides the rest is not printed: the labels that never reached
  the printer (`queued`, `failed`) become `dropped` and their units are binned
  and deleted by the bin's own delete («П-8», `delete_binned_units`), so the
  order's «made» and the stack on the table agree. A label that may have
  paper (`unconfirmed`) is never erased by the system: its unit stays.
* `recover_after_restart` (D9, at boot): every run still `printing` belonged
  to a process that is gone -- it becomes `stopped` with
  «Сервер перезапустився під час друку», its `sent` label `unconfirmed`.
* `close_undecided` (the nightly job): a run stopped and decided by nobody is
  closed the same way, one line per run in the job's Telegram report.

From «ДР-4» (P-166 D7, «Вийшли не всі»), `reprint_chosen` prints one label or
a range «з № по №» of a run again as a run of its own: `parent_run_id` points
at the run the labels belong to, its items are the chosen labels, and it
prints, stops and continues like any run. Two things differ. A reprint run
mints nothing, so closing it never erases a unit -- the unit belongs to the
parent. And each of its labels writes a `reprint` event the moment it is
counted (`_write_reprints`), never when it is only queued or sent, so a
reprint that printed nothing leaves no trace in a person's scan list.

No tombstone (`erased_labels`) is written for a dropped label: a tombstone
counts in «надруковано» as spent paper, and a dropped label was never paper.

This module must not import `production_service`, which imports it.
"""

from __future__ import annotations

import asyncio
import contextlib
import html
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any, Literal, cast

from fastapi import HTTPException
from sqlalchemy import CursorResult, and_, delete, func, or_, select, update
from sqlalchemy import text as sa_text
from sqlalchemy.ext.asyncio import AsyncSession

from core.errors import ConflictError
from core.logger import logger
from core.permissions import Permission
from core.printer_registry import UNIT_QR_KIND, PrinterRecord, printer_for, printer_for_kind
from core.serials import serial_for_people
from core.timeutils import now_kyiv, start_of_day_kyiv, to_kyiv
from database.config import AsyncSessionLocal
from database.models import (
    BatteryConfig,
    BatteryUnit,
    LabelRun,
    LabelRunItem,
    StageEvent,
    Worker,
    Workplace,
)
from services import unit_labels
from services.print_agent_service import abort_run

# Its own session for a run printed in the background: the request that
# minted it has answered and closed its own. A test swaps this for a session
# on its connection (`tests/conftest.py`), as it does `scan_refusals`'.
open_session = AsyncSessionLocal

# The run's states (`ck_label_runs_state`).
RUN_PRINTING = "printing"
RUN_STOPPED = "stopped"
RUN_DONE = "done"
RUN_CLOSED = "closed"

# The label's states (`ck_label_run_items_state`).
QUEUED = unit_labels.LABEL_NOT_SENT
SENT = unit_labels.LABEL_SENT
PRINTED = unit_labels.LABEL_PRINTED
FAILED = unit_labels.LABEL_FAILED
UNCONFIRMED = unit_labels.LABEL_UNCONFIRMED
DROPPED = "dropped"

# Until «ДР-3» the only proof of a printed label is the completed write.
CONFIRM_ACK = "ack"

# The labels a stopped run still owes the table, and the ones a close drops.
_OWED = (QUEUED, FAILED, UNCONFIRMED)
_NEVER_SENT = (QUEUED, FAILED)

PRINTER_BUSY = "На цьому принтері зараз друкує стіл «{table}»: {done} із {total}"
PRINTER_BUSY_CODE = "printer_busy"
RESTARTED = "Сервер перезапустився під час друку"
STOPPED_AT_TABLE = "Друк зупинено кнопкою «Зупинити друк»"
PRINT_BROKE = "Друк перервався через помилку сервера: {error}"
CLOSED_AT_NIGHT = "Запуск закрито вночі: ніхто не вирішив, друкувати решту чи ні"
RUN_UNDECIDED = (
    "На цьому столі є незавершений запуск друку: надруковано {done} із {total}. "
    "Продовжте його або не друкуйте решту - тоді можна почати новий."
)
RUN_UNDECIDED_CODE = "run_undecided"
RUN_STILL_PRINTING = "Запуск ще друкується - спершу зупиніть його."
RUN_NOT_PRINTING = "Цей запуск уже не друкується."
RUN_IS_CLOSED = "Цей запуск друку вже закрито."
RUN_IS_WHOLE = "У цьому запуску все надруковано - продовжувати чи закривати нічого."
ANSWER_FIRST = "Спершу скажіть, чи вийшла цілою наклейка {number}."
ANSWER_FIRST_CODE = "run_answer_first"

# «ДР-4»: the refusals of «Надрукувати вибрані ще раз».
REPRINT_NOT_IN_RUN = "Наклейки {number} немає в цьому запуску - виберіть номери з його списку."
REPRINT_NOT_IN_RUN_CODE = "reprint_not_in_run"
REPRINT_NOTHING = (
    "Серед вибраних немає наклейки, яку можна надрукувати ще раз: відскановані вже є "
    "на виробах, а ненадіслані друкує сам запуск кнопкою «Продовжити друк»."
)
REPRINT_NOTHING_CODE = "reprint_nothing"
REPRINT_WHILE_PRINTING = (
    "Запуск ще друкується - дочекайтеся кінця або зупиніть його, тоді виберіть, що не вийшло."
)
REPRINT_TABLE_PRINTING = (
    "На цьому столі зараз друкується запуск - дочекайтеся, поки він закінчиться."
)
REPRINT_TABLE_PRINTING_CODE = "table_printing"

# Who binned a dropped label's unit, for the one moment before it is deleted.
_BINNED_BY = "Запуск друку закрито"

# The nightly job's Telegram kind (`core/notification_kinds.py`).
CLOSED_KIND = "label_runs_closed"

# A lock key per printer, so two tables minting for one machine at once
# serialise on the D8 check instead of both finding it free.
_CLAIM_LOCK = "SELECT pg_advisory_xact_lock(hashtext(:key))"


@dataclass
class _Live:
    """A run this process is printing right now."""

    token: str | None = None
    stop: bool = False


# The runs this process is printing, by `label_runs.id`. A run that is
# `printing` in the database and absent here belongs to a process that is
# gone (D9) -- or, between the commit and `spawn`, to the request minting it.
_LIVE: dict[int, _Live] = {}
_TASKS: dict[int, asyncio.Task[None]] = {}


def _printer_label(code: str) -> str:
    try:
        return printer_for(code).label_uk
    except KeyError:
        return code


def printer_code_of(printer: PrinterRecord | None) -> str:
    """The code of the machine a run would print on; None = the plant's own.

    Refused the way `queue_unit_labels` refuses it, before anything is minted.
    """
    if printer is not None:
        return printer.code
    try:
        return printer_for_kind(UNIT_QR_KIND).code
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Такого принтера немає") from exc


# =============================================================================
# Minting the run
# =============================================================================


async def claim_printer(db: AsyncSession, printer_code: str, workplace_id: int) -> None:
    """Refuse a second table on a printer that is printing (P-166 D8).

    Inside the mint's transaction, under an advisory lock on the printer's
    code held to its commit: a second table asking at the same moment waits
    for the first commit and then finds the run. The same table is not
    refused here -- its own screens print in turn, as they always have; a
    table's unfinished run is the opt-in path's question (`open_run_of`).
    """
    await db.execute(sa_text(_CLAIM_LOCK), {"key": f"label_run:{printer_code}"})
    busy = (
        await db.execute(
            select(LabelRun.id, LabelRun.requested, Workplace.label_uk)
            .outerjoin(Workplace, Workplace.id == LabelRun.workplace_id)
            .where(
                LabelRun.state == RUN_PRINTING,
                LabelRun.printer_code == printer_code,
                LabelRun.workplace_id.is_distinct_from(workplace_id),
            )
            .order_by(LabelRun.id)
            .limit(1)
        )
    ).first()
    if busy is None:
        return
    done = (await _counts(db, busy.id))[PRINTED]
    raise ConflictError(
        PRINTER_BUSY.format(table=busy.label_uk or "-", done=done, total=busy.requested),
        code=PRINTER_BUSY_CODE,
    )


async def open_run(
    db: AsyncSession,
    *,
    workplace_id: int,
    printer_code: str,
    serials: list[str],
    actor_id: int | None,
    source: str,
    battery_id: int,
    order_id: int | None,
    created_at: datetime,
) -> LabelRun:
    """The run and its numbered labels, flushed inside the mint's transaction.

    `created_at` is the units' own moment: the station's «last batch» read
    matches a run to the units made at or before it (`station_day`).
    """
    row = LabelRun(
        workplace_id=workplace_id,
        printer_code=printer_code,
        label_kind=UNIT_QR_KIND,
        actor_worker_id=actor_id,
        requested=len(serials),
        printed=None,
        unprinted=None,
        source=source,
        created_at=created_at,
        state=RUN_PRINTING,
        battery_id=battery_id,
        order_id=order_id,
    )
    db.add(row)
    await db.flush()
    db.add_all(
        [
            LabelRunItem(run_id=row.id, position=position, serial=serial, state=QUEUED)
            for position, serial in enumerate(serials, start=1)
        ]
    )
    await db.flush()
    return row


# =============================================================================
# Printing it
# =============================================================================


@dataclass(frozen=True)
class _Reprint:
    """What a reprint run's `reprint` events carry («ДР-4»)."""

    workplace_id: int | None
    worker_id: int | None


async def _reprint_of(db: AsyncSession, run_id: int) -> _Reprint | None:
    """The reprint run's event context, or None for a run that minted its labels.

    The event names the person the run was asked by at the table; a reprint
    asked from the panel names nobody -- a manager's press is not a floor
    person's work, and the run row keeps who pressed.
    """
    row = (
        await db.execute(
            select(
                LabelRun.parent_run_id,
                LabelRun.workplace_id,
                LabelRun.actor_worker_id,
                LabelRun.source,
            ).where(LabelRun.id == run_id)
        )
    ).first()
    if row is None or row.parent_run_id is None:
        return None
    worker = None if row.source == "panel" else row.actor_worker_id
    return _Reprint(workplace_id=row.workplace_id, worker_id=worker)


async def _write_reprints(db: AsyncSession, reprint: _Reprint, serials: list[str]) -> None:
    """One `reprint` event per label of a reprint run that was just counted.

    Called only where a label turns `printed` (and, on the server's own
    printers, which never answer, where its write is all that will ever be
    known) -- the rule `reprint_unit` keeps for a single label. Does not
    commit; the caller's commit carries the event with the label's state.
    """
    if not serials:
        return
    units = (
        await db.execute(
            select(BatteryUnit.id, BatteryUnit.rework_pass).where(BatteryUnit.serial.in_(serials))
        )
    ).all()
    specialization = None
    if reprint.worker_id is not None:
        specialization = await db.scalar(
            select(Worker.specialization).where(Worker.id == reprint.worker_id)
        )
    moment = now_kyiv()
    db.add_all(
        [
            StageEvent(
                unit_id=unit_id,
                stage="reprint",
                pass_no=rework_pass,
                worker_id=reprint.worker_id,
                specialization_code=specialization,
                workplace_id=reprint.workplace_id,
                scanned_at=moment,
                source="station",
            )
            for unit_id, rework_pass in units
        ]
    )


class _Observer:
    """Writes each label's state the moment `queue_unit_labels` reports it."""

    def __init__(self, db: AsyncSession, run_id: int, reprint: _Reprint | None = None) -> None:
        self.db = db
        self.run_id = run_id
        self.reprint = reprint
        self.seen: dict[str, str] = {}

    async def begin(self, token: str) -> None:
        live = _LIVE.setdefault(self.run_id, _Live())
        live.token = token
        if live.stop:
            abort_run(token)

    async def label(self, serial: str, state: str, error: str | None = None) -> None:
        counted_now = state == PRINTED and self.seen.get(serial) != PRINTED
        self.seen[serial] = state
        moment = now_kyiv()
        values: dict[str, Any] = {"state": state}
        if state == SENT:
            values["sent_at"] = moment
        else:
            values["done_at"] = moment
            values["error"] = error
        if state == PRINTED:
            values["confirmed_by"] = CONFIRM_ACK
        await self.db.execute(
            update(LabelRunItem)
            .where(LabelRunItem.run_id == self.run_id, LabelRunItem.serial == serial)
            .values(**values)
            .execution_options(synchronize_session=False)
        )
        if counted_now and self.reprint is not None:
            await _write_reprints(self.db, self.reprint, [serial])
        await self.db.commit()


@dataclass
class Group:
    """One `queue_unit_labels` call: the labels of one article and one day."""

    battery: BatteryConfig
    made_on: date
    serials: list[str] = field(default_factory=list)


async def execute(
    db: AsyncSession,
    run_id: int,
    printer: PrinterRecord | None,
    groups: list[Group],
    *,
    on_refusal: Literal["close", "stop"],
) -> unit_labels.LabelRun:
    """Print the run's queued labels and settle the run. Commits as it goes.

    A refusal before the first label (`HTTPException` from `queue_unit_labels`
    -- no such printer, a card switched off, a PC not answering) left no
    paper: a fresh run is closed (`on_refusal='close'`, its units erased), a
    continued one goes back to `stopped` with the refusal as its cause. Either
    way the refusal is raised again for the caller to answer. Any other error
    stops the run with its label in hand `unconfirmed`, and is raised again.
    """
    live = _LIVE.setdefault(run_id, _Live())
    reprint = await _reprint_of(db, run_id)
    observer = _Observer(db, run_id, reprint)
    marker = unit_labels.RUN_OBSERVER.set(observer)
    printed: list[str] | None = []
    unprinted: list[str] = []
    cause: str | None = None
    detail: str | None = None
    printer_code = printer.code if printer is not None else ""
    printer_label = printer.label_uk if printer is not None else ""
    sent: list[str] = []
    try:
        for group in groups:
            result = await unit_labels.queue_unit_labels(
                db, group.serials, group.battery, group.made_on, printer
            )
            sent.extend(group.serials)
            printer_code, printer_label = result.printer_code, result.printer_label
            if result.printed is None:
                printed = None
            elif printed is not None:
                printed.extend(result.printed)
            unprinted.extend(result.unprinted)
            cause = cause or result.cause or (result.detail if result.unprinted else None)
            detail = detail or result.detail
            if result.unprinted:
                break
    except HTTPException as exc:
        await db.rollback()
        if on_refusal == "close":
            await _close(db, run_id, detail=str(exc.detail))
        else:
            await _back_to_stopped(db, run_id, str(exc.detail))
        raise
    except Exception as exc:
        await db.rollback()
        await _halt(db, run_id, PRINT_BROKE.format(error=str(exc)[:300]))
        raise
    finally:
        unit_labels.RUN_OBSERVER.reset(marker)
        _LIVE.pop(run_id, None)

    # Labels of a later group that never reached the queue are still owed.
    sent_set = set(sent)
    for group in groups:
        unprinted.extend(s for s in group.serials if s not in sent_set)

    await _settle(
        db,
        run_id,
        sent=sent,
        printed=printed,
        unprinted=unprinted,
        seen=observer.seen,
        cause=STOPPED_AT_TABLE if live.stop and unprinted else cause,
        reprint=reprint,
    )
    if unprinted and detail is None:
        total = sum(len(group.serials) for group in groups)
        detail = unit_labels.PARTIAL_RUN.format(
            done=total - len(unprinted), total=total, cause=cause or ""
        )
    return unit_labels.LabelRun(printer_code, printer_label, printed, unprinted, detail, cause)


async def _settle(
    db: AsyncSession,
    run_id: int,
    *,
    sent: list[str],
    printed: list[str] | None,
    unprinted: list[str],
    seen: dict[str, str],
    cause: str | None,
    reprint: _Reprint | None = None,
) -> None:
    """Write what each sent label became, then the run's own state and counts.

    The observer has written most of it already; this is the reconciliation
    from the answer itself, which is all a test double or the server's own
    printers (which are not awaited: `printed is None`) report. A reprint
    run's labels counted here get their `reprint` event here («ДР-4»).
    """
    moment = now_kyiv()
    owed = set(unprinted)
    if printed is None:
        # The server's own USB or network printer: the bytes were queued and
        # nothing will ever say more. `sent` is the truth.
        await db.execute(
            update(LabelRunItem)
            .where(LabelRunItem.run_id == run_id, LabelRunItem.serial.in_(sent))
            .values(state=SENT, sent_at=moment)
            .execution_options(synchronize_session=False)
        )
        if reprint is not None:
            await _write_reprints(db, reprint, [s for s in sent if s not in owed])
    else:
        done = [s for s in printed if seen.get(s) != PRINTED]
        if done:
            await db.execute(
                update(LabelRunItem)
                .where(LabelRunItem.run_id == run_id, LabelRunItem.serial.in_(done))
                .values(state=PRINTED, confirmed_by=CONFIRM_ACK, done_at=moment, error=None)
                .execution_options(synchronize_session=False)
            )
            if reprint is not None:
                await _write_reprints(db, reprint, done)
        sent_set = set(sent)
        by_state: dict[str, list[str]] = {}
        for serial in owed:
            state = seen.get(serial)
            if serial not in sent_set:
                # A later group the run never reached.
                state = QUEUED
            elif state not in (QUEUED, FAILED, UNCONFIRMED):
                state = FAILED
            by_state.setdefault(state, []).append(serial)
        for state, serials in by_state.items():
            await db.execute(
                update(LabelRunItem)
                .where(LabelRunItem.run_id == run_id, LabelRunItem.serial.in_(serials))
                .values(state=state, confirmed_by=None)
                .execution_options(synchronize_session=False)
            )

    counts = await _counts(db, run_id)
    still = await _serials_in(db, run_id, _OWED)
    # «ДР-4»: a label the panel's «Продовжити» left uncertain (not sent in
    # this pass) waits in «Передрукувати» for the person at the table; it
    # does not stop the run a second time. One that became uncertain in this
    # pass was sent in it, and stops the run as before.
    left = set(await _serials_in(db, run_id, (UNCONFIRMED,))) - set(sent)
    still = [serial for serial in still if serial not in left]
    values: dict[str, Any] = {
        "printed": None if printed is None else counts[PRINTED],
        "unprinted": still or None,
        "confirm_mode": None if printed is None else CONFIRM_ACK,
    }
    if still:
        values.update(state=RUN_STOPPED, stop_detail=cause, finished_at=None)
    else:
        values.update(state=RUN_DONE, stop_detail=None, finished_at=moment)
    await db.execute(
        update(LabelRun)
        .where(LabelRun.id == run_id)
        .values(**values)
        .execution_options(synchronize_session=False)
    )
    await db.commit()


async def _back_to_stopped(db: AsyncSession, run_id: int, cause: str) -> None:
    """A continued run refused before its first label: owed as it was."""
    still = await _serials_in(db, run_id, _OWED)
    await db.execute(
        update(LabelRun)
        .where(LabelRun.id == run_id)
        .values(state=RUN_STOPPED, stop_detail=cause, unprinted=still or None)
        .execution_options(synchronize_session=False)
    )
    await db.commit()


async def _halt(db: AsyncSession, run_id: int, cause: str) -> int:
    """Stop a run whose printing is gone: its label in hand becomes `unconfirmed`.

    The restart's path (D9) and an error nobody foresaw. Returns how many
    labels were in hand.
    """
    moment = now_kyiv()
    in_hand = cast(
        "CursorResult[Any]",
        await db.execute(
            update(LabelRunItem)
            .where(LabelRunItem.run_id == run_id, LabelRunItem.state == SENT)
            .values(state=UNCONFIRMED, done_at=moment, error=cause)
            .execution_options(synchronize_session=False)
        ),
    ).rowcount
    still = await _serials_in(db, run_id, _OWED)
    counts = await _counts(db, run_id)
    await db.execute(
        update(LabelRun)
        .where(LabelRun.id == run_id)
        .values(
            state=RUN_STOPPED if still else RUN_DONE,
            stop_detail=cause if still else None,
            unprinted=still or None,
            printed=counts[PRINTED],
            finished_at=None if still else moment,
        )
        .execution_options(synchronize_session=False)
    )
    await db.commit()
    return int(in_hand or 0)


# =============================================================================
# The background run (the opt-in path)
# =============================================================================


def spawn(
    run_id: int,
    printer: PrinterRecord | None,
    groups: list[tuple[int, date, list[str]]],
    *,
    on_refusal: Literal["close", "stop"],
    topics: list[str],
) -> None:
    """Print a committed run in a task of its own; the request answers at once.

    `groups` is (battery id, the day the units were made, serials): the
    battery is read again in the task's own session. The run is registered as
    live before the task starts, so a «Зупинити» pressed in the first
    millisecond is not taken for an orphan.
    """
    _LIVE.setdefault(run_id, _Live())

    async def run() -> None:
        try:
            async with open_session() as session:
                loaded: list[Group] = []
                for battery_id, made_on, serials in groups:
                    battery = await session.get(BatteryConfig, battery_id)
                    if battery is None:
                        await _halt(session, run_id, PRINT_BROKE.format(error=battery_id))
                        return
                    loaded.append(Group(battery, made_on, list(serials)))
                await execute(session, run_id, printer, loaded, on_refusal=on_refusal)
        except HTTPException as exc:
            logger.info("[ДРУК] Запуск %s не почався: %s", run_id, exc.detail)
        except Exception:
            logger.exception("[ДРУК] Запуск %s перервався", run_id)
        finally:
            _LIVE.pop(run_id, None)
            await _signal(topics)

    task = asyncio.create_task(run())
    _TASKS[run_id] = task
    task.add_done_callback(lambda _t: _TASKS.pop(run_id, None))


async def wait(run_id: int) -> None:
    """Until the background print of this run is over -- for tests."""
    task = _TASKS.get(run_id)
    if task is not None:
        with contextlib.suppress(Exception):
            await task


async def _signal(topics: list[str]) -> None:
    from services.ws_manager import manager

    for topic in dict.fromkeys(topics):
        try:
            await manager.notify_topic(topic, "units")
        except Exception as exc:
            logger.warning("[ДРУК] Сигнал %s не надіслано: %s", topic, exc)


# =============================================================================
# Stop, continue, close
# =============================================================================


async def locked_run(db: AsyncSession, run_id: int) -> LabelRun | None:
    return (
        await db.execute(
            select(LabelRun)
            .where(LabelRun.id == run_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()


async def stop_run(db: AsyncSession, run: LabelRun) -> None:
    """Stop after the label in hand (D6). Idempotent on a run already stopped.

    A run this process is printing is aborted through the queue's own run
    token: the labels behind the one in the printer are refused at once and
    come back `queued`; `execute` then settles the run `stopped`. A run that
    is `printing` with no live print behind it is an orphan (a process gone
    before the boot recovery ran) and is stopped here.
    """
    if run.state == RUN_STOPPED:
        return
    if run.state != RUN_PRINTING:
        raise ConflictError(RUN_NOT_PRINTING)
    live = _LIVE.get(run.id)
    if live is not None:
        live.stop = True
        if live.token is not None:
            abort_run(live.token)
        await db.commit()
        return
    await _halt(db, run.id, STOPPED_AT_TABLE)


async def answer_uncertain(db: AsyncSession, run_id: int, came_out: bool | None) -> str | None:
    """Apply the person's answer about the label that may have paper.

    Returns the serial still uncertain (no answer given), or None.
    """
    uncertain = await _serials_in(db, run_id, (UNCONFIRMED,))
    if not uncertain:
        return None
    if came_out is None:
        return uncertain[0]
    moment = now_kyiv()
    await db.execute(
        update(LabelRunItem)
        .where(LabelRunItem.run_id == run_id, LabelRunItem.state == UNCONFIRMED)
        .values(
            state=PRINTED if came_out else FAILED,
            confirmed_by="person" if came_out else None,
            done_at=moment,
        )
        .execution_options(synchronize_session=False)
    )
    if came_out:
        reprint = await _reprint_of(db, run_id)
        if reprint is not None:
            await _write_reprints(db, reprint, uncertain)
    return None


async def settle_uncertain_by_reprint(db: AsyncSession, serial: str) -> None:
    """A label nobody had said came out was just reprinted at a table («ДР-4»).

    The person there pressed «Передрукувати» and the new label was counted:
    the number is on paper now, so the question «did it come out?» is moot.
    Every `unconfirmed` row of that serial becomes `printed` by the person,
    its run's stored count follows, and the serial leaves the run's owed list.
    The reprint's own `reprint` event is the caller's (`reprint_unit`); no
    second one is written here. Does not commit.
    """
    run_ids = list(
        (
            await db.execute(
                update(LabelRunItem)
                .where(LabelRunItem.serial == serial, LabelRunItem.state == UNCONFIRMED)
                .values(state=PRINTED, confirmed_by="person", done_at=now_kyiv(), error=None)
                .returning(LabelRunItem.run_id)
                .execution_options(synchronize_session=False)
            )
        ).scalars()
    )
    for run_id in run_ids:
        row = (
            await db.execute(
                select(LabelRun.printed, LabelRun.unprinted).where(LabelRun.id == run_id)
            )
        ).one()
        still = [s for s in (row.unprinted or []) if s != serial]
        await db.execute(
            update(LabelRun)
            .where(LabelRun.id == run_id)
            .values(
                printed=None if row.printed is None else row.printed + 1,
                unprinted=still or None,
            )
            .execution_options(synchronize_session=False)
        )


async def prepare_continue(
    db: AsyncSession,
    run: LabelRun,
    *,
    came_out: bool | None,
    uncertain_is_owed: bool,
    leave_uncertain: bool = False,
) -> list[Group]:
    """Turn a stopped run back to `printing` and hand back what to send again.

    `uncertain_is_owed` is the old screen's «Надрукувати решту», which never
    asked about the label in hand: it reprints it, as it always did. The new
    card asks first (`ANSWER_FIRST`). A label whose unit was erased or binned
    since is dropped rather than printed; a label scanned at a later step
    provably exists and is counted printed by that scan.

    `leave_uncertain` is the panel's «Продовжити» («ДР-4»): the office cannot
    see the paper, so it never answers for it. It prints the labels that
    never reached the printer and leaves the uncertain one `unconfirmed` --
    it stays in the table's «Передрукувати», marked, for the person who can
    look to reprint with one press. Nothing owed but that label: the run is
    whole.
    """
    if run.state == RUN_PRINTING:
        raise ConflictError(RUN_STILL_PRINTING)
    if run.state == RUN_CLOSED:
        raise ConflictError(RUN_IS_CLOSED)
    pending = None if leave_uncertain else await answer_uncertain(db, run.id, came_out)
    if pending is not None and not uncertain_is_owed:
        raise ConflictError(
            ANSWER_FIRST.format(number=serial_for_people(pending)), code=ANSWER_FIRST_CODE
        )
    owed = await _serials_in(db, run.id, _OWED if uncertain_is_owed else _NEVER_SENT)
    units = {
        unit.serial: unit
        for unit in (
            await db.execute(select(BatteryUnit).where(BatteryUnit.serial.in_(owed)))
        ).scalars()
    }
    gone = [s for s in owed if s not in units or units[s].current_stage == "discarded"]
    scanned = [
        s for s in owed if s in units and units[s].current_stage not in ("printed", "discarded")
    ]
    moment = now_kyiv()
    if gone:
        await _set(db, run.id, gone, state=DROPPED, done_at=moment)
    if scanned:
        await _set(db, run.id, scanned, state=PRINTED, confirmed_by="scan", done_at=moment)
    again = [s for s in owed if s not in gone and s not in scanned]
    if not again:
        # The answer or the bin settled the last owed label: the run is whole
        # (or, with only an unanswered label left, stays stopped for it).
        if pending is None:
            await _finish_quietly(db, run.id)
        else:
            await db.commit()
        return []

    await claim_printer(db, run.printer_code, run.workplace_id or 0)
    await _set(db, run.id, again, state=QUEUED, error=None, sent_at=None, done_at=None)
    run.state = RUN_PRINTING
    run.stop_detail = None
    groups: dict[tuple[int, date], Group] = {}
    for serial in again:
        unit = units[serial]
        made_on = to_kyiv(unit.created_at).date()
        key = (unit.battery_id, made_on)
        if key not in groups:
            battery = await db.get(BatteryConfig, unit.battery_id)
            assert battery is not None  # noqa: S101 -- battery_id is RESTRICT, NOT NULL
            groups[key] = Group(battery, made_on)
        groups[key].serials.append(serial)
    await db.commit()
    return list(groups.values())


async def _finish_quietly(db: AsyncSession, run_id: int) -> None:
    """Nothing is owed any more: the run is whole."""
    counts = await _counts(db, run_id)
    await db.execute(
        update(LabelRun)
        .where(LabelRun.id == run_id)
        .values(
            state=RUN_DONE,
            stop_detail=None,
            unprinted=None,
            printed=counts[PRINTED],
            finished_at=now_kyiv(),
        )
        .execution_options(synchronize_session=False)
    )
    await db.commit()


async def close_run(db: AsyncSession, run: LabelRun, *, came_out: bool | None) -> dict[str, int]:
    """«Не друкувати решту» (D6): the person's answer first, then the close."""
    if run.state == RUN_PRINTING:
        raise ConflictError(RUN_STILL_PRINTING)
    if run.state == RUN_CLOSED:
        raise ConflictError(RUN_IS_CLOSED)
    if run.state == RUN_DONE:
        raise ConflictError(RUN_IS_WHOLE)
    await answer_uncertain(db, run.id, came_out)
    return await _close(db, run.id, detail=run.stop_detail)


async def _close(db: AsyncSession, run_id: int, *, detail: str | None) -> dict[str, int]:
    """Close a run: what never reached the printer is dropped and its unit erased.

    Units still `printed` (paper nobody has scanned) are binned and deleted by
    the bin's own delete; a unit already scanned somewhere has its label, so
    its item is counted printed by that scan. An `unconfirmed` label keeps its
    unit -- the system never erases a label that may exist. A reprint run
    («ДР-4») minted nothing: its labels' units belong to the parent run and
    stay, whatever the reprint did. Commits.
    """
    moment = now_kyiv()
    never = await _serials_in(db, run_id, _NEVER_SENT)
    if await db.scalar(select(LabelRun.parent_run_id).where(LabelRun.id == run_id)) is not None:
        return await _close_reprint(db, run_id, never, detail=detail, moment=moment)
    units = list(
        (
            await db.execute(
                select(BatteryUnit)
                .where(BatteryUnit.serial.in_(never))
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        )
        .scalars()
        .all()
    )
    scanned = [u.serial for u in units if u.current_stage not in ("printed", "discarded")]
    erasable = [u for u in units if u.current_stage in ("printed", "discarded")]
    for unit in erasable:
        unit.current_stage = "discarded"
        unit.discarded_at = unit.discarded_at or moment
        unit.discarded_by_name = unit.discarded_by_name or _BINNED_BY
    await db.flush()
    erased = await delete_binned_units(db, [u.id for u in erasable])
    if scanned:
        await _set(db, run_id, scanned, state=PRINTED, confirmed_by="scan", done_at=moment)
    dropped = [s for s in never if s not in scanned]
    if dropped:
        await _set(db, run_id, dropped, state=DROPPED, done_at=moment)
    counts = await _counts(db, run_id)
    await db.execute(
        update(LabelRun)
        .where(LabelRun.id == run_id)
        .values(
            state=RUN_CLOSED,
            stop_detail=detail,
            unprinted=None,
            printed=counts[PRINTED],
            finished_at=moment,
        )
        .execution_options(synchronize_session=False)
    )
    await db.commit()
    return {"dropped": len(dropped), "erased": erased, "uncertain": counts[UNCONFIRMED]}


async def _close_reprint(
    db: AsyncSession, run_id: int, never: list[str], *, detail: str | None, moment: datetime
) -> dict[str, int]:
    """Close a reprint run: what it never sent is dropped from IT, no unit is touched."""
    if never:
        await _set(db, run_id, never, state=DROPPED, done_at=moment)
    counts = await _counts(db, run_id)
    await db.execute(
        update(LabelRun)
        .where(LabelRun.id == run_id)
        .values(
            state=RUN_CLOSED,
            stop_detail=detail,
            unprinted=None,
            printed=counts[PRINTED],
            finished_at=moment,
        )
        .execution_options(synchronize_session=False)
    )
    await db.commit()
    return {"dropped": len(never), "erased": 0, "uncertain": counts[UNCONFIRMED]}


async def close_if_nothing_printed(db: AsyncSession, run_id: int, detail: str | None) -> bool:
    """The old call's zero-print end: close the run unless a label may have paper.

    Before «ДР-1» a run with not one label out was rolled back whole, and the
    screens built then answer it with «Номери не створено». That stays true
    only when no label is `unconfirmed`; with one, the run stays `stopped`
    for the table (or the night) to decide, and False is returned.
    """
    if await _serials_in(db, run_id, (UNCONFIRMED,)):
        return False
    await _close(db, run_id, detail=detail)
    return True


async def delete_binned_units(db: AsyncSession, ids: list[int]) -> int:
    """The bin's own delete («П-8»): the units' `reprint` events, then the units.

    Only a unit still `discarded` goes: the condition is re-read by the DELETE
    itself, so a unit scanned or restored a moment ago stays. Shared by
    `production_service.erase_labels` and the close of a run.
    """
    if not ids:
        return 0
    await db.execute(
        delete(StageEvent)
        .where(StageEvent.unit_id.in_(ids), StageEvent.stage == "reprint")
        .execution_options(synchronize_session=False)
    )
    gone = await db.execute(
        delete(BatteryUnit)
        .where(BatteryUnit.id.in_(ids), BatteryUnit.current_stage == "discarded")
        .execution_options(synchronize_session=False)
    )
    # A DELETE always comes back as a CursorResult; the base `Result` the
    # session is declared to return is the one that has no rowcount.
    return int(cast("CursorResult[Any]", gone).rowcount)


# =============================================================================
# «Вийшли не всі»: the reprint of the chosen («ДР-4», P-166 D7)
# =============================================================================


async def _label_fates(
    db: AsyncSession, run: LabelRun, items: list[LabelRunItem]
) -> dict[str, dict[str, Any]]:
    """What became of each label after its run, and whether it can be picked again.

    `scanned_at` -- the unit has left `printed` (its first scan at work): the
    label provably exists and is not offered. `reprinted` -- a reprint run of
    this run counted it. `pickable` -- the label is paper the system believes
    in, or may be: `printed`; `sent` once the run is over (the server's own
    printers never say more); `unconfirmed` once nobody will ask about it any
    more (a closed or done run -- a stopped run asks its own question). Never
    a label still owed (`queued`, `failed`: «Продовжити друк» prints it), a
    dropped one, or one whose unit was binned or erased.
    """
    serials = [item.serial for item in items]
    units = {
        serial: (int(unit_id), str(stage))
        for unit_id, serial, stage in (
            await db.execute(
                select(BatteryUnit.id, BatteryUnit.serial, BatteryUnit.current_stage).where(
                    BatteryUnit.serial.in_(serials)
                )
            )
        ).all()
    }
    moved = [unit_id for unit_id, stage in units.values() if stage not in ("printed", "discarded")]
    first_scan: dict[int, datetime] = {}
    if moved:
        first_scan = {
            int(unit_id): at
            for unit_id, at in (
                await db.execute(
                    select(StageEvent.unit_id, func.min(StageEvent.scanned_at))
                    .where(StageEvent.unit_id.in_(moved), StageEvent.stage != "reprint")
                    .group_by(StageEvent.unit_id)
                )
            ).all()
        }
    reprinted = set(
        (
            await db.execute(
                select(LabelRunItem.serial)
                .join(LabelRun, LabelRun.id == LabelRunItem.run_id)
                .where(
                    LabelRun.parent_run_id == run.id,
                    or_(
                        LabelRunItem.state == PRINTED,
                        and_(LabelRunItem.state == SENT, LabelRun.state != RUN_PRINTING),
                    ),
                )
            )
        ).scalars()
    )
    over = run.state in (RUN_DONE, RUN_CLOSED)
    fates: dict[str, dict[str, Any]] = {}
    for item in items:
        unit = units.get(item.serial)
        stage = unit[1] if unit is not None else None
        scanned = unit is not None and stage not in ("printed", "discarded")
        paper = (
            item.state == PRINTED
            or (item.state == SENT and run.state != RUN_PRINTING)
            or (item.state == UNCONFIRMED and over)
        )
        at = first_scan.get(unit[0]) if scanned and unit is not None else None
        fates[item.serial] = {
            "pickable": paper and stage == "printed",
            "scanned_at": at.isoformat() if at is not None else None,
            "scanned": scanned,
            "reprinted": item.serial in reprinted,
        }
    return fates


async def reprint_chosen(
    db: AsyncSession,
    parent: LabelRun,
    *,
    first: str,
    last: str,
    workplace_id: int,
    printer_code: str,
    actor_id: int | None,
    source: str,
) -> tuple[LabelRun, list[Group]]:
    """«Надрукувати вибрані ще раз»: a run of its own for the chosen labels (D7).

    `first` and `last` are two labels of `parent`; every label between them
    (both included) that can be picked (`_label_fates`) is printed again, in
    the parent's order -- one label when they are the same. A number outside
    this run is refused: a range is a range of ONE run. The run is flushed
    with `parent_run_id` and its items; the caller commits and prints it.
    Under the parent's row lock (`locked_run`).
    """
    if parent.state == RUN_PRINTING:
        raise ConflictError(REPRINT_WHILE_PRINTING)
    items = list(
        (
            await db.execute(
                select(LabelRunItem)
                .where(LabelRunItem.run_id == parent.id)
                .order_by(LabelRunItem.position)
            )
        ).scalars()
    )
    positions = {item.serial: item.position for item in items}
    for serial in (first, last):
        if serial not in positions:
            raise ConflictError(
                REPRINT_NOT_IN_RUN.format(number=serial_for_people(serial)),
                code=REPRINT_NOT_IN_RUN_CODE,
            )
    low, high = sorted((positions[first], positions[last]))
    fates = await _label_fates(db, parent, items)
    chosen = [
        item.serial
        for item in items
        if low <= item.position <= high and fates[item.serial]["pickable"]
    ]
    if not chosen:
        raise ConflictError(REPRINT_NOTHING, code=REPRINT_NOTHING_CODE)

    # A table prints one run at a time; the parent may stay stopped beside
    # its reprint (its owed labels are still «Продовжити друк»'s), anything
    # else open at the table is decided first.
    printing = (
        await db.execute(
            select(LabelRun.id).where(
                LabelRun.workplace_id == workplace_id, LabelRun.state == RUN_PRINTING
            )
        )
    ).first()
    if printing is not None:
        raise ConflictError(REPRINT_TABLE_PRINTING, code=REPRINT_TABLE_PRINTING_CODE)
    undecided = await open_run_of(db, workplace_id)
    if undecided is not None and undecided.id != parent.id:
        done = (await _counts(db, undecided.id))[PRINTED]
        raise ConflictError(
            RUN_UNDECIDED.format(done=done, total=undecided.requested), code=RUN_UNDECIDED_CODE
        )
    await claim_printer(db, printer_code, workplace_id)

    units = {
        unit.serial: unit
        for unit in (
            await db.execute(select(BatteryUnit).where(BatteryUnit.serial.in_(chosen)))
        ).scalars()
    }
    groups: dict[tuple[int, date], Group] = {}
    for serial in chosen:
        unit = units[serial]
        made_on = to_kyiv(unit.created_at).date()
        key = (unit.battery_id, made_on)
        if key not in groups:
            battery = await db.get(BatteryConfig, unit.battery_id)
            assert battery is not None  # noqa: S101 -- battery_id is RESTRICT, NOT NULL
            groups[key] = Group(battery, made_on)
        groups[key].serials.append(serial)

    first_unit = units[chosen[0]]
    row = await open_run(
        db,
        workplace_id=workplace_id,
        printer_code=printer_code,
        serials=chosen,
        actor_id=actor_id,
        source=source,
        battery_id=parent.battery_id or first_unit.battery_id,
        order_id=parent.order_id,
        created_at=now_kyiv(),
    )
    row.parent_run_id = parent.id
    await db.flush()
    return row, list(groups.values())


# =============================================================================
# Reads
# =============================================================================


async def _counts(db: AsyncSession, run_id: int) -> Counter[str]:
    rows = await db.execute(
        select(LabelRunItem.state, func.count())
        .where(LabelRunItem.run_id == run_id)
        .group_by(LabelRunItem.state)
    )
    return Counter({str(state): int(n) for state, n in rows.tuples()})


async def _serials_in(db: AsyncSession, run_id: int, states: tuple[str, ...]) -> list[str]:
    return list(
        (
            await db.execute(
                select(LabelRunItem.serial)
                .where(LabelRunItem.run_id == run_id, LabelRunItem.state.in_(states))
                .order_by(LabelRunItem.position)
            )
        ).scalars()
    )


async def _set(db: AsyncSession, run_id: int, serials: list[str], **values: Any) -> None:
    await db.execute(
        update(LabelRunItem)
        .where(LabelRunItem.run_id == run_id, LabelRunItem.serial.in_(serials))
        .values(**values)
        .execution_options(synchronize_session=False)
    )


async def has_items(db: AsyncSession, run_id: int) -> bool:
    """A run minted since «ДР-1» -- the ones before carry only two numbers."""
    return (
        await db.scalar(select(LabelRunItem.position).where(LabelRunItem.run_id == run_id).limit(1))
    ) is not None


async def run_view(db: AsyncSession, run: LabelRun) -> dict[str, Any]:
    """The run as the station's card draws it (D3): counts, the label in hand, the list."""
    items = list(
        (
            await db.execute(
                select(LabelRunItem)
                .where(LabelRunItem.run_id == run.id)
                .order_by(LabelRunItem.position)
            )
        ).scalars()
    )
    counts = Counter(item.state for item in items)
    in_hand = next((item.serial for item in items if item.state == SENT), None)
    uncertain = next((item.serial for item in items if item.state == UNCONFIRMED), None)
    table = (
        (
            await db.execute(
                select(Workplace.code, Workplace.label_uk).where(Workplace.id == run.workplace_id)
            )
        ).first()
        if run.workplace_id is not None
        else None
    )
    # «ДР-2»: the card names the article without a second read, on a reload too.
    battery_name = (
        await db.scalar(select(BatteryConfig.name).where(BatteryConfig.id == run.battery_id))
        if run.battery_id is not None
        else None
    )
    # «ДР-4»: once a run is over, each label says what became of it and
    # whether «Вийшли не всі» may pick it. Not while it prints: the card asks
    # every second then, and nobody picks from a run in progress.
    fates = await _label_fates(db, run, items) if run.state != RUN_PRINTING else {}
    return {
        "run_id": run.id,
        "state": run.state,
        "parent_run_id": run.parent_run_id,
        "workplace_code": table.code if table is not None else None,
        "workplace_label": table.label_uk if table is not None else None,
        "printer_code": run.printer_code,
        "printer_label": _printer_label(run.printer_code),
        "battery_id": run.battery_id,
        "battery_name": battery_name,
        "order_id": run.order_id,
        "requested": run.requested,
        "printed": counts[PRINTED],
        "left": counts[QUEUED] + counts[SENT],
        "owed": counts[QUEUED] + counts[FAILED],
        "in_hand": in_hand,
        "uncertain": uncertain,
        "dropped": counts[DROPPED],
        "stop_detail": run.stop_detail,
        "confirm_mode": run.confirm_mode,
        "created_at": run.created_at.isoformat() if run.created_at else None,
        "finished_at": run.finished_at.isoformat() if run.finished_at else None,
        "labels": [
            {
                "position": item.position,
                "serial": item.serial,
                "state": item.state,
                "confirmed_by": item.confirmed_by,
                **fates.get(item.serial, {}),
            }
            for item in items
        ],
    }


# How many runs «Запуски друку» lists: a day of the hall is tens, never more.
DAY_RUNS_LIMIT = 200


async def runs_of_day(db: AsyncSession, day: date) -> list[dict[str, Any]]:
    """«Запуски друку» on the panel («ДР-2», P-166): the day's unit runs, a state each.

    The day's runs and, whatever day they began, the runs still open -- a
    stopped run stands first until somebody decides it (the night closes the
    rest). Only numbered runs (`state` set): a run written before «ДР-1» has
    no labels to open. The labels themselves are the opened run's read
    (`run_view`); here each run carries its counts only.
    """
    start = start_of_day_kyiv(day)
    end = start_of_day_kyiv(day + timedelta(days=1))
    rows = (
        await db.execute(
            select(LabelRun, Workplace.code, Workplace.label_uk, BatteryConfig.name)
            .outerjoin(Workplace, Workplace.id == LabelRun.workplace_id)
            .outerjoin(BatteryConfig, BatteryConfig.id == LabelRun.battery_id)
            .where(
                LabelRun.state.isnot(None),
                or_(
                    and_(LabelRun.created_at >= start, LabelRun.created_at < end),
                    LabelRun.state.in_((RUN_PRINTING, RUN_STOPPED)),
                ),
            )
            .order_by((LabelRun.state == RUN_STOPPED).desc(), LabelRun.id.desc())
            .limit(DAY_RUNS_LIMIT)
        )
    ).all()
    ids = [row[0].id for row in rows]
    counts: dict[int, Counter[str]] = {run_id: Counter() for run_id in ids}
    if ids:
        for run_id, state, n in (
            await db.execute(
                select(LabelRunItem.run_id, LabelRunItem.state, func.count())
                .where(LabelRunItem.run_id.in_(ids))
                .group_by(LabelRunItem.run_id, LabelRunItem.state)
            )
        ).tuples():
            counts[int(run_id)][str(state)] = int(n)
    out: list[dict[str, Any]] = []
    for run, code, label, battery_name in rows:
        tally = counts[run.id]
        out.append(
            {
                "run_id": run.id,
                "state": run.state,
                "created_at": run.created_at.isoformat() if run.created_at else None,
                "workplace_code": code,
                "workplace_label": label,
                "printer_label": _printer_label(run.printer_code),
                "battery_id": run.battery_id,
                "battery_name": battery_name,
                "order_id": run.order_id,
                "requested": run.requested,
                "printed": tally[PRINTED],
                "sent": tally[SENT],
                "uncertain": tally[UNCONFIRMED],
                "owed": tally[QUEUED] + tally[FAILED],
                "dropped": tally[DROPPED],
                "confirm_mode": run.confirm_mode,
                "parent_run_id": run.parent_run_id,
            }
        )
    return out


async def open_run_of(db: AsyncSession, workplace_id: int) -> LabelRun | None:
    """The table's unfinished run (`printing` or `stopped`), the newest one."""
    return (
        await db.execute(
            select(LabelRun)
            .where(
                LabelRun.workplace_id == workplace_id,
                LabelRun.state.in_((RUN_PRINTING, RUN_STOPPED)),
            )
            .order_by(LabelRun.id.desc())
            .limit(1)
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()


async def refuse_if_undecided(db: AsyncSession, workplace_id: int) -> None:
    """A table with an unfinished run decides it before it starts another (D6)."""
    run = await open_run_of(db, workplace_id)
    if run is None:
        return
    done = (await _counts(db, run.id))[PRINTED]
    raise ConflictError(
        RUN_UNDECIDED.format(done=done, total=run.requested), code=RUN_UNDECIDED_CODE
    )


# =============================================================================
# The restart (D9) and the night
# =============================================================================


async def recover_after_restart(db: AsyncSession | None = None) -> int:
    """At boot: every run still `printing` is `stopped`, its label in hand `unconfirmed`.

    The print jobs lived in this process's memory and died with it; the run's
    rows are all that is left, and the card at the table does the rest.
    """
    if db is None:
        async with open_session() as session:
            return await recover_after_restart(session)
    ids = [
        run_id
        for run_id in (
            await db.execute(select(LabelRun.id).where(LabelRun.state == RUN_PRINTING))
        ).scalars()
        if run_id not in _LIVE
    ]
    for run_id in ids:
        await _halt(db, run_id, RESTARTED)
    return len(ids)


async def close_undecided(db: AsyncSession | None = None) -> int:
    """The nightly close of every stopped run nobody decided (D6). Re-raises.

    Closed the way «Не друкувати решту» closes it: the labels that never
    reached the printer are dropped and their units erased; a label that may
    have paper keeps its unit. One line per run in one Telegram message to
    whoever runs production.
    """
    if db is None:
        async with open_session() as session:
            return await close_undecided(session)
    runs = list(
        (
            await db.execute(
                select(LabelRun, Workplace.label_uk)
                .outerjoin(Workplace, Workplace.id == LabelRun.workplace_id)
                .where(LabelRun.state == RUN_STOPPED)
                .order_by(LabelRun.id)
            )
        ).tuples()
    )
    lines: list[str] = []
    for run, table in runs:
        run_id, requested, made_at = run.id, run.requested, run.created_at
        locked = await locked_run(db, run_id)
        if locked is None or locked.state != RUN_STOPPED:
            await db.commit()
            continue
        outcome = await _close(db, run_id, detail=CLOSED_AT_NIGHT)
        printed = (await _counts(db, run_id))[PRINTED]
        line = (
            f"• Стіл «{html.escape(table or '-')}», запуск від "
            f"{to_kyiv(made_at):%d.%m %H:%M}: надруковано {printed} із {requested}; "
            f"не надруковано й стерто {outcome['dropped']}"
        )
        if outcome["uncertain"]:
            line += f"; невідомо, чи вийшли: {outcome['uncertain']} (номери залишено)"
        lines.append(line)
    if lines:
        logger.info("[ДРУК] Уночі закрито зупинених запусків: %s", len(lines))
        await _report(db, lines)
    return len(lines)


async def _report(db: AsyncSession, lines: list[str]) -> None:
    from services.notification_prefs import filter_chats
    from services.role_service import workers_with_permission
    from services.telegram_service import notify_chats

    audience = await workers_with_permission(db, Permission.MANAGE_PRODUCTION)
    chats = await filter_chats(db, CLOSED_KIND, audience)
    if not chats:
        return
    text = "<b>Уночі закрито зупинені запуски друку наклейок</b>\n\n" + "\n".join(lines)
    await notify_chats(chats, text)
