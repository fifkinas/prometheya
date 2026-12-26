"""The queue of big model uploads («Р-25»): the spool, the job rows, the four acts.

A model up to 6 MiB still goes through the instant door (`POST …/model3d`,
`catalog_media_service.prepare_model`) and lands on the card at once. Anything
bigger — the owner's 145 MB export is the case this exists for — comes through
`PUT …/model3d/pending`, is streamed into a file under `SPOOL_DIR`, and waits
in `catalog_media_jobs` for `services.model_worker` to run the seven passes
over it. Nothing pending is ever written to `catalog_media`: the floor keeps
the old model until somebody presses «Підтвердити» (the owner's answer of
03.10.2026), and that promise is the table's, not a filter in the readers.

What lives in the spool, by name:
- `upload-<uuid>.part` — a body still arriving, or one the precheck refused;
- `<job id>.in.glb` — the export as the uploader sent it;
- `<job id>.step<n>.glb` — the worker's pass outputs, two alive at a time.
A file no `queued` or `processing` job names is swept after a day by the
worker; a failed job's input is kept that long on purpose, so a refusal the
owner argues with can be re-run by hand from the file.

`SPOOL_DIR` is read through `spool_dir()` on every call rather than bound at
import, because the tests point it at a temporary directory.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from datetime import timedelta
from pathlib import Path
from typing import Any

from redis.exceptions import RedisError
from sqlalchemy import delete, exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from core.errors import ConflictError, DomainError, NotFoundError, ValidationError
from core.glb import GlbError, GlbJsonTooLargeError, read_glb_json
from core.logger import logger
from core.redis_client import redis_client
from core.stealth import copied_name
from database.config import AsyncSessionLocal
from database.models import AdminActionLog, CatalogMedia, CatalogMediaJob, Worker
from services import catalog_media_service as media
from services import catalog_tuning_service

MIB = 1024 * 1024
GIB = 1024 * MIB

# The owner's answer of 03.10.2026 («500 МБ»): his own export is 145 MB, and a
# ceiling three times that is room for the 8S4P pack without opening the door
# to anything the worker's 3 GB cannot hold. The browser checks the same number
# before it sends a byte, so this is a refusal a person meets only with curl.
MAX_MODEL_UPLOAD_BYTES = 500 * MIB

# Sixteen 500 MB exports, or a failed day's worth of them, on a disk the plant
# had 52 GB free on (read-only, 03.10.2026). Past it an upload is refused with
# 507 rather than allowed to fill the volume Postgres shares.
SPOOL_MAX_BYTES = 8 * GIB

# The JSON chunk is read whole into memory by the precheck; the owner's export
# carries ≈ 2 MB of it. 32 MB is a file that is not a model a phone can show.
MAX_GLB_JSON_BYTES = 32 * MIB

SPOOL_DIR = Path("/var/spool/prometheya/models")

# Set by the worker every 30 s with a 90 s TTL (`model_worker.HEARTBEAT_*`).
WORKER_ALIVE_KEY = "model_worker:alive"

# How long a job may sit `queued` before the minute pulse asks whether the
# worker is alive (`worker_check`). Two minutes: twenty-four of the worker's
# polls, and short enough that the uploader still has the panel open.
STALE_QUEUE_SECONDS = 120

# The body arrives in Starlette's chunks of tens of kilobytes; writing each
# through a thread would be thousands of hops for one file, so they are
# gathered to a megabyte first. The event loop never waits on the disk.
WRITE_CHUNK_BYTES = MIB

JOB_STATUSES = ("queued", "processing", "ready", "failed")

NO_JOB = "Завдання на стиснення для цієї картки немає - завантажте файл ще раз"
STILL_PROCESSING = "Модель ще обробляється"
FAILED_JOB = "Модель не пройшла обробку - видаліть завдання й завантажте інший файл"
# «Р-25g-b»: «Підтвердити» from the tuning screen carries the version it tuned;
# another upload replaced the job meanwhile.
PENDING_CHANGED = (
    "Обробили іншу модель, поки ви налаштовували - оновіть сторінку. Ваші чернетки збережено"
)
NO_READY = "Обробленої моделі немає - завдання ще в черзі або його видалено"
EMPTY_FILE = "Файл порожній"

_JOB_OWNER_COLUMNS: dict[str, InstrumentedAttribute[int | None]] = {
    "battery": CatalogMediaJob.battery_id,
    "cell": CatalogMediaJob.cell_id,
    "material": CatalogMediaJob.material_id,
}

_LIVE_OWNER_COLUMNS: dict[str, InstrumentedAttribute[int | None]] = {
    "battery": CatalogMedia.battery_id,
    "cell": CatalogMedia.cell_id,
    "material": CatalogMedia.material_id,
}


class UploadTooLargeError(DomainError):
    """The request is bigger than the big door takes. A fact about the request."""

    status_code = 413


class SpoolFullError(DomainError):
    """The spool would pass its cap. Insufficient Storage, and it says how much is queued."""

    status_code = 507


# --- sentences --------------------------------------------------------------


def upload_too_large_refusal(byte_count: int) -> str:
    return (
        f"Файл {media._megabytes(byte_count)} МБ - більше за "
        f"{MAX_MODEL_UPLOAD_BYTES // MIB} МБ. Експортуйте модель без зайвих вузлів "
        "або стисніть на ПК (scripts/model-pipeline)."
    )


def spool_full_refusal(used_bytes: int) -> str:
    return (
        f"Сховище для моделей заповнене: {media._decimal(used_bytes / GIB)} ГБ у черзі. "
        "Дочекайтеся обробки або видаліть завдання, що чекають."
    )


def json_too_large_refusal(declared: int) -> str:
    return (
        f"JSON-частина файлу {media._megabytes(declared)} МБ - більша за "
        f"{MAX_GLB_JSON_BYTES // MIB} МБ; це не модель, яку можна показати"
    )


# --- the spool ----------------------------------------------------------------


def spool_dir() -> Path:
    return SPOOL_DIR


def input_path(job_id: int) -> Path:
    return spool_dir() / f"{job_id}.in.glb"


def step_path(job_id: int, step: int) -> Path:
    return spool_dir() / f"{job_id}.step{step}.glb"


def job_files(job_id: int) -> list[Path]:
    """Every spool file of one job. `7.*` never matches `70.in.glb`."""
    directory = spool_dir()
    if not directory.is_dir():
        return []
    return list(directory.glob(f"{job_id}.*"))


def delete_files(job_id: int) -> int:
    """Remove a job's spool files; how many went. Sync — call it in a thread."""
    removed = 0
    for path in job_files(job_id):
        path.unlink(missing_ok=True)
        removed += 1
    return removed


