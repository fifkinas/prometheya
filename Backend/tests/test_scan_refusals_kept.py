"""
Refusals kept («КЯ-2», 25.10.2026): every refusal of the three station doors is
a row of `scan_refusals`, for good, with the table, whoever held it, the serial
or the text a scanner typed, the door, the class and the sentence.

The owner asked to see who keeps scanning what the line refuses; the Redis
counter of «СК-2» forgets the person by design and the week by design. The row
must never cost the station its answer: Redis down still keeps it, the
database down still answers the scan exactly as before.
"""

import uuid
from datetime import timedelta

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy import text as sa_text

import core.security
import services.production_service as production
from api.routers import production_reads
from api.routers.production import _scan_rate
from core.permissions import Permission
from core.redis_client import redis_client
from core.security import create_kiosk_token
from core.serials import mint_serial
from core.stealth import HIDDEN_NAME
from core.timeutils import now_kyiv, today_kyiv
from database.models import (
    BatteryConfig,
    BatteryUnit,
    ErasedLabel,
    ScanRefusal,
    StageEvent,
    StageEventCorrection,
    Workplace,
    WorkplaceBinding,
)
from services import production_reads as production_reads_service
from services import scan_refusals
from services.worker_badges import BADGE_REFUSED
from services.ws_manager import manager

pytestmark = pytest.mark.db

API = "/api/v1/production"
STATION_BADGE = "/api/v1/auth/station-badge"
REFUSALS = f"{API}/refusals"
KIOSK_PASSWORD = "відмови-назавжди"


@pytest.fixture(autouse=True)
def quiet_topics(monkeypatch):
    async def swallow(topic: str, reason: str) -> None:
        return None

    monkeypatch.setattr(manager, "notify_topic", swallow)


@pytest.fixture(autouse=True)
def kiosk_password(monkeypatch):
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", KIOSK_PASSWORD)


@pytest_asyncio.fixture(autouse=True)
async def clean_counts():
    """Every rate bucket these doors spend, per test: the suite shares one Redis."""

    async def wipe() -> None:
        for prefix in (
            "scan_refusals:*",
            "scan_refusals_kept:*",
            "rl:production_scan*",
            "rl:station_badge*",
            "rl:scan_refusals_report*",
            "rl:productivity*",
        ):
            async for key in redis_client.scan_iter(prefix):
                await redis_client.delete(key)

    await wipe()
    yield
    await wipe()


def station() -> dict:
    return {"Cookie": f"kiosk_token={create_kiosk_token()}"}


async def make_workplace(db, kind: str | None = "welding") -> Workplace:
    workplace = Workplace(
        code=f"k_{uuid.uuid4().hex[:10]}",
        station_kind=kind,
        label_uk=f"Стіл {uuid.uuid4().hex[:4]}",
    )
    db.add(workplace)
    await db.flush()
    return workplace


async def make_unit(db, *, stage: str) -> BatteryUnit:
    battery = BatteryConfig(name=f"PRO-KR-{uuid.uuid4().hex[:8]}", norm=1)
    db.add(battery)
    await db.flush()
    n = (await db.execute(sa_text("SELECT nextval('battery_unit_serial_seq')"))).scalar_one()
    unit = BatteryUnit(
        serial=mint_serial(int(n)),
        battery_id=battery.id,
        current_stage=stage,
        rework_pass=1,
        created_at=now_kyiv(),
    )
    db.add(unit)
    await db.flush()
    return unit


async def seat(db, workplace: Workplace, worker) -> None:
    db.add(WorkplaceBinding(workplace_id=workplace.id, worker_id=worker.id, bound_at=now_kyiv()))
    await db.flush()


async def rows_at(db, workplace: Workplace) -> list[ScanRefusal]:
    # The rows were written by the refusal's own session, so nothing of them
    # sits in this one's identity map yet.
    code = workplace.code
    return list(
        (
            await db.execute(
                select(ScanRefusal)
                .where(ScanRefusal.workplace_code == code)
                .order_by(ScanRefusal.id)
            )
        )
        .scalars()
        .all()
    )


