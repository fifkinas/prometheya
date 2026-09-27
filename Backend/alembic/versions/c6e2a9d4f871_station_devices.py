"""The station PC is the row, and every device plugged into it is a row

Revision ID: c6e2a9d4f871
Revises: b8e4f1a6c357
Create Date: 2026-09-27

Batch «С» (designed 27.09.2026), item «С-2», which carries «П-11» -- the
printer that finds itself -- and the owner's device panel of 19.09.2026.

Until now a station PC existed on the server only as the agent of one printer:
`print_agents.printer_id` was NOT NULL and unique, the hostname was written once
at enrolment into `label_uk`, and nothing else the PC carried -- a scanner, a
second Godex, a monitor -- had anywhere to be written. This file turns the link
around and gives the devices a table:

  * `print_agents` is the PC. `printer_id` goes; `printers.agent_id` (RESTRICT)
    says which PC a station printer hangs on, so one PC may carry two printers
    and a PC may be enrolled before any printer is plugged in. Four columns
    join it: `hostname` (read on every poll from agent 1.1, backfilled here
    from `label_uk`), `address`, `last_inventory_hash` (a poll whose device
    list has not changed writes no device row) and `offline_notified_at`.
    `label_uk` becomes the name people give the PC on the site, and is emptied
    here so every PC shows its hostname until somebody names it.
  * `station_devices` is one row per device a PC reports: its kind, the key it
    is recognised by (the USB serial, or the port when it has none), what the
    kernel calls it, the name people give it, whether it is there now, since
    when it is not, and -- for a printer -- the card it prints for.
  * `manage_devices` is seeded to «Директор» and «Програміст», the two
    builtins by code, the `f1b3c5e7a802` arm.

Adoption-shaped like every table in the house: a `station_devices` somebody
started by hand is brought to the canon -- a row with no PC removed, a kind in
words written as «other», a presence that contradicts its own date settled,
a printer link on a device that is not a printer cut, a device held twice kept
once -- each printed, and only then the constraints.

**The downgrade is honest.** It counts the device rows before the table goes,
gives every PC back the lowest of its printers, removes the PCs that carry
none (the old table cannot hold one), counts the printers that lose their PC
because it carried two, and counts the names typed on the site that the old
`label_uk` cannot keep.

Every value is spelled out rather than imported from `core.*`
(`f1b3c5e7a802:61-63`).
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c6e2a9d4f871"
down_revision: str | None = "b8e4f1a6c357"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

AGENTS = "print_agents"
PRINTERS = "printers"
DEVICES = "station_devices"

UQ_AGENT_PRINTER = "uq_print_agents_printer"
FK_AGENT_PRINTER = "fk_print_agents_printer"
FK_PRINTER_AGENT = "fk_printers_agent"
CK_PRINTER_AGENT = "ck_printers_agent_transport"
IX_PRINTER_AGENT = "ix_printers_agent_id"

FK_DEVICE_AGENT = "fk_station_devices_agent"
FK_DEVICE_PRINTER = "fk_station_devices_printer"
UQ_DEVICE_KEY = "uq_station_devices_agent_key"
UQ_DEVICE_PRINTER = "uq_station_devices_printer"
CK_DEVICE_KIND = "ck_station_devices_kind"
CK_DEVICE_ABSENT = "ck_station_devices_absent_pair"
CK_DEVICE_PRINTER_KIND = "ck_station_devices_printer_kind"
IX_DEVICE_PRESENT = "ix_station_devices_agent_present"

KINDS = ["printer", "scanner", "hid", "display", "other"]
KIND_CHECK = "kind IN ('printer', 'scanner', 'hid', 'display', 'other')"
ABSENT_CHECK = "(absent_since IS NULL) = present"
PRINTER_KIND_CHECK = "printer_id IS NULL OR kind = 'printer'"
PRINTER_AGENT_CHECK = "agent_id IS NULL OR transport = 'agent'"

MANAGE_DEVICES = "manage_devices"
RIGHTS = [MANAGE_DEVICES]
BUILTIN_HOLDERS = ["super_admin", "programmer"]

BUILTIN_ARM = (
    "WITH added AS ("
    "INSERT INTO role_permissions (role_code, permission_code) "
    "SELECT r.code, p.code FROM roles r CROSS JOIN unnest(CAST(:rights AS text[])) AS p(code) "
    "WHERE r.code = ANY(CAST(:codes AS text[])) AND r.is_builtin "
    "ON CONFLICT DO NOTHING RETURNING role_code"
    ") SELECT count(DISTINCT role_code) FROM added"
)

# The columns of `station_devices`, in order, with the type each must have.
# Used to create the table and to bring a hand-made one to the same shape.
DEVICE_COLUMNS = [
    ("agent_id", "INTEGER"),
    ("kind", "VARCHAR(10)"),
    ("device_key", "VARCHAR(160)"),
    ("bus_path", "VARCHAR(40)"),
    ("vendor_id", "VARCHAR(4)"),
    ("product_id", "VARCHAR(4)"),
    ("manufacturer", "VARCHAR(80)"),
    ("product", "VARCHAR(80)"),
    ("serial", "VARCHAR(120)"),
    ("label_uk", "VARCHAR(80)"),
    ("present", "BOOLEAN"),
    ("first_seen_at", "TIMESTAMP WITH TIME ZONE"),
    ("last_seen_at", "TIMESTAMP WITH TIME ZONE"),
    ("absent_since", "TIMESTAMP WITH TIME ZONE"),
    ("lost_notified_at", "TIMESTAMP WITH TIME ZONE"),
    ("printer_id", "INTEGER"),
]


def _table_exists(conn, table: str) -> bool:
    return bool(conn.execute(sa.text("SELECT to_regclass(:t) IS NOT NULL"), {"t": table}).scalar())


def _column_exists(conn, table: str, column: str) -> bool:
    return bool(
        conn.execute(
            sa.text(
                "SELECT 1 FROM information_schema.columns "
                "WHERE table_name = :t AND column_name = :c"
            ),
            {"t": table, "c": column},
        ).scalar()
    )


def _drop_constraint(conn, table: str, name: str) -> None:
    op.execute(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {name}")


def _count(conn, sql: str, params: dict | None = None) -> int:
    return int(conn.execute(sa.text(sql), params or {}).scalar_one())


def _codes(conn, sql: str) -> list[str]:
    return [str(row[0]) for row in conn.execute(sa.text(sql))]


def _column_type(conn, table: str, column: str) -> str | None:
    return conn.execute(
        sa.text(
            "SELECT data_type FROM information_schema.columns "
            "WHERE table_name = :t AND column_name = :c"
        ),
        {"t": table, "c": column},
    ).scalar()


def _changed(conn, sql: str, params: dict | None = None) -> int:
    return int(conn.execute(sa.text(sql), params or {}).rowcount or 0)


# ==============================================================================
# upgrade
# ==============================================================================


def upgrade() -> None:
    conn = op.get_bind()
    _agent_columns(conn)
    _printers_point_at_their_pc(conn)
    _devices(conn)
    seeded = conn.execute(
        sa.text(BUILTIN_ARM), {"rights": RIGHTS, "codes": BUILTIN_HOLDERS}
    ).scalar()
    print(f"[МІГРАЦІЯ] Вбудованих наборів, що отримали «{MANAGE_DEVICES}»: {seeded}")


def _agent_columns(conn) -> None:
    """The PC's own facts, and its hostname moved out of the name people give it."""
    had_hostname = _column_exists(conn, AGENTS, "hostname")
    op.execute(f"ALTER TABLE {AGENTS} ADD COLUMN IF NOT EXISTS hostname VARCHAR(80)")
    op.execute(f"ALTER TABLE {AGENTS} ADD COLUMN IF NOT EXISTS address VARCHAR(45)")
    op.execute(f"ALTER TABLE {AGENTS} ADD COLUMN IF NOT EXISTS last_inventory_hash VARCHAR(40)")
    op.execute(
        f"ALTER TABLE {AGENTS} ADD COLUMN IF NOT EXISTS offline_notified_at "
        "TIMESTAMP WITH TIME ZONE"
    )

    if had_hostname:
        # Somebody's own column: whatever it holds is cut to the canon's length
        # and a NULL becomes the empty string the NOT NULL below needs.
        op.execute(
            f"ALTER TABLE {AGENTS} ALTER COLUMN hostname TYPE VARCHAR(80) USING left(hostname, 80)"
        )
    moved = _changed(
        conn,
        f"UPDATE {AGENTS} SET hostname = left(label_uk, 80), label_uk = '' "
        "WHERE coalesce(hostname, '') = '' AND coalesce(label_uk, '') <> ''",
    )
    print(f"[МІГРАЦІЯ] ПК, чиє мережеве ім'я перенесено з назви: {moved}")
    op.execute(f"UPDATE {AGENTS} SET hostname = '' WHERE hostname IS NULL")
    op.execute(f"ALTER TABLE {AGENTS} ALTER COLUMN hostname SET DEFAULT ''")
    op.execute(f"ALTER TABLE {AGENTS} ALTER COLUMN hostname SET NOT NULL")


