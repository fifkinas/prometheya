"""
Label generation and the MOCK printer path.

The EZPL builders are pure functions feeding physical Godex printers in
cp1251; nothing here needs hardware — PRINTER_DEVICE=MOCK is the default the
whole dev loop runs on. What matters: the byte stream stays cp1251-encodable
(the printer prints garbage otherwise, and nobody sees it until the labels
are on batteries), the numbering honours start_from (invariant: a failed
print may skip numbers but must never duplicate them), and the MOCK port
never reaches /dev.
"""

import errno

import pytest

from core.printer_registry import (
    BUILTIN_LABEL_KINDS,
    BUILTIN_PRINTERS,
    ezpl_setup,
    printer_for_kind,
)
from services.printer_service import (
    generate_battery_ezpl_command,
    generate_ezpl_command,
    get_printer_port_by_serial,
    label_kind_for_job,
    send_to_hardware,
)


def test_worker_labels_carry_role_prefix_and_sequential_counters():
    data, final_text = generate_ezpl_command("007", "welder", amount=3, start_from=5)

    assert final_text == "Св_007"
    text = data.decode("cp1251")
    # Three labels, numbered 5..7 — never restarting at 1.
    for counter in ("5", "6", "7"):
        assert f",0,0,{counter}\r\n" in text
    assert ",0,0,8" not in text


def test_solderer_uses_its_own_prefix():
    _, final_text = generate_ezpl_command("012", "solderer", amount=1)
    assert final_text == "П_012"


def test_battery_labels_say_what_the_card_says():
    data = generate_battery_ezpl_command(
        "PRO-6S3P-21700-EVE50E-01", "1,32", "08.2026", amount=2, unit="кг"
    )
    text = data.decode("cp1251")

    assert "PRO-6S3P-21700-EVE50E-01" in text
    # Equality, not `in`. As a substring this assertion was green against the
    # «Вага: 1,32 кг кг» the plant actually printed for a month — which is
    # exactly how this line watched the defect go past it (04.09.2026).
    assert _label_rows(text)[1] == "AD,40,60,1,1,0,0,Вага: 1,32 кг"
    assert "08.2026" in text


def _label_rows(text: str) -> list[str]:
    """The AD text commands of the first label, in printing order."""
    crlf = chr(13) + chr(10)
    body = text.split("^L" + crlf)[1]
    return [line for line in body.split(crlf) if line.startswith("AD,")]


def test_a_card_with_no_weight_prints_no_weight_line_at_all():
    # It used to print «Вага: --- кг» — a row of dashes where a number belongs.
    # The owner, 21.08.2026: «мы вес полностью убираем».
    # What is left is «только артикул батареи. И дату».
    text = generate_battery_ezpl_command("PRO-9S9P", None, "01.2026", amount=1).decode("cp1251")

    assert "Вага" not in text
    rows = _label_rows(text)
    assert len(rows) == 2, "лишаються тільки назва й дата"
    assert "PRO-9S9P" in rows[0]
    assert "01.2026" in rows[1]


def test_the_two_remaining_rows_are_spread_over_the_label():
    # 65 × 20 mm is about 160 dots tall. Leaving the name and the date at their
    # three-row positions would bunch them into the top half with a hole under.
    text = generate_battery_ezpl_command("PRO-9S9P", "", "01.2026", amount=1).decode("cp1251")

    rows = _label_rows(text)
    assert rows[0].startswith("AD,40,30,")
    assert rows[1].startswith("AD,40,85,")


def test_a_card_with_a_weight_keeps_all_three_rows_where_they_were():
    text = generate_battery_ezpl_command("PRO-6S3P", "1,32", "01.2026", amount=1, unit="кг").decode(
        "cp1251"
    )

    rows = _label_rows(text)
    assert len(rows) == 3
    assert rows[0].startswith("AD,40,20,")
    assert rows[1].startswith("AD,40,60,")
    assert rows[2].startswith("AD,40,100,")
    assert rows[1] == "AD,40,60,1,1,0,0,Вага: 1,32 кг"  # equality, see the test above


