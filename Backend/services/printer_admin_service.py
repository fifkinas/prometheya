"""Editing the printer cards and the label-to-printer assignment.

This is the screen behind the owner's «выбирать принтер, на который это печатать»
(19.08.2026), and behind adding a roll size without a deploy. It is
`role_service` again, for a different table and with a different failure mode:
a wrong permission bundle produces a 403 somebody complains about, while a wrong
printer card produces battery labels on the roll of worker stickers — discovered
by whoever comes to collect them.

So the guards here are about what cannot be undone from the shop floor:

- **`code` is immutable.** It is the key `label_kinds.printer_code` points at,
  the key `core/printer_registry.BUILTIN_PRINTERS` falls back to, and the key
  four `printer_for_kind` call sites pass by literal. Renaming it would be a
  silent reassignment.
- **A machine a label kind still points at cannot be deleted.** The FK is
  RESTRICT, so this holds against a hand-written DELETE too; what this module
  adds is a Ukrainian sentence instead of a constraint name.
- **Every write refreshes the registry**, so the next print job reads the new
  card rather than the one cached at startup.
- **Every write is logged to `AdminActionLog`** with the old value in the text.
  A roll that suddenly prints 30 mm wide is a question of «who changed what»,
  and the answer has to survive the person not remembering.
"""

import asyncio
import ipaddress
import re
from datetime import UTC, datetime
from typing import Protocol

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from core.errors import ConflictError, NotFoundError, ValidationError
from core.label_layout_registry import active_layout
from core.logger import logger
from core.netpolicy import FACTORY_NETWORKS
from core.printer_registry import (
    BUILTIN_PRINTERS,
    PRINT_MODE_PICTURE,
    UNIT_QR_KIND,
    PrintMode,
    printer_for,
    refresh_printers,
)
from database.models import (
    AdminActionLog,
    BatteryConfig,
    LabelKind,
    LabelRun,
    PrintAgent,
    Printer,
    Worker,
    Workplace,
)
from services import label_layout_admin
from services.label_layouts import BATTERY_SMALL_KIND, BOX_KIND
from services.label_render import LabelRow, TitleSetting
from services.print_agent_service import (
    ENROLL_TTL_SECONDS,
    agent_state,
    mint_enrollment_code,
    pc_name,
)
from services.printer_service import (
    TRANSPORT_AGENT,
    TRANSPORT_TCP,
    card_rows,
    drawn_kind,
    name_fit_line,
    network_probe,
    probe_printer,
    scan_attached_printers,
)

# Latin lowercase, like a role code and for the same reason: `printer_for_kind`
# is called with string literals, and the Ukrainian name lives in `label_uk`.
CODE_PATTERN = re.compile(r"^[a-z][a-z0-9_]{1,39}$")


class PrinterDraft(Protocol):
    """What `create_printer` reads off the request model.

    A Protocol rather than the Pydantic class from `api/routers/admin.py`:
    routers import services, so a service importing a router would close the
    circle. This states the shape without owning it.
    """

    code: str
    label_uk: str
    usb_serial: str
    device_fallback: str
    width_mm: int
    height_mm: int
    gap_mm: int
    darkness: int
    speed: int
    is_active: bool
    graphic_invert: bool
    print_mode: PrintMode

    def model_dump(self) -> dict: ...


class PrinterPatch(Protocol):
    """The same shape for an edit, where every field may be absent.

    `None` means «не чіпати» throughout. `code` is not here at all: renaming
    it would silently reassign every label kind pointing at the old one.
    """

    label_uk: str | None
    usb_serial: str | None
    device_fallback: str | None
    address: str | None
    width_mm: int | None
    height_mm: int | None
    gap_mm: int | None
    darkness: int | None
    speed: int | None
    is_active: bool | None
    graphic_invert: bool | None
    print_mode: PrintMode | None

    def model_dump(self) -> dict: ...


# What the geometry may be. These are not opinions about printing — they are the
# range in which a typo is still a roll rather than a mistake nobody notices:
# ^W300 on a 30 mm roll silently prints one label across ten.
LIMITS = {
    "width_mm": (10, 200),
    "height_mm": (10, 200),
    "gap_mm": (0, 20),
    "darkness": (0, 20),
    "speed": (1, 10),
}


