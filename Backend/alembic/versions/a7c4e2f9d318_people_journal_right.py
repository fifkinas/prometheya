"""The journal of acts with people gets its own right («Ж-14», P-239)

Revision ID: a7c4e2f9d318
Revises: f5a2c8e1d473
Create Date: 2026-12-18

The owner (18.12.2026): the HR manager reads who added a person, who changed a
card and who moved somebody to another post, and nothing of the rest of the
journal. The new right `view_people_logs` («Читає журнал дій з людьми») opens
those lines on «Люди › Журнал» and in a card's «Журнал» tab; which kinds it
opens is `services/worker_journal.journal_reach`, not this file.

  * **The bundles.** The builtin «HR-Менеджер» (`hr`), the bundle of the post
    `hr_manager` -- resolved by the post's code, never by a bundle number,
    which differs from database to database -- and every bundle already
    holding `view_action_logs`, so nobody who read the journal before reads
    less of it on the new screen.
  * **The people.** A person with `view_action_logs` granted personally gets
    `view_people_logs` granted beside it unless their bundle already holds
    either; a person with `view_action_logs` revoked gets `view_people_logs`
    revoked beside it when their bundle now holds the new right, so a
    director's word «this one does not read the journal» survives the seed
    (the precedent: e4b8c2f6a917, «БХ-2a»).
  * **No session ends.** A right is only added here; `docs/auth.md` bumps
    `token_version` when a right is taken, not when one is given.
  * **The index.** `ix_worker_journal_created` on `worker_journal (created_at)`
    for the list across people by period; the per-person index
    `ix_worker_journal_worker_created` cannot serve a read without
    `worker_id`.

Nothing is constrained, so nothing is repaired first. Every step skips a row
that already says the same (`ON CONFLICT DO NOTHING`, the array tests,
`IF NOT EXISTS`), so a second run changes nothing, and each prints its count
as a «[МІГРАЦІЯ]» line.

**The downgrade** takes the right off every bundle and out of both arrays of
every person and drops the index. Taking it ends no session either: the image
below has no such right, so no route of it asks for one.

Every value is spelled out rather than imported from `core.*`
(`f1b3c5e7a802:61-63`); no SQL here is built from anything but constants.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "a7c4e2f9d318"
down_revision: str | Sequence[str] | None = "f5a2c8e1d473"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

VIEW_PEOPLE_LOGS = "view_people_logs"
VIEW_ACTION_LOGS = "view_action_logs"
HR_BUNDLE = "hr"
HR_POST = "hr_manager"
INDEX = "ix_worker_journal_created"

# The bundles that receive the right: the builtin HR bundle by its code, the
# post's bundle by the post's code, and every bundle holding the whole journal.
READERS = (
    "SELECT CAST(:hr AS varchar) AS code "
    "UNION SELECT default_role_code FROM specializations "
    "WHERE code = :post AND default_role_code IS NOT NULL "
    "UNION SELECT role_code FROM role_permissions WHERE permission_code = :reads"
)
BUNDLE_ARM = (
    "WITH added AS ("
    "INSERT INTO role_permissions (role_code, permission_code) "
    f"SELECT b.code, :right FROM ({READERS}) b "
    "JOIN roles r ON r.code = b.code "
    "ON CONFLICT DO NOTHING RETURNING role_code"
    ") SELECT count(*) FROM added"
)
GRANT_ARM = (
    "WITH stamped AS ("
    "UPDATE workers SET granted_permissions = "
    "array_append(granted_permissions, CAST(:right AS varchar)) "
    "WHERE granted_permissions @> ARRAY[CAST(:reads AS varchar)] "
    "AND NOT (granted_permissions @> ARRAY[CAST(:right AS varchar)]) "
    "AND NOT (revoked_permissions @> ARRAY[CAST(:right AS varchar)]) "
    "AND NOT EXISTS (SELECT 1 FROM role_permissions rp "
    "WHERE rp.role_code = workers.system_role AND rp.permission_code IN (:reads, :right)) "
    "RETURNING id"
    ") SELECT count(*) FROM stamped"
)
REVOKE_ARM = (
    "WITH stamped AS ("
    "UPDATE workers SET revoked_permissions = "
    "array_append(revoked_permissions, CAST(:right AS varchar)) "
    "WHERE revoked_permissions @> ARRAY[CAST(:reads AS varchar)] "
    "AND NOT (granted_permissions @> ARRAY[CAST(:right AS varchar)]) "
    "AND NOT (revoked_permissions @> ARRAY[CAST(:right AS varchar)]) "
    "AND EXISTS (SELECT 1 FROM role_permissions rp "
    "WHERE rp.role_code = workers.system_role AND rp.permission_code = :right) "
    "RETURNING id"
    ") SELECT count(*) FROM stamped"
)
MAKE_INDEX = f"CREATE INDEX IF NOT EXISTS {INDEX} ON worker_journal (created_at)"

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
DROP_INDEX = f"DROP INDEX IF EXISTS {INDEX}"


def _count(conn, sql: str, params: dict) -> int:
    return int(conn.execute(sa.text(sql), params).scalar_one())


def upgrade() -> None:
    run_upgrade(op.get_bind())


def downgrade() -> None:
    run_downgrade(op.get_bind())


def run_upgrade(conn) -> None:
    """The whole upgrade over a connection rather than over `op`, so that
    `tests/test_people_journal.py` can rehearse it inside a savepoint.

    The bundles first: the revoke arm reads what they hold afterwards."""
    bundles = _count(
        conn,
        BUNDLE_ARM,
        {"right": VIEW_PEOPLE_LOGS, "hr": HR_BUNDLE, "post": HR_POST, "reads": VIEW_ACTION_LOGS},
    )
    print(
        f"[МІГРАЦІЯ] Наборів (кадровик і всі з «{VIEW_ACTION_LOGS}»), що отримали "
        f"«{VIEW_PEOPLE_LOGS}»: {bundles}"
    )
    person = {"right": VIEW_PEOPLE_LOGS, "reads": VIEW_ACTION_LOGS}
    granted = _count(conn, GRANT_ARM, person)
    print(
        f"[МІГРАЦІЯ] Людей з особистим «{VIEW_ACTION_LOGS}», що отримали "
        f"«{VIEW_PEOPLE_LOGS}»: {granted}"
    )
    revoked = _count(conn, REVOKE_ARM, person)
    print(
        f"[МІГРАЦІЯ] Людей зі знятим «{VIEW_ACTION_LOGS}», яким знято й "
        f"«{VIEW_PEOPLE_LOGS}»: {revoked}"
    )
    conn.execute(sa.text(MAKE_INDEX))
    print(f"[МІГРАЦІЯ] Індекс {INDEX} на worker_journal (created_at) є")


def run_downgrade(conn) -> None:
    """The downgrade over a connection, for the same reason as `run_upgrade`."""
    bundles = _count(conn, TAKE_FROM_BUNDLES, {"right": VIEW_PEOPLE_LOGS})
    people = _count(conn, TAKE_FROM_PEOPLE, {"right": VIEW_PEOPLE_LOGS})
    conn.execute(sa.text(DROP_INDEX))
    print(
        f"[МІГРАЦІЯ] «{VIEW_PEOPLE_LOGS}» знято з наборів: {bundles}; "
        f"з особистих прав людей: {people}; індекс {INDEX} прибрано"
    )