def spool_used_bytes() -> int:
    """What the spool holds now, every file counted. Sync — call it in a thread."""
    directory = spool_dir()
    if not directory.is_dir():
        return 0
    total = 0
    for path in directory.iterdir():
        try:
            if path.is_file():
                total += path.stat().st_size
        except FileNotFoundError:
            # The worker deleted it between the listing and the stat.
            continue
    return total


async def assert_spool_has_room(declared: int) -> None:
    """507 when the spool plus this upload would pass `SPOOL_MAX_BYTES`."""
    used = await asyncio.to_thread(spool_used_bytes)
    if used + max(declared, 0) > SPOOL_MAX_BYTES:
        raise SpoolFullError(spool_full_refusal(used))


async def spool_upload(chunks: AsyncIterator[bytes], *, limit: int) -> tuple[Path, int]:
    """Stream a request body into a `.part` file, refusing at `limit`; (path, bytes).

    The count is checked on every chunk, so a body that lied in its
    Content-Length, or sent none, is stopped at the cap rather than at the end
    of the disk. Any failure — the cap, the client hanging up — deletes the
    part file before the exception leaves.
    """
    directory = spool_dir()
    await asyncio.to_thread(directory.mkdir, parents=True, exist_ok=True)
    part = directory / f"upload-{uuid.uuid4().hex}.part"
    handle = await asyncio.to_thread(part.open, "wb")
    written = 0
    pending: list[bytes] = []
    pending_bytes = 0
    try:
        async for chunk in chunks:
            if not chunk:
                continue
            written += len(chunk)
            if written > limit:
                raise UploadTooLargeError(upload_too_large_refusal(written))
            pending.append(chunk)
            pending_bytes += len(chunk)
            if pending_bytes >= WRITE_CHUNK_BYTES:
                await asyncio.to_thread(handle.write, b"".join(pending))
                pending.clear()
                pending_bytes = 0
        if pending:
            await asyncio.to_thread(handle.write, b"".join(pending))
        await asyncio.to_thread(handle.close)
    except BaseException:
        await asyncio.to_thread(handle.close)
        await asyncio.to_thread(part.unlink, missing_ok=True)
        raise
    return part, written


