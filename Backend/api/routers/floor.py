"""The order partner's read of the floor («ЗВ-4»): `GET /api/v1/floor/live`.

The response model IS the allowlist: FastAPI serialises through it, and a key
the models do not declare is DROPPED from the answer, silently -- not refused,
no error is raised. So a key the service grows tomorrow does not reach the
partner until it is declared here, and `tests/test_floor_live.py` lists every
declared key literally. The quantities are floats, never a Decimal
(invariant 5).

Two questions at the door, not one (P-127): the right `view_floor`, and that
the bundle is an outside partner's. `security.permissions_for` already drops
the right from a staff card, so the second question is the belt to those
braces -- a staff session never reaches the service whatever its rows say.
The three panel parts poll this every 30 s; there is no socket for it.
"""

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from core.permissions import Permission
from core.ratelimit import RateLimit
from core.role_registry import is_external_role
from core.security import RequirePermission
from database.config import get_db
from database.models import Worker
from services import floor_live

router = APIRouter(prefix="/api/v1/floor", tags=["floor"])

# Three parts at one poll of 30 s is two requests a minute; a second tab or a
# reload doubles it. 240 in ten minutes leaves room for both and no more.
_LIMIT = Depends(RateLimit("floor_live", limit=240, window=600))

STAFF_REFUSAL = "Цей розділ - для зовнішнього партнера; завод бачить цех у своїх розділах"


async def floor_reader(
    user: Worker = Depends(RequirePermission(Permission.VIEW_FLOOR)),
) -> Worker:
    if not is_external_role(user.system_role):
        raise HTTPException(status_code=403, detail=STAFF_REFUSAL)
    return user


class HallPayloadOut(BaseModel):
    label: str | None = None
    letter: str | None = None
    workplace_id: int | None = None
    planned_code: str | None = None
    label_uk: str | None = None
    station_kind: str | None = None
    # No `text`: a caption is free hall text and never reaches the partner
    # («ЗВ-4» S2); `label` is a zone's name and null on every other kind.
    color: str | None = None
    material: str | None = None
    thickness: str | None = None
    swing: str | None = None
    kind: str | None = None


class HallItemOut(BaseModel):
    id: str
    kind: str
    x: int
    y: int
    w: int
    h: int
    z: int
    payload: HallPayloadOut


class FloorTableOut(BaseModel):
    id: int
    code: str
    label_uk: str
    station_kind: str | None
    is_active: bool
    # The sitter's name, «приховано» below the stealth gate, None when free.
    person: str | None
    article: str | None
    made: int
    made_word: str | None


class FloorHallOut(BaseModel):
    items: list[HallItemOut]
    tables: list[FloorTableOut]


class ForemanStateOut(BaseModel):
    name: str
    # submitted | open | none
    state: str
    word: str


class FloorTodayOut(BaseModel):
    on_shift: int
    people: list[str]
    foremen: list[ForemanStateOut]
    submitted: int


class ShortForOut(BaseModel):
    order_number: str
    quantity: float


class MaterialOut(BaseModel):
    name: str
    unit: str
    quantity: float
    short: list[ShortForOut]


class ShortLineOut(BaseModel):
    name: str
    unit: str
    quantity: float


class OrderStockOut(BaseModel):
    order_number: str
    # ok | short | unknown
    status: str
    short: list[ShortLineOut]


class FloorShelfOut(BaseModel):
    materials: list[MaterialOut]
    orders: list[OrderStockOut]


class FloorLiveOut(BaseModel):
    as_of: str
    hall: FloorHallOut
    today: FloorTodayOut
    shelf: FloorShelfOut


@router.get("/live", response_model=FloorLiveOut, dependencies=[_LIMIT])
async def get_floor_live(
    _: Worker = Depends(floor_reader),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """The hall, the foremen's states with who is on shift, and the shelf -- read-only.

    The reader only opens the door: the answer never depends on who he is, so
    his bundle's rank cannot lift the stealth mask (S1).
    """
    return await floor_live.floor_live(db)
