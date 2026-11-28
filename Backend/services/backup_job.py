"""The nightly encrypted backup, and the proof that it restores.

Split out of scheduler_service. Registered there under job_guard, twice: at
04:00 and again at 18:10, right after the evening export, so a failure at
17:00 cannot cost a whole shift's payroll data. Since «И-1» (18.10.2026) the
programmer can also press it from «Система», and download a sealed copy that
never touches Drive (`seal_manual_copy`).
"""

import asyncio
import html
import io
import json
import os
import re
import secrets
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any, BinaryIO
from urllib.parse import unquote, urlparse
from zoneinfo import ZoneInfo

from core.logger import logger
from core.permissions import Permission
from core.quarantine import is_quarantined
from core.redis_client import redis_client
from core.timeutils import now_kyiv
from database.config import AsyncSessionLocal
from services.notification_prefs import filter_chats
from services.role_service import workers_with_permission
from services.telegram_service import notify_chats

if TYPE_CHECKING:
    # For the annotation only: the Drive helpers are imported inside the
    # functions that call them, as they always were here.
    from services.gdrive_service import DriveUpload

# When the job runs, as (hour, minute) in Kyiv time. scheduler_service builds
# its two CronTriggers from this, and the «Система» card reads it, so the panel
# can never name a time the scheduler does not keep.
BACKUP_SCHEDULE: tuple[tuple[int, int], ...] = ((4, 0), (18, 10))

# What the job remembers between runs («И-1»). Redis, not a table: the only
# reader is one card that asks «when was the last good copy», and a row per
# night in the database would be 730 rows a year for a machine's report that
# already goes to Telegram. Lost on a Redis restart -- the card says so.
BACKUP_LAST_KEY = "backup:last"
# The lock a run holds, so a pressed copy cannot collide with a scheduled one
# (both would restore into the same `prometheya_restore_check`). Expires on
# its own after half an hour: a process killed mid-run must not lock the
# button forever, and no copy so far has taken a tenth of that.
BACKUP_RUNNING_KEY = "backup:running"
BACKUP_LOCK_SECONDS = 1800

# The job's refusal without a key, also said by the panel's «Зробити копію зараз».
NO_KEY_REFUSAL = (
    "BACKUP_ENCRYPTION_KEY не задано. Бекап скасовано: без ключа дамп "
    "з ПІБ, телефонами, хешами PIN і ставками поїхав би на Google Drive "
    "у відкритому вигляді."
)

# The job's sentence when the dump could not reach Drive. Until «И-7a» it was
# all anybody saw -- the cause (a revoked token, a folder nobody could find)
# stayed in the log. Now the upload's own reason follows the colon, and
# job_guard's Telegram alert and the card's `backup:last.error` carry it.
UPLOAD_FAILED = "Дамп створено, але завантажити його на Google Диск не вдалося"


def upload_failure(reason: str | None) -> str:
    """«Дамп створено, але … не вдалося: <the reason>», or the bare sentence without one."""
    return f"{UPLOAD_FAILED}: {reason}" if reason else f"{UPLOAD_FAILED}."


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
) -> "DriveUpload":
    """Seals the dump, destroys the plaintext, and streams the ciphertext to Drive.

    Returns the upload's outcome: the link, or the reason there is none
    («И-7a») -- the sentence `_backup_once` raises with.
    """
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


def _report_lines(late: dict[str, Any] | None = None, *, holes: str | None = None) -> list[str]:
    """The success message's lines about how this copy reached Drive, beyond the usual ones.

    One function for every such line, so a new one is a line here and never a
    second message path. «И-13» (P-170 D8): a copy that went up late says so --
    «⏱ Копію від 18:10 довантажено о 18:12 з 2-ї спроби. Перша спроба: …» --
    so the blip is known without an alarm. «И-14» (P-172 D6): the server's own
    holes of the last 24 hours, said once where the system's reader already
    looks -- «⚠️ За добу сервер був без зв'язку …» (`uplink.holes_line`).
    """
    lines: list[str] = []
    if late:
        made = _at(late.get("made_at"))
        delivered = _at(late.get("delivered_at"))
        first = html.escape(_full_stop(str(late.get("first_reason") or "причину не названо")))
        lines.append(
            f"⏱ Копію від {_clock(made)} довантажено о {_clock(delivered)} "
            f"з {late.get('tries')}-ї спроби. Перша спроба: {first}"
        )
    if holes:
        lines.append(holes)
    return lines


async def _notify_backup_success(
    dump_size: int,
    link: str,
    verify_note: str,
    removed: int,
    vault_note: str | None = None,
    *,
    late: dict[str, Any] | None = None,
):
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
        msg += f"{verify_note}\n"
        if vault_note:
            # «И-5a»: the vault's sealed copy beside the dump, or why there is none.
            msg += f"{vault_note}\n"
        from services import uplink

        holes = await uplink.holes_line(now_kyiv())
        for line in _report_lines(late, holes=holes):
            msg += f"{line}\n"
        msg += f"🔗 <a href='{link}'>Завантажити копію (.sql.enc)</a>"
        if removed:
            # The trash, not a deletion («И-7a»): Google empties it after 30 days.
            msg += f"\n\n🧹 Прибрано в кошик застарілих копій: {removed}"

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


