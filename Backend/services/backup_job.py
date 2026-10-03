"""The nightly encrypted backup, and the proof that it restores.

Split out of scheduler_service. Registered there under job_guard, twice: at
04:00 and again at 18:10, right after the evening export, so a failure at
17:00 cannot cost a whole shift's payroll data.
"""

import asyncio
import os
from datetime import datetime
from pathlib import Path
from urllib.parse import unquote, urlparse
from zoneinfo import ZoneInfo

from core.logger import logger
from core.permissions import Permission
from database.config import AsyncSessionLocal
from services.notification_prefs import filter_chats
from services.role_service import workers_with_permission
from services.telegram_service import notify_chats

GDRIVE_FOLDER_ID = os.getenv("GOOGLE_DRIVE_FOLDER_ID")

# A separate folder for database dumps. They used to land next to the daily
# attendance report, which meant everyone the reports folder was shared with
# (the bookkeeper, a manager) also received the full dump: names, phones, emails,
# tg_chat_id, password hashes and every worker's hourly rate.
# If the variable is unset the old behaviour remains, so the backup does not vanish entirely.
# "" rather than None for an unset folder: both helpers below already treat a
# falsy id as "no Drive configured", and the upload is what refuses first --
# prune only ever runs after a link came back.
GDRIVE_BACKUP_FOLDER_ID = os.getenv("GDRIVE_BACKUP_FOLDER_ID") or GDRIVE_FOLDER_ID or ""

# How many days the nightly copies are kept, and how many always survive.
BACKUP_KEEP_DAYS = int(os.getenv("BACKUP_KEEP_DAYS", 30))
BACKUP_KEEP_MINIMUM = int(os.getenv("BACKUP_KEEP_MINIMUM", 7))

# Passphrase for the nightly dump. Deliberately has no default: without it the
# backup job refuses to run rather than shipping the personnel file in the
# clear. Removing the public 'anyone' share left the Drive folder ACL as the
# only protection, and an ACL is one mis-click wide.
BACKUP_ENCRYPTION_KEY = os.getenv("BACKUP_ENCRYPTION_KEY")
KYIV_TZ = ZoneInfo("Europe/Kyiv")


# Every one of these was proven necessary by restoring a dump into an empty
# database, which is the only target a real recovery ever has:
#
#   --clean --if-exists  `--clean` alone emits bare `DROP TABLE public.work_logs;`.
#                        On a database that was just created nothing exists yet,
#                        so the first DROP is an error: a restore run properly
#                        (ON_ERROR_STOP=1) stopped on line 21 with nothing
#                        restored, and one run without it printed 103 errors and
#                        exited 0 -- which is worse, because the operator cannot
#                        tell the expected noise from the failure that matters.
#   --no-owner           the dump otherwise carries `ALTER TABLE ... OWNER TO admin`
#   --no-privileges      and the matching GRANTs. Restoring anywhere that role
#                        does not exist -- a rented box, a colleague's laptop, a
#                        fresh compose stack -- then fails on every object.
#
# tests/test_backup_restore.py fails if any of them is dropped again.
PG_DUMP_FLAGS = ("--clean", "--if-exists", "--no-owner", "--no-privileges")

# Throwaway database used to prove the backup restores. Created and dropped by
# the job; never the live one (see the guard in _verify_backup_restores).
RESTORE_CHECK_DB = "prometheya_restore_check"

# Verification restores the whole dump, so it costs roughly what the dump cost.
# It can be turned off, loudly, for an installation where that is too much.
BACKUP_VERIFY = os.getenv("BACKUP_VERIFY", "1").lower() not in ("0", "false", "no")