def test_the_unit_is_read_off_the_card_not_baked_into_the_template():
    # Until 04.09.2026 « кг» was a literal here, so a card measured in anything
    # else had no way to say so -- and a card that said so by typing «кг» into
    # the number printed it twice.
    text = generate_battery_ezpl_command("PRO-6S3P", "950", "01.2026", amount=1, unit="г").decode(
        "cp1251"
    )

    assert _label_rows(text)[1] == "AD,40,60,1,1,0,0,Вага: 950 г"


def test_a_card_that_predates_the_unit_column_still_prints_kilograms():
    # Rows written before the migration carry no unit. The sticker they used to
    # print said «кг», so that is what a NULL keeps printing -- the fallback
    # exists so nothing on the roll changes, not so new cards may skip it.
    # ck_battery_configs_weight_unit is what refuses a new one.
    text = generate_battery_ezpl_command("PRO-6S3P", "1,32", "01.2026", amount=1).decode("cp1251")

    assert _label_rows(text)[1] == "AD,40,60,1,1,0,0,Вага: 1,32 кг"


def test_a_cyrillic_model_name_reaches_the_roll_instead_of_raising():
    # The name is a card field now, and nothing stops the owner naming one in
    # Ukrainian. The old ascii encode would have thrown here.
    text = generate_battery_ezpl_command("Тягова-48", "2,10", "08.2026", amount=1).decode("cp1251")
    assert "Тягова-48" in text


def test_a_newline_saved_in_a_card_cannot_start_a_new_printer_command():
    # The card editor's schema forbids it; a card saved before that schema
    # existed does not know it. EZPL is a line protocol, so this is the whole
    # difference between one label and a reconfigured printer.
    crlf = chr(13) + chr(10)
    name = "PRO-6S3P" + crlf + "^Q100,3,0"
    text = generate_battery_ezpl_command(name, None, "08.2026", amount=1).decode("cp1251")

    assert "^Q100,3,0" in text, "the text itself is kept, it is only defused"
    commands = [line for line in text.split(crlf) if line.startswith("^Q")]
    assert len(commands) == 1, "the only ^Q on a line of its own is ezpl_setup's"


def test_ezpl_output_is_strict_cp1251():
    # The printer speaks cp1251 and prints mojibake for anything else. decode
    # with errors='strict' IS the assertion.
    data, _ = generate_ezpl_command("001", "welder", amount=2, start_from=1)
    data.decode("cp1251")
    generate_battery_ezpl_command("PRO-3S9P", "1,95", "12.2026", amount=1).decode("cp1251")


def _fake_usb_bus(monkeypatch, tmp_path, slots: dict[int, str]):
    """A stand-in /sys and /dev/usb holding the given lpN → serial pairs.

    Laid out the way the kernel lays it out, which is the entire reason this
    helper is allowed to exist. `usbmisc/lpN/device` is the USB *interface*,
    and an interface carries no serial — that belongs to the device above it.
    So `serial` goes next to `device` here, not inside it, and the scan has to
    walk up one to reach it. The first version of this fixture wrote
    `device/serial`, matching what the code did rather than what the kernel
    does, and the two were wrong together in a way no test could see.
    """
    import services.printer_service as ps

    sys_root = tmp_path / "sys"
    dev_root = tmp_path / "dev"
    dev_root.mkdir()
    for index, serial in slots.items():
        slot = sys_root / f"lp{index}"
        # The interface directory. A real one holds bInterfaceClass, ep_01,
        # driver — and nothing that answers to the name «serial».
        (slot / "device").mkdir(parents=True)
        (slot / "device" / "bInterfaceClass").write_text("07\n")
        (slot / "serial").write_text(serial + "\n")
        (dev_root / f"lp{index}").write_bytes(b"")
    monkeypatch.setattr(ps, "USB_SYS_ROOT", sys_root)
    monkeypatch.setattr(ps, "USB_DEV_ROOT", dev_root)
    return dev_root


