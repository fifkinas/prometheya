"""Every device a station PC reports, and what its poll turns into («С-2»,
27.09.2026).

Two halves. The pure one (`core/devices.py`) is what an agent's device list is
allowed to become: the key a device is recognised by from one poll to the
next, the kind the kernel's words allow, and the fingerprint that lets an
unchanged poll write nothing. The other half (`services/device_inventory.py`)
is the poll itself: rows appear, go absent and come back, and a transition is
a message only when somebody depends on the device and the absence has lasted.
"""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from core.devices import (
    KIND_DISPLAY,
    KIND_HID,
    KIND_OTHER,
    KIND_PRINTER,
    KIND_SCANNER,
    MAX_DEVICES,
    MAX_KIOSK_UNITS,
    MAX_TEXT,
    classify,
    clean_devices,
    clean_station,
    device_key,
    inventory_hash,
    reports_devices,
)
from core.permissions import Permission
from database.models import PrintAgent, Printer, StationDevice, Workplace
from services import device_inventory
from services import print_agent_service as agents
from services.printer_service import TRANSPORT_AGENT

GODEX = {
    "bus_path": "1-1.3",
    "vendor_id": "195f",
    "product_id": "0001",
    "manufacturer": "GODEX",
    "product": "G500",
    "serial": "254607F6",
    "interfaces": [{"class": "07", "protocol": "02"}],
}
# A wedge scanner: a keyboard to the kernel, and usually no serial.
WEDGE = {
    "bus_path": "1-1.4",
    "vendor_id": "0c2e",
    "product_id": "0b61",
    "manufacturer": "Honeywell",
    "product": "Voyager 1250g",
    "serial": "",
    "interfaces": [{"class": "03", "protocol": "01"}],
}
MOUSE = {
    "bus_path": "1-1.5",
    "vendor_id": "046d",
    "product_id": "c077",
    "manufacturer": "Logitech",
    "product": "USB Optical Mouse",
    "serial": "",
    "interfaces": [{"class": "03", "protocol": "02"}],
}
SCREEN = {"connector": "HDMI-A-1", "enabled": True, "mode": "1920x1080"}
STATION = {"hostname": "station-1", "uptime_seconds": 3600, "kiosk_units": ["dv_1"]}
PRINTER_REPORT = {"present": True, "device": "/dev/usb/lp0", "serial": "254607F6"}


# --------------------------------------------------------------------------
# The pure half
# --------------------------------------------------------------------------


def test_a_device_with_a_serial_is_known_by_it_wherever_it_is_plugged():
    moved = {**GODEX, "bus_path": "1-2"}
    assert device_key(GODEX) == "usb:195f:0001:254607F6"
    assert device_key(moved) == device_key(GODEX)


def test_a_device_without_a_serial_is_known_by_its_port():
    assert device_key(WEDGE) == "usb:1-1.4:0c2e:0b61"
    assert device_key({**WEDGE, "bus_path": "1-2"}) != device_key(WEDGE)


def test_a_display_is_known_by_its_connector():
    assert device_key(SCREEN) == "drm:HDMI-A-1"


def test_the_kernel_decides_printer_keyboard_display_and_never_scanner():
    assert classify(GODEX) == KIND_PRINTER
    # A Godex is a printer whatever its firmware announces.
    assert classify({**GODEX, "interfaces": [{"class": "ff", "protocol": ""}]}) == KIND_PRINTER
    # Any class-07 interface is a printer, whoever made it.
    assert (
        classify({**MOUSE, "vendor_id": "04b8", "interfaces": [{"class": "07", "protocol": "02"}]})
        == KIND_PRINTER
    )
    assert classify(WEDGE) == KIND_HID
    assert classify(MOUSE) == KIND_OTHER
    assert classify(SCREEN) == KIND_DISPLAY
    assert classify({**MOUSE, "interfaces": []}) == KIND_OTHER


def test_the_fingerprint_ignores_the_order_of_devices_and_of_their_keys():
    listed = clean_devices([GODEX, WEDGE, SCREEN])
    shuffled = clean_devices([SCREEN, dict(reversed(list(WEDGE.items()))), GODEX])
    assert listed is not None and shuffled is not None
    assert inventory_hash(listed) == inventory_hash(shuffled)
    assert inventory_hash(listed) != inventory_hash(listed[:2])


