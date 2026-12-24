"""Proves what `Backend/prestart.sh` does with every state a database can be in.

The script is the backend's ENTRYPOINT, so a state it answers wrongly is the
plant not starting. It did answer one wrongly until «И-19»: a revision the
image does not have was taken for a leftover of migrations deleted long ago,
the first revision was stamped over it and the whole chain replayed on a schema
that already had it all. The replay dies on revision 5, the stamp stays, the
container restarts for ever. Every rollback after a deploy with a migration
walks into that, because the previous image never has the new revision.

So this builds the twelve states on scratch databases, runs the script on each
the way the container does (`sh prestart.sh <command>`, from the folder that
holds alembic.ini) and reads two things apart:

    behaviour   the exit code, the rows of alembic_version, whether the
                application was started, whether the schema was left alone
    words       the state line and the sentences after it, which the docs
                quote and the check after a deploy greps

    DATABASE_URL=postgresql+psycopg://... python scripts/check_prestart_states.py
    ... python scripts/check_prestart_states.py --prestart /tmp/old_prestart.sh

Run from the repo root (or /app in the backend container). `--prestart` names
another copy of the script: the one from before a change is the red side of the
proof, and inside the backend container the image's own copy may be older than
the checkout. Needs CREATE DATABASE rights. The script under test prefers
MIGRATION_DATABASE_URL, so that variable is taken away from it, and it is only
ever pointed at a database named `prestart_state_*`; those are the only
databases created and dropped here.
"""

from __future__ import annotations

import argparse
import contextlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import psycopg

PREFIX = "prestart_state_"

BASELINE = "c5e4c87f84ab"
# A revision no image will ever have, and the second head of state 11.
UNKNOWN = "ffffffffffff"
SECOND_HEAD = "eeeeeeeeeeee"

STARTED = "APP-STARTED"
DOCKER_EXEC = "docker exec prometheya_backend "

# A table many migrations alter, and the one the script asks about. A start that
# waits for its lock is refused after five seconds instead of hanging the check.
ALTERED = "material_transactions"
NO_WAITING = {"PGOPTIONS": "-c lock_timeout=5s"}

NORMAL = [
    "[PRESTART] Applying migrations...",
    "[PRESTART] Done. Starting the application.",
]
ADOPTED = (
    f"[PRESTART] Existing database was created without Alembic -- stamping baseline {BASELINE}"
)
FAILED = [
    "[PRESTART] Applying migrations...",
    "[PRESTART] FAILED: alembic upgrade head did not finish (its error is above). "
    "The upgrade is one transaction, so the upgrade itself changed nothing: none of its "
    "migrations is applied. If a deploy is running, it rolls back to the previous image by "
    "itself.",
    "[PRESTART] Do not stamp to get past it. Only when the error says that a column or a "
    "table already exists may the stamp be below the schema: docs/database.md, "
    '"When the stamp is lost".',
]


def _alembic_dir() -> Path:
    """Backend/ in a checkout, /app inside the backend container."""
    here = Path(__file__).resolve().parent
    for candidate in (here.parent / "Backend", here.parent, Path("/app")):
        if (candidate / "alembic.ini").is_file():
            return candidate
    sys.exit("alembic.ini not found - run this from the repo root or the backend container")


def swap_database(url: str, name: str) -> str:
    parts = urlsplit(url)
    return urlunsplit(parts._replace(path=f"/{name}"))


def psycopg_url(url: str) -> str:
    """SQLAlchemy's driver prefix is not something psycopg understands."""
    return url.replace("postgresql+psycopg://", "postgresql://", 1)


def unknown_revision_block(rows: str, unknown: str) -> list[str]:
    return [
        f"[PRESTART] The database is at revision {rows}, and this image does not have {unknown}: "
        "the database is newer than this image (a rollback, or an older build started on it), "
        "or it belongs to another branch.",
        "[PRESTART] Nothing is stamped and no migration runs. The application starts on the "
        "schema as it is; a route that needs what differs will fail.",
        "[PRESTART] A deploy that ends in this state is not finished, even when its run is green.",
        "[PRESTART] The way out is forward: deploy a build that contains revision "
        f"{unknown}. Never re-run an older deploy, never stamp by hand. docs/ci.md, "
        '"A rollback after a migration".',
    ]


