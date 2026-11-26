"""Queueing the label every assembled battery carries («З-2», 11.09.2026).

The assembly station mints serials and this puts one `unit_qr` job per serial
on the ordinary print queue. Nothing about routing is new: `label_kind_for_job`
reads `unit_qr` off the job and `printer_for_job` sends it to the machine the
caller names — the table's own printer since «М-1», and the one
«Принтери та формати» assigns the kind to when a table has none of its own.

The labels are rendered here, at submit time, for the reason the big labels
are: the drain task has no session and no battery card, only a device. The
layout is read off the card the kind resolves to NOW, so a 58x40 roll gets the
full label and a 65x20 one the compact one, without anybody choosing.

A reprint is this same call with the one serial it repeats. It never mints.

One job per serial is the lanes' contract, and the envelope's trailing
near-empty label used to ride every one of them -- so a run of five came off
the station roll as five labels and five blanks (measured on the plant,
19.09.2026). The remedy was not «one job of N»: `build_unit_qr_job` now asks
`ezpl_items` for no trailer at all, which leaves the contract here alone and
the four older label kinds byte-identical («М-15», docs/printing.md).

**Two kinds of run, since «М-1» (17.09.2026).** A printer on this server's own
USB is written to and that is all anybody ever knew: `send_to_hardware` returns
when the bytes are in the device node, and whether paper moved was never a
question this code could answer. A station printer is on the PC beside the
table, and that PC says «printed» or «failed» for each label — so a run on one
is awaited, and «надруковано» stops meaning «відправлено». That is the whole
reason the agent exists, and it is why `LabelRun.printed` is None for the first
kind and a list of serials for the second: a number nobody measured is not
written down as if somebody had.

A run has three bounds so it always ends inside nginx's 300-second proxy
window: the 200-label cap the route enforces, fail-fast (the first refusal
aborts the run, so the labels still queued behind it do not each pay their own
fifteen seconds), and a wall-clock budget. What was printed is committed; what
was not is handed back to the person with one button that prints the rest.
"""

from __future__ import annotations

import asyncio
import contextlib
import secrets
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import date
from typing import Protocol

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from core.logger import logger
from core.printer_registry import UNIT_QR_KIND, PrinterRecord, printer_for_kind
from core.serials import serial_for_people
from database.models import BatteryConfig
from services import printer_service
from services.label_render import TitleSetting
from services.print_agent_service import (
    abort_run,
    agent_and_state,
    forget_run,
    not_ready_detail,
)

# Re-exported, not re-typed: the code lives in `core.printer_registry`, which
# the read half imports too. Callers keep saying `unit_labels.UNIT_QR_KIND`.

# Four minutes for the whole run, whatever it is made of. nginx gives the
# request 300 s (`proxy_read_timeout`), and a run that hits the ceiling has to
# answer the person before the proxy does — a browser that times out leaves
# nobody knowing which labels came out, which is the one outcome this design
# exists to prevent. 200 labels at a healthy Godex is well under a minute; the
# budget only ever bites a machine that has already gone wrong.
RUN_BUDGET_SECONDS = 240.0

PARTIAL_RUN = (
    "Надруковано {done} із {total}. {cause} Натисніть «Надрукувати решту», коли принтер відповість."
)
# «З-12»: the label is named the way it is printed on the roll, «№ 2808».
CAUSE_STOPPED = "Принтер перестав відповідати після етикетки {number}."
CAUSE_STOPPED_FIRST = "Принтер перестав відповідати до першої етикетки."
CAUSE_STALLED = "Принтер не приймає дані: перевірте папір, кришку головки і паузу на принтері."
CAUSE_TOO_LONG = "Друк тривав довше за чотири хвилини."

# The agent's own sentence for a head that stopped taking bytes. Matched on the
# text because that is what crosses the wire: the agent reports a string, and
# `dispatch` has already turned it into the sentence below. Recognising it here
# keeps the run's summary line naming the same repair as the per-label error.
_STALLED_MARK = "не приймає дані"

# «ДР-1»: the refusals that prove no byte of the label left the server -- a run
# already aborted (`dispatch`'s own sentence), no PC, no printer on the PC, a
# card switched off in the panel. Every other failure may have left paper in
# the printer and is `unconfirmed`, never `failed`.
_NOT_SENT_MARK = "решту запуску скасовано"
_NO_PAPER_MARKS = (
    "не підключено до ПК",
    "вимкнений у налаштуваннях",
    "завелике",
    "ПК столу не",
)

# What one label became, in the words of `label_run_items.state`.
LABEL_SENT = "sent"
LABEL_PRINTED = "printed"
LABEL_FAILED = "failed"
LABEL_UNCONFIRMED = "unconfirmed"
LABEL_NOT_SENT = "queued"


