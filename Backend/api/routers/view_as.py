"""«Дивитися сайт очима іншого»: the two routes that turn the mode on and off.

Its own router rather than two more handlers in `admin.py`: everything about
the mode is one decision of 11.09.2026 (question 18a) and reads as one file —
and the exit route is quoted by name inside `get_current_user`
(`VIEW_AS_EXIT_PATH`), which is a coupling worth keeping where a reader of
either side can see it.
"""

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from core.permissions import Permission
from core.ratelimit import RateLimit
from core.security import (
    VIEW_AS_COOKIE_DELETE_PARAMS,
    VIEW_AS_COOKIE_PARAMS,
    VIEW_AS_EXPIRE_MINUTES,
    RequirePermission,
    get_current_user,
    session_id_of,
    viewing_as_of,
)
from database.config import get_db
from database.models import Worker
from services import view_as_service

router = APIRouter(prefix="/api/v1/admin", tags=["admin"])


@router.post(
    "/view-as/{worker_id}",
    dependencies=[Depends(RateLimit("view_as", limit=60, window=600))],
)
async def enter_view_as(
    worker_id: int,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.VIEW_AS_OTHER)),
) -> dict[str, object]:
    """Start looking at the site through one person's eyes, for thirty minutes.

    The cookie is bound to the device it was minted on (`session_id_of`), so a
    copy of it is worth nothing anywhere else — and to the actor, so it dies
    with their session rather than outliving it.

    Entering from INSIDE the mode is impossible and needs no check here: this
    is a POST, and `get_current_user` refuses every method but GET while a
    live view-as cookie is on the request.
    """
    token, target, expires_at = await view_as_service.enter(
        db, current_user, worker_id, session_id_of(request)
    )
    response.set_cookie(
        value=token,
        max_age=VIEW_AS_EXPIRE_MINUTES * 60,
        **VIEW_AS_COOKIE_PARAMS,
    )
    return {
        "status": "success",
        "data": {
            "name": target.full_name,
            "code": target.unique_code,
            "expires_at": expires_at.isoformat(),
        },
    }


@router.delete("/view-as", dependencies=[Depends(get_current_user)])
async def leave_view_as(
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
) -> dict[str, str]:
    """Give the person their own eyes back.

    Deliberately harmless when there is nothing to end: a cookie that has
    expired, was carried in from another browser or has lost its right is
    already ignored on the way in, and this still clears it. The way OUT of a
    mode must not be the thing that can fail.

    `get_current_user` runs as a dependency rather than for its return value —
    it is what resolves `request.state.viewing_as`, and it is also the reason
    this route is exempt from the mode's own GET-only rule.
    """
    state = viewing_as_of(request)
    if state is not None:
        await view_as_service.leave(db, state.actor, state.target)
    response.delete_cookie(key=VIEW_AS_COOKIE_PARAMS["key"], **VIEW_AS_COOKIE_DELETE_PARAMS)
    return {"status": "success"}
