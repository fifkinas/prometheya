"""The instructions knowledge base («З-11», was «И-4»): filing, order, attachments.

An instruction is filed under a post, an article, or both, and read at the
bench — on a phone, in the cabinet, in a station tablet's drawer. This module
owns every write to `instructions` and `instruction_media` and every read the
router serves; the router decides who is asking, this module decides what they
may see (a draft is visible to MANAGE_SYSTEM holders only) and what a file is.

**What a file is, is decided by its bytes.** Never by the declared content
type and never by the extension, both of which are whatever the browser felt
like sending. The first bytes say which pipeline the file goes through, and
that pipeline decodes it:

- a photograph goes through the catalogue's photo pipeline — the decode
  `photo_service` runs on a face, re-encoded to WebP with a 512 px thumbnail —
  so the plant is told one thing about what a picture may be, wherever it goes;
- a 3D model goes through the catalogue's validator without the battery layer
  rules (an instruction's model is a fixture or a tool, not a pack);
- a video is decoded by ffprobe, which is in the backend image (the audio
  pipeline's ffmpeg package ships it), and accepted only when it carries a
  video stream in a codec a phone's browser plays. The container is taken
  from the magic bytes (ISO-BMFF `ftyp` or Matroska/WebM EBML) and the
  content type follows from it; inside EBML only the WebM codecs pass, so
  an MKV is never served under the WebM name.

Everything here that costs CPU is synchronous and is run through
`asyncio.to_thread` by the router (invariant 21).
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from sqlalchemy import Integer, column, delete, func, select, update, values
from sqlalchemy.ext.asyncio import AsyncSession

from core.errors import DomainError, NotFoundError, ValidationError
from core.logger import logger
from core.schemas import post_label
from database.models import (
    AdminActionLog,
    BatteryConfig,
    Instruction,
    InstructionMedia,
    Specialization,
)
from services import catalog_media_service

KINDS = ("process", "safety", "quality", "equipment")
MEDIA_KINDS = ("photo", "video", "model3d")
TITLE_MAX = 160

# 50 MiB, the number `ck_instruction_media_bytes` carries. The router reads at
# most one byte past it before anything is decoded.
MAX_MEDIA_BYTES = 50 * 1024 * 1024

# Every write leaves one line of this type in the action journal. Outside
# KEEP_FOREVER_SQL's list of what may be purged, so it is kept forever: an
# instruction is part of how the plant works, not a profile detail.
JOURNAL_ACTION = "Інструкції"

# The plan's sentences, verbatim (the same five are CONSTRAINT_MESSAGES).
KIND_UNKNOWN = "Невідомий тип інструкції. Оберіть один зі списку."
SCOPE_MISSING = "Інструкція має належати посаді або виробу - інакше її ніхто не знайде."
TITLE_BLANK = "Назва інструкції порожня. Напишіть, про що вона."
MEDIA_UNSUPPORTED = "Такий тип вкладення не підтримується: фото, відео або 3D-модель."
MEDIA_TOO_LARGE = "Файл більший за 50 МБ. Стисніть відео або заріжте зайве."

TITLE_TOO_LONG = f"Назва інструкції довша за {TITLE_MAX} символів. Скоротіть її."
SPEC_UNKNOWN = "Такої посади немає в довіднику - оберіть посаду зі списку"
BATTERY_UNKNOWN = "Такої батареї немає в довіднику - виберіть картку зі списку"
INSTRUCTION_MISSING = "Інструкцію не знайдено - можливо, її вже видалили. Оновіть сторінку."
MEDIA_MISSING = "Вкладення не знайдено - можливо, його вже видалили. Оновіть сторінку."
THUMB_MISSING = "Для цього вкладення немає мініатюри"
ORDER_STALE = "Список інструкцій застарів - оновіть сторінку і спробуйте ще раз"
VIDEO_UNREADABLE = (
    "Відео не читається: файл пошкоджений або в ньому немає відеодоріжки. "
    "Збережіть його ще раз як MP4."
)
# Said with the codec's own name, because «перекодуйте» alone gives the person
# nothing to check the export settings against.
VIDEO_CODEC = (
    "Відео закодоване в {codec} - браузер на телефоні його не покаже. "
    "Збережіть його як MP4 (H.264)."
)
# An MKV or WebM around a codec that plays only in an MP4: the codec is fine,
# the file around it is what the phone refuses, so the sentence says that.
VIDEO_CONTAINER = (
    "Відео {codec} у файлі MKV/WebM браузер на телефоні не покаже. Збережіть його як MP4 (H.264)."
)
# The audio pipeline's sentence for the same missing tool, word for word.
PROBE_MISSING = (
    "Не вдалося перевірити файл: на сервері немає ffprobe - потрібен деплой з оновленим образом."
)

KIND_WORD = {"photo": "фото", "video": "відео", "model3d": "3D-модель"}

# What a phone's browser decodes inside the two containers accepted. HEVC is
# on the list although desktop Chrome plays it only with hardware support,
# because it is what an iPhone records by default, and refusing the owner's
# own phone footage would be the wrong way round.
PLAYABLE_CODECS = frozenset({"h264", "hevc", "vp8", "vp9", "av1"})
# What WebM may carry (11.09.2026, after review). Every EBML file is stored as
# video/webm, and an MKV holding H.264 or HEVC under that name is a file iOS
# will not play and that HEVC-in-WebM plays nowhere; it is refused instead.
WEBM_CODECS = frozenset({"vp8", "vp9", "av1"})

# ISO-BMFF brands that are still pictures (HEIC, AVIF) rather than video. The
# container is the same as an MP4's, so without this an iPhone photograph
# would be probed as a video; sent to the photo pipeline instead, it is
# refused with the sentence that says to save it as JPEG.
STILL_IMAGE_BRANDS = frozenset(
    {b"heic", b"heix", b"heim", b"heis", b"hevc", b"hevx", b"mif1", b"msf1", b"avif", b"avis"}
)

PROBE_TIMEOUT_S = 30
# How much of a file ffprobe may read (bytes) and how much of it may be decoded
# to find the streams (microseconds). A phone's MP4 or WebM names its codec and
# its length in the headers, well inside both; a hostile file gets no further.
PROBE_SIZE_BYTES = 2_000_000
PROBE_ANALYZE_US = 2_000_000
POSTER_TIMEOUT_S = 60


class ProbeUnavailableError(DomainError):
    """ffprobe could not be run at all — the server's fault, not the file's."""

    status_code = 503


@dataclass(frozen=True)
class PreparedMedia:
    """An accepted attachment, in exactly the shape the row stores."""

    kind: str
    content: bytes
    content_type: str
    #: The length a person would see if they saved the file (decompressed for a model).
    byte_count: int
    sha256: str
    thumb: bytes | None


@dataclass(frozen=True)
class MediaHead:
    """What serving a file needs to know before it reads a byte of it."""

    id: int
    kind: str
    content_type: str
    byte_count: int
    sha256: str


# --- what a file is -------------------------------------------------------


def detect_kind(raw: bytes) -> str | None:
    """Which pipeline these bytes go to, read off their first twelve bytes.

    Only the choice of pipeline is made here; the pipeline itself decodes the
    file and is what accepts or refuses it. None means none of the three.
    """
    if raw[:4] == b"glTF":
        return "model3d"
    if (
        raw[:3] == b"\xff\xd8\xff"
        or raw[:8] == b"\x89PNG\r\n\x1a\n"
        or (raw[:4] == b"RIFF" and raw[8:12] == b"WEBP")
    ):
        return "photo"
    if raw[4:8] == b"ftyp":
        return "photo" if raw[8:12] in STILL_IMAGE_BRANDS else "video"
    if raw[:4] == b"\x1a\x45\xdf\xa3":
        return "video"
    return None


def _video_content_type(raw: bytes) -> str:
    return "video/mp4" if raw[4:8] == b"ftyp" else "video/webm"


def probe_video(raw: bytes) -> str:
    """Decode the file's headers with ffprobe; refuse what a phone would not play.

    Returns the first video stream's codec name, so the caller can hold it
    against the container. Raises ProbeUnavailableError when ffprobe itself cannot be run, which is
    not a verdict on the file — the audio pipeline makes the same distinction,
    for the same reason: a broken image must not read as «your video is bad».
    """
    return probe_video_details(raw)[0]


def probe_video_details(raw: bytes) -> tuple[str, int | None]:
    """`probe_video`, plus the length in milliseconds when the container says it.

    The workers' requests («ЗК-1») show a video's length before it is opened;
    the same one ffprobe call answers both, so nothing is probed twice. The
    length is None when the header carries none — never a refusal.
    """
    with tempfile.TemporaryDirectory(prefix="instruction-") as tmp:
        path = Path(tmp) / "upload"
        path.write_bytes(raw)
        return probe_video_file(path)


def probe_video_file(path: Path, timeout_s: float = PROBE_TIMEOUT_S) -> tuple[str, int | None]:
    """`probe_video_details` for bytes already on disk — a 50 MB upload is never read into memory.

    ffprobe reads a stranger's file, and reading a container means running the
    demuxer and, to fill in what the headers leave out, the decoder over its
    first packets: `-probesize` and `-analyzeduration` bound how much of it is
    read and decoded, and the timeout bounds the rest. A probe that runs out
    of time is the file's fault, not the server's: refused with the same
    sentence as a file that cannot be read, logged as a warning. `timeout_s`
    is the instructions' 30 s by default; a worker's request passes its own,
    shorter one (`request_files.REQUEST_PROBE_TIMEOUT_S`), since a slot it
    holds is a slot somebody else waits for.
    """
    try:
        result = subprocess.run(  # noqa: S603 — fixed argv, the path is ours
            (  # noqa: S607 — ffprobe comes from the image's apt layer, via PATH
                "ffprobe",
                "-v",
                "error",
                "-probesize",
                str(PROBE_SIZE_BYTES),
                "-analyzeduration",
                str(PROBE_ANALYZE_US),
                "-show_entries",
                "stream=codec_type,codec_name:format=duration",
                "-of",
                "json",
                str(path),
            ),
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
        )
    except subprocess.TimeoutExpired as exc:
        logger.warning(f"[ІНСТРУКЦІЇ] ffprobe gave up on a file after {timeout_s} s")
        raise ValidationError(VIDEO_UNREADABLE) from exc
    except (OSError, subprocess.SubprocessError) as exc:
        logger.error(f"[ІНСТРУКЦІЇ] ffprobe cannot be run ({type(exc).__name__}: {exc})")
        raise ProbeUnavailableError(PROBE_MISSING) from exc

    if result.returncode != 0:
        raise ValidationError(VIDEO_UNREADABLE)
    try:
        parsed = json.loads(result.stdout or "{}")
        streams = parsed.get("streams", [])
    except (ValueError, AttributeError) as exc:
        raise ValidationError(VIDEO_UNREADABLE) from exc
    codecs = [
        str(stream.get("codec_name") or "?")
        for stream in streams
        if isinstance(stream, dict) and stream.get("codec_type") == "video"
    ]
    if not codecs:
        raise ValidationError(VIDEO_UNREADABLE)
    if codecs[0] not in PLAYABLE_CODECS:
        raise ValidationError(VIDEO_CODEC.format(codec=codecs[0]))
    duration_ms: int | None = None
    fmt = parsed.get("format")
    if isinstance(fmt, dict):
        try:
            seconds = float(str(fmt.get("duration")))
        except (TypeError, ValueError):
            seconds = -1.0
        if 0 <= seconds < 86_400:
            duration_ms = round(seconds * 1000)
    return codecs[0], duration_ms


def video_poster(raw: bytes) -> bytes | None:
    """A 512 px WebP frame from the video, or None when ffmpeg could not take one.

    Best effort, and never a reason to refuse: the video was already accepted
    by `probe_video`, and a strip without its poster shows the file name. The
    `thumbnail` filter picks a representative frame out of the first hundred
    rather than the first one, which in a phone recording is usually black.
    """
    with tempfile.TemporaryDirectory(prefix="instruction-") as tmp:
        path = Path(tmp) / "upload"
        path.write_bytes(raw)
        try:
            result = subprocess.run(  # noqa: S603 — fixed argv, the path is ours
                (  # noqa: S607 — ffmpeg comes from the image's apt layer, via PATH
                    "ffmpeg",
                    "-v",
                    "error",
                    "-i",
                    str(path),
                    "-vf",
                    "thumbnail",
                    "-frames:v",
                    "1",
                    "-f",
                    "image2pipe",
                    "-c:v",
                    "png",
                    "pipe:1",
                ),
                check=False,
                capture_output=True,
                timeout=POSTER_TIMEOUT_S,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            logger.warning(f"[ІНСТРУКЦІЇ] Кадр для відео не знято ({type(exc).__name__}: {exc})")
            return None
    if result.returncode != 0 or not result.stdout:
        logger.warning("[ІНСТРУКЦІЇ] Кадр для відео не знято: ffmpeg не повернув зображення")
        return None
    try:
        thumb, _digest = catalog_media_service.prepare_snapshot(result.stdout)
    except ValidationError:
        return None
    return thumb


def prepare_media(raw: bytes) -> PreparedMedia:
    """Uploaded bytes in, the stored shape out, or the refusal that names why.

    Synchronous and slow: a model is parsed and re-serialised, a video is
    probed and a frame is decoded out of it.
    """
    kind = detect_kind(raw)
    if kind is None:
        raise ValidationError(MEDIA_UNSUPPORTED)

    if kind == "photo":
        photo = catalog_media_service.prepare_photo(raw)
        return PreparedMedia(
            kind="photo",
            content=photo.content,
            content_type=catalog_media_service.PHOTO_CONTENT_TYPE,
            byte_count=photo.byte_size,
            sha256=photo.sha256,
            thumb=photo.thumb,
        )

    if kind == "model3d":
        # Any owner kind but «battery» is measured without the layer rules; a
        # material is the catalogue's own name for «a thing that is not a pack».
        # The 6 MB model ceiling and every refusal of the validator apply as
        # they do on a catalogue card, sentences included.
        model = catalog_media_service.prepare_model(raw, owner_kind="material")
        return PreparedMedia(
            kind="model3d",
            content=model.content,
            content_type=catalog_media_service.MODEL_CONTENT_TYPE,
            byte_count=model.byte_size,
            sha256=model.sha256,
            thumb=None,
        )

    codec = probe_video(raw)
    content_type = _video_content_type(raw)
    if content_type == "video/webm" and codec not in WEBM_CODECS:
        raise ValidationError(VIDEO_CONTAINER.format(codec=codec))
    return PreparedMedia(
        kind="video",
        content=raw,
        content_type=content_type,
        byte_count=len(raw),
        sha256=hashlib.sha256(raw).hexdigest(),
        thumb=video_poster(raw),
    )


def clean_filename(name: str | None, kind: str) -> str:
    """The last path segment of what the browser sent, as a label; the kind if nothing."""
    base = PurePosixPath((name or "").replace("\\", "/")).name.strip()
    return base[:255] or KIND_WORD[kind]


def _size(byte_count: int) -> str:
    """«4,4 МБ» or «512 КБ» — the decimal separator in Ukrainian is a comma."""
    if byte_count >= 1024 * 1024:
        return f"{byte_count / (1024 * 1024):.1f} МБ".replace(".", ",")
    return f"{max(1, byte_count // 1024)} КБ"


# --- shapes ---------------------------------------------------------------

# The metadata of a file, never its bytes: `has_thumb` is computed in SQL so
# not even the thumbnail crosses the wire for a list.
_MEDIA_COLUMNS = (
    InstructionMedia.id,
    InstructionMedia.instruction_id,
    InstructionMedia.kind,
    InstructionMedia.content_type,
    InstructionMedia.filename,
    InstructionMedia.byte_count,
    InstructionMedia.sha256,
    InstructionMedia.thumb.is_not(None).label("has_thumb"),
    InstructionMedia.display_order,
    InstructionMedia.created_at,
)

# Everything but the body, which only the single-instruction read carries.
_LIST_COLUMNS = (
    Instruction.id,
    Instruction.title,
    Instruction.kind,
    Instruction.spec_code,
    Instruction.battery_id,
    Instruction.display_order,
    Instruction.is_published,
    Instruction.created_at,
    Instruction.updated_at,
)


def _media_dict(row: Any) -> dict[str, Any]:
    return {
        "id": row.id,
        "instruction_id": row.instruction_id,
        "kind": row.kind,
        "content_type": row.content_type,
        "filename": row.filename,
        "bytes": row.byte_count,
        # The ETag the file is served with; a client may key its cache on it.
        "sha256": row.sha256,
        "has_thumb": bool(row.has_thumb),
        "display_order": row.display_order,
        "created_at": row.created_at.isoformat(),
    }


def _instruction_dict(
    row: Any, media: list[dict[str, Any]], battery_name: str | None
) -> dict[str, Any]:
    """One instruction's list fields, with the names its two scopes read by.

    `spec_label` and `battery_name` ride along because a worker's phone has no
    other route to them: no read lists battery cards to an ordinary worker, and
    without the names «За виробом» could only say «Виріб №12» (wave 3 review,
    11.09.2026).
    """
    return {
        "id": row.id,
        "title": row.title,
        "kind": row.kind,
        "spec_code": row.spec_code,
        "spec_label": post_label(row.spec_code) if row.spec_code is not None else None,
        "battery_id": row.battery_id,
        "battery_name": battery_name,
        "display_order": row.display_order,
        "is_published": row.is_published,
        "created_at": row.created_at.isoformat(),
        "updated_at": row.updated_at.isoformat(),
        "media": media,
    }


async def _media_for(
    db: AsyncSession, instruction_ids: list[int]
) -> dict[int, list[dict[str, Any]]]:
    grouped: dict[int, list[dict[str, Any]]] = {
        instruction_id: [] for instruction_id in instruction_ids
    }
    if not instruction_ids:
        return grouped
    rows = await db.execute(
        select(*_MEDIA_COLUMNS)
        .where(InstructionMedia.instruction_id.in_(instruction_ids))
        .order_by(
            InstructionMedia.instruction_id, InstructionMedia.display_order, InstructionMedia.id
        )
    )
    for row in rows:
        grouped[row.instruction_id].append(_media_dict(row))
    return grouped


# --- reads ----------------------------------------------------------------


async def list_instructions(
    db: AsyncSession,
    *,
    include_drafts: bool,
    spec_code: str | None = None,
    battery_id: int | None = None,
    kind: str | None = None,
) -> list[dict[str, Any]]:
    """The instructions a reader may see, in the director's order, with their files' metadata."""
    if kind is not None and kind not in KINDS:
        raise ValidationError(KIND_UNKNOWN)
    stmt = select(*_LIST_COLUMNS, BatteryConfig.name.label("battery_name")).outerjoin(
        BatteryConfig, BatteryConfig.id == Instruction.battery_id
    )
    if not include_drafts:
        stmt = stmt.where(Instruction.is_published.is_(True))
    if spec_code is not None:
        stmt = stmt.where(Instruction.spec_code == spec_code)
    if battery_id is not None:
        stmt = stmt.where(Instruction.battery_id == battery_id)
    if kind is not None:
        stmt = stmt.where(Instruction.kind == kind)
    rows = (await db.execute(stmt.order_by(Instruction.display_order, Instruction.id))).all()
    media = await _media_for(db, [row.id for row in rows])
    return [_instruction_dict(row, media[row.id], row.battery_name) for row in rows]


async def _visible_instruction(
    db: AsyncSession, instruction_id: int, *, include_drafts: bool
) -> Instruction:
    """The row, or the same 404 whether it is missing or a draft this reader may not see.

    One answer for both, so a worker cannot tell a draft exists by probing ids.
    """
    row = await db.get(Instruction, instruction_id)
    if row is None or (not row.is_published and not include_drafts):
        raise NotFoundError(INSTRUCTION_MISSING)
    return row


async def get_instruction(
    db: AsyncSession, instruction_id: int, *, include_drafts: bool
) -> dict[str, Any]:
    """One instruction with its body and its files' metadata."""
    row = await _visible_instruction(db, instruction_id, include_drafts=include_drafts)
    media = await _media_for(db, [row.id])
    battery_name = None
    if row.battery_id is not None:
        battery_name = await db.scalar(
            select(BatteryConfig.name).where(BatteryConfig.id == row.battery_id)
        )
    return {**_instruction_dict(row, media[row.id], battery_name), "body_md": row.body_md}


