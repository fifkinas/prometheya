"""ukrainian labels for task types and legacy specializations

Revision ID: e2b8f4a6c1d9
Revises: 10be568a105c
Create Date: 2026-08-13 10:45:00.000000

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e2b8f4a6c1d9"
down_revision: str | None = "10be568a105c"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # work_logs.task_type holds the TaskType string values; rename in place.
    # Idempotent — re-running matches zero rows.
    op.execute("UPDATE work_logs SET task_type = 'Паяння' WHERE task_type = 'Пайка'")
    op.execute("UPDATE work_logs SET task_type = 'Зварювання' WHERE task_type = 'Сварка'")

    # Legacy workers rows that predate the slug system may hold raw Russian
    # labels in specialization. Normalize them to slugs — the code path is
    # slug → ROLE_TRANSLATIONS → label, so slugs are the canonical storage.
    op.execute("UPDATE workers SET specialization = 'solderer' WHERE specialization = 'Пайщик'")
    op.execute(
        "UPDATE workers SET specialization = 'welder' "
        "WHERE specialization IN ('Сварщик', 'Зварщик')"
    )
    op.execute("UPDATE workers SET specialization = 'packer' WHERE specialization = 'Упаковщик'")
    op.execute(
        "UPDATE workers SET specialization = 'senior_solderer' "
        "WHERE specialization = 'Старший пайщик'"
    )
    op.execute(
        "UPDATE workers SET specialization = 'senior_welder' "
        "WHERE specialization IN ('Старший сварщик', 'Ст. сварщик')"
    )

    # The specializations dictionary (c9d5e7f3a8b2) captured any legacy value
    # it found in workers.specialization as a retired row — including the raw
    # Russian labels just normalized above. Those codes now reference nobody
    # and can never be legitimately re-created; drop them. Seeded slug codes
    # and director-created Ukrainian posts are untouched.
    op.execute(
        "DELETE FROM specializations WHERE code IN "
        "('Пайщик', 'Сварщик', 'Зварщик', 'Упаковщик', "
        "'Старший пайщик', 'Старший сварщик', 'Ст. сварщик')"
    )


def downgrade() -> None:
    op.execute("UPDATE work_logs SET task_type = 'Пайка' WHERE task_type = 'Паяння'")
    op.execute("UPDATE work_logs SET task_type = 'Сварка' WHERE task_type = 'Зварювання'")
    # The specialization normalization and the dictionary-row cleanup are
    # repairs; they do not un-repair.
