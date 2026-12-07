"""«Звернення» («ЗК-1», P-180): the written kinds, their readers and their files.

The three buttons of the «Оплата» tab are test_worker_requests.py's. This file
pins what the batch added on top of the same table:

- **three written kinds** (`pay`, `other`, `bug`): words required, up to 2 000
  characters, five a person a day, closed only with words;
- **each part read by its right** (D4): pay questions by EXPORT_SALARY,
  «інше» by ANSWER_STAFF_REQUESTS, bugs by ANSWER_BUG_REPORTS — filtered in
  SQL, a row outside the part answering 404 exactly like a missing one;
- **«Прочитано» and the hand-over** (D8, D4);
- **Telegram that says only what it may** (D9): «інше» with no words and no
  name, a bug with the post and 120 characters;
- **files** (D5-D7): untrusted bytes re-encoded or probed, stored on the
  volume outside the image, served only through the two right-checking
  routes, with every refusal its own sentence.

No real people: made-up names. Telegram goes to the recorder below, never out.
"""

import asyncio
import gc
import io
import logging
import subprocess
import tempfile
import threading
import time
import uuid
from datetime import timedelta
from pathlib import Path

import pytest
import pytest_asyncio
from PIL import Image
from sqlalchemy import select, update

from core.errors import ConflictError, NotFoundError, TooSoonError, ValidationError
from core.permissions import Permission
from core.timeutils import now_kyiv
from database.models import AdminActionLog, WorkerJournalEntry, WorkerRequest, WorkerRequestFile
from services import request_files, worker_requests

pytestmark = [pytest.mark.asyncio, pytest.mark.db]

MY_REQUESTS = "/api/v1/auth/profile/requests"
OFFICE = "/api/v1/director/worker-requests"


def _png(side: int = 64) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (side, side), (40, 90, 160)).save(buffer, format="PNG")
    return buffer.getvalue()


# The first bytes of an iPhone photo: an ISO-BMFF box whose brand is HEIC.
HEIC_HEAD = b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00mif1heic" + b"\x00" * 64


@pytest.fixture(autouse=True)
def media_dir(tmp_path, monkeypatch):
    """Every file this module writes lands in the test's own folder."""
    monkeypatch.setattr(request_files, "MEDIA_DIR", tmp_path)
    return tmp_path


@pytest.fixture(autouse=True)
async def drained_fanout():
    yield
    await worker_requests.wait_for_notifications()


@pytest.fixture
def sent(monkeypatch):
    """Every outbound Telegram message as (chat_id, text, reply_markup)."""
    import services.telegram_service as tg

    out: list[tuple[str, str, dict | None]] = []

    async def record(chat_id, text, *args, **kwargs):
        out.append((chat_id, text, kwargs.get("reply_markup")))
        return True

    monkeypatch.setattr(tg, "send_message", record)
    return out


async def _written(db, worker, *, kind="other", message="Прошу перевірити графік") -> WorkerRequest:
    created = await worker_requests.create_request(
        db, worker, kind=kind, work_date=None, message=message
    )
    return (
        await db.execute(select(WorkerRequest).where(WorkerRequest.id == created["id"]))
    ).scalar_one()


class TestWriting:
    async def test_a_written_kind_without_words_is_refused_with_the_form_sentence(
        self, db, make_worker
    ):
        person = await make_worker("worker")

        with pytest.raises(ValidationError) as raised:
            await worker_requests.create_request(
                db, person, kind="bug", work_date=None, message="   "
            )

        assert str(raised.value.detail) == "Напишіть текст — тоді звернення можна надіслати."

    async def test_two_thousand_characters_go_and_one_more_does_not(self, db, make_worker):
        person = await make_worker("worker")

        ok = await worker_requests.create_request(
            db, person, kind="other", work_date=None, message="а" * 2000
        )
        assert len(ok["message"]) == 2000
        with pytest.raises(ValidationError):
            await worker_requests.create_request(
                db, person, kind="other", work_date=None, message="а" * 2001
            )

    async def test_the_old_three_keep_their_five_hundred(self, db, make_worker):
        person = await make_worker("worker")

        with pytest.raises(ValidationError):
            await worker_requests.create_request(
                db, person, kind="payout", work_date=None, message="а" * 501
            )

    async def test_two_bugs_are_two_rows(self, db, make_worker):
        person = await make_worker("worker")

        first = await _written(db, person, kind="bug", message="Не друкує наклейку")
        second = await _written(db, person, kind="bug", message="Екран не оновлюється")

        assert first.id != second.id

    async def test_the_sixth_written_ask_of_a_day_is_refused_by_name(self, db, make_worker):
        person = await make_worker("worker")
        for n in range(5):
            await _written(db, person, message=f"Звернення {n}")

        with pytest.raises(TooSoonError) as raised:
            await _written(db, person, message="Шосте")

        assert str(raised.value.detail) == (
            "Сьогодні ви вже надіслали 5 звернень. Наступне можна надіслати завтра."
        )

    async def test_a_bug_keeps_only_the_whitelisted_context(self, db, make_worker):
        person = await make_worker("worker")

        created = await worker_requests.create_request(
            db,
            person,
            kind="bug",
            work_date=None,
            message="Зависло після сканування",
            context={
                "version": "1.02.55",
                "page": "/station/w1_0",
                "online": True,
                "token": "secret-cookie-value",
                "name": "Тестовий Працівник",
                "browser": "x" * 500,
            },
        )
        row = (
            await db.execute(select(WorkerRequest).where(WorkerRequest.id == created["id"]))
        ).scalar_one()

        assert set(row.context) == {"version", "page", "online", "browser"}
        assert row.context["online"] is True
        assert len(row.context["browser"]) == worker_requests.CONTEXT_VALUE_MAX
        # The author's own view never carries it back.
        assert "context" not in created

    async def test_context_on_any_other_kind_is_dropped(self, db, make_worker):
        person = await make_worker("worker")

        row = await worker_requests.create_request(
            db, person, kind="other", work_date=None, message="Слова", context={"page": "/x"}
        )
        stored = (
            await db.execute(select(WorkerRequest).where(WorkerRequest.id == row["id"]))
        ).scalar_one()

        assert stored.context is None

    async def test_the_journal_records_the_topic_and_never_the_words(self, db, make_worker):
        person = await make_worker("worker")

        await _written(db, person, kind="pay", message="Чому менше за минулий місяць")

        line = (
            (
                await db.execute(
                    select(WorkerJournalEntry).where(WorkerJournalEntry.worker_id == person.id)
                )
            )
            .scalars()
            .all()[-1]
        )
        assert line.details == "Надіслано звернення: питання про оплату"
        assert line.action_type == "payout"

    async def test_the_route_refuses_a_partner_account(self, client, db, make_worker, auth_cookie):
        from sqlalchemy import text

        from core.role_registry import refresh_roles

        code = (
            await db.execute(
                text("SELECT default_role_code FROM specializations WHERE code = 'order_manager'")
            )
        ).scalar_one()
        await refresh_roles(db)
        partner = await make_worker(
            code,
            full_name="Партнер Звернення",
            specialization="order_manager",
            tg_chat_id="4700101",
            first_password_open_until=now_kyiv() + timedelta(hours=1),
        )

        res = await client.post(
            MY_REQUESTS,
            json={"kind": "other", "message": "Слова"},
            headers=auth_cookie(partner),
        )

        assert res.status_code == 403
        assert res.json()["detail"] == "Звернення пишуть працівники заводу зі свого входу."

    async def test_the_form_names_the_posts_that_will_read(self, client, make_worker, auth_cookie):
        person = await make_worker("worker")
        await make_worker("programmer", full_name="Програміст Тестовий")

        res = await client.get(MY_REQUESTS, headers=auth_cookie(person))

        assert res.status_code == 200
        readers = res.json()["readers"]
        assert set(readers) == {"pay", "other", "bug"}
        assert "Програміст" in readers["bug"]
        # Posts, never names.
        assert not any("Тестовий" in label for labels in readers.values() for label in labels)


