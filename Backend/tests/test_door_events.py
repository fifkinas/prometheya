"""The door's events coming in («ХК-6», design §3, §7, §8).

The parser on the sketch's shape, a variant and an unknown one; the images
stripped and the 4 KB ceiling; the webhook's door (503 unset, 401 bad, 413
large, 202 good) and its idempotency; the import's dry run, its write, the
same file twice, the three ways a person is matched, and a file that is not an
export; the relink; the poll pending, the poll with records and its watermark,
and the poll that re-raises; the CHECKs with their Ukrainian sentences.

Nothing here reaches a Hik host: the poll runs against `FakeDoorEventSource`,
and the autouse `no_outbound_hik` replaces the factory.
"""

import io
import json
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, time, timedelta

import pytest
import xlsxwriter
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError

from core import door_events as parser
from core import hik_codes
from core.errors import ValidationError
from core.redis_client import redis_client
from core.timeutils import KYIV_TZ, now_kyiv, today_kyiv
from database.models import AdminActionLog, DoorEvent, HikPerson, HikSettings, PresenceDay
from main import CONSTRAINT_MESSAGES
from services import door_event_source, door_ingest, presence
from services.hik_types import HikContractPending

SECRET = "test-webhook-secret"
URL = "/api/v1/hik/events/webhook"
SKETCH = {
    "eventId": "EV-1",
    "eventTime": "2026-10-19T07:52:11+03:00",
    "personId": "P-100",
    "deviceId": "D-1",
    "deviceName": "Прохідна 1",
    "eventType": "110013",
    "inAndOutType": 1,
    "verifyMode": "face",
    "picUrl": "https://example.invalid/face.jpg",
}


def _now_stamp() -> str:
    return str(int(now_kyiv().timestamp()))


def signed(body: bytes, stamp: str | None = None) -> dict[str, str]:
    """A push as the portal signs it: the timestamp, a dot, the body."""
    stamp = stamp or _now_stamp()
    return {
        parser.TIMESTAMP_HEADER: stamp,
        parser.SIGNATURE_HEADER: "sha256=" + parser.push_signature(SECRET, stamp, body),
    }


# ===========================================================================
# The parser -- pure
# ===========================================================================


