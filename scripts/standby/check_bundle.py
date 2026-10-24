#!/usr/bin/env python3
"""Read the primary's bundle before the standby unpacks a byte of it («И-2d»).

The bundle (serve.sh's `bundle` verb) is a tar the primary makes; the standby
unpacks it as the plant user every night and as root on the day of a failover.
GNU tar keeps a member inside the target directory by itself, but it extracts
whatever kind of file the archive names -- a symlink the next step follows, a
device node, a setuid file -- and any name the primary chose. So the archive is
listed first, here, and refused unless every member is a regular file or a
directory under one of the names serve.sh writes, nothing carries a setuid,
setgid or sticky bit, and the archive is no bigger than a bundle can be.

    python3 check_bundle.py BUNDLE.tar
    python3 check_bundle.py --vault-sealed vault-data.enc vault-meta.json
    python3 check_bundle.py --vault vault-data.tar [REBUILT.tar]
    python3 check_bundle.py --vault-counts REBUILT.tar vault-meta.json
    python3 check_bundle.py --vault-name SIGNED_NAME vault-meta.json

The password vault's copy («И-5a», «В-32») travels in the bundle SEALED to
this box's public key (`vault-data.enc`, made by the primary's `vault_backup`
sidecar) beside its meta (`vault-meta.json`: the sha256, the counts). The
second form holds the sealed file to its meta before anything opens it. The
third reads the opened tar -- unpacked by root into a docker volume -- by the
bundle's rules before restore_vault (lib.sh) extracts it: only regular files
and directories, only the names Vaultwarden keeps in its data directory, no
`..`, no absolute path, no link, no special bit, no group- or world-writable
mode, nothing after the archive's end. With REBUILT the accepted members are
written there afresh, and only that file is ever extracted. The fourth counts
the users and items in the rebuilt copy's database with this python's own
sqlite3 and holds them to the meta: the restore proof the primary cannot give,
because it cannot open its own copies. The copy's signature
(`vault-data.sig`, against the pinned `vault_sign.pub`) is not checked here
but by `vault_seal.py verify` («И-5a-fix-2»), which needs `cryptography`. The
fifth form takes the name that signature holds and binds it to the meta
(«И-5a-fix-2b»): it must be the meta's core file exactly, of the one shape the
sidecar writes, and its stamp is printed for lib.sh to hold against the last
copy this box restored.

Standard library only, run by the host's python -- never by an image the
primary built. Exit 0: the bundle may be unpacked. Exit 1: one Ukrainian line
per refusal on stdout. Exit 2: the file is not a tar at all.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import sys
import tarfile
import tempfile
from datetime import datetime
from pathlib import Path

PREFIX = "пакет з основного: "

# A bundle is kilobytes of configuration plus one certificate volume; the cap
# stops a stream that would fill the standby's disk, not a real bundle.
BUNDLE_MAX_MB = 64

# What serve.sh's do_bundle writes, by name. Members are listed as tarfile
# names them: "./" becomes "." and a directory loses its trailing slash.
FILES = frozenset(
    {
        "./docker-compose.yml",
        "./.env",
        "./Backend/.env",
        "./scripts/db_roles.sql",
        "./STANDBY_PROJECT",
        "./certbot-etc.tar",
        # The password vault («И-5a»): its env_file, and its data's copy sealed
        # to this box's key with the meta that describes it («В-32»). An
        # unsealed ./vault-data.tar is refused like any other stranger.
        "./vault/.env",
        "./vault-data.enc",
        "./vault-meta.json",
        # «И-5a-fix-2»: the copy's signature and the sidecar's signing key,
        # checked by vault_seal.py verify before the copy is opened.
        "./vault-data.sig",
        "./vault-sign.pub",
    }
)
DIRECTORIES = frozenset({".", "./Backend", "./Backend/secrets", "./scripts", "./vault"})
# The Google keys under Backend/secrets/: a plain file name, no dot first.
SECRET = re.compile(r"\./Backend/secrets/[A-Za-z0-9_-][A-Za-z0-9_.-]*\.json")
REQUIRED = ("./docker-compose.yml", "./Backend/.env", "./STANDBY_PROJECT", "./scripts/db_roles.sql")
SPECIAL_BITS = 0o7000

# The vault's copy, as vault_backup.py writes it: names relative to the data
# directory, no "./" in front. The database, the signing key (rsa_key.pem, and
# the .pub.pem / .der files older releases wrote), the /admin settings, and the
# two folders of attached files, whose entries are Vaultwarden's own ids.
VAULT_FILES = re.compile(r"db\.sqlite3|config\.json|rsa_key(?:\.pub)?\.(?:pem|der)")
VAULT_TREES = ("attachments", "sends")
VAULT_PART = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9_.-]{0,127}")
VAULT_REQUIRED = ("db.sqlite3",)
WRITABLE_BY_OTHERS = 0o022


def _kind(member: tarfile.TarInfo) -> str:
    if member.issym():
        return "символьне посилання"
    if member.islnk():
        return "жорстке посилання"
    if member.ischr() or member.isblk():
        return "пристрій"
    return "не файл і не каталог"


def check(path: str) -> list[str]:
    """The refusals, without the prefix; empty when the bundle may be unpacked."""
    # The caller cuts the stream one byte past the cap, so the size says only
    # that the cap was passed, never by how much.
    if os.path.getsize(path) > BUNDLE_MAX_MB * 1024 * 1024:
        return [f"понад {BUNDLE_MAX_MB} МБ — такого пакета не буває"]
    refusals: list[str] = []
    seen: set[str] = set()
    with tarfile.open(path, mode="r:") as archive:
        for member in archive.getmembers():
            name = member.name
            shown = name.encode("utf-8", "replace").decode("utf-8")[:120]
            if name in seen:
                refusals.append(f"{shown} — двічі")
            seen.add(name)
            if member.isdir():
                allowed = name in DIRECTORIES
            elif member.isfile():
                allowed = name in FILES or SECRET.fullmatch(name) is not None
            else:
                refusals.append(f"{shown} — {_kind(member)}")
                continue
            if not allowed:
                refusals.append(f"{shown} — такого файла пакет не містить")
            elif member.mode & SPECIAL_BITS:
                refusals.append(f"{shown} — біти setuid/setgid/sticky")
    for name in REQUIRED:
        if name not in seen:
            refusals.append(f"немає {name}")
    return refusals


def _vault_name_allowed(name: str, *, directory: bool) -> bool:
    parts = name.split("/")
    if not name or name.startswith("/") or any(p in ("", ".", "..") for p in parts):
        return False
    if not all(VAULT_PART.fullmatch(p) for p in parts):
        return False
    if parts[0] in VAULT_TREES:
        return directory or len(parts) > 1
    return not directory and len(parts) == 1 and VAULT_FILES.fullmatch(name) is not None


def _trailing_data(path: str, end: int) -> bool:
    """Anything but zero padding after the archive's end -- a second archive, a hidden member."""
    with open(path, "rb") as stream:
        stream.seek(end)
        while chunk := stream.read(1 << 16):
            if chunk.strip(b"\0"):
                return True
    return False