# Above this many megabytes the nightly report says the dump has grown heavy.
# Added with the instructions («З-11», 11.09.2026): a video attached to one is up
# to 50 MB and lands in every nightly dump, where it is paid three times —
# pg_dump, the encrypted upload, the restore check. 200 because the only
# measured figure in docs/backups.md is the catalogue's, about 36 MB for a
# model on each of eighteen cards: 200 leaves room for that five times over,
# and three full-size videos cross it. 0 switches the line off.
BACKUP_SIZE_WARN_MB = int(os.getenv("BACKUP_SIZE_WARN_MB", 200))


def size_warning(dump_size: int) -> str | None:
    """The report's line about the dump's weight, or None while it is under the threshold.

    A line in the success message and not a failure: the copy is good, and a
    backup job that refused to run because the plant filmed too much would be
    the worse outcome. What the line has to do is name the cause and the
    repair, because the person reading it at 04:05 did not upload the videos.
    """
    if BACKUP_SIZE_WARN_MB <= 0 or dump_size <= BACKUP_SIZE_WARN_MB * 1024 * 1024:
        return None
    return (
        f"Дамп більший за {BACKUP_SIZE_WARN_MB} МБ. Найважче в ньому — відео інструкцій: "
        "видаліть зайві або стисніть їх, інакше нічний бекап перестане вкладатися у свій час."
    )


def _pg_conn_args(parsed) -> list:
    """Host/port/user for the postgres client tools, from the SQLAlchemy URL."""
    return [
        "-h",
        parsed.hostname or "db",
        "-p",
        str(parsed.port or 5432),
        "-U",
        unquote(parsed.username or "postgres"),
    ]


def _pg_dbname(parsed) -> str:
    return (parsed.path or "/postgres").lstrip("/")


def build_pg_dump_command(parsed, dump_path: str) -> list:
    """The exact pg_dump invocation the backup uses. Separate so a test can read it."""
    return [
        "pg_dump",
        *_pg_conn_args(parsed),
        "-d",
        _pg_dbname(parsed),
        *PG_DUMP_FLAGS,
        "-f",
        dump_path,
    ]


async def _run(args: list, env: dict) -> tuple:
    """Runs a postgres client tool and returns (returncode, stderr)."""
    proc = await asyncio.create_subprocess_exec(
        *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=env,
    )
    stdout, stderr = await proc.communicate()
    return proc.returncode, stdout.decode(errors="replace"), stderr.decode(errors="replace")


async def _table_counts(parsed, env: dict, dbname: str) -> dict:
    """Row count per public table, read with psql so it works on any database."""
    names_sql = (
        "SELECT table_name FROM information_schema.tables "
        "WHERE table_schema='public' AND table_type='BASE TABLE' ORDER BY table_name"
    )
    code, out, err = await _run(
        ["psql", *_pg_conn_args(parsed), "-d", dbname, "-tAc", names_sql], env
    )
    if code != 0:
        raise RuntimeError(f"psql не зміг прочитати список таблиць у {dbname}: {err[:200]}")

    tables = [t.strip() for t in out.splitlines() if t.strip()]
    if not tables:
        return {}

    # Not an injection surface (S608): the names come from pg_tables of the
    # throwaway restore-check database — that is, from our own dump.
    union = " UNION ALL ".join(f"SELECT '{t}' AS t, count(*) FROM \"{t}\"" for t in tables)  # noqa: S608
    code, out, err = await _run(
        ["psql", *_pg_conn_args(parsed), "-d", dbname, "-tAF", "|", "-c", union], env
    )
    if code != 0:
        raise RuntimeError(f"psql не зміг порахувати рядки у {dbname}: {err[:200]}")

    counts = {}
    for line in out.splitlines():
        if "|" in line:
            name, _, value = line.partition("|")
            counts[name.strip()] = int(value.strip())
    return counts


