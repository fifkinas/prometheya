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

import pytest

from services.printer_service import (
    generate_battery_ezpl_command,
    generate_ezpl_command,
    get_printer_port_by_serial,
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


def test_battery_labels_state_the_weight_for_known_types():
    data = generate_battery_ezpl_command("6s3p", "08.2026", amount=2)
    text = data.decode("cp1251")

    assert "PRO-6S3P-21700-EVE50E-01" in text
    assert "Вага: 1,32 кг" in text
    assert "08.2026" in text


def test_battery_labels_admit_not_knowing_a_weight():
    text = generate_battery_ezpl_command("9s9p", "01.2026", amount=1).decode("cp1251")
    assert "Вага: --- кг" in text, "an unknown type must not inherit another type's weight"


def test_ezpl_output_is_strict_cp1251():
    # The printer speaks cp1251 and prints mojibake for anything else. decode
    # with errors='strict' IS the assertion.
    data, _ = generate_ezpl_command("001", "welder", amount=2, start_from=1)
    data.decode("cp1251")
    generate_battery_ezpl_command("3s9p", "12.2026", amount=1).decode("cp1251")


def test_mock_port_short_circuits_before_touching_dev():
    assert get_printer_port_by_serial("250207F4", "MOCK") == "MOCK"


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
