"""Who seated whom, the idle threshold, a card's sticker, the read-stamp, model status

Revision ID: c3f8b1d6e295
Revises: a7d2e9c4b163
Create Date: 2026-09-24

Batch «Р», the schema half of items «Р-18», «Р-19», «Р-24» and «Р-25». Five
tables, one column or three each, in one file because they land in one 06:30
window: five migrations over one morning would be five deploys, and nothing
here depends on anything else here.

**«Р-18». `workplace_bindings.bound_by_id`.** Until now the only person who
could put somebody at a table was that somebody, with their own phone. A
worker without a phone was therefore never bound, and every scan at his table
went to «нікому не зараховано». The foreman now seats him from the panel, and
the binding has to say so: a disputed credit is answered by who put the person
there. NULL is the person's own scan -- every row written before this file, and
every row the phone writes after it. SET NULL like every pointer at a person in
this table: a deleted card keeps the fact that somebody was seated.

**«Р-18». `production_settings.idle_after_minutes`.** The foremen are told when
a person bound to a table has scanned nothing for this long. 120 by default,
the owner's «два часа» of 20.09.2026, and a CHECK of 30..480: under half an hour
fires on a cigarette break, over eight hours outlasts the shift the notice is
about.

**«Р-19». `battery_configs.preferred_label_kind`.** Which of the two battery
stickers this card prints by default. NULL is «не задано» -- the print tab
then asks -- and it is what every card carries after this file: nobody has
chosen yet, and a migration may not choose for them.

**«Р-24». `worker_ui_settings.seen_changes_at`.** The moment this person last
pressed «Прочитано» under «Нововведення». NULL is «never», which shows every
entry once. No constraint: it is a timestamp, and a timestamp in the future is
only a promise to show nothing until then.

**«Р-25». `catalog_media.status`, `confirmed_at`, `confirmed_by_name`.** The
schema half of the model pipeline, which lands later and only after the
floor's own items: a 500 MB upload is compressed by a worker and waits for the
uploader's «Підтвердити». Every row already stored is `confirmed` -- each one
was uploaded through the 6 MB path, which shows its uploader the report before
anybody else sees the file, and the plant has been serving them since. The
stamp pair stays NULL on those rows: they were confirmed by being uploaded,
and inventing a second moment would put a date in the table nobody pressed a
button at. The pipeline writes the pair when a person confirms a job.

**The downgrade is honest.** The five columns are dropped. The seated-by
pointer, the threshold, the sticker choices and the read-stamps are values a
person typed or an act a person made; each is printed before the drop, so a
morning that goes backwards leaves them in the log.

Every value is spelled out rather than imported from `core.*`
(`f1b3c5e7a802:61-63`).
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c3f8b1d6e295"
down_revision: str | None = "a7d2e9c4b163"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# -- «Р-18» ------------------------------------------------------------------

BOUND_BY_COLUMN = "bound_by_id"
FK_BOUND_BY = "fk_workplace_bindings_bound_by"

IDLE_COLUMN = "idle_after_minutes"
IDLE_DEFAULT = 120
IDLE_MIN = 30
IDLE_MAX = 480
CK_IDLE = "ck_production_settings_idle_after"

# -- «Р-19» ------------------------------------------------------------------

LABEL_COLUMN = "preferred_label_kind"
LABEL_KINDS = ("battery_small", "battery_spec")
CK_LABEL = "ck_battery_configs_preferred_label_kind"

# -- «Р-24» ------------------------------------------------------------------

SEEN_COLUMN = "seen_changes_at"

# -- «Р-25» ------------------------------------------------------------------

STATUS_COLUMN = "status"
MEDIA_STATUSES = ("queued", "processing", "ready", "failed", "confirmed")
CONFIRMED = "confirmed"
CK_STATUS = "ck_catalog_media_status"
CK_CONFIRMED = "ck_catalog_media_confirmed"


def _constraints(conn, table: str) -> set[str]:
    rows = conn.execute(
        sa.text("SELECT conname FROM pg_constraint WHERE conrelid = to_regclass(:t)"),
        {"t": f"public.{table}"},
    ).fetchall()
    return {row[0] for row in rows}


def _drop_constraint(conn, table: str, name: str) -> None:
    if name in _constraints(conn, table):
        op.execute(f"ALTER TABLE {table} DROP CONSTRAINT {name}")


def _quoted(values: Sequence[str]) -> str:
    return ", ".join(f"'{value}'" for value in values)


def _count(conn, sql: str, params: dict | None = None) -> int:
    return int(conn.execute(sa.text(sql), params or {}).scalar_one())


# ==============================================================================
# upgrade
# ==============================================================================


def upgrade() -> None:
    conn = op.get_bind()

    _bound_by(conn)
    _idle_threshold(conn)
    _preferred_label(conn)
    _seen_changes(conn)
    _media_status(conn)


def _bound_by(conn) -> None:
    """Who put this person at the table, when it was not the person."""
    _drop_constraint(conn, "workplace_bindings", FK_BOUND_BY)
    op.execute(f"ALTER TABLE workplace_bindings ADD COLUMN IF NOT EXISTS {BOUND_BY_COLUMN} INTEGER")

    # Repair, before the foreign key: a hand-typed id nobody holds.
    dangling = _count(
        conn,
        f"WITH fixed AS (UPDATE workplace_bindings b SET {BOUND_BY_COLUMN} = NULL "
        f"WHERE b.{BOUND_BY_COLUMN} IS NOT NULL AND NOT EXISTS "
        f"(SELECT 1 FROM workers w WHERE w.id = b.{BOUND_BY_COLUMN}) RETURNING 1) "
        "SELECT count(*) FROM fixed",
    )
    print(f"[МІГРАЦІЯ] Посилань «хто посадив» на неіснуючих людей очищено: {dangling}")

    op.execute(
        f"ALTER TABLE workplace_bindings ADD CONSTRAINT {FK_BOUND_BY} "
        f"FOREIGN KEY ({BOUND_BY_COLUMN}) REFERENCES workers (id) ON DELETE SET NULL"
    )


def _idle_threshold(conn) -> None:
    """The minutes without a scan after which the foremen are told."""
    _drop_constraint(conn, "production_settings", CK_IDLE)
    op.execute(f"ALTER TABLE production_settings ADD COLUMN IF NOT EXISTS {IDLE_COLUMN} INTEGER")

    unset = _count(
        conn,
        f"WITH fixed AS (UPDATE production_settings SET {IDLE_COLUMN} = :default "
        f"WHERE {IDLE_COLUMN} IS NULL RETURNING 1) SELECT count(*) FROM fixed",
        {"default": IDLE_DEFAULT},
    )
    # Clamped rather than reset: somebody who typed 10 meant «soon», and the
    # nearest legal value keeps that intent where 120 would throw it away.
    clamped = _count(
        conn,
        f"WITH fixed AS (UPDATE production_settings SET {IDLE_COLUMN} = "
        f"LEAST(GREATEST({IDLE_COLUMN}, :low), :high) "
        f"WHERE {IDLE_COLUMN} NOT BETWEEN :low AND :high RETURNING 1) "
        "SELECT count(*) FROM fixed",
        {"low": IDLE_MIN, "high": IDLE_MAX},
    )
    print(
        f"[МІГРАЦІЯ] Поріг простою: задано {IDLE_DEFAULT} хв — {unset}, підтягнуто до меж — {clamped}"
    )

    op.execute(
        f"ALTER TABLE production_settings ALTER COLUMN {IDLE_COLUMN} SET DEFAULT {IDLE_DEFAULT}"
    )
    op.execute(f"ALTER TABLE production_settings ALTER COLUMN {IDLE_COLUMN} SET NOT NULL")
    op.execute(
        f"ALTER TABLE production_settings ADD CONSTRAINT {CK_IDLE} "
        f"CHECK ({IDLE_COLUMN} BETWEEN {IDLE_MIN} AND {IDLE_MAX})"
    )


def _preferred_label(conn) -> None:
    """Which battery sticker a card prints by default; NULL is «не задано»."""
    _drop_constraint(conn, "battery_configs", CK_LABEL)
    op.execute(f"ALTER TABLE battery_configs ADD COLUMN IF NOT EXISTS {LABEL_COLUMN} VARCHAR(16)")
    op.execute(f"ALTER TABLE battery_configs ALTER COLUMN {LABEL_COLUMN} DROP DEFAULT")

    unknown = _count(
        conn,
        f"WITH fixed AS (UPDATE battery_configs SET {LABEL_COLUMN} = NULL "
        f"WHERE {LABEL_COLUMN} IS NOT NULL "
        f"AND {LABEL_COLUMN} <> ALL(CAST(:kinds AS text[])) RETURNING 1) "
        "SELECT count(*) FROM fixed",
        {"kinds": list(LABEL_KINDS)},
    )
    print(f"[МІГРАЦІЯ] Невідомих розмірів наклейки знято (стало «не задано»): {unknown}")

    op.execute(
        f"ALTER TABLE battery_configs ADD CONSTRAINT {CK_LABEL} "
        f"CHECK ({LABEL_COLUMN} IS NULL OR {LABEL_COLUMN} IN ({_quoted(LABEL_KINDS)}))"
    )


def _seen_changes(conn) -> None:
    """When this person last read «Нововведення»."""
    op.execute(
        f"ALTER TABLE worker_ui_settings ADD COLUMN IF NOT EXISTS {SEEN_COLUMN} "
        "TIMESTAMP WITH TIME ZONE"
    )
    read = _count(conn, f"SELECT count(*) FROM worker_ui_settings WHERE {SEEN_COLUMN} IS NOT NULL")
    print(f"[МІГРАЦІЯ] Людей, що вже прочитали «Нововведення»: {read}")


def _media_status(conn) -> None:
    """Where a catalogue file stands, and who confirmed it."""
    _drop_constraint(conn, "catalog_media", CK_STATUS)
    _drop_constraint(conn, "catalog_media", CK_CONFIRMED)

    op.execute(f"ALTER TABLE catalog_media ADD COLUMN IF NOT EXISTS {STATUS_COLUMN} VARCHAR(12)")
    op.execute(
        "ALTER TABLE catalog_media ADD COLUMN IF NOT EXISTS confirmed_at TIMESTAMP WITH TIME ZONE"
    )
    op.execute("ALTER TABLE catalog_media ADD COLUMN IF NOT EXISTS confirmed_by_name VARCHAR(120)")

    # Every file already stored is being served today, so «confirmed» is the
    # true state of each one -- including a row whose status somebody typed.
    marked = _count(
        conn,
        f"WITH fixed AS (UPDATE catalog_media SET {STATUS_COLUMN} = :confirmed "
        f"WHERE {STATUS_COLUMN} IS NULL "
        f"OR {STATUS_COLUMN} <> ALL(CAST(:statuses AS text[])) RETURNING 1) "
        "SELECT count(*) FROM fixed",
        {"confirmed": CONFIRMED, "statuses": list(MEDIA_STATUSES)},
    )
    print(f"[МІГРАЦІЯ] Файлів каталогу позначено підтвердженими: {marked}")

    # Repair before the pair CHECK: half a stamp, or a stamp on a row that is
    # not confirmed.
    half = _count(
        conn,
        "WITH fixed AS (UPDATE catalog_media SET confirmed_at = NULL, confirmed_by_name = NULL "
        "WHERE (confirmed_at IS NULL) <> (confirmed_by_name IS NULL) "
        f"OR (confirmed_at IS NOT NULL AND {STATUS_COLUMN} <> :confirmed) RETURNING 1) "
        "SELECT count(*) FROM fixed",
        {"confirmed": CONFIRMED},
    )
    print(f"[МІГРАЦІЯ] Неповних відміток підтвердження очищено: {half}")

    op.execute(f"ALTER TABLE catalog_media ALTER COLUMN {STATUS_COLUMN} SET DEFAULT '{CONFIRMED}'")
    op.execute(f"ALTER TABLE catalog_media ALTER COLUMN {STATUS_COLUMN} SET NOT NULL")
    op.execute(
        f"ALTER TABLE catalog_media ADD CONSTRAINT {CK_STATUS} "
        f"CHECK ({STATUS_COLUMN} IN ({_quoted(MEDIA_STATUSES)}))"
    )
    op.execute(
        f"ALTER TABLE catalog_media ADD CONSTRAINT {CK_CONFIRMED} "
        "CHECK ((confirmed_at IS NULL) = (confirmed_by_name IS NULL) "
        f"AND (confirmed_at IS NULL OR {STATUS_COLUMN} = '{CONFIRMED}'))"
    )


# ==============================================================================
# downgrade
# ==============================================================================


def downgrade() -> None:
    conn = op.get_bind()

    _print_what_cannot_come_back(conn)

    _drop_constraint(conn, "catalog_media", CK_CONFIRMED)
    _drop_constraint(conn, "catalog_media", CK_STATUS)
    op.execute("ALTER TABLE catalog_media DROP COLUMN IF EXISTS confirmed_by_name")
    op.execute("ALTER TABLE catalog_media DROP COLUMN IF EXISTS confirmed_at")
    op.execute(f"ALTER TABLE catalog_media DROP COLUMN IF EXISTS {STATUS_COLUMN}")

    op.execute(f"ALTER TABLE worker_ui_settings DROP COLUMN IF EXISTS {SEEN_COLUMN}")

    _drop_constraint(conn, "battery_configs", CK_LABEL)
    op.execute(f"ALTER TABLE battery_configs DROP COLUMN IF EXISTS {LABEL_COLUMN}")

    _drop_constraint(conn, "production_settings", CK_IDLE)
    op.execute(f"ALTER TABLE production_settings DROP COLUMN IF EXISTS {IDLE_COLUMN}")

    _drop_constraint(conn, "workplace_bindings", FK_BOUND_BY)
    op.execute(f"ALTER TABLE workplace_bindings DROP COLUMN IF EXISTS {BOUND_BY_COLUMN}")


def _print_what_cannot_come_back(conn) -> None:
    """Every value a person typed or an act a person made, one line each."""
    seated = _count(
        conn, f"SELECT count(*) FROM workplace_bindings WHERE {BOUND_BY_COLUMN} IS NOT NULL"
    )
    print(f"[МІГРАЦІЯ] Посадок бригадиром, чий автор буде втрачено: {seated}")

    threshold = conn.execute(
        sa.text(f"SELECT {IDLE_COLUMN} FROM production_settings WHERE id = 1")
    ).scalar()
    print(f"[МІГРАЦІЯ] Поріг простою, який буде втрачено: {threshold} хв")

    rows = conn.execute(
        sa.text(
            f"SELECT name, {LABEL_COLUMN} FROM battery_configs "
            f"WHERE {LABEL_COLUMN} IS NOT NULL ORDER BY name"
        )
    ).fetchall()
    print(f"[МІГРАЦІЯ] Карток із вибраною наклейкою, вибір яких буде втрачено: {len(rows)}")
    for name, label_kind in rows:
        print(f"[МІГРАЦІЯ]   {name}: {label_kind}")

    read = _count(conn, f"SELECT count(*) FROM worker_ui_settings WHERE {SEEN_COLUMN} IS NOT NULL")
    print(f"[МІГРАЦІЯ] Відміток «Прочитано» у «Нововведеннях» буде втрачено: {read}")

    waiting = _count(
        conn,
        f"SELECT count(*) FROM catalog_media WHERE {STATUS_COLUMN} <> :confirmed",
        {"confirmed": CONFIRMED},
    )
    print(f"[МІГРАЦІЯ] Файлів каталогу, що ще не підтверджені (стануть видимими всім): {waiting}")
