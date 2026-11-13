"""The sixth post group «Інше», the accountant and the key to the office posts

Revision ID: b8d4f2a6c913
Revises: c2e8a4f6b913
Create Date: 2026-11-13

Item «БХ-1» (the owner, 07.11.2026: the shift lead and the group leader -- and
only they, besides the director and the programmer -- appoint the HR manager,
the accountant and whoever forms the orders).

  * **`ck_specializations_group` gains `office`** -- «Інше», the posts that are
    neither a trade nor the plant's management. Repair first: a group code
    outside the six (possible only where somebody dropped the CHECK by hand)
    is set to NULL and counted; then the constraint.
  * **«HR-менеджер» (`hr_manager`) moves from management to «Інше», and the
    partner's «Менеджер замовлень» (`order_manager`) from no group to «Інше».**
    «Інше» has no default post (no internship ends in it), so a moved post
    that was a group default loses the mark, counted.
  * **The builtin bundle «Бухгалтер» (`accountant`)**: rank 4, management (no
    attendance row), long session, the panel's sections `people` and
    `payments`, and three rights -- `access_control_panel`, `view_all_logs`,
    `export_salary`. No registration, no archive, no accesses, no roles, no
    posts. **The post «Бухгалтер» (`accountant`)** in «Інше» points at it.
  * **«Менеджер замовлень заводу» (`order_clerk`)** in «Інше» and its own
    bundle `post_<id>`: the partner's post as `e5b8c2f7a931` seeded it --
    rank 0, management, long session, the section `orders`,
    `access_control_panel` and `manage_orders` -- minus the external flag: it
    is the plant's own employee.
  * **`assign_office_posts`** («Призначає офісні посади») is seeded to the
    builtin «Директор», «Програміст» and «Керівник зміни» by code, to the
    bundle of the post «Груп лідер» (found by the post's code), and to every
    post bundle at rank 5 and above -- a director or a shift lead appointed by
    post holds the key his builtin twin holds.

Every insert is `ON CONFLICT DO NOTHING`; a post's pay rate is the plant's
default, the expression the model's column default reads. Each seed prints a
«[МІГРАЦІЯ]» line.

**The downgrade refuses while somebody wears the accountant or the order clerk**
(by post or by bundle) and says how many -- dropping either would take the
person's rights from under them. Otherwise it gives «HR-менеджер» back to
management, takes every other post out of «Інше» (to no group, counted),
removes the two posts, the two bundles and the key from every bundle and card,
and narrows the CHECK back to five.

Every value is spelled out rather than imported from `core.*`
(`f1b3c5e7a802:61-63`); no SQL here is built from anything but constants.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "b8d4f2a6c913"
down_revision: str | None = "c2e8a4f6b913"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SPECS = "specializations"
ROLES = "roles"

GROUP_CHECK = "ck_specializations_group"
OFFICE = "office"
OLD_GROUPS = ["solderer", "welder", "handyman", "feeder", "management"]
NEW_GROUPS = [*OLD_GROUPS, OFFICE]


def _group_sql(groups: list[str]) -> str:
    return "group_code IS NULL OR group_code IN (" + ", ".join(f"'{g}'" for g in groups) + ")"


HR_POST = "hr_manager"
PARTNER_POST = "order_manager"
MANAGEMENT = "management"

ACCOUNTANT = "accountant"
ACCOUNTANT_LABEL = "Бухгалтер"
ACCOUNTANT_RANK = 4
ACCOUNTANT_DISPLAY_ORDER = 55
ACCOUNTANT_SECTIONS = ["people", "payments"]
ACCOUNTANT_RIGHTS = ["access_control_panel", "view_all_logs", "export_salary"]

CLERK_POST = "order_clerk"
CLERK_LABEL = "Менеджер замовлень заводу"
CLERK_SECTIONS = ["orders"]
CLERK_RIGHTS = ["access_control_panel", "manage_orders"]
POST_PREFIX = "post_"
POST_DISPLAY_BASE = 900

ASSIGN_OFFICE_POSTS = "assign_office_posts"
BUILTIN_HOLDERS = ["super_admin", "programmer", "shift_lead"]
LEAD_POST = "group_leader"
SUPERVISOR_RANK = 5

DEFAULT_RATE = (
    "coalesce((SELECT default_pay_rate_id FROM payroll_settings WHERE id = 1), "
    "(SELECT min(id) FROM pay_rates))"
)
# Next to «HR-менеджер» in the drag-order, or at the end when it is gone.
NEXT_TO_HR = (
    f"coalesce((SELECT display_order FROM {SPECS} WHERE code = '{HR_POST}'), "
    f"(SELECT coalesce(max(display_order), 0) + 1 FROM {SPECS}))"
)

BUILTIN_ARM = (
    "WITH added AS ("
    "INSERT INTO role_permissions (role_code, permission_code) "
    "SELECT r.code, :right FROM roles r "
    "WHERE r.code = ANY(CAST(:codes AS text[])) AND r.is_builtin "
    "ON CONFLICT DO NOTHING RETURNING role_code"
    ") SELECT count(*) FROM added"
)
LEAD_ARM = (
    "WITH added AS ("
    "INSERT INTO role_permissions (role_code, permission_code) "
    f"SELECT r.code, :right FROM {ROLES} r JOIN {SPECS} s ON s.default_role_code = r.code "
    "WHERE r.is_post_base AND s.code = :post "
    "ON CONFLICT DO NOTHING RETURNING role_code"
    ") SELECT count(*) FROM added"
)
SUPERVISOR_POSTS_ARM = (
    "WITH added AS ("
    "INSERT INTO role_permissions (role_code, permission_code) "
    f"SELECT r.code, :right FROM {ROLES} r "
    "WHERE r.is_post_base AND NOT r.is_external AND r.rank >= :rank "
    "ON CONFLICT DO NOTHING RETURNING role_code"
    ") SELECT count(*) FROM added"
)
RIGHTS_ARM = (
    "INSERT INTO role_permissions (role_code, permission_code) "
    "SELECT :code, p FROM unnest(CAST(:rights AS text[])) AS p ON CONFLICT DO NOTHING"
)


def _count(conn, sql: str, params: dict | None = None) -> int:
    return int(conn.execute(sa.text(sql), params or {}).scalar_one())


def _changed(conn, sql: str, params: dict | None = None) -> int:
    return int(conn.execute(sa.text(sql), params or {}).rowcount or 0)


def _clerk_bundle(conn) -> str | None:
    row = conn.execute(
        sa.text(
            f"SELECT r.code FROM {ROLES} r JOIN {SPECS} s ON s.default_role_code = r.code "
            "WHERE s.code = :post AND r.is_post_base"
        ),
        {"post": CLERK_POST},
    ).first()
    return None if row is None else str(row.code)


# The two shapes of the CHECK as whole statements, built once from constants so
# that no SQL handed to `text()` interpolates anything but an UPPER_CASE name.
ADD_CHECK = {
    tuple(groups): (
        f"ALTER TABLE {SPECS} ADD CONSTRAINT {GROUP_CHECK} CHECK ({_group_sql(groups)})"
    )
    for groups in (OLD_GROUPS, NEW_GROUPS)
}
DROP_CHECK = f"ALTER TABLE {SPECS} DROP CONSTRAINT IF EXISTS {GROUP_CHECK}"

# The two per-card right lists the downgrade strips the key from.
STRIP_FROM_CARDS = [
    f"UPDATE workers SET {column} = array_remove({column}, CAST(:right AS varchar)) "
    f"WHERE {column} @> ARRAY[CAST(:right AS varchar)]"
    for column in ("granted_permissions", "revoked_permissions")
]


def _constrain(conn, groups: list[str]) -> None:
    conn.execute(sa.text(DROP_CHECK))
    conn.execute(sa.text(ADD_CHECK[tuple(groups)]))


def upgrade() -> None:
    run_upgrade(op.get_bind())


def downgrade() -> None:
    run_downgrade(op.get_bind())


def run_upgrade(conn) -> None:
    """The whole upgrade over a connection rather than over `op`, so that
    `tests/test_office_posts.py` can rehearse it inside a savepoint."""

    # Repair, then constrain.
    stray = _changed(
        conn,
        f"UPDATE {SPECS} SET group_code = NULL WHERE group_code IS NOT NULL "
        "AND group_code <> ALL(CAST(:groups AS text[]))",
        {"groups": NEW_GROUPS},
    )
    print(f"[МІГРАЦІЯ] Посад із групою поза шістьма, групу знято: {stray}")
    _constrain(conn, NEW_GROUPS)
    print("[МІГРАЦІЯ] Група посад «Інше» додана: груп тепер шість")

    for post in (HR_POST, PARTNER_POST):
        undefaulted = _changed(
            conn,
            f"UPDATE {SPECS} SET is_group_default = false WHERE code = :post AND is_group_default",
            {"post": post},
        )
        moved = _changed(
            conn,
            f"UPDATE {SPECS} SET group_code = :office WHERE code = :post "
            "AND group_code IS DISTINCT FROM :office",
            {"post": post, "office": OFFICE},
        )
        print(
            f"[МІГРАЦІЯ] Посаду «{post}» перенесено до групи «Інше»: {moved}, "
            f"позначку «за замовчуванням» знято: {undefaulted}"
        )

    _accountant(conn)
    _order_clerk(conn)
    _key(conn)


def _accountant(conn) -> None:
    created = _changed(
        conn,
        f"INSERT INTO {ROLES} (code, label_uk, rank, display_order, is_builtin, "
        "is_management, long_session, is_post_base, is_external, control_panel_sections) "
        "VALUES (:code, :label, :rank, :place, true, true, true, false, false, "
        "CAST(:sections AS varchar[])) ON CONFLICT (code) DO NOTHING",
        {
            "code": ACCOUNTANT,
            "label": ACCOUNTANT_LABEL,
            "rank": ACCOUNTANT_RANK,
            "place": ACCOUNTANT_DISPLAY_ORDER,
            "sections": ACCOUNTANT_SECTIONS,
        },
    )
    rights = _changed(conn, RIGHTS_ARM, {"code": ACCOUNTANT, "rights": ACCOUNTANT_RIGHTS})
    print(
        f"[МІГРАЦІЯ] Вбудований набір «{ACCOUNTANT_LABEL}» ({ACCOUNTANT}): створено {created}, "
        f"прав додано: {rights}"
    )
    added = _changed(
        conn,
        f"INSERT INTO {SPECS} (code, label_uk, display_order, is_retired, default_role_code, "
        f"group_code, pay_rate_id) VALUES (:code, :label, {NEXT_TO_HR}, false, :role, :office, "
        f"{DEFAULT_RATE}) ON CONFLICT (code) DO NOTHING",
        {"code": ACCOUNTANT, "label": ACCOUNTANT_LABEL, "role": ACCOUNTANT, "office": OFFICE},
    )
    print(f"[МІГРАЦІЯ] Посаду «{ACCOUNTANT_LABEL}» додано до групи «Інше»: {added}")


def _order_clerk(conn) -> None:
    added = _changed(
        conn,
        f"INSERT INTO {SPECS} (code, label_uk, display_order, is_retired, default_role_code, "
        f"group_code, pay_rate_id) VALUES (:code, :label, {NEXT_TO_HR}, false, 'worker', "
        f":office, {DEFAULT_RATE}) ON CONFLICT (code) DO NOTHING",
        {"code": CLERK_POST, "label": CLERK_LABEL, "office": OFFICE},
    )
    print(f"[МІГРАЦІЯ] Посаду «{CLERK_LABEL}» додано до групи «Інше»: {added}")

    spec = conn.execute(
        sa.text(f"SELECT id, display_order, default_role_code FROM {SPECS} WHERE code = :code"),
        {"code": CLERK_POST},
    ).one()
    if not added and spec.default_role_code != "worker":
        # A post of that code already stood with a bundle of its own: its
        # wearers' rights are somebody's decision, and a migration does not
        # repoint them.
        print(
            f"[МІГРАЦІЯ] Посада «{CLERK_POST}» уже мала свій набір прав "
            f"({spec.default_role_code}) — залишено як є"
        )
        return
    bundle = f"{POST_PREFIX}{spec.id}"
    created = _changed(
        conn,
        f"INSERT INTO {ROLES} (code, label_uk, rank, display_order, is_builtin, "
        "is_management, long_session, is_post_base, is_external, control_panel_sections) "
        "VALUES (:code, LEFT(:label, 60), 0, :place, false, true, true, true, false, "
        "CAST(:sections AS varchar[])) ON CONFLICT (code) DO NOTHING",
        {
            "code": bundle,
            "label": CLERK_LABEL,
            "place": POST_DISPLAY_BASE + (spec.display_order or 0),
            "sections": CLERK_SECTIONS,
        },
    )
    rights = _changed(conn, RIGHTS_ARM, {"code": bundle, "rights": CLERK_RIGHTS})
    conn.execute(
        sa.text(f"UPDATE {SPECS} SET default_role_code = :code WHERE id = :id"),
        {"code": bundle, "id": spec.id},
    )
    print(
        f"[МІГРАЦІЯ] Набір прав посади «{CLERK_LABEL}» ({bundle}): створено {created}, "
        f"прав додано: {rights}"
    )


def _key(conn) -> None:
    builtins = _count(conn, BUILTIN_ARM, {"right": ASSIGN_OFFICE_POSTS, "codes": BUILTIN_HOLDERS})
    print(f"[МІГРАЦІЯ] Вбудованих наборів, що отримали «{ASSIGN_OFFICE_POSTS}»: {builtins}")
    lead = _count(conn, LEAD_ARM, {"right": ASSIGN_OFFICE_POSTS, "post": LEAD_POST})
    print(f"[МІГРАЦІЯ] Набір посади «Груп лідер» отримав «{ASSIGN_OFFICE_POSTS}»: {lead}")
    supervisors = _count(
        conn, SUPERVISOR_POSTS_ARM, {"right": ASSIGN_OFFICE_POSTS, "rank": SUPERVISOR_RANK}
    )
    print(
        f"[МІГРАЦІЯ] Наборів посад рівня {SUPERVISOR_RANK}+, що отримали "
        f"«{ASSIGN_OFFICE_POSTS}»: {supervisors}"
    )


def run_downgrade(conn) -> None:
    """The downgrade over a connection, for the same reason as `run_upgrade`."""

    clerk_bundle = _clerk_bundle(conn)
    bundles = [ACCOUNTANT] + ([clerk_bundle] if clerk_bundle else [])
    wearers = _count(
        conn,
        "SELECT count(*) FROM workers WHERE specialization = ANY(CAST(:posts AS text[])) "
        "OR system_role = ANY(CAST(:bundles AS text[]))",
        {"posts": [ACCOUNTANT, CLERK_POST], "bundles": bundles},
    )
    if wearers:
        raise RuntimeError(
            f"Refusing to downgrade b8d4f2a6c913: {wearers} worker(s) wear the post or the "
            f"bundle of «{ACCOUNTANT_LABEL}» or «{CLERK_LABEL}». Move them to another post "
            "first -- dropping either would take their rights from under them."
        )

    for statement in STRIP_FROM_CARDS:
        conn.execute(sa.text(statement), {"right": ASSIGN_OFFICE_POSTS})
    gone = _changed(
        conn,
        "DELETE FROM role_permissions WHERE permission_code = :right",
        {"right": ASSIGN_OFFICE_POSTS},
    )
    print(f"[МІГРАЦІЯ] «{ASSIGN_OFFICE_POSTS}» знято з наборів: {gone}")

    bonuses = _changed(
        conn,
        "DELETE FROM battery_role_bonuses WHERE specialization_code = ANY(CAST(:posts AS text[]))",
        {"posts": [ACCOUNTANT, CLERK_POST]},
    )
    posts = _changed(
        conn,
        f"DELETE FROM {SPECS} WHERE code = ANY(CAST(:posts AS text[]))",
        {"posts": [ACCOUNTANT, CLERK_POST]},
    )
    roles = _changed(
        conn,
        f"DELETE FROM {ROLES} WHERE code = ANY(CAST(:bundles AS text[]))",
        {"bundles": bundles},
    )
    print(
        f"[МІГРАЦІЯ] Посад «{ACCOUNTANT_LABEL}» і «{CLERK_LABEL}» видалено: {posts}, "
        f"їхніх наборів прав: {roles}, доплат за виріб на них: {bonuses}"
    )

    back = _changed(
        conn,
        f"UPDATE {SPECS} SET group_code = :management WHERE code = :post AND group_code = :office",
        {"management": MANAGEMENT, "post": HR_POST, "office": OFFICE},
    )
    ungrouped = _changed(
        conn,
        f"UPDATE {SPECS} SET group_code = NULL, is_group_default = false "
        "WHERE group_code = :office",
        {"office": OFFICE},
    )
    print(
        f"[МІГРАЦІЯ] «{HR_POST}» повернуто до керівництва: {back}; "
        f"інших посад групи «Інше» залишено без групи: {ungrouped}"
    )
    _constrain(conn, OLD_GROUPS)
    print("[МІГРАЦІЯ] Групу посад «Інше» прибрано: груп знову п'ять")
