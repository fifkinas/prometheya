"""Proves scripts/db_roles.sql leaves three roles that do their job and no more.

«И-8» replaces the image's superuser on every backend connection with three
roles: `prometheya_app` (the API and the bot -- rows only), `prometheya_migrate`
(the schema owner alembic connects as) and `prometheya_backup` (reads every
table for pg_dump, creates the restore check's throwaway database). A role that
can do too little takes the plant down at the deploy after the window; a role
that can do too much is the superuser under another name. Both are invisible
until the day they matter, so this builds a database the way the plant's was
built -- every object owned by the superuser -- runs the file on it twice, and
then tries, as each role, what that role must and must not be able to do.

    DATABASE_URL=postgresql+psycopg://<superuser>@.../db python scripts/check_db_roles.py

Run from the repo root (or /app in the backend container). DATABASE_URL must
name a superuser: CI's `test`, the local compose `admin`. The roles are never
logged in as -- every check is `SET ROLE` from that connection, and alembic,
pg_dump and psql get the role through PGOPTIONS -- so no password is set,
typed or stored anywhere. The scratch database is dropped at the end; the roles
are cluster-wide, so they are dropped too when this run created them and left
alone when they were there before it started.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import psycopg

SCRATCH_DB = "db_roles_check"
RESTORE_DB = "db_roles_check_restore"

APP = "prometheya_app"
MIGRATE = "prometheya_migrate"
BACKUP = "prometheya_backup"
ROLES = (APP, MIGRATE, BACKUP)
# Stands in for the plant's read-only reporting role, which receives SELECT on
# every new table through a default-privileges rule of the superuser's.
READER = "db_roles_check_reader"

STAGES = 6
# A data migration creates no table, so the round trip of stage 4 walks back
# one revision at a time until a table goes, and then up to head again. Ten
# is far more data-only files in a row than the chain has ever had; past it
# the check fails instead of walking the whole history.
MAX_DOWN_STEPS = 10
PUBLIC_TABLE_OIDS = (
    "SELECT c.oid FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
    "WHERE n.nspname = 'public' AND c.relkind = 'r'"
)

failures: list[str] = []


def check(condition: bool, description: str) -> None:
    print(f"  {'ok  ' if condition else 'FAIL'}  {description}")
    if not condition:
        failures.append(description)


def _repo_root() -> Path:
    return Path(__file__).resolve().parent.parent


def _alembic_dir() -> Path:
    """Backend/ in a checkout, /app inside the backend container."""
    here = Path(__file__).resolve().parent
    for candidate in (here.parent / "Backend", here.parent, Path("/app")):
        if (candidate / "alembic.ini").is_file():
            return candidate
    sys.exit("alembic.ini not found -- run this from the repo root or the backend container")


def _roles_sql() -> str:
    for candidate in (_repo_root() / "scripts" / "db_roles.sql", Path("/app/db_roles.sql")):
        if candidate.is_file():
            return candidate.read_text(encoding="utf-8")
    sys.exit("scripts/db_roles.sql not found")


def swap_database(url: str, name: str) -> str:
    parts = urlsplit(url)
    return urlunsplit(parts._replace(path=f"/{name}"))


def psycopg_url(url: str) -> str:
    """SQLAlchemy's driver prefix is not something psycopg understands."""
    return url.replace("postgresql+psycopg://", "postgresql://", 1)


def denied(conn: psycopg.Connection, sql: str) -> bool:
    """
    True when Postgres refuses the statement for want of a privilege (42501).

    Any other error propagates and ends the run: a statement that dies on a
    typo or a missing table proves nothing about the role, and counting it as
    «refused» would let a broken check go green forever.
    """
    try:
        conn.execute(sql)
    except psycopg.errors.InsufficientPrivilege:
        return True
    return False


def as_role(url: str, role: str) -> psycopg.Connection:
    conn = psycopg.connect(url, autocommit=True)
    conn.execute(f"SET ROLE {role}")
    return conn


def public_tables(conn: psycopg.Connection) -> list[str]:
    rows = conn.execute(
        "SELECT format('%I', c.relname) FROM pg_class c "
        "JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p') ORDER BY 1"
    ).fetchall()
    return [r[0] for r in rows]


def public_sequences(conn: psycopg.Connection) -> list[str]:
    rows = conn.execute(
        "SELECT format('%I', c.relname) FROM pg_class c "
        "JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname = 'public' AND c.relkind = 'S' ORDER BY 1"
    ).fetchall()
    return [r[0] for r in rows]


def run_roles_sql(url: str) -> list[str]:
    """Runs the file as one simple-protocol batch, as psql would; returns its notices."""
    notices: list[str] = []
    with psycopg.connect(url, autocommit=True) as conn:
        conn.add_notice_handler(lambda diag: notices.append(diag.message_primary or ""))
        conn.execute(_roles_sql())
    return [n for n in notices if n.startswith("[РОЛІ]")]