def _dump_target(db_url: str) -> tuple[Any, dict]:
    """The parsed URL and the environment the postgres client tools run with.

    pg_dump does not understand the SQLAlchemy scheme (postgresql+psycopg://) --
    which is exactly why the nightly backup once failed every night, with the
    error only written to the log. The password goes through PGPASSWORD, not the
    command line: process arguments are visible to anyone who runs ps in the
    same container.
    """
    parsed = urlparse(db_url.replace("+psycopg", "").replace("+asyncpg", ""))
    dump_env = {**os.environ}
    if parsed.password:
        dump_env["PGPASSWORD"] = unquote(parsed.password)
    return parsed, dump_env


def _plain_note(note: str) -> str:
    """The restore line without the Telegram message's leading mark, for the card."""
    return note.lstrip("✅⚠️ ").strip()


def _decode(raw: Any) -> dict | None:
    if not raw:
        return None
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return None
    return value if isinstance(value, dict) else None


async def claim_backup_lock(by: str | None) -> tuple[bool, dict | None]:
    """Take `backup:running` for one run: (True, None) when taken, (False, holder) when not.

    `SET NX EX`, so two claims cannot both win. No Redis means no lock and no
    memory, and the job runs exactly as it did before «И-1» -- (True, None)
    then too: a copy that did not run because a supporting service broke is
    the worst trade this job could make.
    """
    value = {"since": now_kyiv().isoformat(timespec="seconds"), "by": by}
    try:
        taken = await redis_client.set(
            BACKUP_RUNNING_KEY,
            json.dumps(value, ensure_ascii=False),
            nx=True,
            ex=BACKUP_LOCK_SECONDS,
        )
        if taken:
            return True, None
        return False, _decode(await redis_client.get(BACKUP_RUNNING_KEY)) or {}
    except Exception as exc:
        logger.warning(f"[BACKUP] Redis did not answer the lock, running without one: {exc}")
        return True, None


async def release_backup_lock() -> None:
    """Let go of `backup:running` when the run it was taken for never starts.

    The route takes the lock before it writes its journal line; a commit that
    fails there must not leave the card saying «Створюється…» for half an hour
    over a run nobody started.
    """
    try:
        await redis_client.delete(BACKUP_RUNNING_KEY)
    except Exception as exc:
        logger.warning(f"[BACKUP] Redis did not let go of the lock: {exc}")


async def read_backup_state() -> tuple[dict | None, dict | None]:
    """(running, last) for the card; either is None when Redis holds nothing or is down."""
    try:
        running, last = await redis_client.mget(BACKUP_RUNNING_KEY, BACKUP_LAST_KEY)
    except Exception as exc:
        logger.warning(f"[BACKUP] Redis did not answer the panel's read: {exc}")
        return None, None
    return _decode(running), _decode(last)


async def _finish(started_by: str | None, outcome: dict, error: str | None) -> None:
    """Remember how this run ended and let the next one in.

    Released unconditionally rather than compared with the value this run
    wrote: the only way the key could belong to somebody else is a run that
    outlived its 30-minute lock, and none has come within a tenth of it.
    """
    record = {
        "at": now_kyiv().isoformat(timespec="seconds"),
        "ok": error is None,
        "size_bytes": outcome.get("size_bytes"),
        "verify_note": outcome.get("verify_note"),
        "link": outcome.get("link"),
        "started_by": started_by,
        "error": error,
        # «И-13»: the copy Drive did not take waits on the server, and when
        # the next try is. The card reads the spool itself for the details.
        "kept": bool(outcome.get("kept")),
        "next_try_at": outcome.get("next_try_at"),
    }
    try:
        await redis_client.set(BACKUP_LAST_KEY, json.dumps(record, ensure_ascii=False))
        await redis_client.delete(BACKUP_RUNNING_KEY)
    except Exception as exc:
        logger.warning(f"[BACKUP] Redis did not keep the run's outcome: {exc}")


async def auto_backup_database(started_by: str | None = None, *, claimed: bool = False):
    """The PostgreSQL backup: at 04:00 and 18:10 by the scheduler, or pressed in «Система».

    `started_by` is the person who pressed «Зробити копію зараз», None for the
    scheduler. `claimed` says the caller already holds `backup:running` -- the
    panel's route takes it itself, so its 409 cannot race the background run.
    A scheduled run that meets the lock skips: a pressed copy is already making
    exactly what it would have made.

    However the run ends, `backup:last` says so; the exception is re-raised
    after that, so job_guard still reaches Telegram (invariant 22).
    """
    if not claimed:
        taken, holder = await claim_backup_lock(started_by)
        if not taken:
            holder = holder or {}
            logger.info(
                f"[BACKUP] A copy is already being made (since {holder.get('since')}, "
                f"by {holder.get('by') or 'the schedule'}); this run skips."
            )
            return

    outcome: dict[str, Any] = {}
    # Overwritten on every path that ends normally; what remains says the run
    # was cut off from outside (a cancelled task, a stopped container).
    error: str | None = "Копію перервано до завершення."
    try:
        error = await _backup_once(outcome)
    except Exception as e:
        error = str(e) or type(e).__name__
        # A silent backup failure is the worst case of all: the absence of copies is
        # discovered at exactly the moment they are needed.
        logger.error(f"[BACKUP CRITICAL] КРИТИЧНА ПОМИЛКА: {e}", exc_info=True)
        raise
    finally:
        await _finish(started_by, outcome, error)


