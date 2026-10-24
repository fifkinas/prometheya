"""The password vault's copy: one tar of what a Vaultwarden restore needs, sealed («И-5a», «В-32»).

The vault (`vault` in docker-compose.yml) keeps everything in its data volume.
A restore needs, by the Vaultwarden wiki's «Backing up your vault»:
`db.sqlite3` (every account, item, organisation and event), `rsa_key*` (the
key that signs logins -- without it everyone is signed out, nothing is lost),
`config.json` (settings saved from /admin, the admin token among them) and
the `attachments/` and `sends/` folders (files people attached). `icon_cache/`
is a cache and stays behind.

Read access to that volume IS the vault's server side: the signing key, the
master-password hashes, the TOTP secrets. So only one container mounts it --
`vault_backup` (docker-compose.yml), this module's `--daemon`: no network, a
read-only root, and one thing it can write, the `vault_backups` volume. What
lands there is sealed to the standby's PUBLIC key (core/vault_seal.py); the
private key never comes near the primary, so nothing on this box -- the
backend included -- can open a copy («В-32»). The backend reads the sealed
files and puts them on Drive (backup_job._backup_vault); the standby opens
them (scripts/standby/lib.sh, restore_vault) and proves the restore.

Every sealed file is also signed («И-5a-fix-2»): the sidecar's own Ed25519
key, made on its first run in the `vault_sign` volume (mounted here and
nowhere else), writes `<file>.sig` beside each copy and `sign.pub` beside
them all. A seal proves who can open a copy; the signature proves which box
made it -- the public seal key is a GitHub Variable anyone may read.

The database is NOT copied as a file. The vault writes it in WAL mode while it
runs, and a file copy taken between a write and its checkpoint restores as a
database missing its last changes, or not at all. `sqlite3.Connection.backup()`
reads a consistent snapshot through SQLite's own locking, so the vault keeps
working while the copy is taken; the snapshot is held in memory (a vault is a
few megabytes) and serialised straight into the tar, never written beside the
live file. The tar itself is built in /tmp (a tmpfs in the sidecar) and sealed
from there; no unsealed byte is written anywhere else.

    python -m services.vault_backup --daemon            # the sidecar: 02:20 every night
    python -m services.vault_backup --seal-now --core   # serve.sh: a copy for the bundle
    python -m services.vault_backup --stdout [--without-files] [--data-dir D]   # tests

No vault here -- no /vault-data, or no db.sqlite3 in it -- is not an error:
nothing is written and the callers say so in one line.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import sqlite3
import sys
import tarfile
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from datetime import time as clock_time
from pathlib import Path
from typing import IO, Any

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PublicKey

from core.timeutils import KYIV_TZ, now_kyiv
from core.vault_seal import (
    SIGN_PUB_FILE,
    ensure_sign_key,
    fingerprint,
    key_id,
    load_public,
    seal_stream,
    sign_file,
    sign_public_text,
)

# Where the sidecar sees the vault's volume (docker-compose.yml, `vault_backup`).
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
    out: IO[bytes],
    data_dir: Path = VAULT_DATA_DIR,
    *,
    with_files: bool = True,
    database: bytes | None = None,
) -> VaultCopy | None:
    """The copy as an uncompressed tar on OUT; None (and nothing written) without a vault.

    Synchronous and slow by the standards of an event loop (a SQLite backup,
    file reads). A key or config file the process may not read raises -- a
    copy without the signing key would restore a vault that signs everybody
    out, and that must be said, not skipped. DATABASE is a snapshot already
    taken (`_snapshot_bytes`), so the night's two tars hold one database.
    """
    db_path = data_dir / VAULT_DB
    if not db_path.is_file():
        return None
    if database is None:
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


# --- the sealed copies («В-32») -------------------------------------------------

# Where the sealed copies go: the `vault_backups` volume, read-write in the
# sidecar and read-only in the backend.
VAULT_BACKUPS_DIR = Path(os.getenv("VAULT_BACKUPS_DIR", "/vault-backups"))
# The standby's public key, written by deploy.yml from the GitHub Variable
# VAULT_BACKUP_PUBLIC_KEY. Read again before every copy: a rotated key arrives
# with a deploy, and the bind mount shows the file's new content.
VAULT_BACKUP_PUB = Path(os.getenv("VAULT_BACKUP_PUB", "/run/vault_backup.pub"))
# The night's copy: 02:20 Kyiv, 100 minutes before the backend's 04:00 backup
# (backup_job.BACKUP_SCHEDULE) uploads it -- a slow night still lands first.
NIGHTLY_AT = clock_time(2, 20)
KEEP_DAYS = 7
# What the backend and the heartbeat read: the newest night's meta.
LATEST_META = "latest.meta.json"
# A night's copy older than this is a missed night (heartbeat.vault_copy_check);
# the daemon also makes one at start when the newest is older.
STALE_AFTER = timedelta(hours=26)
# serve.sh's copies for the standby's bundle, one per hourly pull, in a folder
# of their own so they can never stand in for a night's copy; kept a day.
ON_DEMAND_DIR = "now"
ON_DEMAND_KEEP = timedelta(hours=24)
NIGHTLY_STAMP = "%Y%m%d-%H%M"
ON_DEMAND_STAMP = "%Y%m%d-%H%M%S"
# A copy's .sig («И-5a-fix-2») lives and is pruned with its copy.
COPY_NAME = re.compile(
    r"vault_(\d{8}-\d{4}(?:\d{2})?)\.(full\.enc(?:\.sig)?|core\.enc(?:\.sig)?|meta\.json)"
)
# The signing key («И-5a-fix-2»): made on the sidecar's first run into the
# `vault_sign` volume, which nothing else mounts (tests/test_check_compose.py).
# Its public half goes beside the copies as sign.pub, for the backend's
# upload and the standby's pin.
VAULT_SIGN_DIR = Path(os.getenv("VAULT_SIGN_DIR", "/sign"))
# The longest a daemon sleeps in one go, so a moved clock is noticed within a minute.
MAX_SLEEP_S = 60.0
# Written by the daemon at every start («И-5a-quiet»), the Kyiv time inside.
# The backend cannot see the key file (only the sidecar mounts it), so this is
# how it tells «the sidecar never ran» -- not configured, no alarm
# (heartbeat.vault_copy_state) -- from «it ran and made no copy», which is down.
SIDECAR_STARTED = "sidecar.started"


def _log(message: str) -> None:
    """One line on stderr: `docker logs prometheya_vault_backup` reads it."""
    sys.stderr.write(f"[VAULT-BACKUP] {now_kyiv():%Y-%m-%d %H:%M:%S} {message}\n")
    sys.stderr.flush()


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()


def _write_atomically(path: Path, data: bytes) -> None:
    partial = path.with_name(f".{path.name}.partial")
    fd = os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o644)
    with os.fdopen(fd, "wb") as out:
        out.write(data)
    partial.replace(path)


def publish_sign_key(out_dir: Path, sign_dir: Path | None = None) -> Ed25519PrivateKey:
    """The signing key (made on the first call), its public half kept current in OUT_DIR."""
    signer = ensure_sign_key(VAULT_SIGN_DIR if sign_dir is None else sign_dir)
    text = (sign_public_text(signer.public_key()) + "\n").encode("ascii")
    target = out_dir / SIGN_PUB_FILE
    try:
        current = target.read_bytes()
    except OSError:
        current = b""
    if current != text:
        out_dir.mkdir(parents=True, exist_ok=True)
        _write_atomically(target, text)
    return signer


def _seal_one(
    target: Path,
    data_dir: Path,
    database: bytes,
    recipient: X25519PublicKey,
    signer: Ed25519PrivateKey,
    *,
    with_files: bool,
) -> dict[str, Any]:
    """One tar of the snapshot in /tmp, sealed into TARGET and signed; what the meta says."""
    with tempfile.TemporaryFile() as plain:
        copy = write_vault_tar(plain, data_dir, with_files=with_files, database=database)
        if copy is None:
            raise RuntimeError("the vault's database disappeared during the copy")
        plain.seek(0)
        partial = target.with_name(f".{target.name}.partial")
        fd = os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o644)
        try:
            with os.fdopen(fd, "wb") as sealed:
                seal_stream(plain, sealed, recipient)
            partial.replace(target)
        except BaseException:
            partial.unlink(missing_ok=True)
            raise
    sig = sign_file(target, signer)
    return {
        "file": target.name,
        "sig": sig.name,
        "sha256": sha256_of(target),
        "size_bytes": target.stat().st_size,
        "tar_bytes": copy.size_bytes,
        "files": copy.files,
    }


def seal_copy(
    out_dir: Path,
    *,
    moment: datetime,
    nightly: bool,
    with_full: bool = True,
    data_dir: Path | None = None,
    pub_path: Path | None = None,
    sign_dir: Path | None = None,
) -> dict[str, Any] | None:
    """Seal one snapshot into OUT_DIR; the meta written beside it, or None without a vault.

    A night's copy is two files of one snapshot -- `.full.enc` with the
    attachments (for Drive) and `.core.enc` without them (for the standby's
    bundle, under its 64 MB cap) -- and it becomes `latest.meta.json`. An
    on-demand copy (serve.sh) goes under now/ and never touches `latest`.
    Every sealed file is signed beside it (`<file>.sig`, «И-5a-fix-2»).
    """
    data_dir = VAULT_DATA_DIR if data_dir is None else data_dir
    pub_path = VAULT_BACKUP_PUB if pub_path is None else pub_path
    db_path = data_dir / VAULT_DB
    if not db_path.is_file():
        return None
    try:
        pub_text = pub_path.read_text(encoding="ascii")
    except (OSError, UnicodeDecodeError) as exc:
        raise RuntimeError(f"no public key at {pub_path}: {exc}") from exc
    recipient = load_public(pub_text)
    folder = out_dir if nightly else out_dir / ON_DEMAND_DIR
    folder.mkdir(parents=True, exist_ok=True)
    signer = publish_sign_key(out_dir, sign_dir)
    stamp = moment.strftime(NIGHTLY_STAMP if nightly else ON_DEMAND_STAMP)

    database = _snapshot_bytes(db_path)
    users, items = _counts(database)
    copies: dict[str, dict[str, Any]] = {}
    for kind in ("full", "core") if with_full else ("core",):
        copies[kind] = _seal_one(
            folder / f"vault_{stamp}.{kind}.enc",
            data_dir,
            database,
            recipient,
            signer,
            with_files=kind == "full",
        )
    main = copies["full"] if with_full else copies["core"]
    meta = {
        "stamp": stamp,
        "sealed_at": moment.isoformat(timespec="seconds"),
        "kind": "nightly" if nightly else "on-demand",
        "users": users,
        "items": items,
        "files": main["files"],
        "size_bytes": main["tar_bytes"],
        "key_id": key_id(recipient).hex(),
        "sign_fingerprint": fingerprint(signer.public_key()),
        "copies": copies,
    }
    body = (json.dumps(meta, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    _write_atomically(folder / f"vault_{stamp}.meta.json", body)
    if nightly:
        _write_atomically(out_dir / LATEST_META, body)
    return meta


def read_meta(path: Path) -> dict[str, Any] | None:
    """A meta file as a dict; None when it is missing or not one of ours."""
    try:
        meta = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return meta if isinstance(meta, dict) and "sealed_at" in meta else None


def sealed_at(meta: dict[str, Any]) -> datetime | None:
    try:
        moment = datetime.fromisoformat(str(meta["sealed_at"]))
    except (KeyError, ValueError):
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=KYIV_TZ)


def _stamp_time(stamp: str) -> datetime:
    form = ON_DEMAND_STAMP if len(stamp) == 15 else NIGHTLY_STAMP
    return datetime.strptime(stamp, form).replace(tzinfo=KYIV_TZ)


def prune(out_dir: Path, now: datetime) -> list[str]:
    """Nights older than KEEP_DAYS and on-demand copies older than a day; the names removed.

    The newest night is never removed, however old: a sidecar that stopped
    sealing must not also delete the last copy there is.
    """
    removed: list[str] = []
    nights = sorted(
        {m.group(1) for p in out_dir.glob("vault_*") if (m := COPY_NAME.fullmatch(p.name))}
    )
    newest = nights[-1] if nights else None
    for folder, keep, protect in (
        (out_dir, timedelta(days=KEEP_DAYS), newest),
        (out_dir / ON_DEMAND_DIR, ON_DEMAND_KEEP, None),
    ):
        if not folder.is_dir():
            continue
        for path in sorted(folder.iterdir()):
            match = COPY_NAME.fullmatch(path.name)
            if match is None or match.group(1) == protect:
                continue
            if now - _stamp_time(match.group(1)) > keep:
                path.unlink(missing_ok=True)
                removed.append(path.relative_to(out_dir).as_posix())
    return removed


def nightly_due(out_dir: Path, now: datetime) -> bool:
    """True when the newest night's copy is missing or older than STALE_AFTER."""
    meta = read_meta(out_dir / LATEST_META)
    moment = sealed_at(meta) if meta else None
    return moment is None or now - moment > STALE_AFTER


