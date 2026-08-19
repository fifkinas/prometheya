"""Scrap gets a cause: the reasons dictionary and two columns on work_logs

Revision ID: d2f9a4c1e7b6
Revises: c4e8b2f7a091
Create Date: 2026-08-18

`work_logs.is_defect` was the whole of the plant's quality data. The Friday
message could say a welder scrapped 5%, and there was no way to ask why — not
in the report, not in the panel, not in the database. Two optional columns and
a director-editable dictionary give the number a handle.

Repair before constrain, on both halves:

* The dictionary is seeded with the five reasons the shop already names out
  loud. It is NOT derived from history — there is no history to derive it from,
  and inventing categories from nothing would put words in the foremen's mouths
  that they would then have to work around.
* `ck_work_logs_defect_fields` says good output may not carry a scrap reason.
  Both columns are new and therefore NULL on every existing row, so the whole
  history satisfies it as written and there is nothing to repair. That is a
  claim this migration has to be able to prove rather than assert, which is
  what the case in scripts/check_migration_repairs.py is for: it puts a real
  pre-existing row through the upgrade and reads it back.

Deliberately no backfill of `defect_stage` from `task_type`. They look alike —
both hold «Паяння» — but they answer different questions: task_type is where
the work was done, defect_stage is where the fault was FOUND. Copying one into
the other would fabricate the answer «знайдено там само, де й зроблено» for
every defect the plant has ever recorded, and it would be indistinguishable
from a foreman actually saying so.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d2f9a4c1e7b6"
down_revision: str | None = "c4e8b2f7a091"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Frozen at the moment of writing, like the specializations seed: the
# application's list moves on with the director's edits, migrations do not.
SEED_REASONS = (
    "Погана пайка",
    "Брак елемента",
    "Пошкоджений корпус",
    "Не тримає напругу",
    "Інше",
)


def upgrade() -> None:
    conn = op.get_bind()

    op.create_table(
        "defect_reasons",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("code", sa.String(length=64), nullable=False),
        sa.Column("is_retired", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("display_order", sa.Integer(), server_default="9999", nullable=False),
        sa.UniqueConstraint("code", name="uq_defect_reasons_code"),
    )
    op.create_index("ix_defect_reasons_id", "defect_reasons", ["id"])

    for position, code in enumerate(SEED_REASONS, start=1):
        conn.execute(
            sa.text(
                "INSERT INTO defect_reasons (code, is_retired, display_order) "
                "VALUES (:code, false, :position) ON CONFLICT (code) DO NOTHING"
            ),
            {"code": code, "position": position},
        )

    op.add_column("work_logs", sa.Column("defect_reason", sa.String(length=64), nullable=True))
    op.add_column("work_logs", sa.Column("defect_stage", sa.String(length=32), nullable=True))

    # The repair step, kept even though it can only match zero rows today: the
    # columns are seconds old. It is here because the constraint below is what
    # the factory's start-up depends on, and a CHECK added on the assumption
    # that nothing violates it is exactly the migration that fails at 6am on
    # data the author could not see.
    cleared = conn.execute(
        sa.text("""
        UPDATE work_logs SET defect_reason = NULL, defect_stage = NULL
        WHERE is_defect IS NOT TRUE
          AND (defect_reason IS NOT NULL OR defect_stage IS NOT NULL)
    """)
    ).rowcount
    print(f"[MIGRATION] work_logs: scrap details cleared from good output rows -- {cleared}")

    op.create_check_constraint(
        "ck_work_logs_defect_fields",
        "work_logs",
        "is_defect = true OR (defect_reason IS NULL AND defect_stage IS NULL)",
    )


def downgrade() -> None:
    op.drop_constraint("ck_work_logs_defect_fields", "work_logs", type_="check")
    op.drop_column("work_logs", "defect_stage")
    op.drop_column("work_logs", "defect_reason")
    op.drop_index("ix_defect_reasons_id", table_name="defect_reasons")
    op.drop_table("defect_reasons")