async def _backup_once(outcome: dict[str, Any]) -> str | None:
    """One run of the chain. Fills `outcome` as it goes; returns the reason it
    stopped without raising, or None when the copy is up.

    Two reasons are returned rather than raised: no database URL, and «И-13»'s
    copy that Drive did not take for a cause that can heal by itself -- it is
    kept in the spool, `deliver_kept_copies` sends it, and that job owns the
    alarm (P-170 D5; a test proves a Drive that never answers produces exactly
    one).
    """
    logger.info("[BACKUP] Запуск автоматичного резервного копіювання БД...")
    db_url = backup_database_url()
    if not db_url:
        logger.error("[BACKUP] DATABASE_URL не знайдено, бекап скасовано!")
        return "DATABASE_URL не знайдено, бекап скасовано."

    # Checked before pg_dump runs, not after: there is no point spending
    # minutes dumping a database we have already decided not to upload.
    if not BACKUP_ENCRYPTION_KEY:
        raise RuntimeError(NO_KEY_REFUSAL)

    started = now_kyiv()
    date_str = started.strftime("%Y-%m-%d_%H-%M")
    base_name = f"prometheya_db_backup_{date_str}.sql"
    file_name = f"{base_name}.enc"
    # The plaintext never leaves the container's own /tmp. The sealed file is
    # written straight into the spool when it is there (P-170 D2), so keeping
    # it is not a second step that can fail on its own; without the volume (a
    # local stack) it is /tmp and exactly the behaviour before «И-13».
    spool_problem = await asyncio.to_thread(_spool_problem)
    dump_path = f"/tmp/{base_name}"
    enc = (BACKUP_SPOOL_DIR if spool_problem is None else Path("/tmp")) / file_name

    parsed, dump_env = _dump_target(db_url)

    dump_size = await _dump_database(parsed, dump_env, dump_path)
    outcome["size_bytes"] = dump_size

    keep_copy = False
    verify_failed: Exception | None = None
    evicted: list[str] = []
    meta: dict[str, Any] = {}
    try:
        # The key is passed down after the guard above, so the helper never
        # has to re-decide what a missing key means.
        upload = await _encrypt_and_upload(
            dump_path, str(enc), file_name, dump_size, BACKUP_ENCRYPTION_KEY
        )
        link = upload.link
        outcome["link"] = link

        # Verified after the upload, deliberately. If the copy turns out not
        # to restore we want it on Drive anyway -- an unverified copy still
        # beats no copy -- and the job to fail loudly rather than the file to
        # be withheld. What must not happen is the message saying the backup
        # succeeded when nobody has established that it can be restored.
        if BACKUP_VERIFY:
            try:
                verify_note = await _verify_backup_restores(
                    parsed, dump_env, str(enc), BACKUP_ENCRYPTION_KEY
                )
            except Exception as exc:
                if link:
                    raise
                # Not on Drive either: the copy is kept all the same (an
                # unverified copy still beats no copy), and the run raises.
                verify_failed = exc
                verify_note = f"⚠️ Перевірка відновлення не пройшла: {exc}"
        else:
            verify_note = "⚠️ Перевірку відновлення вимкнено (BACKUP_VERIFY=0)."
            logger.warning(
                "[BACKUP] BACKUP_VERIFY is off: this copy has not been restored, "
                "so nothing here establishes that it can be."
            )
        outcome["verify_note"] = _plain_note(verify_note)

        if not link and spool_problem is None:
            failed = now_kyiv()
            reason = upload.reason or "причину не названо"
            meta = {
                "made_at": started.isoformat(timespec="seconds"),
                "dump_size": dump_size,
                "verify_note": verify_note,
                "reason": reason,
                "first_reason": reason,
                "tries": 1,
                "failed_at": failed.isoformat(timespec="seconds"),
                "next_try_at": _next_try(failed, 1).isoformat(timespec="seconds"),
                # Told by this run below, so the 20-minute alarm must not tell it again.
                "alerted": (not upload.retryable) or verify_failed is not None,
                "evicted": [],
            }
            try:
                evicted = await asyncio.to_thread(_keep, enc, meta)
                keep_copy = True
            except OSError as exc:
                spool_problem = (
                    f"запис у {BACKUP_SPOOL_DIR} не вдався "
                    f"({type(exc).__name__}: {exc.strerror or exc})"
                )
    finally:
        Path(dump_path).unlink(missing_ok=True)
        if not keep_copy:
            enc.unlink(missing_ok=True)
            _sidecar(enc).unlink(missing_ok=True)

    if not link:
        message = upload_failure(upload.reason)
        head = [str(verify_failed)] if verify_failed is not None else []
        if not keep_copy:
            # P-170 D6: the delete-and-raise of before «И-13», and why it is that.
            raise RuntimeError(
                " ".join(
                    [
                        *head,
                        _full_stop(message),
                        f"Зберегти копію на сервері теж не вдалося: {spool_problem}.",
                    ]
                )
            )
        outcome["kept"] = True
        outcome["next_try_at"] = meta["next_try_at"]
        if meta["alerted"]:
            # A cause that cannot heal by itself (a refused key, a full Drive,
            # a folder nobody can see) is told now; the copy still waits.
            raise RuntimeError(
                " ".join(
                    [*head, _full_stop(message), KEPT_SENTENCE, *map(_evicted_sentence, evicted)]
                )
            )
        logger.error(
            f"[BACKUP] {message}. The sealed copy waits in {BACKUP_SPOOL_DIR}; "
            f"the retry job tries again at {meta['next_try_at']}."
        )
        return message

    vault_note, removed = await _after_upload(date_str)
    await _notify_backup_success(dump_size, link, verify_note, removed, vault_note)
    # P-170 D7: a copy that just reached Drive proves the road is open, so
    # whatever waits in the spool follows it now, oldest first. It can never
    # spoil this run's success: the minute job owns the alarm.
    try:
        await deliver_kept_copies(force=True)
    except Exception:
        logger.exception("[BACKUP] The waiting copies did not follow the new one")
    return None


