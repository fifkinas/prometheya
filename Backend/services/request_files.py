"""The photos and videos hung on a worker's request («ЗК-1», P-180 D5-D7).

A request is created first, with its words; files follow one by one, each its
own HTTP request, each with its own refusal sentence. A file that is refused
leaves the request and the other files alone — the text is never hostage to a
file.

**Untrusted bytes.** Whatever arrives is somebody's phone's output, and treated
as hostile: the pipeline is chosen by magic bytes, never by the browser's
`Content-Type` or the file name. A photo is decoded and re-encoded to WebP of
at most 1 600 px (`catalog_media_service.prepare_photo`), which also drops EXIF
and with it the GPS of somebody's home; HEIC is refused with the sentence that
names the repair. A video is only probed (`instruction_service.
probe_video_details`, the codec allowlist) and stored as received: ffmpeg never
decodes a stranger's stream in the backend container, so there is no poster.

**Where the bytes live.** On the `request_media` volume, `<request id>/<uuid>.
<ext>`, outside the image, outside the web root and outside the nightly dump
(docs/backups.md says the price: a dead disk loses them). Served only through
the two routes that check the right, with the stored allowlisted type and
`nosniff`. Nothing deletes a file (rule «Ш»); the guard is the volume's size —
from 16 GiB the programmer is told once a day, from 20 GiB a new file is
refused while the words still go.
"""

import asyncio
import hashlib
import os
import uuid
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path, PurePosixPath
from typing import Any

from fastapi.responses import FileResponse
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from core.errors import ConflictError, NotFoundError, ValidationError
from core.logger import logger
from core.permissions import Permission
from core.timeutils import content_disposition, now_kyiv, start_of_day_kyiv, to_kyiv
from database.models import Worker, WorkerRequest, WorkerRequestFile
from services import catalog_media_service, instruction_service

# The volume's mount point (docker-compose.yml); a test points it at its own folder.
MEDIA_DIR = Path(os.getenv("REQUEST_MEDIA_DIR", "/var/lib/prometheya/request_media"))

MAX_PHOTO_BYTES = catalog_media_service.MAX_PHOTO_BYTES
MAX_VIDEO_BYTES = instruction_service.MAX_MEDIA_BYTES
FILES_PER_REQUEST = 5
FILES_PER_DAY = 20
UPLOAD_WINDOW = timedelta(minutes=30)
WARN_BYTES = 16 * 1024**3
FULL_BYTES = 20 * 1024**3

# Every sentence a person reads, word for word from P-180 amendment 1 where it
# names one.
VIDEO_TOO_LARGE = (
    "Відео не надіслано: файл {size}, а можна до 50 МБ. Зніміть коротше відео або додайте фото."
)
PHOTO_TOO_LARGE = (
    "Фото не надіслано: файл {size}, а можна до 10 МБ. Зменште фото або надішліть знімок екрана."
)
FILE_TOO_LARGE = (
    "Файл не надіслано: {size}, а можна фото до 10 МБ або відео до 50 МБ. Виберіть менший файл."
)
HEIC_REFUSED = (
    "Фото у форматі HEIC не приймається. У налаштуваннях камери виберіть «Найбільш сумісний» "
    "формат або надішліть знімок екрана."
)
UNSUPPORTED = "Такий файл не приймається: додайте фото (JPEG, PNG, WebP) або відео (MP4, WebM)."
EMPTY_FILE = "Файл порожній — виберіть інший."
STORAGE_FULL = "Сховище файлів заповнене — звернення надіслано без цього файлу, програміст уже знає"
TOO_MANY_FILES = "До одного звернення можна додати до 5 файлів."
WINDOW_CLOSED = (
    "Файли додаються протягом 30 хвилин після надсилання. Якщо треба показати ще щось, "
    "напишіть нове звернення."
)
REQUEST_CLOSED = "Звернення вже закрито — файл до нього не додати."
NOT_A_WRITTEN_KIND = "Файли додаються лише до звернень із «Мого профілю»."
DAY_LIMIT = "Сьогодні ви вже надіслали 20 файлів. Наступні можна надіслати завтра."
REQUEST_MISSING = "Звернення не знайдено."
FILE_MISSING = "Файл не знайдено — оновіть сторінку."
FILE_GONE = "Файл не знайдено на диску сервера. Слова звернення збереглися, а файл — ні."

