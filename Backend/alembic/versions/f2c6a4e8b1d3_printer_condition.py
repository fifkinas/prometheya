"""The Godex says what is wrong with it: a state on the printer row

Revision ID: f2c6a4e8b1d3
Revises: d4f8b2c6e910
Create Date: 2026-09-19

Batch «О», item «О-7» -- what replaces batch «Н». On the evening of 18.09.2026
the owner withdrew the Zebra transition -- «пока что проектируемся систему только под то, что имеем» --
and the same evening the bench answered the question that batch had been
designed to solve: `~S,CHECK` written to `/dev/godex_spec`, opened
`O_RDWR | O_NONBLOCK`, comes back as two digits. `00` is ready. `04` is the head
cover open **and** the roll pulled -- one code for both, because the printer
cannot tell them apart and neither can we, so one sentence names both repairs.
`01` was seen once, after a roll was reinserted and FEED pressed; what it means
is unconfirmed, so it refuses nothing. One read in 135 over 170 seconds came back
empty, which is «no change», never a state.

The printers the plant already owns therefore do have a state channel, and this
migration is where it is kept.

* `printers.last_condition` -- one literal, never a set of flags: `ready`,
  `attention`, `busy`, `unknown`. NULL means «never read», which is a different
  fact from `unknown` («asked, no answer»), and that is why the column is
  nullable rather than defaulted.
* `printers.last_condition_at` -- when it was read. A state with no timestamp is
  a claim about now that nobody can check, so the pair CHECK ties the two
  together: both, or neither.
* `ck_label_runs_source` gains `tablet`. Until now only unit-label runs and the
  browser sticker wrote a `label_runs` row, so the table could size one label
  kind out of five. The four other print paths -- the staff badge, `battery_small`,
  `box` and `battery_spec` -- start writing rows in the same release, and the
  foreman's wall tablet is a fourth source beside the station, the phone and the
  panel.

**The rule this column serves, and the one it must never break:** a state may
refuse a job *before* any byte is written; it may never resolve one that was. The
ack stays the agent's own completed write, and `label_runs.printed` never comes
from a status read.

**Adoption.** Both columns are repaired before the CHECKs go on: a literal this
release has never heard of is cleared with the printer named in the log, and a
half-filled pair -- a state with no time, or a time with no state -- is cleared
too, because half of that fact is no fact. `label_runs.source` is widened, never
narrowed, so no existing row can fail the new CHECK.

**The downgrade is a rehearsal step, not a rollback plan.** It drops the two
columns, printing every state it is about to lose, and narrows
`ck_label_runs_source` back to three values -- which means the rows this release
wrote from a tablet must become something the old CHECK admits. They become
`station`: of the three, the wall tablet is the shop-floor device, and the run's
`printer_code` and `workplace_id` still say where the paper came out. The
distinction between a tablet and a station is lost, and that is the price of the
rollback, said out loud rather than discovered later.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "f2c6a4e8b1d3"
down_revision: str | None = "d4f8b2c6e910"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Spelled out rather than imported from `core.*`: a migration is read by the
# database it finds, not by the image it shipped with (`f1b3c5e7a802:61-63`).
CONDITION_READY = "ready"
CONDITION_ATTENTION = "attention"
CONDITION_BUSY = "busy"
CONDITION_UNKNOWN = "unknown"
CONDITIONS = (CONDITION_READY, CONDITION_ATTENTION, CONDITION_BUSY, CONDITION_UNKNOWN)

SOURCE_TABLET = "tablet"
SOURCES_BEFORE = ("station", "phone", "panel")
SOURCES = (*SOURCES_BEFORE, SOURCE_TABLET)
# What a tablet run becomes if this revision is ever rolled back. `station` and
# not `panel`: both are a screen somebody pressed, and only one of them stands on
# the shop floor.
SOURCE_ON_DOWNGRADE = "station"
# What an unreadable hand-typed source becomes on the way up. `panel` is the
# source that claims the least: it says a person pressed a button somewhere in
# the office, which is the most that can be known about a row nobody can explain.
SOURCE_ON_REPAIR = "panel"

CK_CONDITION = "ck_printers_last_condition"
CK_CONDITION_PAIR = "ck_printers_condition_pair"
CK_RUNS_SOURCE = "ck_label_runs_source"


def _table_exists(conn, name: str) -> bool:
    return bool(conn.exec_driver_sql(f"SELECT to_regclass('public.{name}') IS NOT NULL").scalar())


def _constraints(conn, table: str) -> set[str]:
    rows = conn.execute(
        sa.text("SELECT conname FROM pg_constraint WHERE conrelid = to_regclass(:t)"),
        {"t": f"public.{table}"},
    ).fetchall()
    return {row[0] for row in rows}


def _add_constraint(conn, table: str, name: str, definition: str) -> None:
    if name in _constraints(conn, table):
        print(f"[МІГРАЦІЯ] Обмеження {name} вже стоїть")
        return
    conn.exec_driver_sql(f"ALTER TABLE {table} ADD CONSTRAINT {name} {definition}")


def _quoted(values: Sequence[str]) -> str:
    return ", ".join(f"'{value}'" for value in values)


def upgrade() -> None:
    conn = op.get_bind()

    _condition_columns(conn)
    _runs_source(conn)


def _condition_columns(conn) -> None:
    """The state and the time it was read, repaired before they are constrained."""
    # Bare, then repaired, then constrained -- the order this repository always
    # uses (`b3e7a1d5c084`), with the step `d4f8b2c6e910` added: the column may
    # already be there, typed by hand, holding a word this release never heard.
    op.execute("ALTER TABLE printers ADD COLUMN IF NOT EXISTS last_condition VARCHAR(16)")
    op.execute(
        "ALTER TABLE printers ADD COLUMN IF NOT EXISTS last_condition_at TIMESTAMP WITH TIME ZONE"
    )
    op.execute("ALTER TABLE printers ALTER COLUMN last_condition DROP DEFAULT")
    op.execute(
        "ALTER TABLE printers ALTER COLUMN last_condition TYPE VARCHAR(16) "
        "USING left(last_condition::text, 16)"
    )

    known = _quoted(CONDITIONS)
    for row_id, code, value in conn.exec_driver_sql(
        "SELECT id, code, last_condition FROM printers "
        f"WHERE last_condition IS NOT NULL AND last_condition NOT IN ({known}) "
        "ORDER BY id"
    ).fetchall():
        print(
            f"[МІГРАЦІЯ] Принтер #{row_id} «{code}»: стан «{value}» невідомий — "
            "читаємо як «ще не читали»"
        )

    # Both columns at once: an unreadable state leaves behind a timestamp that
    # claims a state nobody has, which is what the pair CHECK refuses.
    cleared = conn.exec_driver_sql(
        "UPDATE printers SET last_condition = NULL, last_condition_at = NULL "
        f"WHERE last_condition IS NOT NULL AND last_condition NOT IN ({known})"
    ).rowcount

    halves = conn.exec_driver_sql(
        "UPDATE printers SET last_condition = NULL, last_condition_at = NULL "
        "WHERE (last_condition IS NULL) <> (last_condition_at IS NULL)"
    ).rowcount

    _add_constraint(
        conn,
        "printers",
        CK_CONDITION,
        f"CHECK (last_condition IS NULL OR last_condition IN ({known}))",
    )
    _add_constraint(
        conn,
        "printers",
        CK_CONDITION_PAIR,
        "CHECK ((last_condition IS NULL) = (last_condition_at IS NULL))",
    )

    print(f"[МІГРАЦІЯ] printers.last_condition: невідомих станів знято: {cleared}")
    print(f"[МІГРАЦІЯ] printers.last_condition: неповних пар очищено: {halves}")


def _runs_source(conn) -> None:
    """Widen the run log's source set by one value."""
    if not _table_exists(conn, "label_runs"):
        print("[МІГРАЦІЯ] Таблиці label_runs немає — джерело друку не розширюємо")
        return

    wide = _quoted(SOURCES)
    for row_id, value in conn.exec_driver_sql(
        f"SELECT id, source FROM label_runs WHERE source NOT IN ({wide}) ORDER BY id"
    ).fetchall():
        print(
            f"[МІГРАЦІЯ] Запуск друку #{row_id}: джерело «{value}» невідоме — "
            f"читаємо як «{SOURCE_ON_REPAIR}»"
        )
    repaired = conn.exec_driver_sql(
        f"UPDATE label_runs SET source = '{SOURCE_ON_REPAIR}' WHERE source NOT IN ({wide})"
    ).rowcount

    if CK_RUNS_SOURCE in _constraints(conn, "label_runs"):
        op.execute(f"ALTER TABLE label_runs DROP CONSTRAINT {CK_RUNS_SOURCE}")
    op.execute(f"ALTER TABLE label_runs ADD CONSTRAINT {CK_RUNS_SOURCE} CHECK (source IN ({wide}))")

    print(f"[МІГРАЦІЯ] label_runs.source: невідомих джерел виправлено: {repaired}")
    print(f"[МІГРАЦІЯ] label_runs.source: додано джерело «{SOURCE_TABLET}»")