async def _verify_backup_restores(parsed, env: dict, enc_path: str, key: str) -> str:
    """
    Restores the file that is about to be (or has just been) uploaded, into a
    throwaway database, and checks the factory comes back out of it.

    This exists because the two things that made the backup unrestorable were
    both invisible to any amount of looking at the file: it was the right size,
    it decrypted to the right bytes, and it restored nothing. A backup is not a
    backup until it has been restored, so the job restores it -- from the
    ciphertext, so what gets proven is the whole chain the disaster will use:
    decrypt, then psql with ON_ERROR_STOP=1, the way a careful person does it.

    Returns a one-line Ukrainian summary for the success message. Raises if the
    dump does not restore, which reaches the director through job_guard.
    """
    from core.backup_crypto import decrypt_file

    source_db = _pg_dbname(parsed)
    if source_db == RESTORE_CHECK_DB:
        raise RuntimeError(
            f"Перевірочна база не може збігатися з робочою ({source_db}). Перевірку скасовано."
        )

    plain_path = f"/tmp/{RESTORE_CHECK_DB}.sql"
    try:
        await asyncio.to_thread(decrypt_file, enc_path, plain_path, key)

        await _run(["dropdb", *_pg_conn_args(parsed), "--if-exists", RESTORE_CHECK_DB], env)
        code, _, err = await _run(["createdb", *_pg_conn_args(parsed), RESTORE_CHECK_DB], env)
        if code != 0:
            raise RuntimeError(f"Не вдалося створити перевірочну базу: {err[:200]}")

        # ON_ERROR_STOP is the whole point. Without it psql walks past a fatal
        # error and exits 0, leaving a half-restored database that looks fine.
        code, _, err = await _run(
            [
                "psql",
                *_pg_conn_args(parsed),
                "-d",
                RESTORE_CHECK_DB,
                "-q",
                "-v",
                "ON_ERROR_STOP=1",
                "-f",
                plain_path,
            ],
            env,
        )
        if code != 0:
            last = err.strip().splitlines()[-1] if err.strip() else "?"
            raise RuntimeError(f"Дамп не відновлюється: {last[:300]}")

        before = await _table_counts(parsed, env, source_db)
        after = await _table_counts(parsed, env, RESTORE_CHECK_DB)

        missing = sorted(set(before) - set(after))
        if missing:
            raise RuntimeError(f"Після відновлення бракує таблиць: {', '.join(missing)}")

        # The live database keeps working while the dump is restored, so a row
        # added in between is expected. Fewer rows than the dump held is not.
        short = {t: (before[t], after[t]) for t in before if after[t] < before[t]}
        if short:
            detail = ", ".join(f"{t}: {b}->{a}" for t, (b, a) in sorted(short.items()))
            raise RuntimeError(f"Після відновлення бракує рядків ({detail})")

        total = sum(after.values())
        logger.info(f"[BACKUP] Restore check passed: {len(after)} tables, {total} rows.")
        return f"✅ Копію перевірено відновленням: {len(after)} таблиць, {total} рядків."
    finally:
        await _run(["dropdb", *_pg_conn_args(parsed), "--if-exists", RESTORE_CHECK_DB], env)
        Path(plain_path).unlink(missing_ok=True)


async def _dump_database(parsed, dump_env: dict, dump_path: str) -> int:
    """Runs pg_dump and returns the dump's size; raises on anything doubtful."""
    code, _, stderr = await _run(build_pg_dump_command(parsed, dump_path), dump_env)

    if code != 0:
        # There used to be a quiet return here: the backup failed and management received
        # nothing. Silence became indistinguishable from success.
        raise RuntimeError(f"pg_dump завершився з кодом {code}: {stderr[:400]}")

    # An empty or suspiciously small dump is worse than none:
    # it looks like a backup but will restore nothing.
    dump_path_p = Path(dump_path)
    dump_size = dump_path_p.stat().st_size if dump_path_p.exists() else 0
    if dump_size < 1024:
        raise RuntimeError(f"Дамп підозріло малий ({dump_size} байт) — вважаємо його непридатним.")
    return dump_size