def alembic(args: list[str], scratch_sa_url: str, role: str) -> subprocess.CompletedProcess:
    env = {
        **os.environ,
        # The schema owner's URL: the superuser's, narrowed to the role.
        "MIGRATION_DATABASE_URL": scratch_sa_url,
        "PGOPTIONS": f"-c role={role}",
        # The app's URL points nowhere. database.config builds its engine from
        # it without connecting, so the import works -- and if env.py ever went
        # back to DATABASE_URL, alembic would fail here instead of passing on
        # the superuser's rights.
        "DATABASE_URL": "postgresql+psycopg://nobody:nothing@127.0.0.1:9/none",
    }
    return subprocess.run(
        ["alembic", *args],
        cwd=_alembic_dir(),
        env=env,
        capture_output=True,
        text=True,
    )


def main() -> int:
    if os.getenv("APP_ENV") == "production":
        sys.exit("Not on the plant: this check creates and drops roles and databases.")
    base_url = os.getenv("DATABASE_URL")
    if not base_url:
        sys.exit("DATABASE_URL is not set")

    admin_url = psycopg_url(swap_database(base_url, "postgres"))
    scratch_sa_url = swap_database(base_url, SCRATCH_DB)
    scratch_url = psycopg_url(scratch_sa_url)

    with psycopg.connect(admin_url, autocommit=True) as conn:
        is_super = conn.execute(
            "SELECT rolsuper FROM pg_roles WHERE rolname = current_user"
        ).fetchone()
        if not is_super or not is_super[0]:
            sys.exit("DATABASE_URL must name a superuser: the check creates roles and owns nothing")
        existing = {
            r[0]
            for r in conn.execute(
                "SELECT rolname FROM pg_roles WHERE rolname = ANY(%s)", ([*ROLES, READER],)
            ).fetchall()
        }
        conn.execute(f'DROP DATABASE IF EXISTS "{RESTORE_DB}" WITH (FORCE)')
        conn.execute(f'DROP DATABASE IF EXISTS "{SCRATCH_DB}" WITH (FORCE)')
        conn.execute(f'CREATE DATABASE "{SCRATCH_DB}"')

    try:
        print(f"[1/{STAGES}] a database at head, every object the superuser's -- the plant today")
        env = {**os.environ, "DATABASE_URL": scratch_sa_url}
        env.pop("MIGRATION_DATABASE_URL", None)
        env.pop("PGOPTIONS", None)
        subprocess.run(
            ["alembic", "upgrade", "head"],
            cwd=_alembic_dir(),
            env=env,
            check=True,
            stdout=subprocess.DEVNULL,
        )
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            tables = public_tables(conn)
            check(
                {"workers", "alembic_version", "stage_events"} <= set(tables),
                f"the schema is there ({len(tables)} tables)",
            )
            # The plant as read on 03.10.2026: a reporting role with SELECT on
            # every table, and a rule of the superuser's that extends it to each
            # table created later.
            if READER not in existing:
                conn.execute(f"CREATE ROLE {READER} NOLOGIN")
            conn.execute(f"GRANT SELECT ON ALL TABLES IN SCHEMA public TO {READER}")
            conn.execute(
                f"ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO {READER}"
            )

        print(f"[2/{STAGES}] db_roles.sql, twice")
        first = run_roles_sql(scratch_url)
        check(
            any("Передано" in n for n in first),
            f"the first run moves the schema: {' / '.join(first) or 'no notice'}",
        )
        second = run_roles_sql(scratch_url)
        moved_again = next((n for n in second if "Передано" in n), "")
        check(
            moved_again.endswith("таблиць і представлень 0, послідовностей 0, типів 0, функцій 0"),
            f"the second run moves nothing -- the file is idempotent: {moved_again or 'no notice'}",
        )
        copied = next((n for n in first if "перенесено" in n), "")
        check(
            copied.endswith(": 1"),
            f"the superuser's one default-privileges rule is copied: {copied or 'no notice'}",
        )
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            attrs = {
                r[0]: r[1:]
                for r in conn.execute(
                    "SELECT rolname, rolsuper, rolcreatedb, rolcreaterole, rolcanlogin "
                    "FROM pg_roles WHERE rolname = ANY(%s)",
                    (list(ROLES),),
                ).fetchall()
            }
            check(
                all(not attrs[r][0] and not attrs[r][2] for r in ROLES),
                "none of the three is a superuser or may create roles",
            )
            check(all(attrs[r][3] for r in ROLES), "all three may log in (once a password is set)")
            check(
                not attrs[APP][1] and not attrs[MIGRATE][1] and attrs[BACKUP][1],
                "only the backup role may create a database -- the restore check's",
            )
            foreign = conn.execute(
                "SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p', 'S', 'v', 'm') "
                "AND pg_get_userbyid(c.relowner) <> %s",
                (MIGRATE,),
            ).fetchone()[0]
            check(foreign == 0, f"every table, sequence and view is {MIGRATE}'s ({foreign} not)")

        print(f"[3/{STAGES}] {APP}: rows yes, schema no")
        with as_role(scratch_url, APP) as conn:
            missing = [
                t
                for t in tables
                if t != "alembic_version"
                and not all(
                    conn.execute("SELECT has_table_privilege(%s, %s)", (t, priv)).fetchone()[0]
                    for priv in ("SELECT", "INSERT", "UPDATE", "DELETE")
                )
            ]
            check(not missing, f"reads and writes every table ({', '.join(missing[:5]) or 'all'})")
            truncatable = [
                t
                for t in tables
                if conn.execute("SELECT has_table_privilege(%s, 'TRUNCATE')", (t,)).fetchone()[0]
            ]
            check(not truncatable, f"truncates none ({', '.join(truncatable[:5]) or 'none'})")
            usage = "SELECT has_sequence_privilege(%s, 'USAGE')"
            no_seq = [
                s for s in public_sequences(conn) if not conn.execute(usage, (s,)).fetchone()[0]
            ]
            check(not no_seq, f"draws from every sequence ({', '.join(no_seq[:5]) or 'all'})")
            conn.execute("SELECT count(*) FROM workers")
            conn.execute("INSERT INTO workers SELECT * FROM workers WHERE false")
            conn.execute("UPDATE workers SET full_name = full_name WHERE false")
            conn.execute("DELETE FROM workers WHERE false")
            conn.execute("SELECT nextval(pg_get_serial_sequence('workers', 'id'))")
            check(True, "a SELECT, INSERT, UPDATE, DELETE and nextval on workers run")
            check(denied(conn, "CREATE TABLE roles_check_t (id int)"), "CREATE TABLE refused")
            check(
                denied(conn, "ALTER TABLE workers ADD COLUMN roles_check int"),
                "ALTER TABLE refused",
            )
            check(denied(conn, "DROP TABLE work_logs"), "DROP TABLE refused")
            check(denied(conn, "TRUNCATE work_logs"), "TRUNCATE refused")
            check(denied(conn, "CREATE SCHEMA roles_check"), "CREATE SCHEMA refused")
            check(
                denied(conn, "COPY (SELECT 1) TO PROGRAM 'true'"),
                "COPY ... TO PROGRAM refused -- the line that makes an injection a shell",
            )
            check(
                denied(conn, "UPDATE alembic_version SET version_num = version_num"),
                "the revision marker is read-only to the app",
            )
            conn.execute("SELECT version_num FROM alembic_version")

        print(f"[4/{STAGES}] {MIGRATE}: alembic runs, and what it creates reaches the app")
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            before = {r[0] for r in conn.execute(PUBLIC_TABLE_OIDS).fetchall()}
        steps = 0
        dropped = False
        while True:
            down = alembic(["downgrade", "-1"], scratch_sa_url, MIGRATE)
            steps += 1
            if down.returncode != 0:
                break
            with psycopg.connect(scratch_url, autocommit=True) as conn:
                left = {r[0] for r in conn.execute(PUBLIC_TABLE_OIDS).fetchall()}
            dropped = bool(before - left)
            if dropped or steps >= MAX_DOWN_STEPS:
                break
        check(
            down.returncode == 0,
            f"alembic downgrade as the schema owner, {steps} step(s) back" + _tail(down),
        )
        check(
            dropped,
            f"the walk back reached a migration that drops a table (within {MAX_DOWN_STEPS})",
        )
        up = alembic(["upgrade", "head"], scratch_sa_url, MIGRATE)
        check(up.returncode == 0, "alembic upgrade head as the schema owner" + _tail(up))
        with psycopg.connect(scratch_url, autocommit=True) as conn:
            # Tables the walk back dropped and head created again: new oids, so
            # nothing GRANT ... ON ALL TABLES in the file ever touched them --
            # only the default privileges can have reached them.
            fresh = [
                r
                for r in conn.execute(
                    "SELECT c.oid, format('%I', c.relname), pg_get_userbyid(c.relowner) "
                    "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                    "WHERE n.nspname = 'public' AND c.relkind = 'r'"
                ).fetchall()
                if r[0] not in before
            ]
            check(bool(fresh), f"the round trip re-created tables ({len(fresh)})")
            check(
                all(r[2] == MIGRATE for r in fresh),
                f"each of them is {MIGRATE}'s, the role alembic ran as",
            )
            fresh = [(r[1],) for r in fresh]
            unreachable = [
                r[0]
                for r in fresh
                if not conn.execute(
                    "SELECT has_table_privilege(%s, %s, 'SELECT, INSERT, UPDATE, DELETE')",
                    (APP, r[0]),
                ).fetchone()[0]
            ]
            check(
                not unreachable,
                "the default privileges hand every new table to the app "
                f"({', '.join(unreachable[:5]) or 'all reachable'})",
            )
            unseen = [
                r[0]
                for r in fresh
                if not conn.execute(
                    "SELECT has_table_privilege(%s, %s, 'SELECT')", (READER, r[0])
                ).fetchone()[0]
            ]
            check(
                not unseen,
                "the reporting role still sees every new table -- the superuser's rule "
                f"followed the schema's owner ({', '.join(unseen[:5]) or 'all'})",
            )
            check(
                public_tables(conn) == tables,
                "the schema after the round trip is the schema before it",
            )

        print(f"[5/{STAGES}] {BACKUP}: reads everything, writes nothing")
        with as_role(scratch_url, BACKUP) as conn:
            unread = []
            for t in tables:
                try:
                    conn.execute(f"SELECT 1 FROM {t} LIMIT 1")
                except psycopg.errors.InsufficientPrivilege:
                    unread.append(t)
            check(not unread, f"reads every table ({', '.join(unread[:5]) or 'all'})")
            for s in public_sequences(conn):
                conn.execute(f"SELECT last_value FROM {s}")
            check(True, "reads every sequence")
            check(
                denied(conn, "INSERT INTO alembic_version VALUES ('roles_check')"),
                "INSERT refused",
            )
            check(denied(conn, "DELETE FROM workers WHERE false"), "DELETE refused")
            check(denied(conn, "CREATE TABLE roles_check_t (id int)"), "CREATE TABLE refused")
            check(
                denied(conn, "COPY (SELECT 1) TO PROGRAM 'true'"),
                "COPY ... TO PROGRAM refused",
            )

        print(f"[6/{STAGES}] pg_dump and the restore check, as {BACKUP}")
        pg_dump, psql = shutil.which("pg_dump"), shutil.which("psql")
        if not pg_dump or not psql:
            print(
                "  skip  pg_dump or psql is not on PATH here -- the backup role's rights were "
                "checked by SQL above; the backend container and the deploy's backup job "
                "carry both"
            )
        else:
            _dump_and_restore(scratch_url, admin_url)
    finally:
        with psycopg.connect(admin_url, autocommit=True) as conn:
            conn.execute(f'DROP DATABASE IF EXISTS "{RESTORE_DB}" WITH (FORCE)')
            conn.execute(f'DROP DATABASE IF EXISTS "{SCRATCH_DB}" WITH (FORCE)')
            created_here = [r for r in (*ROLES, READER) if r not in existing]
            for role in created_here:
                try:
                    conn.execute(f"DROP ROLE IF EXISTS {role}")
                except psycopg.errors.DependentObjectsStillInUse:
                    print(f"  note  {role} kept: it holds rights in another database")
            kept = sorted(existing)
            if kept:
                print(f"  note  left as found (they existed before this run): {', '.join(kept)}")

    if failures:
        print(f"\nFAILED: {len(failures)} check(s)")
        return 1
    print("\nOK: the three roles do their job and no more")
    return 0


