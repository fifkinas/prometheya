"""«Змінити виріб»: packs moved to another article by hand, on the record («КЯ-14»).

The owner, 28.10.2026: a group leader and above opens a person's day, picks
one pack or several that were scanned under the wrong article, and changes
it, with a reason -- «ошибка кого-то и т. д.». The case that day: thirteen
packs made under PRO-3S6P-21700-50S-01 that were 6S3P, put right by a
programmer's SQL. Nothing changed `battery_units.battery_id` before this.

What a change is: `battery_units.battery_id` repointed and one
`unit_corrections` row per pack (the article before and after with their
names frozen, the reason, who and when), one journal line per batch, and the
floor's screens told to refresh. Nothing is recomputed: the board's wip and
ready, «надруковано» by article, the norms, the day percent, the balance and
an order's bar all read `battery_id` at read time, so they follow at the next
read. The serial encodes nothing (`core/serials.py`), so it stays valid; the
label it carries names the old article, and the dialog's last step offers to
print it again under the new one (`reprint_changed`).

A batch is checked pack by pack and committed in part: the packs that pass
are changed, the refused ones are listed with their sentence and left alone.
`preview=True` answers every pack's verdict and writes nothing. The refusals,
in the order they are asked: the pack is gone, its label was binned, its
order was shipped, it is already that article, the corrector made a step of
it himself (the twin of «Зарахувати скан собі не можна»), a maker of it is
not one of the corrector's people (`foreman_service.reaches`), a day it
earned somebody is already paid (every scan day and every debit day of the
pack, `core.credit.pack_lines`, for every person), its order has no line for
the new article, and its components were written off the shelf under the old
one («У-7», which has no reverse). A pack with a test verdict may be changed:
its timeline shows the change after the verdict.

The write is `UPDATE … SET battery_id = :to WHERE id = :id AND battery_id =
:from`: the article read is re-tested in the WHERE, so a change made by
somebody else between the read and the write loses here and is listed as
refused, rather than recorded as a move from an article the pack no longer
had.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from typing import Any, cast

from sqlalchemy import CursorResult, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from core.credit import pack_lines
from core.errors import ConflictError, NotFoundError, ValidationError
from core.printer_registry import PrinterRecord, printer_for
from core.stealth import mask_person
from core.timeutils import now_kyiv, to_kyiv
from database.models import (
    BatteryConfig,
    BatteryUnit,
    MaterialTransaction,
    PaidDay,
    Payout,
    Printer,
    ProductionOrder,
    ProductionOrderItem,
    StageEvent,
    UnitCorrection,
    Worker,
    Workplace,
)
from services import credit_reads, premium, production_service, unit_labels
from services.foreman_service import print_reach_of, reaches

# The reasons the dialog offers («КЯ-14»). The last one asks for the person's
# own words; the reason is stored as ONE text -- the label, or the label and
# the words after it.
UNIT_CHANGE_REASONS = (
    "Працівник обрав не той виріб",
    "Стіл стояв на іншому поточному виробі",
    "Змінено замовлення",
    "Інше…",
)

MAX_UNITS = 200
REASON_MIN, REASON_MAX = 5, 300
NAME_MAX = 120
# How many serials the journal line names before «…».
JOURNAL_SERIALS = 5

UNIT_CHANGE_NOTHING = "Оберіть хоча б один виріб."
UNIT_CHANGE_TOO_MANY = "За один раз можна змінити не більше 200 виробів. Розділіть на кілька разів."
UNIT_CHANGE_REASON_SHORT = "Напишіть причину зміни виробу — щонайменше 5 символів."
UNIT_CHANGE_REASON_LONG = "Причина зміни виробу — не довше 300 символів."
UNIT_CHANGE_NO_BATTERY = "Такої батареї немає в довіднику — виберіть картку зі списку."
UNIT_CHANGE_INACTIVE = (
    "Картку «{name}» знято з виробництва — виберіть іншу батарею або поверніть картку в довіднику."
)
UNIT_CHANGE_NONE_PASSED = "Жоден виріб не змінено. {first}"
# The refusals, one per pack.
UNIT_CHANGE_GONE = "Виріб з номером {serial} не знайдено — оновіть сторінку."
UNIT_CHANGE_DISCARDED = "Етикетку викинуто {date} — виріб не змінюють, поки її не повернуто."
UNIT_CHANGE_SHIPPED = "Виріб відвантажено із замовленням № {n} — його виріб уже не змінити."
UNIT_CHANGE_SAME = "Виріб уже цей — змінювати нічого."
UNIT_CHANGE_SELF = "Свої вироби змінює бригадир або керівник зміни."
UNIT_CHANGE_PAID_DAY = "{day} у {name} вже оплачено — зміна виробу змінила б оплачений день."
UNIT_CHANGE_ORDER = "Виріб у замовленні № {n} (вироби: {names}) — спочатку змініть замовлення."
UNIT_CHANGE_WRITTEN_OFF = (
    "Комплектацію списано зі складу за старим виробом — спочатку поверніть її на складі."
)
UNIT_CHANGE_RACED = "Виріб щойно змінив інший — оновіть сторінку й перегляньте ще раз."
REPRINT_GONE = "Виріб з номером {serial} не знайдено — оновіть сторінку."
REPRINT_DISCARDED = "Етикетку {serial} викинуто — її не передруковують."
# «КЯ-14» review: a pack nobody is named on is nobody's section, so only the
# plant-wide reach may move it -- failing open let any senior change it.
UNIT_CHANGE_NO_MAKER = (
    "Виконавця цього виробу в обліку не визначено — змінити його може лише керівник усього заводу."
)
REPRINT_NOT_CHANGED = (
    "Виріб {serial} не змінювали — передрук після зміни виробу лише для змінених виробів."
)
REPRINT_NOT_YOURS = (
    "Виріб {serial} змінив інший — передрукувати етикетки після зміни може той, хто її зробив."
)
REPRINT_REFUSED = "Виріб {serial}: {detail}"
REPRINT_PRINTER_INACTIVE = (
    "Принтер «{label}» вимкнено в «Принтери та формати» — оберіть інший принтер."
)


def _clean_reason(reason: str | None) -> str:
    text = " ".join((reason or "").split())
    if len(text) < REASON_MIN:
        raise ValidationError(UNIT_CHANGE_REASON_SHORT)
    if len(text) > REASON_MAX:
        raise ValidationError(UNIT_CHANGE_REASON_LONG)
    return text


def _clean_serials(serials: list[str]) -> list[str]:
    seen: dict[str, None] = {}
    for raw in serials:
        seen.setdefault(production_service._clean_serial(raw), None)
    if not seen:
        raise ValidationError(UNIT_CHANGE_NOTHING)
    if len(seen) > MAX_UNITS:
        raise ValidationError(UNIT_CHANGE_TOO_MANY)
    return list(seen)


def _frozen(name: str) -> str:
    """A card's name fits the record's VARCHAR(120); the plant's longest is 30."""
    return name[:NAME_MAX]