def _printer_dict(printer: Printer, kinds: list[LabelKind], probe: dict | None = None) -> dict:
    return {
        "code": printer.code,
        "label_uk": printer.label_uk,
        "usb_serial": printer.usb_serial,
        "device_fallback": printer.device_fallback,
        "width_mm": printer.width_mm,
        "height_mm": printer.height_mm,
        "gap_mm": printer.gap_mm,
        "darkness": printer.darkness,
        "speed": printer.speed,
        "is_active": printer.is_active,
        "graphic_invert": printer.graphic_invert,
        # «НЛ-1a»: «text» (resident fonts) or «picture» (drawn by the server).
        "print_mode": printer.print_mode,
        # «usb», «agent» or «tcp» -- the panel draws them differently, because a
        # station printer has no device this server can be asked about, and a
        # network one is found by its address («Т-3»).
        "transport": printer.transport,
        "address": printer.address,
        # Batch «О», item «О-7»: the state the machine reports about itself,
        # and when it was read. NULL in both means «ніколи не читали», which
        # is a different fact from «unknown» («спитали, мовчить») -- a fresh
        # install must not look broken.
        "condition": printer.last_condition,
        "condition_at": (
            printer.last_condition_at.isoformat() if printer.last_condition_at else None
        ),
        # Shipped with the code: its card exists in the image as a floor, so a
        # wiped table still prints. The panel greys deletion out for these.
        "is_builtin": printer.code in BUILTIN_PRINTERS,
        # What would stop a deletion, named rather than counted: «Коробка» is
        # what the director needs to move first.
        "label_kinds": [k.label_uk for k in kinds if k.printer_code == printer.code],
        # Where the bytes would actually go if somebody pressed print now —
        # see `printer_service.probe_printer` for why the panel has to say it
        # out loud. Absent on the editing routes, which answer with the row
        # they just wrote and probe nothing.
        **({"probe": probe} if probe else {}),
    }


async def _saved_dict(db: AsyncSession, printer: Printer, kinds: list[LabelKind]) -> dict:
    """The card just written, with the layouts already saved for its roll («П-9b»).

    A layout made ahead for a roll no card held prints from this card's first
    label; the form's save says so instead of leaving it to be found on a sticker.
    """
    return {
        **_printer_dict(printer, kinds),
        "layouts_on_roll": await label_layout_admin.layouts_on_roll(
            db, printer.width_mm, printer.height_mm
        ),
    }


async def _load_printer(db: AsyncSession, code: str) -> Printer:
    """The row itself, because the callers below edit it."""
    row = (await db.execute(select(Printer).where(Printer.code == code))).scalar_one_or_none()
    if row is None:
        raise NotFoundError(f"Принтер «{code}» не знайдено")
    return row


async def _load_label_kind(db: AsyncSession, code: str) -> LabelKind:
    """Same as `_load_printer`, for the assignment table."""
    row = (await db.execute(select(LabelKind).where(LabelKind.code == code))).scalar_one_or_none()
    if row is None:
        raise NotFoundError(f"Тип наклейки «{code}» не знайдено")
    return row


def _layout_active(kind: LabelKind, printers: list[Printer]) -> bool:
    """Whether a saved «П-9» layout is active for the kind on its printer's roll (N4)."""
    printer = next((p for p in printers if p.code == kind.printer_code), None)
    if printer is None:
        return False
    return active_layout(kind.code, printer.width_mm, printer.height_mm) is not None


def _label_kind_dict(kind: LabelKind, printers: list[Printer]) -> dict:
    """One assignment as the panel shows it, with its «Малюнком» switch («НЛ-1b»)."""
    return {
        "code": kind.code,
        "label_uk": kind.label_uk,
        "printer_code": kind.printer_code,
        "drawn": bool(kind.drawn),
        "layout_active": _layout_active(kind, printers),
    }


async def list_printers(db: AsyncSession) -> dict:
    """Every machine and every assignment, as the panel edits them.

    Read from the tables rather than from the registry cache, for the reason
    `list_roles` gives: this is the screen somebody just saved on, and it has to
    show what was saved.

    `attached_unbound` rides along in the same answer. The owner, 29.08.2026,
    about a GODEX the office had just plugged in — «подключены, но не привязаны»,
    and «на них мы не можем ничего автоматически печатать». `/printers/discover`
    already knew both, but only when somebody pressed «Знайти новий принтер» —
    and nobody presses a button to find out about a machine they do not yet know
    is invisible. One answer and one cache entry, so a card and the ghost beside
    it can never disagree about what is plugged in.
    """
    printers = list((await db.execute(select(Printer).order_by(Printer.code))).scalars().all())
    kinds = list(
        (await db.execute(select(LabelKind).order_by(LabelKind.position, LabelKind.code)))
        .scalars()
        .all()
    )
    # One probe per machine, off the event loop: each one stats up to ten
    # /sys entries (invariant 21). Three printers, so this is a handful of
    # syscalls on a screen that is opened by hand.
    #
    # A station printer is not stated at all: its device node is on that
    # table's PC, and a /sys entry on this server would answer about the wrong
    # machine. Its presence is the agent's own last poll instead -- read once
    # for the whole list, because a query per card would make the screen's cost
    # grow with the number of tables the plant adds.
    agent_ids = {p.agent_id for p in printers if p.agent_id is not None}
    agents: dict[int, PrintAgent] = {}
    if agent_ids:
        agents = {
            a.id: a
            for a in (
                await db.execute(select(PrintAgent).where(PrintAgent.id.in_(agent_ids)))
            ).scalars()
        }
    probes = [
        agent_state(agents.get(p.agent_id) if p.agent_id is not None else None)
        if p.transport == TRANSPORT_AGENT
        else network_probe(p)
        if p.transport == TRANSPORT_TCP
        else await asyncio.to_thread(probe_printer, str(p.usb_serial), str(p.device_fallback))
        for p in printers
    ]
    return {
        "printers": [
            _printer_dict(p, kinds, probe) for p, probe in zip(printers, probes, strict=True)
        ],
        "label_kinds": [_label_kind_dict(k, printers) for k in kinds],
        "attached_unbound": await discover_new_printers(db),
    }