class TestParser:
    def test_the_sketch_shape(self):
        event = parser.parse_portal_event(SKETCH)
        assert event is not None
        assert event.external_id == "EV-1"
        assert event.occurred_at == datetime(2026, 10, 19, 7, 52, 11, tzinfo=KYIV_TZ)
        assert event.hik_person_id == "P-100"
        assert event.device_name == "Прохідна 1"
        assert event.direction == "in"
        assert event.verify_mode == "face"
        assert event.payload is not None
        assert event.payload["picUrl"] == parser.STRIPPED

    def test_a_variant_shape(self):
        moment = datetime(2026, 10, 19, 15, 0, tzinfo=UTC)
        event = parser.parse_portal_event(
            {"happenTime": int(moment.timestamp() * 1000), "direction": 1, "msgType": "Msg110013"}
        )
        assert event is not None
        assert event.occurred_at == moment
        assert event.direction == "out"
        assert event.external_id is None

    def test_an_unknown_shape_is_none(self):
        assert parser.parse_portal_event({"foo": 1}) is None
        assert parser.parse_portal_event("not a record") is None

    def test_records_are_found_at_any_depth(self):
        body = {"data": {"list": [SKETCH, {**SKETCH, "eventId": "EV-2"}]}}
        assert len(parser.extract_records(body)) == 2
        assert parser.extract_records(SKETCH) == [SKETCH]

    def test_a_base64_picture_is_stripped_and_the_payload_bounded(self):
        picture = "QUJD" * 400
        raw = {**SKETCH, "snapshot": picture, "notes": "x" * 9000}
        payload = parser.bounded_payload(raw)
        assert picture not in json.dumps(payload)
        assert len(json.dumps(payload, ensure_ascii=False).encode()) <= parser.PAYLOAD_LIMIT_BYTES

    def test_the_signature(self):
        body = b'{"a": 1}'
        now = datetime(2026, 10, 19, 7, 52, tzinfo=KYIV_TZ)
        stamp = str(int(now.timestamp()))
        good = parser.push_signature(SECRET, stamp, body)
        assert parser.signature_ok(SECRET, stamp, body, good, now)
        assert parser.signature_ok(SECRET, stamp, body, "sha256=" + good, now)
        assert not parser.signature_ok(SECRET, stamp, body, "sha256=" + "0" * 64, now)
        assert not parser.signature_ok(SECRET, stamp, body, None, now)
        assert not parser.signature_ok(SECRET, None, body, good, now)
        assert not parser.signature_ok("", stamp, body, good, now)
        # The body alone, the old format, is not a push signature any more.
        assert not parser.signature_ok(SECRET, stamp, body, parser.sign(SECRET, body), now)

    def test_a_stale_or_malformed_timestamp_is_refused(self):
        body = b'{"a": 1}'
        now = datetime(2026, 10, 19, 7, 52, tzinfo=KYIV_TZ)
        old = str(int(now.timestamp()) - parser.TIMESTAMP_SKEW_SECONDS - 1)
        assert not parser.signature_ok(
            SECRET, old, body, parser.push_signature(SECRET, old, body), now
        )
        for bad in ("", "12a", "1.5", '{"x"', None):
            assert not parser.timestamp_fresh(bad, now)
        assert parser.timestamp_fresh(str(int(now.timestamp() * 1000)), now)

    def test_the_handshake_never_signs_a_push(self):
        # The review's forgery: a JSON body split at a "." handed to the GET as
        # `timestamp` and `batch`. The pair is refused, and even a value the GET
        # does sign is under another key.
        now = datetime(2026, 10, 19, 7, 52, tzinfo=KYIV_TZ)
        stamp = str(int(now.timestamp()))
        assert not parser.handshake_ok('{"events": [{"eventTime": "2026-10-19T06', '00"}]}', now)
        assert not parser.handshake_ok(stamp, 'B"1', now)
        assert parser.handshake_ok(stamp, "B-1_x", now)
        answer = parser.verification_answer(SECRET, stamp, "B-1")
        assert not parser.signature_ok(SECRET, stamp, b"B-1", answer, now)

    def test_the_import_key_is_stable(self):
        moment = datetime(2026, 10, 19, 7, 52, tzinfo=KYIV_TZ)
        one = parser.import_external_id("P-1", moment, "D")
        assert one == parser.import_external_id("P-1", moment.astimezone(UTC), "D")
        assert one != parser.import_external_id("P-2", moment, "D")
        assert one.startswith("sha1:")


# ===========================================================================
# The webhook
# ===========================================================================


async def _events(db, **where) -> list[DoorEvent]:
    query = select(DoorEvent).execution_options(populate_existing=True)
    for key, value in where.items():
        query = query.where(getattr(DoorEvent, key) == value)
    return list((await db.execute(query)).scalars())


@pytest.fixture
def shared_session(db, monkeypatch):
    """The jobs and the after-response recompute open their own session; here they share the test's."""

    @asynccontextmanager
    async def shared():
        yield db

    monkeypatch.setattr(presence, "AsyncSessionLocal", shared)
    monkeypatch.setattr(door_ingest, "AsyncSessionLocal", shared)
    return db


