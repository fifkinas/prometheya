"""The vault copies' seal («В-32»): what the primary closes, only the standby's key opens.

`core/vault_seal.py` seals to a public key, so the box that makes the copy
cannot read it back. Every key here is generated inside the test, in tmp_path.
"""

import io
import os
import subprocess
import sys
from pathlib import Path

import pytest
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