# The stickers that carry a card's name («НЛ-3b»): the spec label, the unit
# label, the small battery sticker and the box.
NAME_KINDS = ("battery_spec", UNIT_QR_KIND, BATTERY_SMALL_KIND, BOX_KIND)
# What counts as «не влазить» on the printers page: the estimate's warning
# (text mode) and the engine's refusal (either mode).
_OVERFLOW_STATES = ("warn", "refused")


async def name_fit_by_printer(db: AsyncSession) -> dict[str, list[dict[str, object]]]:
    """`{printer code: [{id, name}]}` -- the active cards whose name may not fit there («НЛ-3b»).

    A printer that carries no name sticker is absent; one where everything
    fits answers an empty list. The script `name_fit_report.py` reads this.
    """
    found, _cures = await name_fit_report(db)
    return found


async def name_fit_report(
    db: AsyncSession,
) -> tuple[dict[str, list[dict[str, object]]], dict[str, str]]:
    """The overflowing cards per printer, and per printer the cure the line offers («НЛ-4», F2).

    The cure is `draw` where a name kind that a card overflows still prints by
    the printer's font and «Друкувати малюнком» can switch it (`draw_names`),
    `layout` where every such kind is held by a saved «П-9» layout (the line
    says so and offers nothing). No entry where only drawn kinds overflow: the
    engine itself refused those, and no switch cures that.

    Four bounded reads, whatever the size of the catalogue: the printers'
    kinds, the tables that own a printer (their unit labels print on it), the
    active cards and their characteristic lines (which bound how large the
    spec sticker sets a name). The layouts themselves run in a thread (invariant 21).
    """
    plan = await _name_kind_plan(db)
    cards = [
        (row.id, row.name, TitleSetting(row.label_title_break, row.label_title_font))
        for row in (
            await db.execute(
                select(
                    BatteryConfig.id,
                    BatteryConfig.name,
                    BatteryConfig.label_title_break,
                    BatteryConfig.label_title_font,
                )
                .where(BatteryConfig.is_active.isnot(False))
                .order_by(BatteryConfig.name, BatteryConfig.id)
            )
        ).all()
    ]
    rows = await card_rows(db, [card_id for card_id, _name, _title in cards])
    return await asyncio.to_thread(_overflow_names, plan, cards, rows)


async def _name_kind_plan(db: AsyncSession) -> dict[str, list[str]]:
    """`{printer code: [name kinds]}`: the name stickers each printer prints.

    A kind's own printer (`label_kinds.printer_code`), and the unit label on
    every printer an active table owns -- a station prints its unit labels
    on the table's machine, whatever the kind's row points at.
    """
    kinds = (await db.execute(select(LabelKind.code, LabelKind.printer_code))).all()
    table_printers = set(
        (
            await db.execute(
                select(Printer.code)
                .join(Workplace, Workplace.printer_id == Printer.id)
                .where(Workplace.is_active.is_(True))
                .distinct()
            )
        )
        .scalars()
        .all()
    )
    plan: dict[str, list[str]] = {}
    for code, printer_code in kinds:
        if code in NAME_KINDS and printer_code:
            plan.setdefault(str(printer_code), []).append(str(code))
    for printer_code in table_printers:
        on = plan.setdefault(str(printer_code), [])
        if UNIT_QR_KIND not in on:
            on.append(UNIT_QR_KIND)
    return plan


CURE_DRAW = "draw"
CURE_LAYOUT = "layout"


def _overflow_names(
    plan: dict[str, list[str]],
    cards: list[tuple[int, str, TitleSetting]],
    rows: dict[int, list[LabelRow]],
) -> tuple[dict[str, list[dict[str, object]]], dict[str, str]]:
    found: dict[str, list[dict[str, object]]] = {}
    cures: dict[str, str] = {}
    for code, kinds in plan.items():
        try:
            printer = printer_for(code)
        except KeyError:
            continue
        names: list[dict[str, object]] = []
        by_font: set[str] = set()
        for card_id, name, title in cards:
            over = [
                kind
                for kind in kinds
                if name_fit_line(kind, name, printer, title, rows.get(card_id))[0]
                in _OVERFLOW_STATES
            ]
            if over:
                names.append({"id": card_id, "name": name})
                by_font.update(kind for kind in over if not drawn_kind(kind, printer))
        found[code] = names
        if by_font:
            held = all(
                active_layout(kind, printer.width_mm, printer.height_mm) is not None
                for kind in by_font
            )
            cures[code] = CURE_LAYOUT if held else CURE_DRAW
    return found, cures


