"""The shop floor, scanned: units, tables, bindings, scans, and the serial sequence

Revision ID: a3f7d1c5e982
Revises: e3a9f6c1b724
Create Date: 2026-09-11

Batch «З» (redesigned 11.09.2026). Every battery gets a ten-digit serial and a
QR label at the assembly station, every station after it scans that label, and
a worker is credited by standing at a table he bound with his own phone. The
foreman's typed output in `work_logs` is not touched: this runs beside it until
the two agree.

**Five tables, one sequence, two columns.** `production_settings` (the current
article, one row), `workplaces` (the tables and their QR codes),
`workplace_bindings` (who stands where), `battery_units` (one row per physical
pack) and `stage_events` (one row per scan, append-only and RESTRICT — a scan
is a fact about a physical object, and deleting the object may not erase it).
`battery_unit_serial_seq` is the first sequence in this schema: two assembly
stations minting at once would collide on a Python max+1, and a sequence burns
a number on rollback rather than handing it out twice, which is right for a
serial. It is bounded at 999 999 999 because the serial is nine digits plus a
check digit, and NO CYCLE because a serial is never reused. The minting service
calls `nextval` itself; no column defaults to it. `payroll_settings` gains the
piece-bonus switch (off) and its threshold (105 % of norm).

**Repair, then constrain (invariant 10).** All five tables are new, so the
damage worth rehearsing is somebody having built three of them by hand ahead of
the deploy — the three a person could plausibly fill in with psql:

* `production_settings` — a second row is dropped (and named in the log) before
  the singleton CHECK, a current battery pointing at no card is emptied before
  the foreign key, and row 1 is seeded ON CONFLICT DO NOTHING.
* `workplaces` — a code that is not a slug is transliterated with the table
  f3b8d2c6a917 froze (copied, not imported), lower-cased, stripped to
  [0-9a-z_], cut to 16 and de-duplicated with a numeric suffix, before the
  CHECK and the unique. Never deleted: the label keeps what the person typed
  (cut to 80 only with the whole text in the log), and each renamed code is
  printed, because the sticker on the table has to be reprinted for it.
* `battery_units` — a serial of fewer than ten digits is padded with zeros (its
  number does not change, only its width). A serial that is not digits, whose
  last digit is not the Luhn digit of the other nine (every station refuses
  it, so the pack could never be scanned), or that a lower id already holds,
  is re-minted from the sequence with the old text in the log and a reprint
  asked for. The sequence is set past the highest `serial / 10` that stays,
  so the next pack cannot land on a hand-made one. An order or a creator
  naming nothing is emptied (both are SET NULL anyway). A pack whose card is
  missing or names nothing is the one thing refused rather than repaired: the
  card cannot be guessed and the pack cannot be dropped, so the deploy stops
  with every such pack named and nothing applied.

Each adopted table is also given the `id` the rest relies on: a primary key on
`id` (a NULL or repeated id renumbered past the highest first), and a sequence
default set past the ids typed in by hand.

`workplace_bindings` and `stage_events` are created plainly, with no adoption
path: a binding and a scan can only be written by the application this
migration ships, so a hand-made one is not a shape anybody can arrive with.

**Two rights, seeded in two arms, each with its count in the log.**
`view_production` and `manage_production` are new capabilities, not a split of
an existing one — nothing could see or run a scan before this file — so the
seed follows the org chart, not a capability, and there is no personal-overlay
arm: nobody could hold a piece of either right yesterday, so nobody can lose
one today (the reason e3a9f6c1b724 needed arms 4 and 5 does not arise).

1. The four builtin bundles that run the floor — «Директор», «Програміст»,
   «Керівник зміни», «Бригадир» — by code, and only while the row is still
   `is_builtin`, exactly as e3a9f6c1b724 guards it. Not «Старший», whose
   bundle is a line worker with a login, and not «HR-Менеджер» or «Працівник».
2. Every post's base bundle that holds `access_control_panel`, or holds
   `submit_reports` together with `view_all_logs` — the «Д1» clones of the
   bundles in arm 1 that people actually wear. A senior's clone holds
   `submit_reports` without `view_all_logs` and is passed over on purpose.

A bundle the director invented is his, and this migration does not reach into
it: `manage_system` implies neither right, as it did not imply `manage_posts`.

**One label kind.** `unit_qr` («Етикетка виробу»), position 5 (4 is `box`),
pointing at the `spec` printer, switched on or not — the 58x40 roll, the only
one with room for a module grid beside three text lines. On a plant without
it: an active printer before an inactive one, among them the one carrying the
highest-placed label kind, then the lowest id (UNIT_QR_PRINTER_PICK). No row
at all when the plant has no printers: the registry then falls back to
`BUILTIN_LABEL_KINDS`, which carries the same entry.

Every value is spelled out rather than imported from `core.*`: a migration has
to reproduce 11 September 2026 forever, and an import reproduces whatever the
application says next year.
"""

import re
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a3f7d1c5e982"
down_revision: str | None = "e3a9f6c1b724"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

VIEW_PRODUCTION = "view_production"
MANAGE_PRODUCTION = "manage_production"
RIGHTS = [VIEW_PRODUCTION, MANAGE_PRODUCTION]

