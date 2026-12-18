"""The «Пристрої» page: every PC, every device on it, renamed where it stands,
and the one tap that makes a plugged-in Godex a table's printer («С-2»,
designed 27.09.2026 as batch «С»).

Two rights meet here. `MANAGE_DEVICES` (the director and the programmer) opens
the page, its renames and its «Забути». `MANAGE_PRINTERS` attaches a printer
and adds a PC, because those are the two acts «Принтери столів» already did,
and a person who could add a station printer yesterday must not lose it to a
page they cannot open.

The PC's name is `label_uk`, set here. The hostname is not renamed from the
site: it is the `station-N` inventory number the PC calls itself, read on every
poll, and a privileged act on the PC for a word the database already holds
would be a door opened for nothing.

Every write is a journal row under «Пристрої», which the cosmetic purge never
touches.
"""

import asyncio
import re
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from core.devices import (
    KIND_DISPLAY,
    KIND_HID,
    KIND_OTHER,
    KIND_PRINTER,
    KIND_SCANNER,
    MAX_TEXT,
    reports_devices,
)
from core.errors import ConflictError, NotFoundError, ValidationError
from core.logger import logger
from core.printer_registry import refresh_printers
from core.timeutils import as_aware, start_of_day_kyiv, to_kyiv
from database.models import (
    AdminActionLog,
    PrintAgent,
    Printer,
    ScanRefusal,
    StageEvent,
    StationDevice,
    StationTablet,
    Worker,
    Workplace,
    WorkplaceBinding,
)
from services import (
    production_service,
    station_commands,
    station_pages,
    station_tablets,
    station_touches,
    tablet_screen,
)
from services.device_inventory import device_label
from services.print_agent_service import (
    ENROLL_TTL_SECONDS,
    OFFLINE_AFTER_SECONDS,
    agent_state,
    mint_enrollment_code,
    pc_name,
    read_knock,
)
from services.printer_admin_service import (
    STATION_ROLLS,
    TABLE_HAS_PRINTER,
    TABLE_NOT_ASSEMBLY,
    UNKNOWN_ROLL,
    discover_new_printers,
)
from services.printer_service import TRANSPORT_AGENT, TRANSPORT_TCP, network_probe, probe_printer

JOURNAL = "Пристрої"

# A PC's own state, apart from its printers': the panel's header badge.
PC_PENDING = "pending"  # made on the site, no agent enrolled yet
PC_ONLINE = "online"
PC_OFFLINE = "offline"  # enrolled and silent for OFFLINE_AFTER_SECONDS
PC_REVOKED = "revoked"

# How long an absent, unattached device row is kept (the 03:10 job). A month is
# long enough for «сканер зник у вівторок» to still be answerable, and short
# enough that a hundred PCs with rotating scanners do not keep every port ever
# used. Since «Ш-5» (16.10.2026) the window is the «Зниклі пристрої столів» row
# of `retention_windows`, which the migration seeded from this number.
DEVICE_FORGET_DAYS = 30

# The order devices are listed in under their PC: what somebody acts on first.
_KIND_ORDER = {KIND_PRINTER: 0, KIND_SCANNER: 1, KIND_HID: 2, KIND_DISPLAY: 3, KIND_OTHER: 4}

# What a person may correct about the kernel's guess, and only this: a
# keyboard-class or unknown device is a scanner, and a scanner is not. A
# printer and a display are the kernel's facts.
_KIND_CHANGES = {
    (KIND_HID, KIND_SCANNER),
    (KIND_OTHER, KIND_SCANNER),
    (KIND_SCANNER, KIND_HID),
    (KIND_SCANNER, KIND_OTHER),
}
KIND_WORDS = {
    KIND_PRINTER: "принтер",
    KIND_SCANNER: "сканер",
    KIND_HID: "клавіатура або сканер",
    KIND_DISPLAY: "монітор",
    KIND_OTHER: "пристрій",
}

# «st_» and a number: the code no longer names a table, because a printer moves
# with its PC and the table is `workplaces.printer_id`.
_STATION_CODE = re.compile(r"^st_([0-9]{1,6})$")

NO_SUCH_PC = "Такого ПК немає - оновіть сторінку «Пристрої»."
NO_SUCH_DEVICE = "Такого пристрою немає - оновіть сторінку «Пристрої»."
NO_SUCH_TABLE = "Такого столу немає - оновіть сторінку."
# «СК-28»: «Закріпити за столом» -- the server's own seat for a PC's cookie.
PAGE_NO_TABLE = "ПК ще не знає столу - спершу посадіть його за стіл"
PAGE_ALREADY_BOUND = "ПК уже закріплений за столом «{label}»"
# «СК-29»: the press named a kiosk identity or a table the page's line no
# longer shows -- another device beats under this id now, or the page moved.
PAGE_CHANGED = (
    "Рядок ПК оновився - за цим номером тепер інший пристрій або інший стіл; "
    "перегляньте рядок і натисніть ще раз"
)


# «В-76»: a press that named no kiosk identity (a tab opened before «СК-29»), or
# a line no beat has stamped with one yet. Addressing «whoever is on the line
# now» was the very thing the addressee rule ended, so neither becomes a command.
PAGE_STALE = "Оновіть сторінку «Пристрої» і натисніть ще раз - цей рядок застарів"
# «СК-38»: the tablet's twin of `PAGE_CHANGED`.
TABLET_CHANGED = (
    "Рядок планшета оновився - за цим номером тепер інший пристрій; "
    "перегляньте рядок і натисніть ще раз"
)


class Unsaid:
    """A press that named no kiosk identity: refused («В-76»)."""


# The default of `kiosk_id` below. An explicit None is a statement: the admin
# saw a page with no cookie.
UNSAID = Unsaid()
NOT_A_PRINTER = "Прикріпити до столу можна лише принтер, а це {kind}."
ALREADY_ATTACHED = "Цей принтер уже прикріплено до картки «{label}»."
PC_REVOKED_ATTACH = (
    "ПК «{pc}» відкликано - принтер на ньому не друкуватиме. "
    "Спершу створіть ПК новий код реєстрації."
)
KIND_REFUSED = (
    "Сканером можна позначити лише клавіатуру або інший пристрій, "
    "а повернути назад - лише сканер. Принтер і монітор так і лишаються."
)
FORGET_PRESENT = "«{label}» зараз підключено - забути можна лише відсутній пристрій."
FORGET_ATTACHED = (
    "«{label}» прикріплено до картки «{printer}» - спершу видаліть картку в «Принтери»."
)
FORGET_LIVE_PC = "ПК «{pc}» зареєстровано і не відкликано - спершу відкличте його, потім забудьте."
FORGET_PC_WITH_PRINTERS = (
    "До ПК «{pc}» прикріплено {labels} - спершу видаліть картку в «Принтери», потім забудьте ПК."
)


def _clean_label(raw: str | None) -> str:
    """A name as typed: printable, single-spaced, cut to the column."""
    text = "".join(ch for ch in (raw or "") if ch.isprintable())
    return " ".join(text.split())[:MAX_TEXT]


def _log(db: AsyncSession, actor: Worker, description: str) -> None:
    db.add(AdminActionLog(admin_name=actor.full_name, action_type=JOURNAL, description=description))


async def _repaint() -> None:
    from services.ws_manager import manager

    await manager.notify_dashboard("devices")


# ==========================================
# THE PAGE
# ==========================================


