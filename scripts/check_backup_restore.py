"""Proves the nightly backup can be restored.

A backup is not a backup until it has been restored. This one had never been,
and it did not restore: the dump was the right size, it decrypted to the right
bytes, and `psql -v ON_ERROR_STOP=1` stopped on line 13 leaving an empty
database. Two independent causes, either one sufficient --

  * the backend image installed an unpinned `postgresql-client`, which resolved
    to PostgreSQL 17 while the server is 15. pg_dump 17 writes
    `SET transaction_timeout = 0;` into every dump, and that parameter does not
    exist before 17;
  * `pg_dump -c` without `--if-exists` emits bare DROP statements, and the
    target of a real restore is a database that was just created, where none of
    those objects exist yet.

-- and neither is visible from anything short of actually restoring the file.

So this runs the whole chain the way the 04:00 job runs it, using that job's own
code: dump with `build_pg_dump_command`, encrypt with `core.backup_crypto`, then
call `_verify_backup_restores` -- the function the job itself calls -- so what
CI proves is the shipping path, not a copy of it that could drift from it.

Calling the real function stops the *behaviour* drifting; it does not stop the
call itself from going stale, and once it did: the key became a parameter and
this file kept passing three arguments. `scripts/` sits above Backend/, where
mypy's `files = ["."]` is rooted, so nothing typed the call and CI was the
first thing to notice. Which it did, on the first run -- but locally, only
running this script catches an argument list that no longer matches.

    DATABASE_URL=postgresql+psycopg://... python scripts/check_backup_restore.py

Run from the repo root or inside the backend container. Needs pg_dump, psql,
createdb, dropdb and CREATE DATABASE rights. The scratch database is dropped at
the end whether or not the check passes.
"""
from __future__ import annotations

import asyncio
import os
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import unquote, urlparse


def _backend_dir() -> Path:
    """
    Where the backend package lives: Backend/ in a checkout, /app in the image.
    Same reason as check_migration_repairs.py -- running this against the
    container's database is the quickest way to try it.
    """
    here = Path(__file__).resolve().parent
    for candidate in (here.parent / "Backend", here.parent, Path("/app")):
        if (candidate / "services" / "scheduler_service.py").is_file():
            return candidate
    sys.exit("Backend/ not found -- run this from the repo root or the backend container")


sys.path.insert(0, str(_backend_dir()))

# A passphrase for this check only. The real one is a GitHub Secret and an env
# var on the server, and neither comes anywhere near here.
os.environ.setdefault("BACKUP_ENCRYPTION_KEY", "check-only-passphrase-not-a-secret")

failures: list[str] = []


def check(condition: bool, description: str) -> None:
    print(f"  {'ok  ' if condition else 'FAIL'}  {description}")
    if not condition:
        failures.append(description)


def _major(text: str) -> str:
    """'pg_dump (PostgreSQL) 15.18 (Debian ...)' -> '15'."""
    match = re.search(r"\)\s+(\d+)", text)
    return match.group(1) if match else "?"


async def main() -> int:
    from core.backup_crypto import encrypt_file
    from services import backup_job as sched

    db_url = os.getenv("DATABASE_URL")
    if not db_url:
        sys.exit("DATABASE_URL is not set")

    parsed = urlparse(db_url.replace("+psycopg", "").replace("+asyncpg", ""))
    env = {**os.environ}
    if parsed.password:
        env["PGPASSWORD"] = unquote(parsed.password)

    source_db = sched._pg_dbname(parsed)
    conn_args = sched._pg_conn_args(parsed)

    print("client and server")
    client = subprocess.run(["pg_dump", "--version"], capture_output=True, text=True).stdout
    server = subprocess.run(
        ["psql", *conn_args, "-d", source_db, "-tAc", "SHOW server_version"],
        capture_output=True, text=True, env=env,
    ).stdout.strip()
    print(f"        pg_dump {client.strip()}  |  server {server}")
    check(
        _major(client) == server.split(".")[0],
        f"the pg_dump major matches the server major ({_major(client)} vs {server.split('.')[0]})",
    )

    print("\n the dump carries the flags that make it restorable")
    command = sched.build_pg_dump_command(parsed, "/tmp/x.sql")
    for flag in ("--clean", "--if-exists", "--no-owner", "--no-privileges"):
        check(flag in command, f"pg_dump is called with {flag}")

    print("\n dump -> encrypt -> decrypt -> restore")
    # Seeded so the check does not run against an empty database: an empty one
    # restores trivially and would prove nothing.
    subprocess.run(
        ["psql", *conn_args, "-d", source_db, "-q", "-c",
         "INSERT INTO materials (name, unit, current_stock) "
         "VALUES ('Перевірка відновлення', 'кг', 1) ON CONFLICT DO NOTHING"],
        capture_output=True, text=True, env=env,
    )

    # An empty database restores trivially and its row counts match trivially,
    # so the check would pass while proving nothing.
    counts = await sched._table_counts(parsed, env, source_db)
    check(sum(counts.values()) > 0, f"the source database has rows to lose ({sum(counts.values())})")

    # One passphrase, read once, handed to both halves of the chain. Encrypting
    # with one and decrypting with another is the sort of thing a check like
    # this is supposed to catch, not commit.
    key = os.environ["BACKUP_ENCRYPTION_KEY"]

    dump_path, enc_path = "/tmp/restore_check.sql", "/tmp/restore_check.sql.enc"
    try:
        code, _, err = await sched._run(sched.build_pg_dump_command(parsed, dump_path), env)
        check(code == 0, f"pg_dump succeeds{'' if code == 0 else f': {err[:200]}'}")
        if code != 0:
            return 1

        size = os.path.getsize(dump_path)
        await asyncio.to_thread(
            encrypt_file, dump_path, enc_path, key
        )
        print(f"        dump {size} B -> ciphertext {os.path.getsize(enc_path)} B")

        # The job's own verification, called the way the job calls it.
        try:
            note = await sched._verify_backup_restores(parsed, env, enc_path, key)
            check(True, f"the encrypted backup restores into an empty database — {note}")
        except Exception as exc:
            check(False, f"the encrypted backup restores into an empty database: {exc}")

        print("\n the check itself can fail")
        # A check nobody has seen fail is indistinguishable from a broken one.
        # A truncated ciphertext must not pass as a restorable backup.
        broken = "/tmp/restore_check_broken.sql.enc"
        with open(enc_path, "rb") as src, open(broken, "wb") as dst:
            dst.write(src.read()[: size // 2])
        try:
            await sched._verify_backup_restores(parsed, env, broken, key)
            check(False, "a truncated backup is rejected")
        except Exception:
            check(True, "a truncated backup is rejected")
        finally:
            if os.path.exists(broken):
                os.remove(broken)
    finally:
        for path in (dump_path, enc_path):
            if os.path.exists(path):
                os.remove(path)
        # Belt and braces: _verify_backup_restores drops it too, but a crash
        # between createdb and its own finally must not leave one behind.
        await sched._run(
            ["dropdb", *conn_args, "--if-exists", sched.RESTORE_CHECK_DB], env
        )

    if failures:
        print(f"\n  FAILED: {len(failures)} check(s)")
        for item in failures:
            print(f"    - {item}")
        return 1

    print("\n  OK: the nightly backup restores, and the check that says so can fail.")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
