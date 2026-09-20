"""A printed label is a blank until somebody scans it, and a discarded one is paper

Revision ID: e4c9a7b2f150
Revises: b5d9a2c7e134
Create Date: 2026-09-20

Batch «П», items «П-1» and «П-8» in one file, because both widen the same CHECK
and a second migration over one constraint is a second deploy over one column.

**«П-1». What «зібрано» means.** Until today a serial was born `assembled`:
`create_units` stamped the stage at the moment the label came off the printer,
so a sticker in the bin and a pack on a rack were the same row, and the board
read thirteen printed stickers as «Зібрано 13» -- which is what the owner saw on
19.09.2026 and what «П-0» patched in words. This revision makes the stage true:

* a minted serial is `printed` -- the number exists, nothing is built;
* the assembly table gains a scan (`stage_events.stage = 'assembled'`), and that
  scan is what moves the unit to `assembled`;
* every other station refuses a `printed` serial with a sentence naming the one
  repair: scan the pack at the assembly bench first.

**«П-8». What happens to the labels nobody used.** A person who printed two
hundred labels and stuck a hundred and eighty carries twenty blanks to the bin.
Two literals answer for them, and the screen explains each in its own paragraph:

* `discarded` -- reversible. The row keeps its number with the date and the name
  of whoever binned it; no station accepts it; the foreman puts it back with one
  button. That is the two columns added here.
* erased -- irreversible, rank 6 only, and only over a label discarded more than
  a week ago that was never scanned. The row leaves `battery_units` and a
  tombstone stays in `erased_labels`, which is what keeps «надруковано» for that
  day from moving when paper that was genuinely spent stops being a unit.

**Why the legacy backfill folds `assembled` down to `printed`.** After this
revision `assembled` means «a human scanned a filled holder», and no row created
before it can honestly claim that. A row on its first pass with no `stage_events`
at all is a label and nothing more: it is folded. A row that carries any event
was really built, whatever the stage string said, and it is left alone. The
consequence is stated rather than hidden: a real pack assembled before the deploy
and never scanned anywhere reads «Надруковано» and is refused at welding until
somebody scans it once at the assembly bench. That is why this revision goes out
on a Saturday morning with the plant idle, the «З-1» precedent -- it changes what
every scan on the floor means.

**Why the unique index widens instead of gaining a sibling.**
`uq_stage_events_unit_stage_pass` already says «one scan per unit, per stage, per
pass»; assembly is a stage like the other two, so the predicate gains a literal
and the constraint keeps its name, its Ukrainian sentence in `CONSTRAINT_MESSAGES`
and the savepoint backstop in `record_scan` that keys on that name. A second index
would have needed all three duplicated.

**The downgrade is lossy and refuses rather than pretend.** Assembly scans are
facts about physical objects and this revision is the only place they can live;
rolling back deletes them. It therefore stops unless the floor has none, or
unless `ALLOW_LOSSY_DOWNGRADE=1` says out loud that somebody took a dump first.
What it cannot restore it prints before it drops: every tombstone, and the fact
that `printed` and `discarded` both come back as `assembled` -- after a rollback
the board cannot tell a blank from a pack again, which is the state this revision
existed to end.

Every value is spelled out rather than imported from `core.*`: a migration has to
reproduce 20 September 2026 forever, and an import reproduces whatever the other
file says next year (`f1b3c5e7a802:61-63`).
"""

import os
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e4c9a7b2f150"
down_revision: str | None = "b5d9a2c7e134"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# -- «П-1» -----------------------------------------------------------------------

PRINTED = "printed"
ASSEMBLED = "assembled"
DISCARDED = "discarded"

# The order is the order of the line: a number, a pack, a welded pack, a soldered
# pack, a finished one -- then the two ways out of the line, then the bin.
UNIT_STAGES = (
    PRINTED,
    ASSEMBLED,
    "welded",
    "soldered",
    "ready",
    "defect",
    "scrapped",
    DISCARDED,
)
UNIT_STAGES_BEFORE = ("assembled", "welded", "soldered", "ready", "defect", "scrapped")

# What an unknown stage string is read as, both ways. `assembled` and not
# `printed`: a row that reached this migration with a stage nobody recognises has
# been through something, and the safe reading of «something» is a pack.
UNIT_STAGE_FALLBACK = ASSEMBLED

EVENT_STAGES = (ASSEMBLED, "welded", "soldered", "tested_ok", "tested_defect", "reprint")
EVENT_STAGES_BEFORE = ("welded", "soldered", "tested_ok", "tested_defect", "reprint")