# --------------------------------------------------------------------------
# The write, door by door
# --------------------------------------------------------------------------


async def test_a_wrong_stage_scan_is_kept_with_the_holder_the_pack_and_the_sentence(
    client, db, make_worker
):
    table = await make_workplace(db, "welding")
    welder = await make_worker(full_name="Мельник Ігор")
    await seat(db, table, welder)
    unit = await make_unit(db, stage="printed")
    await db.commit()

    resp = await client.post(
        f"{API}/scan",
        json={"serial": unit.serial, "workplace_code": table.code, "source": "handheld"},
        headers=station(),
    )

    assert resp.status_code == 409 and resp.json()["detail"] == production.NOT_ASSEMBLED
    [row] = await rows_at(db, table)
    assert (row.route, row.reason, row.detail) == ("scan", "stage", production.NOT_ASSEMBLED)
    assert (row.workplace_id, row.workplace_code) == (table.id, table.code)
    assert (row.worker_id, row.worker_name) == (welder.id, "Мельник Ігор")
    assert (row.unit_id, row.serial, row.scanned_text) == (unit.id, unit.serial, None)
    assert row.source == "handheld"


async def test_a_verdict_refused_at_testing_is_kept_on_its_door(client, db):
    table = await make_workplace(db, "testing")
    unit = await make_unit(db, stage="welded")
    await db.commit()

    resp = await client.post(
        f"{API}/test-result",
        json={"serial": unit.serial, "workplace_code": table.code, "verdict": "ok"},
        headers=station(),
    )

    assert resp.status_code == 409
    [row] = await rows_at(db, table)
    assert (row.route, row.reason, row.unit_id, row.source) == (
        "test-result",
        "stage",
        unit.id,
        None,
    )


async def test_a_floor_defect_refused_is_kept_as_well_as_counted(client, db):
    """«КЯ-10» (F4): `/production/defect` was counted and not kept -- 4 against 2."""
    table = await make_workplace(db, "testing")
    unit = await make_unit(db, stage="soldered")
    await db.commit()

    resp = await client.post(
        f"{API}/defect",
        json={"serial": unit.serial, "workplace_code": table.code},
        headers=station(),
    )

    assert resp.status_code == 409
    assert resp.json()["detail"] == production.FLOOR_DEFECT_AT_TESTING
    [row] = await rows_at(db, table)
    assert (row.route, row.reason, row.unit_id) == ("scan", "stage", unit.id)
    counted = (await scan_refusals.read([table.code]))[table.code]
    assert counted["total"] == 1


def test_the_floor_defect_door_is_named_and_the_phones_is_not_a_station_door():
    assert scan_refusals.route_of("/api/v1/production/defect") == scan_refusals.ROUTE_SCAN
    assert scan_refusals.route_of("/api/v1/production/scan") == scan_refusals.ROUTE_SCAN
    assert scan_refusals.route_of("/api/v1/production/test-result") == scan_refusals.ROUTE_TEST
    assert scan_refusals.route_of("/api/v1/production/units") is None


async def test_a_free_table_keeps_no_person(client, db):
    table = await make_workplace(db, "welding")
    unit = await make_unit(db, stage="printed")
    await db.commit()

    await client.post(
        f"{API}/scan", json={"serial": unit.serial, "workplace_code": table.code}, headers=station()
    )

    [row] = await rows_at(db, table)
    assert (row.worker_id, row.worker_name) == (None, None)
    # The scan door's own default, as the body schema has it.
    assert row.source == "station"


async def test_a_malformed_serial_is_kept_as_the_text_and_never_as_a_serial(client, db):
    table = await make_workplace(db, "welding")
    await db.commit()

    resp = await client.post(
        f"{API}/scan",
        json={"serial": "  https://svarog.net.ua/w/k_x  ", "workplace_code": table.code},
        headers=station(),
    )

    assert resp.status_code == 422
    [row] = await rows_at(db, table)
    assert (row.reason, row.serial, row.unit_id) == ("label", None, None)
    assert row.scanned_text == "https://svarog.net.ua/w/k_x"