def test_no_list_and_an_empty_list_are_different_answers():
    # None is an agent 1.0; [] is a 1.1 PC with nothing plugged in.
    assert clean_devices(None) is None
    assert clean_devices([]) == []
    assert clean_devices("everything") == []


def test_what_cannot_be_named_is_dropped_rather_than_repaired():
    kept = clean_devices(
        [
            {**WEDGE, "bus_path": "", "serial": ""},  # neither port nor serial
            {**GODEX, "vendor_id": "GODEX"},  # not a vendor id
            {"connector": "HDMI A 1"},  # not a connector
            "a string",
            {**GODEX, "bus_path": "../../etc", "product": "x" * 500},
        ]
    )
    assert kept is not None
    assert len(kept) == 1
    assert kept[0]["bus_path"] == ""
    assert kept[0]["serial"] == "254607F6"
    assert len(kept[0]["product"]) == MAX_TEXT


def test_one_poll_carries_at_most_the_cap():
    many = [{**GODEX, "serial": f"S{i:05d}"} for i in range(MAX_DEVICES + 10)]
    kept = clean_devices(many)
    assert kept is not None and len(kept) == MAX_DEVICES


def test_the_station_block_keeps_only_what_fits():
    facts = clean_station(
        {
            "hostname": "station-1\x00",
            "uptime_seconds": True,
            "kiosk_units": ["dv_1", "dv_1", "BAD UNIT", "", *[f"u{i}" for i in range(20)]],
        }
    )
    assert facts is not None
    assert facts["hostname"] == "station-1"
    assert facts["uptime_seconds"] is None
    assert facts["kiosk_units"][:2] == ["dv_1", ""]
    assert len(facts["kiosk_units"]) == MAX_KIOSK_UNITS
    assert clean_station({"uptime_seconds": -5})["uptime_seconds"] is None  # type: ignore[index]
    assert clean_station({"uptime_seconds": 12.7})["uptime_seconds"] == 12  # type: ignore[index]
    assert clean_station(None) is None


def test_an_agent_reports_its_devices_from_one_point_one():
    assert not reports_devices(None)
    assert not reports_devices("1.0")
    assert not reports_devices("1.0.9")
    assert not reports_devices("dev")
    assert reports_devices("1.1")
    assert reports_devices("1.10")
    assert reports_devices("2")


# --------------------------------------------------------------------------
# The poll
# --------------------------------------------------------------------------


async def a_pc(db, *, hostname: str = "") -> PrintAgent:
    agent = PrintAgent(
        label_uk="",
        hostname=hostname,
        registered_at=datetime.now(UTC),
        registered_by_name="Тест Директор",
    )
    db.add(agent)
    await db.flush()
    agent.key_hash = agents._hash_key(agents.new_key())
    agent.enrolled_at = datetime.now(UTC)
    await db.flush()
    return agent


async def a_card(db, agent: PrintAgent, *, serial: str = "", label: str = "Принтер столу «Т»"):
    card = Printer(
        code=f"st_{uuid.uuid4().hex[:8]}",
        label_uk=label,
        usb_serial=serial,
        device_fallback="MOCK",
        width_mm=30,
        height_mm=20,
        gap_mm=2,
        darkness=12,
        speed=5,
        transport=TRANSPORT_AGENT,
        agent_id=agent.id,
    )
    db.add(card)
    await db.flush()
    return card


async def poll(db, agent, devices, *, station=STATION, version="1.1"):
    return await device_inventory.record_poll(
        db,
        agent,
        printer_report=PRINTER_REPORT,
        agent_version=version,
        station=station,
        devices=devices,
        address="192.168.0.245",
    )


async def rows_of(db, agent) -> dict[str, StationDevice]:
    found = (
        await db.execute(select(StationDevice).where(StationDevice.agent_id == agent.id))
    ).scalars()
    return {row.device_key: row for row in found}


