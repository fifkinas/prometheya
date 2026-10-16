"""History the director voids is kept, not deleted: `voided_attendances`, the
payout void as a status, and the `duplicate` archive reason

Revision ID: f3a8c6d2e914
Revises: b9d4e2a7c813
Create Date: 2026-10-16

Item «Ш-6», the migration bundle «Ш-3» owed (the owner's rule of 16.10.2026:
«ничего не удаляется; вся информация за всё время»). Three changes, all
additive:

  * **`voided_attendances`** -- where «Скинути явку» puts the marks it removes.
    Every column of `attendances` except `id`, same name and type, with no
    foreign key but `worker_id` (`shift_id` stays a plain integer: the shift
    may leave by a window later), plus `original_id`, `work_date`,
    `shift_foreman_name` (the shift's foreman, a copied name), `audit` (the
    row's `attendance_audit` lines frozen as a JSONB list), `voided_at`,
    `voided_by_id`, `voided_by_name` and `reason` (`reset_worker` /
    `reset_day`, `ck_voided_attendances_reason`). The live table is untouched:
    its unique key and its fourteen readers stay as they are.
  * **The payout void is a status.** `payouts` gains `voided_at`,
    `voided_by_id`, `voided_by_name`; `paid_days` gains `voided_at` (stamped
    with the payout's); the constraint `uq_paid_days_worker_date` becomes the
    partial unique index `uq_paid_days_worker_date_live` on `(worker_id,
    work_date) WHERE voided_at IS NULL`, so a voided day can be paid again.
  * **`ck_workers_archive_reason` learns `'duplicate'`**, and archived rows with
    no reason whose latest archive line in `worker_journal` starts
    «Архівовано як дубль реєстрації» are backfilled to it («Ш-3» stored those
    as NULL).

**Repair, then constrain (invariant 10).** What somebody built by hand is
adopted, never refused:

  * a hand-made `voided_attendances` gets every missing column; an `audit` that
    is not JSONB is converted -- text that is not JSON is emptied to `[]` and
    named, a JSON value that is not a list becomes the list's one element; the
    NOT NULL columns are filled where empty (a mark's flags and hours as the
    payroll merge reads a NULL: false and 0; a date from the shift, else from
    the void; an unknown reason as `reset_worker`, named); then the keys, the
    CHECK and the indexes;
  * a `voided_at` held as text on `payouts` or `paid_days` is read as the
    instant it spells; text that spells no instant is a void somebody meant
    and becomes the moment of the deploy, named; the days then follow their
    payout's stamp;
  * two live receipt lines for one person's day (possible only where somebody
    dropped the old constraint) keep the first and void the later, named;
  * a hand-made `uq_paid_days_worker_date_live` with the canonical definition
    is adopted, any other index of that name is replaced;
  * an archive reason the CHECK does not know is named in the log and left as
    it is -- the new CHECK is created NOT VALID and validated only when no such
    row is left.

**The downgrade is the one place the rule yields** -- the data goes, and the log
says how much: `voided_attendances` is dropped with every mark in it; a voided
receipt is deleted with its days (one release back a voided receipt does not
exist, and leaving it would make its days look paid); the partial index goes
back to the constraint; the five columns are dropped; `'duplicate'` rows are set
to NULL and the two-word CHECK restored.

Every value is spelled out rather than imported from `core.*` or `services.*`:
a migration has to reproduce 16 October 2026 forever. Every SQL string
interpolates constants only (M2-20l), so `test_sql_surface.py` needs no entry.
The work is done by `apply(conn)` and `revert(conn)` over a plain connection,
so `tests/test_sh_schema.py` runs the same code the deploy runs, inside its own
rolled-back transaction.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "f3a8c6d2e914"
down_revision: str | None = "b9d4e2a7c813"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

VOIDED = "voided_attendances"
VOIDED_PK = "voided_attendances_pkey"
FK_VOIDED_WORKER = "voided_attendances_worker_id_fkey"
FK_VOIDED_ACTOR = "voided_attendances_voided_by_id_fkey"
CK_VOIDED_REASON = "ck_voided_attendances_reason"
IX_VOIDED_WORKER_DATE = "ix_voided_attendances_worker_date"
IX_VOIDED_AT = "ix_voided_attendances_voided_at"
REASON_CHECK = "reason IN ('reset_worker', 'reset_day')"
DEFAULT_REASON = "reset_worker"

FK_PAYOUT_ACTOR = "payouts_voided_by_id_fkey"
OLD_UNIQUE = "uq_paid_days_worker_date"
LIVE_UNIQUE = "uq_paid_days_worker_date_live"

CK_ARCHIVE = "ck_workers_archive_reason"
ARCHIVE_CHECK = (
    "archive_reason IS NULL OR archive_reason IN ('dismissed', 'internship_failed', 'duplicate')"
)
OLD_ARCHIVE_CHECK = "archive_reason IS NULL OR archive_reason IN ('dismissed', 'internship_failed')"
KNOWN_REASONS = ("dismissed", "internship_failed", "duplicate")
DUPLICATE_LINE = "Архівовано як дубль реєстрації"

TABLE_EXISTS = "SELECT to_regclass(:t) IS NOT NULL"
COLUMN_TYPE = (
    "SELECT data_type FROM information_schema.columns "
    "WHERE table_schema = 'public' AND table_name = :t AND column_name = :c"
)

# ------------------------------------------------------------------------------
# voided_attendances
# ------------------------------------------------------------------------------

CREATE_VOIDED = f"""
CREATE TABLE {VOIDED} (
    id SERIAL NOT NULL,
    shift_id INTEGER NULL,
    worker_id INTEGER NULL,
    is_present BOOLEAN NOT NULL DEFAULT true,
    hours INTEGER NOT NULL DEFAULT 9,
    minutes INTEGER NOT NULL DEFAULT 0,
    absence_reason VARCHAR NULL,
    edited_by_id INTEGER NULL,
    is_auto_self BOOLEAN NOT NULL DEFAULT false,
    comment VARCHAR NULL,
    spec_code VARCHAR NULL,
    marked_at TIMESTAMP WITH TIME ZONE NULL,
    locked_at TIMESTAMP WITH TIME ZONE NULL,
    locked_by_id INTEGER NULL,
    original_id INTEGER NOT NULL,
    work_date DATE NOT NULL,
    shift_foreman_name VARCHAR NOT NULL DEFAULT '',
    audit JSONB NOT NULL DEFAULT '[]'::jsonb,
    voided_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),
    voided_by_id INTEGER NULL,
    voided_by_name VARCHAR NOT NULL,
    reason VARCHAR(16) NOT NULL,
    CONSTRAINT {VOIDED_PK} PRIMARY KEY (id),
    CONSTRAINT {FK_VOIDED_WORKER} FOREIGN KEY (worker_id)
        REFERENCES workers (id) ON DELETE SET NULL,
    CONSTRAINT {FK_VOIDED_ACTOR} FOREIGN KEY (voided_by_id)
        REFERENCES workers (id) ON DELETE SET NULL,
    CONSTRAINT {CK_VOIDED_REASON} CHECK ({REASON_CHECK})
)
"""
VOIDED_INDEXES = (
    f"CREATE INDEX IF NOT EXISTS {IX_VOIDED_WORKER_DATE} ON {VOIDED} (worker_id, work_date)",
    f"CREATE INDEX IF NOT EXISTS {IX_VOIDED_AT} ON {VOIDED} (voided_at)",
)

# A hand-made table: every canonical column it lacks, nullable first.
VOIDED_ADD_COLUMNS = (
    f"ALTER TABLE {VOIDED} "
    "ADD COLUMN IF NOT EXISTS id SERIAL, "
    "ADD COLUMN IF NOT EXISTS shift_id INTEGER, "
    "ADD COLUMN IF NOT EXISTS worker_id INTEGER, "
    "ADD COLUMN IF NOT EXISTS is_present BOOLEAN, "
    "ADD COLUMN IF NOT EXISTS hours INTEGER, "
    "ADD COLUMN IF NOT EXISTS minutes INTEGER, "
    "ADD COLUMN IF NOT EXISTS absence_reason VARCHAR, "
    "ADD COLUMN IF NOT EXISTS edited_by_id INTEGER, "
    "ADD COLUMN IF NOT EXISTS is_auto_self BOOLEAN, "
    "ADD COLUMN IF NOT EXISTS comment VARCHAR, "
    "ADD COLUMN IF NOT EXISTS spec_code VARCHAR, "
    "ADD COLUMN IF NOT EXISTS marked_at TIMESTAMP WITH TIME ZONE, "
    "ADD COLUMN IF NOT EXISTS locked_at TIMESTAMP WITH TIME ZONE, "
    "ADD COLUMN IF NOT EXISTS locked_by_id INTEGER, "
    "ADD COLUMN IF NOT EXISTS original_id INTEGER, "
    "ADD COLUMN IF NOT EXISTS work_date DATE, "
    "ADD COLUMN IF NOT EXISTS shift_foreman_name VARCHAR, "
    "ADD COLUMN IF NOT EXISTS audit JSONB, "
    "ADD COLUMN IF NOT EXISTS voided_at TIMESTAMP WITH TIME ZONE, "
    "ADD COLUMN IF NOT EXISTS voided_by_id INTEGER, "
    "ADD COLUMN IF NOT EXISTS voided_by_name VARCHAR, "
    "ADD COLUMN IF NOT EXISTS reason VARCHAR"
)
VOIDED_DROP_CHECK = f"ALTER TABLE {VOIDED} DROP CONSTRAINT IF EXISTS {CK_VOIDED_REASON}"

# Whether a text parses as JSON, row by row, without one bad row aborting the
# statement. A temporary function: it lives for this session only.
IS_JSON_FUNCTION = """
CREATE OR REPLACE FUNCTION pg_temp.sh6_is_json(value text) RETURNS boolean
LANGUAGE plpgsql IMMUTABLE AS $$
BEGIN
    PERFORM value::jsonb;
    RETURN true;
