"""«Нововведення» over HTTP («Ю»): the list, «Прочитано», the workbook.

One file for every route about the list, so it is found in one place:

* `GET /api/v1/changes` -- anybody with the control panel: the version, the
  build time, every entry newest first, the vocabulary, and the newest entry
  this person has marked read. The director's tab draws the list from it and
  every panel user's «нове» dots are computed from it.
* `POST /api/v1/changes/seen {up_to}` -- «Прочитано», self-scoped («Р-24»):
  no right, the runaway ceiling, no journal line.
* `PUT /api/v1/auth/changes-seen` -- the same, at the path a bundle built
  before «Ю» still calls. Kept for one release, then it goes.
* `GET /api/v1/director/changes/export.xlsx` -- the director and the
  programmer (rank 6): the workbook for the tab's filter.
"""

from datetime import date

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from pydantic import AwareDatetime, BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from core.errors import ValidationError
from core.permissions import Permission
from core.ratelimit import RateLimit
from core.role_registry import FULL_AUTHORITY_RANK
from core.security import RequirePermission, RequireRank, get_current_user
from core.timeutils import content_disposition
from database.config import get_db
from database.models import Worker
from services import changes, changes_export, ui_settings

router = APIRouter(tags=["changes"])

EXPORT_REFUSAL = "Нововведення вивантажують лише директор і програміст."
BAD_DAY = "Дата має бути у форматі РРРР-ММ-ДД: «{value}»."
BAD_PERIOD = "Початок періоду пізніше за кінець."
BAD_KIND = "Невідомий тип зміни: «{value}»."
BAD_SECTION = "Невідомий розділ: «{value}»."

_seen_rate = Depends(RateLimit("changes_seen", limit=60, window=600))


class ChangesSeen(BaseModel):
    # The newest «Нововведення» entry the panel showed — never the clock.
    up_to: AwareDatetime


@router.get("/api/v1/changes")
async def list_changes(
    user: Worker = Depends(RequirePermission(Permission.ACCESS_CONTROL_PANEL)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return changes.payload(await ui_settings.seen_changes_at(db, user.id))


async def _mark_seen(payload: ChangesSeen, user: Worker, db: AsyncSession) -> dict:
    stamp = await ui_settings.mark_changes_seen(db, user.id, payload.up_to)
    await db.commit()
    return {"status": "success", "seen_changes_at": stamp.isoformat()}


@router.post("/api/v1/changes/seen", dependencies=[_seen_rate])
async def mark_changes_seen(
    payload: ChangesSeen,
    current_user: Worker = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """«Прочитано» («Р-24»): hide every entry up to `up_to` for this person.

    No journal line: whether somebody has read the release notes is nothing
    anybody opens the journal to find.
    """
    return await _mark_seen(payload, current_user, db)


@router.put("/api/v1/auth/changes-seen", dependencies=[_seen_rate])
async def mark_changes_seen_legacy(
    payload: ChangesSeen,
    current_user: Worker = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """The pre-«Ю» path, for a tab still running yesterday's bundle (one release)."""
    return await _mark_seen(payload, current_user, db)


def _parse_day(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ValidationError(BAD_DAY.format(value=value)) from None


@router.get("/api/v1/director/changes/export.xlsx")
async def export_changes(
    start: str | None = Query(None, alias="from"),
    end: str | None = Query(None, alias="to"),
    kind: str | None = Query(None),
    section: str | None = Query(None),
    _: Worker = Depends(RequireRank(FULL_AUTHORITY_RANK, EXPORT_REFUSAL)),
) -> StreamingResponse:
    """«Завантажити Excel» on the tab: the period, the type and the section it shows."""
    first, last = _parse_day(start), _parse_day(end)
    if first and last and first > last:
        raise ValidationError(BAD_PERIOD)
    if kind and kind not in changes.KINDS:
        raise ValidationError(BAD_KIND.format(value=kind))
    if section and section not in changes.SECTIONS:
        raise ValidationError(BAD_SECTION.format(value=section))
    output, name = await changes_export.workbook(first, last, kind or None, section or None)
    return StreamingResponse(
        output,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers=content_disposition(name),
    )
