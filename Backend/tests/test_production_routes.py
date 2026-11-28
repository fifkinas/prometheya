"""
The production router's doors («З-4»): the three gates, the rate limits, the
panel's settings and tables, and when the station channels are signalled.

The STATION gate is the tablet's: the factory LAN and a kiosk cookie that still
authorises, with three different sentences because the three repairs differ.
The panel's routes are permissions. The tables, their QR sheets and the
current article are MANAGE_PRODUCTION, which a senior never holds; the
corrections of the book — the defect shelf's three acts and
«Зарахувати іншому» — are CORRECT_PRODUCTION since «КЯ-4» (25.10.2026),
which he does (test_permissions.py pins why).
"""

import uuid

import pytest
from fastapi.routing import APIRoute
from sqlalchemy import select
from sqlalchemy import text as sa_text

import services.production_service as production
from api.routers.production import router as production_router
from api.routers.production import workplace_scan_subject
from core import table_order
from core.defects import DEFECT_STAGES
from core.permissions import Permission
from core.ratelimit import RateLimit
from core.security import create_kiosk_token, permissions_for
from core.serials import mint_serial
from core.timeutils import now_kyiv
from database.models import AdminActionLog, BatteryConfig, BatteryUnit, DefectReason, Workplace
from services.ws_manager import manager

pytestmark = pytest.mark.db

API = "/api/v1/production"
WAN = {"X-Forwarded-For": "203.0.113.7"}
KIOSK_PASSWORD = "correct-horse-battery"
OFF_LAN = (
    "Цей стіл приймає сканування лише із заводської мережі. Перевірте кабель або Wi-Fi пристрою."
)
LOCKED = "Стіл заблоковано. Введіть пароль планшета."
STALE_COOKIE = "Пароль планшета змінено. Попросіть бригадира ввести новий."

STATION_ROUTES = [
    ("GET", "/station/any_table", None),
    ("GET", "/batteries", None),
    ("GET", "/defect-reasons", None),
    ("GET", "/units?serials=0000000000", None),
    # «ДР-6»: the «Передрукувати» pane's read.
    ("GET", "/table-labels?workplace_code=any_table", None),
    ("POST", "/units", {"workplace_code": "any_table", "quantity": 1}),
    ("POST", "/units/0000000000/reprint", {"workplace_code": "any_table"}),
    ("POST", "/scan", {"serial": "0000000000", "workplace_code": "any_table"}),
    (
        "POST",
        "/test-result",
        {"serial": "0000000000", "workplace_code": "any_table", "verdict": "ok"},
    ),
    # «КЯ-1»: «Брак» at a work table.
    ("POST", "/defect", {"serial": "0000000000", "workplace_code": "any_table"}),
]

# VIEW_PRODUCTION: the floor's read, which a senior holds since «КЯ-4».
READ_ROUTES = [
    ("GET", "/workplaces", None),
    ("GET", "/settings", None),
]
MANAGE_ROUTES = [
    ("POST", "/workplaces", {"code": "x", "station_kind": None, "label_uk": "x"}),
    ("PUT", "/workplaces/1", {"label_uk": "x"}),
    ("GET", "/workplaces/qr-sheet.png", None),
    ("GET", "/workplaces/1/qr.png", None),
    ("POST", "/workplaces/1/switch-on-for-sticker", None),
    ("DELETE", "/workplaces/1", None),
    ("PUT", "/current-battery", {"battery_id": None}),
]
# «КЯ-4»: moved off MANAGE_PRODUCTION onto CORRECT_PRODUCTION, plus the three
# routes the corrections draw from.
CORRECTION_ROUTES = [
    ("POST", "/units/0000000000/defect", {}),
    ("POST", "/units/0000000000/rework", None),
    ("POST", "/units/0000000000/scrap", None),
    ("GET", "/defect-options", None),
    ("GET", "/creditable", None),
    ("POST", "/events/0/recredit", {"worker_id": 0, "reason": "не той стіл"}),
]
PANEL_ROUTES = READ_ROUTES + MANAGE_ROUTES + CORRECTION_ROUTES


class Signals:
    """Records every topic signal, and optionally the commits around them."""

    def __init__(self):
        self.log: list[str] = []

    async def notify(self, topic: str, reason: str) -> None:
        self.log.append(f"{topic}/{reason}")

    def topics(self) -> set[str]:
        return {entry.split("/")[0] for entry in self.log}


@pytest.fixture
def signals(monkeypatch) -> Signals:
    recorder = Signals()
    monkeypatch.setattr(manager, "notify_topic", recorder.notify)
    return recorder


async def make_workplace(db, kind: str | None = "welding", *, active: bool = True) -> Workplace:
    workplace = Workplace(
        code=f"r_{uuid.uuid4().hex[:10]}",
        station_kind=kind,
        label_uk=f"Стіл {uuid.uuid4().hex[:4]}",
        is_active=active,
    )
    db.add(workplace)
    await db.flush()
    return workplace


