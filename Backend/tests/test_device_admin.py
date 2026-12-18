"""«Пристрої» and «Прикріпити»: the page, its renames, and the one tap of «П-11»
(«С-2», 27.09.2026).

The attach is the reason the batch exists: a Godex plugged into a table's PC
is reported with its serial, and one press makes it that table's printer --
nobody types a serial, nobody writes a udev rule. The page is the owner's
«только у элиты»: rank 5 and up since 07.10.2026 («Х-1» — «Керівник зміни»
holds the director's rights), the director and the programmer before.
"""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from core.devices import KIND_DISPLAY, KIND_HID, KIND_OTHER, KIND_PRINTER, KIND_SCANNER
from core.errors import ConflictError, NotFoundError, ValidationError
from core.role_registry import refresh_roles
from database.models import (
    AdminActionLog,
    PrintAgent,
    Printer,
    Role,
    RolePermission,
    StationDevice,
    Workplace,
)
from services import device_admin
from services import print_agent_service as agents
from services.printer_service import TRANSPORT_AGENT

DEVICES = "/api/v1/admin/devices"


@pytest.fixture(autouse=True)
async def a_fresh_budget():
    """The write routes share one bucket per address, and Redis is not rolled back."""
    from core.redis_client import redis_client

    for pattern in ("rl:printer_admin*", "rl:devices_read*"):
        async for key in redis_client.scan_iter(pattern):
            await redis_client.delete(key)
    yield


async def a_pc(db, *, hostname: str = "station-1", version: str = "1.1") -> PrintAgent:
    agent = PrintAgent(
        label_uk="",
        hostname=hostname,
        registered_at=datetime.now(UTC),
        registered_by_name="Тест Директор",
        key_hash=agents._hash_key(agents.new_key()),
        enrolled_at=datetime.now(UTC),
        last_seen_at=datetime.now(UTC),
        agent_version=version,
        last_report={"present": True, "device": "", "uptime_seconds": 7200, "kiosk_units": []},
    )
    db.add(agent)
    await db.flush()
    return agent


async def a_device(
    db,
    agent: PrintAgent,
    *,
    kind: str = KIND_PRINTER,
    serial: str | None = "254607F6",
    present: bool = True,
    absent_for: timedelta = timedelta(0),
    bus_path: str = "1-1.3",
) -> StationDevice:
    now = datetime.now(UTC)
    row = StationDevice(
        agent_id=agent.id,
        kind=kind,
        device_key=f"usb:{uuid.uuid4().hex[:12]}",
        bus_path=bus_path,
        vendor_id="195f" if kind == KIND_PRINTER else "0c2e",
        product_id="0001",
        manufacturer="GODEX" if kind == KIND_PRINTER else "Honeywell",
        product="G500" if kind == KIND_PRINTER else "Voyager",
        serial=serial,
        label_uk="",
        present=present,
        first_seen_at=now - timedelta(days=1),
        last_seen_at=now - absent_for,
        absent_since=None if present else now - absent_for,
    )
    db.add(row)
    await db.flush()
    return row


async def a_table(
    db, *, code: str | None = None, kind: str = "assembly", label: str = "Збирання 1"
):
    table = Workplace(code=code or f"d{uuid.uuid4().hex[:6]}", station_kind=kind, label_uk=label)
    db.add(table)
    await db.flush()
    return table


def a_card(agent_id: int | None, *, code: str, serial: str = "") -> Printer:
    return Printer(
        code=code,
        label_uk="Принтер столу «Збирання 1»",
        usb_serial=serial,
        device_fallback="MOCK",
        width_mm=58,
        height_mm=40,
        gap_mm=3,
        darkness=12,
        speed=4,
        transport=TRANSPORT_AGENT,
        agent_id=agent_id,
    )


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
# «Прикріпити»
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_reported_godex_becomes_the_tables_printer_in_one_press(db, make_worker):
    boss = await make_worker(role="super_admin", tg_chat_id="3400001")
    agent = await a_pc(db)
    godex = await a_device(db, agent)
    table = await a_table(db)

    made = await device_admin.attach_printer_device(db, godex.id, table.id, "30x20", boss)

    card = (
        await db.execute(select(Printer).where(Printer.code == made["printer_code"]))
    ).scalar_one()
    assert card.code.startswith("st_") and card.code[3:].isdigit()
    assert card.usb_serial == "254607F6"
    assert card.agent_id == agent.id
    assert card.transport == TRANSPORT_AGENT
    assert (card.width_mm, card.height_mm) == (30, 20)
    assert card.label_uk == "Принтер столу «Збирання 1»"
    assert table.printer_id == card.id
    assert godex.printer_id == card.id
    assert made["adopted"] is False
    [line] = await journal(db)
    assert "серійний 254607F6" in line
    assert "station-1" in line


