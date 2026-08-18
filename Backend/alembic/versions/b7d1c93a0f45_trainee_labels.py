"""trainee labels: a print that belongs to nobody, and the right to make one

Revision ID: b7d1c93a0f45
Revises: f2a6c9b4d817
Create Date: 2026-08-18 21:10:00.000000

A trainee turns up for a trial day and needs labels on what they build. They
have no worker card — a trial day is not a hire — so the print belongs to no
worker: `print_logs.worker_id` stays NULL, `printed_by_id` names the senior who
pressed the button, and `trainee_code` says which trainee the series was for.
Without that last column the row reads as «Видалений/Невідомий» in the
director's journal, which is the wrong answer to a question nobody asked.

Two steps, in this order (invariant 10):

1.  add the column, then constrain it. `ck_print_logs_trainee` is written with
    IS DISTINCT FROM so the years of existing rows — role «solderer» or NULL,
    no trainee code — satisfy it as they stand. There is nothing to repair, and
    `scripts/check_migration_repairs.py` proves exactly that by seeding a
    legacy print row before the upgrade and finding it untouched afterwards.
2.  grant `print_trainee_labels` to the five builtin bundles whose holders meet
    trainees: the two seniors' bundle, the foreman, the shift supervisor, and
    the two top bundles. ON CONFLICT DO NOTHING, and only into bundles that
    exist — a bundle the director invented is theirs to grant, not ours.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b7d1c93a0f45"
down_revision: str | None = "f2a6c9b4d817"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Spelled out rather than imported from core.permissions: a migration has to
# reproduce the state of 18 August 2026 forever, and an import reproduces
# whatever the application says next year.
TRAINEE_PERMISSION = "print_trainee_labels"

# Not `hr` and not `worker`. HR never stands at a printer, and a worker prints
# their own labels by scanning the QR — a trainee series is somebody else's
# number, typed by hand, which is why it is a right of its own.
BUNDLES_WITH_TRAINEE_LABELS = [
    "director",
    "super_admin",
    "shift_supervisor",
    "sub_admin",
    "senior",
]


def upgrade() -> None:
    bind = op.get_bind()

    # --- 1. The column, then the rule ----------------------------------------
    op.execute("ALTER TABLE print_logs ADD COLUMN IF NOT EXISTS trainee_code VARCHAR(8)")

    # Nothing to repair: no row can hold role = 'trainee' yet, and every legacy
    # row has trainee_code NULL. Counted anyway — a number in the deploy log is
    # what tells a repair that did nothing from a repair that never ran.
    stray = bind.execute(
        sa.text(
            "UPDATE print_logs SET trainee_code = NULL "
            "WHERE role IS DISTINCT FROM 'trainee' AND trainee_code IS NOT NULL"
        )
    ).rowcount
    if stray:
        print(f"[МІГРАЦІЯ] Рядків друку з зайвим номером стажера очищено: {stray}")

    # DROP-then-ADD: Postgres has no ADD CONSTRAINT IF NOT EXISTS.
    op.execute("ALTER TABLE print_logs DROP CONSTRAINT IF EXISTS ck_print_logs_trainee")
    op.execute(
        "ALTER TABLE print_logs ADD CONSTRAINT ck_print_logs_trainee CHECK ("
        "(role = 'trainee' AND trainee_code IS NOT NULL) "
        "OR (role IS DISTINCT FROM 'trainee' AND trainee_code IS NULL))"
    )

    # --- 2. The right, into the bundles that shipped with the code -----------
    for code in BUNDLES_WITH_TRAINEE_LABELS:
        op.execute(
            sa.text(
                "INSERT INTO role_permissions (role_code, permission_code) "
                "SELECT :code, :permission WHERE EXISTS "
                "(SELECT 1 FROM roles WHERE code = :code) "
                "ON CONFLICT DO NOTHING"
            ).bindparams(code=code, permission=TRAINEE_PERMISSION)
        )


def downgrade() -> None:
    op.execute(
        sa.text("DELETE FROM role_permissions WHERE permission_code = :permission").bindparams(
            permission=TRAINEE_PERMISSION
        )
    )
    op.execute("ALTER TABLE print_logs DROP CONSTRAINT IF EXISTS ck_print_logs_trainee")
    # The rows themselves go too: without the column they would be prints for an
    # unnamed nobody, which is worse than not having them.
    op.execute("DELETE FROM print_logs WHERE role = 'trainee'")
    op.execute("ALTER TABLE print_logs DROP COLUMN IF EXISTS trainee_code")
