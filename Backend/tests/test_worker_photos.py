"""A face on a card: who may put one there, who may look, and what is stored.

The cut-out itself is never run here. `_remove_background` is patched in every
test by the autouse fixture below, and that is a rule rather than a
convenience: the real thing downloads a 176 MB ONNX model on first use, and a
CI job that reaches for it is a job that fails the first time GitHub's runner
has no network — over a feature whose whole point is that it works offline.

What IS exercised is everything around it: the ladder that decides whose card,
the refusal of a file that is not an image, the version counter that makes the
browser notice a replacement, and the promise that a photograph the model could
not read is still kept (owner decision, 25.08.2026).
"""

import io
import struct
import time
import warnings
import zlib

import pytest
from PIL import Image, ImageDraw
from sqlalchemy import select

from api.routers.admin import MAX_PHOTO_BYTES
from core import hik_codes
from database.models import AdminActionLog, HikPerson, WorkerPhoto
from services import photo_service

pytestmark = pytest.mark.db


def a_photograph(colour: str = "red", size: tuple[int, int] = (64, 48)) -> bytes:
    """A real image file, small enough to be free to make."""
    buffer = io.BytesIO()
    Image.new("RGB", size, colour).save(buffer, format="PNG")
    return buffer.getvalue()


def an_image(pillow_format: str) -> bytes:
    """A small, valid file in the given Pillow format."""
    buffer = io.BytesIO()
    Image.new("RGB", (64, 48), "blue").save(buffer, format=pillow_format)
    return buffer.getvalue()


def a_png_declaring(width: int, height: int) -> bytes:
    """A valid PNG header claiming a canvas of this size, and nothing behind it.

    Written by hand rather than by Pillow, because that is the whole point: a
    decompression bomb costs the person sending it nothing. Every one of these
    is under a hundred bytes whatever it declares, so the 10 MB byte cap in the
    router never sees it — the cost lands on the machine that decodes it.
    """

    def chunk(kind: bytes, payload: bytes) -> bytes:
        crc = zlib.crc32(kind + payload) & 0xFFFFFFFF
        return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", crc)

    # width, height, 8-bit, colour type 2 (truecolour), no compression/filter/
    # interlace variations — the minimum a PNG reader needs to believe the size.
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(b"\x00"))
        + chunk(b"IEND", b"")
    )


@pytest.fixture(autouse=True)
def no_real_segmentation(monkeypatch):
    """The model, replaced by a plausible cut-out.

    It returns RGBA with a fully opaque alpha, which is what a successful
    segmentation of an image that is entirely a person would look like. The
    tests that care about failure override this again.
    """

    def fake(image):
        return image.convert("RGBA")

    monkeypatch.setattr(photo_service, "_remove_background", fake)


def upload(client, worker_id: int, headers: dict, data: bytes | None = None):
    return client.post(
        f"/api/v1/admin/workers/{worker_id}/photo",
        headers=headers,
        files={"photo": ("face.png", data if data is not None else a_photograph(), "image/png")},
    )