# The builtin bundles that ship with both rights, in the order «Системні ролі»
# lists them. test_production_schema.py holds this list against BUILTIN_ROLES.
BUILTIN_HOLDERS = ["super_admin", "programmer", "shift_lead", "sub_admin"]

SERIAL_SEQUENCE = "battery_unit_serial_seq"
SERIAL_BODY_MAX = 999_999_999

STATION_KINDS = ("assembly", "welding", "soldering", "testing")
UNIT_STAGES = ("assembled", "welded", "soldered", "ready", "defect", "scrapped")

UNIT_QR = "unit_qr"
UNIT_QR_LABEL = "Етикетка виробу"
UNIT_QR_POSITION = 5
UNIT_QR_PRINTER = "spec"
# The machine unit_qr goes to, in this order: the printer coded :spec, active
# or not (the plan names it outright, and a switched-off roll is switched back
# on, not replaced); otherwise an active printer before an inactive one; among
# those, the one carrying the highest-placed label kind; then the lowest id.
# No row when `printers` is empty. Text so test_production_schema.py can run
# it against printers of its own.
UNIT_QR_PRINTER_PICK = (
    "SELECT p.code FROM printers p "
    "ORDER BY (p.code = :spec) DESC, p.is_active DESC, "
    "(SELECT max(k.position) FROM label_kinds k WHERE k.printer_code = p.code) "
    "DESC NULLS LAST, p.id "
    "LIMIT 1"
)

# Kept as text so the test suite can run an arm against rows it seeded itself
# (test_production_schema.py), which is the only way to show arm 2 reaching a
# post clone without building a whole plant.
BUILTIN_ARM = (
    "WITH added AS ("
    "INSERT INTO role_permissions (role_code, permission_code) "
    "SELECT r.code, p.code FROM roles r CROSS JOIN unnest(CAST(:rights AS text[])) AS p(code) "
    "WHERE r.code = ANY(CAST(:codes AS text[])) AND r.is_builtin "
    "ON CONFLICT DO NOTHING RETURNING role_code"
    ") SELECT count(DISTINCT role_code) FROM added"
)
POST_ARM = (
    "WITH added AS ("
    "INSERT INTO role_permissions (role_code, permission_code) "
    "SELECT r.code, p.code FROM roles r CROSS JOIN unnest(CAST(:rights AS text[])) AS p(code) "
    "WHERE r.is_post_base AND ("
    "EXISTS (SELECT 1 FROM role_permissions a WHERE a.role_code = r.code "
    "AND a.permission_code = 'access_control_panel') "
    "OR (EXISTS (SELECT 1 FROM role_permissions s WHERE s.role_code = r.code "
    "AND s.permission_code = 'submit_reports') "
    "AND EXISTS (SELECT 1 FROM role_permissions v WHERE v.role_code = r.code "
    "AND v.permission_code = 'view_all_logs'))"
    ") ON CONFLICT DO NOTHING RETURNING role_code"
    ") SELECT count(DISTINCT role_code) FROM added"
)

# Frozen transliteration, copied from f3b8d2c6a917 rather than imported from
# it (a migration module is not importable, and this one must keep producing
# the same slug if that file is ever edited). Ukrainian first, the
# Russian-only letters after.
TRANSLIT = {
    "а": "a",
    "б": "b",
    "в": "v",
    "г": "h",
    "ґ": "g",
    "д": "d",
    "е": "e",
    "є": "ie",
    "ж": "zh",
    "з": "z",
    "и": "y",
    "і": "i",
    "ї": "i",
    "й": "i",
    "к": "k",
    "л": "l",
    "м": "m",
    "н": "n",
    "о": "o",
    "п": "p",
    "р": "r",
    "с": "s",
    "т": "t",
    "у": "u",
    "ф": "f",
    "х": "kh",
    "ц": "ts",
    "ч": "ch",
    "ш": "sh",
    "щ": "shch",
    "ь": "",
    "ю": "iu",
    "я": "ia",
    "ё": "e",
    "ъ": "",
    "ы": "y",
    "э": "e",
}

CODE_RE = re.compile(r"^[0-9a-z_]{1,16}$")
CODE_MAX = 16
# What a code of nothing but punctuation becomes before the suffix loop makes
# it unique. «stil» is the transliteration of the word on every sticker.
CODE_FALLBACK = "stil"


def _slugify(text: str) -> str:
    out: list[str] = []
    for ch in text.lower():
        if ch in TRANSLIT:
            out.append(TRANSLIT[ch])
        elif ch.isascii() and (ch.isalnum() or ch == "_"):
            out.append(ch)
        else:
            out.append("_")
    slug = "".join(out)
    while "__" in slug:
        slug = slug.replace("__", "_")
    slug = slug.strip("_")[:CODE_MAX].rstrip("_")
    return slug or CODE_FALLBACK


def _unique(slug: str, taken: set[str]) -> str:
    if slug not in taken:
        return slug
    n = 2
    while True:
        suffix = f"_{n}"
        candidate = slug[: CODE_MAX - len(suffix)] + suffix
        if candidate not in taken:
            return candidate
        n += 1


def _luhn_digit(body: str) -> str:
    """The check digit core/serials.luhn_digit computes, frozen here.

    Standard Luhn: from the right, every other digit of the body is doubled,
    starting with the rightmost. test_production_schema.py compares the two.
    """
    total = 0
    for index, ch in enumerate(reversed(body)):
        digit = int(ch)
        if index % 2 == 0:
            digit *= 2
            if digit > 9:
                digit -= 9
        total += digit
    return str((10 - total % 10) % 10)