def pc_state(agent: PrintAgent, now: datetime | None = None) -> str:
    """The PC's own badge: revoked, waiting for its agent, silent, or here."""
    if agent.revoked_at is not None:
        return PC_REVOKED
    if agent.key_hash is None:
        return PC_PENDING
    last_seen = agent.last_seen_at
    if last_seen is None:
        return PC_OFFLINE
    if last_seen.tzinfo is None:
        last_seen = last_seen.replace(tzinfo=UTC)
    now = now or datetime.now(UTC)
    if now - last_seen > timedelta(seconds=OFFLINE_AFTER_SECONDS):
        return PC_OFFLINE
    return PC_ONLINE


def _screens_open(units: list[str]) -> int:
    """Wall screens connected right now for these kiosk units.

    Read from the websocket manager's memory: it is this process's view, empty
    after a backend restart until the screens reconnect (they do within
    seconds), and it counts sockets, so a page opened twice counts twice.
    """
    from services.ws_manager import manager

    return sum(len(manager.topic_subscribers.get(f"station:{unit}", ())) for unit in units if unit)


def _tables(rows: list[Workplace]) -> list[dict]:
    return [{"code": t.code, "label_uk": t.label_uk} for t in rows]


def _device_dict(
    row: StationDevice, card: Printer | None, tables: dict[int, list[Workplace]]
) -> dict:
    return {
        "id": row.id,
        "kind": row.kind,
        "label_uk": row.label_uk,
        "name": device_label(row),
        "bus_path": row.bus_path,
        "vendor_id": row.vendor_id,
        "product_id": row.product_id,
        "manufacturer": row.manufacturer,
        "product": row.product,
        "serial": row.serial,
        "present": row.present,
        "first_seen_at": row.first_seen_at,
        "last_seen_at": row.last_seen_at,
        "absent_since": row.absent_since,
        "printer": (
            {
                "code": card.code,
                "label_uk": card.label_uk,
                "workplaces": _tables(tables.get(card.id, [])),
            }
            if card is not None
            else None
        ),
    }


def _device_order(row: StationDevice) -> tuple:
    """Present first by kind and port; then the absent, the latest loss first."""
    if row.present:
        return (0, _KIND_ORDER.get(row.kind, 9), row.bus_path or "", row.id)
    since = row.absent_since.timestamp() if row.absent_since else 0.0
    return (1, -since, row.id)


# «СК-26b»: the stages a person's scan at a table records -- a reprint is the
# label's, not a scan, so it does not count as the table answering.
_SCAN_STAGES = ("assembled", "welded", "soldered", "tested_ok", "tested_defect")

_NOT_SEATED = {"seated": False, "seated_since": None, "last_scan_at": None, "quiet_minutes": None}


