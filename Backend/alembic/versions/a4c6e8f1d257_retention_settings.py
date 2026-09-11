"""How long the plant keeps what it deletes on a clock: `retention_settings`

Revision ID: a4c6e8f1d257
Revises: f2a8c4e6b391
Create Date: 2026-09-11

Batch «К», item «К-N5» (owner, 11.09.2026). Every retention window was a Python
constant or an environment variable, so changing one was a deploy. Four of them
move into one row, `id = 1` pinned by `ck_retention_settings_singleton` -- the
shape `export_settings` and `production_settings` already use:

| column | window | seeded from | bounds |
|---|---|---|---|
| `shift_days` | exported shifts (`shift_cleanup.py`) | env `SHIFT_RETENTION_DAYS`, default 60 | 30-3650 |
| `worker_journal_days` | the dossier's «Журнал» | `WORKER_JOURNAL_RETENTION_DAYS` = 60 | 30-3650 |
| `cosmetic_journal_days` | cosmetic action-journal lines | `COSMETIC_RETENTION_DAYS` = 30 | 7-3650 |
| `session_history_days` | finished device sessions | `session_cleanup.HISTORY` = 30 | 7-365 |

**Seeded with the live values, so the deploy changes nothing.** `shift_days` is
read from the environment exactly where `services/shift_cleanup.py` reads it,
because this migration runs inside the same container with the same `.env`.
A value there below the floor (or above the ceiling) is clamped into the range
and said so in the deploy log: the CHECK could not hold it, and the clamp keeps
shifts LONGER, which is the direction nothing is lost in. Only these four
windows are here; what is kept forever (payroll facts, the journal's
`keep_forever` rows, stock movements) has no column, so no knob can shorten it.
Backup keep-days stay in the environment (question 10).

**Repair, then constrain (invariant 10).** A settings table is easy to make by
hand from the plan, so a hand-made one is adopted:

* a second row is deleted before the singleton CHECK exists -- row 1 is the one
  every read looks for;
* each column is added where missing, a non-integer one is read as a number
  where it is one and emptied where it is not;
* an empty value takes the seed, an out-of-range value is clamped into its
  bounds, each named in the log with the value it had;
* only then NOT NULL, the defaults, the five CHECKs, and row 1 if none exists.

The downgrade drops the table; one release back every window is a constant
again, and those constants are what the row was seeded from.

Every value is spelled out rather than imported from `core.*`: a migration has
to reproduce 11 September 2026 forever, and an import reproduces whatever the
other file says next year.
"""

import os
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a4c6e8f1d257"
down_revision: str | None = "f2a8c4e6b391"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "retention_settings"
SINGLETON = "ck_retention_settings_singleton"

# column -> (seed as the code ran on 11.09.2026, floor, ceiling)
WINDOWS: dict[str, tuple[int, int, int]] = {
    "shift_days": (60, 30, 3650),
    "worker_journal_days": (60, 30, 3650),
    "cosmetic_journal_days": (30, 7, 3650),
    "session_history_days": (30, 7, 365),
}


def _check(column: str) -> str:
    return f"ck_{TABLE}_{column}"


def seeds() -> dict[str, int]:
    """The four windows the code applies today; `shift_days` from the env, like shift_cleanup."""
    values = {column: seed for column, (seed, _, _) in WINDOWS.items()}
    raw = os.getenv("SHIFT_RETENTION_DAYS")
    if raw is not None:
        try:
            values["shift_days"] = int(raw)
        except ValueError:
            # shift_cleanup would not even import with this value, so 60 is
            # what the plant can only have been running on.
            print(
                "[МІГРАЦІЯ] SHIFT_RETENTION_DAYS не є числом — зміни зберігаються 60 днів, "
                "як за замовчуванням"
            )
    _, floor, ceiling = WINDOWS["shift_days"]
    if not floor <= values["shift_days"] <= ceiling:
        clamped = min(max(values["shift_days"], floor), ceiling)
        print(
            f"[МІГРАЦІЯ] SHIFT_RETENTION_DAYS={values['shift_days']} поза межами "
            f"{floor}–{ceiling} днів — записано {clamped}"
        )
        values["shift_days"] = clamped
    return values


def _table_exists(conn) -> bool:
    return bool(conn.exec_driver_sql(f"SELECT to_regclass('public.{TABLE}') IS NOT NULL").scalar())


def _column_type(conn, column: str) -> str | None:
    return conn.execute(
        sa.text(
            "SELECT data_type FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = :t AND column_name = :c"
        ),
        {"t": TABLE, "c": column},
    ).scalar()


