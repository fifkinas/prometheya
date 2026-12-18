"""
The instructions knowledge base («З-11», was «И-4»): who reads, who writes, and
what a file is.

Reading is for anybody signed in and for a station tablet on the factory LAN;
writing is MANAGE_SYSTEM's and journalled. A file is judged by its bytes, never
by the name or the type the browser sent, and an upload past 50 MiB is refused
before a byte of it is decoded.
"""

import hashlib
import io
import shutil
import subprocess
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import event, func, select
from sqlalchemy import text as sa_text
from sqlalchemy.exc import IntegrityError

import api.routers.instructions as instructions_router
import services.instruction_service as instructions
from core.netpolicy import STATION_STALE_COOKIE_DETAIL, WORKERS_LAN_ONLY_DETAIL
from core.schemas import post_label
from core.security import create_kiosk_token
from database.config import engine
from database.models import AdminActionLog, BatteryConfig, Instruction, InstructionMedia
from main import CONSTRAINT_MESSAGES
from services import backup_job, catalog_media_service, director_batteries

pytestmark = pytest.mark.db

API = "/api/v1/instructions"
WAN = {"X-Forwarded-For": "203.0.113.7"}
KIOSK_PASSWORD = "correct-horse-battery"
NO_RIGHT = "Відмова в доступі. Потрібне право: manage_system"
NOT_SIGNED_IN = "Потрібна авторизація"


def _png(side: int = 64) -> bytes:
    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", (side, side), (40, 90, 160)).save(buffer, format="PNG")
    return buffer.getvalue()


def _video(codec: str, container: str = "mp4") -> bytes:
    """One second of ffmpeg's test pattern in `container`, or a skip where ffmpeg is absent."""
    if shutil.which("ffmpeg") is None:
        pytest.skip("ffmpeg is not installed here; the backend image carries it")
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / f"clip.{container}"
        mp4_only = ["-movflags", "+faststart"] if container == "mp4" else []
        result = subprocess.run(  # noqa: S603 — fixed argv
            [  # noqa: S607 — ffmpeg from PATH
                "ffmpeg",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                "testsrc=duration=1:size=128x96:rate=10",
                "-pix_fmt",
                "yuv420p",
                "-c:v",
                codec,
                *mp4_only,
                str(out),
            ],
            capture_output=True,
            check=False,
        )
        if result.returncode != 0:
            pytest.skip(f"this ffmpeg cannot encode {codec}: {result.stderr[-200:]!r}")
        return out.read_bytes()


@pytest_asyncio.fixture
async def manager(make_worker):
    return await make_worker("super_admin")


@pytest_asyncio.fixture
async def as_manager(manager, auth_cookie) -> dict:
    return auth_cookie(manager)


@pytest_asyncio.fixture
async def as_worker(make_worker, auth_cookie) -> dict:
    return auth_cookie(await make_worker("worker"))


@pytest.fixture
def kiosk(monkeypatch) -> dict:
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", KIOSK_PASSWORD)
    return {"Cookie": f"kiosk_token={create_kiosk_token()}"}


