"""The table tablet's heartbeat, its row on «Пристрої», its two acts («Т-2b», 03.10.2026).

A station page running on a tablet posts a beat every minute; the beat is an
upsert on the id the page knows itself by. What these tests hold the code to:
one row per tablet whatever table it moves to, a charge that is a percentage
or nothing, «не заряджається» only once a second beat says so, a command that
rides the beat's answer once and is journaled on both ends, a reboot refused
where Fully is not, and «не на зв'язку» told once per silence in the plant's
hours, cleared by the next beat.
"""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, update

from core.errors import ConflictError
from core.permissions import Permission
from core.redis_client import redis_client
from core.security import create_kiosk_token
from core.timeutils import KYIV_TZ
from database.models import AdminActionLog, StationTablet, Workplace
from main import CONSTRAINT_MESSAGES
from services import station_tablets as tablets
from services import station_watch

pytestmark = pytest.mark.db

DEVICES = "/api/v1/admin/devices"
KIOSK_PASSWORD = "планшет-тест"
DEVICE = "a1b2c3d4e5f60718"
OTHER = "f0e1d2c3b4a59687"
FULLY = "Fully 1.56"

# Monday 28.09.2026, 10:00 Kyiv.
MONDAY_MORNING = datetime(2026, 9, 28, 10, 0, tzinfo=KYIV_TZ)


def beat_url(code: str) -> str:
    return f"/api/v1/production/station/{code}/tablet"


def ack_url(code: str, command_id: str) -> str:
    return f"/api/v1/production/station/{code}/tablet/commands/{command_id}/ack"


def station() -> dict:
    return {"Cookie": f"kiosk_token={create_kiosk_token()}"}


@pytest.fixture(autouse=True)
def kiosk_password(monkeypatch):
    monkeypatch.setenv("TABLET_KIOSK_PASSWORD", KIOSK_PASSWORD)


@pytest.fixture(autouse=True)
async def nothing_is_carried_between_tests():
    """The command box is process memory; a test is a restart."""
    tablets.reset()
    for pattern in ("rl:tablet_*", "rl:printer_admin*", "rl:devices_read*"):
        async for key in redis_client.scan_iter(pattern):
            await redis_client.delete(key)
    yield
    tablets.reset()


async def a_table(db, code: str = "tb_1", label: str = "Збирання 1") -> Workplace:
    table = Workplace(code=code, station_kind="assembly", label_uk=label)
    db.add(table)
    await db.flush()
    return table


async def beat(client, code: str = "tb_1", **fields):
    body = {
        "device_id": DEVICE,
        "model": "SM-X230",
        "app": FULLY,
        "battery": 80,
        "plugged": True,
        **fields,
    }
    return await client.post(beat_url(code), json=body, headers=station())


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


# --------------------------------------------------------------------------
# The beat
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_beat_is_one_row_per_tablet_whatever_table_it_moves_to(db, client):
    first = (await a_table(db, "tb_1")).id
    second = (await a_table(db, "tb_2", "Збирання 2")).id

    resp = await beat(client, "tb_1")
    assert resp.status_code == 200
    assert resp.json()["data"]["commands"] == []
    row = await the_row(db)
    assert (row.workplace_id, row.model, row.app, row.battery, row.plugged) == (
        first,
        "SM-X230",
        FULLY,
        80,
        True,
    )

    assert (await beat(client, "tb_2", battery=79)).status_code == 200
    row = await the_row(db)
    assert (row.workplace_id, row.battery) == (second, 79)
    count = (await db.execute(select(StationTablet))).scalars().all()
    assert len(count) == 1, "the second beat updates the row, it does not add one"


@pytest.mark.asyncio
async def test_a_charge_that_is_no_percentage_is_no_charge(db, client):
    await a_table(db)
    await beat(client, battery=140)
    assert (await the_row(db)).battery is None
    await beat(client, battery=-1)
    assert (await the_row(db)).battery is None


