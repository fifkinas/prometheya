"""A session says when a fresh table code proved it, and where the phone stood («СК-24», «СК-25»)

Revision ID: f6a2c9e4b718
Revises: b4e8c2a6f193
Create Date: 2026-11-01

Worker phones leave the plant LAN (P-10/P-11, the owner on card «В-63»): the
network stops being the proof that a phone is in the hall, and a fresh code
from a table's screen, spent at a live station socket, takes its place. The
proof belongs to the device that showed it, so it is written on the device's
row in `worker_sessions`:

  * **`proved_at`** (timestamptz, NULL) -- when a fresh code last proved this
    session at a live screen; the routes that act on the floor ask for it
    within the current station day (`core.security.require_floor_proof`);
  * **`proved_station_code`** (varchar 16, NULL) -- the table whose screen
    showed that code; NULL for the wall kiosk, which has no table.
    `ck_worker_sessions_proved`: a table without a time is refused;
  * **`geo_lat`, `geo_lon`** (double precision), **`geo_accuracy_m`**
    (integer), **`geo_state`** (varchar 12) -- the position the phone reported
    with its last claim, a recorded signal and never a gate.
    `ck_worker_sessions_geo_state`: `ok`, `denied`, `unavailable`, `timeout`
    or nothing; `ck_worker_sessions_geo_point`: a point exactly when the state
    is `ok`, on the globe, and an accuracy that is not negative.

**Repair, then constrain** (invariant 10). The new columns arrive empty, which
every constraint accepts; the one honest backfill is the table sessions: a row
with `station_code` was opened by a PIN or a badge at a kiosk behind the
STATION gate, which IS a presence proof at that table, so it is stamped
`proved_at = created_at`, `proved_station_code = station_code`. A phone's
row stays unproved -- nothing in the row says which door opened it -- and the
next scan of a table's code proves it. Both counts are printed.

**The downgrade** drops the six columns and their three constraints; nothing
else read them.

Every value is spelled out rather than imported from `core.*` or `services.*`;
no SQL here is built from anything but constants.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "f6a2c9e4b718"
down_revision: str | None = "b4e8c2a6f193"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SESSIONS = "worker_sessions"
STATION_CODE_LEN = 16
GEO_STATE_LEN = 12
CK_PROVED = "ck_worker_sessions_proved"
CK_GEO_STATE = "ck_worker_sessions_geo_state"
CK_GEO_POINT = "ck_worker_sessions_geo_point"
ADD_COLUMNS = (
    "ADD COLUMN IF NOT EXISTS proved_at TIMESTAMP WITH TIME ZONE, "
    f"ADD COLUMN IF NOT EXISTS proved_station_code VARCHAR({STATION_CODE_LEN}), "
    "ADD COLUMN IF NOT EXISTS geo_lat DOUBLE PRECISION, "
    "ADD COLUMN IF NOT EXISTS geo_lon DOUBLE PRECISION, "
    "ADD COLUMN IF NOT EXISTS geo_accuracy_m INTEGER, "
    f"ADD COLUMN IF NOT EXISTS geo_state VARCHAR({GEO_STATE_LEN})"
)
DROP_COLUMNS = (
    "DROP COLUMN IF EXISTS proved_at, DROP COLUMN IF EXISTS proved_station_code, "
    "DROP COLUMN IF EXISTS geo_lat, DROP COLUMN IF EXISTS geo_lon, "
    "DROP COLUMN IF EXISTS geo_accuracy_m, DROP COLUMN IF EXISTS geo_state"
)
PROVED_CHECK = "proved_station_code IS NULL OR proved_at IS NOT NULL"
GEO_STATE_CHECK = "geo_state IS NULL OR geo_state IN ('ok', 'denied', 'unavailable', 'timeout')"
GEO_POINT_CHECK = (
    "(geo_state IS NOT DISTINCT FROM 'ok') = (geo_lat IS NOT NULL AND geo_lon IS NOT NULL) "
    "AND (geo_lat IS NULL OR geo_lat BETWEEN -90 AND 90) "
    "AND (geo_lon IS NULL OR geo_lon BETWEEN -180 AND 180) "
    "AND (geo_accuracy_m IS NULL OR geo_accuracy_m >= 0)"
)


def upgrade() -> None:
    conn = op.get_bind()
    op.execute(f"ALTER TABLE {SESSIONS} {ADD_COLUMNS}")

    # Repair: a column somebody added by hand may already hold what the
    # constraints below refuse. A table without a time loses the table; a
    # state outside the four, or a point that disagrees with its state, loses
    # the whole reading -- a position is a signal, and a wrong one is worse
    # than none.
    orphans = int(
        conn.execute(
            sa.text(
                f"UPDATE {SESSIONS} SET proved_station_code = NULL "
                "WHERE proved_station_code IS NOT NULL AND proved_at IS NULL"
            )
        ).rowcount
        or 0
    )
    bad_geo = int(
        conn.execute(
            sa.text(
                f"UPDATE {SESSIONS} SET geo_lat = NULL, geo_lon = NULL, "
                "geo_accuracy_m = NULL, geo_state = NULL "
                f"WHERE NOT COALESCE(({GEO_STATE_CHECK}) AND ({GEO_POINT_CHECK}), false)"
            )
        ).rowcount
        or 0
    )
    stamped = int(
        conn.execute(
            sa.text(
                f"UPDATE {SESSIONS} SET proved_at = created_at, "
                "proved_station_code = station_code "
                "WHERE station_code IS NOT NULL AND proved_at IS NULL"
            )
        ).rowcount
        or 0
    )
    print(
        f"[МІГРАЦІЯ] Доказ присутності: сесій стола позначено {stamped}; "
        f"стіл без часу очищено {orphans}; хибних геопозицій очищено {bad_geo}"
    )

    op.execute(f"ALTER TABLE {SESSIONS} DROP CONSTRAINT IF EXISTS {CK_PROVED}")
    op.execute(f"ALTER TABLE {SESSIONS} ADD CONSTRAINT {CK_PROVED} CHECK ({PROVED_CHECK})")
    op.execute(f"ALTER TABLE {SESSIONS} DROP CONSTRAINT IF EXISTS {CK_GEO_STATE}")
    op.execute(f"ALTER TABLE {SESSIONS} ADD CONSTRAINT {CK_GEO_STATE} CHECK ({GEO_STATE_CHECK})")
    op.execute(f"ALTER TABLE {SESSIONS} DROP CONSTRAINT IF EXISTS {CK_GEO_POINT}")
    op.execute(f"ALTER TABLE {SESSIONS} ADD CONSTRAINT {CK_GEO_POINT} CHECK ({GEO_POINT_CHECK})")


def downgrade() -> None:
    op.execute(f"ALTER TABLE {SESSIONS} DROP CONSTRAINT IF EXISTS {CK_GEO_POINT}")
    op.execute(f"ALTER TABLE {SESSIONS} DROP CONSTRAINT IF EXISTS {CK_GEO_STATE}")
    op.execute(f"ALTER TABLE {SESSIONS} DROP CONSTRAINT IF EXISTS {CK_PROVED}")
    op.execute(f"ALTER TABLE {SESSIONS} {DROP_COLUMNS}")
