"""«Принтери та формати» — the screen that moves a label to another machine.

The point of the table is that a roll change or a third printer stops being a
deploy. The point of these tests is that the same screen cannot quietly send
battery labels to the roll of worker stickers, which is what every guard here
is really about.
"""

import pytest
from sqlalchemy import select

from core.errors import ConflictError, NotFoundError, ValidationError
from core.permissions import Permission
from core.printer_registry import printer_for_kind
from core.role_registry import refresh_roles
from database.models import Role, RolePermission
from services import printer_admin_service, printer_service


class PrinterDraft:
    """What create_printer reads. A stand-in for the Pydantic request model."""

    def __init__(self, **kwargs):
        self.values = {
            "code": "spare",
            "label_uk": "Запасний",
            "usb_serial": "AAAA1111",
            "device_fallback": "MOCK",
            "width_mm": 58,
            "height_mm": 40,
            "gap_mm": 3,
            "darkness": 12,
            "speed": 4,
            "is_active": True,
            "graphic_invert": False,
            "print_mode": "text",
        }
        self.values.update(kwargs)
        for key, value in self.values.items():
            setattr(self, key, value)

    def model_dump(self):
        return dict(self.values)


class PrinterPatch:
    """A partial edit: only what was passed is sent."""

    FIELDS = (
        "label_uk",
        "usb_serial",
        "device_fallback",
        "width_mm",
        "height_mm",
        "gap_mm",
        "darkness",
        "speed",
        "is_active",
        "graphic_invert",
        "print_mode",
    )

    def __init__(self, **kwargs):
        self.values = {field: kwargs.get(field) for field in self.FIELDS}
        for key, value in self.values.items():
            setattr(self, key, value)

    def model_dump(self):
        return dict(self.values)


@pytest.mark.asyncio
async def test_the_panel_shows_every_machine_and_what_prints_on_it(db):
    data = await printer_admin_service.list_printers(db)

    codes = {p["code"] for p in data["printers"]}
    assert {"people", "batteries", "spec"} <= codes

    spec = next(p for p in data["printers"] if p["code"] == "spec")
    assert spec["width_mm"] == 58 and spec["height_mm"] == 40, "the roll the owner measured"
    assert spec["is_builtin"] is True

    # Named rather than counted, and named on the machine it is actually on:
    # the box label moved to the long roll on 22.08.2026, and this list is
    # where a director looks to find out which machine to load.
    batteries = next(p for p in data["printers"] if p["code"] == "batteries")
    assert "Коробка" in batteries["label_kinds"]
    assert "Батарея (мала)" in batteries["label_kinds"]
    assert "Коробка" not in spec["label_kinds"]


@pytest.mark.asyncio
async def test_a_roll_change_is_an_edit_rather_than_a_deploy(db, make_worker):
    director = await make_worker(role="super_admin")

    await printer_admin_service.update_printer(
        db, "spec", PrinterPatch(width_mm=100, height_mm=60), director
    )

    # The registry, not the row: this is what the next print job will read.
    printer = printer_for_kind("battery_spec")
    assert (printer.width_mm, printer.height_mm) == (100, 60)


@pytest.mark.asyncio
async def test_the_change_says_what_it_was_before(db, make_worker):
    # A roll that suddenly prints 30 mm wide is a question of who changed what,
    # and the answer has to survive the person not remembering.
    from sqlalchemy import select

    from database.models import AdminActionLog

    director = await make_worker(role="super_admin", full_name="Директор Тест")
    await printer_admin_service.update_printer(db, "spec", PrinterPatch(darkness=15), director)

    logged = (
        await db.execute(select(AdminActionLog).order_by(AdminActionLog.id.desc()).limit(1))
    ).scalar_one()
    assert logged.admin_name == "Директор Тест"
    assert "darkness: 12 -> 15" in logged.description


@pytest.mark.asyncio
async def test_the_drawn_sticker_is_one_switch_on_the_card(db, make_worker):
    # «НЛ-1a»: «Вид наклейок». Every machine starts on the resident fonts; the
    # switch is an edit, journalled like the roll, and the next job reads it.
    from database.models import AdminActionLog

    director = await make_worker(role="super_admin")
    listed = await printer_admin_service.list_printers(db)
    assert {p["print_mode"] for p in listed["printers"]} == {"text"}

    await printer_admin_service.update_printer(
        db, "spec", PrinterPatch(print_mode="picture"), director
    )

    assert printer_for_kind("battery_spec").print_mode == "picture"
    logged = (
        await db.execute(select(AdminActionLog).order_by(AdminActionLog.id.desc()).limit(1))
    ).scalar_one()
    assert "print_mode: text -> picture" in logged.description


