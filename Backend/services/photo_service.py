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
import hashlib
import io
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any, Literal

from PIL import Image, ImageOps, UnidentifiedImageError
from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from core.errors import ConflictError, NotFoundError, ValidationError
from core.image_formats import CLIENT_IMAGE_FORMATS
from core.logger import logger
from core.permissions import Permission
from core.security import permissions_for
from core.stealth import is_unknown_to
from database.models import AdminActionLog, HikPerson, Worker, WorkerPhoto
from services.admin_authority import assert_can_manage
from services.employment_dates import on_the_books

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

# How many pixels an upload may decode to. The router caps the BYTES at 10 MB,
# and bytes bound nothing here: a 66-byte PNG can declare 13000x13000 in its
# header, and `image.load()` then materialises half a gigabyte of RGB before
# anything else in this file gets a say.
#
# 64 megapixels is 8000x8000 — above the widest setting on any phone HR is
# likely to hold (a 48 MP sensor writes 8000x6000) and far below a bomb.
#
# Pillow's own guard rather than a hand-rolled check on `image.size`, because
# Pillow applies it inside `Image.open`, before a single row of pixels is read.
# Its arithmetic is the reason the constant below is halved: `Image.open` only
# RAISES above twice `MAX_IMAGE_PIXELS` and merely warns between the two, so
# handing it half the ceiling puts the refusal exactly at the ceiling. The
# warning band, 32-64 MP, is the range deliberately accepted.
MAX_PHOTO_PIXELS = 64_000_000
Image.MAX_IMAGE_PIXELS = MAX_PHOTO_PIXELS // 2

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

# Where the eyes should land, as a fraction of the frame's height. Portraits
# have put them a little above the middle since before photography, and the
# reason is not taste: a face centred at 50% leaves as much empty air above the
# head as there is chest below it, which reads as a passport photo of somebody
# sinking. 41% is inside the range every ID-photo standard specifies.
FACE_Y_RATIO = 0.41

# How much of the frame's height the head should fill. Tighter than this and
# the crop starts cutting ears on anyone who tilts; looser and a 96px roster
# thumbnail is mostly shoulders.
HEAD_HEIGHT_RATIO = 0.32

# The silhouette is measured on a copy this many pixels tall. The scan is
# looking for the neck and the shoulders — features tens of pixels across —
# so a 1600px original buys nothing but time.
MASK_SCAN_PX = 240

# A column counts as part of the person above this. Segmentation edges are
# soft, and counting every faintly-lit pixel would put the head's width at the
# width of its own halo.
MASK_THRESHOLD = 128

# The shoulders are the first row markedly wider than the widest row above it.
# Everything from the crown to the cheekbones grows a few percent per row, so
# the ratio only fires where the silhouette actually steps out.
SHOULDER_JUMP = 1.6

# And a row only counts as the neck if it is this much narrower than the face
# above it. Loose hair and a raised collar fill the neck in completely, and on
# those the narrowest row is somewhere on the jaw — a landmark that would move
# the crop for a reason that has nothing to do with where the person's eyes are.
NECK_NARROWING = 0.8

# Used when the shoulder scan finds nothing — a head-and-shoulders photograph
# cropped so tightly there is no step to find. The head is then taken as this
# fraction of the whole silhouette, which is about right for a portrait that
# ends at the chest and errs towards a wider crop on anything longer.
HEAD_FALLBACK_RATIO = 0.34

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
class CropBox:
    """A square window into the source frame, in that frame's own pixels."""

    x: int
    y: int
    size: int


@dataclass(frozen=True)
class ProcessedPhoto:
    """What comes out of the pipeline, ready to be stored verbatim."""

    full: bytes
    thumb: bytes
    #: Whether the background was actually replaced, as opposed to asked about.
    bg_removed: bool
    #: The frame the two squares were cut from, kept so the crop can be redone.
    original: bytes
    #: Which square was taken. Where the editor opens.
    crop: CropBox