async def _after_upload(date_str: str) -> tuple[str | None, int]:
    """What follows a copy on Drive, the run's and a kept one's alike: the vault, the prune.

    Returns the vault's report line and how many old copies went to the trash.
    """
    from services.gdrive_service import prune_old_backups

    # The password vault's part («И-5a»), after the database's: the dump is
    # the copy the plant cannot do without, and nothing about the vault may
    # stand in its way.
    vault_note, vault_uploaded = await _backup_vault(date_str)

    # Old copies are pruned only after the new one has uploaded successfully.
    removed = await asyncio.to_thread(
        prune_old_backups, GDRIVE_BACKUP_FOLDER_ID, BACKUP_KEEP_DAYS, BACKUP_KEEP_MINIMUM
    )
    if vault_uploaded:
        # The vault's copies by their own prefix and their own minimum, so a
        # night of two files never halves the dumps' seven-copy floor. Each
        # night is three files under that prefix (the copy, its .sig, the
        # sign.pub), so the floor counts files three to a night.
        removed += await asyncio.to_thread(
            prune_old_backups,
            GDRIVE_BACKUP_FOLDER_ID,
            BACKUP_KEEP_DAYS,
            BACKUP_KEEP_MINIMUM * VAULT_DRIVE_FILES_PER_NIGHT,
            prefix=VAULT_BACKUP_NAME_PREFIX,
        )
    return vault_note, removed


# --- «И-13»: a copy whose upload failed waits on the server (P-170) ----------

# Where a sealed copy waits when Drive did not take it (D1): the named volume
# `backup_spool`, the backend's alone. The image creates the directory owned by
# `app` (Backend/Dockerfile, the `models` spool's twin), so the volume is born
# writable. A waiting room, not an archive: `_deliver` empties it, it is not in
# the dump, and nothing else reads it. On the host it is
# /var/lib/docker/volumes/prometheya_backup_spool/_data (docs/backups.md).
BACKUP_SPOOL_DIR = Path("/var/spool/prometheya/backups")
# D9: three days of two runs (≈ 270 MB at the dump's size of 27.11.2026). A
# seventh copy deletes the OLDEST and says so; none is ever skipped because a
# newer one is up -- the evening copy may be the last before a bad night.
BACKUP_SPOOL_KEEP = 6
# D7: minutes after the failed run, then every hour.
RETRY_STEPS_MINUTES = (2, 5, 10, 20, 40, 60)
RETRY_EVERY_MINUTES = 60
# A copy still not on Drive this long after it was made is told, once.
LATE_ALARM_MINUTES = 20
# A sealed file with no sidecar is a run still going -- or one killed between
# the seal and the keep. After the run's own lock would have expired it is the
# second, and joins the queue rather than lying in the volume for ever.
ORPHAN_AFTER_SECONDS = BACKUP_LOCK_SECONDS
_KEPT_PREFIX = "prometheya_db_backup_"
_KEPT_SUFFIX = ".sql.enc"
_SIDECAR_SUFFIX = ".json"

KEPT_SENTENCE = "Копію збережено на сервері — після виправлення сервер довантажить її сам."

# One delivery at a time: the minute job and a run that just succeeded must
# not put one copy on Drive twice.
_DELIVERY_LOCK = asyncio.Lock()


def _at(value: Any) -> datetime | None:
    """An ISO stamp from a sidecar, in Kyiv time; None for anything else."""
    if not isinstance(value, str):
        return None
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return None
    return moment.astimezone(KYIV_TZ) if moment.tzinfo else moment.replace(tzinfo=KYIV_TZ)


def _clock(moment: datetime | None) -> str:
    return f"{moment:%H:%M}" if moment else "?"


def _day_clock(moment: datetime | None) -> str:
    return f"{moment:%d.%m %H:%M}" if moment else "?"


def _full_stop(text: str) -> str:
    """The sentence with exactly one full stop at its end."""
    text = text.rstrip()
    return text if text.endswith((".", "!", "?")) else f"{text}."


def _evicted_sentence(made: str) -> str:
    return (
        f"Найстарішу збережену копію від {made} видалено: на сервері лишаються "
        f"останні {BACKUP_SPOOL_KEEP}."
    )


def _next_try(failed_at: datetime, tries: int) -> datetime:
    """When a copy that has been tried `tries` times is tried again (D7)."""
    steps = RETRY_STEPS_MINUTES
    if tries <= len(steps):
        minutes = steps[tries - 1]
    else:
        minutes = steps[-1] + RETRY_EVERY_MINUTES * (tries - len(steps))
    return failed_at + timedelta(minutes=minutes)


def _sidecar(path: Path) -> Path:
    return path.with_name(f"{path.name}{_SIDECAR_SUFFIX}")