EXCEPTION WHEN others THEN
    RETURN false;
END $$
"""
AUDIT_TO_TEXT = f"ALTER TABLE {VOIDED} ALTER COLUMN audit TYPE TEXT USING CAST(audit AS text)"
AUDIT_NOT_JSON = (
    f"SELECT id, left(audit, 40) FROM {VOIDED} "
    "WHERE audit IS NOT NULL AND NOT pg_temp.sh6_is_json(audit) ORDER BY id"
)
AUDIT_EMPTY_NOT_JSON = (
    f"UPDATE {VOIDED} SET audit = '[]' WHERE audit IS NOT NULL AND NOT pg_temp.sh6_is_json(audit)"
)
AUDIT_TO_JSONB = f"ALTER TABLE {VOIDED} ALTER COLUMN audit TYPE JSONB USING CAST(audit AS jsonb)"
AUDIT_NOT_A_LIST = (
    f"UPDATE {VOIDED} SET audit = jsonb_build_array(audit) "
    "WHERE audit IS NOT NULL AND jsonb_typeof(audit) <> 'array' RETURNING id"
)
DROP_IS_JSON_FUNCTION = "DROP FUNCTION IF EXISTS pg_temp.sh6_is_json(text)"

DATE_FROM_SHIFT = (
    f"UPDATE {VOIDED} v SET work_date = s.date FROM shifts s "
    "WHERE v.work_date IS NULL AND s.id = v.shift_id"
)
DATE_FROM_VOID = (
    f"UPDATE {VOIDED} SET work_date = CAST(COALESCE(voided_at, now()) AS date) "
    "WHERE work_date IS NULL RETURNING id"
)
UNKNOWN_REASON = (
    f"WITH found AS (SELECT id AS row_id, reason AS was FROM {VOIDED} "
    "WHERE reason IS NULL OR reason NOT IN ('reset_worker', 'reset_day')) "
    f"UPDATE {VOIDED} v SET reason = :fallback FROM found WHERE v.id = found.row_id "
    "RETURNING found.row_id, found.was"
)
FILL_VOIDED = (
    f"UPDATE {VOIDED} SET "
    "is_present = COALESCE(is_present, false), "
    "hours = COALESCE(hours, 0), "
    "minutes = COALESCE(minutes, 0), "
    "is_auto_self = COALESCE(is_auto_self, false), "
    "original_id = COALESCE(original_id, 0), "
    "shift_foreman_name = COALESCE(shift_foreman_name, ''), "
    "audit = COALESCE(audit, '[]'::jsonb), "
    "voided_at = COALESCE(voided_at, now()), "
    "voided_by_name = COALESCE(voided_by_name, '') "
    "WHERE is_present IS NULL OR hours IS NULL OR minutes IS NULL OR is_auto_self IS NULL "
    "OR original_id IS NULL OR shift_foreman_name IS NULL OR audit IS NULL "
    "OR voided_at IS NULL OR voided_by_name IS NULL"
)
VOIDED_NAMING_NOBODY = (
    f"UPDATE {VOIDED} v SET {{column}} = NULL WHERE {{column}} IS NOT NULL "
    "AND NOT EXISTS (SELECT 1 FROM workers w WHERE w.id = v.{column})"
)
VOIDED_CONSTRAIN = (
    f"ALTER TABLE {VOIDED} "
    "ALTER COLUMN reason TYPE VARCHAR(16), "
    "ALTER COLUMN is_present SET DEFAULT true, ALTER COLUMN is_present SET NOT NULL, "
    "ALTER COLUMN hours SET DEFAULT 9, ALTER COLUMN hours SET NOT NULL, "
    "ALTER COLUMN minutes SET DEFAULT 0, ALTER COLUMN minutes SET NOT NULL, "
    "ALTER COLUMN is_auto_self SET DEFAULT false, ALTER COLUMN is_auto_self SET NOT NULL, "
    "ALTER COLUMN original_id SET NOT NULL, "
    "ALTER COLUMN work_date SET NOT NULL, "
    "ALTER COLUMN shift_foreman_name SET DEFAULT '', "
    "ALTER COLUMN shift_foreman_name SET NOT NULL, "
    "ALTER COLUMN audit SET DEFAULT '[]'::jsonb, ALTER COLUMN audit SET NOT NULL, "
    "ALTER COLUMN voided_at SET DEFAULT now(), ALTER COLUMN voided_at SET NOT NULL, "
    "ALTER COLUMN voided_by_name SET NOT NULL, "
    "ALTER COLUMN reason SET NOT NULL"
)
HAS_PRIMARY_KEY = (
    "SELECT count(*) FROM pg_constraint WHERE conrelid = to_regclass(:t) AND contype = 'p'"
)
ADD_VOIDED_PK = f"ALTER TABLE {VOIDED} ADD CONSTRAINT {VOIDED_PK} PRIMARY KEY (id)"
HAS_KEY_ON = (
    "SELECT count(*) FROM pg_constraint c "
    "JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = ANY(c.conkey) "
    "WHERE c.conrelid = to_regclass(:t) AND c.contype = 'f' AND a.attname = :c"
)
ADD_VOIDED_WORKER_KEY = (
    f"ALTER TABLE {VOIDED} ADD CONSTRAINT {FK_VOIDED_WORKER} FOREIGN KEY (worker_id) "
    "REFERENCES workers (id) ON DELETE SET NULL"
)
ADD_VOIDED_ACTOR_KEY = (
    f"ALTER TABLE {VOIDED} ADD CONSTRAINT {FK_VOIDED_ACTOR} FOREIGN KEY (voided_by_id) "
    "REFERENCES workers (id) ON DELETE SET NULL"
)
ADD_VOIDED_CHECK = f"ALTER TABLE {VOIDED} ADD CONSTRAINT {CK_VOIDED_REASON} CHECK ({REASON_CHECK})"

# ------------------------------------------------------------------------------
# payouts / paid_days
# ------------------------------------------------------------------------------

PAYOUTS_ADD_COLUMNS = (
    "ALTER TABLE payouts "
    "ADD COLUMN IF NOT EXISTS voided_at TIMESTAMP WITH TIME ZONE, "
    "ADD COLUMN IF NOT EXISTS voided_by_id INTEGER, "
    "ADD COLUMN IF NOT EXISTS voided_by_name VARCHAR(120)"
)
PAID_DAYS_ADD_COLUMN = (
    "ALTER TABLE paid_days ADD COLUMN IF NOT EXISTS voided_at TIMESTAMP WITH TIME ZONE"
)
# An instant spelled as text: an ISO date, with or without the time.
INSTANT = r"^\s*[0-9]{4}-[0-9]{2}-[0-9]{2}([ T][0-9:.+\-]*)?\s*$"
STAMP_NOT_AN_INSTANT = (
    "SELECT id, CAST(voided_at AS text) FROM {table} "
    "WHERE voided_at IS NOT NULL AND trim(CAST(voided_at AS text)) <> '' "
    "AND CAST(voided_at AS text) !~ :rule ORDER BY id"
)
STAMP_TO_TIMESTAMPTZ = (
    "ALTER TABLE {table} ALTER COLUMN voided_at TYPE TIMESTAMP WITH TIME ZONE USING CASE "
    "WHEN voided_at IS NULL OR trim(CAST(voided_at AS text)) = '' THEN NULL "
    "WHEN CAST(voided_at AS text) ~ "
    "'^[[:space:]]*[0-9]{{4}}-[0-9]{{2}}-[0-9]{{2}}([ T][0-9:.+-]*)?[[:space:]]*$' "
    "THEN CAST(trim(CAST(voided_at AS text)) AS timestamp with time zone) "
    "ELSE now() END"
)
ACTOR_TO_INTEGER = (
    "ALTER TABLE payouts ALTER COLUMN voided_by_id TYPE INTEGER USING CASE "
    "WHEN CAST(voided_by_id AS text) ~ '^[[:space:]]*[0-9]{1,9}[[:space:]]*$' "
    "THEN trim(CAST(voided_by_id AS text))::integer END"
)
NAME_TO_VARCHAR = (
    "ALTER TABLE payouts ALTER COLUMN voided_by_name TYPE VARCHAR(120) "
    "USING left(CAST(voided_by_name AS text), 120)"
)
PAYOUT_ACTOR_NAMING_NOBODY = (
    "UPDATE payouts p SET voided_by_id = NULL WHERE voided_by_id IS NOT NULL "
    "AND NOT EXISTS (SELECT 1 FROM workers w WHERE w.id = p.voided_by_id)"
)
ADD_PAYOUT_ACTOR_KEY = (
    f"ALTER TABLE payouts ADD CONSTRAINT {FK_PAYOUT_ACTOR} FOREIGN KEY (voided_by_id) "
    "REFERENCES workers (id) ON DELETE SET NULL"
)
# The days carry their payout's stamp, whichever of the two a hand wrote.
DAYS_FOLLOW_PAYOUT = (
    "UPDATE paid_days d SET voided_at = p.voided_at FROM payouts p "
    "WHERE p.id = d.payout_id AND d.voided_at IS DISTINCT FROM p.voided_at"
)
DROP_OLD_UNIQUE = f"ALTER TABLE paid_days DROP CONSTRAINT IF EXISTS {OLD_UNIQUE}"
# A plain index of the old name (somebody re-created the key as an index).
DROP_OLD_UNIQUE_INDEX = f"DROP INDEX IF EXISTS {OLD_UNIQUE}"
LIVE_TWINS = (
    "WITH ranked AS (SELECT id, worker_id, work_date, row_number() OVER "
    "(PARTITION BY worker_id, work_date ORDER BY id) AS n FROM paid_days "
    "WHERE voided_at IS NULL AND worker_id IS NOT NULL) "
    "UPDATE paid_days d SET voided_at = now() FROM ranked "
    "WHERE d.id = ranked.id AND ranked.n > 1 "
    "RETURNING d.id, d.worker_id, d.work_date"
)
LIVE_UNIQUE_DEF = "SELECT indexdef FROM pg_indexes WHERE schemaname = 'public' AND indexname = :i"
DROP_LIVE_UNIQUE = f"DROP INDEX IF EXISTS {LIVE_UNIQUE}"
CREATE_LIVE_UNIQUE = (
    f"CREATE UNIQUE INDEX {LIVE_UNIQUE} ON paid_days (worker_id, work_date) WHERE voided_at IS NULL"
)

# ------------------------------------------------------------------------------
# the archive reason
# ------------------------------------------------------------------------------

DROP_ARCHIVE_CHECK = f"ALTER TABLE workers DROP CONSTRAINT IF EXISTS {CK_ARCHIVE}"
UNKNOWN_ARCHIVE_REASONS = (
    "SELECT id, full_name, archive_reason FROM workers "
    "WHERE archive_reason IS NOT NULL AND archive_reason <> ALL(:known) ORDER BY id"
)
ADD_ARCHIVE_CHECK = (
    f"ALTER TABLE workers ADD CONSTRAINT {CK_ARCHIVE} CHECK ({ARCHIVE_CHECK}) NOT VALID"
)
VALIDATE_ARCHIVE_CHECK = f"ALTER TABLE workers VALIDATE CONSTRAINT {CK_ARCHIVE}"
# The latest archive line decides: a card archived as a duplicate, restored and
# archived again for another reason is not a duplicate now.
BACKFILL_DUPLICATE = (
    "UPDATE workers w SET archive_reason = 'duplicate' "
    "WHERE w.archived_at IS NOT NULL AND w.archive_reason IS NULL AND ("
    "SELECT j.details FROM worker_journal j WHERE j.worker_id = w.id "
    "AND j.action_type = 'archive' ORDER BY j.created_at DESC, j.id DESC LIMIT 1"
    ") LIKE :line RETURNING w.id"
)

# ------------------------------------------------------------------------------
# downgrade
# ------------------------------------------------------------------------------

COUNT_VOIDED = f"SELECT count(*) FROM {VOIDED}"
DROP_VOIDED = f"DROP TABLE IF EXISTS {VOIDED}"
VOIDED_RECEIPTS = (
    "SELECT count(*), COALESCE(sum(total_amount), 0) FROM payouts WHERE voided_at IS NOT NULL"
)
DELETE_VOIDED_RECEIPTS = "DELETE FROM payouts WHERE voided_at IS NOT NULL"
# A day of a live payout stamped voided would collide with the constraint;
# only a hand could have written one, and the receipt it belongs to is live.
DELETE_VOIDED_DAYS = "DELETE FROM paid_days WHERE voided_at IS NOT NULL"
ADD_OLD_UNIQUE = f"ALTER TABLE paid_days ADD CONSTRAINT {OLD_UNIQUE} UNIQUE (worker_id, work_date)"
DROP_PAYOUT_COLUMNS = (
    "ALTER TABLE payouts DROP COLUMN IF EXISTS voided_at, "
    "DROP COLUMN IF EXISTS voided_by_id, DROP COLUMN IF EXISTS voided_by_name"
)
DROP_PAID_DAYS_COLUMN = "ALTER TABLE paid_days DROP COLUMN IF EXISTS voided_at"
DUPLICATES_TO_NULL = "UPDATE workers SET archive_reason = NULL WHERE archive_reason = 'duplicate'"
ADD_OLD_ARCHIVE_CHECK = (
    f"ALTER TABLE workers ADD CONSTRAINT {CK_ARCHIVE} CHECK ({OLD_ARCHIVE_CHECK}) NOT VALID"
)


def _exists(conn, table: str) -> bool:
    return bool(conn.execute(sa.text(TABLE_EXISTS), {"t": f"public.{table}"}).scalar())


def _column_type(conn, table: str, column: str) -> str | None:
    return conn.execute(sa.text(COLUMN_TYPE), {"t": table, "c": column}).scalar()


# ==============================================================================
# upgrade
# ==============================================================================


def _adopt_audit(conn) -> None:
    """An `audit` that is not JSONB, brought to a JSONB list."""
    kind = _column_type(conn, VOIDED, "audit")
    if kind != "jsonb":
        conn.exec_driver_sql(IS_JSON_FUNCTION)
        if kind not in ("text", "character varying"):
            conn.exec_driver_sql(AUDIT_TO_TEXT)
        for row_id, shown in conn.exec_driver_sql(AUDIT_NOT_JSON):
            print(
                f"[МІГРАЦІЯ] {VOIDED}.{row_id}: слід правок «{shown}» не є JSON — "
                "записано порожній список"
            )
        conn.exec_driver_sql(AUDIT_EMPTY_NOT_JSON)
        conn.exec_driver_sql(AUDIT_TO_JSONB)
        conn.exec_driver_sql(DROP_IS_JSON_FUNCTION)
    wrapped = conn.exec_driver_sql(AUDIT_NOT_A_LIST).fetchall()
    if wrapped:
        print(f"[МІГРАЦІЯ] {VOIDED}: слід правок не списком загорнуто в список: {len(wrapped)}")


def adopt_voided(conn) -> None:
    """A hand-made `voided_attendances` brought to the canon."""
    print(f"[МІГРАЦІЯ] Таблиця {VOIDED} уже є — приводимо її до канону")
    conn.exec_driver_sql(VOIDED_DROP_CHECK)
    conn.exec_driver_sql(VOIDED_ADD_COLUMNS)
    _adopt_audit(conn)

    conn.exec_driver_sql(DATE_FROM_SHIFT)
    dated = conn.exec_driver_sql(DATE_FROM_VOID).fetchall()
    if dated:
        print(
            f"[МІГРАЦІЯ] {VOIDED}: рядків без дати й без зміни — дату взято з моменту "
            f"скидання: {len(dated)}"
        )
    for row_id, was in conn.execute(sa.text(UNKNOWN_REASON), {"fallback": DEFAULT_REASON}):
        shown = "порожньо" if was is None else f"«{was}»"
        print(
            f"[МІГРАЦІЯ] {VOIDED}.{row_id}: причина {shown} невідома — записано «{DEFAULT_REASON}»"
        )
    conn.exec_driver_sql(FILL_VOIDED)
    for column in ("worker_id", "voided_by_id"):
        nobody = conn.exec_driver_sql(VOIDED_NAMING_NOBODY.format(column=column)).rowcount
        if nobody:
            print(f"[МІГРАЦІЯ] {VOIDED}.{column}: посилань на неіснуючих людей очищено: {nobody}")

    conn.exec_driver_sql(VOIDED_CONSTRAIN)
    if not conn.execute(sa.text(HAS_PRIMARY_KEY), {"t": f"public.{VOIDED}"}).scalar():
        conn.exec_driver_sql(ADD_VOIDED_PK)
    if not conn.execute(sa.text(HAS_KEY_ON), {"t": f"public.{VOIDED}", "c": "worker_id"}).scalar():
        conn.exec_driver_sql(ADD_VOIDED_WORKER_KEY)
    if not conn.execute(
        sa.text(HAS_KEY_ON), {"t": f"public.{VOIDED}", "c": "voided_by_id"}
    ).scalar():
        conn.exec_driver_sql(ADD_VOIDED_ACTOR_KEY)
    conn.exec_driver_sql(ADD_VOIDED_CHECK)


def _adopt_stamp(conn, table: str) -> None:
    """A `voided_at` somebody added as text, read as the instant it spells."""
    kind = _column_type(conn, table, "voided_at")
    if kind == "timestamp with time zone":
        return
    for row_id, shown in conn.execute(
        sa.text(STAMP_NOT_AN_INSTANT.format(table=table)), {"rule": INSTANT}
    ):
        print(
            f"[МІГРАЦІЯ] {table}.{row_id}: позначка скасування «{shown}» не є датою — "
            "записано момент міграції"
        )
    conn.exec_driver_sql(STAMP_TO_TIMESTAMPTZ.format(table=table))


def payout_void(conn) -> None:
    """The five columns, the days following their payout, the partial unique index."""
    conn.exec_driver_sql(PAYOUTS_ADD_COLUMNS)
    conn.exec_driver_sql(PAID_DAYS_ADD_COLUMN)
    _adopt_stamp(conn, "payouts")
    _adopt_stamp(conn, "paid_days")
    if _column_type(conn, "payouts", "voided_by_id") != "integer":
        conn.exec_driver_sql(ACTOR_TO_INTEGER)
    if _column_type(conn, "payouts", "voided_by_name") != "character varying":
        conn.exec_driver_sql(NAME_TO_VARCHAR)
    nobody = conn.exec_driver_sql(PAYOUT_ACTOR_NAMING_NOBODY).rowcount
    if nobody:
        print(f"[МІГРАЦІЯ] payouts.voided_by_id: посилань на неіснуючих людей очищено: {nobody}")
    if not conn.execute(sa.text(HAS_KEY_ON), {"t": "public.payouts", "c": "voided_by_id"}).scalar():
        conn.exec_driver_sql(ADD_PAYOUT_ACTOR_KEY)
    followed = conn.exec_driver_sql(DAYS_FOLLOW_PAYOUT).rowcount
    if followed:
        print(
            f"[МІГРАЦІЯ] paid_days: днів, що не збігалися зі своєю виплатою щодо скасування, "
            f"вирівняно: {followed}"
        )

    conn.exec_driver_sql(DROP_OLD_UNIQUE)
    conn.exec_driver_sql(DROP_OLD_UNIQUE_INDEX)
    for day_id, worker_id, work_date in conn.exec_driver_sql(LIVE_TWINS):
        print(
            f"[МІГРАЦІЯ] paid_days.{day_id}: день {work_date:%d.%m.%Y} працівника {worker_id} "
            "уже оплачено іншим рядком — цей рядок позначено скасованим"
        )
    found = conn.execute(sa.text(LIVE_UNIQUE_DEF), {"i": LIVE_UNIQUE}).scalar()
    canonical = (
        found is not None
        and "UNIQUE" in found
        and "(worker_id, work_date)" in found
        and "WHERE (voided_at IS NULL)" in found
    )
    if found is not None and not canonical:
        print(f"[МІГРАЦІЯ] Індекс {LIVE_UNIQUE} був іншим — створено заново")
        conn.exec_driver_sql(DROP_LIVE_UNIQUE)
    if not canonical:
        conn.exec_driver_sql(CREATE_LIVE_UNIQUE)


def archive_reason(conn) -> None:
    """The third literal, the backfill, then the CHECK validated if nothing stands in its way."""
    conn.exec_driver_sql(DROP_ARCHIVE_CHECK)
    unknown = conn.execute(sa.text(UNKNOWN_ARCHIVE_REASONS), {"known": list(KNOWN_REASONS)}).all()
    for worker_id, name, reason in unknown:
        print(
            f"[МІГРАЦІЯ] workers.{worker_id} ('{name}'): причина архівації «{reason}» невідома — "
            "залишено як є; перевірку буде ввімкнено, коли причину виправлять"
        )
    conn.exec_driver_sql(ADD_ARCHIVE_CHECK)
    backfilled = conn.execute(sa.text(BACKFILL_DUPLICATE), {"line": f"{DUPLICATE_LINE}%"}).all()
    if backfilled:
        print(
            f"[МІГРАЦІЯ] Карткам, архівованим як дубль реєстрації, записано причину "
            f"«duplicate»: {len(backfilled)}"
        )
    if not unknown:
        conn.exec_driver_sql(VALIDATE_ARCHIVE_CHECK)


def apply(conn) -> None:
    """The whole upgrade, on a plain connection (the test runs it too)."""
    if _exists(conn, VOIDED):
        adopt_voided(conn)
    else:
        conn.exec_driver_sql(CREATE_VOIDED)
    for statement in VOIDED_INDEXES:
        conn.exec_driver_sql(statement)
    payout_void(conn)
    archive_reason(conn)
    print(
        f"[МІГРАЦІЯ] Скинуті відмітки тепер зберігаються в {VOIDED}, скасована виплата "
        "лишається зі статусом «скасовано», причина архівації «дубль реєстрації» записується"
    )


def upgrade() -> None:
    apply(op.get_bind())


# ==============================================================================
# downgrade
# ==============================================================================


def revert(conn) -> None:
    """The whole downgrade, on a plain connection (the test runs it too)."""
    if _exists(conn, VOIDED):
        marks = conn.exec_driver_sql(COUNT_VOIDED).scalar()
        print(f"[МІГРАЦІЯ] Буде втрачено скинутих відміток: {marks}")
        conn.exec_driver_sql(DROP_VOIDED)

    count, total = conn.exec_driver_sql(VOIDED_RECEIPTS).one()
    if count:
        print(
            f"[МІГРАЦІЯ] Буде видалено скасованих виплат: {count} на суму {total} грн — "
            "на попередній версії скасована виплата не існує"
        )
    conn.exec_driver_sql(DELETE_VOIDED_RECEIPTS)
    conn.exec_driver_sql(DELETE_VOIDED_DAYS)
    conn.exec_driver_sql(DROP_LIVE_UNIQUE)
    conn.exec_driver_sql(DROP_OLD_UNIQUE)
    conn.exec_driver_sql(ADD_OLD_UNIQUE)
    conn.exec_driver_sql(DROP_PAYOUT_COLUMNS)
    conn.exec_driver_sql(DROP_PAID_DAYS_COLUMN)

    duplicates = conn.exec_driver_sql(DUPLICATES_TO_NULL).rowcount
    if duplicates:
        print(
            f"[МІГРАЦІЯ] Причину «дубль реєстрації» очищено (рядок журналу лишається): {duplicates}"
        )
    conn.exec_driver_sql(DROP_ARCHIVE_CHECK)
    conn.exec_driver_sql(ADD_OLD_ARCHIVE_CHECK)
    # A word the upgrade left in place (named in its log then) keeps the old
    # CHECK unvalidated too, rather than failing the way back down.
    old_known = [reason for reason in KNOWN_REASONS if reason != "duplicate"]
    if not conn.execute(sa.text(UNKNOWN_ARCHIVE_REASONS), {"known": old_known}).first():
        conn.exec_driver_sql(VALIDATE_ARCHIVE_CHECK)


def downgrade() -> None:
    revert(op.get_bind())