class TestReading:
    async def test_each_reader_sees_only_their_part(self, client, db, make_worker, auth_cookie):
        person = await make_worker("worker")
        bug = await _written(db, person, kind="bug", message="Помилка")
        other = await _written(db, person, kind="other", message="Інше")
        pay = await _written(db, person, kind="pay", message="Оплата")
        bug_reader = await make_worker(
            "worker",
            granted_permissions=[
                Permission.ACCESS_CONTROL_PANEL.value,
                Permission.ANSWER_BUG_REPORTS.value,
            ],
        )

        res = await client.get(OFFICE, headers=auth_cookie(bug_reader))

        assert res.status_code == 200
        data = res.json()["data"]
        ids = {r["id"] for r in data["open"]}
        assert bug.id in ids
        assert other.id not in ids and pay.id not in ids
        assert data["kinds"] == ["bug"]

    async def test_a_row_outside_the_part_answers_404_on_every_door(
        self, client, db, make_worker, auth_cookie
    ):
        person = await make_worker("worker")
        other = await _written(db, person, kind="other", message="Особисте")
        bug_reader = await make_worker(
            "worker",
            granted_permissions=[
                Permission.ACCESS_CONTROL_PANEL.value,
                Permission.ANSWER_BUG_REPORTS.value,
            ],
        )
        headers = auth_cookie(bug_reader)

        seen = await client.post(f"{OFFICE}/{other.id}/seen", headers=headers)
        answer = await client.put(
            f"{OFFICE}/{other.id}", json={"action": "resolve", "comment": "Так"}, headers=headers
        )
        hand = await client.post(
            f"{OFFICE}/{other.id}/handover", json={"to": "bug"}, headers=headers
        )

        assert seen.status_code == answer.status_code == hand.status_code == 404

    async def test_a_worker_with_no_reading_right_is_refused(
        self, client, make_worker, auth_cookie
    ):
        worker = await make_worker("worker")

        res = await client.get(OFFICE, headers=auth_cookie(worker))

        assert res.status_code == 403

    async def test_seen_is_stamped_once_and_the_author_sees_when_not_who(self, db, make_worker):
        person = await make_worker("worker")
        boss = await make_worker("super_admin", full_name="Читач Перший")
        other_boss = await make_worker("super_admin", full_name="Читач Другий")
        req = await _written(db, person)

        first = await worker_requests.mark_seen(db, req.id, actor=boss, kinds=("other",))
        again = await worker_requests.mark_seen(db, req.id, actor=other_boss, kinds=("other",))

        assert first["seen_by_name"] == again["seen_by_name"] == "Читач Перший"
        assert first["seen_at"] == again["seen_at"]
        own = await worker_requests.own_requests(db, person)
        assert own[0]["seen_at"] == first["seen_at"]
        assert "seen_by_name" not in own[0]
        logs = (
            (
                await db.execute(
                    select(AdminActionLog).where(AdminActionLog.action_type == "Звернення")
                )
            )
            .scalars()
            .all()
        )
        assert sum(1 for line in logs if "Прочитано" in line.description) == 1

    async def test_a_written_kind_is_not_closed_without_words(self, db, make_worker):
        person = await make_worker("worker")
        boss = await make_worker("super_admin")
        req = await _written(db, person)

        with pytest.raises(ValidationError) as raised:
            await worker_requests.resolve_request(
                db, req.id, action="resolve", comment="  ", actor=boss, kinds=("other",)
            )

        assert str(raised.value.detail) == "Без тексту відповіді звернення не закривається."

    async def test_a_bug_closes_as_fixed_and_says_so_to_the_author(self, db, make_worker, sent):
        person = await make_worker("worker", tg_chat_id="4700201")
        dev = await make_worker("programmer")
        req = await _written(db, person, kind="bug", message="Не працює кнопка")

        row = await worker_requests.resolve_request(
            db,
            req.id,
            action="resolve",
            comment="Виправлено у версії 1.02.56",
            actor=dev,
            kinds=("bug",),
        )
        await worker_requests.wait_for_notifications()

        assert row["status"] == "resolved"
        # An answer is a reading: the author's steps never skip «Прочитано».
        assert row["seen_at"] is not None
        mine = [text for chat, text, _ in sent if chat == "4700201"]
        assert mine and "помилка в програмі): виправлено" in mine[-1]
        log = (
            (await db.execute(select(AdminActionLog).order_by(AdminActionLog.id.desc())))
            .scalars()
            .first()
        )
        assert log.action_type == "Звернення"

    async def test_a_hand_over_moves_the_row_and_keeps_both_parts(self, db, make_worker, sent):
        person = await make_worker("worker")
        dev = await make_worker("programmer", full_name="Передав Тест")
        req = await _written(db, person, kind="bug", message="Чому мені не доплатили")
        await worker_requests.mark_seen(db, req.id, actor=dev, kinds=("bug",))

        row = await worker_requests.hand_over(db, req.id, to="pay", actor=dev, kinds=("bug",))

        assert row["kind"] == "pay"
        assert row["handed_from"] == "bug"
        assert row["handed_by_name"] == "Передав Тест"
        assert row["context"] is None
        log = (
            (await db.execute(select(AdminActionLog).order_by(AdminActionLog.id.desc())))
            .scalars()
            .first()
        )
        assert "передано тим, хто веде оплату" in log.description
        assert "«помилка в програмі» → «питання про оплату»" in log.description

    async def test_a_handed_row_is_new_to_its_new_part(self, db, make_worker):
        person = await make_worker("worker")
        dev = await make_worker("programmer", full_name="Перший Читач")
        boss = await make_worker("super_admin", full_name="Новий Читач")
        req = await _written(db, person, kind="bug", message="Питання про графік")
        await worker_requests.mark_seen(db, req.id, actor=dev, kinds=("bug",))
        await worker_requests.hand_over(db, req.id, to="other", actor=dev, kinds=("bug",))
        await db.execute(
            update(WorkerRequest)
            .where(WorkerRequest.id == req.id)
            .values(handed_at=now_kyiv() + timedelta(seconds=1))
        )

        row = await worker_requests.mark_seen(db, req.id, actor=boss, kinds=("other",))

        assert row["seen_by_name"] == "Новий Читач"

    async def test_only_a_written_open_row_can_be_handed(self, db, make_worker):
        person = await make_worker("worker")
        boss = await make_worker("super_admin")
        payout = await worker_requests.create_request(
            db, person, kind="payout", work_date=None, message=None
        )
        closed = await _written(db, person, kind="other", message="Слова")
        await worker_requests.resolve_request(
            db, closed.id, action="resolve", comment="Так", actor=boss, kinds=("other",)
        )

        with pytest.raises(ValidationError):
            await worker_requests.hand_over(
                db, payout["id"], to="bug", actor=boss, kinds=worker_requests.REQUEST_KINDS
            )
        with pytest.raises(ConflictError):
            await worker_requests.hand_over(
                db, closed.id, to="bug", actor=boss, kinds=worker_requests.REQUEST_KINDS
            )