def test_a_printer_on_the_bus_is_found_even_when_the_row_says_mock(monkeypatch, tmp_path):
    # The whole of «принтеры не работают» (owner, 21.08.2026). The scan used to
    # be skipped whenever the configured fallback was the word MOCK, and the
    # seeding migration writes MOCK whenever PRINTER_* is absent from the
    # environment — so an attached Godex was emulated and the panel said
    # «Готово» for every job.
    dev_root = _fake_usb_bus(monkeypatch, tmp_path, {0: "OTHER", 1: "250207F4"})

    assert get_printer_port_by_serial("250207F4", "MOCK") == str(dev_root / "lp1")


def test_mock_still_means_emulate_when_nothing_matching_is_attached(monkeypatch, tmp_path):
    _fake_usb_bus(monkeypatch, tmp_path, {0: "SOMEONE-ELSE"})

    assert get_printer_port_by_serial("250207F4", "MOCK") == "MOCK"


def test_the_configured_path_is_the_fallback_when_the_serial_is_absent(monkeypatch, tmp_path):
    _fake_usb_bus(monkeypatch, tmp_path, {})

    assert get_printer_port_by_serial("250207F4", "/dev/godex") == "/dev/godex"


def test_the_serial_is_read_from_the_device_and_not_from_the_interface(monkeypatch, tmp_path):
    # Found by reading /sys on the factory server, 25.08.2026. The scan looked
    # at `usbmisc/lpN/device/serial`, and `device` is the USB interface, which
    # has no serial — so the scan had never matched, on any of the three
    # printers, since the day it was written. Everything printed anyway,
    # through `device_fallback`, which is why nobody noticed that the safety
    # net was not there. It is needed the day a printer is moved to another
    # port and its row and the machine disagree: noticing that is the scan is
    # the whole job.
    dev_root = _fake_usb_bus(monkeypatch, tmp_path, {0: "254607F6"})
    # A serial inside the interface directory is precisely the shape the old
    # code reached for. It must not be the one that answers.
    (tmp_path / "sys" / "lp0" / "device" / "serial").write_text("WRONG-LEVEL\n")

    assert get_printer_port_by_serial("254607F6", "MOCK") == str(dev_root / "lp0")
    assert get_printer_port_by_serial("WRONG-LEVEL", "MOCK") == "MOCK"


def test_send_to_hardware_mock_never_opens_a_device(monkeypatch):
    # In MOCK mode the function must return before any filesystem access;
    # a Path.exists call would mean the emulation is reaching for /dev.
    import services.printer_service as ps

    def explode(*a, **k):
        raise AssertionError("MOCK mode touched the filesystem")

    monkeypatch.setattr(ps.Path, "exists", explode)
    monkeypatch.setattr(ps.time, "sleep", lambda *_: None)

    send_to_hardware("MOCK", b"anything")


def test_missing_device_fails_loudly():
    with pytest.raises(FileNotFoundError):
        send_to_hardware("/dev/usb/lp-does-not-exist", b"data")


# ---------------------------------------------------------------------------
# Printers as data (f5c1e8a3b0d7)
#
# The dangerous half of moving serials and geometry into a table is that a wrong
# value does not fail: it prints battery labels onto the roll of worker
# stickers, and nobody finds out until somebody collects them. These tests pin
# the seed against the constants it replaced.
# ---------------------------------------------------------------------------


def test_the_seed_reproduces_the_setup_block_the_code_used_to_hardcode():
    # Byte for byte, both of them. These two strings are the literals that stood
    # in printer_service before the table existed; if a card is edited into
    # disagreeing with them, that is a decision somebody made on a screen, but it
    # must never happen by accident on deploy day.
    people = ezpl_setup(BUILTIN_PRINTERS["people"])
    batteries = ezpl_setup(BUILTIN_PRINTERS["batteries"], extra="^I8\r\n")

    assert people == "^G1\r\n^Q20,2,0\r\n^W30\r\n^H12\r\n^P1\r\n^S5\r\n^XSET,CODEPAGE,16\r\n^AD\r\n"
    assert batteries == (
        "^G1\r\n^Q20,3,0\r\n^W65\r\n^H12\r\n^P1\r\n^S4\r\n^I8\r\n^XSET,CODEPAGE,16\r\n^AD\r\n"
    )


