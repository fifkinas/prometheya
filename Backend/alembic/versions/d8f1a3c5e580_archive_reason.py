"""Why somebody left, and how a trial period ended: `archive_reason`, `outcome`

Revision ID: d8f1a3c5e580
Revises: c7e9b1d3f479
Create Date: 2026-09-11

Batch «К», item «К-N16» (owner, 11.09.2026), and **the one non-additive
migration in the batch**: it DROPS and recreates a constraint the plant is
already running on (`ck_trainee_promotions_resolved`), so the downgrade is
rehearsed here and in `scripts/check_migration_repairs.py` rather than assumed.

Two columns and one rewritten rule:

* `workers.archive_reason VARCHAR(32) NULL` -- 'dismissed' or
  'internship_failed'. What a screen shows is DERIVED from the pair:
  `core/worker_status.py` and `lib/workerStatus.ts` read one rule each off
  `archived_at` and this column, so what is stored is the reason and never the
  sentence. Two CHECKs: the value is one of the two, and a reason belongs only
  to somebody who is actually archived -- a reason on a working person would
  tint every roster with a departure that never happened.
* `trainee_promotions.outcome VARCHAR(16) NULL` -- 'promoted' or 'failed'.
  Until today a trial period could only end in a post, so a foreman who had
  watched somebody fail had no answer to give the tablet and left the question
  open forever (question 19a).
* `ck_trainee_promotions_resolved` is rewritten because of that second one. It
  used to read «resolved means resolved_at + chosen_spec + resolved_by_name,
  open means none of them»; a failed trial has no post to name, so the post is
  now required only when the trial was passed: a resolved row carries
  `resolved_at` + `resolved_by_name` + (`outcome = 'failed'` OR `chosen_spec`).
  An open row carries none of them and no outcome either -- a question nobody
  has answered cannot already have a result.

**Repair, then constrain (invariant 10).** Both columns are easy to add by
hand from the plan, and the repair runs before any of the four constraints:

* a reason or an outcome typed as the words a person here says rather than as
  a code is read as the code it means -- REASON_WORDS and OUTCOME_WORDS below
  are that vocabulary; a word neither column knows is cleared and named in the
  log, because a value nothing recognises would otherwise show every screen an
  empty status it cannot explain;
* a reason on somebody who is not archived is cleared. The other repair --
  archiving that person -- is unthinkable from a migration: nobody pressed it;
* the plan's repair, `outcome = 'promoted' WHERE resolved_at IS NOT NULL`,
  applied where the outcome is empty. Every trial that was closed before today
  was closed by somebody choosing a post, which IS a promotion; a 'failed'
  somebody typed in by hand is a decision and is left alone;
* an outcome on a row that is still open is cleared, and a resolved row that
  still cannot satisfy the rewritten rule -- no name on it, or promoted with no
  post -- is REOPENED, so the question goes back onto the tablet where a person
  answers it. If that person already has another open question, the unanswerable
  row is deleted instead: the partial unique index allows one open row each, and
  two would leave the nightly job unable to insert.

The downgrade puts `ck_trainee_promotions_resolved` back exactly as
`c4d8b1f7a293` wrote it, which it can only do after reopening the failed trials
-- a failed row names no post, and the old rule demands one of every resolved
row. That is the honest way down: one release back the plant has no word for a
failed trial, so the question is open again, while the person stays archived.

Every value is spelled out rather than imported from `core.*`: a migration has
to reproduce 11 September 2026 forever, and an import reproduces whatever the
other file says next year.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d8f1a3c5e580"
down_revision: str | None = "c7e9b1d3f479"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

REASON = "ck_workers_archive_reason"
REASON_SQL = "archive_reason IS NULL OR archive_reason IN ('dismissed', 'internship_failed')"
REASON_ARCHIVED = "ck_workers_archive_reason_archived"
REASON_ARCHIVED_SQL = "archive_reason IS NULL OR archived_at IS NOT NULL"

OUTCOME = "ck_trainee_promotions_outcome"
OUTCOME_SQL = "outcome IS NULL OR outcome IN ('promoted', 'failed')"

RESOLVED = "ck_trainee_promotions_resolved"
# c4d8b1f7a293's wording, character for character: the downgrade puts this back.
OLD_RESOLVED_SQL = (
    "(resolved_at IS NULL AND chosen_spec IS NULL AND resolved_by_name IS NULL) "
    "OR (resolved_at IS NOT NULL AND chosen_spec IS NOT NULL "
    "    AND resolved_by_name IS NOT NULL)"
)
NEW_RESOLVED_SQL = (
    "(resolved_at IS NULL AND chosen_spec IS NULL AND resolved_by_name IS NULL "
    "    AND outcome IS NULL) "
    "OR (resolved_at IS NOT NULL AND resolved_by_name IS NOT NULL "
    "    AND (outcome = 'failed' OR chosen_spec IS NOT NULL))"
)

# What a person typing into psql would have written, and the code it means.
REASON_WORDS = {
    "dismissed": "dismissed",
    "звільнено": "dismissed",
    "звільнений": "dismissed",
    "звільнена": "dismissed",
    "internship_failed": "internship_failed",
    "не пройшов стажування": "internship_failed",
    "не пройшла стажування": "internship_failed",
}
OUTCOME_WORDS = {
    "promoted": "promoted",
    "пройшов": "promoted",
    "пройшла": "promoted",
    "підвищено": "promoted",
    "failed": "failed",
    "не пройшов": "failed",
    "не пройшла": "failed",
}


def _column_type(conn, table: str, column: str) -> str | None:
    return conn.execute(
        sa.text(
            "SELECT data_type FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = :t AND column_name = :c"
        ),
        {"t": table, "c": column},
    ).scalar()


def _constraints(conn, table: str) -> set[str]:
    return {
        row[0]
        for row in conn.execute(
            sa.text("SELECT conname FROM pg_constraint WHERE conrelid = CAST(:t AS regclass)"),
            {"t": f"public.{table}"},
        ).fetchall()
    }


def _read_words(conn, table: str, column: str, words: dict[str, str], label: str) -> None:
    """Codes stay, the Ukrainian a person types is read, anything else is cleared."""
    found = conn.execute(
        sa.text(f"SELECT id, {column} FROM {table} WHERE {column} IS NOT NULL")
    ).fetchall()
    for row_id, raw in found:
        code = words.get(str(raw).strip().lower())
        if code == str(raw):
            continue
        if code is None:
            print(f"[МІГРАЦІЯ] {table}.{column}: «{raw}» — {label} (рядок {row_id}), стерто")
        conn.execute(
            sa.text(f"UPDATE {table} SET {column} = :v WHERE id = :i"),
            {"v": code, "i": row_id},
        )


def repair(conn) -> None:
    """Everything before the four constraints, on columns that already exist.

    Separate from upgrade() so tests/test_k_schema.py can run it against rows
    the constraints would refuse.
    """
    _read_words(conn, "workers", "archive_reason", REASON_WORDS, "невідома причина архівації")
    _read_words(
        conn,
        "trainee_promotions",
        "outcome",
        OUTCOME_WORDS,
        "невідомий результат стажування",
    )

    working = conn.exec_driver_sql(
        "UPDATE workers SET archive_reason = NULL "
        "WHERE archive_reason IS NOT NULL AND archived_at IS NULL"
    ).rowcount
    if working:
        print(
            "[МІГРАЦІЯ] workers.archive_reason: причину знято з людей, які працюють "
            f"({working}) — архівує людину лише той, хто натиснув кнопку"
        )

    # The plan's repair. Every trial closed before today was closed by somebody
    # choosing a post, which is what «promoted» means; a 'failed' typed in by
    # hand is a decision and is left where it is.
    promoted = conn.exec_driver_sql(
        "UPDATE trainee_promotions SET outcome = 'promoted' "
        "WHERE resolved_at IS NOT NULL AND outcome IS NULL"
    ).rowcount
    if promoted:
        print(f"[МІГРАЦІЯ] trainee_promotions: закриті стажування визнано пройденими: {promoted}")

    still_open = conn.exec_driver_sql(
        "UPDATE trainee_promotions SET outcome = NULL "
        "WHERE resolved_at IS NULL AND outcome IS NOT NULL"
    ).rowcount
    if still_open:
        print(
            "[МІГРАЦІЯ] trainee_promotions: результат знято з питань, на які ще не "
            f"відповіли ({still_open})"
        )

    _reopen_or_drop(
        conn,
        "resolved_at IS NOT NULL AND (resolved_by_name IS NULL "
        "OR (outcome IS DISTINCT FROM 'failed' AND chosen_spec IS NULL))",
        "закрите без відповіді",
    )


def _reopen_or_drop(conn, broken: str, why: str) -> None:
    """A closed row nobody can read is put back on the tablet, or dropped.

    Dropped only when the same person already has an open question: the partial
    unique index allows exactly one, and a second would stop the nightly job
    from inserting at all.
    """
    rows = conn.execute(
        sa.text(f"SELECT id, worker_id, worker_name FROM trainee_promotions WHERE {broken}")
    ).fetchall()
    for row_id, worker_id, worker_name in rows:
        taken = (
            worker_id is not None
            and conn.execute(
                sa.text(
                    "SELECT 1 FROM trainee_promotions WHERE worker_id = :w "
                    "AND resolved_at IS NULL AND id <> :i LIMIT 1"
                ),
                {"w": worker_id, "i": row_id},
            ).scalar()
        )
        if taken:
            conn.execute(sa.text("DELETE FROM trainee_promotions WHERE id = :i"), {"i": row_id})
            print(
                f"[МІГРАЦІЯ] trainee_promotions: стажування {worker_name} ({why}) видалено — "
                "у цієї людини вже є відкрите питання про посаду"
            )
            continue
        conn.execute(
            sa.text(
                "UPDATE trainee_promotions SET resolved_at = NULL, resolved_by_id = NULL, "
                "resolved_by_name = NULL, chosen_spec = NULL, outcome = NULL WHERE id = :i"
            ),
            {"i": row_id},
        )
        print(
            f"[МІГРАЦІЯ] trainee_promotions: стажування {worker_name} ({why}) знову "
            "відкрите — питання повернулося бригадиру"
        )


def upgrade() -> None:
    conn = op.get_bind()

    conn.exec_driver_sql("ALTER TABLE workers ADD COLUMN IF NOT EXISTS archive_reason VARCHAR(32)")
    if _column_type(conn, "workers", "archive_reason") != "character varying":
        conn.exec_driver_sql(
            "ALTER TABLE workers ALTER COLUMN archive_reason TYPE VARCHAR(32) "
            "USING left(trim(archive_reason::text), 32)"
        )
    conn.exec_driver_sql(
        "ALTER TABLE trainee_promotions ADD COLUMN IF NOT EXISTS outcome VARCHAR(16)"
    )
    if _column_type(conn, "trainee_promotions", "outcome") != "character varying":
        conn.exec_driver_sql(
            "ALTER TABLE trainee_promotions ALTER COLUMN outcome TYPE VARCHAR(16) "
            "USING left(trim(outcome::text), 16)"
        )

    repair(conn)

    # The non-additive half: the rule about a closed trial changes shape, so the
    # old one comes off before the new one goes on. Nothing writes to this table
    # while a migration holds its lock.
    op.execute(f"ALTER TABLE trainee_promotions DROP CONSTRAINT IF EXISTS {RESOLVED}")
    op.execute(
        f"ALTER TABLE trainee_promotions ADD CONSTRAINT {RESOLVED} CHECK ({NEW_RESOLVED_SQL})"
    )
    print(
        "[МІГРАЦІЯ] trainee_promotions: стажування тепер може закінчитися і невдало — "
        "посаду вказують лише для пройденого"
    )

    promotions = _constraints(conn, "trainee_promotions")
    if OUTCOME in promotions:
        print(f"[МІГРАЦІЯ] Обмеження {OUTCOME} вже стоїть")
    else:
        op.execute(f"ALTER TABLE trainee_promotions ADD CONSTRAINT {OUTCOME} CHECK ({OUTCOME_SQL})")

    people = _constraints(conn, "workers")
    for name, rule in ((REASON, REASON_SQL), (REASON_ARCHIVED, REASON_ARCHIVED_SQL)):
        if name in people:
            print(f"[МІГРАЦІЯ] Обмеження {name} вже стоїть")
        else:
            op.execute(f"ALTER TABLE workers ADD CONSTRAINT {name} CHECK ({rule})")
    print(
        "[МІГРАЦІЯ] workers: архівна картка тепер каже, чому людина пішла — "
        "звільнено або не пройшов стажування"
    )


def downgrade() -> None:
    conn = op.get_bind()

    # The old rule demands a post of every closed trial, and a failed one names
    # none, so the failures go back to being open questions before it returns.
    op.execute(f"ALTER TABLE trainee_promotions DROP CONSTRAINT IF EXISTS {RESOLVED}")
    _reopen_or_drop(
        conn,
        "resolved_at IS NOT NULL AND (chosen_spec IS NULL OR resolved_by_name IS NULL)",
        "стажування не пройдено",
    )

    op.execute(f"ALTER TABLE trainee_promotions DROP CONSTRAINT IF EXISTS {OUTCOME}")
    op.execute(f"ALTER TABLE workers DROP CONSTRAINT IF EXISTS {REASON}")
    op.execute(f"ALTER TABLE workers DROP CONSTRAINT IF EXISTS {REASON_ARCHIVED}")
    op.execute("ALTER TABLE trainee_promotions DROP COLUMN IF EXISTS outcome")
    op.execute("ALTER TABLE workers DROP COLUMN IF EXISTS archive_reason")
    op.execute(
        f"ALTER TABLE trainee_promotions ADD CONSTRAINT {RESOLVED} CHECK ({OLD_RESOLVED_SQL})"
    )