async def discover_new_printers(db: AsyncSession) -> list[dict[str, str]]:
    """USB printers plugged in right now that no card describes yet.

    Only the unknown ones: the three machines already on cards are not news,
    and a list that repeated them would make the one serial worth copying
    indistinguishable from the noise. An empty answer is a real answer —
    nothing new is attached — and the panel says so rather than guessing.
    """
    known = set((await db.execute(select(Printer.usb_serial))).scalars().all())
    attached = await asyncio.to_thread(scan_attached_printers)
    return [p for p in attached if p["serial"] not in known]


def _check_geometry(values: dict) -> None:
    for field, (low, high) in LIMITS.items():
        value = values.get(field)
        if value is None:
            continue
        if not low <= value <= high:
            raise ValidationError(f"Значення «{field}» має бути від {low} до {high}")


async def _log(db: AsyncSession, actor: Worker, action: str, description: str) -> None:
    db.add(AdminActionLog(admin_name=actor.full_name, action_type=action, description=description))


async def create_printer(db: AsyncSession, data: PrinterDraft, actor: Worker) -> dict:
    """Add a machine, or a second roll size on a machine that has one."""
    code = (data.code or "").strip().lower()
    if not CODE_PATTERN.match(code):
        raise ValidationError("Код принтера — латиниця, малими літерами, від 2 символів")

    exists = (await db.execute(select(Printer).where(Printer.code == code))).scalar_one_or_none()
    if exists:
        raise ConflictError(f"Принтер з кодом «{code}» вже існує")

    _check_geometry(data.model_dump())
    printer = Printer(
        code=code,
        label_uk=data.label_uk.strip(),
        usb_serial=data.usb_serial.strip(),
        device_fallback=data.device_fallback.strip() or "MOCK",
        width_mm=data.width_mm,
        height_mm=data.height_mm,
        gap_mm=data.gap_mm,
        darkness=data.darkness,
        speed=data.speed,
        is_active=data.is_active,
        graphic_invert=data.graphic_invert,
        print_mode=data.print_mode,
    )
    db.add(printer)
    await _log(
        db,
        actor,
        "Створення",
        f"Додав принтер «{printer.label_uk}» ({code}), рулон "
        f"{printer.width_mm}x{printer.height_mm} мм, серійний {printer.usb_serial}",
    )
    await db.commit()
    await refresh_printers(db)
    logger.info(f"[ПРИНТЕРИ] {actor.full_name} додав принтер «{printer.label_uk}»")
    return await _saved_dict(db, printer, [])


async def update_printer(db: AsyncSession, code: str, data: PrinterPatch, actor: Worker) -> dict:
    """Edit one card. An omitted field is left exactly as it was."""
    printer = await _load_printer(db, code)

    patch = {k: v for k, v in data.model_dump().items() if v is not None}
    _check_geometry(patch)

    changes = []
    for field, value in patch.items():
        current = getattr(printer, field)
        if isinstance(value, str):
            value = value.strip()
            # A network card has no device at all («Т-3»): its empty field
            # stays empty instead of turning into the emulation.
            if field == "device_fallback" and not value and printer.transport != TRANSPORT_TCP:
                value = "MOCK"
            # An empty serial is the stored truth for a station printer and a
            # mistake for a server one: without it nothing finds the device.
            if field == "usb_serial" and not value and printer.transport == "usb":
                raise ValidationError(
                    "Серійний номер USB порожній — без нього сервер не знайде принтер. "
                    "Візьміть його з самотесту принтера."
                )
        if current == value:
            continue
        if field in {"usb_serial", "device_fallback"} and printer.transport == "agent":
            raise ValidationError(
                "Принтер столу підключений через агент — пристрій обирає ПК столу, не сервер."
            )
        if field in {"usb_serial", "device_fallback"} and printer.transport == TRANSPORT_TCP:
            raise ValidationError(NETWORK_HAS_NO_USB)
        if field == "address":
            if printer.transport != TRANSPORT_TCP:
                raise ValidationError(ADDRESS_ONLY_NETWORK)
            value = check_network_address(value)
            await _refuse_taken_address(db, value, printer.code)
        if current == value:
            continue
        changes.append(f"{field}: {current} -> {value}")
        setattr(printer, field, value)

    if not changes:
        kinds = list((await db.execute(select(LabelKind))).scalars().all())
        return _printer_dict(printer, kinds)

    await _log(
        db,
        actor,
        "Зміна",
        f"Змінив принтер «{printer.label_uk}» ({code}): {'; '.join(changes)}",
    )
    await db.commit()
    await refresh_printers(db)
    logger.info(f"[ПРИНТЕРИ] {actor.full_name} змінив «{printer.label_uk}»: {'; '.join(changes)}")

    kinds = list((await db.execute(select(LabelKind))).scalars().all())
    return await _saved_dict(db, printer, kinds)