def next_night(now: datetime) -> datetime:
    """The next NIGHTLY_AT on the Kyiv clock strictly after NOW."""
    local = now.astimezone(KYIV_TZ)
    due = datetime.combine(local.date(), NIGHTLY_AT, tzinfo=KYIV_TZ)
    if due <= local:
        due = datetime.combine(local.date() + timedelta(days=1), NIGHTLY_AT, tzinfo=KYIV_TZ)
    return due


def run_night(out_dir: Path, now: datetime) -> dict[str, Any] | None:
    """One night: the sealed copy, then the prune. A failure is logged, never raised."""
    try:
        meta = seal_copy(out_dir, moment=now, nightly=True)
    except Exception as exc:
        # The daemon lives on to the next night; a missed night is what the
        # backend's heartbeat alarms on after STALE_AFTER.
        _log(f"the night's copy failed: {exc!r}")
        return None
    if meta is None:
        _log(f"no vault database in {VAULT_DATA_DIR}; nothing sealed")
    else:
        _log(
            f"sealed vault_{meta['stamp']}: {meta['users']} users, {meta['items']} items, "
            f"{meta['files']} files, {meta['size_bytes']} B"
        )
    try:
        removed = prune(out_dir, now)
    except OSError as exc:
        _log(f"the prune failed: {exc!r}")
    else:
        if removed:
            _log(f"pruned {len(removed)} old files")
    return meta


