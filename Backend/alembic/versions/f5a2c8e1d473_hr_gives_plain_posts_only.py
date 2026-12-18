"""HR gives plain posts only, the key opens the rest («Ж-13», P-239)

Revision ID: f5a2c8e1d473
Revises: c3d8f1a6b294
Create Date: 2026-12-18

The owner (18.12.2026): the HR manager appoints the shop-floor posts; a post
that hands out rights in the system is given by the shift lead, the group
leader, the director or the programmer. The rule itself lives in
`services/admin_authority.post_grant_refusal` and is computed at the moment of
each write; this migration moves the data the rule stands on.

  * **`assign_roles` leaves the HR bundles.** The builtin «HR-Менеджер»
    (`hr`) and the bundle of the post `hr_manager` -- resolved by the post's
    code, never by a bundle number, which differs from database to database --
    lose the right. She keeps post changes of plain posts through
    REGISTER_WORKERS; she loses the role route, the single-right switch and
    «Повернути права посади».
  * **Their sessions end, as a revoked right ends them in the API**
    (`docs/auth.md` «Revoking a right bumps `token_version` for every
    holder»): every holder of a bundle the right actually left gets
    `token_version + 1`, and every open device row of theirs is stamped
    revoked with the reason the API writes, «Змінено набір прав». A bundle that
    held nothing to take bumps nobody, so a second run logs nobody out.
  * **Two posts move to «Інше».** `industrial_engineer` and `product_engineer`
    (no holders on the plant, no group) get the group `office` while their
    group is still empty; a group somebody chose since is left as it is.

Nothing is constrained, so nothing is repaired first. Every step skips a row
that already says the same, and each prints its count as a «[МІГРАЦІЯ]» line.

**The downgrade** puts `assign_roles` back on the same two bundles
(`ON CONFLICT DO NOTHING`) -- the image below gives HR the role route -- and
takes the two posts back out of «Інше» while they are still there. Adding a
right back ends no session.

Every value is spelled out rather than imported from `core.*`
(`f1b3c5e7a802:61-63`); no SQL here is built from anything but constants.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "f5a2c8e1d473"
down_revision: str | Sequence[str] | None = "c3d8f1a6b294"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ASSIGN_ROLES = "assign_roles"
HR_BUNDLE = "hr"
HR_POST = "hr_manager"
OFFICE = "office"
TO_OFFICE = ("industrial_engineer", "product_engineer")
REASON = "Змінено набір прав"

# The two bundles: the builtin by its code, the post's by the post's code.
HR_BUNDLES = (
    "SELECT CAST(:hr AS varchar) AS code "
    "UNION SELECT default_role_code FROM specializations "
    "WHERE code = :post AND default_role_code IS NOT NULL"
)
TAKE_RIGHT = (
    "DELETE FROM role_permissions WHERE permission_code = :right "
    f"AND role_code IN ({HR_BUNDLES}) RETURNING role_code"
)
BUMP_HOLDERS = (
    "WITH bumped AS ("
    "UPDATE workers SET token_version = token_version + 1 "
    "WHERE system_role = ANY(:codes) RETURNING id"
    ") SELECT count(*) FROM bumped"
)
END_SESSIONS = (
    "WITH ended AS ("
    "UPDATE worker_sessions SET revoked_at = now(), revoked_reason = :reason "
    "WHERE revoked_at IS NULL AND expires_at > now() "
    "AND worker_id IN (SELECT id FROM workers WHERE system_role = ANY(:codes)) "
    "RETURNING id"
    ") SELECT count(*) FROM ended"
)
MOVE_TO_OFFICE = (
    "WITH moved AS ("
    "UPDATE specializations SET group_code = :office "
    "WHERE code = ANY(:posts) AND group_code IS NULL RETURNING id"
    ") SELECT count(*) FROM moved"
)

GIVE_RIGHT_BACK = (
    "WITH added AS ("
    "INSERT INTO role_permissions (role_code, permission_code) "
    f"SELECT b.code, :right FROM ({HR_BUNDLES}) b "
    "JOIN roles r ON r.code = b.code "
    "ON CONFLICT DO NOTHING RETURNING role_code"
    ") SELECT count(*) FROM added"
)
MOVE_BACK = (
    "WITH moved AS ("
    "UPDATE specializations SET group_code = NULL "
    "WHERE code = ANY(:posts) AND group_code = :office RETURNING id"
    ") SELECT count(*) FROM moved"
)


def _count(conn, sql: str, params: dict) -> int:
    return int(conn.execute(sa.text(sql), params).scalar_one())


def upgrade() -> None:
    run_upgrade(op.get_bind())


def downgrade() -> None:
    run_downgrade(op.get_bind())


def run_upgrade(conn) -> None:
    """The whole upgrade over a connection rather than over `op`, so that
    `tests/test_post_grant_migration.py` can rehearse it inside a savepoint."""
    taken = sorted(
        {
            row[0]
            for row in conn.execute(
                sa.text(TAKE_RIGHT), {"right": ASSIGN_ROLES, "hr": HR_BUNDLE, "post": HR_POST}
            )
        }
    )
    print(f"[МІГРАЦІЯ] Наборів кадровика, з яких знято «{ASSIGN_ROLES}»: {len(taken)}")
    bumped = _count(conn, BUMP_HOLDERS, {"codes": taken}) if taken else 0
    ended = _count(conn, END_SESSIONS, {"codes": taken, "reason": REASON}) if taken else 0
    print(
        f"[МІГРАЦІЯ] Людей із цими наборами, чиї сесії завершено: {bumped}; "
        f"закрито пристроїв: {ended}"
    )
    moved = _count(conn, MOVE_TO_OFFICE, {"office": OFFICE, "posts": list(TO_OFFICE)})
    print(f"[МІГРАЦІЯ] Посад інженерів, перенесених до групи «Інше»: {moved}")


def run_downgrade(conn) -> None:
    """The downgrade over a connection, for the same reason as `run_upgrade`."""
    given = _count(conn, GIVE_RIGHT_BACK, {"right": ASSIGN_ROLES, "hr": HR_BUNDLE, "post": HR_POST})
    moved = _count(conn, MOVE_BACK, {"office": OFFICE, "posts": list(TO_OFFICE)})
    print(
        f"[МІГРАЦІЯ] «{ASSIGN_ROLES}» повернуто наборам кадровика: {given}; "
        f"посад інженерів повернуто без групи: {moved}"
    )