def test_the_third_printer_carries_the_roll_the_owner_measured():
    spec = BUILTIN_PRINTERS["spec"]
    # 58x40 mm, and the serial read off the machine's own self-test page.
    assert (spec.width_mm, spec.height_mm) == (58, 40)
    assert spec.usb_serial == "254607F6"
    # A different machine from the battery printer, whose serial is one batch
    # apart and easy to mistake for it.
    assert spec.usb_serial != BUILTIN_PRINTERS["batteries"].usb_serial


def test_every_label_kind_names_a_printer_that_exists():
    for kind in BUILTIN_LABEL_KINDS.values():
        assert kind.printer_code in BUILTIN_PRINTERS, kind.code


def test_the_box_label_rides_with_the_small_battery_sticker():
    # «наклейки на коробку переместить на маленькие но длинные» (owner,
    # 22.08.2026). The long roll is the 65x20 one the small battery stickers
    # come off — not the 30x20 people roll, which the owner ruled out by name.
    assert printer_for_kind("box").code == "batteries"
    assert printer_for_kind("battery_small").code == "batteries"
    # And the two that did not move.
    assert printer_for_kind("battery_spec").code == "spec"
    assert printer_for_kind("people").code == "people"


def test_the_box_label_did_not_land_on_the_people_roll():
    # The mistake this move is one keystroke away from: «маленькие стикеры» is
    # two different rolls, and 30x20 is the one a box label must never reach.
    assert printer_for_kind("box").code != "people"
    assert (printer_for_kind("box").width_mm, printer_for_kind("box").height_mm) == (65, 20)


def test_a_legacy_job_still_finds_its_printer():
    # Jobs queued before label kinds existed carry job_type, and the websocket
    # path carries neither — those are worker labels by construction.
    assert label_kind_for_job({"job_type": "batteries"}) == "battery_small"
    assert label_kind_for_job({"job_type": "workers"}) == "people"
    assert label_kind_for_job({}) == "people"
    # An explicit kind wins, which is how the new label types arrive.
    assert label_kind_for_job({"job_type": "workers", "label_kind": "box"}) == "box"


@pytest.mark.asyncio
async def test_a_dead_printer_does_not_print_on_its_neighbour():
    # «Выключить — каждый своё» (owner, 19.08.2026). Failover used to reroute a
    # failed run to the other machine, which carries a different roll: the label
    # is unusable AND the roll is spent. The job must stop and say so.
    from core.printer_registry import PrinterRecord
    from services.printer_service import _attempt_print

    dead = PrinterRecord(
        "spec", "Великі наклейки", "254607F6", "/dev/usb/lp-nope", 58, 40, 3, 12, 4
    )
    said = []

    class Socket:
        async def send_json(self, payload):
            said.append(payload)

    with pytest.raises((FileNotFoundError, OSError)):
        await _attempt_print(b"^L\r\nE\r\n", dead, Socket())

    assert said, "the person who pressed print has to be told"
    assert said[-1]["type"] == "print_error"
    assert "Великі наклейки" in said[-1]["message"], "name the machine, not «a printer»"


def test_an_empty_table_leaves_the_plant_printing():
    # Same floor as the role registry: a wiped table is not a plant that cannot
    # print, it is a plant printing on the map that shipped in the image.
    import core.printer_registry as registry

    registry.reset_printers()
    assert registry.loaded_from_database() is False
    assert registry.printer_for("people").usb_serial == "250207F4"