async def test_an_unknown_ten_digits_is_a_serial_with_no_pack(client, db):
    table = await make_workplace(db, "welding")
    await db.commit()
    nobody = mint_serial(987_654_321)

    await client.post(
        f"{API}/scan", json={"serial": nobody, "workplace_code": table.code}, headers=station()
    )

    [row] = await rows_at(db, table)
    assert (row.reason, row.serial, row.unit_id, row.scanned_text) == ("label", nobody, None, None)


async def test_a_dead_badge_is_kept_with_no_serial_and_no_badge_text(client, db, make_worker):
    table = await make_workplace(db, "welding")
    holder = await make_worker(full_name="Коваль Олена")
    await seat(db, table, holder)
    await db.commit()
    token = "1234567890123456789012345"

    resp = await client.post(
        STATION_BADGE, json={"code": token, "workplace_code": table.code}, headers=station()
    )

    assert resp.status_code == 401 and resp.json()["detail"] == BADGE_REFUSED
    [row] = await rows_at(db, table)
    assert (row.route, row.reason, row.serial, row.scanned_text) == (
        "station-badge",
        "badge",
        None,
        None,
    )
    assert row.worker_id == holder.id
    assert token not in row.detail


async def test_a_burst_the_limiter_stops_is_kept_as_rate(client, db, monkeypatch):
    monkeypatch.setattr(_scan_rate.dependency, "limit", 1)
    table = await make_workplace(db, "welding")
    unit = await make_unit(db, stage="printed")
    await db.commit()
    body = {"serial": unit.serial, "workplace_code": table.code}

    await client.post(f"{API}/scan", json=body, headers=station())
    limited = await client.post(f"{API}/scan", json=body, headers=station())

    assert limited.status_code == 429
    assert [(r.reason, r.unit_id) for r in await rows_at(db, table)] == [
        ("stage", unit.id),
        ("rate", unit.id),
    ]


async def test_redis_down_still_keeps_the_row(client, db, monkeypatch):
    def broken(*args, **kwargs):
        raise ConnectionError("redis is gone")

    table = await make_workplace(db, "welding")
    unit = await make_unit(db, stage="printed")
    await db.commit()
    monkeypatch.setattr(scan_refusals.redis_client, "pipeline", broken)

    resp = await client.post(
        f"{API}/scan", json={"serial": unit.serial, "workplace_code": table.code}, headers=station()
    )

    assert resp.status_code == 409 and resp.json()["detail"] == production.NOT_ASSEMBLED
    assert len(await rows_at(db, table)) == 1


async def test_the_database_down_leaves_the_stations_answer_as_it_was(client, db, monkeypatch):
    table = await make_workplace(db, "welding")
    unit = await make_unit(db, stage="printed")
    await db.commit()

    def unreachable():
        raise ConnectionError("the database is gone")

    monkeypatch.setattr(scan_refusals, "open_session", unreachable)

    resp = await client.post(
        f"{API}/scan", json={"serial": unit.serial, "workplace_code": table.code}, headers=station()
    )

    assert resp.status_code == 409 and resp.json()["detail"] == production.NOT_ASSEMBLED
    assert await rows_at(db, table) == []
    # The counter beside it is untouched by the failed row.
    assert (await scan_refusals.read([table.code]))[table.code]["by_reason"] == {"stage": 1}


async def test_an_accepted_scan_keeps_nothing(client, db):
    table = await make_workplace(db, "welding")
    unit = await make_unit(db, stage="assembled")
    await db.commit()

    ok = await client.post(
        f"{API}/scan", json={"serial": unit.serial, "workplace_code": table.code}, headers=station()
    )

    assert ok.status_code == 200, ok.text
    assert await rows_at(db, table) == []


