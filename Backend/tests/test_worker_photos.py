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
import time

import pytest
from PIL import Image
from sqlalchemy import select

from api.routers.admin import MAX_PHOTO_BYTES
from database.models import AdminActionLog, WorkerPhoto
from services import photo_service

pytestmark = pytest.mark.db


def a_photograph(colour: str = "red", size: tuple[int, int] = (64, 48)) -> bytes:
    """A real image file, small enough to be free to make."""
    buffer = io.BytesIO()
    Image.new("RGB", size, colour).save(buffer, format="PNG")
    return buffer.getvalue()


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
        assert res.json()["data"] == {"version": 1, "bg_removed": True}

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
        assert res.json()["data"] == {"version": 1, "bg_removed": False}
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

    async def test_a_photograph_over_the_limit_is_refused_before_it_is_decoded(
        self, client, make_worker, auth_cookie
    ):
        hr = await make_worker(role="hr")
        person = await make_worker(role="worker")

        oversized = b"\x89PNG\r\n\x1a\n" + b"\x00" * (MAX_PHOTO_BYTES + 1)
        res = await upload(client, person.id, auth_cookie(hr), oversized)

        assert res.status_code == 413
        assert "10 МБ" in res.json()["detail"]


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
