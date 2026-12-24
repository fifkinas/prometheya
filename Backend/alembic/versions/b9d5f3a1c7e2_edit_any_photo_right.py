"""A right for the photograph on anybody's card («Ж-16b»)

Revision ID: b9d5f3a1c7e2
Revises: d4f8a1c6e372
Create Date: 2026-12-24

The owner (19.12.2026): the HR officer reaches everybody, the director and the
programmer included, to change the avatar and nothing else. The new right
`edit_any_photo` («Змінювати фото будь-кого») lifts the rank ladder and the
stealth gate for the photo operations of a card and opens the photo-only rows
of «Люди»; what it does not open is `docs/auth.md`, not this file.

  * **The bundles.** The builtin «HR-Менеджер» (`hr`) and the bundle of the
    post `hr_manager` -- resolved by the post's code, never by a bundle
    number, which differs from database to database (`post_31` on the plant).
    Nobody else: whoever outranks a person changes that photograph already.
  * **The people.** Nobody is granted it personally here.
  * **No session ends.** A right is only added; `docs/auth.md` bumps
    `token_version` when a right is taken, not when one is given.

Nothing is constrained, so nothing is repaired first. A bundle that already
holds the right is skipped (`ON CONFLICT DO NOTHING`), so a second run changes
nothing, and the count is printed as a «[МІГРАЦІЯ]» line.

**The downgrade** takes the right off every bundle and out of both arrays of
every person. Taking it ends no session either: the image below has no such
right, so no route of it asks for one.

Every value is spelled out rather than imported from `core.*`
(`f1b3c5e7a802:61-63`); no SQL here is built from anything but constants.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "b9d5f3a1c7e2"
down_revision: str | Sequence[str] | None = "d4f8a1c6e372"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

EDIT_ANY_PHOTO = "edit_any_photo"
HR_BUNDLE = "hr"
HR_POST = "hr_manager"

HR_BUNDLES = (
    "SELECT CAST(:hr AS varchar) AS code "
    "UNION SELECT s.default_role_code FROM specializations s "
    "WHERE s.code = :post AND s.default_role_code IS NOT NULL "
    "AND NOT EXISTS (SELECT 1 FROM specializations o "
    "WHERE o.default_role_code = s.default_role_code AND o.code <> s.code) "
    "AND EXISTS (SELECT 1 FROM roles own "
    "WHERE own.code = s.default_role_code AND NOT own.is_builtin)"
)
GIVE_TO_BUNDLES = (
    "WITH added AS ("
    "INSERT INTO role_permissions (role_code, permission_code) "
    f"SELECT b.code, :right FROM ({HR_BUNDLES}) b "
    "JOIN roles r ON r.code = b.code "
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


def _count(conn, sql: str, params: dict) -> int:
    return int(conn.execute(sa.text(sql), params).scalar_one())


def upgrade() -> None:
    run_upgrade(op.get_bind())


def downgrade() -> None:
    run_downgrade(op.get_bind())


def run_upgrade(conn) -> None:
    """The whole upgrade over a connection rather than over `op`, so that
    `tests/test_edit_any_photo.py` can rehearse it inside a savepoint."""
    bundles = _count(
        conn, GIVE_TO_BUNDLES, {"right": EDIT_ANY_PHOTO, "hr": HR_BUNDLE, "post": HR_POST}
    )
    print(f"[МІГРАЦІЯ] Наборів кадровика, що отримали «{EDIT_ANY_PHOTO}»: {bundles}")


def run_downgrade(conn) -> None:
    """The downgrade over a connection, for the same reason as `run_upgrade`."""
    bundles = _count(conn, TAKE_FROM_BUNDLES, {"right": EDIT_ANY_PHOTO})
    people = _count(conn, TAKE_FROM_PEOPLE, {"right": EDIT_ANY_PHOTO})
    print(
        f"[МІГРАЦІЯ] «{EDIT_ANY_PHOTO}» знято з наборів: {bundles}; з особистих прав людей: {people}"
    )
