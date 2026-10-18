"""«Прохідна» -- the door's events and the plant's breaks («ХК-6», «ХК-7»).

Two routers in one module, because they are one feature:

* `router` under `/api/v1/hik/events`:
  - `GET /webhook` and `POST /webhook` -- **the one unauthenticated POST in
    the API** (with the verification GET beside it). The portal cannot carry a
    cookie, so the door is HMAC-SHA256(`HIK_WEBHOOK_SECRET`, timestamp + "." +
    raw body), the timestamp the `X-Hook-Timestamp` header within 5 minutes of
    now, compared in constant time. The GET handshake signs `timestamp.batch`
    under the derived key HMAC(secret, "verify"), never the push key. Both
    answer 503 while the secret is unset or the box is quarantined, 401 on a
    missing, malformed, stale or wrong signature (no body echoed, nothing of it
    logged); the push 413 past 64 KB; a rate limit per address. An accepted body is
    stored and committed before the 202; its days are recomputed after the
    response. Nothing here can change anything but `door_events` and
    `presence_days`.
  - `POST /import` (`MANAGE_SYSTEM`) -- a portal export, a dry run first.
  - `GET /day`, `GET /workers/{id}/days`, `GET /export.xlsx` (`VIEW_ALL_LOGS`,
    the right of the live attendance board, AND rank 5 -- decision D9) and
    `GET /summary`
    (`MANAGE_SYSTEM`, the Hik card's line).
* `breaks_router` under `/api/v1/director/work-breaks`: the list for anybody
  with the panel, add and retire under `MANAGE_SYSTEM`. No DELETE exists.
"""

from __future__ import annotations

import json
import os
from datetime import date, time, timedelta
from typing import Any

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
)
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from core import door_events as parser
from core.quarantine import is_quarantined
from core.ratelimit import RateLimit
from core.role_registry import SUPERVISOR_RANK
from core.security import Permission, RequirePermission, RequireRank
from core.timeutils import content_disposition, now_kyiv, today_kyiv
from database.config import get_db
from database.models import Worker
from services import door_ingest, presence, presence_export, work_breaks

router = APIRouter(prefix="/api/v1/hik/events", tags=["door-events"])
breaks_router = APIRouter(prefix="/api/v1/director/work-breaks", tags=["work-breaks"])

WEBHOOK_SECRET_ENV = presence.WEBHOOK_SECRET_ENV
WEBHOOK_LIMIT_BYTES = 64 * 1024
DOSSIER_MAX_DAYS = 366
DOSSIER_DEFAULT_DAYS = 31
NOT_CONFIGURED = "Вебхук не налаштовано: на сервері не задано секрет HIK_WEBHOOK_SECRET"
BAD_SIGNATURE = "Підпис вебхука відсутній, невірний або застарілий"
QUARANTINED = "Резервний сервер (QUARANTINE=1) події прохідної не приймає"
BAD_HANDSHAKE = "Перевірка вебхука: потрібні свіжий час (цифри) і простий номер пакета"
TOO_LARGE = "Тіло вебхука завелике — до 64 КБ"
BAD_DATE = "Невірний формат дати. Очікується РРРР-ММ-ДД"

_webhook_rate = Depends(RateLimit("hik_webhook", limit=600, window=60))
_view = RequirePermission(Permission.VIEW_ALL_LOGS)
# The door's reads are rank 5 as well as the right (decision D9; the «ХК-6»
# review): a foreman (rank 3) and HR (rank 4) hold `view_all_logs` for the
# attendance board and must not read the plant's door times by it.
DOOR_REFUSAL = "Прохідну відкривають лише керівник зміни, директор і програміст."
_door_rank = Depends(RequireRank(SUPERVISOR_RANK, DOOR_REFUSAL))
_manage = RequirePermission(Permission.MANAGE_SYSTEM)


def _secret() -> str:
    """Read at call time, so a test (or a rotation) sees the new value."""
    return os.getenv(WEBHOOK_SECRET_ENV, "").strip()


