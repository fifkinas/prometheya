"""A Drive-upload pause that lasts N days: `export_settings.skip_upload_until`

Revision ID: f2a8c4e6b391
Revises: e7b3c9d5a216
Create Date: 2026-09-11

Batch «К», item «К-N1» (owner, 11.09.2026): the reports can be kept off Google
Drive one day at a time («Пропустити сьогодні»), and the plant wants a pause of
several days in one press. `skip_upload_date` stays the first day; the new
`skip_upload_until DATE NULL` is the last, inclusive. The pair is a closed
range, and «skip today» is both set to today. Backups are not paused by this
row and never were -- they do not read it.

`ck_export_settings_skip_range`: an end needs a start and may not precede it.

**Repair, then constrain (invariant 10).** One nullable column is the easiest
thing in the plan to add by hand, so it is adopted rather than created:

* the column is added only where it is missing;
* a hand-made column of another type (TEXT, most likely) is read value by
  value -- an ISO date or a Ukrainian «14.09.2026» survives, anything else is
  cleared and said so. The table is a singleton, so this is one row at most;
* an end with no start is cleared. Nothing has ever read this column, so such
  a pause never kept a single file off the Drive, and inventing a first day for
  it would be the migration starting a pause nobody pressed;
* the plan's repair: a start with no end, or an end before its start, is given
  the start as its end -- the one day the button named. A longer range typed in
  by hand that is already valid is left as it is;
* only then the CHECK.

The downgrade drops the CHECK and the column. A pause running at that moment
shrinks to its first day, which `skip_upload_date` still holds.

Every value is spelled out rather than imported from `core.*`: a migration has
to reproduce 11 September 2026 forever, and an import reproduces whatever the
other file says next year.
"""

import datetime as dt
import re
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "f2a8c4e6b391"
down_revision: str | None = "e7b3c9d5a216"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

RANGE = "ck_export_settings_skip_range"
RANGE_SQL = (
    "skip_upload_until IS NULL OR "
    "(skip_upload_date IS NOT NULL AND skip_upload_until >= skip_upload_date)"
)


def _column_type(conn, table: str, column: str) -> str | None:
    return conn.execute(
        sa.text(
            "SELECT data_type FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = :t AND column_name = :c"
        ),
        {"t": table, "c": column},
    ).scalar()


def _read_date(raw: str | None) -> dt.date | None:
    """An ISO date or the «dd.mm.yyyy» a person here types; None for anything else."""
    if raw is None:
        return None
    value = raw.strip()
    iso = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", value)
    local = re.fullmatch(r"(\d{2})\.(\d{2})\.(\d{4})", value)
    if iso:
        year, month, day = (int(part) for part in iso.groups())
    elif local:
        day, month, year = (int(part) for part in local.groups())
    else:
        return None
    try:
        return dt.date(year, month, day)
    except ValueError:
        return None


def repair(conn) -> None:
    """Everything before the CHECK, on a column that is already DATE.

    Separate from upgrade() so tests/test_k_schema.py can run it against rows
    the CHECK would refuse.
    """
    orphaned = conn.execute(
        sa.text(
            "UPDATE export_settings SET skip_upload_until = NULL "
            "WHERE skip_upload_until IS NOT NULL AND skip_upload_date IS NULL"
        )
    ).rowcount
    if orphaned:
        print(
            "[МІГРАЦІЯ] export_settings.skip_upload_until: кінець паузи без її початку "
            f"стерто ({orphaned}) — така пауза жодного дня не діяла"
        )

    closed = conn.execute(
        sa.text(
            "UPDATE export_settings SET skip_upload_until = skip_upload_date "
            "WHERE skip_upload_date IS NOT NULL "
            "AND (skip_upload_until IS NULL OR skip_upload_until < skip_upload_date)"
        )
    ).rowcount
    if closed:
        print(
            "[МІГРАЦІЯ] export_settings.skip_upload_until: пауза закінчується в день "
            f"свого початку ({closed})"
        )


def upgrade() -> None:
    conn = op.get_bind()

    conn.exec_driver_sql(
        "ALTER TABLE export_settings ADD COLUMN IF NOT EXISTS skip_upload_until DATE"
    )

    if _column_type(conn, "export_settings", "skip_upload_until") != "date":
        found = conn.execute(
            sa.text("SELECT id, skip_upload_until::text FROM export_settings")
        ).fetchall()
        conn.exec_driver_sql(
            "ALTER TABLE export_settings ALTER COLUMN skip_upload_until TYPE DATE USING NULL::date"
        )
        for row_id, raw in found:
            parsed = _read_date(raw)
            if parsed is not None:
                conn.execute(
                    sa.text("UPDATE export_settings SET skip_upload_until = :d WHERE id = :i"),
                    {"d": parsed, "i": row_id},
                )
            elif raw is not None and raw.strip():
                print(
                    "[МІГРАЦІЯ] export_settings.skip_upload_until: значення не є датою, "
                    f"стерто (рядок {row_id})"
                )

    repair(conn)

    present = {
        row[0]
        for row in conn.execute(
            sa.text(
                "SELECT conname FROM pg_constraint "
                "WHERE conrelid = 'public.export_settings'::regclass"
            )
        ).fetchall()
    }
    if RANGE in present:
        print(f"[МІГРАЦІЯ] Обмеження {RANGE} вже стоїть")
    else:
        conn.exec_driver_sql(
            f"ALTER TABLE export_settings ADD CONSTRAINT {RANGE} CHECK ({RANGE_SQL})"
        )


def downgrade() -> None:
    op.execute(f"ALTER TABLE export_settings DROP CONSTRAINT IF EXISTS {RANGE}")
    op.execute("ALTER TABLE export_settings DROP COLUMN IF EXISTS skip_upload_until")
