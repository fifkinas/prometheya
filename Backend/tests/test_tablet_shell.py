"""The site half of the tablet's own shell («Т-14», P-144, P-154 D1.3, D2, D5).

What these tests hold the code to: the page's beat never hands a shell act and
never marks it fetched -- only the shell's own request does, once, under the
kiosk identity it was addressed to; the service PIN is kept as its PBKDF2
record only, behind MANAGE_SYSTEM, refused under view-as, journaled, and the
record appears in no beat answer at all; the two acts are refused for a
tablet that is not our shell or not on the line; the ack takes `declined` and
`expired`; `shell_mark` moves when an act waits or the PIN changes; and the
APK offer comes from a manifest that must be well formed.
"""

import hashlib
import json
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import select, update

from core.redis_client import redis_client
from core.security import VIEW_AS_WRITE_REFUSAL, create_kiosk_token
from database.models import AdminActionLog, StationTablet, TabletShellSettings, Workplace
from services import station_tablets as tablets
from services import tablet_shell
from services.tablet_shell import BAD_PIN, PIN_MISMATCH, WEAK_PIN, refuse_pin, weak_pin

pytestmark = pytest.mark.db

DEVICE = "5he11000c0ffee00"
SHELL = "Прометея 1.0.0"
FULLY = "Fully 1.61"
KIOSK_PASSWORD = "планшет-тест"
PIN_ROUTE = "/api/v1/admin/devices/tablets/pin"
ORDERS = "/api/v1/production/station/tablet-shell"
GOOD_PIN = "480215937164"


# --------------------------------------------------------------------------
# The PIN's rules and the manifest, without the database
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "pin, weak",
    [
        ("111111111111", True),
        ("012345678901", True),
        ("987654321098", True),
        ("789012345678", True),
        ("480215937164", False),
        ("112233445566", False),
    ],
)
def test_a_weak_pin(pin, weak):
    assert weak_pin(pin) is weak


def test_the_three_refusals():
    from core.errors import ValidationError

    for pin, again, said in (
        ("12345", "12345", BAD_PIN),
        ("48021593716a", "48021593716a", BAD_PIN),
        ("4" * 33, "4" * 33, BAD_PIN),
        ("777777777777", "777777777777", WEAK_PIN),
        ("123456789012", "123456789012", WEAK_PIN),
        (GOOD_PIN, GOOD_PIN + "0", PIN_MISMATCH),
    ):
        with pytest.raises(ValidationError) as refused:
            refuse_pin(pin, again)
        assert str(refused.value) == said
    refuse_pin(GOOD_PIN, GOOD_PIN)


def test_the_offer_comes_from_a_well_formed_manifest(tmp_path):
    path = tmp_path / "kiosk_shell.json"
    tablet_shell.forget_manifest()
    assert tablet_shell.manifest(path) is None, "no file, no offer"
    good = {"version_code": 3, "sha256": "ab" * 32, "path": "/kiosk/prometheya-kiosk.apk"}
    path.write_text(json.dumps(good), encoding="utf-8")
    tablet_shell.forget_manifest()
    assert tablet_shell.manifest(path) == good
    for bad in (
        {**good, "path": "/elsewhere/x.apk"},
        {**good, "sha256": "AB" * 32},
        {**good, "version_code": 0},
        {**good, "version_code": True},
        ["not", "an", "object"],
    ):
        path.write_text(json.dumps(bad), encoding="utf-8")
        tablet_shell.forget_manifest()
        assert tablet_shell.manifest(path) is None, bad
    tablet_shell.forget_manifest()


def test_the_repository_ships_no_offer_without_its_apk():
    """`kiosk_shell.json` and the APK's `version.json` are committed together and agree."""
    # Not `tablet_shell.MANIFEST`: the autouse fixture points it at a scratch file.
    repo = Path(tablet_shell.__file__).resolve().parents[2]
    front = repo / "Frontend" / "public" / "kiosk" / "version.json"
    back = repo / "Backend" / "data" / "kiosk_shell.json"
    if not (repo / "Frontend" / "public").exists():
        pytest.skip("the image holds no Frontend/")
    assert front.exists() == back.exists()
    if back.exists():
        offer = json.loads(back.read_text(encoding="utf-8"))
        version = json.loads(front.read_text(encoding="utf-8"))
        assert (offer["version_code"], offer["sha256"]) == (
            version["version_code"],
            version["sha256"],
        )
        assert (repo / "Frontend" / "public" / offer["path"].lstrip("/")).exists()