@pytest.mark.parametrize(
    "scanned, shape",
    [
        # A badge's token scanned at a table instead of the badge reader.
        ("1234567890123456789012345", "25 зн.: 12…45"),
        # The tablet's login QR, scanned by the wrong device.
        (
            "https://svarog.net.ua/?session=3f2a9c1e-77b0-4d5e-9a1f-0c8e2b6d4a19",
            "67 зн.: ht…19",
        ),
        ("x" * 30 + "QzR8" + "y" * 166, "200 зн.: xx…yy"),
        ("abc", "3 зн."),
    ],
)
async def test_what_was_scanned_is_kept_only_as_its_shape(client, db, scanned, shape):
    table = await make_workplace(db, "welding")
    await db.commit()

    resp = await client.post(
        f"{API}/scan", json={"serial": scanned, "workplace_code": table.code}, headers=station()
    )

    assert resp.status_code == 422
    [row] = await rows_at(db, table)
    assert (row.serial, row.scanned_text) == (None, shape)
    assert scanned not in row.detail


async def test_fifty_throttled_hits_keep_one_rate_row(client, db, monkeypatch):
    monkeypatch.setattr(_scan_rate.dependency, "limit", 1)
    table = await make_workplace(db, "welding")
    unit = await make_unit(db, stage="printed")
    await db.commit()
    body = {"serial": unit.serial, "workplace_code": table.code}

    await client.post(f"{API}/scan", json=body, headers=station())
    limited = [
        (await client.post(f"{API}/scan", json=body, headers=station())).status_code
        for _ in range(50)
    ]

    assert limited == [429] * 50
    assert [r.reason for r in await rows_at(db, table)].count("rate") == 1
    counted = await scan_refusals.read([table.code])
    assert counted[table.code]["by_reason"]["rate"] == 50


# --------------------------------------------------------------------------
# The read
# --------------------------------------------------------------------------


async def _refusal(db, table, *, worker=None, reason="stage", at=None, serial=None, unit=None):
    row = ScanRefusal(
        at=at or now_kyiv(),
        workplace_id=table.id,
        workplace_code=table.code,
        worker_id=worker.id if worker is not None else None,
        worker_name=worker.full_name if worker is not None else None,
        unit_id=unit.id if unit is not None else None,
        serial=serial or (unit.serial if unit is not None else None),
        route="scan",
        reason=reason,
        detail="Речення станції",
        source="station",
    )
    db.add(row)
    await db.flush()
    return row


async def test_the_period_read_has_rows_newest_first_and_totals_by_person_and_table(
    client, db, make_worker, auth_cookie
):
    boss = await make_worker(role="super_admin", tg_chat_id="5420101")
    table = await make_workplace(db, "welding")
    other = await make_workplace(db, "soldering")
    # Same post, so the name decides: «Андрієнко» before «Шевчук» (invariant 28),
    # whatever their totals.
    first = await make_worker(full_name="Андрієнко Ганна")
    second = await make_worker(full_name="Шевчук Петро")
    await _refusal(db, table, worker=second, reason="duplicate", at=now_kyiv() - timedelta(hours=3))
    await _refusal(db, table, worker=second, reason="duplicate", at=now_kyiv() - timedelta(hours=2))
    await _refusal(db, other, worker=second, reason="stage", at=now_kyiv() - timedelta(hours=1))
    await _refusal(db, table, worker=first, reason="label", at=now_kyiv() - timedelta(minutes=30))
    await _refusal(db, other, reason="stage", at=now_kyiv() - timedelta(minutes=10))
    await db.commit()
    day = today_kyiv().isoformat()

    resp = await client.get(REFUSALS, params={"start": day, "end": day}, headers=auth_cookie(boss))

    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    mine = [r for r in data["rows"] if r["workplace_code"] in (table.code, other.code)]
    assert len(mine) == 5
    assert [r["at"] for r in mine] == sorted((r["at"] for r in mine), reverse=True)
    assert mine[0]["worker_name"] is None and mine[0]["workplace_label"] == other.label_uk
    people = [p for p in data["by_person"] if p["worker_id"] in (first.id, second.id, None)]
    assert [p["worker_id"] for p in people][-1] is None  # the free table, last
    named = [p for p in people if p["worker_id"] is not None]
    assert [p["worker_name"] for p in named] == ["Андрієнко Ганна", "Шевчук Петро"]
    assert named[1]["total"] == 3
    assert named[1]["by_reason"] == {"duplicate": 2, "stage": 1}
    tables = {t["workplace_code"]: t for t in data["by_table"]}
    assert tables[table.code]["total"] == 3 and tables[other.code]["total"] == 2


