"""Two cards of one person become one; an empty card goes: the tombstone,
the distinct pairs, two new void reasons and the right («ДЛ-1b», P-159 D5–D10)

Revision ID: c8e3f1a7d529
Revises: b4e8a2d6c915
Create Date: 2026-11-25

P-158: two registrars entered the same four trainees four hours apart, and
removing the four duplicates took SQL on the plant (18.11.2026). From this
revision on a merge and the removal of an empty card are acts of the site
(`services/worker_merge.py`), and both leave a tombstone.

- **`worker_removals`** -- `kind` ('merged' | 'empty', `ck_worker_removals_kind`),
  `removed_worker_id` (a plain integer: the card is gone), `unique_code` (the
  number this removal keeps out of circulation, `uq_worker_removals_code`:
  never issued again; NULL when it keeps none — the card had no number, or a
  live card holds it; `ck_worker_removals_code`: NULL or not blank; the number
  as it was is always in `plan->>'number'`), `full_name`, `kept_worker_id` (SET
  NULL; NULL for 'empty', `ck_worker_removals_kept`), `removed_by_id` (SET NULL)
  with `removed_by_name`, `removed_at`, and `plan` JSONB.
- **`worker_distinct_pairs`** -- the two cards «Це інша людина» said are two
  people: `worker_a_id < worker_b_id` (`ck_worker_distinct_pairs_order`),
  unique as a pair (`uq_worker_distinct_pairs`), CASCADE from either card, who
  and when.
- **`ck_voided_attendances_reason`** gains `merge` (the losing mark of a shift
  both cards had) and `empty_card` (an empty card's absences and untouched
  prefills).
- **`merge_workers`** is seeded to the builtin «Програміст» alone (D10).

**The back-fill of 18.11.2026.** The four cards removed by hand that day left
their marks beside the kept cards as `voided_attendances` rows with
`reason = 'reset_worker'` and `voided_by_name` exactly
«Стас, програміст — дубль картки № <номер>, видалено вручну 18.11.2026».
Every distinct number in such a note becomes one `worker_removals` row (kind
'merged', the kept card = those rows' `worker_id`, no removed id,
`plan = {"source": "manual 18.11.2026", "number": <номер>, "marks": <count>}`),
and those rows' reason becomes `merge`. The migration reads the note; it names
no card. On a base without such notes it files nothing. The back-fill is
idempotent by the record — it files a number only when no row of the same
`source` names it in `plan` — because the unique constraint does not protect
a row filed without a code.

**Repair, then constrain (invariant 10).**

- one number whose notes sit beside two cards: the card with more of them is
  the kept card (then the smaller id), named in the log;
- a note whose kept card no longer exists (its `worker_id` NULL, or naming no
  row): the tombstone is filed without a kept card, named;
- a number some card holds again (the allocator filled the gap after 18.11;
  on the plant all four, read 25.11.2026): filed WITHOUT a code — the card
  keeps its number, the tombstone keeps it only in `plan` — and named;
- a void reason outside the four becomes `reset_worker`, named, before the
  CHECK goes on;
- a hand-made `worker_removals` or `worker_distinct_pairs` is set aside under
  `<name>_hand_made` with its indexes and sequences, its rows untouched and
  counted, and the real table is created beside it; the downgrade puts it back.

**The downgrade** counts what goes and drops both tables: a removed card's
number is free for the allocator again, the pairs are forgotten. `merge` and
`empty_card` voids go back to `reset_worker` (counted) under the old CHECK, so
the next upgrade files the 18.11 notes again. The right leaves every bundle and
every person's own arrays.

Every value is spelled out rather than imported from `core.*` or `services.*`:
a migration has to reproduce 25 November 2026 forever. Every SQL string is a
constant (M2-20l); the set-aside is a server-side DO block that quotes the
names it reads with `format('%I')`.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c8e3f1a7d529"
down_revision: str | None = "b4e8a2d6c915"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

REMOVALS = "worker_removals"
PAIRS = "worker_distinct_pairs"
VOIDED = "voided_attendances"
CK_REASON = "ck_voided_attendances_reason"
REASONS_AFTER = "reason IN ('reset_worker', 'reset_day', 'merge', 'empty_card')"
REASONS_BEFORE = "reason IN ('reset_worker', 'reset_day')"
FALLBACK_REASON = "reset_worker"

MERGE_WORKERS = "merge_workers"
RIGHTS = [MERGE_WORKERS]
BUILTIN_HOLDERS = ["programmer"]

# The note the manual removal of 18.11.2026 left, as a POSIX pattern whose one
# group is the payroll number.
NOTE_PATTERN = (
    "^Стас, програміст — дубль картки № ([^,[:space:]]+), видалено вручну 18\\.11\\.2026$"
)
NOTE_ACTOR = "Стас, програміст"
NOTE_SOURCE = "manual 18.11.2026"

EXISTS = "SELECT to_regclass(:t) IS NOT NULL"

# A hand-made table of the same name goes aside with its indexes and the
# sequences it owns, so the real table's names are free. Server-side, so the
# names read from the catalogue are quoted by `format('%I')`, never by Python.
SET_ASIDE = """
DO $$
DECLARE
    source text := '{table}';
    target text := '{table}_hand_made';
    item record;