async def delete_printer(db: AsyncSession, code: str, actor: Worker) -> None:
    """Remove a machine nothing prints on and nothing has printed on."""
    printer = await _load_printer(db, code)

    if code in BUILTIN_PRINTERS:
        # Deleting it would not remove it: `printer_for` falls back to the map
        # in the image, so the row would come back as a card nobody can edit.
        raise ConflictError(
            f"Принтер «{printer.label_uk}» вбудований — його можна вимкнути, але не видалити"
        )

    users = list(
        (await db.execute(select(LabelKind).where(LabelKind.printer_code == code))).scalars().all()
    )
    if users:
        names = ", ".join(f"«{k.label_uk}»" for k in users)
        raise ConflictError(f"Спочатку переназначте наклейки на інший принтер: {names}")

    # «Ш-3» (the owner, 16.10.2026: «ничего не удаляется»): a machine the
    # print history names is switched off, not deleted. `label_runs` keeps the
    # code as text (no foreign key — models.py), so the database would let the
    # card go; this is what stops it, and the sentence names the repair.
    runs = int(
        (
            await db.execute(select(func.count(LabelRun.id)).where(LabelRun.printer_code == code))
        ).scalar_one()
        or 0
    )
    if runs:
        raise ConflictError(
            f"Є записи історії з принтером «{printer.label_uk}» (запусків друку: {runs}): "
            "вимкніть його замість видалення"
        )

    # Since «С-2» the PC is its own row and outlives a card: deleting the card
    # of a station printer leaves an enrolled PC where it was, on «Пристрої»,
    # with the Godex back among its unattached devices. A PC nobody ever
    # enrolled that carried only this card is the row «Додати принтер столу»
    # made with it before «С-3» retired that button, and goes with it --
    # nothing holds a key for it.
    agent = await db.get(PrintAgent, printer.agent_id) if printer.agent_id else None
    label = printer.label_uk
    await db.delete(printer)
    await db.flush()
    if agent is not None and agent.key_hash is None:
        others = (
            await db.execute(select(Printer.id).where(Printer.agent_id == agent.id).limit(1))
        ).scalar_one_or_none()
        if others is None:
            await db.delete(agent)
    await _log(db, actor, "Видалення", f"Видалив принтер «{label}» ({code})")
    await db.commit()
    await refresh_printers(db)
    logger.info(f"[ПРИНТЕРИ] {actor.full_name} видалив принтер «{label}»")


# =============================================================================
# Station printers and their agents («М-1», 17.09.2026)
# =============================================================================

# The three rolls the plant has. A station printer is created from one of them
# rather than from nine free fields, because the person creating it is standing
# in an office naming a table, not measuring paper -- and the «З-0» printer day
# is what decides which one the unit label wants. 30x20 is the badge roll and,
# since «М-14» gave the unit label its tight layout, the owner's choice for it
# (19.09.2026), which is why it is the dialog's first entry.
#
# Gap, darkness and speed are per roll, copied from the machine that already
# runs that paper in the server room (`BUILTIN_PRINTERS`): the badge roll is
# fed and burnt differently from the two bigger ones, and one shared default
# would have created every 30x20 station printer with the other rolls' numbers.
# «Змінити принтер» is there for the exception.
STATION_ROLLS = {
    "30x20": {"width_mm": 30, "height_mm": 20, "gap_mm": 2, "darkness": 12, "speed": 5},
    "58x40": {"width_mm": 58, "height_mm": 40, "gap_mm": 3, "darkness": 12, "speed": 4},
    "65x20": {"width_mm": 65, "height_mm": 20, "gap_mm": 3, "darkness": 12, "speed": 4},
}

UNKNOWN_ROLL = "Невідомий рулон. Оберіть 30x20, 58x40 або 65x20."
TABLE_NOT_ASSEMBLY = "Власний принтер ставлять лише столу складання — це стіл «{label}»."
TABLE_HAS_PRINTER = "У стола «{label}» уже є принтер «{printer}». Спершу відʼєднайте його."
NO_SUCH_AGENT = "Такого агента принтера немає."
AGENT_ALREADY_REVOKED = "Цього агента вже відкликано."
# «ПГ-2»: no stored key, or nothing to undo.
AGENT_NOT_RESTORABLE = "Цей ПК не зареєстровано — видайте новий код."

# «Т-3» (03.10.2026): the printer on the network.
NETWORK_ADDRESS_RULE = (
    "Адреса принтера має бути IPv4-адресою в мережі заводу ({networks}) — тією, яку "
    "роутер закріпив за принтером. Її видно на самотесті принтера."
)
ADDRESS_TAKEN = "Адресу {address} уже має принтер «{label}»."
ADDRESS_ONLY_NETWORK = (
    "Адреса є лише в мережевого принтера — цей підключений по USB або через ПК столу."
)
NETWORK_HAS_NO_USB = "Мережевий принтер знаходять за адресою, не за USB — змініть адресу."