def _visibility(include_drafts: bool) -> list[Any]:
    return [] if include_drafts else [Instruction.is_published.is_(True)]


async def media_head(db: AsyncSession, media_id: int, *, include_drafts: bool) -> MediaHead:
    """A file's type, length and digest — everything but its bytes."""
    row = (
        await db.execute(
            select(
                InstructionMedia.id,
                InstructionMedia.kind,
                InstructionMedia.content_type,
                InstructionMedia.byte_count,
                InstructionMedia.sha256,
            )
            .join(Instruction, Instruction.id == InstructionMedia.instruction_id)
            .where(InstructionMedia.id == media_id, *_visibility(include_drafts))
        )
    ).first()
    if row is None:
        raise NotFoundError(MEDIA_MISSING)
    return MediaHead(
        id=row.id,
        kind=row.kind,
        content_type=row.content_type,
        byte_count=row.byte_count,
        sha256=row.sha256,
    )


async def media_content(db: AsyncSession, media_id: int) -> bytes:
    """The stored bytes, whole. Called only after `media_head` said the reader may have them."""
    content = (
        await db.execute(select(InstructionMedia.content).where(InstructionMedia.id == media_id))
    ).scalar_one_or_none()
    if content is None:
        raise NotFoundError(MEDIA_MISSING)
    return bytes(content)