@pytest.mark.asyncio
async def test_the_code_is_the_smallest_free_number(db, make_worker):
    boss = await make_worker(role="super_admin", tg_chat_id="3400002")
    agent = await a_pc(db)
    db.add(a_card(agent.id, code="st_1"))
    db.add(a_card(agent.id, code="st_3"))
    db.add(a_card(agent.id, code="st_1_2"))
    await db.flush()
    godex = await a_device(db, agent, serial="AAA111")
    table = await a_table(db)

    made = await device_admin.attach_printer_device(db, godex.id, table.id, "30x20", boss)

    assert made["printer_code"] == "st_2"


@pytest.mark.asyncio
async def test_the_tables_mock_card_on_the_same_pc_is_taken_over(db, make_worker):
    """The plant's `st_1_2` of 26.09.2026: a card made before any Godex."""
    boss = await make_worker(role="super_admin", tg_chat_id="3400003")
    agent = await a_pc(db)
    card = a_card(agent.id, code="st_1_2")
    db.add(card)
    await db.flush()
    table = await a_table(db)
    table.printer_id = card.id
    godex = await a_device(db, agent)

    made = await device_admin.attach_printer_device(db, godex.id, table.id, "30x20", boss)

    assert made == {
        "printer_code": "st_1_2",
        "printer_label": card.label_uk,
        "adopted": True,
        "workplace": {"code": table.code, "label_uk": "Збирання 1"},
    }
    assert card.usb_serial == "254607F6"
    assert (card.width_mm, card.height_mm, card.gap_mm) == (30, 20, 2)
    assert godex.printer_id == card.id
    assert table.printer_id == card.id
    assert "до наявної картки" in (await journal(db))[0]


@pytest.mark.asyncio
async def test_a_card_cut_loose_from_its_pc_is_taken_over_too(db, make_worker):
    boss = await make_worker(role="super_admin", tg_chat_id="3400004")
    agent = await a_pc(db)
    card = a_card(None, code="st_loose")
    db.add(card)
    await db.flush()
    table = await a_table(db)
    table.printer_id = card.id
    godex = await a_device(db, agent)

    await device_admin.attach_printer_device(db, godex.id, table.id, "58x40", boss)

    assert card.agent_id == agent.id
    assert (card.width_mm, card.height_mm, card.gap_mm) == (58, 40, 3)


@pytest.mark.asyncio
async def test_a_table_whose_printer_is_real_is_refused(db, make_worker):
    boss = await make_worker(role="super_admin", tg_chat_id="3400005")
    agent = await a_pc(db)
    card = a_card(agent.id, code="st_held", serial="OLD")
    db.add(card)
    await db.flush()
    held = await a_device(db, agent, serial="OLD", bus_path="1-1.2")
    held.printer_id = card.id
    table = await a_table(db)
    table.printer_id = card.id
    newcomer = await a_device(db, agent, serial="NEW")
    await db.flush()

    with pytest.raises(ConflictError) as refused:
        await device_admin.attach_printer_device(db, newcomer.id, table.id, "30x20", boss)

    assert str(refused.value) == (
        "У столу «Збирання 1» уже є принтер «Принтер столу «Збирання 1»». Спершу відʼєднайте його."
    )
    assert newcomer.printer_id is None


@pytest.mark.asyncio
async def test_a_card_of_another_pc_is_not_taken_over(db, make_worker):
    boss = await make_worker(role="super_admin", tg_chat_id="3400006")
    agent = await a_pc(db)
    other = await a_pc(db, hostname="station-2")
    card = a_card(other.id, code="st_other")
    db.add(card)
    await db.flush()
    table = await a_table(db)
    table.printer_id = card.id
    godex = await a_device(db, agent)

    with pytest.raises(ConflictError):
        await device_admin.attach_printer_device(db, godex.id, table.id, "30x20", boss)