@pytest.mark.asyncio
async def test_the_schema_refuses_a_third_kind_of_sticker(db):
    from sqlalchemy import text
    from sqlalchemy.exc import IntegrityError

    from main import CONSTRAINT_MESSAGES

    with pytest.raises(IntegrityError) as refused:
        await db.execute(text("UPDATE printers SET print_mode = 'bitmap' WHERE code = 'spec'"))
    assert "ck_printers_print_mode" in str(refused.value)
    assert "Малюнок (рівні поля)" in CONSTRAINT_MESSAGES["ck_printers_print_mode"]
    await db.rollback()


@pytest.mark.asyncio
async def test_a_label_kind_moves_to_another_machine_without_a_deploy(db, make_worker):
    # «Выбирать принтер, на который это печатать» — the owner, 19.08.2026.
    director = await make_worker(role="super_admin")

    # Back onto the big roll, which is where it lived until 22.08.2026: the
    # point is that a director can move a sticker between machines at all, and
    # the direction that proves it is the one the shipped map does not already
    # agree with.
    await printer_admin_service.assign_label_kind(db, "box", "spec", director)

    assert printer_for_kind("box").code == "spec"
    assert printer_for_kind("battery_small").code == "batteries", "only the one kind moved"


@pytest.mark.asyncio
async def test_a_switched_off_machine_cannot_be_assigned_work(db, make_worker):
    director = await make_worker(role="super_admin")
    await printer_admin_service.update_printer(
        db, "batteries", PrinterPatch(is_active=False), director
    )

    with pytest.raises(ValidationError):
        await printer_admin_service.assign_label_kind(db, "box", "batteries", director)


@pytest.mark.asyncio
async def test_a_switched_off_machine_refuses_the_job_instead_of_ignoring_the_switch(
    db, make_worker, monkeypatch
):
    # Without this the «Активний» switch changes nothing at all, which is worse
    # than having no switch: it reads as an assurance nobody is honouring.
    director = await make_worker(role="super_admin")
    # The machine the box label is on since 22.08.2026 — switching off the one
    # it used to be on would leave this test passing for the wrong reason.
    await printer_admin_service.update_printer(
        db, "batteries", PrinterPatch(is_active=False), director
    )

    sent = []
    monkeypatch.setattr(
        printer_service, "_attempt_print", lambda *args, **kwargs: sent.append(args)
    )

    await printer_service._run_one_job({"label_kind": "box", "ezpl": b"^L\r\nE\r\n"})

    assert sent == [], "nothing reached the machine"


@pytest.mark.asyncio
async def test_a_new_roll_size_can_be_added(db, make_worker):
    # «Размеры наклеек должны быть добавляемыми» — a new card, not a migration.
    director = await make_worker(role="super_admin")

    created = await printer_admin_service.create_printer(
        db, PrinterDraft(code="wide", label_uk="Широкий", width_mm=100), director
    )

    assert created["code"] == "wide"
    assert created["is_builtin"] is False, "nothing in the image falls back to it"
    listed = await printer_admin_service.list_printers(db)
    assert "wide" in {p["code"] for p in listed["printers"]}


@pytest.mark.asyncio
async def test_two_machines_cannot_share_a_code(db, make_worker):
    director = await make_worker(role="super_admin")

    with pytest.raises(ConflictError):
        await printer_admin_service.create_printer(db, PrinterDraft(code="people"), director)


@pytest.mark.parametrize("code", ["Людини", "P", "people-2", ""])
def test_a_code_that_is_not_a_key_is_refused(code):
    assert printer_admin_service.CODE_PATTERN.match(code) is None


@pytest.mark.asyncio
async def test_geometry_that_would_ruin_a_roll_is_refused(db, make_worker):
    # ^W300 on a 30 mm roll does not fail — it prints one label across ten.
    director = await make_worker(role="super_admin")

    with pytest.raises(ValidationError):
        await printer_admin_service.update_printer(
            db, "people", PrinterPatch(width_mm=900), director
        )