@pytest.mark.asyncio
async def test_the_first_poll_writes_every_device_and_names_the_new_godex(db):
    agent = await a_pc(db)

    notices = await poll(db, agent, [GODEX, WEDGE, SCREEN])

    rows = await rows_of(db, agent)
    assert {r.kind for r in rows.values()} == {KIND_PRINTER, KIND_HID, KIND_DISPLAY}
    assert all(r.present and r.absent_since is None for r in rows.values())
    assert rows["drm:HDMI-A-1"].product == "1920x1080"
    assert [n.code for n in notices] == ["printer_appeared"]
    assert notices[0].audience == Permission.MANAGE_PRINTERS
    assert "254607F6" in notices[0].text
    assert "station-1" in notices[0].text


@pytest.mark.asyncio
async def test_the_poll_stamps_the_pc_itself(db):
    agent = await a_pc(db, hostname="old-name")
    agent.offline_notified_at = datetime.now(UTC)

    await poll(db, agent, [])

    assert agent.hostname == "station-1"
    assert agent.address == "192.168.0.245"
    assert agent.agent_version == "1.1"
    assert agent.offline_notified_at is None
    assert agent.last_report == {**PRINTER_REPORT, "uptime_seconds": 3600, "kiosk_units": ["dv_1"]}


@pytest.mark.asyncio
async def test_an_unchanged_poll_writes_no_device_row(db, monkeypatch):
    agent = await a_pc(db)
    await poll(db, agent, [GODEX, WEDGE])
    synced: list[int] = []
    real = device_inventory.sync_devices

    async def counted(*args, **kwargs):
        synced.append(1)
        return await real(*args, **kwargs)

    monkeypatch.setattr(device_inventory, "sync_devices", counted)

    assert await poll(db, agent, [WEDGE, GODEX]) == []
    assert synced == []
    await poll(db, agent, [GODEX])
    assert synced == [1]


@pytest.mark.asyncio
async def test_an_agent_one_point_oh_syncs_nothing(db):
    agent = await a_pc(db)

    await poll(db, agent, None, station=None, version="1.0")

    assert await rows_of(db, agent) == {}
    assert agent.last_inventory_hash is None
    assert agent.last_report == PRINTER_REPORT


@pytest.mark.asyncio
async def test_a_keyboard_pulled_out_is_marked_and_told_to_nobody(db):
    agent = await a_pc(db)
    await poll(db, agent, [GODEX, WEDGE])

    assert await poll(db, agent, [GODEX]) == []

    wedge = (await rows_of(db, agent))[device_key(WEDGE)]
    assert not wedge.present
    assert wedge.absent_since is not None
    wedge.absent_since -= timedelta(minutes=5)
    await db.flush()
    assert await poll(db, agent, [GODEX]) == []


@pytest.mark.asyncio
async def test_a_scanner_is_told_lost_only_once_the_absence_has_lasted(db):
    agent = await a_pc(db)
    table = Workplace(code="dv_1", station_kind="assembly", label_uk="Збирання 1")
    db.add(table)
    await poll(db, agent, [GODEX, WEDGE])
    wedge = (await rows_of(db, agent))[device_key(WEDGE)]
    wedge.kind = KIND_SCANNER
    wedge.label_uk = "Сканер столу"
    await db.flush()

    # A re-enumeration: gone for one poll, back on the next -- nothing said.
    assert await poll(db, agent, [GODEX]) == []
    assert await poll(db, agent, [GODEX, WEDGE]) == []
    assert wedge.present and wedge.absent_since is None

    assert await poll(db, agent, [GODEX]) == []
    wedge.absent_since = datetime.now(UTC) - timedelta(
        seconds=device_inventory.DEVICE_LOST_CONFIRM_SECONDS + 1
    )
    await db.flush()
    notices = await poll(db, agent, [GODEX])

    assert [n.code for n in notices] == ["scanner_lost"]
    assert notices[0].audience == Permission.MANAGE_PRODUCTION
    assert "Сканер столу" in notices[0].text
    assert "Збирання 1" in notices[0].text
    # Once per disappearance.
    assert await poll(db, agent, [GODEX]) == []