def _crop_to(image: Image.Image, box: CropBox, size: int) -> bytes:
    """The named square, resampled to `size`, encoded as JPEG."""
    window = image.crop((box.x, box.y, box.x + box.size, box.y + box.size))
    scaled = window.resize((size, size), Image.Resampling.LANCZOS)
    buffer = io.BytesIO()
    scaled.save(buffer, format="JPEG", quality=JPEG_QUALITY, optimize=True)
    return buffer.getvalue()


def centre_box(width: int, height: int) -> CropBox:
    """The middle square of a frame — what a photograph tells us nothing about.

    The same geometry `ImageOps.fit` applies, named so the crop editor can be
    handed a starting window for a photograph whose silhouette was never read.
    """
    size = min(width, height)
    return CropBox(x=(width - size) // 2, y=(height - size) // 2, size=size)


def clamp_box(box: CropBox, width: int, height: int) -> CropBox:
    """The nearest square that is the size asked for and lies inside the frame.

    Both a guard and a feature. The automatic crop below computes an ideal
    window that routinely hangs off the top of the picture — a head near the
    edge of the frame wants air above it that was never photographed — and the
    right answer is to slide the window back in, not to shrink it and make the
    face smaller than every other portrait in the roster. The same call
    sanitises the coordinates a browser sends to the crop endpoint.
    """
    size = max(1, min(box.size, width, height))
    return CropBox(
        x=max(0, min(box.x, width - size)),
        y=max(0, min(box.y, height - size)),
        size=size,
    )


def _silhouette_rows(alpha: Image.Image) -> tuple[Any, int, int]:
    """Per-row width of the person, plus the first and last row they occupy.

    Measured on a small copy: the caller scales the answer back up. Widths are
    the count of columns over the threshold, not the distance between the
    outermost two — an outstretched arm and the body it belongs to are one row
    of the silhouette, and the gap between them is not part of anybody's head.
    """
    import numpy as np

    mask = np.asarray(alpha, dtype=np.uint8) >= MASK_THRESHOLD
    widths = mask.sum(axis=1)
    occupied = np.flatnonzero(widths)
    if occupied.size == 0:
        return widths, -1, -1
    return widths, int(occupied[0]), int(occupied[-1])


def _head_height(widths: Any, top: int, bottom: int) -> int:
    """How many rows the head takes, walking down from the crown.

    A standing person's silhouette has one unmistakable landmark: the shoulders
    step out, usually to twice the head's width or more. Everything above them
    widens a few percent a row from the crown to the cheekbones, so the first
    row markedly wider than the widest row above it is where the body starts.

    The scan does not begin until the running width is a real measurement.
    Without that guard the first two rows of the crown — two pixels, then eight
    — are a fourfold jump, and every head would come out four rows tall.

    Then the neck, because the shoulders are not the bottom of the head and
    the difference shows: taking head-plus-neck as the head puts the eye line
    a chin too low, and the crop drifts down by exactly that much. The neck is
    the narrowest row between the forehead and the shoulders — but only when it
    is genuinely narrow. Long hair and a high collar fill it in, and there the
    shoulders remain the best answer available.
    """
    import numpy as np

    span = bottom - top + 1
    head_max = int(widths[top : bottom + 1].max())
    # A quarter of the widest the person ever gets. Below that we are still on
    # the curve of the skull, where ratios mean nothing.
    floor = max(3, head_max // 4)

    shoulder = -1
    running = 0
    for row in range(top, bottom + 1):
        width = int(widths[row])
        if running >= floor and width > SHOULDER_JUMP * running:
            shoulder = row
            break
        running = max(running, width)

    if shoulder < 0:
        # No step found: a photograph cropped at the collar, or a silhouette
        # the model read as one smooth shape. A fixed share of it, then.
        return max(1, round(span * HEAD_FALLBACK_RATIO))

    to_shoulder = shoulder - top
    # Start a third of the way down. Above that is the crown, which is the
    # narrowest part of anybody and would win a search for the narrowest row.
    start = top + max(1, to_shoulder // 3)
    if start >= shoulder:
        return max(1, to_shoulder)

    band = widths[start:shoulder]
    neck = start + int(np.argmin(band))
    if int(widths[neck]) < NECK_NARROWING * int(widths[top:shoulder].max()):
        return max(1, neck - top)
    return max(1, to_shoulder)


def _face_crop_box(cutout: Image.Image) -> CropBox | None:
    """Where to cut so the face lands a little above centre, or None.

    None means «the silhouette did not tell us anything usable» — an empty
    mask, or a person occupying so little of the frame that the head estimate
    would be a few pixels of noise. The caller falls back to the centre crop,
    which is what every photograph got before this existed.
    """
    import numpy as np

    width, height = cutout.size
    scan_h = min(MASK_SCAN_PX, height)
    scale = height / scan_h
    small = cutout.split()[-1].resize(
        (max(1, round(width / scale)), scan_h), Image.Resampling.BILINEAR
    )

    widths, top, bottom = _silhouette_rows(small)
    if top < 0:
        return None
    # Under a twelfth of the frame is not a portrait — a figure in the distance,
    # or a stray blob the model kept. Centre-crop it and let a human re-frame.
    if (bottom - top + 1) < small.height / 12:
        return None

    head_rows = _head_height(widths, top, bottom)

    # The head's horizontal middle, weighted by how much of the person is in
    # each column — not the midpoint of its outermost pixels, which a raised
    # collar or a stray lock of hair would drag sideways.
    band = np.asarray(small, dtype=np.uint8)[top : top + head_rows] >= MASK_THRESHOLD
    columns = band.sum(axis=0)
    total = int(columns.sum())
    if total == 0:
        return None
    face_x = float((columns * np.arange(columns.size)).sum()) / total
    # Down from the crown by half a head: the eye line, near enough for a crop.
    face_y = top + head_rows / 2.0

    size = head_rows / HEAD_HEIGHT_RATIO
    box = CropBox(
        x=round((face_x - size / 2.0) * scale),
        y=round((face_y - size * FACE_Y_RATIO) * scale),
        size=round(size * scale),
    )
    return clamp_box(box, width, height)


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

    The pixel ceiling (MAX_PHOTO_PIXELS) is enforced by `Image.open` itself and
    caught here, so an oversized canvas leaves as the plant's ordinary refusal
    rather than as a 500 — a decompression bomb is a file HR chose, and HR has
    to be told which file and what to do about it.
    """
    try:
        # Only the JPEG, PNG and WebP plugins ever see these bytes: a TIFF or a
        # GIF is refused by `Image.open` itself, before its decoder runs
        # (core/image_formats.py says why).
        Image.open(io.BytesIO(raw), formats=CLIENT_IMAGE_FORMATS).verify()
        image = Image.open(io.BytesIO(raw), formats=CLIENT_IMAGE_FORMATS)
        image.load()
    except Image.DecompressionBombError as exc:
        # Its own clause: DecompressionBombError descends straight from
        # Exception, so the tuple below never sees it.
        raise ValidationError(
            f"Зображення завелике: понад {MAX_PHOTO_PIXELS // 1_000_000} мегапікселів. "
            "Зменшіть роздільну здатність фото і спробуйте ще раз."
        ) from exc
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise ValidationError(
            "Файл не є зображенням. Підійде JPEG, PNG або WebP - "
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
    image = _shrink_for_segmentation(_decode(raw))

    bg_removed = False
    box: CropBox | None = None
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
        future = pool.submit(_remove_background, image)
        cutout = future.result(timeout=budget).convert("RGBA")
        # Read the geometry off the cut-out and not the photograph: the alpha
        # channel IS a person-shaped mask, which is the one thing a portrait
        # crop needs and the one thing raw pixels cannot give us. It costs
        # nothing extra — the expensive part already ran.
        box = _face_crop_box(cutout)
        image = _on_white(cutout)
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

    # The frame both squares come out of, and the frame a re-crop will come out
    # of later. Encoded once, here, so what the editor is handed is byte-for-byte
    # what these squares were cut from — re-encoding it separately would let the
    # preview and the stored picture drift apart at the edges.
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=JPEG_QUALITY, optimize=True)

    if box is None:
        box = centre_box(*image.size)

    return ProcessedPhoto(
        full=_crop_to(image, box, FULL_PX),
        thumb=_crop_to(image, box, THUMB_PX),
        bg_removed=bg_removed,
        original=buffer.getvalue(),
        crop=box,
    )


def recrop_photo(original: bytes, box: CropBox) -> tuple[bytes, bytes, CropBox]:
    """New squares from a stored source frame, at the window a human chose.

    The window is clamped rather than refused. The browser sends coordinates it
    computed from a preview it scaled itself, so a rounding error of a pixel at
    the frame's edge is ordinary and not worth a Ukrainian error message about
    arithmetic. What it must never do is silently produce a different-sized
    crop, and it does not: `clamp_box` slides the window, and only shrinks it
    when the caller asked for one larger than the picture.
    """
    # `original` is only ever written by `process_photo` above, as JPEG — the
    # column was added empty and never back-filled — so the JPEG plugin alone
    # is what this frame needs, and no other decoder is offered stored bytes.
    image = Image.open(io.BytesIO(original), formats=("JPEG",))
    image.load()
    clamped = clamp_box(box, *image.size)
    return _crop_to(image, clamped, FULL_PX), _crop_to(image, clamped, THUMB_PX), clamped


async def _load_target(db: AsyncSession, worker_id: int, current_user: Worker) -> Worker:
    """The person whose photograph this act is about, or the refusal.

    The one gate of upload, re-crop, the source frame and removal. It opens
    for whoever may manage the person, and since «Ж-16b» for a holder of
    `edit_any_photo`: the HR officer changes the photograph of the director,
    the programmer and the hidden people. The right is read here and at the
    route of the photo-only list, and by no other route about a person.
    """
    res = await db.execute(select(Worker, on_the_books()).where(Worker.id == worker_id))
    row = res.one_or_none()
    if row is None:
        raise NotFoundError("Співробітника не знайдено")
    worker: Worker = row[0]
    listed: bool = row[1]
    # The same ladder that guards the rest of the card: a foreman must not be
    # able to put a photograph on the director's profile. The right goes round
    # it for the people the lists show; an archived card, which neither the
    # roster nor the photo-only list has, stays behind the ladder.
    if not (listed and Permission.EDIT_ANY_PHOTO in permissions_for(current_user)):
        # «Ж-15c»: without the right a hidden person is nobody below the gate,
        # and before the ladder, whose 403 would say that somebody is there.
        if is_unknown_to(current_user, worker):
            raise NotFoundError("Співробітника не знайдено")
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
            original=processed.original,
            crop_x=processed.crop.x,
            crop_y=processed.crop.y,
            crop_size=processed.crop.size,
            # A first photo is 1; a photo after a removal goes on from the
            # version the door's portal holds a face of («ХК-1», amendment F):
            # the removal deleted the row, and a restart at 1 would read as the
            # face already sent, so the new picture would never reach the door.
            version=func.coalesce(
                select(HikPerson.face_version)
                .where(HikPerson.worker_id == worker.id)
                .scalar_subquery(),
                0,
            )
            + 1,
        )
        .on_conflict_do_update(
            index_elements=[WorkerPhoto.worker_id],
            set_={
                "full": processed.full,
                "thumb": processed.thumb,
                "bg_removed": processed.bg_removed,
                "original": processed.original,
                "crop_x": processed.crop.x,
                "crop_y": processed.crop.y,
                "crop_size": processed.crop.size,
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
            + ("" if processed.bg_removed else " (фон не прибрано - збережено як є)"),
            subject_worker_id=worker.id,
        )
    )
    await db.commit()
    return {
        "version": version,
        "bg_removed": processed.bg_removed,
        # Where the automatic crop landed. The browser shows this square back
        # and asks «Кадр правильний?»; answering «Змінити кадрування» opens the
        # editor on exactly this window rather than on a guess of its own.
        "crop": {"x": processed.crop.x, "y": processed.crop.y, "size": processed.crop.size},
    }


# Somebody changed the photograph between the frame the window was drawn on and
# the save of the window («Ж-16d»).
PHOTO_CHANGED = "Фото вже замінили або видалили. Відкрийте картку ще раз."


async def set_photo_crop(
    db: AsyncSession,
    worker_id: int,
    box: CropBox,
    current_user: Worker,
    *,
    version: int | None = None,
) -> dict:
    """Re-cut somebody's photograph at the window a human chose.

    Only ever reads `original`, never the stored squares: cropping a crop would
    compound the loss, and the second pass would be resampling a 480px picture
    the first pass had already thrown most of the detail out of.

    A photograph stored before the source frame was kept has no `original`, and
    the refusal says so in the words HR needs — the repair is to upload the
    picture again, not to try a different window.

    The squares are cut outside the transaction's reach, on a thread, and
    somebody may replace or remove the photograph meanwhile («Ж-16d»). So they
    land in one conditional UPDATE: only on the very bytes they were cut from,
    and, when the page says which `version` the window was drawn on, only on
    that one. Otherwise 409, with nothing written. No lock: whoever commits
    first wins, and the second is told.
    """
    worker = await _load_target(db, worker_id, current_user)

    res = await db.execute(select(WorkerPhoto.original).where(WorkerPhoto.worker_id == worker.id))
    photo = res.one_or_none()
    if photo is None:
        raise NotFoundError("Фото не знайдено")
    source = photo.original
    if source is None:
        raise ValidationError(
            "Це фото завантажене до того, як зʼявилося кадрування - "
            "щоб змінити кадр, завантажте фото ще раз"
        )

    full, thumb, clamped = await asyncio.to_thread(recrop_photo, source, box)

    same_photo = [
        WorkerPhoto.worker_id == worker.id,
        func.sha256(WorkerPhoto.original) == hashlib.sha256(source).digest(),
    ]
    if version is not None:
        same_photo.append(WorkerPhoto.version == version)
    now_at = (
        await db.execute(
            update(WorkerPhoto)
            .where(*same_photo)
            .values(
                full=full,
                thumb=thumb,
                crop_x=clamped.x,
                crop_y=clamped.y,
                crop_size=clamped.size,
                # Same reason as the upsert above: an unchanged version is a
                # photograph every browser in the plant keeps showing the old
                # crop of, for a month.
                version=WorkerPhoto.version + 1,
                updated_at=func.now(),
            )
            .returning(WorkerPhoto.version)
            .execution_options(synchronize_session=False)
        )
    ).scalar_one_or_none()
    if now_at is None:
        raise ConflictError(PHOTO_CHANGED, code="photo_changed")

    db.add(
        AdminActionLog(
            admin_name=current_user.full_name,
            action_type="Фото",
            description=f"Змінено кадрування фото працівника '{worker.full_name}'",
            subject_worker_id=worker.id,
        )
    )
    await db.commit()
    return {
        "version": now_at,
        "crop": {"x": clamped.x, "y": clamped.y, "size": clamped.size},
    }


async def get_photo_source(
    db: AsyncSession, worker_id: int, current_user: Worker
) -> tuple[bytes, CropBox | None]:
    """The frame the crop editor works on, and where the current crop sits.

    Separate from `get_worker_photo` because it is a different thing with a
    different audience: the squares are read by every roster on the floor, this
    is read once, by one person, while they drag a box around a face.

    Through `_load_target` like its three siblings, and it was the one photo
    entry point that was not: `register_workers` alone let a foreman fetch the
    uncropped picture off the director's card, which is the whole frame before
    anybody chose what part of it the plant may see. Reading somebody's card is
    the same ladder question as writing to it.
    """
    worker = await _load_target(db, worker_id, current_user)
    res = await db.execute(
        select(
            WorkerPhoto.original,
            WorkerPhoto.crop_x,
            WorkerPhoto.crop_y,
            WorkerPhoto.crop_size,
        ).where(WorkerPhoto.worker_id == worker.id)
    )
    row = res.first()
    if row is None or row.original is None:
        raise NotFoundError("Вихідне фото не збережено - завантажте фото ще раз")
    box = (
        CropBox(x=row.crop_x, y=row.crop_y, size=row.crop_size)
        if row.crop_size is not None and row.crop_x is not None and row.crop_y is not None
        else None
    )
    return row.original, box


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
            subject_worker_id=worker.id,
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
