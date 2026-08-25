"""A worker's photograph: taken as it arrives, stored as two square JPEGs.

The owner, 25.08.2026:
«загружать фото человека на рандомном фоне, а ии под капотом меняла бы фон»,
«вырезала человека и подставляла белый фон». HR takes the picture on a phone,
against whatever wall the person happened to be standing in front of, and the
roster ends up looking like a roster rather than a holiday album.

The cut-out runs here, on this machine, on the CPU: rembg (MIT) driving the
`u2net_human_seg` ONNX model, whose weights are baked into the image at build
time. No API key, no per-photo cost, and no request about a worker's face
leaving the plant.

Two rules shape everything below.

**The background is decoration, not a gate** (owner decision). A photograph the
model cannot read — a group shot, a dark corner, a hand over the lens — is
saved exactly as it came in, with `bg_removed=False`. Refusing the upload would
trade a picture with a messy background for no picture at all.

**Slow work never blocks the loop** (invariant 21). Decoding, segmenting and
re-encoding an 8 MB phone photograph takes seconds; every one of those seconds
happens inside `asyncio.to_thread`.
"""

from __future__ import annotations

import asyncio
import io
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any, Literal

from PIL import Image, ImageOps, UnidentifiedImageError
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from core.errors import NotFoundError, ValidationError
from core.logger import logger
from database.models import AdminActionLog, Worker, WorkerPhoto
from services.admin_authority import assert_can_manage

# What the browser gets. 480 is a dossier portrait on a desktop screen at 2x,
# and 96 is an attendance row's avatar at 2x on the tablet — a hundred of those
# are downloaded at once, so the small one is a separate stored image rather
# than the big one scaled down in CSS.
FULL_PX = 480
THUMB_PX = 96

# The longest edge the segmentation model is shown. A modern phone photograph
# is 4000px wide; u2net works on a 320px input internally, so everything above
# this is time spent decoding pixels that are thrown away. Downscaling first
# turns a 20-second call into a 2-second one and changes the cut-out not at all.
SEGMENT_MAX_PX = 1600

# Beyond this the cut-out is abandoned and the photo is stored as it came in.
# The model has no timeout of its own, and a request that never answers is a
# worker of the thread pool that never comes back.
SEGMENT_TIMEOUT_S = 30

# The FIRST call in a process also loads the 176 MB ONNX graph, and that is not
# a fast operation: 39 s measured in the container against 0.7 s for the
# inference that followed it. One budget for both would abandon the cut-out on
# the first upload after every restart — the background would silently stay in
# the picture, and only there. So the first call gets its own budget, and it is
# generous: it is paid once, by one person, who is watching a spinner.
FIRST_SEGMENT_TIMEOUT_S = 240

# JPEG, not PNG: the background is a flat white by the time anything is saved,
# and a PNG of a photograph is several times the size for no visible gain.
JPEG_QUALITY = 85

WHITE = (255, 255, 255)

# Set once, on first use, and reused: building a session loads the ONNX graph,
# which is the expensive half of the whole operation.
_session: Any = None
# Two HR managers uploading at the same moment run in two threads, and without
# this they would each build their own 176 MB graph.
_session_lock = threading.Lock()


def _get_session() -> Any:
    """The segmentation session, built on first use.

    The import is inside the function on purpose. `import rembg` pulls in
    onnxruntime, scipy and scikit-image — a second or two and a few hundred
    megabytes of address space — and every test in this suite would pay it at
    collection time to exercise code that mocks `_remove_background` anyway.
    """
    global _session
    with _session_lock:
        if _session is None:
            from rembg import new_session

            _session = new_session("u2net_human_seg")
        return _session


def _remove_background(image: Image.Image) -> Image.Image:
    """The person, cut out, as RGBA with a transparent background.

    A seam, and it exists to be replaced: every test in the suite patches this
    function. CI must never download the 176 MB model, and a build agent must
    never depend on a machine-learning library agreeing with it about numpy.
    """
    from rembg import remove

    result = remove(image, session=_get_session())
    # rembg returns whatever it was handed, in kind: a PIL image in, a PIL
    # image out. The annotation is ours, so make the type true rather than
    # trusted.
    if not isinstance(result, Image.Image):
        raise TypeError("rembg returned something that is not an image")
    return result