def mark_started(out_dir: Path, moment: datetime) -> bool:
    """Write SIDECAR_STARTED into OUT_DIR atomically; False (logged) when it cannot be written.

    A marker that cannot be written must never stop the copies: the worst it
    costs is a missing copy read as «not configured» instead of «down».
    """
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        _write_atomically(
            out_dir / SIDECAR_STARTED,
            (moment.isoformat(timespec="seconds") + "\n").encode("ascii"),
        )
    except OSError as exc:
        _log(f"could not write {SIDECAR_STARTED}: {exc!r}")
        return False
    return True


def daemon(
    out_dir: Path | None = None,
    *,
    clock: Callable[[], datetime] = now_kyiv,
    sleep: Callable[[float], None] = time.sleep,
    nights: int | None = None,
) -> int:
    """The sidecar's loop: a copy at start when the last night is missed, then one at 02:20.

    NIGHTS stops the loop after that many scheduled nights (tests); the
    container runs it with None, for ever.
    """
    out_dir = VAULT_BACKUPS_DIR if out_dir is None else out_dir
    _log(f"started; nightly at {NIGHTLY_AT:%H:%M} Kyiv into {out_dir}")
    mark_started(out_dir, clock())
    # The signing key at start, before any copy («И-5a-fix-2»): sign.pub in
    # the volume is what the backend uploads beside the copy and what the
    # standby pins. The start marker above, not this file, is how the backend
    # tells a configured sidecar from none (heartbeat.vault_copy_state).
    try:
        signer = publish_sign_key(out_dir)
    except Exception as exc:
        _log(f"the signing key failed: {exc!r}")
    else:
        _log(f"signing key {fingerprint(signer.public_key())}")
    if nightly_due(out_dir, clock()):
        run_night(out_dir, clock())
    done = 0
    while nights is None or done < nights:
        due = next_night(clock())
        while (left := (due - clock()).total_seconds()) > 0:
            sleep(min(left, MAX_SLEEP_S))
        run_night(out_dir, clock())
        done += 1
    return 0


