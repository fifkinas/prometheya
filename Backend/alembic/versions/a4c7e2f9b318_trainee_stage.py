"""The trainee stage: days per post, the extension, the early end

Revision ID: a4c7e2f9b318
Revises: c5e8a2f4d716
Create Date: 2026-10-18

Batch «Э» (the owner's voice note of 17.10.2026). Until now a trial period
was five marked days for every trainee post, a constant in
`core/trainee_policy.py`, and a trial that had ended had two answers: a post,
or «не пройшов». This migration gives the schema what the three new behaviours
need:

  * **`specializations.trainee_days`** INTEGER NOT NULL DEFAULT 5 with
    `ck_specializations_trainee_days` (1…60) -- how many marked days a trial on
    this post lasts. Read only on a post flagged `is_trainee`; every other post
    carries the default and nothing reads it.
  * **`trainee_promotions.extended_days`** INTEGER NULL with
    `ck_trainee_promotions_extended_days` (NULL or 1…60) and
    **`extension_reason`** VARCHAR(120) NULL -- the third answer,
    «Продовжити стажування»: the row closes with `outcome = 'extended'` and the
    next stage is counted against `extended_days` after this row's `ended_on`.
  * **`ck_trainee_promotions_outcome`** admits `'extended'` (a literal is a
    migration -- the «Ш-6» lesson), and **`ck_trainee_promotions_resolved`** lets
    a closed row name no post when it is extended, provided it says by how many
    days.
  * **`ck_trainee_promotions_days`** becomes `qualifying_days >= 0`:
    «Завершити стажування зараз» opens the question on a person with no marked
    day at all, and the row has to be able to say so.

**Repair, then constrain (invariant 10).** Nothing in a database at
c5e8a2f4d716 can violate these rules: `trainee_days` is new and born at 5,
`extended_days` and `extension_reason` are new and NULL, the old outcome CHECK
already held every row to `promoted` / `failed` / NULL, and the old rules are
strictly narrower than the new ones. The repairs below still run before every
constraint and print what they touched -- a column somebody added by hand from
the plan is the one way a row could be out of range -- and they print zero on
every database the plant has.

**The downgrade is lossy and says so in the log.** One release back the plant
has no word for an extension and no row may carry zero days: an `extended` row
folds into `failed` -- closed with no post, the only closed shape the old rule
allows without one (reopening it is not possible: the one-open-row partial
index refuses a second open question beside the one the extension led to) --
and its reason is lost from the row; the journal lines keep it
(«Стажування … продовжено на N днів: …»). No reader acts on a `failed` row retroactively: the
nightly count only takes the latest row's `ended_on` as its window, the archive
and restore doors read `workers.archive_reason`, never this column. A row with
zero qualifying days comes back as 1, counted. The columns and the CHECKs go.

Every value is spelled out here rather than imported from `core.*`: a
migration has to reproduce 18 October 2026 forever. Every SQL string
interpolates constants only (M2-20l). The work is done by `apply(conn)` and
`revert(conn)` over a plain connection, so the tests run the same code the
deploy runs.
"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a4c7e2f9b318"
down_revision: str | None = "c5e8a2f4d716"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

POSTS = "specializations"
PROMOTIONS = "trainee_promotions"

CK_TRAINEE_DAYS = "ck_specializations_trainee_days"
CK_EXTENDED_DAYS = "ck_trainee_promotions_extended_days"
CK_OUTCOME = "ck_trainee_promotions_outcome"
CK_RESOLVED = "ck_trainee_promotions_resolved"
CK_DAYS = "ck_trainee_promotions_days"

# The plant's five days, the value every post had while it was a constant.
DEFAULT_DAYS = 5
MIN_DAYS = 1
MAX_DAYS = 60

OUTCOME_CHECK = "outcome IS NULL OR outcome IN ('promoted', 'failed', 'extended')"
OLD_OUTCOME_CHECK = "outcome IS NULL OR outcome IN ('promoted', 'failed')"
RESOLVED_CHECK = (
    "(resolved_at IS NULL AND chosen_spec IS NULL AND resolved_by_name IS NULL "
    "    AND outcome IS NULL) "
    "OR (resolved_at IS NOT NULL AND resolved_by_name IS NOT NULL "
    "    AND (outcome = 'failed' "
    "         OR (outcome = 'extended' AND extended_days IS NOT NULL) "
    "         OR chosen_spec IS NOT NULL))"
)
OLD_RESOLVED_CHECK = (
    "(resolved_at IS NULL AND chosen_spec IS NULL AND resolved_by_name IS NULL "
    "    AND outcome IS NULL) "
    "OR (resolved_at IS NOT NULL AND resolved_by_name IS NOT NULL "
    "    AND (outcome = 'failed' OR chosen_spec IS NOT NULL))"
)
DAYS_CHECK = "qualifying_days >= 0"
OLD_DAYS_CHECK = "qualifying_days > 0"

# ------------------------------------------------------------------------------
# upgrade
# ------------------------------------------------------------------------------

# Born NOT NULL at the default, so every existing post gets its five in the
# same statement. IF NOT EXISTS leaves a column somebody added by hand alone;
# the repair below is for that one.
ADD_TRAINEE_DAYS = (
    f"ALTER TABLE {POSTS} ADD COLUMN IF NOT EXISTS trainee_days INTEGER "
    f"NOT NULL DEFAULT {DEFAULT_DAYS}"
)
# A hand-made column could hold a NULL or a number out of range.
REPAIR_TRAINEE_DAYS = (
    f"UPDATE {POSTS} SET trainee_days = {DEFAULT_DAYS} "
    f"WHERE trainee_days IS NULL OR trainee_days NOT BETWEEN {MIN_DAYS} AND {MAX_DAYS} "
    "RETURNING id"
)
TRAINEE_DAYS_DEFAULT = (
    f"ALTER TABLE {POSTS} ALTER COLUMN trainee_days SET DEFAULT {DEFAULT_DAYS}, "
    "ALTER COLUMN trainee_days SET NOT NULL"
)
DROP_TRAINEE_DAYS_CHECK = f"ALTER TABLE {POSTS} DROP CONSTRAINT IF EXISTS {CK_TRAINEE_DAYS}"
ADD_TRAINEE_DAYS_CHECK = (
    f"ALTER TABLE {POSTS} ADD CONSTRAINT {CK_TRAINEE_DAYS} "
    f"CHECK (trainee_days BETWEEN {MIN_DAYS} AND {MAX_DAYS})"
)

ADD_EXTENSION_COLUMNS = (
    f"ALTER TABLE {PROMOTIONS} ADD COLUMN IF NOT EXISTS extended_days INTEGER, "
    "ADD COLUMN IF NOT EXISTS extension_reason VARCHAR(120)"
)
# A hand-made column: a number out of range is cleared (an extension nobody
# answered through the site has no length to keep), an open row carries none.
REPAIR_EXTENDED_DAYS = (
    f"UPDATE {PROMOTIONS} SET extended_days = NULL WHERE extended_days IS NOT NULL "
    f"AND (extended_days NOT BETWEEN {MIN_DAYS} AND {MAX_DAYS} OR outcome IS DISTINCT FROM "
    "'extended') RETURNING id"
)
DROP_EXTENDED_DAYS_CHECK = f"ALTER TABLE {PROMOTIONS} DROP CONSTRAINT IF EXISTS {CK_EXTENDED_DAYS}"
ADD_EXTENDED_DAYS_CHECK = (
    f"ALTER TABLE {PROMOTIONS} ADD CONSTRAINT {CK_EXTENDED_DAYS} "
    f"CHECK (extended_days IS NULL OR extended_days BETWEEN {MIN_DAYS} AND {MAX_DAYS})"
)

DROP_OUTCOME_CHECK = f"ALTER TABLE {PROMOTIONS} DROP CONSTRAINT IF EXISTS {CK_OUTCOME}"
# The old CHECK held every row to the old set, which the new one contains; a
# word outside both can only be a hand's, and it is named, not guessed at.
UNKNOWN_OUTCOMES = (
    f"SELECT id, outcome FROM {PROMOTIONS} WHERE outcome IS NOT NULL "
    "AND outcome NOT IN ('promoted', 'failed', 'extended') ORDER BY id"
)
CLEAR_UNKNOWN_OUTCOMES = (
    f"UPDATE {PROMOTIONS} SET outcome = CASE WHEN chosen_spec IS NOT NULL THEN 'promoted' "
    "ELSE 'failed' END WHERE outcome IS NOT NULL "
    "AND outcome NOT IN ('promoted', 'failed', 'extended') AND resolved_at IS NOT NULL"
)
ADD_OUTCOME_CHECK = f"ALTER TABLE {PROMOTIONS} ADD CONSTRAINT {CK_OUTCOME} CHECK ({OUTCOME_CHECK})"

DROP_RESOLVED_CHECK = f"ALTER TABLE {PROMOTIONS} DROP CONSTRAINT IF EXISTS {CK_RESOLVED}"
ADD_RESOLVED_CHECK = (
    f"ALTER TABLE {PROMOTIONS} ADD CONSTRAINT {CK_RESOLVED} CHECK ({RESOLVED_CHECK})"
)
DROP_DAYS_CHECK = f"ALTER TABLE {PROMOTIONS} DROP CONSTRAINT IF EXISTS {CK_DAYS}"
ADD_DAYS_CHECK = f"ALTER TABLE {PROMOTIONS} ADD CONSTRAINT {CK_DAYS} CHECK ({DAYS_CHECK})"

# ------------------------------------------------------------------------------
# downgrade
# ------------------------------------------------------------------------------

FOLD_EXTENDED = (
    f"UPDATE {PROMOTIONS} SET outcome = 'failed' WHERE outcome = 'extended' RETURNING id"
)
ZERO_DAYS_TO_ONE = (
    f"UPDATE {PROMOTIONS} SET qualifying_days = 1 WHERE qualifying_days < 1 RETURNING id"
)
DROP_EXTENSION_COLUMNS = (
    f"ALTER TABLE {PROMOTIONS} DROP COLUMN IF EXISTS extended_days, "
    "DROP COLUMN IF EXISTS extension_reason"
)
ADD_OLD_OUTCOME_CHECK = (
    f"ALTER TABLE {PROMOTIONS} ADD CONSTRAINT {CK_OUTCOME} CHECK ({OLD_OUTCOME_CHECK})"
)
ADD_OLD_RESOLVED_CHECK = (
    f"ALTER TABLE {PROMOTIONS} ADD CONSTRAINT {CK_RESOLVED} CHECK ({OLD_RESOLVED_CHECK})"
)
ADD_OLD_DAYS_CHECK = f"ALTER TABLE {PROMOTIONS} ADD CONSTRAINT {CK_DAYS} CHECK ({OLD_DAYS_CHECK})"
DROP_TRAINEE_DAYS = f"ALTER TABLE {POSTS} DROP COLUMN IF EXISTS trainee_days"
CUSTOM_TRAINEE_DAYS = (
    f"SELECT count(*) FROM {POSTS} WHERE is_trainee AND trainee_days <> {DEFAULT_DAYS}"
)


def apply(conn) -> None:
    """The whole upgrade, on a plain connection (the test runs it too)."""
    conn.exec_driver_sql(ADD_TRAINEE_DAYS)
    repaired = conn.exec_driver_sql(REPAIR_TRAINEE_DAYS).all()
    print(
        f"[МІГРАЦІЯ] {POSTS}.trainee_days: порожніх або поза {MIN_DAYS}–{MAX_DAYS} "
        f"записано {DEFAULT_DAYS} днів: {len(repaired)}"
    )
    conn.exec_driver_sql(TRAINEE_DAYS_DEFAULT)
    conn.exec_driver_sql(DROP_TRAINEE_DAYS_CHECK)
    conn.exec_driver_sql(ADD_TRAINEE_DAYS_CHECK)

    conn.exec_driver_sql(ADD_EXTENSION_COLUMNS)
    cleared = conn.exec_driver_sql(REPAIR_EXTENDED_DAYS).all()
    if cleared:
        print(
            f"[МІГРАЦІЯ] {PROMOTIONS}.extended_days: очищено значень поза 1–60 "
            f"або без продовження: {len(cleared)}"
        )
    conn.exec_driver_sql(DROP_EXTENDED_DAYS_CHECK)
    conn.exec_driver_sql(ADD_EXTENDED_DAYS_CHECK)

    conn.exec_driver_sql(DROP_OUTCOME_CHECK)
    for row_id, word in conn.exec_driver_sql(UNKNOWN_OUTCOMES).all():
        print(f"[МІГРАЦІЯ] {PROMOTIONS}.{row_id}: невідомий результат «{word}» прочитано за постом")
    conn.exec_driver_sql(CLEAR_UNKNOWN_OUTCOMES)
    conn.exec_driver_sql(ADD_OUTCOME_CHECK)
    conn.exec_driver_sql(DROP_RESOLVED_CHECK)
    conn.exec_driver_sql(ADD_RESOLVED_CHECK)
    conn.exec_driver_sql(DROP_DAYS_CHECK)
    conn.exec_driver_sql(ADD_DAYS_CHECK)
    print(
        "[МІГРАЦІЯ] Стажування: у кожної посади своя кількість днів, третя відповідь "
        "«продовжити», дострокове завершення з нулем відмічених днів"
    )


def upgrade() -> None:
    apply(op.get_bind())


def revert(conn) -> None:
    """The whole downgrade, on a plain connection (the test runs it too)."""
    custom = conn.exec_driver_sql(CUSTOM_TRAINEE_DAYS).scalar()
    if custom:
        print(
            f"[МІГРАЦІЯ] Стажерських посад зі своєю кількістю днів: {custom} — "
            f"на попередній версії всі мають {DEFAULT_DAYS}"
        )
    conn.exec_driver_sql(DROP_RESOLVED_CHECK)
    conn.exec_driver_sql(DROP_OUTCOME_CHECK)
    conn.exec_driver_sql(DROP_DAYS_CHECK)
    folded = conn.exec_driver_sql(FOLD_EXTENDED).all()
    if folded:
        print(
            f"[МІГРАЦІЯ] Продовжені стажування закрито як «failed» (причина лишається в "
            f"журналі, не в рядку): {len(folded)}"
        )
    raised = conn.exec_driver_sql(ZERO_DAYS_TO_ONE).all()
    if raised:
        print(
            f"[МІГРАЦІЯ] Рядків стажування з нулем відмічених днів записано як 1 день: "
            f"{len(raised)}"
        )
    conn.exec_driver_sql(DROP_EXTENDED_DAYS_CHECK)
    conn.exec_driver_sql(DROP_EXTENSION_COLUMNS)
    conn.exec_driver_sql(ADD_OLD_OUTCOME_CHECK)
    conn.exec_driver_sql(ADD_OLD_RESOLVED_CHECK)
    conn.exec_driver_sql(ADD_OLD_DAYS_CHECK)
    conn.exec_driver_sql(DROP_TRAINEE_DAYS_CHECK)
    conn.exec_driver_sql(DROP_TRAINEE_DAYS)


def downgrade() -> None:
    revert(op.get_bind())