@pytest.mark.asyncio
@pytest.mark.db
class TestWebhook:
    async def test_unset_secret_is_503(self, client, monkeypatch):
        monkeypatch.delenv("HIK_WEBHOOK_SECRET", raising=False)
        response = await client.post(URL, content=b"{}")
        assert response.status_code == 503
        assert response.json()["detail"].startswith("Вебхук не налаштовано")

    async def test_a_bad_or_missing_signature_is_401_without_an_echo(self, client, monkeypatch):
        monkeypatch.setenv("HIK_WEBHOOK_SECRET", SECRET)
        body = json.dumps({**SKETCH, "eventId": "SECRET-ECHO"}).encode()
        missing = await client.post(URL, content=body)
        wrong = await client.post(URL, content=body, headers={parser.SIGNATURE_HEADER: "abc"})
        stale_stamp = str(int(now_kyiv().timestamp()) - parser.TIMESTAMP_SKEW_SECONDS - 60)
        stale = await client.post(URL, content=body, headers=signed(body, stale_stamp))
        for response in (missing, wrong, stale):
            assert response.status_code == 401
            assert "SECRET-ECHO" not in response.text

    async def test_oversize_is_413(self, client, monkeypatch):
        monkeypatch.setenv("HIK_WEBHOOK_SECRET", SECRET)
        body = b"x" * (64 * 1024 + 1)
        response = await client.post(URL, content=body, headers=signed(body))
        assert response.status_code == 413

    async def test_a_good_delivery_is_stored_once(
        self, client, db, make_worker, monkeypatch, shared_session
    ):
        monkeypatch.setenv("HIK_WEBHOOK_SECRET", SECRET)
        worker = await make_worker()
        db.add(HikPerson(worker_id=worker.id, hik_person_id="P-WH-1", hik_code="E9990001"))
        await db.flush()
        record = {**SKETCH, "eventId": "WH-1", "personId": "P-WH-1"}
        body = json.dumps({"events": [record]}).encode()

        first = await client.post(URL, content=body, headers=signed(body))
        again = await client.post(URL, content=body, headers=signed(body))

        assert first.status_code == 202
        assert first.json()["data"]["inserted"] == 1
        assert again.status_code == 202
        assert again.json()["data"]["inserted"] == 0
        rows = await _events(db, external_id="WH-1")
        assert len(rows) == 1
        assert rows[0].source == "webhook"
        assert rows[0].worker_id == worker.id
        assert rows[0].payload["picUrl"] == parser.STRIPPED
        # The day was recomputed after the response.
        day = (
            await db.execute(
                select(PresenceDay).where(
                    PresenceDay.worker_id == worker.id, PresenceDay.day == date(2026, 10, 19)
                )
            )
        ).scalar_one()
        assert day.events_count == 1

    async def test_an_unreadable_record_is_kept_and_counted(self, client, db, monkeypatch):
        monkeypatch.setenv("HIK_WEBHOOK_SECRET", SECRET)
        body = json.dumps({"events": [{"eventId": "WH-BAD", "what": "no time"}]}).encode()
        response = await client.post(URL, content=body, headers=signed(body))
        assert response.status_code == 202
        assert response.json()["data"]["unparsed"] == 1
        rows = await _events(db, external_id="WH-BAD")
        assert len(rows) == 1
        assert rows[0].parsed is False
        assert rows[0].worker_id is None
        assert rows[0].direction == "unknown"

    async def test_the_verification_get(self, client, monkeypatch):
        monkeypatch.setenv("HIK_WEBHOOK_SECRET", SECRET)
        stamp = _now_stamp()
        response = await client.get(
            URL, headers={parser.TIMESTAMP_HEADER: stamp, parser.BATCH_HEADER: "B-1"}
        )
        assert response.status_code == 200
        assert response.headers[parser.SIGNATURE_HEADER] == parser.verification_answer(
            SECRET, stamp, "B-1"
        )
        assert (await client.get(URL)).status_code == 401
        stale = await client.get(
            URL, headers={parser.TIMESTAMP_HEADER: "1760000000", parser.BATCH_HEADER: "B-1"}
        )
        assert stale.status_code == 401

    async def test_a_value_made_by_the_get_is_refused_by_the_post(self, client, db, monkeypatch):
        # The forgery the review proved on the stack: a 06:00 pass signed by
        # asking the handshake to sign `<json head>.<json tail>`.
        monkeypatch.setenv("HIK_WEBHOOK_SECRET", SECRET)
        body = json.dumps({"events": [{**SKETCH, "eventId": "FORGED-1"}]}).encode()
        head, tail = body.split(b".", 1)
        made = await client.get(
            URL,
            headers={
                parser.TIMESTAMP_HEADER: head.decode(),
                parser.BATCH_HEADER: tail.decode(),
            },
        )
        assert made.status_code == 401
        assert parser.SIGNATURE_HEADER not in made.headers
        # Even a value the GET does sign is no push signature.
        stamp = _now_stamp()
        answer = (
            await client.get(
                URL, headers={parser.TIMESTAMP_HEADER: stamp, parser.BATCH_HEADER: "B-1"}
            )
        ).headers[parser.SIGNATURE_HEADER]
        forged = await client.post(
            URL,
            content=b"B-1",
            headers={parser.TIMESTAMP_HEADER: stamp, parser.SIGNATURE_HEADER: answer},
        )
        assert forged.status_code == 401
        assert await _events(db, external_id="FORGED-1") == []

    async def test_a_malformed_signature_header_is_401_never_500(self, client, db, monkeypatch):
        # The re-review: a Cyrillic letter made `compare_digest` raise TypeError.
        monkeypatch.setenv("HIK_WEBHOOK_SECRET", SECRET)
        body = json.dumps({"events": [{**SKETCH, "eventId": "BAD-SIG-1"}]}).encode()
        stamp = _now_stamp()
        for header in ("sha256=" + "ї" * 64, "sha256=" + "z" * 64, "ї", "not-hex-at-all"):
            response = await client.post(
                URL,
                content=body,
                headers={
                    parser.TIMESTAMP_HEADER: stamp,
                    parser.SIGNATURE_HEADER: header.encode("utf-8"),
                },
            )
            assert response.status_code == 401, header
        assert not parser.signature_ok(SECRET, stamp, body, "ї" * 64, now_kyiv())
        assert await _events(db, external_id="BAD-SIG-1") == []

    async def test_the_handshake_is_refused_under_quarantine(self, client, monkeypatch):
        monkeypatch.setenv("HIK_WEBHOOK_SECRET", SECRET)
        monkeypatch.setenv("QUARANTINE", "1")
        response = await client.get(
            URL, headers={parser.TIMESTAMP_HEADER: _now_stamp(), parser.BATCH_HEADER: "B-1"}
        )
        assert response.status_code == 503
        assert parser.SIGNATURE_HEADER not in response.headers

    async def test_quarantine_answers_503_so_the_portal_retries(self, client, monkeypatch):
        monkeypatch.setenv("HIK_WEBHOOK_SECRET", SECRET)
        monkeypatch.setenv("QUARANTINE", "1")
        body = json.dumps({"events": [{**SKETCH, "eventId": "Q-1"}]}).encode()
        response = await client.post(URL, content=body, headers=signed(body))
        assert response.status_code == 503


