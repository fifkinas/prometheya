"""`bootstrap.sh` keeps what a USB device says about itself out of root's files (M2-21a, F21).

The script runs as root and copies the printer's iSerialNumber, a string the
device itself supplies, into `/etc/udev/rules.d/99-godex.rules` and `agent.toml`.
Through `sed` and with no check, a device claiming Godex's vendor id could close
the rule's quoted match and add keys udev acts on as root, for good.

The script's own functions run here over a sysfs tree built in `tmp_path`: the
rest of it wants root, systemd and a real `/etc`, and nothing here touches them.
"""

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts" / "station-agent"
BOOTSTRAP = SCRIPTS / "bootstrap.sh"
RULE_TEMPLATE = SCRIPTS / "99-godex.rules"

CRAFTED = 'x", RUN+="/bin/sh -c id", ATTRS{serial}=="x'


def _find_bash() -> str | None:
    """Git Bash on Windows (System32's bash.exe is WSL, a different machine), bash elsewhere."""
    if sys.platform == "win32":
        git_bash = Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")) / "Git/bin/bash.exe"
        if git_bash.is_file():
            return str(git_bash)
    found = shutil.which("bash")
    return found if found and "system32" not in found.lower() else None


BASH = _find_bash()
pytestmark = [
    pytest.mark.skipif(BASH is None, reason="no bash on this machine"),
    pytest.mark.skipif(
        not BOOTSTRAP.is_file(), reason="needs the checkout: scripts/ is not in the backend image"
    ),
]


def _function(name: str) -> str:
    """One function of bootstrap.sh, as written there: the tests run the real text."""
    text = BOOTSTRAP.read_text(encoding="utf-8")
    match = re.search(rf"^{name}\(\) \{{ [^\n]*\}}$|^{name}\(\) \{{\n.*?^\}}$", text, re.M | re.S)
    assert match, f"{name} is gone from bootstrap.sh"
    return match.group(0)


def _run(body: str, **env: str) -> subprocess.CompletedProcess[str]:
    """`body` after the script's strict mode and its functions; values travel by environment."""
    script = "\n".join(
        [
            "set -euo pipefail",
            _function("die"),
            _function("serial_is_plain"),
            _function("read_godex_serial"),
            _function("godex_rule"),
            body,
        ]
    )
    assert BASH is not None
    return subprocess.run(  # noqa: S603 — a bash found on this machine, our own script text
        [BASH, "-c", script],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
        env={**os.environ, **env},
    )


def _usb(root: Path, node: str, vendor: str, serial: str | None) -> None:
    """One `/sys/class/usbmisc/<node>`: the script reads `device/../idVendor` and `serial`."""
    (root / node / "device").mkdir(parents=True)
    (root / node / "idVendor").write_text(vendor + "\n")
    if serial is not None:
        (root / node / "serial").write_text(serial + "\n")


@pytest.mark.parametrize("serial", ["GDX1", "26-A1.b_7", "A" * 64, "0", "._-"])
def test_a_plain_serial_passes(serial: str):
    assert _run('serial_is_plain "$VALUE"', VALUE=serial).returncode == 0


@pytest.mark.parametrize(
    "serial",
    [
        "",
        "A" * 65,
        CRAFTED,
        "a b",
        "a/b",
        "a&b",
        "a\\b",
        "$(id)",
        "`id`",
        "a\nb",
        "a;b",
        "Ї1",
        "é",
    ],
)
def test_anything_else_does_not(serial: str):
    assert _run('serial_is_plain "$VALUE"', VALUE=serial).returncode == 1


def test_a_crafted_serial_stops_the_install_naming_cause_and_repair(tmp_path: Path):
    _usb(tmp_path, "lp0", "195f", CRAFTED)
    done = _run('SERIAL="$(read_godex_serial "$ROOT")"; echo "went on"', ROOT=str(tmp_path))
    assert done.returncode == 1
    assert "went on" not in done.stdout
    assert "FAILED" in done.stderr
    assert "serial" in done.stderr and "lp0" in done.stderr  # the cause
    assert "Unplug" in done.stderr  # the repair
    # What the device said goes nowhere, the installer's terminal included.
    assert "RUN+=" not in done.stdout + done.stderr


def test_a_genuine_serial_is_read(tmp_path: Path):
    _usb(tmp_path, "lp0", "04a9", CRAFTED)  # another make's: not ours to read
    _usb(tmp_path, "lp1", "195f", None)  # a Godex that reports no serial
    _usb(tmp_path, "lp2", "195f", "26-A1.b_7")
    done = _run('read_godex_serial "$ROOT"', ROOT=str(tmp_path))
    assert done.returncode == 0, done.stderr
    assert done.stdout == "26-A1.b_7"


def test_no_godex_is_no_serial_and_no_failure(tmp_path: Path):
    done = _run(
        'SERIAL="$(read_godex_serial "$ROOT")"; printf "[%s]" "$SERIAL"', ROOT=str(tmp_path)
    )
    assert done.returncode == 0, done.stderr
    assert done.stdout == "[]"


def test_the_rule_is_the_template_with_the_serial_in_its_place(tmp_path: Path):
    done = _run('godex_rule "$TEMPLATE" "$VALUE"', TEMPLATE=str(RULE_TEMPLATE), VALUE="26-A1.b_7")
    assert done.returncode == 0, done.stderr
    template = RULE_TEMPLATE.read_text(encoding="utf-8")
    assert done.stdout == template.replace("<SERIAL>", "26-A1.b_7")
    rule = [line for line in done.stdout.splitlines() if line.startswith("SUBSYSTEM")]
    assert rule == [
        'SUBSYSTEM=="usbmisc", KERNEL=="lp*", ATTRS{serial}=="26-A1.b_7", '
        'SYMLINK+="godex_assembly", GROUP="lp", MODE="0660"'
    ]


def test_the_script_writes_its_files_only_through_the_check():
    text = BOOTSTRAP.read_text(encoding="utf-8")
    code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
    # The sed that let a device reach the rule is gone, and nothing replaced it.
    assert not re.search(r"\bsed\b.*SERIAL", code)
    assert 'godex_rule "$HERE/99-godex.rules" "$SERIAL" > /etc/udev/rules.d/99-godex.rules' in code
    # The read is the only source of the variable, and the toml has its own check.
    assert 'SERIAL="$(read_godex_serial /sys/class/usbmisc)"' in code
    toml = code.index("/etc/prometheya-agent/agent.toml ]")
    check = code.index('serial_is_plain "$SERIAL"', toml)
    assert toml < check < code.index("""printf 'serial = "%s"\\n' "$SERIAL\"""", toml)


def test_the_script_still_parses():
    assert BASH is not None
    done = subprocess.run(  # noqa: S603 — a bash found on this machine, our own script
        [BASH, "-n", BOOTSTRAP.as_posix()], capture_output=True, text=True, timeout=30
    )
    assert done.returncode == 0, done.stderr
