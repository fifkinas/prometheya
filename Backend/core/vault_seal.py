"""A seal the primary can close and never open: the password vault's copies («В-32»).

The vault's copy (services/vault_backup.py) is the vault's whole server side:
the key that signs every login, the master-password hashes, the TOTP secrets.
The machine that makes the copy is the plant's server, so the copy must leave
it in a form that server cannot read back -- sealing with BACKUP_ENCRYPTION_KEY
would not do, the backend holds that key. So the seal is to a PUBLIC key: the
private half is generated on the warm standby, which is the one place a copy is
opened, and never copied to the primary.

The construction is X25519 ephemeral-static: every file gets a fresh key pair,
its public half travels in the header, and the shared secret with the
standby's public key goes through HKDF-SHA256 to one AES-256-GCM key. The body
is the chunked stream core/backup_crypto.py uses for the dump -- 1 MiB of
plaintext per chunk, nonce ``prefix || counter``, the counter and an
end-of-file flag in each chunk's AAD -- so a flipped byte, a dropped, reordered
or repeated chunk, and a file cut short all refuse to open.

Format (all integers big-endian)::

    magic         8 bytes   b"PRMVLT1\\n"
    ephemeral    32 bytes   the file's own X25519 public key
    key_id        8 bytes   sha256 of the recipient's public key, first 8 bytes
    nonce_prefix  4 bytes   random, per file
    chunk_size    4 bytes   plaintext bytes per chunk
    ---- 56-byte header, part of every chunk's AAD ----
    repeated:  uint32 ciphertext length, then that many bytes

The key files: ``vault_backup.pub`` is one line, the raw 32-byte public key in
base64 (what the GitHub Variable VAULT_BACKUP_PUBLIC_KEY holds);
``vault_backup.key`` is the private key as unencrypted PKCS#8 PEM, mode 0600.

The signature («И-5a-fix-2»). A seal says who may OPEN a copy, not who MADE
it: anyone holding the public key (a GitHub Variable) can seal a copy the
standby would open. So the sidecar also signs every copy with an Ed25519 key
of its own (``vault_sign.key``, made on its first run in a volume only the
sidecar mounts) and publishes the public half as ``sign.pub`` beside the
copies. Beside each copy lies ``<name>.sig``, two ASCII lines: the copy's
file name, then the base64 Ed25519 signature over ``sha256(file bytes) ||
name``. The standby pins the first ``sign.pub`` it sees and refuses a copy
signed by any other key. The fingerprint of a signing key is the sha256 of
its raw 32 bytes, the first 16 hex digits -- what the nightly message and
the «Доступи» entry carry.

This module is standalone: the standard library and ``cryptography``, nothing
else (tests/test_standby_scripts.py parses its imports). The standby runs a
byte-identical copy, ``scripts/standby/vault_seal.py``, with its own python3
-- never the primary's image, which would put the standby's key in the hands
of whoever controls the primary.

    python -m core.vault_seal keygen [--dir DIR]
    python -m core.vault_seal seal IN OUT --pub vault_backup.pub
    python -m core.vault_seal open IN OUT --key vault_backup.key
    python -m core.vault_seal verify FILE SIG --pub sign.pub    # prints the signed name
    python -m core.vault_seal fingerprint sign.pub
    python3 vault_seal.py ...                                   # the standby's copy

IN and OUT may be ``-`` for stdin and stdout. Exit 0: done. Exit 1: refused (a
wrong key, a damaged or cut file, a foreign format, a signature that does not
hold) -- one line on stderr, and a named OUT file is not left behind. Exit 2:
the arguments are wrong.
"""

from __future__ import annotations

import argparse
import base64
import binascii
import contextlib
import hashlib
import os
import re
import struct
import sys
from collections.abc import Callable
from pathlib import Path
from typing import IO, BinaryIO

from cryptography.exceptions import InvalidSignature, InvalidTag
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

MAGIC = b"PRMVLT1\n"
PUBLIC_LEN = 32
KEY_ID_LEN = 8
NONCE_PREFIX_LEN = 4
HEADER_LEN = len(MAGIC) + PUBLIC_LEN + KEY_ID_LEN + NONCE_PREFIX_LEN + 4
DEFAULT_CHUNK = 1 << 20  # 1 MiB of plaintext per chunk, as the dump's
# Larger than any chunk this module writes; a header asking for more is not ours.
MAX_CHUNK = 64 << 20
HKDF_INFO = b"prometheya-vault-seal-v1"

