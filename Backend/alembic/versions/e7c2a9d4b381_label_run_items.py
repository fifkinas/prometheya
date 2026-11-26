"""A label run is a list of numbered labels, each with its own state («ДР-1», P-166 D1)

Revision ID: e7c2a9d4b381
Revises: c8e3f1a7d529
Create Date: 2026-11-26

24.11.2026: five runs of unit labels, seventeen labels, all acknowledged by the
table's PC and written «printed» -- and one label on the table. A run was one
row with two numbers; nothing said which label was where when it stopped, and
the order item stayed locked for the whole run. From this revision a unit run
is minted first and printed after, and every label of it is a row.

- **`label_run_items`** -- `run_id` (CASCADE from its run) and `position`
  1…200 (`ck_label_run_items_position`) as the key; `serial`, a text copy (a
  dropped label's unit is gone); `state` (`ck_label_run_items_state`:
  queued, sent, printed, failed, unconfirmed, dropped); `confirmed_by`
  (`ck_label_run_items_confirmed_by`: only on a printed label -- printer,
  ack, person, scan); `sent_at`, `done_at`, `error`. A serial once per run
  (`uq_label_run_items_run_serial`), and an index on `serial` for the reads
  that start from a label in somebody's hand.
- **`label_runs`** gains `state` (`ck_label_runs_state`: printing, stopped,
  done, closed), `stop_detail`, `confirm_mode` (`ck_label_runs_confirm_mode`:
  printer, ack), `parent_run_id` (SET NULL), `battery_id` (SET NULL),
  `order_id` (SET NULL) and `finished_at`, all NULL; two partial indexes
  read only the open rows: `ix_label_runs_printing_printer` (one run per
  printer) and `ix_label_runs_open_workplace` (the table's unfinished run).

**Nothing to repair (invariant 10).** The table is new and starts empty; every
new column arrives NULL on every row, and NULL passes both new CHECKs -- a run
written before is a run with no state, which is exactly what the code reads
it as (`unprinted` keeps meaning what it meant for those rows). A table or a
column of these names made by hand is not adopted: `CREATE TABLE` or
`ADD COLUMN` failing on one stops the deploy loudly, the right answer to a
schema nobody here wrote.

The downgrade counts what it drops -- the labels' rows and the runs that carry
a state -- and drops them: the runs keep `requested`, `printed` and
`unprinted`, which is everything the code before this revision reads.

Every value is spelled out here rather than imported: a migration has to
reproduce 26 November 2026 forever. Every SQL string is a constant (M2-20l).
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e7c2a9d4b381"
down_revision: str | None = "c8e3f1a7d529"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

RUNS = "label_runs"
ITEMS = "label_run_items"

CK_ITEM_POSITION = "ck_label_run_items_position"
CK_ITEM_STATE = "ck_label_run_items_state"
CK_ITEM_CONFIRMED = "ck_label_run_items_confirmed_by"
UQ_ITEM_SERIAL = "uq_label_run_items_run_serial"
IX_ITEM_SERIAL = "ix_label_run_items_serial"
FK_ITEM_RUN = "fk_label_run_items_run"

CK_RUN_STATE = "ck_label_runs_state"
CK_RUN_CONFIRM = "ck_label_runs_confirm_mode"
FK_RUN_PARENT = "fk_label_runs_parent"
FK_RUN_BATTERY = "fk_label_runs_battery"
FK_RUN_ORDER = "fk_label_runs_order"
IX_RUN_PRINTING = "ix_label_runs_printing_printer"
IX_RUN_OPEN = "ix_label_runs_open_workplace"

ITEM_STATES = "state IN ('queued', 'sent', 'printed', 'failed', 'unconfirmed', 'dropped')"
ITEM_CONFIRMED = (
    "confirmed_by IS NULL OR (state = 'printed' "
    "AND confirmed_by IN ('printer', 'ack', 'person', 'scan'))"
)
RUN_STATES = "state IS NULL OR state IN ('printing', 'stopped', 'done', 'closed')"
RUN_CONFIRM = "confirm_mode IS NULL OR confirm_mode IN ('printer', 'ack')"
WHERE_PRINTING = "state = 'printing'"
WHERE_OPEN = "state IN ('printing', 'stopped')"

COUNT_ITEMS = f"SELECT count(*) FROM {ITEMS}"
COUNT_STATED = f"SELECT count(*) FROM {RUNS} WHERE state IS NOT NULL"


def upgrade() -> None:
    op.create_table(
        ITEMS,
        sa.Column(
            "run_id",
            sa.Integer(),
            sa.ForeignKey(f"{RUNS}.id", name=FK_ITEM_RUN, ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("position", sa.SmallInteger(), primary_key=True),
        sa.Column("serial", sa.String(10), nullable=False),
        sa.Column("state", sa.String(12), nullable=False),
        sa.Column("confirmed_by", sa.String(8), nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("done_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.CheckConstraint("position BETWEEN 1 AND 200", name=CK_ITEM_POSITION),
        sa.CheckConstraint(ITEM_STATES, name=CK_ITEM_STATE),
        sa.CheckConstraint(ITEM_CONFIRMED, name=CK_ITEM_CONFIRMED),
        sa.UniqueConstraint("run_id", "serial", name=UQ_ITEM_SERIAL),
    )
    op.create_index(IX_ITEM_SERIAL, ITEMS, ["serial"])

    op.add_column(RUNS, sa.Column("state", sa.String(10), nullable=True))
    op.add_column(RUNS, sa.Column("stop_detail", sa.Text(), nullable=True))
    op.add_column(RUNS, sa.Column("confirm_mode", sa.String(8), nullable=True))
    op.add_column(RUNS, sa.Column("parent_run_id", sa.Integer(), nullable=True))
    op.add_column(RUNS, sa.Column("battery_id", sa.Integer(), nullable=True))
    op.add_column(RUNS, sa.Column("order_id", sa.Integer(), nullable=True))
    op.add_column(RUNS, sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True))
    op.create_foreign_key(
        FK_RUN_PARENT, RUNS, RUNS, ["parent_run_id"], ["id"], ondelete="SET NULL"
    )
    op.create_foreign_key(
        FK_RUN_BATTERY, RUNS, "battery_configs", ["battery_id"], ["id"], ondelete="SET NULL"
    )
    op.create_foreign_key(
        FK_RUN_ORDER, RUNS, "production_orders", ["order_id"], ["id"], ondelete="SET NULL"
    )
    op.create_check_constraint(CK_RUN_STATE, RUNS, RUN_STATES)
    op.create_check_constraint(CK_RUN_CONFIRM, RUNS, RUN_CONFIRM)
    op.create_index(
        IX_RUN_PRINTING, RUNS, ["printer_code"], postgresql_where=sa.text(WHERE_PRINTING)
    )
    op.create_index(IX_RUN_OPEN, RUNS, ["workplace_id"], postgresql_where=sa.text(WHERE_OPEN))
    print(f"[МІГРАЦІЯ] Таблицю {ITEMS} створено; {RUNS} отримала стан запуску")


def downgrade() -> None:
    bind = op.get_bind()
    labels = bind.execute(sa.text(COUNT_ITEMS)).scalar_one()
    stated = bind.execute(sa.text(COUNT_STATED)).scalar_one()

    op.drop_index(IX_RUN_OPEN, table_name=RUNS)
    op.drop_index(IX_RUN_PRINTING, table_name=RUNS)
    op.drop_constraint(CK_RUN_CONFIRM, RUNS, type_="check")
    op.drop_constraint(CK_RUN_STATE, RUNS, type_="check")
    op.drop_constraint(FK_RUN_ORDER, RUNS, type_="foreignkey")
    op.drop_constraint(FK_RUN_BATTERY, RUNS, type_="foreignkey")
    op.drop_constraint(FK_RUN_PARENT, RUNS, type_="foreignkey")
    for column in (
        "finished_at",
        "order_id",
        "battery_id",
        "parent_run_id",
        "confirm_mode",
        "stop_detail",
        "state",
    ):
        op.drop_column(RUNS, column)
    op.drop_index(IX_ITEM_SERIAL, table_name=ITEMS)
    op.drop_table(ITEMS)
    print(
        f"[МІГРАЦІЯ] {ITEMS} прибрано: рядків етикеток {labels}; "
        f"запусків, що втратили стан, {stated}"
    )
