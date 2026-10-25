"""A defect found at a work table, and a table freed by its holder's own badge

Revision ID: a9d3f7c1e5b2
Revises: f7c2a9d4b815
Create Date: 2026-10-25

Batch «КЯ», items «КЯ-1» and «КЯ-7» (designed 25.10.2026 on Fable). Two CHECKs
widen by one value each, and nothing else in the schema moves:

  * **`ck_stage_events_source` gains `found`.** A welder or a solderer who picks
    up a bad pack presses «Брак» at their own table; the event is the
    `tested_defect` a testing verdict writes, with the table and the holder,
    and `found` is what tells every reader it is nobody's testing work — the
    norms, productivity, the tempo and the board leave it out, while the
    producer of the named stage is charged exactly as before («П-5»).
  * **`ck_workplace_bindings_reason` gains `badge`.** The holder frees the
    table at the station by scanning their own badge twice; none of the five
    reasons says that, and `left` is the phone's own «Звільнити стіл».

**Repair, then constrain** (invariant 10). Neither CHECK admits a value outside
its list, so a row that breaks the new list exists only where somebody dropped
the constraint by hand. Such a row is counted, printed and re-read as the
plainest older word — an unknown source as `manual`, an unknown reason as
`left` — before the constraint is put back, so the backend still starts.

**The downgrade** re-reads every `found` event as `station` (the table and the
holder stay, so the older code counts it as that person's testing verdict —
the price, said out loud and counted in the log) and every `badge` release as
`left`, then narrows both CHECKs back.

Every value is spelled out rather than imported from `core.*`; no SQL here is
built from anything but constants.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a9d3f7c1e5b2"
down_revision: str | None = "f7c2a9d4b815"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

EVENTS = "stage_events"
SOURCE_NAME = "ck_stage_events_source"
SOURCES_BEFORE = "('station', 'handheld', 'manual')"
SOURCES_AFTER = "('station', 'handheld', 'manual', 'found')"

BINDINGS = "workplace_bindings"
REASON_NAME = "ck_workplace_bindings_reason"
REASONS_BEFORE = "('left', 'moved', 'displaced', 'shift_end', 'retired')"
REASONS_AFTER = "('left', 'moved', 'displaced', 'shift_end', 'retired', 'badge')"

REPAIR_SOURCES = (
    f"UPDATE {EVENTS} SET source = 'manual' WHERE source NOT IN {SOURCES_AFTER} RETURNING id"
)
REPAIR_REASONS = (
    f"UPDATE {BINDINGS} SET release_reason = 'left' "
    f"WHERE release_reason IS NOT NULL AND release_reason NOT IN {REASONS_AFTER} RETURNING id"
)
FOLD_FOUND = f"UPDATE {EVENTS} SET source = 'station' WHERE source = 'found'"
FOLD_BADGE = f"UPDATE {BINDINGS} SET release_reason = 'left' WHERE release_reason = 'badge'"
# IF EXISTS: the only database that holds a value outside the list is one where
# somebody dropped the CHECK by hand, and the upgrade must still run there.
DROP_SOURCE = f"ALTER TABLE {EVENTS} DROP CONSTRAINT IF EXISTS {SOURCE_NAME}"
DROP_REASON = f"ALTER TABLE {BINDINGS} DROP CONSTRAINT IF EXISTS {REASON_NAME}"


def _swap(drop: str, name: str, table: str, condition: str) -> None:
    op.execute(drop)
    op.create_check_constraint(name, table, condition)


def upgrade() -> None:
    conn = op.get_bind()

    sources = [row[0] for row in conn.execute(sa.text(REPAIR_SOURCES))]
    for event_id in sources:
        print(f"[МІГРАЦІЯ] Подія сканування #{event_id}: невідоме джерело читаємо як «manual»")
    print(f"[МІГРАЦІЯ] stage_events.source: невідомих джерел виправлено: {len(sources)}")
    _swap(DROP_SOURCE, SOURCE_NAME, EVENTS, f"source IN {SOURCES_AFTER}")
    print("[МІГРАЦІЯ] stage_events.source: додано джерело «found» (брак, знайдений на столі)")

    reasons = [row[0] for row in conn.execute(sa.text(REPAIR_REASONS))]
    for binding_id in reasons:
        print(f"[МІГРАЦІЯ] Закріплення #{binding_id}: невідому причину читаємо як «left»")
    print(
        f"[МІГРАЦІЯ] workplace_bindings.release_reason: невідомих причин виправлено: {len(reasons)}"
    )
    _swap(
        DROP_REASON,
        REASON_NAME,
        BINDINGS,
        f"release_reason IS NULL OR release_reason IN {REASONS_AFTER}",
    )
    print("[МІГРАЦІЯ] workplace_bindings.release_reason: додано причину «badge»")


def downgrade() -> None:
    conn = op.get_bind()

    found = conn.execute(sa.text(FOLD_FOUND)).rowcount
    print(
        "[МІГРАЦІЯ] Брак, знайдений на столі, перечитано як перевірку на станції "
        f"(стара версія зарахує його тримачеві стола): {found}"
    )
    _swap(DROP_SOURCE, SOURCE_NAME, EVENTS, f"source IN {SOURCES_BEFORE}")

    badge = conn.execute(sa.text(FOLD_BADGE)).rowcount
    print(f"[МІГРАЦІЯ] Звільнень стола бейджем перечитано як «left»: {badge}")
    _swap(
        DROP_REASON,
        REASON_NAME,
        BINDINGS,
        f"release_reason IS NULL OR release_reason IN {REASONS_BEFORE}",
    )