@dataclass(frozen=True)
class ProcessedPhoto:
    """What comes out of the pipeline, ready to be stored verbatim."""

    full: bytes
    thumb: bytes
    #: Whether the background was actually replaced, as opposed to asked about.
    bg_removed: bool


def _square(image: Image.Image, size: int) -> bytes:
    """A centred square crop at `size`, encoded as JPEG.

    `ImageOps.fit` crops rather than squashes. A portrait letterboxed into a
    square would put white bars beside a white background and leave the face
    small in the middle of it; cropping to the middle of the frame is what a
    photograph of one person can afford.
    """
    fitted = ImageOps.fit(image, (size, size), method=Image.Resampling.LANCZOS)
    buffer = io.BytesIO()
    fitted.save(buffer, format="JPEG", quality=JPEG_QUALITY, optimize=True)
    return buffer.getvalue()


def _decode(raw: bytes) -> Image.Image:
    """The uploaded bytes as an upright RGB image, or a refusal.

    Verified and then re-opened, which is Pillow's own contract: `verify()`
    consumes the file object and the image must not be used afterwards. The
    check is worth the second decode — without it a `.jpg` that is actually a
    zip archive reaches the segmentation model as a crash rather than a 422.

    `exif_transpose` is not a nicety. Phones write the sensor's own orientation
    into EXIF and leave the pixels as they were, so a portrait taken in the
    workshop arrives on its side, and every reader that ignores the tag draws
    it that way.
    """
    try:
        Image.open(io.BytesIO(raw)).verify()
        image = Image.open(io.BytesIO(raw))
        image.load()
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise ValidationError(
            "Файл не є зображенням. Підійде JPEG, PNG або WebP — "
            "фото з iPhone у форматі HEIC потрібно спершу зберегти як JPEG."
        ) from exc

    upright = ImageOps.exif_transpose(image)
    return (upright or image).convert("RGB")


def _shrink_for_segmentation(image: Image.Image) -> Image.Image:
    if max(image.size) <= SEGMENT_MAX_PX:
        return image
    ratio = SEGMENT_MAX_PX / max(image.size)
    target = (max(1, round(image.width * ratio)), max(1, round(image.height * ratio)))
    return image.resize(target, Image.Resampling.LANCZOS)


def _on_white(cutout: Image.Image) -> Image.Image:
    """The cut-out person composited onto a flat white card."""
    canvas = Image.new("RGB", cutout.size, WHITE)
    canvas.paste(cutout, mask=cutout.split()[-1])
    return canvas


def process_photo(raw: bytes) -> ProcessedPhoto:
    """Uploaded bytes in, two stored images out. Synchronous and slow.

    Call it through `asyncio.to_thread` — `save_worker_photo` below does.

    The only failure that reaches the caller is «this is not an image». Every
    other way the cut-out can go wrong ends with the photograph stored as it
    arrived, because a picture with the shop wall behind it is worth more than
    an error message where a face should be.
    """
    image = _decode(raw)

    bg_removed = False
    # The timeout has to sit outside the model, which has none of its own: a
    # run that never returns would otherwise hold this thread for the lifetime
    # of the process.
    pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="photo-bg")
    # Read before the work starts, and it is the honest question: has this
    # process loaded the graph yet? In the tests it never has — they patch
    # `_remove_background` and the global stays None — which costs them
    # nothing, because the patched function answers at once.
    budget = SEGMENT_TIMEOUT_S if _session is not None else FIRST_SEGMENT_TIMEOUT_S
    try:
        future = pool.submit(_remove_background, _shrink_for_segmentation(image))
        cutout = future.result(timeout=budget)
        image = _on_white(cutout.convert("RGBA"))
        bg_removed = True
    except Exception as exc:
        # Deliberately broad, and deliberately not re-raised. onnxruntime,
        # pymatting and the timeout above fail in unrelated ways and the plant
        # wants the same thing from all of them: keep the photograph.
        logger.warning(
            "[ФОТО] Не вдалося прибрати фон, зберігаємо як є: %s: %s",
            type(exc).__name__,
            exc,
        )
    finally:
        # wait=False, and that is the whole point of the timeout: a `with`
        # block here would call shutdown(wait=True) on the way out and block
        # until the very run that overran finished. The thread is left to end
        # on its own; the pool is collected when it does.
        pool.shutdown(wait=False)

    return ProcessedPhoto(
        full=_square(image, FULL_PX),
        thumb=_square(image, THUMB_PX),
        bg_removed=bg_removed,
    )