SERIAL_RE = re.compile(r"^[0-9]{10}$")


def _serial_triage(
    rows: Sequence[tuple[int, str | None]],
) -> tuple[int, list[tuple[int, str | None, str]]]:
    """Split hand-made serials into the ones that stay and the ones re-minted.

    `rows` are (id, serial) in id order, already zero-padded. A serial stays
    when it is ten digits, its last digit is the Luhn digit of the other nine,
    and no lower id holds it. The check digit is the new condition: every
    station refuses a serial that fails it, so a pack kept under one would
    pass the CHECK and never scan again. Returns the highest running number
    that stays (0 for none) and, for each of the rest, (id, old serial, why)
    with the reason worded for the deploy log.
    """
    seen: set[str] = set()
    highest = 0
    remint: list[tuple[int, str | None, str]] = []
    for row_id, serial in rows:
        if serial is None or not SERIAL_RE.match(serial):
            remint.append((row_id, serial, "не читається"))
        elif serial[9] != _luhn_digit(serial[:9]):
            remint.append((row_id, serial, "не проходить перевірку контрольної цифри"))
        elif serial in seen:
            remint.append((row_id, serial, "уже має інший виріб"))
        else:
            seen.add(serial)
            highest = max(highest, int(serial[:9]))
    return highest, remint


def _table_exists(conn, name: str) -> bool:
    return bool(conn.exec_driver_sql(f"SELECT to_regclass('public.{name}') IS NOT NULL").scalar())


def _constraints(conn, table: str) -> set[str]:
    rows = conn.execute(
        sa.text("SELECT conname FROM pg_constraint WHERE conrelid = to_regclass(:t)"),
        {"t": f"public.{table}"},
    ).fetchall()
    return {row[0] for row in rows}


def _indexes(conn, table: str) -> set[str]:
    rows = conn.execute(
        sa.text("SELECT indexname FROM pg_indexes WHERE schemaname = 'public' AND tablename = :t"),
        {"t": table},
    ).fetchall()
    return {row[0] for row in rows}


def _ensure_identity(conn, table: str) -> None:
    """Give a hand-made `table` the `id` the application and the foreign keys use.

    A psql session can leave `id int` with no key and no default, or no `id`
    at all. Without a primary key `ON CONFLICT (id)` and every foreign key to
    the table fail, and without a default the application's INSERT writes a
    NULL. So: an `id` is added (numbered by the new sequence) when missing; a
    key on anything else is replaced by one on `id`; a NULL or repeated id is
    renumbered past the highest before the key goes on — the first row of a
    repeat keeps its number, and the count is in the log; and the column gets a
    sequence default, set past the highest id already typed in by hand.
    A non-integer `id` is not adopted: nothing in the plan hands one out.
    """
    has_id = conn.exec_driver_sql(
        "SELECT 1 FROM information_schema.columns WHERE table_schema = 'public' "
        f"AND table_name = '{table}' AND column_name = 'id'"
    ).scalar()
    if not has_id:
        conn.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN id SERIAL")
        print(f"[МІГРАЦІЯ] Таблиця {table} була без id — рядки пронумеровано")

    primary = conn.execute(
        sa.text(
            "SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint "
            "WHERE conrelid = to_regclass(:t) AND contype = 'p'"
        ),
        {"t": f"public.{table}"},
    ).first()
    if primary is not None and primary[1] != "PRIMARY KEY (id)":
        conn.exec_driver_sql(f"ALTER TABLE {table} DROP CONSTRAINT {primary[0]}")
        print(f"[МІГРАЦІЯ] {table}: ключ «{primary[1]}» замінено ключем за id")
        primary = None
    if primary is None:
        renumbered = conn.exec_driver_sql(
            f"WITH ranked AS (SELECT ctid AS row_ref, id, "
            f"row_number() OVER (PARTITION BY id ORDER BY ctid) AS n FROM {table}), "
            f"bad AS (SELECT row_ref, row_number() OVER (ORDER BY row_ref) AS k "
            f"FROM ranked WHERE id IS NULL OR n > 1) "
            f"UPDATE {table} t SET id = (SELECT coalesce(max(id), 0) FROM {table}) + bad.k "
            f"FROM bad WHERE t.ctid = bad.row_ref"
        ).rowcount
        if renumbered:
            print(
                f"[МІГРАЦІЯ] {table}: рядків без номера або з повтореним номером "
                f"перенумеровано: {renumbered}"
            )
        conn.exec_driver_sql(f"ALTER TABLE {table} ADD PRIMARY KEY (id)")

    sequence = conn.execute(
        sa.text("SELECT pg_get_serial_sequence(:t, 'id')"), {"t": f"public.{table}"}
    ).scalar()
    if sequence is None:
        sequence = f"{table}_id_seq"
        conn.exec_driver_sql(f"CREATE SEQUENCE IF NOT EXISTS {sequence}")
        conn.exec_driver_sql(f"ALTER SEQUENCE {sequence} OWNED BY {table}.id")
        conn.exec_driver_sql(
            f"ALTER TABLE {table} ALTER COLUMN id SET DEFAULT nextval('{sequence}')"
        )
    # Ids typed in by hand never moved the sequence, so the application's
    # first row would land on one of them.
    conn.exec_driver_sql(
        f"SELECT setval('{sequence}', GREATEST(max(id), (SELECT last_value FROM {sequence}))) "
        f"FROM {table} HAVING max(id) IS NOT NULL"
    )