# --------------------------------------------------------------------------
# The routes
# --------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def kiosk_password(monkeypatch):
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", KIOSK_PASSWORD)


@pytest.fixture(autouse=True)
async def nothing_is_carried_between_tests(monkeypatch, tmp_path):
    tablets.reset()
    tablet_shell.forget_access_points()
    # No APK lies on a test server unless a test puts one there.
    monkeypatch.setattr(tablet_shell, "MANIFEST", tmp_path / "kiosk_shell.json")
    tablet_shell.forget_manifest()
    for pattern in ("rl:tablet_*", "rl:printer_admin*", "rl:devices_read*", "rl:system*"):
        async for key in redis_client.scan_iter(pattern):
            await redis_client.delete(key)
    yield
    tablets.reset()
    tablet_shell.forget_manifest()


class Tablet:
    """One tablet's kiosk cookie: the identity its page and its shell share."""

    def __init__(self, device: str = DEVICE):
        self.device = device
        self.cookie = {"Cookie": f"kiosk_token={create_kiosk_token()}"}


async def a_table(db, code: str = "sh_1", label: str = "Пайка 1") -> Workplace:
    table = Workplace(code=code, station_kind="soldering", label_uk=label)
    db.add(table)
    await db.flush()
    return table


async def beat(client, tablet: Tablet, code: str = "sh_1", app: str = SHELL, **fields):
    body = {"device_id": tablet.device, "model": "SM-X230", "app": app, "battery": 80, **fields}
    return await client.post(
        f"/api/v1/production/station/{code}/tablet", json=body, headers=tablet.cookie
    )


async def home_beat(client, tablet: Tablet, app: str = SHELL, **fields):
    return await client.post(
        "/api/v1/production/station/tablet-beat",
        json={"device_id": tablet.device, "app": app, **fields},
        headers=tablet.cookie,
    )


async def orders(client, tablet: Tablet, cookie: dict | None = None, **fields):
    return await client.post(
        ORDERS,
        json={"device_id": tablet.device, **fields},
        headers=cookie or tablet.cookie,
    )


async def the_row(db, device: str = DEVICE) -> StationTablet:
    db.expire_all()
    return (
        await db.execute(select(StationTablet).where(StationTablet.device_id == device))
    ).scalar_one()


async def journal(db) -> list[str]:
    return list(
        (
            await db.execute(
                select(AdminActionLog.description)
                .where(AdminActionLog.action_type == "Пристрої")
                .order_by(AdminActionLog.id)
            )
        ).scalars()
    )


async def row_on_the_page(client, keeper: dict, tablet_id: int) -> dict:
    rows = (await client.get("/api/v1/admin/devices", headers=keeper)).json()["data"]["tablets"]
    return next(r for r in rows if r["id"] == tablet_id)


async def press(client, keeper: dict, tablet_id: int, kind: str, kiosk_id):
    return await client.post(
        f"/api/v1/admin/devices/tablets/{tablet_id}/command",
        json={"kind": kind, "kiosk_id": kiosk_id},
        headers=keeper,
    )


def keys_in(value) -> set[str]:
    if isinstance(value, dict):
        return set(value) | {k for v in value.values() for k in keys_in(v)}
    if isinstance(value, list):
        return {k for v in value for k in keys_in(v)}
    return set()