async def make_battery(db, *, active: bool = True) -> BatteryConfig:
    battery = BatteryConfig(name=f"PRO-RT-{uuid.uuid4().hex[:8]}", norm=1, is_active=active)
    db.add(battery)
    await db.flush()
    return battery


async def make_unit(db, battery: BatteryConfig, *, stage: str = "printed") -> BatteryUnit:
    """A serial off the real sequence, at whatever stage the case needs."""
    n = (await db.execute(sa_text("SELECT nextval('battery_unit_serial_seq')"))).scalar_one()
    unit = BatteryUnit(
        serial=mint_serial(int(n)),
        battery_id=battery.id,
        current_stage=stage,
        rework_pass=1,
        created_at=now_kyiv(),
    )
    if stage == "discarded":
        unit.discarded_at = now_kyiv()
        unit.discarded_by_name = "Мельник Ігор"
    db.add(unit)
    await db.flush()
    return unit


# --------------------------------------------------------------------------
# STATION
# --------------------------------------------------------------------------


@pytest.mark.parametrize(("method", "path", "body"), STATION_ROUTES)
async def test_a_station_off_the_lan_is_refused(client, method, path, body):
    resp = await client.request(method, API + path, json=body, headers=WAN)

    assert resp.status_code == 403
    assert resp.json()["detail"] == OFF_LAN


@pytest.mark.parametrize(("method", "path", "body"), STATION_ROUTES)
async def test_a_station_without_the_kiosk_cookie_is_locked(
    client, monkeypatch, method, path, body
):
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", KIOSK_PASSWORD)

    resp = await client.request(method, API + path, json=body)

    assert resp.status_code == 401
    assert resp.json()["detail"] == LOCKED


async def test_a_cookie_bought_with_the_old_password_is_refused_with_its_own_sentence(
    client, monkeypatch
):
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", KIOSK_PASSWORD)
    minted_before = create_kiosk_token()
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", "нове-слово-цеху")

    resp = await client.get(
        f"{API}/station/any_table", headers={"Cookie": f"kiosk_token={minted_before}"}
    )

    assert resp.status_code == 401
    assert resp.json()["detail"] == STALE_COOKIE


async def test_a_station_with_a_valid_cookie_reads_its_screen(client, db, monkeypatch):
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", KIOSK_PASSWORD)
    table = await make_workplace(db)

    resp = await client.get(
        f"{API}/station/{table.code}", headers={"Cookie": f"kiosk_token={create_kiosk_token()}"}
    )

    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert set(data) == {
        "workplace",
        "binding",
        # «У-5»: the seated person's clock, null with nobody at the table.
        "norm_clock",
        "current_battery",
        # «СК-19»: the assembly picker's first offer, null at other tables.
        "table_last_battery",
        "today",
        "last_scan",
        "printer",
        # «О-4»: labels, not codes -- the wall's line is read by the person
        # standing at the table, and an empty list is a table open to anyone.
        "allowed_posts_labels",
        # The stage this table records RIGHT NOW: the table's own kind, or --
        # for a kind-less bench -- the trade of whoever is standing at it. The
        # screen routes on this, so it has to be on the wire.
        "effective_kind",
        # The base the table's sticker carries, because `qr.png` sits behind
        # MANAGE_PRODUCTION and a station holds only the kiosk cookie.
        "qr_base_url",
        # «Т-2b»: «Пристрої» left a command for a tablet at this table, so the
        # page beats now instead of at the minute.
        "tablet_command_waiting",
        # «И-6d»: whom today's plan puts at this table, or null.
        "plan",
        # «Р-27» pass 1: the seated person's day in runs, the assembly
        # table's last print job, the next break, who made the cells.
        "day",
        "batch",
        "next_break",
        "cells_from",
        # «Т-13a»: the screens' plan changed; the tablet's page beats at once.
        "tablet_screen_mark",
    }
    # «П-1»: the fifth count is the assembly scan — what the wall means by
    # «зібрано» is packs read on filled holders, not labels the mint made.
    assert set(data["today"]) == {
        "printed",
        "assembled",
        "welded",
        "soldered",
        "tested_ok",
        "tested_defect",
        # «ЗВ-3»: the packing table's own count.
        "packed",
    }


async def test_the_run_list_is_read_back_by_serial(client, db, monkeypatch, signals):
    """«П-1» D7: which of these labels became packs, asked of the database.

    A Chromium restart empties the page's own list, and a second screen at
    the same table never had it — so the card that has to tell paper from
    packs asks by serial instead of remembering. The three states it
    separates are a blank, a scanned pack with the time on it, and a label
    somebody threw away.
    """
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", KIOSK_PASSWORD)
    assembly = await make_workplace(db, "assembly")
    battery = await make_battery(db)
    blank = await make_unit(db, battery)
    pack = await make_unit(db, battery)
    binned = await make_unit(db, battery, stage="discarded")
    await production.record_scan(db, pack.serial, assembly.code)

    # A serial the database no longer holds rides along: one erased number
    # may not cost the screen the rest of its list («П-8»).
    asked = [binned.serial, pack.serial, "0000000000", blank.serial]
    resp = await client.get(
        f"{API}/units",
        params={"serials": ",".join(asked)},
        headers={"Cookie": f"kiosk_token={create_kiosk_token()}"},
    )

    assert resp.status_code == 200, resp.text
    rows = resp.json()["data"]
    # The order the caller asked is the order the labels came off the
    # printer: the person reads down the list and down the stack at once.
    assert [row["serial"] for row in rows] == [binned.serial, pack.serial, blank.serial]
    assert [row["current_stage"] for row in rows] == ["discarded", "assembled", "printed"]
    assert rows[1]["assembled_at"] is not None
    assert rows[0]["assembled_at"] is None
    assert rows[2]["assembled_at"] is None