async def change_options(db: AsyncSession) -> dict[str, Any]:
    """What the dialog offers: the active cards, the reasons, the printers.

    The cards are the assembly picker's (`station_batteries`, active ones with
    the «Ж-8» colour); `current_battery_id` is the plant-wide current one,
    marked «поточний». The printers are «Столи»'s list, behind this right
    rather than MANAGE_PRODUCTION, because a senior who changes a pack prints
    its label again.
    """
    settings = await production_service.ensure_settings(db)
    printers = await production_service.list_table_printers(db)
    return {
        "batteries": [
            {
                "id": int(card["id"]),
                "name": card["name"],
                "display_name": card["display_name"],
                "color": card["color"],
            }
            for card in await production_service.station_batteries(db)
        ],
        "current_battery_id": settings.current_battery_id,
        "reasons": list(UNIT_CHANGE_REASONS),
        "printers": printers["printers"],
        "fallback_label": printers["fallback_label"],
    }


class _Context:
    """What one batch reads once: the corrector's reach and the target card."""

    def __init__(self, actor: Worker, reach: Any, posts: set[str], target: BatteryConfig):
        self.actor = actor
        self.reach = reach
        self.posts = posts
        self.target = target


async def _paid_refusal(
    db: AsyncSession, ctx: _Context, history: list[Any], people: dict[int, Worker]
) -> str | None:
    """The earliest paid day the pack earned anybody a line on, as a sentence.

    Every line the pack's history earns -- each first scan and redo on its own
    day, each debit on the day its defect was found (`core.credit.pack_lines`)
    -- is weighed by its article's norm, so a change moves every one of them.
    Paid is the reading `production_service._assert_days_unpaid` uses: a
    `paid_days` line of a payout, neither voided, or a live premium line
    («ПР-1», `premium.premium_paid_day`).
    """
    pairs: set[tuple[int, date]] = {
        (line.worker_id, to_kyiv(line.at).date()) for line in pack_lines(history)
    }
    pairs |= {
        (event.worker_id, to_kyiv(event.scanned_at).date())
        for event in history
        if event.worker_id is not None
    }
    if not pairs:
        return None
    rows = (
        await db.execute(
            select(PaidDay.worker_id, PaidDay.work_date)
            .join(Payout, Payout.id == PaidDay.payout_id)
            .where(
                PaidDay.worker_id.in_(sorted({w for w, _ in pairs})),
                PaidDay.work_date.in_(sorted({d for _, d in pairs})),
                PaidDay.voided_at.is_(None),
                Payout.voided_at.is_(None),
            )
            .order_by(PaidDay.work_date, PaidDay.worker_id)
        )
    ).all()
    for worker_id, work_date in rows:
        if worker_id is None or (worker_id, work_date) not in pairs:
            continue
        person = people.get(worker_id) or await db.get(Worker, worker_id)
        name = mask_person(ctx.actor, person)["full_name"] if person is not None else "—"
        return UNIT_CHANGE_PAID_DAY.format(day=f"{work_date:%d.%m.%Y}", name=name)
    found = await premium.premium_paid_day(db, pairs)
    if found is not None:
        worker_id, day, receipt = found
        person = people.get(worker_id) or await db.get(Worker, worker_id)
        name = mask_person(ctx.actor, person)["full_name"] if person is not None else "—"
        return premium.paid_day_refusal(day, receipt, name)
    return None