async def test_the_filters_narrow_the_rows_and_the_totals(client, db, make_worker, auth_cookie):
    boss = await make_worker(role="super_admin", tg_chat_id="5420102")
    table = await make_workplace(db, "welding")
    person = await make_worker(full_name="Бондар Іван")
    await _refusal(db, table, worker=person, reason="duplicate")
    await _refusal(db, table, worker=person, reason="stage")
    await _refusal(db, table, reason="stage")
    await db.commit()
    day = today_kyiv().isoformat()

    by_person = (
        await client.get(
            REFUSALS,
            params={"start": day, "end": day, "worker_id": person.id},
            headers=auth_cookie(boss),
        )
    ).json()["data"]
    by_class = (
        await client.get(
            REFUSALS,
            params={"start": day, "end": day, "workplace_id": table.id, "reason": "stage"},
            headers=auth_cookie(boss),
        )
    ).json()["data"]

    assert by_person["total"] == 2
    assert [p["worker_id"] for p in by_person["by_person"]] == [person.id]
    assert by_class["total"] == 2 and {r["reason"] for r in by_class["rows"]} == {"stage"}


async def test_a_period_past_the_cap_reversed_or_an_unknown_class_is_refused_in_words(
    client, make_worker, auth_cookie
):
    boss = await make_worker(role="super_admin", tg_chat_id="5420103")
    today = today_kyiv()

    wide = await client.get(
        REFUSALS,
        params={"start": (today - timedelta(days=120)).isoformat(), "end": today.isoformat()},
        headers=auth_cookie(boss),
    )
    reversed_ = await client.get(
        REFUSALS,
        params={"start": today.isoformat(), "end": (today - timedelta(days=1)).isoformat()},
        headers=auth_cookie(boss),
    )
    unknown = await client.get(
        REFUSALS,
        params={"start": today.isoformat(), "end": today.isoformat(), "reason": "cheat"},
        headers=auth_cookie(boss),
    )

    assert wide.status_code == 413 and wide.json()["detail"] == scan_refusals.PERIOD_TOO_LONG
    assert reversed_.status_code == 422
    assert reversed_.json()["detail"] == scan_refusals.PERIOD_REVERSED
    assert unknown.status_code == 422 and unknown.json()["detail"] == scan_refusals.UNKNOWN_REASON


async def test_the_read_needs_view_production(client, make_worker, auth_cookie):
    worker = await make_worker()

    resp = await client.get(REFUSALS, headers=auth_cookie(worker))

    assert resp.status_code in (401, 403)


async def test_the_workbook_is_one_sheet_named_in_ukrainian(client, db, make_worker, auth_cookie):
    import io

    import openpyxl

    boss = await make_worker(role="super_admin", tg_chat_id="5420104")
    table = await make_workplace(db, "welding")
    person = await make_worker(full_name="Гнатюк Юлія")
    await _refusal(db, table, worker=person, reason="duplicate")
    await _refusal(db, table, reason="label")
    await db.commit()
    day = today_kyiv().isoformat()

    resp = await client.get(
        f"{REFUSALS}.xlsx",
        params={"start": day, "end": day, "workplace_id": table.id},
        headers=auth_cookie(boss),
    )

    assert resp.status_code == 200, resp.text
    assert "filename*=" in resp.headers["content-disposition"]
    book = openpyxl.load_workbook(io.BytesIO(resp.content))
    assert book.sheetnames == ["Відмови сканування"]
    sheet = book["Відмови сканування"]
    assert [c.value for c in sheet[1]][:5] == ["Час", "Стіл", "Людина", "Номер або текст", "Клас"]
    people = sorted(sheet.cell(row=r, column=3).value for r in (2, 3))
    assert people == ["Гнатюк Юлія", scan_refusals.FREE_TABLE]
    assert {sheet.cell(row=r, column=5).value for r in (2, 3)} == {"дублікат", "хибний номер"}