def _printers_point_at_their_pc(conn) -> None:
    """`printers.agent_id` from `print_agents.printer_id`, then the old link goes.

    The old link is the one that printed, so it wins over whatever a
    hand-added `agent_id` says. What is left is repaired in the order the
    constraints would refuse it -- a value that is not a number, a PC that is
    not there, a server printer hung on a PC -- each named by printer code.
    """
    kind = _column_type(conn, PRINTERS, "agent_id")
    if kind is None:
        op.execute(f"ALTER TABLE {PRINTERS} ADD COLUMN agent_id INTEGER")
    elif kind != "integer":
        unreadable = _codes(
            conn,
            f"SELECT code FROM {PRINTERS} WHERE agent_id IS NOT NULL "
            "AND agent_id::text !~ '^[0-9]{1,9}$' ORDER BY code",
        )
        op.execute(
            f"ALTER TABLE {PRINTERS} ALTER COLUMN agent_id TYPE INTEGER USING "
            "CASE WHEN agent_id::text ~ '^[0-9]{1,9}$' THEN agent_id::text::integer END"
        )
        if unreadable:
            print(
                "[МІГРАЦІЯ] ПК принтера записано не числом — посилання знято: "
                + ", ".join(unreadable)
            )

    if _column_exists(conn, AGENTS, "printer_id"):
        linked = _changed(
            conn,
            f"UPDATE {PRINTERS} p SET agent_id = a.id FROM {AGENTS} a "
            "WHERE a.printer_id = p.id AND p.agent_id IS DISTINCT FROM a.id",
        )
        print(f"[МІГРАЦІЯ] Принтерів, прикріплених до свого ПК: {linked}")

    orphaned = _codes(
        conn,
        f"UPDATE {PRINTERS} SET agent_id = NULL WHERE agent_id IS NOT NULL "
        f"AND agent_id NOT IN (SELECT id FROM {AGENTS}) RETURNING code",
    )
    if orphaned:
        print(
            "[МІГРАЦІЯ] Принтери посилалися на ПК, якого немає — посилання знято: "
            + ", ".join(sorted(orphaned))
        )
    wrong = _codes(
        conn,
        f"UPDATE {PRINTERS} SET agent_id = NULL WHERE agent_id IS NOT NULL "
        "AND transport <> 'agent' RETURNING code",
    )
    if wrong:
        # The old table allowed an agent row beside a printer that prints from
        # the server's own USB; the agent never saw a job for it. The link goes,
        # the printer keeps printing exactly as it did.
        print(
            "[МІГРАЦІЯ] Принтер сервера не прикріплюють до ПК столу — посилання знято: "
            + ", ".join(sorted(wrong))
        )

    _drop_constraint(conn, PRINTERS, FK_PRINTER_AGENT)
    _drop_constraint(conn, PRINTERS, CK_PRINTER_AGENT)
    op.create_foreign_key(
        FK_PRINTER_AGENT, PRINTERS, AGENTS, ["agent_id"], ["id"], ondelete="RESTRICT"
    )
    op.execute(
        f"ALTER TABLE {PRINTERS} ADD CONSTRAINT {CK_PRINTER_AGENT} CHECK ({PRINTER_AGENT_CHECK})"
    )
    op.execute(f"CREATE INDEX IF NOT EXISTS {IX_PRINTER_AGENT} ON {PRINTERS} (agent_id)")

    _drop_constraint(conn, AGENTS, UQ_AGENT_PRINTER)
    _drop_constraint(conn, AGENTS, FK_AGENT_PRINTER)
    op.execute(f"ALTER TABLE {AGENTS} DROP COLUMN IF EXISTS printer_id")


