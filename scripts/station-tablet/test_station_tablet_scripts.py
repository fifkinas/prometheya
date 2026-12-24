"""Unit tests of the tablet scripts (P-154 D3, D4); run in the kiosk CI job.

    python -m unittest discover -s scripts/station-tablet -p "test_*.py" -v

No APK enters the repository for these: a synthetic ZIP with a hand-built
signing block stands in. The reader is checked against a real APK in CI, beside
`apksigner verify --print-certs`.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import struct
import sys
import tempfile
import unittest
import zipfile
from unittest import mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import apk_signing  # noqa: E402
import check_release  # noqa: E402
import make_provisioning_qr  # noqa: E402

CERT_V2 = b"\x30\x82fictional-v2-certificate-der"
CERT_V3 = b"\x30\x82fictional-v3-certificate-der"


def prefixed(data: bytes) -> bytes:
    return struct.pack("<I", len(data)) + data


def scheme_block(cert: bytes, v3: bool) -> bytes:
    digests = prefixed(prefixed(struct.pack("<I", 0x0103) + prefixed(b"\x00" * 32)))
    certificates = prefixed(prefixed(cert))
    signed_data = digests + certificates
    if v3:
        signed_data += struct.pack("<II", 28, 0x7FFFFFFF)
    signed_data += prefixed(b"")
    signer = prefixed(signed_data)
    if v3:
        signer += struct.pack("<II", 28, 0x7FFFFFFF)
    signer += prefixed(b"signatures") + prefixed(b"public-key")
    return prefixed(prefixed(signer))


def signed_apk(pairs: dict[int, bytes]) -> bytes:
    """A minimal ZIP with an APK Signing Block inserted before its central directory."""
    raw = io.BytesIO()
    with zipfile.ZipFile(raw, "w") as zf:
        zf.writestr("AndroidManifest.xml", b"fictional")
    data = raw.getvalue()
    eocd = data.rindex(struct.pack("<I", apk_signing.EOCD_MAGIC))
    cd = struct.unpack_from("<I", data, eocd + 16)[0]
    body = b"".join(struct.pack("<QI", len(v) + 4, k) + v for k, v in pairs.items())
    size = len(body) + 8 + 16
    block = struct.pack("<Q", size) + body + struct.pack("<Q", size) + apk_signing.BLOCK_MAGIC
    eocd_record = bytearray(data[eocd:])
    struct.pack_into("<I", eocd_record, 16, cd + len(block))
    return data[:cd] + block + data[cd:eocd] + bytes(eocd_record)


class SigningBlockTest(unittest.TestCase):
    def test_reads_the_v2_certificate(self):
        apk = signed_apk({apk_signing.V2_ID: scheme_block(CERT_V2, v3=False)})
        self.assertEqual(apk_signing.signing_certificate(apk), CERT_V2)
        self.assertEqual(apk_signing.certificate_sha256(apk), hashlib.sha256(CERT_V2).digest())

    def test_prefers_v3_over_v2(self):
        apk = signed_apk(
            {
                apk_signing.V2_ID: scheme_block(CERT_V2, v3=False),
                apk_signing.V3_ID: scheme_block(CERT_V3, v3=True),
                0x42726577: b"\x00" * 20,  # a padding pair the reader must skip
            }
        )
        self.assertEqual(apk_signing.signing_certificate(apk), CERT_V3)

    def test_refuses_a_zip_without_a_signing_block(self):
        raw = io.BytesIO()
        with zipfile.ZipFile(raw, "w") as zf:
            zf.writestr("a.txt", b"x")
        with self.assertRaises(apk_signing.SigningBlockError):
            apk_signing.signing_certificate(raw.getvalue())

    def test_refuses_what_is_not_a_zip(self):
        with self.assertRaises(apk_signing.SigningBlockError):
            apk_signing.signing_certificate(b"not an apk at all" * 4)

    def test_refuses_a_block_with_only_unknown_pairs(self):
        apk = signed_apk({0x42726577: b"\x00" * 8})
        with self.assertRaises(apk_signing.SigningBlockError):
            apk_signing.signing_certificate(apk)

    def test_checksum_is_url_safe_base64_without_padding(self):
        digest = bytes(range(250, 256)) * 5 + b"\xfb\xff"
        text = apk_signing.checksum_for_provisioning(digest)
        self.assertNotIn("=", text)
        self.assertNotIn("+", text)
        self.assertNotIn("/", text)
        self.assertEqual(base64.urlsafe_b64decode(text + "=" * (-len(text) % 4)), digest)


class ProvisioningPayloadTest(unittest.TestCase):
    CHECKSUM = apk_signing.checksum_for_provisioning(hashlib.sha256(b"fictional").digest())

    def test_no_wifi_holds_no_secret(self):
        payload = make_provisioning_qr.build_payload(self.CHECKSUM, None)
        extra = "android.app.extra."
        self.assertEqual(payload[extra + "PROVISIONING_DEVICE_ADMIN_COMPONENT_NAME"], "ua.net.svarog.kiosk/.AdminReceiver")
        self.assertEqual(
            payload[extra + "PROVISIONING_DEVICE_ADMIN_PACKAGE_DOWNLOAD_LOCATION"],
            "https://svarog.net.ua/kiosk/prometheya-kiosk.apk",
        )
        self.assertEqual(payload[extra + "PROVISIONING_DEVICE_ADMIN_SIGNATURE_CHECKSUM"], self.CHECKSUM)
        self.assertEqual(payload[extra + "PROVISIONING_LOCALE"], "uk_UA")
        self.assertEqual(payload[extra + "PROVISIONING_TIME_ZONE"], "Europe/Kyiv")
        self.assertFalse(any("WIFI" in key for key in payload))

    def test_with_wifi_names_wpa(self):
        payload = make_provisioning_qr.build_payload(self.CHECKSUM, ("Fictional-Net", "correct horse 42"))
        self.assertEqual(payload["android.app.extra.PROVISIONING_WIFI_SSID"], "Fictional-Net")
        self.assertEqual(payload["android.app.extra.PROVISIONING_WIFI_PASSWORD"], "correct horse 42")
        self.assertEqual(payload["android.app.extra.PROVISIONING_WIFI_SECURITY_TYPE"], "WPA")

    def test_refuses_a_bad_checksum_and_bad_wifi(self):
        with self.assertRaises(ValueError):
            make_provisioning_qr.build_payload("abc+/=", None)
        with self.assertRaises(ValueError):
            make_provisioning_qr.build_payload(self.CHECKSUM, ("Net", "short"))
        with self.assertRaises(ValueError):
            make_provisioning_qr.build_payload(self.CHECKSUM, ("x" * 33, "long enough pass"))

    def test_refuses_an_output_inside_a_git_work_tree(self):
        self.assertTrue(make_provisioning_qr.inside_git_work_tree(Path(__file__).resolve().parent / "qr.png"))
        self.assertTrue(make_provisioning_qr.inside_git_work_tree(check_release.REPO / "deeper" / "qr.png"))

    def test_main_refuses_a_path_in_the_repository_before_asking_anything(self):
        out = Path(__file__).resolve().parent / "never-written.png"
        code = make_provisioning_qr.main(["--apk", "missing.apk", "--no-wifi", "--out", str(out)])
        self.assertEqual(code, 1)
        self.assertFalse(out.exists())


class CheckReleaseTest(unittest.TestCase):
    def test_refuses_while_the_certificate_file_is_absent(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(check_release.Refused) as caught:
                check_release.expected_certificate(Path(tmp) / "release-cert.sha256")
            self.assertIn("has not been recorded", str(caught.exception))

    def test_the_repository_pins_the_owners_certificate(self):
        # The owner made the key on 11.12.2026 (release.md step 5); the pin is one
        # SHA-256 in hex, and expected_certificate reads it back unchanged.
        pinned = check_release.expected_certificate(check_release.CERT_FILE)
        self.assertRegex(pinned, r"^[0-9a-f]{64}$")

    def test_refuses_another_key(self):
        with tempfile.TemporaryDirectory() as tmp:
            cert = Path(tmp) / "release-cert.sha256"
            cert.write_text("ab" * 32 + "\n", encoding="utf-8")
            apk = Path(tmp) / "x.apk"
            apk.write_bytes(signed_apk({apk_signing.V2_ID: scheme_block(CERT_V2, v3=False)}))
            with self.assertRaises(check_release.Refused) as caught:
                check_release.check(apk, cert, aapt2="never-called")
            self.assertIn("another key", str(caught.exception))

    def test_parse_badging(self):
        text = "package: name='ua.net.svarog.kiosk' versionCode='7' versionName='1.0.6' platformBuildVersionName='14'\n"
        self.assertEqual(check_release.parse_badging(text), ("ua.net.svarog.kiosk", 7))
        with self.assertRaises(check_release.Refused):
            check_release.parse_badging("nothing here")

    def test_writes_the_backend_offer_beside_version_json(self):
        version = {"version_code": 3, "sha256": "ab" * 32}
        with tempfile.TemporaryDirectory() as tmp:
            front = Path(tmp) / "Frontend" / "public" / "kiosk" / "version.json"
            back = Path(tmp) / "Backend" / "data" / "kiosk_shell.json"
            check_release.write_manifests(version, "prometheya-kiosk.apk", front, back)
            self.assertEqual(json.loads(front.read_text(encoding="utf-8")), version)
            self.assertEqual(
                json.loads(back.read_text(encoding="utf-8")),
                {**version, "path": "/kiosk/prometheya-kiosk.apk"},
            )

    def test_main_writes_both_manifests(self):
        version = {"version_code": 5, "sha256": "cd" * 32}
        with tempfile.TemporaryDirectory() as tmp:
            front, back = Path(tmp) / "version.json", Path(tmp) / "kiosk_shell.json"
            argv = ["prometheya-kiosk.apk", "--version-json", str(front), "--shell-json", str(back)]
            with mock.patch.object(check_release, "check", return_value=version):
                self.assertEqual(check_release.main(argv), 0)
            self.assertEqual(json.loads(front.read_text(encoding="utf-8")), version)
            self.assertEqual(
                json.loads(back.read_text(encoding="utf-8")),
                {**version, "path": "/kiosk/prometheya-kiosk.apk"},
            )

    def test_a_changed_apk_needs_a_higher_version(self):
        committed = {"version_code": 2, "sha256": "ab" * 32}
        with tempfile.TemporaryDirectory() as tmp:
            front, back = Path(tmp) / "version.json", Path(tmp) / "kiosk_shell.json"
            argv = ["prometheya-kiosk.apk", "--version-json", str(front), "--shell-json", str(back)]
            check_release.write_manifests(committed, "prometheya-kiosk.apk", front, back)
            before = front.read_bytes(), back.read_bytes()
            for code in (2, 1):
                other = {"version_code": code, "sha256": "cd" * 32}
                with (
                    mock.patch.object(check_release, "check", return_value=other),
                    mock.patch("sys.stderr", new_callable=io.StringIO) as said,
                ):
                    self.assertEqual(check_release.main(argv), 1, code)
                self.assertIn(f"version code {code} is not higher than the committed 2", said.getvalue())
                self.assertEqual((front.read_bytes(), back.read_bytes()), before)
            # One manifest alone is enough to refuse: the two are committed together.
            front.unlink()
            with self.assertRaises(check_release.Refused):
                check_release.refuse_old_version({"version_code": 2, "sha256": "cd" * 32}, front, back)
            # The same file again, and the next version, pass.
            for version in (committed, {"version_code": 3, "sha256": "cd" * 32}):
                with mock.patch.object(check_release, "check", return_value=version):
                    self.assertEqual(check_release.main(argv), 0)
            self.assertEqual(json.loads(front.read_text(encoding="utf-8"))["version_code"], 3)

    def test_a_committed_manifest_nobody_can_read_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            for text in ("", "[]", "{}", '{"version_code": "x", "sha256": "y"}'):
                front = Path(tmp) / "version.json"
                front.write_text(text, encoding="utf-8")
                with self.assertRaises(check_release.Refused, msg=text):
                    check_release.refuse_old_version({"version_code": 9, "sha256": "cd" * 32}, front)

    def test_main_writes_neither_manifest_for_a_bad_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            front, back = Path(tmp) / "version.json", Path(tmp) / "kiosk_shell.json"
            argv = ["кіоск 1.apk", "--version-json", str(front), "--shell-json", str(back)]
            with mock.patch.object(check_release, "check", return_value={"version_code": 1, "sha256": "0" * 64}):
                self.assertEqual(check_release.main(argv), 1)
            self.assertFalse(front.exists())
            self.assertFalse(back.exists())

    def test_refuses_an_apk_name_the_shell_would_not_fetch(self):
        with tempfile.TemporaryDirectory() as tmp:
            front, back = Path(tmp) / "v.json", Path(tmp) / "s.json"
            with self.assertRaises(check_release.Refused):
                check_release.write_manifests({"version_code": 1, "sha256": "0" * 64}, "кіоск 1.apk", front, back)
            self.assertFalse(front.exists())
            self.assertFalse(back.exists())


if __name__ == "__main__":
    unittest.main()