# ---------------------------------------------------------------------------
# «Печать не работает нигде» (owner, 20.08.2026)
#
# Both ways a printer can be silently dead look identical from a print form:
# a card holding MOCK emulates and reports success, and a card naming a device
# node no udev rule ever created fails inside a queue worker whose log nobody
# is reading. The probe is what lets the panel say which one it is.
# ---------------------------------------------------------------------------


def test_a_card_left_on_mock_is_reported_as_emulation():
    # This is the state an `alembic upgrade` run without PRINTER_DEVICE & co.
    # leaves ALL THREE machines in — the panel then said «Готово» for every
    # label and the roll never moved. It is only emulation now when nothing
    # answering that serial is actually plugged in.
    from services.printer_service import PROBE_MOCK, probe_printer

    probe = probe_printer("250207F4", "MOCK")

    assert probe["state"] == PROBE_MOCK
    assert probe["device"] == "MOCK"


def test_a_machine_on_the_bus_outranks_mock_in_the_panel_too(monkeypatch, tmp_path):
    from services.printer_service import PROBE_SERIAL, probe_printer

    dev_root = _fake_usb_bus(monkeypatch, tmp_path, {2: "250207F4"})

    probe = probe_printer("250207F4", "MOCK")

    assert probe["state"] == PROBE_SERIAL
    assert probe["device"] == str(dev_root / "lp2")


def test_a_device_that_does_not_exist_is_named_as_missing():
    from services.printer_service import PROBE_MISSING, probe_printer

    probe = probe_printer("254607F6", "/dev/godex_spec_definitely_not_here")

    assert probe["state"] == PROBE_MISSING
    # The path itself, because the fix is a udev rule naming exactly it.
    assert probe["device"] == "/dev/godex_spec_definitely_not_here"


def test_a_path_that_is_not_a_device_is_named_as_missing(tmp_path):
    # It used to be reported as usable, because the question asked was «does
    # this path exist». An ordinary file at the end of a printer card exists
    # perfectly well and absorbs a whole run without a word: the card was drawn
    # healthy, the panel said «Готово», and the roll never moved. Nothing to
    # print on is nothing to print on, so it falls into the state that already
    # means that — no new state, no frontend change.
    from services.printer_service import PROBE_MISSING, probe_printer

    node = tmp_path / "godex_spec"
    node.write_bytes(b"")

    probe = probe_printer("254607F6", str(node))

    assert probe["state"] == PROBE_MISSING
    assert probe["device"] == str(node)


def test_a_path_that_is_not_a_device_refuses_the_bytes(tmp_path):
    from services.printer_service import NotAPrinterDeviceError

    node = tmp_path / "godex_spec"
    node.write_bytes(b"")

    with pytest.raises(NotAPrinterDeviceError):
        send_to_hardware(str(node), b"^L\r\nE\r\n")

    # And it wrote nothing on the way: the whole point is that this used to
    # succeed, silently, with the label inside an ordinary file.
    assert node.read_bytes() == b""


def test_the_type_of_the_refusal_keeps_the_missing_message_for_itself():
    # NotAPrinterDeviceError subclasses OSError and NOT FileNotFoundError, and both
    # halves are load-bearing: _attempt_print catches (FileNotFoundError,
    # OSError) and must keep catching this one, while the FileNotFoundError arm
    # sends the reader after a udev rule for a path that is not there — which is
    # not this case at all.
    from services.printer_service import NotAPrinterDeviceError

    assert issubclass(NotAPrinterDeviceError, OSError)
    assert not issubclass(NotAPrinterDeviceError, FileNotFoundError)


@pytest.mark.asyncio
async def test_a_missing_device_blames_udev_and_not_the_cable():
    # The old single message sent whoever pressed print to check the cable.
    # A device node that was never created is a server-side rule, and the
    # trip to the machine is wasted.
    from core.printer_registry import PrinterRecord
    from services.printer_service import _attempt_print

    dead = PrinterRecord(
        "spec", "Великі наклейки", "254607F6", "/dev/usb/lp-nope", 58, 40, 3, 12, 4
    )
    said = []

    class Socket:
        async def send_json(self, payload):
            said.append(payload)

    with pytest.raises((FileNotFoundError, OSError)):
        await _attempt_print(b"^L\r\nE\r\n", dead, Socket())

    assert "udev" in said[-1]["message"]
    # Not just silent about the cable — it says outright that it is not one,
    # because the old message sent people to check it.
    assert "не кабель" in said[-1]["message"]
    assert "/dev/usb/lp-nope" in said[-1]["message"], "name the path the rule has to create"


