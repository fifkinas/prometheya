"""
Refusals counted («СК-2», 05.10.2026): every 4xx of the three station doors is
one count under its table, its day and its class.

The class comes from the sentence the route answered with, never the sentence
itself: the key holds the date, the table's code and the class, and nothing a
person scanned. What is not counted is pinned as carefully as what is -- the
STATION gate's refusals come before the counter, an unknown table has no card,
and a 5xx is the server's.
"""

import uuid
from datetime import date, datetime, timedelta

import pytest
import pytest_asyncio
from sqlalchemy import text as sa_text

import services.production_service as production
from api.routers.production import _scan_rate
from core.redis_client import redis_client
from core.security import create_kiosk_token
from core.serials import mint_serial
from core.timeutils import KYIV_TZ, now_kyiv
from database.models import BatteryConfig, BatteryUnit, StationTablet, Workplace
from services import scan_refusals
from services.worker_badges import BADGE_REFUSED
from services.ws_manager import manager

pytestmark = pytest.mark.db

API = "/api/v1/production"
STATION_BADGE = "/api/v1/auth/station-badge"
DEVICES = "/api/v1/admin/devices"
RECONCILE = "/api/v1/production/reconcile"
WAN = {"X-Forwarded-For": "203.0.113.7"}
KIOSK_PASSWORD = "відмови-тест"
NOON = datetime(2026, 10, 5, 12, 0, tzinfo=KYIV_TZ)


class Filled(dict):
    """Every `{field}` of a sentence template filled with something plausible."""

    def __missing__(self, key: str) -> str:
        return "Стіл 7 о 09:41, Мельник Ігор, 4172093856"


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
    async def wipe() -> None:
        for prefix in ("scan_refusals:*", "rl:production_scan*", "rl:station_badge*"):
            async for key in redis_client.scan_iter(prefix):
                await redis_client.delete(key)

    await wipe()
    yield
    await wipe()


def station(extra: dict | None = None) -> dict:
    return {"Cookie": f"kiosk_token={create_kiosk_token()}", **(extra or {})}


async def make_workplace(db, kind: str | None = "welding") -> Workplace:
    workplace = Workplace(
        code=f"v_{uuid.uuid4().hex[:10]}",
        station_kind=kind,
        label_uk=f"Стіл {uuid.uuid4().hex[:4]}",
    )
    db.add(workplace)
    await db.flush()
    return workplace


async def make_unit(db, *, stage: str) -> BatteryUnit:
    battery = BatteryConfig(name=f"PRO-SR-{uuid.uuid4().hex[:8]}", norm=1)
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


async def today(code: str) -> dict:
    return (await scan_refusals.read([code]))[code]


# --------------------------------------------------------------------------
# The class of a refusal
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("reason", "sentence"),
    [(reason, s) for reason, sentences in scan_refusals._SENTENCES.items() for s in sentences],
)
def test_every_sentence_of_a_class_is_read_back_as_that_class(reason, sentence):
    assert scan_refusals.classify(409, sentence.format_map(Filled())) == reason


def test_the_classes_are_eight_and_the_panel_names_them_in_this_order():
    assert scan_refusals.REASONS == (
        "duplicate",
        "stage",
        "defect",
        "label",
        "table",
        "badge",
        "rate",
        "other",
    )


def test_a_too_many_is_rate_whatever_it_says():
    assert scan_refusals.classify(429, "Забагато спроб. Спробуйте пізніше.") == "rate"
    assert scan_refusals.classify(429, {"detail": "anything"}) == "rate"


def test_what_is_not_a_tables_refusal_is_not_counted():
    unknown_table = production.UNKNOWN_WORKPLACE.format(code="zz_nosuch")
    assert scan_refusals.classify(404, unknown_table) is None
    assert scan_refusals.classify(500, production.DUPLICATE_SCAN) is None
    assert scan_refusals.classify(200, "ok") is None


def test_a_sentence_nobody_classified_is_other():
    assert scan_refusals.classify(409, "Щось зовсім нове.") == "other"
    assert scan_refusals.classify(422, [{"loc": ["body", "serial"], "msg": "missing"}]) == "other"


def test_the_badge_refusal_is_badge():
    assert scan_refusals.classify(401, BADGE_REFUSED) == "badge"


# --------------------------------------------------------------------------
# The counter
# --------------------------------------------------------------------------


