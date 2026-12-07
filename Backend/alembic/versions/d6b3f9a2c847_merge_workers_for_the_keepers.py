"""The merge of duplicate cards leaves «Лише програміст» («ДЛ-2», P-184 «В-126» M1)

Revision ID: d6b3f9a2c847
Revises: f2b7d9c4a518
Create Date: 2026-12-07

The owner (06.12.2026): the merge was built to make HR's and the keepers' work
easier, and only the programmer held it. HR, the group leader, the shift
supervisor, the director and above are to hold it; the seniors are not.

  * **`merge_workers`** is seeded to the builtin «Директор» (`super_admin`),
    «Керівник зміни» (`shift_lead`) and «HR-Менеджер» (`hr`) by code, and to
    the bundles of the posts «Директор» (`director`), «Керівник зміни»
    (`shift_supervisor`), «Груп лідер» (`group_leader`) and «HR-менеджер»
    (`hr_manager`), found by the post's code. «Програміст» holds it since
    c8e3f1a7d529 and is not touched. NOT granted: «Старший», «Бригадир»
    (`sub_admin`), «Бухгалтер» -- a tick in «Системні ролі» still gives it to
    any bundle the director chooses.

No schema changes, so nothing to repair before a constraint. Every insert is
`ON CONFLICT DO NOTHING`: a director who ticked the right by hand between the
deploy and this revision, or a second run, adds nothing and fails nothing. A
code that is no longer builtin, a post that is gone or points at no post
bundle, and an external bundle are passed over, and each seed prints how many
bundles it reached as a «[МІГРАЦІЯ]» line.

**The downgrade** puts the «ДЛ-1b» state back: the right comes off every bundle
but «Програміст» and out of the personal grants of everybody who does not wear
«Програміст» (the programmer-only rule refuses it there), both counted.

Every value is spelled out rather than imported from `core.*`
(`f1b3c5e7a802:61-63`); no SQL here is built from anything but constants.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "d6b3f9a2c847"
down_revision: str | None = "f2b7d9c4a518"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

MERGE_WORKERS = "merge_workers"
PROGRAMMER = "programmer"
BUILTIN_HOLDERS = ["super_admin", "shift_lead", "hr"]
POST_HOLDERS = ["director", "shift_supervisor", "group_leader", "hr_manager"]

BUILTIN_ARM = (
    "WITH added AS ("
    "INSERT INTO role_permissions (role_code, permission_code) "
    "SELECT r.code, :right FROM roles r "
    "WHERE r.code = ANY(CAST(:codes AS text[])) AND r.is_builtin "
    "ON CONFLICT DO NOTHING RETURNING role_code"
    ") SELECT count(*) FROM added"
)
POST_ARM = (
    "WITH added AS ("
    "INSERT INTO role_permissions (role_code, permission_code) "
    "SELECT DISTINCT r.code, :right FROM roles r "
    "JOIN specializations s ON s.default_role_code = r.code "
    "WHERE r.is_post_base AND NOT r.is_external AND s.code = ANY(CAST(:posts AS text[])) "
    "ON CONFLICT DO NOTHING RETURNING role_code"
    ") SELECT count(*) FROM added"
)

TAKE_FROM_BUNDLES = (
    "WITH gone AS ("
    "DELETE FROM role_permissions WHERE permission_code = :right AND role_code <> :keeper "
    "RETURNING role_code"
    ") SELECT count(*) FROM gone"
)
TAKE_FROM_GRANTS = (
    "WITH stripped AS ("
    "UPDATE workers SET granted_permissions = "
    "array_remove(granted_permissions, CAST(:right AS varchar)) "
    "WHERE granted_permissions @> ARRAY[CAST(:right AS varchar)] "
    "AND system_role IS DISTINCT FROM :keeper "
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
    `tests/test_merge_rights.py` can rehearse it inside a savepoint."""
    builtins = _count(conn, BUILTIN_ARM, {"right": MERGE_WORKERS, "codes": BUILTIN_HOLDERS})
    print(f"[МІГРАЦІЯ] Вбудованих наборів, що отримали «{MERGE_WORKERS}»: {builtins}")
    posts = _count(conn, POST_ARM, {"right": MERGE_WORKERS, "posts": POST_HOLDERS})
    print(
        f"[МІГРАЦІЯ] Наборів посад «Директор», «Керівник зміни», «Груп лідер», "
        f"«HR-менеджер», що отримали «{MERGE_WORKERS}»: {posts}"
    )


def run_downgrade(conn) -> None:
    """The downgrade over a connection, for the same reason as `run_upgrade`."""
    bundles = _count(conn, TAKE_FROM_BUNDLES, {"right": MERGE_WORKERS, "keeper": PROGRAMMER})
    grants = _count(conn, TAKE_FROM_GRANTS, {"right": MERGE_WORKERS, "keeper": PROGRAMMER})
    print(
        f"[МІГРАЦІЯ] «{MERGE_WORKERS}» знято з наборів, крім «Програміст»: {bundles}; "
        f"з особистих прав людей: {grants}"
    )