async def _maker_refusal(
    db: AsyncSession, ctx: _Context, history: list[Any], people: dict[int, Worker]
) -> str | None:
    """Whether the pack's makers are the corrector's people; fills `people`.

    One's own pack is refused at any rank, and every named maker must be in
    reach (`foreman_service.reaches`). Fails closed: a pack with no named
    maker -- every event bound to nobody -- or with a maker whose card cannot
    be read is nobody's section, so only a plant-wide reach may act on it.
    """
    maker_ids = list(dict.fromkeys(e.worker_id for e in history if e.worker_id is not None))
    if ctx.actor.id in maker_ids:
        return UNIT_CHANGE_SELF
    unknown = not maker_ids
    for worker_id in maker_ids:
        person = await db.get(Worker, worker_id)
        if person is None:
            unknown = True
            continue
        people[worker_id] = person
        if not reaches(ctx.actor, person, ctx.reach, ctx.posts):
            return production_service.CORRECTION_OFF_SECTION.format(
                name=mask_person(ctx.actor, person)["full_name"]
            )
    if unknown and ctx.reach.kind != "plant":
        return UNIT_CHANGE_NO_MAKER
    return None


async def _refusal(db: AsyncSession, ctx: _Context, unit: BatteryUnit) -> str | None:
    """Why this pack may not move to `ctx.target`, or None when it may."""
    if unit.current_stage == "discarded" or unit.discarded_at is not None:
        when = to_kyiv(unit.discarded_at).strftime("%d.%m.%Y") if unit.discarded_at else "—"
        return UNIT_CHANGE_DISCARDED.format(date=when)
    order = await db.get(ProductionOrder, unit.order_id) if unit.order_id is not None else None
    if order is not None and order.shipped_at is not None:
        return UNIT_CHANGE_SHIPPED.format(n=order.id)
    if unit.battery_id == ctx.target.id:
        return UNIT_CHANGE_SAME

    history = await credit_reads.unit_history(db, unit.id)
    people: dict[int, Worker] = {}
    refused = await _maker_refusal(db, ctx, history, people)
    if refused is not None:
        return refused
    paid = await _paid_refusal(db, ctx, history, people)
    if paid is not None:
        return paid

    if order is not None:
        lines = (
            await db.execute(
                select(ProductionOrderItem.battery_id, BatteryConfig.name)
                .join(BatteryConfig, BatteryConfig.id == ProductionOrderItem.battery_id)
                .where(ProductionOrderItem.order_id == order.id)
                .order_by(ProductionOrderItem.position, ProductionOrderItem.id)
            )
        ).all()
        if ctx.target.id not in {battery_id for battery_id, _ in lines}:
            names = ", ".join(dict.fromkeys(name for _, name in lines)) or "—"
            return UNIT_CHANGE_ORDER.format(n=order.id, names=names)

    written_off = (
        await db.execute(
            select(func.count())
            .select_from(MaterialTransaction)
            .where(
                MaterialTransaction.unit_id == unit.id,
                MaterialTransaction.tx_type == "AUTO_SPEND",
            )
        )
    ).scalar_one()
    if written_off:
        return UNIT_CHANGE_WRITTEN_OFF
    return None


