"""Reading a worker's photograph — the one thing about a person everyone sees.

Its own router rather than a route under `/admin`, because the readers are not
administrators: a foreman's attendance list draws a hundred of these, and a
worker's own phone draws one. `/api/v1/admin/...` carries `RequirePermission`
on every route it holds, and an image behind that prefix would be an image the
foreman cannot load.

Everyone signed in may read any photograph (owner decision, 25.08.2026). The
line is drawn at signed in: `public.py` is where routes without a session live
(built for the shop-floor board at `/tv`, retired 11.11.2026, «Р-27b») — this
is not one of them.
"""

from typing import Literal

from fastapi import APIRouter, Depends, Response
from sqlalchemy.ext.asyncio import AsyncSession

from core.security import get_current_user
from database.config import get_db
from database.models import Worker
from services import photo_service

router = APIRouter(prefix="/api/v1/workers", tags=["workers"])

# A month, and immutable, which is only safe because the URL carries `?v=`
# from `worker_photos.version`: replacing a photograph bumps the counter, every
# reader ships the new number, and the browser is asking about a different URL
# rather than being asked to re-check this one. Private, because a proxy on the
# way must not keep a copy of somebody's face for the next person to ask.
_CACHE_CONTROL = "private, max-age=2592000, immutable"


@router.get("/{worker_id}/photo")
async def get_worker_photo(
    worker_id: int,
    size: Literal["thumb", "full"] = "thumb",
    db: AsyncSession = Depends(get_db),
    _viewer: Worker = Depends(get_current_user),
) -> Response:
    """The stored JPEG, in one of the two sizes.

    `media_type` is stated exactly, and it has to be: every answer this server
    sends carries `X-Content-Type-Options: nosniff` (main.py), so a browser
    told `application/json` will not draw the bytes as an image no matter what
    they are — it simply shows a broken picture.

    The `?v=` the callers append is deliberately not read here. It exists to
    make the URL change when the photograph does; the server always answers
    with what it currently holds, so a stale `v` gets the current picture
    rather than a 404 for a version that no longer exists.
    """
    data = await photo_service.get_worker_photo(db, worker_id, size)
    return Response(
        content=data,
        media_type="image/jpeg",
        headers={"Cache-Control": _CACHE_CONTROL},
    )
