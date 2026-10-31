"""«Змінити виріб»: a pack moved to another article by hand, on the record («КЯ-14»)

Revision ID: d8b3f6a1e472
Revises: f3a9c6e2d814
Create Date: 2026-10-31

The owner, 28.10.2026: a group leader and above opens a person's day, picks
the packs scanned under the wrong article and changes it, with a reason. The
case that day: thirteen packs made under PRO-3S6P-21700-50S-01 that were
6S3P, put right by a programmer's SQL.

  * **`unit_corrections`** -- one row per pack moved: the pack
    (`fk_unit_corrections_unit`, RESTRICT -- the pack may not disappear from
    under its record; the programmer's test-pack delete removes these rows by
    name in the same transaction, «КЯ-8»), the article before and after
    (`fk_unit_corrections_from_battery`, `fk_unit_corrections_to_battery`, SET
    NULL, each with its name frozen in VARCHAR(120)), the reason
    (`ck_unit_corrections_reason`, at least five characters after trimming),
    when (`corrected_at`, TIMESTAMPTZ) and by whom
    (`fk_unit_corrections_corrected_by`, SET NULL, `corrected_by_name` frozen).
    Indexed by pack (the timeline's read) and by time (a period's read).

**No repair.** The table is new; nothing existing can violate it.

**The downgrade** counts the records it forgets, then drops the table; the
packs keep the article they were moved to -- what goes is the history of the
move.

Every value is spelled out rather than imported from `core.*`; no SQL here is
built from anything but constants.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d8b3f6a1e472"
down_revision: str | None = "f3a9c6e2d814"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "unit_corrections"
UNIT_INDEX = "ix_unit_corrections_unit"
TIME_INDEX = "ix_unit_corrections_corrected_at"
REASON_CHECK = "char_length(btrim(reason)) >= 5"
COUNT_ROWS = f"SELECT count(*) FROM {TABLE}"


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "unit_id",
            sa.Integer(),
            sa.ForeignKey("battery_units.id", name="fk_unit_corrections_unit", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "from_battery_id",
            sa.Integer(),
            sa.ForeignKey(
                "battery_configs.id", name="fk_unit_corrections_from_battery", ondelete="SET NULL"
            ),
            nullable=True,
        ),
        sa.Column("from_battery_name", sa.String(120), nullable=False),
        sa.Column(
            "to_battery_id",
            sa.Integer(),
            sa.ForeignKey(
                "battery_configs.id", name="fk_unit_corrections_to_battery", ondelete="SET NULL"
            ),
            nullable=True,
        ),
        sa.Column("to_battery_name", sa.String(120), nullable=False),
        sa.Column("reason", sa.String(300), nullable=False),
        sa.Column(
            "corrected_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "corrected_by_id",
            sa.Integer(),
            sa.ForeignKey(
                "workers.id", name="fk_unit_corrections_corrected_by", ondelete="SET NULL"
            ),
            nullable=True,
        ),
        sa.Column("corrected_by_name", sa.String(120), nullable=False),
        sa.CheckConstraint(REASON_CHECK, name="ck_unit_corrections_reason"),
    )
    op.create_index(UNIT_INDEX, TABLE, ["unit_id"])
    op.create_index(TIME_INDEX, TABLE, ["corrected_at"])
    print("[МІГРАЦІЯ] Таблицю змін виробу створено; рядків: 0")


def downgrade() -> None:
    conn = op.get_bind()
    rows = int(conn.execute(sa.text(COUNT_ROWS)).scalar_one())
    print(
        f"[МІГРАЦІЯ] Буде втрачено записів «Змінити виріб»: {rows} "
        "(вироби лишаються з тим виробом, на який їх змінили)"
    )
    op.drop_index(TIME_INDEX, table_name=TABLE)
    op.drop_index(UNIT_INDEX, table_name=TABLE)
    op.drop_table(TABLE)
