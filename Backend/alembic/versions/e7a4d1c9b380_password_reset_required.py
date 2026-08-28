"""A password somebody set for themselves, and a reset that says so

Revision ID: e7a4d1c9b380
Revises: d5c2e8a94f31
Create Date: 2026-08-28

Temporary passwords are being withdrawn. The owner, 28.08.2026: a director who
changes somebody's rights should not then have to invent a six-digit code,
read it aloud across a shop floor and hope it reaches the right ear — the
person's own screen should say «вас підвищено, придумайте пароль».

That leaves two ways for a management account to have no password, and they
are indistinguishable in the columns: `password_hash` and `pin_code` are NULL
for a fresh promotion and NULL again after an emergency reset. The screen has
to say two different things —

    «Вас підвищено. Придумайте пароль.»
    «Ваш пароль скинуло керівництво. Придумайте новий.»

— and «which of these am I looking at» is not a question a NULL can answer. So
it is a column.

false for everybody, including the accounts sitting with no password right
now: an existing promotion IS a promotion, and greeting one with the
«скинуло керівництво» sentence would be the system inventing an event that
never happened.

`must_change_password` stays exactly as it is. Nothing writes it any more, but
the temporary passwords issued before today are still somebody's live
credential, and `PasswordChangeGate` is what makes them last one login.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "e7a4d1c9b380"
down_revision: str | None = "d5c2e8a94f31"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # IF NOT EXISTS and the repair below for the same reason c1f7b4e3d902 gives:
    # the production schema was built by create_all() and has drifted, so a
    # column may already be there, and may be there nullable.
    op.execute(
        "ALTER TABLE workers ADD COLUMN IF NOT EXISTS "
        "password_reset_required BOOLEAN NOT NULL DEFAULT false"
    )
    repaired = (
        op.get_bind()
        .exec_driver_sql(
            "UPDATE workers SET password_reset_required = false WHERE password_reset_required IS NULL"
        )
        .rowcount
    )
    if repaired:
        print(f"[МІГРАЦІЯ] Порожній прапорець скидання пароля виправлено: {repaired}")
    op.execute(
        "ALTER TABLE workers ALTER COLUMN password_reset_required SET DEFAULT false, "
        "ALTER COLUMN password_reset_required SET NOT NULL"
    )
    print("[МІГРАЦІЯ] Скидання пароля тепер має власний прапорець")


def downgrade() -> None:
    op.execute("ALTER TABLE workers DROP COLUMN IF EXISTS password_reset_required")