WRITTEN_KINDS = ("pay", "other", "bug")
_EXTENSIONS = {"image/webp": "webp", "video/mp4": "mp4", "video/webm": "webm"}


def megabytes(byte_count: int) -> str:
    """«68 МБ», «2,4 МБ» — the size a person sees in their phone's gallery."""
    mb = byte_count / (1024 * 1024)
    if mb >= 10:
        return f"{round(mb)} МБ"
    return f"{mb:.1f}".replace(".", ",") + " МБ"


def too_large_refusal(head: bytes, byte_count: int) -> str:
    """The refusal for a file past its ceiling, named by what it is."""
    kind = instruction_service.detect_kind(head)
    size = megabytes(byte_count)
    if kind == "video":
        return VIDEO_TOO_LARGE.format(size=size)
    if kind == "photo":
        return PHOTO_TOO_LARGE.format(size=size)
    return FILE_TOO_LARGE.format(size=size)


def ceiling_for(head: bytes) -> int:
    """How many bytes this file may have, by what its first bytes say it is."""
    return MAX_PHOTO_BYTES if instruction_service.detect_kind(head) == "photo" else MAX_VIDEO_BYTES


@dataclass(frozen=True)
class PreparedFile:
    kind: str
    content: bytes
    content_type: str
    width: int | None
    height: int | None
    duration_ms: int | None


def _is_heic(raw: bytes) -> bool:
    return raw[4:8] == b"ftyp" and raw[8:12] in instruction_service.STILL_IMAGE_BRANDS


def prepare(raw: bytes) -> PreparedFile:
    """Untrusted bytes in, the stored shape out — or the sentence that says why not.

    Synchronous and slow (Pillow, ffprobe): the caller runs it in a thread.
    A 3D model is a valid instruction attachment and not a request's: refused.
    """
    if not raw:
        raise ValidationError(EMPTY_FILE)
    if _is_heic(raw):
        raise ValidationError(HEIC_REFUSED)
    kind = instruction_service.detect_kind(raw)
    if kind == "photo":
        if len(raw) > MAX_PHOTO_BYTES:
            raise ValidationError(PHOTO_TOO_LARGE.format(size=megabytes(len(raw))))
        photo = catalog_media_service.prepare_photo(raw)
        return PreparedFile(
            kind="photo",
            content=photo.content,
            content_type=catalog_media_service.PHOTO_CONTENT_TYPE,
            width=int(photo.report["width"]),
            height=int(photo.report["height"]),
            duration_ms=None,
        )
    if kind == "video":
        if len(raw) > MAX_VIDEO_BYTES:
            raise ValidationError(VIDEO_TOO_LARGE.format(size=megabytes(len(raw))))
        codec, duration_ms = instruction_service.probe_video_details(raw)
        content_type = "video/mp4" if raw[4:8] == b"ftyp" else "video/webm"
        if content_type == "video/webm" and codec not in instruction_service.WEBM_CODECS:
            raise ValidationError(instruction_service.VIDEO_CONTAINER.format(codec=codec))
        return PreparedFile(
            kind="video",
            content=raw,
            content_type=content_type,
            width=None,
            height=None,
            duration_ms=duration_ms,
        )
    raise ValidationError(UNSUPPORTED)


def clean_filename(name: str | None, kind: str, content_type: str) -> str:
    """The last path segment of what the browser sent, as a label only.

    Never a path on disk — the disk name is a uuid. The extension is the
    stored type's, so a «photo.heic» re-encoded to WebP is not called .heic.
    """
    base = PurePosixPath((name or "").replace("\\", "/")).name.strip()
    stem = base.rsplit(".", 1)[0] if "." in base else base
    stem = "".join(ch for ch in stem if ch.isprintable())[:200].strip()
    word = "фото" if kind == "photo" else "відео"
    return f"{stem or word}.{_EXTENSIONS[content_type]}"