def _main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--daemon", action="store_true", help="the sidecar's nightly loop")
    parser.add_argument(
        "--seal-now", action="store_true", help="one sealed copy under now/; its meta on stdout"
    )
    parser.add_argument("--core", action="store_true", help="with --seal-now: no attachments")
    parser.add_argument("--stdout", action="store_true", help="write the tar to stdout")
    parser.add_argument(
        "--without-files", action="store_true", help="leave attachments/ and sends/ out"
    )
    parser.add_argument("--data-dir", default=str(VAULT_DATA_DIR))
    parser.add_argument("--out-dir", default=str(VAULT_BACKUPS_DIR))
    parser.add_argument("--pub", default=str(VAULT_BACKUP_PUB))
    parser.add_argument("--sign-dir", default=str(VAULT_SIGN_DIR))
    args = parser.parse_args(argv)
    if sum((args.daemon, args.seal_now, args.stdout)) != 1:
        parser.error("exactly one of --daemon, --seal-now, --stdout")
    data_dir = Path(args.data_dir)
    if args.daemon:
        return daemon(Path(args.out_dir))
    if args.seal_now:
        try:
            meta = seal_copy(
                Path(args.out_dir),
                moment=now_kyiv(),
                nightly=False,
                with_full=not args.core,
                data_dir=data_dir,
                pub_path=Path(args.pub),
                sign_dir=Path(args.sign_dir),
            )
        except Exception as exc:
            sys.stderr.write(f"the vault's sealed copy failed: {exc}\n")
            return 1
        if meta is None:
            sys.stderr.write(f"no vault database in {data_dir}; nothing written\n")
            return 0
        sys.stdout.write(f"{ON_DEMAND_DIR}/vault_{meta['stamp']}.meta.json\n")
        sys.stderr.write(
            f"vault copy: {meta['users']} users, {meta['items']} items, {meta['files']} files\n"
        )
        return 0
    if not vault_present(data_dir):
        sys.stderr.write(f"no vault database in {data_dir}; nothing written\n")
        return 0
    # Built in a temporary file first: a failure halfway must leave stdout
    # empty, never a truncated tar a caller would take for a copy.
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