class TestPuttingAPhotographOnACard:
    async def test_the_hr_manager_uploads_one_and_it_comes_back_as_a_jpeg(
        self, client, db, make_worker, auth_cookie
    ):
        hr = await make_worker(role="hr")
        person = await make_worker(role="worker", full_name="Фотогенічний Федір")

        res = await upload(client, person.id, auth_cookie(hr))

        assert res.status_code == 200, res.text
        data = res.json()["data"]
        assert data["version"] == 1 and data["bg_removed"] is True

        got = await client.get(
            f"/api/v1/workers/{person.id}/photo?size=thumb", headers=auth_cookie(hr)
        )
        assert got.status_code == 200
        # Exactly image/jpeg, because every answer carries nosniff: a browser
        # told anything else draws a broken picture rather than a face.
        assert got.headers["content-type"] == "image/jpeg"
        assert "immutable" in got.headers["cache-control"]
        # Square, and the small one — the size the attendance list downloads a
        # hundred of.
        assert Image.open(io.BytesIO(got.content)).size == (
            photo_service.THUMB_PX,
            photo_service.THUMB_PX,
        )

    async def test_the_big_one_is_stored_beside_the_small_one(
        self, client, make_worker, auth_cookie
    ):
        hr = await make_worker(role="hr")
        person = await make_worker(role="worker")
        await upload(client, person.id, auth_cookie(hr))

        got = await client.get(
            f"/api/v1/workers/{person.id}/photo?size=full", headers=auth_cookie(hr)
        )

        assert got.status_code == 200
        assert Image.open(io.BytesIO(got.content)).size == (
            photo_service.FULL_PX,
            photo_service.FULL_PX,
        )

    async def test_replacing_one_bumps_the_version_the_url_carries(
        self, client, make_worker, auth_cookie
    ):
        hr = await make_worker(role="hr")
        person = await make_worker(role="worker")

        first = await upload(client, person.id, auth_cookie(hr))
        second = await upload(client, person.id, auth_cookie(hr), a_photograph("blue"))

        assert first.json()["data"]["version"] == 1
        # Without this the browser keeps showing yesterday's face: the image is
        # served with a month-long immutable Cache-Control, and the version is
        # the only thing in the URL that changes.
        assert second.json()["data"]["version"] == 2

    async def test_it_is_written_down_who_changed_the_photograph(
        self, client, db, make_worker, auth_cookie
    ):
        hr = await make_worker(role="hr", full_name="Кадровичка Катерина")
        person = await make_worker(role="worker", full_name="Фотогенічний Федір")

        await upload(client, person.id, auth_cookie(hr))

        res = await db.execute(select(AdminActionLog).where(AdminActionLog.action_type == "Фото"))
        entry = res.scalars().one()
        assert entry.admin_name == "Кадровичка Катерина"
        assert "Фотогенічний Федір" in entry.description


class TestWhenTheModelCannotReadThePhotograph:
    """The background is decoration, not a gate — the owner, 25.08.2026."""

    async def test_the_photograph_is_kept_and_says_so(
        self, client, db, make_worker, auth_cookie, monkeypatch
    ):
        def explode(image):
            raise RuntimeError("onnxruntime упав")

        monkeypatch.setattr(photo_service, "_remove_background", explode)
        hr = await make_worker(role="hr")
        person = await make_worker(role="worker")

        res = await upload(client, person.id, auth_cookie(hr))

        # A picture with the workshop wall behind it beats no picture at all.
        assert res.status_code == 200
        data = res.json()["data"]
        assert data["version"] == 1 and data["bg_removed"] is False
        stored = (
            await db.execute(select(WorkerPhoto).where(WorkerPhoto.worker_id == person.id))
        ).scalar_one()
        assert stored.bg_removed is False
        assert stored.full and stored.thumb

    async def test_a_file_that_is_not_an_image_is_refused_by_name(
        self, client, make_worker, auth_cookie
    ):
        hr = await make_worker(role="hr")
        person = await make_worker(role="worker")

        res = await upload(client, person.id, auth_cookie(hr), b"not a picture, just bytes")

        assert res.status_code == 422
        # The formats are named, because the commonest cause is an iPhone HEIC
        # and «файл не підійшов» leaves the person with nothing to try.
        assert "HEIC" in res.json()["detail"]

    @pytest.mark.parametrize("pillow_format", ["TIFF", "GIF"])
    async def test_a_real_image_in_a_refused_format_is_refused_by_name(
        self, client, make_worker, auth_cookie, pillow_format
    ):
        """A syntactically valid TIFF or GIF is refused before its decoder runs.

        Pillow 12.3.0's TIFF and GIF code carries open advisories and rembg
        keeps the plant on it (core/image_formats.py), so these files must stop
        at `Image.open(formats=...)` rather than decode and be accepted.
        """
        hr = await make_worker(role="hr")
        person = await make_worker(role="worker")

        res = await upload(client, person.id, auth_cookie(hr), an_image(pillow_format))

        assert res.status_code == 422, res.text
        assert "Файл не є зображенням" in res.json()["detail"]

    @pytest.mark.parametrize("pillow_format", ["PNG", "WEBP", "JPEG"])
    async def test_the_three_named_formats_are_accepted(
        self, client, make_worker, auth_cookie, pillow_format
    ):
        hr = await make_worker(role="hr")
        person = await make_worker(role="worker")

        res = await upload(client, person.id, auth_cookie(hr), an_image(pillow_format))

        assert res.status_code == 200, res.text

    def test_an_iphone_jpeg_with_a_second_frame_still_opens(self):
        """MP-extension JPEGs open through the JPEG plugin's own factory.

        Pillow hands such a file back as an `MpoImageFile`, so "MPO" does not
        have to be on the list for a phone's photograph to be accepted.
        """
        buffer = io.BytesIO()
        Image.new("RGB", (16, 16), "red").save(
            buffer, format="MPO", save_all=True, append_images=[Image.new("RGB", (16, 16))]
        )

        image = photo_service._decode(buffer.getvalue())

        assert image.size == (16, 16) and image.mode == "RGB"

    async def test_a_photograph_over_the_limit_is_refused_before_it_is_decoded(
        self, client, make_worker, auth_cookie
    ):
        hr = await make_worker(role="hr")
        person = await make_worker(role="worker")

        oversized = b"\x89PNG\r\n\x1a\n" + b"\x00" * (MAX_PHOTO_BYTES + 1)
        res = await upload(client, person.id, auth_cookie(hr), oversized)

        assert res.status_code == 413
        assert "10 МБ" in res.json()["detail"]

    async def test_a_tiny_file_declaring_a_huge_canvas_is_refused(
        self, client, make_worker, auth_cookie
    ):
        """The byte cap above bounds nothing on its own.

        This file is under a hundred bytes and passes it comfortably; the
        canvas it declares is 169 megapixels, which `image.load()` would have
        turned into half a gigabyte of RGB inside the request.
        """
        hr = await make_worker(role="hr")
        person = await make_worker(role="worker")

        res = await upload(client, person.id, auth_cookie(hr), a_png_declaring(13000, 13000))

        # 422 and not a 500: an oversized picture is a file somebody chose, so
        # the answer names the ceiling and the repair.
        assert res.status_code == 422, res.text
        assert "мегапікселів" in res.json()["detail"]

    def test_a_real_phone_photograph_clears_the_ceiling(self):
        """The guard must not refuse a picture HR would actually take.

        8000x6000 is what a 48 MP phone writes at its widest setting. Only the
        header is opened, so nothing is allocated either way; what is asserted
        is that this size is not refused. Pillow warns above half the ceiling —
        the band deliberately accepted — and the warning is silenced here so
        the assertion is about the refusal and nothing else.
        """
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", Image.DecompressionBombWarning)
            Image.open(io.BytesIO(a_png_declaring(8000, 6000)))