@pytest.mark.asyncio
async def test_not_charging_is_said_by_the_second_beat_and_ends_on_the_cable(db, client):
    await a_table(db)
    await beat(client, plugged=False)
    row = await the_row(db)
    assert row.unplugged_since is not None
    assert not tablets.not_charging(row), "one beat may be a cable being reseated"

    # A minute later the page says it again; the moment it first said so stays.
    a_minute_ago = datetime.now(UTC) - timedelta(minutes=1)
    await db.execute(
        update(StationTablet)
        .where(StationTablet.device_id == DEVICE)
        .values(unplugged_since=a_minute_ago)
    )
    await db.commit()
    await beat(client, plugged=False)
    row = await the_row(db)
    assert abs(row.unplugged_since - a_minute_ago) < timedelta(seconds=1)
    assert tablets.not_charging(row)

    await beat(client, plugged=True)
    row = await the_row(db)
    assert row.unplugged_since is None
    assert not tablets.not_charging(row)


@pytest.mark.asyncio
async def test_a_beat_needs_the_kiosk_cookie_a_table_and_an_id(db, client):
    await a_table(db)
    locked = await client.post(beat_url("tb_1"), json={"device_id": DEVICE})
    assert locked.status_code == 401
    nowhere = await beat(client, "tb_none")
    assert nowhere.status_code == 404
    assert "tb_none" in nowhere.json()["detail"]
    odd = await beat(client, device_id="<b>x</b>yz")
    assert odd.status_code == 422
    assert odd.json()["detail"] == tablets.BAD_DEVICE_ID


@pytest.mark.asyncio
async def test_a_new_tablet_past_the_ceiling_is_refused_and_a_known_one_is_not(
    db, client, monkeypatch
):
    await a_table(db)
    monkeypatch.setattr(tablets, "TABLETS_MAX", 1)
    assert (await beat(client)).status_code == 200
    refused = await beat(client, device_id=OTHER)
    assert refused.status_code == 409
    assert "забудьте старі" in refused.json()["detail"]
    assert (await beat(client)).status_code == 200


# --------------------------------------------------------------------------
# The two acts
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_reload_goes_out_on_the_next_beat_once_and_the_answer_is_journaled(
    db, make_worker, client, auth_cookie
):
    boss = await make_worker(role="super_admin", tg_chat_id="3420001")
    as_boss = auth_cookie(boss)
    await a_table(db)
    await beat(client)
    tablet_id = (await the_row(db)).id

    sent = await client.post(
        f"{DEVICES}/tablets/{tablet_id}/command",
        json={"kind": "reload_page"},
        headers=as_boss,
    )
    assert sent.status_code == 200
    assert await journal(db) == ["Перезапустив сторінку на планшеті «SM-X230» (стіл «Збирання 1»)"]
    view = await client.get("/api/v1/production/station/tb_1", headers=station())
    assert view.json()["data"]["tablet_command_waiting"] is True

    [command] = (await beat(client)).json()["data"]["commands"]
    assert command["kind"] == "reload_page"
    assert (await beat(client)).json()["data"]["commands"] == [], "handed out once"
    view = await client.get("/api/v1/production/station/tb_1", headers=station())
    assert view.json()["data"]["tablet_command_waiting"] is False

    acked = await client.post(
        ack_url("tb_1", command["id"]),
        json={"device_id": DEVICE, "status": "done"},
        headers=station(),
    )
    assert acked.status_code == 200
    assert tablets.status_of(tablet_id)["status"] == "done"
    assert (await journal(db))[-1] == "Планшет «SM-X230»: сторінку перезапущено"


@pytest.mark.asyncio
async def test_another_tablets_command_is_not_this_ones_to_answer(db, client, make_worker):
    boss = await make_worker(role="programmer", tg_chat_id="3420002")
    await a_table(db)
    await beat(client)
    await beat(client, device_id=OTHER)
    tablet_id = (await the_row(db)).id
    await db.refresh(boss)
    await tablets.send(db, tablet_id, tablets.RELOAD_PAGE, boss)
    [command] = (await beat(client)).json()["data"]["commands"]

    stranger = await client.post(
        ack_url("tb_1", command["id"]),
        json={"device_id": OTHER, "status": "done"},
        headers=station(),
    )
    assert stranger.status_code == 404
    assert tablets.status_of(tablet_id)["status"] == "fetched"


