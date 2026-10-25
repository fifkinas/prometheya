"""«Зарахувати іншому»: the corrections table and the right to correct the production book

Revision ID: c9e4a7d2f158
Revises: c4a8e2f6d913
Create Date: 2026-10-25

Batch «КЯ», item «КЯ-4» (designed 25.10.2026 on Fable). The owner's words of
the same morning: whoever is «груп лидер, управляющий и выше» may put the
production book right — mark a pack defective, send it for rework, scrap it,
and credit a scan to the person who actually did the work.

  * **`stage_event_corrections`** -- one row per scan credited to somebody
    else by hand: the event (`fk_stage_event_corrections_event`, RESTRICT --
    the scan may not disappear from under its correction), who it said before
    and who it says now (ids SET NULL, names as text copies, both post
    snapshots), the reason (`ck_stage_event_corrections_reason`, at least five
    characters), when and by whom. Indexed by event: the pack's timeline reads
    a scan's corrections by it.
  * **`correct_production`** («Виправляє облік виробництва») is seeded:
    1. to the builtin «Директор», «Програміст», «Керівник зміни»,
       «Бригадир» and «Старший» by code;
    2. to every other bundle that holds `manage_production` (the group
       leader's post base among them) -- the people who could mark a defect
       yesterday still can;
    3. to the senior bundles -- the builtin «Старший» and the senior posts'
       own bases (`senior_welder`, `senior_solderer`, the bases `d4a8f2c6e917`
       names) -- together with `access_control_panel` and `view_production`,
       the door and the one section the corrections are drawn in. Their
       `control_panel_sections` becomes `{production}` where it was NULL, and
       gains `production` where it was a list without it, so «Виробництво» is
       the one section a senior opens (and not «Друк», which PRINT_LABELS
       would otherwise open beside it);
    4. a card given or refused `manage_production` by hand gets the same tick
       of `correct_production`.

**No repair.** The table is new and the seed only adds rows `ON CONFLICT DO
NOTHING`; nothing existing can violate it.

**The downgrade** counts the corrections it drops (the events themselves keep
the person they were repointed to -- the history of the repoint is what is
lost), drops the table, takes `correct_production` off every bundle and card,
and takes the door, `view_production` and the `production` section back off
the senior bundles, which held none of the three when this file was written
(25.10.2026).

Every value is spelled out rather than imported from `core.*`
(`f1b3c5e7a802:61-63`); no SQL here is built from anything but constants.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c9e4a7d2f158"
down_revision: str | None = "c4a8e2f6d913"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "stage_event_corrections"
REASON_CHECK = "char_length(btrim(reason)) >= 5"

CORRECT_PRODUCTION = "correct_production"
MANAGE_PRODUCTION = "manage_production"
SENIOR_EXTRAS = ["access_control_panel", "view_production", CORRECT_PRODUCTION]
SECTION = "production"

BUILTIN_HOLDERS = ["super_admin", "programmer", "shift_lead", "sub_admin", "senior"]
SENIOR = "senior"
SENIOR_POSTS = ["senior_welder", "senior_solderer"]

BUILTIN_ARM = (
    "WITH added AS ("
    "INSERT INTO role_permissions (role_code, permission_code) "
    "SELECT r.code, p.code FROM roles r CROSS JOIN unnest(CAST(:rights AS text[])) AS p(code) "
    "WHERE r.code = ANY(CAST(:codes AS text[])) AND r.is_builtin "
    "ON CONFLICT DO NOTHING RETURNING role_code, permission_code"
    ") SELECT count(*) FROM added"
)
HOLDERS_ARM = (
    "WITH added AS ("
    "INSERT INTO role_permissions (role_code, permission_code) "
    "SELECT DISTINCT rp.role_code, :right FROM role_permissions rp "
    "WHERE rp.permission_code = :held "
    "ON CONFLICT DO NOTHING RETURNING role_code"
    ") SELECT count(*) FROM added"
)
# The senior posts' own bases, plus the builtin they were cloned from.
SENIOR_BUNDLES = (
    "SELECT r.code FROM roles r JOIN specializations s ON s.default_role_code = r.code "
    "WHERE r.is_post_base AND s.code = ANY(CAST(:posts AS text[])) "
    "UNION SELECT code FROM roles WHERE code = :senior AND is_builtin"
)
SENIOR_ARM = (
    "WITH added AS ("
    "INSERT INTO role_permissions (role_code, permission_code) "
    "SELECT b.code, p.code FROM "
    f"({SENIOR_BUNDLES}) AS b "
    "CROSS JOIN unnest(CAST(:rights AS text[])) AS p(code) "
    "ON CONFLICT DO NOTHING RETURNING role_code, permission_code"
    ") SELECT count(*) FROM added"
)
SENIOR_SECTIONS_SET = (
    "UPDATE roles SET control_panel_sections = ARRAY[CAST(:section AS varchar)] "
    f"WHERE code IN ({SENIOR_BUNDLES}) AND control_panel_sections IS NULL"
)
SENIOR_SECTIONS_ADD = (
    "UPDATE roles SET control_panel_sections = "
    "array_append(control_panel_sections, CAST(:section AS varchar)) "
    f"WHERE code IN ({SENIOR_BUNDLES}) AND control_panel_sections IS NOT NULL "
    "AND NOT (control_panel_sections @> ARRAY[CAST(:section AS varchar)])"
)
# A card ticked or refused `manage_production` by hand: the same tick of the
# new right, in the same array. `{column}` is one of CARD_COLUMNS, never input.
CARD_COLUMNS = ("granted_permissions", "revoked_permissions")
CARD_ARM = (
    "UPDATE workers SET {column} = array_append({column}, CAST(:right AS varchar)) "
    "WHERE {column} @> ARRAY[CAST(:held AS varchar)] "
    "AND NOT ({column} @> ARRAY[CAST(:right AS varchar)])"
)
COUNT_CORRECTIONS = f"SELECT count(*) FROM {TABLE}"


def _count(conn, sql: str, params: dict | None = None) -> int:
    return int(conn.execute(sa.text(sql), params or {}).scalar_one())


def _changed(conn, sql: str, params: dict | None = None) -> int:
    return int(conn.execute(sa.text(sql), params or {}).rowcount or 0)


# ==============================================================================
# upgrade
# ==============================================================================


def upgrade() -> None:
    conn = op.get_bind()
    op.create_table(
        TABLE,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "event_id",
            sa.Integer(),
            sa.ForeignKey(
                "stage_events.id", name="fk_stage_event_corrections_event", ondelete="RESTRICT"
            ),
            nullable=False,
        ),
        sa.Column(
            "from_worker_id",
            sa.Integer(),
            sa.ForeignKey(
                "workers.id", name="fk_stage_event_corrections_from_worker", ondelete="SET NULL"
            ),
            nullable=True,
        ),
        sa.Column("from_worker_name", sa.String(), nullable=True),
        sa.Column(
            "to_worker_id",
            sa.Integer(),
            sa.ForeignKey(
                "workers.id", name="fk_stage_event_corrections_to_worker", ondelete="SET NULL"
            ),
            nullable=True,
        ),
        sa.Column("to_worker_name", sa.String(), nullable=False),
        sa.Column("from_specialization_code", sa.String(64), nullable=True),
        sa.Column("to_specialization_code", sa.String(64), nullable=True),
        sa.Column("reason", sa.String(300), nullable=False),
        sa.Column(
            "corrected_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "corrected_by_id",
            sa.Integer(),
            sa.ForeignKey(
                "workers.id", name="fk_stage_event_corrections_corrected_by", ondelete="SET NULL"
            ),
            nullable=True,
        ),
        sa.Column("corrected_by_name", sa.String(), nullable=False),
        sa.CheckConstraint(REASON_CHECK, name="ck_stage_event_corrections_reason"),
    )
    op.create_index("ix_stage_event_corrections_event", TABLE, ["event_id"])
    print("[МІГРАЦІЯ] Таблицю виправлень обліку створено порожньою")

    builtins = _count(conn, BUILTIN_ARM, {"rights": [CORRECT_PRODUCTION], "codes": BUILTIN_HOLDERS})
    print(f"[МІГРАЦІЯ] Вбудованих наборів, що отримали «{CORRECT_PRODUCTION}»: {builtins}")
    holders = _count(conn, HOLDERS_ARM, {"right": CORRECT_PRODUCTION, "held": MANAGE_PRODUCTION})
    print(
        f"[МІГРАЦІЯ] Наборів із «{MANAGE_PRODUCTION}», що отримали «{CORRECT_PRODUCTION}»: "
        f"{holders}"
    )
    params = {"posts": SENIOR_POSTS, "senior": SENIOR}
    seniors = _count(conn, SENIOR_ARM, {**params, "rights": SENIOR_EXTRAS})
    print(f"[МІГРАЦІЯ] Прав, доданих наборам старших (вхід у панель, виробництво): {seniors}")
    set_sections = _changed(conn, SENIOR_SECTIONS_SET, {**params, "section": SECTION})
    added_sections = _changed(conn, SENIOR_SECTIONS_ADD, {**params, "section": SECTION})
    print(
        "[МІГРАЦІЯ] Наборів старших, яким панель відкриває лише «Виробництво»: "
        f"{set_sections}; яким «Виробництво» додано до списку: {added_sections}"
    )
    for column, word in zip(CARD_COLUMNS, ("надано", "знято"), strict=True):
        moved = _changed(
            conn,
            CARD_ARM.format(column=column),
            {"right": CORRECT_PRODUCTION, "held": MANAGE_PRODUCTION},
        )
        print(
            f"[МІГРАЦІЯ] Карток, де «{MANAGE_PRODUCTION}» {word} особисто, "
            f"і так само «{CORRECT_PRODUCTION}»: {moved}"
        )


# ==============================================================================
# downgrade
# ==============================================================================


def downgrade() -> None:
    conn = op.get_bind()
    corrections = _count(conn, COUNT_CORRECTIONS)
    print(
        f"[МІГРАЦІЯ] Буде втрачено записів «Зараховано іншому»: {corrections} "
        "(сканування лишаються за тими, на кого їх перенесли)"
    )
    op.drop_index("ix_stage_event_corrections_event", table_name=TABLE)
    op.drop_table(TABLE)

    params = {"posts": SENIOR_POSTS, "senior": SENIOR}
    gone = _changed(
        conn,
        "DELETE FROM role_permissions WHERE permission_code = :right "
        f"OR (permission_code = ANY(CAST(:extras AS text[])) AND role_code IN ({SENIOR_BUNDLES}))",
        {**params, "right": CORRECT_PRODUCTION, "extras": SENIOR_EXTRAS},
    )
    print(f"[МІГРАЦІЯ] Записів прав у наборах видалено: {gone}")
    conn.execute(
        sa.text(
            "UPDATE roles SET control_panel_sections = NULLIF("
            "array_remove(control_panel_sections, CAST(:section AS varchar)), "
            "CAST('{}' AS varchar[])) "
            f"WHERE code IN ({SENIOR_BUNDLES}) AND control_panel_sections IS NOT NULL"
        ),
        {**params, "section": SECTION},
    )
    conn.execute(
        sa.text(
            "UPDATE workers SET "
            "granted_permissions = array_remove(granted_permissions, :right), "
            "revoked_permissions = array_remove(revoked_permissions, :right) "
            "WHERE granted_permissions && CAST(:rights AS varchar[]) "
            "OR revoked_permissions && CAST(:rights AS varchar[])"
        ),
        {"right": CORRECT_PRODUCTION, "rights": [CORRECT_PRODUCTION]},
    )