async def test_the_person_card_carries_the_refusals_line(client, db, make_worker, auth_cookie):
    boss = await make_worker(role="super_admin", tg_chat_id="5420105")
    table = await make_workplace(db, "welding")
    person = await make_worker(full_name="Литвин Марко")
    await _refusal(db, table, worker=person, reason="stage")
    await _refusal(db, table, worker=person, reason="duplicate")
    await _refusal(db, table, worker=person, reason="duplicate")
    await db.commit()
    day = today_kyiv().isoformat()

    resp = await client.get(
        f"{API}/people/{person.id}/productivity",
        params={"start": day, "end": day},
        headers=auth_cookie(boss),
    )

    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["refusals"] == {
        "total": 3,
        "by_reason": {"duplicate": 2, "stage": 1},
    }


async def test_the_timeline_carries_the_packs_own_refusals(client, db, make_worker, auth_cookie):
    boss = await make_worker(role="super_admin", tg_chat_id="5420106")
    table = await make_workplace(db, "welding")
    unit = await make_unit(db, stage="printed")
    elsewhere = await make_unit(db, stage="printed")
    await _refusal(db, table, unit=unit, reason="stage")
    await _refusal(db, table, unit=elsewhere, reason="stage")
    await db.commit()

    data = (
        await client.get(f"{API}/units/{unit.serial}/timeline", headers=auth_cookie(boss))
    ).json()["data"]

    assert [(r["serial"], r["reason"]) for r in data["refusals"]] == [(unit.serial, "stage")]
    assert data["refusals"][0]["workplace_label"] == table.label_uk


async def test_one_persons_refusals_need_view_all_logs_and_the_board_does_not(
    client, db, make_worker, auth_cookie, monkeypatch
):
    viewer = await make_worker(role="super_admin", tg_chat_id="5420107")
    await db.commit()

    def production_only(user):
        return [Permission.VIEW_PRODUCTION]

    monkeypatch.setattr(core.security, "permissions_for", production_only)
    monkeypatch.setattr(production_reads, "permissions_for", production_only)

    board = await client.get(REFUSALS, headers=auth_cookie(viewer))
    person = await client.get(
        REFUSALS, params={"worker_id": viewer.id}, headers=auth_cookie(viewer)
    )
    sheet = await client.get(
        f"{REFUSALS}.xlsx", params={"worker_id": viewer.id}, headers=auth_cookie(viewer)
    )

    assert board.status_code == 200, board.text
    assert person.status_code == 403
    assert person.json()["detail"] == production_reads.REFUSALS_PERSON_RIGHT
    assert sheet.status_code == 403


# --------------------------------------------------------------------------
# Stealth («КЯ-10»): a hidden person is «приховано» below the stealth gate
# --------------------------------------------------------------------------


async def _stealth_case(db, make_worker):
    """A hidden welder and a visible one at one table today, and the two readers."""
    stranger = await make_worker(role="sub_admin", tg_chat_id="5420201")
    boss = await make_worker(role="shift_lead", tg_chat_id="5420202")
    table = await make_workplace(db, "welding")
    hidden = await make_worker(full_name="Тихий Остап", is_hidden=True)
    seen = await make_worker(full_name="Видний Павло")
    unit = await make_unit(db, stage="printed")
    row = await _refusal(db, table, worker=hidden, reason="duplicate", unit=unit)
    row.detail = "Цей номер уже відсканований на цьому етапі о 10:14, Тихий Остап."
    await _refusal(db, table, worker=hidden, reason="stage")
    await _refusal(db, table, worker=seen, reason="stage")
    await db.commit()
    return stranger, boss, table, hidden, seen, unit