BEGIN
    EXECUTE format('ALTER TABLE %I RENAME TO %I', source, target);
    FOR item IN
        SELECT i.relname AS name FROM pg_index x
        JOIN pg_class i ON i.oid = x.indexrelid
        WHERE x.indrelid = to_regclass(format('public.%I', target))
    LOOP
        EXECUTE format('ALTER INDEX %I RENAME TO %I', item.name, left(item.name, 50) || '_hand_made');
    END LOOP;
    FOR item IN
        SELECT s.relname AS name FROM pg_depend d
        JOIN pg_class s ON s.oid = d.objid AND s.relkind = 'S'
        WHERE d.refobjid = to_regclass(format('public.%I', target))
    LOOP
        EXECUTE format('ALTER SEQUENCE %I RENAME TO %I', item.name, left(item.name, 50) || '_hand_made');
    END LOOP;
END $$
"""
PUT_BACK = """
DO $$
DECLARE
    source text := '{table}_hand_made';
    target text := '{table}';
    item record;
BEGIN
    EXECUTE format('ALTER TABLE %I RENAME TO %I', source, target);
    FOR item IN
        SELECT i.relname AS name FROM pg_index x
        JOIN pg_class i ON i.oid = x.indexrelid
        WHERE x.indrelid = to_regclass(format('public.%I', target))
          AND i.relname LIKE '%\\_hand\\_made'
    LOOP
        EXECUTE format('ALTER INDEX %I RENAME TO %I', item.name, left(item.name, length(item.name) - 10));
    END LOOP;
    FOR item IN
        SELECT s.relname AS name FROM pg_depend d
        JOIN pg_class s ON s.oid = d.objid AND s.relkind = 'S'
        WHERE d.refobjid = to_regclass(format('public.%I', target))
          AND s.relname LIKE '%\\_hand\\_made'
    LOOP
        EXECUTE format('ALTER SEQUENCE %I RENAME TO %I', item.name, left(item.name, length(item.name) - 10));
    END LOOP;
