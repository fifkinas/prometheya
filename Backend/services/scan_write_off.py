"""The write-off by scan («У-7», plan «Batch У», 02.10.2026).

The foreman's book has a writer that spends the stock: a shift's submitted
output is multiplied by each article's bill of material and taken off the shelf
(`foreman_service._charge_shift_for_output`). It runs only on a submit that
carries output, and no client sends any — the panel's close sends
`work_logs: []` and output goes in through `POST /shift/{id}/log`, which charges
nothing — so in practice the shelf moves by hand only (read 05.10.2026). With
`warehouse_settings.auto_spend_by_scan` on, the `assembled` scan writes it off:
the pack exists the moment it is scanned at assembly, and its components are
committed to it then.

Four rules decide the shape:

- **The two writers never run together.** While the switch is on, the book's
  writer returns early and says so in the journal; while it is off, nothing
  here runs. The book's path is kept, not deleted, so the switch goes back.
  Switching it off mid-day leaves the packs assembled after it written off by
  nobody, because the book's writer is never reached (above). The card on
  «Склад» says so beside the switch.
- **A pack writes off once.** Any `AUTO_SPEND` row already carrying the unit's
  id ends it: a rework writes no second `assembled` event, and a repeat that
  somehow did would find its own rows. A printed label is not a pack, and a
  defect gives nothing back — the components went into the pack.
- **A short shelf never aborts a scan.** `ck_materials_stock_non_negative`
  would turn a write-off past zero into an IntegrityError inside the scan's
  transaction, and a pack that exists must be counted whatever the book says.
  The row takes what the shelf holds and names the rest
  («списано 3 з 4 шт — на складі 3»); the station's result line repeats it,
  because the shelf being wrong is news the person at the bench can act on.
- **Each material row is locked in id order** (`FOR UPDATE`), the order the
  book's writer updates in, so a scan and a submit cannot deadlock over two
  reels.
- **The default warehouse's shelf** («Ж-4a»). The scan names no warehouse, so
  it takes from the default one, and «на складі» is that shelf, not the total.
  The movement itself goes through `warehouse_ledger.apply` — the SQL form
  with the balance test, never the read-modify-write this module did before;
  the clamp above it is what keeps that test from ever refusing.

The rows carry `unit_id` (which reel a defective pack's strip came from) and
`order_id` from the pack (what the order's stock answer counts as already
taken, `order_stock._written_off`).
"""

from __future__ import annotations

import logging
from collections import defaultdict
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from core.errors import ValidationError
from core.timeutils import KYIV_TZ, today_kyiv
from database.models import (
    AdminActionLog,
    BatterySpec,
    BatteryUnit,
    Material,
    MaterialTransaction,
    WarehouseSettings,
    Worker,
)
from services import warehouse_ledger
from services.order_stock import quantity_words

logger = logging.getLogger(f"prometheya.{__name__}")

ZERO = Decimal(0)

# How far back «Списано за сканами» reads. A week is what the stock forecast
# reads too (`stock_prediction`), and what a person compares a day against.
SUMMARY_DAYS_MAX = 31

SKIP_JOURNAL = "Списання за сканами увімкнено — книга бригадира склад не списує (зміна #{shift})"

# Who a scan write-off names when the scan carried nobody (a pack scanned
# from a station with no worker signed in).
SCAN_ACTOR = "Сканування на збиранні"


async def _settings(db: AsyncSession) -> WarehouseSettings:
    """The one row, created on first read (the migration seeds it; a test base may not)."""
    row = await db.get(WarehouseSettings, 1)
    if row is None:
        row = WarehouseSettings(id=1, auto_spend_by_scan=False)
        db.add(row)
        await db.flush()
    return row


async def auto_spend_on(db: AsyncSession) -> bool:
    row = await db.get(WarehouseSettings, 1)
    return bool(row is not None and row.auto_spend_by_scan)


async def settings_view(db: AsyncSession) -> dict[str, Any]:
    row = await _settings(db)
    return {"auto_spend_by_scan": row.auto_spend_by_scan}


async def set_auto_spend(db: AsyncSession, on: bool, actor: Worker) -> dict[str, Any]:
    """Flip the switch, with one journal row naming who did it."""
    row = await _settings(db)
    if row.auto_spend_by_scan != on:
        row.auto_spend_by_scan = on
        db.add(
            AdminActionLog(
                admin_name=actor.full_name,
                action_type="Склад",
                description=(
                    "Увімкнено списання комплектуючих за скануванням на збиранні; "
                    "книга бригадира склад більше не списує"
                    if on
                    else "Вимкнено списання за скануванням; склад знову списує книга бригадира"
                ),
            )
        )
    await db.commit()
    return {"auto_spend_by_scan": row.auto_spend_by_scan}


def skip_journal(shift_id: int, foreman_name: str) -> AdminActionLog:
    """The book's writer says why it took nothing, once per submit."""
    return AdminActionLog(
        admin_name=foreman_name,
        action_type="Склад",
        description=SKIP_JOURNAL.format(shift=shift_id),
    )


