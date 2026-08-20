"""How many fit in a box, and what the big label says

Revision ID: a7d2e4f81c93
Revises: f5c1e8a3b0d7
Create Date: 2026-08-20

Two things the extended battery label needs and `battery_configs` could not say.

**`units_per_box`.** «Сколько помещается в одной коробке» — the owner, 19.08.2026,
asking for it in the settings of every battery. Nullable on purpose: NULL means
nobody has answered yet and the print form asks, which is a different state from
0 — a value that would divide an order into infinitely many boxes. The CHECK
allows NULL and refuses zero and negatives.

**`battery_label_lines`.** The five items on today's labels («Конфігурація»,
«Ємність», «Напруга», «Струмовіддача», «Елементи») are what the plant happens to
print, not a schema, and the owner asked to be able to add items. Nothing is
seeded here: every existing battery starts with no lines and the screen offers
the five as a starting point when a card is first opened. Seeding them would put
words on a hundred cards that nobody chose, and an empty value already means
«do not print this line».

The newline CHECK is not decoration. EZPL is a line protocol, so a \\r or \\n
inside a label or a value starts a new command to the printer — the same class
of hole the pattern on `BatteryPrintRequest` closes, written where the data is
rather than only where one route happens to pass.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a7d2e4f81c93"
down_revision: str | None = "f5c1e8a3b0d7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()

    op.execute("ALTER TABLE battery_configs ADD COLUMN IF NOT EXISTS units_per_box INTEGER")

    # Repair before constrain (invariant 10). There is nothing this migration
    # could have written itself, but a partial earlier run — or a hand-typed
    # zero from a psql session — must not stop the ALTER: a 0 means the same
    # thing as «not answered», and NULL is how this column says that.
    zeroed = bind.execute(
        sa.text("UPDATE battery_configs SET units_per_box = NULL WHERE units_per_box <= 0")
    ).rowcount

    op.create_check_constraint(
        "ck_battery_configs_units_per_box",
        "battery_configs",
        "units_per_box IS NULL OR units_per_box > 0",
    )

    op.create_table(
        "battery_label_lines",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("battery_id", sa.Integer(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("label", sa.String(), nullable=False),
        sa.Column("value", sa.String(), server_default=sa.text("''"), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["battery_id"], ["battery_configs.id"], ondelete="CASCADE"),
        sa.UniqueConstraint(
            "battery_id", "position", name="uq_battery_label_lines_battery_position"
        ),
        sa.CheckConstraint(
            "label !~ '[\\r\\n]' AND value !~ '[\\r\\n]'",
            name="ck_battery_label_lines_no_newlines",
        ),
    )
    op.create_index(op.f("ix_battery_label_lines_id"), "battery_label_lines", ["id"])
    # The label builder always reads one battery's lines in order.
    op.create_index(
        "ix_battery_label_lines_battery_position", "battery_label_lines", ["battery_id", "position"]
    )

    print(f"[МІГРАЦІЯ] battery_configs.units_per_box: нулі перетворено на «не вказано» — {zeroed}")
    print("[МІГРАЦІЯ] battery_label_lines: створено порожню таблицю, нічого не вигадано")


def downgrade() -> None:
    op.drop_table("battery_label_lines")
    op.drop_constraint("ck_battery_configs_units_per_box", "battery_configs", type_="check")
    op.execute("ALTER TABLE battery_configs DROP COLUMN IF EXISTS units_per_box")
