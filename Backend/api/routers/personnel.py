"""«Розподіл персоналу» -- the personnel board («И-6», 08.10.2026).

Routes over the board's `canvas_documents` rows, behind one door: rank 5 and
up -- «Керівник зміни», «Директор», «Програміст». The owner asked for the board
as the super-admin's own (L1, 03.09.2026); batch «Х» made the shift lead the
director one rung down (07.10.2026), and his answer of the same day opened the
board to him too.

Since «И-6d» (16.10.2026) the board has days: no `?day=` is «Типовий план»
(`doc_key = 'personnel'`), `?day=YYYY-MM-DD` that day's own plan
(`personnel_YYYY_MM_DD`), which reads as the default until its first save.
The table cards on it are the plan a station's seat obeys (`day_plan`).

The board autosaves every few seconds, so the save bucket is counted per
person and not per address: the plant leaves through one NAT address, and
only the three bundles above can save at all. The page polls; no socket topic
carries the board.
"""

from datetime import date, timedelta
from typing import Any

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from api.routers.auth import cookie_worker_subject
from core.errors import ValidationError
from core.ratelimit import RateLimit
from core.role_registry import SUPERVISOR_RANK
from core.security import RequireRank
from core.timeutils import content_disposition, today_kyiv
from database.config import get_db
from database.models import Worker
from services import canvas_service, day_plan, day_plan_export

router = APIRouter(prefix="/api/v1/personnel", tags=["personnel"])

BOARD_REFUSAL = "Дошку розподілу персоналу відкривають лише керівник зміни, директор і програміст."

_may_arrange = RequireRank(SUPERVISOR_RANK, BOARD_REFUSAL)
# One save every two seconds for ten minutes is a person dragging cards
# without a pause; past that it is a stuck client.
_board_save_rate = Depends(
    RateLimit("personnel_save", limit=300, window=600, key_by=cookie_worker_subject)
)
# The strip's dots look back this far: yesterday's plan is still read the
# morning after, last month's is not on the strip.
DAYS_LOOKBACK = 7


class BoardBody(BaseModel):
    """The whole board and the version it was drawn over.

    `items` is loose on purpose: the service checks every item and refuses in
    Ukrainian, naming the item, where pydantic would answer in English.
    """

    version: int
    items: Any


def _ok(data: Any) -> dict:
    return {"status": "success", "data": data}


def _day(day: str | None) -> date | None:
    """`?day=` as a date, None without it; a malformed one is a 422 with the sentence."""
    try:
        return day_plan.parse_day(day)
    except ValueError as exc:
        raise ValidationError(str(exc)) from None


def _key(day: str | None) -> str:
    """The document `?day=` names: the default without it, the day's own with it."""
    parsed = _day(day)
    return canvas_service.PERSONNEL if parsed is None else day_plan.day_key(parsed)


@router.get("/board", dependencies=[Depends(_may_arrange)])
async def get_board(day: str | None = Query(None), db: AsyncSession = Depends(get_db)) -> dict:
    """The board, or an empty version 0 until its first save creates the row.

    A day with no plan of its own answers the default's items at version 0
    with `from_default: true` -- the draft its first save turns into the day's.
    The hall's scheme comes with every plan (`scheme`, «Я-1»), and today's
    plan carries who sits where now (`live`).
    """
    return _ok(await canvas_service.load_board(db, _key(day)))


@router.put("/board", dependencies=[_board_save_rate])
async def save_board(
    body: BoardBody,
    day: str | None = Query(None),
    db: AsyncSession = Depends(get_db),
    user: Worker = Depends(_may_arrange),
) -> dict:
    """Replace the board. A save over an older version is a 409 that names who saved last."""
    return _ok(await canvas_service.save_document(db, user, _key(day), body.version, body.items))


@router.get("/days", dependencies=[Depends(_may_arrange)])
async def get_days(db: AsyncSession = Depends(get_db)) -> dict:
    """The days, from a week back on, that have a plan of their own (the strip's dots)."""
    since = today_kyiv() - timedelta(days=DAYS_LOOKBACK)
    return _ok({"days": await canvas_service.board_days(db, since)})


@router.get("/tables", dependencies=[Depends(_may_arrange)])
async def get_tables(db: AsyncSession = Depends(get_db)) -> dict:
    """Every table and where the hall plan puts it, and the posts a table card may name.

    Here and not on `/production/workplaces`, which is behind VIEW_PRODUCTION:
    the board's door is rank 5, and a custom bundle at that rank without the
    floor's right must still see the tables it is planning.
    """
    return _ok(await canvas_service.board_tables(db))


@router.get("/board/export.xlsx")
async def export_board(
    day: str | None = Query(None),
    db: AsyncSession = Depends(get_db),
    user: Worker = Depends(_may_arrange),
) -> StreamingResponse:
    """«Завантажити Excel» («И-6f»): the plan, «Без столу» and «Вільні столи» in one workbook.

    The day reads as the board shows it: a day with no plan of its own is the
    default's content under that day's title.
    """
    parsed = _day(day)
    output = await day_plan_export.workbook(db, parsed, user)
    return StreamingResponse(
        output,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers=content_disposition(day_plan_export.file_name(parsed)),
    )