# ===========================================================================
# The import
# ===========================================================================


def _csv(rows: list[list[str]]) -> bytes:
    lines = ["ID особи;ПІБ;Час події;Пристрій;Напрямок"]
    lines += [";".join(row) for row in rows]
    return "\n".join(lines).encode("utf-8")


def _xlsx(rows: list[list]) -> bytes:
    output = io.BytesIO()
    book = xlsxwriter.Workbook(output, {"in_memory": True})
    sheet = book.add_worksheet("Події")
    sheet.write(0, 0, "Звіт подій доступу за 19.10.2026")
    for c, header in enumerate(["Person ID", "Name", "Date", "Time of Day", "Device"]):
        sheet.write(2, c, header)
    for r, row in enumerate(rows, start=3):
        for c, value in enumerate(row):
            sheet.write(r, c, value)
    book.close()
    return output.getvalue()


@pytest.mark.asyncio
@pytest.mark.db
class TestImport:
    async def test_dry_run_then_write_then_the_same_file_adds_nothing(self, db, make_worker):
        known = await make_worker()
        named = await make_worker(full_name="Коваленко Марія")
        coded = await make_worker()
        db.add(HikPerson(worker_id=known.id, hik_person_id="IMP-1", hik_code="E9990011"))
        db.add(HikPerson(worker_id=named.id, synced_name="Коваленко Марія", hik_code="E9990012"))
        await db.flush()
        content = _csv(
            [
                ["IMP-1", "Хтось", "19.10.2026 07:52:11", "Вхід 1", "Вхід"],
                ["IMP-1", "Хтось", "19.10.2026 17:48:00", "Вхід 1", "Вихід"],
                ["", "коваленко  марія", "2026-10-19 08:01:00", "Вхід 1", ""],
                [hik_codes.code_for(coded.id), "", "2026-10-19 08:02:00", "Вхід 1", ""],
                ["NOBODY", "Незнайомець", "2026-10-19 08:03:00", "Вхід 1", ""],
                ["IMP-1", "Хтось", "не час", "Вхід 1", ""],
            ]
        )

        dry = await door_ingest.import_file(db, content, "export.csv", "Тест", dry_run=True)
        assert (dry.rows, dry.unknown, dry.by_name, dry.unreadable, dry.existing) == (6, 1, 1, 1, 0)
        assert dry.message.startswith("прочитано 6 рядків, не впізнано особу у 1, вже є 0")
        assert await _events(db, source="import") == []

        wrote = await door_ingest.import_file(db, content, "export.csv", "Тест", dry_run=False)
        assert wrote.inserted == 6
        rows = await _events(db, source="import")
        by_worker = {r.worker_id for r in rows if r.parsed}
        assert {known.id, named.id, coded.id, None} == by_worker
        directions = sorted(r.direction for r in rows if r.worker_id == known.id)
        assert directions == ["in", "out"]
        day = (
            await db.execute(
                select(PresenceDay).where(
                    PresenceDay.worker_id == known.id, PresenceDay.day == date(2026, 10, 19)
                )
            )
        ).scalar_one()
        assert day.span_minutes == 9 * 60 + 55
        journal = (
            await db.execute(
                select(AdminActionLog.description).where(AdminActionLog.action_type == "Прохідна")
            )
        ).scalars()
        assert any("імпорт «export.csv»" in line for line in journal)

        again = await door_ingest.import_file(db, content, "export.csv", "Тест", dry_run=False)
        assert again.inserted == 0
        assert again.existing == 6

    async def test_an_xlsx_with_a_title_row_and_split_date(self, db, make_worker):
        worker = await make_worker()
        db.add(HikPerson(worker_id=worker.id, hik_person_id="X-1", hik_code="E9990021"))
        await db.flush()
        content = _xlsx(
            [
                ["X-1", "Хтось", "2026-10-19", "07:30:00", "Турнікет"],
                ["X-1", "Хтось", "2026-10-19", "16:30:00", "Турнікет"],
            ]
        )
        result = await door_ingest.import_file(db, content, "e.xlsx", "Тест", dry_run=False)
        assert result.inserted == 2
        rows = await _events(db, worker_id=worker.id)
        assert sorted(r.occurred_at for r in rows) == [
            datetime(2026, 10, 19, 7, 30, tzinfo=KYIV_TZ),
            datetime(2026, 10, 19, 16, 30, tzinfo=KYIV_TZ),
        ]

    async def test_a_file_that_is_not_an_export_is_refused(self, db):
        with pytest.raises(ValidationError):
            await door_ingest.import_file(db, b"\x00\x01\x02binary", "x.bin", "Т", dry_run=True)
        with pytest.raises(ValidationError):
            await door_ingest.import_file(db, b"a;b\n1;2", "x.csv", "Т", dry_run=True)

    async def test_the_route_needs_manage_system(self, client, make_worker, auth_cookie):
        worker = await make_worker()
        response = await client.post(
            "/api/v1/hik/events/import",
            files={"file": ("e.csv", _csv([]), "text/csv")},
            headers=auth_cookie(worker),
        )
        assert response.status_code == 403

    async def test_the_route_dry_runs_by_default(self, client, make_worker, auth_cookie):
        director = await make_worker(role="super_admin")
        content = _csv([["R-1", "Хтось", "19.10.2026 07:52:11", "Вхід 1", ""]])
        response = await client.post(
            "/api/v1/hik/events/import",
            files={"file": ("e.csv", content, "text/csv")},
            headers=auth_cookie(director),
        )
        assert response.status_code == 200
        data = response.json()["data"]
        assert data["dry_run"] is True
        assert data["rows"] == 1
        assert data["inserted"] == 0


