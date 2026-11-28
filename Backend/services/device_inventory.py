"""What a station PC's poll says about itself and everything plugged into it
(«С-2», designed 27.09.2026 as batch «С»).

Every poll stamps the PC's row -- when it was heard from, from which address,
under which hostname, which kiosk units it runs. The device list is compared
by fingerprint and synced only when it changed, so a hundred PCs polling every
25 seconds cost one UPDATE each and nothing more.

A transition is a message, never a state:

* a Godex attached to no card appears -- `printer_appeared`, to whoever may
  attach it;
* an attached printer or a device marked «сканер» has been absent for
  `DEVICE_LOST_CONFIRM_SECONDS` -- `printer_lost` / `scanner_lost`, once. A USB
  re-enumeration that comes back within a poll says nothing: the absence is
  written at once, the message only when it has lasted.

The messages are composed inside the request (they need the session to name
the PC and its table) and sent after it, the `worker_requests._spawn_fanout`
way: the poll is a long hold, and a Telegram call must never add to it.
"""

import asyncio
import html
import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from core.devices import (
    KIND_DISPLAY,
    KIND_HID,
    KIND_PRINTER,
    KIND_SCANNER,
    classify,
    clean_devices,
    clean_station,
    device_key,
    inventory_hash,
    is_display,
)
from core.logger import logger
from core.permissions import Permission
from database.models import PrintAgent, Printer, StationDevice, Worker, Workplace
from services.print_agent_service import MAX_REPORT_BYTES, pc_name, sanitise_report
from services.printer_service import TRANSPORT_AGENT

# A USB device that drops and re-enumerates is back within a second or two; a
# cable pulled out is not. Thirty seconds is one poll plus slack.
DEVICE_LOST_CONFIRM_SECONDS = 30

# The summary a 1.1 poll leaves in `last_report`: the three 1.0 keys plus the
# uptime and the kiosk units, and since 1.2 the wired cards (`net`). Twice the
# 1.0 cap, for the unit list.
MAX_SUMMARY_BYTES = 2 * MAX_REPORT_BYTES


@dataclass(frozen=True)
class Notice:
    """One message decided inside a poll, sent after it."""

    code: str
    # Several rights for one errand («ПГ-1»): a person holding two of them is
    # still one chat and gets the message once.
    audience: Permission | tuple[Permission, ...]
    text: str


# ==========================================
# THE POLL
# ==========================================


async def record_poll(
    db: AsyncSession,
    agent: PrintAgent,
    *,
    printer_report: object,
    agent_version: str | None,
    station: object,
    devices: object,
    address: str,
) -> list[Notice]:
    """Stamp the PC, sync its devices if they changed, confirm what is gone.

    Commits. Returns the messages the caller sends once the request is over.
    """
    now = datetime.now(UTC)
    agent.last_seen_at = now
    agent.address = (address or "")[:45] or None
    if agent_version:
        agent.agent_version = str(agent_version)[:20]
    # A PC that polls is not silent: the next silence is a new one.
    agent.offline_notified_at = None

    summary = sanitise_report(printer_report)
    facts = clean_station(station)
    if facts is not None:
        if facts["hostname"]:
            agent.hostname = facts["hostname"]
        summary["uptime_seconds"] = facts["uptime_seconds"]
        summary["kiosk_units"] = facts["kiosk_units"]
        if "net" in facts:
            # «ПГ-3a»: kept in the row so it outlives the silence it is needed
            # for -- the MAC a silent PC is woken by.
            summary["net"] = facts["net"]
        if "self_update" in facts:
            # «ПГ-6b»: the generation and the failed versions decide whether
            # this PC may be offered an update at all (`agent_release`).
            summary["self_update"] = facts["self_update"]
        # Over the cap the kiosk units give way first, as before «ПГ-3a»; the
        # cards stay. Four checked cards are a few hundred bytes, so a summary
        # still over the cap without its units sheds the cards last.
        if len(json.dumps(summary).encode()) > MAX_SUMMARY_BYTES:
            summary["kiosk_units"] = []
        if len(json.dumps(summary).encode()) > MAX_SUMMARY_BYTES:
            summary.pop("net", None)
    agent.last_report = summary

    notices: list[Notice] = []
    changed = False
    listed = clean_devices(devices)
    if listed is not None:
        digest = inventory_hash(listed)
        if digest != agent.last_inventory_hash:
            notices += await sync_devices(db, agent, listed, now)
            agent.last_inventory_hash = digest
            changed = True
        confirmed = await confirm_lost(db, agent, now)
        notices += confirmed
        changed = changed or bool(confirmed)

    await db.commit()
    if changed:
        from services.ws_manager import manager

        await manager.notify_dashboard("devices")
    return notices