@pytest.mark.asyncio
async def test_the_refusals_name_their_repair(db, make_worker):
    boss = await make_worker(role="super_admin", tg_chat_id="3400007")
    agent = await a_pc(db)
    godex = await a_device(db, agent)
    wedge = await a_device(db, agent, kind=KIND_HID, serial=None, bus_path="1-1.4")
    welding = await a_table(db, kind="welding", label="Зварка 2")
    table = await a_table(db)

    with pytest.raises(ValidationError) as roll:
        await device_admin.attach_printer_device(db, godex.id, table.id, "40x30", boss)
    assert "30x20, 58x40 або 65x20" in str(roll.value)

    with pytest.raises(ConflictError) as not_printer:
        await device_admin.attach_printer_device(db, wedge.id, table.id, "30x20", boss)
    assert str(not_printer.value) == (
        "Прикріпити до столу можна лише принтер, а це клавіатура або сканер."
    )

    with pytest.raises(ConflictError) as not_assembly:
        await device_admin.attach_printer_device(db, godex.id, welding.id, "30x20", boss)
    assert "лише столу складання" in str(not_assembly.value)

    with pytest.raises(NotFoundError):
        await device_admin.attach_printer_device(db, 999999, table.id, "30x20", boss)

    agent.revoked_at = datetime.now(UTC)
    agent.revoked_by_name = boss.full_name
    with pytest.raises(ConflictError) as revoked:
        await device_admin.attach_printer_device(db, godex.id, table.id, "30x20", boss)
    assert "відкликано" in str(revoked.value)


@pytest.mark.asyncio
async def test_an_attached_printer_is_not_attached_twice(db, make_worker):
    boss = await make_worker(role="super_admin", tg_chat_id="3400008")
    agent = await a_pc(db)
    godex = await a_device(db, agent)
    await device_admin.attach_printer_device(db, godex.id, (await a_table(db)).id, "30x20", boss)

    with pytest.raises(ConflictError) as again:
        await device_admin.attach_printer_device(
            db, godex.id, (await a_table(db)).id, "30x20", boss
        )

    assert str(again.value).startswith("Цей принтер уже прикріплено до картки")


# --------------------------------------------------------------------------
# Names, kinds, forgetting
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_pc_is_renamed_on_the_site_and_the_hostname_is_left_alone(db, make_worker):
    boss = await make_worker(role="super_admin", tg_chat_id="3400010")
    agent = await a_pc(db)

    answer = await device_admin.rename_agent(db, agent.id, "  Збирання,   лівий ПК ", boss)
    assert answer["name"] == "Збирання, лівий ПК"
    assert agent.hostname == "station-1"

    back = await device_admin.rename_agent(db, agent.id, "", boss)
    assert back["name"] == "station-1"
    assert await journal(db) == [
        "Перейменував ПК «station-1» на «Збирання, лівий ПК»",
        "Прибрав назву ПК «Збирання, лівий ПК» - показується ім'я комп'ютера",
    ]


@pytest.mark.asyncio
async def test_a_keyboard_becomes_a_scanner_and_back_and_a_printer_stays_one(db, make_worker):
    boss = await make_worker(role="super_admin", tg_chat_id="3400011")
    agent = await a_pc(db)
    wedge = await a_device(db, agent, kind=KIND_HID, serial=None, bus_path="1-1.4")
    mouse = await a_device(db, agent, kind=KIND_OTHER, serial=None, bus_path="1-1.5")
    godex = await a_device(db, agent)

    await device_admin.update_device(db, wedge.id, "Сканер столу", KIND_SCANNER, boss)
    assert (wedge.kind, wedge.label_uk) == (KIND_SCANNER, "Сканер столу")
    await device_admin.update_device(db, wedge.id, None, KIND_HID, boss)
    assert wedge.kind == KIND_HID
    await device_admin.update_device(db, mouse.id, None, KIND_SCANNER, boss)
    assert mouse.kind == KIND_SCANNER

    with pytest.raises(ValidationError):
        await device_admin.update_device(db, godex.id, None, KIND_SCANNER, boss)
    with pytest.raises(ValidationError):
        await device_admin.update_device(db, wedge.id, None, KIND_DISPLAY, boss)
    assert godex.kind == KIND_PRINTER
    lines = await journal(db)
    assert len(lines) == 3
    assert "позначив «Honeywell Voyager» як сканер (було: клавіатура або сканер)" in lines[0]