@pytest.mark.asyncio
async def test_a_path_that_is_not_a_device_blames_the_card_and_nobody_else(tmp_path):
    # The third message, and it exists because the other two both send somebody
    # somewhere: to the server for a udev rule, or to the machine for the cable.
    # A path that exists and is not a device is neither — it is the printer card
    # itself, and the repair is on the screen the reader is already looking at.
    from core.printer_registry import PrinterRecord
    from services.printer_service import NotAPrinterDeviceError, _attempt_print

    node = tmp_path / "godex_spec"
    node.write_bytes(b"")
    miscarded = PrinterRecord("spec", "Великі наклейки", "254607F6", str(node), 58, 40, 3, 12, 4)
    said = []

    class Socket:
        async def send_json(self, payload):
            said.append(payload)

    with pytest.raises(NotAPrinterDeviceError):
        await _attempt_print(b"^L\r\nE\r\n", miscarded, Socket())

    assert str(node) in said[-1]["message"]
    assert "картці принтера" in said[-1]["message"]
    assert "кабель" not in said[-1]["message"], "nobody is walking to the machine for this"
    assert "udev" not in said[-1]["message"], "the path is there; the rule is not the problem"


@pytest.mark.asyncio
async def test_a_test_print_names_a_card_mistake_and_not_a_dead_machine(monkeypatch):
    # queue_test_print's except arms are ordered, and the order is the whole
    # test: NotAPrinterDeviceError IS an OSError, so under the generic arm this
    # answer would read «принтер не відповідає» about a machine that was never
    # asked anything — and the director would go and look at it.
    #
    # The probe passes and the write refuses, which is the real shape of this:
    # the card is checked when the button is pressed and the bytes go out a
    # moment later. `_drain_printer` puts whatever the write raised onto the
    # job's future, so the queue is where the fault is injected.
    from fastapi import HTTPException

    import core.printer_registry as registry
    import services.printer_service as ps
    from core.printer_registry import PrinterRecord
    from services.printer_service import PROBE_SERIAL, NotAPrinterDeviceError, queue_test_print

    monkeypatch.setattr(
        ps, "probe_printer", lambda *_: {"state": PROBE_SERIAL, "device": "/dev/godex_x"}
    )

    class RefusingQueue:
        async def put(self, job):
            job["result"].set_exception(
                NotAPrinterDeviceError("/dev/godex_x існує, але це не пристрій принтера")
            )

    monkeypatch.setattr(ps, "print_queue", RefusingQueue())
    registry.reset_printers()
    registry._printers["ghost"] = PrinterRecord(
        "ghost", "Привид", "254607F6", "/dev/godex_x", 58, 40, 3, 12, 4
    )
    try:
        with pytest.raises(HTTPException) as raised:
            await queue_test_print(None, "ghost")
    finally:
        registry.reset_printers()

    assert raised.value.status_code == 503
    assert "не пристрій принтера" in raised.value.detail
    assert "не відповідає" not in raised.value.detail


@pytest.mark.asyncio
async def test_a_test_print_is_addressed_to_one_machine_not_to_a_label_kind():
    # Routing it by label kind would test whichever machine that kind points
    # at today — the wrong one, and silently.
    from core.printer_registry import printer_for
    from services.printer_service import printer_for_job

    chosen = printer_for_job({"printer_code": "people", "label_kind": "box"})

    assert chosen.code == printer_for("people").code


