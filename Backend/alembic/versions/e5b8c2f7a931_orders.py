"""The orders from Dnipro: the partner's post, the order and its rows, the stock

Revision ID: e5b8c2f7a931
Revises: c6e2a9d4f871
Create Date: 2026-10-02

Batch «У» (designed 02.10.2026), migration «У-M» -- the roles half and the
orders half in one file, because the owner's «сделать посаду и панель» is one
deliverable and nobody uses either half without the other.

The roles half («У-1»):

  * `roles.is_external` -- a bundle worn by somebody who is not staff: no
    attendance, no table, no roster, no TV. The rank ladder is the wrong word
    for that (rank 5 would pull a partner into the shift alerts he cannot
    mute), so it is a flag of its own. A builtin is never external: the seven
    builtins are the plant's own people, and an external builtin would take
    every one of its wearers off every floor list at once.
  * `assign_external_posts` -- seeded to «Програміст» alone, by code, the
    `f1b3c5e7a802` arm. Only its holder gives, edits or takes away an
    external post.
  * «Менеджер замовлень» (`order_manager`) and its own bundle `post_<id>`:
    rank 0, management (no attendance row), long session (password +
    Telegram from anywhere), a post base, external, the panel's one section
    `orders`, and two rights -- `access_control_panel` and `manage_orders`.

The orders half («У-2», «У-4», «У-6», «У-7»):

  * `production_orders` grows from a three-column stub into the order: the
    customer and his own number, who placed it and when, the due date, a
    note, the state (`placed`, `shipped`, `cancelled` -- «done» is read from
    the units, never stored), who shipped or cancelled it and why, the stock
    answer at placement and the «довеземо до» line. The stub's `active` is
    `placed` now.
  * `production_order_items` (one article per row), `production_order_revisions`
    (every correction as a diff) and `production_order_files` (the invoice,
    in the database like the catalogue media, 5 MiB at most).
  * `battery_units (order_id, current_stage)`, partial: the order's bar is
    one GROUP BY over it.
  * `production_settings.assembly_pick_mode` -- `both` until the owner says
    `order`.
  * `warehouse_settings`, a new singleton (the warehouse had no settings row
    to put a column on), holding `auto_spend_by_scan`, off. It is switched on
    by the director after an inventory count, never by a migration.
  * `material_transactions.order_id` and `unit_id`: an arrival booked for an
    order, and the pack a scan wrote a component off for.

Adoption-shaped like every table in the house: an order stub with statuses
typed in words, a role flag typed as text, an item table started by hand with
orphans, zeros and one article twice, a warehouse settings table with two
rows -- each repaired and printed, and only then the constraints.

**The downgrade is honest.** It counts the orders that lose their rows, files
and history, gives `placed` back its old word, removes the partner's post only
when nobody wears it (and says how many do when somebody does), and says
whether the switches it drops were on.

Every value is spelled out rather than imported from `core.*`
(`f1b3c5e7a802:61-63`).
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e5b8c2f7a931"
down_revision: str | None = "c6e2a9d4f871"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ROLES = "roles"
SPECS = "specializations"
ORDERS = "production_orders"
ITEMS = "production_order_items"
REVISIONS = "production_order_revisions"
FILES = "production_order_files"
UNITS = "battery_units"
PRODUCTION = "production_settings"
WAREHOUSE = "warehouse_settings"
TX = "material_transactions"

# --- the roles half -------------------------------------------------------
CK_EXTERNAL_BUILTIN = "ck_roles_external_not_builtin"
EXTERNAL_CHECK = "NOT (is_builtin AND is_external)"
YES_WORDS = ["true", "t", "1", "yes", "y", "так", "да"]
YES_ARRAY = "ARRAY[" + ", ".join(f"'{word}'" for word in YES_WORDS) + "]"

ASSIGN_EXTERNAL_POSTS = "assign_external_posts"
RIGHTS = [ASSIGN_EXTERNAL_POSTS]
BUILTIN_HOLDERS = ["programmer"]

BUILTIN_ARM = (
    "WITH added AS ("
    "INSERT INTO role_permissions (role_code, permission_code) "
    "SELECT r.code, p.code FROM roles r CROSS JOIN unnest(CAST(:rights AS text[])) AS p(code) "
    "WHERE r.code = ANY(CAST(:codes AS text[])) AND r.is_builtin "
    "ON CONFLICT DO NOTHING RETURNING role_code"
    ") SELECT count(DISTINCT role_code) FROM added"
)

POST = "order_manager"
POST_LABEL = "Менеджер замовлень"
POST_PREFIX = "post_"
POST_DISPLAY_BASE = 900
POST_RIGHTS = ["access_control_panel", "manage_orders"]
POST_SECTIONS = ["orders"]

# --- the orders half ------------------------------------------------------
STATUSES = ["placed", "shipped", "cancelled"]
STATUS_CHECK = "status IN ('placed', 'shipped', 'cancelled')"
SHIPPED_WORDS = ["shipped", "done", "closed", "completed", "finished"]
CANCELLED_WORDS = ["cancelled", "canceled", "declined", "rejected"]
STOCK_CHECK = "stock_status IN ('ok', 'short', 'unknown')"
SHIPPED_CHECK = "(status = 'shipped') = (shipped_at IS NOT NULL)"
CANCELLED_CHECK = "(status = 'cancelled') = (cancelled_at IS NOT NULL)"

CK_ORDER_STATUS = "ck_production_orders_status"
CK_ORDER_STOCK = "ck_production_orders_stock_status"
CK_ORDER_SHIPPED = "ck_production_orders_shipped_fields"
CK_ORDER_CANCELLED = "ck_production_orders_cancelled_fields"
FK_ORDER_PLACED_BY = "fk_production_orders_placed_by"

# name, type, server default (None = nullable, no default)
ORDER_COLUMNS = [
    ("external_number", "VARCHAR(40)", None),
    ("customer", "VARCHAR(120)", "''"),
    ("placed_by_id", "INTEGER", None),
    ("placed_by_name", "VARCHAR(120)", "''"),
    ("placed_at", "TIMESTAMP WITH TIME ZONE", "now()"),
    ("due_date", "DATE", None),
    ("note", "VARCHAR(1000)", "''"),
    ("shipped_at", "TIMESTAMP WITH TIME ZONE", None),
    ("shipped_by_name", "VARCHAR(120)", None),
    ("cancelled_at", "TIMESTAMP WITH TIME ZONE", None),
    ("cancelled_by_name", "VARCHAR(120)", None),
    ("cancel_reason", "VARCHAR(300)", None),
    ("stock_status", "VARCHAR(8)", "'unknown'"),
    ("stock_report", "JSONB", None),
    ("shortage_note", "VARCHAR(300)", None),
    ("shortage_eta", "DATE", None),
]

ITEM_QUANTITY_MAX = 100000
FK_ITEM_ORDER = "fk_production_order_items_order"
FK_ITEM_BATTERY = "fk_production_order_items_battery"
UQ_ITEM = "uq_production_order_items_order_battery"
CK_ITEM_QUANTITY = "ck_production_order_items_quantity"
ITEM_COLUMNS = [
    ("order_id", "INTEGER"),
    ("battery_id", "INTEGER"),
    ("quantity", "INTEGER"),
    ("position", "SMALLINT"),
]

FK_REVISION_ORDER = "fk_production_order_revisions_order"
FK_REVISION_BY = "fk_production_order_revisions_changed_by"
UQ_REVISION = "uq_production_order_revisions_order_revision"
CK_REVISION = "ck_production_order_revisions_revision"
REVISION_COLUMNS = [
    ("order_id", "INTEGER"),
    ("revision", "SMALLINT"),
    ("changed_by_id", "INTEGER"),
    ("changed_by_name", "VARCHAR(120)"),
    ("changed_at", "TIMESTAMP WITH TIME ZONE"),
    ("changes", "JSONB"),
    ("note", "VARCHAR(300)"),
]

FILE_MAX_BYTES = 5 * 1024 * 1024
FK_FILE_ORDER = "fk_production_order_files_order"
CK_FILE_KIND = "ck_production_order_files_kind"
CK_FILE_SIZE = "ck_production_order_files_size"
IX_FILE_ORDER = "ix_production_order_files_order"
FILE_KIND_CHECK = "kind IN ('invoice', 'other')"
FILE_SIZE_CHECK = f"size_bytes BETWEEN 1 AND {FILE_MAX_BYTES}"
FILE_COLUMNS = [
    ("order_id", "INTEGER"),
    ("kind", "VARCHAR(12)"),
    ("filename", "VARCHAR(160)"),
    ("content_type", "VARCHAR(80)"),
    ("size_bytes", "INTEGER"),
    ("sha256", "CHAR(64)"),
    ("data", "BYTEA"),
    ("uploaded_by_name", "VARCHAR(120)"),
    ("uploaded_at", "TIMESTAMP WITH TIME ZONE"),
]

IX_UNIT_ORDER = "ix_battery_units_order_stage"

PICK_COLUMN = "assembly_pick_mode"
CK_PICK = "ck_production_settings_pick_mode"
PICK_CHECK = "assembly_pick_mode IN ('both', 'order')"

CK_WAREHOUSE_SINGLETON = "ck_warehouse_settings_singleton"

FK_TX_ORDER = "fk_material_transactions_order"
FK_TX_UNIT = "fk_material_transactions_unit"
IX_TX_ORDER = "ix_material_transactions_order_id"
IX_TX_UNIT = "ix_material_transactions_unit_id"

# «У-5a», added in place while this file is unshipped: the assembly and the
# testing norms beside `norm` (soldering) and `norm_weld` (welding), so the
# norm clock counts down for everybody who scans. NULL is «не задана», the
# rule `ck_battery_configs_norm_weld` set for welding.
CONFIGS = "battery_configs"
STAGE_NORMS = [
    ("norm_assemble", "ck_battery_configs_norm_assemble", "збирання"),
    ("norm_test", "ck_battery_configs_norm_test", "ВТК"),
]


def _table_exists(conn, table: str) -> bool:
    return bool(conn.execute(sa.text("SELECT to_regclass(:t) IS NOT NULL"), {"t": table}).scalar())


def _column_type(conn, table: str, column: str) -> str | None:
    return conn.execute(
        sa.text(
            "SELECT data_type FROM information_schema.columns "
            "WHERE table_name = :t AND column_name = :c"
        ),
        {"t": table, "c": column},
    ).scalar()


def _drop_constraint(table: str, name: str) -> None:
    op.execute(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {name}")


def _count(conn, sql: str, params: dict | None = None) -> int:
    return int(conn.execute(sa.text(sql), params or {}).scalar_one())


def _changed(conn, sql: str, params: dict | None = None) -> int:
    return int(conn.execute(sa.text(sql), params or {}).rowcount or 0)


def _words(conn, sql: str, params: dict | None = None) -> list[str]:
    return [str(row[0]) for row in conn.execute(sa.text(sql), params or {})]


def _cast(table: str, name: str, kind: str) -> None:
    """A column somebody typed by hand, brought to the canon's type.

    Text is cut to the canon's length; everything else goes through text,
    which is how a person types it.
    """
    if kind.startswith(("VARCHAR", "CHAR")):
        length = int(kind[kind.index("(") + 1 : -1])
        op.execute(
            f"ALTER TABLE {table} ALTER COLUMN {name} TYPE {kind} "
            f"USING left({name}::text, {length})"
        )
    else:
        op.execute(
            f"ALTER TABLE {table} ALTER COLUMN {name} TYPE {kind} USING {name}::text::{kind}"
        )


def _adopt_ids(conn, table: str) -> None:
    """A key and a numbering for a table typed the way a person types one."""
    if _column_type(conn, table, "id") is None:
        op.execute(f"ALTER TABLE {table} ADD COLUMN id SERIAL PRIMARY KEY")
        return
    seq = f"{table}_id_seq"
    op.execute(f"CREATE SEQUENCE IF NOT EXISTS {seq} OWNED BY {table}.id")
    op.execute(f"SELECT setval('{seq}', greatest((SELECT max(id) FROM {table}), 1))")
    numbered = _changed(
        conn,
        f"UPDATE {table} SET id = nextval('{seq}') WHERE id IS NULL "
        f"OR ctid NOT IN (SELECT min(ctid) FROM {table} GROUP BY id)",
    )
    if numbered:
        print(
            f"[МІГРАЦІЯ] {table}: рядків без номера або з чужим номером перенумеровано: {numbered}"
        )
    op.execute(f"ALTER TABLE {table} ALTER COLUMN id SET DEFAULT nextval('{seq}')")
    op.execute(f"ALTER TABLE {table} ALTER COLUMN id SET NOT NULL")
    has_key = _count(
        conn,
        "SELECT count(*) FROM pg_constraint WHERE conrelid = CAST(:t AS regclass) "
        "AND contype = 'p'",
        {"t": table},
    )
    if not has_key:
        op.execute(f"ALTER TABLE {table} ADD PRIMARY KEY (id)")


def _adopt_columns(conn, table: str, columns: list[tuple[str, str]]) -> None:
    _adopt_ids(conn, table)
    for name, kind in columns:
        op.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {name} {kind}")
        _cast(table, name, kind)


def _new_table(conn, table: str, columns: list[tuple[str, str]], label: str) -> bool:
    """Create the table, or bring a hand-made one to the canon. True when it was there."""
    if not _table_exists(conn, table):
        op.execute(
            f"CREATE TABLE {table} (id SERIAL PRIMARY KEY, "
            + ", ".join(f"{name} {kind}" for name, kind in columns)
            + ")"
        )
        print(f"[МІГРАЦІЯ] Таблицю {label} створено")
        return False
    print(f"[МІГРАЦІЯ] Таблиця {table} уже є — приводимо її до канону")
    _adopt_columns(conn, table, columns)
    return True


# ==============================================================================
# upgrade
# ==============================================================================


def upgrade() -> None:
    conn = op.get_bind()
    _external_flag(conn)
    seeded = conn.execute(
        sa.text(BUILTIN_ARM), {"rights": RIGHTS, "codes": BUILTIN_HOLDERS}
    ).scalar()
    print(f"[МІГРАЦІЯ] Вбудованих наборів, що отримали «{ASSIGN_EXTERNAL_POSTS}»: {seeded}")
    _partner_post(conn)

    _orders(conn)
    _items(conn)
    _revisions(conn)
    _files(conn)
    op.execute(
        f"CREATE INDEX IF NOT EXISTS {IX_UNIT_ORDER} ON {UNITS} (order_id, current_stage) "
        "WHERE order_id IS NOT NULL"
    )
    _pick_mode(conn)
    _warehouse_settings(conn)
    _transactions(conn)
    _stage_norms(conn)


def _external_flag(conn) -> None:
    kind = _column_type(conn, ROLES, "is_external")
    if kind is None:
        op.execute(f"ALTER TABLE {ROLES} ADD COLUMN is_external BOOLEAN")
    elif kind != "boolean":
        # Somebody's own column, in words: «так» and «true» read as yes,
        # everything else as no -- the safe side for a flag that takes people
        # off the floor lists.
        op.execute(
            f"ALTER TABLE {ROLES} ALTER COLUMN is_external TYPE BOOLEAN USING "
            f"(lower(trim(is_external::text)) = ANY({YES_ARRAY}))"
        )
    op.execute(f"UPDATE {ROLES} SET is_external = false WHERE is_external IS NULL")
    builtins = _words(
        conn,
        f"UPDATE {ROLES} SET is_external = false WHERE is_builtin AND is_external RETURNING code",
    )
    if builtins:
        print(
            "[МІГРАЦІЯ] Вбудований набір не буває зовнішнім — позначку знято: "
            + ", ".join(sorted(builtins))
        )
    op.execute(f"ALTER TABLE {ROLES} ALTER COLUMN is_external SET DEFAULT false")
    op.execute(f"ALTER TABLE {ROLES} ALTER COLUMN is_external SET NOT NULL")
    _drop_constraint(ROLES, CK_EXTERNAL_BUILTIN)
    op.execute(f"ALTER TABLE {ROLES} ADD CONSTRAINT {CK_EXTERNAL_BUILTIN} CHECK ({EXTERNAL_CHECK})")
    external = _count(conn, f"SELECT count(*) FROM {ROLES} WHERE is_external")
    print(f"[МІГРАЦІЯ] Наборів прав, позначених як зовнішні, до посади «{POST_LABEL}»: {external}")


def _partner_post(conn) -> None:
    """«Менеджер замовлень» and its own bundle -- the `c7e3a1d9b620` idiom."""
    added = _changed(
        conn,
        f"INSERT INTO {SPECS} "
        "(code, label_uk, display_order, is_high_rate, is_retired, default_role_code) "
        f"VALUES (:code, :label, (SELECT coalesce(max(display_order), 0) + 1 FROM {SPECS}), "
        "false, false, 'worker') ON CONFLICT (code) DO NOTHING",
        {"code": POST, "label": POST_LABEL},
    )
    # Repair, then rely on it: a retired post cannot be assigned to anybody.
    restored = _changed(
        conn,
        f"UPDATE {SPECS} SET is_retired = false WHERE code = :code AND is_retired IS NOT false",
        {"code": POST},
    )
    print(f"[МІГРАЦІЯ] Посаду «{POST_LABEL}» додано: {added}, повернуто в ужиток: {restored}")

    spec = conn.execute(
        sa.text(f"SELECT id, display_order, default_role_code FROM {SPECS} WHERE code = :code"),
        {"code": POST},
    ).one()
    bundle = f"{POST_PREFIX}{spec.id}"
    created = _changed(
        conn,
        f"INSERT INTO {ROLES} (code, label_uk, rank, display_order, is_builtin, "
        "is_management, long_session, is_post_base, is_external, control_panel_sections) "
        "VALUES (:code, LEFT(:label, 60), 0, :place, false, true, true, true, true, "
        "CAST(:sections AS varchar[])) ON CONFLICT (code) DO NOTHING",
        {
            "code": bundle,
            "label": POST_LABEL,
            "place": POST_DISPLAY_BASE + (spec.display_order or 0),
            "sections": POST_SECTIONS,
        },
    )
    # The flags are what the post IS, so a bundle that was already there -- a
    # second run after a downgrade dropped the flag -- gets them again.
    # Sections are only filled where nobody chose any.
    conn.execute(
        sa.text(
            f"UPDATE {ROLES} SET rank = 0, is_management = true, long_session = true, "
            "is_post_base = true, is_external = true, "
            "control_panel_sections = coalesce(control_panel_sections, "
            "CAST(:sections AS varchar[])) WHERE code = :code"
        ),
        {"code": bundle, "sections": POST_SECTIONS},
    )
    rights = _changed(
        conn,
        "INSERT INTO role_permissions (role_code, permission_code) "
        "SELECT :code, p FROM unnest(CAST(:rights AS text[])) AS p ON CONFLICT DO NOTHING",
        {"code": bundle, "rights": POST_RIGHTS},
    )
    conn.execute(
        sa.text(f"UPDATE {SPECS} SET default_role_code = :code WHERE id = :id"),
        {"code": bundle, "id": spec.id},
    )
    print(
        f"[МІГРАЦІЯ] Набір прав посади «{POST_LABEL}» ({bundle}): створено {created}, "
        f"прав додано: {rights}"
    )


def _orders(conn) -> None:
    """The stub becomes the order: columns, the words of its state, then the rules."""
    for name, kind, default in ORDER_COLUMNS:
        existing = _column_type(conn, ORDERS, name)
        clause = f" DEFAULT {default}" if default is not None else ""
        if existing is None:
            op.execute(f"ALTER TABLE {ORDERS} ADD COLUMN {name} {kind}{clause}")
        else:
            _cast(ORDERS, name, kind)
            if default is not None:
                op.execute(f"ALTER TABLE {ORDERS} ALTER COLUMN {name} SET DEFAULT {default}")
        if default is not None:
            op.execute(f"UPDATE {ORDERS} SET {name} = {default} WHERE {name} IS NULL")
            op.execute(f"ALTER TABLE {ORDERS} ALTER COLUMN {name} SET NOT NULL")

    placed = _changed(conn, f"UPDATE {ORDERS} SET status = 'placed' WHERE status = 'active'")
    print(f"[МІГРАЦІЯ] Замовлень «active» записано як «placed»: {placed}")
    shipped = _changed(
        conn,
        f"UPDATE {ORDERS} SET status = 'shipped' WHERE lower(trim(status)) = "
        "ANY(CAST(:words AS text[])) AND status <> 'shipped'",
        {"words": SHIPPED_WORDS},
    )
    cancelled = _changed(
        conn,
        f"UPDATE {ORDERS} SET status = 'cancelled' WHERE lower(trim(status)) = "
        "ANY(CAST(:words AS text[])) AND status <> 'cancelled'",
        {"words": CANCELLED_WORDS},
    )
    print(
        f"[МІГРАЦІЯ] Стан замовлення словами переписано: відвантажено — {shipped}, "
        f"скасовано — {cancelled}"
    )
    unknown = _words(
        conn,
        f"UPDATE {ORDERS} o SET status = 'placed' FROM {ORDERS} old "
        "WHERE o.id = old.id AND (o.status IS NULL OR o.status <> ALL(CAST(:states AS text[]))) "
        "RETURNING coalesce(old.status, 'NULL')",
        {"states": STATUSES},
    )
    if unknown:
        print(
            "[МІГРАЦІЯ] Невідомий стан замовлення записано як «placed»: "
            + ", ".join(sorted(set(unknown)))
        )
    op.execute(f"ALTER TABLE {ORDERS} ALTER COLUMN status TYPE VARCHAR(12)")
    op.execute(f"ALTER TABLE {ORDERS} ALTER COLUMN status SET DEFAULT 'placed'")

    # A state and its date go together, both ways.
    dated = _changed(
        conn,
        f"UPDATE {ORDERS} SET shipped_at = placed_at WHERE status = 'shipped' "
        "AND shipped_at IS NULL",
    ) + _changed(
        conn,
        f"UPDATE {ORDERS} SET cancelled_at = placed_at WHERE status = 'cancelled' "
        "AND cancelled_at IS NULL",
    )
    print(f"[МІГРАЦІЯ] Відвантаженим і скасованим без дати поставлено дату розміщення: {dated}")
    undated = _changed(
        conn,
        f"UPDATE {ORDERS} SET shipped_at = NULL, shipped_by_name = NULL "
        "WHERE status <> 'shipped' AND shipped_at IS NOT NULL",
    ) + _changed(
        conn,
        f"UPDATE {ORDERS} SET cancelled_at = NULL, cancelled_by_name = NULL, "
        "cancel_reason = NULL WHERE status <> 'cancelled' AND cancelled_at IS NOT NULL",
    )
    if undated:
        print(f"[МІГРАЦІЯ] Дат відвантаження чи скасування, що суперечили стану, знято: {undated}")

    stock = _changed(
        conn,
        f"UPDATE {ORDERS} SET stock_status = 'unknown' "
        "WHERE stock_status NOT IN ('ok', 'short', 'unknown')",
    )
    if stock:
        print(f"[МІГРАЦІЯ] Невідома відповідь складу записана як «unknown»: {stock}")

    numbered = _changed(
        conn,
        f"UPDATE {ORDERS} o SET order_number = 'ORD-' || lpad(o.id::text, 5, '0') "
        "WHERE o.order_number IS NULL AND NOT EXISTS (SELECT 1 FROM "
        f"{ORDERS} t WHERE t.order_number = 'ORD-' || lpad(o.id::text, 5, '0'))",
    )
    print(f"[МІГРАЦІЯ] Замовленням без номера дано номер ORD-…: {numbered}")
    taken = _count(conn, f"SELECT count(*) FROM {ORDERS} WHERE order_number IS NULL")
    if taken:
        print(f"[МІГРАЦІЯ] Без номера залишено (номер ORD-… уже зайнятий іншим): {taken}")

    orphans = _changed(
        conn,
        f"UPDATE {ORDERS} SET placed_by_id = NULL WHERE placed_by_id IS NOT NULL "
        "AND placed_by_id NOT IN (SELECT id FROM workers)",
    )
    if orphans:
        print(f"[МІГРАЦІЯ] Замовлень, що посилалися на людину, якої немає: {orphans}")

    for name in (FK_ORDER_PLACED_BY, CK_ORDER_STATUS, CK_ORDER_STOCK, CK_ORDER_SHIPPED):
        _drop_constraint(ORDERS, name)
    _drop_constraint(ORDERS, CK_ORDER_CANCELLED)
    op.create_foreign_key(
        FK_ORDER_PLACED_BY, ORDERS, "workers", ["placed_by_id"], ["id"], ondelete="SET NULL"
    )
    op.execute(f"ALTER TABLE {ORDERS} ADD CONSTRAINT {CK_ORDER_STATUS} CHECK ({STATUS_CHECK})")
    op.execute(f"ALTER TABLE {ORDERS} ADD CONSTRAINT {CK_ORDER_STOCK} CHECK ({STOCK_CHECK})")
    op.execute(f"ALTER TABLE {ORDERS} ADD CONSTRAINT {CK_ORDER_SHIPPED} CHECK ({SHIPPED_CHECK})")
    op.execute(
        f"ALTER TABLE {ORDERS} ADD CONSTRAINT {CK_ORDER_CANCELLED} CHECK ({CANCELLED_CHECK})"
    )


def _items(conn) -> None:
    adopted = _new_table(conn, ITEMS, ITEM_COLUMNS, "позицій замовлень")
    if adopted:
        homeless = _changed(
            conn,
            f"DELETE FROM {ITEMS} WHERE order_id IS NULL "
            f"OR order_id NOT IN (SELECT id FROM {ORDERS})",
        )
        print(f"[МІГРАЦІЯ] Позицій без свого замовлення видалено: {homeless}")
        nameless = _changed(
            conn,
            f"DELETE FROM {ITEMS} WHERE battery_id IS NULL "
            "OR battery_id NOT IN (SELECT id FROM battery_configs)",
        )
        print(f"[МІГРАЦІЯ] Позицій без картки виробу видалено: {nameless}")
        empty = _changed(conn, f"DELETE FROM {ITEMS} WHERE quantity IS NULL OR quantity < 1")
        print(f"[МІГРАЦІЯ] Позицій без кількості видалено: {empty}")
        # One article twice in one order is one line ordered in two goes:
        # the quantities add up, the first line keeps them.
        merged = _changed(
            conn,
            f"WITH sums AS (SELECT min(id) AS keep, order_id, battery_id, "
            f"sum(quantity::bigint) AS total FROM {ITEMS} GROUP BY order_id, battery_id "
            f"HAVING count(*) > 1), "
            f"gone AS (DELETE FROM {ITEMS} i USING sums s WHERE i.order_id = s.order_id "
            "AND i.battery_id = s.battery_id AND i.id <> s.keep RETURNING i.id) "
            f"UPDATE {ITEMS} i SET quantity = least(s.total, {ITEM_QUANTITY_MAX}) FROM sums s "
            "WHERE i.id = s.keep",
        )
        print(
            f"[МІГРАЦІЯ] Виріб двічі в одному замовленні — рядки злито, кількість додано: {merged}"
        )
        clamped = _changed(
            conn,
            f"UPDATE {ITEMS} SET quantity = {ITEM_QUANTITY_MAX} "
            f"WHERE quantity > {ITEM_QUANTITY_MAX}",
        )
        if clamped:
            print(f"[МІГРАЦІЯ] Кількість понад {ITEM_QUANTITY_MAX} зменшено до межі: {clamped}")
        op.execute(
            f"UPDATE {ITEMS} i SET position = n.pos FROM (SELECT id, "
            "(row_number() OVER (PARTITION BY order_id ORDER BY position NULLS LAST, id) - 1) "
            f"AS pos FROM {ITEMS}) n WHERE i.id = n.id AND i.position IS DISTINCT FROM n.pos"
        )

    for name in ("order_id", "battery_id", "quantity", "position"):
        op.execute(f"ALTER TABLE {ITEMS} ALTER COLUMN {name} SET NOT NULL")
    op.execute(f"ALTER TABLE {ITEMS} ALTER COLUMN position SET DEFAULT 0")
    for name in (FK_ITEM_ORDER, FK_ITEM_BATTERY, UQ_ITEM, CK_ITEM_QUANTITY):
        _drop_constraint(ITEMS, name)
    op.create_foreign_key(FK_ITEM_ORDER, ITEMS, ORDERS, ["order_id"], ["id"], ondelete="CASCADE")
    op.create_foreign_key(
        FK_ITEM_BATTERY, ITEMS, "battery_configs", ["battery_id"], ["id"], ondelete="RESTRICT"
    )
    op.create_unique_constraint(UQ_ITEM, ITEMS, ["order_id", "battery_id"])
    op.execute(
        f"ALTER TABLE {ITEMS} ADD CONSTRAINT {CK_ITEM_QUANTITY} "
        f"CHECK (quantity BETWEEN 1 AND {ITEM_QUANTITY_MAX})"
    )


def _revisions(conn) -> None:
    adopted = _new_table(conn, REVISIONS, REVISION_COLUMNS, "змін замовлень")
    if adopted:
        homeless = _changed(
            conn,
            f"DELETE FROM {REVISIONS} WHERE order_id IS NULL "
            f"OR order_id NOT IN (SELECT id FROM {ORDERS})",
        )
        print(f"[МІГРАЦІЯ] Змін без свого замовлення видалено: {homeless}")
        op.execute(f"UPDATE {REVISIONS} SET changed_at = now() WHERE changed_at IS NULL")
        renumbered = _changed(
            conn,
            f"UPDATE {REVISIONS} r SET revision = n.rev FROM (SELECT id, "
            "(row_number() OVER (PARTITION BY order_id ORDER BY revision NULLS LAST, "
            f"changed_at, id) - 1) AS rev FROM {REVISIONS}) n "
            "WHERE r.id = n.id AND r.revision IS DISTINCT FROM n.rev",
        )
        print(f"[МІГРАЦІЯ] Змін замовлень перенумеровано по порядку: {renumbered}")
        _changed(
            conn,
            f"UPDATE {REVISIONS} SET changed_by_id = NULL WHERE changed_by_id IS NOT NULL "
            "AND changed_by_id NOT IN (SELECT id FROM workers)",
        )

    op.execute(f"UPDATE {REVISIONS} SET changed_by_name = '' WHERE changed_by_name IS NULL")
    op.execute(f"UPDATE {REVISIONS} SET changes = '[]'::jsonb WHERE changes IS NULL")
    for name in ("order_id", "revision", "changed_by_name", "changed_at", "changes"):
        op.execute(f"ALTER TABLE {REVISIONS} ALTER COLUMN {name} SET NOT NULL")
    op.execute(f"ALTER TABLE {REVISIONS} ALTER COLUMN changed_by_name SET DEFAULT ''")
    op.execute(f"ALTER TABLE {REVISIONS} ALTER COLUMN changed_at SET DEFAULT now()")
    op.execute(f"ALTER TABLE {REVISIONS} ALTER COLUMN changes SET DEFAULT '[]'::jsonb")
    for name in (FK_REVISION_ORDER, FK_REVISION_BY, UQ_REVISION, CK_REVISION):
        _drop_constraint(REVISIONS, name)
    op.create_foreign_key(
        FK_REVISION_ORDER, REVISIONS, ORDERS, ["order_id"], ["id"], ondelete="CASCADE"
    )
    op.create_foreign_key(
        FK_REVISION_BY, REVISIONS, "workers", ["changed_by_id"], ["id"], ondelete="SET NULL"
    )
    op.create_unique_constraint(UQ_REVISION, REVISIONS, ["order_id", "revision"])
    op.execute(f"ALTER TABLE {REVISIONS} ADD CONSTRAINT {CK_REVISION} CHECK (revision >= 0)")


def _files(conn) -> None:
    adopted = _new_table(conn, FILES, FILE_COLUMNS, "файлів замовлень")
    if adopted:
        homeless = _changed(
            conn,
            f"DELETE FROM {FILES} WHERE order_id IS NULL "
            f"OR order_id NOT IN (SELECT id FROM {ORDERS})",
        )
        print(f"[МІГРАЦІЯ] Файлів без свого замовлення видалено: {homeless}")
        blank = _changed(conn, f"DELETE FROM {FILES} WHERE data IS NULL OR octet_length(data) = 0")
        print(f"[МІГРАЦІЯ] Файлів без вмісту видалено: {blank}")
        heavy = _words(
            conn,
            f"DELETE FROM {FILES} WHERE octet_length(data) > {FILE_MAX_BYTES} "
            "RETURNING coalesce(filename, id::text)",
        )
        if heavy:
            print(
                "[МІГРАЦІЯ] Файли понад 5 МБ видалено — завантажте їх стиснутими: "
                + ", ".join(sorted(heavy))
            )
        # The size and the digest are read from the bytes, whatever was typed.
        op.execute(
            f"UPDATE {FILES} SET size_bytes = octet_length(data), "
            "sha256 = encode(sha256(data), 'hex')"
        )
        kinds = _changed(
            conn,
            f"UPDATE {FILES} SET kind = 'other' WHERE kind IS NULL "
            "OR kind NOT IN ('invoice', 'other')",
        )
        print(f"[МІГРАЦІЯ] Файлів невідомого виду записано як «інший»: {kinds}")
        op.execute(f"UPDATE {FILES} SET filename = 'file-' || id WHERE coalesce(filename, '') = ''")
        op.execute(
            f"UPDATE {FILES} SET content_type = 'application/octet-stream' "
            "WHERE coalesce(content_type, '') = ''"
        )
        op.execute(f"UPDATE {FILES} SET uploaded_at = now() WHERE uploaded_at IS NULL")

    op.execute(f"UPDATE {FILES} SET uploaded_by_name = '' WHERE uploaded_by_name IS NULL")
    for name in (
        "order_id",
        "kind",
        "filename",
        "content_type",
        "size_bytes",
        "sha256",
        "data",
        "uploaded_by_name",
        "uploaded_at",
    ):
        op.execute(f"ALTER TABLE {FILES} ALTER COLUMN {name} SET NOT NULL")
    op.execute(f"ALTER TABLE {FILES} ALTER COLUMN uploaded_by_name SET DEFAULT ''")
    op.execute(f"ALTER TABLE {FILES} ALTER COLUMN uploaded_at SET DEFAULT now()")
    for name in (FK_FILE_ORDER, CK_FILE_KIND, CK_FILE_SIZE):
        _drop_constraint(FILES, name)
    op.create_foreign_key(FK_FILE_ORDER, FILES, ORDERS, ["order_id"], ["id"], ondelete="CASCADE")
    op.execute(f"ALTER TABLE {FILES} ADD CONSTRAINT {CK_FILE_KIND} CHECK ({FILE_KIND_CHECK})")
    op.execute(f"ALTER TABLE {FILES} ADD CONSTRAINT {CK_FILE_SIZE} CHECK ({FILE_SIZE_CHECK})")
    op.execute(f"CREATE INDEX IF NOT EXISTS {IX_FILE_ORDER} ON {FILES} (order_id)")


def _pick_mode(conn) -> None:
    kind = _column_type(conn, PRODUCTION, PICK_COLUMN)
    if kind is None:
        op.execute(f"ALTER TABLE {PRODUCTION} ADD COLUMN {PICK_COLUMN} VARCHAR(8) DEFAULT 'both'")
    else:
        _cast(PRODUCTION, PICK_COLUMN, "VARCHAR(8)")
    # «both» is the floor the plant ran on; «order» is the owner's word, said
    # on the settings card, never inferred from what somebody typed here.
    repaired = _changed(
        conn,
        f"UPDATE {PRODUCTION} SET {PICK_COLUMN} = 'both' "
        f"WHERE {PICK_COLUMN} IS NULL OR {PICK_COLUMN} NOT IN ('both', 'order')",
    )
    print(
        "[МІГРАЦІЯ] Режим вибору на збиранні — «за замовленням і за виробом»; "
        f"виправлено: {repaired}"
    )
    op.execute(f"ALTER TABLE {PRODUCTION} ALTER COLUMN {PICK_COLUMN} SET DEFAULT 'both'")
    op.execute(f"ALTER TABLE {PRODUCTION} ALTER COLUMN {PICK_COLUMN} SET NOT NULL")
    _drop_constraint(PRODUCTION, CK_PICK)
    op.execute(f"ALTER TABLE {PRODUCTION} ADD CONSTRAINT {CK_PICK} CHECK ({PICK_CHECK})")


def _warehouse_settings(conn) -> None:
    if not _table_exists(conn, WAREHOUSE):
        op.execute(
            f"CREATE TABLE {WAREHOUSE} (id INTEGER PRIMARY KEY, "
            "auto_spend_by_scan BOOLEAN NOT NULL DEFAULT false, "
            "updated_at TIMESTAMP WITH TIME ZONE DEFAULT now(), "
            f"CONSTRAINT {CK_WAREHOUSE_SINGLETON} CHECK (id = 1))"
        )
        op.execute(f"INSERT INTO {WAREHOUSE} (id) VALUES (1)")
        print("[МІГРАЦІЯ] Налаштування складу створено: списання за сканами вимкнено")
        return

    print(f"[МІГРАЦІЯ] Таблиця {WAREHOUSE} уже є — приводимо її до канону")
    if _column_type(conn, WAREHOUSE, "id") is None:
        op.execute(f"ALTER TABLE {WAREHOUSE} ADD COLUMN id INTEGER")
    else:
        op.execute(f"ALTER TABLE {WAREHOUSE} ALTER COLUMN id TYPE INTEGER USING id::text::integer")
    op.execute(f"ALTER TABLE {WAREHOUSE} ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ")
    flag = _column_type(conn, WAREHOUSE, "auto_spend_by_scan")
    if flag is None:
        op.execute(f"ALTER TABLE {WAREHOUSE} ADD COLUMN auto_spend_by_scan BOOLEAN")
    elif flag != "boolean":
        op.execute(
            f"ALTER TABLE {WAREHOUSE} ALTER COLUMN auto_spend_by_scan TYPE BOOLEAN USING "
            f"(lower(trim(auto_spend_by_scan::text)) = ANY({YES_ARRAY}))"
        )
    # One row, and it is row 1: the lowest one a person typed is kept.
    extra = _changed(
        conn,
        f"DELETE FROM {WAREHOUSE} WHERE ctid <> (SELECT ctid FROM {WAREHOUSE} "
        "ORDER BY id NULLS LAST LIMIT 1)",
    )
    if extra:
        print(f"[МІГРАЦІЯ] Зайвих рядків налаштувань складу видалено: {extra}")
    op.execute(f"UPDATE {WAREHOUSE} SET id = 1")
    op.execute(
        f"INSERT INTO {WAREHOUSE} (id) SELECT 1 WHERE NOT EXISTS (SELECT 1 FROM {WAREHOUSE})"
    )
    # The switch is the director's, after an inventory count: whatever was
    # typed into a hand-made table does not switch the write-offs on.
    switched = _changed(
        conn,
        f"UPDATE {WAREHOUSE} SET auto_spend_by_scan = false "
        "WHERE auto_spend_by_scan IS DISTINCT FROM false",
    )
    if switched:
        print(
            "[МІГРАЦІЯ] Списання за сканами вимкнено — його вмикає директор на «Склад» "
            "після інвентаризації"
        )
    op.execute(f"ALTER TABLE {WAREHOUSE} ALTER COLUMN id SET NOT NULL")
    op.execute(f"ALTER TABLE {WAREHOUSE} ALTER COLUMN auto_spend_by_scan SET DEFAULT false")
    op.execute(f"ALTER TABLE {WAREHOUSE} ALTER COLUMN auto_spend_by_scan SET NOT NULL")
    op.execute(f"ALTER TABLE {WAREHOUSE} ALTER COLUMN updated_at SET DEFAULT now()")
    has_key = _count(
        conn,
        "SELECT count(*) FROM pg_constraint WHERE conrelid = CAST(:t AS regclass) "
        "AND contype = 'p'",
        {"t": WAREHOUSE},
    )
    if not has_key:
        op.execute(f"ALTER TABLE {WAREHOUSE} ADD PRIMARY KEY (id)")
    _drop_constraint(WAREHOUSE, CK_WAREHOUSE_SINGLETON)
    op.execute(f"ALTER TABLE {WAREHOUSE} ADD CONSTRAINT {CK_WAREHOUSE_SINGLETON} CHECK (id = 1)")


def _transactions(conn) -> None:
    for column, target, fk, index, label in (
        ("order_id", ORDERS, FK_TX_ORDER, IX_TX_ORDER, "замовлення"),
        ("unit_id", UNITS, FK_TX_UNIT, IX_TX_UNIT, "виріб"),
    ):
        kind = _column_type(conn, TX, column)
        if kind is None:
            op.execute(f"ALTER TABLE {TX} ADD COLUMN {column} INTEGER")
        elif kind != "integer":
            unreadable = _count(
                conn,
                f"SELECT count(*) FROM {TX} WHERE {column} IS NOT NULL "
                f"AND {column}::text !~ '^[0-9]{{1,9}}$'",
            )
            op.execute(
                f"ALTER TABLE {TX} ALTER COLUMN {column} TYPE INTEGER USING "
                f"CASE WHEN {column}::text ~ '^[0-9]{{1,9}}$' THEN {column}::text::integer END"
            )
            if unreadable:
                print(
                    f"[МІГРАЦІЯ] Складських рухів, де {label} записано не числом — "
                    f"посилання знято: {unreadable}"
                )
        orphans = _changed(
            conn,
            f"UPDATE {TX} SET {column} = NULL WHERE {column} IS NOT NULL "
            f"AND {column} NOT IN (SELECT id FROM {target})",
        )
        if orphans:
            print(f"[МІГРАЦІЯ] Складських рухів, що посилалися на {label}, якого немає: {orphans}")
        _drop_constraint(TX, fk)
        op.create_foreign_key(fk, TX, target, [column], ["id"], ondelete="SET NULL")
        op.execute(
            f"CREATE INDEX IF NOT EXISTS {index} ON {TX} ({column}) WHERE {column} IS NOT NULL"
        )


def _stage_norms(conn) -> None:
    """Two more norms on the card, empty until the director types them."""
    for column, check, label in STAGE_NORMS:
        kind = _column_type(conn, CONFIGS, column)
        if kind is None:
            op.execute(f"ALTER TABLE {CONFIGS} ADD COLUMN {column} INTEGER")
        elif kind != "integer":
            op.execute(
                f"ALTER TABLE {CONFIGS} ALTER COLUMN {column} TYPE INTEGER USING "
                f"CASE WHEN trim({column}::text) ~ '^[0-9]{{1,9}}$' "
                f"THEN trim({column}::text)::integer END"
            )
        # A zero or a negative norm is a norm nobody stands behind: «не задана».
        cleared = _changed(
            conn,
            f"UPDATE {CONFIGS} SET {column} = NULL WHERE {column} IS NOT NULL AND {column} <= 0",
        )
        if cleared:
            print(f"[МІГРАЦІЯ] Норм {label}, що не були більші за нуль, знято: {cleared}")
        _drop_constraint(CONFIGS, check)
        op.execute(
            f"ALTER TABLE {CONFIGS} ADD CONSTRAINT {check} CHECK ({column} IS NULL OR {column} > 0)"
        )
        print(f"[МІГРАЦІЯ] Норма {label} на картці батареї — порожня, доки її не введуть")


# ==============================================================================
# downgrade
# ==============================================================================


def downgrade() -> None:
    conn = op.get_bind()

    for column, check, label in STAGE_NORMS:
        if _column_type(conn, CONFIGS, column) is not None:
            typed = _count(conn, f"SELECT count(*) FROM {CONFIGS} WHERE {column} IS NOT NULL")
            print(f"[МІГРАЦІЯ] Норм {label}, введених на картках, буде втрачено: {typed}")
        _drop_constraint(CONFIGS, check)
        op.execute(f"ALTER TABLE {CONFIGS} DROP COLUMN IF EXISTS {column}")

    for column, fk, index, label in (
        ("order_id", FK_TX_ORDER, IX_TX_ORDER, "замовлень"),
        ("unit_id", FK_TX_UNIT, IX_TX_UNIT, "виробів"),
    ):
        if _column_type(conn, TX, column) is not None:
            linked = _count(conn, f"SELECT count(*) FROM {TX} WHERE {column} IS NOT NULL")
            print(f"[МІГРАЦІЯ] Прив'язок складських рухів до {label} буде втрачено: {linked}")
        _drop_constraint(TX, fk)
        op.execute(f"DROP INDEX IF EXISTS {index}")
        op.execute(f"ALTER TABLE {TX} DROP COLUMN IF EXISTS {column}")

    if _table_exists(conn, WAREHOUSE):
        on = _count(conn, f"SELECT count(*) FROM {WAREHOUSE} WHERE auto_spend_by_scan")
        if on:
            print(
                "[МІГРАЦІЯ] Списання за сканами було увімкнено — у старій версії склад "
                "знову списує книга бригадира"
            )
        op.execute(f"DROP TABLE {WAREHOUSE}")

    if _column_type(conn, PRODUCTION, PICK_COLUMN) is not None:
        only_orders = _count(
            conn, f"SELECT count(*) FROM {PRODUCTION} WHERE {PICK_COLUMN} = 'order'"
        )
        if only_orders:
            print(
                "[МІГРАЦІЯ] Збирання працювало лише за замовленнями — у старій версії "
                "виріб знову вибирають зі списку"
            )
    _drop_constraint(PRODUCTION, CK_PICK)
    op.execute(f"ALTER TABLE {PRODUCTION} DROP COLUMN IF EXISTS {PICK_COLUMN}")
    op.execute(f"DROP INDEX IF EXISTS {IX_UNIT_ORDER}")

    present = [t for t in (ITEMS, REVISIONS, FILES) if _table_exists(conn, t)]
    lost = {t: _count(conn, f"SELECT count(*) FROM {t}") for t in present}
    touched = 0
    if present:
        touched = _count(
            conn,
            f"SELECT count(*) FROM {ORDERS} o WHERE "
            + " OR ".join(f"EXISTS (SELECT 1 FROM {t} x WHERE x.order_id = o.id)" for t in present),
        )
    print(
        f"[МІГРАЦІЯ] Замовлень, чиї позиції, зміни й файли буде втрачено: {touched} "
        f"(позицій: {lost.get(ITEMS, 0)}, змін: {lost.get(REVISIONS, 0)}, "
        f"файлів: {lost.get(FILES, 0)})"
    )
    op.execute(f"DROP TABLE IF EXISTS {FILES}")
    op.execute(f"DROP TABLE IF EXISTS {REVISIONS}")
    op.execute(f"DROP TABLE IF EXISTS {ITEMS}")

    described = _count(
        conn,
        f"SELECT count(*) FROM {ORDERS} WHERE customer <> '' OR external_number IS NOT NULL "
        "OR due_date IS NOT NULL OR note <> '' OR shipped_at IS NOT NULL "
        "OR cancelled_at IS NOT NULL",
    )
    print(
        f"[МІГРАЦІЯ] Замовлень, чиїх замовника, термін і історію стану буде втрачено: {described}"
    )
    for name in (
        CK_ORDER_STATUS,
        CK_ORDER_STOCK,
        CK_ORDER_SHIPPED,
        CK_ORDER_CANCELLED,
        FK_ORDER_PLACED_BY,
    ):
        _drop_constraint(ORDERS, name)
    back = _changed(conn, f"UPDATE {ORDERS} SET status = 'active' WHERE status = 'placed'")
    print(f"[МІГРАЦІЯ] Замовлень «placed» повернуто в «active»: {back}")
    op.execute(f"ALTER TABLE {ORDERS} ALTER COLUMN status TYPE VARCHAR")
    op.execute(f"ALTER TABLE {ORDERS} ALTER COLUMN status SET DEFAULT 'active'")
    for name, _kind, _default in ORDER_COLUMNS:
        op.execute(f"ALTER TABLE {ORDERS} DROP COLUMN IF EXISTS {name}")

    _partner_post_down(conn)

    conn.execute(
        sa.text("DELETE FROM role_permissions WHERE permission_code = :right"),
        {"right": ASSIGN_EXTERNAL_POSTS},
    )
    conn.execute(
        sa.text(
            "UPDATE workers SET "
            "granted_permissions = array_remove(granted_permissions, :right), "
            "revoked_permissions = array_remove(revoked_permissions, :right) "
            "WHERE granted_permissions && CAST(:rights AS varchar[]) "
            "OR revoked_permissions && CAST(:rights AS varchar[])"
        ),
        {"right": ASSIGN_EXTERNAL_POSTS, "rights": RIGHTS},
    )

    if _column_type(conn, ROLES, "is_external") is not None:
        external = _count(conn, f"SELECT count(*) FROM {ROLES} WHERE is_external")
        print(f"[МІГРАЦІЯ] Наборів зовнішніх партнерів, що стануть звичайними: {external}")
    _drop_constraint(ROLES, CK_EXTERNAL_BUILTIN)
    op.execute(f"ALTER TABLE {ROLES} DROP COLUMN IF EXISTS is_external")


def _partner_post_down(conn) -> None:
    """The post goes only when nobody wears it -- a wearer would lose his bundle."""
    spec = conn.execute(
        sa.text(f"SELECT default_role_code FROM {SPECS} WHERE code = :code"), {"code": POST}
    ).first()
    if spec is None:
        return
    bundle = spec.default_role_code
    wearers = _count(
        conn,
        "SELECT count(*) FROM workers WHERE specialization = :post OR system_role = :bundle",
        {"post": POST, "bundle": bundle},
    )
    if wearers:
        print(
            f"[МІГРАЦІЯ] Посаду «{POST_LABEL}» залишено — її носять: {wearers}; "
            "у старій версії вони знову в списках цеху й на табло"
        )
        return
    conn.execute(sa.text(f"DELETE FROM {SPECS} WHERE code = :code"), {"code": POST})
    conn.execute(
        sa.text(f"DELETE FROM {ROLES} WHERE code = :code AND is_post_base AND NOT is_builtin"),
        {"code": bundle},
    )
    print(f"[МІГРАЦІЯ] Посаду «{POST_LABEL}» і її набір прав прибрано — їх ніхто не носив")