class RunObserver(Protocol):
    """Who hears about each label of an awaited run as it happens («ДР-1»).

    `begin` hands over the queue's own run token, so a stop pressed at the
    table can abort the labels still waiting behind the one in hand. `label`
    is called once with `sent` as a label becomes the one in hand and once
    with what it became. Set through `RUN_OBSERVER` rather than a parameter:
    `queue_unit_labels` keeps the signature every caller and test double has.
    """

    async def begin(self, token: str) -> None: ...

    async def label(self, serial: str, state: str, error: str | None = None) -> None: ...


RUN_OBSERVER: ContextVar[RunObserver | None] = ContextVar("unit_label_run_observer", default=None)


def failure_state(exc: BaseException) -> str:
    """What a label that raised became: never sent, surely no paper, or maybe paper."""
    text = str(exc)
    if _NOT_SENT_MARK in text:
        return LABEL_NOT_SENT
    if any(mark in text for mark in _NO_PAPER_MARKS):
        return LABEL_FAILED
    return LABEL_UNCONFIRMED


@dataclass(frozen=True)
class LabelRun:
    """What one run of unit labels actually did.

    `printed` is None for a printer on this server's own USB: nothing acks
    there. For a station printer it lists the serials the PC beside the table
    confirmed, and `unprinted` the rest — which is what «Надрукувати решту»
    reprints and what `label_runs.unprinted` keeps until it does.
    """

    printer_code: str
    printer_label: str
    printed: list[str] | None
    unprinted: list[str]
    detail: str | None
    # «ДР-1»: the stop's cause alone, without the «Надрукувати решту» advice
    # `detail` carries for the screens built before the run card.
    cause: str | None = None


async def _refuse_unless_ready(db: AsyncSession, printer: PrinterRecord) -> None:
    """Ask whether this machine can print at all, before a serial is minted.

    Asked here rather than left to the drain task because a station PC is not
    listening on any websocket: a job that fails in the queue fails where
    nobody at the assembly table can see it.
    """
    if printer.transport == printer_service.TRANSPORT_AGENT:
        agent, probe_state = await agent_and_state(db, printer)
        refusal = not_ready_detail(printer.label_uk, agent, probe_state["state"])
        if refusal is not None:
            # «ПГ-1», P-168 D3: the person at the table reads the refusal, and
            # the floor hears of it; never raises.
            from services.table_printer_alert import after_refusal

            await after_refusal(printer)
            raise HTTPException(status_code=503, detail=refusal)
        return

    if printer.transport == printer_service.TRANSPORT_TCP:
        # «Т-3»: asked over the wire before a serial is minted, for the reason
        # above -- the queue's own failure would land where nobody at the table
        # reads it. A printer that answers nothing, or answers «cover open», is
        # named now.
        try:
            condition = await printer_service.query_condition_network(
                printer.address or "", printer_service.CONDITION_PREWRITE_DEADLINE_SECONDS
            )
        except printer_service.PrinterUnreachableError as exc:
            raise HTTPException(
                status_code=503,
                detail=printer_service.unreachable_sentence(printer.label_uk, printer.address),
            ) from exc
        printer_service.remember_condition(printer.code, condition)
        if printer_service.refuses(condition):
            raise HTTPException(
                status_code=503,
                detail=printer_service.condition_sentence(
                    condition, printer.label_uk, transport=printer_service.TRANSPORT_TCP
                ),
            )
        return

    probe = await asyncio.to_thread(
        printer_service.probe_printer, printer.usb_serial, printer.device_fallback
    )
    if probe["state"] == printer_service.PROBE_MOCK and not printer_service.emulation_allowed():
        # «С-2»: refused before a serial is minted, like every other state that
        # would leave the run with nothing on paper.
        raise HTTPException(
            status_code=503, detail=printer_service.MOCK_REFUSAL.format(label=printer.label_uk)
        )
    if probe["state"] == printer_service.PROBE_MISSING:
        raise HTTPException(
            status_code=503,
            detail=f"Пристрій {probe['device']} не існує на сервері. "
            f"Перевірте правило udev для серійного номера {printer.usb_serial}.",
        )


async def _await_run(
    serials: list[str], futures: list[asyncio.Future], run_id: str
) -> tuple[list[str], list[str], str | None]:
    """Wait for one station's answer per label, bounded three ways.

    The guard task is the wall clock: when it fires it marks the run aborted,
    and every job of this run still sitting in the queue is refused the moment
    the drain task reaches it instead of waiting out its own timeout. The same
    happens on the first real failure — `dispatch` aborts the run itself — so
    this loop keeps awaiting the remaining futures and they resolve in
    milliseconds. They are all awaited on purpose: a future nobody retrieves
    logs an exception traceback at garbage-collection time and tells nobody
    anything useful.
    """
    printed: list[str] = []
    unprinted: list[str] = []
    cause: str | None = None
    timed_out = False
    observer = RUN_OBSERVER.get()

    async def _guard() -> None:
        nonlocal timed_out
        await asyncio.sleep(RUN_BUDGET_SECONDS)
        timed_out = True
        abort_run(run_id)

    guard = asyncio.create_task(_guard())
    try:
        for serial, future in zip(serials, futures, strict=True):
            if observer is not None:
                await observer.label(serial, LABEL_SENT)
            try:
                await future
                printed.append(serial)
                if observer is not None:
                    await observer.label(serial, LABEL_PRINTED)
            # Every failure is one unprinted label, whatever it was: a dead
            # station, a head out of paper, a switched-off card.
            except Exception as exc:
                unprinted.append(serial)
                state = failure_state(exc)
                if cause is None and state != LABEL_NOT_SENT:
                    cause = _cause_of(exc, printed, timed_out)
                if observer is not None:
                    await observer.label(serial, state, str(exc))
    finally:
        guard.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await guard
        forget_run(run_id)

    return printed, unprinted, cause