class TestHowLongTheCutOutIsGiven:
    """The first call in a process loads a 176 MB graph; the rest do not.

    Measured in the container: 52 s cold, 0.7 s warm. Under one budget the very
    first upload after every restart quietly lost its background — and only
    that one, which is the kind of defect nobody reports and nobody finds.
    """

    def _slow(self, seconds: float):
        def remove(image):
            time.sleep(seconds)
            return image.convert("RGBA")

        return remove

    async def test_the_first_call_is_allowed_to_load_the_model(self, monkeypatch):
        monkeypatch.setattr(photo_service, "_session", None)
        monkeypatch.setattr(photo_service, "SEGMENT_TIMEOUT_S", 0.05)
        monkeypatch.setattr(photo_service, "FIRST_SEGMENT_TIMEOUT_S", 5.0)
        monkeypatch.setattr(photo_service, "_remove_background", self._slow(0.3))

        processed = photo_service.process_photo(a_photograph())

        assert processed.bg_removed is True

    async def test_a_later_call_is_held_to_the_short_budget(self, monkeypatch):
        # A graph is already loaded, so anything slow now is a run that hung.
        monkeypatch.setattr(photo_service, "_session", object())
        monkeypatch.setattr(photo_service, "SEGMENT_TIMEOUT_S", 0.05)
        monkeypatch.setattr(photo_service, "FIRST_SEGMENT_TIMEOUT_S", 5.0)
        monkeypatch.setattr(photo_service, "_remove_background", self._slow(0.3))

        processed = photo_service.process_photo(a_photograph())

        # Abandoned, and the photograph kept anyway.
        assert processed.bg_removed is False
        assert processed.full and processed.thumb


