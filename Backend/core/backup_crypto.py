"""Authenticated encryption for the nightly database dump.

The dump is the whole factory in one file: full names, phone numbers, emails,
PIN hashes, Telegram chat ids and every hourly rate. It leaves this machine and
lands in Google Drive, so the folder ACL is the only thing standing between it
and anyone who gets at that Google account. This module removes that
single point of failure -- the bytes on Drive are useless without the passphrase.

Format (all integers big-endian)::

    magic        8 bytes   b"PRMBAK1\\n"
    salt        16 bytes   random, per file, input to scrypt
    nonce_prefix 4 bytes   random, per file
    chunk_size   4 bytes   plaintext bytes per chunk
    ---- 32-byte header, authenticated as part of every chunk's AAD ----
    repeated:  uint32 ciphertext length, then that many bytes

Each chunk is sealed with AES-256-GCM under nonce ``nonce_prefix || counter``.
The counter and an end-of-file flag go into the AAD, so reordering, dropping or
duplicating a chunk fails to open -- including truncation, because the final
chunk is the only one authenticated with the flag set.

Restore, on any machine with this file and the passphrase::

    python -m core.backup_crypto decrypt backup.sql.enc backup.sql
"""

from __future__ import annotations

import os
import struct
import sys
from pathlib import Path
from typing import BinaryIO

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

MAGIC = b"PRMBAK1\n"
HEADER_LEN = 32
SALT_LEN = 16
NONCE_PREFIX_LEN = 4
DEFAULT_CHUNK = 1 << 20  # 1 MiB of plaintext per chunk

# ~16 MiB and ~0.1 s per derivation. The cost is paid once per backup, so it can
# be far higher than a login would tolerate.
SCRYPT_N = 1 << 14
SCRYPT_R = 8
SCRYPT_P = 1

# Long enough that a stolen ciphertext is not worth a dictionary attack. The
# rest of the system never sees this value; it exists only here and in .env.
MIN_PASSPHRASE_LEN = 16


class BackupCryptoError(RuntimeError):
    """Raised for a bad passphrase, a truncated file or a foreign format."""


def _derive(passphrase: str, salt: bytes) -> bytes:
    kdf = Scrypt(salt=salt, length=32, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P)
    return kdf.derive(passphrase.encode("utf-8"))


def _aad(counter: int, final: bool) -> bytes:
    return MAGIC + struct.pack(">Q?", counter, final)


def _check_passphrase(passphrase: str | None) -> str:
    if not passphrase or len(passphrase) < MIN_PASSPHRASE_LEN:
        raise BackupCryptoError(
            f"backup passphrase must be at least {MIN_PASSPHRASE_LEN} characters"
        )
    return passphrase


def encrypt_stream(
    src: BinaryIO, dst: BinaryIO, passphrase: str, chunk_size: int = DEFAULT_CHUNK
) -> int:
    """Encrypt ``src`` into ``dst``; returns the number of ciphertext bytes written.

    Streams in fixed chunks so a multi-gigabyte dump never has to fit in memory.
    """
    _check_passphrase(passphrase)

    salt = os.urandom(SALT_LEN)
    nonce_prefix = os.urandom(NONCE_PREFIX_LEN)
    aes = AESGCM(_derive(passphrase, salt))

    header = MAGIC + salt + nonce_prefix + struct.pack(">I", chunk_size)
    assert len(header) == HEADER_LEN  # noqa: S101 — constant consistency, not input validation
    dst.write(header)
    written = len(header)

    counter = 0
    plaintext = src.read(chunk_size)
    while True:
        # Read ahead so the final chunk can be flagged as final. An empty input
        # still produces exactly one (empty, final) chunk, which is what makes
        # a zero-byte file distinguishable from a truncated one.
        nxt = src.read(chunk_size)
        final = not nxt
        nonce = nonce_prefix + struct.pack(">Q", counter)
        blob = aes.encrypt(nonce, plaintext, _aad(counter, final))
        dst.write(struct.pack(">I", len(blob)))
        dst.write(blob)
        written += 4 + len(blob)
        if final:
            break
        plaintext = nxt
        counter += 1

    return written


def decrypt_stream(src: BinaryIO, dst: BinaryIO, passphrase: str) -> int:
    """Decrypt ``src`` into ``dst``; returns the number of plaintext bytes written."""
    _check_passphrase(passphrase)

    header = src.read(HEADER_LEN)
    if len(header) < HEADER_LEN or not header.startswith(MAGIC):
        raise BackupCryptoError("not a Prometheya backup file (bad magic)")

    salt = header[8 : 8 + SALT_LEN]
    nonce_prefix = header[8 + SALT_LEN : 8 + SALT_LEN + NONCE_PREFIX_LEN]
    aes = AESGCM(_derive(passphrase, salt))

    counter = 0
    written = 0
    while True:
        raw_len = src.read(4)
        if len(raw_len) < 4:
            # Ran out of chunks without ever seeing the final flag.
            raise BackupCryptoError("backup file is truncated")
        (blob_len,) = struct.unpack(">I", raw_len)
        blob = src.read(blob_len)
        if len(blob) < blob_len:
            raise BackupCryptoError("backup file is truncated")

        nonce = nonce_prefix + struct.pack(">Q", counter)
        # Whether this is the last chunk is not stored -- it is authenticated.
        # Trying both tells us which, and a truncated file fails both.
        for final in (False, True):
            try:
                plaintext = aes.decrypt(nonce, blob, _aad(counter, final))
                break
            except InvalidTag:
                continue
        else:
            raise BackupCryptoError(
                f"wrong passphrase or corrupted backup (chunk {counter} failed authentication)"
            )

        dst.write(plaintext)
        written += len(plaintext)
        if final:
            break
        counter += 1

    return written


def encrypt_file(src_path: str, dst_path: str, passphrase: str) -> int:
    with Path(src_path).open("rb") as src, Path(dst_path).open("wb") as dst:
        return encrypt_stream(src, dst, passphrase)


def decrypt_file(src_path: str, dst_path: str, passphrase: str) -> int:
    with Path(src_path).open("rb") as src, Path(dst_path).open("wb") as dst:
        return decrypt_stream(src, dst, passphrase)


def _main(argv: list[str]) -> int:
    """Restore CLI. An encrypted backup nobody can open is worse than no backup."""
    if len(argv) != 4 or argv[1] not in ("encrypt", "decrypt"):
        print(__doc__)
        print("usage: python -m core.backup_crypto {encrypt|decrypt} <in> <out>")
        print("passphrase is read from BACKUP_ENCRYPTION_KEY")
        return 2

    passphrase = os.getenv("BACKUP_ENCRYPTION_KEY")
    if not passphrase:
        print("BACKUP_ENCRYPTION_KEY is not set", file=sys.stderr)
        return 2

    action = encrypt_file if argv[1] == "encrypt" else decrypt_file
    try:
        n = action(argv[2], argv[3], passphrase)
    except BackupCryptoError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    print(f"{argv[1]}ed {n} bytes -> {argv[3]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(_main(sys.argv))