def check_vault(path: str, rebuilt: str | None = None) -> list[str]:
    """The refusals for the vault's copy; empty when restore_vault may extract it.

    With REBUILT, and nothing refused, the copy is written there AGAIN from
    the members this function accepted -- fresh headers (root, the mode with
    nothing but rwx bits), the data read through tarfile -- and that file is
    what restore_vault streams into the volume. Never the primary's bytes: a
    second parser (the db image's tar) could read a header this one did not,
    or carry on past the end this one stopped at. The rebuild is plain
    Python 3.9, which is what the standby's install guarantees.
    """
    if os.path.getsize(path) > BUNDLE_MAX_MB * 1024 * 1024:
        return [f"сховище паролів: понад {BUNDLE_MAX_MB} МБ — такої копії не буває"]
    refusals: list[str] = []
    seen: set[str] = set()
    with tarfile.open(path, mode="r:") as archive:
        members = archive.getmembers()
        for member in members:
            name = member.name
            shown = "сховище паролів: " + name.encode("utf-8", "replace").decode("utf-8")[:120]
            if name in seen:
                refusals.append(f"{shown} — двічі")
            seen.add(name)
            if not (member.isdir() or member.isfile()):
                refusals.append(f"{shown} — {_kind(member)}")
                continue
            if not _vault_name_allowed(name, directory=member.isdir()):
                refusals.append(f"{shown} — такого файла сховище не містить")
            elif member.mode & SPECIAL_BITS:
                refusals.append(f"{shown} — біти setuid/setgid/sticky")
            elif member.mode & WRITABLE_BY_OTHERS:
                refusals.append(f"{shown} — запис дозволено групі чи всім")
        if _trailing_data(path, archive.offset):
            refusals.append("сховище паролів: дані після кінця архіву")
        for name in VAULT_REQUIRED:
            if name not in seen:
                refusals.append(f"сховище паролів: немає {name}")
        if rebuilt is not None and not refusals:
            _rebuild(archive, members, rebuilt)
    return refusals