async def test_the_run_list_stops_at_two_hundred_and_answers_an_empty_ask(client, db, monkeypatch):
    """Two hundred is the run's own ceiling, so the read stops there too.

    A card draws one run and a run is at most two hundred labels, so a
    longer list is a machine asking rather than a person reading: the tail
    is dropped instead of answered. An empty box asks nothing at all.
    """
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", KIOSK_PASSWORD)
    battery = await make_battery(db)
    wanted = await make_unit(db, battery)
    # Numbers that no sequence will ever mint, so only the real serial at
    # the tail can answer — and it is exactly the one the cap cuts.
    filler = [f"9{index:09d}" for index in range(200)]
    cookie = {"Cookie": f"kiosk_token={create_kiosk_token()}"}

    over = await client.get(
        f"{API}/units", params={"serials": ",".join([*filler, wanted.serial])}, headers=cookie
    )
    empty = await client.get(f"{API}/units", params={"serials": " , "}, headers=cookie)

    assert over.status_code == 200, over.text
    assert over.json()["data"] == []
    assert empty.json()["data"] == []


# --------------------------------------------------------------------------
# The panel: VIEW and MANAGE
# --------------------------------------------------------------------------


@pytest.mark.parametrize(("method", "path", "body"), PANEL_ROUTES)
async def test_the_panel_routes_need_a_session(client, method, path, body):
    resp = await client.request(method, API + path, json=body)

    assert resp.status_code == 401


async def test_a_line_worker_holds_none_of_the_three_rights(make_worker):
    held = permissions_for(await make_worker("worker"))

    assert Permission.VIEW_PRODUCTION not in held
    assert Permission.MANAGE_PRODUCTION not in held
    assert Permission.CORRECT_PRODUCTION not in held


async def test_a_senior_corrects_the_book_and_does_not_manage_the_tables(make_worker):
    held = permissions_for(await make_worker("senior"))

    assert Permission.VIEW_PRODUCTION in held
    assert Permission.CORRECT_PRODUCTION in held
    assert Permission.MANAGE_PRODUCTION not in held


@pytest.mark.parametrize(("method", "path", "body"), READ_ROUTES)
async def test_the_read_routes_refuse_a_line_worker_and_let_a_senior_read(
    client, make_worker, auth_cookie, method, path, body
):
    refused = await client.request(
        method, API + path, json=body, headers=auth_cookie(await make_worker("worker"))
    )
    read = await client.request(
        method, API + path, json=body, headers=auth_cookie(await make_worker("senior"))
    )

    assert refused.status_code == 403, refused.text
    assert read.status_code == 200, read.text


@pytest.mark.parametrize("role", ["senior", "worker"])
@pytest.mark.parametrize(("method", "path", "body"), MANAGE_ROUTES)
async def test_the_manage_routes_refuse_a_senior_and_a_line_worker(
    client, make_worker, auth_cookie, role, method, path, body
):
    person = await make_worker(role)

    resp = await client.request(method, API + path, json=body, headers=auth_cookie(person))

    assert resp.status_code == 403, resp.text


@pytest.mark.parametrize("role", ["worker", "hr"])
@pytest.mark.parametrize(("method", "path", "body"), CORRECTION_ROUTES)
async def test_the_correction_routes_refuse_a_line_worker_and_hr(
    client, make_worker, auth_cookie, role, method, path, body
):
    person = await make_worker(role)

    resp = await client.request(method, API + path, json=body, headers=auth_cookie(person))

    assert resp.status_code == 403, resp.text


@pytest.mark.parametrize(("method", "path", "body"), CORRECTION_ROUTES)
async def test_the_correction_routes_let_a_senior_through_the_door(
    client, make_worker, auth_cookie, method, path, body
):
    """Past the gate the route answers on its own terms: an unknown serial or scan is
    a 404, a person nobody can be credited to a 400 — never a 401 or a 403."""
    senior = await make_worker("senior")

    resp = await client.request(method, API + path, json=body, headers=auth_cookie(senior))

    assert resp.status_code not in (401, 403), resp.text