KEY_FILE = "vault_backup.key"
PUB_FILE = "vault_backup.pub"

# The signing key («И-5a-fix-2»): the sidecar's private half in its own
# volume, the public half beside the copies, the signature beside each copy.
SIGN_KEY_FILE = "vault_sign.key"
SIGN_PUB_FILE = "sign.pub"
SIG_SUFFIX = ".sig"
# A signed name is a plain file name: no path, no newline, nothing to escape.
SIGNED_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}")
FINGERPRINT_HEX = 16
# A .sig is two short lines; anything longer is not one of ours.
MAX_SIG_BYTES = 1024


class VaultSealError(RuntimeError):
    """A file that will not open: a wrong key, damage, truncation or a foreign format."""


def _raw_public(key: X25519PublicKey) -> bytes:
    return key.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)


def key_id(public: X25519PublicKey) -> bytes:
    """Which public key a file was sealed to, without naming the key itself."""
    return hashlib.sha256(_raw_public(public)).digest()[:KEY_ID_LEN]


def _derive(shared: bytes, ephemeral: bytes, recipient: bytes) -> bytes:
    # Both public keys as the salt: the key is bound to this file's ephemeral
    # and to the recipient it was meant for.
    hkdf = HKDF(algorithm=hashes.SHA256(), length=32, salt=ephemeral + recipient, info=HKDF_INFO)
    return hkdf.derive(shared)


def _aad(header: bytes, counter: int, final: bool) -> bytes:
    return header + struct.pack(">Q?", counter, final)


# --- the key files -------------------------------------------------------------


def load_public(text: str) -> X25519PublicKey:
    """The public key from a .pub file's text (or the Variable's value)."""
    try:
        raw = base64.b64decode("".join(text.split()), validate=True)
    except (binascii.Error, ValueError) as exc:
        raise VaultSealError("публічний ключ копій сховища — не base64") from exc
    if len(raw) != PUBLIC_LEN:
        raise VaultSealError(
            f"публічний ключ копій сховища має {len(raw)} байтів замість {PUBLIC_LEN}"
        )
    return X25519PublicKey.from_public_bytes(raw)


def load_private(pem: bytes) -> X25519PrivateKey:
    try:
        key = serialization.load_pem_private_key(pem, password=None)
    except (ValueError, TypeError) as exc:
        raise VaultSealError("приватний ключ копій сховища не читається") from exc
    if not isinstance(key, X25519PrivateKey):
        raise VaultSealError("приватний ключ копій сховища — не X25519")
    return key


def public_text(public: X25519PublicKey) -> str:
    return base64.b64encode(_raw_public(public)).decode("ascii")