@pytest.mark.asyncio
async def test_a_reboot_needs_fully_and_a_command_needs_a_tablet_that_answers(
    db, client, make_worker
):
    boss = await make_worker(role="programmer", tg_chat_id="3420003")
    await a_table(db)
    await beat(client, app="браузер")
    tablet_id = (await the_row(db)).id

    await db.refresh(boss)
    with pytest.raises(ConflictError) as not_fully:
        await tablets.send(db, tablet_id, tablets.REBOOT_TABLET, boss)
    assert "у звичайному браузері" in str(not_fully.value)
    # The page itself can still be reloaded from a plain browser.
    assert (await tablets.send(db, tablet_id, tablets.RELOAD_PAGE, boss))["status"] == "sent"
    await db.refresh(boss)
    with pytest.raises(ConflictError) as busy:
        await tablets.send(db, tablet_id, tablets.RELOAD_PAGE, boss)
    assert "ще не виконано" in str(busy.value)

    tablets.reset()
    await db.execute(
        update(StationTablet)
        .where(StationTablet.id == tablet_id)
        .values(last_seen_at=datetime.now(UTC) - timedelta(minutes=5))
    )
    await db.commit()
    await db.refresh(boss)
    with pytest.raises(ConflictError) as silent:
        await tablets.send(db, tablet_id, tablets.RELOAD_PAGE, boss)
    assert "не на зв'язку" in str(silent.value)


@pytest.mark.asyncio
async def test_the_acts_are_the_device_keepers(db, client, make_worker, auth_cookie):
    foreman = auth_cookie(await make_worker(role="sub_admin", tg_chat_id="3420004"))
    keeper = auth_cookie(await make_worker(role="programmer", tg_chat_id="3420005"))
    await a_table(db)
    await beat(client)
    tablet_id = (await the_row(db)).id
    refused = await client.post(
        f"{DEVICES}/tablets/{tablet_id}/command",
        json={"kind": "reload_page"},
        headers=foreman,
    )
    assert refused.status_code == 403
    unknown = await client.post(
        f"{DEVICES}/tablets/{tablet_id}/command",
        json={"kind": "factory_reset"},
        headers=keeper,
    )
    assert unknown.status_code == 422


# --------------------------------------------------------------------------
# «Пристрої»
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_page_lists_tablets_with_their_table_state_and_charge(
    db, client, make_worker, auth_cookie
):
    boss = await make_worker(role="super_admin", tg_chat_id="3420006")
    as_boss = auth_cookie(boss)
    await a_table(db)
    await beat(client, plugged=False, battery=34)
    await beat(client, device_id=OTHER, model="SM-X210", app="браузер")
    await db.execute(
        update(StationTablet)
        .where(StationTablet.device_id == OTHER)
        .values(last_seen_at=datetime.now(UTC) - timedelta(minutes=10))
    )
    await db.commit()

    page = (await client.get(DEVICES, headers=as_boss)).json()["data"]
    rows = {row["device_id"]: row for row in page["tablets"]}
    assert rows[DEVICE]["state"] == "online"
    assert rows[DEVICE]["workplace"] == {"code": "tb_1", "label_uk": "Збирання 1"}
    assert (rows[DEVICE]["battery"], rows[DEVICE]["plugged"]) == (34, False)
    assert rows[DEVICE]["not_charging"] is False
    assert rows[OTHER]["state"] == "offline"
    assert rows[OTHER]["name"] == "SM-X210"


@pytest.mark.asyncio
async def test_a_tablet_is_renamed_and_only_a_silent_one_is_forgotten(
    db, client, make_worker, auth_cookie
):
    boss = await make_worker(role="programmer", tg_chat_id="3420007")
    as_boss = auth_cookie(boss)
    await a_table(db)
    await beat(client)
    tablet_id = (await the_row(db)).id

    renamed = await client.put(
        f"{DEVICES}/tablets/{tablet_id}",
        json={"label_uk": "  Планшет  збирання "},
        headers=as_boss,
    )
    assert renamed.json()["data"]["name"] == "Планшет збирання"
    refused = await client.delete(f"{DEVICES}/tablets/{tablet_id}", headers=as_boss)
    assert refused.status_code == 409
    assert "на зв'язку" in refused.json()["detail"]

    await db.execute(
        update(StationTablet)
        .where(StationTablet.id == tablet_id)
        .values(last_seen_at=datetime.now(UTC) - timedelta(minutes=10))
    )
    await db.commit()
    gone = await client.delete(f"{DEVICES}/tablets/{tablet_id}", headers=as_boss)
    assert gone.status_code == 200
    assert await journal(db) == [
        "Перейменував планшет «SM-X230» на «Планшет збирання»",
        "Забув планшет «Планшет збирання»",
    ]


