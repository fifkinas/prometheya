"""The instructions knowledge base over HTTP («З-11», was «И-4»).

Its own router, not routes under `/admin`, for the reason `catalog_media.py`
gives: `/api/v1/admin/...` carries a permission on every route, and a page
behind it is a page a welder cannot open.

**Reading** is for anybody signed in, or for a station tablet on the factory
LAN holding a valid kiosk cookie — the catalogue rule of 25.08.2026 (every
signed-in person may read the plant's own reference material), widened by the
one reader the catalogue never had: a welding station's drawer, where nobody is
signed in and the tablet holds only the kiosk cookie. The tablet is honoured
from the LAN only, as the print gate on /ws honours it, and a draft is shown to
MANAGE_SYSTEM holders and to nobody else.

**Writing** is MANAGE_SYSTEM's, every write one «Інструкції» line in the action
journal. The attachment upload is the one route nginx lets carry 60m
(`nginx.conf`, a regex location that repeats the /api/ block): the body is
read to at most 50 MiB + 1 byte and refused with 413 before a byte of it is
decoded.

Files are served with their sha256 as the ETag and `Cache-Control: private,
no-cache`: the browser keeps the bytes and asks every time, and the answer is a
304 costing one small query — while unpublishing an instruction takes its files
off every phone at the next look rather than a month later. A video answers
byte ranges, which is what `<video>` asks for and what iOS will not play
without.
"""

from __future__ import annotations

import asyncio
import gzip
from dataclasses import dataclass
from typing import Any

from fastapi import (
    APIRouter,
    Cookie,
    Depends,
    File,
    HTTPException,
    Request,
    Response,
    UploadFile,
)
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

# The station gate's sentence for a kiosk cookie the password rotation killed:
# the tablet showing it here is the same tablet, and the repair is the same one.
from core.netpolicy import (
    STATION_STALE_COOKIE_DETAIL,
    WORKERS_LAN_ONLY_DETAIL,
    connection_on_factory_lan,
)
from core.ratelimit import RateLimit
from core.security import (
    Permission,
    RequirePermission,
    get_current_user,
    kiosk_token_is_valid,
    permissions_for,
)
from database.config import get_db
from database.models import Worker
from services import instruction_service

router = APIRouter(prefix="/api/v1/instructions", tags=["instructions"])

_read_rate = Depends(RateLimit("instructions_read", limit=120, window=60))
_upload_rate = Depends(RateLimit("instruction_upload", limit=20, window=600))
_manage = RequirePermission(Permission.MANAGE_SYSTEM)

# The same words `get_current_user` uses for a request with no session at all.
NOT_SIGNED_IN = "Потрібна авторизація"
RANGE_UNSATISFIABLE = "Запитаний діапазон байтів поза межами файлу"
FILE_EMPTY = "Файл порожній"

_CACHE_CONTROL = "private, no-cache"

# The most one 206 carries (11.09.2026, after review). A `<video>` opens with
# `bytes=0-` (Chrome) or asks for the whole file as a closed range (Safari);
# either, answered as asked, holds the whole video in this process for every
# phone that is watching it. RFC 9110 §14.2 lets a server send less than was
# asked for: the 206 names the range it carries, and the player asks for the
# next one.
RANGE_CHUNK_BYTES = 4 * 1024 * 1024


@dataclass(frozen=True)
class Reader:
    """Who is reading: a signed-in person, or a station tablet (worker None)."""

    worker: Worker | None
    may_see_drafts: bool


async def instruction_reader(
    request: Request,
    response: Response,
    worker_code: str | None = Cookie(None),
    kiosk_token: str | None = Cookie(None),
    db: AsyncSession = Depends(get_db),
) -> Reader:
    """A signed-in person, else a kiosk cookie on the LAN, else the refusal that fits.

    The person is tried first and decides alone when their cookie is good: a
    manager at home reads (and sees drafts) exactly as `get_current_user` lets
    him in anywhere else. A person's cookie that has merely expired does not
    hide a valid kiosk cookie beside it — the tablet is still the plant's —
    but every other refusal of `get_current_user` (an archived account, a
    worker off the LAN) stands as it is.

    The kiosk check is `kiosk_token_is_valid`'s, fail-open rule included: a
    plant that has set no kiosk password lets any LAN device through, as the
    label printing on /ws does, and the boot log already says so every start.
    """
    refusal: HTTPException | None = None
    if worker_code:
        try:
            worker = await get_current_user(request, response, worker_code, db)
        except HTTPException as exc:
            if exc.status_code != 401 or kiosk_token is None:
                raise
            refusal = exc
        else:
            return Reader(
                worker=worker,
                may_see_drafts=Permission.MANAGE_SYSTEM in permissions_for(worker),
            )

    if not connection_on_factory_lan(request):
        if kiosk_token is not None:
            raise HTTPException(status_code=403, detail=WORKERS_LAN_ONLY_DETAIL)
        raise refusal or HTTPException(status_code=401, detail=NOT_SIGNED_IN)
    if kiosk_token_is_valid(kiosk_token):
        return Reader(worker=None, may_see_drafts=False)
    if kiosk_token is not None:
        raise HTTPException(status_code=401, detail=STATION_STALE_COOKIE_DETAIL)
    raise refusal or HTTPException(status_code=401, detail=NOT_SIGNED_IN)


