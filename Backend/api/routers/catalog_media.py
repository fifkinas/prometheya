"""Reading and writing the picture or the 3D model on a catalogue card («Ж-2»).

Its own router rather than routes under `/admin`, for the reason `workers.py`
gives about a face: `/api/v1/admin/...` carries `RequirePermission` on every
route it holds, and a file behind that prefix is a file a foreman cannot load.
Everyone signed in may READ any of these — the owner's decision of 25.08.2026,
recorded in workers.py lines 9-11 — and the instruction pages of batch «И» are
built on that being true: an assembler standing at a bench is not a director.

The line is drawn at signed in. `public.py` is where routes without a session
live, and this is not one of them.

Since «У-4» (02.10.2026) the two READS also answer a station: the assembly
card and the card after every scan draw the model of the article, and the
wall screen holds only the kiosk cookie. The rule is the instructions' reader
word for word — a signed-in person anywhere, else a valid kiosk cookie from
the factory LAN — and it is that very dependency, not a copy, so the two doors
cannot drift. Writing is untouched.

Writing splits by what is being written to, and the split is the one
`director.py:1357` already makes for material kinds: a battery card and a cell
are the system's own catalogue (MANAGE_SYSTEM), while a material is the
warehouse's (MANAGE_WAREHOUSE) — a storekeeper photographs the reel of wire
they just booked in without being handed the key to the whole panel. The right
is checked INSIDE the handler rather than by `RequirePermission` in the
decorator, because which right applies is not known until the path has been
parsed; the refusal is worded exactly as `RequirePermission` words it, so a
panel that reads the sentence cannot tell the two apart.
"""

from __future__ import annotations

import asyncio
import gzip
from typing import Any, Literal

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, Response, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.requests import ClientDisconnect

from api.routers.auth import cookie_worker_subject
from api.routers.instructions import Reader, instruction_reader
from core.logger import logger
from core.ratelimit import RateLimit
from core.security import Permission, get_current_user, permissions_for
from database.config import get_db
from database.models import CatalogMedia, Worker
from services import catalog_media_service, model_jobs

router = APIRouter(prefix="/api/v1/catalog", tags=["catalog"])

# A person signed in, or a station on the LAN with its kiosk cookie («У-4»).
catalog_media_reader = instruction_reader

# A month, and immutable, which is only safe because the URL carries `?v=` —
# the first sixteen characters of the file's own sha256. Replacing the file
# changes the digest, every reader ships the new one, and the browser is asking
# about a different URL rather than being asked to re-check this one. Private,
# because a proxy on the way must not keep the plant's catalogue for the next
# person who asks.
_CACHE_CONTROL = "private, max-age=2592000, immutable"

OwnerKind = Literal["battery", "cell", "material"]
MediaKind = Literal["photo", "model3d"]


def _assert_may_write(user: Worker, owner_kind: str) -> None:
    """The write right for this owner, or the same 403 RequirePermission raises."""
    needed = Permission.MANAGE_WAREHOUSE if owner_kind == "material" else Permission.MANAGE_SYSTEM
    if needed not in permissions_for(user):
        raise HTTPException(
            status_code=403,
            detail=f"Відмова в доступі. Потрібне право: {needed.value}",
        )


async def _read_capped(file: UploadFile, limit: int) -> tuple[bytes, int]:
    """The body, read with a ceiling, and how large the whole upload claims to be.

    `limit + 1` and never the whole thing: `UploadFile` spools to disk past a
    megabyte, so an unbounded read is not a memory problem — it is a way to
    fill the server's disk with one long request. The declared size is read off
    the multipart part rather than off what was read, because the refusal names
    the file's real size and «6,0 МБ» on a 140 MB export would be a lie the
    director could not act on.
    """
    raw = await file.read(limit + 1)
    declared = file.size if file.size is not None else len(raw)
    return raw, declared


