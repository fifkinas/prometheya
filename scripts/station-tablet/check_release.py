"""Check a signed shell APK before it is committed, and write its version.json (P-154 D4).

    python scripts/station-tablet/check_release.py D:/prometheya-keys/out/prometheya-kiosk.apk

Refuses an APK whose signing certificate's SHA-256 differs from
`kiosk-android/release-cert.sha256` -- an APK signed by any other key would be
refused by every tablet anyway, and this says so before the commit instead of
on the floor. While that file does not exist (the owner has not made the key
yet, `release.md` step 5), it refuses everything.

When the signer matches it writes `version.json` beside the committed APK
(default `Frontend/public/kiosk/version.json`): the version code from
`aapt2 dump badging` and the SHA-256 of the signed file. It reads no keystore
and asks for no password.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from apk_signing import SigningBlockError, certificate_sha256  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
CERT_FILE = REPO / "kiosk-android" / "release-cert.sha256"
VERSION_JSON = REPO / "Frontend" / "public" / "kiosk" / "version.json"
PACKAGE = "ua.net.svarog.kiosk"


class Refused(Exception):
    """A reason the APK may not be committed."""


def expected_certificate(path: Path) -> str:
    if not path.is_file():
        raise Refused(
            f"{path} does not exist: the release key has not been recorded yet "
            "(scripts/station-tablet/release.md, step 5), so no APK can be accepted"
        )
    text = path.read_text(encoding="utf-8").strip().lower().replace(":", "")
    if not re.fullmatch(r"[0-9a-f]{64}", text):
        raise Refused(f"{path} must hold one SHA-256 as 64 hex characters")
    return text


def parse_badging(text: str) -> tuple[str, int]:
    """The package name and version code from `aapt2 dump badging`'s first line."""
    match = re.search(r"^package: name='([^']+)' versionCode='(\d+)'", text, re.MULTILINE)
    if not match:
        raise Refused("aapt2 dump badging did not name a package and a version code")
    return match.group(1), int(match.group(2))


def find_aapt2(given: str | None) -> str:
    if given:
        return given
    found = shutil.which("aapt2")
    if found:
        return found
    for home in (os.environ.get("ANDROID_HOME"), os.environ.get("ANDROID_SDK_ROOT")):
        if not home:
            continue
        tools = sorted((Path(home) / "build-tools").glob("*/aapt2*"), reverse=True)
        if tools:
            return str(tools[0])
    raise Refused("aapt2 not found: pass --aapt2 <path to build-tools/<version>/aapt2>")


def check(apk: Path, cert_file: Path, aapt2: str | None) -> dict[str, object]:
    expected = expected_certificate(cert_file)
    data = apk.read_bytes()
    try:
        actual = certificate_sha256(data).hex()
    except SigningBlockError as exc:
        raise Refused(str(exc)) from exc
    if actual != expected:
        raise Refused(f"signed by another key: certificate sha256 {actual}, expected {expected}")
    badging = subprocess.run(
        [find_aapt2(aapt2), "dump", "badging", str(apk)], capture_output=True, text=True, check=False
    )
    if badging.returncode != 0:
        raise Refused(f"aapt2 dump badging failed: {badging.stderr.strip()[:300]}")
    package, version_code = parse_badging(badging.stdout)
    if package != PACKAGE:
        raise Refused(f"the APK is {package}, not {PACKAGE}")
    return {"version_code": version_code, "sha256": hashlib.sha256(data).hexdigest()}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check a signed shell APK and write its version.json.")
    parser.add_argument("apk", type=Path)
    parser.add_argument("--cert-file", type=Path, default=CERT_FILE)
    parser.add_argument("--version-json", type=Path, default=VERSION_JSON)
    parser.add_argument("--aapt2", default=None)
    args = parser.parse_args(argv)
    try:
        version = check(args.apk, args.cert_file, args.aapt2)
    except (Refused, OSError) as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 1
    args.version_json.parent.mkdir(parents=True, exist_ok=True)
    args.version_json.write_text(json.dumps(version, indent=2) + "\n", encoding="utf-8")
    print(f"accepted: version {version['version_code']}, sha256 {version['sha256']}")
    print(f"written: {args.version_json}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
