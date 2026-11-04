"""A worker's chat remembers the phone that bound it («СК-35», P-59, finding F4)

Revision ID: d1f4a8c3e672
Revises: c3d7e1a95b26
Create Date: 2026-11-04

A chat bound from a phone went on answering for the account after that phone was
replaced: the intruder's chat said «Так» for his next phone the morning after.
`workers.tg_bound_device_id` says which phone a cabinet link bound the chat from,
so the chat can go when somebody else revokes that phone
(`services/worker_devices.py`, `_drop_chat_with`).

**Nothing to repair and no backfill** (invariant 10): the column arrives empty,
and nothing on the plant says which phone an existing chat was bound from. A chat
bound before this revision, or from a password, stays NULL and is never dropped
with a phone. ON DELETE SET NULL, because a device row outliving its person's chat
is ordinary and a refused delete would be nobody's fault.

The downgrade counts what it forgets: on the way down a chat stays bound and stops
remembering its phone, and the cabinet's line about a dropped chat goes with it.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d1f4a8c3e672"
down_revision: str | None = "c3d7e1a95b26"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FOREIGN_KEY = "fk_workers_tg_bound_device_id"


def upgrade() -> None:
    op.add_column("workers", sa.Column("tg_bound_device_id", sa.Integer(), nullable=True))
    op.create_foreign_key(
        FOREIGN_KEY,
        "workers",
        "worker_devices",
        ["tg_bound_device_id"],
        ["id"],
        ondelete="SET NULL",
    )
    print("[МІГРАЦІЯ] Телефон, що прив'язав чат: колонку додано, наявні чати не чіпаємо")


def downgrade() -> None:
    forgotten = (
        op.get_bind()
        .execute(sa.text("SELECT count(*) FROM workers WHERE tg_bound_device_id IS NOT NULL"))
        .scalar_one()
    )
    op.drop_constraint(FOREIGN_KEY, "workers", type_="foreignkey")
    op.drop_column("workers", "tg_bound_device_id")
    print(f"[МІГРАЦІЯ] Телефон, що прив'язав чат: забуто записів {forgotten}")
