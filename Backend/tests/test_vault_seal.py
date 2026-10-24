"""The vault copies' seal («В-32»): what the primary closes, only the standby's key opens.

`core/vault_seal.py` seals to a public key, so the box that makes the copy
cannot read it back. Every key here is generated inside the test, in tmp_path.
"""

import base64
import hashlib
import io
import os
import subprocess
import sys
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey

from core import vault_seal

BACKEND = Path(__file__).resolve().parents[1]
# More than three chunks, so the final-chunk flag and the chunk order matter.
PLAIN = os.urandom(3 * 1024 + 17)
CHUNK = 1024


def _sealed(private: X25519PrivateKey, plain: bytes = PLAIN) -> bytes:
    out = io.BytesIO()
    vault_seal.seal_stream(io.BytesIO(plain), out, private.public_key(), chunk_size=CHUNK)
    return out.getvalue()


def _open(private: X25519PrivateKey, sealed: bytes) -> bytes:
    out = io.BytesIO()
    vault_seal.open_stream(io.BytesIO(sealed), out, private)
    return out.getvalue()


def test_a_sealed_copy_opens_with_its_key():
    private = X25519PrivateKey.generate()
    sealed = _sealed(private)
    assert sealed.startswith(vault_seal.MAGIC)
    assert PLAIN not in sealed
    assert _open(private, sealed) == PLAIN


def test_an_empty_copy_still_round_trips():
    private = X25519PrivateKey.generate()
    assert _open(private, _sealed(private, b"")) == b""


def test_two_seals_of_one_copy_differ():
    """A fresh ephemeral key and nonce per file: nothing repeats across nights."""
    private = X25519PrivateKey.generate()
    assert _sealed(private) != _sealed(private)


@pytest.mark.parametrize(
    "where", [10, vault_seal.HEADER_LEN + 2, -1], ids=["header", "body", "tag"]
)
def test_one_flipped_byte_is_refused(where: int):
    private = X25519PrivateKey.generate()
    sealed = bytearray(_sealed(private))
    sealed[where] ^= 0x01
    with pytest.raises(vault_seal.VaultSealError):
        _open(private, bytes(sealed))


def test_a_cut_copy_is_refused():
    private = X25519PrivateKey.generate()
    sealed = _sealed(private)
    # Cut at a chunk boundary: every chunk that is there is genuine.
    one_chunk = vault_seal.HEADER_LEN + 4 + CHUNK + 16
    for cut in (one_chunk, len(sealed) - 1, vault_seal.HEADER_LEN):
        with pytest.raises(vault_seal.VaultSealError, match=r"обрізано|пошкоджено"):
            _open(private, sealed[:cut])


def test_bytes_after_the_end_are_refused():
    private = X25519PrivateKey.generate()
    with pytest.raises(vault_seal.VaultSealError, match="зайві дані"):
        _open(private, _sealed(private) + b"x")


def test_the_wrong_key_is_refused():
    with pytest.raises(vault_seal.VaultSealError, match="іншим ключем"):
        _open(X25519PrivateKey.generate(), _sealed(X25519PrivateKey.generate()))


def test_a_copy_sealed_to_a_foreign_key_with_our_id_still_fails():
    """The key id is a hint, not the lock: a forged id meets the AEAD."""
    ours = X25519PrivateKey.generate()
    sealed = bytearray(_sealed(X25519PrivateKey.generate()))
    at = len(vault_seal.MAGIC) + vault_seal.PUBLIC_LEN
    sealed[at : at + vault_seal.KEY_ID_LEN] = vault_seal.key_id(ours.public_key())
    with pytest.raises(vault_seal.VaultSealError, match="не автентична"):
        _open(ours, bytes(sealed))


def test_a_foreign_format_is_refused():
    private = X25519PrivateKey.generate()
    with pytest.raises(vault_seal.VaultSealError, match="чужий формат"):
        _open(private, b"PRMBAK1\n" + bytes(80))