async def test_the_shift_lead_views_and_manages(client, db, make_worker, auth_cookie):
    lead = await make_worker("shift_lead")
    await make_workplace(db)

    listed = await client.get(f"{API}/workplaces", headers=auth_cookie(lead))
    settings = await client.get(f"{API}/settings", headers=auth_cookie(lead))

    assert listed.status_code == 200, listed.text
    assert settings.status_code == 200, settings.text
    # «Р-18» added the idle threshold: the panel's «Столи» card reads it here;
    # «У-4» the pick mode, the switch beside it; «ЗВ-0a» the scanned stages, the
    # stage readiness is counted by and the orders a change would recount.
    assert set(settings.json()["data"]) == {
        "current_battery",
        "idle_after_minutes",
        "assembly_pick_mode",
        "route",
        "ready_stage",
        "orders_in_work",
    }
    row = listed.json()["data"][0]
    # «М-6» widened the row: the panel now chooses which machine a table prints
    # on, so the table has to say which one it points at and what that machine
    # is called. «О-4» widened it again with `allowed_posts` -- NULL is
    # «anyone», which is what every table says until a foreman narrows one. The
    # set is pinned rather than sampled because the card reads every key of it.
    assert set(row) == {
        "id",
        "code",
        "station_kind",
        "label_uk",
        "is_active",
        "first_on_at",
        "can_delete",
        "binding",
        "printer_id",
        "printer_label",
        "allowed_posts",
    }


def test_the_rate_limits_are_the_contracts():
    expected = {
        ("POST", f"{API}/units"): {("production_units", 60, 600)},
        ("POST", f"{API}/units/{{serial}}/reprint"): {("production_units", 60, 600)},
        # A scan is counted twice since «П-1» (20.09.2026): against the table
        # whose code it names, and against the address underneath it, so one
        # bench that runs away cannot spend the whole floor's allowance.
        ("POST", f"{API}/scan"): {
            ("production_scan", 600, 600),
            ("production_scan_addr", 3000, 600),
        },
        ("POST", f"{API}/test-result"): {
            ("production_scan", 600, 600),
            ("production_scan_addr", 3000, 600),
        },
        # «КЯ-1»: «Брак» at a work table spends the scan's own two buckets.
        ("POST", f"{API}/defect"): {
            ("production_scan", 600, 600),
            ("production_scan_addr", 3000, 600),
        },
        # «СК-24»: counted per code or per device (the hall's Wi-Fi is one
        # address for everybody), with an address ceiling under it.
        ("POST", f"{API}/bind"): {("production_bind", 30, 600), ("production_bind_ip", 600, 600)},
        # The plan's router table puts the bind bucket on both phone writes.
        ("POST", f"{API}/release"): {
            ("production_bind", 30, 600),
            ("production_bind_ip", 600, 600),
        },
        # One table's sticker: its own bucket, because every call renders a
        # 100 mm page at 300 dpi and writes an audit row («М-4»).
        ("GET", f"{API}/workplaces/{{workplace_id}}/qr.png"): {("workplace_qr", 60, 600)},
        # The phone's own table («М-5»): one bucket for the three writes, a
        # third of the wall's, because one person at one table presses them.
        ("POST", f"{API}/my-table/units"): {("my_table_units", 30, 600)},
        ("POST", f"{API}/my-table/units/{{serial}}/reprint"): {("my_table_units", 30, 600)},
        ("POST", f"{API}/my-table/runs/{{run_id}}/finish"): {("my_table_units", 30, 600)},
        ("POST", f"{API}/my-table/defect"): {("my_table_units", 30, 600)},
        # «ДР-6»: the «Передрукувати» read, per table (the station) or per
        # device (the phone), each with the address ceiling under it -- a
        # caller rotating table codes is still counted.
        ("GET", f"{API}/table-labels"): {
            ("table_labels", 600, 600),
            ("table_labels_addr", 3000, 600),
        },
        ("GET", f"{API}/my-table/table-labels"): {
            ("my_table_labels", 240, 600),
            ("table_labels_addr", 3000, 600),
        },
    }

    def limiters(dependant):
        # The resolved dependency tree, not `route.dependencies`: that is what
        # FastAPI actually runs, whatever a release does with the decorator's list.
        for sub in dependant.dependencies:
            if isinstance(sub.call, RateLimit):
                yield sub.call
            yield from limiters(sub)

    # The router's own list: this FastAPI keeps an included router as one entry
    # in `app.routes`, so the application's list does not show these routes.
    found: dict[tuple[str, str], set[tuple[str, int, int]]] = {}
    for route in production_router.routes:
        if not isinstance(route, APIRoute):
            continue
        path = route.path if route.path.startswith(API) else f"{API}{route.path}"
        for limiter in limiters(route.dependant):
            for method in route.methods:
                found.setdefault((method, path), set()).add(
                    (limiter.bucket, limiter.limit, limiter.window)
                )

    assert found, "no rate limit found on the production router"

    for key, value in expected.items():
        assert found.get(key) == value, key

    # The table bucket counts tables only because of its subject: without the
    # key it would count addresses, and the pair below would be one ceiling
    # written down twice.
    table_bucket = next(
        limiter
        for route in production_router.routes
        if isinstance(route, APIRoute) and route.path.endswith("/scan")
        for limiter in limiters(route.dependant)
        if limiter.bucket == "production_scan"
    )
    assert table_bucket.key_by is workplace_scan_subject