def media_bytes(root: Path | None = None) -> int:
    """The bytes on the volume now. A walk, in a thread: thousands of files, not millions."""
    total = 0
    base = root or MEDIA_DIR
    if not base.exists():
        return 0
    for dirpath, _dirs, files in os.walk(base):
        for name in files:
            try:
                total += (Path(dirpath) / name).stat().st_size
            except OSError:
                continue
    return total


def _write(relative: str, content: bytes) -> None:
    """Write beside, then rename: a half-written file never has the final name."""
    target = MEDIA_DIR / relative
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temp = target.with_name(f".{target.name}.part")
    temp.write_bytes(content)
    temp.replace(target)


def path_of(row: WorkerRequestFile) -> Path:
    """The file on disk, refused if the stored path would leave the volume."""
    root = MEDIA_DIR.resolve()
    path = (MEDIA_DIR / row.storage_path).resolve()
    if root not in path.parents:
        raise NotFoundError(FILE_MISSING)
    return path


def file_dict(row: WorkerRequestFile) -> dict[str, Any]:
    return {
        "id": row.id,
        "kind": row.kind,
        "content_type": row.content_type,
        "byte_count": row.byte_count,
        "filename": row.filename,
        "width": row.width,
        "height": row.height,
        "duration_ms": row.duration_ms,
        "created_at": to_kyiv(row.created_at).isoformat() if row.created_at else None,
    }


async def files_of(db: AsyncSession, request_ids: list[int]) -> dict[int, list[dict[str, Any]]]:
    """Each request's files in upload order, one query for a whole list."""
    if not request_ids:
        return {}
    rows = (
        (
            await db.execute(
                select(WorkerRequestFile)
                .where(WorkerRequestFile.request_id.in_(request_ids))
                .order_by(WorkerRequestFile.request_id, WorkerRequestFile.id)
            )
        )
        .scalars()
        .all()
    )
    out: dict[int, list[dict[str, Any]]] = {}
    for row in rows:
        out.setdefault(row.request_id, []).append(file_dict(row))
    return out


async def _files_today(db: AsyncSession, worker_id: int) -> int:
    return int(
        (
            await db.execute(
                select(func.count(WorkerRequestFile.id))
                .join(WorkerRequest, WorkerRequest.id == WorkerRequestFile.request_id)
                .where(
                    WorkerRequest.worker_id == worker_id,
                    WorkerRequestFile.created_at >= start_of_day_kyiv(),
                )
            )
        ).scalar_one()
    )


async def _guard_the_volume(db: AsyncSession) -> None:
    """Refuse a file past 20 GiB; tell the programmer from 16 GiB, once a day."""
    used = await asyncio.to_thread(media_bytes)
    if used >= WARN_BYTES:
        await warn_the_programmer(db, used)
    if used >= FULL_BYTES:
        raise ConflictError(STORAGE_FULL)


async def warn_the_programmer(db: AsyncSession, used: int) -> None:
    """One Telegram line a day to whoever reads the bug reports. Best effort."""
    from core.redis_client import redis_client
    from services.notification_prefs import filter_chats
    from services.role_service import workers_with_permission
    from services.telegram_service import notify_chats, send_detached

    try:
        key = f"request_media_warned:{now_kyiv():%Y-%m-%d}"
        if not await redis_client.set(key, "1", nx=True, ex=2 * 86_400):
            return
        people = await workers_with_permission(db, Permission.ANSWER_BUG_REPORTS, skip_hidden=False)
        chats = await filter_chats(db, "request_media_storage_full", people)
        if not chats:
            return
        gigabytes = f"{used / 1024**3:.1f}".replace(".", ",")
        text = (
            "<b>СХОВИЩЕ ФАЙЛІВ ЗВЕРНЕНЬ</b>\n\n"
            f"Зайнято {gigabytes} ГБ із 20 ГБ. Від 20 ГБ нові фото й відео "
            "не прийматимуться, а слова звернень надходитимуть і далі."
        )
        send_detached(notify_chats(chats, text))
    except Exception:
        logger.exception("[ЗВЕРНЕННЯ] Could not warn about the request files' volume")


