"""Station printers: a transport, an agent of its own, a table's printer, a run log

Revision ID: d4f8b2c6e910
Revises: c7e3a1d9b620
Create Date: 2026-09-17

Batch «М», item «М-3». The owner, 17.09.2026, in capitals:
«Подключается в USB сервера ЭТО УЖАСТНАЯ ИДЕЯ, ПОЧЕМУ НЕЛЬЗЯ НА КОМП ТЕ КТО БУДУТ ПЕЧАТАТЬ»
— the assembly printer belongs on the PC of the people who print, not on the
server's USB. That withdraws З-9's cable across the shop and the server-side
udev line, and it needs a printer the server cannot reach through a device node.

What this migration adds, and nothing else — no route, no service, no agent runs
on this revision:

* `printers.transport` — `usb` for the three machines in the server room, whose
  bytes go to `/dev/usb/lp*` exactly as they always have, and `agent` for a
  machine on a station PC, whose bytes go out through the long-poll the station
  dials. `device_fallback` keeps its meaning for `usb` and is ignored for
  `agent`: the device is chosen by the station's own PC, and the column would be
  a second opinion about a node this server has never seen.
* `print_agents` — one row per station printer: who registered it in the panel,
  the sha256 of the key the agent was given, when it last called, and what it
  reported about its printer. One row per printer by construction (`UNIQUE`), so
  a revoke and a fresh enrolment reuse the row rather than growing a history —
  the history is the «Принтери» journal, which keeps who revoked and when.
* `workplaces.printer_id` — the table's own printer. NULL means «no printer of
  its own», which is today's plant-wide `printer_for_kind('unit_qr')`, and
  several tables may point at one machine standing between them.
* `label_runs` — one row per run, never per label: who pressed, at which table,
  how many were asked for and how many the printer confirmed. Nothing records
  that today (`create_print_log` is called only from the staff-badge path), so
  «who printed 300 labels at 03:00» has no answer. Now it has one.

**The key is a hash and nothing else.** `key_hash` holds `sha256(key)`, 64 hex
characters. A 256-bit random secret does not need a slow hash — bcrypt guards
against a dictionary, and there is no dictionary to walk here — but it must not
be readable from a dump, so the key itself never lands in a column. A row whose
`key_hash` is NULL is a printer the panel created and no agent has enrolled yet:
that is a state, not a defect, and the pair CHECK says so by tying the hash and
the enrolment date together.

**Adoption.** `printers.transport` and `workplaces.printer_id` are repaired
before they are constrained (invariant 10): a hand-typed value that is neither
`usb` nor `agent` becomes `usb`, and a pointer at a printer that is not there
becomes NULL. `print_agents` is created when it is absent and adopted when it is
not — an empty-string hash becomes NULL (the row goes back to «not enrolled»
rather than failing the deploy), a revocation with nobody's name gets one, and a
row for a printer that no longer exists is removed with its id in the log. A
revocation is never undone by a repair: an agent taken off the plant stays off.
`label_runs` is an audit table nobody can have created by hand, so it is a plain
`create_table` behind `_table_exists` and carries no repair step — the same
argument `c2d7f4b8e163` makes about a genuinely new table.

**The downgrade is a rehearsal step, not a rollback plan.** It drops the two
tables and the two columns; the key hashes die with `print_agents`, so every
station agent has to be enrolled again from the panel after a rollback and a
redeploy. The run log dies with it too — those rows are the only record that a
person printed a label at all.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d4f8b2c6e910"
down_revision: str | None = "c7e3a1d9b620"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Spelled out rather than imported from `core.*`: a migration is read by the
# database it finds, not by the image it shipped with (`f1b3c5e7a802:61-63`).
TRANSPORT_USB = "usb"
TRANSPORT_AGENT = "agent"
SOURCES = ("station", "phone", "panel")
MAX_PER_RUN = 200
HASH_RE = "^[0-9a-f]{64}$"
UNKNOWN_ACTOR = "Невідомо (до міграції)"

CK_TRANSPORT = "ck_printers_transport"
UQ_AGENT_PRINTER = "uq_print_agents_printer"
UQ_AGENT_KEY = "uq_print_agents_key_hash"
CK_AGENT_KEY = "ck_print_agents_key_hash_len"
CK_AGENT_ENROLLED = "ck_print_agents_enrolled_pair"
CK_AGENT_REVOKED = "ck_print_agents_revoked_pair"
FK_AGENT_PRINTER = "fk_print_agents_printer"
FK_WORKPLACE_PRINTER = "fk_workplaces_printer"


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


def _add_constraint(conn, table: str, name: str, definition: str) -> None:
    if name in _constraints(conn, table):
        print(f"[МІГРАЦІЯ] Обмеження {name} вже стоїть")
        return
    conn.exec_driver_sql(f"ALTER TABLE {table} ADD CONSTRAINT {name} {definition}")


def _ensure_id_sequence(conn, table: str) -> None:
    """Give an adopted table the primary key and the numbering a created one has.

    A table typed out by hand carries whatever its author thought to write, and
    a sequence on `id` is the thing nobody writes. Without it the site adopts a
    table it cannot insert one row into -- the defect would surface at the first
    «Додати принтер столу», long after the deploy that caused it.
    """
    has_pk = bool(
        conn.exec_driver_sql(
            "SELECT count(*) FROM pg_constraint "
            f"WHERE conrelid = to_regclass('public.{table}') AND contype = 'p'"
        ).scalar()
    )
    if not has_pk:
        conn.exec_driver_sql(f"ALTER TABLE {table} ALTER COLUMN id SET NOT NULL")
        conn.exec_driver_sql(f"ALTER TABLE {table} ADD PRIMARY KEY (id)")
        print(f"[МІГРАЦІЯ] Таблиці {table} повернуто первинний ключ")

    has_default = bool(
        conn.exec_driver_sql(
            "SELECT count(*) FROM information_schema.columns "
            f"WHERE table_name = '{table}' AND column_name = 'id' "
            "AND column_default IS NOT NULL"
        ).scalar()
    )
    if has_default:
        return
    conn.exec_driver_sql(f"CREATE SEQUENCE IF NOT EXISTS {table}_id_seq OWNED BY {table}.id")
    conn.exec_driver_sql(
        f"SELECT setval('{table}_id_seq', COALESCE((SELECT max(id) FROM {table}), 0) + 1, false)"
    )
    conn.exec_driver_sql(
        f"ALTER TABLE {table} ALTER COLUMN id SET DEFAULT nextval('{table}_id_seq')"
    )
    print(f"[МІГРАЦІЯ] Таблиці {table} повернуто нумерацію рядків")


def _add_index(conn, table: str, name: str, columns: str) -> None:
    if name in _indexes(conn, table):
        print(f"[МІГРАЦІЯ] Індекс {name} вже стоїть")
        return
    conn.exec_driver_sql(f"CREATE INDEX {name} ON {table} ({columns})")


# The columns of a `print_agents` adopted rather than created: name, type,
# default, NOT NULL. The order matters only for the log.
AGENT_COLUMNS: list[tuple[str, str, str | None, bool]] = [
    ("printer_id", "INTEGER", None, True),
    ("label_uk", "VARCHAR(80)", "''", True),
    ("registered_at", "TIMESTAMP WITH TIME ZONE", "now()", True),
    ("registered_by_name", "VARCHAR", f"'{UNKNOWN_ACTOR}'", True),
    ("key_hash", "VARCHAR(64)", None, False),
    ("enrolled_at", "TIMESTAMP WITH TIME ZONE", None, False),
    ("last_seen_at", "TIMESTAMP WITH TIME ZONE", None, False),
    ("agent_version", "VARCHAR(20)", None, False),
    ("revoked_at", "TIMESTAMP WITH TIME ZONE", None, False),
    ("revoked_by_name", "VARCHAR", None, False),
]


def upgrade() -> None:
    conn = op.get_bind()

    _transport_column(conn)
    _agents_table(conn)
    _workplace_printer(conn)
    _runs_table(conn)

    counted = conn.exec_driver_sql(
        "SELECT transport, count(*) FROM printers GROUP BY transport ORDER BY transport"
    ).fetchall()
    for transport, count in counted:
        print(f"[МІГРАЦІЯ] Принтерів зі способом підключення «{transport}»: {count}")


def _transport_column(conn) -> None:
    """`usb` or `agent`, repaired before it is constrained."""
    # Bare, then filled, then defaulted -- the order this repository always
    # uses (`b3e7a1d5c084`), with one step more: the column may already be
    # there, typed by hand, holding a word this release has never heard of.
    op.execute("ALTER TABLE printers ADD COLUMN IF NOT EXISTS transport VARCHAR(8)")
    op.execute("ALTER TABLE printers ALTER COLUMN transport DROP DEFAULT")
    op.execute(
        "ALTER TABLE printers ALTER COLUMN transport TYPE VARCHAR(8) USING left(transport::text, 8)"
    )

    for row_id, code, value in conn.exec_driver_sql(
        "SELECT id, code, transport FROM printers "
        f"WHERE transport IS NOT NULL AND transport NOT IN ('{TRANSPORT_USB}', '{TRANSPORT_AGENT}') "
        "ORDER BY id"
    ).fetchall():
        print(
            f"[МІГРАЦІЯ] Принтер #{row_id} «{code}»: спосіб підключення «{value}» "
            f"невідомий — читаємо як «{TRANSPORT_USB}»"
        )

    filled = conn.exec_driver_sql(
        f"UPDATE printers SET transport = '{TRANSPORT_USB}' WHERE transport IS NULL "
        f"OR transport NOT IN ('{TRANSPORT_USB}', '{TRANSPORT_AGENT}')"
    ).rowcount
    op.execute(f"ALTER TABLE printers ALTER COLUMN transport SET DEFAULT '{TRANSPORT_USB}'")
    op.execute("ALTER TABLE printers ALTER COLUMN transport SET NOT NULL")
    _add_constraint(
        conn,
        "printers",
        CK_TRANSPORT,
        f"CHECK (transport IN ('{TRANSPORT_USB}', '{TRANSPORT_AGENT}'))",
    )
    print(f"[МІГРАЦІЯ] printers.transport: принтерів позначено як «{TRANSPORT_USB}»: {filled}")


def _agents_table(conn) -> None:
    """One row per station printer -- created, or adopted and repaired."""
    if not _table_exists(conn, "print_agents"):
        op.create_table(
            "print_agents",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column(
                "printer_id",
                sa.Integer(),
                sa.ForeignKey("printers.id", name=FK_AGENT_PRINTER, ondelete="RESTRICT"),
                nullable=False,
            ),
            sa.Column("label_uk", sa.String(length=80), server_default="", nullable=False),
            sa.Column(
                "registered_at",
                sa.DateTime(timezone=True),
                server_default=sa.func.now(),
                nullable=False,
            ),
            sa.Column("registered_by_name", sa.String(), nullable=False),
            sa.Column("key_hash", sa.String(length=64), nullable=True),
            sa.Column("enrolled_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("last_report", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
            sa.Column("agent_version", sa.String(length=20), nullable=True),
            sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("revoked_by_name", sa.String(), nullable=True),
            sa.UniqueConstraint("printer_id", name=UQ_AGENT_PRINTER),
            sa.UniqueConstraint("key_hash", name=UQ_AGENT_KEY),
            sa.CheckConstraint(f"key_hash IS NULL OR key_hash ~ '{HASH_RE}'", name=CK_AGENT_KEY),
            sa.CheckConstraint(
                "(key_hash IS NULL) = (enrolled_at IS NULL)", name=CK_AGENT_ENROLLED
            ),
            sa.CheckConstraint(
                "(revoked_at IS NULL) = (revoked_by_name IS NULL)", name=CK_AGENT_REVOKED
            ),
        )
        print("[МІГРАЦІЯ] Таблицю агентів принтерів створено порожньою: 0")
        return

    print("[МІГРАЦІЯ] Таблиця print_agents уже є — приводимо її до вигляду, який очікує сайт")
    op.execute("ALTER TABLE print_agents ADD COLUMN IF NOT EXISTS last_report JSONB")
    # Shape first, repair second, lock third. A `SET NOT NULL` before the repair
    # would fail on exactly the rows the repair exists to remove.
    for name, sql_type, _default, _not_null in AGENT_COLUMNS:
        op.execute(f"ALTER TABLE print_agents ADD COLUMN IF NOT EXISTS {name} {sql_type}")
        op.execute(f"ALTER TABLE print_agents ALTER COLUMN {name} DROP DEFAULT")
        op.execute(f"ALTER TABLE print_agents ALTER COLUMN {name} DROP NOT NULL")
        conn.exec_driver_sql(
            f"ALTER TABLE print_agents ALTER COLUMN {name} TYPE {sql_type} USING {name}::{sql_type}"
        )

    _repair_agents(conn)
    _ensure_id_sequence(conn, "print_agents")

    for name, _sql_type, default, not_null in AGENT_COLUMNS:
        if default is not None:
            conn.exec_driver_sql(f"UPDATE print_agents SET {name} = {default} WHERE {name} IS NULL")
            conn.exec_driver_sql(
                f"ALTER TABLE print_agents ALTER COLUMN {name} SET DEFAULT {default}"
            )
        if not_null:
            conn.exec_driver_sql(f"ALTER TABLE print_agents ALTER COLUMN {name} SET NOT NULL")

    _add_constraint(
        conn,
        "print_agents",
        FK_AGENT_PRINTER,
        "FOREIGN KEY (printer_id) REFERENCES printers (id) ON DELETE RESTRICT",
    )
    _add_constraint(conn, "print_agents", UQ_AGENT_PRINTER, "UNIQUE (printer_id)")
    _add_constraint(conn, "print_agents", UQ_AGENT_KEY, "UNIQUE (key_hash)")
    _add_constraint(
        conn, "print_agents", CK_AGENT_KEY, f"CHECK (key_hash IS NULL OR key_hash ~ '{HASH_RE}')"
    )
    _add_constraint(
        conn,
        "print_agents",
        CK_AGENT_ENROLLED,
        "CHECK ((key_hash IS NULL) = (enrolled_at IS NULL))",
    )
    _add_constraint(
        conn,
        "print_agents",
        CK_AGENT_REVOKED,
        "CHECK ((revoked_at IS NULL) = (revoked_by_name IS NULL))",
    )


def _repair_agents(conn) -> None:
    """Every row the constraints below would throw out, made legal or removed.

    A repair never resurrects a revoked agent and never invents a key: the
    worst it does is put a row back into «registered in the panel, no agent
    enrolled yet», which is a state the panel can act on with one button.
    """
    orphans = conn.exec_driver_sql(
        "SELECT id, printer_id FROM print_agents a WHERE printer_id IS NULL OR NOT EXISTS "
        "(SELECT 1 FROM printers p WHERE p.id = a.printer_id) ORDER BY id"
    ).fetchall()
    for row_id, printer_id in orphans:
        print(f"[МІГРАЦІЯ] Агент #{row_id} стояв на принтері {printer_id}, якого немає — видалено")
    removed = conn.exec_driver_sql(
        "DELETE FROM print_agents a WHERE printer_id IS NULL OR NOT EXISTS "
        "(SELECT 1 FROM printers p WHERE p.id = a.printer_id)"
    ).rowcount

    doubled = conn.exec_driver_sql(
        "DELETE FROM print_agents a USING print_agents b "
        "WHERE a.printer_id = b.printer_id AND a.id > b.id"
    ).rowcount
    print(f"[МІГРАЦІЯ] Зайвих рядків агентів видалено: {removed + doubled}")

    cleared = conn.exec_driver_sql(
        "UPDATE print_agents SET key_hash = NULL, enrolled_at = NULL "
        f"WHERE key_hash IS NOT NULL AND key_hash !~ '{HASH_RE}'"
    ).rowcount
    cleared += conn.exec_driver_sql(
        "UPDATE print_agents a SET key_hash = NULL, enrolled_at = NULL FROM print_agents b "
        "WHERE a.key_hash = b.key_hash AND a.id > b.id"
    ).rowcount
    print(f"[МІГРАЦІЯ] Агентів повернуто в стан «очікує реєстрації»: {cleared}")

    stamped = conn.exec_driver_sql(
        "UPDATE print_agents SET enrolled_at = COALESCE(registered_at, now()) "
        "WHERE key_hash IS NOT NULL AND enrolled_at IS NULL"
    ).rowcount
    stamped += conn.exec_driver_sql(
        "UPDATE print_agents SET enrolled_at = NULL WHERE key_hash IS NULL AND enrolled_at IS NOT NULL"
    ).rowcount
    print(f"[МІГРАЦІЯ] Датам реєстрації агентів повернуто відповідність ключам: {stamped}")

    named = conn.exec_driver_sql(
        f"UPDATE print_agents SET revoked_by_name = '{UNKNOWN_ACTOR}' "
        "WHERE revoked_at IS NOT NULL AND revoked_by_name IS NULL"
    ).rowcount
    named += conn.exec_driver_sql(
        "UPDATE print_agents SET revoked_at = now() "
        "WHERE revoked_by_name IS NOT NULL AND revoked_at IS NULL"
    ).rowcount
    print(f"[МІГРАЦІЯ] Відкликань агентів доповнено до пари «коли і хто»: {named}")


def _workplace_printer(conn) -> None:
    """The table's own printer. NULL is «the one the whole plant prints on»."""
    op.execute("ALTER TABLE workplaces ADD COLUMN IF NOT EXISTS printer_id INTEGER")
    op.execute("ALTER TABLE workplaces ALTER COLUMN printer_id DROP DEFAULT")
    conn.exec_driver_sql(
        "ALTER TABLE workplaces ALTER COLUMN printer_id TYPE INTEGER USING printer_id::INTEGER"
    )

    for code, printer_id in conn.exec_driver_sql(
        "SELECT code, printer_id FROM workplaces w WHERE printer_id IS NOT NULL AND NOT EXISTS "
        "(SELECT 1 FROM printers p WHERE p.id = w.printer_id) ORDER BY code"
    ).fetchall():
        print(
            f"[МІГРАЦІЯ] Стіл «{code}» вказував на принтер {printer_id}, якого немає — "
            "друкуватиме на загальному"
        )
    nulled = conn.exec_driver_sql(
        "UPDATE workplaces w SET printer_id = NULL WHERE printer_id IS NOT NULL AND NOT EXISTS "
        "(SELECT 1 FROM printers p WHERE p.id = w.printer_id)"
    ).rowcount
    _add_constraint(
        conn,
        "workplaces",
        FK_WORKPLACE_PRINTER,
        "FOREIGN KEY (printer_id) REFERENCES printers (id) ON DELETE SET NULL",
    )
    print(f"[МІГРАЦІЯ] Столів із неіснуючим принтером виправлено: {nulled}")