async def test_a_count_lands_under_its_day_table_and_class_and_is_kept_a_week():
    await scan_refusals.count("v_one", "duplicate")
    await scan_refusals.count("v_one", "duplicate")
    await scan_refusals.count("v_one", "badge")

    assert await today("v_one") == {
        "available": True,
        "total": 3,
        "by_reason": {"duplicate": 2, "badge": 1},
    }
    key = f"scan_refusals:{now_kyiv().date().isoformat()}:v_one:duplicate"
    assert 0 < await redis_client.ttl(key) <= scan_refusals.KEEP_SECONDS


async def test_a_table_with_no_refusals_reads_zero_not_nothing():
    assert await today("v_quiet") == {"available": True, "total": 0, "by_reason": {}}


async def test_a_code_outside_the_rule_and_an_unknown_class_write_nothing():
    await scan_refusals.count("Not A Code", "duplicate")
    await scan_refusals.count("v_two", "sentence")
    await scan_refusals.count("v_two", "duplicate", now=NOON - timedelta(days=1))

    assert [k async for k in redis_client.scan_iter("scan_refusals:*:Not A Code:*")] == []
    assert await today("v_two") == {"available": True, "total": 0, "by_reason": {}}
    assert await scan_refusals.read(["Not A Code", ""]) == {}


async def test_redis_down_never_breaks_a_count_and_says_unavailable(monkeypatch):
    def broken(*args, **kwargs):
        raise ConnectionError("redis is gone")

    monkeypatch.setattr(scan_refusals.redis_client, "pipeline", broken)
    monkeypatch.setattr(scan_refusals.redis_client, "mget", broken)

    await scan_refusals.count("v_three", "duplicate")  # no raise
    assert await scan_refusals.read(["v_three", "v_four"]) == {
        "v_three": {"available": False},
        "v_four": {"available": False},
    }


def test_a_day_is_readable_for_a_week_and_never_ahead():
    assert scan_refusals.readable(date(2026, 10, 5), NOON)
    assert scan_refusals.readable(date(2026, 9, 29), NOON)
    assert not scan_refusals.readable(date(2026, 9, 28), NOON)
    assert not scan_refusals.readable(date(2026, 10, 6), NOON)


async def test_the_day_lists_refused_tables_most_first_and_drops_the_quiet(db):
    first = await make_workplace(db)
    second = await make_workplace(db)
    quiet = await make_workplace(db)
    for _ in range(3):
        await scan_refusals.count(second.code, "stage", now=NOON)
    await scan_refusals.count(first.code, "label", now=NOON)

    block = await scan_refusals.for_day(db, NOON.date(), now=NOON)

    assert block["kept"] and block["available"]
    assert [t["code"] for t in block["tables"]] == [second.code, first.code]
    assert block["tables"][0] == {
        "code": second.code,
        "label_uk": second.label_uk,
        "total": 3,
        "by_reason": {"stage": 3},
    }
    assert quiet.code not in {t["code"] for t in block["tables"]}


async def test_a_day_past_the_week_says_not_kept_and_redis_down_says_unavailable(db, monkeypatch):
    await make_workplace(db)
    old = await scan_refusals.for_day(db, NOON.date() - timedelta(days=8), now=NOON)
    assert old == {"kept": False, "available": True, "tables": []}

    def broken(*args, **kwargs):
        raise ConnectionError("redis is gone")

    monkeypatch.setattr(scan_refusals.redis_client, "mget", broken)
    down = await scan_refusals.for_day(db, NOON.date(), now=NOON)
    assert down == {"kept": True, "available": False, "tables": []}


# --------------------------------------------------------------------------
# The three doors
# --------------------------------------------------------------------------


async def test_a_second_beep_is_counted_as_a_duplicate_and_the_first_is_not(client, db):
    table = await make_workplace(db, "welding")
    unit = await make_unit(db, stage="assembled")
    await db.commit()
    body = {"serial": unit.serial, "workplace_code": table.code}

    first = await client.post(f"{API}/scan", json=body, headers=station())
    second = await client.post(f"{API}/scan", json=body, headers=station())

    assert first.status_code == 200, first.text
    assert second.status_code == 409, second.text
    assert await today(table.code) == {
        "available": True,
        "total": 1,
        "by_reason": {"duplicate": 1},
    }
    keys = [k async for k in redis_client.scan_iter("scan_refusals:*")]
    assert keys and all(unit.serial not in k for k in keys)