async def test_the_period_read_masks_a_hidden_person_below_the_gate(
    client, db, make_worker, auth_cookie
):
    stranger, boss, table, hidden, seen, _ = await _stealth_case(db, make_worker)
    day = today_kyiv().isoformat()
    params = {"start": day, "end": day, "workplace_id": table.id}

    masked = (await client.get(REFUSALS, params=params, headers=auth_cookie(stranger))).json()
    shown = (await client.get(REFUSALS, params=params, headers=auth_cookie(boss))).json()

    rows = masked["data"]["rows"]
    assert {r["worker_name"] for r in rows} == {HIDDEN_NAME, "Видний Павло"}
    assert hidden.id not in {r["worker_id"] for r in rows}
    assert all("Тихий" not in r["detail"] for r in rows)
    people = masked["data"]["by_person"]
    assert [(p["worker_id"], p["worker_name"], p["total"]) for p in people] == [
        (seen.id, "Видний Павло", 1),
        (None, HIDDEN_NAME, 2),
    ]
    assert "Тихий Остап" not in str(masked)
    # The supervisor reads the names as they are.
    assert {r["worker_name"] for r in shown["data"]["rows"]} == {"Тихий Остап", "Видний Павло"}
    assert hidden.id in {p["worker_id"] for p in shown["data"]["by_person"]}


async def test_the_workbook_masks_a_hidden_person_below_the_gate(
    client, db, make_worker, auth_cookie
):
    import io

    import openpyxl

    stranger, _, table, _, _, _ = await _stealth_case(db, make_worker)
    day = today_kyiv().isoformat()

    resp = await client.get(
        f"{REFUSALS}.xlsx",
        params={"start": day, "end": day, "workplace_id": table.id},
        headers=auth_cookie(stranger),
    )

    assert resp.status_code == 200, resp.text
    sheet = openpyxl.load_workbook(io.BytesIO(resp.content))["Відмови сканування"]
    cells = [str(c.value) for line in sheet.iter_rows(min_row=2) for c in line]
    assert not any("Тихий" in cell for cell in cells)
    people = sorted(sheet.cell(row=r, column=3).value for r in (2, 3, 4))
    assert people == ["Видний Павло", HIDDEN_NAME, HIDDEN_NAME]


async def test_the_timeline_masks_a_hidden_person_below_the_gate(
    client, db, make_worker, auth_cookie
):
    stranger, boss, _, hidden, _, unit = await _stealth_case(db, make_worker)
    url = f"{API}/units/{unit.serial}/timeline"

    [masked] = (await client.get(url, headers=auth_cookie(stranger))).json()["data"]["refusals"]
    [shown] = (await client.get(url, headers=auth_cookie(boss))).json()["data"]["refusals"]

    assert (masked["worker_id"], masked["worker_name"]) == (None, HIDDEN_NAME)
    assert "Тихий" not in masked["detail"] and HIDDEN_NAME in masked["detail"]
    assert (shown["worker_id"], shown["worker_name"]) == (hidden.id, "Тихий Остап")