class TestWhoMayChangeWhoseCard:
    async def test_a_worker_may_not_upload_at_all(self, client, make_worker, auth_cookie):
        somebody = await make_worker(role="worker")
        person = await make_worker(role="worker")

        res = await upload(client, person.id, auth_cookie(somebody))

        assert res.status_code == 403

    async def test_a_foreman_may_not_put_a_face_on_the_director(
        self, client, make_worker, auth_cookie
    ):
        # The same rank ladder that guards the contacts and the payroll number.
        foreman = await make_worker(role="sub_admin")
        boss = await make_worker(role="super_admin")

        res = await upload(client, boss.id, auth_cookie(foreman))

        assert res.status_code == 403


class TestWhoMayLook:
    """Everyone signed in, and nobody who is not (owner decision, 25.08.2026)."""

    async def test_the_foreman_sees_the_faces_on_his_attendance_list(
        self, client, make_worker, auth_cookie
    ):
        hr = await make_worker(role="hr")
        foreman = await make_worker(role="sub_admin")
        person = await make_worker(role="worker")
        await upload(client, person.id, auth_cookie(hr))

        res = await client.get(f"/api/v1/workers/{person.id}/photo", headers=auth_cookie(foreman))

        assert res.status_code == 200

    async def test_nobody_signed_out_sees_anything(self, client, make_worker, auth_cookie):
        hr = await make_worker(role="hr")
        person = await make_worker(role="worker")
        await upload(client, person.id, auth_cookie(hr))

        res = await client.get(f"/api/v1/workers/{person.id}/photo")

        # The shop-floor board at /tv has no session, which is exactly why it
        # shows no photographs.
        assert res.status_code == 401

    async def test_a_person_with_no_photograph_is_a_404_rather_than_an_empty_answer(
        self, client, make_worker, auth_cookie
    ):
        hr = await make_worker(role="hr")
        person = await make_worker(role="worker")

        res = await client.get(f"/api/v1/workers/{person.id}/photo", headers=auth_cookie(hr))

        assert res.status_code == 404


class TestTakingThePhotographOff:
    async def test_deleting_leaves_nothing_behind(self, client, db, make_worker, auth_cookie):
        hr = await make_worker(role="hr")
        person = await make_worker(role="worker")
        await upload(client, person.id, auth_cookie(hr))

        res = await client.delete(
            f"/api/v1/admin/workers/{person.id}/photo", headers=auth_cookie(hr)
        )

        assert res.status_code == 200
        gone = await client.get(f"/api/v1/workers/{person.id}/photo", headers=auth_cookie(hr))
        assert gone.status_code == 404

    async def test_deleting_a_photograph_that_is_not_there_says_so(
        self, client, make_worker, auth_cookie
    ):
        hr = await make_worker(role="hr")
        person = await make_worker(role="worker")

        res = await client.delete(
            f"/api/v1/admin/workers/{person.id}/photo", headers=auth_cookie(hr)
        )

        assert res.status_code == 404

    async def test_a_photograph_after_a_deletion_is_newer_than_the_face_at_the_door(
        self, client, db, make_worker, auth_cookie
    ):
        """«ХК-1», amendment F: the Hik sync sends a face when the version climbs.

        Deleting removes the row, so a version counted from the row alone would
        start again at 1 -- read as «already sent» against the door's v2.
        """
        hr = await make_worker(role="hr")
        person = await make_worker(role="worker")
        await upload(client, person.id, auth_cookie(hr))
        await upload(client, person.id, auth_cookie(hr), a_photograph("blue"))
        db.add(
            HikPerson(
                worker_id=person.id,
                hik_code=hik_codes.code_for(person.id),
                status="active",
                face_version=2,
            )
        )
        await db.commit()
        gone = await client.delete(
            f"/api/v1/admin/workers/{person.id}/photo", headers=auth_cookie(hr)
        )
        assert gone.status_code == 200

        again = await upload(client, person.id, auth_cookie(hr), a_photograph("green"))

        assert again.json()["data"]["version"] == 3