def keygen(directory: Path) -> tuple[Path, Path]:
    """A new pair in DIRECTORY: the key 0600, the public line 0644. Never overwrites."""
    private = X25519PrivateKey.generate()
    key_path, pub_path = directory / KEY_FILE, directory / PUB_FILE
    for path in (key_path, pub_path):
        if path.exists():
            raise VaultSealError(f"{path} уже існує — старий ключ не перезаписується")
    pem = private.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    # O_EXCL: two keygens racing never share one file; the mode is set at
    # creation, so the key is never readable by others for an instant.
    fd = os.open(key_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as out:
        out.write(pem)
    fd = os.open(pub_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    with os.fdopen(fd, "w", encoding="ascii", newline="\n") as out:
        out.write(public_text(private.public_key()) + "\n")
    return key_path, pub_path


# --- the stream ----------------------------------------------------------------


def seal_stream(
    src: IO[bytes], dst: BinaryIO, recipient: X25519PublicKey, chunk_size: int = DEFAULT_CHUNK
) -> int:
    """Seal SRC to RECIPIENT into DST; returns the number of bytes written."""
    ephemeral = X25519PrivateKey.generate()
    ephemeral_raw = _raw_public(ephemeral.public_key())
    aes = AESGCM(_derive(ephemeral.exchange(recipient), ephemeral_raw, _raw_public(recipient)))
    nonce_prefix = os.urandom(NONCE_PREFIX_LEN)
    header = (
        MAGIC + ephemeral_raw + key_id(recipient) + nonce_prefix + struct.pack(">I", chunk_size)
    )
    assert len(header) == HEADER_LEN  # noqa: S101 — constant consistency, not input validation
    dst.write(header)
    written = len(header)

    counter = 0
    plaintext = src.read(chunk_size)
    while True:
        # Read ahead so the last chunk is flagged as last; an empty input is one
        # empty final chunk, never a file that looks cut off.
        following = src.read(chunk_size)
        final = not following
        nonce = nonce_prefix + struct.pack(">Q", counter)
        blob = aes.encrypt(nonce, plaintext, _aad(header, counter, final))
        dst.write(struct.pack(">I", len(blob)))
        dst.write(blob)
        written += 4 + len(blob)
        if final:
            return written
        plaintext = following
        counter += 1


def open_stream(src: BinaryIO, dst: BinaryIO, private: X25519PrivateKey) -> int:
    """Open SRC with PRIVATE into DST; returns the number of plaintext bytes written."""
    header = src.read(HEADER_LEN)
    if len(header) < HEADER_LEN or not header.startswith(MAGIC):
        raise VaultSealError("це не запечатана копія сховища (чужий формат)")
    at = len(MAGIC)
    ephemeral_raw = header[at : at + PUBLIC_LEN]
    at += PUBLIC_LEN
    sealed_to = header[at : at + KEY_ID_LEN]
    at += KEY_ID_LEN
    nonce_prefix = header[at : at + NONCE_PREFIX_LEN]
    (chunk_size,) = struct.unpack(">I", header[-4:])
    if not 0 < chunk_size <= MAX_CHUNK:
        raise VaultSealError("заголовок копії сховища пошкоджено")
    recipient = private.public_key()
    if sealed_to != key_id(recipient):
        raise VaultSealError("копію запечатано іншим ключем — цей приватний ключ її не відкриє")
    try:
        shared = private.exchange(X25519PublicKey.from_public_bytes(ephemeral_raw))
    except ValueError as exc:
        raise VaultSealError("заголовок копії сховища пошкоджено") from exc
    aes = AESGCM(_derive(shared, ephemeral_raw, _raw_public(recipient)))

    counter = 0
    written = 0
    limit = chunk_size + 16
    while True:
        raw_len = src.read(4)
        if len(raw_len) < 4:
            # Ran out of chunks without ever seeing the final flag.
            raise VaultSealError("копію сховища обрізано")
        (blob_len,) = struct.unpack(">I", raw_len)
        if blob_len > limit:
            raise VaultSealError(f"копію сховища пошкоджено (частина {counter})")
        blob = src.read(blob_len)
        if len(blob) < blob_len:
            raise VaultSealError("копію сховища обрізано")
        nonce = nonce_prefix + struct.pack(">Q", counter)
        # Whether this chunk is the last is authenticated, not stored.
        for final in (False, True):
            try:
                plaintext = aes.decrypt(nonce, blob, _aad(header, counter, final))
                break
            except InvalidTag:
                continue
        else:
            raise VaultSealError(f"копію сховища пошкоджено (частина {counter} не автентична)")
        dst.write(plaintext)
        written += len(plaintext)
        if final:
            if src.read(1):
                raise VaultSealError("після кінця копії сховища є зайві дані")
            return written
        counter += 1


# --- files ---------------------------------------------------------------------


def _run_to(out: str, work: Callable[[BinaryIO, BinaryIO], int], src: BinaryIO) -> int:
    """WORK(src, dst) into OUT; a named OUT is written beside and renamed only on success."""
    if out == "-":
        result = work(src, sys.stdout.buffer)
        sys.stdout.buffer.flush()
        return result
    target = Path(out)
    partial = target.with_name(target.name + ".partial")
    fd = os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "wb") as dst:
            result = work(src, dst)
        partial.replace(target)
    except BaseException:
        partial.unlink(missing_ok=True)
        raise
    return result


def seal_file(src: str, out: str, recipient: X25519PublicKey) -> int:
    def work(source: BinaryIO, dst: BinaryIO) -> int:
        return seal_stream(source, dst, recipient)

    if src == "-":
        return _run_to(out, work, sys.stdin.buffer)
    with Path(src).open("rb") as source:
        return _run_to(out, work, source)


def open_file(src: str, out: str, private: X25519PrivateKey) -> int:
    def work(source: BinaryIO, dst: BinaryIO) -> int:
        return open_stream(source, dst, private)

    if src == "-":
        return _run_to(out, work, sys.stdin.buffer)
    with Path(src).open("rb") as source:
        return _run_to(out, work, source)


# --- the signature («И-5a-fix-2») ----------------------------------------------


def _raw_sign_public(key: Ed25519PublicKey) -> bytes:
    return key.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)