def _devices(conn) -> None:
    if not _table_exists(conn, DEVICES):
        op.execute(
            f"CREATE TABLE {DEVICES} ("
            "id SERIAL PRIMARY KEY, "
            + ", ".join(f"{name} {kind}" for name, kind in DEVICE_COLUMNS)
            + ")"
        )
        print("[МІГРАЦІЯ] Таблицю пристроїв ПК створено")
    else:
        print(f"[МІГРАЦІЯ] Таблиця {DEVICES} уже є — приводимо її до канону")
        _adopt_devices(conn)

    for name in ("kind", "device_key", "label_uk", "present", "first_seen_at", "last_seen_at"):
        op.execute(f"ALTER TABLE {DEVICES} ALTER COLUMN {name} SET NOT NULL")
    op.execute(f"ALTER TABLE {DEVICES} ALTER COLUMN agent_id SET NOT NULL")
    op.execute(f"ALTER TABLE {DEVICES} ALTER COLUMN label_uk SET DEFAULT ''")
    op.execute(f"ALTER TABLE {DEVICES} ALTER COLUMN first_seen_at SET DEFAULT now()")
    op.execute(f"ALTER TABLE {DEVICES} ALTER COLUMN last_seen_at SET DEFAULT now()")

    for name in (
        FK_DEVICE_AGENT,
        FK_DEVICE_PRINTER,
        UQ_DEVICE_KEY,
        UQ_DEVICE_PRINTER,
        CK_DEVICE_KIND,
        CK_DEVICE_ABSENT,
        CK_DEVICE_PRINTER_KIND,
    ):
        _drop_constraint(conn, DEVICES, name)
    op.create_foreign_key(
        FK_DEVICE_AGENT, DEVICES, AGENTS, ["agent_id"], ["id"], ondelete="CASCADE"
    )
    op.create_foreign_key(
        FK_DEVICE_PRINTER, DEVICES, PRINTERS, ["printer_id"], ["id"], ondelete="SET NULL"
    )
    op.create_unique_constraint(UQ_DEVICE_KEY, DEVICES, ["agent_id", "device_key"])
    op.create_unique_constraint(UQ_DEVICE_PRINTER, DEVICES, ["printer_id"])
    op.execute(f"ALTER TABLE {DEVICES} ADD CONSTRAINT {CK_DEVICE_KIND} CHECK ({KIND_CHECK})")
    op.execute(f"ALTER TABLE {DEVICES} ADD CONSTRAINT {CK_DEVICE_ABSENT} CHECK ({ABSENT_CHECK})")
    op.execute(
        f"ALTER TABLE {DEVICES} ADD CONSTRAINT {CK_DEVICE_PRINTER_KIND} CHECK ({PRINTER_KIND_CHECK})"
    )
    op.execute(f"CREATE INDEX IF NOT EXISTS {IX_DEVICE_PRESENT} ON {DEVICES} (agent_id, present)")