@pytest.mark.asyncio
async def test_the_scanner_is_typed_by_the_device_keeper_and_journaled(
    db, client, make_worker, auth_cookie
):
    keeper = auth_cookie(await make_worker(role="programmer", tg_chat_id="3420008"))
    foreman = auth_cookie(await make_worker(role="sub_admin", tg_chat_id="3420009"))
    await a_table(db)
    await beat(client)
    tablet_id = (await the_row(db)).id
    url = f"{DEVICES}/tablets/{tablet_id}/scanner"

    assert (
        await client.put(url, json={"scanner_label": "XB-D30"}, headers=foreman)
    ).status_code == 403
    assert (
        await client.put(url, json={"scanner_label": "x" * 81}, headers=keeper)
    ).status_code == 422

    typed = await client.put(url, json={"scanner_label": "  XB-D30   № 3 "}, headers=keeper)
    assert typed.json()["data"]["scanner_label"] == "XB-D30 № 3"
    page = (await client.get(DEVICES, headers=keeper)).json()["data"]
    assert page["tablets"][0]["scanner_label"] == "XB-D30 № 3"

    cleared = await client.put(url, json={"scanner_label": "  "}, headers=keeper)
    assert cleared.json()["data"]["scanner_label"] is None
    assert (await the_row(db)).scanner_label is None
    assert await journal(db) == [
        "Записав сканер планшета «SM-X230»: XB-D30 № 3",
        "Прибрав запис сканера планшета «SM-X230»",
    ]


# --------------------------------------------------------------------------
# The pilot's two numbers in the row («СК-4»)
# --------------------------------------------------------------------------


def _seen(at: datetime, lowest: int | None, missed: int | None) -> StationTablet:
    return StationTablet(
        device_id=DEVICE, last_seen_at=at, battery_min_today=lowest, beats_missed_today=missed
    )


def test_a_first_beat_starts_the_day_with_its_own_charge():
    assert tablets.day_counters(None, 80, MONDAY_MORNING) == (80, 0)
    assert tablets.day_counters(None, None, MONDAY_MORNING) == (None, 0)


def test_the_same_day_keeps_the_lowest_charge_and_adds_the_silence():
    before = _seen(MONDAY_MORNING, 70, 2)
    # Four minutes since the last beat: three should have come between.
    later = MONDAY_MORNING + timedelta(minutes=4)
    assert tablets.day_counters(before, 85, later) == (70, 5)
    assert tablets.day_counters(before, 64, later) == (64, 5)
    assert tablets.day_counters(before, None, later) == (70, 5), "no reading lowers nothing"
    assert tablets.day_counters(_seen(MONDAY_MORNING, None, None), 90, later) == (90, 3)


def test_a_new_kyiv_day_starts_both_again_and_the_count_stops_at_its_ceiling():
    last_night = datetime(2026, 9, 28, 23, 59, tzinfo=KYIV_TZ)
    just_after = datetime(2026, 9, 29, 0, 1, tzinfo=KYIV_TZ)
    assert tablets.day_counters(_seen(last_night, 12, 40), 95, just_after) == (95, 0)
    worn = _seen(MONDAY_MORNING, 50, tablets.BEATS_MISSED_MAX - 1)
    assert tablets.day_counters(worn, 50, MONDAY_MORNING + timedelta(minutes=30)) == (
        50,
        tablets.BEATS_MISSED_MAX,
    )


@pytest.mark.asyncio
async def test_the_beat_writes_the_days_numbers_and_tomorrow_starts_them_again(
    db, client, monkeypatch
):
    await a_table(db)
    clock = [MONDAY_MORNING]
    monkeypatch.setattr(tablets, "_now", lambda: clock[0])

    await beat(client, battery=80)
    row = await the_row(db)
    assert (row.battery_min_today, row.beats_missed_today) == (80, 0)

    clock[0] = MONDAY_MORNING + timedelta(minutes=4)
    await beat(client, battery=86)
    row = await the_row(db)
    assert (row.battery_min_today, row.beats_missed_today) == (80, 3)

    clock[0] = MONDAY_MORNING + timedelta(days=1)
    await beat(client, battery=97)
    row = await the_row(db)
    assert (row.battery_min_today, row.beats_missed_today) == (97, 0)