async def _bytes_for(request: Request, row: CatalogMedia) -> Response:
    """The card's stored file — see `_serve`."""
    return await _serve(
        request, row.content, encoding=row.content_encoding, media_type=row.content_type
    )


async def _serve(request: Request, content: bytes, *, encoding: str, media_type: str) -> Response:
    """The stored file, compressed or not, depending on what the browser accepts.

    A model is stored gzipped and handed over exactly as it lies whenever the
    request says it can take it — 4.6 MB of glTF leaves as 1.9 MB, with no
    nginx change and no compression work per request. A client that does not
    advertise gzip (curl with no flags, a scripted importer) gets it
    decompressed instead of getting bytes it cannot read; that path costs CPU,
    which is why the header is honoured rather than assumed.

    `Vary: Accept-Encoding` is not optional here. Without it a cache that saw
    the gzipped answer would hand those bytes to the next client whether or not
    it asked for gzip, and the file would arrive as noise.
    """
    headers = {"Cache-Control": _CACHE_CONTROL, "Vary": "Accept-Encoding"}
    body = content
    if encoding == "gzip":
        if "gzip" in request.headers.get("accept-encoding", "").lower():
            headers["Content-Encoding"] = "gzip"
        else:
            body = await asyncio.to_thread(gzip.decompress, content)
    # The media type is stated exactly, and it has to be: every answer this
    # server sends carries `X-Content-Type-Options: nosniff` (main.py), so a
    # browser told the wrong type will not guess its way back to the right one.
    return Response(content=body, media_type=media_type, headers=headers)


def _stored_view(row: CatalogMedia) -> dict[str, Any]:
    """What the panel learns after a file lands on a card — an upload or a confirm."""
    return {
        "kind": row.kind,
        # The cache key the panel appends as `?v=`. Sixteen hex characters
        # of the digest of the DECOMPRESSED file, so re-gzipping an
        # unchanged model does not read as a replacement.
        "v": row.sha256[:16],
        "thumb_v": row.thumb_sha256[:16] if row.thumb_sha256 else None,
        "byte_size": row.byte_size,
        "report": row.report,
        # The manifest, so the panel can list «Комірки 21700 — 162» the
        # moment the upload is accepted. It is also inside the stored file
        # as root extras, which is where the viewer reads it from; the two
        # are the same list, written once by the classifier. Unwrapped from
        # the object the jsonb column holds it in, so the answer carries the
        # bare array the file does. Null for a photograph, and for a model
        # on a cell or a material, where the layer rules do not run.
        "layers": (row.layers or {}).get("layers"),
    }


@router.get("/{owner_kind}/{owner_id}/{kind}")
async def get_catalog_media(
    request: Request,
    owner_kind: OwnerKind,
    owner_id: int,
    kind: MediaKind,
    db: AsyncSession = Depends(get_db),
    _viewer: Reader = Depends(catalog_media_reader),
) -> Response:
    """The stored photograph or model.

    `owner_kind` and `kind` are `Literal`s rather than strings, so FastAPI
    answers 422 to anything else before this function runs and no handler below
    has to defend against a fourth owner or a third media kind.

    The `?v=` the callers append is deliberately not read, exactly as in
    `workers.py`. It exists to make the URL change when the file does; the
    server always answers with what it currently holds, so a stale `v` gets the
    current file rather than a 404 for a version that no longer exists.
    """
    row = await catalog_media_service.load(db, owner_kind=owner_kind, owner_id=owner_id, kind=kind)
    return await _bytes_for(request, row)