def sign_public_text(public: Ed25519PublicKey) -> str:
    """The signing key's public half as ``sign.pub`` holds it: one base64 line."""
    return base64.b64encode(_raw_sign_public(public)).decode("ascii")


def load_sign_public(text: str) -> Ed25519PublicKey:
    try:
        raw = base64.b64decode("".join(text.split()), validate=True)
    except (binascii.Error, ValueError) as exc:
        raise VaultSealError("ключ підпису копій сховища — не base64") from exc
    if len(raw) != PUBLIC_LEN:
        raise VaultSealError(
            f"ключ підпису копій сховища має {len(raw)} байтів замість {PUBLIC_LEN}"
        )
    return Ed25519PublicKey.from_public_bytes(raw)


def load_sign_private(pem: bytes) -> Ed25519PrivateKey:
    try:
        key = serialization.load_pem_private_key(pem, password=None)
    except (ValueError, TypeError) as exc:
        raise VaultSealError("закритий ключ підпису копій сховища не читається") from exc
    if not isinstance(key, Ed25519PrivateKey):
        raise VaultSealError("закритий ключ підпису копій сховища — не Ed25519")
    return key


def fingerprint(public: Ed25519PublicKey) -> str:
    """sha256 of the raw public key, the first 16 hex digits: what people compare."""
    return hashlib.sha256(_raw_sign_public(public)).hexdigest()[:FINGERPRINT_HEX]


def ensure_sign_key(directory: Path) -> Ed25519PrivateKey:
    """The signing key in DIRECTORY, made on the first call (0600) and read after.

    Two first calls racing (the night's daemon and serve.sh's on-demand copy)
    end with one key: each writes its own partial file and links it into
    place, and the link fails for whoever comes second, who then reads the
    winner's. The key is never overwritten.
    """
    path = directory / SIGN_KEY_FILE
    if not path.exists():
        pem = Ed25519PrivateKey.generate().private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        partial = directory / f".{SIGN_KEY_FILE}.{os.getpid()}.partial"
        fd = os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            with os.fdopen(fd, "wb") as out:
                out.write(pem)
            # The loser of a race keeps the winner's key.
            with contextlib.suppress(FileExistsError):
                os.link(partial, path)
        finally:
            partial.unlink(missing_ok=True)
    return load_sign_private(path.read_bytes())


def file_digest(path: Path) -> bytes:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1 << 20):
            digest.update(chunk)
    return digest.digest()


def _signed_message(digest: bytes, name: str) -> bytes:
    if SIGNED_NAME.fullmatch(name) is None:
        raise VaultSealError(f"ім'я копії для підпису недопустиме: {name!r}")
    return digest + name.encode("ascii")


def sign(private: Ed25519PrivateKey, digest: bytes, name: str) -> bytes:
    """The Ed25519 signature over ``sha256(file bytes) || name``."""
    return private.sign(_signed_message(digest, name))


def verify(public: Ed25519PublicKey, signature: bytes, digest: bytes, name: str) -> None:
    try:
        public.verify(signature, _signed_message(digest, name))
    except InvalidSignature as exc:
        raise VaultSealError(
            f"підпис копії {name} не збігається з ключем підпису {fingerprint(public)}"
        ) from exc


def signature_text(name: str, signature: bytes) -> str:
    """A .sig file's text: the signed name, then the signature in base64."""
    return f"{name}\n{base64.b64encode(signature).decode('ascii')}\n"