async def add_file(
    db: AsyncSession,
    worker: Worker,
    request_id: int,
    raw: bytes,
    *,
    filename: str | None,
) -> dict[str, Any]:
    """One file onto one of the person's own open written requests."""
    req = (
        await db.execute(
            select(WorkerRequest).where(WorkerRequest.id == request_id).with_for_update()
        )
    ).scalar_one_or_none()
    if req is None or req.worker_id != worker.id:
        raise NotFoundError(REQUEST_MISSING)
    if req.kind not in WRITTEN_KINDS:
        raise ValidationError(NOT_A_WRITTEN_KIND)
    if req.status != "open":
        raise ConflictError(REQUEST_CLOSED)
    if req.created_at is not None and now_kyiv() - req.created_at > UPLOAD_WINDOW:
        raise ConflictError(WINDOW_CLOSED)
    count = int(
        (
            await db.execute(
                select(func.count(WorkerRequestFile.id)).where(
                    WorkerRequestFile.request_id == req.id
                )
            )
        ).scalar_one()
    )
    if count >= FILES_PER_REQUEST:
        raise ConflictError(TOO_MANY_FILES)
    if await _files_today(db, worker.id) >= FILES_PER_DAY:
        raise ConflictError(DAY_LIMIT)
    await _guard_the_volume(db)

    prepared = await asyncio.to_thread(prepare, raw)
    relative = f"{req.id}/{uuid.uuid4().hex}.{_EXTENSIONS[prepared.content_type]}"
    await asyncio.to_thread(_write, relative, prepared.content)

    row = WorkerRequestFile(
        request_id=req.id,
        kind=prepared.kind,
        content_type=prepared.content_type,
        byte_count=len(prepared.content),
        sha256=hashlib.sha256(prepared.content).hexdigest(),
        storage_path=relative,
        filename=clean_filename(filename, prepared.kind, prepared.content_type),
        width=prepared.width,
        height=prepared.height,
        duration_ms=prepared.duration_ms,
        uploaded_by_name=worker.full_name,
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return file_dict(row)


async def own_file(db: AsyncSession, worker: Worker, file_id: int) -> WorkerRequestFile:
    """A file of one of the person's own requests, or the same 404 for anything else."""
    row = (
        await db.execute(
            select(WorkerRequestFile)
            .join(WorkerRequest, WorkerRequest.id == WorkerRequestFile.request_id)
            .where(WorkerRequestFile.id == file_id, WorkerRequest.worker_id == worker.id)
        )
    ).scalar_one_or_none()
    if row is None:
        raise NotFoundError(FILE_MISSING)
    return row


async def office_file(db: AsyncSession, file_id: int, kinds: tuple[str, ...]) -> WorkerRequestFile:
    """A file whose request is of a kind the reader's rights cover — filtered in SQL."""
    row = (
        await db.execute(
            select(WorkerRequestFile)
            .join(WorkerRequest, WorkerRequest.id == WorkerRequestFile.request_id)
            .where(WorkerRequestFile.id == file_id, WorkerRequest.kind.in_(kinds))
        )
    ).scalar_one_or_none()
    if row is None:
        raise NotFoundError(FILE_MISSING)
    return row


def file_response(row: WorkerRequestFile) -> FileResponse:
    """D7: the bytes with the stored allowlisted type, never sniffed, never cached.

    `FileResponse` answers Range, so a video seeks without downloading whole.
    The disposition is `attachment` with the label through
    `content_disposition()` (invariant 13): an `<img>` or `<video>` element
    renders it all the same, and a link opened by hand downloads instead of
    running in the app's origin.
    """
    path = path_of(row)
    if not path.is_file():
        raise NotFoundError(FILE_GONE)
    return FileResponse(
        path,
        media_type=row.content_type,
        headers={
            **content_disposition(row.filename),
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, no-store",
        },
    )