async def _retarget(db: AsyncSession, unit_id: int, from_id: int, to_id: int) -> bool:
    """Move one pack, re-testing the article read; False when somebody moved it first.

    The session's own copy of the pack follows (the default synchronisation),
    so a read later in the same session sees the article it has now.
    """
    result = cast(
        CursorResult[Any],
        await db.execute(
            update(BatteryUnit)
            .where(BatteryUnit.id == unit_id, BatteryUnit.battery_id == from_id)
            .values(battery_id=to_id)
        ),
    )
    return bool(result.rowcount)


async def _default_printer(db: AsyncSession, unit_id: int) -> int | None:
    """The printer of the table the pack was first scanned at (its assembly), or None.

    None is «that table has no printer of its own»: the plant-wide machine
    prints for it, as `production_service._printer_for_table` answers.
    """
    return (
        await db.execute(
            select(Workplace.printer_id)
            .join(StageEvent, StageEvent.workplace_id == Workplace.id)
            .where(StageEvent.unit_id == unit_id)
            .order_by(StageEvent.scanned_at, StageEvent.id)
            .limit(1)
        )
    ).scalar_one_or_none()


async def change_battery(
    db: AsyncSession,
    actor: Worker,
    serials: list[str],
    to_battery_id: int,
    reason: str | None,
    *,
    preview: bool,
) -> dict[str, Any]:
    """Move packs to another article, pack by pack, on the record («КЯ-14»).

    Refused as a whole: no pack named, more than 200, a reason under five or
    over three hundred characters (the schema says five too,
    `ck_unit_corrections_reason`), a card that does not exist or is out of
    production. Otherwise every pack is answered: `ok` with no `detail`, or
    refused with its sentence (the module docstring lists them). With
    `preview` nothing is written. Without it the packs that pass are moved,
    each with its `unit_corrections` row, the batch gets one journal line and
    the `production` topic its signal; a batch where none passes is refused
    with the first pack's sentence, so a screen cannot report it done.
    `default_printer_id` is the table printer of the first pack moved, for the
    reprint step.
    """
    clean = _clean_serials(serials)
    text = _clean_reason(reason)
    target = await db.get(BatteryConfig, to_battery_id)
    if target is None:
        raise NotFoundError(UNIT_CHANGE_NO_BATTERY)
    if not target.is_active:
        raise ConflictError(UNIT_CHANGE_INACTIVE.format(name=target.name))
    reach, posts = await print_reach_of(db, actor)
    ctx = _Context(actor, reach, posts, target)

    units = {
        unit.serial: unit
        for unit in (
            await db.execute(select(BatteryUnit).where(BatteryUnit.serial.in_(clean)))
        ).scalars()
    }
    names = await production_service._battery_names(db, [u.battery_id for u in units.values()])

    rows: list[dict[str, Any]] = []
    moved: list[BatteryUnit] = []
    from_names: dict[str, None] = {}
    moment = now_kyiv()
    for serial in clean:
        unit = units.get(serial)
        if unit is None:
            rows.append(
                {
                    "serial": serial,
                    "from_battery_name": None,
                    "ok": False,
                    "detail": UNIT_CHANGE_GONE.format(serial=serial),
                }
            )
            continue
        from_id = unit.battery_id
        from_name = names.get(from_id, "—")
        detail = await _refusal(db, ctx, unit)
        if detail is None and not preview:
            if await _retarget(db, unit.id, from_id, target.id):
                db.add(
                    UnitCorrection(
                        unit_id=unit.id,
                        from_battery_id=from_id,
                        from_battery_name=_frozen(from_name),
                        to_battery_id=target.id,
                        to_battery_name=_frozen(target.name),
                        reason=text,
                        corrected_at=moment,
                        corrected_by_id=actor.id,
                        corrected_by_name=_frozen(actor.full_name),
                    )
                )
                moved.append(unit)
                from_names.setdefault(from_name, None)
            else:
                detail = UNIT_CHANGE_RACED
        rows.append(
            {
                "serial": serial,
                "from_battery_name": from_name,
                "ok": detail is None,
                "detail": detail,
            }
        )

    result: dict[str, Any] = {
        "preview": preview,
        "to_battery_id": target.id,
        "to_battery_name": target.name,
        "rows": rows,
        "changed": 0 if preview else len(moved),
        "default_printer_id": None,
    }
    if preview:
        return result
    if not moved:
        first = next((row["detail"] for row in rows if row["detail"]), UNIT_CHANGE_NOTHING)
        raise ConflictError(UNIT_CHANGE_NONE_PASSED.format(first=first))

    named = [unit.serial for unit in moved]
    listed = ", ".join(named[:JOURNAL_SERIALS]) + ("…" if len(named) > JOURNAL_SERIALS else "")
    sources = ", ".join(f"«{name}»" for name in from_names)
    production_service._journal(
        db,
        actor,
        f"Змінено виріб {len(moved)} шт ({listed}): з {sources} на «{target.name}»; "
        f"причина: {text}",
    )
    result["default_printer_id"] = await _default_printer(db, moved[0].id)
    await db.commit()
    await production_service._notify(["production"], "unit_changed")
    return result


