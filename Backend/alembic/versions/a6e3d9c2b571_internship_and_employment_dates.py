"""The dates a trainee's card was missing: internship start/end, «оформлення з»

Revision ID: a6e3d9c2b571
Revises: f3b8d2c6a917
Create Date: 2026-09-03

Migration B of the improvement program (03.09.2026). Migration A merged every
trainee flavour into the single `trainee` post; this one gives the person the
three dates the office kept asking the foremen for out loud:

**`internship_started_on` / `internship_ended_on`** — when the trial period
began and when it ended. Going forward these are stamped by the code at the
moment a trainee post is assigned or left (services/trainee_promotions.py owns
the rule). For the rows that already exist the stamps are backfilled from the
only evidence the database holds, and from nothing else:

- somebody wearing the trainee post today started on their **first qualifying
  day** — present, at least the hour, in a trainee post (the same three-part
  rule `core/trainee_policy.py` counts promotion days by), and only counting
  days after their previous trial ended, exactly as the nightly counter does;
- somebody already promoted ended on the day their **last resolved
  TraineePromotion** was answered, and started on the first qualifying day of
  the window that produced that answer.

Whoever has neither comes out NULL, which is the truth: the database does not
know. A veteran hired years before trainee posts existed gets no invented
internship.

**`employment_kind_since`** — since when the current «оформлення» holds.
Deliberately NOT backfilled: `employment_kind` itself was typed in with no
timestamp anywhere, and a migration that stamped today's date on sixty rows
would be claiming the whole roster changed its paperwork tonight. NULL reads
as «не вказано»; the column fills in as HR touches the cards.

The one constraint: an internship cannot end before it starts. In the schema
(invariant 9) because two writers stamp these columns — the dossier save and
the promotion resolve — and they must not be able to disagree into nonsense.
Message in CONSTRAINT_MESSAGES (main.py).
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a6e3d9c2b571"
down_revision: str | None = "f3b8d2c6a917"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CHECK_NAME = "ck_workers_internship_dates"

# One qualifying day, as SQL — the literal translation of
# core/trainee_policy.qualifying_mark plus the H-2 post snapshot rule: the day
# counts if the person was present for the hour IN a trainee post, where «in»
# is the stamped spec_code with the live post as the fallback for rows older
# than that column. Shared by both backfills below so the two cannot fork.
QUALIFYING_DAYS_CTE = """
    qual AS (
        SELECT DISTINCT a.worker_id, s.date AS day
          FROM attendances a
          JOIN shifts s ON s.id = a.shift_id
          JOIN workers w ON w.id = a.worker_id
          JOIN specializations sp
            ON sp.code = COALESCE(a.spec_code, w.specialization)
           AND sp.is_trainee IS TRUE
         WHERE a.is_present IS TRUE
           AND a.hours * 60 + a.minutes >= 60
    )