@pytest.mark.asyncio
async def test_only_an_absent_unattached_device_is_forgotten(db, make_worker):
    boss = await make_worker(role="super_admin", tg_chat_id="3400012")
    agent = await a_pc(db)
    here = await a_device(db, agent, kind=KIND_HID, serial=None, bus_path="1-1.4")
    gone = await a_device(
        db,
        agent,
        kind=KIND_HID,
        serial=None,
        bus_path="1-1.7",
        present=False,
        absent_for=timedelta(hours=2),
    )
    attached = await a_device(db, agent, present=False, absent_for=timedelta(hours=1))
    card = a_card(agent.id, code="st_forget", serial="254607F6")
    db.add(card)
    await db.flush()
    attached.printer_id = card.id
    await db.flush()

    with pytest.raises(ConflictError) as present:
        await device_admin.forget_device(db, here.id, boss)
    assert "зараз підключено" in str(present.value)
    with pytest.raises(ConflictError) as held:
        await device_admin.forget_device(db, attached.id, boss)
    assert "спершу видаліть картку" in str(held.value)

    await device_admin.forget_device(db, gone.id, boss)
    assert await db.get(StationDevice, gone.id) is None


@pytest.mark.asyncio
async def test_a_live_pc_or_one_with_a_card_is_not_forgotten(db, make_worker):
    boss = await make_worker(role="super_admin", tg_chat_id="3400013")
    live = await a_pc(db)
    with pytest.raises(ConflictError) as refused:
        await device_admin.forget_agent(db, live.id, boss)
    assert "спершу відкличте" in str(refused.value)

    live.revoked_at = datetime.now(UTC)
    live.revoked_by_name = boss.full_name
    db.add(a_card(live.id, code="st_keep"))
    await db.flush()
    with pytest.raises(ConflictError) as carded:
        await device_admin.forget_agent(db, live.id, boss)
    assert "«Принтер столу «Збирання 1»»" in str(carded.value)


@pytest.mark.asyncio
async def test_a_revoked_pc_goes_with_its_devices_and_leaves_its_journal(db, make_worker):
    boss = await make_worker(role="super_admin", tg_chat_id="3400014")
    agent = await a_pc(db)
    agent.revoked_at = datetime.now(UTC)
    agent.revoked_by_name = boss.full_name
    row = await a_device(db, agent, kind=KIND_HID, serial=None)
    pending = PrintAgent(label_uk="", registered_at=datetime.now(UTC), registered_by_name="x")
    db.add(pending)
    await db.flush()
    agent_id, row_id = agent.id, row.id

    await device_admin.forget_agent(db, agent_id, boss)
    await device_admin.forget_agent(db, pending.id, boss)

    db.expunge_all()
    assert await db.get(PrintAgent, agent_id) is None
    assert await db.get(StationDevice, row_id) is None
    assert await journal(db) == ["Забув ПК «station-1»", f"Забув ПК «ПК №{pending.id}»"]


@pytest.mark.asyncio
async def test_the_night_forgets_a_month_old_absence_and_nothing_else(db):
    agent = await a_pc(db)
    old = await a_device(
        db, agent, kind=KIND_HID, serial=None, present=False, absent_for=timedelta(days=31)
    )
    recent = await a_device(
        db,
        agent,
        kind=KIND_HID,
        serial=None,
        bus_path="1-1.8",
        present=False,
        absent_for=timedelta(days=29),
    )
    attached = await a_device(db, agent, present=False, absent_for=timedelta(days=40))
    card = a_card(agent.id, code="st_night", serial="254607F6")
    db.add(card)
    await db.flush()
    attached.printer_id = card.id
    await db.flush()
    old_id, recent_id, attached_id = old.id, recent.id, attached.id

    assert await device_admin.forget_absent_devices(db) == 1

    db.expunge_all()
    assert await db.get(StationDevice, old_id) is None
    assert await db.get(StationDevice, recent_id) is not None
    assert await db.get(StationDevice, attached_id) is not None