@pytest.mark.asyncio
async def test_the_pin_is_kept_as_its_record_behind_manage_system(
    db, client, make_worker, auth_cookie
):
    foreman = auth_cookie(await make_worker(role="sub_admin", tg_chat_id="3440001"))
    keeper = auth_cookie(await make_worker(role="programmer", tg_chat_id="3440002"))
    assert (await client.get(PIN_ROUTE, headers=foreman)).status_code == 403
    body = {"pin": GOOD_PIN, "again": GOOD_PIN}
    assert (await client.put(PIN_ROUTE, json=body, headers=foreman)).status_code == 403

    before = (await client.get(PIN_ROUTE, headers=keeper)).json()["data"]
    assert before == {"set": False, "set_at": None, "set_by_name": None}

    saved = await client.put(PIN_ROUTE, json=body, headers=keeper)
    assert saved.status_code == 200, saved.text
    state = saved.json()["data"]
    assert state["set"] is True and state["set_at"] is not None
    assert state["set_by_name"]
    assert keys_in(state) == {"set", "set_at", "set_by_name"}, "the record never reaches the page"
    assert GOOD_PIN not in saved.text

    row = await db.get(TabletShellSettings, 1)
    await db.refresh(row)
    assert (len(row.pin_salt), len(row.pin_hash), row.pin_iterations) == (16, 32, 600_000)
    assert row.pin_hash == hashlib.pbkdf2_hmac("sha256", GOOD_PIN.encode(), row.pin_salt, 600_000)
    assert "Змінив сервісний PIN планшетів" in await journal(db)

    for pin, again, said in (
        ("1234", "1234", BAD_PIN),
        ("000000000000", "000000000000", WEAK_PIN),
        (GOOD_PIN, "480215937165", PIN_MISMATCH),
    ):
        refused = await client.put(PIN_ROUTE, json={"pin": pin, "again": again}, headers=keeper)
        assert refused.status_code == 422
        assert refused.json()["detail"] == said


@pytest.mark.asyncio
async def test_the_pin_refuses_under_view_as(client, make_worker, device_cookie):
    actor = await make_worker(role="programmer")
    target_person = await make_worker(role="programmer")
    headers = await device_cookie(actor)
    entered = await client.post(f"/api/v1/admin/view-as/{target_person.id}", headers=headers)
    assert entered.status_code == 200, entered.text
    worn = {"Cookie": f"{headers['Cookie']}; view_as={entered.cookies.get('view_as')}"}
    response = await client.put(PIN_ROUTE, json={"pin": GOOD_PIN, "again": GOOD_PIN}, headers=worn)
    assert response.status_code == 403
    assert response.json()["detail"] == VIEW_AS_WRITE_REFUSAL


@pytest.mark.asyncio
async def test_the_beat_never_hands_a_shell_act_and_never_marks_it_fetched(
    db, client, make_worker, auth_cookie
):
    keeper = auth_cookie(await make_worker(role="programmer", tg_chat_id="3440003"))
    await a_table(db)
    tablet = Tablet()
    first = (await beat(client, tablet)).json()["data"]
    tablet_id = (await the_row(db)).id
    row = await row_on_the_page(client, keeper, tablet_id)
    assert row["carrier"] == "shell"

    pressed = await press(client, keeper, tablet_id, "open_tablet", row["kiosk_id"])
    assert pressed.status_code == 200, pressed.text
    command_id = tablets._latest[tablet_id].id

    for answer in (
        (await beat(client, tablet)).json()["data"],
        (await home_beat(client, tablet)).json()["data"],
    ):
        assert answer["commands"] == []
        assert tablets.status_of(tablet_id)["status"] == "sent", "the beat did not fetch it"
        assert answer["shell_mark"] != first["shell_mark"], "the mark says an act waits"

    # Another identity's request leaves it in the box («СК-29»).
    stranger = Tablet()
    assert (await orders(client, tablet, stranger.cookie)).json()["data"]["commands"] == []
    assert tablets.status_of(tablet_id)["status"] == "sent"

    taken = await orders(client, tablet)
    assert taken.status_code == 200
    data = taken.json()["data"]
    assert data["commands"] == [{"id": command_id, "kind": "open_tablet", "minutes": 10}]
    assert data["pin"] is None and data["shell"] is None
    assert tablets.status_of(tablet_id)["status"] == "fetched"
    assert (await orders(client, tablet)).json()["data"]["commands"] == [], "handed once"

    acked = await client.post(
        f"/api/v1/production/station/tablet-beat/commands/{command_id}/ack",
        json={"device_id": DEVICE, "status": "done"},
        headers=tablet.cookie,
    )
    assert acked.status_code == 200
    lines = await journal(db)
    assert any(line.startswith("Відкрив планшет") for line in lines)
    assert any("відкрито на 10 хвилин" in line for line in lines)


