"""Make Android's setup QR for the tablet shell (P-154 D3).

Six taps on a reset tablet's welcome screen open the QR reader; this picture
tells it to download the shell, check its signer, make it the Device Owner,
and set the locale and the time zone. One picture serves every tablet and
every later reset: the APK's address is one stable name.

    python scripts/station-tablet/make_provisioning_qr.py --apk prometheya-kiosk.apk --no-wifi
    python scripts/station-tablet/make_provisioning_qr.py --apk prometheya-kiosk.apk   # asks the Wi-Fi

`--with-wifi` (the default) asks the network's name and passphrase on the
keyboard, the passphrase through getpass; neither is ever an argument or
printed, and the picture then holds a secret: it is written outside every git
work tree (the desktop by default) and must be destroyed after the rollout.
`--no-wifi` makes a picture with no secret; the installer then picks the
network in Android's own setup. A WPA3-only network cannot go into the picture
at all (provisioning has no such type): use `--no-wifi` there.

The signer's checksum is read from the APK's own signing block
(`apk_signing.py`), so the laptop needs no JDK. The QR image needs `segno`
(`pip install segno`) or `qrcode` with Pillow.
"""

from __future__ import annotations

import argparse
import getpass
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from apk_signing import (  # noqa: E402
    SigningBlockError,
    certificate_sha256,
    checksum_for_provisioning,
)

ADMIN_COMPONENT = "ua.net.svarog.kiosk/.AdminReceiver"
APK_URL = "https://svarog.net.ua/kiosk/prometheya-kiosk.apk"
LOCALE = "uk_UA"
TIME_ZONE = "Europe/Kyiv"
EXTRA = "android.app.extra."
DEFAULT_NAME = "prometheya-provisioning-qr.png"


def build_payload(checksum: str, wifi: tuple[str, str] | None) -> dict[str, str]:
    """The JSON Android's QR reader takes; pure, so it is unit-tested without a tablet."""
    if not checksum or any(c not in "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_" for c in checksum):
        raise ValueError("the checksum must be URL-safe base64 without padding")
    payload = {
        EXTRA + "PROVISIONING_DEVICE_ADMIN_COMPONENT_NAME": ADMIN_COMPONENT,
        EXTRA + "PROVISIONING_DEVICE_ADMIN_PACKAGE_DOWNLOAD_LOCATION": APK_URL,
        EXTRA + "PROVISIONING_DEVICE_ADMIN_SIGNATURE_CHECKSUM": checksum,
        EXTRA + "PROVISIONING_LOCALE": LOCALE,
        EXTRA + "PROVISIONING_TIME_ZONE": TIME_ZONE,
    }
    if wifi is not None:
        ssid, passphrase = wifi
        if not 1 <= len(ssid.encode("utf-8")) <= 32 or not ssid.strip():
            raise ValueError("the network name must be 1 to 32 bytes")
        if not 8 <= len(passphrase) <= 63 or not all(32 <= ord(c) <= 126 for c in passphrase):
            raise ValueError("the WPA2 passphrase must be 8 to 63 printable ASCII characters")
        payload[EXTRA + "PROVISIONING_WIFI_SSID"] = ssid
        payload[EXTRA + "PROVISIONING_WIFI_PASSWORD"] = passphrase
        payload[EXTRA + "PROVISIONING_WIFI_SECURITY_TYPE"] = "WPA"
    return payload


def inside_git_work_tree(path: Path) -> bool:
    """True when [path]'s folder is in a git work tree: a `.git` above it, or git itself says so."""
    folder = path.resolve().parent
    for candidate in (folder, *folder.parents):
        if (candidate / ".git").exists():
            return True
    try:
        answer = subprocess.run(
            ["git", "-C", str(folder), "rev-parse", "--is-inside-work-tree"],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return False
    return answer.returncode == 0 and answer.stdout.strip() == "true"


def default_output() -> Path:
    desktop = Path.home() / "Desktop"
    return (desktop if desktop.is_dir() else Path.home()) / DEFAULT_NAME


def write_qr(text: str, out: Path) -> None:
    try:
        import segno
    except ImportError:
        segno = None
    if segno is not None:
        segno.make(text, error="m").save(str(out), scale=8, border=4)
        return
    try:
        import qrcode
    except ImportError as exc:
        raise SystemExit("refused: no QR library; run `pip install segno` and try again") from exc
    qrcode.make(text).save(str(out))


def ask_wifi() -> tuple[str, str]:
    ssid = input("Назва мережі Wi-Fi: ").strip()
    first = getpass.getpass("Пароль мережі (не показується): ")
    second = getpass.getpass("Пароль ще раз: ")
    if first != second:
        raise SystemExit("refused: the two passphrases differ")
    return ssid, first


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Make Android's setup QR for the tablet shell.")
    parser.add_argument("--apk", required=True, type=Path, help="the signed release APK the QR will install")
    wifi = parser.add_mutually_exclusive_group()
    wifi.add_argument("--with-wifi", dest="wifi", action="store_true", default=True, help="ask the Wi-Fi (the default)")
    wifi.add_argument("--no-wifi", dest="wifi", action="store_false", help="a picture with no secret in it")
    parser.add_argument("--out", type=Path, default=None, help=f"where to write the PNG (default: the desktop, {DEFAULT_NAME})")
    args = parser.parse_args(argv)

    out = args.out or default_output()
    if inside_git_work_tree(out):
        print(f"refused: {out} is inside a git work tree; write the picture elsewhere", file=sys.stderr)
        return 1
    try:
        digest = certificate_sha256(args.apk.read_bytes())
    except (OSError, SigningBlockError) as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 1
    checksum = checksum_for_provisioning(digest)
    print(f"signer sha256 {digest.hex()}")
    print(f"checksum      {checksum}")

    try:
        payload = build_payload(checksum, ask_wifi() if args.wifi else None)
    except ValueError as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 1
    write_qr(json.dumps(payload, separators=(",", ":")), out)
    print(f"written: {out}")
    if args.wifi:
        print("Картинка містить пароль Wi-Fi: знищіть її (і з кошика) одразу після встановлення планшетів.")
    else:
        print("Картинка без пароля Wi-Fi: її можна роздрукувати й зберегти; знищіть її, коли зміниться ключ підпису.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