# ===========================================================================
# The relink
# ===========================================================================


@pytest.mark.asyncio
@pytest.mark.db
async def test_the_relink_fills_the_person_and_the_day(db, make_worker):
    worker = await make_worker()
    moment = datetime(2026, 10, 19, 8, 0, tzinfo=KYIV_TZ)
    db.add(DoorEvent(source="manual", external_id="RL-1", occurred_at=moment, hik_person_id="RL"))
    await db.flush()
    assert await door_ingest.relink_door_events(db) == 0

    db.add(HikPerson(worker_id=worker.id, hik_person_id="RL", hik_code="E9990031"))
    await db.flush()
    assert await door_ingest.relink_door_events(db) == 1
    (row,) = await _events(db, external_id="RL-1")
    assert row.worker_id == worker.id
    assert (
        await db.execute(
            select(func.count()).where(
                PresenceDay.worker_id == worker.id, PresenceDay.day == moment.date()
            )
        )
    ).scalar_one() == 1


# ===========================================================================
# The poll
# ===========================================================================


@pytest.mark.asyncio
@pytest.mark.db
class TestPoll:
    async def test_pending_is_one_state_and_no_rows(self, db, shared_session):
        await redis_client.delete(door_ingest.POLL_STATE_KEY)

        class Pending:
            async def list_events(self, since, until):
                raise HikContractPending(door_event_source.LIST_EVENTS)

            async def register_webhook(self, url, secret):
                raise HikContractPending(door_event_source.REGISTER_WEBHOOK)

        before = (await db.execute(select(func.count()).select_from(DoorEvent))).scalar_one()
        result = await door_ingest.poll_events(Pending())
        assert result.inserted == 0
        state = json.loads(await redis_client.get(door_ingest.POLL_STATE_KEY))
        assert state["state"] == "pending"
        after = (await db.execute(select(func.count()).select_from(DoorEvent))).scalar_one()
        assert after == before

    async def test_records_land_once_and_move_the_watermark(self, db, shared_session):
        newest = now_kyiv().replace(microsecond=0) - timedelta(minutes=1)
        source = door_event_source.FakeDoorEventSource(
            records=[
                {**SKETCH, "eventId": "POLL-1", "eventTime": newest.isoformat()},
                {
                    **SKETCH,
                    "eventId": "POLL-2",
                    "eventTime": (newest - timedelta(hours=1)).isoformat(),
                },
            ]
        )
        first = await door_ingest.poll_events(source)
        second = await door_ingest.poll_events(source)
        assert first.inserted == 2
        assert second.inserted == 0
        settings = await db.get(HikSettings, 1, populate_existing=True)
        assert settings is not None
        assert settings.events_since == newest - door_ingest.WATERMARK_OVERLAP
        # The second call asked from the watermark, not from a day back.
        assert source.calls[1][0] == newest - door_ingest.WATERMARK_OVERLAP

    async def test_a_database_error_reraises(self, shared_session, monkeypatch):
        async def broken(*args, **kwargs):
            raise RuntimeError("БД недоступна (тестова аварія)")

        monkeypatch.setattr(door_ingest, "ingest_records", broken)
        source = door_event_source.FakeDoorEventSource(records=[SKETCH])
        with pytest.raises(RuntimeError):
            await door_ingest.poll_events(source)

    async def test_the_suite_never_holds_a_real_source(self):
        assert isinstance(door_event_source.source_factory(), door_event_source.FakeDoorEventSource)

    async def test_the_real_source_is_pending_until_the_guide(self):
        real = door_event_source.HikDoorEventSource("k", "s")
        with pytest.raises(HikContractPending):
            await real.list_events(now_kyiv(), now_kyiv())
        with pytest.raises(HikContractPending):
            await real.register_webhook("https://x.invalid", "s")