async def test_a_wrong_stage_and_a_bad_label_are_counted_by_class(client, db):
    table = await make_workplace(db, "welding")
    printed = await make_unit(db, stage="printed")
    await db.commit()

    wrong = await client.post(
        f"{API}/scan",
        json={"serial": printed.serial, "workplace_code": table.code},
        headers=station(),
    )
    bad = await client.post(
        f"{API}/scan", json={"serial": "12345", "workplace_code": table.code}, headers=station()
    )

    assert wrong.status_code == 409 and wrong.json()["detail"] == production.NOT_ASSEMBLED
    assert bad.status_code in (409, 422), bad.text
    assert await today(table.code) == {
        "available": True,
        "total": 2,
        "by_reason": {"stage": 1, "label": 1},
    }


async def test_a_verdict_on_a_pack_not_soldered_is_counted_at_the_testing_table(client, db):
    table = await make_workplace(db, "testing")
    unit = await make_unit(db, stage="welded")
    await db.commit()

    resp = await client.post(
        f"{API}/test-result",
        json={"serial": unit.serial, "workplace_code": table.code, "verdict": "ok"},
        headers=station(),
    )

    assert resp.status_code == 409 and resp.json()["detail"] == production.NOT_SOLDERED
    assert (await today(table.code))["by_reason"] == {"stage": 1}


async def test_the_limiter_is_counted_as_rate(client, db, monkeypatch):
    monkeypatch.setattr(_scan_rate.dependency, "limit", 1)
    table = await make_workplace(db, "welding")
    printed = await make_unit(db, stage="printed")
    await db.commit()
    body = {"serial": printed.serial, "workplace_code": table.code}

    await client.post(f"{API}/scan", json=body, headers=station())
    limited = await client.post(f"{API}/scan", json=body, headers=station())

    assert limited.status_code == 429
    assert (await today(table.code))["by_reason"] == {"stage": 1, "rate": 1}


async def test_the_gate_and_an_unknown_table_are_never_counted(client, db):
    table = await make_workplace(db, "welding")
    unit = await make_unit(db, stage="printed")
    await db.commit()
    body = {"serial": unit.serial, "workplace_code": table.code}

    off_lan = await client.post(f"{API}/scan", json=body, headers=station(WAN))
    locked = await client.post(f"{API}/scan", json=body)
    unknown = await client.post(
        f"{API}/scan",
        json={"serial": unit.serial, "workplace_code": "zz_nosuch"},
        headers=station(),
    )

    assert off_lan.status_code == 403
    assert locked.status_code == 401
    assert unknown.status_code == 404
    assert [k async for k in redis_client.scan_iter("scan_refusals:*")] == []


async def test_a_dead_badge_is_counted_for_the_table_it_was_shown_at(client, db):
    table = await make_workplace(db, "welding")
    await db.commit()

    resp = await client.post(
        STATION_BADGE,
        json={"code": "1234567890123456789012345", "workplace_code": table.code},
        headers=station(),
    )

    assert resp.status_code == 401 and resp.json()["detail"] == BADGE_REFUSED
    assert (await today(table.code))["by_reason"] == {"badge": 1}


# --------------------------------------------------------------------------
# Where the count is read
# --------------------------------------------------------------------------


async def test_the_devices_page_carries_the_tablets_refusals(client, db, make_worker, auth_cookie):
    table = await make_workplace(db, "assembly")
    db.add(
        StationTablet(
            device_id=f"sr-{uuid.uuid4().hex[:12]}",
            workplace_id=table.id,
            model="SM-X230",
            label_uk="Планшет збирання",
            last_seen_at=now_kyiv(),
        )
    )
    boss = await make_worker(role="super_admin", tg_chat_id="3420107")
    await db.commit()
    await scan_refusals.count(table.code, "duplicate")

    page = (await client.get(DEVICES, headers=auth_cookie(boss))).json()["data"]

    [tablet] = [
        t for t in page["tablets"] if t["workplace"] and t["workplace"]["code"] == table.code
    ]
    assert tablet["refusals"] == {"available": True, "total": 1, "by_reason": {"duplicate": 1}}


async def test_the_reconciliation_carries_the_days_refusals(client, db, make_worker, auth_cookie):
    table = await make_workplace(db, "soldering")
    boss = await make_worker(role="super_admin", tg_chat_id="3420108")
    await db.commit()
    await scan_refusals.count(table.code, "label")

    resp = await client.get(
        RECONCILE, params={"date": now_kyiv().date().isoformat()}, headers=auth_cookie(boss)
    )

    assert resp.status_code == 200, resp.text
    block = resp.json()["data"]["refusals"]
    assert block["kept"] and block["available"]
    assert {
        "code": table.code,
        "label_uk": table.label_uk,
        "total": 1,
        "by_reason": {"label": 1},
    } in block["tables"]