def precheck(path: Path, *, owner_kind: str) -> dict[str, Any]:
    """The JSON-only refusals on the spooled file. Sync — call it in a thread.

    Reads 20 bytes and the JSON chunk; the binary chunk — the 140 MB of the
    owner's export — is never touched. Spec/gloss is not asked: the worker's
    first pass converts it.
    """
    try:
        with path.open("rb") as handle:
            gltf = read_glb_json(handle, max_json_bytes=MAX_GLB_JSON_BYTES)
    except GlbJsonTooLargeError as exc:
        raise ValidationError(json_too_large_refusal(exc.declared)) from exc
    except GlbError as exc:
        raise ValidationError(media.NOT_A_GLB_REFUSAL) from exc
    return media.precheck_export(gltf, owner_kind=owner_kind)


# --- rows ---------------------------------------------------------------------


def _job_column(owner_kind: str) -> InstrumentedAttribute[int | None]:
    column = _JOB_OWNER_COLUMNS.get(owner_kind)
    if column is None:
        raise ValueError(f"unknown owner kind {owner_kind!r}")
    return column


async def _job_for(
    db: AsyncSession, owner_kind: str, owner_id: int, *, lock: bool = False
) -> CatalogMediaJob | None:
    stmt = select(CatalogMediaJob).where(_job_column(owner_kind) == owner_id)
    if lock:
        stmt = stmt.with_for_update()
    return (await db.execute(stmt)).scalar_one_or_none()


def clean_name(raw: str | None) -> str:
    """The file name the uploader picked, without a path, cut to the column."""
    name = (raw or "").replace("\\", "/").rsplit("/", 1)[-1].strip()
    return name[:160]


def _label(name: str) -> str:
    return f"«{name}»" if name else "без назви"


async def require_owner(db: AsyncSession, owner_kind: str, owner_id: int) -> str:
    """The card's name, or the 404 every catalogue route answers for a missing card."""
    return await media._require_owner(db, owner_kind, owner_id)