def _adopt_ids(conn) -> None:
    """A key and a numbering for a table typed the way a person types one."""
    if not _column_exists(conn, DEVICES, "id"):
        op.execute(f"ALTER TABLE {DEVICES} ADD COLUMN id SERIAL PRIMARY KEY")
        return
    seq = f"{DEVICES}_id_seq"
    op.execute(f"CREATE SEQUENCE IF NOT EXISTS {seq} OWNED BY {DEVICES}.id")
    op.execute(f"SELECT setval('{seq}', greatest((SELECT max(id) FROM {DEVICES}), 1))")
    numbered = _changed(
        conn,
        f"UPDATE {DEVICES} SET id = nextval('{seq}') WHERE id IS NULL "
        f"OR ctid NOT IN (SELECT min(ctid) FROM {DEVICES} GROUP BY id)",
    )
    if numbered:
        print(f"[МІГРАЦІЯ] Пристроїв без номера або з чужим номером перенумеровано: {numbered}")
    op.execute(f"ALTER TABLE {DEVICES} ALTER COLUMN id SET DEFAULT nextval('{seq}')")
    op.execute(f"ALTER TABLE {DEVICES} ALTER COLUMN id SET NOT NULL")
    has_key = _count(
        conn,
        "SELECT count(*) FROM pg_constraint WHERE conrelid = CAST(:t AS regclass) "
        "AND contype = 'p'",
        {"t": DEVICES},
    )
    if not has_key:
        op.execute(f"ALTER TABLE {DEVICES} ADD PRIMARY KEY (id)")