class InstructionCreate(BaseModel):
    # Plain strings, checked in the service: a Literal or a max_length here
    # would answer with pydantic's English list instead of the sentence.
    title: str
    body_md: str = ""
    kind: str
    spec_code: str | None = None
    battery_id: int | None = None
    is_published: bool = False


class InstructionUpdate(BaseModel):
    # Only what was sent is applied (`exclude_unset`). An explicit null takes
    # the instruction off a post or an article; for the other fields null
    # means «unchanged».
    title: str | None = None
    body_md: str | None = None
    kind: str | None = None
    spec_code: str | None = None
    battery_id: int | None = None
    is_published: bool | None = None


class InstructionOrder(BaseModel):
    # The ids of ONE list — a post's or an article's — in the order dragged.
    ordered_ids: list[int]


def _etag_matches(header: str | None, etag: str) -> bool:
    if not header:
        return False
    if header.strip() == "*":
        return True
    return any(tag.strip().removeprefix("W/") == etag for tag in header.split(","))


def _byte_range(header: str | None, total: int) -> tuple[int, int] | None:
    """The range to send, as (first, last) inclusive; None to send the whole file.

    A header this cannot read, one asking for several ranges, and one whose
    end comes before its start (`bytes=500-100`, which RFC 9110 calls invalid
    and tells a server to ignore) are answered with the whole file — which
    every player copes with. A range that starts past the end is 416, with the
    length the client needs to ask again. At most RANGE_CHUNK_BYTES are sent.
    """
    if not header or not header.startswith("bytes=") or "," in header:
        return None
    first_text, _, last_text = header[len("bytes=") :].strip().partition("-")
    try:
        if not first_text:
            suffix = int(last_text)
            if suffix <= 0:
                return None
            first, last = max(0, total - suffix), total - 1
        else:
            first = int(first_text)
            last = int(last_text) if last_text else total - 1
            if last_text and last < first:
                return None
    except ValueError:
        return None
    if first >= total:
        raise HTTPException(
            status_code=416,
            detail=RANGE_UNSATISFIABLE,
            headers={"Content-Range": f"bytes */{total}"},
        )
    return first, min(last, total - 1, first + RANGE_CHUNK_BYTES - 1)


# --- reads ----------------------------------------------------------------