def stamp_lost_block(says: str, head: str) -> list[str]:
    return [
        f"[PRESTART] The schema is far past the first revision, but alembic_version says {says}: "
        "the stamp was lost. Replaying every migration would fail, so none runs and the "
        "application starts on the schema as it is.",
        "[PRESTART] A deploy that ends in this state is not finished, even when its run is "
        "green: this start applied no migration.",
        f"[PRESTART] Repair ONLY when {head}, the head of this image, is the last revision this "
        "database reached: every migration of this image has run on it, and no newer build has "
        "run one since (no rolled-back deploy that carried a migration).",
        f"[PRESTART]   {DOCKER_EXEC}alembic stamp --purge {head}",
        "[PRESTART]   docker restart prometheya_backend",
        "[PRESTART] In every other case, and whenever you are not sure, stamp nothing and read "
        'docs/database.md, "When the stamp is lost".',
    ]


@dataclass
class State:
    """One row of the table: what the script did, and what it said."""

    number: int
    title: str
    did_wrong: list[str] = field(default_factory=list)
    said_wrong: list[str] = field(default_factory=list)
    seconds: float = 0.0

    def did(self, condition: bool, description: str) -> None:
        self._check(condition, description, self.did_wrong)

    def said(self, condition: bool, description: str) -> None:
        self._check(condition, description, self.said_wrong)

    @staticmethod
    def _check(condition: bool, description: str, wrong: list[str]) -> None:
        print(f"  {'ok  ' if condition else 'FAIL'}  {description}")
        if not condition:
            wrong.append(description)


@dataclass(frozen=True)
class Run:
    """One start: `rows` is None when there is no alembic_version table."""

    code: int
    output: str
    rows_before: list[str] | None
    rows_after: list[str] | None
    schema_kept: bool

    @property
    def started(self) -> bool:
        return STARTED in self.output.splitlines()

    @property
    def words(self) -> list[str]:
        """The script's own lines from the state line on; empty without one."""
        own = [line for line in self.output.splitlines() if line.startswith("[PRESTART]")]
        for index, line in enumerate(own):
            if line.startswith("[PRESTART] state="):
                return own[index:]
        return []


