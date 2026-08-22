"""The post «Програміст» — first in every list

Revision ID: b4e9a1f2c703
Revises: f7d3a2c8e061
Create Date: 2026-08-22

The owner, 22.08.2026: «нужно добавить новую специалезацию программист».
And after it the rest: «после него все осталльний керивнцтво и тд».

An ordinary dictionary row, not a management role: it is assignable like any
other post, `_assert_assignable_specialization` needs an active row to allow
it, and it grants «Працівник» like every other seeded post. What is NOT
ordinary is its position — services/spec_order.py pins the rank, so dragging
the row in «Довідник посад» changes where the director sees it in the
dictionary and nothing else.

display_order 0 rather than the usual max+1 so the two agree on sight: the
dictionary listing orders by display_order, and a row that reads first
everywhere else should not sit last there. The next reorder rewrites 1..N and
the pin keeps holding regardless.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b4e9a1f2c703"
down_revision: str | None = "f7d3a2c8e061"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CODE = "programmer"


def upgrade() -> None:
    bind = op.get_bind()

    # ON CONFLICT DO NOTHING against uq_specializations_code: a plant that
    # already typed the post in by hand keeps its row, its holders and its
    # rights bundle. The rank comes from the code either way.
    added = bind.execute(
        sa.text(
            "INSERT INTO specializations (code, is_retired, display_order, "
            "is_high_rate, default_role_code) "
            "VALUES (:code, false, 0, false, 'worker') "
            "ON CONFLICT (code) DO NOTHING"
        ).bindparams(code=CODE)
    ).rowcount

    # Repair, then rely on it: a hand-typed row could be retired, and a retired
    # post cannot be assigned to anybody. The instruction is that the post
    # exists and is usable, so the migration makes that true rather than
    # leaving a row that looks right and refuses every assignment.
    restored = bind.execute(
        sa.text(
            "UPDATE specializations SET is_retired = false "
            "WHERE code = :code AND is_retired IS NOT false"
        ).bindparams(code=CODE)
    ).rowcount

    print(f"[МІГРАЦІЯ] Посаду «{CODE}» додано: {added}, повернуто в ужиток: {restored}")


def downgrade() -> None:
    # Only if nobody wears it. Deleting a post out from under a worker would
    # leave workers.specialization pointing at a row that is gone, and the
    # dossier would then show a post the dictionary cannot explain.
    op.execute(
        sa.text(
            "DELETE FROM specializations WHERE code = :code "
            "AND NOT EXISTS (SELECT 1 FROM workers w WHERE w.specialization = :code)"
        ).bindparams(code=CODE)
    )
