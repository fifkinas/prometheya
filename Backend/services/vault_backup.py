"""The password vault's copy: one tar of what a Vaultwarden restore needs («И-5a»).

The vault (`vault` in docker-compose.yml) keeps everything in its data volume,
mounted read-only into the backend at /vault-data. A restore needs, by the
Vaultwarden wiki's «Backing up your vault»: `db.sqlite3` (every account, item,
organisation and event), `rsa_key*` (the key that signs logins -- without it
everyone is signed out, nothing is lost), `config.json` (settings saved from
/admin, the admin token among them -- hence the copy is sealed) and the
`attachments/` and `sends/` folders (files people attached). `icon_cache/` is a
cache and stays behind.

The database is NOT copied as a file. The vault writes it in WAL mode while it
runs, and a file copy taken between a write and its checkpoint restores as a
database missing its last changes, or not at all. `sqlite3.Connection.backup()`
reads a consistent snapshot through SQLite's own locking, so the vault keeps
working while the copy is taken; the snapshot is held in memory (a vault is a
few megabytes) and serialised straight into the tar, never written beside the
live file.

Two callers: the nightly backup job (`backup_job._backup_vault`), which seals
the tar with the dump's key and puts it on Drive beside the dump, and the warm
standby's bundle (scripts/standby/serve.sh), which reads it on stdout:

    python -m services.vault_backup --stdout [--without-files]

No vault here -- no /vault-data, or no db.sqlite3 in it -- is not an error: the
callers skip the vault's part and say so in one line.
"""

from __future__ import annotations

import argparse
import io
import os
import sqlite3
import sys
import tarfile
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import IO

# Where the backend sees the vault's volume (docker-compose.yml, `backend`).
VAULT_DATA_DIR = Path(os.getenv("VAULT_DATA_DIR", "/vault-data"))
VAULT_DB = "db.sqlite3"
# The settings saved from /admin; absent until somebody saves there.
VAULT_CONFIG = "config.json"
# rsa_key.pem, and the .pub.pem older releases wrote beside it.
VAULT_KEY_GLOB = "rsa_key*"
# The two folders of files people attached. The standby's bundle leaves them
# out (`--without-files`): it is capped at 64 MB, and one attached scan would
# break every hourly pull -- the nightly Drive copy carries them.
VAULT_FILE_DIRS = ("attachments", "sends")
# How long a snapshot waits for the vault's own write lock before giving up.
SQLITE_TIMEOUT_S = 30.0


@dataclass(frozen=True)
class VaultCopy:
    """What one copy holds, for the report line and the restore check."""

    users: int
    items: int
    files: int
    size_bytes: int


def vault_present(data_dir: Path = VAULT_DATA_DIR) -> bool:
    """True when DATA_DIR holds a vault database this process can see."""
    return (data_dir / VAULT_DB).is_file()


def _snapshot_bytes(db_path: Path) -> bytes:
    """A consistent copy of the live database, as the bytes of a database file.

    `mode=ro`: the backend's mount is read-only, and this process must never be
    able to write the vault's file even by mistake. A WAL database opens
    read-only as long as its -wal and -shm files exist, which they do while
    the vault runs; with the vault stopped, SQLite reads the file as it is.
    """
    source = sqlite3.connect(
        f"{db_path.resolve().as_uri()}?mode=ro", uri=True, timeout=SQLITE_TIMEOUT_S
    )
    try:
        snapshot = sqlite3.connect(":memory:")
        try:
            source.backup(snapshot)
            return snapshot.serialize()
        finally:
            snapshot.close()
    finally:
        source.close()


def _count(connection: sqlite3.Connection, table: str) -> int:
    """Rows in one of the vault's tables; 0 when the table is not there yet."""
    try:
        row = connection.execute(f"SELECT count(*) FROM {table}").fetchone()  # noqa: S608 — a fixed name
    except sqlite3.DatabaseError:
        return 0
    return int(row[0]) if row else 0


def _counts(database: bytes) -> tuple[int, int]:
    """(users, items) of a serialised database, after it proves itself whole.

    The vault's file is in WAL mode, and its header says so (bytes 18 and 19
    are 2). An in-memory database cannot run WAL, and SQLite refuses to read
    one whose header asks for it ("unable to open database file") -- so the
    check reads a copy with the header set to the rollback journal (1). The
    copy in the tar keeps the original header: the vault reopens it in WAL as
    before.
    """
    if database[18:20] == b"\x02\x02":
        database = database[:18] + b"\x01\x01" + database[20:]
    connection = sqlite3.connect(":memory:")
    try:
        connection.deserialize(database)
        verdict = connection.execute("PRAGMA integrity_check").fetchone()
        if not verdict or verdict[0] != "ok":
            raise RuntimeError(f"копія бази сховища пошкоджена: {verdict[0] if verdict else '?'}")
        return _count(connection, "users"), _count(connection, "ciphers")
    finally:
        connection.close()


