"""«Доступи»: the shared mailbox rotated by hand behind a link, and who rotated it («И-5f»)

Revision ID: c4e7a2d9f316
Revises: e2b7c4f9a531
Create Date: 2026-10-30

Batch «И», item «И-5f» (decided 30.10.2026 on Fable, plan P-3, card «В-45» ★ a).
The automatic Workspace rotation («И-5c») needs a domain-wide key on the plant
server and a billed admin user; the owner chose the hand path instead: the
leaver's step generates a password, links to the mailbox in the admin console,
and «Пароль змінено» records when and by whom.

  * **`shared_accesses.last_rotated_by_id`** Integer NULL, FK to `workers`
    (`fk_shared_accesses_rotated_by`) -- who changed the password last. NULL on
    every row rotated before this revision: nobody recorded it then, and
    nothing is invented backwards.
  * **The data fix:** every `api_google` row becomes `manual`, counted. The
    rotation an access is closed by is the hand one now; the CHECK keeps
    allowing `api_google` (the code stays dark, nothing is deleted), and
    `ck_shared_accesses_api_google_address` is satisfied by a `manual` row
    whatever its address. Idempotent: a second run finds nothing to change.

**The downgrade** counts the authors it drops and removes the FK and the
column. The rows the fix made `manual` stay manual: going down does not know
which of them were `api_google` once (the same rule as `f7c2a9d4b815`).

Every value is spelled out rather than imported from `core.*`; no SQL here is
built from anything but constants.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c4e7a2d9f316"
down_revision: str | None = "e2b7c4f9a531"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ACCESSES = "shared_accesses"
COLUMN = "last_rotated_by_id"
FK_NAME = "fk_shared_accesses_rotated_by"

RELABEL_TO_MANUAL = f"UPDATE {ACCESSES} SET rotation = 'manual' WHERE rotation = 'api_google'"
COUNT_AUTHORS = f"SELECT count(*) FROM {ACCESSES} WHERE {COLUMN} IS NOT NULL"


def upgrade() -> None:
    conn = op.get_bind()

    op.add_column(ACCESSES, sa.Column(COLUMN, sa.Integer(), nullable=True))
    op.create_foreign_key(FK_NAME, ACCESSES, "workers", [COLUMN], ["id"])

    relabelled = conn.execute(sa.text(RELABEL_TO_MANUAL)).rowcount
    print(
        "[МІГРАЦІЯ] Доступів «через Google Workspace» переведено на зміну пароля "
        f"вручну за посиланням: {relabelled}"
    )


def downgrade() -> None:
    conn = op.get_bind()

    authors = conn.execute(sa.text(COUNT_AUTHORS)).scalar_one()
    print(f"[МІГРАЦІЯ] Буде втрачено записів, хто змінив пароль доступу: {authors}")
    op.drop_constraint(FK_NAME, ACCESSES, type_="foreignkey")
    op.drop_column(ACCESSES, COLUMN)