@pytest.mark.asyncio
async def test_a_machine_something_still_prints_on_cannot_be_deleted(db, make_worker):
    director = await make_worker(role="super_admin")
    await printer_admin_service.create_printer(db, PrinterDraft(code="spare"), director)
    await printer_admin_service.assign_label_kind(db, "box", "spare", director)

    with pytest.raises(ConflictError) as excinfo:
        await printer_admin_service.delete_printer(db, "spare", director)

    assert "Коробка" in str(excinfo.value), "it names what has to move first"


@pytest.mark.asyncio
async def test_a_builtin_machine_can_be_switched_off_but_not_deleted(db, make_worker):
    # Deleting it would not remove it: `printer_for` falls back to the map in
    # the image, so the row would reappear as a card nobody can edit.
    director = await make_worker(role="super_admin")

    with pytest.raises(ConflictError):
        await printer_admin_service.delete_printer(db, "people", director)


@pytest.mark.asyncio
async def test_a_machine_nothing_points_at_is_removed(db, make_worker):
    director = await make_worker(role="super_admin")
    await printer_admin_service.create_printer(db, PrinterDraft(code="spare"), director)

    await printer_admin_service.delete_printer(db, "spare", director)

    listed = await printer_admin_service.list_printers(db)
    assert "spare" not in {p["code"] for p in listed["printers"]}


@pytest.mark.asyncio
async def test_editing_a_machine_that_is_gone_is_a_404(db, make_worker):
    director = await make_worker(role="super_admin")

    with pytest.raises(NotFoundError):
        await printer_admin_service.update_printer(db, "nosuch", PrinterPatch(speed=5), director)


# ---------------------------------------------------------------------------
# «Знайти новий принтер» (batch «Г6»)
#
# The one field on the creation form nobody in the office could answer was the
# USB serial — it lived on the printer's self-test page or in
# scripts/list_printers.py on the server, so «a fourth printer without a
# deploy» still ended with somebody logging into the server after all.
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_discover_names_only_the_serials_no_card_knows(db, monkeypatch, tmp_path):
    # Two machines on the bus: the big-label printer the plant already runs,
    # and a fourth machine fresh out of the box. Only the new one is news —
    # repeating the known three would bury the serial worth copying.
    from tests.test_printer_service import _fake_usb_bus

    dev_root = _fake_usb_bus(monkeypatch, tmp_path, {0: "254607F6", 3: "NEWCOMER01"})

    found = await printer_admin_service.discover_new_printers(db)

    assert found == [{"serial": "NEWCOMER01", "dev_path": str(dev_root / "lp3")}]


@pytest.mark.asyncio
async def test_discover_answers_empty_when_nothing_new_is_attached(db, monkeypatch, tmp_path):
    # A real answer, not a failure: the panel says «нічого нового» instead of
    # inventing a candidate.
    from tests.test_printer_service import _fake_usb_bus

    _fake_usb_bus(monkeypatch, tmp_path, {0: "250207F4"})

    assert await printer_admin_service.discover_new_printers(db) == []


@pytest.mark.asyncio
async def test_the_listing_names_what_is_plugged_in_without_being_asked(db, monkeypatch, tmp_path):
    """Batch «Д5». Discovery answered only when somebody pressed the button,
    and nobody presses a button to learn about a machine they do not know is
    invisible. The listing carries it now, so the ghost card appears beside the
    real ones on its own."""
    from tests.test_printer_service import _fake_usb_bus

    dev_root = _fake_usb_bus(monkeypatch, tmp_path, {0: "254607F6", 3: "NEWCOMER01"})

    listed = await printer_admin_service.list_printers(db)

    assert listed["attached_unbound"] == [
        {"serial": "NEWCOMER01", "dev_path": str(dev_root / "lp3")}
    ]
    # And the machines with cards are still exactly the machines with cards:
    # a ghost is not a printer, and the count in the heading reads `printers`.
    assert "NEWCOMER01" not in {p["usb_serial"] for p in listed["printers"]}


@pytest.mark.asyncio
async def test_the_listing_reports_no_ghosts_when_every_machine_has_a_card(
    db, monkeypatch, tmp_path
):
    from tests.test_printer_service import _fake_usb_bus

    _fake_usb_bus(monkeypatch, tmp_path, {0: "250207F4"})

    assert (await printer_admin_service.list_printers(db))["attached_unbound"] == []


