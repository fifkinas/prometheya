"""One announcement read slower than the rest: `announcement_slots.tempo`

Revision ID: c7e9b1d3f479
Revises: b5d7f9a2c368
Create Date: 2026-09-11

Batch «К», item «К-N12» (owner, 11.09.2026). How fast the synthesiser reads is
one number for the whole plant (`audio_settings.speech_tempo`), and the owner
wants the safety notice read slower than the lunch call without slowing the
lunch call down. `tempo INTEGER NULL` is that slot's own reading speed in
percent; NULL is «як загальний» -- the row follows the plant-wide knob and
keeps following it when that knob moves.

The same bounds as the global one, and for the same reason
(`ck_audio_settings_speech_tempo`, 60-110): `ck_announcement_slots_tempo`
allows NULL or 60 to 110, message in CONSTRAINT_MESSAGES. The shape is
`gain`'s exactly -- a per-slot override of a plant-wide knob, NULL meaning
«follow it» -- which is why it is a nullable column and not a value copied
down from the settings row.

**Nothing goes stale on the deploy.** Every existing row arrives with tempo
NULL, so `effective_tempo` reads the same number it read yesterday and no
`audio_hash` changes. What changes after this is only which rows a move of the
global slider re-voices (question 15a): the ones that never asked for a tempo
of their own.

**Repair, then constrain (invariant 10).** A single nullable column is the
easiest thing in the plan to add by hand, so it is adopted rather than created:

* the column is added only where it is missing;
* a hand-made column of another type is read as a whole number where it is
  one, and emptied where it is not -- an unreadable tempo is «як загальний»,
  which is what the row was doing before somebody typed into it;
* a number outside 60-110 is clamped into the range rather than emptied, the
  way d7a3f9c2e815 clamped a hand-typed 150 on the global knob: somebody
  wanted the reading changed in that direction, and the rule decides only how
  far it may go. Each clamp is named in the deploy log with the value it had;
* only then the CHECK.

The downgrade drops the CHECK and the column: one release back every slot is
read at the plant-wide tempo again, which is what all of them did before.

Every value is spelled out rather than imported from `core.*`: a migration has
to reproduce 11 September 2026 forever, and an import reproduces whatever the
other file says next year.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c7e9b1d3f479"
down_revision: str | None = "b5d7f9a2c368"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "announcement_slots"
COLUMN = "tempo"
TEMPO = "ck_announcement_slots_tempo"
TEMPO_SQL = "tempo IS NULL OR (tempo >= 60 AND tempo <= 110)"
FLOOR = 60
CEILING = 110


def _column_type(conn) -> str | None:
    return conn.execute(
        sa.text(
            "SELECT data_type FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = :t AND column_name = :c"
        ),
        {"t": TABLE, "c": COLUMN},
    ).scalar()


def repair(conn) -> None:
    """Everything before the CHECK, on a column that is already INTEGER.

    Separate from upgrade() so tests/test_k_schema.py can run it against rows
    the CHECK would refuse.
    """
    clamped = conn.execute(
        sa.text(
            f"WITH found AS (SELECT id, {COLUMN} AS was FROM {TABLE} "
            f"WHERE {COLUMN} NOT BETWEEN :lo AND :hi) "
            f"UPDATE {TABLE} t SET {COLUMN} = GREATEST(:lo, LEAST(:hi, found.was)) "
            f"FROM found WHERE t.id = found.id RETURNING found.id, found.was, t.{COLUMN}"
        ),
        {"lo": FLOOR, "hi": CEILING},
    ).fetchall()
    for slot_id, was, now in clamped:
        print(
            f"[МІГРАЦІЯ] {TABLE}.{COLUMN}: {was} % поза межами {FLOOR}–{CEILING} % — "
            f"записано {now} % (оголошення {slot_id})"
        )


def upgrade() -> None:
    conn = op.get_bind()

    conn.exec_driver_sql(f"ALTER TABLE {TABLE} ADD COLUMN IF NOT EXISTS {COLUMN} INTEGER")

    if _column_type(conn) != "integer":
        # A hand-made column is most likely TEXT. Anything that is not a whole
        # number becomes NULL, which reads as «як загальний» — the tempo the
        # row was already being read at.
        unreadable = conn.execute(
            sa.text(
                f"SELECT id, {COLUMN}::text FROM {TABLE} "
                f"WHERE {COLUMN} IS NOT NULL AND trim({COLUMN}::text) !~ '^\\s*-?[0-9]{{1,9}}\\s*$'"
            )
        ).fetchall()
        for slot_id, raw in unreadable:
            print(
                f"[МІГРАЦІЯ] {TABLE}.{COLUMN}: «{raw.strip()}» не є числом — оголошення "
                f"{slot_id} читається із загальним темпом"
            )
        conn.exec_driver_sql(
            f"ALTER TABLE {TABLE} ALTER COLUMN {COLUMN} TYPE INTEGER USING "
            f"CASE WHEN trim({COLUMN}::text) ~ '^\\s*-?[0-9]{{1,9}}\\s*$' "
            f"THEN trim({COLUMN}::text)::integer END"
        )

    repair(conn)

    present = {
        row[0]
        for row in conn.execute(
            sa.text(
                f"SELECT conname FROM pg_constraint WHERE conrelid = 'public.{TABLE}'::regclass"
            )
        ).fetchall()
    }
    if TEMPO in present:
        print(f"[МІГРАЦІЯ] Обмеження {TEMPO} вже стоїть")
    else:
        conn.exec_driver_sql(f"ALTER TABLE {TABLE} ADD CONSTRAINT {TEMPO} CHECK ({TEMPO_SQL})")
        print(
            "[МІГРАЦІЯ] Кожне оголошення може мати власний темп мовлення; порожньо — як загальний"
        )


def downgrade() -> None:
    # One release back every announcement is read at the plant-wide tempo,
    # which is what all of them were read at before this revision.
    op.execute(f"ALTER TABLE {TABLE} DROP CONSTRAINT IF EXISTS {TEMPO}")
    op.execute(f"ALTER TABLE {TABLE} DROP COLUMN IF EXISTS {COLUMN}")