@router.get("", dependencies=[_read_rate])
async def list_instructions(
    spec_code: str | None = None,
    battery_id: int | None = None,
    kind: str | None = None,
    reader: Reader = Depends(instruction_reader),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """The list, filtered by post, by article and by kind; no bodies, files as metadata."""
    rows = await instruction_service.list_instructions(
        db,
        include_drafts=reader.may_see_drafts,
        spec_code=spec_code,
        battery_id=battery_id,
        kind=kind,
    )
    return {"status": "success", "data": rows}


@router.get("/media/{media_id}", dependencies=[_read_rate])
async def get_media(
    media_id: int,
    request: Request,
    reader: Reader = Depends(instruction_reader),
    db: AsyncSession = Depends(get_db),
) -> Response:
    """The file. 304 on a matching If-None-Match; 206 for a byte range of a photo or video."""
    head = await instruction_service.media_head(db, media_id, include_drafts=reader.may_see_drafts)
    etag = f'"{head.sha256}"'
    headers = {"ETag": etag, "Cache-Control": _CACHE_CONTROL}
    # A model is stored gzipped and sent as it lies to a browser that takes
    # gzip, so its answer varies by Accept-Encoding and a byte range over it
    # would be a range of the compressed stream: it is always sent whole.
    if head.kind == "model3d":
        headers["Vary"] = "Accept-Encoding"
    else:
        headers["Accept-Ranges"] = "bytes"
    if _etag_matches(request.headers.get("if-none-match"), etag):
        return Response(status_code=304, headers=headers)

    if head.kind == "model3d":
        body = await instruction_service.media_content(db, media_id)
        if "gzip" in request.headers.get("accept-encoding", "").lower():
            headers["Content-Encoding"] = "gzip"
        else:
            body = await asyncio.to_thread(gzip.decompress, body)
        return Response(content=body, media_type=head.content_type, headers=headers)

    wanted = _byte_range(request.headers.get("range"), head.byte_count)
    if wanted is None:
        body = await instruction_service.media_content(db, media_id)
        return Response(content=body, media_type=head.content_type, headers=headers)
    first, last = wanted
    body = await instruction_service.media_slice(db, media_id, first, last - first + 1)
    headers["Content-Range"] = f"bytes {first}-{last}/{head.byte_count}"
    return Response(content=body, status_code=206, media_type=head.content_type, headers=headers)


@router.get("/media/{media_id}/thumb", dependencies=[_read_rate])
async def get_media_thumb(
    media_id: int,
    request: Request,
    reader: Reader = Depends(instruction_reader),
    db: AsyncSession = Depends(get_db),
) -> Response:
    """The 512 px WebP a strip draws. A model has none (`has_thumb` false in the list)."""
    thumb, digest = await instruction_service.media_thumb(
        db, media_id, include_drafts=reader.may_see_drafts
    )
    etag = f'"{digest}-thumb"'
    headers = {"ETag": etag, "Cache-Control": _CACHE_CONTROL}
    if _etag_matches(request.headers.get("if-none-match"), etag):
        return Response(status_code=304, headers=headers)
    return Response(content=thumb, media_type="image/webp", headers=headers)


@router.get("/{instruction_id}", dependencies=[_read_rate])
async def get_instruction(
    instruction_id: int,
    reader: Reader = Depends(instruction_reader),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """One instruction with its markdown body. A draft is a 404 to everyone but its editors."""
    data = await instruction_service.get_instruction(
        db, instruction_id, include_drafts=reader.may_see_drafts
    )
    return {"status": "success", "data": data}


# --- writes ---------------------------------------------------------------


@router.post("")
async def create_instruction(
    data: InstructionCreate,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_manage),
) -> dict[str, Any]:
    created = await instruction_service.create_instruction(
        db,
        title=data.title,
        body_md=data.body_md,
        kind=data.kind,
        spec_code=data.spec_code,
        battery_id=data.battery_id,
        is_published=data.is_published,
        actor_name=current_user.full_name,
    )
    return {"status": "success", "data": created}


# Declared before `/{instruction_id}`: the path parameter would otherwise take
# «order» and answer 422 for a number that is not one.
@router.put("/order")
async def reorder_instructions(
    data: InstructionOrder,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_manage),
) -> dict[str, str]:
    await instruction_service.reorder_instructions(
        db, data.ordered_ids, actor_name=current_user.full_name
    )
    return {"status": "success"}


@router.put("/{instruction_id}")
async def update_instruction(
    instruction_id: int,
    data: InstructionUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_manage),
) -> dict[str, Any]:
    updated = await instruction_service.update_instruction(
        db,
        instruction_id,
        data.model_dump(exclude_unset=True),
        actor_name=current_user.full_name,
    )
    return {"status": "success", "data": updated}


@router.delete("/{instruction_id}")
async def delete_instruction(
    instruction_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_manage),
) -> dict[str, str]:
    await instruction_service.delete_instruction(
        db, instruction_id, actor_name=current_user.full_name
    )
    return {"status": "success"}


@router.post("/{instruction_id}/media", dependencies=[_upload_rate])
async def upload_media(
    instruction_id: int,
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_manage),
) -> dict[str, Any]:
    """Hang a photo, a video or a model on an instruction.

    `limit + 1` and never the whole thing, the catalogue's rule: `UploadFile`
    spools to disk past a megabyte, and an unbounded read is a way to fill the
    server's disk with one request. The 413 is answered here, before a byte is
    decoded — it is a fact about the request, not about the file inside it.
    What the file itself can be wrong about is a 422 out of the service.
    """
    raw = await file.read(instruction_service.MAX_MEDIA_BYTES + 1)
    if len(raw) > instruction_service.MAX_MEDIA_BYTES:
        raise HTTPException(status_code=413, detail=instruction_service.MEDIA_TOO_LARGE)
    if not raw:
        raise HTTPException(status_code=422, detail=FILE_EMPTY)

    # Before the decode, so a file for an instruction deleted in another tab
    # costs a query and not a probe.
    await instruction_service.require_instruction(db, instruction_id)
    prepared = await asyncio.to_thread(instruction_service.prepare_media, raw)
    media = await instruction_service.add_media(
        db,
        instruction_id,
        prepared,
        filename=file.filename,
        actor_name=current_user.full_name,
    )
    return {"status": "success", "data": media}


@router.delete("/media/{media_id}")
async def delete_media(
    media_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_manage),
) -> dict[str, str]:
    await instruction_service.delete_media(db, media_id, actor_name=current_user.full_name)
    return {"status": "success"}
