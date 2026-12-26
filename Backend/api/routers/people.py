"""The person card («Р-27» pass 3): one read behind the drawer, the page and the phone.

Two doors to one service, `services/person_profile.py`, which holds the
access rule (yourself, or somebody on your roster) and decides which keys a
viewer gets filled. The response model carries floats for money, never a
Decimal (invariant 5): a Decimal field would serialise as a string and break
the client's schema.

Both routes refuse a session a table PIN or a badge opened («Т-1»): the card
carries rates and the month's pay, and a table's screen is shared.
"""

from typing import Any, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from core.ratelimit import RateLimit
from core.security import refuse_table_session
from core.timeutils import now_kyiv
from database.config import get_db
from database.models import Worker
from services import person_profile

router = APIRouter(prefix="/api/v1/people", tags=["people"])


class TableOut(BaseModel):
    label: str
    since: str


class ForemanOut(BaseModel):
    # None beside «приховано»: a hidden foreman below the stealth gate («Ж-15c»).
    id: int | None
    full_name: str


class PersonOut(BaseModel):
    id: int
    full_name: str
    photo_version: int | None
    tab_no: str | None
    posts: list[str]
    table: TableOut | None
    foreman: ForemanOut | None
    is_self: bool


class BadgeOut(BaseModel):
    available: bool


class ForecastOut(BaseModel):
    at_tempo: str
    with_evening: str


class OffRosterOut(BaseModel):
    # Why the person is on nobody's roster today («Р-27k»); `since` is an ISO
    # date for «archived» and «not_started», None for the other two.
    reason: Literal["archived", "hidden", "not_started", "partner"]
    since: str | None
    # The stored code (`ck_workers_archive_reason`) beside «archived» only:
    # a failed trainee's line says «Не пройшов стажування», never «архів».
    archive_reason: Literal["dismissed", "internship_failed", "duplicate"] | None


class TodayOut(BaseModel):
    date: str
    task: str
    unit_word: str
    done: int
    norm: int | None
    tempo_min: float | None
    forecast: ForecastOut | None


class RateOut(BaseModel):
    post: str | None
    grade: str
    hourly: float


class MonthOut(BaseModel):
    month: str
    shifts: int
    total: float


class JournalLineOut(BaseModel):
    at: str | None
    text: str


class PersonProfileOut(BaseModel):
    person: PersonOut
    badge: BadgeOut
    # Whether the viewer may open the card's page (`/panel/people/:id`).
    page: bool
    # None on one's own card and on a person from the viewer's roster.
    off_roster: OffRosterOut | None
    today: TodayOut | None
    rates: list[RateOut] | None
    month: MonthOut | None
    journal: list[JournalLineOut] | None


_LIMIT = Depends(RateLimit("person_profile", limit=240, window=600))


@router.get("/me/profile", response_model=PersonProfileOut, dependencies=[_LIMIT])
async def my_person_profile(
    request: Request,
    current_user: Worker = Depends(refuse_table_session),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Your own card: the phone's «Профіль»."""
    return await person_profile.person_profile(
        db,
        current_user,
        None,
        now=now_kyiv(),
        viewing_as=getattr(request.state, "viewing_as", None) is not None,
    )


@router.get("/{worker_id}/profile", response_model=PersonProfileOut, dependencies=[_LIMIT])
async def person_profile_of(
    worker_id: int,
    request: Request,
    current_user: Worker = Depends(refuse_table_session),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Somebody's card — yours, your roster's, or off the floor by right; 403 otherwise."""
    return await person_profile.person_profile(
        db,
        current_user,
        worker_id,
        now=now_kyiv(),
        viewing_as=getattr(request.state, "viewing_as", None) is not None,
    )