def _spool_problem() -> str | None:
    """Why a sealed copy cannot wait in the spool here, or None when it can."""
    folder = BACKUP_SPOOL_DIR
    if not folder.is_dir():
        return f"папки {folder} на цьому сервері немає"
    if not os.access(folder, os.W_OK | os.X_OK):
        return f"папка {folder} закрита для запису"
    return None


def _write_meta(path: Path, meta: dict[str, Any]) -> None:
    """The sidecar, written to a temporary file and renamed: never half a file (D3)."""
    sidecar = _sidecar(path)
    temporary = sidecar.with_name(f"{sidecar.name}.tmp")
    temporary.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    temporary.replace(sidecar)


def _read_meta(path: Path) -> dict[str, Any] | None:
    try:
        return _decode(_sidecar(path).read_text(encoding="utf-8"))
    except OSError:
        return None


def _drop_kept(path: Path) -> None:
    path.unlink(missing_ok=True)
    _sidecar(path).unlink(missing_ok=True)


def _kept_copies(*, adopt: bool = True) -> list[tuple[Path, dict[str, Any]]]:
    """Every copy waiting in the spool, oldest first, with its sidecar.

    `adopt` gives a sidecar to a sealed file a killed run left without one
    (older than ORPHAN_AFTER_SECONDS); the card's read passes False and only looks.
    """
    folder = BACKUP_SPOOL_DIR
    if not folder.is_dir():
        return []
    found: list[tuple[Path, dict[str, Any]]] = []
    for path in folder.glob(f"{_KEPT_PREFIX}*{_KEPT_SUFFIX}"):
        meta = _read_meta(path)
        if meta is None:
            if not adopt:
                continue
            try:
                mtime = path.stat().st_mtime
            except OSError:
                continue
            if time.time() - mtime < ORPHAN_AFTER_SECONDS:
                continue
            made = datetime.fromtimestamp(mtime, KYIV_TZ)
            moment = now_kyiv()
            reason = "запуск копії перервано до завантаження на Диск"
            meta = {
                "made_at": made.isoformat(timespec="seconds"),
                "dump_size": None,
                "verify_note": "⚠️ Копію не перевірено відновленням: запуск перервано.",
                "reason": reason,
                "first_reason": reason,
                "tries": 0,
                "failed_at": moment.isoformat(timespec="seconds"),
                "next_try_at": moment.isoformat(timespec="seconds"),
                "alerted": False,
                "evicted": [],
            }
            _write_meta(path, meta)
        found.append((path, meta))
    found.sort(key=lambda item: (str(item[1].get("made_at") or ""), item[0].name))
    return found


def _keep(path: Path, meta: dict[str, Any]) -> list[str]:
    """Record a copy that waits, then hold the spool to its cap; the evicted copies' times.

    The new copy's sidecar is written before anything old is deleted, so a
    write that fails never costs a copy for nothing. The newest copy is
    never the one evicted.
    """
    _write_meta(path, meta)
    waiting = _kept_copies()
    evicted: list[str] = []
    while len(waiting) > BACKUP_SPOOL_KEEP:
        oldest, old_meta = waiting.pop(0)
        if oldest == path:
            break
        _drop_kept(oldest)
        evicted.append(_day_clock(_at(old_meta.get("made_at"))))
        logger.warning(f"[BACKUP] The spool holds {BACKUP_SPOOL_KEEP} copies; {oldest.name} went.")
    if evicted:
        meta["evicted"] = evicted
        _write_meta(path, meta)
    return evicted


def waiting_copies() -> list[dict[str, Any]]:
    """The card's «На сервері чекає завантаження» lines (D10): read from the spool now."""
    rows: list[dict[str, Any]] = []
    for path, meta in _kept_copies(adopt=False):
        try:
            size = path.stat().st_size
        except OSError:
            continue
        rows.append(
            {
                "name": path.name,
                "made_at": meta.get("made_at"),
                "size_bytes": size,
                "reason": meta.get("reason"),
                "next_try_at": meta.get("next_try_at"),
            }
        )
    return rows


def _upload_kept(path: Path) -> "DriveUpload":
    """ONE try: the minute job is the loop, and its steps are the pauses (D7)."""
    from services.gdrive_service import upload_backup_to_drive

    with path.open("rb") as stream:
        return upload_backup_to_drive(stream, path.name, GDRIVE_BACKUP_FOLDER_ID, max_retries=1)


def _late_alarm(meta: dict[str, Any]) -> str:
    """The one alarm of a copy still not on Drive 20 minutes after it was made (D7)."""
    sentence = (
        f"Копія бази від {_day_clock(_at(meta.get('made_at')))} збережена на сервері, але на "
        f"Google Диск не завантажилась: {str(meta.get('reason') or '').rstrip('.')}. "
        f"Спроб: {meta.get('tries')}. Сервер пробує далі сам — наступна спроба о "
        f"{_clock(_at(meta.get('next_try_at')))}."
    )
    return " ".join([sentence, *map(_evicted_sentence, meta.get("evicted") or [])])