async def receive_upload(
    db: AsyncSession,
    *,
    owner_kind: str,
    owner_id: int,
    part: Path,
    size: int,
    original_name: str,
    measured: dict[str, Any],
    actor: Worker,
) -> CatalogMediaJob:
    """Turn an accepted `.part` into a queued job, replacing the card's old one.

    Replaced and not refused: the person who uploads again has fixed something,
    and a refusal would send them looking for «Видалити» first. A worker
    mid-flight on the old job finishes into nothing — its final UPDATE names a
    row that is gone — and the old job's files go here, after the commit.

    The card is looked up again here although the route looked it up before
    the body arrived: fifteen minutes of upload is long enough for somebody to
    delete it, and a 404 reads better than the foreign key's refusal.

    The rename happens before the commit, so a failed commit leaves a file
    named by an id that never existed; the worker's sweep takes it after a day.
    """
    owner_name = await media._require_owner(db, owner_kind, owner_id)
    old = await _job_for(db, owner_kind, owner_id, lock=True)
    replaced_id = old.id if old is not None else None
    if old is not None:
        await db.execute(delete(CatalogMediaJob).where(CatalogMediaJob.id == old.id))

    job = CatalogMediaJob(
        status="queued",
        size_in=size,
        original_name=original_name,
        uploaded_by_id=actor.id,
        uploaded_by_name=actor.full_name,
        attempts=0,
        report={"precheck": measured},
    )
    setattr(job, _job_column(owner_kind).key, owner_id)
    db.add(job)
    await db.flush()

    await asyncio.to_thread(part.rename, input_path(job.id))

    db.add(
        AdminActionLog(
            admin_name=actor.full_name,
            action_type="Каталог",
            description=(
                f"Завантажено 3D-модель {_label(original_name)} "
                f"({media._megabytes(size)} МБ) для {media._OWNER_GENITIVE[owner_kind]} "
                f"«{owner_name}» у чергу на стиснення"
                + (" - попереднє завдання замінено" if replaced_id is not None else "")
            ),
        )
    )
    await db.commit()
    await db.refresh(job)

    if replaced_id is not None:
        await asyncio.to_thread(delete_files, replaced_id)
    return job


async def worker_alive() -> bool:
    """Whether the worker's heartbeat key is there. A Redis fault reads as «no»."""
    try:
        return bool(await redis_client.exists(WORKER_ALIVE_KEY))
    except RedisError:
        logger.exception("[МОДЕЛІ] Redis не відповів на перевірку обробника")
        return False


async def worker_check() -> bool | None:
    """For the minute pulse: `None` while nobody waits, else whether the worker answers.

    «Somebody waits» is a job still `queued` after `STALE_QUEUE_SECONDS` — the
    worker polls every five seconds, so two minutes in the queue with a live
    worker means a job ahead of it, and with a dead one means nobody is coming.
    """
    async with AsyncSessionLocal() as db:
        waiting = await db.scalar(
            select(
                exists().where(
                    CatalogMediaJob.status == "queued",
                    CatalogMediaJob.created_at
                    < func.now() - timedelta(seconds=STALE_QUEUE_SECONDS),
                )
            )
        )
    if not waiting:
        return None
    return await worker_alive()


def _iso(value: Any) -> str | None:
    return value.isoformat() if value is not None else None


def upload_triangles(report: dict[str, Any] | None) -> int:
    """The door's triangle count of the upload, from the job's report; 0 when absent.

    A job queued before «Р-25d» has a precheck too, and the door then refused
    anything over the ceiling, so its 0-or-less-than-the-ceiling never asks
    for `simplify`.
    """
    precheck = (report or {}).get("precheck")
    triangles = precheck.get("triangles") if isinstance(precheck, dict) else None
    if isinstance(triangles, bool) or not isinstance(triangles, int):
        return 0
    return triangles


def _notice(job: CatalogMediaJob) -> str | None:
    """«Модель важка: …» while the worker has yet to simplify the upload («Р-25d»)."""
    if job.status not in ("queued", "processing"):
        return None
    triangles = upload_triangles(job.report)
    return media.heavy_model_notice(triangles) if triangles > media.MAX_TRIANGLES else None


def job_view(job: CatalogMediaJob) -> dict[str, Any]:
    """The job as the panel reads it. Never the bytes."""
    return {
        "notice": _notice(job),
        "id": job.id,
        "status": job.status,
        "original_name": job.original_name,
        "size_in": job.size_in,
        "created_at": _iso(job.created_at),
        "started_at": _iso(job.started_at),
        "finished_at": _iso(job.finished_at),
        "attempts": job.attempts,
        "report": job.report,
        "uploaded_by_name": copied_name(job.uploaded_by_name, job.uploaded_by_id),
        "size_out": job.byte_size,
        "sha256": job.sha256,
        # The cache key the preview appends as `?v=`, the live file's idiom.
        "v": job.sha256[:16] if job.sha256 else None,
        "layers": (job.layers or {}).get("layers"),
        "frame_box": job.frame_box,
        # «Ж-2c»: the ready result's parts that landed in «Інше», said before
        # «Підтвердити» — the same sentence the instant door answers with.
        "warning": media.unknown_parts_warning((job.layers or {}).get("layers")),
    }