# --------------------------------------------------------------------------
# The current battery
# --------------------------------------------------------------------------


async def test_setting_the_current_battery_is_journaled_and_signals_every_station(
    client, db, make_worker, auth_cookie, signals
):
    lead = await make_worker("shift_lead")
    battery = await make_battery(db)
    live = await make_workplace(db, "assembly")
    other = await make_workplace(db, "welding")
    off = await make_workplace(db, "soldering", active=False)

    resp = await client.put(
        f"{API}/current-battery", json={"battery_id": battery.id}, headers=auth_cookie(lead)
    )

    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["current_battery"] == {
        "id": battery.id,
        "name": battery.name,
        "display_name": None,
        "norm": 1,
        "norm_weld": None,
        # «Ж-8»: a card in no colour group reads neutral.
        "color": None,
    }
    assert {f"station:{live.code}", f"station:{other.code}", "production"} <= signals.topics()
    assert f"station:{off.code}" not in signals.topics()
    assert all(entry.endswith("/current_battery") for entry in signals.log)
    line = (
        (
            await db.execute(
                select(AdminActionLog).where(
                    AdminActionLog.action_type == "Виробництво",
                    AdminActionLog.description == f"Поточний виріб: «{battery.name}»",
                )
            )
        )
        .scalars()
        .one()
    )
    assert line.admin_name == lead.full_name

    cleared = await client.put(
        f"{API}/current-battery", json={"battery_id": None}, headers=auth_cookie(lead)
    )
    assert cleared.json()["data"] == {"current_battery": None}


async def test_a_card_out_of_production_or_missing_cannot_be_current(db, make_worker):
    lead = await make_worker("shift_lead")
    retired = await make_battery(db, active=False)

    with pytest.raises(production.ConflictError) as inactive:
        await production.set_current_battery(db, retired.id, lead)
    assert inactive.value.detail.startswith(f"Картку «{retired.name}» знято з виробництва.")

    with pytest.raises(production.NotFoundError) as missing:
        await production.set_current_battery(db, 2_000_000_000, lead)
    assert missing.value.detail == "Такої батареї немає в довіднику — виберіть картку зі списку"


# --------------------------------------------------------------------------
# Signals: after the commit, and never for a refusal
# --------------------------------------------------------------------------


async def test_signals_go_out_after_the_commit_and_not_for_a_refusal(db, monkeypatch, signals):
    welding = await make_workplace(db, "welding")
    soldering = await make_workplace(db, "soldering")
    battery = await make_battery(db)
    n = (await db.execute(sa_text("SELECT nextval('battery_unit_serial_seq')"))).scalar_one()
    unit = BatteryUnit(
        serial=mint_serial(int(n)),
        battery_id=battery.id,
        current_stage="assembled",
        rework_pass=1,
        created_at=now_kyiv(),
    )
    db.add(unit)
    await db.flush()

    real_commit = db.commit

    async def commit() -> None:
        signals.log.append("commit")
        await real_commit()

    monkeypatch.setattr(db, "commit", commit)

    with pytest.raises(production.ConflictError):
        await production.record_scan(db, unit.serial, soldering.code)
    assert signals.log == []

    await production.record_scan(db, unit.serial, welding.code)
    assert signals.log == ["commit", f"station:{welding.code}/scan", "production/scan"]


# --------------------------------------------------------------------------
# Tables
# --------------------------------------------------------------------------