@pytest.mark.asyncio
async def test_a_test_print_refuses_a_device_that_is_not_there():
    from fastapi import HTTPException

    import core.printer_registry as registry
    from core.printer_registry import PrinterRecord
    from services.printer_service import queue_test_print

    registry.reset_printers()
    registry._printers["ghost"] = PrinterRecord(
        "ghost", "Привид", "000000", "/dev/godex_ghost_not_here", 58, 40, 3, 12, 4
    )
    try:
        with pytest.raises(HTTPException) as raised:
            await queue_test_print(None, "ghost")
    finally:
        registry.reset_printers()

    assert raised.value.status_code == 503
    assert "udev" in raised.value.detail


def test_a_test_print_fits_the_thirty_by_twenty_roll():
    # Station-1, 03.10.2026: sixteen presses of «Тестовий друк» on `st_1_2`,
    # sixteen 422s «Текст не вміщається», while a real run off the same card
    # printed. Thirteen characters a line hold neither the card's name nor
    # «Пристрій: /dev/godex_assembly»; the code and the method row do.
    from core.printer_registry import PrinterRecord
    from services.label_render import LabelRow
    from services.printer_service import TEST_TEXT_MARK, _build_test_print

    station = PrinterRecord(
        "st_1_2", "Принтер столу «Місце Збирання 1_0»", "25460779", "MOCK", 30, 20, 2, 12, 4
    )
    job = _build_test_print(station, LabelRow("Пристрій", "/dev/godex_assembly"))

    assert b"st_1_2" in job
    assert TEST_TEXT_MARK.encode("cp1251") in job
    assert b"/dev/godex_assembly" not in job


def test_a_test_print_keeps_the_full_label_where_the_roll_holds_it():
    from core.printer_registry import PrinterRecord
    from services.label_render import LabelRow
    from services.printer_service import _build_test_print

    spec = PrinterRecord("spec", "Великі наклейки", "254607F6", "MOCK", 58, 40, 3, 12, 4)
    job = _build_test_print(spec, LabelRow("Пристрій", "/dev/godex_spec"))

    assert "Великі наклейки".encode("cp1251") in job
    assert b"/dev/godex_spec" in job


# ---------------------------------------------------------------------------
# «М-13»: a deadline on the server's own USB write (18.09.2026)
#
# A Godex out of paper, with the head cover open or on pause, stops taking
# bytes. Until this batch `send_to_hardware` opened the node in blocking mode,
# so the worker thread waited on that write for the life of the process,
# holding the printer's drain task and every job behind it; the repair was a
# backend restart and the tablet showed a spinner throughout. The station agent
# had already closed it for itself, and `docs/printing.md` carried the server's
# half as a recorded gap. These tests pin the close.
#
# None of them opens a real device node: the four primitives are the seam, the
# same one `Device` gives the agent, and this file is also run on a Windows
# workstation where `select` on a file descriptor is not a thing.
# ---------------------------------------------------------------------------


def _fake_node(monkeypatch, tmp_path, *, writable, on_write=None):
    """A node that exists, passes for a char device, and answers as told."""
    import services.printer_service as ps

    node = tmp_path / "godex_fake"
    node.write_bytes(b"")

    written: list[bytes] = []
    closed: list[int] = []

    def open_device(path, *, readable=False):
        # A fake node carries no status channel. A real node that is not
        # bidirectional answers EINVAL the same way, and `query_condition`
        # reads that as «стан невідомий» -- which refuses nothing, so every
        # write test below still tests the write («О-7», 19.09.2026).
        if readable:
            raise OSError(errno.EINVAL, "not bidirectional")
        return 7

    monkeypatch.setattr(ps.Path, "is_char_device", lambda self: True)
    monkeypatch.setattr(ps.time, "sleep", lambda *_: None)
    monkeypatch.setattr(ps, "_open_device", open_device)
    monkeypatch.setattr(ps, "_close_device", lambda fd: closed.append(fd))
    monkeypatch.setattr(ps, "_device_writable", lambda fd: writable(len(written)))

    def write(fd, chunk):
        if on_write is not None:
            on_write(len(written))
        written.append(bytes(chunk))
        return len(chunk)

    monkeypatch.setattr(ps, "_write_device", write)
    return node, written, closed