def _rebuild(archive: tarfile.TarFile, members: list[tarfile.TarInfo], rebuilt: str) -> None:
    descriptor = os.open(rebuilt, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with (
        os.fdopen(descriptor, "wb") as stream,
        tarfile.open(fileobj=stream, mode="w", format=tarfile.GNU_FORMAT) as out,
    ):
        for member in members:
            fresh = tarfile.TarInfo(member.name)
            fresh.mode = member.mode & 0o755
            fresh.mtime = int(member.mtime)
            if member.isdir():
                fresh.type = tarfile.DIRTYPE
                out.addfile(fresh)
                continue
            fresh.size = member.size
            data = archive.extractfile(member)
            if data is None:
                raise tarfile.TarError(f"{member.name}: no data")
            out.addfile(fresh, data)


# A meta is a few hundred bytes; anything bigger is not one.
VAULT_META_MAX_BYTES = 64 * 1024
# The database comes from the primary, so it is read as hostile: read-only,
# no schema-defined functions, and a bounded amount of work. The budget is in
# SQLite VM steps (the progress handler runs every PROGRESS_EVERY of them); a
# real vault's integrity_check plus two counts is a small fraction of it.
VAULT_SQLITE_BUDGET = 200_000_000
PROGRESS_EVERY = 1000
# Vaultwarden 1.37.4 keeps only tables and indexes; a view or a trigger in the
# copy is not Vaultwarden's, whatever its name.
VAULT_TABLES = ("users", "ciphers")
SHA256 = re.compile(r"[0-9a-f]{64}")


def _vault_meta(path: str) -> dict[str, object]:
    if os.path.getsize(path) > VAULT_META_MAX_BYTES:
        raise ValueError("опис копії сховища завеликий")
    with open(path, encoding="utf-8") as stream:
        meta = json.load(stream)
    if not isinstance(meta, dict):
        raise ValueError("опис копії сховища — не об'єкт")
    return meta


def _number(meta: dict[str, object], key: str) -> int | None:
    value = meta.get(key)
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def check_vault_sealed(sealed: str, meta_path: str) -> list[str]:
    """The sealed copy against its meta: the core copy's sha256 and the two counts."""
    try:
        meta = _vault_meta(meta_path)
    except (OSError, ValueError) as error:
        return [f"сховище паролів: опис копії не прочитано — {error}"]
    copies = meta.get("copies")
    core = copies.get("core") if isinstance(copies, dict) else None
    expected = core.get("sha256") if isinstance(core, dict) else None
    if not isinstance(expected, str) or SHA256.fullmatch(expected) is None:
        return ["сховище паролів: в описі копії немає sha256"]
    if _number(meta, "users") is None or _number(meta, "items") is None:
        return ["сховище паролів: в описі копії немає кількостей"]
    if os.path.getsize(sealed) > BUNDLE_MAX_MB * 1024 * 1024:
        return [f"сховище паролів: понад {BUNDLE_MAX_MB} МБ — такої копії не буває"]
    digest = hashlib.sha256()
    with open(sealed, "rb") as stream:
        while chunk := stream.read(1 << 20):
            digest.update(chunk)
    if digest.hexdigest() != expected:
        return ["сховище паролів: запечатана копія не збігається зі своїм описом (sha256)"]
    return []


# The one name a vault copy's core file has, and the two stamps it can carry:
# services/vault_backup.py's COPY_NAME, NIGHTLY_STAMP and ON_DEMAND_STAMP (a
# test holds them equal). The bundle's copy is an on-demand one, with seconds.
NIGHTLY_STAMP = "%Y%m%d-%H%M"
ON_DEMAND_STAMP = "%Y%m%d-%H%M%S"
VAULT_CORE_NAME = re.compile(r"vault_(\d{8}-\d{4}(?:\d{2})?)\.core\.enc", re.ASCII)


def _shown(text: str) -> str:
    """A name from the primary's meta, safe for one log line: nothing but a file name's letters."""
    return re.sub(r"[^A-Za-z0-9_.-]", "?", text[:80])


def vault_signed_stamp(signed: str, meta_path: str) -> tuple[list[str], str]:
    """(refusals, the copy's stamp): the name the signature holds, bound to the meta.

    `vault_seal.py verify` proves the copy was signed by the pinned key and
    under which name, but the meta beside it is the primary's own text: a
    primary that was taken over could hand an older copy, validly signed,
    with a meta that names it -- or a newer meta beside an older copy
    («И-5a-fix-2b»). So the signed name must be the meta's core file exactly
    and of the one shape the sidecar writes; the stamp in it is what lib.sh
    holds against the last copy this box restored (vault_last_stamp).
    """
    try:
        meta = _vault_meta(meta_path)
    except (OSError, ValueError) as error:
        return [f"сховище паролів: опис копії не прочитано — {error}"], ""
    copies = meta.get("copies")
    core = copies.get("core") if isinstance(copies, dict) else None
    named = core.get("file") if isinstance(core, dict) else None
    if not isinstance(named, str) or not named:
        return ["сховище паролів: в описі копії немає назви файла копії"], ""
    if named != signed:
        return [
            f"сховище паролів: підпис належить копії {_shown(signed)}, "
            f"а опис веде до {_shown(named)}"
        ], ""
    match = VAULT_CORE_NAME.fullmatch(signed)
    if match is None:
        return [
            f"сховище паролів: назва копії {_shown(signed)} — не vault_<час>.core.enc, "
            "такої обробник копій не пише"
        ], ""
    stamp = match.group(1)
    try:
        datetime.strptime(stamp, ON_DEMAND_STAMP if len(stamp) == 15 else NIGHTLY_STAMP)
    except ValueError:
        return [f"сховище паролів: у назві копії {_shown(signed)} неможливий час"], ""
    return [], stamp


def vault_counts(
    rebuilt: str, meta_path: str, *, budget: int = VAULT_SQLITE_BUDGET
) -> tuple[list[str], str]:
    """(refusals, the line for the log): the rebuilt copy's users and items against the meta.

    Read with this python's sqlite3 from a private temporary file. The
    database's header says WAL (the vault runs it that way), and a WAL file
    opened without its -wal and -shm needs a writable directory; the copy
    read here gets the rollback journal's bytes instead, as vault_backup's own
    check does. The copy that is extracted keeps its header.

    The file is the primary's, so it is opened read-only by URI with
    `trusted_schema=OFF`, its schema must name `users` and `ciphers` as plain
    tables and hold no view or trigger, and the whole check runs under a step
    budget: a file crafted to keep integrity_check busy for ever is a refusal,
    not a hung failover.
    """
    try:
        meta = _vault_meta(meta_path)
    except (OSError, ValueError) as error:
        return [f"сховище паролів: опис копії не прочитано — {error}"], ""
    want_users, want_items = _number(meta, "users"), _number(meta, "items")
    if want_users is None or want_items is None:
        return ["сховище паролів: в описі копії немає кількостей"], ""
    with tarfile.open(rebuilt, mode="r:") as archive:
        member = archive.extractfile("db.sqlite3")
        if member is None:
            return ["сховище паролів: немає db.sqlite3"], ""
        database = member.read()
    if database[18:20] == b"\x02\x02":
        database = database[:18] + b"\x01\x01" + database[20:]
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "check.sqlite3")
        with open(path, "wb") as stream:
            stream.write(database)
        steps = [0]
        every = max(1, min(PROGRESS_EVERY, budget))

        def over_budget() -> int:
            steps[0] += every
            return 1 if steps[0] > budget else 0

        connection = sqlite3.connect(Path(path).as_uri() + "?mode=ro", uri=True)
        connection.set_progress_handler(over_budget, every)
        try:
            connection.execute("PRAGMA trusted_schema=OFF")
            schema = connection.execute("SELECT type, name FROM sqlite_master").fetchall()
            kinds = {name: kind for kind, name in schema if name in VAULT_TABLES}
            strangers = sorted(
                f"{kind} {name}" for kind, name in schema if kind in ("view", "trigger")
            )
            if strangers:
                return [f"сховище паролів: у базі копії чуже — {', '.join(strangers)}"], ""
            for table in VAULT_TABLES:
                if kinds.get(table) != "table":
                    return [f"сховище паролів: у базі копії немає таблиці {table}"], ""
            verdict = connection.execute("PRAGMA integrity_check").fetchone()
            if not verdict or verdict[0] != "ok":
                return ["сховище паролів: база в копії пошкоджена"], ""
            users = connection.execute("SELECT count(*) FROM users").fetchone()[0]
            items = connection.execute("SELECT count(*) FROM ciphers").fetchone()[0]
        except sqlite3.DatabaseError as error:
            if steps[0] > budget:
                return [
                    "сховище паролів: перевірка бази в копії перевищила свій ліміт роботи — "
                    "така база не від Vaultwarden"
                ], ""
            return [f"сховище паролів: база в копії не читається — {error}"], ""
        finally:
            connection.close()
    if (users, items) != (want_users, want_items):
        return [
            f"сховище паролів: після відкриття користувачів {users}, записів {items} — "
            f"а в описі копії {want_users} і {want_items}"
        ], ""
    return [], f"сховище паролів: користувачів {users}, записів {items} — як в описі копії"