async def sync_devices(
    db: AsyncSession, agent: PrintAgent, listed: list[dict], now: datetime
) -> list[Notice]:
    """Bring this PC's rows to what it reported: new, back, gone.

    Emits `printer_appeared` for a Godex that is attached to no card -- a known
    printer re-plugged is not news. The losses are only marked here; whether
    they are news is `confirm_lost`'s question, a poll or two later.
    """
    rows = {
        row.device_key: row
        for row in (
            await db.execute(select(StationDevice).where(StationDevice.agent_id == agent.id))
        ).scalars()
    }
    seen: set[str] = set()
    appeared: list[StationDevice] = []

    for device in listed:
        key = device_key(device)
        if key in seen:
            continue
        seen.add(key)
        row = rows.get(key)
        if row is None:
            row = await _new_row(db, agent, device, key, now)
            if row.kind == KIND_PRINTER and row.printer_id is None:
                appeared.append(row)
            continue
        _refresh(row, device)
        row.last_seen_at = now
        if not row.present:
            row.present = True
            row.absent_since = None
            row.lost_notified_at = None
            if row.kind == KIND_PRINTER and row.printer_id is None:
                appeared.append(row)

    for key, row in rows.items():
        if key not in seen and row.present:
            row.present = False
            row.absent_since = now
            row.lost_notified_at = None

    await db.flush()
    if not appeared:
        return []
    pc = pc_name(agent)
    return [
        Notice(
            code="printer_appeared",
            audience=Permission.MANAGE_PRINTERS,
            text=(
                f"<b>Новий принтер на ПК «{html.escape(pc)}»</b>\n"
                f"Godex, серійний {html.escape(row.serial or 'невідомий')}. "
                "Прикріпіть його до столу: Принтери → Принтери столів → «Прикріпити»."
            ),
        )
        for row in appeared
    ]


async def _new_row(
    db: AsyncSession, agent: PrintAgent, device: dict, key: str, now: datetime
) -> StationDevice:
    kind = classify(device)
    if kind == KIND_HID and await _known_scanner_model(db, device):
        # A person said «Це сканер» about this model once, on any PC.
        kind = KIND_SCANNER
    row = StationDevice(
        agent_id=agent.id,
        kind=kind,
        device_key=key,
        label_uk="",
        present=True,
        first_seen_at=now,
        last_seen_at=now,
    )
    _refresh(row, device)
    db.add(row)
    await db.flush()
    if kind == KIND_PRINTER:
        await _link_known_card(db, agent, row)
    return row


def _refresh(row: StationDevice, device: dict) -> None:
    """The kernel's own words for the device, which may change with a firmware."""
    if is_display(device):
        # A display's port is its connector, and what the kernel says of it is
        # the mode it runs at.
        row.bus_path = device["connector"]
        row.product = device.get("mode") or None
        return
    row.bus_path = device["bus_path"] or None
    row.vendor_id = device["vendor_id"]
    row.product_id = device["product_id"]
    row.manufacturer = device["manufacturer"] or None
    row.product = device["product"] or None
    row.serial = device["serial"] or None


