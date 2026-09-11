"""Queueing the label every assembled battery carries («З-2», 11.09.2026).

The assembly station mints serials and this puts one `unit_qr` job per serial
on the ordinary print queue. Nothing about routing is new: `label_kind_for_job`
reads `unit_qr` off the job and `printer_for_job` sends it to whichever machine
«Принтери та формати» assigns that kind to — the spec printer out of the box,
the batteries printer if the «З-0» printer day picks the third option.

The labels are rendered here, at submit time, for the reason the big labels
are: the drain task has no session and no battery card, only a device. The
layout is read off the card the kind resolves to NOW, so a 58x40 roll gets the
full label and a 65x20 one the compact one, without anybody choosing.

A reprint is this same call with the one serial it repeats. It never mints.

One job per serial is the lanes' contract, and every job ends with the
envelope's trailing near-empty label (`ezpl_items`). If that trailer feeds a
blank label on these rolls, a run of N units costs 2N labels; the «З-0»
printer day answers that (docs/printing.md), and the remedy is one job of N
labels with a single trailer, which `ezpl_items` already builds.
"""

from __future__ import annotations

import asyncio
from datetime import date

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from core.logger import logger
from core.printer_registry import printer_for_kind
from database.models import BatteryConfig
from services import printer_service

UNIT_QR_KIND = "unit_qr"


async def queue_unit_labels(
    db: AsyncSession, serials: list[str], battery: BatteryConfig, made_on: date
) -> str:
    """Queue one unit label per serial and name the machine they will come off.

    Refused before anything is queued, in the sentences the rest of the print
    path already uses: no such printer (404), a printer switched off on its
    card (409), a device node the server does not have (503) — the last one
    asked here rather than left to the drain task, because a station PC is not
    listening on any websocket and a job that fails in the queue would fail
    where nobody at the assembly table can see it.

    Every label is rendered before the first one is queued, so a label that
    does not fit the roll refuses the whole run instead of leaving half of it
    on the queue.

    `db` is part of the contract and unread today: everything the label says
    arrives with the battery and the serials.
    """
    del db
    try:
        printer = printer_for_kind(UNIT_QR_KIND)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Такого принтера немає") from exc

    if not printer.is_active:
        raise HTTPException(
            status_code=409,
            detail=f"Принтер «{printer.label_uk}» вимкнений у налаштуваннях картки",
        )

    probe = await asyncio.to_thread(
        printer_service.probe_printer, printer.usb_serial, printer.device_fallback
    )
    if probe["state"] == printer_service.PROBE_MISSING:
        raise HTTPException(
            status_code=503,
            detail=f"Пристрій {probe['device']} не існує на сервері. "
            f"Перевірте правило udev для серійного номера {printer.usb_serial}.",
        )

    date_text = f"{made_on:%d.%m.%Y}"
    jobs = [
        await printer_service.render_unit_qr_job(serial, battery.name, date_text, printer)
        for serial in serials
    ]
    for serial, ezpl_bytes in zip(serials, jobs, strict=True):
        await printer_service.print_queue.put(
            {"label_kind": UNIT_QR_KIND, "ezpl": ezpl_bytes, "title": serial}
        )

    logger.info(
        f"[ДРУК] У чергу поставлено {len(serials)} етикеток виробу «{battery.name}» "
        f"-> «{printer.label_uk}»"
    )
    return printer.label_uk