def _printer_subnets() -> list[ipaddress.IPv4Network]:
    """The plant's own IPv4 ranges a printer may stand in.

    FACTORY_LAN_CIDRS is the source, minus what no printer is: loopback (the
    test suite's and the developer's), link-local, and the router's public
    address the hairpin brings in as a single host. What is left is the floor.
    """
    return [
        net
        for net in FACTORY_NETWORKS
        if isinstance(net, ipaddress.IPv4Network)
        and net.is_private
        and not net.is_loopback
        and not net.is_link_local
    ]


def check_network_address(text: str | None) -> str:
    """An address the server may open a socket to, or the sentence that says why not.

    Decided here and not in a CHECK (the census of 27.09.2026, the SSRF line):
    a holder of MANAGE_PRINTERS must not be able to point the server's socket
    at anything but a machine on the plant's own network -- not the server
    itself, not the router's public side, not the internet.
    """
    subnets = _printer_subnets()
    rule = NETWORK_ADDRESS_RULE.format(networks=", ".join(str(n) for n in subnets) or "—")
    try:
        address = ipaddress.IPv4Address((text or "").strip())
    except ValueError as exc:
        raise ValidationError(rule) from exc
    for net in subnets:
        if address in net and address not in (net.network_address, net.broadcast_address):
            return str(address)
    raise ValidationError(rule)


async def _refuse_taken_address(db: AsyncSession, address: str, code: str | None = None) -> None:
    holder = (await db.execute(select(Printer).where(Printer.address == address))).scalars().first()
    if holder is not None and holder.code != code:
        raise ConflictError(ADDRESS_TAKEN.format(address=address, label=holder.label_uk))


async def create_network_printer(
    db: AsyncSession, label_uk: str, address: str, roll: str, actor: Worker
) -> dict:
    """A Godex on the network, its card and its roll -- «Додати мережевий принтер».

    No discovery on the wire: a Godex answers no broadcast, so the address is
    typed off the printer's self-test page and fixed on the router. The card
    says within twenty seconds whether anything answers there (the poller),
    and «Тестовий друк» proves it on paper. The table is attached the way any
    table printer is, on «Столи».
    """
    geometry = STATION_ROLLS.get(roll)
    if geometry is None:
        raise ValidationError(UNKNOWN_ROLL)
    clean = check_network_address(address)
    await _refuse_taken_address(db, clean)
    from services.device_admin import _free_station_code

    code = await _free_station_code(db)
    label = (label_uk or "").strip() or f"Мережевий принтер {clean}"
    printer = Printer(
        code=code,
        label_uk=label,
        usb_serial="",
        device_fallback="",
        transport=TRANSPORT_TCP,
        address=clean,
        is_active=True,
        graphic_invert=False,
        **geometry,
    )
    db.add(printer)
    await _log(
        db,
        actor,
        "Створення",
        f"Додав мережевий принтер «{label}» ({code}), адреса {clean}, рулон {roll}",
    )
    await db.commit()
    await refresh_printers(db)
    logger.info(f"[ПРИНТЕРИ] {actor.full_name} додав мережевий принтер «{label}» ({clean})")
    return _printer_dict(printer, [], network_probe(printer))


async def _agent_label(db: AsyncSession, agent: PrintAgent) -> str:
    """The PC and its printers, as a journal line names them.

    For example `ПК «station-1» (принтер «Принтер столу «Збирання 1»»)`.

    The printers are named because the question a journal line answers is
    «which table stopped printing», and the PC's name alone does not say it.
    """
    labels = list(
        (
            await db.execute(
                select(Printer.label_uk).where(Printer.agent_id == agent.id).order_by(Printer.id)
            )
        ).scalars()
    )
    tail = f" (принтер {', '.join(f'«{x}»' for x in labels)})" if labels else ""
    return f"ПК «{pc_name(agent)}»{tail}"


async def _load_agent(db: AsyncSession, agent_id: int) -> PrintAgent:
    agent = await db.get(PrintAgent, agent_id)
    if agent is None:
        raise NotFoundError(NO_SUCH_AGENT)
    return agent


async def revoke_agent(db: AsyncSession, agent_id: int, actor: Worker) -> dict:
    """Stop this station printing until somebody enrols it again.

    The row survives the revocation and keeps its hash: the poll route refuses
    on `revoked_at`, not on a missing key, and that is what lets the same row be
    re-enrolled with a new code instead of losing who registered it and when.
    """
    agent = await _load_agent(db, agent_id)
    if agent.revoked_at is not None:
        raise ConflictError(AGENT_ALREADY_REVOKED)
    # Both halves or neither: the CHECK refuses a revocation that names nobody.
    agent.revoked_at = datetime.now(UTC)
    agent.revoked_by_name = actor.full_name
    label = await _agent_label(db, agent)
    await _log(db, actor, "Принтери", f"Відкликав агента {label}")
    await db.commit()
    logger.info(f"[ПРИНТЕРИ] {actor.full_name} відкликав агента {label}")
    return {"agent_id": agent.id, "revoked_at": agent.revoked_at}