class TestTelegram:
    async def test_other_goes_with_no_words_and_no_name(self, db, make_worker, sent):
        boss = await make_worker("super_admin", tg_chat_id="4700301")
        person = await make_worker("worker", full_name="Секретний Автор")

        await _written(db, person, kind="other", message="Конфлікт із бригадиром")
        await worker_requests.wait_for_notifications()

        mine = [(text, markup) for chat, text, markup in sent if chat == boss.tg_chat_id]
        assert len(mine) == 1
        text, _markup = mine[0]
        assert text.startswith("Нове звернення працівника: інше.")
        assert "Секретний" not in text and "бригадиром" not in text

    async def test_a_bug_carries_the_post_the_first_words_and_the_files(
        self, db, make_worker, sent
    ):
        dev = await make_worker("programmer", tg_chat_id="4700302")
        person = await make_worker("worker", full_name="Автор Помилки")
        words = "Після сканування наклейки екран <столу> зависає. " * 6

        await worker_requests.create_request(
            db, person, kind="bug", work_date=None, message=words, photos=2, videos=1
        )
        await worker_requests.wait_for_notifications()

        mine = [text for chat, text, _ in sent if chat == dev.tg_chat_id]
        assert len(mine) == 1
        assert mine[0].startswith("Помилка в програмі, пише ")
        assert "Автор" not in mine[0]
        assert "&lt;столу&gt;" in mine[0]
        assert "…» · 2 фото, 1 відео" in mine[0]

    async def test_a_bug_never_reaches_the_director(self, db, make_worker, sent):
        boss = await make_worker("super_admin", tg_chat_id="4700303")
        person = await make_worker("worker")

        await _written(db, person, kind="bug", message="Не друкує")
        await worker_requests.wait_for_notifications()

        assert [t for chat, t, _ in sent if chat == boss.tg_chat_id] == []


