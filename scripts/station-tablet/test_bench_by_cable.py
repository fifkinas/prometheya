"""bench_by_cable.sh reads a real tablet; here it reads a stand-in adb.

The stand-in answers like Android 14 does, with the carriage returns old adb
puts in shell output, so a parsing slip shows up here and not on the bench.
"""

import os
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE / "bench_by_cable.sh"
# The full path, never a bare "bash": on Windows CreateProcess looks in System32
# first and finds the WSL launcher, not Git Bash.
BASH = shutil.which("bash")
USABLE_BASH = bool(BASH) and "system32" not in BASH.lower()

FAKE_ADB = r"""#!/usr/bin/env bash
# Canned adb answers, chosen by FAKE_* variables.
if [[ "$1" == "devices" ]]; then
    if [[ -n "${FAKE_DAEMON:-}" ]]; then
        printf '* daemon not running; starting now at tcp:5037\n* daemon started successfully\n'
    fi
    printf 'List of devices attached\r\n'
    state="${FAKE_STATE:-device}"
    if [[ "$state" != "none" ]]; then
        printf 'TAB60TEST\t%s\r\n' "$state"
    fi
    if [[ -n "${FAKE_SECOND:-}" ]]; then
        printf 'OTHER\tdevice\r\n'
    fi
    printf '\r\n'
    exit 0
fi
[[ "$1" == "shell" ]] || exit 0
shift
case "$*" in
    "getprop ro.product.manufacturer") printf 'Blackview\r\n' ;;
    "getprop ro.product.model") printf 'Tab 60\r\n' ;;
    "getprop ro.build.version.release") printf '14\r\n' ;;
    "getprop ro.build.version.sdk") printf '34\r\n' ;;
    getprop\ *) printf 'x\r\n' ;;
    getprop) printf '[ro.x]: [y]\r\n' ;;
    "dumpsys webviewupdate") printf 'Current WebView package (name, version): (com.google.android.webview, 131.0.6778.39)\r\n' ;;
    "pm path com.google.android.gms")
        if [[ -z "${FAKE_NO_GMS:-}" ]]; then printf 'package:/system/priv-app/GmsCore/GmsCore.apk\r\n'; fi ;;
    "pm list users")
        printf 'Users:\r\n'
        for ((i = 0; i < ${FAKE_USERS:-1}; i++)); do printf '\tUserInfo{%d:Owner:c13} running\r\n' "$i"; done ;;
    "dumpsys account")
        printf 'User UserInfo{0:Owner:c13}:\r\n  Accounts: %s\r\n' "${FAKE_ACCOUNTS:-0}" ;;
    "dpm list-owners")
        if [[ -n "${FAKE_OWNER:-}" ]]; then printf 'User 0: admin=%s,DeviceOwner\r\n' "$FAKE_OWNER"; else printf 'no owners\r\n'; fi ;;
    "cmd wifi status")
        if [[ -n "${FAKE_MHZ:-}" ]]; then
            printf 'Wifi is enabled\r\nWifiInfo: SSID: "plant", RSSI: -50, Link speed: 433Mbps, Frequency: %sMHz, Net ID: 0\r\n' "$FAKE_MHZ"
        else
            printf 'Wifi is enabled\r\nWifi is not connected\r\n'
        fi ;;
    "dumpsys wifi") printf 'mWifiInfo SSID: <unknown ssid>\r\n' ;;
    "settings get global low_power") printf '0\r\n' ;;
    "pm list packages") printf 'package:com.android.settings\r\npackage:com.doke.powersaver\r\n' ;;
    *) : ;;
esac
"""


@unittest.skipUnless(USABLE_BASH, "no bash on PATH other than the WSL launcher")
class BenchCheckTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.adb = root / "adb"
        self.adb.write_text(FAKE_ADB, encoding="utf-8", newline="\n")
        self.adb.chmod(self.adb.stat().st_mode | stat.S_IEXEC)
        self.out = root / "out"
        self.home = root

    def tearDown(self):
        self.tmp.cleanup()

    def run_check(self, **fake):
        env = dict(os.environ)
        env.update({"ADB": self.adb.as_posix(), "BENCH_OUT": self.out.as_posix(), "HOME": self.home.as_posix()})
        env.update({f"FAKE_{k.upper()}": str(v) for k, v in fake.items()})
        done = subprocess.run(
            [BASH, SCRIPT.as_posix(), "check"],
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=60,
        )
        return done.returncode, done.stdout

    def test_a_clean_tablet_on_5_ghz_is_ready(self):
        code, out = self.run_check(mhz=5180)
        self.assertEqual(code, 0, out)
        self.assertIn("Blackview Tab 60, Android 14 (API 34)", out)
        self.assertIn("WebView: (com.google.android.webview, 131.0.6778.39)", out)
        self.assertIn("PASS   one user on the tablet", out)
        self.assertIn("PASS   no account on the tablet", out)
        self.assertIn("PASS   no Device Owner yet", out)
        self.assertIn("PASS   Wi-Fi: 5180 MHz, the 5 GHz band", out)
        self.assertIn("com.doke.powersaver", out)
        self.assertNotIn("BLOCK", out)

    def test_an_account_a_second_user_and_fully_each_block(self):
        code, out = self.run_check(mhz=5180, accounts=1, users=2, owner="de.ozerov.fully/.DeviceOwnerReceiver")
        self.assertEqual(code, 1, out)
        self.assertIn("BLOCK  2 users on the tablet", out)
        self.assertIn("BLOCK  1 account(s) on the tablet", out)
        self.assertIn("BLOCK  another Device Owner: User 0: admin=de.ozerov.fully/.DeviceOwnerReceiver", out)

    def test_the_shell_already_owner_is_not_a_blocker(self):
        code, out = self.run_check(mhz=5180, owner="ua.net.svarog.kiosk/.AdminReceiver")
        self.assertEqual(code, 0, out)
        self.assertIn("PASS   the shell is already Device Owner", out)

    def test_2_4_ghz_and_no_wifi_are_warnings_not_blockers(self):
        code, out = self.run_check(mhz=2437)
        self.assertEqual(code, 0, out)
        self.assertIn("WARN   Wi-Fi: 2437 MHz, the 2.4 GHz band", out)
        code, out = self.run_check()
        self.assertEqual(code, 0, out)
        self.assertIn("WARN   Wi-Fi: not connected", out)

    def test_no_play_services_warns_about_the_qr(self):
        code, out = self.run_check(mhz=5180, no_gms=1)
        self.assertEqual(code, 0, out)
        self.assertIn("WARN   no Google Play services", out)

    def test_no_tablet_unauthorised_and_two_devices_stop_before_reading(self):
        for fake, expected in (
            ({"state": "none"}, "BLOCK  no tablet on the cable"),
            ({"state": "unauthorized"}, "BLOCK  the tablet has not allowed this laptop"),
            ({"second": 1}, "BLOCK  2 devices on adb"),
        ):
            code, out = self.run_check(**fake)
            self.assertEqual(code, 2, out)
            self.assertIn(expected, out)
            self.assertNotIn("PASS", out)

    def test_the_daemon_start_lines_are_not_devices(self):
        code, out = self.run_check(mhz=5180, daemon=1)
        self.assertEqual(code, 0, out)
        self.assertIn("PASS   one user on the tablet", out)

    def test_the_dumps_go_to_bench_out(self):
        self.run_check(mhz=5180)
        self.assertTrue((self.out / "bench.txt").is_file())
        self.assertTrue((self.out / "getprop.txt").is_file())


if __name__ == "__main__":
    unittest.main()
