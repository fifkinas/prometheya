#!/bin/sh
# =============================================================
# Preparing the database before the application starts.
#
# The schema used to be created by Base.metadata.create_all() during startup.
# That only works for new tables: create_all cannot add a column to an existing
# one, so any change to a model silently failed to reach production. Alembic is
# the source of truth now.
#
# The script distinguishes three cases so the factory never needs manual steps:
#   1) the database has tables but no alembic_version -> a historical database
#      created by create_all. Stamp it with the baseline and migrate.
#   2) alembic_version holds a revision that is NOT in the current chain ->
#      a leftover from the old migrations that were deleted along with the move
#      to a new baseline. The schema itself is intact, so re-stamp and carry on.
#   3) the database is empty or already managed by Alembic -> just upgrade.
#
# Case 2 took the factory down once: `alembic upgrade head` failed with
# "Can't locate revision identified by ...", the container went into a restart
# loop, and the backend never came up at all.
# =============================================================
set -e

# Everything here -- the wait, the stamp decision, alembic -- connects as the
# schema owner («И-8»): MIGRATION_DATABASE_URL when it is set, DATABASE_URL
# otherwise. After the «И-8» window DATABASE_URL is the app's role, which can
# change no table, so a stamp or a migration through it would be refused.

echo "[PRESTART] Checking the state of the database..."

BASELINE_REV="c5e4c87f84ab"

# Wait until Postgres starts accepting connections.
python - <<'PY'
import os, time, sys
from sqlalchemy import create_engine, text

url = os.environ.get("MIGRATION_DATABASE_URL") or os.environ["DATABASE_URL"]
# Alembic and this check both use the synchronous driver.
sync_url = url.replace("+asyncpg", "+psycopg")

for attempt in range(30):
    try:
        eng = create_engine(sync_url, pool_pre_ping=True)
        with eng.connect() as c:
            c.execute(text("SELECT 1"))
        print(f"[PRESTART] Database reachable (attempt {attempt + 1})")
        sys.exit(0)
    except Exception as e:
        if attempt == 29:
            print(f"[PRESTART] Database unreachable: {e}")
            sys.exit(1)
        time.sleep(2)
PY

# Decide whether the database needs re-stamping with the baseline.
NEEDS_STAMP=$(python - <<'PY'
import os
import re
from pathlib import Path

from sqlalchemy import create_engine, inspect, text

url = (os.environ.get("MIGRATION_DATABASE_URL") or os.environ["DATABASE_URL"]).replace(
    "+asyncpg", "+psycopg"
)
engine = create_engine(url)
tables = set(inspect(engine).get_table_names())

# An empty alembic_version table is not enough to call the database managed:
# even `alembic revision --autogenerate` creates it without writing a version.
# So what matters is whether a ROW with a version is present.
current = None
if "alembic_version" in tables:
    with engine.connect() as conn:
        row = conn.execute(text("SELECT version_num FROM alembic_version")).first()
        current = row[0] if row else None

# Which revisions exist in this image at all.
known = set()
for path in Path("alembic/versions").glob("*.py"):
    match = re.search(r"^revision(?::\s*str)?\s*=\s*['\"]([^'\"]+)['\"]", path.read_text(encoding="utf-8"), re.M)
    if match:
        known.add(match.group(1))

# Only stamp when the schema already exists: on an empty database that would
# tell Alembic the tables had been created, and no migration would ever run.
schema_exists = "workers" in tables

if not schema_exists:
    print("none")
elif current is None:
    print("fresh")
elif current not in known:
    # An orphaned revision from the deleted migrations.
    print(f"orphan:{current}")
else:
    print("none")
PY
)

case "$NEEDS_STAMP" in
    fresh)
        echo "[PRESTART] Existing database was created without Alembic -- stamping baseline ${BASELINE_REV}"
        alembic stamp "$BASELINE_REV"
        ;;
    orphan:*)
        OLD_REV="${NEEDS_STAMP#orphan:}"
        echo "[PRESTART] The database holds revision ${OLD_REV}, which is not in the current migration chain."
        echo "[PRESTART] That is a leftover from the old migrations. The schema is intact -- re-stamping baseline ${BASELINE_REV}."
        # --purge specifically: a plain stamp first tries to locate the CURRENT
        # revision in the chain and fails with the same "Can't locate revision".
        # --purge empties alembic_version before writing the new marker.
        alembic stamp --purge "$BASELINE_REV"
        ;;
    *)
        ;;
esac

echo "[PRESTART] Applying migrations..."
alembic upgrade head

echo "[PRESTART] Done. Starting the application."
exec "$@"