async def test_the_timelines_events_corrections_and_label_mask_a_hidden_person(
    client, db, make_worker, auth_cookie
):
    """Every person the pack's history names, not only its refusals («КЯ-10»).

    The event a hidden welder holds, a correction from, to and by him with
    his name in its reason, who printed and who binned the label: below the
    gate none of his ids or his name comes back; above it all of them do.
    """
    stranger, boss, table, hidden, seen, unit = await _stealth_case(db, make_worker)
    unit.created_by_id = hidden.id
    unit.current_stage = "discarded"
    unit.discarded_at = now_kyiv()
    unit.discarded_by_name = hidden.full_name
    event = StageEvent(
        unit_id=unit.id,
        stage="welded",
        worker_id=hidden.id,
        workplace_id=table.id,
        scanned_at=now_kyiv(),
        source="station",
    )
    db.add(event)
    await db.flush()
    db.add(
        StageEventCorrection(
            event_id=event.id,
            from_worker_id=seen.id,
            from_worker_name=seen.full_name,
            to_worker_id=hidden.id,
            to_worker_name=hidden.full_name,
            reason="Варив Тихий Остап, не Павло",
            corrected_at=now_kyiv(),
            corrected_by_id=hidden.id,
            corrected_by_name=hidden.full_name,
        )
    )
    await db.commit()
    url = f"{API}/units/{unit.serial}/timeline"

    masked_resp = await client.get(url, headers=auth_cookie(stranger))
    shown_resp = await client.get(url, headers=auth_cookie(boss))

    assert masked_resp.status_code == 200, masked_resp.text
    masked = masked_resp.json()["data"]
    [step] = masked["events"]
    assert (step["worker_id"], step["worker_name"]) == (None, HIDDEN_NAME)
    [fix] = step["corrections"]
    assert fix["from_worker_name"] == "Видний Павло"
    assert fix["to_worker_name"] == HIDDEN_NAME
    assert fix["corrected_by_name"] == HIDDEN_NAME
    assert fix["reason"] == f"Варив {HIDDEN_NAME}, не Павло"
    assert masked["unit"]["printed_by_name"] == HIDDEN_NAME
    assert masked["unit"]["discarded_by_name"] == HIDDEN_NAME
    assert "Тихий" not in str(masked)
    assert hidden.id not in [step["worker_id"]] + [r["worker_id"] for r in masked["refusals"]]

    assert shown_resp.status_code == 200, shown_resp.text
    shown = shown_resp.json()["data"]
    [step] = shown["events"]
    assert (step["worker_id"], step["worker_name"]) == (hidden.id, "Тихий Остап")
    [fix] = step["corrections"]
    assert (fix["to_worker_name"], fix["corrected_by_name"]) == ("Тихий Остап", "Тихий Остап")
    assert fix["reason"] == "Варив Тихий Остап, не Павло"
    assert shown["unit"]["printed_by_name"] == "Тихий Остап"
    assert shown["unit"]["discarded_by_name"] == "Тихий Остап"


async def test_an_erased_labels_tombstone_masks_a_hidden_person(db, make_worker):
    stranger, boss, _, hidden, _, unit = await _stealth_case(db, make_worker)
    serial = mint_serial(
        int((await db.execute(sa_text("SELECT nextval('battery_unit_serial_seq')"))).scalar_one())
    )
    at = now_kyiv()
    db.add(
        ErasedLabel(
            serial=serial,
            battery_id=unit.battery_id,
            battery_name="PRO-KR-test",
            printed_at=at,
            printed_by_id=hidden.id,
            printed_by_name=hidden.full_name,
            discarded_at=at,
            discarded_by_name=hidden.full_name,
            erased_at=at,
            erased_by_name=hidden.full_name,
        )
    )
    await db.flush()

    masked = await production_reads_service.unit_timeline(db, serial, stranger)
    shown = await production_reads_service.unit_timeline(db, serial, boss)

    names = ("printed_by_name", "discarded_by_name", "erased_by_name")
    assert [masked["erased"][key] for key in names] == [HIDDEN_NAME] * 3
    assert [shown["erased"][key] for key in names] == ["Тихий Остап"] * 3


async def test_a_hidden_reader_reads_his_own_name(db, make_worker):
    reader = await make_worker(role="sub_admin", tg_chat_id="5420203", is_hidden=True)
    table = await make_workplace(db, "welding")
    await _refusal(db, table, worker=reader, reason="stage")
    await db.flush()
    day = today_kyiv()

    data = await scan_refusals.period(db, day, day, viewer=reader, workplace_id=table.id)
    nobody = await scan_refusals.period(db, day, day, workplace_id=table.id)

    assert [r["worker_name"] for r in data["rows"]] == [reader.full_name]
    assert [r["worker_name"] for r in nobody["rows"]] == [HIDDEN_NAME]