async def _deliver(path: Path, meta: dict[str, Any]) -> "DriveUpload":
    """One upload of a kept copy and, when Drive takes it, everything a run does after its own (D4).

    The vault's copy, the prune, the success message with its ⏱ line,
    `backup:last` = ok, and the file and its sidecar gone -- gone first, the
    moment Drive has it, so a Telegram that fails afterwards can never send
    the same copy up twice.
    """
    from services.gdrive_service import DriveUpload

    try:
        upload = await asyncio.to_thread(_upload_kept, path)
    except Exception as exc:
        upload = DriveUpload(None, None, f"{type(exc).__name__}: {exc}")
    if not upload.link:
        return upload

    # An adopted copy has no dump size; the sealed file's is the honest stand-in.
    size = int(meta.get("dump_size") or 0) or await asyncio.to_thread(lambda: path.stat().st_size)
    await asyncio.to_thread(_drop_kept, path)
    delivered = now_kyiv()
    tries = int(meta.get("tries") or 0) + 1
    logger.info(f"[BACKUP] {path.name} reached Drive on try {tries}.")
    date_str = path.name[len(_KEPT_PREFIX) : -len(_KEPT_SUFFIX)]
    vault_note, removed = await _after_upload(date_str)
    verify_note = str(meta.get("verify_note") or "")
    await _notify_backup_success(
        size,
        upload.link,
        verify_note,
        removed,
        vault_note,
        late={
            "made_at": meta.get("made_at"),
            "delivered_at": delivered.isoformat(timespec="seconds"),
            "tries": tries,
            "first_reason": meta.get("first_reason") or meta.get("reason"),
        },
    )
    record = {
        "at": delivered.isoformat(timespec="seconds"),
        "ok": True,
        "size_bytes": meta.get("dump_size"),
        "verify_note": _plain_note(verify_note) if verify_note else None,
        "link": upload.link,
        "started_by": None,
        "error": None,
        "kept": False,
        "next_try_at": None,
    }
    try:
        await redis_client.set(BACKUP_LAST_KEY, json.dumps(record, ensure_ascii=False))
    except Exception as exc:
        logger.warning(f"[BACKUP] Redis did not keep the late copy's outcome: {exc}")
    return upload


async def deliver_kept_copies(*, force: bool = False) -> int:
    """Put the copies that wait in the spool on Drive; how many reached it (D7).

    Oldest first, each whose `next_try_at` has come gets ONE try; `force` (a
    run that has just put its own copy up) tries every one now and raises no
    alarm -- the minute job does that. A copy still not on Drive
    LATE_ALARM_MINUTES after it was made is told once: the sidecar is marked
    first, then the job raises, so `job_guard` says it and no later tick
    says it again. Later failures of that copy are WARNING lines. Nothing
    under quarantine: the standby restores copies, it never sends the plant's.
    """
    if is_quarantined():
        return 0
    async with _DELIVERY_LOCK:
        waiting = await asyncio.to_thread(_kept_copies)
        alarm: str | None = None
        sent = 0
        for path, meta in waiting:
            now = now_kyiv()
            due = _at(meta.get("next_try_at"))
            if force or due is None or due <= now:
                upload = await _deliver(path, meta)
                if upload.link:
                    sent += 1
                    continue
                tries = int(meta.get("tries") or 0) + 1
                failed = _at(meta.get("failed_at")) or now
                meta.update(
                    tries=tries,
                    reason=upload.reason or "причину не названо",
                    next_try_at=_next_try(failed, tries).isoformat(timespec="seconds"),
                )
                await asyncio.to_thread(_write_meta, path, meta)
                line = (
                    f"[BACKUP] {path.name}: try {tries} failed ({meta['reason']}); "
                    f"next at {meta['next_try_at']}"
                )
                if meta.get("alerted"):
                    logger.warning(line)
                else:
                    logger.error(line)
            made = _at(meta.get("made_at"))
            if (
                not force
                and alarm is None
                and not meta.get("alerted")
                and made is not None
                and now - made >= timedelta(minutes=LATE_ALARM_MINUTES)
            ):
                meta["alerted"] = True
                await asyncio.to_thread(_write_meta, path, meta)
                alarm = _late_alarm(meta)
        if alarm:
            # One alarm a tick: job_guard's message carries 300 characters,
            # and another copy that is due one is told on the next minute.
            raise RuntimeError(alarm)
        return sent


async def retry_kept_copies_job() -> None:
    """The minute job «Довантаження копії бази» (D7). An empty spool costs one scandir.

    Re-raises after logging (invariant 22): the late copy's alarm IS the
    raise, and `job_guard` turns it into the Telegram message.
    """
    try:
        sent = await deliver_kept_copies()
    except Exception as exc:
        logger.error(f"[BACKUP] Довантаження копії бази: {exc}")
        raise
    if sent:
        logger.info(f"[BACKUP] Kept copies sent to Drive: {sent}")


# The vault's sealed copy on Drive, beside the dump: the same folder, its own
# prefix (gdrive_service prunes by prefix), sealed to the standby's key («В-32»).
VAULT_BACKUP_NAME_PREFIX = "prometheya_vault_backup_"
# «И-5a-fix-2»: the copy, its signature (`<name>.sig`) and the signing key's
# public half (`.sign.pub`) -- what a restore from Drive needs to check the
# copy's origin before it is opened (docs/backups.md, «Restoring the vault»).
VAULT_DRIVE_FILES_PER_NIGHT = 3


