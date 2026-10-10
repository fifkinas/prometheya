"""The printing version of every saved label layout, cached for the print path («П-9»).

`printer_registry`'s trade, made a third time and for the same reason: a print
job resolves its layout while a queue drains, with no session to hand, so the
lookup is synchronous and reads a process map. The same floor holds under it:

1.  **Nothing saved means the code prints.** The map starts empty and an empty
    map is a working configuration -- every kind falls back to its builder,
    byte for byte what printed before the editor existed.
2.  **The cache never empties itself on a failed read.** `refresh_label_layouts`
    keeps the last good map when the query raises: a database hiccup must not
    change what the next label looks like.
3.  Keyed by kind and roll, never by printer: one layout serves every machine
    holding that roll (`database.models.LabelLayout`).

**One backend replica**, like the printer cache: the API refreshes after every
save and at startup.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.logger import logger


class LayoutRecord:
    """One printing version: which it is, and the template.

    Immutable by convention -- every print job is handed the same object.
    """

    __slots__ = ("items", "version")

    def __init__(self, version: int, items: tuple[dict[str, Any], ...]) -> None:
        self.version = version
        self.items = items


LayoutKey = tuple[str, int, int]

_layouts: dict[LayoutKey, LayoutRecord] = {}


def reset_label_layouts() -> None:
    """Back to «nothing saved». For tests."""
    _layouts.clear()


async def refresh_label_layouts(db: AsyncSession) -> None:
    """Reload the printing versions, or keep what we have. Never raises."""
    from database.models import LabelLayout

    try:
        rows = (
            await db.execute(
                select(
                    LabelLayout.label_kind,
                    LabelLayout.roll_w_mm,
                    LabelLayout.roll_h_mm,
                    LabelLayout.version,
                    LabelLayout.items,
                ).where(LabelLayout.is_active.is_(True))
            )
        ).all()
    except Exception as exc:
        logger.warning(f"[МАКЕТИ] Не вдалося прочитати макети наклейок: {exc}")
        return

    _layouts.clear()
    for kind, width, height, version, items in rows:
        _layouts[(kind, width, height)] = LayoutRecord(version, tuple(dict(item) for item in items))
    logger.info(f"[МАКЕТИ] Завантажено чинних макетів наклейок: {len(_layouts)}")


def active_layout(kind: str, width_mm: int, height_mm: int) -> LayoutRecord | None:
    """The saved layout this kind prints with on this roll, or None for the code's own."""
    return _layouts.get((kind, width_mm, height_mm))