async def write_off_unit(
    db: AsyncSession, unit: BatteryUnit, actor: Worker | None = None
) -> list[str]:
    """Take one pack's components off the shelf; the sentences for what was short.

    Runs inside the scan's transaction and commits nothing. Answers `[]` when
    the switch is off, when the pack has already been written off, and when
    the article has no bill of material. `actor` is the person whose scan it
    was, written on each row; without one the row says «Сканування на збиранні».
    """
    if not await auto_spend_on(db):
        return []
    already = await db.scalar(
        select(func.count())
        .select_from(MaterialTransaction)
        .where(
            MaterialTransaction.unit_id == unit.id,
            MaterialTransaction.tx_type == "AUTO_SPEND",
        )
    )
    if already:
        return []

    need: dict[int, Decimal] = defaultdict(lambda: ZERO)
    lines = await db.execute(
        select(BatterySpec.material_id, BatterySpec.quantity_per_unit).where(
            BatterySpec.battery_id == unit.battery_id,
            BatterySpec.material_id.is_not(None),
        )
    )
    for material_id, quantity in lines.all():
        if quantity:
            need[material_id] += Decimal(quantity)

    try:
        warehouse_id = await warehouse_ledger.default_warehouse_id(db)
    except ValidationError:
        # No default warehouse is a schema-level impossibility today
        # (`uq_warehouses_default` plus a route that never unsets it), and the
        # rule that a scan is never refused over the warehouse holds in this
        # code too, not only in the schema: the pack is recorded, nothing is
        # written off, and the log says why.
        logger.warning("[СКЛАД] Виріб %s: основний склад не визначено — не списано", unit.serial)
        return []
    who = warehouse_ledger.party(actor, SCAN_ACTOR)
    short: list[str] = []
    for material_id in sorted(need):
        wanted = need[material_id]
        # The material row first, as the writer takes it: every writer of this
        # material queues here, so the shelf read below cannot move before the
        # write-off lands on it.
        material = (
            await db.execute(
                select(Material.name, Material.unit)
                .where(Material.id == material_id)
                .with_for_update()
            )
        ).one_or_none()
        if material is None:
            continue
        name, unit_word = material
        on_shelf = max(await warehouse_ledger.shelf_quantity(db, material_id, warehouse_id), ZERO)
        taken = min(wanted, on_shelf)
        comment = f"Списання за скануванням: виріб {unit.serial}"
        if taken < wanted:
            gap = (
                f"списано {quantity_words(taken)} з {quantity_words(wanted)} {unit_word}"
                f" — на складі {quantity_words(on_shelf)}"
            )
            comment = f"{comment}; {gap}"
            short.append(f"{name}: {gap}")
        # Zero is a real row: the pack was assembled and its components were
        # not there — the history says so rather than staying silent.
        await warehouse_ledger.apply(
            db,
            material_id=material_id,
            warehouse_id=warehouse_id,
            delta=-taken,
            tx_type="AUTO_SPEND",
            actor=who,
            comment=comment,
            order_id=unit.order_id,
            unit_id=unit.id,
        )
    if short:
        logger.warning("[СКЛАД] Виріб %s: не вистачило — %s", unit.serial, "; ".join(short))
    return short


async def write_off_days(db: AsyncSession, days: int = 7) -> list[dict[str, Any]]:
    """«Списано за сканами»: per Kyiv day, the packs and what they took, newest first.

    Only rows with a pack (`unit_id`) — the book's own write-offs carry a shift
    and belong to its report. A day with no scan write-off is absent, not a
    row of zeros.
    """
    days = max(1, min(days, SUMMARY_DAYS_MAX))
    start = datetime.combine(today_kyiv() - timedelta(days=days - 1), time.min, tzinfo=KYIV_TZ)
    day = func.date(func.timezone("Europe/Kyiv", MaterialTransaction.timestamp))
    rows = await db.execute(
        select(
            day,
            Material.name,
            Material.unit,
            func.sum(MaterialTransaction.amount),
            func.count(func.distinct(MaterialTransaction.unit_id)),
        )
        .join(Material, Material.id == MaterialTransaction.material_id)
        .where(
            MaterialTransaction.tx_type == "AUTO_SPEND",
            MaterialTransaction.unit_id.is_not(None),
            MaterialTransaction.timestamp >= start,
        )
        .group_by(day, Material.name, Material.unit)
        .order_by(day.desc(), Material.name)
    )
    packs = await db.execute(
        select(day, func.count(func.distinct(MaterialTransaction.unit_id)))
        .where(
            MaterialTransaction.tx_type == "AUTO_SPEND",
            MaterialTransaction.unit_id.is_not(None),
            MaterialTransaction.timestamp >= start,
        )
        .group_by(day)
    )
    packs_by_day: dict[date, int] = {row[0]: row[1] for row in packs.all()}
    out: dict[date, dict[str, Any]] = {}
    for when, name, unit, total, _units in rows.all():
        entry = out.setdefault(
            when,
            {"day": when.isoformat(), "packs": packs_by_day.get(when, 0), "materials": []},
        )
        entry["materials"].append(
            {"name": name, "unit": unit, "amount": quantity_words(-Decimal(total or 0))}
        )
    return [out[when] for when in sorted(out, reverse=True)]