def _adopt_devices(conn) -> None:
    """A hand-made device table brought to the canon: columns, values, then constraints."""
    _adopt_ids(conn)
    for name, kind in DEVICE_COLUMNS:
        op.execute(f"ALTER TABLE {DEVICES} ADD COLUMN IF NOT EXISTS {name} {kind}")
    # Text columns cut to the canon's lengths before the types are narrowed;
    # the rest cast through text, which is how a person types them.
    for name, kind in DEVICE_COLUMNS:
        if kind.startswith("VARCHAR"):
            length = int(kind[len("VARCHAR(") : -1])
            op.execute(
                f"ALTER TABLE {DEVICES} ALTER COLUMN {name} TYPE {kind} "
                f"USING left({name}::text, {length})"
            )
        else:
            op.execute(
                f"ALTER TABLE {DEVICES} ALTER COLUMN {name} TYPE {kind} USING {name}::text::{kind}"
            )

    homeless = _changed(
        conn,
        f"DELETE FROM {DEVICES} WHERE agent_id IS NULL OR agent_id NOT IN (SELECT id FROM {AGENTS})",
    )
    print(f"[МІГРАЦІЯ] Пристроїв без свого ПК видалено: {homeless}")
    keyless = _changed(conn, f"DELETE FROM {DEVICES} WHERE coalesce(device_key, '') = ''")
    print(f"[МІГРАЦІЯ] Пристроїв без ключа впізнавання видалено: {keyless}")

    unknown = _changed(
        conn,
        f"UPDATE {DEVICES} SET kind = 'other' "
        "WHERE kind IS NULL OR kind <> ALL(CAST(:kinds AS text[]))",
        {"kinds": KINDS},
    )
    print(f"[МІГРАЦІЯ] Пристроїв невідомого виду записано як «інший»: {unknown}")

    op.execute(f"UPDATE {DEVICES} SET label_uk = '' WHERE label_uk IS NULL")
    op.execute(
        f"UPDATE {DEVICES} SET last_seen_at = coalesce(first_seen_at, now()) WHERE last_seen_at IS NULL"
    )
    op.execute(f"UPDATE {DEVICES} SET first_seen_at = last_seen_at WHERE first_seen_at IS NULL")

    settled = (
        _changed(
            conn,
            f"UPDATE {DEVICES} SET present = (absent_since IS NULL) WHERE present IS NULL",
        )
        + _changed(
            conn,
            f"UPDATE {DEVICES} SET absent_since = NULL WHERE present AND absent_since IS NOT NULL",
        )
        + _changed(
            conn,
            f"UPDATE {DEVICES} SET absent_since = last_seen_at WHERE NOT present AND absent_since IS NULL",
        )
    )
    print(f"[МІГРАЦІЯ] Станів присутності узгоджено з датою зникнення: {settled}")

    cut = _changed(
        conn,
        f"UPDATE {DEVICES} SET printer_id = NULL WHERE printer_id IS NOT NULL "
        f"AND (kind <> 'printer' OR printer_id NOT IN (SELECT id FROM {PRINTERS}))",
    )
    print(f"[МІГРАЦІЯ] Посилань на картку принтера знято (не принтер або картки немає): {cut}")

    twice = _changed(
        conn,
        f"DELETE FROM {DEVICES} d USING {DEVICES} newer "
        "WHERE d.agent_id = newer.agent_id AND d.device_key = newer.device_key "
        "AND (d.last_seen_at, d.id) < (newer.last_seen_at, newer.id)",
    )
    print(f"[МІГРАЦІЯ] Повторів одного пристрою видалено (залишено новіший): {twice}")
    shared = _changed(
        conn,
        f"UPDATE {DEVICES} d SET printer_id = NULL FROM {DEVICES} other "
        "WHERE d.printer_id = other.printer_id AND d.id > other.id",
    )
    print(f"[МІГРАЦІЯ] Одну картку принтера мали кілька пристроїв — залишено один: {shared}")