def _add_bytes(archive: tarfile.TarFile, name: str, data: bytes, like: Path) -> None:
    """DATA as member NAME, with the owner and mode of the file it is a copy of.

    The live file's, so a restore hands the vault back a database it and the
    backend's read-only reader can open exactly as before.
    """
    stat = like.stat()
    info = tarfile.TarInfo(name)
    info.size = len(data)
    info.mode = stat.st_mode & 0o777
    info.uid, info.gid = stat.st_uid, stat.st_gid
    info.mtime = int(time.time())
    archive.addfile(info, io.BytesIO(data))


def _regular_files(data_dir: Path, with_files: bool) -> list[Path]:
    """Every file of the copy besides the database, symlinks never followed."""
    found = [path for path in sorted(data_dir.glob(VAULT_KEY_GLOB)) if path.is_file()]
    config = data_dir / VAULT_CONFIG
    if config.is_file():
        found.append(config)
    if with_files:
        for folder in VAULT_FILE_DIRS:
            root = data_dir / folder
            if root.is_dir() and not root.is_symlink():
                found.extend(
                    path
                    for path in sorted(root.rglob("*"))
                    if path.is_file() and not path.is_symlink()
                )
    return [path for path in found if not path.is_symlink()]


def write_vault_tar(
    out: IO[bytes], data_dir: Path = VAULT_DATA_DIR, *, with_files: bool = True
) -> VaultCopy | None:
    """The copy as an uncompressed tar on OUT; None (and nothing written) without a vault.

    Synchronous and slow by the standards of an event loop (a SQLite backup,
    file reads): the job calls it through `asyncio.to_thread` (invariant 21).
    A key or config file the process may not read raises -- a copy without
    the signing key would restore a vault that signs everybody out, and that
    must be said, not skipped.
    """
    db_path = data_dir / VAULT_DB
    if not db_path.is_file():
        return None
    database = _snapshot_bytes(db_path)
    users, items = _counts(database)
    others = _regular_files(data_dir, with_files)
    start = out.tell() if out.seekable() else 0
    with tarfile.open(fileobj=out, mode="w|", format=tarfile.PAX_FORMAT) as archive:
        _add_bytes(archive, VAULT_DB, database, db_path)
        for path in others:
            archive.add(str(path), arcname=path.relative_to(data_dir).as_posix(), recursive=False)
    size = (out.tell() - start) if out.seekable() else 0
    return VaultCopy(users=users, items=items, files=len(others), size_bytes=size)


def snapshot_to_file(
    target: Path, data_dir: Path = VAULT_DATA_DIR, *, with_files: bool = True
) -> VaultCopy | None:
    """`write_vault_tar` into TARGET (mode 0600); TARGET is removed when there is no vault."""
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "wb") as out:
            copy = write_vault_tar(out, data_dir, with_files=with_files)
    except BaseException:
        target.unlink(missing_ok=True)
        raise
    if copy is None:
        target.unlink(missing_ok=True)
        return None
    return VaultCopy(copy.users, copy.items, copy.files, target.stat().st_size)


def verify_vault_tar(tar_path: Path) -> VaultCopy:
    """Open a copy the way a restore would and count what came back.

    The database member must be there and pass `PRAGMA integrity_check`; the
    signing key must be there. Raises with the reason otherwise.
    """
    with tarfile.open(tar_path, mode="r:") as archive:
        names = archive.getnames()
        if VAULT_DB not in names:
            raise RuntimeError("у копії сховища немає db.sqlite3")
        member = archive.extractfile(VAULT_DB)
        if member is None:
            raise RuntimeError("db.sqlite3 у копії сховища — не файл")
        database = member.read()
    if not any(name.startswith("rsa_key") for name in names):
        raise RuntimeError("у копії сховища немає rsa_key — після відновлення всіх розлогінить")
    users, items = _counts(database)
    files = len(names) - 1
    return VaultCopy(users=users, items=items, files=files, size_bytes=tar_path.stat().st_size)


def _main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--stdout", action="store_true", help="write the tar to stdout")
    parser.add_argument(
        "--without-files", action="store_true", help="leave attachments/ and sends/ out"
    )
    parser.add_argument("--data-dir", default=str(VAULT_DATA_DIR))
    args = parser.parse_args(argv)
    if not args.stdout:
        parser.error("--stdout is the only output this command has")
    data_dir = Path(args.data_dir)
    if not vault_present(data_dir):
        sys.stderr.write(f"no vault database in {data_dir}; nothing written\n")
        return 0
    # Built in a temporary file first: a failure halfway must leave stdout
    # empty, never a truncated tar the standby would take for a copy.
    with tempfile.TemporaryFile() as buffer:
        copy = write_vault_tar(buffer, data_dir, with_files=not args.without_files)
        buffer.seek(0)
        while chunk := buffer.read(1 << 20):
            sys.stdout.buffer.write(chunk)
    sys.stdout.buffer.flush()
    if copy is not None:
        sys.stderr.write(
            f"vault copy: {copy.users} users, {copy.items} items, {copy.files} files\n"
        )
    return 0


if __name__ == "__main__":
    sys.exit(_main())