def downgrade() -> None:
    """A rehearsal step. What it cannot restore, it names before it drops it."""
    conn = op.get_bind()

    if _table_exists(conn, "label_runs"):
        moved = conn.exec_driver_sql(
            f"UPDATE label_runs SET source = '{SOURCE_ON_DOWNGRADE}' "
            f"WHERE source = '{SOURCE_TABLET}'"
        ).rowcount
        if CK_RUNS_SOURCE in _constraints(conn, "label_runs"):
            op.execute(f"ALTER TABLE label_runs DROP CONSTRAINT {CK_RUNS_SOURCE}")
        op.execute(
            f"ALTER TABLE label_runs ADD CONSTRAINT {CK_RUNS_SOURCE} "
            f"CHECK (source IN ({_quoted(SOURCES_BEFORE)}))"
        )
        print(
            "[МІГРАЦІЯ] label_runs.source: запусків із планшета перечитано "
            f"як «{SOURCE_ON_DOWNGRADE}»: {moved}"
        )

    # Printed one row at a time, because after the DROP nothing holds them: a
    # rollback and a redeploy start every printer at «ще не читали», and the
    # first poll fills it again within twenty seconds -- but the log is the only
    # place the state before the rollback survives at all.
    for row_id, code, value, read_at in conn.exec_driver_sql(
        "SELECT id, code, last_condition, last_condition_at FROM printers "
        "WHERE last_condition IS NOT NULL ORDER BY id"
    ).fetchall():
        print(f"[МІГРАЦІЯ] Принтер #{row_id} «{code}»: стан «{value}» від {read_at} втрачено")

    op.execute("ALTER TABLE printers DROP COLUMN IF EXISTS last_condition_at")
    op.execute("ALTER TABLE printers DROP COLUMN IF EXISTS last_condition")