class TestFiles:
    async def _upload(self, client, auth_cookie, worker, request_id, raw, name="знімок.png"):
        return await client.post(
            f"{MY_REQUESTS}/{request_id}/files",
            params={"name": name},
            content=raw,
            headers={**auth_cookie(worker), "Content-Type": "application/octet-stream"},
        )

    async def test_a_photo_is_stored_as_webp_and_read_back_by_its_author_only(
        self, client, db, make_worker, auth_cookie, media_dir
    ):
        person = await make_worker("worker")
        stranger = await make_worker("worker")
        req = await _written(db, person, kind="bug", message="Ось знімок")

        res = await self._upload(client, auth_cookie, person, req.id, _png(2000))

        assert res.status_code == 200, res.text
        stored = res.json()["file"]
        assert stored["kind"] == "photo"
        assert stored["content_type"] == "image/webp"
        assert max(stored["width"], stored["height"]) <= 1600
        assert stored["filename"] == "знімок.webp"
        row = (
            await db.execute(select(WorkerRequestFile).where(WorkerRequestFile.id == stored["id"]))
        ).scalar_one()
        assert (media_dir / row.storage_path).is_file()
        assert row.storage_path.startswith(f"{req.id}/")

        mine = await client.get(f"{MY_REQUESTS}/files/{stored['id']}", headers=auth_cookie(person))
        assert mine.status_code == 200
        assert mine.headers["content-type"] == "image/webp"
        assert mine.headers["x-content-type-options"] == "nosniff"
        assert mine.headers["cache-control"] == "private, no-store"
        assert mine.content[:4] == b"RIFF"
        theirs = await client.get(
            f"{MY_REQUESTS}/files/{stored['id']}", headers=auth_cookie(stranger)
        )
        assert theirs.status_code == 404

    async def test_the_office_reads_a_file_only_within_its_part(
        self, client, db, make_worker, auth_cookie
    ):
        person = await make_worker("worker")
        req = await _written(db, person, kind="other", message="Ось фото")
        res = await self._upload(client, auth_cookie, person, req.id, _png())
        file_id = res.json()["file"]["id"]
        boss = await make_worker("super_admin")
        bug_reader = await make_worker(
            "worker",
            granted_permissions=[
                Permission.ACCESS_CONTROL_PANEL.value,
                Permission.ANSWER_BUG_REPORTS.value,
            ],
        )

        allowed = await client.get(f"{OFFICE}/files/{file_id}", headers=auth_cookie(boss))
        refused = await client.get(f"{OFFICE}/files/{file_id}", headers=auth_cookie(bug_reader))

        assert allowed.status_code == 200
        assert refused.status_code == 404
        board = await client.get(OFFICE, headers=auth_cookie(boss))
        row = next(r for r in board.json()["data"]["open"] if r["id"] == req.id)
        assert [f["id"] for f in row["files"]] == [file_id]

    async def test_heic_is_refused_with_the_repair(self, client, db, make_worker, auth_cookie):
        person = await make_worker("worker")
        req = await _written(db, person, kind="bug", message="Фото з айфона")

        res = await self._upload(client, auth_cookie, person, req.id, HEIC_HEAD, name="IMG.HEIC")

        assert res.status_code == 422
        assert res.json()["detail"] == request_files.HEIC_REFUSED

    async def test_a_sixth_file_is_refused(self, client, db, make_worker, auth_cookie):
        person = await make_worker("worker")
        req = await _written(db, person, kind="bug", message="Багато фото")
        for _ in range(5):
            ok = await self._upload(client, auth_cookie, person, req.id, _png())
            assert ok.status_code == 200

        res = await self._upload(client, auth_cookie, person, req.id, _png())

        assert res.status_code == 409
        assert res.json()["detail"] == request_files.TOO_MANY_FILES

    async def test_files_wait_thirty_minutes_and_no_longer(
        self, client, db, make_worker, auth_cookie
    ):
        person = await make_worker("worker")
        req = await _written(db, person, kind="bug", message="Пізніше")
        await db.execute(
            update(WorkerRequest)
            .where(WorkerRequest.id == req.id)
            .values(created_at=now_kyiv() - timedelta(minutes=31))
        )

        res = await self._upload(client, auth_cookie, person, req.id, _png())

        assert res.status_code == 409
        assert res.json()["detail"] == request_files.WINDOW_CLOSED

    async def test_no_file_onto_somebody_elses_or_a_button_request(
        self, client, db, make_worker, auth_cookie
    ):
        person = await make_worker("worker")
        stranger = await make_worker("worker")
        mine = await _written(db, person, kind="bug", message="Моє")
        payout = await worker_requests.create_request(
            db, person, kind="payout", work_date=None, message=None
        )

        theirs = await self._upload(client, auth_cookie, stranger, mine.id, _png())
        button = await self._upload(client, auth_cookie, person, payout["id"], _png())

        assert theirs.status_code == 404
        assert button.status_code == 422
        assert button.json()["detail"] == request_files.NOT_A_WRITTEN_KIND

    async def test_an_unknown_file_and_an_empty_one_are_refused(
        self, client, db, make_worker, auth_cookie
    ):
        person = await make_worker("worker")
        req = await _written(db, person, kind="bug", message="Дивний файл")

        junk = await self._upload(client, auth_cookie, person, req.id, b"%PDF-1.7 " + b"x" * 100)
        empty = await self._upload(client, auth_cookie, person, req.id, b"")

        assert junk.json()["detail"] == request_files.UNSUPPORTED
        assert empty.json()["detail"] == request_files.EMPTY_FILE

    async def test_a_body_past_fifty_megabytes_is_refused_by_size(
        self, client, db, make_worker, auth_cookie
    ):
        person = await make_worker("worker")
        req = await _written(db, person, kind="bug", message="Довге відео")
        head = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00isommp42"
        raw = head + b"\x00" * (request_files.MAX_VIDEO_BYTES + 1 - len(head))

        res = await self._upload(client, auth_cookie, person, req.id, raw, name="clip.mp4")

        assert res.status_code == 413
        assert res.json()["detail"].startswith("Відео не надіслано: файл 50 МБ")

    async def test_a_full_volume_refuses_the_file_and_keeps_the_words(
        self, client, db, make_worker, auth_cookie, monkeypatch
    ):
        person = await make_worker("worker")
        req = await _written(db, person, kind="bug", message="Слова лишаються")
        monkeypatch.setattr(
            request_files, "media_bytes", lambda root=None: request_files.FULL_BYTES
        )

        res = await self._upload(client, auth_cookie, person, req.id, _png())

        assert res.status_code == 409
        assert res.json()["detail"] == request_files.STORAGE_FULL
        still = (
            await db.execute(select(WorkerRequest).where(WorkerRequest.id == req.id))
        ).scalar_one()
        assert still.message == "Слова лишаються"

    async def test_a_video_is_probed_and_stored_as_received(
        self, client, db, make_worker, auth_cookie, monkeypatch
    ):
        from services import instruction_service

        monkeypatch.setattr(
            instruction_service, "probe_video_file", lambda path, timeout_s=None: ("h264", 14_000)
        )
        person = await make_worker("worker")
        req = await _written(db, person, kind="bug", message="Ось відео")
        raw = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00isommp42" + b"\x01" * 4096

        res = await self._upload(client, auth_cookie, person, req.id, raw, name="clip.mov")

        assert res.status_code == 200, res.text
        stored = res.json()["file"]
        assert stored["kind"] == "video"
        assert stored["content_type"] == "video/mp4"
        assert stored["duration_ms"] == 14_000
        assert stored["byte_count"] == len(raw)
        assert stored["filename"] == "clip.mp4"

    async def test_a_file_lost_from_the_disk_says_so(self, db, make_worker, media_dir):
        person = await make_worker("worker")
        req = await _written(db, person, kind="bug", message="Зник файл")
        row = WorkerRequestFile(
            request_id=req.id,
            kind="photo",
            content_type="image/webp",
            byte_count=10,
            sha256="0" * 64,
            storage_path=f"{req.id}/missing.webp",
            filename="фото.webp",
            uploaded_by_name=person.full_name,
        )
        db.add(row)
        await db.flush()

        with pytest.raises(NotFoundError) as raised:
            request_files.file_response(row)

        assert str(raised.value.detail) == request_files.FILE_GONE


class TestVolumeGuard:
    async def test_sixteen_gigabytes_warns_the_programmer_once_a_day(self, db, make_worker, sent):
        from core.redis_client import redis_client
        from services.telegram_service import wait_for_detached_sends

        dev = await make_worker("programmer", tg_chat_id="4700401")
        await redis_client.delete(f"request_media_warned:{now_kyiv():%Y-%m-%d}")

        await request_files.warn_the_programmer(db, request_files.WARN_BYTES)
        await request_files.warn_the_programmer(db, request_files.WARN_BYTES)
        await wait_for_detached_sends()

        mine = [text for chat, text, _ in sent if chat == dev.tg_chat_id]
        assert len(mine) == 1
        assert "Зайнято 16,0 ГБ із 20 ГБ" in mine[0]
        await redis_client.delete(f"request_media_warned:{now_kyiv():%Y-%m-%d}")


# ---------------------------------------------------------------------------
# The review of 07.12.2026: the upload's order, its buckets, view-as, ffprobe
# ---------------------------------------------------------------------------


@pytest_asyncio.fixture
async def fresh_redis_connections():
    """The buckets and the view-as mode live in Redis; a pooled connection must
    not outlive this test's event loop (`test_view_as.py`)."""
    from core.redis_client import redis_client

    await redis_client.connection_pool.disconnect()
    yield
    await redis_client.connection_pool.disconnect()


class _WatchedBody:
    """A request body that remembers whether the server asked for a byte of it."""

    def __init__(self, raw: bytes):
        self.raw = raw
        self.read = False

    async def __aiter__(self):
        self.read = True
        yield self.raw


async def _a_stored_file(db, media_dir, req, person) -> WorkerRequestFile:
    """A file row with its bytes on the volume, without going through the route."""
    relative = f"{req.id}/{uuid.uuid4().hex}.webp"
    (media_dir / str(req.id)).mkdir(parents=True, exist_ok=True)
    (media_dir / relative).write_bytes(b"RIFF0000WEBPVP8 ")
    row = WorkerRequestFile(
        request_id=req.id,
        kind="photo",
        content_type="image/webp",
        byte_count=16,
        sha256="0" * 64,
        storage_path=relative,
        filename="фото.webp",
        uploaded_by_name=person.full_name,
    )
    db.add(row)
    await db.flush()
    return row


