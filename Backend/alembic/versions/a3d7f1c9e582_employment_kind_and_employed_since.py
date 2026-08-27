"""The two office columns: «оформлення» and «Працює з»

Revision ID: a3d7f1c9e582
Revises: c8f3d1a7b264
Create Date: 2026-08-27

Two columns the office has been keeping on paper, asked for by the owner on
27.08.2026.

**`employment_kind`** — whether the plant carries this person on the books.
Two values and NULL, with the CHECK in the schema rather than in the service
(invariant 9): three screens write this column, and a typo in any of them
would tint the HR calendar by a string nobody recognises.

Nothing is backfilled. There is no evidence anywhere in this database of how
somebody is employed, and a migration that guessed «official» for the whole
roster would be inventing a fact about sixty people's paperwork. NULL means
«не вказано» and is drawn as no tint at all; the new «До заповнення» tab is
where they get filled in.

**`employed_since`** — the first working day, as a fact. `starts_on` beside it
is the *plan*, and it is cleared the moment the day arrives, so it cannot
answer «відколи ця людина працює». This one is backfilled from the earliest
shift the person was marked present on, which is the only evidence the
database does hold. It is deliberately a narrow claim:

- `is_present` only. A row saying somebody was absent is not evidence they
  worked that day, and the earliest mark on many cards is exactly that.
- Through `shifts.date`, not the attendance row's own timestamps — the shift's
  date is the working day, and a correction typed in on Monday about Friday
  must not read as Monday.
- Whoever has never been marked present comes out NULL, and lands on HR's
  «До заповнення» worklist to be typed in from the paperwork. That is most
  likely to be somebody hired last week, whose date the office still knows.

The backfill is one UPDATE with a correlated MIN, and it is the reason this
migration is rehearsed on a copy of the plant's data before it ships
(`scripts/staging_migrate.py --from-dump`): it touches every row in `workers`
that has ever been in a shift, and the count it reports is the count that must
look right.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a3d7f1c9e582"
down_revision: str | None = "c8f3d1a7b264"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CHECK_NAME = "ck_workers_employment_kind"


def upgrade() -> None:
    bind = op.get_bind()

    # --- the columns ---------------------------------------------------------
    # Both nullable and both without a server default: «не вказано» is a real
    # state here, not a placeholder waiting to be replaced, and a default would
    # make sixty people look officially employed to every screen that reads the
    # column.
    #
    # IF NOT EXISTS for the reason c8a1e4f60b39 and c1f7b4e3d902 give: this
    # schema was built by create_all() once and has drifted since, and a bare
    # ADD COLUMN aborts the whole deployment over a column somebody already
    # added by hand. The office has been keeping both of these on paper, so a
    # hand-added «оформлення» is the likeliest drift there is here.
    op.execute("ALTER TABLE workers ADD COLUMN IF NOT EXISTS employment_kind VARCHAR(20)")
    op.execute("ALTER TABLE workers ADD COLUMN IF NOT EXISTS employed_since DATE")

    # --- repair, then constrain (invariant 10) -------------------------------
    # A column this migration created is empty and there is nothing to repair.
    # A column that was already there is not: it was filled in by whoever added
    # it, in whatever words they used, and «офіційно» typed into psql is the
    # value that would otherwise abort the ADD CONSTRAINT below. Anything
    # outside the vocabulary becomes NULL: an unreadable value is «не вказано»
    # said badly, and «До заповнення» is where it gets said properly.
    repaired = bind.execute(
        sa.text(
            "UPDATE workers SET employment_kind = NULL "
            "WHERE employment_kind IS NOT NULL "
            "AND employment_kind NOT IN ('official', 'unofficial')"
        )
    ).rowcount
    if repaired:
        print(f"[МІГРАЦІЯ] Незрозумілих значень оформлення очищено: {repaired}")

    # DROP IF EXISTS first, for the same drift: a column added by hand can carry
    # a constraint added by hand under this very name, and CREATE would abort on
    # it. Dropping and re-creating is also the only way to be sure the rule in
    # the database is the rule written here, rather than something narrower
    # somebody typed in a hurry.
    op.execute(f"ALTER TABLE workers DROP CONSTRAINT IF EXISTS {CHECK_NAME}")
    op.create_check_constraint(
        CHECK_NAME,
        "workers",
        "employment_kind IS NULL OR employment_kind IN ('official', 'unofficial')",
    )

    # --- the backfill --------------------------------------------------------
    # `is_present` and `shifts.date`, for the reasons in the docstring. The
    # subquery is correlated rather than a GROUP BY join because a worker with
    # no shifts must come out NULL, not be dropped from the UPDATE — which a
    # join would do silently and which is the case «До заповнення» exists for.
    #
    # `WHERE employed_since IS NULL` is not an optimisation. The subquery
    # returns NULL for somebody who has never been marked present, so without
    # that line this statement would overwrite a date the office had already
    # typed into a hand-added column with nothing at all.
    filled = bind.execute(
        sa.text(
            """
            UPDATE workers w
               SET employed_since = (
                   SELECT MIN(s.date)
                     FROM attendances a
                     JOIN shifts s ON s.id = a.shift_id
                    WHERE a.worker_id = w.id
                      AND a.is_present IS TRUE
               )
             WHERE w.employed_since IS NULL
            """
        )
    ).rowcount
    known = bind.execute(
        sa.text("SELECT count(*) FROM workers WHERE employed_since IS NOT NULL")
    ).scalar_one()
    blank = bind.execute(
        sa.text("SELECT count(*) FROM workers WHERE employed_since IS NULL")
    ).scalar_one()
    print(f"[МІГРАЦІЯ] Рядків оброблено: {filled}; «Працює з» відомо: {known}, порожньо: {blank}")


def downgrade() -> None:
    # The CHECK goes first: dropping the column it names would take it along,
    # but only on this Postgres, and a downgrade that depends on that is a
    # downgrade that breaks the day somebody runs it elsewhere.
    op.drop_constraint(CHECK_NAME, "workers", type_="check")
    op.drop_column("workers", "employed_since")
    op.drop_column("workers", "employment_kind")