def main(argv: list[str] | None = None) -> int:
    # A bare "\n" on every platform: the shell takes the first line as the
    # Telegram reason, and a Windows "\r" would ride along on the dev machine.
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", newline="\n")
    args = sys.argv[1:] if argv is None else argv
    vault = len(args) in (2, 3) and args[0] == "--vault"
    sealed = len(args) == 3 and args[0] == "--vault-sealed"
    counts = len(args) == 3 and args[0] == "--vault-counts"
    named = len(args) == 3 and args[0] == "--vault-name"
    if len(args) != 1 and not (vault or sealed or counts or named):
        print(
            "використання: check_bundle.py BUNDLE.tar | --vault-sealed vault-data.enc "
            "vault-meta.json | --vault vault-data.tar [REBUILT.tar] | --vault-counts "
            "REBUILT.tar vault-meta.json | --vault-name ПІДПИСАНА_НАЗВА vault-meta.json",
            file=sys.stderr,
        )
        return 2
    line = ""
    try:
        if named:
            refusals, line = vault_signed_stamp(args[1], args[2])
        elif sealed:
            refusals = check_vault_sealed(args[1], args[2])
        elif counts:
            refusals, line = vault_counts(args[1], args[2])
        elif vault:
            refusals = check_vault(args[1], args[2] if len(args) == 3 else None)
        else:
            refusals = check(args[0])
    except (OSError, tarfile.TarError) as error:
        if vault and len(args) == 3 and os.path.exists(args[2]):
            os.remove(args[2])
        print(f"пакет з основного не прочитано як tar: {error}", file=sys.stderr)
        return 2
    for refusal in refusals:
        print(PREFIX + refusal)
    if line and not refusals:
        print(line)
    return 1 if refusals else 0


if __name__ == "__main__":
    sys.exit(main())