def test_the_write_deadline_is_one_number_shared_with_the_agent():
    # Shared by name on purpose: one printer family, one chunk size, one
    # deadline, so a stalled head reads the same on both sides of the wire. A
    # divergence here would otherwise have to be measured to be found.
    from services import printer_service as ps
    from station_agent import agent

    assert ps.WRITE_DEADLINE_SECONDS == agent.WRITE_DEADLINE_SECONDS
    assert ps.CHUNK_SIZE == agent.CHUNK_SIZE
    assert ps.CHUNK_PAUSE_SECONDS == agent.CHUNK_PAUSE_SECONDS


def test_a_head_that_stops_taking_bytes_gives_up_at_the_deadline(monkeypatch, tmp_path):
    from services.printer_service import StalledWriteError, send_to_hardware

    # Three chunks go out and the fourth never does — paper ran out mid-label.
    node, written, closed = _fake_node(monkeypatch, tmp_path, writable=lambda n: n < 3)

    with pytest.raises(StalledWriteError):
        send_to_hardware(str(node), b"x" * (512 * 6))

    assert len(written) == 3, "it stopped where the printer stopped"
    assert closed == [7], "and closed the node, so the next job opens a fresh one"


def test_a_healthy_node_takes_every_chunk_in_512_byte_pieces(monkeypatch, tmp_path):
    from services.printer_service import send_to_hardware

    node, written, closed = _fake_node(monkeypatch, tmp_path, writable=lambda n: True)
    data = b"^L\r\n" + b"y" * 1100 + b"E\r\n"

    send_to_hardware(str(node), data)

    assert b"".join(written) == data, "the label arrives whole"
    assert [len(c) for c in written[:-1]] == [512] * (len(written) - 1)
    assert len(written[-1]) <= 512
    assert closed == [7]


def test_a_full_buffer_between_the_two_calls_is_waited_out_not_failed(monkeypatch, tmp_path):
    from services.printer_service import send_to_hardware

    # Writable, and then not: the printer's buffer filled between `select` and
    # the write. That is EAGAIN, not a stall, and the label must still go out.
    refused_once = []

    def on_write(n):
        # Once, and only once: the fake must let the chunk through on the
        # retry, or the loop that is being tested never ends.
        if n == 1 and not refused_once:
            refused_once.append(True)
            raise BlockingIOError(11, "Resource temporarily unavailable")

    node, written, closed = _fake_node(
        monkeypatch, tmp_path, writable=lambda n: True, on_write=on_write
    )
    data = b"z" * (512 * 3)

    send_to_hardware(str(node), data)

    assert b"".join(written) == data
    assert refused_once, "the EAGAIN arm was the thing under test"
    assert closed == [7]


@pytest.mark.asyncio
async def test_a_stalled_head_names_the_paper_and_not_the_cable(monkeypatch, tmp_path):
    # The fourth message on this path, and the only one that does not send
    # anybody anywhere: the printer is in front of the person already, and what
    # it needs is paper, the head cover shut or the pause button. Word for word
    # what the agent path produces for its own stall, so one fault reads as one
    # cause whichever transport carried it.
    from core.printer_registry import PrinterRecord
    from services.printer_service import StalledWriteError, _attempt_print

    node, _written, _closed = _fake_node(monkeypatch, tmp_path, writable=lambda n: False)
    starved = PrinterRecord("spec", "Великі наклейки", "254607F6", str(node), 58, 40, 3, 12, 4)
    said = []

    class Socket:
        async def send_json(self, payload):
            said.append(payload)

    with pytest.raises(StalledWriteError):
        await _attempt_print(b"^L\r\nE\r\n", starved, Socket())

    message = said[-1]["message"]
    assert "не приймає дані" in message
    assert "папір" in message and "головки" in message and "паузу" in message
    assert "кабель" not in message, "the cable is fine; the roll is not"
    assert "udev" not in message