@pytest.mark.asyncio
async def test_discover_is_behind_manage_printers(
    db, client, make_worker, auth_cookie, monkeypatch, tmp_path
):
    # The same right as the rest of «Принтери та формати»: what is plugged
    # into the server's USB bus is the printers' business, not a foreman's.
    from tests.test_printer_service import _fake_usb_bus

    _fake_usb_bus(monkeypatch, tmp_path, {5: "NEWCOMER01"})
    foreman = await make_worker(role="sub_admin", tg_chat_id="3100001")
    boss = await make_worker(role="super_admin", tg_chat_id="3100002")

    refused = await client.get("/api/v1/admin/printers/discover", headers=auth_cookie(foreman))
    assert refused.status_code == 403

    answered = await client.get("/api/v1/admin/printers/discover", headers=auth_cookie(boss))
    assert answered.status_code == 200
    assert [p["serial"] for p in answered.json()["data"]] == ["NEWCOMER01"]


# =============================================================================
# The rolls a station printer is created from («М-14», 19.09.2026)
# =============================================================================


async def _assembly_table(db, code: str = "a1_1"):
    """One assembly table with no printer of its own."""
    from database.models import Workplace

    table = Workplace(code=code, station_kind="assembly", label_uk="Збирання 1")
    db.add(table)
    await db.flush()
    return table


async def _pc_with_godex(db, serial: str):
    """An enrolled PC whose agent 1.1 reported one Godex («С-1»)."""
    from datetime import UTC, datetime

    from database.models import PrintAgent, StationDevice
    from services import print_agent_service as agents

    now = datetime.now(UTC)
    agent = PrintAgent(
        label_uk="",
        hostname="station-t",
        registered_at=now,
        registered_by_name="Тест Директор",
        key_hash=agents._hash_key(agents.new_key()),
        enrolled_at=now,
        last_seen_at=now,
        agent_version="1.1",
    )
    db.add(agent)
    await db.flush()
    godex = StationDevice(
        agent_id=agent.id,
        kind="printer",
        device_key=f"usb:195f:0001:{serial}",
        bus_path="1-1.3",
        vendor_id="195f",
        product_id="0001",
        manufacturer="GODEX",
        product="G500",
        serial=serial,
        label_uk="",
        present=True,
        first_seen_at=now,
        last_seen_at=now,
    )
    db.add(godex)
    await db.flush()
    return agent, godex


async def _attached(db, boss, table_code: str, roll: str):
    """«Прикріпити» («С-3»): the only way a station printer is made now."""
    from database.models import Printer
    from services import device_admin

    table = await _assembly_table(db, table_code)
    agent, godex = await _pc_with_godex(db, f"SN{table_code}")
    made = await device_admin.attach_printer_device(db, godex.id, table.id, roll, boss)
    printer = (
        await db.execute(select(Printer).where(Printer.code == made["printer_code"]))
    ).scalar_one()
    return table, agent, printer


@pytest.mark.asyncio
async def test_the_badge_roll_is_offered_and_carries_its_own_feed(db, make_worker):
    """«М-14»: 30x20 is a station roll, with the numbers that roll is run at.

    The gap and the speed are not the other two rolls' — they are the badge
    Godex's own (`BUILTIN_PRINTERS['people']`), because a narrow roll is fed
    and burnt differently. One shared default would have created every badge
    printer at gap 3 and speed 4, and nobody would have looked at the card.
    """
    boss = await make_worker(role="super_admin", tg_chat_id="3200001")

    table, _, printer = await _attached(db, boss, "a1_1", "30x20")

    assert (printer.width_mm, printer.height_mm) == (30, 20)
    assert (printer.gap_mm, printer.darkness, printer.speed) == (2, 12, 5)
    assert table.printer_id == printer.id


@pytest.mark.asyncio
async def test_each_roll_is_created_with_the_numbers_its_own_machine_runs(db, make_worker):
    from core.printer_registry import BUILTIN_PRINTERS

    by_size = {(p.width_mm, p.height_mm): p for p in BUILTIN_PRINTERS.values()}

    for roll, spec in printer_admin_service.STATION_ROLLS.items():
        machine = by_size[(spec["width_mm"], spec["height_mm"])]
        assert (spec["gap_mm"], spec["darkness"], spec["speed"]) == (
            machine.gap_mm,
            machine.darkness,
            machine.speed,
        ), roll


