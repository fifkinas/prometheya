"""A battery's norms become dated rows; a day is priced by the norm in force that day («КЯ-18»)

Revision ID: b4e8c2a6f193
Revises: d8b3f6a1e472
Create Date: 2026-10-31

The owner on card «В-47» (31.10.2026) asked for a norm change to be recorded
independently of the days already worked. The four norms were
integer columns of `battery_configs` with no history, so a norm typed today
re-priced every unpaid day of the norm balance and every past day's percent.

  * **`battery_norms`** -- one row per card, task and date: the card
    (`fk_battery_norms_battery`, RESTRICT), the task
    (`ck_battery_norms_task`, the four of `norms_service.TASKS`), the norm
    (`ck_battery_norms_norm`, NULL -- «не задана» -- or above zero;
    `ck_battery_norms_soldering`, never NULL for soldering, whose column is
    NOT NULL), `valid_from` (`ck_battery_norms_valid_from`, not after the Kyiv
    date of the row's own `set_at` -- `ck_norm_balance_resets_from`'s shape),
    who set it (`fk_battery_norms_set_by`, SET NULL, `set_by_name` frozen) and
    a note. `uq_battery_norms_from (battery_id, task, valid_from)` is the
    natural key and the index every read uses.

**Repair, then constrain** (invariant 10): the seed. One row per card per task
whose column is set, `valid_from` = 2020-01-01 (`battery_norms.HISTORY_FLOOR`,
the floor of the record), «картка батареї» / «перенесено з картки». Every day
reads the seed until a dated change: exactly the behaviour before this file, no
history invented. A correction dated before this migration's day then lasts
until the next dated change, as a salary rate does («Щ»'s rule).
A soldering norm of zero or below has no row the CHECK accepts; such a card is
counted and left to its column, which reads it as «не задана» as it always did.
The columns keep their values: they are today's cache from now on.

**«КЯ-18b», amended in place on 31.10.2026 while unshipped** (the «Р-23» /
«Ж-6» precedent; it was rehearsed on a plant dump, never applied there): the
seed was first dated this migration's Kyiv day, which forced the day rule to
«the row set last» so that a correction dated before it was not cut by the
seed; the seed now starts at the floor and the rule is «Щ»'s again.

**The downgrade** counts the rows it forgets, then drops the table; the columns
hold today's values, so every screen reads as before «КЯ-18».

Every value is spelled out rather than imported from `core.*` or `services.*`;
no SQL here is built from anything but constants.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b4e8c2a6f193"
down_revision: str | None = "d8b3f6a1e472"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "battery_norms"
SEED_NAME = "картка батареї"
SEED_NOTE = "перенесено з картки"

# One SELECT per task: the card's column, when it is set and usable.
SEED_ROWS = f"""
INSERT INTO {TABLE} (battery_id, task, norm, valid_from, set_at, set_by_name, note)
SELECT id, 'soldering', norm, DATE '2020-01-01', now(), :name, :note
  FROM battery_configs WHERE norm IS NOT NULL AND norm > 0
UNION ALL
SELECT id, 'welding', norm_weld, DATE '2020-01-01', now(), :name, :note
  FROM battery_configs WHERE norm_weld IS NOT NULL
UNION ALL
SELECT id, 'assembly', norm_assemble, DATE '2020-01-01', now(), :name, :note
  FROM battery_configs WHERE norm_assemble IS NOT NULL
UNION ALL
SELECT id, 'testing', norm_test, DATE '2020-01-01', now(), :name, :note
  FROM battery_configs WHERE norm_test IS NOT NULL
"""
UNUSABLE_SOLDERING = "SELECT count(*) FROM battery_configs WHERE norm IS NULL OR norm <= 0"
COUNT_CARDS = "SELECT count(*) FROM battery_configs"
COUNT_ROWS = f"SELECT count(*) FROM {TABLE}"


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "battery_id",
            sa.Integer(),
            sa.ForeignKey(
                "battery_configs.id", name="fk_battery_norms_battery", ondelete="RESTRICT"
            ),
            nullable=False,
        ),
        sa.Column("task", sa.String(16), nullable=False),
        sa.Column("norm", sa.Integer(), nullable=True),
        sa.Column("valid_from", sa.Date(), nullable=False),
        sa.Column(
            "set_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "set_by_id",
            sa.Integer(),
            sa.ForeignKey("workers.id", name="fk_battery_norms_set_by", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("set_by_name", sa.String(120), nullable=False),
        sa.Column("note", sa.String(200), nullable=True),
        sa.CheckConstraint(
            "task IN ('assembly', 'welding', 'soldering', 'testing')",
            name="ck_battery_norms_task",
        ),
        sa.CheckConstraint("norm IS NULL OR norm > 0", name="ck_battery_norms_norm"),
        sa.CheckConstraint(
            "task <> 'soldering' OR norm IS NOT NULL", name="ck_battery_norms_soldering"
        ),
        sa.CheckConstraint(
            "valid_from <= (timezone('Europe/Kyiv', set_at))::date",
            name="ck_battery_norms_valid_from",
        ),
        sa.UniqueConstraint("battery_id", "task", "valid_from", name="uq_battery_norms_from"),
    )

    conn = op.get_bind()
    cards = int(conn.execute(sa.text(COUNT_CARDS)).scalar_one())
    unusable = int(conn.execute(sa.text(UNUSABLE_SOLDERING)).scalar_one())
    conn.execute(sa.text(SEED_ROWS), {"name": SEED_NAME, "note": SEED_NOTE})
    rows = int(conn.execute(sa.text(COUNT_ROWS)).scalar_one())
    print(
        f"[МІГРАЦІЯ] Норми батарей перенесено в історію: карток {cards}, рядків норм {rows}; "
        f"карток із нормою паяння 0 або менше, лишених на картці: {unusable}"
    )


def downgrade() -> None:
    conn = op.get_bind()
    rows = int(conn.execute(sa.text(COUNT_ROWS)).scalar_one())
    print(
        f"[МІГРАЦІЯ] Буде втрачено рядків історії норм батарей: {rows} "
        "(картки лишаються з сьогоднішніми нормами)"
    )
    op.drop_table(TABLE)