@pytest.mark.asyncio
async def test_retire_waits_for_a_hand_and_the_ack_says_declined_or_expired(
    db, client, make_worker, auth_cookie
):
    keeper = auth_cookie(await make_worker(role="programmer", tg_chat_id="3440004"))
    await a_table(db)
    tablet = Tablet()
    await beat(client, tablet)
    tablet_id = (await the_row(db)).id
    kid = (await row_on_the_page(client, keeper, tablet_id))["kiosk_id"]

    for status, word in (("declined", "відмовилися"), ("expired", "час вийшов")):
        tablets.reset()
        await beat(client, tablet)
        assert (await press(client, keeper, tablet_id, "retire_kiosk", kid)).status_code == 200
        [handed] = (await orders(client, tablet)).json()["data"]["commands"]
        assert handed["kind"] == "retire_kiosk" and "minutes" not in handed
        card = (await row_on_the_page(client, keeper, tablet_id))["command"]
        assert card["kind"] == "retire_kiosk" and card["deadline"] is not None
        acked = await client.post(
            f"/api/v1/production/station/tablet-beat/commands/{handed['id']}/ack",
            json={"device_id": DEVICE, "status": status},
            headers=tablet.cookie,
        )
        assert acked.status_code == 200
        assert tablets.status_of(tablet_id)["status"] == status
        assert any(word in line for line in await journal(db))


@pytest.mark.asyncio
async def test_retire_is_refused_while_the_tablet_holds_scans_and_the_row_says_so(
    db, client, make_worker, auth_cookie
):
    """«СК-56», P-236a D4: a retired tablet is reset next, and a reset eats its queue."""
    keeper = auth_cookie(await make_worker(role="programmer", tg_chat_id="3440009"))
    await a_table(db)
    tablet = Tablet()
    await beat(client, tablet, outbox=2400, storage_persisted=False)
    tablet_id = (await the_row(db)).id
    row = await row_on_the_page(client, keeper, tablet_id)
    assert (row["outbox"], row["storage_persisted"]) == (2400, False)

    refused = await press(client, keeper, tablet_id, "retire_kiosk", row["kiosk_id"])
    assert refused.status_code == 409
    assert refused.json()["detail"] == tablets.RETIRE_HOLDS_SCANS.format(name=row["name"], n=2400)
    assert (await orders(client, tablet)).json()["data"]["commands"] == [], "nothing queued"
    assert not any("Зняти кіоск" in line for line in await journal(db))
    # «Відкрити на 10 хвилин» eats nothing: a queue does not hold it back.
    opened = await press(client, keeper, tablet_id, "open_tablet", row["kiosk_id"])
    assert opened.status_code == 200
    tablets.reset()

    # The queue sent, the next beat says so, and the retire goes.
    await beat(client, tablet, outbox=0, storage_persisted=True)
    row = await row_on_the_page(client, keeper, tablet_id)
    assert (row["outbox"], row["storage_persisted"]) == (0, True)
    assert (
        await press(client, keeper, tablet_id, "retire_kiosk", row["kiosk_id"])
    ).status_code == 200


@pytest.mark.asyncio
async def test_a_home_beat_says_its_queue_too_and_a_strange_count_is_clamped(
    db, client, make_worker, auth_cookie
):
    keeper = auth_cookie(await make_worker(role="programmer", tg_chat_id="3440010"))
    tablet = Tablet()
    answer = await client.post(
        "/api/v1/production/station/tablet-beat",
        json={"device_id": tablet.device, "app": SHELL, "outbox": 10**9},
        headers=tablet.cookie,
    )
    assert answer.status_code == 200
    row = await row_on_the_page(client, keeper, (await the_row(db)).id)
    assert row["outbox"] == tablets.OUTBOX_MAX
    assert row["storage_persisted"] is None, "a page that has not said reads nothing"


