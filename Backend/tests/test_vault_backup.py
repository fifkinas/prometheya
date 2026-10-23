"""The password vault's copy («И-5a»): consistent while the vault writes, and whole.

`services/vault_backup.py` copies Vaultwarden's data volume for the nightly
Drive copy and the standby's bundle. The case it exists for is the one a plain
file copy gets wrong: the vault runs SQLite in WAL mode, so the last changes
sit in `db.sqlite3-wal` until a checkpoint, and a copy of `db.sqlite3` alone
restores without them. These tests hold a writer open with commits that were
never checkpointed and prove the copy has them.
"""

import io
import json
import os
import sqlite3
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

from services import vault_backup

BACKEND = Path(__file__).resolve().parents[1]


def _vault(data_dir: Path, *, users: int = 2, items: int = 3) -> sqlite3.Connection:
    """A vault-shaped data directory; the returned writer is still open, nothing checkpointed."""
    data_dir.mkdir(parents=True, exist_ok=True)
    writer = sqlite3.connect(data_dir / vault_backup.VAULT_DB)
    writer.execute("PRAGMA journal_mode=WAL")
    writer.execute("PRAGMA wal_autocheckpoint=0")
    writer.execute("CREATE TABLE users (uuid TEXT PRIMARY KEY, email TEXT)")
    writer.execute("CREATE TABLE ciphers (uuid TEXT PRIMARY KEY, data TEXT)")
    writer.commit()
    for n in range(users):
        writer.execute("INSERT INTO users VALUES (?, ?)", (f"u{n}", f"u{n}@example.com"))
    for n in range(items):
        writer.execute("INSERT INTO ciphers VALUES (?, ?)", (f"c{n}", "encrypted"))
    writer.commit()
    (data_dir / "rsa_key.pem").write_text("-----BEGIN PRIVATE KEY-----\n", encoding="utf-8")
    (data_dir / "config.json").write_text(json.dumps({"admin_token": "x"}), encoding="utf-8")
    (data_dir / "attachments" / "c0").mkdir(parents=True)
    (data_dir / "attachments" / "c0" / "scan.bin").write_bytes(b"scan")
    (data_dir / "sends").mkdir()
    (data_dir / "sends" / "s.bin").write_bytes(b"send")
    (data_dir / "icon_cache").mkdir()
    (data_dir / "icon_cache" / "example.com.png").write_bytes(b"png")
    return writer


def _members(tar_path: Path) -> list[str]:
    with tarfile.open(tar_path) as archive:
        return sorted(archive.getnames())


def _restored_counts(tar_path: Path, into: Path) -> tuple[int, int]:
    with tarfile.open(tar_path) as archive:
        member = archive.extractfile(vault_backup.VAULT_DB)
        assert member is not None
        (into / "restored.sqlite3").write_bytes(member.read())
    restored = sqlite3.connect(into / "restored.sqlite3")
    try:
        users = restored.execute("SELECT count(*) FROM users").fetchone()[0]
        items = restored.execute("SELECT count(*) FROM ciphers").fetchone()[0]
    finally:
        restored.close()
    return users, items


def test_the_copy_holds_what_is_still_in_the_wal(tmp_path: Path):
    data = tmp_path / "data"
    writer = _vault(data)
    try:
        assert (data / "db.sqlite3-wal").stat().st_size > 0, "the commits must sit in the WAL"
        target = tmp_path / "vault.tar"

        copy = vault_backup.snapshot_to_file(target, data)

        assert copy is not None
        assert (copy.users, copy.items, copy.files) == (2, 3, 4)
        assert copy.size_bytes == target.stat().st_size
        if os.name == "posix":
            assert target.stat().st_mode & 0o777 == 0o600, "the copy holds the admin token"
        assert _restored_counts(target, tmp_path) == (2, 3)
    finally:
        writer.close()


def test_the_copy_carries_the_key_and_the_files_and_never_the_cache_or_the_log(tmp_path: Path):
    data = tmp_path / "data"
    writer = _vault(data)
    try:
        target = tmp_path / "vault.tar"
        vault_backup.snapshot_to_file(target, data)
    finally:
        writer.close()
    assert _members(target) == [
        "attachments/c0/scan.bin",
        "config.json",
        "db.sqlite3",
        "rsa_key.pem",
        "sends/s.bin",
    ]