def _cause_of(exc: Exception, printed: list[str], timed_out: bool) -> str:
    """Why the run stopped, in one sentence naming the repair.

    Ordered by what the person can act on: a head that is not taking bytes is
    paper or the pause button and nothing to do with the cable; a run that ran
    out of clock says so rather than blaming the machine; anything else names
    the last label that did come out, so the person can find the place in the
    stack where the run stopped.
    """
    if _STALLED_MARK in str(exc):
        return CAUSE_STALLED
    if timed_out:
        return CAUSE_TOO_LONG
    if not printed:
        return CAUSE_STOPPED_FIRST
    return CAUSE_STOPPED.format(number=serial_for_people(printed[-1]))


async def refuse_unless_printable(
    db: AsyncSession, printer: PrinterRecord | None = None
) -> PrinterRecord:
    """The machine a run would print on, refused now if it cannot print at all.

    The same refusals `queue_unit_labels` opens with, callable before a serial
    is minted («ДР-1», P-166 D8): no such printer (404), a card switched off
    (409), a device node missing or a station PC not answering (503).
    """
    if printer is None:
        try:
            printer = printer_for_kind(UNIT_QR_KIND)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Такого принтера немає") from exc

    if not printer.is_active:
        raise HTTPException(
            status_code=409,
            detail=f"Принтер «{printer.label_uk}» вимкнений у налаштуваннях картки",
        )

    await _refuse_unless_ready(db, printer)
    return printer


async def queue_unit_labels(
    db: AsyncSession,
    serials: list[str],
    battery: BatteryConfig,
    made_on: date,
    printer: PrinterRecord | None = None,
) -> LabelRun:
    """Print one unit label per serial and say what actually came out.

    Refused before anything is queued, in the sentences the rest of the print
    path already uses: no such printer (404), a printer switched off on its
    card (409), a device node the server does not have or a station PC that is
    not answering (503).

    Every label is rendered before the first one is queued, so a label that
    does not fit the roll refuses the whole run instead of leaving half of it
    on the queue.

    `printer` is the machine the asking table owns. None means the table has no
    printer of its own and the plant-wide one the `unit_qr` kind names prints
    for it — which is exactly what happened for every table before «М-1».
    """
    printer = await refuse_unless_printable(db, printer)

    date_text = f"{made_on:%d.%m.%Y}"
    jobs = [
        await printer_service.render_unit_qr_job(
            serial,
            battery.name,
            date_text,
            printer,
            title=TitleSetting(battery.label_title_break, battery.label_title_font),
        )
        for serial in serials
    ]

    if printer.transport != printer_service.TRANSPORT_AGENT:
        for serial, ezpl_bytes in zip(serials, jobs, strict=True):
            await printer_service.print_queue.put(
                {
                    "label_kind": UNIT_QR_KIND,
                    "printer_code": printer.code,
                    "ezpl": ezpl_bytes,
                    "title": serial,
                }
            )
        logger.info(
            f"[ДРУК] У чергу поставлено {len(serials)} етикеток виробу «{battery.name}» "
            f"-> «{printer.label_uk}»"
        )
        return LabelRun(printer.code, printer.label_uk, None, [], None)

    run_id = secrets.token_hex(8)
    observer = RUN_OBSERVER.get()
    if observer is not None:
        await observer.begin(run_id)
    loop = asyncio.get_running_loop()
    futures: list[asyncio.Future] = []
    for serial, ezpl_bytes in zip(serials, jobs, strict=True):
        future: asyncio.Future = loop.create_future()
        futures.append(future)
        await printer_service.print_queue.put(
            {
                "label_kind": UNIT_QR_KIND,
                "printer_code": printer.code,
                "ezpl": ezpl_bytes,
                "title": serial,
                "run_id": run_id,
                "result": future,
            }
        )

    printed, unprinted, cause = await _await_run(serials, futures, run_id)
    detail = (
        None
        if not unprinted
        else PARTIAL_RUN.format(done=len(printed), total=len(serials), cause=cause or "")
    )
    logger.info(
        f"[ДРУК] Принтер столу «{printer.label_uk}»: надруковано {len(printed)} "
        f"із {len(serials)} етикеток виробу «{battery.name}»"
    )
    return LabelRun(printer.code, printer.label_uk, printed, unprinted, detail, cause)