# --------------------------------------------------------------------------
# The page and its doors
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_page_lists_each_pc_with_what_hangs_on_it(db, make_worker, client, auth_cookie):
    boss = await make_worker(role="super_admin", tg_chat_id="3400020")
    agent = await a_pc(db)
    agent.last_report = {
        "present": True,
        "device": "",
        "uptime_seconds": 7200,
        "kiosk_units": ["dp_1"],
    }
    table = await a_table(db, code="dp_1")
    card = a_card(agent.id, code="st_page", serial="254607F6")
    db.add(card)
    await db.flush()
    table.printer_id = card.id
    godex = await a_device(db, agent)
    godex.printer_id = card.id
    await a_device(
        db,
        agent,
        kind=KIND_HID,
        serial=None,
        bus_path="1-1.9",
        present=False,
        absent_for=timedelta(minutes=3),
    )
    await a_device(db, agent, kind=KIND_HID, serial=None, bus_path="1-1.4")
    await db.flush()

    answer = await client.get(DEVICES, headers=auth_cookie(boss))

    assert answer.status_code == 200
    data = answer.json()["data"]
    assert "printers" in data["server"] and "attached_unbound" in data["server"]
    [pc] = [p for p in data["pcs"] if p["agent_id"] == agent.id]
    assert pc["name"] == "station-1"
    assert pc["state"] == "online"
    assert pc["reports_devices"] is True
    assert pc["uptime_seconds"] == 7200
    assert pc["kiosk_units"] == [
        {
            "code": "dp_1",
            "label_uk": "Збирання 1",
            # «СК-2»: the table's refusals today ride the unit it shows.
            "refusals": {"available": True, "total": 0, "by_reason": {}},
        }
    ]
    assert pc["screens_open"] == 0
    assert pc["printers"] == [
        {
            "code": "st_page",
            "label_uk": "Принтер столу «Збирання 1»",
            "is_active": True,
            "state": "serial",
            "device": "",
            "serial": "254607F6",
            "workplaces": [{"code": "dp_1", "label_uk": "Збирання 1"}],
        }
    ]
    # Present first, the printer at the head; the absent last.
    assert [(d["kind"], d["present"]) for d in pc["devices"]] == [
        (KIND_PRINTER, True),
        (KIND_HID, True),
        (KIND_HID, False),
    ]
    assert pc["devices"][0]["printer"]["code"] == "st_page"


@pytest.mark.asyncio
async def test_the_printers_card_shows_each_pc_its_printers_and_the_new_godex_only(
    db, make_worker, client, auth_cookie
):
    """«Принтери столів» («С-3»): a holder of MANAGE_PRINTERS without
    «Пристрої» attaches a new printer from here, and is shown nothing else of
    the PC -- no keyboard, no monitor, no absent device."""
    lead = await make_worker(role="shift_lead", tg_chat_id="3400025")
    agent = await a_pc(db, hostname="station-7")
    card = a_card(agent.id, code="st_band", serial="OLD00001")
    db.add(card)
    await db.flush()
    attached = await a_device(db, agent, serial="OLD00001")
    attached.printer_id = card.id
    fresh = await a_device(db, agent, serial="NEW00001", bus_path="1-1.5")
    await a_device(db, agent, serial="GONE0001", bus_path="1-1.6", present=False)
    await a_device(db, agent, kind=KIND_HID, serial=None, bus_path="1-1.4")
    await db.flush()

    answer = await client.get("/api/v1/admin/printers/agents", headers=auth_cookie(lead))

    assert answer.status_code == 200
    [pc] = [p for p in answer.json()["data"]["pcs"] if p["agent_id"] == agent.id]
    assert "devices" not in pc
    assert [p["code"] for p in pc["printers"]] == ["st_band"]
    assert [d["id"] for d in pc["new_printers"]] == [fresh.id]
    assert pc["new_printers"][0]["serial"] == "NEW00001"


