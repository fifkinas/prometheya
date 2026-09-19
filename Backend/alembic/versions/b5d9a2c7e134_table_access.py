"""Who may sit at a table: an optional restriction the foreman edits from the floor

Revision ID: b5d9a2c7e134
Revises: f2c6a4e8b1d3
Create Date: 2026-09-19

Batch «О», item «О-4». The owner's correction of 19.09.2026: a table is open by
default, and a foreman -- from the panel or from his phone, while the shift is
running -- names who may scan at one particular bench: only welders, only
solderers, or a list of posts he picks.

Three rules, and this column is the first of them:

1. Every table admits anyone. That is the default and it is what NULL means.
2. A restriction is optional, per table, and changed while the shift is running,
   by trade or by naming posts.
3. A person outside the list is refused at bind, with a sentence that names the
   allowed posts and the one repair: ask the foreman to open the table.

`station_kind` is NOT touched. It stays a settable field of the row -- the
table's place in the flow, which a foreman sets and changes -- and it is never
derived from who is sitting there. There is no «universal» literal, because
«universal» is not a kind: it is a table whose restriction is empty, which is
every table until somebody narrows one.

**Why an array with no foreign key and no CHECK.** The shape is
`specializations.trainee_next_posts`: post codes, unvalidated by the schema, read
through the dictionary for their labels. A code the dictionary later retires
still displays its Ukrainian label and still refuses outsiders, because «only
welders work here» is a true statement about this table until a person changes
it -- and a FK with ON DELETE would quietly turn that table back into an open
one the morning HR tidied the dictionary. The panel is where a code is checked
against the dictionary, at the moment a human types it and can answer for it.

**NULL and the empty array mean the same thing, so only one of them is stored.**
`{}` is normalised to NULL here and on every write, because two spellings of
«anyone» is one spelling too many for a column three screens read.

**The backfill is NULL on every row, and that is a decision, not a shortcut.**
`bind_worker` reads no post today: no table on the plant refuses anybody. Any
other backfill -- welding tables to welders, soldering to solderers -- would
manufacture, on the morning of the deploy, a refusal that cannot happen the
evening before, at benches where the plant's own tests bind a welder to a
soldering table on purpose. Restrictions are set by hand, one table at a time,
by the person who knows the bench.

**`ck_workplace_bindings_reason` gains `retired`.** Switching a table off while
somebody is bound to it releases that binding, and none of the four existing
reasons is true of it: `left` is the worker's own «Звільнити стіл», `moved` is
his next table, `displaced` is another worker, `shift_end` is the 23:50 job.
A table retired under a person is the panel's act, and the release says so.

**The downgrade is a rehearsal step, not a rollback plan.** It prints every
restriction before it drops it -- the column is the only place that list lives,
and there is no journal row to reconstruct it from -- and it re-reads every
`retired` release as `left`, because the old CHECK admits nothing else. The
distinction between «the table was switched off under me» and «I stood up» is
lost; that is the price, said out loud here rather than found in a query later.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b5d9a2c7e134"
down_revision: str | None = "f2c6a4e8b1d3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Spelled out rather than imported from `core.*`: a migration is read by the
# database it finds, not by the image it shipped with (`f1b3c5e7a802:61-63`).
REASON_RETIRED = "retired"
REASONS_BEFORE = ("left", "moved", "displaced", "shift_end")
REASONS = (*REASONS_BEFORE, REASON_RETIRED)
# What a retirement becomes if this revision is ever rolled back. `left` and not
# `displaced`: nobody took the table, it stopped being a table.
REASON_ON_DOWNGRADE = "left"

CK_BINDING_REASON = "ck_workplace_bindings_reason"


def _table_exists(conn, name: str) -> bool:
    return bool(conn.exec_driver_sql(f"SELECT to_regclass('public.{name}') IS NOT NULL").scalar())


def _constraints(conn, table: str) -> set[str]:
    rows = conn.execute(
        sa.text("SELECT conname FROM pg_constraint WHERE conrelid = to_regclass(:t)"),
        {"t": f"public.{table}"},
    ).fetchall()
    return {row[0] for row in rows}


def _quoted(values: Sequence[str]) -> str:
    return ", ".join(f"'{value}'" for value in values)


def upgrade() -> None:
    conn = op.get_bind()

    _allowed_posts(conn)
    _retired_reason(conn)


def _allowed_posts(conn) -> None:
    """The restriction column, added open and normalised to one spelling."""
    # Bare, then repaired -- the order this repository always uses
    # (`b3e7a1d5c084`), with the adoption step of `d4f8b2c6e910`: the column may
    # already be there, typed by hand against a plan that was read before it
    # shipped, holding an empty array where this release stores NULL.
    op.execute("ALTER TABLE workplaces ADD COLUMN IF NOT EXISTS allowed_posts VARCHAR[]")
    op.execute("ALTER TABLE workplaces ALTER COLUMN allowed_posts DROP DEFAULT")
    op.execute("ALTER TABLE workplaces ALTER COLUMN allowed_posts DROP NOT NULL")

    emptied = conn.exec_driver_sql(
        "UPDATE workplaces SET allowed_posts = NULL "
        "WHERE allowed_posts IS NOT NULL AND cardinality(allowed_posts) = 0"
    ).rowcount

    for code, label, posts in conn.exec_driver_sql(
        "SELECT code, label_uk, allowed_posts FROM workplaces "
        "WHERE allowed_posts IS NOT NULL ORDER BY display_order, code"
    ).fetchall():
        named = ", ".join(posts)
        print(f"[МІГРАЦІЯ] Стіл «{label}» ({code}) вже має обмеження: {named}")

    restricted = conn.exec_driver_sql(
        "SELECT count(*) FROM workplaces WHERE allowed_posts IS NOT NULL"
    ).scalar()

    print(
        f"[МІГРАЦІЯ] workplaces.allowed_posts: порожніх списків прочитано як «будь-хто»: {emptied}"
    )
    print(f"[МІГРАЦІЯ] Столів з обмеженням доступу: {restricted}")


def _retired_reason(conn) -> None:
    """Widen the release reasons by one value: the table was switched off."""
    if not _table_exists(conn, "workplace_bindings"):
        print("[МІГРАЦІЯ] Таблиці workplace_bindings немає — причини звільнення не розширюємо")
        return

    wide = _quoted(REASONS)
    for row_id, value in conn.exec_driver_sql(
        "SELECT id, release_reason FROM workplace_bindings "
        f"WHERE release_reason IS NOT NULL AND release_reason NOT IN ({wide}) ORDER BY id"
    ).fetchall():
        print(
            f"[МІГРАЦІЯ] Закріплення #{row_id}: причина «{value}» невідома — "
            f"читаємо як «{REASON_ON_DOWNGRADE}»"
        )
    repaired = conn.exec_driver_sql(
        f"UPDATE workplace_bindings SET release_reason = '{REASON_ON_DOWNGRADE}' "
        f"WHERE release_reason IS NOT NULL AND release_reason NOT IN ({wide})"
    ).rowcount

    if CK_BINDING_REASON in _constraints(conn, "workplace_bindings"):
        op.execute(f"ALTER TABLE workplace_bindings DROP CONSTRAINT {CK_BINDING_REASON}")
    op.execute(
        f"ALTER TABLE workplace_bindings ADD CONSTRAINT {CK_BINDING_REASON} "
        f"CHECK (release_reason IS NULL OR release_reason IN ({wide}))"
    )

    print(f"[МІГРАЦІЯ] workplace_bindings.release_reason: невідомих причин виправлено: {repaired}")
    print(f"[МІГРАЦІЯ] workplace_bindings.release_reason: додано причину «{REASON_RETIRED}»")


def downgrade() -> None:
    """A rehearsal step. What it cannot restore, it names before it drops it."""
    conn = op.get_bind()

    if _table_exists(conn, "workplace_bindings"):
        moved = conn.exec_driver_sql(
            f"UPDATE workplace_bindings SET release_reason = '{REASON_ON_DOWNGRADE}' "
            f"WHERE release_reason = '{REASON_RETIRED}'"
        ).rowcount
        if CK_BINDING_REASON in _constraints(conn, "workplace_bindings"):
            op.execute(f"ALTER TABLE workplace_bindings DROP CONSTRAINT {CK_BINDING_REASON}")
        op.execute(
            f"ALTER TABLE workplace_bindings ADD CONSTRAINT {CK_BINDING_REASON} "
            f"CHECK (release_reason IS NULL OR release_reason IN ({_quoted(REASONS_BEFORE)}))"
        )
        print(
            "[МІГРАЦІЯ] workplace_bindings.release_reason: звільнень через вимкнення "
            f"стола перечитано як «{REASON_ON_DOWNGRADE}»: {moved}"
        )

    # Printed one row at a time, because after the DROP nothing holds them: the
    # column is the only record of who was allowed where, and a rollback and a
    # redeploy start every table open again. Whoever narrowed a table narrows it
    # by hand a second time, from this log.
    if _table_exists(conn, "workplaces"):
        for code, label, posts in conn.exec_driver_sql(
            "SELECT code, label_uk, allowed_posts FROM workplaces "
            "WHERE allowed_posts IS NOT NULL ORDER BY display_order, code"
        ).fetchall():
            named = ", ".join(posts)
            print(f"[МІГРАЦІЯ] Стіл «{label}» ({code}): обмеження «{named}» втрачено")

    op.execute("ALTER TABLE workplaces DROP COLUMN IF EXISTS allowed_posts")