async def _encrypt_and_upload(
    dump_path: str, enc_path: str, file_name: str, dump_size: int, key: str
):
    """Seals the dump, destroys the plaintext, and streams the ciphertext to Drive."""
    from core.backup_crypto import encrypt_file
    from services.gdrive_service import upload_backup_to_drive

    # AES-256-GCM, key derived from the passphrase with scrypt. Runs in a
    # worker thread: it is CPU-bound file I/O, and blocking the event loop
    # here would stall every request for the length of the backup.
    enc_size = await asyncio.to_thread(encrypt_file, dump_path, enc_path, key)
    logger.info(f"[BACKUP] Дамп зашифровано: {dump_size} Б -> {enc_size} Б ({file_name})")

    # The plaintext dump dies here, before anything leaves the process --
    # not in a cleanup step that an upload failure could skip.
    Path(dump_path).unlink()

    # Streamed straight from disk instead of io.BytesIO(f.read()): the
    # dump only grows, and there is no reason to hold a second copy of it
    # in the container's memory while Google is uploading the first.
    with Path(enc_path).open("rb") as f:
        return await asyncio.to_thread(
            upload_backup_to_drive, f, file_name, GDRIVE_BACKUP_FOLDER_ID
        )


async def _notify_backup_success(dump_size: int, link: str, verify_note: str, removed: int):
    """Tells whoever answers for the system that the copy is up, verified (or
    loudly not), and pruned.

    Chosen by the right and not by a role code. Until «Ж-1b» (05.09.2026) this
    query read `system_role == "super_admin"`, and that literal named two
    phones only because two people happened to wear the top bundle — the
    director and the shift supervisor. The batch moved the shift supervisor
    onto «Керівник зміни», so the literal would have shrunk to one phone with
    nothing said anywhere, and a backup report that stops arriving looks
    exactly like a backup report that has nothing to say.

    MANAGE_SYSTEM is the right this message is about: the audit log, the
    printer registry, the system settings. The message also carries a Drive
    link to the sealed personnel file — names, phones, hashes, rates — so the
    audience has to be the narrowest one that can act on it. Today that is
    «Директор» and «Програміст», and deliberately NOT «Керівник зміни»: he
    settles the working day, he does not hold the restore.

    It is also exactly who `job_guard` tells when this job CRASHES
    (`telegram_service`, the same right and the same `skip_hidden`), and the
    pair has to match. Whoever hears «бекап успішний» must be the one who
    notices when it stops arriving, or the silence means nothing.

    `skip_hidden=False` for that reason too: stealth keeps somebody out of the
    plant's mailing lists, not out of the proof that its backups exist.
    """
    async with AsyncSessionLocal() as db:
        recipients = await workers_with_permission(db, Permission.MANAGE_SYSTEM, skip_hidden=False)
        chat_ids = await filter_chats(db, "backup_ok", recipients)

        size_mb = dump_size / (1024 * 1024)
        msg = (
            f"💾 <b>БЕКАП СИСТЕМИ УСПІШНИЙ!</b>\n\n"
            f"База даних збережена ({size_mb:.1f} МБ), файл зашифровано.\n"
        )
        # Right under the size it is about, and marked the way the report
        # already marks the verification that was switched off.
        warning = size_warning(dump_size)
        if warning:
            logger.warning(f"[BACKUP] {warning}")
            msg += f"⚠️ {warning}\n"
        msg += f"{verify_note}\n🔗 <a href='{link}'>Завантажити копію (.sql.enc)</a>"
        if removed:
            msg += f"\n\n🧹 Прибрано застарілих копій: {removed}"

        await notify_chats(chat_ids, msg)