# The three stages a unit passes exactly once per rework pass. `tested_ok`,
# `tested_defect` and `reprint` stay outside it on purpose: a pack is re-tested
# as often as the bench needs, and a label is reprinted as often as it is torn.
PASS_ONCE_STAGES = (ASSEMBLED, "welded", "soldered")
PASS_ONCE_STAGES_BEFORE = ("welded", "soldered")

CK_UNIT_STAGE = "ck_battery_units_stage"
CK_UNIT_DISCARDED = "ck_battery_units_discarded_fields"
CK_EVENT_STAGE = "ck_stage_events_stage"
IX_UNIT_STAGE_ONCE = "uq_stage_events_unit_stage_pass"

# -- «П-8» -----------------------------------------------------------------------

ERASE_LABELS = "erase_labels"
RIGHTS = [ERASE_LABELS]

# The two bundles that ship with it, in the order `BUILTIN_ROLES` declares them
# -- «Директор» before «Програміст» -- because `test_k_schema.py` holds this list
# against that iteration (`f1b3c5e7a802`).
BUILTIN_HOLDERS = ["super_admin", "programmer"]

# Copied in shape from `a3f7d1c5e982`'s first arm, through `f1b3c5e7a802`: by
# code, only while the row is still the image's, counting the bundles reached.
BUILTIN_ARM = (
    "WITH added AS ("
    "INSERT INTO role_permissions (role_code, permission_code) "
    "SELECT r.code, p.code FROM roles r CROSS JOIN unnest(CAST(:rights AS text[])) AS p(code) "
    "WHERE r.code = ANY(CAST(:codes AS text[])) AND r.is_builtin "
    "ON CONFLICT DO NOTHING RETURNING role_code"
    ") SELECT count(DISTINCT role_code) FROM added"
)

LOSSY_ENV = "ALLOW_LOSSY_DOWNGRADE"


def _table_exists(conn, name: str) -> bool:
    return bool(conn.exec_driver_sql(f"SELECT to_regclass('public.{name}') IS NOT NULL").scalar())


def _constraints(conn, table: str) -> set[str]:
    rows = conn.execute(
        sa.text("SELECT conname FROM pg_constraint WHERE conrelid = to_regclass(:t)"),
        {"t": f"public.{table}"},
    ).fetchall()
    return {row[0] for row in rows}


def _quoted(values: Sequence[str]) -> str:
    return ", ".join(f"'{value}'" for value in values)


def _drop_constraint(conn, table: str, name: str) -> None:
    if name in _constraints(conn, table):
        op.execute(f"ALTER TABLE {table} DROP CONSTRAINT {name}")


# ==============================================================================
# upgrade
# ==============================================================================


def upgrade() -> None:
    conn = op.get_bind()

    _unit_stages(conn)
    _event_stages(conn)
    _pass_once(conn)
    _erased_labels(conn)
    _erase_right(conn)