@pytest.mark.asyncio
async def test_an_attached_printer_that_vanished_is_named_by_its_card(db):
    agent = await a_pc(db)
    card = await a_card(db, agent, serial="254607F6", label="Принтер столу «Збирання 1»")
    await poll(db, agent, [GODEX])
    row = (await rows_of(db, agent))[device_key(GODEX)]
    assert row.printer_id == card.id

    await poll(db, agent, [])
    row.absent_since = datetime.now(UTC) - timedelta(minutes=1)
    await db.flush()
    notices = await poll(db, agent, [])

    assert [n.code for n in notices] == ["printer_lost"]
    assert "Принтер столу «Збирання 1»" in notices[0].text


@pytest.mark.asyncio
async def test_a_known_godex_re_plugged_is_not_news_and_an_unattached_one_is(db):
    agent = await a_pc(db)
    await a_card(db, agent, serial="254607F6")
    other = {**GODEX, "serial": "999999AA", "bus_path": "1-1.6"}

    first = await poll(db, agent, [GODEX, other])
    assert [n.text for n in first if "999999AA" in n.text]
    assert not [n for n in first if "254607F6" in n.text]

    await poll(db, agent, [])
    back = await poll(db, agent, [GODEX, other])
    assert [n.code for n in back] == ["printer_appeared"]
    assert "999999AA" in back[0].text


@pytest.mark.asyncio
async def test_a_model_marked_as_a_scanner_once_is_born_a_scanner_on_any_pc(db):
    first_pc = await a_pc(db)
    await poll(db, first_pc, [WEDGE])
    row = (await rows_of(db, first_pc))[device_key(WEDGE)]
    row.kind = KIND_SCANNER
    await db.flush()

    second_pc = await a_pc(db)
    await poll(db, second_pc, [{**WEDGE, "bus_path": "3-2"}, MOUSE])

    kinds = {r.vendor_id: r.kind for r in (await rows_of(db, second_pc)).values()}
    assert kinds == {"0c2e": KIND_SCANNER, "046d": KIND_OTHER}


@pytest.mark.asyncio
async def test_a_card_of_another_pc_is_never_taken_by_serial(db):
    agent = await a_pc(db)
    elsewhere = await a_pc(db)
    await a_card(db, elsewhere, serial="254607F6")

    notices = await poll(db, agent, [GODEX])

    assert (await rows_of(db, agent))[device_key(GODEX)].printer_id is None
    assert [n.code for n in notices] == ["printer_appeared"]


@pytest.mark.asyncio
async def test_the_message_reaches_whoever_holds_the_right_and_nobody_else(
    db, make_worker, monkeypatch
):
    import services.telegram_service as tg

    sent: list[tuple[set, str]] = []

    async def capture(chat_ids, text, document=None):
        sent.append((set(chat_ids), text))

    monkeypatch.setattr(tg, "notify_chats", capture)
    await make_worker(role="super_admin", tg_chat_id="3300001")
    await make_worker(role="worker", tg_chat_id="3300002")
    agent = await a_pc(db)

    notices = await poll(db, agent, [GODEX])
    await device_inventory.deliver(db, notices)
    await device_inventory.wait_for_deliveries()

    assert len(sent) == 1
    chats, text = sent[0]
    assert "3300001" in chats
    assert "3300002" not in chats
    assert "Новий принтер" in text


def test_the_four_device_kinds_reach_whoever_acts_on_them_and_can_be_muted():
    from core.notification_kinds import IMPORTANT, NOTIFICATION_KINDS, ROUTINE

    by_code = {entry.code: entry for entry in NOTIFICATION_KINDS}
    expected = {
        "printer_appeared": (ROUTINE, Permission.MANAGE_PRINTERS),
        "printer_lost": (IMPORTANT, Permission.MANAGE_PRINTERS),
        "scanner_lost": (IMPORTANT, Permission.MANAGE_PRODUCTION),
        "station_offline": (IMPORTANT, Permission.MANAGE_PRODUCTION),
    }
    for code, (importance, audience) in expected.items():
        entry = by_code[code]
        assert (entry.importance, entry.offered_to, entry.mutable) == (importance, audience, True)