def test_keygen_writes_a_closed_key_and_a_public_line(tmp_path: Path):
    key_path, pub_path = vault_seal.keygen(tmp_path)
    if sys.platform != "win32":
        assert key_path.stat().st_mode & 0o777 == 0o600
        assert pub_path.stat().st_mode & 0o777 == 0o644
    line = pub_path.read_text(encoding="ascii")
    assert line.endswith("\n") and len(line.strip()) == 44
    private = vault_seal.load_private(key_path.read_bytes())
    public = vault_seal.load_public(line)
    sealed = io.BytesIO()
    vault_seal.seal_stream(io.BytesIO(PLAIN), sealed, public)
    assert _open(private, sealed.getvalue()) == PLAIN


def test_keygen_never_overwrites_a_key(tmp_path: Path):
    key_path, _ = vault_seal.keygen(tmp_path)
    before = key_path.read_bytes()
    with pytest.raises(vault_seal.VaultSealError, match="уже існує"):
        vault_seal.keygen(tmp_path)
    assert key_path.read_bytes() == before


@pytest.mark.parametrize("text", ["", "not base64!", "AAAA"], ids=["empty", "junk", "short"])
def test_a_bad_public_key_is_refused(text: str):
    with pytest.raises(vault_seal.VaultSealError):
        vault_seal.load_public(text)