def _unit_stages(conn) -> None:
    """`printed` at the head of the line, `discarded` at the end, and the two
    columns that say when a label was binned and by whom."""
    # The CHECK goes first: every repair below writes a literal it refuses.
    _drop_constraint(conn, "battery_units", CK_UNIT_STAGE)
    _drop_constraint(conn, "battery_units", CK_UNIT_DISCARDED)

    # Adoption, the `d4f8b2c6e910` step: the columns may already be there, typed
    # by hand against a plan that was read before it shipped.
    op.execute("ALTER TABLE battery_units ADD COLUMN IF NOT EXISTS discarded_at TIMESTAMPTZ")
    op.execute("ALTER TABLE battery_units ADD COLUMN IF NOT EXISTS discarded_by_name VARCHAR(120)")
    op.execute("ALTER TABLE battery_units ALTER COLUMN discarded_at DROP DEFAULT")
    op.execute("ALTER TABLE battery_units ALTER COLUMN discarded_by_name DROP DEFAULT")

    # Half a discard is not a discard: a date with nobody's name, or a name with
    # no date, answers no question the panel asks, so both go.
    half = conn.exec_driver_sql(
        "UPDATE battery_units SET discarded_at = NULL, discarded_by_name = NULL "
        "WHERE (discarded_at IS NULL) <> (discarded_by_name IS NULL)"
    ).rowcount
    print(f"[МІГРАЦІЯ] Неповних записів про викидання очищено: {half}")

    # A hand-made `discarded` with no date cannot be dated by a migration -- the
    # day it was binned is not written anywhere -- so it goes back to being a pack.
    undated = conn.exec_driver_sql(
        f"UPDATE battery_units SET current_stage = '{UNIT_STAGE_FALLBACK}' "
        f"WHERE current_stage = '{DISCARDED}' AND discarded_at IS NULL"
    ).rowcount
    print(f"[МІГРАЦІЯ] Викинутих етикеток без дати повернуто в «зібрано»: {undated}")

    stray = conn.exec_driver_sql(
        "UPDATE battery_units SET discarded_at = NULL, discarded_by_name = NULL "
        f"WHERE current_stage <> '{DISCARDED}' AND discarded_at IS NOT NULL"
    ).rowcount
    print(f"[МІГРАЦІЯ] Дат викидання знято з невикинутих етикеток: {stray}")

    unknown = conn.exec_driver_sql(
        f"UPDATE battery_units SET current_stage = '{UNIT_STAGE_FALLBACK}' "
        f"WHERE current_stage NOT IN ({_quoted(UNIT_STAGES)})"
    ).rowcount
    print(f"[МІГРАЦІЯ] Невідомих етапів виробу виправлено: {unknown}")

    # The fold itself. `rework_pass = 1` because a reworked unit was built at
    # least once by definition, and `NOT EXISTS` because one scan of any kind is
    # proof that a human held the thing.
    folded = conn.exec_driver_sql(
        f"UPDATE battery_units SET current_stage = '{PRINTED}' "
        f"WHERE current_stage = '{ASSEMBLED}' AND rework_pass = 1 "
        "AND NOT EXISTS (SELECT 1 FROM stage_events e WHERE e.unit_id = battery_units.id)"
    ).rowcount
    kept = conn.exec_driver_sql(
        f"SELECT count(*) FROM battery_units WHERE current_stage = '{ASSEMBLED}'"
    ).scalar()
    print(
        "[МІГРАЦІЯ] Етикеток без жодного сканування переведено з «зібрано» "
        f"у «надруковано»: {folded}"
    )
    print(f"[МІГРАЦІЯ] Пакетів зі скануваннями залишено «зібрано»: {kept}")

    op.execute(
        f"ALTER TABLE battery_units ADD CONSTRAINT {CK_UNIT_STAGE} "
        f"CHECK (current_stage IN ({_quoted(UNIT_STAGES)}))"
    )
    op.execute(
        f"ALTER TABLE battery_units ADD CONSTRAINT {CK_UNIT_DISCARDED} CHECK ("
        f"(current_stage = '{DISCARDED}') = (discarded_at IS NOT NULL) "
        "AND (discarded_at IS NULL) = (discarded_by_name IS NULL))"
    )

    # The default follows the first literal, or a row inserted by hand is born a
    # pack again the moment somebody forgets the column.
    op.execute(f"ALTER TABLE battery_units ALTER COLUMN current_stage SET DEFAULT '{PRINTED}'")
    print("[МІГРАЦІЯ] Новий виріб тепер народжується «надрукованим»")


def _event_stages(conn) -> None:
    """The assembly bench starts writing scans, so its stage joins the CHECK."""
    _drop_constraint(conn, "stage_events", CK_EVENT_STAGE)
    op.execute(
        f"ALTER TABLE stage_events ADD CONSTRAINT {CK_EVENT_STAGE} "
        f"CHECK (stage IN ({_quoted(EVENT_STAGES)}))"
    )
    print(f"[МІГРАЦІЯ] Етапи сканування: додано «{ASSEMBLED}»")


def _pass_once(conn) -> None:
    """One assembly scan per unit per pass, by the index that already says it for
    welding and soldering."""
    op.execute(f"DROP INDEX IF EXISTS {IX_UNIT_STAGE_ONCE}")

    # The one DELETE on `stage_events` this repository allows itself, and only
    # against a shape no released code can produce: the table is append-only and
    # `assembled` is not a literal it has ever admitted, so a duplicate here was
    # typed by hand. The earliest of each group survives -- it is the one the
    # refusal sentence would have quoted.
    duplicates = conn.exec_driver_sql(
        "DELETE FROM stage_events e USING stage_events keep "
        f"WHERE e.stage = '{ASSEMBLED}' AND keep.stage = '{ASSEMBLED}' "
        "AND e.unit_id = keep.unit_id AND e.pass_no = keep.pass_no "
        "AND (keep.scanned_at, keep.id) < (e.scanned_at, e.id)"
    ).rowcount
    print(f"[МІГРАЦІЯ] Дублікатів сканувань збирання вилучено: {duplicates}")

    op.execute(
        f"CREATE UNIQUE INDEX {IX_UNIT_STAGE_ONCE} ON stage_events (unit_id, stage, pass_no) "
        f"WHERE stage IN ({_quoted(PASS_ONCE_STAGES)})"
    )
    print("[МІГРАЦІЯ] Один скан збирання на прохід: індекс розширено")