def _tail(proc: subprocess.CompletedProcess) -> str:
    if proc.returncode == 0:
        return ""
    last = (proc.stderr or proc.stdout or "").strip().splitlines()[-3:]
    return " -- " + " | ".join(last)


def _dump_and_restore(scratch_url: str, admin_url: str) -> None:
    """The backup job's three steps -- pg_dump, createdb, psql -f -- as the backup role."""
    flags = ["--clean", "--if-exists", "--no-owner", "--no-privileges"]
    env = {**os.environ, "PGOPTIONS": f"-c role={BACKUP}"}
    with tempfile.TemporaryDirectory() as tmp:
        dump = Path(tmp) / "roles_check.sql"
        done = subprocess.run(
            ["pg_dump", "-d", scratch_url, *flags, "-f", str(dump)],
            env=env,
            capture_output=True,
            text=True,
        )
        check(done.returncode == 0, "pg_dump as the backup role" + _tail(done))
        if done.returncode != 0:
            return
        with as_role(admin_url, BACKUP) as conn:
            conn.execute(f'CREATE DATABASE "{RESTORE_DB}"')
        check(True, "the backup role creates the throwaway database")
        restored = subprocess.run(
            [
                "psql",
                "-d",
                psycopg_url(swap_database(scratch_url, RESTORE_DB)),
                "-q",
                "-v",
                "ON_ERROR_STOP=1",
                "-f",
                str(dump),
            ],
            env=env,
            capture_output=True,
            text=True,
        )
        check(
            restored.returncode == 0,
            "the dump restores into it as the backup role" + _tail(restored),
        )


if __name__ == "__main__":
    sys.exit(main())