class TestTheRostersCarryTheVersionAndNothingElse:
    """Which is the whole reason `worker_photos` is a table of its own."""

    async def test_the_management_roster_ships_photo_version(
        self, client, make_worker, auth_cookie
    ):
        hr = await make_worker(role="hr")
        with_photo = await make_worker(role="worker", full_name="Зі Фото")
        await make_worker(role="worker", full_name="Без Фото")
        await upload(client, with_photo.id, auth_cookie(hr))

        rows = (await client.get("/api/v1/admin/leaderboard", headers=auth_cookie(hr))).json()[
            "data"
        ]
        by_name = {row["full_name"]: row for row in rows}

        assert by_name["Зі Фото"]["photo_version"] == 1
        # None, not 0: the avatar draws initials for «no photograph», and a
        # number here would send it looking for an image that is not there.
        assert by_name["Без Фото"]["photo_version"] is None
        # The bytes stay in their own table. A roster refetched every two
        # minutes on every screen must not carry them.
        assert "full" not in by_name["Зі Фото"]
        assert "thumb" not in by_name["Зі Фото"]

    async def test_the_foreman_roster_ships_it_too(self, client, make_worker, auth_cookie):
        hr = await make_worker(role="hr")
        foreman = await make_worker(role="sub_admin")
        person = await make_worker(role="worker", full_name="Зі Фото")
        await upload(client, person.id, auth_cookie(hr))

        rows = (await client.get("/api/v1/foreman/workers", headers=auth_cookie(foreman))).json()
        row = next(r for r in rows if r["full_name"] == "Зі Фото")

        assert row["photo_version"] == 1


class TestTheWholeRegistrationPath:
    """HR adds a person WITH a photograph, then goes looking for them.

    The owner's complaint, 27.08.2026 — the photograph is chosen, «Додати» is
    pressed, and the person appears in the list with initials where their face
    should be. The client sends two requests, because the photograph has no
    card to hang on until the first one answers, so this walks the same two
    steps and then reads the roster the HR calendar is actually drawn from.
    """

    async def test_a_person_added_with_a_photograph_shows_one_in_the_roster(
        self, client, make_worker, auth_cookie
    ):
        hr = await make_worker(role="hr")

        created = await client.post(
            "/api/v1/admin/workers",
            headers=auth_cookie(hr),
            json={"full_name": "Новенька Оксана", "specialization": "solderer"},
        )
        assert created.status_code == 201, created.text
        new_id = created.json()["worker"]["id"]

        stored = await upload(client, new_id, auth_cookie(hr))
        assert stored.status_code == 200, stored.text

        roster = await client.get("/api/v1/admin/leaderboard", headers=auth_cookie(hr))
        assert roster.status_code == 200, roster.text
        row = next((w for w in roster.json()["data"] if w["id"] == new_id), None)
        assert row is not None, "the person HR just added is missing from the roster"
        assert row["photo_version"] is not None, (
            "the photograph was accepted but the roster the HR calendar reads "
            "does not carry its version, so every screen draws initials"
        )