async def _known_scanner_model(db: AsyncSession, device: dict) -> bool:
    if is_display(device):
        return False
    found = (
        await db.execute(
            select(StationDevice.id)
            .where(
                StationDevice.kind == KIND_SCANNER,
                StationDevice.vendor_id == device["vendor_id"],
                StationDevice.product_id == device["product_id"],
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    return found is not None


async def _link_known_card(db: AsyncSession, agent: PrintAgent, row: StationDevice) -> None:
    """A Godex whose serial a card of this PC already carries is that card's.

    The case is a printer attached once, whose row was forgotten after thirty
    days away and which is plugged back in: the card is still there, and asking
    somebody to attach it again would be asking for a fact the database holds.
    """
    if not row.serial:
        return
    held = select(StationDevice.printer_id).where(StationDevice.printer_id.is_not(None))
    card = (
        await db.execute(
            select(Printer).where(
                Printer.agent_id == agent.id,
                Printer.transport == TRANSPORT_AGENT,
                Printer.usb_serial == row.serial,
                Printer.id.not_in(held),
            )
        )
    ).scalar_one_or_none()
    if card is not None:
        row.printer_id = card.id


async def confirm_lost(db: AsyncSession, agent: PrintAgent, now: datetime) -> list[Notice]:
    """The absences that lasted, told once each.

    Only the devices somebody depends on: a printer attached to a card, and a
    row a person marked «сканер». Never a `hid` row -- nobody is woken for an
    office keyboard -- and never an unattached printer, which prints for nobody.
    """
    cutoff = now - timedelta(seconds=DEVICE_LOST_CONFIRM_SECONDS)
    rows = list(
        (
            await db.execute(
                select(StationDevice).where(
                    StationDevice.agent_id == agent.id,
                    StationDevice.present.is_(False),
                    StationDevice.lost_notified_at.is_(None),
                    StationDevice.absent_since <= cutoff,
                    or_(
                        StationDevice.kind == KIND_SCANNER,
                        StationDevice.printer_id.is_not(None),
                    ),
                )
            )
        ).scalars()
    )
    if not rows:
        return []

    pc = html.escape(pc_name(agent))
    tables = await tables_of(db, agent)
    table_note = (
        f" (стіл {', '.join(f'«{html.escape(t.label_uk)}»' for t in tables)})" if tables else ""
    )
    notices: list[Notice] = []
    for row in rows:
        row.lost_notified_at = now
        if row.printer_id is not None:
            card = await db.get(Printer, row.printer_id)
            label = html.escape(card.label_uk if card else device_label(row))
            notices.append(
                Notice(
                    code="printer_lost",
                    audience=Permission.MANAGE_PRINTERS,
                    text=(
                        f"<b>Принтер «{label}» зник з ПК «{pc}»</b>\n"
                        "Перевірте кабель USB і живлення принтера."
                    ),
                )
            )
        else:
            label = html.escape(device_label(row))
            notices.append(
                Notice(
                    code="scanner_lost",
                    audience=Permission.MANAGE_PRODUCTION,
                    text=(
                        f"<b>Сканер «{label}» зник з ПК «{pc}»</b>{table_note}\n"
                        "Перевірте кабель USB."
                    ),
                )
            )
    await db.flush()
    return notices


def device_label(row: StationDevice) -> str:
    """What a person calls this device: the name given on the site, else the kernel's."""
    if row.label_uk:
        return row.label_uk
    if row.kind == KIND_DISPLAY:
        return f"Монітор {row.bus_path or ''}".strip()
    words = " ".join(w for w in (row.manufacturer, row.product) if w)
    return words or row.device_key


async def tables_of(db: AsyncSession, agent: PrintAgent) -> list[Workplace]:
    """The tables this PC serves: the ones its kiosk shows, and the ones it prints for."""
    report = agent.last_report if isinstance(agent.last_report, dict) else {}
    units = [u for u in report.get("kiosk_units") or [] if u]
    printers = select(Printer.id).where(Printer.agent_id == agent.id)
    return list(
        (
            await db.execute(
                select(Workplace)
                .where(or_(Workplace.code.in_(units), Workplace.printer_id.in_(printers)))
                .order_by(Workplace.code)
            )
        ).scalars()
    )


# ==========================================
# DELIVERY
# ==========================================

# Referenced until done: asyncio keeps only a weak reference to a task.
_background_tasks: set[asyncio.Task] = set()


async def deliver(db: AsyncSession, notices: list[Notice]) -> None:
    """Resolve each audience now, send after the request.

    The audience is read inside the request because it needs the session; the
    send is a detached task because the poll is a long hold and a Telegram
    retry must never lengthen it.
    """
    if not notices:
        return
    from services.notification_prefs import filter_chats
    from services.role_service import workers_with_permission
    from services.telegram_service import notify_chats

    for notice in notices:
        rights = notice.audience if isinstance(notice.audience, tuple) else (notice.audience,)
        people: dict[int, Worker] = {}
        for right in rights:
            for person in await workers_with_permission(db, right):
                people[person.id] = person
        chat_ids = await filter_chats(db, notice.code, people.values())
        if not chat_ids:
            continue

        async def send(chats: set[str] = chat_ids, text: str = notice.text) -> None:
            try:
                await notify_chats(chats, text)
            except Exception:
                logger.exception("[ПРИСТРОЇ] Повідомлення не надіслано")

        task = asyncio.create_task(send())
        _background_tasks.add(task)
        task.add_done_callback(_background_tasks.discard)


async def deliver_now(db: AsyncSession, notice: Notice) -> bool:
    """Send one notice and wait for it; True when it may count as told.

    «И-14», P-172 D5: the device watch stamps a device only after its message
    left -- `deliver`'s detached send loses a message that could not leave
    while the device stays «told». True when at least one chat took it, and
    when the audience holds no chat at all (nobody to wait for); False only
    when every send failed, so the next minute tries again.
    """
    from services import telegram_service
    from services.notification_prefs import filter_chats
    from services.role_service import workers_with_permission

    rights = notice.audience if isinstance(notice.audience, tuple) else (notice.audience,)
    people: dict[int, Worker] = {}
    for right in rights:
        for person in await workers_with_permission(db, right):
            people[person.id] = person
    chat_ids = await filter_chats(db, notice.code, people.values())
    if not chat_ids:
        return True
    taken = False
    for chat_id in chat_ids:
        try:
            if await telegram_service.send_message(chat_id, notice.text, context="ПРИСТРОЇ"):
                taken = True
        except Exception:
            logger.exception("[ПРИСТРОЇ] Повідомлення не надіслано")
    return taken


async def wait_for_deliveries() -> None:
    """For tests only: await whatever `deliver` has in flight."""
    while _background_tasks:
        await asyncio.gather(*tuple(_background_tasks), return_exceptions=True)
