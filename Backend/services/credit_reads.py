"""The net credit rule's rows, read from the database («КЯ-3», 25.10.2026).

`core/credit.py` decides what each pack is worth to whom and does no I/O;
this module hands it the histories it needs. A line in a window can depend on
a fact outside it — a pass-2 weld is a redo only because of a defect found on
pass 1, perhaps last week — so every pack touched in the window is read whole:
each of its work scans and verdicts, every pass, any date. The window is then
applied to the lines, not to the events.

Which packs are touched: those with a work scan or a verdict in the window.
With `worker_ids`, the scans narrow to those people, and every defect found in
the window is still read, because the person charged with it is the maker,
not the finder. With `order_id`, only that order's packs («Хто робив» on the
order page).
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from datetime import datetime
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from core.credit import CREDIT_STAGES, CreditLine, PackEvent, credit_lines
from database.models import BatteryConfig, BatteryUnit, StageEvent


def _history_columns() -> Any:
    """The columns a `PackEvent` is made of, joined to the pack for its article."""
    return select(
        StageEvent.id,
        StageEvent.unit_id,
        BatteryUnit.battery_id,
        StageEvent.stage,
        StageEvent.pass_no,
        StageEvent.worker_id,
        StageEvent.specialization_code,
        StageEvent.scanned_at,
        StageEvent.source,
        StageEvent.workplace_id,
        StageEvent.defect_stage,
    ).join(BatteryUnit, BatteryUnit.id == StageEvent.unit_id)


def _pack_event(row: Any) -> PackEvent:
    return PackEvent(
        event_id=int(row.id),
        unit_id=int(row.unit_id),
        battery_id=int(row.battery_id),
        stage=row.stage,
        pass_no=int(row.pass_no),
        worker_id=row.worker_id,
        specialization_code=row.specialization_code,
        scanned_at=row.scanned_at,
        source=row.source,
        workplace_id=row.workplace_id,
        defect_stage=row.defect_stage,
    )


async def unit_history(db: AsyncSession, unit_id: int) -> list[PackEvent]:
    """One pack's whole recorded history, every pass, as the rule reads it («КЯ-4»)."""
    stmt = (
        _history_columns()
        .where(StageEvent.unit_id == unit_id, StageEvent.stage.in_(CREDIT_STAGES))
        .order_by(StageEvent.scanned_at, StageEvent.id)
    )
    return [_pack_event(row) for row in (await db.execute(stmt)).all()]


async def pack_histories(
    db: AsyncSession,
    start: datetime,
    end: datetime,
    worker_ids: Iterable[int] | None = None,
    order_id: int | None = None,
) -> list[list[PackEvent]]:
    """The whole recorded history of every pack touched in `[start, end)`, one list a pack."""
    touched = select(StageEvent.unit_id).where(
        StageEvent.stage.in_(CREDIT_STAGES),
        StageEvent.scanned_at >= start,
        StageEvent.scanned_at < end,
    )
    if worker_ids is not None:
        touched = touched.where(
            or_(
                StageEvent.worker_id.in_(list(worker_ids)),
                StageEvent.stage == "tested_defect",
            )
        )
    stmt = (
        _history_columns()
        .where(
            StageEvent.unit_id.in_(touched.scalar_subquery()),
            StageEvent.stage.in_(CREDIT_STAGES),
        )
        .order_by(StageEvent.unit_id, StageEvent.scanned_at, StageEvent.id)
    )
    if order_id is not None:
        stmt = stmt.where(BatteryUnit.order_id == order_id)

    histories: dict[int, list[PackEvent]] = defaultdict(list)
    for row in (await db.execute(stmt)).all():
        histories[int(row.unit_id)].append(_pack_event(row))
    return list(histories.values())


async def window_lines(
    db: AsyncSession,
    start: datetime,
    end: datetime,
    worker_ids: Iterable[int] | None = None,
    order_id: int | None = None,
) -> list[CreditLine]:
    """Every credit line that lands in `[start, end)`, narrowed to `worker_ids` when given."""
    wanted = None if worker_ids is None else set(worker_ids)
    histories = await pack_histories(db, start, end, wanted, order_id)
    lines = credit_lines(histories, start, end)
    if wanted is None:
        return lines
    return [line for line in lines if line.worker_id in wanted]


async def adjustments(db: AsyncSession, lines: Iterable[CreditLine]) -> list[dict[str, Any]]:
    """The redos and the debits among `lines`, each with its pack's serial and article.

    What a person reads on their own phone beside the day's figures:
    «брак −1 (знайдено …)» for a pack of theirs found faulty,
    «переробка +1» for a pack they redid. A first scan is the ordinary case
    and is not listed.
    """
    picked = [line for line in lines if line.kind != "scan"]
    if not picked:
        return []
    names: dict[int, tuple[str, str]] = {
        int(unit_id): (serial, name)
        for unit_id, serial, name in (
            await db.execute(
                select(BatteryUnit.id, BatteryUnit.serial, BatteryConfig.name)
                .join(BatteryConfig, BatteryConfig.id == BatteryUnit.battery_id)
                .where(BatteryUnit.id.in_(sorted({line.unit_id for line in picked})))
            )
        ).all()
    }
    out: list[dict[str, Any]] = []
    for line in picked:
        serial, battery_name = names.get(line.unit_id, ("", ""))
        out.append(
            {
                "kind": line.kind,
                "delta": line.delta,
                "task": line.task,
                "serial": serial,
                "battery_name": battery_name,
                "pass_no": line.pass_no,
                "at": line.at.isoformat(),
                "made_at": line.made_at.isoformat() if line.made_at is not None else None,
            }
        )
    return out
