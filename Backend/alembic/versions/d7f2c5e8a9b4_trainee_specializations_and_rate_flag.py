"""trainee specializations and the is_high_rate flag

Revision ID: d7f2c5e8a9b4
Revises: c6e9a2d4f8b3
Create Date: 2026-08-13

The high solder/weld pay rate was decided by a substring match on the
TRANSLATED specialization label (HIGH_RATE_MARKERS in director_service), so
any post whose name merely contained «паяльщик»/«зварник» was paid high —
including the new trainee posts, which must not be. The flag moves into the
specializations dictionary where the director can see and change it.

Repair before constrain: the column is added nullable, backfilled to the
exact set the old substring rule intended (seeded solder/weld codes plus
director-created Ukrainian posts containing the markers, minus «стажер»),
then locked NOT NULL. The two trainee posts are seeded low-rate via
ON CONFLICT DO NOTHING — a director who already created them keeps their row.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d7f2c5e8a9b4"
down_revision: str | None = "c6e9a2d4f8b3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Frozen: the seeded English codes that have always been paid the high rate.
# ROLE_TRANSLATIONS maps them to «Паяльщик»/«Зварник»/«Старший …», which is
# what the old substring match used to catch.
HIGH_RATE_SEED_CODES = ("solderer", "welder", "senior_solderer", "senior_welder")

# Owner-approved spelling — seeded exactly as the director would type them.
TRAINEE_POSTS = ("Стажер паяльщик", "Стажер зварник")


def upgrade() -> None:
    conn = op.get_bind()

    op.execute("ALTER TABLE specializations ADD COLUMN IF NOT EXISTS is_high_rate BOOLEAN")
    op.execute("UPDATE specializations SET is_high_rate = false WHERE is_high_rate IS NULL")

    # Reproduce the intent of the old HIGH_RATE_MARKERS substring rule, minus
    # its trainee bug: director-created Ukrainian posts match on the raw code.
    backfilled = conn.execute(
        sa.text("""
        UPDATE specializations SET is_high_rate = true
        WHERE code IN :seed_codes
           OR (
                (lower(code) LIKE '%паяльщик%' OR lower(code) LIKE '%зварник%')
                AND lower(code) NOT LIKE '%стажер%'
           )
    """).bindparams(sa.bindparam("seed_codes", expanding=True)),
        {"seed_codes": list(HIGH_RATE_SEED_CODES)},
    ).rowcount
    print(f"[MIGRATION] specializations: backfilled high-rate posts -- {backfilled}")

    op.alter_column(
        "specializations",
        "is_high_rate",
        existing_type=sa.BOOLEAN(),
        server_default=sa.text("false"),
        nullable=False,
    )

    for code in TRAINEE_POSTS:
        conn.execute(
            sa.text(
                "INSERT INTO specializations (code, is_retired, is_high_rate) "
                "VALUES (:code, false, false) "
                "ON CONFLICT ON CONSTRAINT uq_specializations_code DO NOTHING"
            ),
            {"code": code},
        )


def downgrade() -> None:
    # The seeded trainee rows stay: they are ordinary dictionary entries a
    # director may already have assigned to people.
    op.drop_column("specializations", "is_high_rate")