def parse_signature(text: str) -> tuple[str, bytes]:
    lines = text.splitlines()
    if len(lines) != 2 or SIGNED_NAME.fullmatch(lines[0]) is None:
        raise VaultSealError("файл підпису копії сховища пошкоджено")
    try:
        signature = base64.b64decode(lines[1], validate=True)
    except (binascii.Error, ValueError) as exc:
        raise VaultSealError("файл підпису копії сховища пошкоджено") from exc
    if len(signature) != 64:
        raise VaultSealError("файл підпису копії сховища пошкоджено")
    return lines[0], signature


def sign_file(path: Path, private: Ed25519PrivateKey) -> Path:
    """``<path>.sig`` beside PATH, signed under PATH's own name; written whole or not at all."""
    text = signature_text(path.name, sign(private, file_digest(path), path.name))
    target = path.with_name(path.name + SIG_SUFFIX)
    partial = path.with_name(f".{target.name}.partial")
    fd = os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o644)
    try:
        with os.fdopen(fd, "w", encoding="ascii", newline="\n") as out:
            out.write(text)
        partial.replace(target)
    except BaseException:
        partial.unlink(missing_ok=True)
        raise
    return target


def verify_file(path: Path, sig_path: Path, public: Ed25519PublicKey) -> str:
    """The name PATH was signed under, once its signature holds; raises otherwise.

    The name is the copy's name on the box that made it: in the standby's
    bundle the file travels as ``vault-data.enc``, so the caller is told which
    copy it was, not asked to guess.
    """
    if sig_path.stat().st_size > MAX_SIG_BYTES:
        raise VaultSealError("файл підпису копії сховища пошкоджено")
    name, signature = parse_signature(sig_path.read_text(encoding="ascii", errors="replace"))
    verify(public, signature, file_digest(path), name)
    return name


def _main(argv: list[str] | None = None) -> int:
    # The refusals are Ukrainian; a Windows pipe's code page would mangle them.
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", newline="\n")
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    gen = commands.add_parser("keygen", help="a new key pair: vault_backup.key + vault_backup.pub")
    gen.add_argument("--dir", default=".")
    seal = commands.add_parser("seal", help="seal IN to the public key into OUT")
    seal.add_argument("src")
    seal.add_argument("out")
    seal.add_argument("--pub", required=True)
    opener = commands.add_parser("open", help="open IN with the private key into OUT")
    opener.add_argument("src")
    opener.add_argument("out")
    opener.add_argument("--key", required=True)
    checker = commands.add_parser("verify", help="check FILE's signature SIG against a sign.pub")
    checker.add_argument("src")
    checker.add_argument("sig")
    checker.add_argument("--pub", required=True)
    printer = commands.add_parser("fingerprint", help="the fingerprint of a sign.pub")
    printer.add_argument("pub")
    args = parser.parse_args(argv)

    try:
        if args.command == "verify":
            public = load_sign_public(Path(args.pub).read_text(encoding="ascii"))
            name = verify_file(Path(args.src), Path(args.sig), public)
            sys.stdout.write(f"{name}\n")
            return 0
        if args.command == "fingerprint":
            public = load_sign_public(Path(args.pub).read_text(encoding="ascii"))
            sys.stdout.write(f"{fingerprint(public)}\n")
            return 0
        if args.command == "keygen":
            key_path, pub_path = keygen(Path(args.dir))
            sys.stdout.write(
                f"закритий ключ: {key_path} (0600; лише на цьому боксі й в офлайн-копії)\n"
            )
            sys.stdout.write(
                f"відкритий ключ: {pub_path} — у GitHub Variable VAULT_BACKUP_PUBLIC_KEY\n"
            )
            return 0
        if args.command == "seal":
            recipient = load_public(Path(args.pub).read_text(encoding="ascii"))
            n = seal_file(args.src, args.out, recipient)
        else:
            private = load_private(Path(args.key).read_bytes())
            n = open_file(args.src, args.out, private)
    except VaultSealError as exc:
        sys.stderr.write(f"помилка: {exc}\n")
        return 1
    except (OSError, UnicodeDecodeError) as exc:
        sys.stderr.write(f"помилка: {exc}\n")
        return 1
    sys.stderr.write(f"{args.command}: {n} байтів\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