async def test_a_table_is_created_listed_and_changed_by_key(
    client, db, make_worker, auth_cookie, signals
):
    lead = await make_worker("shift_lead")
    code = f"Weld_{uuid.uuid4().hex[:6]}"

    created = await client.post(
        f"{API}/workplaces",
        json={"code": f"  {code} ", "station_kind": "welding", "label_uk": "Зварка  9"},
        headers=auth_cookie(lead),
    )
    assert created.status_code == 200, created.text
    table = created.json()["data"]
    assert table["code"] == code.lower()
    assert table["label_uk"] == "Зварка 9"
    # «Я-19» D1: a new table is off and has never worked.
    assert table["is_active"] is False
    assert table["first_on_at"] is None
    assert table["can_delete"] is True

    changed = await client.put(
        f"{API}/workplaces/{table['id']}",
        json={"label_uk": "Зварка дев'ять"},
        headers=auth_cookie(lead),
    )
    assert changed.status_code == 200, changed.text
    after = changed.json()["data"]
    assert after["label_uk"] == "Зварка дев'ять"
    assert after["station_kind"] == "welding"
    assert after["is_active"] is False

    switched = await client.put(
        f"{API}/workplaces/{table['id']}", json={"is_active": False}, headers=auth_cookie(lead)
    )
    assert switched.json()["data"]["is_active"] is False

    retyped = await client.put(
        f"{API}/workplaces/{table['id']}",
        json={"station_kind": "soldering"},
        headers=auth_cookie(lead),
    )
    assert retyped.json()["data"]["station_kind"] == "soldering"
    untyped = await client.put(
        f"{API}/workplaces/{table['id']}", json={"station_kind": None}, headers=auth_cookie(lead)
    )
    assert untyped.json()["data"]["station_kind"] is None

    listed = await client.get(f"{API}/workplaces", headers=auth_cookie(lead))
    assert any(row["code"] == code.lower() for row in listed.json()["data"])
    lines = (
        (
            await db.execute(
                select(AdminActionLog.description).where(
                    AdminActionLog.action_type == "Виробництво",
                    AdminActionLog.description.contains(code.lower()),
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(lines) == 5
    # The kind is the admin's word for the table, never the English slug.
    assert any(line.endswith(": тип «Паяння»") for line in lines), lines
    assert any(line.endswith(": без типу") for line in lines), lines
    assert not any("soldering" in line or "welding" in line for line in lines), lines
    assert f"station:{code.lower()}/workplaces" in signals.log


@pytest.mark.parametrize("code", ["стіл_1", "a" * 17, "has space"])
async def test_a_code_outside_the_rule_is_refused_with_it(client, make_worker, auth_cookie, code):
    lead = await make_worker("shift_lead")

    resp = await client.post(
        f"{API}/workplaces",
        json={"code": code, "station_kind": None, "label_uk": "Стіл"},
        headers=auth_cookie(lead),
    )

    assert resp.status_code == 422
    assert resp.json()["detail"] == "Код столу — латиниця, цифри й підкреслення, до 16 символів"


async def test_a_second_table_with_the_same_code_is_refused_by_the_index(
    client, db, make_worker, auth_cookie
):
    lead = await make_worker("shift_lead")
    taken = await make_workplace(db)

    resp = await client.post(
        f"{API}/workplaces",
        json={"code": taken.code, "station_kind": "welding", "label_uk": "Двійник"},
        headers=auth_cookie(lead),
    )

    assert resp.status_code == 409
    assert resp.json()["detail"] == (
        f"Код «{taken.code}» уже має стіл «{taken.label_uk}» — оберіть інший код."
    )


async def test_an_unknown_kind_is_refused(client, make_worker, auth_cookie):
    lead = await make_worker("shift_lead")

    resp = await client.post(
        f"{API}/workplaces",
        json={"code": f"k_{uuid.uuid4().hex[:6]}", "station_kind": "painting", "label_uk": "Стіл"},
        headers=auth_cookie(lead),
    )

    assert resp.status_code == 422
    assert resp.json()["detail"] == "Невідомий етап столу"


async def is_on(db, workplace_id: int) -> bool:
    return bool(
        (
            await db.execute(select(Workplace.is_active).where(Workplace.id == workplace_id))
        ).scalar_one()
    )


async def make_never_on(db, kind: str | None = "welding") -> Workplace:
    """A table created off that has never worked («Я-19» D1)."""
    workplace = await make_workplace(db, kind, active=False)
    workplace.first_on_at = None
    await db.flush()
    return workplace


async def test_a_code_changes_before_the_first_switch_on_and_is_refused_after(
    client, db, make_worker, auth_cookie
):
    """«Я-19» D1: until a table first works its code is nobody's yet."""
    lead = await make_worker("shift_lead")
    table = await make_never_on(db)
    new_code = f"n_{uuid.uuid4().hex[:8]}"

    renamed = await client.put(
        f"{API}/workplaces/{table.id}", json={"code": new_code}, headers=auth_cookie(lead)
    )
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["data"]["code"] == new_code

    on = await client.put(
        f"{API}/workplaces/{table.id}", json={"is_active": True}, headers=auth_cookie(lead)
    )
    assert on.status_code == 200, on.text
    assert on.json()["data"]["first_on_at"] is not None
    assert on.json()["data"]["can_delete"] is False

    frozen = await client.put(
        f"{API}/workplaces/{table.id}", json={"code": "n_other"}, headers=auth_cookie(lead)
    )
    assert frozen.status_code == 409
    assert frozen.json()["detail"] == production.CODE_FROZEN.format(code=new_code)


async def test_a_code_already_taken_is_refused_on_a_rename(client, db, make_worker, auth_cookie):
    lead = await make_worker("shift_lead")
    taken = await make_workplace(db)
    table = await make_never_on(db)

    resp = await client.put(
        f"{API}/workplaces/{table.id}", json={"code": taken.code}, headers=auth_cookie(lead)
    )

    assert resp.status_code == 409
    assert resp.json()["detail"] == production.CODE_TAKEN_BY.format(
        code=taken.code, label=taken.label_uk
    )


async def test_the_stage_does_not_change_under_somebody_seated(
    client, db, make_worker, auth_cookie
):
    """«Я-19» D9: his scans would change meaning mid-shift."""
    from database.models import WorkplaceBinding

    lead = await make_worker("shift_lead")
    table = await make_workplace(db, "welding")
    sitter = await make_worker(tg_chat_id="3901901")
    db.add(WorkplaceBinding(workplace_id=table.id, worker_id=sitter.id, bound_at=now_kyiv()))
    await db.flush()

    resp = await client.put(
        f"{API}/workplaces/{table.id}",
        json={"station_kind": "soldering"},
        headers=auth_cookie(lead),
    )

    assert resp.status_code == 409
    assert resp.json()["detail"] == (
        f"За столом працює {sitter.full_name}. Звільніть стіл — тоді етап можна змінити."
    )
    await db.refresh(table)
    assert table.station_kind == "welding"
    # The same stage sent again is no change, and passes.
    same = await client.put(
        f"{API}/workplaces/{table.id}",
        json={"station_kind": "welding", "label_uk": "Зварка 7"},
        headers=auth_cookie(lead),
    )
    assert same.status_code == 200, same.text


async def test_a_table_moved_off_assembly_loses_its_printer_and_says_so(
    client, db, make_worker, auth_cookie
):
    """«Я-19» D9: only an assembly table prints."""
    from database.models import Printer
    from services.printer_service import TRANSPORT_AGENT

    lead = await make_worker("shift_lead")
    printer = Printer(
        code=f"ya19_{uuid.uuid4().hex[:6]}",
        label_uk="Принтер столу збирання",
        usb_serial="",
        device_fallback="MOCK",
        width_mm=58,
        height_mm=40,
        gap_mm=3,
        darkness=12,
        speed=4,
        transport=TRANSPORT_AGENT,
    )
    db.add(printer)
    table = await make_workplace(db, "assembly")
    await db.flush()
    table.printer_id = printer.id
    await db.flush()

    resp = await client.put(
        f"{API}/workplaces/{table.id}", json={"station_kind": "testing"}, headers=auth_cookie(lead)
    )

    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["printer_id"] is None
    assert data["notice"] == (
        "Принтер «Принтер столу збирання» знято зі столу: друкує лише стіл збирання."
    )
    await db.refresh(table)
    assert table.printer_id is None


async def test_the_sticker_of_an_off_table_switches_it_on_by_a_post_and_the_get_never_does(
    client, db, make_worker, auth_cookie
):
    """«Я-19» D2: a sticker printed for an off table switches it on -- by a write, not a GET."""
    lead = await make_worker("shift_lead")
    table = await make_never_on(db)
    await db.commit()

    for query in ("", "?turn_on=true", "?turn_on=1&on=yes"):
        card = await client.get(
            f"{API}/workplaces/{table.id}/qr.png{query}", headers=auth_cookie(lead)
        )
        assert card.status_code == 409, card.text
        assert await is_on(db, table.id) is False

    on = await client.post(
        f"{API}/workplaces/{table.id}/switch-on-for-sticker", headers=auth_cookie(lead)
    )
    assert on.status_code == 200, on.text
    assert on.json()["data"]["is_active"] is True
    card = await client.get(f"{API}/workplaces/{table.id}/qr.png", headers=auth_cookie(lead))
    assert card.status_code == 200, card.text

    lines = (
        (
            await db.execute(
                select(AdminActionLog.description).where(
                    AdminActionLog.description.contains(table.code),
                    AdminActionLog.description.contains("наклейки"),
                )
            )
        )
        .scalars()
        .all()
    )
    assert lines == [f"Увімкнено стіл «{table.label_uk}» ({table.code}) для друку його наклейки"]


async def test_the_sticker_switch_on_refuses_a_foreign_origin_like_every_write(
    client, db, make_worker, auth_cookie
):
    from core.origin import FOREIGN_ORIGIN_DETAIL

    lead = await make_worker("shift_lead")
    table = await make_never_on(db)
    await db.commit()

    resp = await client.post(
        f"{API}/workplaces/{table.id}/switch-on-for-sticker",
        headers={**auth_cookie(lead), "Origin": "https://evil.example"},
    )

    assert resp.status_code == 403
    assert resp.json() == {"detail": FOREIGN_ORIGIN_DETAIL}
    assert await is_on(db, table.id) is False


async def test_the_tables_come_in_the_scheme_s_order_with_a1_2_before_a1_10(
    client, db, make_worker, auth_cookie
):
    """«Я-19» D5: zones in reading order, natural code order inside a zone, the rest after."""
    from database.models import CanvasDocument

    lead = await make_worker("shift_lead")
    tag = uuid.uuid4().hex[:4]
    rows = {}
    for code in (f"a{tag}1_10", f"a{tag}1_2", f"w{tag}1_1", f"z{tag}9_9"):
        row = Workplace(code=code, station_kind=None, label_uk=f"Стіл {code}", is_active=True)
        db.add(row)
        rows[code] = row
    await db.flush()

    def box(item_id: str, row: Workplace, x: int, y: int) -> dict:
        return {
            "id": item_id,
            "kind": "workplace",
            "x": x,
            "y": y,
            "w": 80,
            "h": 40,
            "z": 2,
            "payload": {"workplace_id": row.id},
        }

    hall = (
        await db.execute(select(CanvasDocument).where(CanvasDocument.doc_key == "hall"))
    ).scalar_one()
    zone = {"kind": "zone", "w": 400, "h": 200, "z": 0}
    hall.items = [
        # The welding zone is drawn first but stands lower: reading order puts it second.
        {**zone, "id": "zone-w", "x": 0, "y": 400, "payload": {"letter": "w"}},
        {**zone, "id": "zone-a", "x": 0, "y": 0, "payload": {"letter": "a"}},
        box("wp-w", rows[f"w{tag}1_1"], 40, 440),
        box("wp-a10", rows[f"a{tag}1_10"], 40, 40),
        box("wp-a2", rows[f"a{tag}1_2"], 200, 40),
    ]
    await db.commit()

    listed = await client.get(f"{API}/workplaces", headers=auth_cookie(lead))

    codes = [row["code"] for row in listed.json()["data"] if row["code"] in rows]
    assert codes == [f"a{tag}1_2", f"a{tag}1_10", f"w{tag}1_1", f"z{tag}9_9"]


async def test_the_qr_sheet_is_a_png_that_is_never_cached(client, db, make_worker, auth_cookie):
    lead = await make_worker("shift_lead")
    await make_workplace(db)

    resp = await client.get(f"{API}/workplaces/qr-sheet.png", headers=auth_cookie(lead))

    assert resp.status_code == 200, resp.text
    assert resp.headers["content-type"] == "image/png"
    assert resp.headers["cache-control"] == "no-store"
    assert resp.headers["x-page-count"] == "1"
    assert resp.content.startswith(b"\x89PNG")


async def test_a_shop_past_one_sheet_is_printed_page_by_page(
    client, db, make_worker, auth_cookie, monkeypatch
):
    """56 tables are two sheets: 35 on the first and 21 on the second, in order.

    What each sheet was asked to hold is read off the renderer rather than out
    of the PNG: the tables are what the page is about, and a decoder here would
    prove the same thing more slowly.
    """
    lead = await make_worker("shift_lead")
    tables = [await make_workplace(db) for _ in range(56)]
    render = production.render_qr_sheet
    printed: list[list[tuple[str, str]]] = []

    def capture(pairs, base_url):
        printed.append(list(pairs))
        return render(pairs, base_url)

    monkeypatch.setattr(production, "render_qr_sheet", capture)

    first = await client.get(f"{API}/workplaces/qr-sheet.png", headers=auth_cookie(lead))
    second = await client.get(f"{API}/workplaces/qr-sheet.png?page=2", headers=auth_cookie(lead))

    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text
    assert first.headers["x-page-count"] == "2"
    assert second.headers["x-page-count"] == "2"
    # «Я-19» D5: tables the scheme does not place come in natural code order.
    in_order = sorted(tables, key=lambda table: (table_order.natural_key(table.code), table.id))
    assert [code for code, _ in printed[0]] == [table.code for table in in_order[:35]]
    assert [code for code, _ in printed[1]] == [table.code for table in in_order[35:]]
    assert len(printed[1]) == 21
    assert first.content != second.content


async def test_a_sheet_past_the_last_one_says_how_many_there_are(
    client, db, make_worker, auth_cookie
):
    lead = await make_worker("shift_lead")
    await make_workplace(db)

    resp = await client.get(f"{API}/workplaces/qr-sheet.png?page=3", headers=auth_cookie(lead))

    assert resp.status_code == 404
    assert resp.json()["detail"] == "Аркуша 3 немає — усього 1. Відкрийте аркуш зі списку столів."

    zero = await client.get(f"{API}/workplaces/qr-sheet.png?page=0", headers=auth_cookie(lead))

    assert zero.status_code == 422


# --------------------------------------------------------------------------
# The station's two reference reads
# --------------------------------------------------------------------------


async def test_the_station_reads_active_cards_in_the_foreman_shape(client, db):
    live = await make_battery(db)
    retired = await make_battery(db, active=False)

    resp = await client.get(f"{API}/batteries")

    assert resp.status_code == 200, resp.text
    rows = {row["name"]: row for row in resp.json()["data"]}
    assert retired.name not in rows
    row = rows[live.name]
    assert row["id"] == str(live.id)
    assert set(row) == {
        "id",
        "name",
        "norm",
        "weight",
        "manufacturer",
        "cell_code",
        "display_name",
        "norm_weld",
        # The confirmation card's facts («У-4»): the scheme and the model.
        "cells_series",
        "cells_parallel",
        "media",
        # «Ж-8»: the colour the station's list draws the card in.
        "color",
        # «НЛ-3a»: the name-fit estimate on the unit label, null when it fits.
        "fit_warning",
    }
    assert row["media"] == {"photo": None, "model3d": None, "model3d_thumb": None}


async def test_the_station_reads_the_reasons_still_in_use(client, db):
    live = DefectReason(code=f"Жива причина {uuid.uuid4().hex[:6]}")
    retired = DefectReason(code=f"Стара причина {uuid.uuid4().hex[:6]}", is_retired=True)
    db.add_all([live, retired])
    await db.flush()

    resp = await client.get(f"{API}/defect-reasons")

    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    codes = {reason["code"] for reason in data["reasons"]}
    assert live.code in codes
    assert retired.code not in codes
    assert data["stages"] == list(DEFECT_STAGES)
