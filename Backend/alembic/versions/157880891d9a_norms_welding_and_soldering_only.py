"""A battery card keeps a norm for welding and soldering only («У-5b»)

Revision ID: 157880891d9a
Revises: c2e8a4f6b913
Create Date: 2026-11-13

The owner, 07.11.2026: the assembly stage has no norm -- only soldering and
welding do; his marks of 12.11.2026 approved removing the assembly and the
testing («ВТК») norms outright rather than leaving them as optional fields --
a hidden field is a trap for the next card import. Assembly and testing keep
their scans, counts and credit; only the norm goes.

**Count first, change nothing if data says otherwise.** The cards with
`norm_assemble` or `norm_test` set, and the `battery_norms` rows for
'assembly' or 'testing' (any row, a NULL norm included -- a row is somebody's
dated act), are counted before anything is dropped. Either count above zero
raises with both counts and leaves the schema exactly as it was: the removal
then waits for the owner's word on that data. There is no repair to run --
the owner said no card carries such a norm, and this is the proof.

Then: `ck_battery_configs_norm_assemble` and `ck_battery_configs_norm_test`
and their two columns are dropped, and `ck_battery_norms_task` is narrowed to
('welding', 'soldering') under its own name, so the rule lives in the schema
(invariant 9).

**The downgrade** re-adds the two columns nullable with their CHECKs and widens
the task CHECK back to the four. It restores no values: there were none to
remove -- the upgrade refuses to run over any.

No SQL here is built from anything but constants.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "157880891d9a"
down_revision: str | None = "c2e8a4f6b913"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CARDS = "battery_configs"
NORMS = "battery_norms"
TASK_CHECK = "ck_battery_norms_task"
TASKS_NOW = "task IN ('welding', 'soldering')"
TASKS_BEFORE = "task IN ('assembly', 'welding', 'soldering', 'testing')"

# (column, CHECK name, CHECK body) of the two retired norms.
RETIRED: tuple[tuple[str, str, str], ...] = (
    (
        "norm_assemble",
        "ck_battery_configs_norm_assemble",
        "norm_assemble IS NULL OR norm_assemble > 0",
    ),
    ("norm_test", "ck_battery_configs_norm_test", "norm_test IS NULL OR norm_test > 0"),
)

COUNT_CARDS = (
    f"SELECT count(*) FROM {CARDS} WHERE norm_assemble IS NOT NULL OR norm_test IS NOT NULL"
)
COUNT_ROWS = f"SELECT count(*) FROM {NORMS} WHERE task IN ('assembly', 'testing')"


class RetiredNormsInUseError(RuntimeError):
    """The data still carries an assembly or a testing norm; nothing was changed."""


def census(bind: sa.engine.Connection) -> tuple[int, int]:
    """(cards with an assembly or testing norm, `battery_norms` rows for either task)."""
    cards = bind.execute(sa.text(COUNT_CARDS)).scalar() or 0
    rows = bind.execute(sa.text(COUNT_ROWS)).scalar() or 0
    return int(cards), int(rows)


def refuse_if_in_use(bind: sa.engine.Connection) -> None:
    """Raise with both counts when either is above zero; read-only either way."""
    cards, rows = census(bind)
    if cards or rows:
        raise RetiredNormsInUseError(
            "Refusing to drop the assembly and testing norms: "
            f"{cards} battery card(s) carry norm_assemble or norm_test, and "
            f"{rows} battery_norms row(s) are for 'assembly' or 'testing'. "
            "Nothing was changed; set the owner's word on that data before dropping them."
        )


def upgrade() -> None:
    bind = op.get_bind()
    refuse_if_in_use(bind)
    for column, check, _body in RETIRED:
        op.drop_constraint(check, CARDS, type_="check")
        op.drop_column(CARDS, column)
    op.drop_constraint(TASK_CHECK, NORMS, type_="check")
    op.create_check_constraint(TASK_CHECK, NORMS, TASKS_NOW)
    print(
        "[MIGRATION] Battery norms: welding and soldering only; "
        "assembly and testing norms dropped (cards 0, dated rows 0)"
    )


def downgrade() -> None:
    op.drop_constraint(TASK_CHECK, NORMS, type_="check")
    op.create_check_constraint(TASK_CHECK, NORMS, TASKS_BEFORE)
    for column, check, body in RETIRED:
        op.add_column(CARDS, sa.Column(column, sa.Integer(), nullable=True))
        op.create_check_constraint(check, CARDS, body)
    print(
        "[MIGRATION] Battery norms: the assembly and testing columns are back, empty; "
        "no values restored"
    )