@router.get("/{owner_kind}/{owner_id}/{kind}/thumb")
async def get_catalog_media_thumb(
    owner_kind: OwnerKind,
    owner_id: int,
    kind: MediaKind,
    db: AsyncSession = Depends(get_db),
    _viewer: Reader = Depends(catalog_media_reader),
) -> Response:
    """The 512-pixel thumbnail — always WebP, whatever the file behind it is.

    A separate query from the file itself, never `load(...).thumb`: a catalogue
    screen drawing thirty cards would otherwise pull thirty models out of
    Postgres to show thirty small pictures.
    """
    thumb, _digest = await catalog_media_service.load_thumb(
        db, owner_kind=owner_kind, owner_id=owner_id, kind=kind
    )
    return Response(
        content=thumb,
        media_type="image/webp",
        headers={"Cache-Control": _CACHE_CONTROL, "Vary": "Accept-Encoding"},
    )


@router.post(
    "/{owner_kind}/{owner_id}/{kind}",
    dependencies=[Depends(RateLimit("catalog_media", limit=60, window=600))],
)
async def upload_catalog_media(
    owner_kind: OwnerKind,
    owner_id: int,
    kind: MediaKind,
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(get_current_user),
) -> dict[str, Any]:
    """Put a photograph or a model on a card, replacing whatever was there.

    Rate-limited because of what sits behind it: an accepted model is a glTF
    chunk parsed, classified, stamped, re-serialised and gzipped at level 9,
    and a burst of those arriving together is the whole backend doing nothing
    else. Sixty per ten minutes is above the way a director works — filling in
    a catalogue card by card — and well below a script.

    The size ceiling is answered HERE, with 413, before a byte is decoded: the
    person is being told the request was too large, which is a fact about the
    request and not about the glTF inside it. Everything the file itself can be
    wrong about is a 422 out of the service, each naming what was measured and
    the command that repairs it.
    """
    _assert_may_write(current_user, owner_kind)

    if kind == "model3d":
        raw, declared = await _read_capped(file, catalog_media_service.MAX_MODEL_BYTES)
        if len(raw) > catalog_media_service.MAX_MODEL_BYTES:
            raise HTTPException(
                status_code=413, detail=catalog_media_service.too_large_refusal(declared)
            )
    else:
        raw, _declared = await _read_capped(file, catalog_media_service.MAX_PHOTO_BYTES)
        if len(raw) > catalog_media_service.MAX_PHOTO_BYTES:
            raise HTTPException(status_code=413, detail="Файл завеликий — оберіть фото до 10 МБ")
    if not raw:
        raise HTTPException(status_code=422, detail="Файл порожній")

    prepared: catalog_media_service.PreparedModel | catalog_media_service.PreparedPhoto
    if kind == "model3d":
        prepared = await catalog_media_service.prepare_model_async(raw, owner_kind=owner_kind)
    else:
        prepared = await catalog_media_service.prepare_photo_async(raw)

    row = await catalog_media_service.store(
        db,
        owner_kind=owner_kind,
        owner_id=owner_id,
        kind=kind,
        prepared=prepared,
        actor_name=current_user.full_name,
    )
    return {"status": "success", "data": _stored_view(row)}


@router.put(
    "/{owner_kind}/{owner_id}/model3d/thumb",
    dependencies=[Depends(RateLimit("catalog_media", limit=60, window=600))],
)
async def upload_model_snapshot(
    owner_kind: OwnerKind,
    owner_id: int,
    snapshot: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(get_current_user),
) -> dict[str, Any]:
    """The picture the viewer takes of a model's first framed view.

    There is no renderer in the backend image and there is deliberately no glTF
    library to add one, so a model's thumbnail can only come from the browser
    that just drew it. The panel posts it once, straight after the upload, and
    the card stops showing a file name.

    Capped at the photograph ceiling rather than the model one, because that is
    what this is: a 512-pixel WebP the canvas produced. It is re-encoded rather
    than trusted — see `prepare_snapshot`.
    """
    _assert_may_write(current_user, owner_kind)

    raw, _declared = await _read_capped(snapshot, catalog_media_service.MAX_PHOTO_BYTES)
    if len(raw) > catalog_media_service.MAX_PHOTO_BYTES:
        raise HTTPException(status_code=413, detail="Файл завеликий — оберіть фото до 10 МБ")
    if not raw:
        raise HTTPException(status_code=422, detail="Файл порожній")

    thumb, digest = await catalog_media_service.prepare_snapshot_async(raw)
    await catalog_media_service.store_snapshot(
        db, owner_kind=owner_kind, owner_id=owner_id, thumb=thumb, thumb_sha256=digest
    )
    return {"status": "success", "data": {"thumb_v": digest[:16]}}