async def pending_state(db: AsyncSession, *, owner_kind: str, owner_id: int) -> dict[str, Any]:
    """The card's queued model, whether the worker is alive, and what the floor sees."""
    await media._require_owner(db, owner_kind, owner_id)
    job = await _job_for(db, owner_kind, owner_id)
    live_row = (
        await db.execute(
            select(
                CatalogMedia.sha256,
                CatalogMedia.byte_size,
                CatalogMedia.uploaded_by_name,
                CatalogMedia.updated_at,
                CatalogMedia.confirmed_at,
                CatalogMedia.confirmed_by_name,
            ).where(
                _LIVE_OWNER_COLUMNS[owner_kind] == owner_id,
                CatalogMedia.kind == "model3d",
            )
        )
    ).one_or_none()
    live = (
        {
            "sha256": live_row.sha256,
            "byte_size": live_row.byte_size,
            "uploaded_by_name": live_row.uploaded_by_name,
            "updated_at": _iso(live_row.updated_at),
            "confirmed_at": _iso(live_row.confirmed_at),
            "confirmed_by_name": live_row.confirmed_by_name,
        }
        if live_row is not None
        else None
    )
    return {
        "job": job_view(job) if job is not None else None,
        "worker_alive": await worker_alive(),
        "live": live,
    }


async def load_ready(
    db: AsyncSession, *, owner_kind: str, owner_id: int, missing: str = NO_READY
) -> CatalogMediaJob:
    """The ready job with its bytes, for the preview. Anything else is a 404 saying `missing`."""
    await media._require_owner(db, owner_kind, owner_id)
    job = await _job_for(db, owner_kind, owner_id)
    if job is None or job.status != "ready" or job.content is None:
        raise NotFoundError(missing)
    return job


async def pending_file(db: AsyncSession, battery_id: int) -> catalog_tuning_service.PendingFile:
    """The battery's ready job as the tuning screen's subject «pending» («Р-25g-b»).

    `load_ready`'s semantics with the screen's own 404 — a job queued again,
    failed, confirmed from another tab or deleted is «оновіть сторінку». The
    bytes are handed to the tuning service, which never reads this table.
    """
    job = await load_ready(
        db, owner_kind="battery", owner_id=battery_id, missing=catalog_tuning_service.NO_PENDING
    )
    if job.content is None or job.sha256 is None:  # the schema's CHECK; narrowed for the type
        raise NotFoundError(catalog_tuning_service.NO_PENDING)
    return catalog_tuning_service.PendingFile(
        job_id=job.id,
        content=job.content,
        sha256=job.sha256,
        original_name=job.original_name,
        size_out=job.byte_size,
        finished_at=job.finished_at,
        uploaded_by_name=job.uploaded_by_name,
    )


async def confirm(
    db: AsyncSession, *, owner_kind: str, owner_id: int, actor_name: str
) -> CatalogMedia:
    """Put the ready result on the card and delete the job — one transaction.

    `uploaded_by_name` stays the uploader's and `confirmed_by_name` is whoever
    pressed the button: a director may confirm what the programmer uploaded.
    """
    row, _published = await confirm_pending(
        db, owner_kind=owner_kind, owner_id=owner_id, actor_name=actor_name
    )
    return row