# ==============================================================================
# downgrade
# ==============================================================================


def downgrade() -> None:
    conn = op.get_bind()

    conn.execute(
        sa.text("DELETE FROM role_permissions WHERE permission_code = :right"),
        {"right": MANAGE_DEVICES},
    )
    conn.execute(
        sa.text(
            "UPDATE workers SET "
            "granted_permissions = array_remove(granted_permissions, :right), "
            "revoked_permissions = array_remove(revoked_permissions, :right) "
            "WHERE granted_permissions && CAST(:rights AS varchar[]) "
            "OR revoked_permissions && CAST(:rights AS varchar[])"
        ),
        {"right": MANAGE_DEVICES, "rights": RIGHTS},
    )

    if _table_exists(conn, DEVICES):
        devices = _count(conn, f"SELECT count(*) FROM {DEVICES}")
        print(f"[МІГРАЦІЯ] Записів про пристрої ПК буде втрачено: {devices}")
        op.execute(f"DROP TABLE {DEVICES}")

    op.execute(f"ALTER TABLE {AGENTS} ADD COLUMN IF NOT EXISTS printer_id INTEGER")
    op.execute(
        f"UPDATE {AGENTS} a SET printer_id = (SELECT min(p.id) FROM {PRINTERS} p "
        "WHERE p.agent_id = a.id)"
    )
    second = _count(
        conn,
        f"SELECT count(*) FROM {PRINTERS} p JOIN {AGENTS} a ON a.id = p.agent_id "
        "WHERE a.printer_id <> p.id",
    )
    print(f"[МІГРАЦІЯ] Принтерів, що втратять свій ПК (на ньому їх кілька): {second}")
    bare = _changed(conn, f"DELETE FROM {AGENTS} WHERE printer_id IS NULL")
    print(f"[МІГРАЦІЯ] ПК без принтера видалено — їх додають знову після повернення: {bare}")

    named = _count(
        conn,
        f"SELECT count(*) FROM {AGENTS} WHERE label_uk <> '' AND label_uk <> hostname",
    )
    print(f"[МІГРАЦІЯ] Назв ПК, даних на сайті, буде втрачено: {named}")
    op.execute(f"UPDATE {AGENTS} SET label_uk = hostname WHERE hostname <> ''")

    op.execute(f"ALTER TABLE {AGENTS} ALTER COLUMN printer_id SET NOT NULL")
    op.create_unique_constraint(UQ_AGENT_PRINTER, AGENTS, ["printer_id"])
    op.create_foreign_key(
        FK_AGENT_PRINTER, AGENTS, PRINTERS, ["printer_id"], ["id"], ondelete="RESTRICT"
    )

    _drop_constraint(conn, PRINTERS, FK_PRINTER_AGENT)
    _drop_constraint(conn, PRINTERS, CK_PRINTER_AGENT)
    op.execute(f"DROP INDEX IF EXISTS {IX_PRINTER_AGENT}")
    op.execute(f"ALTER TABLE {PRINTERS} DROP COLUMN IF EXISTS agent_id")

    for column in ("hostname", "address", "last_inventory_hash", "offline_notified_at"):
        op.execute(f"ALTER TABLE {AGENTS} DROP COLUMN IF EXISTS {column}")