async def restore_agent(db: AsyncSession, agent_id: int, actor: Worker) -> dict:
    """«Повернути ПК» («ПГ-2», P-168 D4): a revoked PC trusted again, its key unchanged.

    The same right as the revoke, and no confirmation on the screen: the press
    is undone by «Відкликати», and the journal names who pressed. It re-trusts
    only a key the plant itself issued, usable only over https from the plant's
    LAN; a key believed leaked is answered by «Зареєструвати знову» instead.

    The notice stamp goes with the revocation, so a silence after the return is
    told again as a new one.
    """
    agent = await _load_agent(db, agent_id)
    if agent.key_hash is None or agent.revoked_at is None:
        raise ConflictError(AGENT_NOT_RESTORABLE)
    # Both halves or neither: the CHECK pairs them.
    agent.revoked_at = None
    agent.revoked_by_name = None
    agent.offline_notified_at = None
    label = await _agent_label(db, agent)
    await _log(db, actor, "Принтери", f"Повернув агента {label}")
    await db.commit()
    logger.info(f"[PRINTERS] {actor.full_name} restored agent {agent.id}")
    return {"agent_id": agent.id}


async def new_enrollment_code(db: AsyncSession, agent_id: int, actor: Worker) -> dict:
    """A fresh code for the same row -- the re-enrolment path after a revoke.

    Same row on purpose: the history of this PC is its journal lines, not a
    pile of dead rows, and the printers pointing at it keep pointing at it.
    Enrolling with this code clears the revocation and writes the new hash.
    """
    agent = await _load_agent(db, agent_id)
    label = await _agent_label(db, agent)
    await _log(db, actor, "Принтери", f"Створив код реєстрації агента {label}")
    await db.commit()
    code = await mint_enrollment_code(agent.id, actor.full_name)
    logger.info(f"[ПРИНТЕРИ] {actor.full_name} створив код реєстрації агента {label}")
    return {
        "agent_id": agent.id,
        "enrollment_code": code,
        "expires_in_minutes": ENROLL_TTL_SECONDS // 60,
    }


# Why «Малюнком» cannot be turned on («НЛ-1b», N1 and N4). The panel shows the
# same two sentences under the switch before anybody presses it.
DRAWN_NEEDS_PICTURE = "Спершу перемкніть принтер на «Малюнок (рівні поля)»."
DRAWN_LAYOUT_WINS = "Діє збережений макет — він друкується шрифтом принтера."


async def set_label_kind_drawn(db: AsyncSession, code: str, drawn: bool, actor: Worker) -> dict:
    """Turn one kind's «Малюнком» on or off («НЛ-1b», N1).

    On is refused while the kind's printer is on «Шрифт принтера» and while a
    saved layout is active for the kind on that roll (a saved layout prints by
    the printer's font, N4). Off is never refused: it is the rollback.
    Journalled like every other change on «Принтери та формати».
    """
    kind = await _load_label_kind(db, code)
    printer = await _load_printer(db, kind.printer_code)
    if drawn and not kind.drawn:
        if printer.print_mode != PRINT_MODE_PICTURE:
            raise ValidationError(DRAWN_NEEDS_PICTURE)
        if active_layout(kind.code, printer.width_mm, printer.height_mm) is not None:
            raise ValidationError(DRAWN_LAYOUT_WINS)
    if bool(kind.drawn) != drawn:
        kind.drawn = drawn
        how = "малюнком" if drawn else "шрифтом принтера"
        await _log(
            db,
            actor,
            "Зміна",
            f"Наклейки «{kind.label_uk}» на «{printer.label_uk}» тепер друкуються {how}",
        )
        await db.commit()
        await refresh_printers(db)
        logger.info(f"[PRINTERS] {actor.full_name}: label kind {kind.code} drawn={drawn}")
    return _label_kind_dict(kind, [printer])


DRAW_NAMES_NOTHING = "На цьому принтері немає наклейок із назвою, які друкуються шрифтом принтера."