# ===========================================================================
# The constraints
# ===========================================================================


@pytest.mark.asyncio
@pytest.mark.db
@pytest.mark.parametrize(
    ("sql", "name"),
    [
        (
            "INSERT INTO door_events (source, occurred_at) VALUES ('fax', now())",
            "ck_door_events_source",
        ),
        (
            "INSERT INTO door_events (source, occurred_at, direction) "
            "VALUES ('manual', now(), 'sideways')",
            "ck_door_events_direction",
        ),
        (
            "INSERT INTO door_events (source, occurred_at, payload) "
            "VALUES ('manual', now(), jsonb_build_object('x', repeat('a', 5000)))",
            "ck_door_events_payload_size",
        ),
        (
            "INSERT INTO presence_days (worker_id, day, first_in, events_count, status) "
            "SELECT id, current_date, now(), 1, 'maybe' FROM workers LIMIT 1",
            "ck_presence_days_status",
        ),
    ],
)
async def test_the_checks_refuse_with_their_sentence(db, make_worker, sql, name):
    await make_worker()
    nested = await db.begin_nested()
    with pytest.raises(IntegrityError) as refusal:
        await db.execute(text(sql))
    await nested.rollback()
    assert name in str(refusal.value)
    assert CONSTRAINT_MESSAGES[name]


