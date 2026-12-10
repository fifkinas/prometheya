"""Rehearses `alembic upgrade head` on a copy of the plant's real database.

Every migration's first contact with the factory's data happens inside
`Backend/prestart.sh`, during a deploy, with the shift waiting. CI does a lot
before that point -- `check_migration_repairs.py` builds a database at the
revision before the constraints, damages it in every way the constraints would
reject, and migrates it -- but that damage is synthetic. It proves the
migration copes with the shapes of breakage we thought of. It cannot say how
many real rows a "repair, then constrain" migration is about to rewrite,
because it has never seen the real rows (C-9).

This script asks the only database that can answer:

    docker exec prometheya_postgres pg_dump ...        the live plant database
      -> psql into prometheya_staging_postgres         a copy, same machine
      -> alembic upgrade head, in the shipping image   against the copy
      -> row counts before and after, side by side     what it actually did

Nothing leaves the machine and nothing touches production: pg_dump takes no
lock that blocks a writer, and every write goes to the staging container. The
staging stack is `docker-compose.staging.yml`, and that file explains at length
why it holds no backend and no bot.

    python scripts/staging_migrate.py             # rehearse, then remove it
    python scripts/staging_migrate.py --keep      # rehearse, leave it standing

Run from the repo root. Exits non-zero if the migration fails, and also if it
succeeds while losing rows -- an upgrade that "worked" and emptied a table is
the failure this whole exercise is looking for.

**The copy is guarded like the original** («M2-21b», finding F22). The staging
superuser's password is minted for each run (`secrets.token_urlsafe`) into a
file of mode 0600 in a fresh temporary directory; Postgres reads it through
`POSTGRES_PASSWORD_FILE`, every `psql` inside the container reads it from the
mounted secret, and the one-shot migrate container gets it through the
environment of its own `docker compose run`. It is never printed, never logged
and never on a command line. The staging Postgres publishes no host port --
every step goes through `docker exec` or the stack's own network -- and the
stack, its volume and the password file are removed at the end, success or
failure, unless `--keep` says otherwise. `--down` was the opt-in to that
removal; it is the default now and the flag is accepted so old notes still run.

**Development machines do not run the plant.** The description above assumes
the live database is on the same host, which is true of the factory server and
of nowhere else -- so run here as written it rehearses against a developer's
own scratch data and proves nothing. `--from-dump` takes the file instead:

    ssh svob@192.168.0.109 'docker exec prometheya_postgres sh -c         '"'"'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB"             --clean --if-exists --no-owner --no-privileges'"'"'' > prod.sql
    python scripts/staging_migrate.py --from-dump prod.sql

Same flags, same restore, same `alembic upgrade head` in an image built from
the working tree -- only the dump comes over the wire rather than out of a
local container. Delete the file afterwards: it is the whole plant's data.
"""
from __future__ import annotations

import argparse
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STAGING_COMPOSE = ROOT / "docker-compose.staging.yml"

PROD_CONTAINER = "prometheya_postgres"
STAGING_CONTAINER = "prometheya_staging_postgres"
STAGING_USER = "staging"
STAGING_DB = "prometheya_staging"

# The run's password: a file named so in the run's directory on the host, the
# compose secret of the same name inside the staging container. The compose
# file reads the host path from STAGING_PASSWORD_FILE and the migrate service
# its URL's password from STAGING_PASSWORD -- both set only in the environment
# of the `docker compose` processes this script starts.
SECRET_NAME = "staging_pg_password"
SECRET_IN_CONTAINER = f"/run/secrets/{SECRET_NAME}"
PASSWORD_BYTES = 32

# The same flags the nightly backup dumps with, and for the same reasons --
# they are spelled out beside PG_DUMP_FLAGS in services/backup_job.py. The one
# that matters most here is --no-owner: production's dump otherwise carries
# `ALTER TABLE ... OWNER TO admin`, and there is no `admin` role in the staging
# container. tests/test_staging_stack.py fails if the two lists drift apart.
PG_DUMP_FLAGS = ("--clean", "--if-exists", "--no-owner", "--no-privileges")

# How long to wait for the staging Postgres to accept connections after `up`.
READY_TIMEOUT_S = 60


def die(message: str) -> None:
    print(f"\n  {message}", file=sys.stderr)
    sys.exit(1)


def step(message: str) -> None:
    print(f"\n== {message}")