def _cli(*args: str, stdin: bytes | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(  # noqa: S603 — this interpreter, our own module
        [sys.executable, "-m", "core.vault_seal", *args],
        capture_output=True,
        cwd=BACKEND,
        input=stdin,
        timeout=60,
    )


def test_the_command_round_trips_files_and_pipes(tmp_path: Path):
    assert _cli("keygen", "--dir", str(tmp_path)).returncode == 0
    plain = tmp_path / "copy.tar"
    plain.write_bytes(PLAIN)
    sealed = tmp_path / "copy.enc"
    pub = str(tmp_path / vault_seal.PUB_FILE)
    key = str(tmp_path / vault_seal.KEY_FILE)
    assert _cli("seal", str(plain), str(sealed), "--pub", pub).returncode == 0
    opened = _cli("open", "-", "-", "--key", key, stdin=sealed.read_bytes())
    assert opened.returncode == 0, opened.stderr
    assert opened.stdout == PLAIN


def test_the_command_refuses_and_leaves_no_file(tmp_path: Path):
    assert _cli("keygen", "--dir", str(tmp_path / "a")).returncode != 0  # no such folder
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    assert _cli("keygen", "--dir", str(tmp_path / "a")).returncode == 0
    assert _cli("keygen", "--dir", str(tmp_path / "b")).returncode == 0
    plain = tmp_path / "copy.tar"
    plain.write_bytes(PLAIN)
    sealed = tmp_path / "copy.enc"
    assert (
        _cli("seal", str(plain), str(sealed), "--pub", str(tmp_path / "a" / "vault_backup.pub"))
    ).returncode == 0
    target = tmp_path / "opened.tar"
    done = _cli("open", str(sealed), str(target), "--key", str(tmp_path / "b" / "vault_backup.key"))
    assert done.returncode == 1
    assert "іншим ключем" in done.stderr.decode("utf-8")
    assert not target.exists()
    assert not list(tmp_path.glob("*.partial"))


# --- the signature («И-5a-fix-2») ----------------------------------------------


def _signed_copy(tmp_path: Path, name: str = "vault_20261024-0220.full.enc") -> tuple[Path, Path]:
    """A sealed-looking file and its .sig, signed by a key made here; returns (file, key dir)."""
    keys = tmp_path / "sign"
    keys.mkdir()
    copy = tmp_path / name
    copy.write_bytes(PLAIN)
    vault_seal.sign_file(copy, vault_seal.ensure_sign_key(keys))
    return copy, keys


def _signer_public(keys: Path) -> Ed25519PublicKey:
    return vault_seal.ensure_sign_key(keys).public_key()


def _sig(copy: Path) -> Path:
    return copy.with_name(copy.name + vault_seal.SIG_SUFFIX)


def test_a_signed_copy_verifies_and_names_itself(tmp_path: Path):
    copy, keys = _signed_copy(tmp_path)
    assert _sig(copy).read_text(encoding="ascii").splitlines()[0] == copy.name
    # The bundle renames the file; the name it was signed under travels in the .sig.
    renamed = tmp_path / "vault-data.enc"
    renamed.write_bytes(copy.read_bytes())
    assert vault_seal.verify_file(renamed, _sig(copy), _signer_public(keys)) == copy.name


def test_a_signature_by_another_key_is_refused(tmp_path: Path):
    copy, _ = _signed_copy(tmp_path)
    other = tmp_path / "other"
    other.mkdir()
    with pytest.raises(vault_seal.VaultSealError, match="не збігається з ключем підпису"):
        vault_seal.verify_file(copy, _sig(copy), _signer_public(other))


@pytest.mark.parametrize("where", [0, len(PLAIN) // 2, len(PLAIN) - 1], ids=str)
def test_one_tampered_byte_breaks_the_signature(tmp_path: Path, where: int):
    copy, keys = _signed_copy(tmp_path)
    data = bytearray(copy.read_bytes())
    data[where] ^= 0x01
    copy.write_bytes(bytes(data))
    with pytest.raises(vault_seal.VaultSealError):
        vault_seal.verify_file(copy, _sig(copy), _signer_public(keys))


def test_a_signature_moved_to_another_name_is_refused(tmp_path: Path):
    copy, keys = _signed_copy(tmp_path)
    name, signature = vault_seal.parse_signature(_sig(copy).read_text(encoding="ascii"))
    _sig(copy).write_text(
        vault_seal.signature_text(name.replace("full", "core"), signature), encoding="ascii"
    )
    with pytest.raises(vault_seal.VaultSealError):
        vault_seal.verify_file(copy, _sig(copy), _signer_public(keys))


@pytest.mark.parametrize(
    "text",
    ["", "one line\n", "../etc/passwd\nAAAA\n", "vault.enc\nnot base64!\n", "vault.enc\nAAAA\n"],
    ids=["empty", "one-line", "path", "junk", "short"],
)
def test_a_damaged_signature_file_is_refused(text: str):
    with pytest.raises(vault_seal.VaultSealError, match="файл підпису"):
        vault_seal.parse_signature(text)


def test_the_signing_key_is_made_once_closed_and_kept(tmp_path: Path):
    first = vault_seal.ensure_sign_key(tmp_path)
    key = tmp_path / vault_seal.SIGN_KEY_FILE
    if os.name == "posix":
        assert key.stat().st_mode & 0o777 == 0o600
    again = vault_seal.ensure_sign_key(tmp_path)
    assert vault_seal.fingerprint(again.public_key()) == vault_seal.fingerprint(first.public_key())
    assert not list(tmp_path.glob("*.partial"))


def test_the_fingerprint_is_sixteen_hex_of_the_public_keys_sha256():
    text = vault_seal.sign_public_text(Ed25519PrivateKey.generate().public_key())
    expected = hashlib.sha256(base64.b64decode(text)).hexdigest()[:16]
    assert vault_seal.fingerprint(vault_seal.load_sign_public(text)) == expected


def test_the_command_verifies_and_prints_the_fingerprint(tmp_path: Path):
    copy, keys = _signed_copy(tmp_path)
    pub = tmp_path / vault_seal.SIGN_PUB_FILE
    pub.write_text(vault_seal.sign_public_text(_signer_public(keys)) + "\n", encoding="ascii")
    done = _cli("verify", str(copy), str(_sig(copy)), "--pub", str(pub))
    assert (done.returncode, done.stdout) == (0, f"{copy.name}\n".encode())
    printed = _cli("fingerprint", str(pub))
    assert printed.stdout.decode().strip() == vault_seal.fingerprint(_signer_public(keys))
    copy.write_bytes(b"swapped")
    refused = _cli("verify", str(copy), str(_sig(copy)), "--pub", str(pub))
    assert refused.returncode == 1 and refused.stdout == b""
    assert "не збігається" in refused.stderr.decode("utf-8")