def a_person(
    *,
    canvas: tuple[int, int] = (400, 600),
    head: tuple[int, int, int, int] = (180, 60, 220, 110),
    neck: tuple[int, int, int, int] = (194, 110, 206, 126),
    body: tuple[int, int, int, int] = (130, 126, 270, 600),
) -> Image.Image:
    """A cut-out shaped like somebody standing: head, neck, shoulders.

    Rectangles rather than an actual person, and deliberately so — the crop
    reads three landmarks off the alpha channel (the crown, the neck, the step
    at the shoulders) and rectangles put all three at coordinates the test can
    state exactly. A photograph of a real face would be testing the model.
    """
    image = Image.new("RGBA", canvas, (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    for box in (body, neck, head):
        draw.rectangle(box, fill=(90, 90, 90, 255))
    return image


class TestWhereTheCropLands:
    """The complaint behind all of this: «фото не по центру лица» (owner, 27.08).

    A centred square crop centres the frame. Nobody stands in the middle of the
    frame, so the result was heads clipped at the top and chins floating over
    an inch of white. These pin the geometry that replaced it.
    """

    def test_the_face_sits_a_little_above_the_middle_of_the_frame(self):
        box = photo_service._face_crop_box(a_person())

        assert box is not None, "a clear silhouette must produce a crop"
        # The head is 180..220 x 60..110, so the eye line is at y=85, x=200.
        face_y_in_crop = (85 - box.y) / box.size
        face_x_in_crop = (200 - box.x) / box.size
        assert abs(face_y_in_crop - photo_service.FACE_Y_RATIO) < 0.06, (
            f"the face landed at {face_y_in_crop:.0%} of the frame's height, "
            f"not the {photo_service.FACE_Y_RATIO:.0%} a portrait wants"
        )
        assert abs(face_x_in_crop - 0.5) < 0.05, "the face must be centred horizontally"

    def test_the_head_fills_about_a_third_of_the_frame(self):
        box = photo_service._face_crop_box(a_person())

        assert box is not None
        head_share = 50 / box.size  # the head rectangle is 50px tall
        assert 0.25 < head_share < 0.40, (
            f"the head takes {head_share:.0%} of the crop — outside what reads "
            "as a portrait at 96px in an attendance row"
        )

    def test_somebody_standing_off_to_one_side_is_still_centred(self):
        """The whole point. A centred crop would have put this face at the edge.

        A wide frame, because that is where the two answers differ most: the
        centre square of an 800×600 photograph is the middle 600 pixels, and
        somebody standing a third of the way in falls almost outside it.
        """
        off_to_the_left = a_person(
            canvas=(800, 600),
            head=(120, 60, 180, 110),
            neck=(144, 110, 156, 126),
            body=(70, 126, 230, 600),
        )
        box = photo_service._face_crop_box(off_to_the_left)

        assert box is not None
        face_x_in_crop = (150 - box.x) / box.size
        assert abs(face_x_in_crop - 0.5) < 0.06, (
            f"the face is at {face_x_in_crop:.0%} across the crop"
        )

        centred = photo_service.centre_box(800, 600)
        assert (150 - centred.x) / centred.size < 0.12, (
            "the premise of this test: the old centred square really did put "
            "this face against its edge — if it no longer does, the example "
            "stopped exercising the bug"
        )

    def test_the_crop_never_leaves_the_picture(self):
        """A head near the top wants air above it that was never photographed."""
        at_the_top = a_person(
            head=(180, 0, 220, 40),
            neck=(194, 40, 206, 50),
            body=(130, 50, 270, 600),
        )
        box = photo_service._face_crop_box(at_the_top)

        assert box is not None
        assert box.x >= 0 and box.y >= 0
        assert box.x + box.size <= 400 and box.y + box.size <= 600
        # Slid down, not shrunk: a smaller crop would draw this person's face
        # larger than everyone else's in the same roster.
        assert box.y == 0

    def test_an_empty_mask_asks_for_the_centre_instead(self):
        nobody = Image.new("RGBA", (400, 600), (0, 0, 0, 0))

        assert photo_service._face_crop_box(nobody) is None, (
            "a mask with nothing in it must fall through to the centre crop, "
            "not invent a face position"
        )

    def test_a_figure_in_the_distance_asks_for_the_centre_instead(self):
        tiny = a_person(
            head=(198, 300, 202, 306),
            neck=(199, 306, 201, 308),
            body=(194, 308, 206, 330),
        )

        assert photo_service._face_crop_box(tiny) is None, (
            "a person filling a twentieth of the frame is a photograph of a "
            "room; guessing at a face there would crop to noise"
        )


class TestTheSourceFrameIsKept:
    """Re-cropping needs the pixels outside the square that was kept."""

    async def test_an_upload_stores_the_frame_and_the_window_taken_from_it(
        self, client, db, make_worker, auth_cookie
    ):
        hr = await make_worker(role="hr")
        target = await make_worker(role="worker")

        response = await upload(client, target.id, auth_cookie(hr))
        assert response.status_code == 200, response.text

        row = (
            await db.execute(select(WorkerPhoto).where(WorkerPhoto.worker_id == target.id))
        ).scalar_one()
        assert row.original is not None, "without the source frame nothing can be re-cropped"
        assert row.crop_size is not None and row.crop_size > 0
        # The stored frame must actually decode — a blob that does not would
        # only be discovered when somebody tried to re-crop, weeks later.
        Image.open(io.BytesIO(row.original)).load()

    async def test_the_answer_says_where_the_crop_landed(self, client, make_worker, auth_cookie):
        hr = await make_worker(role="hr")
        target = await make_worker(role="worker")

        crop = (await upload(client, target.id, auth_cookie(hr))).json()["data"]["crop"]

        assert set(crop) == {"x", "y", "size"}, (
            "the browser shows this square back and asks «Кадр правильний?» — "
            "it cannot do that without the coordinates"
        )


class TestChangingTheCropByHand:
    async def test_hr_moves_the_window_and_the_version_moves_with_it(
        self, client, make_worker, auth_cookie
    ):
        hr = await make_worker(role="hr")
        target = await make_worker(role="worker")
        before = (await upload(client, target.id, auth_cookie(hr))).json()["data"]["version"]

        response = await client.patch(
            f"/api/v1/admin/workers/{target.id}/photo/crop",
            headers=auth_cookie(hr),
            json={"x": 4, "y": 2, "size": 30},
        )

        assert response.status_code == 200, response.text
        data = response.json()["data"]
        assert data["crop"] == {"x": 4, "y": 2, "size": 30}
        assert data["version"] == before + 1, (
            "the image is served with a month-long cache keyed on the version; "
            "a re-crop that does not bump it stays invisible until it expires"
        )

    async def test_a_window_hanging_off_the_edge_is_slid_back_in(
        self, client, make_worker, auth_cookie
    ):
        """The browser computes these from a preview it scaled itself."""
        hr = await make_worker(role="hr")
        target = await make_worker(role="worker")
        await upload(client, target.id, auth_cookie(hr), a_photograph(size=(64, 48)))

        response = await client.patch(
            f"/api/v1/admin/workers/{target.id}/photo/crop",
            headers=auth_cookie(hr),
            json={"x": 60, "y": 40, "size": 40},
        )

        assert response.status_code == 200, response.text
        crop = response.json()["data"]["crop"]
        assert crop["size"] == 40, "the window must keep the size that was asked for"
        assert crop["x"] + crop["size"] <= 64 and crop["y"] + crop["size"] <= 48

    async def test_re_cropping_reads_the_source_and_not_the_stored_square(
        self, client, db, make_worker, auth_cookie
    ):
        """Cropping a crop compounds the loss; the second pass must not do it."""
        hr = await make_worker(role="hr")
        target = await make_worker(role="worker")
        await upload(client, target.id, auth_cookie(hr), a_photograph(size=(300, 300)))

        row = (
            await db.execute(select(WorkerPhoto).where(WorkerPhoto.worker_id == target.id))
        ).scalar_one()
        source_before = row.original

        await client.patch(
            f"/api/v1/admin/workers/{target.id}/photo/crop",
            headers=auth_cookie(hr),
            json={"x": 10, "y": 10, "size": 100},
        )
        await db.refresh(row)

        assert row.original == source_before, (
            "the source frame must survive a re-crop untouched, or the next "
            "one works from a picture already cut down once"
        )

    async def test_a_photograph_from_before_the_source_was_kept_says_so(
        self, client, db, make_worker, auth_cookie
    ):
        hr = await make_worker(role="hr")
        target = await make_worker(role="worker")
        await upload(client, target.id, auth_cookie(hr))
        row = (
            await db.execute(select(WorkerPhoto).where(WorkerPhoto.worker_id == target.id))
        ).scalar_one()
        row.original = None
        await db.flush()

        response = await client.patch(
            f"/api/v1/admin/workers/{target.id}/photo/crop",
            headers=auth_cookie(hr),
            json={"x": 0, "y": 0, "size": 20},
        )

        assert response.status_code == 422, response.text
        assert "завантажте фото ще раз" in response.json()["detail"], (
            "the message must name the repair, not the missing column"
        )

    async def test_a_window_drawn_on_an_older_photograph_is_refused(
        self, client, db, make_worker, auth_cookie
    ):
        """«Ж-16d»: of two crops drawn on one photograph the second is told, not lost."""
        hr = await make_worker(role="hr")
        target = await make_worker(role="worker")
        cookie, target_id = auth_cookie(hr), target.id
        drawn_on = (await upload(client, target_id, cookie)).json()["data"]["version"]
        crop = f"/api/v1/admin/workers/{target_id}/photo/crop"
        lines = select(AdminActionLog.id).where(
            AdminActionLog.subject_worker_id == target_id,
            AdminActionLog.description.startswith("Змінено кадрування"),
        )
        stored = select(WorkerPhoto.crop_x, WorkerPhoto.crop_size, WorkerPhoto.version).where(
            WorkerPhoto.worker_id == target_id
        )

        first = await client.patch(
            crop, headers=cookie, json={"x": 4, "y": 2, "size": 30, "version": drawn_on}
        )
        second = await client.patch(
            crop, headers=cookie, json={"x": 0, "y": 0, "size": 20, "version": drawn_on}
        )

        assert first.status_code == 200, first.text
        assert first.json()["data"]["version"] == drawn_on + 1
        assert second.status_code == 409, second.text
        assert second.json()["detail"] == photo_service.PHOTO_CHANGED
        assert second.json()["code"] == "photo_changed"
        assert (await db.execute(stored)).one() == (4, 30, drawn_on + 1)
        assert len((await db.execute(lines)).all()) == 1

    async def test_a_page_that_names_no_version_crops_as_before(
        self, client, make_worker, auth_cookie
    ):
        """A page loaded before the field was sent."""
        hr = await make_worker(role="hr")
        target = await make_worker(role="worker")
        cookie, target_id = auth_cookie(hr), target.id
        drawn_on = (await upload(client, target_id, cookie)).json()["data"]["version"]

        for step, x in enumerate((4, 5), start=1):
            res = await client.patch(
                f"/api/v1/admin/workers/{target_id}/photo/crop",
                headers=cookie,
                json={"x": x, "y": 2, "size": 30},
            )
            assert res.status_code == 200, res.text
            assert res.json()["data"]["version"] == drawn_on + step

    async def test_a_foreman_cannot_recrop_the_directors_portrait(
        self, client, make_worker, auth_cookie
    ):
        director = await make_worker(role="super_admin")
        foreman = await make_worker(role="sub_admin")
        await upload(client, director.id, auth_cookie(director))

        response = await client.patch(
            f"/api/v1/admin/workers/{director.id}/photo/crop",
            headers=auth_cookie(foreman),
            json={"x": 0, "y": 0, "size": 20},
        )

        assert response.status_code == 403, response.text


class TestReadingTheSourceFrame:
    async def test_hr_gets_the_frame_and_the_current_window(self, client, make_worker, auth_cookie):
        hr = await make_worker(role="hr")
        target = await make_worker(role="worker")
        await upload(client, target.id, auth_cookie(hr))

        response = await client.get(
            f"/api/v1/admin/workers/{target.id}/photo/source", headers=auth_cookie(hr)
        )

        assert response.status_code == 200, response.text
        assert response.headers["content-type"] == "image/jpeg"
        x, y, size = (int(part) for part in response.headers["x-photo-crop"].split(","))
        assert size > 0 and x >= 0 and y >= 0
        # Never cached: it is only ever fetched to be drawn on, and a stale
        # copy would be drawn on with coordinates for a different picture.
        assert "no-store" in response.headers["cache-control"]

    async def test_a_worker_cannot_read_anybodys_source_frame(
        self, client, make_worker, auth_cookie
    ):
        hr = await make_worker(role="hr")
        target = await make_worker(role="worker")
        await upload(client, target.id, auth_cookie(hr))

        response = await client.get(
            f"/api/v1/admin/workers/{target.id}/photo/source", headers=auth_cookie(target)
        )

        assert response.status_code == 403, response.text

    async def test_a_foreman_cannot_read_the_directors_source_frame(
        self, client, make_worker, auth_cookie
    ):
        """The same ladder the re-crop above is held to.

        This route was guarded by `register_workers` and nothing else — the
        caller was bound and never used — so it was the one photo entry point
        that skipped `_load_target`. The uncropped frame is more of somebody's
        card than the square the plant sees, not less.
        """
        director = await make_worker(role="super_admin")
        foreman = await make_worker(role="sub_admin")
        await upload(client, director.id, auth_cookie(director))

        response = await client.get(
            f"/api/v1/admin/workers/{director.id}/photo/source", headers=auth_cookie(foreman)
        )

        assert response.status_code == 403, response.text