class TestUploadOrder:
    async def _post(self, client, auth_cookie, worker, request_id, body):
        return await client.post(
            f"{MY_REQUESTS}/{request_id}/files",
            params={"name": "знімок.png"},
            content=body,
            headers={**auth_cookie(worker), "Content-Type": "application/octet-stream"},
        )

    async def test_an_accepted_upload_does_read_its_body(
        self, client, db, make_worker, auth_cookie
    ):
        """The control for the refusals below: the watched body is read when it should be."""
        person = await make_worker("worker")
        req = await _written(db, person, kind="bug", message="Ось знімок")
        body = _WatchedBody(_png())

        res = await self._post(client, auth_cookie, person, req.id, body)

        assert res.status_code == 200, res.text
        assert body.read is True

    @pytest.mark.parametrize(
        ("case", "status", "detail"),
        [
            ("foreign", 404, request_files.REQUEST_MISSING),
            ("missing", 404, request_files.REQUEST_MISSING),
            ("closed", 409, request_files.REQUEST_CLOSED),
            ("expired", 409, request_files.WINDOW_CLOSED),
            ("full", 409, request_files.TOO_MANY_FILES),
        ],
    )
    async def test_a_refused_upload_never_reads_its_body(
        self, client, db, make_worker, auth_cookie, media_dir, case, status, detail
    ):
        """Forty 50 MB bodies onto somebody else's request used to be read whole first."""
        person = await make_worker("worker")
        owner = await make_worker("worker") if case == "foreign" else person
        req = await _written(db, owner, kind="bug", message="Чуже або закрите")
        request_id = req.id
        if case == "missing":
            request_id = req.id + 1_000_000
        elif case == "closed":
            await db.execute(
                update(WorkerRequest)
                .where(WorkerRequest.id == req.id)
                .values(
                    status="resolved",
                    resolved_at=now_kyiv(),
                    resolved_by_name="Тестовий Програміст",
                    resolution_comment="Виправлено",
                )
            )
        elif case == "expired":
            await db.execute(
                update(WorkerRequest)
                .where(WorkerRequest.id == req.id)
                .values(created_at=now_kyiv() - timedelta(minutes=31))
            )
        elif case == "full":
            for _ in range(request_files.FILES_PER_REQUEST):
                await _a_stored_file(db, media_dir, req, person)
        body = _WatchedBody(_png())

        res = await self._post(client, auth_cookie, person, request_id, body)

        assert res.status_code == status, res.text
        assert res.json()["detail"] == detail
        assert body.read is False

    async def test_a_full_volume_is_refused_before_the_body_too(
        self, client, db, make_worker, auth_cookie, monkeypatch
    ):
        person = await make_worker("worker")
        req = await _written(db, person, kind="bug", message="Місця немає")
        monkeypatch.setattr(
            request_files, "media_bytes", lambda root=None: request_files.FULL_BYTES
        )
        body = _WatchedBody(_png())

        res = await self._post(client, auth_cookie, person, req.id, body)

        assert res.status_code == 409
        assert body.read is False

    async def test_pillow_and_ffprobe_run_with_no_transaction_open(
        self, client, db, make_worker, auth_cookie, monkeypatch
    ):
        """The session the route holds has ended its transaction — and with it
        given its connection back to the pool — before `prepare` starts."""
        person = await make_worker("worker")
        req = await _written(db, person, kind="bug", message="Ось знімок")
        seen: list[bool] = []
        real_prepare = request_files.prepare

        def watched(path):
            seen.append(db.in_transaction())
            return real_prepare(path)

        monkeypatch.setattr(request_files, "prepare", watched)

        res = await self._post(client, auth_cookie, person, req.id, _png())

        assert res.status_code == 200, res.text
        assert seen == [False]

    async def test_the_temporary_file_is_removed_whatever_the_answer(
        self, client, db, make_worker, auth_cookie, monkeypatch, tmp_path
    ):
        folders: list[Path] = []
        real_mkdtemp = tempfile.mkdtemp
        scratch = tmp_path / "scratch"
        scratch.mkdir()

        def recorded(*args, **kwargs):
            kwargs["dir"] = str(scratch)
            folder = real_mkdtemp(*args, **kwargs)
            folders.append(Path(folder))
            return folder

        monkeypatch.setattr(request_files.tempfile, "mkdtemp", recorded)
        person = await make_worker("worker")
        req = await _written(db, person, kind="bug", message="Два файли")

        good = await self._post(client, auth_cookie, person, req.id, _png())
        junk = await self._post(client, auth_cookie, person, req.id, b"%PDF-1.7 " + b"x" * 100)

        assert good.status_code == 200
        assert junk.json()["detail"] == request_files.UNSUPPORTED
        assert len(folders) == 2
        assert not any(folder.exists() for folder in folders)

    async def test_the_last_step_asks_the_counts_again_under_the_lock(
        self, db, make_worker, media_dir
    ):
        """Two files of one request prepared side by side: the door let both
        in at four, and the locked transaction refuses the one that would be
        the sixth — before anything is written."""
        person = await make_worker("worker")
        req = await _written(db, person, kind="bug", message="Майже повне")
        for _ in range(request_files.FILES_PER_REQUEST - 1):
            await _a_stored_file(db, media_dir, req, person)
        await request_files.admit(db, person, req.id)
        upload = media_dir / "incoming.png"
        upload.write_bytes(_png())
        prepared = await request_files.prepare_in_turn(upload, person.id)
        await _a_stored_file(db, media_dir, req, person)  # the neighbour won the race
        on_disk = {p for p in media_dir.rglob("*") if p.is_file()}

        with pytest.raises(ConflictError) as raised:
            await request_files.add_file(db, person, req.id, prepared, filename="x.png")

        assert raised.value.detail == request_files.TOO_MANY_FILES
        assert {p for p in media_dir.rglob("*") if p.is_file()} == on_disk

    async def test_no_more_than_two_files_are_prepared_at_once(self, monkeypatch, tmp_path):
        lock = threading.Lock()
        running = 0
        widest = 0

        def slow(path):
            nonlocal running, widest
            with lock:
                running += 1
                widest = max(widest, running)
            time.sleep(0.05)
            with lock:
                running -= 1
            return path

        # A semaphore of this test's own loop: the module's binds to whichever
        # loop first has to wait on it.
        monkeypatch.setattr(request_files, "_PREPARE_SLOTS", asyncio.Semaphore(2))
        monkeypatch.setattr(request_files, "prepare", slow)

        await asyncio.gather(*(request_files.prepare_in_turn(tmp_path, n) for n in range(6)))

        assert widest == 2


