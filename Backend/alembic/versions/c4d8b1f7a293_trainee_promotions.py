"""When a trial period ends, and what it ends in

Revision ID: c4d8b1f7a293
Revises: b2e7f4a9c135
Create Date: 2026-08-27

The plant has had trainee posts since `d7f2c5e8a9b4` and no notion of a trial
period ending. Somebody stayed «Стажер зварник» until a person remembered to
change it, which on the shop floor means until payroll noticed — a trainee is
paid the low rate, and the post is what prices the day (H-2).

The owner's rule, 27.08.2026: five different days with at least an hour on each,
and on the sixth day the period is over. `core/trainee_policy.py` holds the
counting; this migration holds the two things the counting needs from the
schema.

**Which posts are trial posts** (`specializations.is_trainee`). A flag, not a
prefix match: «Стажер паяльщик» and «Стажер зварник» were typed in by hand as
Ukrainian codes, `trainee` is seeded English, and the next one will be whatever
somebody types. The backfill below IS a prefix match, because that is the only
evidence this database holds today — but it runs once, and after it the answer
is a column somebody can correct.

**What the period ends in** (`specializations.trainee_next_posts`, a text
array). One value means automatic, several mean the foreman picks between
exactly those, NULL means the foreman picks from every ordinary post. The plan
for this batch called the column `trainee_result` and gave it a single code or
NULL; it is plural here because «Стажер паяльщик» has two ends — «Паяльник» and
«Паяльник конекторів» — and a singular column would have needed a second column
beside it to say so.

An array rather than a delimited string so PostgreSQL types it, and without a
foreign key on the elements because PostgreSQL has none for array members. The
consequence is handled where it lands: the service filters the offered posts
against the live dictionary, so a code that has since been renamed drops out of
the list rather than reaching a screen (`services/trainee_promotions.py`).

**The two new posts** the owner asked for in the same message: «Комірник» (an
ordinary post at the low rate) and «Паяльник конекторів» (`connector_solderer`,
high rate like the solderer beside it — the rate lives in the dictionary, and
`is_high_rate` is editable there, so this is a starting value and not a rule).

**`trainee_promotions`** records that a period ended and who closed it. It is a
worklist, not a log: the journal already records the post change. What it adds
is the interval between the rule being satisfied and a human deciding — the
days the plant would otherwise keep paying a trainee rate to somebody who has
stopped being a trainee.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c4d8b1f7a293"
down_revision: str | None = "b2e7f4a9c135"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# The posts this batch adds, with the rate the owner named for each.
NEW_POSTS = (
    ("storekeeper", False),
    ("connector_solderer", True),
)


def upgrade() -> None:
    bind = op.get_bind()

    # --- the dictionary gains two answers ------------------------------------
    # IF NOT EXISTS for the reason d7f2c5e8a9b4 and c8a1e4f60b39 give: this
    # schema was built by create_all() once and has been edited by hand since.
    op.execute(
        "ALTER TABLE specializations ADD COLUMN IF NOT EXISTS is_trainee BOOLEAN "
        "NOT NULL DEFAULT false"
    )
    op.execute("ALTER TABLE specializations ADD COLUMN IF NOT EXISTS trainee_next_posts VARCHAR[]")

    # --- which of today's posts are trial posts ------------------------------
    # `trainee` by code, the two Ukrainian rows by prefix. Deliberately NOT a
    # LIKE on «%стаж%»: «Студент» is not a trainee post — a student is here for
    # the summer and goes back to school, and promoting them into a welder on
    # their fifth day is exactly the sort of thing an over-eager pattern does.
    marked = bind.execute(
        sa.text(
            "UPDATE specializations SET is_trainee = true "
            "WHERE code = 'trainee' OR code ILIKE 'Стажер%'"
        )
    ).rowcount

    # «Стажер зварник» has one end and needs nobody's opinion. The other two are
    # left NULL: «Стажер паяльщик» gets its pair below, once the post it needs
    # exists, and plain `trainee` says what somebody is not rather than what
    # they are learning, so there is nothing to narrow it to.
    bind.execute(
        sa.text(
            "UPDATE specializations SET trainee_next_posts = ARRAY['welder'] "
            "WHERE code ILIKE 'Стажер зварник%'"
        )
    )

    # --- the two new posts ---------------------------------------------------
    # ON CONFLICT DO NOTHING (invariant 8): the director may already have typed
    # either of these into «Довідник посад», and their row is the one that
    # counts — display order, rate and all.
    for code, high_rate in NEW_POSTS:
        bind.execute(
            sa.text(
                "INSERT INTO specializations (code, is_retired, is_high_rate, display_order) "
                "VALUES (:code, false, :high_rate, "
                "  (SELECT COALESCE(MAX(display_order), 0) + 1 FROM specializations)) "
                "ON CONFLICT ON CONSTRAINT uq_specializations_code DO NOTHING"
            ),
            {"code": code, "high_rate": high_rate},
        )

    # Now that the post exists. Two ends, and the foreman who watched the person
    # for five days is who knows which.
    bind.execute(
        sa.text(
            "UPDATE specializations "
            "SET trainee_next_posts = ARRAY['solderer', 'connector_solderer'] "
            "WHERE code ILIKE 'Стажер паяльщик%'"
        )
    )

    # --- the worklist --------------------------------------------------------
    op.create_table(
        "trainee_promotions",
        sa.Column("id", sa.Integer(), primary_key=True),
        # SET NULL and the name beside it, like every other actor column in this
        # schema: deleting somebody must not erase the record that their trial
        # period ended, only forget which card it pointed at.
        sa.Column(
            "worker_id",
            sa.Integer(),
            sa.ForeignKey("workers.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("worker_name", sa.String(), nullable=False),
        # The trial post as it was on the day, not as the dictionary reads now.
        sa.Column("spec_code", sa.String(), nullable=False),
        sa.Column("qualifying_days", sa.Integer(), nullable=False),
        # The day the fifth qualifying shift fell on — «period ended THEN»,
        # which is not the same as when this row was written.
        sa.Column("ended_on", sa.Date(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "resolved_by_id",
            sa.Integer(),
            sa.ForeignKey("workers.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("resolved_by_name", sa.String(), nullable=True),
        sa.Column("chosen_spec", sa.String(), nullable=True),
        # Resolved means all three are filled in; open means none of them are.
        # In the schema (invariant 9) because two writers close these rows —
        # the nightly job for the automatic ones and a foreman for the rest —
        # and a half-closed row is a person who is neither promoted nor on
        # anybody's list.
        sa.CheckConstraint(
            "(resolved_at IS NULL AND chosen_spec IS NULL AND resolved_by_name IS NULL) "
            "OR (resolved_at IS NOT NULL AND chosen_spec IS NOT NULL "
            "    AND resolved_by_name IS NOT NULL)",
            name="ck_trainee_promotions_resolved",
        ),
        sa.CheckConstraint("qualifying_days > 0", name="ck_trainee_promotions_days"),
    )

    # One OPEN row per person, and any number of closed ones — somebody rehired
    # as a trainee a year later gets a second trial period, and that is right.
    # Partial, so the uniqueness is exactly the rule and not a stricter one.
    # It is also what makes the nightly job's INSERT … ON CONFLICT DO NOTHING
    # possible (invariant 8) instead of a select-then-insert that would open a
    # second row for the same person the night a run overlapped.
    op.create_index(
        "uq_trainee_promotions_open",
        "trainee_promotions",
        ["worker_id"],
        unique=True,
        postgresql_where=sa.text("resolved_at IS NULL"),
    )
    # How the tablet reads the table: everything still open, oldest first.
    op.create_index(
        "ix_trainee_promotions_open",
        "trainee_promotions",
        ["ended_on"],
        postgresql_where=sa.text("resolved_at IS NULL"),
    )

    trainee_posts = bind.execute(
        sa.text("SELECT count(*) FROM specializations WHERE is_trainee")
    ).scalar_one()
    print(f"[МІГРАЦІЯ] Посад-стажувань: {trainee_posts} (позначено цим прогоном: {marked})")


def downgrade() -> None:
    op.drop_index("ix_trainee_promotions_open", table_name="trainee_promotions")
    op.drop_index("uq_trainee_promotions_open", table_name="trainee_promotions")
    op.drop_table("trainee_promotions")
    op.drop_column("specializations", "trainee_next_posts")
    op.drop_column("specializations", "is_trainee")
    # The two seeded posts stay, like d7f2c5e8a9b4's trainee rows before them:
    # they are ordinary dictionary entries, and by the time anybody runs this
    # there may be people holding them.