async def media_slice(db: AsyncSession, media_id: int, first: int, length: int) -> bytes:
    """`length` bytes from offset `first`, cut out by Postgres.

    A video element asks for its file in ranges, and seeking asks again; a
    `substring` on the bytea means each of those moves the range and not the
    whole fifty megabytes out of the database.
    """
    content = (
        await db.execute(
            select(func.substring(InstructionMedia.content, first + 1, length)).where(
                InstructionMedia.id == media_id
            )
        )
    ).scalar_one_or_none()
    if content is None:
        raise NotFoundError(MEDIA_MISSING)
    return bytes(content)


async def media_thumb(
    db: AsyncSession, media_id: int, *, include_drafts: bool
) -> tuple[bytes, str]:
    """The 512 px WebP and the file's digest, without reading the file itself."""
    row = (
        await db.execute(
            select(InstructionMedia.thumb, InstructionMedia.sha256)
            .join(Instruction, Instruction.id == InstructionMedia.instruction_id)
            .where(InstructionMedia.id == media_id, *_visibility(include_drafts))
        )
    ).first()
    if row is None:
        raise NotFoundError(MEDIA_MISSING)
    if row.thumb is None:
        raise NotFoundError(THUMB_MISSING)
    return bytes(row.thumb), row.sha256


# --- writes ---------------------------------------------------------------