def test_without_files_leaves_the_attachments_to_the_drive_copy(tmp_path: Path):
    data = tmp_path / "data"
    writer = _vault(data)
    try:
        target = tmp_path / "vault.tar"
        copy = vault_backup.snapshot_to_file(target, data, with_files=False)
    finally:
        writer.close()
    assert copy is not None and copy.files == 2
    assert _members(target) == ["config.json", "db.sqlite3", "rsa_key.pem"]


def test_the_copy_keeps_the_wal_header_and_still_proves_itself(tmp_path: Path):
    """The restored file is the vault's own (WAL); the check reads it all the same."""
    data = tmp_path / "data"
    writer = _vault(data)
    try:
        target = tmp_path / "vault.tar"
        vault_backup.snapshot_to_file(target, data)
    finally:
        writer.close()
    with tarfile.open(target) as archive:
        member = archive.extractfile(vault_backup.VAULT_DB)
        assert member is not None
        header = member.read(100)
    assert header[18:20] == b"\x02\x02"
    checked = vault_backup.verify_vault_tar(target)
    assert (checked.users, checked.items, checked.files) == (2, 3, 4)


def test_no_vault_is_none_and_leaves_no_file(tmp_path: Path):
    target = tmp_path / "vault.tar"
    assert vault_backup.vault_present(tmp_path / "missing") is False
    assert vault_backup.snapshot_to_file(target, tmp_path / "missing") is None
    assert not target.exists()


def test_a_copy_without_the_signing_key_is_refused(tmp_path: Path):
    data = tmp_path / "data"
    _vault(data).close()
    (data / "rsa_key.pem").unlink()
    target = tmp_path / "vault.tar"
    vault_backup.snapshot_to_file(target, data)
    with pytest.raises(RuntimeError, match="rsa_key"):
        vault_backup.verify_vault_tar(target)


def test_a_tar_without_the_database_is_refused(tmp_path: Path):
    target = tmp_path / "vault.tar"
    with tarfile.open(target, "w") as archive:
        info = tarfile.TarInfo("rsa_key.pem")
        info.size = 3
        archive.addfile(info, io.BytesIO(b"key"))
    with pytest.raises(RuntimeError, match=r"db.sqlite3"):
        vault_backup.verify_vault_tar(target)


def test_a_damaged_database_is_refused(tmp_path: Path):
    target = tmp_path / "vault.tar"
    junk = b"SQLite format 3\x00" + b"\x00" * 84 + b"\xff" * 4000
    with tarfile.open(target, "w") as archive:
        for name, data in ((vault_backup.VAULT_DB, junk), ("rsa_key.pem", b"key")):
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    with pytest.raises((RuntimeError, sqlite3.DatabaseError)):
        vault_backup.verify_vault_tar(target)


def _cli(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(  # noqa: S603 — this interpreter, a fixed module
        [sys.executable, "-m", "services.vault_backup", *args],
        capture_output=True,
        cwd=BACKEND,
        timeout=120,
    )


def test_the_command_without_a_vault_writes_nothing_and_succeeds(tmp_path: Path):
    """serve.sh drops an empty file: the bundle goes without a vault, the pull goes on."""
    done = _cli("--stdout", "--data-dir", str(tmp_path / "missing"))
    assert (done.returncode, done.stdout) == (0, b"")
    assert b"no vault database" in done.stderr


def test_the_command_writes_a_tar_the_restore_check_accepts(tmp_path: Path):
    data = tmp_path / "data"
    writer = _vault(data)
    try:
        done = _cli("--stdout", "--without-files", "--data-dir", str(data))
    finally:
        writer.close()
    assert done.returncode == 0, done.stderr.decode("utf-8", "replace")
    target = tmp_path / "bundle-vault.tar"
    target.write_bytes(done.stdout)
    assert _members(target) == ["config.json", "db.sqlite3", "rsa_key.pem"]
    checked = vault_backup.verify_vault_tar(target)
    assert (checked.users, checked.items) == (2, 3)