@pytest.mark.asyncio
async def test_an_unknown_roll_is_refused_by_a_sentence_naming_all_three(db, make_worker):
    from services import device_admin

    boss = await make_worker(role="super_admin", tg_chat_id="3200002")
    table = await _assembly_table(db, "a1_2")
    _, godex = await _pc_with_godex(db, "SNROLL")

    with pytest.raises(ValidationError) as raised:
        await device_admin.attach_printer_device(db, godex.id, table.id, "40x30", boss)

    assert str(raised.value) == "Невідомий рулон. Оберіть 30x20, 58x40 або 65x20."
    for roll in printer_admin_service.STATION_ROLLS:
        assert roll in str(raised.value)
    assert table.printer_id is None


# =============================================================================
# Saving a station printer's card (owner, 19.09.2026)
# =============================================================================


@pytest.mark.asyncio
async def test_the_card_of_a_station_printer_saves_with_the_serial_it_holds(db, make_worker):
    """The roll of a station printer is changed in the panel, and it saves.

    The card sends every field back as it stands, the serial included -- empty
    on a card made before «С», the attached Godex's since «С-3». The edit
    schema once asked for at least one character, so pressing «Зберегти»
    answered `String should match pattern '^[A-Za-z0-9_-]+$'` and the roll
    could not be corrected at all. The serial itself is the PC's to report and
    is never changed from the card.
    """
    from api.routers.admin import PrinterEdit

    boss = await make_worker(role="super_admin", tg_chat_id="3200003")
    _, _, card = await _attached(db, boss, "a1_3", "58x40")
    made = {"printer_code": card.code}

    sent = PrinterEdit(
        label_uk="Принтер столу «Збирання 1»",
        usb_serial=card.usb_serial,
        device_fallback="MOCK",
        width_mm=30,
        height_mm=20,
        gap_mm=2,
        darkness=12,
        speed=5,
    )
    await printer_admin_service.update_printer(db, made["printer_code"], sent, boss)

    from database.models import Printer

    printer = (
        await db.execute(select(Printer).where(Printer.code == made["printer_code"]))
    ).scalar_one()
    assert (printer.width_mm, printer.height_mm, printer.gap_mm) == (30, 20, 2)
    assert (printer.darkness, printer.speed) == (12, 5)
    assert printer.usb_serial == "SNa1_3"


@pytest.mark.asyncio
async def test_a_server_printer_cannot_be_left_without_a_serial(db, make_worker):
    """Empty is the truth for a table's machine and a mistake for the server's."""
    director = await make_worker(role="super_admin", tg_chat_id="3200004")

    with pytest.raises(ValidationError) as raised:
        await printer_admin_service.update_printer(
            db, "spec", PrinterPatch(usb_serial="   "), director
        )

    assert "Серійний номер USB порожній" in str(raised.value)


# =============================================================================
# «Принтери» on a right of its own («Р-16», 24.09.2026)
# =============================================================================


async def _bundle(db, code: str, rights: list[Permission]) -> str:
    """A bundle built in «Системні ролі», live in the registry for this test."""
    db.add(
        Role(
            code=code,
            label_uk="Принтери",
            rank=4,
            display_order=96,
            is_builtin=False,
            is_management=True,
            long_session=True,
            is_post_base=False,
        )
    )
    for right in rights:
        db.add(RolePermission(role_code=code, permission_code=right.value))
    await db.flush()
    await refresh_roles(db)
    return code


@pytest.mark.asyncio
async def test_the_printers_open_on_manage_printers_and_the_tablet_password_does_not(
    db, client, make_worker, auth_cookie
):
    """The group leader's shape: the machines, without the settings. The
    tablet password stayed on MANAGE_SYSTEM -- rotating it relocks every
    station on the floor -- so the same person is refused it."""
    code = await _bundle(
        db, "printers_only", [Permission.ACCESS_CONTROL_PANEL, Permission.MANAGE_PRINTERS]
    )
    keeper = await make_worker(role=code, tg_chat_id="3100011")

    listed = await client.get("/api/v1/admin/printers", headers=auth_cookie(keeper))
    assert listed.status_code == 200
    agents = await client.get("/api/v1/admin/printers/agents", headers=auth_cookie(keeper))
    assert agents.status_code == 200

    password = await client.get("/api/v1/admin/kiosk-password", headers=auth_cookie(keeper))
    assert password.status_code == 403