def _adopt(conn, table: str, columns: list[tuple[str, str, str | None, bool]]) -> bool:
    """Make `table` exist with every column, however it got here.

    Returns whether the table was already there. Each column is
    (name, type, default, not_null). The `id` is made whole first
    (_ensure_identity). ADD COLUMN IF NOT EXISTS gives a column a
    hand-made table lacked its default on every existing row; a column it had
    keeps its values, its NULLs are filled with the default where there is one,
    and its type is brought to the canonical width. NOT NULL is set only after
    that — a column without a default is repaired by the caller first, which
    is why this runs in two calls.
    """
    existed = _table_exists(conn, table)
    conn.exec_driver_sql(f"CREATE TABLE IF NOT EXISTS {table} (id SERIAL PRIMARY KEY)")
    if existed:
        _ensure_identity(conn, table)
    for name, sql_type, default, _not_null in columns:
        clause = f" DEFAULT {default}" if default is not None else ""
        conn.exec_driver_sql(
            f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {name} {sql_type}{clause}"
        )
        if default is not None:
            filled = conn.exec_driver_sql(
                f"UPDATE {table} SET {name} = {default} WHERE {name} IS NULL"
            ).rowcount
            if filled:
                print(f"[МІГРАЦІЯ] {table}.{name}: порожніх значень заповнено типовим: {filled}")
    return existed


VARCHAR_RE = re.compile(r"^VARCHAR\((\d+)\)$")


def _lock_columns(conn, table: str, columns: list[tuple[str, str, str | None, bool]]) -> None:
    for name, sql_type, default, not_null in columns:
        # The explicit cast below cuts a longer text to the width without a
        # word, so every row it is about to cut is printed whole first: a
        # label somebody typed is only shortened with the original on record.
        width = VARCHAR_RE.match(sql_type)
        if width:
            limit = int(width.group(1))
            for row_id, value in conn.exec_driver_sql(
                f"SELECT id, {name}::text FROM {table} "
                f"WHERE length({name}::text) > {limit} ORDER BY id"
            ).fetchall():
                print(
                    f"[МІГРАЦІЯ] {table} #{row_id}: {name} довше за {limit} символів, "
                    f"обрізано — було «{value}»"
                )
        conn.exec_driver_sql(
            f"ALTER TABLE {table} ALTER COLUMN {name} TYPE {sql_type} USING {name}::{sql_type}"
        )
        if default is not None:
            conn.exec_driver_sql(f"ALTER TABLE {table} ALTER COLUMN {name} SET DEFAULT {default}")
        if not_null:
            conn.exec_driver_sql(f"ALTER TABLE {table} ALTER COLUMN {name} SET NOT NULL")


def _add_constraint(conn, table: str, name: str, definition: str) -> None:
    if name in _constraints(conn, table):
        print(f"[МІГРАЦІЯ] Обмеження {name} вже стоїть")
        return
    conn.exec_driver_sql(f"ALTER TABLE {table} ADD CONSTRAINT {name} {definition}")


def _add_index(conn, table: str, name: str, definition: str) -> None:
    if name in _indexes(conn, table):
        print(f"[МІГРАЦІЯ] Індекс {name} вже стоїть")
        return
    conn.exec_driver_sql(f"CREATE {definition.replace('{name}', name)}")


SETTINGS_COLUMNS: list[tuple[str, str, str | None, bool]] = [
    ("current_battery_id", "INTEGER", None, False),
    ("updated_at", "TIMESTAMP WITH TIME ZONE", "now()", False),
]

WORKPLACE_COLUMNS: list[tuple[str, str, str | None, bool]] = [
    ("code", "VARCHAR(16)", None, True),
    ("station_kind", "VARCHAR(16)", None, False),
    ("label_uk", "VARCHAR(80)", None, True),
    ("is_active", "BOOLEAN", "true", True),
    ("display_order", "INTEGER", "9999", True),
]

UNIT_COLUMNS: list[tuple[str, str, str | None, bool]] = [
    ("serial", "VARCHAR(10)", None, True),
    ("battery_id", "INTEGER", None, True),
    ("order_id", "INTEGER", None, False),
    ("current_stage", "VARCHAR(16)", "'assembled'", True),
    ("rework_pass", "SMALLINT", "1", True),
    ("defect_reason", "VARCHAR(64)", None, False),
    ("defect_stage", "VARCHAR(32)", None, False),
    ("created_at", "TIMESTAMP WITH TIME ZONE", "now()", True),
    ("created_by_id", "INTEGER", None, False),
]