@pytest.mark.asyncio
@pytest.mark.db
async def test_two_synced_namesakes_link_neither(db, make_worker):
    # The «ХК-6» review: the name index used to keep whichever came last.
    first = await make_worker(full_name="Шевченко Олег")
    second = await make_worker(full_name="Шевченко Олег")
    db.add(HikPerson(worker_id=first.id, synced_name="Шевченко Олег", hik_code="E9990031"))
    db.add(HikPerson(worker_id=second.id, synced_name="Шевченко Олег", hik_code="E9990032"))
    await db.flush()
    content = _csv(
        [
            ["", "Шевченко Олег", "2026-10-19 08:00:00", "Вхід 1", ""],
            ["", "шевченко олег", "2026-10-19 17:00:00", "Вхід 1", ""],
        ]
    )
    dry = await door_ingest.import_file(db, content, "export.csv", "Тест", dry_run=True)
    assert (dry.ambiguous, dry.by_name, dry.unknown) == (2, 0, 0)
    assert "однакові імена: 2 рядки не пов'язано" in dry.message
    wrote = await door_ingest.import_file(db, content, "export.csv", "Тест", dry_run=False)
    assert wrote.inserted == 2
    assert {r.worker_id for r in await _events(db, source="import")} == {None}


@pytest.mark.asyncio
@pytest.mark.db
async def test_the_same_external_id_twice_is_one_row(db):
    moment = datetime.combine(today_kyiv(), time(8, 0), tzinfo=KYIV_TZ)
    event = parser.ParsedEvent(occurred_at=moment, external_id="DUP-1")
    one = await door_ingest.insert_events(db, "poll", [(event, None), (event, None)])
    two = await door_ingest.insert_events(db, "poll", [(event, None)])
    assert (one.inserted, two.inserted) == (1, 0)
    assert len(await _events(db, external_id="DUP-1")) == 1