@pytest.mark.asyncio
async def test_manage_system_alone_no_longer_opens_the_printers(
    db, client, make_worker, auth_cookie
):
    """Every holder of MANAGE_SYSTEM was seeded MANAGE_PRINTERS on the morning
    of the split, so nobody lost the screen -- but a bundle ticked by hand
    afterwards with the old right only reads the printers no more."""
    code = await _bundle(
        db, "settings_only", [Permission.ACCESS_CONTROL_PANEL, Permission.MANAGE_SYSTEM]
    )
    keeper = await make_worker(role=code, tg_chat_id="3100012")

    refused = await client.get("/api/v1/admin/printers", headers=auth_cookie(keeper))
    assert refused.status_code == 403


# =============================================================================
# The PC is the row («С-2», 27.09.2026)
# =============================================================================


async def _card_of_a_pc_nobody_enrolled(db, table_code: str):
    """The pair «Додати принтер столу» made before «С-3»: a card and a PC with
    no key. Built by hand, because that button is gone."""
    from datetime import UTC, datetime

    from database.models import PrintAgent, Printer

    table = await _assembly_table(db, table_code)
    agent = PrintAgent(
        label_uk="", registered_at=datetime.now(UTC), registered_by_name="Тест Директор"
    )
    db.add(agent)
    await db.flush()
    printer = Printer(
        code=f"st_{table_code}",
        label_uk="Принтер столу «Збирання 1»",
        usb_serial="",
        device_fallback="MOCK",
        width_mm=30,
        height_mm=20,
        gap_mm=2,
        darkness=12,
        speed=5,
        transport=printer_service.TRANSPORT_AGENT,
        agent_id=agent.id,
    )
    db.add(printer)
    await db.flush()
    table.printer_id = printer.id
    await db.flush()
    return printer, agent


@pytest.mark.asyncio
async def test_an_attached_printer_points_at_the_pc_that_reported_it(db, make_worker):
    boss = await make_worker(role="super_admin", tg_chat_id="3200005")

    table, agent, printer = await _attached(db, boss, "a1_5", "30x20")

    assert printer.agent_id == agent.id
    assert printer.usb_serial == "SNa1_5"
    assert table.printer_id == printer.id


@pytest.mark.asyncio
async def test_deleting_the_card_of_a_pc_nobody_enrolled_takes_the_pc_with_it(db, make_worker):
    """The row «Додати принтер столу» made beside the card holds no key and
    nothing else, so it goes with the card rather than lingering as a PC that
    never existed."""
    from database.models import PrintAgent

    boss = await make_worker(role="super_admin", tg_chat_id="3200006")
    printer, agent = await _card_of_a_pc_nobody_enrolled(db, "a1_6")
    agent_id = agent.id

    await printer_admin_service.delete_printer(db, printer.code, boss)

    db.expire_all()
    assert await db.get(PrintAgent, agent_id) is None


@pytest.mark.asyncio
async def test_deleting_the_card_of_an_enrolled_pc_leaves_the_pc(db, make_worker):
    """An enrolled PC is a machine on the floor with a key, and a card is only
    one printer on it: deleting the card never revokes the PC."""
    from database.models import PrintAgent

    boss = await make_worker(role="super_admin", tg_chat_id="3200007")
    _, agent, printer = await _attached(db, boss, "a1_7", "30x20")
    assert agent.key_hash is not None
    agent_id = agent.id

    await printer_admin_service.delete_printer(db, printer.code, boss)

    db.expire_all()
    kept = await db.get(PrintAgent, agent_id)
    assert kept is not None
    assert kept.revoked_at is None


@pytest.mark.asyncio
async def test_a_card_set_to_a_roll_laid_out_ahead_says_which_layout_prints(db, make_worker):
    # «П-9b»: the layout was made before any machine held the roll; the card's
    # save names it, because that layout is what comes off its first label.
    from services import label_layout_admin

    director = await make_worker(role="super_admin")
    qr = {"kind": "qr", "field": "qr", "x": 16, "y": 48, "mul": 8}
    await label_layout_admin.save_layout(db, director, "unit_qr", 51, 37, [qr], None, 0)

    created = await printer_admin_service.create_printer(
        db, PrinterDraft(code="ahead", width_mm=51, height_mm=37), director
    )
    assert created["layouts_on_roll"] == [
        {"kind": "unit_qr", "label_uk": "Етикетка виробу", "version": 1}
    ]

    moved = await printer_admin_service.update_printer(
        db, "ahead", PrinterPatch(width_mm=58, height_mm=40), director
    )
    assert moved["layouts_on_roll"] == [], "nothing is saved for 58 x 40 in this test"