def _production_settings(conn) -> None:
    existed = _adopt(conn, "production_settings", SETTINGS_COLUMNS)
    if existed:
        print("[МІГРАЦІЯ] Таблиця production_settings уже є — приводимо її до канону")

    # A second row makes the singleton impossible, and two current articles
    # cannot be merged. Row 1 is the one every read looks for, so it stays;
    # the rest are named, because a setting deleted in silence is a setting
    # somebody goes looking for.
    extra = conn.exec_driver_sql(
        "SELECT id, current_battery_id FROM production_settings WHERE id <> 1 ORDER BY id"
    ).fetchall()
    for row_id, battery in extra:
        print(
            f"[МІГРАЦІЯ] Зайвий рядок налаштувань виробництва #{row_id} (батарея {battery}) видалено"
        )
    if extra:
        conn.exec_driver_sql("DELETE FROM production_settings WHERE id <> 1")

    # A current article that is no card: emptied, not guessed at. The station
    # then asks for a choice, which is the honest state of a plant nobody set.
    dangling = conn.exec_driver_sql(
        "UPDATE production_settings s SET current_battery_id = NULL "
        "WHERE s.current_battery_id IS NOT NULL AND NOT EXISTS "
        "(SELECT 1 FROM battery_configs b WHERE b.id = s.current_battery_id)"
    ).rowcount
    if dangling:
        print(f"[МІГРАЦІЯ] Поточний виріб вказував на неіснуючу батарею — очищено: {dangling}")

    _lock_columns(conn, "production_settings", SETTINGS_COLUMNS)
    _add_constraint(
        conn, "production_settings", "ck_production_settings_singleton", "CHECK (id = 1)"
    )
    _add_constraint(
        conn,
        "production_settings",
        "fk_production_settings_current_battery",
        "FOREIGN KEY (current_battery_id) REFERENCES battery_configs (id) ON DELETE SET NULL",
    )
    conn.exec_driver_sql(
        "INSERT INTO production_settings (id) VALUES (1) ON CONFLICT (id) DO NOTHING"
    )


def _workplaces(conn) -> None:
    existed = _adopt(conn, "workplaces", WORKPLACE_COLUMNS)
    if existed:
        print("[МІГРАЦІЯ] Таблиця workplaces уже є — приводимо її до канону")

    unknown = conn.execute(
        sa.text(
            "UPDATE workplaces SET station_kind = NULL "
            "WHERE station_kind IS NOT NULL AND station_kind <> ALL(CAST(:kinds AS text[]))"
        ),
        {"kinds": list(STATION_KINDS)},
    ).rowcount
    if unknown:
        print(f"[МІГРАЦІЯ] Невідомий тип столу знято (стіл лишився, без сканування): {unknown}")

    rows = conn.exec_driver_sql("SELECT id, code, label_uk FROM workplaces ORDER BY id").fetchall()
    # Codes that already obey the rule are kept, the lowest id winning a
    # duplicate; everything else is renamed around them, so a code nobody has
    # to reprint a sticker for is never the one that moves.
    taken: set[str] = set()
    renames: list[tuple[int, str | None, str]] = []
    for _row_id, code, _label in rows:
        if code is not None and CODE_RE.match(code) and code not in taken:
            taken.add(code)
    kept = set(taken)
    for row_id, code, label in rows:
        if code in kept:
            kept.discard(code)
            continue
        new = _unique(_slugify(code or label or ""), taken)
        taken.add(new)
        renames.append((row_id, code, new))
    for row_id, old, new in renames:
        conn.execute(
            sa.text(
                "UPDATE workplaces SET code = :new, label_uk = COALESCE(NULLIF(label_uk, ''), :old) WHERE id = :id"
            ),
            {"new": new, "old": old if old else new, "id": row_id},
        )
        print(f"[МІГРАЦІЯ] Код столу «{old}» → «{new}» (передрукуйте QR на цьому столі)")

    nameless = conn.exec_driver_sql(
        "UPDATE workplaces SET label_uk = code WHERE label_uk IS NULL OR btrim(label_uk) = ''"
    ).rowcount
    if nameless:
        print(f"[МІГРАЦІЯ] Столи без назви отримали назву за кодом: {nameless}")

    _lock_columns(conn, "workplaces", WORKPLACE_COLUMNS)
    _add_constraint(conn, "workplaces", "uq_workplaces_code", "UNIQUE (code)")
    _add_constraint(conn, "workplaces", "ck_workplaces_code", "CHECK (code ~ '^[0-9a-z_]{1,16}$')")
    _add_constraint(
        conn,
        "workplaces",
        "ck_workplaces_station_kind",
        "CHECK (station_kind IS NULL OR station_kind IN "
        "('assembly', 'welding', 'soldering', 'testing'))",
    )