def _clean_title(title: str) -> str:
    cleaned = title.strip()
    if not cleaned:
        raise ValidationError(TITLE_BLANK)
    if len(cleaned) > TITLE_MAX:
        raise ValidationError(TITLE_TOO_LONG)
    return cleaned


def _clean_code(spec_code: str | None) -> str | None:
    if spec_code is None:
        return None
    return spec_code.strip() or None


async def _check_filing(
    db: AsyncSession, *, kind: str, spec_code: str | None, battery_id: int | None
) -> None:
    """The kind is one of four, and the instruction is filed somewhere that exists.

    Asked before the database would refuse it, so each refusal can say which
    of the three was wrong; the CHECKs and the keys stay underneath for any
    writer that is not this one.
    """
    if kind not in KINDS:
        raise ValidationError(KIND_UNKNOWN)
    if spec_code is None and battery_id is None:
        raise ValidationError(SCOPE_MISSING)
    if spec_code is not None:
        known = (
            await db.execute(select(Specialization.id).where(Specialization.code == spec_code))
        ).first()
        if known is None:
            raise ValidationError(SPEC_UNKNOWN)
    if battery_id is not None:
        card = (
            await db.execute(select(BatteryConfig.id).where(BatteryConfig.id == battery_id))
        ).first()
        if card is None:
            raise ValidationError(BATTERY_UNKNOWN)