async def _create(client, headers: dict, **fields) -> dict:
    payload = {"title": "Пайка перемичок", "kind": "process", "spec_code": "solderer", **fields}
    response = await client.post(API, json=payload, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()["data"]


async def _upload(client, headers: dict, instruction_id: int, raw: bytes, name="bench.png"):
    return await client.post(
        f"{API}/{instruction_id}/media",
        files={"file": (name, raw, "application/octet-stream")},
        headers=headers,
    )


async def _journal(db, admin_name: str) -> list[str]:
    rows = await db.execute(
        select(AdminActionLog.description)
        .where(
            AdminActionLog.action_type == instructions.JOURNAL_ACTION,
            AdminActionLog.admin_name == admin_name,
        )
        .order_by(AdminActionLog.id)
    )
    return list(rows.scalars())


def _ids(response) -> list[int]:
    assert response.status_code == 200, response.text
    return [row["id"] for row in response.json()["data"]]


# --- filing ---------------------------------------------------------------


async def test_an_instruction_filed_under_nothing_is_refused_with_the_plans_sentence(
    client, db, as_manager
):
    response = await client.post(
        API, json={"title": "Нікому", "kind": "process"}, headers=as_manager
    )

    assert response.status_code == 422
    assert response.json()["detail"] == (
        "Інструкція має належати посаді або виробу - інакше її ніхто не знайде."
    )
    count = await db.scalar(select(func.count()).where(Instruction.title == "Нікому"))
    assert count == 0


async def test_a_blank_title_is_refused(client, as_manager):
    response = await client.post(
        API, json={"title": "   ", "kind": "safety", "spec_code": "solderer"}, headers=as_manager
    )

    assert response.status_code == 422
    assert response.json()["detail"] == "Назва інструкції порожня. Напишіть, про що вона."


async def test_the_schema_refuses_what_the_service_refuses_and_says_it_in_the_plans_words(db):
    """The CHECKs stand under the service for any writer that is not it."""
    with pytest.raises(IntegrityError, match="ck_instructions_scope"):
        async with db.begin_nested():
            db.add(Instruction(title="Нікому", kind="process"))
            await db.flush()
    with pytest.raises(IntegrityError, match="ck_instructions_title_not_blank"):
        async with db.begin_nested():
            db.add(Instruction(title=" ", kind="process", spec_code="solderer"))
            await db.flush()

    assert CONSTRAINT_MESSAGES["ck_instructions_scope"] == instructions.SCOPE_MISSING
    assert CONSTRAINT_MESSAGES["ck_instructions_title_not_blank"] == instructions.TITLE_BLANK
    assert CONSTRAINT_MESSAGES["ck_instructions_kind"] == instructions.KIND_UNKNOWN
    assert CONSTRAINT_MESSAGES["ck_instruction_media_kind"] == instructions.MEDIA_UNSUPPORTED
    assert CONSTRAINT_MESSAGES["ck_instruction_media_bytes"] == instructions.MEDIA_TOO_LARGE


async def test_the_only_card_an_instruction_is_filed_under_cannot_be_deleted_from_under_it(
    client, db, as_manager
):
    """SET NULL on the key, then the scope CHECK: the delete is refused, not orphaning."""
    battery = BatteryConfig(name="PRO-ІНСТРУКЦІЯ", norm=1)
    db.add(battery)
    await db.flush()
    await _create(client, as_manager, spec_code=None, battery_id=battery.id)

    with pytest.raises(IntegrityError, match="ck_instructions_scope"):
        async with db.begin_nested():
            await db.execute(
                sa_text("DELETE FROM battery_configs WHERE id = :id"), {"id": battery.id}
            )


async def test_a_list_and_a_page_name_the_post_and_the_article(client, db, as_manager, as_worker):
    """A worker's phone has no other route to a card's name, so the instruction carries both.

    Without them «За виробом» could only say «Виріб №12» (wave 3 review).
    """
    battery = BatteryConfig(name="PRO-ІНСТРУКЦІЯ-3", norm=1)
    db.add(battery)
    await db.flush()
    created = await _create(client, as_manager, battery_id=battery.id, is_published=True)

    listed = (await client.get(API, headers=as_worker)).json()["data"]
    page = (await client.get(f"{API}/{created['id']}", headers=as_worker)).json()["data"]

    [row] = [item for item in listed if item["id"] == created["id"]]
    for shown in (row, page):
        assert shown["spec_label"] == post_label("solderer")
        assert shown["battery_name"] == "PRO-ІНСТРУКЦІЯ-3"


async def test_the_card_screen_names_that_instruction_and_the_way_out(
    client, db, as_manager, make_worker
):
    """The card delete asks first, so the director reads which instruction and
    what to do, not the editor's «належати посаді або виробу» sentence."""
    battery = BatteryConfig(name="PRO-ІНСТРУКЦІЯ-2", norm=1)
    db.add(battery)
    await db.flush()
    await _create(
        client, as_manager, title="Як паяти балансир", spec_code=None, battery_id=battery.id
    )
    director = await make_worker("super_admin")

    with pytest.raises(HTTPException) as refused:
        await director_batteries.delete_battery_config(db, battery.id, director)

    assert refused.value.status_code == 409
    assert "«Як паяти балансир»" in refused.value.detail
    assert "розділі «Інструкції»" in refused.value.detail
    assert await db.get(BatteryConfig, battery.id) is not None


# --- who reads ------------------------------------------------------------


async def test_a_station_tablet_on_the_lan_reads_published_instructions_and_writes_nothing(
    client, db, as_manager, kiosk
):
    shown = await _create(client, as_manager, title="Опубліковано", is_published=True)
    draft = await _create(client, as_manager, title="Чернетка")

    listed = _ids(await client.get(API, params={"spec_code": "solderer"}, headers=kiosk))
    assert shown["id"] in listed
    assert draft["id"] not in listed
    one = await client.get(f"{API}/{shown['id']}", headers=kiosk)
    assert one.status_code == 200

    for method, url, body in [
        ("POST", API, {"title": "Т", "kind": "process", "spec_code": "solderer"}),
        ("PUT", f"{API}/{shown['id']}", {"title": "Змінено"}),
        ("PUT", f"{API}/order", {"ordered_ids": [draft["id"], shown["id"]]}),
        ("DELETE", f"{API}/{shown['id']}", None),
    ]:
        response = await client.request(method, url, json=body, headers=kiosk)
        assert response.status_code == 401, (method, url, response.text)
        assert response.json()["detail"] == NOT_SIGNED_IN
    upload = await _upload(client, kiosk, shown["id"], _png())
    assert upload.status_code == 401

    row = await db.get(Instruction, shown["id"])
    await db.refresh(row)
    assert row.title == "Опубліковано"


async def test_a_station_tablet_off_the_lan_is_refused(client, as_manager, kiosk):
    shown = await _create(client, as_manager, is_published=True)

    for url in (API, f"{API}/{shown['id']}"):
        response = await client.get(url, headers={**kiosk, **WAN})
        assert response.status_code == 403
        assert response.json()["detail"] == WORKERS_LAN_ONLY_DETAIL


async def test_a_tablet_cookie_from_before_a_password_change_is_told_to_ask_for_the_new_one(
    client, monkeypatch
):
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", KIOSK_PASSWORD)
    minted_before = create_kiosk_token()
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", "нове-слово-цеху")

    response = await client.get(API, headers={"Cookie": f"kiosk_token={minted_before}"})

    assert response.status_code == 401
    assert response.json()["detail"] == STATION_STALE_COOKIE_DETAIL


async def test_nobody_signed_in_and_no_tablet_is_refused_once_a_kiosk_password_is_set(
    client, monkeypatch
):
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", KIOSK_PASSWORD)

    response = await client.get(API)

    assert response.status_code == 401
    assert response.json()["detail"] == NOT_SIGNED_IN


async def test_a_worker_reads_and_cannot_write(client, as_manager, as_worker):
    shown = await _create(client, as_manager, is_published=True)
    upload = await _upload(client, as_manager, shown["id"], _png())
    media_id = upload.json()["data"]["id"]

    assert shown["id"] in _ids(await client.get(API, headers=as_worker))

    for method, url, body in [
        ("POST", API, {"title": "Т", "kind": "process", "spec_code": "solderer"}),
        ("PUT", f"{API}/{shown['id']}", {"title": "Змінено"}),
        ("PUT", f"{API}/order", {"ordered_ids": [shown["id"]]}),
        ("DELETE", f"{API}/{shown['id']}", None),
        ("DELETE", f"{API}/media/{media_id}", None),
    ]:
        response = await client.request(method, url, json=body, headers=as_worker)
        assert response.status_code == 403, (method, url, response.text)
        assert response.json()["detail"] == NO_RIGHT
    upload = await _upload(client, as_worker, shown["id"], _png())
    assert upload.status_code == 403
    assert upload.json()["detail"] == NO_RIGHT


async def test_a_draft_is_hidden_from_a_worker_and_shown_to_its_editors(
    client, db, manager, as_manager, as_worker
):
    draft = await _create(client, as_manager, title="Ще не готово", body_md="# Кроки")
    media_id = (await _upload(client, as_manager, draft["id"], _png())).json()["data"]["id"]

    assert draft["id"] not in _ids(await client.get(API, headers=as_worker))
    hidden = await client.get(f"{API}/{draft['id']}", headers=as_worker)
    assert hidden.status_code == 404
    assert hidden.json()["detail"] == instructions.INSTRUCTION_MISSING
    assert (await client.get(f"{API}/media/{media_id}", headers=as_worker)).status_code == 404

    seen = await client.get(f"{API}/{draft['id']}", headers=as_manager)
    assert seen.status_code == 200
    assert seen.json()["data"]["body_md"] == "# Кроки"
    assert draft["id"] in _ids(await client.get(API, headers=as_manager))

    published = await client.put(
        f"{API}/{draft['id']}", json={"is_published": True}, headers=as_manager
    )
    assert published.status_code == 200
    assert draft["id"] in _ids(await client.get(API, headers=as_worker))
    lines = await _journal(db, manager.full_name)
    assert lines[-1] == "Опубліковано інструкцію «Ще не готово»"


async def test_the_list_filters_by_post_by_article_and_by_kind(client, db, as_manager):
    battery = BatteryConfig(name="PRO-ФІЛЬТР", norm=1)
    db.add(battery)
    await db.flush()
    by_post = await _create(client, as_manager, is_published=True)
    by_card = await _create(
        client, as_manager, spec_code=None, battery_id=battery.id, kind="safety", is_published=True
    )
    both = await _create(
        client, as_manager, battery_id=battery.id, kind="quality", is_published=True
    )

    on_post = _ids(await client.get(API, params={"spec_code": "solderer"}, headers=as_manager))
    assert {by_post["id"], both["id"]} <= set(on_post)
    assert by_card["id"] not in on_post
    on_card = _ids(await client.get(API, params={"battery_id": battery.id}, headers=as_manager))
    assert on_card == [by_card["id"], both["id"]]
    safety = await client.get(
        API, params={"battery_id": battery.id, "kind": "safety"}, headers=as_manager
    )
    assert _ids(safety) == [by_card["id"]]
    assert "body_md" not in safety.json()["data"][0]

    bogus = await client.get(API, params={"kind": "other"}, headers=as_manager)
    assert bogus.status_code == 422
    assert bogus.json()["detail"] == instructions.KIND_UNKNOWN


# --- order ----------------------------------------------------------------


async def test_reordering_is_one_statement(client, db, manager, as_manager):
    first = await _create(client, as_manager, title="Перша", is_published=True)
    second = await _create(client, as_manager, title="Друга", is_published=True)
    third = await _create(client, as_manager, title="Третя", is_published=True)
    wanted = [third["id"], first["id"], second["id"]]

    statements: list[str] = []

    def record(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    event.listen(engine.sync_engine, "before_cursor_execute", record)
    try:
        response = await client.put(
            f"{API}/order", json={"ordered_ids": wanted}, headers=as_manager
        )
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", record)

    assert response.status_code == 200, response.text
    assert statements, "the listener saw nothing — it is not watching the test's connection"
    moves = [s for s in statements if s.lstrip().upper().startswith("UPDATE INSTRUCTIONS")]
    assert len(moves) == 1, moves
    assert "VALUES" in moves[0].upper()

    listed = _ids(await client.get(API, params={"spec_code": "solderer"}, headers=as_manager))
    assert [i for i in listed if i in wanted] == wanted
    assert (await _journal(db, manager.full_name))[-1] == "Змінено порядок інструкцій (3)"


async def test_a_stale_order_is_refused_and_nothing_moves(client, db, as_manager):
    only = await _create(client, as_manager)
    before = (await db.get(Instruction, only["id"])).display_order

    response = await client.put(
        f"{API}/order", json={"ordered_ids": [999999999, only["id"]]}, headers=as_manager
    )

    assert response.status_code == 422
    assert response.json()["detail"] == instructions.ORDER_STALE
    row = await db.get(Instruction, only["id"])
    await db.refresh(row)
    assert row.display_order == before


# --- files ----------------------------------------------------------------


async def test_an_oversized_upload_is_refused_before_anything_decodes_it(
    client, db, manager, as_manager, monkeypatch
):
    target = await _create(client, as_manager)
    decoded: list[int] = []

    def decoder(raw: bytes):
        decoded.append(len(raw))
        raise instructions.ValidationError(instructions.MEDIA_UNSUPPORTED)

    monkeypatch.setattr(instructions, "prepare_media", decoder)

    too_big = await _upload(
        client, as_manager, target["id"], b"\0" * (instructions.MAX_MEDIA_BYTES + 1), "big.mp4"
    )
    assert too_big.status_code == 413
    assert too_big.json()["detail"] == "Файл більший за 50 МБ. Стисніть відео або заріжте зайве."
    assert decoded == []

    # Exactly 50 MiB is not «too large»: it gets as far as the decoder.
    at_limit = await _upload(
        client, as_manager, target["id"], b"\0" * instructions.MAX_MEDIA_BYTES, "edge.mp4"
    )
    assert at_limit.status_code == 422
    assert decoded == [instructions.MAX_MEDIA_BYTES]

    stored = await db.scalar(
        select(func.count()).where(InstructionMedia.instruction_id == target["id"])
    )
    assert stored == 0
    assert not [line for line in await _journal(db, manager.full_name) if line.startswith("Додано")]


async def test_a_file_is_judged_by_its_bytes_not_its_name(client, as_manager):
    target = await _create(client, as_manager)

    response = await _upload(client, as_manager, target["id"], b"%PDF-1.7\n...", "clip.mp4")

    assert response.status_code == 422
    assert response.json()["detail"] == (
        "Такий тип вкладення не підтримується: фото, відео або 3D-модель."
    )


async def test_a_photo_is_served_with_its_digest_as_etag_and_304_when_unchanged(
    client, as_manager, as_worker
):
    target = await _create(client, as_manager, is_published=True)
    upload = await _upload(client, as_manager, target["id"], _png())
    assert upload.status_code == 200, upload.text
    media = upload.json()["data"]
    assert media["kind"] == "photo"
    assert media["content_type"] == "image/webp"
    assert media["has_thumb"] is True

    url = f"{API}/media/{media['id']}"
    first = await client.get(url, headers=as_worker)
    assert first.status_code == 200
    assert first.headers["etag"] == f'"{media["sha256"]}"'
    assert first.headers["cache-control"] == "private, no-cache"
    assert hashlib.sha256(first.content).hexdigest() == media["sha256"]

    again = await client.get(url, headers={**as_worker, "If-None-Match": first.headers["etag"]})
    assert again.status_code == 304
    assert again.content == b""
    assert again.headers["etag"] == first.headers["etag"]

    thumb = await client.get(f"{url}/thumb", headers=as_worker)
    assert thumb.status_code == 200
    assert thumb.headers["content-type"] == "image/webp"
    cached = await client.get(
        f"{url}/thumb", headers={**as_worker, "If-None-Match": thumb.headers["etag"]}
    )
    assert cached.status_code == 304


async def test_every_write_leaves_a_line_in_the_journal(client, db, manager, as_manager):
    created = await _create(client, as_manager, title="Перевірка паяльника")
    renamed = await client.put(
        f"{API}/{created['id']}",
        json={"title": "Перевірка жала", "is_published": True},
        headers=as_manager,
    )
    assert renamed.status_code == 200
    unchanged = await client.put(
        f"{API}/{created['id']}", json={"title": "Перевірка жала"}, headers=as_manager
    )
    assert unchanged.status_code == 200
    media_id = (await _upload(client, as_manager, created["id"], _png())).json()["data"]["id"]
    assert (await client.delete(f"{API}/media/{media_id}", headers=as_manager)).status_code == 200
    await _upload(client, as_manager, created["id"], _png())
    assert (await client.delete(f"{API}/{created['id']}", headers=as_manager)).status_code == 200

    lines = await _journal(db, manager.full_name)
    assert lines[0] == "Створено інструкцію «Перевірка паяльника»"
    assert lines[1] == "Змінено інструкцію «Перевірка жала» і опубліковано"
    # The PUT that changed nothing wrote nothing.
    assert lines[2].startswith("Додано фото «bench.png» до інструкції «Перевірка жала» (")
    assert lines[3] == "Видалено фото «bench.png» з інструкції «Перевірка жала»"
    assert lines[4].startswith("Додано фото")
    assert lines[5] == "Видалено інструкцію «Перевірка жала» разом із вкладеннями: 1"
    assert len(lines) == 6
    assert await db.scalar(select(func.count()).where(InstructionMedia.id == media_id)) == 0


async def test_a_video_is_accepted_by_decoding_it_and_served_in_byte_ranges(
    client, as_manager, as_worker, monkeypatch
):
    clip = _video("libx264")
    target = await _create(client, as_manager, is_published=True)

    upload = await _upload(client, as_manager, target["id"], clip, "shift.bin")
    assert upload.status_code == 200, upload.text
    media = upload.json()["data"]
    assert media["kind"] == "video"
    assert media["content_type"] == "video/mp4"
    assert media["bytes"] == len(clip)
    assert media["has_thumb"] is True

    url = f"{API}/media/{media['id']}"
    part = await client.get(url, headers={**as_worker, "Range": "bytes=0-99"})
    assert part.status_code == 206
    assert part.content == clip[:100]
    assert part.headers["content-range"] == f"bytes 0-99/{len(clip)}"

    past_end = await client.get(url, headers={**as_worker, "Range": f"bytes={len(clip)}-"})
    assert past_end.status_code == 416
    assert past_end.headers["content-range"] == f"bytes */{len(clip)}"

    # An end before the start is an invalid range: ignored, the whole file sent.
    backwards = await client.get(url, headers={**as_worker, "Range": "bytes=500-100"})
    assert backwards.status_code == 200
    assert backwards.content == clip

    # No 206 carries more than one chunk, whether the range is open or closed:
    # the player's `bytes=0-` must not pull the whole video into the process.
    monkeypatch.setattr(instructions_router, "RANGE_CHUNK_BYTES", 100)
    for asked in ("bytes=0-", f"bytes=0-{len(clip) - 1}"):
        chunk = await client.get(url, headers={**as_worker, "Range": asked})
        assert chunk.status_code == 206
        assert chunk.content == clip[:100]
        assert chunk.headers["content-range"] == f"bytes 0-99/{len(clip)}"
    tail = await client.get(url, headers={**as_worker, "Range": "bytes=-30"})
    assert tail.status_code == 206
    assert tail.content == clip[-30:]


async def test_an_mkv_is_refused_unless_it_holds_a_webm_codec(client, as_manager):
    target = await _create(client, as_manager)

    mkv = await _upload(client, as_manager, target["id"], _video("libx264", "mkv"), "shift.mkv")
    assert mkv.status_code == 422
    assert mkv.json()["detail"] == instructions.VIDEO_CONTAINER.format(codec="h264")

    webm = await _upload(
        client, as_manager, target["id"], _video("libvpx-vp9", "webm"), "shift.webm"
    )
    assert webm.status_code == 200, webm.text
    assert webm.json()["data"]["content_type"] == "video/webm"


async def test_a_video_a_phone_cannot_play_is_refused_by_its_codec(client, as_manager):
    clip = _video("mpeg4")
    target = await _create(client, as_manager)

    response = await _upload(client, as_manager, target["id"], clip, "old.mp4")

    assert response.status_code == 422
    assert response.json()["detail"] == instructions.VIDEO_CODEC.format(codec="mpeg4")


# --- the pipelines, without HTTP --------------------------------------------


def test_a_model_goes_through_the_validator_without_the_battery_layer_rules(monkeypatch):
    asked: list[str] = []

    def validator(raw: bytes, owner_kind: str):
        asked.append(owner_kind)
        return SimpleNamespace(content=b"gzipped", byte_size=4096, sha256="a" * 64)

    monkeypatch.setattr(catalog_media_service, "prepare_model", validator)

    prepared = instructions.prepare_media(b"glTF\x02\x00\x00\x00rest-of-a-model")

    assert asked == ["material"]
    assert prepared.kind == "model3d"
    assert prepared.content_type == "model/gltf-binary"
    assert prepared.thumb is None


def test_an_iphone_photo_goes_to_the_photo_pipeline_and_not_to_ffprobe():
    heic = b"\x00\x00\x00\x18ftypheic" + b"\x00" * 12
    mp4 = b"\x00\x00\x00\x18ftypisom" + b"\x00" * 12
    webm = b"\x1a\x45\xdf\xa3" + b"\x00" * 12

    assert instructions.detect_kind(heic) == "photo"
    assert instructions.detect_kind(mp4) == "video"
    assert instructions.detect_kind(webm) == "video"
    assert instructions.detect_kind(b"%PDF-1.7") is None


def test_the_backup_report_warns_past_the_threshold_and_not_before(monkeypatch):
    monkeypatch.setattr(backup_job, "BACKUP_SIZE_WARN_MB", 200)

    assert backup_job.size_warning(200 * 1024 * 1024) is None
    warning = backup_job.size_warning(200 * 1024 * 1024 + 1)
    assert warning is not None
    assert warning.startswith("Дамп більший за 200 МБ. Найважче в ньому - відео інструкцій")

    monkeypatch.setattr(backup_job, "BACKUP_SIZE_WARN_MB", 0)
    assert backup_job.size_warning(10 * 1024 * 1024 * 1024) is None