@pytest.mark.asyncio
async def test_the_two_acts_need_our_shell_on_the_line_and_the_shown_identity(
    db, client, make_worker, auth_cookie
):
    keeper = auth_cookie(await make_worker(role="programmer", tg_chat_id="3440005"))
    await a_table(db)
    fully = Tablet("f0110000c0ffee00")
    await beat(client, fully, app=FULLY)
    fully_id = (await the_row(db, fully.device)).id
    kid = (await row_on_the_page(client, keeper, fully_id))["kiosk_id"]
    refused = await press(client, keeper, fully_id, "open_tablet", kid)
    assert refused.status_code == 409
    assert "уміє лише вона" in refused.json()["detail"]

    shell = Tablet()
    await beat(client, shell)
    shell_id = (await the_row(db)).id
    shown = (await row_on_the_page(client, keeper, shell_id))["kiosk_id"]
    stale = await press(client, keeper, shell_id, "retire_kiosk", "someone-else")
    assert stale.status_code == 422, "the identity the row showed is not the one on the line"
    unsaid = await client.post(
        f"/api/v1/admin/devices/tablets/{shell_id}/command",
        json={"kind": "retire_kiosk"},
        headers=keeper,
    )
    assert unsaid.status_code == 422

    await db.execute(
        update(StationTablet)
        .where(StationTablet.id == shell_id)
        .values(last_seen_at=datetime.now(UTC) - timedelta(minutes=5))
    )
    await db.commit()
    silent = await press(client, keeper, shell_id, "open_tablet", shown)
    assert silent.status_code == 409
    assert "не на зв'язку" in silent.json()["detail"]


@pytest.mark.asyncio
async def test_a_reboot_is_offered_for_our_shell_and_refused_for_a_bare_browser(
    db, client, make_worker, auth_cookie
):
    keeper = auth_cookie(await make_worker(role="programmer", tg_chat_id="3440006"))
    await a_table(db)
    shell = Tablet()
    await beat(client, shell)
    shell_id = (await the_row(db)).id
    sent = await client.post(
        f"/api/v1/admin/devices/tablets/{shell_id}/command",
        json={"kind": "reboot_tablet"},
        headers=keeper,
    )
    assert sent.status_code == 200, sent.text

    browser = Tablet("b0000000c0ffee00")
    await beat(client, browser, app="браузер")
    browser_id = (await the_row(db, browser.device)).id
    refused = await client.post(
        f"/api/v1/admin/devices/tablets/{browser_id}/command",
        json={"kind": "reboot_tablet"},
        headers=keeper,
    )
    assert refused.status_code == 409
    assert "у звичайному браузері" in refused.json()["detail"]


@pytest.mark.asyncio
async def test_the_pin_record_reaches_only_the_shells_own_request(
    db, client, make_worker, auth_cookie
):
    keeper = auth_cookie(await make_worker(role="programmer", tg_chat_id="3440007"))
    await a_table(db)
    tablet = Tablet()
    before = (await beat(client, tablet)).json()["data"]["shell_mark"]
    saved = await client.put(PIN_ROUTE, json={"pin": GOOD_PIN, "again": GOOD_PIN}, headers=keeper)
    assert saved.status_code == 200

    answers = [
        (await beat(client, tablet)).json(),
        (await home_beat(client, tablet)).json(),
        (await beat(client, tablet, app=FULLY)).json(),
        (await home_beat(client, tablet, app="браузер")).json(),
    ]
    for answer in answers:
        assert "pin" not in keys_in(answer), "the record never rides a beat"
    assert answers[0]["data"]["shell_mark"] != before, "a new PIN moves the mark"
    assert "shell_mark" not in answers[2]["data"], "a Fully tablet has no shell to ask"

    record = (await orders(client, tablet)).json()["data"]["pin"]
    row = await db.get(TabletShellSettings, 1)
    await db.refresh(row)
    assert record == {
        "salt": row.pin_salt.hex(),
        "hash": row.pin_hash.hex(),
        "iterations": 600_000,
    }