class TestFileBuckets:
    async def test_a_call_without_a_cookie_spends_no_bucket(
        self, client, db, make_worker, auth_cookie, fresh_redis_connections
    ):
        """The buckets sit after the gate: an unauthenticated flood from the
        plant's one address is answered 401 and leaves the counters alone. A
        signed-in call is counted against the person, not the address."""
        from core.redis_client import redis_client

        async def keys() -> set[str]:
            found: set[str] = set()
            for pattern in ("rl:request_file*", "rl:my_request_file*"):
                async for key in redis_client.scan_iter(pattern):
                    found.add(key.decode() if isinstance(key, bytes) else key)
            return found

        for key in await keys():
            await redis_client.delete(key)
        person = await make_worker("worker")
        req = await _written(db, person, kind="bug", message="Ось знімок")

        for _ in range(3):
            upload = await client.post(f"{MY_REQUESTS}/{req.id}/files", content=_png())
            read = await client.get(f"{MY_REQUESTS}/files/1")
            assert upload.status_code == 401
            assert read.status_code == 401
        assert await keys() == set()

        ok = await client.post(
            f"{MY_REQUESTS}/{req.id}/files",
            content=_png(),
            headers={**auth_cookie(person), "Content-Type": "application/octet-stream"},
        )
        file_id = ok.json()["file"]["id"]
        mine = await client.get(f"{MY_REQUESTS}/files/{file_id}", headers=auth_cookie(person))

        assert ok.status_code == 200
        assert mine.status_code == 200
        counted = await keys()
        assert f"rl:request_file:worker:{person.unique_code}" in counted
        assert f"rl:my_request_file:worker:{person.unique_code}" in counted
        for key in counted:
            await redis_client.delete(key)


class TestViewAs:
    async def test_bug_reports_stay_out_of_somebody_elses_view(
        self,
        client,
        db,
        make_worker,
        auth_cookie,
        device_cookie,
        media_dir,
        fresh_redis_connections,
    ):
        """A bug report is the programmer's to read; whoever looks through the
        author's screen reads the rest of the cabinet and not that."""
        person = await make_worker("worker")
        bug = await _written(db, person, kind="bug", message="Кнопка не працює")
        other = await _written(db, person, kind="other", message="Прошу графік")
        bug_file = await _a_stored_file(db, media_dir, bug, person)
        other_file = await _a_stored_file(db, media_dir, other, person)
        actor = await make_worker("super_admin")
        headers = await device_cookie(actor)
        entered = await client.post(f"/api/v1/admin/view-as/{person.id}", headers=headers)
        assert entered.status_code == 200, entered.text
        worn = {"Cookie": f"{headers['Cookie']}; view_as={entered.cookies.get('view_as')}"}

        listed = await client.get(MY_REQUESTS, headers=worn)
        bug_read = await client.get(f"{MY_REQUESTS}/files/{bug_file.id}", headers=worn)
        other_read = await client.get(f"{MY_REQUESTS}/files/{other_file.id}", headers=worn)

        assert listed.status_code == 200
        assert {r["id"] for r in listed.json()["requests"]} == {other.id}
        assert bug_read.status_code == 404
        assert bug_read.json()["detail"] == request_files.FILE_MISSING
        assert other_read.status_code == 200
        # The author still reads their own bug report and its file.
        own = await client.get(MY_REQUESTS, headers=auth_cookie(person))
        assert {r["id"] for r in own.json()["requests"]} == {bug.id, other.id}
        own_file = await client.get(
            f"{MY_REQUESTS}/files/{bug_file.id}", headers=auth_cookie(person)
        )
        assert own_file.status_code == 200


class TestProbe:
    def test_ffprobe_is_capped_and_a_timeout_is_the_files_fault(
        self, monkeypatch, tmp_path, caplog
    ):
        from services import instruction_service

        calls: list[tuple[str, ...]] = []

        def hangs(argv, **kwargs):
            calls.append(tuple(argv))
            raise subprocess.TimeoutExpired(argv, kwargs.get("timeout"))

        monkeypatch.setattr(instruction_service.subprocess, "run", hangs)
        clip = tmp_path / "clip.mp4"
        clip.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64)

        with (
            caplog.at_level(logging.WARNING, logger="prometheya"),
            pytest.raises(ValidationError) as raised,
        ):
            instruction_service.probe_video_file(clip)

        assert raised.value.detail == instruction_service.VIDEO_UNREADABLE
        argv = calls[0]
        assert argv[argv.index("-probesize") + 1] == str(instruction_service.PROBE_SIZE_BYTES)
        assert argv[argv.index("-analyzeduration") + 1] == str(instruction_service.PROBE_ANALYZE_US)
        assert [r.levelno for r in caplog.records if "ffprobe" in r.getMessage()] == [
            logging.WARNING
        ]

    def test_a_missing_ffprobe_is_still_the_servers_fault(self, monkeypatch, tmp_path):
        from services import instruction_service

        def missing(argv, **kwargs):
            raise FileNotFoundError("ffprobe")

        monkeypatch.setattr(instruction_service.subprocess, "run", missing)
        clip = tmp_path / "clip.mp4"
        clip.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64)

        with pytest.raises(instruction_service.ProbeUnavailableError):
            instruction_service.probe_video_file(clip)


class TestDisposition:
    def test_a_quote_in_the_label_cannot_end_the_header_early(self):
        from core.timeutils import content_disposition

        backslash = chr(92)
        header = content_disposition('clip "x"; filename=evil.mp4')["Content-Disposition"]
        fallback = header.split("; filename*=", 1)[0]

        assert fallback == (
            f'attachment; filename="clip {backslash}"x{backslash}"; filename=evil.mp4"'
        )
        assert content_disposition(f"a{backslash}b.mp4")["Content-Disposition"].startswith(
            f'attachment; filename="a{backslash}{backslash}b.mp4"'
        )


# ---------------------------------------------------------------------------
# F6: one person never holds both preparation slots, and no wait is endless
# ---------------------------------------------------------------------------


class _HeldPrepare:
    """`request_files.prepare`, its first `held` calls kept in their threads until the test lets go.

    `widest` is the most prepares that ran at once; in a test where every
    upload is one person's, it is that person's.
    """

    def __init__(self, held: int = 1):
        self.real = request_files.prepare
        self.entered = threading.Event()
        self.release = threading.Event()
        self.hold = held
        self.lock = threading.Lock()
        self.running = 0
        self.widest = 0

    def __call__(self, path):
        with self.lock:
            self.running += 1
            self.widest = max(self.widest, self.running)
            holding = self.hold > 0
            self.hold -= 1  # only the first `held` calls are held
        self.entered.set()
        try:
            if holding:
                self.release.wait(10)
            return self.real(path)
        finally:
            with self.lock:
                self.running -= 1


async def _until(condition, *, tries: int = 500) -> None:
    """Give the event loop turns until `condition()` holds — no real seconds slept."""
    for _ in range(tries):
        if condition():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("the condition never held")