def _day(value: str | None, default: date) -> date:
    if not value:
        return default
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise HTTPException(status_code=422, detail=BAD_DATE) from None


# ===========================================================================
# The webhook
# ===========================================================================


@router.get("/webhook", dependencies=[_webhook_rate])
async def verify_webhook(request: Request) -> Response:
    """The portal's verification handshake: sign `timestamp.batch` back.

    «за довідником — не підтверджено»: the headers and the format are the
    sketch's. The answer is under a key derived from the secret, never the
    push's key, and only for a fresh digit timestamp and a plain batch id --
    so nothing this GET signs can pass as a pushed body (`core.door_events`).
    """
    secret = _secret()
    if not secret:
        raise HTTPException(status_code=503, detail=NOT_CONFIGURED)
    # The standby box never completes a handshake: the portal must not register it.
    if is_quarantined():
        raise HTTPException(status_code=503, detail=QUARANTINED)
    timestamp = request.headers.get(parser.TIMESTAMP_HEADER, "")
    batch = request.headers.get(parser.BATCH_HEADER, "")
    if not parser.handshake_ok(timestamp, batch, now_kyiv()):
        raise HTTPException(status_code=401, detail=BAD_HANDSHAKE)
    return Response(
        status_code=200,
        headers={parser.SIGNATURE_HEADER: parser.verification_answer(secret, timestamp, batch)},
    )


async def _capped_body(request: Request) -> bytes:
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > WEBHOOK_LIMIT_BYTES:
        raise HTTPException(status_code=413, detail=TOO_LARGE)
    chunks: list[bytes] = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > WEBHOOK_LIMIT_BYTES:
            raise HTTPException(status_code=413, detail=TOO_LARGE)
        chunks.append(chunk)
    return b"".join(chunks)


@router.post("/webhook", status_code=202, dependencies=[_webhook_rate])
async def receive_webhook(
    request: Request,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
) -> JSONResponse:
    """Store the pushed events; recompute their days after the response."""
    secret = _secret()
    if not secret:
        raise HTTPException(status_code=503, detail=NOT_CONFIGURED)
    # The standby box: a push routed here by mistake is answered 503, so the
    # portal retries it against the live server rather than losing it.
    if is_quarantined():
        raise HTTPException(status_code=503, detail=QUARANTINED)
    body = await _capped_body(request)
    if not parser.signature_ok(
        secret,
        request.headers.get(parser.TIMESTAMP_HEADER),
        body,
        request.headers.get(parser.SIGNATURE_HEADER),
        now_kyiv(),
    ):
        raise HTTPException(status_code=401, detail=BAD_SIGNATURE)
    decoded: Any
    try:
        decoded = json.loads(body.decode("utf-8")) if body else []
    except (UnicodeDecodeError, ValueError):
        # Signed, so it is the portal's -- kept unread rather than refused.
        decoded = {"body": body.decode("utf-8", errors="replace")}
    result = await door_ingest.ingest_body(db, decoded)
    background_tasks.add_task(presence.recompute_detached, sorted(result.pairs))
    return JSONResponse(
        status_code=202,
        content={
            "status": "accepted",
            "data": {
                "received": result.received,
                "inserted": result.inserted,
                "unparsed": result.unparsed,
            },
        },
    )


# ===========================================================================
# The import
# ===========================================================================


@router.post("/import", dependencies=[Depends(RateLimit("hik_events_import", 30, 600))])
async def import_export(
    file: UploadFile = File(...),
    dry_run: bool = Query(True),
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_manage),
) -> dict[str, Any]:
    """«Імпортувати вивантаження порталу»: count first, write on the second press."""
    raw = await file.read(door_ingest.IMPORT_LIMIT_BYTES + 1)
    if len(raw) > door_ingest.IMPORT_LIMIT_BYTES:
        raise HTTPException(
            status_code=413, detail="Файл завеликий — до 5 МБ; вивантажте коротший період"
        )
    result = await door_ingest.import_file(
        db, raw, file.filename or "файл", current_user.full_name, dry_run=dry_run
    )
    return {"status": "success", "data": result.as_dict()}