def _journal(db: AsyncSession, actor_name: str, description: str) -> None:
    db.add(
        AdminActionLog(admin_name=actor_name, action_type=JOURNAL_ACTION, description=description)
    )


async def create_instruction(
    db: AsyncSession,
    *,
    title: str,
    body_md: str,
    kind: str,
    spec_code: str | None,
    battery_id: int | None,
    is_published: bool,
    actor_name: str,
) -> dict[str, Any]:
    """A new instruction at the end of the list. Returns what `get_instruction` returns."""
    cleaned = _clean_title(title)
    code = _clean_code(spec_code)
    await _check_filing(db, kind=kind, spec_code=code, battery_id=battery_id)

    last = (await db.execute(select(func.max(Instruction.display_order)))).scalar()
    row = Instruction(
        title=cleaned,
        body_md=body_md,
        kind=kind,
        spec_code=code,
        battery_id=battery_id,
        is_published=is_published,
        display_order=(last or 0) + 1,
    )
    db.add(row)
    await db.flush()
    _journal(
        db,
        actor_name,
        f"Створено інструкцію «{cleaned}»" + (" і опубліковано" if is_published else ""),
    )
    await db.commit()
    await db.refresh(row)
    return await get_instruction(db, row.id, include_drafts=True)


async def update_instruction(
    db: AsyncSession, instruction_id: int, changes: dict[str, Any], *, actor_name: str
) -> dict[str, Any]:
    """Apply the fields the panel sent; a field it did not send stays as it was.

    `spec_code` and `battery_id` may be sent as null to take the instruction
    off a post or an article, as long as the other one is still there.
    """
    row = await _visible_instruction(db, instruction_id, include_drafts=True)

    title = _clean_title(changes["title"]) if changes.get("title") is not None else row.title
    kind = changes["kind"] if changes.get("kind") is not None else row.kind
    spec_code = _clean_code(changes["spec_code"]) if "spec_code" in changes else row.spec_code
    battery_id = changes.get("battery_id", row.battery_id)
    await _check_filing(db, kind=kind, spec_code=spec_code, battery_id=battery_id)

    edited = (
        title != row.title
        or kind != row.kind
        or spec_code != row.spec_code
        or battery_id != row.battery_id
        or (changes.get("body_md") is not None and changes["body_md"] != row.body_md)
    )
    published = changes.get("is_published")
    publishing = published is not None and published != row.is_published

    row.title = title
    row.kind = kind
    row.spec_code = spec_code
    row.battery_id = battery_id
    if changes.get("body_md") is not None:
        row.body_md = changes["body_md"]
    if publishing:
        row.is_published = bool(published)

    if edited or publishing:
        if edited:
            line = f"Змінено інструкцію «{title}»"
            if publishing:
                line += " і опубліковано" if published else " і знято з публікації"
        else:
            line = (
                f"Опубліковано інструкцію «{title}»"
                if published
                else f"Знято з публікації інструкцію «{title}»"
            )
        _journal(db, actor_name, line)
        await db.commit()
        await db.refresh(row)
    return await get_instruction(db, row.id, include_drafts=True)