def _erased_labels(conn) -> None:
    """The tombstone. It exists so that «надруковано» for a past day keeps its
    number after the row that produced it is gone."""
    if _table_exists(conn, "erased_labels"):
        print("[МІГРАЦІЯ] Таблиця стертих етикеток уже існує — створення пропущено")
        return

    op.create_table(
        "erased_labels",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("serial", sa.String(length=10), nullable=False),
        sa.Column(
            "battery_id",
            sa.Integer(),
            sa.ForeignKey(
                "battery_configs.id", name="fk_erased_labels_battery", ondelete="RESTRICT"
            ),
            nullable=False,
        ),
        sa.Column("battery_name", sa.String(length=120), nullable=False),
        sa.Column("printed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "printed_by_id",
            sa.Integer(),
            sa.ForeignKey("workers.id", name="fk_erased_labels_printed_by", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("printed_by_name", sa.String(length=120), nullable=True),
        sa.Column("discarded_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("discarded_by_name", sa.String(length=120), nullable=False),
        sa.Column("erased_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("erased_by_name", sa.String(length=120), nullable=False),
        sa.Column("reprints", sa.SmallInteger(), server_default=sa.text("0"), nullable=False),
        sa.UniqueConstraint("serial", name="uq_erased_labels_serial"),
        sa.CheckConstraint("serial ~ '^[0-9]{10}$'", name="ck_erased_labels_serial"),
        sa.CheckConstraint(
            "printed_at <= discarded_at AND discarded_at <= erased_at",
            name="ck_erased_labels_order",
        ),
        sa.CheckConstraint("reprints >= 0", name="ck_erased_labels_reprints"),
    )
    op.create_index("ix_erased_labels_erased", "erased_labels", ["erased_at"])
    op.create_index("ix_erased_labels_printed", "erased_labels", ["printed_at"])
    op.create_index("ix_erased_labels_printed_by", "erased_labels", ["printed_by_id", "printed_at"])
    print("[МІГРАЦІЯ] Таблицю стертих етикеток створено порожньою: 0")


def _erase_right(conn) -> None:
    """«Стирає етикетки назавжди» -- the one irreversible button on the printed
    labels card, and the reason it is seeded no lower than rank 6."""
    seeded = conn.execute(
        sa.text(BUILTIN_ARM), {"rights": RIGHTS, "codes": BUILTIN_HOLDERS}
    ).scalar()
    print(f"[МІГРАЦІЯ] Вбудованих наборів, що отримали «{ERASE_LABELS}»: {seeded}")


# ==============================================================================
# downgrade
# ==============================================================================


def downgrade() -> None:
    """A rehearsal step, not a rollback plan. It refuses while the floor still
    holds assembly scans, and prints what it cannot give back."""
    conn = op.get_bind()

    _refuse_while_scans_exist(conn)
    _drop_assembly_scans(conn)
    _narrow_pass_once(conn)
    _narrow_event_stages(conn)
    _fold_unit_stages(conn)
    _drop_erased_labels(conn)
    _strip_erase_right(conn)


def _refuse_while_scans_exist(conn) -> None:
    if not _table_exists(conn, "stage_events"):
        return
    scans = conn.exec_driver_sql(
        f"SELECT count(*) FROM stage_events WHERE stage = '{ASSEMBLED}'"
    ).scalar()
    if not scans:
        return
    if os.environ.get(LOSSY_ENV) == "1":
        print(f"[МІГРАЦІЯ] {LOSSY_ENV}=1: сканувань збирання буде вилучено назавжди: {scans}")
        return
    raise RuntimeError(
        f"Відкат видалить {scans} сканувань збирання — їх більше нічим відновити. "
        "Зробіть pg_dump і повторіть відкат із ALLOW_LOSSY_DOWNGRADE=1."
    )


def _drop_assembly_scans(conn) -> None:
    if not _table_exists(conn, "stage_events"):
        return
    removed = conn.exec_driver_sql(f"DELETE FROM stage_events WHERE stage = '{ASSEMBLED}'").rowcount
    print(f"[МІГРАЦІЯ] Сканувань збирання вилучено: {removed}")


def _narrow_pass_once(conn) -> None:
    op.execute(f"DROP INDEX IF EXISTS {IX_UNIT_STAGE_ONCE}")
    op.execute(
        f"CREATE UNIQUE INDEX {IX_UNIT_STAGE_ONCE} ON stage_events (unit_id, stage, pass_no) "
        f"WHERE stage IN ({_quoted(PASS_ONCE_STAGES_BEFORE)})"
    )


def _narrow_event_stages(conn) -> None:
    _drop_constraint(conn, "stage_events", CK_EVENT_STAGE)
    op.execute(
        f"ALTER TABLE stage_events ADD CONSTRAINT {CK_EVENT_STAGE} "
        f"CHECK (stage IN ({_quoted(EVENT_STAGES_BEFORE)}))"
    )


def _fold_unit_stages(conn) -> None:
    """`printed` and `discarded` both come back as `assembled`: one release back
    there is no other literal, and the board loses the difference between a blank
    and a pack again. Every discard is printed first, because the two columns are
    the only record of it."""
    _drop_constraint(conn, "battery_units", CK_UNIT_DISCARDED)

    for serial, at, name in conn.exec_driver_sql(
        "SELECT serial, discarded_at, discarded_by_name FROM battery_units "
        "WHERE discarded_at IS NOT NULL ORDER BY discarded_at, serial"
    ).fetchall():
        stamp = at.strftime("%d.%m.%Y") if at is not None else "—"
        print(f"[МІГРАЦІЯ] Етикетку {serial}: запис «викинуто {stamp}, {name}» втрачено")

    unprinted = conn.exec_driver_sql(
        f"UPDATE battery_units SET current_stage = '{ASSEMBLED}' WHERE current_stage = '{PRINTED}'"
    ).rowcount
    binned = conn.exec_driver_sql(
        f"UPDATE battery_units SET current_stage = '{ASSEMBLED}', "
        "discarded_at = NULL, discarded_by_name = NULL "
        f"WHERE current_stage = '{DISCARDED}'"
    ).rowcount
    print(f"[МІГРАЦІЯ] «Надрукованих» повернуто в «зібрано»: {unprinted}")
    print(f"[МІГРАЦІЯ] «Викинутих» повернуто в «зібрано»: {binned}")

    _drop_constraint(conn, "battery_units", CK_UNIT_STAGE)
    op.execute(
        f"ALTER TABLE battery_units ADD CONSTRAINT {CK_UNIT_STAGE} "
        f"CHECK (current_stage IN ({_quoted(UNIT_STAGES_BEFORE)}))"
    )
    op.execute(f"ALTER TABLE battery_units ALTER COLUMN current_stage SET DEFAULT '{ASSEMBLED}'")

    op.execute("ALTER TABLE battery_units DROP COLUMN IF EXISTS discarded_by_name")
    op.execute("ALTER TABLE battery_units DROP COLUMN IF EXISTS discarded_at")


def _drop_erased_labels(conn) -> None:
    if not _table_exists(conn, "erased_labels"):
        return
    for serial, battery, erased_at, by_name in conn.exec_driver_sql(
        "SELECT serial, battery_name, erased_at, erased_by_name FROM erased_labels "
        "ORDER BY erased_at, serial"
    ).fetchall():
        stamp = erased_at.strftime("%d.%m.%Y") if erased_at is not None else "—"
        print(
            f"[МІГРАЦІЯ] Стерту етикетку {serial} ({battery}, {stamp}, {by_name}) "
            "втрачено разом із таблицею"
        )
    op.drop_table("erased_labels")


def _strip_erase_right(conn) -> None:
    # Wherever it was ticked, not only where it was seeded: one release back the
    # enum has no such member, and every row naming it is a warning on each
    # refresh of the registry. The personal arrays for the same reason.
    conn.execute(
        sa.text("DELETE FROM role_permissions WHERE permission_code = :right"),
        {"right": ERASE_LABELS},
    )
    conn.execute(
        sa.text(
            "UPDATE workers SET "
            "granted_permissions = array_remove(granted_permissions, :right), "
            "revoked_permissions = array_remove(revoked_permissions, :right) "
            "WHERE granted_permissions && CAST(:rights AS varchar[]) "
            "OR revoked_permissions && CAST(:rights AS varchar[])"
        ),
        {"right": ERASE_LABELS, "rights": RIGHTS},
    )
