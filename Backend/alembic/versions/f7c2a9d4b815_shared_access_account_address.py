"""«Доступи»: the Google account a Workspace access rotates, and the leaver's suspension step

Revision ID: f7c2a9d4b815
Revises: e3b7c9d2a614
Create Date: 2026-10-24

Batch «И», item «И-5c» (confirmed 24.10.2026 on Fable, addition 1). The
rotation `api_google` («И-5b») said «the Workspace API can close this one», but
the row named no Google account, and `users.update` needs a `userKey`. So:

  * **`shared_accesses.account_address`** String(254) NULL -- the address of
    the Google account the automatic rotation acts on. Never a secret: it is
    the mailbox's name, the same one printed on every letter it sends.
  * **Repair first** (invariant 10): every `api_google` row without an address
    becomes `manual`, and the count is printed. The rows were written by
    the «И-5b» card before the field existed; a manual row is exactly what they
    were in practice -- nobody could rotate them automatically yet.
  * **Then the two CHECKs:** `ck_shared_accesses_api_google_address` (an
    automatic rotation names its account) and
    `ck_shared_accesses_address_format` (an address looks like name@domain).
    Their sentences are in `CONSTRAINT_MESSAGES`.
  * **`ck_offboarding_steps_kind`** gains `google`: the leaver's own Workspace
    account suspended and signed out («Призупинити акаунт Google: …»). The
    CHECK only widens, so every existing step passes it.

**The downgrade** counts the addresses it drops, folds every `google` step
into `drive` (the other Google step, so the line keeps its title and its
proof, only its code becomes the nearest older one), narrows the CHECK and
drops the two constraints and the column. The `manual` rows the repair wrote
stay manual: going down does not know which of them were `api_google` once.

Every value is spelled out rather than imported from `core.*`
(`f1b3c5e7a802:61-63`); no SQL here is built from anything but constants.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "f7c2a9d4b815"
down_revision: str | None = "e3b7c9d2a614"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ACCESSES = "shared_accesses"
STEPS = "offboarding_steps"
COLUMN = "account_address"

ADDRESS_REQUIRED_NAME = "ck_shared_accesses_api_google_address"
ADDRESS_REQUIRED_CHECK = "rotation <> 'api_google' OR account_address IS NOT NULL"
ADDRESS_FORMAT_NAME = "ck_shared_accesses_address_format"
ADDRESS_FORMAT_CHECK = r"account_address IS NULL OR account_address ~ '^[^@\s]+@[^@\s]+$'"

STEP_KIND_NAME = "ck_offboarding_steps_kind"
STEP_KINDS_BEFORE = "kind IN ('sessions', 'badge', 'seat', 'hik', 'access', 'vault', 'drive')"
STEP_KINDS_AFTER = (
    "kind IN ('sessions', 'badge', 'seat', 'hik', 'access', 'vault', 'drive', 'google')"
)

REPAIR_NO_ADDRESS = (
    f"UPDATE {ACCESSES} SET rotation = 'manual' "
    "WHERE rotation = 'api_google' AND account_address IS NULL"
)
COUNT_ADDRESSES = f"SELECT count(*) FROM {ACCESSES} WHERE account_address IS NOT NULL"
COUNT_GOOGLE_STEPS = f"SELECT count(*) FROM {STEPS} WHERE kind = 'google'"
FOLD_GOOGLE_STEPS = f"UPDATE {STEPS} SET kind = 'drive' WHERE kind = 'google'"


def upgrade() -> None:
    conn = op.get_bind()

    op.add_column(ACCESSES, sa.Column(COLUMN, sa.String(254), nullable=True))

    repaired = conn.execute(sa.text(REPAIR_NO_ADDRESS)).rowcount
    print(
        "[МІГРАЦІЯ] Доступів «через Google» без адреси акаунта переведено на ручну "
        f"зміну пароля: {repaired}"
    )

    op.create_check_constraint(ADDRESS_REQUIRED_NAME, ACCESSES, ADDRESS_REQUIRED_CHECK)
    op.create_check_constraint(ADDRESS_FORMAT_NAME, ACCESSES, ADDRESS_FORMAT_CHECK)

    op.drop_constraint(STEP_KIND_NAME, STEPS, type_="check")
    op.create_check_constraint(STEP_KIND_NAME, STEPS, STEP_KINDS_AFTER)


def downgrade() -> None:
    conn = op.get_bind()

    addresses = conn.execute(sa.text(COUNT_ADDRESSES)).scalar_one()
    print(f"[МІГРАЦІЯ] Буде втрачено адрес акаунтів Google: {addresses}")

    steps = conn.execute(sa.text(COUNT_GOOGLE_STEPS)).scalar_one()
    conn.execute(sa.text(FOLD_GOOGLE_STEPS))
    print(f"[МІГРАЦІЯ] Кроків «google» переведено в «drive»: {steps}")
    op.drop_constraint(STEP_KIND_NAME, STEPS, type_="check")
    op.create_check_constraint(STEP_KIND_NAME, STEPS, STEP_KINDS_BEFORE)

    op.drop_constraint(ADDRESS_FORMAT_NAME, ACCESSES, type_="check")
    op.drop_constraint(ADDRESS_REQUIRED_NAME, ACCESSES, type_="check")
    op.drop_column(ACCESSES, COLUMN)