async def _load_target(db: AsyncSession, worker_id: int, current_user: Worker) -> Worker:
    res = await db.execute(select(Worker).where(Worker.id == worker_id))
    worker = res.scalar_one_or_none()
    if not worker:
        raise NotFoundError("Співробітника не знайдено")
    # The same ladder that guards the rest of the card: a foreman must not be
    # able to put a photograph on the director's profile.
    assert_can_manage(current_user, worker)
    return worker


async def save_worker_photo(
    db: AsyncSession, worker_id: int, raw: bytes, current_user: Worker
) -> dict:
    """Store (or replace) one person's photograph, and say what version it is now."""
    worker = await _load_target(db, worker_id, current_user)

    processed = await asyncio.to_thread(process_photo, raw)

    # Upsert against the natural key rather than select-then-insert
    # (invariant 8): two HR managers on one card would otherwise race between
    # the read and the write, and the loser would get an IntegrityError where a
    # replaced photo was meant.
    stmt = (
        pg_insert(WorkerPhoto)
        .values(
            worker_id=worker.id,
            full=processed.full,
            thumb=processed.thumb,
            bg_removed=processed.bg_removed,
            version=1,
        )
        .on_conflict_do_update(
            index_elements=[WorkerPhoto.worker_id],
            set_={
                "full": processed.full,
                "thumb": processed.thumb,
                "bg_removed": processed.bg_removed,
                # Computed in SQL from the row being replaced. Read in Python
                # it would be one more thing two simultaneous uploads could
                # agree on and both get wrong — and a version that does not
                # move is a photograph the browser keeps showing the old one of.
                "version": WorkerPhoto.__table__.c.version + 1,
                "updated_at": func.now(),
            },
        )
        .returning(WorkerPhoto.version)
    )
    version = (await db.execute(stmt)).scalar_one()

    db.add(
        AdminActionLog(
            admin_name=current_user.full_name,
            action_type="Фото",
            description=f"Оновлено фото працівника '{worker.full_name}'"
            + ("" if processed.bg_removed else " (фон не прибрано — збережено як є)"),
        )
    )
    await db.commit()
    return {"version": version, "bg_removed": processed.bg_removed}


async def delete_worker_photo(db: AsyncSession, worker_id: int, current_user: Worker) -> None:
    worker = await _load_target(db, worker_id, current_user)

    res = await db.execute(select(WorkerPhoto).where(WorkerPhoto.worker_id == worker.id))
    photo = res.scalar_one_or_none()
    if not photo:
        raise NotFoundError("Фото не знайдено")

    await db.delete(photo)
    db.add(
        AdminActionLog(
            admin_name=current_user.full_name,
            action_type="Фото",
            description=f"Видалено фото працівника '{worker.full_name}'",
        )
    )
    await db.commit()


async def get_worker_photo(
    db: AsyncSession, worker_id: int, size: Literal["thumb", "full"]
) -> bytes:
    """The stored JPEG, in the size asked for.

    One column, selected by name, so the 40 KB portrait is not read out of the
    database every time an attendance list asks for a 4 KB thumbnail.
    """
    column = WorkerPhoto.thumb if size == "thumb" else WorkerPhoto.full
    res = await db.execute(select(column).where(WorkerPhoto.worker_id == worker_id))
    data = res.scalar_one_or_none()
    if data is None:
        raise NotFoundError("Фото не знайдено")
    return data


async def photo_versions(db: AsyncSession, worker_ids: list[int]) -> dict[int, int]:
    """Which of these people have a photograph, and which version it is.

    Versions only — never the bytes. This is called from the roster query that
    every management screen and every foreman tablet refetches every couple of
    minutes, and the whole reason `worker_photos` is a separate table is that
    those refetches must not carry images.
    """
    if not worker_ids:
        return {}
    res = await db.execute(
        select(WorkerPhoto.worker_id, WorkerPhoto.version).where(
            WorkerPhoto.worker_id.in_(worker_ids)
        )
    )
    return dict(res.tuples().all())
