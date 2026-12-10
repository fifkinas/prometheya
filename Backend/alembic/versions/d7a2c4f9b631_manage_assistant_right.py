"""The assistant's money settings get a right of their own («ПМ-1a» S3)

Revision ID: d7a2c4f9b631
Revises: c3f8a1d6e924
Create Date: 2026-12-10

`PUT /assistant/settings` -- the model, the questions per person per day, the
plant's monthly token budget, the days kept and the price -- sat on
`manage_system`, which «Керівник зміни» holds: he could raise his own daily
limit, the budget and the model. The card now asks for `manage_assistant`.

  * **`manage_assistant`** is seeded to the builtin «Директор» (`super_admin`)
    and «Програміст» (`programmer`) by code, and to nothing else: no post
    bundle, not «Керівник зміни» (`role_registry.OWNERS_ONLY_PERMISSIONS`).

Nothing is constrained, so nothing is repaired first. The insert is
`ON CONFLICT DO NOTHING` and prints how many bundles it reached as a
«[МІГРАЦІЯ]» line.

**The downgrade** takes the right off every bundle and out of every person's
granted and revoked arrays, counted -- the image below knows no such code, and
a row it cannot read is a row that stops the registry loading it.

Every value is spelled out rather than imported from `core.*`
(`f1b3c5e7a802:61-63`); no SQL here is built from anything but constants.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "d7a2c4f9b631"
down_revision: str | Sequence[str] | None = "c3f8a1d6e924"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

MANAGE_ASSISTANT = "manage_assistant"
BUILTIN_HOLDERS = ["super_admin", "programmer"]

BUILTIN_ARM = (
    "WITH added AS ("
    "INSERT INTO role_permissions (role_code, permission_code) "
    "SELECT r.code, :right FROM roles r "
    "WHERE r.code = ANY(CAST(:codes AS text[])) AND r.is_builtin "
    "ON CONFLICT DO NOTHING RETURNING role_code"
    ") SELECT count(*) FROM added"
)
TAKE_FROM_BUNDLES = (
    "WITH gone AS ("
    "DELETE FROM role_permissions WHERE permission_code = :right RETURNING role_code"
    ") SELECT count(*) FROM gone"
)
TAKE_FROM_PEOPLE = (
    "WITH stripped AS ("
    "UPDATE workers SET "
    "granted_permissions = array_remove(granted_permissions, CAST(:right AS varchar)), "
    "revoked_permissions = array_remove(revoked_permissions, CAST(:right AS varchar)) "
    "WHERE granted_permissions @> ARRAY[CAST(:right AS varchar)] "
    "OR revoked_permissions @> ARRAY[CAST(:right AS varchar)] "
    "RETURNING id"
    ") SELECT count(*) FROM stripped"
)


def _count(conn, sql: str, params: dict | None = None) -> int:
    return int(conn.execute(sa.text(sql), params or {}).scalar_one())


def upgrade() -> None:
    run_seed(op.get_bind())


def run_seed(conn) -> None:
    """The right, over a connection, so a test can rehearse it alone."""
    builtins = _count(conn, BUILTIN_ARM, {"right": MANAGE_ASSISTANT, "codes": BUILTIN_HOLDERS})
    print(f"[МІГРАЦІЯ] Вбудованих наборів, що отримали «{MANAGE_ASSISTANT}»: {builtins}")


def downgrade() -> None:
    conn = op.get_bind()
    bundles = _count(conn, TAKE_FROM_BUNDLES, {"right": MANAGE_ASSISTANT})
    people = _count(conn, TAKE_FROM_PEOPLE, {"right": MANAGE_ASSISTANT})
    print(
        f"[МІГРАЦІЯ] «{MANAGE_ASSISTANT}» знято з наборів: {bundles}; "
        f"з особистих прав людей: {people}"
    )