def backup_database_url() -> str | None:
    """
    The URL the dump connects with: BACKUP_DATABASE_URL, else DATABASE_URL.

    After the «И-8» window DATABASE_URL is the app's role and BACKUP_DATABASE_URL
    is `prometheya_backup` (scripts/db_roles.sql): it reads every table and
    writes none here, and holds CREATEDB for the restore check's throwaway
    database. Empty counts as unset -- deploy.yml writes the line only once the
    secret exists, but a hand-edited .env may carry `BACKUP_DATABASE_URL=`.
    """
    return os.getenv("BACKUP_DATABASE_URL") or os.getenv("DATABASE_URL")


async def auto_backup_database():
    """Automatic PostgreSQL backup at 04:00"""
    logger.info("[BACKUP] Запуск автоматичного резервного копіювання БД...")
    try:
        db_url = backup_database_url()
        if not db_url:
            logger.error("[BACKUP] DATABASE_URL не знайдено, бекап скасовано!")
            return

        # Checked before pg_dump runs, not after: there is no point spending
        # minutes dumping a database we have already decided not to upload.
        if not BACKUP_ENCRYPTION_KEY:
            raise RuntimeError(
                "BACKUP_ENCRYPTION_KEY не задано. Бекап скасовано: без ключа дамп "
                "з ПІБ, телефонами, хешами PIN і ставками поїхав би на Google Drive "
                "у відкритому вигляді."
            )

        date_str = datetime.now(KYIV_TZ).strftime("%Y-%m-%d_%H-%M")
        base_name = f"prometheya_db_backup_{date_str}.sql"
        file_name = f"{base_name}.enc"
        dump_path = f"/tmp/{base_name}"
        enc_path = f"/tmp/{file_name}"

        # pg_dump does not understand the SQLAlchemy scheme (postgresql+psycopg://) --
        # which is exactly why the nightly backup failed every night, with the error only
        # written to the log. The password goes through PGPASSWORD, not the command line:
        # process arguments are visible to anyone who runs ps in the same container.
        parsed = urlparse(db_url.replace("+psycopg", "").replace("+asyncpg", ""))
        dump_env = {**os.environ}
        if parsed.password:
            dump_env["PGPASSWORD"] = unquote(parsed.password)

        dump_size = await _dump_database(parsed, dump_env, dump_path)

        from services.gdrive_service import prune_old_backups

        try:
            # The key is passed down after the guard above, so the helper never
            # has to re-decide what a missing key means.
            link = await _encrypt_and_upload(
                dump_path, enc_path, file_name, dump_size, BACKUP_ENCRYPTION_KEY
            )

            # Verified after the upload, deliberately. If the copy turns out not
            # to restore we want it on Drive anyway -- an unverified copy still
            # beats no copy -- and the job to fail loudly rather than the file to
            # be withheld. What must not happen is the message saying the backup
            # succeeded when nobody has established that it can be restored.
            if BACKUP_VERIFY:
                verify_note = await _verify_backup_restores(
                    parsed, dump_env, enc_path, BACKUP_ENCRYPTION_KEY
                )
            else:
                verify_note = "⚠️ Перевірку відновлення вимкнено (BACKUP_VERIFY=0)."
                logger.warning(
                    "[BACKUP] BACKUP_VERIFY is off: this copy has not been restored, "
                    "so nothing here establishes that it can be."
                )
        finally:
            for path in (dump_path, enc_path):
                Path(path).unlink(missing_ok=True)

        if not link:
            raise RuntimeError("Дамп створено, але завантажити його на Google Диск не вдалося.")

        # Old copies are pruned only after the new one has uploaded successfully.
        removed = await asyncio.to_thread(
            prune_old_backups, GDRIVE_BACKUP_FOLDER_ID, BACKUP_KEEP_DAYS, BACKUP_KEEP_MINIMUM
        )

        await _notify_backup_success(dump_size, link, verify_note, removed)

    except Exception as e:
        # A silent backup failure is the worst case of all: the absence of copies is
        # discovered at exactly the moment they are needed.
        logger.error(f"[BACKUP CRITICAL] КРИТИЧНА ПОМИЛКА: {e}", exc_info=True)
        raise