async def _chosen_printer(db: AsyncSession, printer_id: int | None) -> PrinterRecord | None:
    """The machine the reprint step chose; None is the plant-wide one."""
    if printer_id is None:
        return None
    row = await db.get(Printer, printer_id)
    if row is None:
        raise NotFoundError(production_service.PRINTER_NOT_FOUND)
    if not row.is_active:
        raise ConflictError(REPRINT_PRINTER_INACTIVE.format(label=row.label_uk))
    try:
        return printer_for(str(row.code))
    except KeyError as exc:
        raise NotFoundError(production_service.PRINTER_NOT_FOUND) from exc


async def _reprint_refusal(
    db: AsyncSession, actor: Worker, reach: Any, posts: set[str], unit: BatteryUnit
) -> str | None:
    """Why the reprint step may not print this pack's label, or None."""
    serial = unit.serial
    if unit.current_stage == "discarded" or unit.discarded_at is not None:
        return REPRINT_DISCARDED.format(serial=serial)
    order = await db.get(ProductionOrder, unit.order_id) if unit.order_id is not None else None
    if order is not None and order.shipped_at is not None:
        return REPRINT_REFUSED.format(serial=serial, detail=UNIT_CHANGE_SHIPPED.format(n=order.id))
    authors = set(
        (
            await db.execute(
                select(UnitCorrection.corrected_by_id).where(UnitCorrection.unit_id == unit.id)
            )
        ).scalars()
    )
    if actor.id not in authors:
        return (REPRINT_NOT_YOURS if authors else REPRINT_NOT_CHANGED).format(serial=serial)
    target = await db.get(BatteryConfig, unit.battery_id)
    assert target is not None  # noqa: S101 — battery_id is RESTRICT, NOT NULL
    history = await credit_reads.unit_history(db, unit.id)
    refused = await _maker_refusal(db, _Context(actor, reach, posts, target), history, {})
    if refused is not None:
        return REPRINT_REFUSED.format(serial=serial, detail=refused)
    return None