async def confirm_pending(
    db: AsyncSession,
    *,
    owner_kind: str,
    owner_id: int,
    actor_name: str,
    with_drafts: bool = False,
    base_v: str | None = None,
) -> tuple[CatalogMedia, int]:
    """`confirm`, and from the tuning screen («Р-25g-b») with the drafts; (row, drafts made live).

    `base_v` is the job version the screen tuned: another one is a 409, the
    job and the drafts untouched. `with_drafts` (a battery only) makes the
    card's relevant drafts live in the SAME transaction as the job's delete
    and the store — the one flip `publish` runs — and the result is then
    stamped with the rules live after it: one version, one press.
    """
    owner_name = await media._require_owner(db, owner_kind, owner_id)
    job = await _job_for(db, owner_kind, owner_id, lock=True)
    if job is None:
        raise NotFoundError(NO_JOB)
    if base_v is not None and (job.sha256 or "")[:16] != base_v.strip().lower():
        raise ConflictError(PENDING_CHANGED)
    if job.status in ("queued", "processing"):
        raise ConflictError(STILL_PROCESSING)
    if job.status != "ready" or job.content is None or job.sha256 is None:
        raise ConflictError(FAILED_JOB)

    job_id = job.id
    prepared = media.PreparedModel(
        content=job.content,
        byte_size=job.byte_size or 0,
        sha256=job.sha256,
        report=dict(job.report or {}),
        layers=(job.layers or {}).get("layers"),
        frame_box=job.frame_box,
    )
    published = 0
    if with_drafts and owner_kind == "battery":
        published = await catalog_tuning_service.make_drafts_live(
            db,
            owner_id,
            job.content,
            catalog_tuning_service.PENDING_ENCODING,
            actor_name=actor_name,
        )
    # «Р-25g-a»: stamped once more with the names and layers live at the
    # moment of the press — a rule added while the job waited is on the card.
    # The same file and the same rules give the same bytes and the same sha.
    inputs = await catalog_tuning_service.stamp_inputs(db, owner_kind, owner_id)
    if inputs is not None:
        restamped = await media.restamp_async(job.content, inputs=inputs)
        prepared = media.PreparedModel(
            content=restamped.content,
            byte_size=restamped.byte_size,
            sha256=restamped.sha256,
            report=prepared.report,
            layers=restamped.layers,
            frame_box=prepared.frame_box,
        )
    uploader = job.uploaded_by_name or actor_name
    journal = (
        f"Підтверджено 3D-модель {_label(job.original_name)} для "
        f"{media._OWNER_GENITIVE[owner_kind]} «{owner_name}» "
        f"({media._megabytes(prepared.byte_size)} МБ)"
    )
    await db.execute(delete(CatalogMediaJob).where(CatalogMediaJob.id == job_id))
    row = await media.store(
        db,
        owner_kind=owner_kind,
        owner_id=owner_id,
        kind="model3d",
        prepared=prepared,
        actor_name=uploader,
        confirmed_by_name=actor_name,
        owner_name=owner_name,
        journal=journal,
        also_journal=(
            (catalog_tuning_service.shown_on_the_tables(owner_name, published),)
            if published
            else ()
        ),
    )
    await asyncio.to_thread(delete_files, job_id)
    return row, published


async def discard(db: AsyncSession, *, owner_kind: str, owner_id: int, actor_name: str) -> None:
    """Delete the card's job in whatever state, and its files. A running pass is orphaned."""
    owner_name = await media._require_owner(db, owner_kind, owner_id)
    job = await _job_for(db, owner_kind, owner_id, lock=True)
    if job is None:
        raise NotFoundError(NO_JOB)
    job_id = job.id
    db.add(
        AdminActionLog(
            admin_name=actor_name,
            action_type="Каталог",
            description=(
                f"Видалено завдання на стиснення 3D-моделі {_label(job.original_name)} "
                f"для {media._OWNER_GENITIVE[owner_kind]} «{owner_name}»"
            ),
        )
    )
    await db.execute(delete(CatalogMediaJob).where(CatalogMediaJob.id == job_id))
    await db.commit()
    await asyncio.to_thread(delete_files, job_id)