@router.delete("/{owner_kind}/{owner_id}/{kind}")
async def delete_catalog_media(
    owner_kind: OwnerKind,
    owner_id: int,
    kind: MediaKind,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(get_current_user),
) -> dict[str, str]:
    """Take the file off a card. The card goes back to its name and its numbers."""
    _assert_may_write(current_user, owner_kind)
    await catalog_media_service.remove(
        db,
        owner_kind=owner_kind,
        owner_id=owner_id,
        kind=kind,
        actor_name=current_user.full_name,
    )
    return {"status": "success"}


# --- the big door («Р-25») ----------------------------------------------------
#
# A model past the instant door's 6 MiB is not refused any more: it is streamed
# into the spool, checked from its JSON chunk, and queued for
# `services.model_worker`, and the floor keeps the old model until somebody
# presses «Підтвердити». Four routes on `model3d/pending`, every one behind the
# write right — the kiosk reader never reaches a pending model, by the gate and
# by the table (`catalog_media_jobs` is not what `catalog_media_reader` reads).


@router.put(
    "/{owner_kind}/{owner_id}/model3d/pending",
    status_code=202,
    dependencies=[
        Depends(
            RateLimit("model_pending_upload", limit=3, window=600, key_by=cookie_worker_subject)
        )
    ],
)
async def upload_pending_model(
    request: Request,
    owner_kind: OwnerKind,
    owner_id: int,
    name: str = Query("", max_length=255),
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(get_current_user),
) -> dict[str, Any]:
    """Queue an export up to 500 MB for compression on the server.

    The body is the raw `.glb` (`Content-Type: model/gltf-binary`), never
    multipart: a multipart part is spooled by Starlette into the container's
    `/tmp` before the handler sees a byte, and 500 MB would then be written
    twice. `?name=` carries the file name the person picked, printed back to
    them in the queue and in the Telegram line.

    Three uploads per ten minutes per person: each one is minutes of two cores
    on the plant server, and a fourth inside ten minutes is a script or a
    mistake. Counted per payroll number, not per address — the whole plant
    leaves through one.

    The order of refusals is the order of cost: the declared size (413, nothing
    read), the spool's room (507), the streamed count (413, the part deleted),
    an empty body, then the JSON-only checks in a thread (422, the part
    deleted). The database transaction of the owner check is committed before
    the body is read, so a quarter of an hour of upload holds no connection.
    """
    _assert_may_write(current_user, owner_kind)
    await model_jobs.require_owner(db, owner_kind, owner_id)
    # A commit, not a rollback, closes the transaction before the body is
    # read. A rollback expires every instance the session holds whatever
    # `expire_on_commit` says, `current_user` included, and `receive_upload`
    # reading `actor.id` after a quarter of an hour of upload would then try
    # to lazy-load it and die with MissingGreenlet; a commit with
    # `expire_on_commit=False` (database/config.py) expires nothing, keeps
    # whatever `get_current_user` wrote, and releases the connection all the same.
    await db.commit()

    declared_header = request.headers.get("content-length", "")
    declared = int(declared_header) if declared_header.isdigit() else 0
    if declared > model_jobs.MAX_MODEL_UPLOAD_BYTES:
        raise model_jobs.UploadTooLargeError(model_jobs.upload_too_large_refusal(declared))
    await model_jobs.assert_spool_has_room(declared)

    try:
        part, size = await model_jobs.spool_upload(
            request.stream(), limit=model_jobs.MAX_MODEL_UPLOAD_BYTES
        )
    except ClientDisconnect as exc:
        # The person closed the tab or lost the Wi-Fi; the part is already gone.
        logger.info(f"[МОДЕЛІ] Завантаження перервано клієнтом: {owner_kind} {owner_id}")
        raise HTTPException(status_code=400, detail="Завантаження перервано") from exc

    try:
        if size == 0:
            raise HTTPException(status_code=422, detail=model_jobs.EMPTY_FILE)
        measured = await asyncio.to_thread(model_jobs.precheck, part, owner_kind=owner_kind)
        await model_jobs.receive_upload(
            db,
            owner_kind=owner_kind,
            owner_id=owner_id,
            part=part,
            size=size,
            original_name=model_jobs.clean_name(name),
            measured=measured,
            actor=current_user,
        )
    except BaseException:
        # Refused, raced, or the commit failed: the part goes. After a
        # successful rename it is no longer there and this is a no-op.
        await asyncio.to_thread(part.unlink, missing_ok=True)
        raise

    state = await model_jobs.pending_state(db, owner_kind=owner_kind, owner_id=owner_id)
    return {"status": "success", "data": state}