async def reprint_changed(
    db: AsyncSession, actor: Worker, serials: list[str], printer_id: int | None
) -> dict[str, Any]:
    """Print the moved packs' labels again under the article they have now («КЯ-14»).

    The dialog's last step, «Передрукувати для «B»?». The same serials, each dated with the day its pack was made
    (`unit_labels.queue_unit_labels`, as «Передрук» does), on the printer the
    person chose -- the dialog proposes the one of the table the first pack
    was assembled at -- or the plant-wide one for None. Each pack gets a
    `reprint` event with nobody's name and source `manual` («з панелі»), and
    the batch one journal line.

    The same per-pack gate as the change (the review of 31.10.2026): only a
    pack this person changed himself -- a `unit_corrections` row of his, at any
    time -- since the reprint is the tail of his own change; a binned label or
    a shipped order's pack is refused, and so is a maker out of his reach,
    with the change's fail-closed rule for a pack nobody is named on. A
    printer switched off in «Принтери та формати» is refused too.
    """
    clean = _clean_serials(serials)
    units = {
        unit.serial: unit
        for unit in (
            await db.execute(select(BatteryUnit).where(BatteryUnit.serial.in_(clean)))
        ).scalars()
    }
    reach, posts = await print_reach_of(db, actor)
    for serial in clean:
        unit = units.get(serial)
        if unit is None:
            raise NotFoundError(REPRINT_GONE.format(serial=serial))
        refused = await _reprint_refusal(db, actor, reach, posts, unit)
        if refused is not None:
            raise ConflictError(refused)
    printer = await _chosen_printer(db, printer_id)

    groups: dict[tuple[int, date], list[str]] = defaultdict(list)
    for serial in clean:
        unit = units[serial]
        groups[(unit.battery_id, to_kyiv(unit.created_at).date())].append(serial)
    label = ""
    unprinted: list[str] = []
    detail: str | None = None
    batteries: dict[str, None] = {}
    for (battery_id, made_on), group in groups.items():
        battery = await db.get(BatteryConfig, battery_id)
        assert battery is not None  # noqa: S101 — battery_id is RESTRICT, NOT NULL
        run = await unit_labels.queue_unit_labels(db, group, battery, made_on, printer)
        label = run.printer_label
        unprinted += run.unprinted
        detail = detail or run.detail
        batteries.setdefault(battery.name, None)

    moment = now_kyiv()
    for serial in clean:
        unit = units[serial]
        db.add(
            StageEvent(
                unit_id=unit.id,
                stage="reprint",
                pass_no=unit.rework_pass,
                worker_id=None,
                specialization_code=None,
                workplace_id=None,
                scanned_at=moment,
                source="manual",
            )
        )
    listed = ", ".join(clean[:JOURNAL_SERIALS]) + ("…" if len(clean) > JOURNAL_SERIALS else "")
    production_service._journal(
        db,
        actor,
        f"Передруковано етикетки після зміни виробу: {len(clean)} шт ({listed}) для "
        + ", ".join(f"«{name}»" for name in batteries)
        + f" на «{label}»",
    )
    await db.commit()
    await production_service._notify(["production"], "units")
    return {
        "requested": len(clean),
        "printer_label": label,
        "unprinted": unprinted,
        "detail": detail,
    }