@pytest.mark.asyncio
async def test_the_orders_route_knows_only_known_tablets_and_offers_the_apk(db, client, tmp_path):
    await a_table(db)
    tablet = Tablet()
    unknown = await orders(client, tablet)
    assert unknown.status_code == 404

    await beat(client, tablet)
    tablet_shell.MANIFEST.write_text(
        json.dumps({"version_code": 4, "sha256": "cd" * 32, "path": "/kiosk/prometheya-kiosk.apk"}),
        encoding="utf-8",
    )
    tablet_shell.forget_manifest()
    data = (await orders(client, tablet)).json()["data"]
    assert data["shell"] == {
        "version_code": 4,
        "sha256": "cd" * 32,
        "path": "/kiosk/prometheya-kiosk.apk",
    }
    assert set(data) == {"commands", "pin", "shell"}


@pytest.mark.asyncio
async def test_the_screen_lock_line_comes_from_the_shells_info(
    db, client, make_worker, auth_cookie
):
    keeper = auth_cookie(await make_worker(role="programmer", tg_chat_id="3440008"))
    await a_table(db)
    tablet = Tablet()
    cleared_ms = int(datetime(2026, 11, 17, 12, 12, tzinfo=UTC).timestamp() * 1000)
    await beat(client, tablet, screen_lock="cleared", screen_lock_cleared_at=cleared_ms)
    tablet_id = (await the_row(db)).id
    row = await row_on_the_page(client, keeper, tablet_id)
    assert row["screen_lock"]["state"] == "cleared"
    assert row["screen_lock"]["cleared_at"].startswith("2026-11-17T12:12")

    await beat(client, tablet, screen_lock="stuck")
    assert (await row_on_the_page(client, keeper, tablet_id))["screen_lock"] == {
        "state": "stuck",
        "cleared_at": None,
    }
    await beat(client, tablet, screen_lock="nonsense")
    assert (await row_on_the_page(client, keeper, tablet_id))["screen_lock"] is None


# --------------------------------------------------------------------------
# «Т-17a»: the access point and the battery's word, before anything reads them
# --------------------------------------------------------------------------

AP = {
    "state": "ok",
    "via": "callback",
    "id": "9c:53:22:0a:1b:2c",
    "rssi": -51,
    "freq": 5180,
    "age": 4,
    "grant": True,
    "can_grant": True,
    "loc_on": True,
}


def access_point_lines(caplog) -> list[str]:
    return [r.getMessage() for r in caplog.records if "access point:" in r.getMessage()]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "said",
    [
        {"ap": AP, "battery_status": "not_charging"},
        {"ap": None, "battery_status": None},
        {"ap": "nonsense", "battery_status": 5},
        {"ap": [1, {"state": "ok"}], "battery_status": {"a": "b"}},
        {"ap": {"state": ["ok"], "id": {"x": 1}, "extra": "y" * 5000}},
    ],
)
async def test_the_new_fields_are_taken_in_any_shape_and_change_no_row(db, client, said):
    await a_table(db)
    tablet = Tablet()
    assert (await beat(client, tablet)).status_code == 200

    def kept(row: StationTablet) -> dict:
        moving = {"last_seen_at", "updated_at"}
        return {
            c.key: getattr(row, c.key) for c in StationTablet.__table__.c if c.key not in moving
        }

    before = kept(await the_row(db))
    assert (await beat(client, tablet, **said)).status_code == 200
    assert kept(await the_row(db)) == before, "nothing is stored before «Т-17b»"
    answered = await home_beat(client, tablet, **said)
    assert answered.status_code == 200, answered.text
    asked = await orders(client, tablet, ap=said["ap"])
    assert asked.status_code == 200, asked.text
    assert set(asked.json()["data"]) == {"commands", "pin", "shell"}


