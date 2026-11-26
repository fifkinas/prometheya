"""The order every list of tables is drawn in: the scheme's («Я-19», plan P-161 D5).

Zones in the order the eye meets them on the hall's scheme -- top to bottom,
then left to right -- and inside a zone the natural order of the code, so
`a1_2` stands before `a1_10`. The zone is the one the table stands in (its
centre, the topmost zone, `day_plan.zone_of`'s rule), never the letter of its
code: a table moved to another zone is listed where it stands. Tables on the
scheme outside every zone come after the zones, and tables the scheme does not
place («Прибрані») come last, each group in code order.

`workplaces.display_order` is dead since this module: no screen ever wrote it
(every row 9999), and the seven readers that sorted by it sort here now. The
frontend twin is `Frontend/src/features/hall/tableOrder.ts`.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Sequence
from typing import Any, TypeVar

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from database.models import CanvasDocument

T = TypeVar("T")

HALL_KEY = "hall"

_PARTS = re.compile(r"(\d+)")

# Where a table outside every zone, and one off the scheme, fall in the order.
_NO_ZONE = 1
_OFF_SCHEME = 2


def natural_key(code: str) -> tuple[tuple[int, int | str], ...]:
    """A code split into text and numbers, so `a1_2` sorts before `a1_10`."""
    return tuple(
        (1, int(part)) if part.isdigit() else (0, part) for part in _PARTS.split(code or "") if part
    )


def _centre_in(zone: dict[str, Any], box: dict[str, Any]) -> bool:
    cx = box["x"] + box["w"] / 2
    cy = box["y"] + box["h"] / 2
    return bool(
        zone["x"] <= cx <= zone["x"] + zone["w"] and zone["y"] <= cy <= zone["y"] + zone["h"]
    )


def _zone_index(zones: Sequence[tuple[int, dict[str, Any]]], box: dict[str, Any]) -> int | None:
    """The list index of the topmost zone a box's centre lies in: highest `z`, then later."""
    best: tuple[int, int] | None = None
    found: int | None = None
    for index, zone in zones:
        if not _centre_in(zone, box):
            continue
        rank = (int(zone.get("z") or 0), index)
        if best is None or rank >= best:
            best, found = rank, index
    return found


def scheme_ranks(items: Iterable[Any] | None) -> dict[int, tuple[int, int, int, int]]:
    """Every table the scheme places, by workplace id: where its zone falls in reading order."""
    listed = [item for item in items or [] if isinstance(item, dict)]
    zones = [(index, item) for index, item in enumerate(listed) if item.get("kind") == "zone"]
    reading = {
        index: (int(zone.get("y") or 0), int(zone.get("x") or 0), index) for index, zone in zones
    }
    ranks: dict[int, tuple[int, int, int, int]] = {}
    for item in listed:
        if item.get("kind") != "workplace":
            continue
        workplace_id = (item.get("payload") or {}).get("workplace_id")
        if not isinstance(workplace_id, int) or isinstance(workplace_id, bool):
            continue
        zone_index = _zone_index(zones, item)
        if zone_index is None:
            ranks[workplace_id] = (_NO_ZONE, 0, 0, 0)
        else:
            y, x, index = reading[zone_index]
            ranks[workplace_id] = (0, y, x, index)
    return ranks


def zones_in_reading_order(items: Iterable[Any] | None) -> list[dict[str, Any]]:
    """The scheme's zones as the eye meets them: top to bottom, then left to right."""
    listed = [item for item in items or [] if isinstance(item, dict)]
    zones = [(index, item) for index, item in enumerate(listed) if item.get("kind") == "zone"]
    return [
        zone
        for _, zone in sorted(
            zones,
            key=lambda pair: (int(pair[1].get("y") or 0), int(pair[1].get("x") or 0), pair[0]),
        )
    ]


def zone_by_table(items: Iterable[Any] | None) -> dict[int, dict[str, Any] | None]:
    """«Я-20»: every table the scheme places, by workplace id, and the zone it stands in.

    The zone is `scheme_ranks`'s (the centre, the topmost zone); None for a
    table on the scheme outside every zone. A table the scheme does not place
    is absent -- it is in «Прибрані».
    """
    listed = [item for item in items or [] if isinstance(item, dict)]
    zones = [(index, item) for index, item in enumerate(listed) if item.get("kind") == "zone"]
    found: dict[int, dict[str, Any] | None] = {}
    for item in listed:
        if item.get("kind") != "workplace":
            continue
        workplace_id = (item.get("payload") or {}).get("workplace_id")
        if not isinstance(workplace_id, int) or isinstance(workplace_id, bool):
            continue
        zone_index = _zone_index(zones, item)
        found[workplace_id] = listed[zone_index] if zone_index is not None else None
    return found


def _row_id(row: Any) -> int:
    return int(row.id)


def _row_code(row: Any) -> str:
    return str(row.code)


def order(
    rows: Iterable[T],
    items: Iterable[Any] | None,
    *,
    id_of: Callable[[Any], int] = _row_id,
    code_of: Callable[[Any], str] = _row_code,
) -> list[T]:
    """The rows in the scheme's order: zone by zone, then outside every zone, then off it."""
    ranks = scheme_ranks(items)
    off = (_OFF_SCHEME, 0, 0, 0)
    return sorted(
        rows,
        key=lambda row: (ranks.get(id_of(row), off), natural_key(code_of(row)), id_of(row)),
    )


async def hall_items(db: AsyncSession) -> list[Any]:
    """The hall scheme's items as stored, or an empty list before it exists."""
    items = (
        await db.execute(select(CanvasDocument.items).where(CanvasDocument.doc_key == HALL_KEY))
    ).scalar_one_or_none()
    return list(items or [])


async def ordered(db: AsyncSession, rows: Iterable[T]) -> list[T]:
    """`order` over the hall scheme read now -- the readers' one line."""
    return order(rows, await hall_items(db))