def _runs_table(conn) -> None:
    """The run log. A new table nobody has typed by hand, so no repair step."""
    if _table_exists(conn, "label_runs"):
        print("[МІГРАЦІЯ] Таблиця label_runs уже є — лишаємо записи як є")
        return

    op.create_table(
        "label_runs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "workplace_id",
            sa.Integer(),
            sa.ForeignKey("workplaces.id", name="fk_label_runs_workplace", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "actor_worker_id",
            sa.Integer(),
            sa.ForeignKey("workers.id", name="fk_label_runs_actor", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("printer_code", sa.String(length=40), nullable=False),
        sa.Column("label_kind", sa.String(length=32), nullable=False),
        sa.Column("requested", sa.SmallInteger(), nullable=False),
        sa.Column("printed", sa.SmallInteger(), nullable=True),
        sa.Column("unprinted", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("source", sa.String(length=8), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            f"requested BETWEEN 1 AND {MAX_PER_RUN}", name="ck_label_runs_requested"
        ),
        sa.CheckConstraint(
            "printed IS NULL OR printed BETWEEN 0 AND requested", name="ck_label_runs_printed"
        ),
        sa.CheckConstraint("source IN ('station', 'phone', 'panel')", name="ck_label_runs_source"),
    )
    _add_index(conn, "label_runs", "ix_label_runs_created", "created_at")
    _add_index(conn, "label_runs", "ix_label_runs_actor_created", "actor_worker_id, created_at")
    print("[МІГРАЦІЯ] Журнал запусків друку створено порожнім: 0")


def downgrade() -> None:
    """A rehearsal step, not a rollback plan.

    The key hashes die with `print_agents`: after a rollback and a redeploy
    every station agent has to be enrolled again with a fresh code from the
    panel, because nothing on this side can recover a secret it only ever kept
    the hash of. The run log dies with `label_runs`, and those rows are the only
    record that anybody printed a label at all -- the labels themselves are on
    packs in the shop.

    Dropped in reverse order of the keys: the two tables first, then the two
    columns they point at.
    """
    op.execute("DROP TABLE IF EXISTS label_runs")
    op.execute("DROP TABLE IF EXISTS print_agents")
    op.execute("ALTER TABLE workplaces DROP COLUMN IF EXISTS printer_id")
    op.execute("ALTER TABLE printers DROP COLUMN IF EXISTS transport")