async def _scan_quiet(db: AsyncSession, codes: set[str], now: datetime) -> dict[str, dict]:
    """«СК-26b»: for each table, whether somebody holds it and how long it has said nothing.

    30.10.2026 the soldering laptop's page beat for 50 minutes while no key of
    the scanner reached it, the table seated: the server saw a healthy station
    and nobody in the office could tell. This is what lets «Пристрої» say so.

    One statement for the whole page: the tables, their open binding, and the
    latest accepted (`stage_events`) and refused (`scan_refusals`) scan there
    since Kyiv midnight -- an open binding never outlives the 23:50 release, so
    an older scan can never be the one that counts. The two aggregates are
    bounded by the day and filtered in the indexes' order (`stage, scanned_at`
    and `workplace_id, at`).

    `quiet_minutes` runs from the later of the last scan and the seat: a person
    who sat down ten minutes ago has had ten minutes to scan, whatever the
    table did before him. None for a free table.
    """
    if not codes:
        return {}
    since = start_of_day_kyiv(to_kyiv(now).date())
    wanted = select(Workplace.id).where(Workplace.code.in_(codes)).scalar_subquery()
    accepted = (
        select(
            StageEvent.workplace_id.label("workplace_id"),
            func.max(StageEvent.scanned_at).label("at"),
        )
        .where(
            StageEvent.stage.in_(_SCAN_STAGES),
            StageEvent.scanned_at >= since,
            StageEvent.workplace_id.in_(wanted),
        )
        .group_by(StageEvent.workplace_id)
        .subquery()
    )
    refused = (
        select(ScanRefusal.workplace_id.label("workplace_id"), func.max(ScanRefusal.at).label("at"))
        .where(ScanRefusal.workplace_id.in_(wanted), ScanRefusal.at >= since)
        .group_by(ScanRefusal.workplace_id)
        .subquery()
    )
    rows = await db.execute(
        select(Workplace.code, WorkplaceBinding.bound_at, accepted.c.at, refused.c.at)
        .select_from(Workplace)
        .outerjoin(
            WorkplaceBinding,
            (WorkplaceBinding.workplace_id == Workplace.id)
            & WorkplaceBinding.released_at.is_(None),
        )
        .outerjoin(accepted, accepted.c.workplace_id == Workplace.id)
        .outerjoin(refused, refused.c.workplace_id == Workplace.id)
        .where(Workplace.code.in_(codes))
    )
    quiet: dict[str, dict] = {}
    for code, bound_at, accepted_at, refused_at in rows.all():
        scans = [as_aware(t) for t in (accepted_at, refused_at) if t is not None]
        last_scan = max(scans) if scans else None
        seated_since = as_aware(bound_at) if bound_at is not None else None
        minutes = None
        if seated_since is not None:
            start = max(seated_since, last_scan) if last_scan else seated_since
            minutes = max(0, int((now - start).total_seconds() // 60))
        quiet[code] = {
            "seated": seated_since is not None,
            "seated_since": seated_since,
            "last_scan_at": last_scan,
            "quiet_minutes": minutes,
        }
    return quiet


async def list_devices(db: AsyncSession) -> dict:
    """The whole page in one answer: the server, then every PC and what hangs on it.

    Four reads whatever the fleet's size (PCs, cards, devices, tables) plus one
    probe per server printer off the event loop -- the same cost «Принтери»
    already pays for the same three machines.
    """
    printers = list((await db.execute(select(Printer).order_by(Printer.code))).scalars())
    server_cards = [p for p in printers if p.transport != TRANSPORT_AGENT]
    # A network card stands with the server's: the server is what writes to it
    # («Т-3»), and its state is the poller's count, not a /sys entry.
    probes = [
        network_probe(p)
        if p.transport == TRANSPORT_TCP
        else await asyncio.to_thread(probe_printer, str(p.usb_serial), str(p.device_fallback))
        for p in server_cards
    ]
    server = {
        "printers": [
            {
                "code": p.code,
                "label_uk": p.label_uk,
                "is_active": p.is_active,
                "usb_serial": p.usb_serial,
                "state": probe["state"],
                "device": probe["device"],
            }
            for p, probe in zip(server_cards, probes, strict=True)
        ],
        "attached_unbound": await discover_new_printers(db),
    }
    pcs, loose = await _station_pcs(db, printers)
    # Imported here: scan_refusals reads the production service's sentences.
    from services import scan_refusals

    tablets = await station_tablets.list_tablets(db)
    # «СК-2»: today's refusals under every table a screen shows -- one read
    # for the whole page, whatever the fleet's size.
    refusals = await scan_refusals.read(
        [unit["code"] for pc in pcs for unit in pc["kiosk_units"]]
        + [t["workplace"]["code"] for t in tablets if t["workplace"]]
    )
    for pc in pcs:
        for unit in pc["kiosk_units"]:
            unit["refusals"] = refusals.get(unit["code"])
    for tablet in tablets:
        tablet["refusals"] = (
            refusals.get(tablet["workplace"]["code"]) if tablet["workplace"] else None
        )

    # «О-4b» door 2: the table each PC's page shows, and the move's choices.
    tables = list(
        (await db.execute(select(Workplace).order_by(Workplace.label_uk, Workplace.code))).scalars()
    )
    labels = {t.code: t.label_uk for t in tables}
    pages = await station_pages.read_pages()
    now = datetime.now(UTC)
    seen = Counter(pc["address"] for pc in pcs if pc["address"])
    ambiguous = {address for address, n in seen.items() if n > 1}
    matched: set[str] = set()
    for pc in pcs:
        page = station_pages.match(pages, pc["address"], ambiguous)
        pc["page"] = station_pages.page_dict(page, labels, now) if page else None
        if page:
            matched.add(page.device_id)
    without_pc = sorted(
        (p for p in pages.by_id.values() if p.device_id not in matched),
        # A page that knows no table yet («О-4c») sorts first: it is the one
        # waiting for somebody to seat it.
        key=lambda p: (labels.get(p.code or "", p.code or ""), p.address or "", p.device_id),
    )
    without_pc_lines = [station_pages.page_dict(p, labels, now) for p in without_pc]
    # «СК-26b»: a beating page at a table -- is somebody seated, and since when silent.
    page_lines = [pc["page"] for pc in pcs if pc["page"]] + without_pc_lines
    quiet = await _scan_quiet(db, {str(p["code"]) for p in page_lines if p["code"]}, now)
    for line in page_lines:
        line.update(quiet.get(str(line["code"]), _NOT_SEATED) if line["code"] else _NOT_SEATED)

    # «Т-6a»: today's touches and phone opens of each device's table -- the
    # tablet's own table; the PC's is the one its page shows, else its first
    # kiosk screen's. One read for the page.
    def pc_table(pc: dict) -> str | None:
        # An unseated page («О-4c») shows no table, so it names none here.
        if pc["page"] and pc["page"]["code"]:
            return str(pc["page"]["code"])
        # Since «О-4» a sticker-homed PC reports the code-less kiosk unit "";
        # it names no table, so it counts nothing and draws no line.
        named = [str(u["code"]) for u in pc["kiosk_units"] if u["code"]]
        return named[0] if named else None

    pc_codes = {pc["agent_id"]: pc_table(pc) for pc in pcs}
    tablet_codes = [t["workplace"]["code"] if t["workplace"] else None for t in tablets]
    touched = await station_touches.read_today(
        [c for c in [*pc_codes.values(), *tablet_codes] if c]
    )

    def touches_of(code: str | None) -> dict | None:
        if code is None:
            return None
        if touched is None:
            return {"available": False, "touches": 0, "phone_opens": 0}
        return {"available": True, **touched.get(code, {"touches": 0, "phone_opens": 0})}

    for pc in pcs:
        pc["touches_today"] = touches_of(pc_codes[pc["agent_id"]])
    for tablet, code in zip(tablets, tablet_codes, strict=True):
        tablet["touches_today"] = touches_of(code)

    return {
        "server": server,
        "pcs": pcs,
        "cards_without_pc": loose,
        "tablets": tablets,
        "pages": {
            "available": pages.available,
            "without_pc": without_pc_lines,
        },
        "tables": [{"code": t.code, "label_uk": t.label_uk} for t in tables if t.is_active],
    }


# A table's printer card that lives on no PC and on no server port: it prints nowhere.
PRINTER_NO_PC = "no_pc"
# A card the server itself writes to (USB on the server, or the network).
PRINTER_SERVER = "server"


def _printer_on_table(
    card: Printer | None, agents: dict[int, PrintAgent], now: datetime
) -> dict | None:
    """The table's own printer and the one state the card of a table says of it («Я-20»).

    An agent card takes its PC's badge -- so the `a1_0` case, a card on a PC
    that was revoked, reads `revoked`, and the table's card says why the
    printer is out of reach. The server's own cards are not probed here: the
    table card is read on every open, and a probe per open is the cost
    «Пристрої» pays once.
    """
    if card is None:
        return None
    if card.transport == TRANSPORT_AGENT:
        agent = agents.get(card.agent_id) if card.agent_id is not None else None
        state = pc_state(agent, now) if agent is not None else PRINTER_NO_PC
        seen_at = agent.last_seen_at if agent is not None else None
    else:
        state, seen_at = PRINTER_SERVER, None
    return {
        "id": card.id,
        "label_uk": card.label_uk,
        "is_active": card.is_active,
        "state": state,
        "seen_at": seen_at,
    }


def _occupant(devices: list[dict], kind: str) -> dict | None:
    """`{kind, id, label}` of the single device of `kind` on a table, else None («Щ-8»).

    Two of a kind at one table is not a swap anybody can name, so it answers
    None, as an empty table does. `id` is None unless the read was `with_ids`.
    """
    mine = [device for device in devices if device["kind"] == kind]
    if len(mine) != 1:
        return None
    return {"kind": kind, "id": mine[0]["id"], "label": mine[0]["name"]}


async def tables_with_devices(db: AsyncSession, *, with_ids: bool) -> dict:
    """Every table with what stands on it, in the scheme's order («Я-20», «Я-21»).

    The one read behind the table's card, the list «Столи» and the picker
    «Поставити на стіл…»: per table the zone it stands in (None outside every
    zone, `on_scheme` false in «Прибрані»), its devices -- the tablets that
    show it and the PC pages beating at it, the same two `canvas_service`
    refuses a removal for -- with each one's state, its own printer with its
    state, and the sentence a move of a tablet or a PC onto it is refused
    with while somebody holds it (`_refuse_move`'s words, formatted here so the
    picker shows them before the press). Beside the tables, the scheme's
    zones with the code, name and stage a new table there starts with
    (`core.hall_codes`, the server's one copy).

    No secrets and nothing a person did: names, states and times only, which
    is why the floor's readers may ask for it as well as «Пристрої».

    A device's `id` (a tablet's row, a PC page's device id) is what a screen
    presents to be its table, so it is answered only `with_ids` -- to a holder
    of `MANAGE_DEVICES` (the P-161 amendment). For everybody else the key stays
    and says None: one shape, and a reader of the hall has no errand with it.
    """
    from core import hall_codes, table_order

    items = await table_order.hall_items(db)
    rows = list((await db.execute(select(Workplace))).scalars())
    tables = table_order.order(rows, items)
    zone_of = table_order.zone_by_table(items)
    held = set(
        (
            await db.execute(
                select(WorkplaceBinding.workplace_id).where(WorkplaceBinding.released_at.is_(None))
            )
        ).scalars()
    )
    now = datetime.now(UTC)
    agents = {a.id: a for a in (await db.execute(select(PrintAgent))).scalars()}
    cards = {p.id: p for p in (await db.execute(select(Printer))).scalars()}

    devices: dict[int, list[dict]] = {}
    tablets = (
        await db.execute(select(StationTablet).where(StationTablet.workplace_id.is_not(None)))
    ).scalars()
    for tablet in sorted(tablets, key=lambda t: (station_tablets.tablet_name(t), t.id)):
        devices.setdefault(int(tablet.workplace_id or 0), []).append(
            {
                "kind": "tablet",
                "id": str(tablet.id) if with_ids else None,
                "name": station_tablets.tablet_name(tablet),
                "state": station_tablets.tablet_state(tablet),
                "seen_at": tablet.last_seen_at,
                "battery": tablet.battery,
                "plugged": tablet.plugged,
            }
        )

    pages = await station_pages.read_pages()
    seen = Counter(a.address for a in agents.values() if a.address)
    ambiguous = {address for address, n in seen.items() if n > 1}
    agent_of_page: dict[str, PrintAgent] = {}
    for each in agents.values():
        found = station_pages.match(pages, each.address, ambiguous)
        if found is not None:
            agent_of_page[found.device_id] = each
    by_code = {t.code: t.id for t in tables}
    for page in sorted(pages.by_id.values(), key=lambda p: (p.address or "", p.device_id)):
        if page.code is None or page.code not in by_code:
            continue
        owner = agent_of_page.get(page.device_id)
        devices.setdefault(by_code[page.code], []).append(
            {
                "kind": "pc",
                "id": page.device_id if with_ids else None,
                "name": pc_name(owner) if owner else (page.address or page.device_id[:12]),
                # A page in Redis beat within its three minutes; its PC says the rest.
                "state": pc_state(owner, now) if owner else PC_ONLINE,
                "seen_at": owner.last_seen_at if owner else page.seen_at,
                "battery": None,
                "plugged": None,
            }
        )

    taken = [t.code for t in tables]
    zones = []
    for zone in table_order.zones_in_reading_order(items):
        payload = zone.get("payload") or {}
        letter = payload.get("letter") or None
        code = hall_codes.suggest_code(letter, taken) if letter else None
        zones.append(
            {
                "id": zone.get("id"),
                "label": payload.get("label") or "",
                "letter": letter,
                "stage": hall_codes.stage_of_letter(letter),
                "suggested_code": code,
                "suggested_label": hall_codes.default_label(letter, code) if code else None,
            }
        )

    def zone_view(table: Workplace) -> dict | None:
        zone = zone_of.get(table.id)
        if zone is None:
            return None
        return {"id": zone.get("id"), "label": (zone.get("payload") or {}).get("label") or ""}

    return {
        "zones": zones,
        "tables": [
            {
                "id": t.id,
                "code": t.code,
                "label_uk": t.label_uk,
                "station_kind": t.station_kind,
                "is_active": t.is_active,
                "on_scheme": t.id in zone_of,
                "zone": zone_view(t),
                "held": t.id in held,
                "devices": devices.get(t.id, []),
                "printer": _printer_on_table(
                    cards.get(t.printer_id) if t.printer_id is not None else None, agents, now
                ),
                "refusals": {
                    "tablet": station_tablets.MOVE_OCCUPIED.format(label=t.label_uk)
                    if t.id in held
                    else None,
                    "pc": station_pages.TABLE_OCCUPIED.format(label=t.label_uk)
                    if t.id in held
                    else None,
                },
                "here": {
                    "tablet": station_tablets.MOVE_ALREADY_THERE.format(label=t.label_uk),
                    "pc": station_pages.ALREADY_THERE.format(label=t.label_uk),
                },
                # «Щ-8»: the one device of each kind standing here, which the
                # picker offers to swap with; None when there is none or more.
                "occupants": {
                    kind: _occupant(devices.get(t.id, []), kind) for kind in ("tablet", "pc")
                },
            }
            for t in tables
        ],
    }


async def touch_days(db: AsyncSession, days: int) -> list[dict]:
    """«Дотики за 14 днів» («Т-6a»): the pilot's two numbers per day, per table.

    The columns are every active table that counted anything in the span, and
    every table a device stands at now even at zero -- a zero under a screen is
    the pilot's answer. Not only today's devices: a page that moved, a PC that
    is off, and above all a headless table (whose number is the phone's) keep
    the days they counted. One MGET over the active tables, by label.
    """
    tablet_tables = set(
        (
            await db.execute(
                select(StationTablet.workplace_id).where(StationTablet.workplace_id.isnot(None))
            )
        ).scalars()
    )
    codes: set[str] = set()
    for report in (await db.execute(select(PrintAgent.last_report))).scalars():
        if isinstance(report, dict):
            codes.update(u for u in report.get("kiosk_units") or [] if isinstance(u, str) and u)
    pages = await station_pages.read_pages()
    codes.update(page.code for page in pages.by_id.values() if page.code)

    tables = list(
        (
            await db.execute(
                select(Workplace).where(
                    Workplace.is_active.is_(True)
                    | Workplace.id.in_(tablet_tables)
                    | Workplace.code.in_(codes)
                )
            )
        ).scalars()
    )
    counted = await station_touches.read_days([t.code for t in tables], days)

    def shown(table: Workplace) -> bool:
        if table.id in tablet_tables or table.code in codes:
            return True
        return table.is_active and any(
            d["touches"] or d["phone_opens"] for d in counted.get(table.code, [])
        )

    kept = sorted((t for t in tables if shown(t)), key=lambda t: (t.label_uk, t.code))
    return [{"code": t.code, "label": t.label_uk, "days": counted[t.code]} for t in kept]


async def list_station_pcs(db: AsyncSession) -> dict:
    """«Принтери → Принтери столів» («С-3»): the PCs and their printers only.

    The same PCs as «Пристрої», with the device list cut to what a holder of
    MANAGE_PRINTERS acts on: `new_printers`, every Godex present on the PC that
    no card holds -- the «Прикріпити» band. Keyboards, scanners and monitors
    are «Пристрої»'s, behind MANAGE_DEVICES.
    """
    printers = list((await db.execute(select(Printer).order_by(Printer.code))).scalars())
    pcs, loose = await _station_pcs(db, printers)
    for pc in pcs:
        devices = pc.pop("devices")
        pc["new_printers"] = [
            d
            for d in devices
            if d["kind"] == KIND_PRINTER and d["present"] and d["printer"] is None
        ]
    return {"pcs": pcs, "cards_without_pc": loose}


async def _station_pcs(db: AsyncSession, printers: list[Printer]) -> tuple[list[dict], list[dict]]:
    """Every PC with its cards and devices, and the station cards on no PC."""
    agents = list(
        (
            await db.execute(select(PrintAgent).order_by(PrintAgent.registered_at, PrintAgent.id))
        ).scalars()
    )
    devices = list((await db.execute(select(StationDevice))).scalars())
    tables = list((await db.execute(select(Workplace).order_by(Workplace.code))).scalars())

    tables_by_code = {t.code: t for t in tables}
    tables_by_printer: dict[int, list[Workplace]] = {}
    for table in tables:
        if table.printer_id is not None:
            tables_by_printer.setdefault(table.printer_id, []).append(table)
    cards = {p.id: p for p in printers}
    device_of_card = {d.printer_id: d for d in devices if d.printer_id is not None}
    devices_by_agent: dict[int, list[StationDevice]] = {}
    for row in devices:
        devices_by_agent.setdefault(row.agent_id, []).append(row)
    cards_by_agent: dict[int, list[Printer]] = {}
    for card in printers:
        if card.agent_id is not None:
            cards_by_agent.setdefault(card.agent_id, []).append(card)

    now = datetime.now(UTC)
    pcs = []
    for agent in agents:
        report = agent.last_report if isinstance(agent.last_report, dict) else {}
        # «ПГ-2»: a revoked PC that is on and asking, read from its last refusal.
        knock = await read_knock(agent.id) if agent.revoked_at is not None else None
        units = [u for u in report.get("kiosk_units") or [] if isinstance(u, str)]
        own_cards = cards_by_agent.get(agent.id, [])
        own_devices = sorted(devices_by_agent.get(agent.id, []), key=_device_order)
        pcs.append(
            {
                "agent_id": agent.id,
                "label_uk": agent.label_uk,
                "hostname": agent.hostname,
                "name": pc_name(agent),
                "address": agent.address,
                "agent_version": agent.agent_version,
                "reports_devices": reports_devices(agent.agent_version),
                "state": pc_state(agent, now),
                "last_seen_at": agent.last_seen_at,
                "registered_at": agent.registered_at,
                "registered_by_name": agent.registered_by_name,
                "enrolled_at": agent.enrolled_at,
                "revoked_at": agent.revoked_at,
                "revoked_by_name": agent.revoked_by_name,
                "knock": knock,
                "uptime_seconds": report.get("uptime_seconds"),
                "kiosk_units": [
                    {
                        "code": unit,
                        "label_uk": tables_by_code[unit].label_uk
                        if unit in tables_by_code
                        else None,
                    }
                    for unit in units
                ],
                "screens_open": _screens_open(units),
                "command": station_commands.status_of(agent.id, now),
                "printers": [
                    _card_dict(agent, card, device_of_card.get(card.id), tables_by_printer)
                    for card in own_cards
                ],
                "devices": [
                    _device_dict(
                        row,
                        cards.get(row.printer_id) if row.printer_id is not None else None,
                        tables_by_printer,
                    )
                    for row in own_devices
                ],
            }
        )

    # A station card whose PC was forgotten, or which the «С-2» migration cut
    # loose: it prints nowhere until a Godex is attached to it.
    loose = [
        {
            "code": p.code,
            "label_uk": p.label_uk,
            "workplaces": _tables(tables_by_printer.get(p.id, [])),
        }
        for p in printers
        if p.transport == TRANSPORT_AGENT and p.agent_id is None
    ]
    return pcs, loose


def _card_dict(
    agent: PrintAgent,
    card: Printer,
    device: StationDevice | None,
    tables: dict[int, list[Workplace]],
) -> dict:
    """One printer card on its PC: its probe word, and the node the 1.0 report named."""
    probe = agent_state(agent, device.present if device is not None else None)
    return {
        "code": card.code,
        "label_uk": card.label_uk,
        "is_active": card.is_active,
        "state": probe["state"],
        "device": probe["device"],
        "serial": device.serial if device is not None else card.usb_serial,
        "workplaces": _tables(tables.get(card.id, [])),
    }


# ==========================================
# MOVING A PC («О-4b», door 2)
# ==========================================


def _same_page(
    page: station_pages.Page, kiosk_id: str | Unsaid | None, code: str | None = None
) -> None:
    """«СК-29»: refuse a press made on a line that has changed since the admin read it.

    The identity is the kiosk cookie's the line was written under; the table
    is the one the bind button named. Either differing means the row the
    admin looked at is no longer this page, and the command would go to
    somebody else's device or the wrong table.

    «В-76»: fail closed. A press that names no identity, and a line written
    before beats carried one, are refused in a sentence rather than sent as a
    command nobody's next beat would take.
    """
    if isinstance(kiosk_id, Unsaid) or not page.identified:
        raise ValidationError(PAGE_STALE)
    if kiosk_id != page.kiosk_id:
        raise ValidationError(PAGE_CHANGED)
    if code is not None and code.strip().lower() != page.code:
        raise ValidationError(PAGE_CHANGED)


async def move_pc(
    db: AsyncSession,
    agent_id: int,
    to_code: str,
    actor: Worker,
    kiosk_id: str | Unsaid | None = UNSAID,
) -> dict:
    """«Перенести»: the page on this PC goes to another table on its next beat."""
    agent = await _load_agent(db, agent_id)
    page = await station_pages.page_at(agent.address)
    if page is None:
        raise ConflictError(station_pages.PAGE_NOT_SEEN)
    return await _move(db, page, to_code, actor, pc_name(agent), kiosk_id)


async def move_page(
    db: AsyncSession,
    device_id: str,
    to_code: str,
    actor: Worker,
    kiosk_id: str | Unsaid | None = UNSAID,
) -> dict:
    """The same move for a page no PC row matched («Сторінки без ПК у списку»)."""
    page = await station_pages.load_page(device_id)
    if page is None:
        raise NotFoundError(station_pages.NO_SUCH_PAGE)
    return await _move(db, page, to_code, actor, page.address or page.device_id[:12], kiosk_id)


@dataclass(frozen=True)
class _MoveWords:
    """The three table refusals of a move, in the words of what is being moved."""

    already_there: str
    table_off: str
    occupied: str


_PC_WORDS = _MoveWords(
    station_pages.ALREADY_THERE, station_pages.TABLE_OFF, station_pages.TABLE_OCCUPIED
)
_TABLET_WORDS = _MoveWords(
    station_tablets.MOVE_ALREADY_THERE,
    station_tablets.MOVE_TABLE_OFF,
    station_tablets.MOVE_OCCUPIED,
)


async def _refuse_move(
    db: AsyncSession, from_code: str | None, to_code: str, words: _MoveWords
) -> tuple[Workplace | None, Workplace, bool]:
    """The table refusals of a move, one copy for a PC and a tablet; the two tables if none.

    Both tables are checked for a person, the bench's rule: the target, because
    the screen would arrive on somebody else's work, and the one it leaves,
    because a person working there would lose the screen their scans go to.

    A target that is off is no longer a refusal («Я-19» D2): putting a device
    on a table is the decision that it works, so the table is switched on in
    the same press -- only once nothing else refuses -- and the third value
    says so, for the one journal line that names both. `words.table_off`
    stays for a page older than the server.
    """
    target = (
        await db.execute(select(Workplace).where(Workplace.code == to_code))
    ).scalar_one_or_none()
    if target is None:
        raise NotFoundError(NO_SUCH_TABLE)
    if target.code == from_code:
        raise ValidationError(words.already_there.format(label=target.label_uk))
    # A screen that knows no table yet («О-4c») leaves none, so only the target is asked.
    source = (
        (
            await db.execute(select(Workplace).where(Workplace.code == from_code))
        ).scalar_one_or_none()
        if from_code
        else None
    )
    for table in (source, target):
        if table is not None and await _held(db, table.id):
            raise ConflictError(words.occupied.format(label=table.label_uk), code="table_occupied")
    turned_on = production_service.switch_on(target)
    return source, target, turned_on


async def _move(
    db: AsyncSession,
    page: station_pages.Page,
    to_code: str,
    actor: Worker,
    label: str,
    kiosk_id: str | Unsaid | None = UNSAID,
) -> dict:
    """One refusal and one journal line for every door that moves a PC.

    «СК-29»: the move is addressed to the kiosk identity on the line, and
    refused with `PAGE_CHANGED` when the admin saw another one.
    """
    _same_page(page, kiosk_id)
    source, target, turned_on = await _refuse_move(db, page.code, to_code, _PC_WORDS)

    await station_pages.send_move(page.device_id, target.code, page.kiosk_id)
    switched = " і ввімкнув цей стіл" if turned_on else ""
    if page.code is None:
        _log(
            db,
            actor,
            f"Поставив ПК «{label}» за стіл «{target.label_uk}»{switched} (ПК ще не знав столу)",
        )
    else:
        was = source.label_uk if source is not None else page.code
        _log(
            db,
            actor,
            f"Переніс ПК «{label}» зі столу «{was}» на стіл «{target.label_uk}»{switched}",
        )
    await db.commit()
    if turned_on:
        await production_service.table_switched(target.code)
    await _repaint()
    logger.info(f"[ПРИСТРОЇ] {actor.full_name} moves PC {label}: {page.code} -> {target.code}")
    return {"device_id": page.device_id, "move_to": target.code}


async def move_tablet(
    db: AsyncSession,
    tablet_id: int,
    to_code: str,
    actor: Worker,
    kiosk_id: str | Unsaid | None = UNSAID,
) -> dict:
    """«Поставити на стіл…» / «Перенести на стіл…» on the tablet's row («СК-38»).

    The PC page's refusals: a tablet not on the line (`TABLET_ONLINE_WITHIN_SECONDS`,
    which is when its row stops saying «на зв'язку»), a command already on its
    way, the kiosk identity the admin saw («СК-29»), then the two tables.
    """
    tablet = await station_tablets.load_tablet(db, tablet_id)
    station_tablets.refuse_unless_ready(tablet)
    known, kid = station_tablets.known_kiosk(tablet.id)
    if isinstance(kiosk_id, Unsaid) or not known:
        raise ValidationError(PAGE_STALE)
    if kiosk_id != kid:
        raise ValidationError(TABLET_CHANGED)
    shown = await db.get(Workplace, tablet.workplace_id) if tablet.workplace_id else None
    source, target, turned_on = await _refuse_move(
        db, shown.code if shown is not None else None, to_code, _TABLET_WORDS
    )
    sent = await station_tablets.send_move(db, tablet, source, target, actor, turned_on=turned_on)
    if turned_on:
        await production_service.table_switched(target.code)
    return sent


# ==========================================
# THE SWAP («Щ-8», P-176 D6 option a, card «В-138»)
# ==========================================
# Where the picker finds a device of the same kind already at the table, the
# option offers «Поміняти місцями з «…»»: both moves, refused or sent together.
SWAP_NOT_SEATED = (
    "Поміняти місцями можна лише пристрій, що вже стоїть за столом - спершу поставте його за стіл."
)
SWAP_NOT_THERE = (
    "«{name}» уже не стоїть за столом «{label}» - оновіть сторінку «Пристрої» і спробуйте ще раз."
)
SWAP_ITSELF = "Пристрій не можна поміняти місцями з ним самим."
SWAP_UNIDENTIFIED = (
    "ПК «{name}» ще не назвав свою сторінку - його не можна поміняти місцями. "
    "Перенесіть його звичайним переносом."
)


async def _page_label(db: AsyncSession, page: station_pages.Page) -> str:
    """The PC's name the way «Пристрої» says it: the one agent at its address, else the address."""
    if page.address:
        agents = list(
            (await db.execute(select(PrintAgent).where(PrintAgent.address == page.address)))
            .scalars()
            .all()
        )
        if len(agents) == 1:
            return pc_name(agents[0])
    return page.address or page.device_id[:12]


async def swap_pages(
    db: AsyncSession,
    device_id: str,
    with_device_id: str,
    to_code: str,
    actor: Worker,
    kiosk_id: str | Unsaid | None = UNSAID,
) -> dict:
    """Swap two PCs' pages: this one goes to `to_code`, the one standing there comes here.

    Every refusal of both single moves is asked before anything is written:
    the stale-row check of the moved page («СК-29»), the other page still at
    `to_code` and identified, and `_refuse_move` both ways (a person at either
    table refuses). Then both commands in one Redis transaction
    (`station_pages.send_moves`) and both journal lines in one commit -- a
    failure of either write leaves both PCs where they are.
    """
    page = await station_pages.load_page(device_id)
    if page is None:
        raise NotFoundError(station_pages.NO_SUCH_PAGE)
    _same_page(page, kiosk_id)
    if page.code is None:
        raise ValidationError(SWAP_NOT_SEATED)
    other = await station_pages.load_page(with_device_id)
    if other is None:
        raise NotFoundError(station_pages.NO_SUCH_PAGE)
    if other.device_id == page.device_id:
        raise ValidationError(SWAP_ITSELF)
    label = await _page_label(db, page)
    other_label = await _page_label(db, other)
    target_label = (
        await db.execute(select(Workplace.label_uk).where(Workplace.code == to_code))
    ).scalar_one_or_none()
    if other.code != to_code:
        raise ConflictError(SWAP_NOT_THERE.format(name=other_label, label=target_label or to_code))
    if not other.identified:
        raise ConflictError(SWAP_UNIDENTIFIED.format(name=other_label))
    source, target, on_target = await _refuse_move(db, page.code, to_code, _PC_WORDS)
    assert source is not None  # noqa: S101 -- `page.code` named an existing table above
    _back_source, _back_target, on_source = await _refuse_move(db, to_code, source.code, _PC_WORDS)

    await station_pages.send_moves(
        [
            (page.device_id, target.code, page.kiosk_id),
            (other.device_id, source.code, other.kiosk_id),
        ]
    )
    for name, was, now, turned_on in (
        (label, source, target, on_target),
        (other_label, target, source, on_source),
    ):
        switched = " і ввімкнув цей стіл" if turned_on else ""
        _log(
            db,
            actor,
            f"Переніс ПК «{name}» зі столу «{was.label_uk}» на стіл «{now.label_uk}»{switched}",
        )
    await db.commit()
    for table, turned_on in ((target, on_target), (source, on_source)):
        if turned_on:
            await production_service.table_switched(table.code)
    await _repaint()
    logger.info(
        f"[ПРИСТРОЇ] {actor.full_name} swaps PCs {label} ({source.code}) "
        f"and {other_label} ({target.code})"
    )
    return {"swapped": [page.device_id, other.device_id], "codes": [target.code, source.code]}


async def swap_tablets(
    db: AsyncSession,
    tablet_id: int,
    with_tablet_id: int,
    to_code: str,
    actor: Worker,
    kiosk_id: str | Unsaid | None = UNSAID,
) -> dict:
    """Swap two tablets: this one goes to `to_code`, the one showing it comes here.

    `move_tablet`'s refusals for this tablet, `refuse_unless_ready` for the
    other (on the line, no command on its way), the other still at `to_code`,
    and `_refuse_move` both ways -- all before anything is written. Then
    `station_tablets.send_swap`: both journal lines in one commit, both
    commands into the box only after it.
    """
    tablet = await station_tablets.load_tablet(db, tablet_id)
    station_tablets.refuse_unless_ready(tablet)
    known, kid = station_tablets.known_kiosk(tablet.id)
    if isinstance(kiosk_id, Unsaid) or not known:
        raise ValidationError(PAGE_STALE)
    if kiosk_id != kid:
        raise ValidationError(TABLET_CHANGED)
    if with_tablet_id == tablet.id:
        raise ValidationError(SWAP_ITSELF)
    shown = await db.get(Workplace, tablet.workplace_id) if tablet.workplace_id else None
    if shown is None:
        raise ValidationError(SWAP_NOT_SEATED)
    other = await station_tablets.load_tablet(db, with_tablet_id)
    other_at = await db.get(Workplace, other.workplace_id) if other.workplace_id else None
    if other_at is None or other_at.code != to_code:
        target_label = (
            await db.execute(select(Workplace.label_uk).where(Workplace.code == to_code))
        ).scalar_one_or_none()
        raise ConflictError(
            SWAP_NOT_THERE.format(
                name=station_tablets.tablet_name(other), label=target_label or to_code
            )
        )
    station_tablets.refuse_unless_ready(other)
    source, target, on_target = await _refuse_move(db, shown.code, to_code, _TABLET_WORDS)
    assert source is not None  # noqa: S101 -- `shown` is the table the tablet stands at
    _back_source, _back_target, on_source = await _refuse_move(
        db, to_code, source.code, _TABLET_WORDS
    )
    sent = await station_tablets.send_swap(
        db,
        [(tablet, source, target, on_target), (other, target, source, on_source)],
        actor,
    )
    for table, turned_on in ((target, on_target), (source, on_source)):
        if turned_on:
            await production_service.table_switched(table.code)
    return sent


async def shell_act(
    db: AsyncSession,
    tablet_id: int,
    kind: str,
    actor: Worker,
    kiosk_id: str | Unsaid | None = UNSAID,
) -> dict:
    """«Відкрити планшет на 10 хвилин» / «Зняти кіоск» on the tablet's row (P-154 D2.2).

    Refused for a carrier that is not our shell (no page can open a tablet),
    for a tablet not on the line or with a command on its way, and for a kiosk
    identity other than the one the row showed («СК-29», as a move is): the
    order is addressed to that identity, and only the shell's own request
    under it takes the order. «Зняти кіоск» is refused while the tablet's
    last beat says it holds scans the server has not taken («СК-56»).
    """
    tablet = await station_tablets.load_tablet(db, tablet_id)
    if tablet_screen.carrier_of(tablet.app) != tablet_screen.CARRIER_SHELL:
        raise ConflictError(
            station_tablets.SHELL_ONLY.format(
                name=station_tablets.tablet_name(tablet), what=station_tablets.what_of(kind)
            )
        )
    station_tablets.refuse_unless_ready(tablet)
    known, kid = station_tablets.known_kiosk(tablet.id)
    if isinstance(kiosk_id, Unsaid) or not known:
        raise ValidationError(PAGE_STALE)
    if kiosk_id != kid:
        raise ValidationError(TABLET_CHANGED)
    # «СК-56», P-236a D4: a retired tablet is reset next, and the reset takes
    # the scans it still holds; it sends them by itself once the server answers.
    held = station_tablets.outbox_of(tablet.id)
    if kind == station_tablets.RETIRE_KIOSK and held > 0:
        raise ConflictError(
            station_tablets.RETIRE_HOLDS_SCANS.format(
                name=station_tablets.tablet_name(tablet), n=held
            )
        )
    return await station_tablets.send_shell(db, tablet, kind, actor)


async def bind_page(
    db: AsyncSession,
    device_id: str,
    actor: Worker,
    kiosk_id: str | Unsaid | None = UNSAID,
    code: str | None = None,
) -> dict:
    """«Закріпити за столом»: bind the page's kiosk cookie to the table it shows («СК-28»).

    A cookie minted before «СК-28», or unlocked anywhere but this table's lock
    card, is not bound to the table, and its backdated bench time is not
    believed there. The page's next beat takes a move to the table it already
    shows; that beat's answer re-mints the cookie bound to it (`pc_beat`), and
    the page, already home, stays where it is. No table to move away from, so
    no person's work is in the way.

    «СК-29»: addressed to the kiosk identity on the line; `PAGE_CHANGED` when
    the admin saw another identity, or the button named another table.
    """
    page = await station_pages.load_page(device_id)
    if page is None:
        raise NotFoundError(station_pages.NO_SUCH_PAGE)
    _same_page(page, kiosk_id, code)
    if page.code is None:
        raise ValidationError(PAGE_NO_TABLE)
    table = (
        await db.execute(select(Workplace).where(Workplace.code == page.code))
    ).scalar_one_or_none()
    if table is None:
        raise NotFoundError(NO_SUCH_TABLE)
    if page.bound_to == table.code:
        raise ValidationError(PAGE_ALREADY_BOUND.format(label=table.label_uk))

    label = page.address or page.device_id[:12]
    await station_pages.send_move(page.device_id, table.code, page.kiosk_id)
    _log(db, actor, f"Закріпив ПК «{label}» за столом «{table.label_uk}»")
    await db.commit()
    await _repaint()
    logger.info(f"[ПРИСТРОЇ] {actor.full_name} binds PC {label} to {table.code}")
    return {"device_id": page.device_id, "move_to": table.code}


async def _held(db: AsyncSession, workplace_id: int) -> bool:
    row = await db.execute(
        select(WorkplaceBinding.id).where(
            WorkplaceBinding.workplace_id == workplace_id, WorkplaceBinding.released_at.is_(None)
        )
    )
    return row.first() is not None


# ==========================================
# NAMES AND KINDS
# ==========================================


async def _load_agent(db: AsyncSession, agent_id: int) -> PrintAgent:
    agent = await db.get(PrintAgent, agent_id)
    if agent is None:
        raise NotFoundError(NO_SUCH_PC)
    return agent


async def _load_device(db: AsyncSession, device_id: int) -> StationDevice:
    row = await db.get(StationDevice, device_id)
    if row is None:
        raise NotFoundError(NO_SUCH_DEVICE)
    return row


async def rename_agent(db: AsyncSession, agent_id: int, label_uk: str, actor: Worker) -> dict:
    """The PC's name on the site. Empty gives the hostname back."""
    agent = await _load_agent(db, agent_id)
    was = pc_name(agent)
    label = _clean_label(label_uk)
    if label == agent.label_uk:
        return {"agent_id": agent.id, "label_uk": agent.label_uk, "name": was}
    agent.label_uk = label
    if label:
        _log(db, actor, f"Перейменував ПК «{was}» на «{label}»")
    else:
        _log(db, actor, f"Прибрав назву ПК «{was}» - показується ім'я комп'ютера")
    await db.commit()
    await _repaint()
    logger.info(f"[ПРИСТРОЇ] {actor.full_name} перейменував ПК «{was}» на «{pc_name(agent)}»")
    return {"agent_id": agent.id, "label_uk": agent.label_uk, "name": pc_name(agent)}


async def update_device(
    db: AsyncSession,
    device_id: int,
    label_uk: str | None,
    kind: str | None,
    actor: Worker,
) -> dict:
    """A device's name, and the one correction of its kind a person may make."""
    row = await _load_device(db, device_id)
    agent = await db.get(PrintAgent, row.agent_id)
    pc = pc_name(agent) if agent is not None else "?"
    was = device_label(row)
    notes: list[str] = []

    if kind is not None and kind != row.kind:
        if (row.kind, kind) not in _KIND_CHANGES:
            raise ValidationError(KIND_REFUSED)
        notes.append(f"позначив «{was}» як {KIND_WORDS[kind]} (було: {KIND_WORDS[row.kind]})")
        row.kind = kind
    if label_uk is not None:
        label = _clean_label(label_uk)
        if label != row.label_uk:
            row.label_uk = label
            notes.append(
                f"перейменував «{was}» на «{label}»"
                if label
                else f"прибрав назву «{was}» - показується назва виробника"
            )

    if notes:
        _log(db, actor, f"ПК «{pc}»: {'; '.join(notes)}")
        await db.commit()
        await _repaint()
    return {"id": row.id, "kind": row.kind, "label_uk": row.label_uk, "name": device_label(row)}


# ==========================================
# FORGETTING
# ==========================================


async def forget_device(db: AsyncSession, device_id: int, actor: Worker) -> None:
    """«Забути»: an absent row nobody's card depends on.

    A present device would be written back by the next poll, and an attached
    printer's row is how its card knows whether paper can come out.
    """
    row = await _load_device(db, device_id)
    label = device_label(row)
    if row.present:
        raise ConflictError(FORGET_PRESENT.format(label=label))
    if row.printer_id is not None:
        card = await db.get(Printer, row.printer_id)
        raise ConflictError(
            FORGET_ATTACHED.format(label=label, printer=card.label_uk if card else "?")
        )
    agent = await db.get(PrintAgent, row.agent_id)
    pc = pc_name(agent) if agent is not None else "?"
    await db.delete(row)
    _log(db, actor, f"Забув пристрій «{label}» ({KIND_WORDS.get(row.kind, row.kind)}) на ПК «{pc}»")
    await db.commit()
    await _repaint()


async def forget_agent(db: AsyncSession, agent_id: int, actor: Worker) -> None:
    """«Забути ПК»: revoked or never enrolled, and carrying no printer card.

    A live PC is revoked first -- forgetting is not the way to stop one, and
    the revoke is what the poll route refuses on. Its devices go with it
    (CASCADE); its journal lines stay.
    """
    agent = await _load_agent(db, agent_id)
    pc = pc_name(agent)
    if agent.key_hash is not None and agent.revoked_at is None:
        raise ConflictError(FORGET_LIVE_PC.format(pc=pc))
    labels = list(
        (
            await db.execute(
                select(Printer.label_uk).where(Printer.agent_id == agent.id).order_by(Printer.id)
            )
        ).scalars()
    )
    if labels:
        raise ConflictError(
            FORGET_PC_WITH_PRINTERS.format(pc=pc, labels=", ".join(f"«{x}»" for x in labels))
        )
    await db.delete(agent)
    _log(db, actor, f"Забув ПК «{pc}»")
    await db.commit()
    await _repaint()
    logger.info(f"[ПРИСТРОЇ] {actor.full_name} забув ПК «{pc}»")


async def forget_absent_devices(
    db: AsyncSession, days: int = DEVICE_FORGET_DAYS, now: datetime | None = None
) -> int:
    """The 03:10 step: rows absent for `days`, attached to no card.

    `days` is the «Зниклі пристрої столів» window since «Ш-5» (16.10.2026);
    `DEVICE_FORGET_DAYS` is what the migration seeded that window with.
    Does not commit -- the job that calls it does.
    """
    cutoff = (now or datetime.now(UTC)) - timedelta(days=days)
    result = await db.execute(
        delete(StationDevice).where(*forgettable(cutoff)).returning(StationDevice.id)
    )
    return len(result.scalars().all())


def forgettable(cutoff: datetime) -> tuple[Any, ...]:
    """The rows `forget_absent_devices` deletes, as a WHERE clause.

    Shared with the count on «Зберігання даних» («Ш-5»), so the number the card
    shows before the night is the number the night removes.
    """
    return (
        StationDevice.present.is_(False),
        StationDevice.printer_id.is_(None),
        StationDevice.absent_since < cutoff,
    )


# ==========================================
# «ДОДАТИ ПК» AND «ПРИКРІПИТИ»
# ==========================================


async def create_pc(db: AsyncSession, label_uk: str | None, actor: Worker) -> dict:
    """A PC row and the code that enrols its agent -- no printer, no roll.

    The printer comes when it is plugged in: the agent reports it, the panel
    offers «Прикріпити», and nobody types a serial. The code is shown once,
    here, and is not stored in readable form.
    """
    label = _clean_label(label_uk)
    agent = PrintAgent(
        label_uk=label,
        registered_at=datetime.now(UTC),
        registered_by_name=actor.full_name,
    )
    db.add(agent)
    await db.flush()
    named = f"«{label}»" if label else f"№{agent.id}"
    _log(db, actor, f"Додав ПК {named} і створив код реєстрації агента")
    await db.commit()
    # After the commit: a code minted for a row that then failed to save would
    # enrol nothing.
    code = await mint_enrollment_code(agent.id, actor.full_name)
    await _repaint()
    logger.info(f"[ПРИСТРОЇ] {actor.full_name} додав ПК {named}")
    return {
        "agent_id": agent.id,
        "enrollment_code": code,
        "expires_in_minutes": ENROLL_TTL_SECONDS // 60,
    }


async def _free_station_code(db: AsyncSession) -> str:
    """`st_<n>` with the smallest n no card holds."""
    taken = {
        int(match.group(1))
        for code in (
            await db.execute(select(Printer.code).where(Printer.code.like("st\\_%")))
        ).scalars()
        if (match := _STATION_CODE.match(code))
    }
    n = 1
    while n in taken:
        n += 1
    return f"st_{n}"


async def _adoptable(db: AsyncSession, card: Printer, device: StationDevice) -> bool:
    """Whether the table's existing card can simply become this printer's.

    A station card on the same PC, or on none, that no device row holds yet --
    the plant's `st_1_2` of 26.09.2026 is the case, made by the old
    «Додати принтер столу» before any Godex was plugged in and printing into
    MOCK since. Taking it over keeps its code, its roll and its journal,
    instead of refusing with «у столу вже є принтер» about a printer that does
    not exist.
    """
    if card.transport != TRANSPORT_AGENT:
        return False
    if card.agent_id is not None and card.agent_id != device.agent_id:
        return False
    held = (
        await db.execute(select(StationDevice.id).where(StationDevice.printer_id == card.id))
    ).scalar_one_or_none()
    return held is None


async def attach_printer_device(
    db: AsyncSession, device_id: int, workplace_id: int, roll: str, actor: Worker
) -> dict:
    """The one tap of «П-11»: a Godex the PC reported becomes the table's printer.

    Makes the card (`st_<n>`, the serial nobody typed, the roll's geometry) and
    points the table at it -- or takes over the table's existing card when it
    is a station card nobody's Godex holds yet.
    """
    if roll not in STATION_ROLLS:
        raise ValidationError(UNKNOWN_ROLL)
    device = await _load_device(db, device_id)
    if device.kind != KIND_PRINTER:
        raise ConflictError(NOT_A_PRINTER.format(kind=KIND_WORDS.get(device.kind, device.kind)))
    if device.printer_id is not None:
        held = await db.get(Printer, device.printer_id)
        raise ConflictError(ALREADY_ATTACHED.format(label=held.label_uk if held else "?"))
    agent = await _load_agent(db, device.agent_id)
    pc = pc_name(agent)
    if agent.revoked_at is not None:
        raise ConflictError(PC_REVOKED_ATTACH.format(pc=pc))
    workplace = await db.get(Workplace, workplace_id)
    if workplace is None:
        raise NotFoundError(NO_SUCH_TABLE)
    if workplace.station_kind != "assembly":
        raise ConflictError(TABLE_NOT_ASSEMBLY.format(label=workplace.label_uk))

    geometry = STATION_ROLLS[roll]
    serial = device.serial or ""
    adopted = False
    if workplace.printer_id is not None:
        card = await db.get(Printer, workplace.printer_id)
        if card is None or not await _adoptable(db, card, device):
            raise ConflictError(
                TABLE_HAS_PRINTER.format(
                    label=workplace.label_uk, printer=card.label_uk if card else "?"
                )
            )
        adopted = True
        card.agent_id = agent.id
        card.usb_serial = serial
        if (card.width_mm, card.height_mm) != (geometry["width_mm"], geometry["height_mm"]):
            for field, value in geometry.items():
                setattr(card, field, value)
    else:
        card = Printer(
            code=await _free_station_code(db),
            label_uk=f"Принтер столу «{workplace.label_uk}»"[:80],
            usb_serial=serial,
            # Never read for a station card -- the job names the printer by
            # serial and the PC finds the node -- and kept at the column's own
            # default so «Змінити принтер» does not see a change nobody made.
            device_fallback="MOCK",
            transport=TRANSPORT_AGENT,
            agent_id=agent.id,
            **geometry,
        )
        db.add(card)
        await db.flush()
        workplace.printer_id = card.id
    device.printer_id = card.id

    product = " ".join(w for w in (device.manufacturer, device.product) if w) or "Принтер"
    serial_note = f"серійний {serial}" if serial else "без серійного номера"
    verb = "Прикріпив до наявної картки" if adopted else "Прикріпив"
    _log(
        db,
        actor,
        f"{verb} {product} ({serial_note}) з ПК «{pc}» до столу «{workplace.label_uk}»: "
        f"картка {card.code}, рулон {roll} мм",
    )
    await db.commit()
    await refresh_printers(db)
    await _repaint()
    logger.info(
        f"[ПРИСТРОЇ] {actor.full_name} прикріпив принтер {serial or '?'} до столу "
        f"«{workplace.label_uk}» ({card.code})"
    )
    return {
        "printer_code": card.code,
        "printer_label": card.label_uk,
        "adopted": adopted,
        "workplace": {"code": workplace.code, "label_uk": workplace.label_uk},
    }