END $$
"""
COUNT_ASIDE_REMOVALS = f"SELECT count(*) FROM {REMOVALS}_hand_made"
COUNT_ASIDE_PAIRS = f"SELECT count(*) FROM {PAIRS}_hand_made"

CREATE_REMOVALS = f"""
CREATE TABLE {REMOVALS} (
    id SERIAL CONSTRAINT {REMOVALS}_pkey PRIMARY KEY,
    kind VARCHAR(8) NOT NULL,
    removed_worker_id INTEGER,
    unique_code VARCHAR,
    full_name VARCHAR NOT NULL DEFAULT '',
    kept_worker_id INTEGER CONSTRAINT fk_worker_removals_kept
        REFERENCES workers (id) ON DELETE SET NULL,
    removed_by_id INTEGER CONSTRAINT fk_worker_removals_removed_by
        REFERENCES workers (id) ON DELETE SET NULL,
    removed_by_name VARCHAR NOT NULL DEFAULT '',
    removed_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),
    plan JSONB NOT NULL DEFAULT '{{}}'::jsonb,
    CONSTRAINT ck_worker_removals_kind CHECK (kind IN ('merged', 'empty')),
    CONSTRAINT ck_worker_removals_code CHECK (unique_code IS NULL OR btrim(unique_code) <> ''),
    CONSTRAINT ck_worker_removals_kept CHECK (kind = 'merged' OR kept_worker_id IS NULL),
    CONSTRAINT uq_worker_removals_code UNIQUE (unique_code)
)
"""
INDEX_REMOVALS = f"CREATE INDEX ix_worker_removals_kept ON {REMOVALS} (kept_worker_id)"

CREATE_PAIRS = f"""
CREATE TABLE {PAIRS} (
    id SERIAL CONSTRAINT {PAIRS}_pkey PRIMARY KEY,
    worker_a_id INTEGER NOT NULL CONSTRAINT fk_worker_distinct_pairs_a
        REFERENCES workers (id) ON DELETE CASCADE,
    worker_b_id INTEGER NOT NULL CONSTRAINT fk_worker_distinct_pairs_b
        REFERENCES workers (id) ON DELETE CASCADE,
    created_by_id INTEGER CONSTRAINT fk_worker_distinct_pairs_created_by
        REFERENCES workers (id) ON DELETE SET NULL,
    created_by_name VARCHAR NOT NULL DEFAULT '',
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),
    CONSTRAINT ck_worker_distinct_pairs_order CHECK (worker_a_id < worker_b_id),
    CONSTRAINT uq_worker_distinct_pairs UNIQUE (worker_a_id, worker_b_id)
)
"""
INDEX_PAIRS = f"CREATE INDEX ix_worker_distinct_pairs_b ON {PAIRS} (worker_b_id)"

DROP_REASON_CHECK = f"ALTER TABLE {VOIDED} DROP CONSTRAINT IF EXISTS {CK_REASON}"
ADD_REASON_CHECK_AFTER = f"ALTER TABLE {VOIDED} ADD CONSTRAINT {CK_REASON} CHECK ({REASONS_AFTER})"
ADD_REASON_CHECK_BEFORE = (
    f"ALTER TABLE {VOIDED} ADD CONSTRAINT {CK_REASON} CHECK ({REASONS_BEFORE})"
)
UNKNOWN_REASON = (
    f"UPDATE {VOIDED} SET reason = :fallback "
    f"WHERE reason IS NULL OR NOT ({REASONS_AFTER}) RETURNING id"
)
# RETURNING sees the row after the SET, so the old reason is carried through
# the join — a bare `RETURNING reason` would count every row as the fallback.
NEW_REASONS_BACK = (
    f"UPDATE {VOIDED} AS v SET reason = :fallback "
    f"FROM (SELECT id, reason AS old FROM {VOIDED} "
    "WHERE reason IN ('merge', 'empty_card')) AS o "
    "WHERE v.id = o.id RETURNING o.old AS reason"
)

# The notes of 18.11.2026, one row per number: how many marks, beside how
# many cards, which card keeps it (most marks, then the smaller id; a card
# that exists beats none), and whether a live card holds the number now.
NOTES = f"""
WITH found AS (
    SELECT v.id, v.voided_at, w.id AS kept,
           v.worker_id AS named,
           substring(v.voided_by_name FROM :pattern) AS code
    FROM {VOIDED} v
    LEFT JOIN workers w ON w.id = v.worker_id
    WHERE v.reason = 'reset_worker'
), notes AS (
    SELECT * FROM found WHERE code IS NOT NULL
), per_card AS (
    SELECT code, kept, count(*) AS marks FROM notes GROUP BY code, kept
), pick AS (
    SELECT DISTINCT ON (code) code, kept FROM per_card
    ORDER BY code, (kept IS NULL), marks DESC, kept
)
SELECT n.code,
       p.kept,
       count(*) AS marks,
       count(DISTINCT n.kept) AS cards,
       count(*) FILTER (WHERE n.kept IS NULL) AS orphaned,
       min(n.voided_at) AS removed_at,
       EXISTS (SELECT 1 FROM workers w WHERE w.unique_code = n.code) AS live
