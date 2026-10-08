"""«Розподіл персоналу» -- the personnel board («И-6», 08.10.2026).

Two routes over one `canvas_documents` row (`doc_key = 'personnel'`), behind
one door: rank 5 and up -- «Керівник зміни», «Директор», «Програміст». The
owner asked for the board as the super-admin's own (L1, 03.09.2026); batch
«Х» made the shift lead the director one rung down (07.10.2026), and his answer
of the same day opened the board to him too.

The board autosaves every few seconds, so the save bucket is counted per
person and not per address: the plant leaves through one NAT address, and
only the three bundles above can save at all. The page polls; no socket topic
carries the board.
"""

from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from api.routers.auth import cookie_worker_subject
from core.ratelimit import RateLimit
from core.role_registry import SUPERVISOR_RANK
from core.security import RequireRank
from database.config import get_db
from database.models import Worker
from services import canvas_service

router = APIRouter(prefix="/api/v1/personnel", tags=["personnel"])

BOARD_REFUSAL = "Дошку розподілу персоналу відкривають лише керівник зміни, директор і програміст."

_may_arrange = RequireRank(SUPERVISOR_RANK, BOARD_REFUSAL)
# One save every two seconds for ten minutes is a person dragging cards
# without a pause; past that it is a stuck client.
_board_save_rate = Depends(
    RateLimit("personnel_save", limit=300, window=600, key_by=cookie_worker_subject)
)


class BoardBody(BaseModel):
    """The whole board and the version it was drawn over.

    `items` is loose on purpose: the service checks every item and refuses in
    Ukrainian, naming the item, where pydantic would answer in English.
    """

    version: int
    items: Any


def _ok(data: Any) -> dict:
    return {"status": "success", "data": data}


@router.get("/board", dependencies=[Depends(_may_arrange)])
async def get_board(db: AsyncSession = Depends(get_db)) -> dict:
    """The board, or an empty version 0 until its first save creates the row."""
    return _ok(await canvas_service.load_document(db, canvas_service.PERSONNEL))


@router.put("/board", dependencies=[_board_save_rate])
async def save_board(
    body: BoardBody, db: AsyncSession = Depends(get_db), user: Worker = Depends(_may_arrange)
) -> dict:
    """Replace the board. A save over an older version is a 409 that names who saved last."""
    return _ok(
        await canvas_service.save_document(
            db, user, canvas_service.PERSONNEL, body.version, body.items
        )
    )
