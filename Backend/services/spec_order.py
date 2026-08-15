"""Canonical sort order for «посади», derived from the dictionary the director
drag-orders in «Довідник посад».

Before this module three hand-copied label-keyed priority dicts (the live
board and salary sort in director_service, the sheet sort in excel_service,
plus a frontend copy in lib/roles.ts) had already drifted apart. Now the
`specializations.display_order` column is the single ordering; management
heads keep a fixed prefix here because they are roles, not dictionary posts,
and may never enter the dictionary at all (MANAGEMENT_SPECIALIZATIONS).
"""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.schemas import ROLE_TRANSLATIONS
from database.models import Specialization

# Management heads stay above every dictionary post, in the report order the
# plant is used to («Директор», «Керівник», «Керівник зміни», «Бригадир»).
_MANAGEMENT_HEAD = {
    "director": 1,
    "super_admin": 2,
    "shift_supervisor": 3,
    "sub_admin": 4,
}

# Dictionary posts sort after the management heads whatever their position:
# a drag to the very top gives display_order 1, which must still rank below
# the four heads.
DICT_ORDER_BASE = 100

# Specs the dictionary does not know (hr, free text) sink to the end — the
# same place the old `.get(x, 99)` sent them.
UNKNOWN_ORDER = 9999


async def spec_priority_map(db: AsyncSession) -> dict[str, int]:
    """Rank keyed by BOTH the stored code and its Ukrainian label.

    Two key spaces because the callers live in two worlds:
    workers.specialization holds codes, while report DataFrames and the live
    board hold translated labels. Consumers read `.get(x, UNKNOWN_ORDER)`.
    """
    ranks: dict[str, int] = {}
    for code, rank in _MANAGEMENT_HEAD.items():
        ranks[code] = rank
        ranks[ROLE_TRANSLATIONS.get(code, code)] = rank

    rows = await db.execute(select(Specialization.code, Specialization.display_order))
    for code, order in rows.all():
        rank = DICT_ORDER_BASE + (order if order is not None else UNKNOWN_ORDER)
        # setdefault: a dictionary post must never shadow a management head
        # («Бригадир» as free text cannot outrank the real one).
        ranks.setdefault(code, rank)
        ranks.setdefault(ROLE_TRANSLATIONS.get(code, code), rank)
    return ranks