def _newest_night(folder: Path) -> tuple[dict[str, Any], Path] | None:
    """The newest night's meta that names a `.full.enc`, with that file's path."""
    from services import vault_backup

    best: tuple[str, dict[str, Any], Path] | None = None
    for meta_path in folder.glob("vault_*.meta.json"):
        meta = vault_backup.read_meta(meta_path)
        full = (meta or {}).get("copies", {}).get("full") if meta else None
        if not meta or not isinstance(full, dict) or not full.get("file"):
            continue
        stamp = str(meta.get("stamp", ""))
        if best is None or stamp > best[0]:
            best = (stamp, meta, folder / Path(str(full["file"])).name)
    return (best[1], best[2]) if best else None


def _megabytes(size: Any) -> str:
    try:
        return f"{int(size) / 1048576:.1f} МБ".replace(".", ",")
    except (TypeError, ValueError):
        return "?"


async def _backup_vault(date_str: str) -> tuple[str | None, bool]:
    """Upload the vault's newest sealed copy beside the dump; (the report line, uploaded).

    The backend no longer sees the vault's data («В-32»): the `vault_backup`
    sidecar seals a copy at 02:20 to the standby's public key, and this reads
    what it left in /vault-backups -- the newest `.full.enc` and its meta --
    checks the file against the meta's sha256 and puts it on Drive under the
    name the prune already knows, with its `.sig` and the sidecar's `sign.pub`
    beside it («И-5a-fix-2»); the line carries the signing key's fingerprint,
    which a restore from Drive compares with the «Доступи» entry before it
    opens anything. It cannot open the copy (no key on this box, by design),
    so the restore proof is the standby's: the line says so.

    No /vault-backups here (uvicorn on a laptop, the tests) is one log line and
    (None, False). A folder with no copy in it, a copy that does not match its
    meta, or a refused upload is a «⚠️» line in the very message that reports
    the dump -- never a raise: the dump is on Drive and verified by now.
    """
    from services import vault_backup
    from services.gdrive_service import upload_backup_to_drive

    folder = vault_backup.VAULT_BACKUPS_DIR
    if not folder.is_dir():
        logger.info(f"[BACKUP] No {folder} on this machine; the vault's part is skipped.")
        return None, False

    from core import vault_seal

    file_name = f"{VAULT_BACKUP_NAME_PREFIX}{date_str}.tar.enc"
    try:
        found = await asyncio.to_thread(_newest_night, folder)
        if found is None:
            raise RuntimeError(
                "запечатаної копії немає — обробник копій не запущено "
                "або не задано ключ VAULT_BACKUP_PUBLIC_KEY"
            )
        meta, sealed = found
        expected = str(meta["copies"]["full"].get("sha256", ""))
        actual = await asyncio.to_thread(vault_backup.sha256_of, sealed)
        if actual != expected:
            raise RuntimeError(f"{sealed.name} не збігається зі своїм описом (sha256)")
        # «И-5a-fix-2»: the signature and the key that checks it travel with
        # the copy. Checked here too -- not as a defence (this box made both),
        # but so a copy that would be refused on restore is said tonight.
        sig = sealed.with_name(sealed.name + vault_seal.SIG_SUFFIX)
        pub = folder / vault_seal.SIGN_PUB_FILE
        if not sig.is_file():
            raise RuntimeError(f"{sealed.name}: немає підпису {sig.name}")
        if not pub.is_file():
            raise RuntimeError(f"немає ключа підпису {pub.name} у {folder}")
        pub_text = pub.read_text(encoding="ascii")
        signer = vault_seal.load_sign_public(pub_text)
        await asyncio.to_thread(vault_seal.verify_file, sealed, sig, signer)
        sign_fingerprint = vault_seal.fingerprint(signer)
        uploads: list[tuple[str, BinaryIO]] = [
            (file_name, sealed.open("rb")),
            (f"{file_name}{vault_seal.SIG_SUFFIX}", io.BytesIO(sig.read_bytes())),
            (f"{VAULT_BACKUP_NAME_PREFIX}{date_str}.sign.pub", io.BytesIO(pub_text.encode())),
        ]
        try:
            for name, stream in uploads:
                upload = await asyncio.to_thread(
                    upload_backup_to_drive, stream, name, GDRIVE_BACKUP_FOLDER_ID
                )
                if not upload.link:
                    raise RuntimeError(f"{name}: {upload_failure(upload.reason)}")
        finally:
            for _, stream in uploads:
                stream.close()
    except Exception as exc:
        logger.error(f"[BACKUP] The vault's copy failed: {exc}", exc_info=True)
        return f"⚠️ Сховище паролів: копію не вивантажено — {exc}", False

    moment = vault_backup.sealed_at(meta)
    when = f"{moment:%d.%m %H:%M}" if moment else str(meta.get("stamp", "?"))
    logger.info(
        f"[BACKUP] Vault copy {file_name} (sealed {meta.get('stamp')}): {meta.get('users')} users, "
        f"{meta.get('items')} items, {meta.get('files')} files, {meta.get('size_bytes')} B, "
        f"signing key {sign_fingerprint}."
    )
    return (
        f"🔐 Сховище паролів: копія від {when} — користувачів {meta.get('users')}, "
        f"записів {meta.get('items')}, файлів {meta.get('files')}, "
        f"{_megabytes(meta.get('size_bytes'))}; ключ підпису {sign_fingerprint}; "
        "перевірку відкриттям робить резервний бокс.",
        True,
    )