def _workplace_bindings() -> None:
    op.create_table(
        "workplace_bindings",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "workplace_id",
            sa.Integer(),
            sa.ForeignKey(
                "workplaces.id", name="fk_workplace_bindings_workplace", ondelete="CASCADE"
            ),
            nullable=False,
        ),
        sa.Column(
            "worker_id",
            sa.Integer(),
            sa.ForeignKey("workers.id", name="fk_workplace_bindings_worker", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "bound_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("released_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("release_reason", sa.String(16), nullable=True),
        sa.CheckConstraint(
            "release_reason IS NULL OR release_reason IN "
            "('left', 'moved', 'displaced', 'shift_end')",
            name="ck_workplace_bindings_reason",
        ),
        sa.CheckConstraint(
            "(released_at IS NULL) = (release_reason IS NULL)",
            name="ck_workplace_bindings_release",
        ),
    )
    op.create_index(
        "uq_workplace_bindings_open_wp",
        "workplace_bindings",
        ["workplace_id"],
        unique=True,
        postgresql_where=sa.text("released_at IS NULL"),
    )
    op.create_index(
        "uq_workplace_bindings_open_worker",
        "workplace_bindings",
        ["worker_id"],
        unique=True,
        postgresql_where=sa.text("released_at IS NULL"),
    )


def _battery_units(conn) -> None:
    existed = _adopt(conn, "battery_units", UNIT_COLUMNS)
    if existed:
        print("[МІГРАЦІЯ] Таблиця battery_units уже є — приводимо її до канону")

    # The one shape this migration refuses rather than repairs. `battery_id`
    # is NOT NULL and RESTRICT, a pack's card cannot be guessed, and deleting
    # the row would lose a physical pack from the record — so the deploy stops
    # with every such pack named, and a person points it at its card.
    orphans = conn.exec_driver_sql(
        "SELECT u.id, u.serial, u.battery_id FROM battery_units u "
        "WHERE u.battery_id IS NULL OR NOT EXISTS "
        "(SELECT 1 FROM battery_configs b WHERE b.id = u.battery_id) ORDER BY u.id"
    ).fetchall()
    if orphans:
        for row_id, serial, battery in orphans:
            print(
                f"[МІГРАЦІЯ] Виріб #{row_id} (номер «{serial}») вказує на батарею "
                f"{battery}, якої немає в довіднику"
            )
        ids = ", ".join(str(row[0]) for row in orphans)
        raise RuntimeError(
            f"{len(orphans)} hand-made battery_units row(s) name no battery card "
            f"(ids {ids}). A pack cannot be kept without its card, and which card it "
            "is cannot be guessed. Point each at its card by hand (UPDATE battery_units "
            "SET battery_id = <card id> WHERE id = <pack id>), or delete the row if the "
            "pack does not exist, then re-run the migration. Nothing was applied."
        )

    # The two optional links are SET NULL anyway, so one naming nothing is
    # emptied — the pack stays, only the order or the person is unknown.
    for column, target, what in (
        ("order_id", "production_orders", "замовленням"),
        ("created_by_id", "workers", "автором"),
    ):
        emptied = conn.exec_driver_sql(
            f"UPDATE battery_units u SET {column} = NULL WHERE u.{column} IS NOT NULL "
            f"AND NOT EXISTS (SELECT 1 FROM {target} t WHERE t.id = u.{column})"
        ).rowcount
        if emptied:
            print(f"[МІГРАЦІЯ] Вироби з неіснуючим {what} — посилання очищено: {emptied}")

    conn.exec_driver_sql(
        f"CREATE SEQUENCE IF NOT EXISTS {SERIAL_SEQUENCE} AS bigint "
        f"START 1 MINVALUE 1 MAXVALUE {SERIAL_BODY_MAX} NO CYCLE"
    )

    # A short all-digit serial keeps its number and gains only width.
    padded = conn.exec_driver_sql(
        "UPDATE battery_units SET serial = lpad(serial, 10, '0') WHERE serial ~ '^[0-9]{1,9}$'"
    ).rowcount
    if padded:
        print(f"[МІГРАЦІЯ] Короткі номери виробів доповнено нулями до 10 цифр: {padded}")

    highest, remint = _serial_triage(
        conn.exec_driver_sql("SELECT id, serial FROM battery_units ORDER BY id").fetchall()
    )

    # The next pack must not land on a hand-made one, so the sequence starts
    # past the highest running number that stays on a label — never below
    # where a hand-made sequence of the same name had got to.
    if highest >= 1:
        conn.exec_driver_sql(
            f"SELECT setval('{SERIAL_SEQUENCE}', GREATEST({highest}, "
            f"(SELECT CASE WHEN is_called THEN last_value ELSE 0 END FROM {SERIAL_SEQUENCE})))"
        )
        print(f"[МІГРАЦІЯ] Лічильник номерів виробів продовжує після {highest}")

    # What cannot stay gets a fresh serial, and the log keeps the old text,
    # because it may be written on a pack somewhere and the label has to be
    # reprinted under the new one.
    for row_id, old, why in remint:
        number = conn.exec_driver_sql(f"SELECT nextval('{SERIAL_SEQUENCE}')").scalar()
        body = f"{number:09d}"
        new = body + _luhn_digit(body)
        conn.execute(
            sa.text("UPDATE battery_units SET serial = :new WHERE id = :id"),
            {"new": new, "id": row_id},
        )
        print(
            f"[МІГРАЦІЯ] Виріб #{row_id}: номер «{old}» {why} — новий номер {new} "
            "(передрукуйте етикетку)"
        )

    # Vocabulary the stations could not have known: an unknown stage is where
    # every pack starts, a pass outside 1..9 is clamped, and a defect reason on
    # a pack that is not on the shelf puts it on the shelf — the reason is the
    # information, the stage is only its cache.
    stages = conn.execute(
        sa.text(
            "UPDATE battery_units SET current_stage = 'assembled' "
            "WHERE current_stage <> ALL(CAST(:stages AS text[]))"
        ),
        {"stages": list(UNIT_STAGES)},
    ).rowcount
    passes = conn.exec_driver_sql(
        "UPDATE battery_units SET rework_pass = LEAST(9, GREATEST(1, rework_pass)) "
        "WHERE rework_pass NOT BETWEEN 1 AND 9"
    ).rowcount
    shelved = conn.exec_driver_sql(
        "UPDATE battery_units SET current_stage = 'defect' "
        "WHERE current_stage NOT IN ('defect', 'scrapped') "
        "AND (defect_reason IS NOT NULL OR defect_stage IS NOT NULL)"
    ).rowcount
    if stages or passes or shelved:
        print(
            f"[МІГРАЦІЯ] Вироби: невідомий етап → «assembled»: {stages}, "
            f"прохід поза 1..9: {passes}, з причиною браку → «defect»: {shelved}"
        )

    _lock_columns(conn, "battery_units", UNIT_COLUMNS)
    _add_constraint(conn, "battery_units", "uq_battery_units_serial", "UNIQUE (serial)")
    _add_constraint(
        conn, "battery_units", "ck_battery_units_serial", "CHECK (serial ~ '^[0-9]{10}$')"
    )
    _add_constraint(
        conn,
        "battery_units",
        "ck_battery_units_stage",
        "CHECK (current_stage IN "
        "('assembled', 'welded', 'soldered', 'ready', 'defect', 'scrapped'))",
    )
    _add_constraint(
        conn, "battery_units", "ck_battery_units_rework_pass", "CHECK (rework_pass BETWEEN 1 AND 9)"
    )
    _add_constraint(
        conn,
        "battery_units",
        "ck_battery_units_defect_fields",
        "CHECK (current_stage IN ('defect', 'scrapped') "
        "OR (defect_reason IS NULL AND defect_stage IS NULL))",
    )
    _add_constraint(
        conn,
        "battery_units",
        "fk_battery_units_battery",
        "FOREIGN KEY (battery_id) REFERENCES battery_configs (id) ON DELETE RESTRICT",
    )
    _add_constraint(
        conn,
        "battery_units",
        "fk_battery_units_order",
        "FOREIGN KEY (order_id) REFERENCES production_orders (id) ON DELETE SET NULL",
    )
    _add_constraint(
        conn,
        "battery_units",
        "fk_battery_units_created_by",
        "FOREIGN KEY (created_by_id) REFERENCES workers (id) ON DELETE SET NULL",
    )
    _add_index(
        conn,
        "battery_units",
        "ix_battery_units_stage_created",
        "INDEX {name} ON battery_units (current_stage, created_at)",
    )
    _add_index(
        conn,
        "battery_units",
        "ix_battery_units_battery_created",
        "INDEX {name} ON battery_units (battery_id, created_at)",
    )


def _stage_events() -> None:
    op.create_table(
        "stage_events",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "unit_id",
            sa.Integer(),
            sa.ForeignKey("battery_units.id", name="fk_stage_events_unit", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("stage", sa.String(16), nullable=False),
        sa.Column("pass_no", sa.SmallInteger(), server_default=sa.text("1"), nullable=False),
        sa.Column(
            "worker_id",
            sa.Integer(),
            sa.ForeignKey("workers.id", name="fk_stage_events_worker", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("specialization_code", sa.String(64), nullable=True),
        sa.Column(
            "workplace_id",
            sa.Integer(),
            sa.ForeignKey("workplaces.id", name="fk_stage_events_workplace", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "scanned_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("source", sa.String(12), nullable=False),
        sa.Column("defect_reason", sa.String(64), nullable=True),
        sa.Column("defect_stage", sa.String(32), nullable=True),
        sa.CheckConstraint(
            "stage IN ('welded', 'soldered', 'tested_ok', 'tested_defect', 'reprint')",
            name="ck_stage_events_stage",
        ),
        sa.CheckConstraint(
            "source IN ('station', 'handheld', 'manual')", name="ck_stage_events_source"
        ),
        sa.CheckConstraint("pass_no BETWEEN 1 AND 9", name="ck_stage_events_pass"),
        sa.CheckConstraint(
            "stage = 'tested_defect' OR (defect_reason IS NULL AND defect_stage IS NULL)",
            name="ck_stage_events_defect_fields",
        ),
    )
    op.create_index("ix_stage_events_unit_scanned", "stage_events", ["unit_id", "scanned_at"])
    op.create_index("ix_stage_events_worker_scanned", "stage_events", ["worker_id", "scanned_at"])
    op.create_index("ix_stage_events_stage_scanned", "stage_events", ["stage", "scanned_at"])
    op.create_index(
        "ix_stage_events_unattributed",
        "stage_events",
        ["scanned_at"],
        postgresql_where=sa.text("worker_id IS NULL"),
    )
    op.create_index(
        "uq_stage_events_unit_stage_pass",
        "stage_events",
        ["unit_id", "stage", "pass_no"],
        unique=True,
        postgresql_where=sa.text("stage IN ('welded', 'soldered')"),
    )


def _payroll_columns(conn) -> None:
    # IF NOT EXISTS for the one case that costs nothing to allow: somebody
    # added the switch by hand to try it. An empty or out-of-range threshold
    # becomes the shipped 105 rather than failing the CHECK below.
    conn.exec_driver_sql(
        "ALTER TABLE payroll_settings ADD COLUMN IF NOT EXISTS "
        "piece_bonus_enabled BOOLEAN NOT NULL DEFAULT false"
    )
    conn.exec_driver_sql(
        "ALTER TABLE payroll_settings ADD COLUMN IF NOT EXISTS "
        "piece_bonus_threshold SMALLINT DEFAULT 105"
    )
    repaired = conn.exec_driver_sql(
        "UPDATE payroll_settings SET piece_bonus_threshold = 105 "
        "WHERE piece_bonus_threshold IS NULL OR piece_bonus_threshold NOT BETWEEN 100 AND 200"
    ).rowcount
    if repaired:
        print(f"[МІГРАЦІЯ] Поріг преміювання поза 100..200 повернуто до 105: {repaired}")
    conn.exec_driver_sql(
        "ALTER TABLE payroll_settings ALTER COLUMN piece_bonus_threshold SET NOT NULL"
    )
    _add_constraint(
        conn,
        "payroll_settings",
        "ck_payroll_settings_bonus_threshold",
        "CHECK (piece_bonus_threshold BETWEEN 100 AND 200)",
    )


def _seed_rights(conn) -> None:
    builtin = conn.execute(
        sa.text(BUILTIN_ARM), {"rights": RIGHTS, "codes": BUILTIN_HOLDERS}
    ).scalar()
    posts = conn.execute(sa.text(POST_ARM), {"rights": RIGHTS}).scalar()
    # Zero on both means `roles` is empty and the plant runs on BUILTIN_ROLES,
    # which carries the rights itself — survivable, and worth seeing.
    print(
        f"[МІГРАЦІЯ] Вбудованих наборів, що отримали «{VIEW_PRODUCTION}» і "
        f"«{MANAGE_PRODUCTION}»: {builtin}"
    )
    print(
        f"[МІГРАЦІЯ] Наборів прав посад (панель керування, або звіти змін разом із "
        f"view_all_logs), що отримали обидва права: {posts}"
    )


def _seed_label_kind(conn) -> None:
    printer = conn.execute(sa.text(UNIT_QR_PRINTER_PICK), {"spec": UNIT_QR_PRINTER}).scalar()
    if printer is None:
        print(
            f"[МІГРАЦІЯ] Принтерів немає — «{UNIT_QR_LABEL}» друкуватиметься за вбудованою "
            "картою, щойно принтер з'явиться"
        )
        return
    added = conn.execute(
        sa.text(
            "INSERT INTO label_kinds (code, label_uk, printer_code, position) "
            "VALUES (:code, :label, :printer, :position) ON CONFLICT (code) DO NOTHING"
        ),
        {
            "code": UNIT_QR,
            "label": UNIT_QR_LABEL,
            "printer": printer,
            "position": UNIT_QR_POSITION,
        },
    ).rowcount
    if added:
        print(f"[МІГРАЦІЯ] «{UNIT_QR_LABEL}» друкується на принтері «{printer}»")
    else:
        print(f"[МІГРАЦІЯ] Тип наклейки «{UNIT_QR}» уже є — лишаємо його принтер")


def upgrade() -> None:
    conn = op.get_bind()

    _production_settings(conn)
    _workplaces(conn)
    _workplace_bindings()
    _battery_units(conn)
    _stage_events()
    _payroll_columns(conn)
    _seed_rights(conn)
    _seed_label_kind(conn)


def downgrade() -> None:
    """Every table, the sequence, the two columns, the label kind and the rights.

    The scans die with the tables. There is nowhere below this revision to put
    them — no column anywhere means «this pack was welded by that person» — so
    this downgrade is a rehearsal step (staging, the repair harness) and never
    a rollback plan for a plant that has started scanning: on the plant, going
    back means going forward with a fix. `work_logs` is untouched in both
    directions, so the foreman's output and the payroll it feeds survive it.
    """
    conn = op.get_bind()
    conn.execute(sa.text("DELETE FROM label_kinds WHERE code = :code"), {"code": UNIT_QR})
    # Every row, including a tick made by hand after the deploy: the code this
    # returns to has no such rights, and the registry would skip the rows with
    # a warning on every refresh. The personal arrays for the same reason.
    conn.execute(
        sa.text(
            "DELETE FROM role_permissions WHERE permission_code = ANY(CAST(:rights AS text[]))"
        ),
        {"rights": RIGHTS},
    )
    conn.execute(
        sa.text(
            "UPDATE workers SET "
            "granted_permissions = array_remove(array_remove(granted_permissions, :view), :manage), "
            "revoked_permissions = array_remove(array_remove(revoked_permissions, :view), :manage) "
            "WHERE granted_permissions && CAST(:rights AS varchar[]) "
            "OR revoked_permissions && CAST(:rights AS varchar[])"
        ),
        {"view": VIEW_PRODUCTION, "manage": MANAGE_PRODUCTION, "rights": RIGHTS},
    )

    op.drop_table("stage_events")
    op.drop_table("workplace_bindings")
    op.drop_table("battery_units")
    op.drop_table("workplaces")
    op.drop_table("production_settings")
    conn.exec_driver_sql(f"DROP SEQUENCE IF EXISTS {SERIAL_SEQUENCE}")

    # The CHECK goes with its column.
    op.drop_column("payroll_settings", "piece_bonus_threshold")
    op.drop_column("payroll_settings", "piece_bonus_enabled")
