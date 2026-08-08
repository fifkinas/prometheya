"""Tests for the nightly dump's encryption layer.

A backup format is worth testing precisely because nobody exercises it until the
day the database is gone. Round-tripping is the least of it -- the tests that
matter here are the ones that prove a damaged or truncated file is *rejected*
rather than silently restored as a partial database.
"""

import io
import struct

import pytest

from core.backup_crypto import (
    HEADER_LEN,
    MAGIC,
    BackupCryptoError,
    decrypt_stream,
    encrypt_stream,
)

KEY = "correct-horse-battery-staple-0001"
OTHER_KEY = "correct-horse-battery-staple-0002"


def seal(data: bytes, key: str = KEY, chunk_size: int = 16) -> bytes:
    out = io.BytesIO()
    encrypt_stream(io.BytesIO(data), out, key, chunk_size=chunk_size)
    return out.getvalue()


def open_(blob: bytes, key: str = KEY) -> bytes:
    out = io.BytesIO()
    decrypt_stream(io.BytesIO(blob), out, key)
    return out.getvalue()


def split_chunks(blob: bytes) -> tuple[bytes, list[bytes]]:
    """Header plus the raw length-prefixed chunks, for tests that damage a file."""
    header, body = blob[:HEADER_LEN], blob[HEADER_LEN:]
    chunks, i = [], 0
    while i < len(body):
        (n,) = struct.unpack(">I", body[i:i + 4])
        chunks.append(body[i:i + 4 + n])
        i += 4 + n
    return header, chunks


@pytest.mark.parametrize(
    "payload",
    [
        b"",
        b"short",
        b"exactly-16-bytes",
        b"CREATE TABLE workers (id serial primary key);\n" * 500,
    ],
    ids=["empty", "shorter-than-chunk", "exactly-one-chunk", "many-chunks"],
)
def test_round_trip(payload):
    assert open_(seal(payload)) == payload


def test_output_does_not_contain_the_plaintext():
    # The whole point. A dump full of full names must not be greppable on Drive.
    secret = "Іваненко Іван Іванович;+380971234567;hourly_rate=95.50".encode("utf-8")
    assert secret not in seal(secret)


def test_header_is_self_describing():
    blob = seal(b"data")
    assert blob.startswith(MAGIC)


def test_wrong_passphrase_is_rejected():
    blob = seal(b"payroll")
    with pytest.raises(BackupCryptoError, match="passphrase|authentication"):
        open_(blob, OTHER_KEY)


def test_flipped_byte_is_rejected():
    blob = bytearray(seal(b"x" * 100))
    blob[-1] ^= 0x01
    with pytest.raises(BackupCryptoError):
        open_(bytes(blob))


def test_truncation_is_rejected():
    """Dropping trailing chunks must not yield a shorter, plausible database.

    This is the failure that a plain per-chunk MAC would miss: every remaining
    chunk is individually valid. Only the end-of-file flag in the AAD makes the
    new last chunk detectably not-the-last.
    """
    header, chunks = split_chunks(seal(b"y" * 200))
    assert len(chunks) > 2, "test needs a multi-chunk file to be meaningful"

    with pytest.raises(BackupCryptoError, match="truncated"):
        open_(header + b"".join(chunks[:-1]))


def test_reordering_chunks_is_rejected():
    header, chunks = split_chunks(seal(b"z" * 200))
    swapped = [chunks[1], chunks[0], *chunks[2:]]
    with pytest.raises(BackupCryptoError):
        open_(header + b"".join(swapped))


def test_foreign_file_is_rejected():
    with pytest.raises(BackupCryptoError, match="magic"):
        open_(b"-- PostgreSQL database dump\nCREATE TABLE ...")


def test_short_passphrase_is_refused_before_anything_is_written():
    # Refusing at encrypt time is what stops a weak key from ever producing a
    # file that looks encrypted.
    with pytest.raises(BackupCryptoError, match="at least"):
        seal(b"data", key="short")


def test_every_file_uses_a_fresh_salt_and_nonce():
    # Identical plaintext under the same key must not produce identical bytes;
    # nightly dumps differ by very little, and a repeated nonce under AES-GCM
    # leaks the difference between them.
    assert seal(b"same input") != seal(b"same input")
