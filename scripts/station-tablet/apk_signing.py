"""Read the signing certificate out of an APK's own signing block, in plain Python.

P-154 D3: the provisioning picture carries the SHA-256 of the signing
certificate, and the laptop that makes it has no JDK. An APK signed with
scheme v2 or v3 keeps its certificates in the «APK Signing Block» just before
the ZIP central directory; this reads the first signer's first certificate
from the v3 block when there is one, else from the v2 block. A v1-only
(JAR-signed) APK is refused: the shell is never signed that way.

    python scripts/station-tablet/apk_signing.py some.apk
    # prints the certificate's SHA-256 as hex and as URL-safe base64 without padding
"""

from __future__ import annotations

import base64
import hashlib
import struct
import sys
from pathlib import Path

EOCD_MAGIC = 0x06054B50
BLOCK_MAGIC = b"APK Sig Block 42"
V2_ID = 0x7109871A
V3_ID = 0xF05368C0
# The end-of-central-directory record is 22 bytes plus a comment of at most 65535.
EOCD_MIN = 22
EOCD_SEARCH = EOCD_MIN + 0xFFFF


class SigningBlockError(ValueError):
    """The file is not an APK signed with scheme v2 or v3, or its block is malformed."""


def _central_directory_offset(data: bytes) -> int:
    start = max(0, len(data) - EOCD_SEARCH)
    pos = len(data) - EOCD_MIN
    while pos >= start:
        if struct.unpack_from("<I", data, pos)[0] == EOCD_MAGIC:
            comment_len = struct.unpack_from("<H", data, pos + 20)[0]
            if pos + EOCD_MIN + comment_len == len(data):
                return struct.unpack_from("<I", data, pos + 16)[0]
        pos -= 1
    raise SigningBlockError("no ZIP end-of-central-directory record: not an APK")


def signing_block_pairs(data: bytes) -> dict[int, bytes]:
    """The ID-value pairs of the APK Signing Block, keyed by ID."""
    cd = _central_directory_offset(data)
    if cd < 32 or data[cd - 16 : cd] != BLOCK_MAGIC:
        raise SigningBlockError("no APK Signing Block: the APK is unsigned or signed with v1 only")
    size = struct.unpack_from("<Q", data, cd - 24)[0]
    begin = cd - size - 8
    if begin < 0 or struct.unpack_from("<Q", data, begin)[0] != size:
        raise SigningBlockError("the APK Signing Block's two sizes disagree")
    pairs: dict[int, bytes] = {}
    pos, end = begin + 8, cd - 24
    while pos < end:
        if pos + 12 > end:
            raise SigningBlockError("a truncated pair in the APK Signing Block")
        length = struct.unpack_from("<Q", data, pos)[0]
        if length < 4 or pos + 8 + length > end:
            raise SigningBlockError("a pair runs past the APK Signing Block")
        pair_id = struct.unpack_from("<I", data, pos + 8)[0]
        pairs[pair_id] = data[pos + 12 : pos + 8 + length]
        pos += 8 + length
    return pairs


def _prefixed(buf: bytes, pos: int) -> tuple[bytes, int]:
    if pos + 4 > len(buf):
        raise SigningBlockError("a truncated length prefix")
    length = struct.unpack_from("<I", buf, pos)[0]
    if pos + 4 + length > len(buf):
        raise SigningBlockError("a length-prefixed field runs past its parent")
    return buf[pos + 4 : pos + 4 + length], pos + 4 + length


def _first_certificate(scheme_block: bytes) -> bytes:
    # signers: a length-prefixed sequence of length-prefixed signers.
    signers, _ = _prefixed(scheme_block, 0)
    signer, _ = _prefixed(signers, 0)
    # A signer (v2 and v3 alike) starts with its length-prefixed signed data.
    signed_data, _ = _prefixed(signer, 0)
    # Signed data: digests, then certificates, each a length-prefixed sequence.
    _digests, pos = _prefixed(signed_data, 0)
    certificates, _ = _prefixed(signed_data, pos)
    certificate, _ = _prefixed(certificates, 0)
    if not certificate:
        raise SigningBlockError("the signer carries no certificate")
    return certificate


def signing_certificate(data: bytes) -> bytes:
    """The DER of the signing certificate: v3's first signer when present, else v2's."""
    pairs = signing_block_pairs(data)
    for scheme in (V3_ID, V2_ID):
        if scheme in pairs:
            return _first_certificate(pairs[scheme])
    raise SigningBlockError("the APK Signing Block holds neither a v2 nor a v3 signature")


def certificate_sha256(data: bytes) -> bytes:
    return hashlib.sha256(signing_certificate(data)).digest()


def checksum_for_provisioning(digest: bytes) -> str:
    """`PROVISIONING_DEVICE_ADMIN_SIGNATURE_CHECKSUM`: URL-safe base64, no padding."""
    return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: apk_signing.py <file.apk>", file=sys.stderr)
        return 2
    try:
        digest = certificate_sha256(Path(argv[1]).read_bytes())
    except (OSError, SigningBlockError) as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 1
    print(f"sha256 {digest.hex()}")
    print(f"checksum {checksum_for_provisioning(digest)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