@router.get("/{owner_kind}/{owner_id}/model3d/pending")
async def get_pending_model(
    owner_kind: OwnerKind,
    owner_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(get_current_user),
) -> dict[str, Any]:
    """The card's queued model, whether the worker answers, and what the floor sees now.

    Polled by the panel every five seconds while a job is queued or running,
    so it carries no rate limit and reads no bytes.
    """
    _assert_may_write(current_user, owner_kind)
    state = await model_jobs.pending_state(db, owner_kind=owner_kind, owner_id=owner_id)
    return {"status": "success", "data": state}


@router.get("/{owner_kind}/{owner_id}/model3d/pending/file")
async def get_pending_model_file(
    request: Request,
    owner_kind: OwnerKind,
    owner_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(get_current_user),
) -> Response:
    """The compressed result of a ready job, for the preview before «Підтвердити».

    The same month-long `immutable` answer as the live file: the panel asks
    for it with `?v=` set to the job's own digest, so a re-upload that ends in
    different bytes is a different URL.
    """
    _assert_may_write(current_user, owner_kind)
    job = await model_jobs.load_ready(db, owner_kind=owner_kind, owner_id=owner_id)
    return await _serve(
        request,
        job.content or b"",
        encoding="gzip",
        media_type=catalog_media_service.MODEL_CONTENT_TYPE,
    )


@router.post(
    "/{owner_kind}/{owner_id}/model3d/pending/confirm",
    dependencies=[Depends(RateLimit("catalog_media", limit=60, window=600))],
)
async def confirm_pending_model(
    owner_kind: OwnerKind,
    owner_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(get_current_user),
) -> dict[str, Any]:
    """Put the ready result on the card — from this moment the tables show it.

    Whoever holds the write right may confirm, not only the uploader: a
    director reviewing the programmer's upload should not have to ask him to
    press the button.
    """
    _assert_may_write(current_user, owner_kind)
    row = await model_jobs.confirm(
        db, owner_kind=owner_kind, owner_id=owner_id, actor_name=current_user.full_name
    )
    return {"status": "success", "data": _stored_view(row)}


@router.delete("/{owner_kind}/{owner_id}/model3d/pending", status_code=204)
async def delete_pending_model(
    owner_kind: OwnerKind,
    owner_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(get_current_user),
) -> Response:
    """Drop the card's job in whatever state it is in, with its spool files.

    A job the worker is running is orphaned rather than stopped: the worker's
    last UPDATE then names no row, and it throws its output away.
    """
    _assert_may_write(current_user, owner_kind)
    await model_jobs.discard(
        db, owner_kind=owner_kind, owner_id=owner_id, actor_name=current_user.full_name
    )
    return Response(status_code=204)