def _picture_lines(printer: Printer, kinds: list[LabelKind]) -> list[str]:
    """Put `printer` on «Малюнок» and switch `kinds` on; the panel's own journal lines.

    The same two lines the card's save and the kind's switch write
    (`update_printer`, `set_label_kind_drawn`), so the journal reads one
    press of «Друкувати малюнком» or one birth exactly as the two clicks it
    stands for. Nothing is committed here.
    """
    lines: list[str] = []
    if printer.print_mode != PRINT_MODE_PICTURE:
        lines.append(
            f"Змінив принтер «{printer.label_uk}» ({printer.code}): "
            f"print_mode: {printer.print_mode} -> {PRINT_MODE_PICTURE}"
        )
        printer.print_mode = PRINT_MODE_PICTURE
    for kind in kinds:
        if not kind.drawn:
            kind.drawn = True
            lines.append(
                f"Наклейки «{kind.label_uk}» на «{printer.label_uk}» тепер друкуються малюнком"
            )
    return lines


async def draw_names(db: AsyncSession, code: str, actor: Worker) -> dict:
    """«Друкувати малюнком» under «Назви, що не влазять» («НЛ-4», F2).

    One request, one transaction: the printer goes to «Малюнок (рівні поля)»
    and every name kind it prints by its font gets «Малюнком» -- except a kind
    a saved «П-9» layout holds on this roll, which prints by the font whatever
    the switch says (N4). Nothing to switch is refused with the reason: the
    layout's sentence when a layout holds every such kind, otherwise that
    there is no such kind. The text path stays; turning a kind off on the
    panel is the rollback.
    """
    printer = await _load_printer(db, code)
    names = (await _name_kind_plan(db)).get(code, [])
    record = printer_for(code)
    by_font = [kind for kind in names if not drawn_kind(kind, record)]
    free = [
        kind for kind in by_font if active_layout(kind, printer.width_mm, printer.height_mm) is None
    ]
    if not free:
        raise ValidationError(DRAWN_LAYOUT_WINS if by_font else DRAW_NAMES_NOTHING)
    rows = list((await db.execute(select(LabelKind).where(LabelKind.code.in_(free)))).scalars())
    for line in _picture_lines(printer, rows):
        await _log(db, actor, "Зміна", line)
    await db.commit()
    await refresh_printers(db)
    logger.info(f"[PRINTERS] {actor.full_name}: {code} draws {', '.join(sorted(free))}")
    kinds = list((await db.execute(select(LabelKind))).scalars().all())
    return {
        **_printer_dict(printer, kinds),
        "drawn_kinds": sorted(free),
    }


async def _born_carrying_names(db: AsyncSession, printer: Printer, kind: LabelKind) -> bool:
    """Whether `kind` is the first sticker on a server card and a name kind («НЛ-4», F1).

    A card is created with no kind on it (`create_printer`); it «is added
    with a name kind on it» when the first kind it receives is one. A table
    printer -- a station card on a PC's agent, a network card (made for a
    table, `create_network_printer`), or any card a table owns -- is born as
    it always was, on the printer's font: the unit label's run time at a
    station is the bench's question (N6), not this one.
    """
    if kind.code not in NAME_KINDS or printer.transport in (TRANSPORT_AGENT, TRANSPORT_TCP):
        return False
    others = await db.scalar(
        select(func.count())
        .select_from(LabelKind)
        .where(LabelKind.printer_code == printer.code, LabelKind.code != kind.code)
    )
    if others:
        return False
    owned = await db.scalar(
        select(func.count()).select_from(Workplace).where(Workplace.printer_id == printer.id)
    )
    return not owned


async def assign_label_kind(db: AsyncSession, code: str, printer_code: str, actor: Worker) -> dict:
    """Send one kind of sticker to a different machine.

    The whole point of the table: «выбирать принтер, на который это печатать»
    without a deploy. Refusing an inactive machine here is what makes the
    «Активний» switch mean something at the moment it matters, rather than at
    the moment somebody presses print.
    """
    kind = await _load_label_kind(db, code)

    printer = await _load_printer(db, printer_code)
    if not printer.is_active:
        raise ValidationError(f"Принтер «{printer.label_uk}» вимкнений — увімкніть його спочатку")

    was = kind.printer_code
    if was == printer_code:
        return {"code": kind.code, "label_uk": kind.label_uk, "printer_code": kind.printer_code}

    # «НЛ-4», F1: asked before the move, while the card still holds what it held.
    born = await _born_carrying_names(db, printer, kind)
    kind.printer_code = printer_code
    await _log(
        db,
        actor,
        "Зміна",
        f"Наклейки «{kind.label_uk}» тепер друкуються на «{printer.label_uk}» (було {was})",
    )
    if born:
        # A saved layout on this roll keeps the kind on the font (N4), so its
        # switch would be refused; the card itself is still born on «Малюнок».
        held = active_layout(kind.code, printer.width_mm, printer.height_mm) is not None
        for line in _picture_lines(printer, [] if held else [kind]):
            await _log(db, actor, "Зміна", line)
    await db.commit()
    await refresh_printers(db)
    logger.info(f"[ПРИНТЕРИ] {actor.full_name}: «{kind.label_uk}» -> «{printer.label_uk}»")
    return {"code": kind.code, "label_uk": kind.label_uk, "printer_code": kind.printer_code}