@pytest.mark.asyncio
async def test_the_log_names_the_access_point_once_per_change(db, client, caplog):
    await a_table(db)
    tablet = Tablet()
    with caplog.at_level(logging.INFO, logger="prometheya"):
        await beat(client, tablet)
        assert access_point_lines(caplog) == [], "an older shell says nothing"
        await beat(client, tablet, ap=AP)
        for aged in (34, 64, 94):
            await beat(client, tablet, ap={**AP, "age": aged, "rssi": -60})
        await home_beat(client, tablet, ap=AP)
        await orders(client, tablet, ap=AP)
        first = access_point_lines(caplog)
        assert len(first) == 1, "never one per beat, whichever road it came by"
        assert (
            f"tablet {DEVICE} access point: state=ok via=callback id=9c:53:22:0a:1b:2c" in first[0]
        )
        assert "grant=True loc_on=True can_grant=True rssi=-51 freq=5180" in first[0]
        await orders(client, tablet, ap={**AP, "via": "read", "id": "9c:53:22:0a:1b:40"})
        await beat(client, tablet, ap={**AP, "state": "x\nforged line", "id": "z" * 900})
    lines = access_point_lines(caplog)
    assert len(lines) == 3
    assert "via=read id=9c:53:22:0a:1b:40" in lines[1]
    assert "\n" not in lines[2] and len(lines[2]) < 400


@pytest.mark.asyncio
async def test_the_log_names_the_batterys_word_once_per_change(db, client, caplog):
    await a_table(db)
    tablet = Tablet()
    with caplog.at_level(logging.INFO, logger="prometheya"):
        for _ in range(2):
            await beat(client, tablet, ap=AP, battery_status="charging")
            await orders(client, tablet, ap=AP)
        assert len(access_point_lines(caplog)) == 1, "the shell's own road carries no such word"
        await home_beat(client, tablet, ap=AP, battery_status="not_charging")
        await orders(client, tablet, ap={**AP, "id": "9c:53:22:0a:1b:40"})
    lines = access_point_lines(caplog)
    assert len(lines) == 3
    assert "battery_status=charging" in lines[0]
    assert "battery_status=not_charging" in lines[1]
    assert "battery_status=not_charging" in lines[2], "the last word is kept, never lost"


def test_a_place_gone_back_or_an_hour_old_is_written_once(caplog):
    with caplog.at_level(logging.INFO, logger="prometheya"):

        def written(ap: object, battery: object = "full") -> int:
            caplog.clear()
            tablet_shell.note_access_point(DEVICE, ap, battery)
            return len(access_point_lines(caplog))

        assert written(AP) == 1
        assert [written({**AP, "age": age}) for age in (3599, 3600, 3660, 30000)] == [0, 1, 0, 0]
        assert [written(gone) for gone in (None, None, "nonsense")] == [1, 0, 0]
        assert [written({**AP, "age": 30060}), written(AP), written(AP)] == [1, 1, 0]
        assert written({**AP, "age": "long"}) == 0, "an age that is no number is no news"


def test_an_older_shell_says_neither_and_writes_nothing(caplog):
    with caplog.at_level(logging.INFO, logger="prometheya"):
        tablet_shell.note_access_point(DEVICE, None, None)
        tablet_shell.note_access_point(DEVICE, None)
        assert access_point_lines(caplog) == []
        assert not tablet_shell._access_points
        tablet_shell.note_access_point(DEVICE, None, "full")
        assert "access point: none battery_status=full" in access_point_lines(caplog)[0]


DEPLOY = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "deploy.yml"


@pytest.mark.skipif(not DEPLOY.is_file(), reason="needs the checkout: .github/ is not in the image")
def test_a_failed_deploys_print_of_the_log_has_no_access_points():
    printed = [
        line.strip()
        for line in DEPLOY.read_text(encoding="utf-8").splitlines()
        if "docker logs prometheya_backend" in line
    ]
    assert printed == [
        "docker logs prometheya_backend 2>&1 | grep -av ' access point: ' | tail -n 80 || true"
    ]


def test_the_last_words_are_kept_for_five_hundred_devices(caplog):
    with caplog.at_level(logging.INFO, logger="prometheya"):
        for n in range(tablet_shell.ACCESS_POINT_DEVICES + 1):
            tablet_shell.note_access_point(f"device-{n:04d}", AP)
        assert len(tablet_shell._access_points) == tablet_shell.ACCESS_POINT_DEVICES
        caplog.clear()
        tablet_shell.note_access_point("device-0500", AP)
        assert access_point_lines(caplog) == [], "still known"
        tablet_shell.note_access_point("device-0000", AP)
        assert len(access_point_lines(caplog)) == 1, "the oldest was let go"
