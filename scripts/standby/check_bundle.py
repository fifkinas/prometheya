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
    python3 check_bundle.py --vault vault-data.tar [REBUILT.tar]

The second form reads the password vault's copy («И-5a») -- a tar inside the
bundle, written by the primary's backend (services/vault_backup.py) and
unpacked by root into a docker volume -- by the same rules before restore_vault
(lib.sh) extracts it: only regular files and directories, only the names
Vaultwarden keeps in its data directory, no `..`, no absolute path, no link,
no special bit, no group- or world-writable mode, nothing after the archive's
end. With REBUILT the accepted members are written there afresh, and only
that file is ever extracted.

Standard library only, run by the host's python -- never by an image the
primary built. Exit 0: the bundle may be unpacked. Exit 1: one Ukrainian line
per refusal on stdout. Exit 2: the file is not a tar at all.
"""

from __future__ import annotations

import os
import re
import sys
import tarfile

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
        # The password vault («И-5a»): its env_file and its data's copy.
        "./vault/.env",
        "./vault-data.tar",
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


def main(argv: list[str] | None = None) -> int:
    # A bare "\n" on every platform: the shell takes the first line as the
    # Telegram reason, and a Windows "\r" would ride along on the dev machine.
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", newline="\n")
    args = sys.argv[1:] if argv is None else argv
    vault = len(args) in (2, 3) and args[0] == "--vault"
    if len(args) != 1 and not vault:
        print(
            "використання: check_bundle.py BUNDLE.tar | --vault vault-data.tar [REBUILT.tar]",
            file=sys.stderr,
        )
        return 2
    try:
        if vault:
            refusals = check_vault(args[1], args[2] if len(args) == 3 else None)
        else:
            refusals = check(args[0])
    except (OSError, tarfile.TarError) as error:
        if vault and len(args) == 3 and os.path.exists(args[2]):
            os.remove(args[2])
        print(f"пакет з основного не прочитано як tar: {error}", file=sys.stderr)
        return 2
    for line in refusals:
        print(PREFIX + line)
    return 1 if refusals else 0


if __name__ == "__main__":
    sys.exit(main())