FROM notes n JOIN pick p ON p.code = n.code
GROUP BY n.code, p.kept
ORDER BY n.code
"""
# Idempotent by the record, not by the code: a row filed without a code (its
# number held by a live card) is not protected by the unique constraint, so a
# second run asks whether this source already filed this number at all.
FILE_REMOVAL = f"""
INSERT INTO {REMOVALS} (kind, unique_code, kept_worker_id, removed_by_name, removed_at, plan)
SELECT 'merged', CAST(:claimed AS varchar), :kept, :actor, :removed_at,
       jsonb_build_object('source', CAST(:source AS text), 'number', CAST(:code AS text),
                          'marks', CAST(:marks AS integer))
WHERE NOT EXISTS (
    SELECT 1 FROM {REMOVALS}
    WHERE plan->>'source' = CAST(:source AS text) AND plan->>'number' = CAST(:code AS text)
)
"""
RELABEL_NOTES = (
    f"UPDATE {VOIDED} SET reason = 'merge' "
    "WHERE reason = 'reset_worker' AND voided_by_name ~ :pattern"
)

BUILTIN_ARM = (
    "WITH added AS ("
    "INSERT INTO role_permissions (role_code, permission_code) "
    "SELECT r.code, p.code FROM roles r CROSS JOIN unnest(CAST(:rights AS text[])) AS p(code) "
    "WHERE r.code = ANY(CAST(:codes AS text[])) AND r.is_builtin "
    "ON CONFLICT DO NOTHING RETURNING role_code"
    ") SELECT count(DISTINCT role_code) FROM added"
)
TAKE_RIGHT_FROM_BUNDLES = "DELETE FROM role_permissions WHERE permission_code = :right"
TAKE_RIGHT_FROM_PEOPLE = (
    "UPDATE workers SET "
    "granted_permissions = array_remove(granted_permissions, :right), "
    "revoked_permissions = array_remove(revoked_permissions, :right) "
    "WHERE granted_permissions && CAST(:rights AS varchar[]) "
    "OR revoked_permissions && CAST(:rights AS varchar[])"
)

COUNT_REMOVALS = f"SELECT count(*) FROM {REMOVALS}"
COUNT_PAIRS = f"SELECT count(*) FROM {PAIRS}"
DROP_REMOVALS = f"DROP TABLE {REMOVALS}"
DROP_PAIRS = f"DROP TABLE {PAIRS}"


def _exists(conn, table: str) -> bool:
    return bool(conn.execute(sa.text(EXISTS), {"t": f"public.{table}"}).scalar())


def _set_aside(conn) -> None:
    """A hand-made table of either name goes aside, its rows untouched."""
    if _exists(conn, REMOVALS):
        conn.execute(sa.text(SET_ASIDE.replace("{table}", REMOVALS)))
        rows = conn.exec_driver_sql(COUNT_ASIDE_REMOVALS).scalar()
        print(
            f"[МІГРАЦІЯ] {REMOVALS}: таблицю, створену вручну, відкладено як "
            f"{REMOVALS}_hand_made (рядків: {rows}) — справжню створено поруч"
        )
    if _exists(conn, PAIRS):
        conn.execute(sa.text(SET_ASIDE.replace("{table}", PAIRS)))
        rows = conn.exec_driver_sql(COUNT_ASIDE_PAIRS).scalar()
        print(
            f"[МІГРАЦІЯ] {PAIRS}: таблицю, створену вручну, відкладено як "
            f"{PAIRS}_hand_made (рядків: {rows}) — справжню створено поруч"
        )


def _reasons(conn) -> None:
    """Repair the void reasons, then put the wider CHECK on (invariant 10)."""
    conn.exec_driver_sql(DROP_REASON_CHECK)
    unknown = conn.execute(sa.text(UNKNOWN_REASON), {"fallback": FALLBACK_REASON}).all()
    if unknown:
        print(
            f"[МІГРАЦІЯ] {VOIDED}.reason: невідома причина замінена на «{FALLBACK_REASON}» — "
            f"{len(unknown)}"
        )


def backfill(conn) -> int:
    """File the four cards removed by hand on 18.11.2026, read from their notes."""
    notes = conn.execute(sa.text(NOTES), {"pattern": NOTE_PATTERN}).all()
    filed = []
    for note in notes:
        written = conn.execute(
            sa.text(FILE_REMOVAL),
            {
                # A number some card holds is filed WITHOUT a code: the
                # tombstone keeps no number four people use today.
                "claimed": None if note.live else note.code,
                "code": note.code,
                "kept": note.kept,
                "actor": NOTE_ACTOR,
                "removed_at": note.removed_at,
                "source": NOTE_SOURCE,
                "marks": note.marks,
            },
        ).rowcount
        if not written:
            continue
        filed.append(note.code)
        if note.cards > 1:
            print(
                f"[МІГРАЦІЯ] {REMOVALS}: номер {note.code} — відмітки біля кількох карток, "
                "залишеною записано картку з більшістю відміток"
            )
        if note.kept is None:
            print(
                f"[МІГРАЦІЯ] {REMOVALS}: номер {note.code} — картки, біля якої лишилися "
                "відмітки, уже немає; записано без картки, що залишилась"
            )
        if note.live:
            print(
                f"[МІГРАЦІЯ] {REMOVALS}: номер {note.code} уже має інша картка — "
                "записано без номера, номер лишається за нею"
            )
    relabelled = conn.execute(sa.text(RELABEL_NOTES), {"pattern": NOTE_PATTERN}).rowcount
    shown = ", ".join(filed) if filed else "немає"
    print(
        f"[МІГРАЦІЯ] Картки, видалені вручну 18.11.2026: записано {len(filed)} "
        f"(номери: {shown}); відміток переозначено на «merge»: {relabelled}"
    )
    return len(filed)


def apply(conn) -> None:
    """The whole upgrade, on a plain connection (the test runs it too)."""
    _set_aside(conn)
    conn.exec_driver_sql(CREATE_REMOVALS)
    conn.exec_driver_sql(INDEX_REMOVALS)
    conn.exec_driver_sql(CREATE_PAIRS)
    conn.exec_driver_sql(INDEX_PAIRS)
    _reasons(conn)
    backfill(conn)
    conn.exec_driver_sql(ADD_REASON_CHECK_AFTER)
    seeded = conn.execute(
        sa.text(BUILTIN_ARM), {"rights": RIGHTS, "codes": BUILTIN_HOLDERS}
    ).scalar()
    print(f"[МІГРАЦІЯ] Вбудованих наборів, що отримали «{MERGE_WORKERS}»: {seeded}")


def upgrade() -> None:
    apply(op.get_bind())


def revert(conn) -> None:
    """The whole downgrade, on a plain connection (the test runs it too)."""
    removals = conn.exec_driver_sql(COUNT_REMOVALS).scalar()
    pairs = conn.exec_driver_sql(COUNT_PAIRS).scalar()
    print(
        f"[МІГРАЦІЯ] Буде втрачено записів про видалені картки: {removals} "
        f"(їхні номери знову вільні), пар «різні люди»: {pairs}"
    )
    conn.exec_driver_sql(DROP_PAIRS)
    conn.exec_driver_sql(DROP_REMOVALS)
    for table in (REMOVALS, PAIRS):
        if _exists(conn, f"{table}_hand_made"):
            conn.execute(sa.text(PUT_BACK.replace("{table}", table)))
            print(f"[МІГРАЦІЯ] {table}: таблицю, створену вручну, повернуто на місце")

    conn.exec_driver_sql(DROP_REASON_CHECK)
    back = conn.execute(sa.text(NEW_REASONS_BACK), {"fallback": FALLBACK_REASON}).all()
    merged = sum(1 for row in back if row.reason == "merge")
    emptied = len(back) - merged
    print(
        f"[МІГРАЦІЯ] {VOIDED}.reason: «merge» → «{FALLBACK_REASON}»: {merged}, "
        f"«empty_card» → «{FALLBACK_REASON}»: {emptied}"
    )
    conn.exec_driver_sql(ADD_REASON_CHECK_BEFORE)

    conn.execute(sa.text(TAKE_RIGHT_FROM_BUNDLES), {"right": MERGE_WORKERS})
    conn.execute(sa.text(TAKE_RIGHT_FROM_PEOPLE), {"right": MERGE_WORKERS, "rights": RIGHTS})


def downgrade() -> None:
    revert(op.get_bind())