@pytest.mark.asyncio
async def test_the_old_one_press_station_printer_is_gone(db, make_worker, client, auth_cookie):
    boss = await make_worker(role="super_admin", tg_chat_id="3400026")
    table = await a_table(db)

    answer = await client.post(
        "/api/v1/admin/printers/agents",
        json={"workplace_id": table.id, "roll": "30x20"},
        headers=auth_cookie(boss),
    )

    assert answer.status_code == 405
    assert table.printer_id is None


@pytest.mark.asyncio
async def test_the_page_opens_at_rank_five_and_not_below(db, make_worker, client, auth_cookie):
    """The director's and the programmer's until 07.10.2026; «Керівник зміни»
    holds every right the director holds since then («Х-1»)."""
    foreman = await make_worker(role="sub_admin", tg_chat_id="3400020")
    lead = await make_worker(role="shift_lead", tg_chat_id="3400021")
    programmer = await make_worker(role="programmer", tg_chat_id="3400022")

    assert (await client.get(DEVICES, headers=auth_cookie(foreman))).status_code == 403
    assert (await client.get(DEVICES, headers=auth_cookie(lead))).status_code == 200
    assert (await client.get(DEVICES, headers=auth_cookie(programmer))).status_code == 200


async def _printer_keeper(db, make_worker, tg_chat_id: str):
    """A rank-4 bundle with the printer right and not the devices right — the
    group leader's shape, built here so the test does not lean on the seed."""
    db.add(
        Role(
            code="printer_keeper",
            label_uk="Принтерник",
            rank=4,
            display_order=91,
            is_builtin=False,
            is_management=True,
            long_session=True,
        )
    )
    db.add(RolePermission(role_code="printer_keeper", permission_code="manage_printers"))
    await db.flush()
    await refresh_roles(db)
    return await make_worker(role="printer_keeper", tg_chat_id=tg_chat_id)


@pytest.mark.asyncio
async def test_adding_a_pc_and_attaching_stay_with_the_printer_right(
    db, make_worker, client, auth_cookie
):
    keeper = await _printer_keeper(db, make_worker, "3400023")
    headers = auth_cookie(keeper)

    added = await client.post(f"{DEVICES}/agents", json={"label_uk": "Збирання 3"}, headers=headers)
    assert added.status_code == 200
    made = added.json()["data"]
    assert made["expires_in_minutes"] == 15
    assert len(made["enrollment_code"]) == 9
    agent = await db.get(PrintAgent, made["agent_id"])
    assert agent is not None and agent.label_uk == "Збирання 3" and agent.key_hash is None

    online = await a_pc(db, hostname="station-9")
    godex = await a_device(db, online, serial="LEAD0001")
    table = await a_table(db)
    attached = await client.post(
        f"{DEVICES}/{godex.id}/attach",
        json={"workplace_id": table.id, "roll": "30x20"},
        headers=headers,
    )
    assert attached.status_code == 200

    renamed = await client.put(
        f"{DEVICES}/agents/{online.id}", json={"label_uk": "x"}, headers=headers
    )
    assert renamed.status_code == 403


@pytest.mark.asyncio
async def test_a_kind_the_route_does_not_know_is_refused_before_the_service(
    db, make_worker, client, auth_cookie
):
    boss = await make_worker(role="super_admin", tg_chat_id="3400024")
    agent = await a_pc(db)
    godex = await a_device(db, agent)

    answer = await client.put(
        f"{DEVICES}/{godex.id}", json={"kind": "printer"}, headers=auth_cookie(boss)
    )

    assert answer.status_code == 422
    assert godex.kind == KIND_PRINTER


@pytest.mark.asyncio
async def test_a_pc_that_stopped_polling_reads_offline(db):
    agent = await a_pc(db)
    assert device_admin.pc_state(agent) == device_admin.PC_ONLINE
    agent.last_seen_at = datetime.now(UTC) - timedelta(seconds=agents.OFFLINE_AFTER_SECONDS + 1)
    assert device_admin.pc_state(agent) == device_admin.PC_OFFLINE
    agent.revoked_at = datetime.now(UTC)
    assert device_admin.pc_state(agent) == device_admin.PC_REVOKED
    fresh = PrintAgent(label_uk="", registered_at=datetime.now(UTC), registered_by_name="x")
    assert device_admin.pc_state(fresh) == device_admin.PC_PENDING