class TestOnePersonOneTurn:
    @pytest.fixture(autouse=True)
    def fresh_slots(self, monkeypatch):
        """Slots and turns of this test's own loop, empty at the start."""
        monkeypatch.setattr(request_files, "_PREPARE_SLOTS", asyncio.Semaphore(2))
        monkeypatch.setattr(request_files, "_TURNS", {})

    async def _post(self, client, auth_cookie, worker, request_id, body):
        return await client.post(
            f"{MY_REQUESTS}/{request_id}/files",
            params={"name": "знімок.png"},
            content=body,
            headers={**auth_cookie(worker), "Content-Type": "application/octet-stream"},
        )

    async def _rows(self, db, request_id) -> int:
        return len(
            (
                await db.execute(
                    select(WorkerRequestFile.id).where(WorkerRequestFile.request_id == request_id)
                )
            ).all()
        )

    async def test_a_second_upload_of_one_person_waits_with_its_body_unread(
        self, client, db, make_worker, auth_cookie, monkeypatch
    ):
        person = await make_worker("worker")
        req = await _written(db, person, kind="bug", message="Два знімки")
        held = _HeldPrepare()
        monkeypatch.setattr(request_files, "prepare", held)
        second_body = _WatchedBody(_png())

        first = asyncio.create_task(self._post(client, auth_cookie, person, req.id, _png()))
        await asyncio.to_thread(held.entered.wait, 5)
        second = asyncio.create_task(self._post(client, auth_cookie, person, req.id, second_body))
        await _until(lambda: request_files._TURNS[person.id].users == 2)
        for _ in range(5):
            await asyncio.sleep(0)
        assert second_body.read is False

        held.release.set()
        one, two = await first, await second

        assert one.status_code == 200, one.text
        assert two.status_code == 200, two.text
        assert second_body.read is True
        assert held.widest == 1
        assert request_files._TURNS == {}

    async def test_another_person_is_not_kept_waiting_by_one_held_upload(
        self, client, db, make_worker, auth_cookie, monkeypatch
    ):
        slow = await make_worker("worker")
        quick = await make_worker("worker")
        slow_req = await _written(db, slow, kind="bug", message="Довге відео")
        quick_req = await _written(db, quick, kind="bug", message="Швидке фото")
        held = _HeldPrepare()
        monkeypatch.setattr(request_files, "prepare", held)

        first = asyncio.create_task(self._post(client, auth_cookie, slow, slow_req.id, _png()))
        await asyncio.to_thread(held.entered.wait, 5)
        other = await self._post(client, auth_cookie, quick, quick_req.id, _png())

        assert other.status_code == 200, other.text
        assert not first.done()
        held.release.set()
        assert (await first).status_code == 200
        assert request_files._TURNS == {}

    async def test_a_turn_waited_for_too_long_is_a_429_with_the_body_unread(
        self, client, db, make_worker, auth_cookie, monkeypatch, caplog
    ):
        monkeypatch.setattr(request_files, "TURN_WAIT_S", 0.05)
        person = await make_worker("worker")
        req = await _written(db, person, kind="bug", message="Два знімки")
        held = _HeldPrepare()
        monkeypatch.setattr(request_files, "prepare", held)
        second_body = _WatchedBody(_png())

        first = asyncio.create_task(self._post(client, auth_cookie, person, req.id, _png()))
        await asyncio.to_thread(held.entered.wait, 5)
        with caplog.at_level(logging.WARNING, logger="prometheya"):
            refused = await self._post(client, auth_cookie, person, req.id, second_body)

        assert refused.status_code == 429
        assert refused.json()["detail"] == request_files.PREVIOUS_FILE_BUSY
        assert second_body.read is False
        warned = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
        assert any(f"Worker {person.id}:" in m for m in warned)
        assert not any(person.full_name in m for m in warned)
        held.release.set()
        assert (await first).status_code == 200
        assert await self._rows(db, req.id) == 1
        assert request_files._TURNS == {}

    async def test_a_slot_waited_for_too_long_is_a_503_and_leaves_nothing(
        self, client, db, make_worker, auth_cookie, monkeypatch, media_dir, tmp_path
    ):
        monkeypatch.setattr(request_files, "SLOT_WAIT_S", 0.05)
        monkeypatch.setattr(request_files, "_PREPARE_SLOTS", asyncio.Semaphore(0))
        folders: list[Path] = []
        real_mkdtemp = tempfile.mkdtemp
        scratch = tmp_path / "scratch"
        scratch.mkdir()

        def recorded(*args, **kwargs):
            kwargs["dir"] = str(scratch)
            folder = real_mkdtemp(*args, **kwargs)
            folders.append(Path(folder))
            return folder

        monkeypatch.setattr(request_files.tempfile, "mkdtemp", recorded)
        person = await make_worker("worker")
        req = await _written(db, person, kind="bug", message="Сервер зайнятий")

        res = await self._post(client, auth_cookie, person, req.id, _png())

        assert res.status_code == 503
        assert res.json()["detail"] == request_files.SERVER_BUSY
        assert len(folders) == 1 and not folders[0].exists()
        assert await self._rows(db, req.id) == 0
        assert not (media_dir / str(req.id)).exists()
        assert request_files._TURNS == {}
        # The waiter that timed out took no permit: the one the test adds is still there.
        request_files._PREPARE_SLOTS.release()
        assert not request_files._PREPARE_SLOTS.locked()

    async def test_the_registry_empties_after_stored_refused_and_cancelled_uploads(
        self, client, db, make_worker, auth_cookie
    ):
        person = await make_worker("worker")
        req = await _written(db, person, kind="bug", message="Різні файли")

        stored = await self._post(client, auth_cookie, person, req.id, _png())
        junk = await self._post(client, auth_cookie, person, req.id, b"%PDF-1.7 " + b"x" * 64)

        assert stored.status_code == 200
        assert junk.json()["detail"] == request_files.UNSUPPORTED
        assert request_files._TURNS == {}

        # A waiter cancelled mid-wait (a phone that hung up) leaves no entry either.
        entered = asyncio.Event()
        leave = asyncio.Event()

        async def holder():
            async with request_files.person_turn(person.id):
                entered.set()
                await leave.wait()

        async def waiter():
            async with request_files.person_turn(person.id):
                pass

        first = asyncio.create_task(holder())
        await entered.wait()
        second = asyncio.create_task(waiter())
        await _until(lambda: request_files._TURNS[person.id].users == 2)
        second.cancel()
        with pytest.raises(asyncio.CancelledError):
            await second
        assert request_files._TURNS[person.id].users == 1
        leave.set()
        await first
        assert request_files._TURNS == {}

    async def test_a_broken_off_upload_keeps_its_slot_and_turn_until_its_thread_ends(
        self, client, db, make_worker, auth_cookie, monkeypatch, tmp_path, caplog
    ):
        folders: list[Path] = []
        real_mkdtemp = tempfile.mkdtemp
        scratch = tmp_path / "scratch"
        scratch.mkdir()

        def recorded(*args, **kwargs):
            kwargs["dir"] = str(scratch)
            folder = real_mkdtemp(*args, **kwargs)
            folders.append(Path(folder))
            return folder

        monkeypatch.setattr(request_files.tempfile, "mkdtemp", recorded)
        person = await make_worker("worker")
        req = await _written(db, person, kind="bug", message="Телефон поклав слухавку")
        held = _HeldPrepare()
        monkeypatch.setattr(request_files, "prepare", held)
        caplog.set_level(logging.ERROR, logger="asyncio")

        # A junk body: the orphaned thread ends in an exception nobody awaits
        # unless the helper consumes it.
        upload = asyncio.create_task(
            self._post(client, auth_cookie, person, req.id, b"%PDF-1.7 " + b"x" * 64)
        )
        await asyncio.to_thread(held.entered.wait, 5)
        upload.cancel()
        for _ in range(10):
            await asyncio.sleep(0.01)

        assert not upload.done()
        assert request_files._PREPARE_SLOTS._value == 1
        assert request_files._TURNS[person.id].lock.locked()
        assert len(folders) == 1 and folders[0].exists()

        held.release.set()
        with pytest.raises(asyncio.CancelledError):
            await upload

        assert request_files._PREPARE_SLOTS._value == 2
        assert request_files._TURNS == {}
        assert not folders[0].exists()
        assert await self._rows(db, req.id) == 0
        gc.collect()
        await asyncio.sleep(0)
        assert not any("never retrieved" in r.getMessage() for r in caplog.records)

    async def test_a_broken_off_upload_waits_for_its_thread_without_spinning_the_loop(
        self, client, db, make_worker, auth_cookie, monkeypatch
    ):
        person = await make_worker("worker")
        req = await _written(db, person, kind="bug", message="Телефон поклав слухавку")
        held = _HeldPrepare()
        monkeypatch.setattr(request_files, "prepare", held)
        real_wait = asyncio.wait
        waits = 0

        async def counted(fs, *args, **kwargs):
            nonlocal waits
            if len(fs) == 1 and next(iter(fs)).get_coro().__name__ == "to_thread":
                waits += 1
            return await real_wait(fs, *args, **kwargs)

        monkeypatch.setattr(asyncio, "wait", counted)

        upload = asyncio.create_task(self._post(client, auth_cookie, person, req.id, _png()))
        await asyncio.to_thread(held.entered.wait, 5)
        upload.cancel()
        started = time.monotonic()
        await asyncio.sleep(0.2)
        seconds = time.monotonic() - started
        counted_while_held = waits
        held.release.set()
        with pytest.raises(asyncio.CancelledError):
            await upload

        rate = counted_while_held / seconds
        assert counted_while_held <= 3, (
            f"{counted_while_held} waits in {seconds:.2f} s ({rate:.0f}/s)"
        )
        assert request_files._TURNS == {}

    async def test_while_an_orphan_runs_the_next_person_gets_the_free_slot_and_a_third_waits(
        self, client, db, make_worker, auth_cookie, monkeypatch
    ):
        monkeypatch.setattr(request_files, "SLOT_WAIT_S", 0.05)
        gone, next_one, third = [await make_worker("worker") for _ in range(3)]
        reqs = [
            await _written(db, w, kind="bug", message="Черга на слоти")
            for w in (gone, next_one, third)
        ]
        held = _HeldPrepare(held=2)
        monkeypatch.setattr(request_files, "prepare", held)

        orphan = asyncio.create_task(self._post(client, auth_cookie, gone, reqs[0].id, _png()))
        await asyncio.to_thread(held.entered.wait, 5)
        orphan.cancel()
        second = asyncio.create_task(self._post(client, auth_cookie, next_one, reqs[1].id, _png()))
        await _until(lambda: held.running == 2)
        refused = await self._post(client, auth_cookie, third, reqs[2].id, _png())

        assert refused.status_code == 503
        assert refused.json()["detail"] == request_files.SERVER_BUSY
        held.release.set()
        assert (await second).status_code == 200
        with pytest.raises(asyncio.CancelledError):
            await orphan
        assert held.widest == 2
        assert request_files._PREPARE_SLOTS._value == 2
        assert request_files._TURNS == {}

    async def test_a_copy_broken_off_mid_write_leaves_no_file_and_no_row(
        self, db, make_worker, media_dir, monkeypatch, tmp_path
    ):
        person = await make_worker("worker")
        req = await _written(db, person, kind="bug", message="Обірване копіювання")
        source = tmp_path / "upload.png"
        source.write_bytes(_png())
        prepared = request_files.prepare(source)
        real_write = request_files._write
        written = threading.Event()
        release = threading.Event()

        def write_then_wait(relative, prepared):
            target = real_write(relative, prepared)
            written.set()
            release.wait(10)
            return target

        monkeypatch.setattr(request_files, "_write", write_then_wait)

        task = asyncio.create_task(
            request_files.add_file(db, person, req.id, prepared, filename="знімок.png")
        )
        await asyncio.to_thread(written.wait, 5)
        task.cancel()
        for _ in range(10):
            await asyncio.sleep(0.01)
        assert not task.done()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task

        assert [p for p in (media_dir / str(req.id)).rglob("*") if p.is_file()] == []
        assert await self._rows(db, req.id) == 0

    def test_a_requests_video_is_probed_for_ten_seconds_an_instructions_for_thirty(
        self, monkeypatch, tmp_path, caplog
    ):
        from services import instruction_service

        timeouts: list[float] = []

        def answers(argv, **kwargs):
            timeouts.append(kwargs["timeout"])
            return subprocess.CompletedProcess(
                argv,
                0,
                stdout='{"streams": [{"codec_type": "video", "codec_name": "h264"}]}',
                stderr="",
            )

        monkeypatch.setattr(instruction_service.subprocess, "run", answers)
        raw = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00isommp42" + b"\x01" * 256
        clip = tmp_path / "clip.mp4"
        clip.write_bytes(raw)

        request_files.prepare(clip)
        instruction_service.probe_video_details(raw)

        assert timeouts == [
            request_files.REQUEST_PROBE_TIMEOUT_S,
            instruction_service.PROBE_TIMEOUT_S,
        ]
        assert timeouts == [10, 30]

        def hangs(argv, **kwargs):
            raise subprocess.TimeoutExpired(argv, kwargs["timeout"])

        monkeypatch.setattr(instruction_service.subprocess, "run", hangs)
        with (
            caplog.at_level(logging.WARNING, logger="prometheya"),
            pytest.raises(ValidationError),
        ):
            request_files.prepare(clip)
        assert any("after 10 s" in r.getMessage() for r in caplog.records)