def mint_password(directory: Path) -> Path:
    """A new random password in `directory`/staging_pg_password, mode 0600.

    Created with the mode rather than chmod-ed after, so there is no moment a
    second account on the box could read it; chmod-ed as well, because a file
    left by an earlier run keeps its old mode through `O_TRUNC`.
    """
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / SECRET_NAME
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="ascii") as handle:
        handle.write(secrets.token_urlsafe(PASSWORD_BYTES))
    os.chmod(path, 0o600)
    return path


def compose_env(password_file: Path, *, with_password: bool = False) -> dict[str, str]:
    """The environment of one `docker compose` call: where the secret lies.

    Only the migrate run needs the password itself, for its DATABASE_URL; every
    other call carries the path alone.
    """
    env = {**os.environ, "STAGING_PASSWORD_FILE": str(password_file)}
    if with_password:
        env["STAGING_PASSWORD"] = password_file.read_text(encoding="ascii").strip()
    else:
        env.pop("STAGING_PASSWORD", None)
    return env


def in_staging(*argv: str) -> list[str]:
    """`docker exec` of a Postgres client in the staging container.

    The password is read from the mounted secret inside the container, so it
    never stands on this machine's command line (where `ps` shows it to every
    account) the way `-e PGPASSWORD=...` did.
    """
    return [
        "docker", "exec", "-i", STAGING_CONTAINER,
        "sh", "-c", f'export PGPASSWORD="$(cat {SECRET_IN_CONTAINER})"; exec "$@"', "sh",
        *argv,
    ]


def prod_credentials() -> tuple[str, str, str]:
    """(user, password, dbname) for the live database, from Backend/.env."""
    env_path = ROOT / "Backend" / ".env"
    if not env_path.is_file():
        die(f"{env_path} not found -- run this on the machine that runs the plant")

    values: dict[str, str] = {}
    for raw in env_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        values[key.strip()] = value.strip().strip('"').strip("'")

    wanted = ("POSTGRES_USER", "POSTGRES_PASSWORD", "POSTGRES_DB")
    missing = [key for key in wanted if not values.get(key)]
    if missing:
        die(f"Backend/.env is missing {', '.join(missing)}")
    return values["POSTGRES_USER"], values["POSTGRES_PASSWORD"], values["POSTGRES_DB"]


def container_is_running(name: str) -> bool:
    listed = subprocess.run(
        ["docker", "ps", "--filter", f"name=^{name}$", "--format", "{{.Names}}"],
        capture_output=True,
        text=True,
    )
    return name in listed.stdout.split()


def container_exists(name: str) -> bool:
    listed = subprocess.run(
        ["docker", "ps", "-a", "--filter", f"name=^{name}$", "--format", "{{.Names}}"],
        capture_output=True,
        text=True,
    )
    return name in listed.stdout.split()


