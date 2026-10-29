"""The management correction shift and the right to correct an exported day

Revision ID: e7b3d9f2a614
Revises: f3c8a1d6e924
Create Date: 2026-10-29

Batch «Х», items «Х-9» and «Х-10» (owner, 29.10.2026: his own mark must simply
be saved, and the programmer, the director and the shift lead may change
everything — with the consequences written out and a confirmation asked).

  * **`shifts.is_management`** -- the date's management correction: the one
    shift a manager's override lands in when nobody holds the person and the
    actor's own shift is a draft with a crew in it. `ck_shifts_management_shape`
    says what such a shift is: no foreman, never a draft.
    `uq_shifts_management_date` (partial, `WHERE is_management`) keeps it to one
    per date, so the writer inserts against it with ON CONFLICT.
  * **`correct_exported_day`** («Виправляє явку після зведення дня») is seeded
    to the builtin «Директор», «Програміст» and «Керівник зміни» by code, and
    to every other bundle that holds `manage_system` -- the right the unlock
    route stood behind until today, so whoever could unlock a day yesterday
    still can. A card given or refused `manage_system` by hand gets the same
    tick of `correct_exported_day`.

**No repair.** The column is new with a false default, so no existing row can
violate the CHECK or the index; the seed only adds rows `ON CONFLICT DO
NOTHING`.

**The downgrade** counts the management shifts it is about to turn into
ordinary foreman-less ones (their rows stay and still reach payroll -- an
orphaned shift is exported like any other, `Shift.foreman_id`), drops the index,
the CHECK and the column, and takes `correct_exported_day` off every bundle and
card.

Every value is spelled out rather than imported from `core.*`
(`f1b3c5e7a802:61-63`); no SQL here is built from anything but constants.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "e7b3d9f2a614"
down_revision: str | None = "f3c8a1d6e924"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "shifts"
COLUMN = "is_management"
SHAPE_CHECK = "ck_shifts_management_shape"
SHAPE = "NOT is_management OR (foreman_id IS NULL AND status IN ('closed', 'exported'))"
UNIQUE_INDEX = "uq_shifts_management_date"

CORRECT_EXPORTED_DAY = "correct_exported_day"
MANAGE_SYSTEM = "manage_system"
BUILTIN_HOLDERS = ["super_admin", "programmer", "shift_lead"]

BUILTIN_ARM = (
    "WITH added AS ("
    "INSERT INTO role_permissions (role_code, permission_code) "
    "SELECT r.code, :right FROM roles r "
    "WHERE r.code = ANY(CAST(:codes AS text[])) AND r.is_builtin "
    "ON CONFLICT DO NOTHING RETURNING role_code"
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

CARD_COLUMNS = ("granted_permissions", "revoked_permissions")
CARD_ARM = (
    "UPDATE workers SET {column} = array_append({column}, CAST(:right AS varchar)) "
    "WHERE {column} @> ARRAY[CAST(:held AS varchar)] "
    "AND NOT ({column} @> ARRAY[CAST(:right AS varchar)])"
)

COUNT_MANAGEMENT = f"SELECT count(*) FROM {TABLE} WHERE {COLUMN}"


def _count(conn, sql: str, params: dict | None = None) -> int:
    return int(conn.execute(sa.text(sql), params or {}).scalar_one())


def _changed(conn, sql: str, params: dict | None = None) -> int:
    return int(conn.execute(sa.text(sql), params or {}).rowcount or 0)


def upgrade() -> None:
    conn = op.get_bind()

    op.add_column(
        TABLE,
        sa.Column(COLUMN, sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )
    op.create_check_constraint(SHAPE_CHECK, TABLE, SHAPE)
    op.create_index(
        UNIQUE_INDEX,
        TABLE,
        ["date"],
        unique=True,
        postgresql_where=sa.text(COLUMN),
    )
    print("[МІГРАЦІЯ] Змінам додано позначку «корекція керівництва» (усім — ні)")

    builtins = _count(conn, BUILTIN_ARM, {"right": CORRECT_EXPORTED_DAY, "codes": BUILTIN_HOLDERS})
    print(f"[МІГРАЦІЯ] Вбудованих наборів, що отримали «{CORRECT_EXPORTED_DAY}»: {builtins}")

    holders = _count(conn, HOLDERS_ARM, {"right": CORRECT_EXPORTED_DAY, "held": MANAGE_SYSTEM})
    print(
        f"[МІГРАЦІЯ] Наборів із «{MANAGE_SYSTEM}», що отримали «{CORRECT_EXPORTED_DAY}»: {holders}"
    )

    for column, word in zip(CARD_COLUMNS, ("надано", "знято"), strict=True):
        moved = _changed(
            conn,
            CARD_ARM.format(column=column),
            {"right": CORRECT_EXPORTED_DAY, "held": MANAGE_SYSTEM},
        )
        print(
            f"[МІГРАЦІЯ] Карток, де «{MANAGE_SYSTEM}» {word} особисто, "
            f"і так само «{CORRECT_EXPORTED_DAY}»: {moved}"
        )


def downgrade() -> None:
    conn = op.get_bind()

    management = _count(conn, COUNT_MANAGEMENT)
    print(
        f"[МІГРАЦІЯ] Корекцій керівництва, що стануть звичайними змінами без бригадира: "
        f"{management} (відмітки лишаються і йдуть у зведення)"
    )
    op.drop_index(UNIQUE_INDEX, table_name=TABLE)
    op.drop_constraint(SHAPE_CHECK, TABLE, type_="check")
    op.drop_column(TABLE, COLUMN)

    gone = _changed(
        conn,
        "DELETE FROM role_permissions WHERE permission_code = :right",
        {"right": CORRECT_EXPORTED_DAY},
    )
    print(f"[МІГРАЦІЯ] Записів прав у наборах видалено: {gone}")
    conn.execute(
        sa.text(
            "UPDATE workers SET "
            "granted_permissions = array_remove(granted_permissions, :right), "
            "revoked_permissions = array_remove(revoked_permissions, :right) "
            "WHERE granted_permissions && CAST(:rights AS varchar[]) "
            "OR revoked_permissions && CAST(:rights AS varchar[])"
        ),
        {"right": CORRECT_EXPORTED_DAY, "rights": [CORRECT_EXPORTED_DAY]},
    )