# The download's refusal without a key: the same rule as the job's, in the
# words of what the button does -- nothing would go to Drive here.
DOWNLOAD_NO_KEY_REFUSAL = (
    "BACKUP_ENCRYPTION_KEY не задано: без ключа копію не зашифрувати, "
    "а відкритий дамп із ПІБ, телефонами й ставками сервер не видає."
)


# The panel's download is two requests (the «И-1» review, 19.10.2026): a POST
# that dumps and seals and answers JSON -- so every refusal, a failed pg_dump
# included, reaches the card as a sentence -- and a GET by the token it
# returned, which the browser downloads itself. Between the two the sealed
# file waits in /tmp under that token for at most this long. A copy nobody
# fetched -- the tab was closed, or nginx's 300 s ended a long dump before the
# POST's answer arrived -- is deleted by the next seal, the next fetch, or the
# five-minute sweep job in `start_scheduler()`, whichever comes first.
SEALED_COPY_DIR = Path("/tmp")
SEALED_COPY_TTL_SECONDS = 600
_SEALED_TOKEN = re.compile(r"^[0-9a-f]{32}$")
# `.sending` is a claimed copy (`take_sealed_copy`). The response's background
# task deletes it once sent, but FileResponse skips that task when it answers a
# malformed Range with 400/416, so a claimed copy needs the same TTL.
_SEALED_GLOBS = (
    "prometheya_db_backup_*_manual_*.sql.enc",
    "prometheya_db_backup_*_manual_*.sql.enc.sending",
)


def _sweep_sealed_copies() -> int:
    """Delete every sealed or claimed copy older than the TTL; how many went."""
    cutoff = time.time() - SEALED_COPY_TTL_SECONDS
    removed = 0
    for pattern in _SEALED_GLOBS:
        for path in SEALED_COPY_DIR.glob(pattern):
            try:
                if path.stat().st_mtime < cutoff:
                    path.unlink(missing_ok=True)
                    removed += 1
            except OSError:
                continue
    return removed


async def sweep_sealed_copies_job() -> None:
    """The five-minute scheduler job: the same sweep the seal and the fetch run.

    Without it a copy nobody fetched lies in the container's /tmp until the
    next press or the next deploy -- a sealed file, but a whole plant's worth
    of one. Re-raises after logging (invariant 22) so `job_guard` reports it.
    """
    try:
        removed = await asyncio.to_thread(_sweep_sealed_copies)
    except Exception as exc:
        logger.error(f"[BACKUP] The sweep of sealed copies failed: {exc}")
        raise
    if removed:
        logger.info(f"[BACKUP] Swept {removed} sealed copies nobody fetched")


def take_sealed_copy(token: str) -> tuple[Path, str] | None:
    """The sealed copy a token names, claimed for one send: (path, download name).

    None for a token that is malformed, already fetched, or older than the
    TTL. The claim is a rename, so two fetches of one token cannot both get
    the file; the caller deletes the claimed path once it is sent.
    """
    if not _SEALED_TOKEN.match(token):
        return None
    _sweep_sealed_copies()
    for path in SEALED_COPY_DIR.glob(f"prometheya_db_backup_*_manual_{token}.sql.enc"):
        claimed = path.with_name(f"{path.name}.sending")
        try:
            path.rename(claimed)
            # The claimed copy's TTL counts from the claim, not the seal: a
            # fetch at minute nine must not be swept while it is being sent.
            os.utime(claimed)
        except OSError:
            return None
        download_name = path.name.replace(f"_{token}", "")
        return claimed, download_name
    return None


async def seal_manual_copy() -> tuple[str, str]:
    """A sealed copy for the panel's «Завантажити копію (.sql.enc)» («И-1»).

    The night's dump and the night's sealing, and nothing after them: no
    Drive, no restore check -- the one path that still works when Google does
    not, which is what an export button is for. Returns the token the file
    waits under and the name the browser saves it under; `take_sealed_copy`
    hands it to the fetch. The plaintext dies the moment the ciphertext
    exists, as in the job; on any failure both files do.

    The token is the random part of the name: two downloads in the same
    minute, or one beside the 04:00 job, must not write into each other's
    file, and nobody can fetch a copy whose name they were not given.
    """
    from core.backup_crypto import encrypt_file

    db_url = backup_database_url()
    if not db_url:
        raise RuntimeError("DATABASE_URL не знайдено — копію не створено.")
    if not BACKUP_ENCRYPTION_KEY:
        raise RuntimeError(DOWNLOAD_NO_KEY_REFUSAL)

    await asyncio.to_thread(_sweep_sealed_copies)
    stamp = now_kyiv().strftime("%Y-%m-%d_%H-%M")
    token = secrets.token_hex(16)
    file_name = f"prometheya_db_backup_{stamp}_manual.sql.enc"
    dump_path = str(SEALED_COPY_DIR / f"prometheya_db_backup_{stamp}_manual_{token}.sql")
    enc_path = f"{dump_path}.enc"

    parsed, dump_env = _dump_target(db_url)
    try:
        await _dump_database(parsed, dump_env, dump_path)
        await asyncio.to_thread(encrypt_file, dump_path, enc_path, BACKUP_ENCRYPTION_KEY)
        Path(dump_path).unlink()
    except BaseException:
        for path in (dump_path, enc_path):
            Path(path).unlink(missing_ok=True)
        raise
    return token, file_name