@pytest.mark.asyncio
async def test_the_page_shows_todays_numbers_and_nothing_of_yesterdays(
    db, client, make_worker, auth_cookie
):
    keeper = auth_cookie(await make_worker(role="programmer", tg_chat_id="3420010"))
    await a_table(db)
    await beat(client)
    await beat(client, device_id=OTHER)
    await db.execute(
        update(StationTablet)
        .where(StationTablet.device_id == DEVICE)
        .values(battery_min_today=41, beats_missed_today=6)
    )
    await db.execute(
        update(StationTablet)
        .where(StationTablet.device_id == OTHER)
        .values(
            battery_min_today=12,
            beats_missed_today=9,
            last_seen_at=datetime.now(UTC) - timedelta(days=1, hours=1),
        )
    )
    await db.commit()

    page = (await client.get(DEVICES, headers=keeper)).json()["data"]
    rows = {row["device_id"]: row for row in page["tablets"]}
    assert (rows[DEVICE]["battery_min_today"], rows[DEVICE]["beats_missed_today"]) == (41, 6)
    assert (rows[OTHER]["battery_min_today"], rows[OTHER]["beats_missed_today"]) == (None, None)


def test_every_constraint_of_the_row_has_its_sentence():
    for name in (
        "uq_station_tablets_device",
        "fk_station_tablets_workplace",
        "ck_station_tablets_battery",
        "ck_station_tablets_unplugged_pair",
        "ck_station_tablets_battery_min",
        "ck_station_tablets_beats_missed",
    ):
        assert name in CONSTRAINT_MESSAGES


# --------------------------------------------------------------------------
# The watch
# --------------------------------------------------------------------------


class _Handle:
    def __init__(self, session):
        self._session = session

    async def __aenter__(self):
        return self._session

    async def __aexit__(self, *exc):
        return False


@pytest.mark.asyncio
async def test_a_silent_tablet_is_told_once_and_the_next_beat_clears_it(db, client, monkeypatch):
    sent: list = []

    async def capture(_db, notice):
        sent.append(notice)
        return True

    monkeypatch.setattr(station_watch, "AsyncSessionLocal", lambda: _Handle(db))
    monkeypatch.setattr(station_watch, "deliver_now", capture)
    table = await a_table(db)
    db.add(
        StationTablet(
            device_id=DEVICE,
            workplace_id=table.id,
            model="SM-X230",
            label_uk="Планшет збирання",
            last_seen_at=MONDAY_MORNING - timedelta(minutes=7),
        )
    )
    await db.flush()

    assert await station_watch.watch_stations(MONDAY_MORNING) == 1
    [notice] = sent
    assert notice.code == "station_offline"
    assert notice.audience == Permission.MANAGE_SYSTEM
    assert "Планшет «Планшет збирання» (стіл «Збирання 1») не на зв'язку з 09:53" in notice.text
    assert "Wi-Fi" in notice.text
    assert await station_watch.watch_stations(MONDAY_MORNING + timedelta(minutes=1)) == 0

    await beat(client)
    assert (await the_row(db)).offline_notified_at is None


@pytest.mark.asyncio
async def test_a_tablet_silent_since_an_earlier_day_is_told_with_the_date(db, monkeypatch):
    sent: list = []

    async def capture(_db, notice):
        sent.append(notice)
        return True

    monkeypatch.setattr(station_watch, "AsyncSessionLocal", lambda: _Handle(db))
    monkeypatch.setattr(station_watch, "deliver_now", capture)
    db.add(
        StationTablet(
            device_id=DEVICE,
            model="SM-X230",
            label_uk="Планшет збирання",
            last_seen_at=MONDAY_MORNING - timedelta(days=1),
        )
    )
    await db.flush()

    assert await station_watch.watch_stations(MONDAY_MORNING) == 1
    assert "не на зв'язку з 27.09 о 10:00" in sent[0].text