"""


def upgrade() -> None:
    bind = op.get_bind()

    # --- the columns ---------------------------------------------------------
    # All three nullable, none with a default: NULL is «невідомо/не вказано»,
    # a real state most of the roster is in tonight, not a blank waiting for a
    # value. IF NOT EXISTS for the drift reason a3d7f1c9e582 gives — this
    # schema was built by create_all() once and has been patched by hand since.
    op.execute("ALTER TABLE workers ADD COLUMN IF NOT EXISTS internship_started_on DATE")
    op.execute("ALTER TABLE workers ADD COLUMN IF NOT EXISTS internship_ended_on DATE")
    op.execute("ALTER TABLE workers ADD COLUMN IF NOT EXISTS employment_kind_since DATE")

    # --- backfill: whoever wears the trainee post tonight --------------------
    # Their internship is OPEN: started is the first qualifying day of the
    # current trial, ended stays NULL. The boundary is the last RESOLVED
    # promotion — an open row belongs to this very internship (trial over,
    # question pending) and must not push the start past its own days.
    #
    # COALESCE keeps a hand-typed value (the columns may pre-exist, see the
    # IF NOT EXISTS above): evidence fills blanks, it does not overwrite what
    # the office already wrote down.
    started_open = bind.execute(
        sa.text(
            f"""
            WITH boundary AS (
                SELECT tp.worker_id, MAX(tp.ended_on) AS after_day
                  FROM trainee_promotions tp
                 WHERE tp.resolved_at IS NOT NULL
                 GROUP BY tp.worker_id
            ),
            {QUALIFYING_DAYS_CTE}
            UPDATE workers w
               SET internship_started_on = COALESCE(w.internship_started_on, fq.first_day)
              FROM (
                    SELECT q.worker_id, MIN(q.day) AS first_day
                      FROM qual q
                      LEFT JOIN boundary b ON b.worker_id = q.worker_id
                     WHERE b.after_day IS NULL OR q.day > b.after_day
                     GROUP BY q.worker_id
                   ) fq
             WHERE w.id = fq.worker_id
               AND EXISTS (
                    SELECT 1 FROM specializations cur
                     WHERE cur.code = w.specialization AND cur.is_trainee IS TRUE
                   )
            """
        )
    ).rowcount

    # --- backfill: whoever was promoted before tonight -----------------------
    # `ended` is the Kyiv day the last resolved promotion was answered on —
    # the day the person stopped being a trainee, which is what the column
    # will mean going forward too. `started` is the first qualifying day of
    # the window that produced that promotion: after the previous trial's
    # ended_on, at or before this one's. Any earlier promotion of the same
    # person is necessarily resolved (the partial unique index allows one open
    # row, and a new row cannot open past it), so the boundary reads them all.
    closed = bind.execute(
        sa.text(
            f"""
            WITH last_resolved AS (
                SELECT DISTINCT ON (tp.worker_id)
                       tp.worker_id,
                       tp.ended_on,
                       (tp.resolved_at AT TIME ZONE 'Europe/Kyiv')::date AS resolved_day
                  FROM trainee_promotions tp
                 WHERE tp.worker_id IS NOT NULL AND tp.resolved_at IS NOT NULL
                 ORDER BY tp.worker_id, tp.resolved_at DESC
            ),
            {QUALIFYING_DAYS_CTE}
            UPDATE workers w
               SET internship_ended_on = COALESCE(w.internship_ended_on, lr.resolved_day),
                   internship_started_on = COALESCE(
                       w.internship_started_on,
                       (
                        SELECT MIN(q.day)
                          FROM qual q
                         WHERE q.worker_id = w.id
                           AND q.day <= lr.ended_on
                           AND NOT EXISTS (
                                SELECT 1 FROM trainee_promotions prev
                                 WHERE prev.worker_id = w.id
                                   AND prev.ended_on < lr.ended_on
                                   AND prev.ended_on >= q.day
                               )
                       )
                   )
              FROM last_resolved lr
             WHERE w.id = lr.worker_id
               AND NOT EXISTS (
                    SELECT 1 FROM specializations cur
                     WHERE cur.code = w.specialization AND cur.is_trainee IS TRUE
                   )
            """
        )
    ).rowcount

    # --- repair, then constrain (invariant 10) -------------------------------
    # The backfills cannot invert a pair (a window's first day precedes its
    # resolution by construction), but a hand-added column can hold anything,
    # and COALESCE above deliberately kept such values. An internship that
    # ends before it starts is nonsense said in dates — both halves go to
    # NULL, loudly, rather than aborting the deploy over them.
    repaired = bind.execute(
        sa.text(
            "UPDATE workers SET internship_started_on = NULL, internship_ended_on = NULL "
            "WHERE internship_started_on IS NOT NULL AND internship_ended_on IS NOT NULL "
            "AND internship_ended_on < internship_started_on"
        )
    ).rowcount
    if repaired:
        print(f"[МІГРАЦІЯ] Пар дат стажування, що суперечили собі, очищено: {repaired}")

    op.execute(f"ALTER TABLE workers DROP CONSTRAINT IF EXISTS {CHECK_NAME}")
    op.create_check_constraint(
        CHECK_NAME,
        "workers",
        "internship_started_on IS NULL OR internship_ended_on IS NULL "
        "OR internship_ended_on >= internship_started_on",
    )

    print(
        f"[МІГРАЦІЯ] Стажування: відкритих проставлено {started_open}, "
        f"закритих (з датою кінця) {closed}"
    )


def downgrade() -> None:
    # The CHECK goes first, by name — dropping a column it mentions would take
    # it along on this Postgres, and a downgrade must not depend on that.
    # The stamps die with the columns; re-upgrading re-derives every backfilled
    # value from the same evidence, and only loses stamps the new code wrote
    # between the two runs.
    op.drop_constraint(CHECK_NAME, "workers", type_="check")
    op.drop_column("workers", "internship_started_on")
    op.drop_column("workers", "internship_ended_on")
    op.drop_column("workers", "employment_kind_since")
    print("[МІГРАЦІЯ] Колонки дат стажування та оформлення прибрано")