class Bench:
    """The scratch databases and the two programs that run against them."""

    def __init__(self, base_url: str, backend: Path, prestart: Path) -> None:
        self.base_url = base_url
        self.backend = backend
        self.prestart = prestart

    def _admin(self, statement: str) -> None:
        url = psycopg_url(swap_database(self.base_url, "postgres"))
        with psycopg.connect(url, autocommit=True) as conn:
            conn.execute(statement)

    def create(self, name: str, template: str | None = None) -> None:
        _refuse_other(name)
        self.drop(name)
        copy = f' TEMPLATE "{template}"' if template else ""
        self._admin(f'CREATE DATABASE "{name}"{copy}')

    def drop(self, name: str) -> None:
        _refuse_other(name)
        self._admin(f'DROP DATABASE IF EXISTS "{name}"')

    @contextlib.contextmanager
    def copy(self, name: str, template: str | None = None) -> Iterator[str]:
        """A database that lives for one state."""
        self.create(name, template)
        try:
            yield name
        finally:
            self.drop(name)

    def sql(self, name: str, statement: str) -> list[tuple]:
        _refuse_other(name)
        url = psycopg_url(swap_database(self.base_url, name))
        with psycopg.connect(url, autocommit=True) as conn:
            cursor = conn.execute(statement)
            return cursor.fetchall() if cursor.description else []

    @contextlib.contextmanager
    def altering(self, name: str, table: str) -> Iterator[None]:
        """Somebody else in the middle of a migration that alters this table.

        A rollback kills the container, not its statement: Postgres holds the
        lock until that ends, and the previous image starts meanwhile.
        """
        _refuse_other(name)
        with psycopg.connect(psycopg_url(swap_database(self.base_url, name))) as conn:
            conn.execute(f'LOCK TABLE "{table}" IN ACCESS EXCLUSIVE MODE')
            yield
            conn.rollback()

    def rows(self, name: str) -> list[str] | None:
        if self.sql(name, "SELECT to_regclass('public.alembic_version')") == [(None,)]:
            return None
        return sorted(row[0] for row in self.sql(name, "SELECT version_num FROM alembic_version"))

    def schema(self, name: str) -> list[tuple]:
        return self.sql(
            name,
            "SELECT table_name, column_name, data_type FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name <> 'alembic_version' ORDER BY 1, 2",
        )

    def env(self, name: str) -> dict[str, str]:
        """The environment of a program under test, or no run at all.

        prestart.sh and alembic both prefer MIGRATION_DATABASE_URL. Left in
        place it would send every state of this check, purged stamps included,
        to the database the backend itself runs on.
        """
        env = {k: v for k, v in os.environ.items() if k != "MIGRATION_DATABASE_URL"}
        env["DATABASE_URL"] = swap_database(self.base_url, name)
        _refuse_other(urlsplit(env["DATABASE_URL"]).path.lstrip("/"))
        return env

    def alembic(self, name: str, *args: str) -> str:
        done = subprocess.run(
            ["alembic", *args],
            cwd=self.backend,
            env=self.env(name),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if done.returncode != 0:
            print(done.stdout + done.stderr)
            sys.exit(f"`alembic {' '.join(args)}` failed while a state was being built")
        return done.stdout

    def shell(self, name: str, command: str) -> subprocess.CompletedProcess[str]:
        return self._run(name, ["sh", "-c", command], self.backend, {})

    def start(self, name: str, cwd: Path | None = None, extra: dict[str, str] | None = None) -> Run:
        """What the container does: the script, then the command it was given."""
        rows, schema = self.rows(name), self.schema(name)
        done = self._run(
            name,
            ["sh", str(self.prestart), "sh", "-c", f"echo {STARTED}"],
            cwd or self.backend,
            extra or {},
        )
        return Run(
            code=done.returncode,
            output=done.stdout,
            rows_before=rows,
            rows_after=self.rows(name),
            schema_kept=self.schema(name) == schema,
        )

    def _run(
        self, name: str, argv: list[str], cwd: Path, extra: dict[str, str]
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            argv,
            cwd=cwd,
            env={**self.env(name), **extra},
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
        )


def _refuse_other(name: str) -> None:
    if not re.fullmatch(rf"{PREFIX}[a-z0-9_]+", name):
        sys.exit(f"refusing to touch a database that is not {PREFIX}*: {name!r}")


def expect_words(state: State, run: Run, first: str, rest: list[str]) -> None:
    expected = [f"[PRESTART] {first}", *rest]
    state.said(run.words[:1] == expected[:1], f"the state line is `{first}`")
    state.said(run.words == expected, "the lines after it are the ones the docs quote")


def expect_migrated(state: State, run: Run, head: str) -> None:
    state.did(run.code == 0, "exit 0")
    state.did(run.started, "the application starts")
    state.did(run.rows_after == [head], f"alembic_version is at head, {head}")


def expect_left_alone(state: State, run: Run) -> None:
    state.did(run.code == 0, "exit 0")
    state.did(run.started, "the application starts")
    state.did(run.rows_after == run.rows_before, "alembic_version is untouched")
    state.did(run.schema_kept, "every table is untouched")


def expect_refused(state: State, run: Run, rows: list[str]) -> None:
    state.did(run.code != 0, "exit non-zero")
    state.did(not run.started, "the application does not start")
    state.did(run.rows_after == rows, f"alembic_version holds {','.join(rows)}")
    state.did(run.schema_kept, "every table is untouched")


def printed_repair(output: str) -> str | None:
    """The stamp command cut out of the printed line, as a person would copy it."""
    lines = [line for line in output.splitlines() if "alembic stamp --purge" in line]
    if len(lines) != 1 or DOCKER_EXEC not in lines[0]:
        return None
    return lines[0].split(DOCKER_EXEC, 1)[1]


def expect_stamp_lost(bench: Bench, state: State, name: str, head: str, db: str, says: str) -> Run:
    """States 6, 7 and 8: left alone, and the printed pair repairs it."""
    run = bench.start(name)
    expect_left_alone(state, run)
    expect_words(state, run, f"state=stamp-lost db={db}", stamp_lost_block(says, head))

    command = printed_repair(run.output)
    whole = command is not None and re.fullmatch(r"alembic stamp --purge \S+", command) is not None
    state.did(whole, "the printed repair is `alembic stamp --purge <one word>`")
    if command is None or not whole:
        return run
    repaired = bench.shell(name, command)
    state.did(repaired.returncode == 0, "the printed repair runs as it stands")
    again = bench.start(name)
    expect_migrated(state, again, head)
    state.did(again.schema_kept, "the restart after it changes no table")
    expect_words(state, again, f"state=known db={head}", NORMAL)
    return again


def two_headed_copy(backend: Path, target: Path, parent: str) -> None:
    """alembic.ini and alembic/ with one more revision beside the head."""
    shutil.copy2(backend / "alembic.ini", target / "alembic.ini")
    shutil.copytree(
        backend / "alembic", target / "alembic", ignore=shutil.ignore_patterns("__pycache__")
    )
    (target / "alembic" / "versions" / f"{SECOND_HEAD}_second_head.py").write_text(
        '"""A second head, for scripts/check_prestart_states.py."""\n\n'
        f'revision: str = "{SECOND_HEAD}"\n'
        f'down_revision: str | None = "{parent}"\n'
        "branch_labels = None\n"
        "depends_on = None\n\n\n"
        "def upgrade() -> None:\n    pass\n\n\n"
        "def downgrade() -> None:\n    pass\n",
        encoding="utf-8",
    )


def head_and_parent(bench: Bench, name: str) -> tuple[str, str]:
    heads = bench.alembic(name, "heads").split("\n")
    heads = [line.split()[0] for line in heads if line.strip()]
    if len(heads) != 1:
        sys.exit(f"the chain has {len(heads)} heads: {heads}")
    parent = re.search(r"^Parent: ([0-9a-f]+)$", bench.alembic(name, "show", heads[0]), re.M)
    if parent is None:
        sys.exit(f"the head {heads[0]} names no single parent")
    return heads[0], parent.group(1)


def prove(bench: Bench, states: list[State]) -> None:
    at_head = f"{PREFIX}head"

    @contextlib.contextmanager
    def state(number: int, title: str) -> Iterator[State]:
        print(f"\n[{number}/12] {title}")
        row = State(number, title)
        states.append(row)
        began = time.monotonic()
        yield row
        row.seconds = time.monotonic() - began

    def show(row: State, run: Run) -> None:
        """The script's own output, only when a check of this state failed."""
        if row.did_wrong or row.said_wrong:
            tail = run.output.splitlines()[-15:]
            print("\n".join(f"      | {line[:300]}" for line in tail))

    with (
        state(1, "an empty database") as row,
        bench.copy(f"{PREFIX}empty") as name,
    ):
        head, parent = head_and_parent(bench, name)
        run = bench.start(name)
        expect_migrated(row, run, head)
        expect_words(row, run, "state=empty db=-", NORMAL)
        show(row, run)

    bench.create(at_head)
    try:
        with state(2, "one revision behind") as row:
            bench.alembic(at_head, "upgrade", parent)
            run = bench.start(at_head)
            expect_migrated(row, run, head)
            expect_words(row, run, f"state=known db={parent}", NORMAL)
            show(row, run)
        if bench.rows(at_head) != [head]:
            # Everything below is a copy of this database.
            sys.exit("state 2 did not reach head, so the states after it cannot be built")

        with (
            state(3, "at head, while a migration still holds a table") as row,
            bench.altering(at_head, ALTERED),
        ):
            run = bench.start(at_head, extra=NO_WAITING)
            expect_migrated(row, run, head)
            row.did(run.schema_kept, "every table is untouched")
            expect_words(row, run, f"state=known db={head}", NORMAL)
            show(row, run)

        with (
            state(4, "a revision this image does not have") as row,
            bench.copy(f"{PREFIX}unknown", at_head) as name,
        ):
            bench.sql(name, f"UPDATE alembic_version SET version_num = '{UNKNOWN}'")
            run = bench.start(name)
            expect_left_alone(row, run)
            expect_words(
                row,
                run,
                f"state=unknown-revision db={UNKNOWN}",
                unknown_revision_block(UNKNOWN, UNKNOWN),
            )
            show(row, run)

        with (
            state(5, "two rows, one of them unknown") as row,
            bench.copy(f"{PREFIX}two_rows", at_head) as name,
        ):
            bench.sql(name, f"INSERT INTO alembic_version (version_num) VALUES ('{UNKNOWN}')")
            run = bench.start(name)
            expect_left_alone(row, run)
            both = ",".join(sorted((head, UNKNOWN)))
            expect_words(
                row,
                run,
                f"state=unknown-revision db={both}",
                unknown_revision_block(both, UNKNOWN),
            )
            show(row, run)

        with (
            state(6, "the stamp lost: the first revision on a schema at head") as row,
            bench.copy(f"{PREFIX}lost_first", at_head) as name,
        ):
            bench.sql(name, f"UPDATE alembic_version SET version_num = '{BASELINE}'")
            show(row, expect_stamp_lost(bench, row, name, head, BASELINE, BASELINE))

        with (
            state(7, "the stamp lost: no row") as row,
            bench.copy(f"{PREFIX}lost_row", at_head) as name,
        ):
            bench.sql(name, "DELETE FROM alembic_version")
            show(row, expect_stamp_lost(bench, row, name, head, "-", "nothing"))

        with (
            state(8, "the stamp lost: no table") as row,
            bench.copy(f"{PREFIX}lost_table", at_head) as name,
        ):
            bench.sql(name, "DROP TABLE alembic_version")
            show(row, expect_stamp_lost(bench, row, name, head, "-", "nothing"))

        with (
            state(9, "old and unstamped") as row,
            bench.copy(f"{PREFIX}unstamped") as name,
        ):
            bench.alembic(name, "upgrade", BASELINE)
            bench.sql(name, "DROP TABLE alembic_version")
            run = bench.start(name)
            expect_migrated(row, run, head)
            expect_words(row, run, "state=unstamped db=-", [ADOPTED, *NORMAL])
            show(row, run)

        with (
            state(10, "the first revision on the first revision's schema") as row,
            bench.copy(f"{PREFIX}baseline") as name,
        ):
            bench.alembic(name, "upgrade", BASELINE)
            run = bench.start(name)
            expect_migrated(row, run, head)
            expect_words(row, run, f"state=known db={BASELINE}", NORMAL)
            show(row, run)

        with (
            state(11, "two heads in the image") as row,
            bench.copy(f"{PREFIX}two_heads", at_head) as name,
            tempfile.TemporaryDirectory(prefix="prestart-two-heads-") as folder,
        ):
            two_headed_copy(bench.backend, Path(folder), parent)
            run = bench.start(name, Path(folder), {"PYTHONPATH": str(bench.backend)})
            expect_refused(row, run, [head])
            expect_words(row, run, f"state=known db={head}", FAILED)
            show(row, run)

        with (
            state(12, "unstamped, and the table the script asks about is missing") as row,
            bench.copy(f"{PREFIX}no_ledger", at_head) as name,
        ):
            bench.sql(name, "DROP TABLE material_transactions CASCADE")
            bench.sql(name, "DROP TABLE alembic_version")
            run = bench.start(name)
            expect_refused(row, run, [BASELINE])
            expect_words(row, run, "state=unstamped db=-", [ADOPTED, *FAILED])
            show(row, run)
    finally:
        bench.drop(at_head)


def print_table(states: list[State]) -> None:
    print(f"\n  {'#':>2}  {'behaviour':<9}  {'words':<5}  {'s':>5}  state")
    for row in states:
        behaviour = "FAIL" if row.did_wrong else "ok"
        words = "FAIL" if row.said_wrong else "ok"
        print(f"  {row.number:>2}  {behaviour:<9}  {words:<5}  {row.seconds:>5.1f}  {row.title}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Prove prestart.sh on every database state.")
    parser.add_argument(
        "--prestart",
        metavar="PATH",
        type=Path,
        help="the script to run (default: the prestart.sh beside alembic.ini)",
    )
    args = parser.parse_args()

    base_url = os.getenv("DATABASE_URL")
    if not base_url:
        sys.exit("DATABASE_URL is not set")

    backend = _alembic_dir()
    prestart = (args.prestart or backend / "prestart.sh").resolve()
    if not prestart.is_file():
        sys.exit(f"{prestart} not found")
    print(f"The script under test: {prestart}")

    states: list[State] = []
    began = time.monotonic()
    try:
        prove(Bench(base_url, backend, prestart), states)
    finally:
        print_table(states)
        print(f"\n{len(states)} of 12 states in {time.monotonic() - began:.0f} s")

    wrong = [row.number for row in states if row.did_wrong or row.said_wrong]
    if wrong:
        print(f"FAILED in state {', '.join(map(str, wrong))}")
        return 1
    print("The start script answers every state the way it says it does")
    return 0


if __name__ == "__main__":
    sys.exit(main())