# ===========================================================================
# The reads
# ===========================================================================


@router.get("/day", dependencies=[_door_rank])
async def day_board(
    day: str | None = Query(None, alias="date"),
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_view),
) -> dict[str, Any]:
    """The «Прохідна» tab for one date (default today)."""
    return {"status": "success", "data": await presence.day_board(db, _day(day, today_kyiv()))}


@router.get("/workers/{worker_id}/days", dependencies=[_door_rank])
async def worker_days(
    worker_id: int,
    date_from: str | None = Query(None),
    date_to: str | None = Query(None),
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_view),
) -> dict[str, Any]:
    """One person's days at the door, for the dossier (default the last 31 days)."""
    until = _day(date_to, today_kyiv())
    since = _day(date_from, until - timedelta(days=DOSSIER_DEFAULT_DAYS - 1))
    if since > until:
        raise HTTPException(status_code=422, detail="Кінець періоду раніше за початок")
    if (until - since).days + 1 > DOSSIER_MAX_DAYS:
        raise HTTPException(
            status_code=422, detail=f"Період — до {DOSSIER_MAX_DAYS} днів; оберіть коротший"
        )
    return {"status": "success", "data": await presence.worker_days(db, worker_id, since, until)}


@router.get(
    "/export.xlsx",
    dependencies=[_door_rank, Depends(RateLimit("door_export", 30, 600))],
)
async def export_period(
    date_from: str | None = Query(None),
    date_to: str | None = Query(None),
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_view),
) -> StreamingResponse:
    """«Завантажити Excel»: the period's days, one row per person per day (≤ 92 days)."""
    first, last = presence_export.default_period(today_kyiv())
    since = _day(date_from, first)
    until = _day(date_to, last)
    output = await presence_export.workbook(db, since, until, current_user.full_name)
    return StreamingResponse(
        output,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers=content_disposition(presence_export.file_name(since, until)),
    )


@router.get("/summary")
async def summary(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_manage),
) -> dict[str, Any]:
    """The Hik card's line: today's events, the unread ones, the webhook's state."""
    return {"status": "success", "data": await presence.door_summary(db)}


# ===========================================================================
# The breaks («ХК-7»)
# ===========================================================================


class BreakIn(BaseModel):
    """A new break. The service checks every field and refuses in Ukrainian."""

    name: str = Field(max_length=80)
    starts: time
    ends: time
    days_mask: int = work_breaks.EVERY_DAY
    deducted: bool = True
    valid_from: date | None = None


class RetireIn(BaseModel):
    retired_on: date | None = None


@breaks_router.get("")
async def list_breaks(
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(RequirePermission(Permission.ACCESS_CONTROL_PANEL)),
) -> dict[str, Any]:
    return {"status": "success", "data": await work_breaks.list_breaks(db)}


@breaks_router.post("", dependencies=[Depends(RateLimit("work_breaks", 60, 600))])
async def add_break(
    body: BreakIn,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_manage),
) -> dict[str, Any]:
    await work_breaks.add_break(
        db,
        name=body.name,
        starts=body.starts,
        ends=body.ends,
        days_mask=body.days_mask,
        deducted=body.deducted,
        valid_from=body.valid_from,
        actor_name=current_user.full_name,
    )
    return {"status": "success", "data": await work_breaks.list_breaks(db)}


@breaks_router.post("/{break_id}/retire", dependencies=[Depends(RateLimit("work_breaks", 60, 600))])
async def retire_break(
    break_id: int,
    body: RetireIn | None = None,
    db: AsyncSession = Depends(get_db),
    current_user: Worker = Depends(_manage),
) -> dict[str, Any]:
    await work_breaks.retire_break(
        db, break_id, body.retired_on if body else None, current_user.full_name
    )
    return {"status": "success", "data": await work_breaks.list_breaks(db)}
