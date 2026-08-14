"""The specializations dictionary (owner decision D-5)

Revision ID: c9d5e7f3a8b2
Revises: b7e3f9a2c4d1
Create Date: 2026-08-11

The assignable-posts list lived in code (admin_service.ASSIGNABLE_SPECIALIZATIONS),
so adding a post for the plant meant a deploy. The dictionary moves to a table
the director manages; this migration seeds it.

Repair before constrain: workers.specialization is historic free text, and the
factory data may hold values the code list never knew. Those are captured as
RETIRED entries — they were not assignable yesterday, and a migration must not
quietly make them assignable today — so the workers holding them keep a post
the director can at least see and choose to restore. Management role codes are
excluded outright: specialization == 'shift_supervisor' is treated as a
management role elsewhere, and a dictionary row would turn the assignment
dropdown into a privilege ladder.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c9d5e7f3a8b2"
down_revision: str | None = "b7e3f9a2c4d1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Frozen copy of the code-level list this table replaces. The seed must not
# import from the application: the application moves on, migrations do not.
SEED_CODES = (
    "solderer",
    "welder",
    "assembler",
    "packer",
    "preparator",
    "feeder",
    "handyman",
    "trainee",
    "student",
    "senior_solderer",
    "senior_welder",
    "group_leader",
    "industrial_engineer",
    "product_engineer",
)

MANAGEMENT_CODES = ("sub_admin", "shift_supervisor", "director", "super_admin", "hr")


def upgrade() -> None:
    conn = op.get_bind()

    op.create_table(
        "specializations",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("code", sa.String(), nullable=False),
        sa.Column("is_retired", sa.Boolean(), server_default="false", nullable=False),
        sa.UniqueConstraint("code", name="uq_specializations_code"),
    )
    op.create_index("ix_specializations_id", "specializations", ["id"])

    for code in SEED_CODES:
        conn.execute(
            sa.text(
                "INSERT INTO specializations (code, is_retired) VALUES (:code, false) "
                "ON CONFLICT (code) DO NOTHING"
            ),
            {"code": code},
        )

    legacy = conn.execute(
        sa.text("""
        INSERT INTO specializations (code, is_retired)
        SELECT DISTINCT specialization, true FROM workers
        WHERE specialization IS NOT NULL
          AND specialization <> ''
          AND specialization NOT IN :management
        ON CONFLICT (code) DO NOTHING
    """).bindparams(sa.bindparam("management", expanding=True)),
        {"management": list(MANAGEMENT_CODES)},
    ).rowcount
    print(f"[MIGRATION] specializations: legacy free-text posts captured as retired -- {legacy}")


def downgrade() -> None:
    op.drop_index("ix_specializations_id", table_name="specializations")
    op.drop_table("specializations")
