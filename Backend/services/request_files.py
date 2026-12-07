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
names the repair. A video is probed (`instruction_service.probe_video_file`,
the codec allowlist), then remuxed, never decoded, and stored with no poster
(«ЗК-4»): ffmpeg copies the first video stream and the first audio stream
into a new file and nothing else — no global or per-stream tags, no chapters,
no data or subtitle tracks — because a phone's video names the place it was
filmed, and a video filmed at home shows where the worker lives. The display
rotation is side data, not a tag, and survives the copy. The demuxer is forced
from the magic bytes (`mov` for an `ftyp` file, `matroska` for EBML) and only
the `file` protocol is allowed, so ffmpeg never guesses what a stranger's file
is: a playlist or a concat script dressed as a video is refused, not followed.
The probe does run a stranger's bytes through ffprobe's demuxer and, over the
first packets, its decoder, inside the backend container: `-probesize`,
`-analyzeduration` and a timeout bound how much of the file it reads and for
how long, the remux has its own timeout, and at most two files are prepared at
once.

**The order of one upload** (the review of 07.12.2026: forty 50 MB uploads
from one cookie must not take the process's memory or the pool). Every refusal
that needs no byte of the file — own request, open, inside its 30 minutes,
under its counts, room on the volume — is answered first, in a short
transaction, before the body is read (`admit`). Then the person takes their
turn: one upload per person at a time, so one person never holds both
preparation slots, and a second upload of theirs waits at most 30 s before its
body is read, then is refused with a 429 (`person_turn`). The body then goes to a file in
a private temporary folder as it arrives, refused at the ceiling plus one byte
(`spool`). Pillow and ffprobe run with no transaction open and no connection
held, at most two at once, a slot waited for at most 60 s, a request's video
probed for at most 10 s (`prepare_in_turn`). A thread cannot be cancelled, so
an upload broken off mid-preparation keeps its slot, its turn and its folder
until the thread has ended (`to_the_end`). Only then a short transaction
locks the request row, asks the counts again, writes the file and its row
(`add_file`). The walk over the volume never runs under that lock.

**Where the bytes live.** On the `request_media` volume, `<request id>/<uuid>.
<ext>`, outside the image, outside the web root and outside the nightly dump
(docs/backups.md says the price: a dead disk loses them). Served only through
the two routes that check the right, with the stored allowlisted type and
`nosniff`. Nothing deletes a file (rule «Ш»); the guard is the volume's size —
from 16 GiB the programmer is told once a day, from 20 GiB a new file is
refused while the words still go — and a floor under the free disk: with less
than 10 GiB free where the volume lives or where the upload is spooled, a new
file is refused before its body is read and the programmer is told, once a day
on a warning of its own (`_guard_the_disk`).
"""

import asyncio
import contextlib
import functools
import hashlib
import os
import shutil
import subprocess
import tempfile
import uuid
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path, PurePosixPath
from typing import Any, TypeVar

import anyio
from fastapi.responses import FileResponse
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from core.errors import ConflictError, DomainError, NotFoundError, TooSoonError, ValidationError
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
# Below this much free space on the volume's filesystem or the temporary
# folder's, a new file is refused before its body is read («ЗК-4»).
FREE_DISK_FLOOR = 10 * 1024**3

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
DISK_LOW = (
    "На диску сервера лишилося мало місця, тому файл не прийнято. Скажіть про це програмісту. "
    "Текст звернення вже надіслано."
)
# A missing ffmpeg is the server's fault, said the way a missing ffprobe is.
REMUX_MISSING = (
    "Не вдалося обробити відео: на сервері немає ffmpeg — потрібен деплой з оновленим образом."
)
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
PREVIOUS_FILE_BUSY = (
    "Ваш попередній файл ще обробляється. Зачекайте хвилину й надішліть цей файл ще раз."
)
SERVER_BUSY = "Сервер зараз обробляє інші файли. Надішліть цей файл ще раз за хвилину."

WRITTEN_KINDS = ("pay", "other", "bug")
_EXTENSIONS = {"image/webp": "webp", "video/mp4": "mp4", "video/webm": "webm"}

# Pillow and ffprobe on a stranger's bytes: at most two at once in the process,
# whatever arrives. A third upload waits here with its body on disk and nothing
# of the database in its hands.
_PREPARE_SLOTS = asyncio.Semaphore(2)
# How long an upload waits for a slot before it is told to send again (503).
SLOT_WAIT_S: float = 60
# How long a second upload of one person waits for the first to end (429).
TURN_WAIT_S: float = 30
# A request's video holds a slot somebody else may be waiting for: its probe
# gets a third of an instruction's 30 s. A phone's MP4 answers in well under one.
REQUEST_PROBE_TIMEOUT_S: float = 10
# The remux reads the whole file (up to 50 MB) and writes it again, decoding
# nothing; a phone's clip takes well under a second.
REQUEST_REMUX_TIMEOUT_S: float = 20
# A stream copy can be told to write far more than it reads — an MP4 whose
# sample tables point many chunks at the same bytes — so the write is capped
# (`-fs`), and a copy larger than its upload by more than a mebibyte is refused.
REMUX_GROWTH_BYTES = 1024**2
REMUX_MAX_OUTPUT_BYTES = MAX_VIDEO_BYTES + REMUX_GROWTH_BYTES
# The demuxer is never guessed: it is the one the magic bytes already named.
_DEMUXER = {"video/mp4": "mov", "video/webm": "matroska"}
_MUXER = {
    "video/mp4": ("-movflags", "+faststart", "-f", "mp4"),
    "video/webm": ("-f", "webm"),
}
# The body goes to disk in pieces of about this size, each write in a thread.
SPOOL_FLUSH_BYTES = 1024 * 1024
# The first bytes kept from the stream, to name the file in a size refusal.
_HEAD_BYTES = 64


class FileTooLargeError(DomainError):
    """A body past the largest ceiling: refused by size, named by what it is."""

    status_code = 413


class ServerBusyError(DomainError):
    """Both preparation slots stayed taken past `SLOT_WAIT_S`: the server's state, not the file's."""

    status_code = 503


@dataclass
class _Turn:
    """One person's lock, and how many of their uploads hold or wait for it."""

    lock: asyncio.Lock
    users: int = 0


# One entry per person with an upload in flight; an entry leaves the moment
# nobody holds or waits for it, so the registry is as large as the uploads in
# flight and never grows. In-process, which is exact: the backend runs one
# uvicorn process (docker-compose.yml, no --workers).
_TURNS: dict[int, _Turn] = {}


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
    """What is stored: a re-encoded photo in memory, or a video on disk, remuxed, never decoded."""

    kind: str
    content_type: str
    byte_count: int
    sha256: str
    width: int | None
    height: int | None
    duration_ms: int | None
    content: bytes | None = None
    source: Path | None = None


def _is_heic(raw: bytes) -> bool:
    return raw[4:8] == b"ftyp" and raw[8:12] in instruction_service.STILL_IMAGE_BRANDS


def _sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(functools.partial(handle.read, SPOOL_FLUSH_BYTES), b""):
            digest.update(block)
    return digest.hexdigest()


def _remux_argv(source: Path, target: Path, content_type: str) -> list[str]:
    """The one ffmpeg command a request's video goes through: demux, copy, mux.

    `-c copy` decodes nothing. The demuxer is forced and only `file` may be
    opened, so a playlist or a concat script under an MP4 or WebM head is
    read as the container its head claims — and refused when it is not one.
    The first video stream and the first audio stream, if any, are copied;
    data and subtitle tracks, chapters and every tag, global and per stream,
    are left behind. The rotation is the stream's display matrix (side data),
    which `-map_metadata` does not touch. The output is capped by `-fs`,
    because sample tables that point many chunks at the same bytes make a
    stream copy write far more than it reads.
    """
    return [
        "ffmpeg",
        "-nostdin",
        "-v",
        "error",
        "-protocol_whitelist",
        "file",
        "-f",
        _DEMUXER[content_type],
        "-i",
        str(source),
        "-map",
        "0:v:0",
        "-map",
        "0:a:0?",
        "-dn",
        "-sn",
        "-c",
        "copy",
        "-map_metadata",
        "-1",
        "-map_metadata:s:v",
        "-1",
        "-map_metadata:s:a",
        "-1",
        "-map_chapters",
        "-1",
        "-fs",
        str(REMUX_MAX_OUTPUT_BYTES),
        *_MUXER[content_type],
        str(target),
    ]


def _remux(source: Path, target: Path, content_type: str) -> None:
    """Write `source`'s streams, copied and without metadata, to `target`.

    A non-zero exit, a timeout or no output is the file's fault: refused with
    the sentence of a file that cannot be read, one warning in the log. An
    ffmpeg that cannot be run at all is the server's: a 503 that says so.
    """
    try:
        result = subprocess.run(  # noqa: S603 — fixed argv, both paths are ours
            _remux_argv(source, target, content_type),
            check=False,
            capture_output=True,
            stdin=subprocess.DEVNULL,
            timeout=REQUEST_REMUX_TIMEOUT_S,
        )
    except subprocess.TimeoutExpired as exc:
        logger.warning(
            f"[ЗВЕРНЕННЯ] ffmpeg gave up remuxing a video after {REQUEST_REMUX_TIMEOUT_S} s"
        )
        raise ValidationError(instruction_service.VIDEO_UNREADABLE) from exc
    except (OSError, subprocess.SubprocessError) as exc:
        logger.error(f"[ЗВЕРНЕННЯ] ffmpeg cannot be run ({type(exc).__name__}: {exc})")
        raise instruction_service.ProbeUnavailableError(REMUX_MISSING) from exc
    written = target.stat().st_size if target.exists() else 0
    if result.returncode != 0 or not written:
        tail = result.stderr.decode("utf-8", errors="replace").strip()[-300:]
        logger.warning(
            f"[ЗВЕРНЕННЯ] ffmpeg could not remux a video (exit {result.returncode}, "
            f"{written} bytes written): {tail}"
        )
        raise ValidationError(instruction_service.VIDEO_UNREADABLE)


def _check_the_copy(
    source: Path, stored: Path, byte_count: int, codec: str, content_type: str
) -> int | None:
    """Remux `source` into `stored` and prove the copy is the video that was checked.

    Same first codec, and no more than `REMUX_GROWTH_BYTES` larger than the
    upload: a stream copy that drops tracks and tags never grows by that much,
    and one that does was told to by its sample tables. Returns the copy's
    length in milliseconds.
    """
    _remux(source, stored, content_type)
    stored_bytes = stored.stat().st_size
    if stored_bytes > byte_count + REMUX_GROWTH_BYTES:
        logger.warning(
            f"[ЗВЕРНЕННЯ] A remuxed video grew from {byte_count} to {stored_bytes} bytes: refused"
        )
        raise ValidationError(instruction_service.VIDEO_UNREADABLE)
    stored_codec, duration_ms = instruction_service.probe_video_file(
        stored, timeout_s=REQUEST_PROBE_TIMEOUT_S
    )
    if stored_codec != codec:
        logger.warning(
            f"[ЗВЕРНЕННЯ] A remuxed video came out as {stored_codec}, not {codec}: refused"
        )
        raise ValidationError(instruction_service.VIDEO_UNREADABLE)
    return duration_ms


def prepare(path: Path) -> PreparedFile:
    """Untrusted bytes in, the stored shape out — or the sentence that says why not.

    Synchronous and slow (Pillow, ffprobe, ffmpeg): the caller runs it in a
    thread, through `prepare_in_turn`. A video is never read into memory — it
    is probed, remuxed into a second file of the same private folder, probed
    again, and that second file is hashed and later copied onto the volume;
    the upload itself is never stored. A 3D model is a valid instruction
    attachment and not a request's: refused.
    """
    byte_count = path.stat().st_size
    if not byte_count:
        raise ValidationError(EMPTY_FILE)
    with path.open("rb") as handle:
        head = handle.read(_HEAD_BYTES)
    if _is_heic(head):
        raise ValidationError(HEIC_REFUSED)
    kind = instruction_service.detect_kind(head)
    if kind == "photo":
        if byte_count > MAX_PHOTO_BYTES:
            raise ValidationError(PHOTO_TOO_LARGE.format(size=megabytes(byte_count)))
        photo = catalog_media_service.prepare_photo(path.read_bytes())
        return PreparedFile(
            kind="photo",
            content_type=catalog_media_service.PHOTO_CONTENT_TYPE,
            byte_count=len(photo.content),
            sha256=hashlib.sha256(photo.content).hexdigest(),
            width=int(photo.report["width"]),
            height=int(photo.report["height"]),
            duration_ms=None,
            content=photo.content,
        )
    if kind == "video":
        if byte_count > MAX_VIDEO_BYTES:
            raise ValidationError(VIDEO_TOO_LARGE.format(size=megabytes(byte_count)))
        codec, _ = instruction_service.probe_video_file(path, timeout_s=REQUEST_PROBE_TIMEOUT_S)
        content_type = "video/mp4" if head[4:8] == b"ftyp" else "video/webm"
        if content_type == "video/webm" and codec not in instruction_service.WEBM_CODECS:
            raise ValidationError(instruction_service.VIDEO_CONTAINER.format(codec=codec))
        stored = path.with_name(f"stored-{uuid.uuid4().hex}.{_EXTENSIONS[content_type]}")
        try:
            duration_ms = _check_the_copy(path, stored, byte_count, codec, content_type)
        except BaseException:
            # A refused copy leaves nothing beside the upload for anyone to store.
            stored.unlink(missing_ok=True)
            raise
        return PreparedFile(
            kind="video",
            content_type=content_type,
            byte_count=stored.stat().st_size,
            sha256=_sha256_of(stored),
            width=None,
            height=None,
            duration_ms=duration_ms,
            source=stored,
        )
    raise ValidationError(UNSUPPORTED)


T = TypeVar("T")


async def to_the_end(fn: Callable[..., T], *args: Any) -> T:
    """`fn(*args)` in a thread (invariant 21); a cancelled caller waits for it.

    A thread cannot be cancelled: left alone it would keep running while the
    caller's `finally` blocks hand back the slot and the turn and remove the
    folder it reads. So the caller's cancellation is held until the thread
    ends, its outcome is consumed (no «exception was never retrieved» in the
    log), and only then the cancellation goes on.
    """
    future = asyncio.ensure_future(asyncio.to_thread(fn, *args))
    try:
        return await asyncio.shield(future)
    except asyncio.CancelledError:
        # Every route runs inside anyio cancel scopes (`@app.middleware("http")`
        # is a BaseHTTPMiddleware), and a cancelled scope cancels again on every
        # turn of the loop: an unshielded wait would end at once and, looped,
        # spin the plant's one event loop at 100 % for as long as the thread
        # runs. A shielded scope is not cancelled from outside, so the wait
        # sleeps until the thread ends. The `while` still covers a plain
        # `task.cancel()` (a shutdown), which no anyio shield stops. The thread
        # is bounded — two probes of 10 s, a remux of 20 s, one file's copy — and that is the
        # longest a shutdown waits here.
        while not future.done():
            with contextlib.suppress(asyncio.CancelledError), anyio.CancelScope(shield=True):
                await asyncio.wait([future])
        if not future.cancelled():
            future.exception()  # consumed: no «never retrieved» in the log
        raise


async def prepare_in_turn(path: Path, worker_id: int) -> PreparedFile:
    """`prepare` in a thread (invariant 21), at most two at once in the process.

    The caller holds no transaction here: whoever waits for a slot waits with
    nothing of the pool in its hands. The wait ends after `SLOT_WAIT_S` with
    a 503 that says to send again — a phone left spinning for minutes is
    worse than a sentence. A waiter that times out or is cancelled takes no
    permit with it: `Semaphore.acquire` hands a permit it was granted in the
    same instant back, and the release below runs only for one acquired.
    """
    try:
        async with asyncio.timeout(SLOT_WAIT_S):
            await _PREPARE_SLOTS.acquire()
    except TimeoutError:
        logger.warning(
            f"[ЗВЕРНЕННЯ] Worker {worker_id}: no preparation slot within {SLOT_WAIT_S} s"
        )
        raise ServerBusyError(SERVER_BUSY) from None
    try:
        return await to_the_end(prepare, path)
    finally:
        _PREPARE_SLOTS.release()


@contextlib.asynccontextmanager
async def person_turn(worker_id: int) -> AsyncIterator[None]:
    """One upload per person at a time, held from before the body to the end.

    Forty files in ten minutes are within one person's bucket, and a hostile
    video holds a slot for the whole probe; without a turn one person could
    keep both slots busy while everybody else waits with a body on disk. The
    page sends a request's files one by one, so a person using it never
    waits here. A second upload waits at most `TURN_WAIT_S` and is then
    refused (429) with its body unread. The entry leaves `_TURNS` when the
    last holder or waiter is gone — refused, stored, failed or cancelled.
    """
    turn = _TURNS.get(worker_id)
    if turn is None:
        turn = _TURNS[worker_id] = _Turn(asyncio.Lock())
    turn.users += 1
    try:
        try:
            async with asyncio.timeout(TURN_WAIT_S):
                await turn.lock.acquire()
        except TimeoutError:
            logger.warning(
                f"[ЗВЕРНЕННЯ] Worker {worker_id}: a second upload waited {TURN_WAIT_S} s "
                "for the first and was refused"
            )
            raise TooSoonError(PREVIOUS_FILE_BUSY) from None
        try:
            yield
        finally:
            turn.lock.release()
    finally:
        turn.users -= 1
        if turn.users == 0 and _TURNS.get(worker_id) is turn:
            del _TURNS[worker_id]


@contextlib.asynccontextmanager
async def incoming() -> AsyncIterator[Path]:
    """Where one upload's body lands: a file in a private (0700) temporary folder.

    The folder is removed when the upload ends, refused, stored or broken off.
    """
    folder = Path(await asyncio.to_thread(tempfile.mkdtemp, prefix="request-file-"))
    try:
        yield folder / "upload"
    finally:
        # A plain `to_thread` here is cancelled at once inside a cancelled scope,
        # and a job the pool had not started yet never runs: the folder stayed.
        await to_the_end(functools.partial(shutil.rmtree, folder, ignore_errors=True))


async def spool(chunks: AsyncIterator[bytes], declared: str | None, target: Path) -> None:
    """The body into `target` as it arrives, refused the moment it passes the largest ceiling.

    The declared length is checked first (an honest client is refused before
    a byte is stored), then the stream itself — a client may lie about the
    length or send none. The refusal names what the file is and how big, from
    its first bytes (D6a). Memory holds one piece of about a megabyte, never
    the file.
    """
    ceiling = MAX_VIDEO_BYTES
    head = b""
    if declared and declared.isdigit() and int(declared) > ceiling:
        async for chunk in chunks:
            head = chunk[:_HEAD_BYTES]
            break
        raise FileTooLargeError(too_large_refusal(head, int(declared)))
    total = 0
    pending: list[bytes] = []
    pending_bytes = 0
    handle = await asyncio.to_thread(target.open, "wb")
    try:
        async for chunk in chunks:
            if len(head) < _HEAD_BYTES:
                head += chunk[: _HEAD_BYTES - len(head)]
            total += len(chunk)
            if total > ceiling:
                raise FileTooLargeError(too_large_refusal(head, total))
            pending.append(chunk)
            pending_bytes += len(chunk)
            if pending_bytes >= SPOOL_FLUSH_BYTES:
                await asyncio.to_thread(handle.write, b"".join(pending))
                pending.clear()
                pending_bytes = 0
        if pending:
            await asyncio.to_thread(handle.write, b"".join(pending))
    finally:
        await asyncio.to_thread(handle.close)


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


def _part_of(target: Path) -> Path:
    """The name a file is written under before it is renamed into place."""
    return target.with_name(f".{target.name}.part")


def _write(relative: str, prepared: PreparedFile) -> Path:
    """Write beside, then rename: a half-written file never has the final name."""
    target = MEDIA_DIR / relative
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temp = _part_of(target)
    if prepared.content is not None:
        temp.write_bytes(prepared.content)
    elif prepared.source is not None:
        shutil.copyfile(prepared.source, temp)
    else:  # pragma: no cover — `prepare` always sets one of the two
        raise ValueError("a prepared file carries neither bytes nor a source")
    temp.replace(target)
    return target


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


def _free_bytes(path: Path) -> int:
    """Free bytes on the filesystem holding `path`, or its nearest existing parent.

    The volume's folder may not exist yet before the first file; its parent
    lives on the same filesystem as it will.
    """
    probe = path
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    return shutil.disk_usage(probe).free


def _free_disk_bytes() -> int:
    """The smaller free space of the two filesystems an upload needs: the volume's and /tmp's."""
    return min(_free_bytes(MEDIA_DIR), _free_bytes(Path(tempfile.gettempdir())))


async def _guard_the_disk(db: AsyncSession) -> None:
    """Refuse a file while either filesystem has less than `FREE_DISK_FLOOR` free.

    The volume's own 20 GiB guard counts only its files; a disk filled by
    anything else — the database, the images, the logs — would let a 50 MB
    upload be spooled and copied into the last free bytes the database needs.
    """
    free = await asyncio.to_thread(_free_disk_bytes)
    if free < FREE_DISK_FLOOR:
        await _tell_the_programmer(
            db,
            "request_disk_warned",
            "На диску сервера менше 10 ГБ вільного місця — файли до звернень не приймаються.",
        )
        raise ConflictError(DISK_LOW)


async def warn_the_programmer(db: AsyncSession, used: int) -> None:
    """The volume's line from 16 GiB: once a day, to whoever reads the bug reports."""
    gigabytes = f"{used / 1024**3:.1f}".replace(".", ",")
    await _tell_the_programmer(
        db,
        "request_media_warned",
        f"Зайнято {gigabytes} ГБ із 20 ГБ. Від 20 ГБ нові фото й відео "
        "не прийматимуться, а слова звернень надходитимуть і далі.",
    )


async def _tell_the_programmer(db: AsyncSession, key_prefix: str, line: str) -> None:
    """One Telegram line a day per cause to whoever reads the bug reports. Best effort.

    Each cause has its own Redis key, so a volume warning sent in the morning
    does not swallow a free-disk warning in the afternoon. The preference key
    is the same for both: it is one subject, the request files' storage.
    """
    from core.redis_client import redis_client
    from services.notification_prefs import filter_chats
    from services.role_service import workers_with_permission
    from services.telegram_service import notify_chats, send_detached

    try:
        key = f"{key_prefix}:{now_kyiv():%Y-%m-%d}"
        if not await redis_client.set(key, "1", nx=True, ex=2 * 86_400):
            return
        people = await workers_with_permission(db, Permission.ANSWER_BUG_REPORTS, skip_hidden=False)
        chats = await filter_chats(db, "request_media_storage_full", people)
        if not chats:
            return
        send_detached(notify_chats(chats, f"<b>СХОВИЩЕ ФАЙЛІВ ЗВЕРНЕНЬ</b>\n\n{line}"))
    except Exception:
        logger.exception(
            f"[ЗВЕРНЕННЯ] Could not warn about the request files' storage ({key_prefix})"
        )


async def _open_request(
    db: AsyncSession, worker: Worker, request_id: int, *, lock: bool, window: bool
) -> WorkerRequest:
    """The person's own open written request with room for a file — or the refusal.

    `window` asks the 30 minutes as well: at the door, before the body. The
    final transaction does not ask it again — a file started inside the window
    is not refused for the minute its upload took.
    """
    query = select(WorkerRequest).where(WorkerRequest.id == request_id)
    if lock:
        query = query.with_for_update()
    req = (await db.execute(query)).scalar_one_or_none()
    if req is None or req.worker_id != worker.id:
        raise NotFoundError(REQUEST_MISSING)
    if req.kind not in WRITTEN_KINDS:
        raise ValidationError(NOT_A_WRITTEN_KIND)
    if req.status != "open":
        raise ConflictError(REQUEST_CLOSED)
    if window and req.created_at is not None and now_kyiv() - req.created_at > UPLOAD_WINDOW:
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
    return req


async def admit(db: AsyncSession, worker: Worker, request_id: int) -> None:
    """Step one of an upload: every refusal that needs no byte of the file.

    Own request, written kind, open, inside its 30 minutes, under five files
    and twenty a day, room on the volume, 10 GiB free on the disk — answered
    before the body is read, so a refused upload costs the server a few
    queries and not 50 MB. Each step ends its transaction: the walk over the
    volume and the free-space reading run with no connection held, and the
    body is then read with none either.
    """
    await _open_request(db, worker, request_id, lock=False, window=True)
    await db.commit()
    await _guard_the_volume(db)
    await db.commit()
    await _guard_the_disk(db)
    await db.commit()


async def add_file(
    db: AsyncSession,
    worker: Worker,
    request_id: int,
    prepared: PreparedFile,
    *,
    filename: str | None,
) -> dict[str, Any]:
    """The last step: one prepared file onto the request, in one short transaction.

    The row is locked and the counts asked again — files of one request
    prepared side by side must not make a sixth between them — and only then
    the file is written and its row inserted. A file written for a row that
    did not commit is removed again.
    """
    req = await _open_request(db, worker, request_id, lock=True, window=False)
    relative = f"{req.id}/{uuid.uuid4().hex}.{_EXTENSIONS[prepared.content_type]}"
    target = MEDIA_DIR / relative
    try:
        # A cancel while the thread copies waits for the copy to end, so the
        # clean-up below finds the file it has to remove.
        await to_the_end(_write, relative, prepared)
        row = WorkerRequestFile(
            request_id=req.id,
            kind=prepared.kind,
            content_type=prepared.content_type,
            byte_count=prepared.byte_count,
            sha256=prepared.sha256,
            storage_path=relative,
            filename=clean_filename(filename, prepared.kind, prepared.content_type),
            width=prepared.width,
            height=prepared.height,
            duration_ms=prepared.duration_ms,
            uploaded_by_name=worker.full_name,
        )
        db.add(row)
        await db.commit()
    except BaseException:
        # Unlinks in place: an await here could itself be cancelled.
        target.unlink(missing_ok=True)
        _part_of(target).unlink(missing_ok=True)
        raise
    await db.refresh(row)
    return file_dict(row)


async def own_file(
    db: AsyncSession, worker: Worker, file_id: int, *, without_bugs: bool = False
) -> WorkerRequestFile:
    """A file of one of the person's own requests, or the same 404 for anything else.

    `without_bugs` is the view-as mode: a bug report is read by the programmer
    alone, and somebody looking through the author's screen is not the author.
    """
    query = (
        select(WorkerRequestFile)
        .join(WorkerRequest, WorkerRequest.id == WorkerRequestFile.request_id)
        .where(WorkerRequestFile.id == file_id, WorkerRequest.worker_id == worker.id)
    )
    if without_bugs:
        query = query.where(WorkerRequest.kind != "bug")
    row = (await db.execute(query)).scalar_one_or_none()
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