async def reorder_instructions(
    db: AsyncSession, ordered_ids: list[int], *, actor_name: str
) -> None:
    """Positions 1..N for the ids in the order given, in ONE statement.

    `UPDATE instructions ... FROM (VALUES (id, slot), ...)`: a drag in a list
    of forty is one round trip and one lock on the rows it names, not forty.
    The panel sends one list — a post's or an article's — and only those rows
    move. An id that does not exist (deleted in another tab) or appears twice
    means the panel is stale, and the answer is «refresh» rather than a guess,
    the rule the posts dictionary follows.
    """
    if not ordered_ids or len(set(ordered_ids)) != len(ordered_ids):
        raise ValidationError(ORDER_STALE)
    slots = values(column("id", Integer), column("slot", Integer), name="slots").data(
        [(instruction_id, slot) for slot, instruction_id in enumerate(ordered_ids, start=1)]
    )
    stmt = (
        update(Instruction)
        .where(Instruction.id == slots.c.id)
        # `updated_at` is held where it is: a new position is not a new text,
        # and the column answers «коли змінили інструкцію».
        .values(display_order=slots.c.slot, updated_at=Instruction.updated_at)
        .returning(Instruction.id)
        .execution_options(synchronize_session=False)
    )
    moved = (await db.execute(stmt)).scalars().all()
    if len(moved) != len(ordered_ids):
        await db.rollback()
        raise ValidationError(ORDER_STALE)
    _journal(db, actor_name, f"Змінено порядок інструкцій ({len(ordered_ids)})")
    await db.commit()