def repair(conn) -> None:
    """Everything before the constraints, on a table whose four columns exist as INTEGER.

    Separate from upgrade() so tests/test_k_schema.py can run it against rows
    the constraints would refuse.
    """
    extra = conn.exec_driver_sql(f"DELETE FROM {TABLE} WHERE id IS DISTINCT FROM 1").rowcount
    if extra:
        print(f"[МІГРАЦІЯ] {TABLE}: видалено зайвих рядків: {extra}")

    seed = seeds()
    for column, (_, floor, ceiling) in WINDOWS.items():
        empty = conn.exec_driver_sql(
            f"UPDATE {TABLE} SET {column} = {seed[column]} WHERE {column} IS NULL"
        ).rowcount
        if empty:
            print(f"[МІГРАЦІЯ] {TABLE}.{column}: порожнє значення — записано {seed[column]}")
        moved = conn.execute(
            sa.text(
                f"WITH found AS (SELECT id, {column} AS was FROM {TABLE} "
                f"WHERE {column} NOT BETWEEN :lo AND :hi) "
                f"UPDATE {TABLE} t SET {column} = GREATEST(:lo, LEAST(:hi, found.was)) "
                f"FROM found WHERE t.id = found.id RETURNING found.was, t.{column}"
            ),
            {"lo": floor, "hi": ceiling},
        ).fetchall()
        for was, now in moved:
            print(
                f"[МІГРАЦІЯ] {TABLE}.{column}: {was} поза межами {floor}–{ceiling} "
                f"днів — записано {now}"
            )


def upgrade() -> None:
    conn = op.get_bind()
    seed = seeds()

    if not _table_exists(conn):
        op.create_table(
            TABLE,
            sa.Column("id", sa.Integer(), primary_key=True),
            *[
                sa.Column(column, sa.Integer(), nullable=False, server_default=str(default))
                for column, (default, _, _) in WINDOWS.items()
            ],
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.CheckConstraint("id = 1", name=SINGLETON),
            *[
                sa.CheckConstraint(f"{column} BETWEEN {floor} AND {ceiling}", name=_check(column))
                for column, (_, floor, ceiling) in WINDOWS.items()
            ],
        )
        conn.execute(
            sa.text(
                f"INSERT INTO {TABLE} (id, {', '.join(WINDOWS)}) "
                f"VALUES (1, {', '.join(':' + c for c in WINDOWS)})"
            ),
            seed,
        )
        print(
            "[МІГРАЦІЯ] Строки зберігання даних перенесено в базу: зміни "
            f"{seed['shift_days']} дн., журнал працівника {seed['worker_journal_days']} дн., "
            f"косметичні записи {seed['cosmetic_journal_days']} дн., історія сеансів "
            f"{seed['session_history_days']} дн. — те саме, що діяло досі"
        )
        return

    print(f"[МІГРАЦІЯ] Таблиця {TABLE} уже є — приводимо її до канону")
    for column in WINDOWS:
        conn.exec_driver_sql(f"ALTER TABLE {TABLE} ADD COLUMN IF NOT EXISTS {column} INTEGER")
        if _column_type(conn, column) != "integer":
            conn.exec_driver_sql(
                f"ALTER TABLE {TABLE} ALTER COLUMN {column} TYPE INTEGER USING "
                f"CASE WHEN {column}::text ~ '^\\s*-?[0-9]{{1,9}}\\s*$' "
                f"THEN trim({column}::text)::integer END"
            )
    conn.exec_driver_sql(
        f"ALTER TABLE {TABLE} ADD COLUMN IF NOT EXISTS updated_at TIMESTAMP WITH TIME ZONE "
        "DEFAULT now()"
    )

    repair(conn)

    for column, (default, _, _) in WINDOWS.items():
        op.alter_column(
            TABLE,
            column,
            existing_type=sa.Integer(),
            nullable=False,
            server_default=str(default),
        )

    names = {c["name"] for c in sa.inspect(conn).get_check_constraints(TABLE)}
    wanted = {SINGLETON: "id = 1"} | {
        _check(column): f"{column} BETWEEN {floor} AND {ceiling}"
        for column, (_, floor, ceiling) in WINDOWS.items()
    }
    for name, rule in wanted.items():
        if name in names:
            print(f"[МІГРАЦІЯ] Обмеження {name} вже стоїть")
        else:
            op.create_check_constraint(name, TABLE, rule)

    # Only after the constraints exist, so a table that arrived empty leaves
    # with exactly one row, and that row is today's windows.
    conn.execute(
        sa.text(
            f"INSERT INTO {TABLE} (id, {', '.join(WINDOWS)}) "
            f"VALUES (1, {', '.join(':' + c for c in WINDOWS)}) ON CONFLICT (id) DO NOTHING"
        ),
        seed,
    )


def downgrade() -> None:
    # One release back every window is a constant again -- the constants this
    # row was seeded from.
    op.drop_table(TABLE)