def psql(sql: str) -> str:
    """One query against the staging copy, columns separated by a pipe."""
    result = subprocess.run(
        in_staging("psql", "-U", STAGING_USER, "-d", STAGING_DB, "-tAF", "|", "-c", sql),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if result.returncode != 0:
        die(f"psql failed: {result.stderr.strip()[:400]}")
    return result.stdout


def table_counts() -> dict[str, int]:
    """Row count per public table of the staging copy."""
    names = [
        line.strip()
        for line in psql(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema='public' AND table_type='BASE TABLE' ORDER BY table_name"
        ).splitlines()
        if line.strip()
    ]
    if not names:
        return {}

    # Not an injection surface: the names came from this database's own
    # information_schema, which was restored from our own dump a moment ago.
    union = " UNION ALL ".join(
        "SELECT '{0}' AS t, count(*) FROM \"{0}\"".format(name) for name in names
    )
    counts: dict[str, int] = {}
    for line in psql(union).splitlines():
        if "|" in line:
            name, _, number = line.partition("|")
            counts[name.strip()] = int(number.strip())
    return counts


def alembic_version() -> str:
    return psql("SELECT version_num FROM alembic_version").strip() or "(none)"


READY_PROBE = [
    "docker", "exec", STAGING_CONTAINER,
    "pg_isready", "-h", "127.0.0.1", "-U", STAGING_USER,
]


def bring_up_staging(env: dict[str, str]) -> None:
    # A stack kept by an earlier run (`--keep`) holds a data directory made
    # with that run's password: Postgres reads POSTGRES_PASSWORD_FILE only on a
    # fresh volume, so this run's password would not open it. Its copy is a
    # rehearsal's, and the restore below would drop it anyway.
    if container_exists(STAGING_CONTAINER):
        step("Removing the staging stack an earlier run left standing")
        tear_down(env)

    step("Starting the staging database")
    started = subprocess.run(
        ["docker", "compose", "-f", str(STAGING_COMPOSE), "up", "-d", "staging-db"],
        env=env,
    )
    if started.returncode != 0:
        die("`docker compose up -d staging-db` failed")

    # Over TCP, never the socket. On a fresh volume the image's init runs a
    # temporary server that listens on the unix socket only, creates the
    # database, then restarts; a socket check calls that server ready, and the
    # dropdb/createdb below raced the init («createdb: database
    # "prometheya_staging" already exists», 31.10.2026). Only the real server
    # listens on 127.0.0.1 -- inside the container; nothing is published.
    deadline = time.monotonic() + READY_TIMEOUT_S
    while time.monotonic() < deadline:
        ready = subprocess.run(
            READY_PROBE,
            capture_output=True,
        )
        if ready.returncode == 0:
            print(f"   {STAGING_CONTAINER} is accepting connections")
            return
        time.sleep(1)
    die(f"{STAGING_CONTAINER} did not become ready in {READY_TIMEOUT_S}s")


def dump_production(dump_path: Path, supplied: Path | None) -> None:
    if supplied is not None:
        step(f"Using the dump supplied on the command line ({supplied.name})")
        if not supplied.is_file():
            die(f"{supplied} not found")
        size = supplied.stat().st_size
        if size == 0:
            die(f"{supplied} is empty")
        # Copied rather than read in place, so every later step has one path to
        # care about and nothing can write over the operator's own file.
        dump_path.write_bytes(supplied.read_bytes())
        print(f"   {size / 1_048_576:.1f} MB")
        return

    user, password, dbname = prod_credentials()
    step(f"Dumping the live database ({dbname})")
    if not container_is_running(PROD_CONTAINER):
        die(f"{PROD_CONTAINER} is not running -- there is nothing to copy")

    with dump_path.open("wb") as handle:
        dumped = subprocess.run(
            [
                "docker", "exec", "-i",
                "-e", f"PGPASSWORD={password}",
                PROD_CONTAINER,
                "pg_dump", "-U", user, "-d", dbname, *PG_DUMP_FLAGS,
            ],
            stdout=handle,
            stderr=subprocess.PIPE,
        )
    if dumped.returncode != 0:
        die(f"pg_dump failed: {dumped.stderr.decode(errors='replace').strip()[:400]}")

    size = dump_path.stat().st_size
    if size == 0:
        die("pg_dump wrote an empty file")
    print(f"   {size / 1_048_576:.1f} MB")


def restore_into_staging(dump_path: Path) -> None:
    step("Restoring the copy")
    subprocess.run(
        in_staging("dropdb", "-U", STAGING_USER, "--if-exists", STAGING_DB),
        capture_output=True,
    )
    created = subprocess.run(
        in_staging("createdb", "-U", STAGING_USER, STAGING_DB),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if created.returncode != 0:
        die(f"createdb failed: {created.stderr.strip()[:400]}")

    # ON_ERROR_STOP is the whole point, exactly as in the backup's own restore
    # check: without it psql walks past a fatal error, exits 0, and leaves a
    # half-restored database that the rest of this script would happily migrate
    # and then report on.
    with dump_path.open("rb") as handle:
        restored = subprocess.run(
            in_staging("psql", "-U", STAGING_USER, "-d", STAGING_DB, "-q", "-v", "ON_ERROR_STOP=1"),
            stdin=handle,
            stderr=subprocess.PIPE,
        )
    if restored.returncode != 0:
        tail = restored.stderr.decode(errors="replace").strip().splitlines()
        die(f"The dump did not restore: {tail[-1][:300] if tail else '?'}")
    print("   restored with ON_ERROR_STOP=1, no errors")


def upgrade(build: bool, password_file: Path) -> float:
    step("Running `alembic upgrade head` against the copy")
    compose = ["docker", "compose", "-f", str(STAGING_COMPOSE)]
    if build:
        # Built before the clock starts: «took» is the migration's own time, not
        # the image build's, which can be minutes on a cold cache.
        built = subprocess.run([*compose, "build", "migrate"], env=compose_env(password_file))
        if built.returncode != 0:
            die("The migrate image did not build; nothing was run against the copy.")

    started = time.monotonic()
    migrated = subprocess.run(
        [*compose, "run", "--rm", "migrate"], env=compose_env(password_file, with_password=True)
    )
    elapsed = time.monotonic() - started
    if migrated.returncode != 0:
        die(
            "The migration FAILED on the plant's data.\n"
            "  This run existed to find that, and it did. Do not deploy."
        )
    return elapsed


def report(
    before: dict[str, int],
    after: dict[str, int],
    rev_before: str,
    rev_after: str,
    elapsed: float,
) -> int:
    step("What the migration did to the plant's data")
    print(f"   revision   {rev_before}  ->  {rev_after}")
    print(f"   took       {elapsed:.1f}s on {sum(before.values())} rows")

    if rev_before == rev_after:
        print("\n   Nothing to apply: the copy was already at head.")
        return 0

    added = sorted(set(after) - set(before))
    removed = sorted(set(before) - set(after))
    moved = sorted(name for name in before if name in after and after[name] != before[name])

    if added:
        print(f"   new tables {', '.join(added)}")
    if removed:
        print(f"   dropped    {', '.join(removed)}")
    for name in moved:
        marker = "LOST" if after[name] < before[name] else "  +="
        print(f"   {marker}  {name}: {before[name]} -> {after[name]}")
    if not moved and not added and not removed:
        print("   no row counts moved -- a schema-only change")

    lost = [name for name in moved if after[name] < before[name]]
    if lost:
        total = sum(before[name] - after[name] for name in lost)
        print(
            f"\n  {total} real rows would disappear from {', '.join(lost)}.\n"
            "  That may be exactly right -- a repair migration deletes what it cannot\n"
            "  fix -- but it is a decision, not a detail, and it belongs before the\n"
            "  deploy rather than after it.",
            file=sys.stderr,
        )
        return 1
    return 0


def tear_down(env: dict[str, str]) -> None:
    step("Removing the staging stack and its copy of the data")
    subprocess.run(["docker", "compose", "-f", str(STAGING_COMPOSE), "down", "-v"], env=env)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Rehearse a migration on a copy of the plant's data.")
    parser.add_argument(
        "--keep",
        action="store_true",
        help=(
            "leave the staging stack, its volume and the password file standing "
            "afterwards (by default all three are removed, success or failure)"
        ),
    )
    parser.add_argument(
        "--down",
        action="store_true",
        help="accepted for old notes and does nothing: removing the stack is the default",
    )
    parser.add_argument(
        "--secret-dir",
        metavar="DIR",
        type=Path,
        help=(
            "write the run's password file here instead of a fresh temporary "
            "directory -- for a caller that keeps the stack and connects to it "
            "(scripts/loadtest/setup.sh)"
        ),
    )
    parser.add_argument(
        "--from-dump",
        metavar="PATH",
        type=Path,
        help=(
            "restore this pg_dump file instead of dumping a local container -- "
            "for rehearsing from a machine that does not run the plant"
        ),
    )
    parser.add_argument(
        "--no-build",
        action="store_true",
        help="reuse the existing migrate image instead of rebuilding from Backend/",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.keep and args.down:
        die("--keep and --down contradict each other; teardown is the default")

    if not STAGING_COMPOSE.is_file():
        die(f"{STAGING_COMPOSE} not found -- run this from the repo root")

    own_dir = args.secret_dir is None
    secret_dir = (
        Path(tempfile.mkdtemp(prefix="prometheya-staging-")) if own_dir else args.secret_dir
    )
    password_file = mint_password(secret_dir)
    env = compose_env(password_file)

    code = 1
    try:
        bring_up_staging(env)
        with tempfile.TemporaryDirectory(prefix="prometheya-staging-dump-") as tmp:
            dump_path = Path(tmp) / "production.sql"
            dump_production(dump_path, args.from_dump)
            restore_into_staging(dump_path)

        before = table_counts()
        rev_before = alembic_version()
        elapsed = upgrade(build=not args.no_build, password_file=password_file)
        after = table_counts()
        rev_after = alembic_version()

        code = report(before, after, rev_before, rev_after, elapsed)
    finally:
        if args.keep:
            print(
                "\n   --keep: the staging stack is still up and its volume holds a full copy\n"
                "   of the plant's payroll data. The run's password is in\n"
                f"     {password_file}\n"
                "   Put both away when you are finished:\n"
                f"     STAGING_PASSWORD_FILE={password_file} "
                "docker compose -f docker-compose.staging.yml down -v"
            )
        else:
            tear_down(env)
            if own_dir:
                shutil.rmtree(secret_dir, ignore_errors=True)
            else:
                password_file.unlink(missing_ok=True)
    return code


if __name__ == "__main__":
    sys.exit(main())
