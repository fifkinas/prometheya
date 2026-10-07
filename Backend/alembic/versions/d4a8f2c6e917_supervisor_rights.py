"""«Керівник зміни» holds the director's rights; two narrow rights for who leads whom

Revision ID: d4a8f2c6e917
Revises: b7e3d9a2c614
Create Date: 2026-10-07

Batch «Х» (designed 07.10.2026 on Fable), item «Х-M». Data only -- no table,
no column, no constraint. The owner's words of the same afternoon:
«у управляющего смены должны быть абсолютно такие же права, как и у директора» -- one rung below him, over everybody strictly below.

In order, each count printed:

  1. The ten rights «Директор» holds and «Керівник зміни» lacked go onto
     `shift_lead` (the builtin by code). From here on every bundle of rank 5
     and up holds every right but the programmer-only pair -- the rule the
     tests assert over the whole enum.
  2. `lead_everyone` («Веде всіх працівників») goes to every bundle that holds
     `view_all_logs`, except the group leader's own post base, and to the
     three rank-5-and-up builtins by code. The roster used to read
     `view_all_logs` for «sees everybody»; it reads this right now, so the
     foremen and HR keep exactly what they had, and the group leader -- who
     holds `view_all_logs` for «Огляд» and «Люди» -- stops seeing the
     solderers and the welders.
  3. `lead_outside_trades` («Веде всіх поза ділянками старших») goes to the
     group leader's post base and to the three builtins.
  4. A person who was given or refused `view_all_logs` on the card keeps what
     that meant for the roster: the same tick of `lead_everyone` is mirrored
     (none on the plant on 07.10.2026; the count says so).
  5. `assign_trade_posts` leaves `senior` and the two senior post bases: a
     senior marks and prints for his trade and changes no post (the owner,
     07.10.2026). The right stays with rank 5 and up and as a personal tick.
  6. `can_mark_self` is switched on for every live wearer of a management
     bundle who had it off -- the seniors no longer see management, so each
     management person marks his own day (two on the plant: the shift lead
     and HR).

**The downgrade** takes the two new rights off every bundle and every card,
takes the ten off `shift_lead`, and gives `assign_trade_posts` back to the
three senior bundles. It leaves `can_mark_self` alone: a switch somebody may
have flipped by hand since is not the migration's to flip back.

Every value is spelled out rather than imported from `core.*`
(`f1b3c5e7a802:61-63`).
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d4a8f2c6e917"
down_revision: str | None = "b7e3d9a2c614"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SHIFT_LEAD = "shift_lead"
SUPERVISORS = ["shift_lead", "super_admin", "programmer"]

# What «Директор» held on 07.10.2026 and «Керівник зміни» did not.
DIRECTORS_RIGHTS = [
    "approve_orders",
    "assign_roles",
    "delete_workers",
    "erase_labels",
    "export_salary",
    "manage_devices",
    "manage_orders",
    "manage_system",
    "manage_warehouse",
    "view_as_other",
]

VIEW_ALL_LOGS = "view_all_logs"
LEAD_EVERYONE = "lead_everyone"
LEAD_OUTSIDE_TRADES = "lead_outside_trades"
NEW_RIGHTS = [LEAD_EVERYONE, LEAD_OUTSIDE_TRADES]

ASSIGN_TRADE_POSTS = "assign_trade_posts"
SENIOR = "senior"
SENIOR_POSTS = ["senior_welder", "senior_solderer"]
LEAD_POST = "group_leader"

BUILTIN_ARM = (
    "WITH added AS ("
    "INSERT INTO role_permissions (role_code, permission_code) "
    "SELECT r.code, p.code FROM roles r CROSS JOIN unnest(CAST(:rights AS text[])) AS p(code) "
    "WHERE r.code = ANY(CAST(:codes AS text[])) AND r.is_builtin "
    "ON CONFLICT DO NOTHING RETURNING role_code, permission_code"
    ") SELECT count(*) FROM added"
)

# The group leader's own post base: the bundle «Груп лідер» is cloned onto.
LEAD_BASE = (
    "SELECT r.code FROM roles r JOIN specializations s ON s.default_role_code = r.code "
    "WHERE r.is_post_base AND s.code = :post"
)

# The senior posts' own bases, plus the builtin they were cloned from.
SENIOR_BUNDLES = (
    "SELECT r.code FROM roles r JOIN specializations s ON s.default_role_code = r.code "
    "WHERE r.is_post_base AND s.code = ANY(CAST(:posts AS text[])) "
    "UNION SELECT code FROM roles WHERE code = :senior AND is_builtin"
)


def _count(conn, sql: str, params: dict | None = None) -> int:
    return int(conn.execute(sa.text(sql), params or {}).scalar_one())


def _changed(conn, sql: str, params: dict | None = None) -> int:
    return int(conn.execute(sa.text(sql), params or {}).rowcount or 0)


# ==============================================================================
# upgrade
# ==============================================================================


def upgrade() -> None:
    conn = op.get_bind()

    rights = _count(conn, BUILTIN_ARM, {"rights": DIRECTORS_RIGHTS, "codes": [SHIFT_LEAD]})
    print(f"[МІГРАЦІЯ] Прав директора, що отримав «Керівник зміни»: {rights}")

    _lead_everyone(conn)
    _lead_outside_trades(conn)
    _mirror_personal_ticks(conn)

    seniors = _changed(
        conn,
        "DELETE FROM role_permissions "
        f"WHERE permission_code = :right AND role_code IN ({SENIOR_BUNDLES})",
        {"right": ASSIGN_TRADE_POSTS, "posts": SENIOR_POSTS, "senior": SENIOR},
    )
    print(f"[МІГРАЦІЯ] Наборів старших, з яких знято «{ASSIGN_TRADE_POSTS}»: {seniors}")

    marked = _changed(
        conn,
        "UPDATE workers w SET can_mark_self = true FROM roles r "
        "WHERE r.code = w.system_role AND r.is_management "
        "AND w.archived_at IS NULL AND NOT w.can_mark_self",
    )
    print(f"[МІГРАЦІЯ] Керівникам увімкнено «відмічаю себе сам»: {marked}")


def _lead_everyone(conn) -> None:
    """Whoever held «sees everybody» through `view_all_logs` keeps it, but her."""
    top = _count(conn, BUILTIN_ARM, {"rights": [LEAD_EVERYONE], "codes": SUPERVISORS})
    print(f"[МІГРАЦІЯ] Вбудованих наборів, що отримали «{LEAD_EVERYONE}»: {top}")

    holders = _count(
        conn,
        "WITH added AS ("
        "INSERT INTO role_permissions (role_code, permission_code) "
        "SELECT DISTINCT rp.role_code, :right FROM role_permissions rp "
        "WHERE rp.permission_code = :view "
        f"AND rp.role_code NOT IN ({LEAD_BASE}) "
        "ON CONFLICT DO NOTHING RETURNING role_code"
        ") SELECT count(*) FROM added",
        {"right": LEAD_EVERYONE, "view": VIEW_ALL_LOGS, "post": LEAD_POST},
    )
    print(f"[МІГРАЦІЯ] Наборів із «{VIEW_ALL_LOGS}», що отримали «{LEAD_EVERYONE}»: {holders}")


def _lead_outside_trades(conn) -> None:
    top = _count(conn, BUILTIN_ARM, {"rights": [LEAD_OUTSIDE_TRADES], "codes": SUPERVISORS})
    print(f"[МІГРАЦІЯ] Вбудованих наборів, що отримали «{LEAD_OUTSIDE_TRADES}»: {top}")

    lead = _count(
        conn,
        "WITH added AS ("
        "INSERT INTO role_permissions (role_code, permission_code) "
        f"SELECT code, :right FROM ({LEAD_BASE}) AS base "
        "ON CONFLICT DO NOTHING RETURNING role_code"
        ") SELECT count(*) FROM added",
        {"right": LEAD_OUTSIDE_TRADES, "post": LEAD_POST},
    )
    print(f"[МІГРАЦІЯ] Набір посади «Груп лідер» отримав «{LEAD_OUTSIDE_TRADES}»: {lead}")


def _mirror_personal_ticks(conn) -> None:
    """A card that said «sees everybody» by hand keeps saying it."""
    for column, word in (("granted_permissions", "надано"), ("revoked_permissions", "знято")):
        moved = _changed(
            conn,
            f"UPDATE workers SET {column} = array_append({column}, CAST(:right AS varchar)) "
            f"WHERE {column} @> ARRAY[CAST(:view AS varchar)] "
            f"AND NOT ({column} @> ARRAY[CAST(:right AS varchar)])",
            {"right": LEAD_EVERYONE, "view": VIEW_ALL_LOGS},
        )
        print(
            f"[МІГРАЦІЯ] Карток, де «{VIEW_ALL_LOGS}» {word} особисто, "
            f"і так само «{LEAD_EVERYONE}»: {moved}"
        )


# ==============================================================================
# downgrade
# ==============================================================================


def downgrade() -> None:
    conn = op.get_bind()

    gone = _changed(
        conn,
        "DELETE FROM role_permissions WHERE permission_code = ANY(CAST(:rights AS text[]))",
        {"rights": NEW_RIGHTS},
    )
    print(f"[МІГРАЦІЯ] Записів двох нових прав у наборах видалено: {gone}")
    for right in NEW_RIGHTS:
        conn.execute(
            sa.text(
                "UPDATE workers SET "
                "granted_permissions = array_remove(granted_permissions, :right), "
                "revoked_permissions = array_remove(revoked_permissions, :right) "
                "WHERE granted_permissions && CAST(:rights AS varchar[]) "
                "OR revoked_permissions && CAST(:rights AS varchar[])"
            ),
            {"right": right, "rights": NEW_RIGHTS},
        )

    taken = _changed(
        conn,
        "DELETE FROM role_permissions "
        "WHERE role_code = :code AND permission_code = ANY(CAST(:rights AS text[]))",
        {"code": SHIFT_LEAD, "rights": DIRECTORS_RIGHTS},
    )
    print(f"[МІГРАЦІЯ] Прав директора знято з «Керівник зміни»: {taken}")

    back = _count(
        conn,
        "WITH added AS ("
        "INSERT INTO role_permissions (role_code, permission_code) "
        f"SELECT code, :right FROM ({SENIOR_BUNDLES}) AS bundles "
        "ON CONFLICT DO NOTHING RETURNING role_code"
        ") SELECT count(*) FROM added",
        {"right": ASSIGN_TRADE_POSTS, "posts": SENIOR_POSTS, "senior": SENIOR},
    )
    print(f"[МІГРАЦІЯ] Наборам старших повернуто «{ASSIGN_TRADE_POSTS}»: {back}")