async def delete_instruction(db: AsyncSession, instruction_id: int, *, actor_name: str) -> None:
    """The instruction and, by the CASCADE key, every file hung on it."""
    row = await _visible_instruction(db, instruction_id, include_drafts=True)
    files = (
        await db.execute(
            select(func.count(InstructionMedia.id)).where(
                InstructionMedia.instruction_id == instruction_id
            )
        )
    ).scalar_one()
    title = row.title
    await db.delete(row)
    _journal(
        db,
        actor_name,
        f"Видалено інструкцію «{title}»" + (f" разом із вкладеннями: {files}" if files else ""),
    )
    await db.commit()


async def require_instruction(db: AsyncSession, instruction_id: int) -> Instruction:
    """The instruction a file is about to be hung on, or the 404 — before anything is decoded."""
    return await _visible_instruction(db, instruction_id, include_drafts=True)


async def add_media(
    db: AsyncSession,
    instruction_id: int,
    prepared: PreparedMedia,
    *,
    filename: str | None,
    actor_name: str,
) -> dict[str, Any]:
    """Hang an accepted file at the end of the instruction's strip."""
    instruction = await require_instruction(db, instruction_id)
    label = clean_filename(filename, prepared.kind)
    last = (
        await db.execute(
            select(func.max(InstructionMedia.display_order)).where(
                InstructionMedia.instruction_id == instruction_id
            )
        )
    ).scalar()
    row = InstructionMedia(
        instruction_id=instruction_id,
        kind=prepared.kind,
        content=prepared.content,
        content_type=prepared.content_type,
        filename=label,
        byte_count=prepared.byte_count,
        sha256=prepared.sha256,
        thumb=prepared.thumb,
        display_order=(last or 0) + 1,
    )
    db.add(row)
    await db.flush()
    media_id = row.id
    _journal(
        db,
        actor_name,
        f"Додано {KIND_WORD[prepared.kind]} «{label}» до інструкції «{instruction.title}» "
        f"({_size(prepared.byte_count)})",
    )
    await db.commit()
    meta = (await db.execute(select(*_MEDIA_COLUMNS).where(InstructionMedia.id == media_id))).one()
    return _media_dict(meta)


async def delete_media(db: AsyncSession, media_id: int, *, actor_name: str) -> None:
    """Take one file off an instruction. Its bytes are never read on the way out."""
    row = (
        await db.execute(
            select(InstructionMedia.kind, InstructionMedia.filename, Instruction.title)
            .join(Instruction, Instruction.id == InstructionMedia.instruction_id)
            .where(InstructionMedia.id == media_id)
        )
    ).first()
    if row is None:
        raise NotFoundError(MEDIA_MISSING)
    await db.execute(delete(InstructionMedia).where(InstructionMedia.id == media_id))
    _journal(
        db,
        actor_name,
        f"Видалено {KIND_WORD.get(row.kind, row.kind)} «{row.filename}» з інструкції «{row.title}»",
    )
    await db.commit()
