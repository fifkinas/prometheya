#!/bin/sh
# =============================================================
# Preparing the database before the application starts.
#
# The schema used to be created by Base.metadata.create_all() during startup.
# That only works for new tables: create_all cannot add a column to an existing
# one, so any change to a model silently failed to reach production. Alembic is
# the source of truth now.
#
# The script tells five states apart and prints the one it found, as
# `[PRESTART] state=... db=...`, on every start:
#   empty             no schema yet -> upgrade from nothing.
#   known             the database is at a revision of this image -> upgrade:
#                     nothing at head, the missing migrations behind it.
#   unstamped         a schema from before Alembic, with no version row ->
#                     stamp the baseline, then upgrade.
#   unknown-revision  the database is at a revision this image does NOT have ->
#                     touch nothing, migrate nothing, start the application.
#   stamp-lost        a modern schema whose version row is gone or says the
#                     first revision -> the same, and name the repair.
#
# An unknown revision is never stamped again («И-19»). The migrations live in
# the image, so a rollback after a deploy with a migration starts an image that
# has never heard of the revision the database is at: the database is newer, and
# nothing is wrong with it. This script used to call that a leftover of some
# deleted migrations, stamp the first revision over it and replay the chain. The
# replay dies on the first column that already exists, the stamp stays, and the
# container restarts for ever: the rollback meant to save the plant stopped it.
#
# scripts/check_prestart_states.py proves every state on a real Postgres, in the
# backend gate; the way out of the last two is docs/ci.md, "A rollback after a
# migration", and docs/database.md, "When the stamp is lost".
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

# Which of the five states this is. Three words: the state, every row of
# alembic_version, and those of them this image does not have ("-" for none).
ANSWER=$(BASELINE_REV="$BASELINE_REV" python - <<'PY'
import os
import re
from pathlib import Path

from sqlalchemy import create_engine, inspect, text

BASELINE_REV = os.environ["BASELINE_REV"]

# The first thing a replay of the whole chain trips on: revision 5 adds this
# column with a bare ADD COLUMN, and it is still there at head. A schema that has
# it is far past the baseline, whatever alembic_version says.
SENTINEL = ("material_transactions", "shift_id")

url = (os.environ.get("MIGRATION_DATABASE_URL") or os.environ["DATABASE_URL"]).replace(
    "+asyncpg", "+psycopg"
)
engine = create_engine(url)
tables = set(inspect(engine).get_table_names())

# An empty alembic_version table is not enough to call the database managed:
# even `alembic revision --autogenerate` creates it without writing a version.
# So what matters is whether a ROW with a version is present. Every row is read:
# one this image does not have is enough to make it the older one.
rows = []
if "alembic_version" in tables:
    with engine.connect() as conn:
        rows = sorted(row[0] for row in conn.execute(text("SELECT version_num FROM alembic_version")))

# Which revisions exist in this image at all.
known = set()
for path in Path("alembic/versions").glob("*.py"):
    match = re.search(r"^revision(?::\s*str)?\s*=\s*['\"]([^'\"]+)['\"]", path.read_text(encoding="utf-8"), re.M)
    if match:
        known.add(match.group(1))
unknown = [row for row in rows if row not in known]

# Asked only when the answer can matter, and of the catalogue alone. The usual
# way to list columns opens the table, so a start would wait behind a migration
# that alters it and was cut off by the rollback: Postgres holds the lock until
# that statement ends. A missing table means "no such column".
past_the_baseline = False
if rows in ([], [BASELINE_REV]):
    table, column = SENTINEL
    with engine.connect() as conn:
        found = conn.execute(
            text(
                "SELECT 1 FROM pg_attribute WHERE attrelid = to_regclass(:table)"
                " AND attname = :column AND NOT attisdropped"
            ),
            {"table": table, "column": column},
        )
        past_the_baseline = found.first() is not None

# Only stamp when the schema already exists: on an empty database that would
# tell Alembic the tables had been created, and no migration would ever run.
if "workers" not in tables:
    state = "empty"
elif unknown:
    state = "unknown-revision"
elif past_the_baseline:
    state = "stamp-lost"
elif not rows:
    state = "unstamped"
else:
    state = "known"
print(state, ",".join(rows) or "-", ",".join(unknown) or "-")
PY
)
read -r STATE DB_ROWS UNKNOWN_ROWS <<EOF
$ANSWER
EOF

# Spelled exactly so: the check after a deploy greps it, and a deploy is
# finished only when it says `known` (docs/ci.md).
echo "[PRESTART] state=${STATE} db=${DB_ROWS}"

case "$STATE" in
    unknown-revision)
        echo "[PRESTART] The database is at revision ${DB_ROWS}, and this image does not have ${UNKNOWN_ROWS}: the database is newer than this image (a rollback, or an older build started on it), or it belongs to another branch."
        echo "[PRESTART] Nothing is stamped and no migration runs. The application starts on the schema as it is; a route that needs what differs will fail."
        echo "[PRESTART] A deploy that ends in this state is not finished, even when its run is green."
        echo "[PRESTART] The way out is forward: deploy a build that contains revision ${UNKNOWN_ROWS}. Never re-run an older deploy, never stamp by hand. docs/ci.md, \"A rollback after a migration\"."
        exec "$@"
        ;;
    stamp-lost)
        SAYS="$DB_ROWS"
        if [ "$SAYS" = "-" ]; then SAYS="nothing"; fi

        # This image's own head, for the repair below. alembic prints a failure
        # on stdout too, so its exit code counts and not only what it printed;
        # and no failure here may stop the application from starting.
        HEAD=""
        HEADS_FAILED=""
        HEADS=$(alembic heads) || HEADS_FAILED="yes"
        NEWLINE='
'
        if [ -z "$HEADS_FAILED" ]; then
            case "$HEADS" in
                *"$NEWLINE"*) ;;
                *) HEAD="${HEADS%% *}" ;;
            esac
        fi

        echo "[PRESTART] The schema is far past the first revision, but alembic_version says ${SAYS}: the stamp was lost. Replaying every migration would fail, so none runs and the application starts on the schema as it is."
        echo "[PRESTART] A deploy that ends in this state is not finished, even when its run is green: this start applied no migration."
        if [ -n "$HEAD" ]; then
            echo "[PRESTART] Repair ONLY when ${HEAD}, the head of this image, is the last revision this database reached: every migration of this image has run on it, and no newer build has run one since (no rolled-back deploy that carried a migration)."
            echo "[PRESTART]   docker exec prometheya_backend alembic stamp --purge ${HEAD}"
            echo "[PRESTART]   docker restart prometheya_backend"
        else
            HEADS_LINE=$(printf '%s' "$HEADS" | tr '\n' ' ')
            echo "[PRESTART] This image names no single head (alembic heads printed: ${HEADS_LINE:-nothing}), so no repair command is printed."
        fi
        echo "[PRESTART] In every other case, and whenever you are not sure, stamp nothing and read docs/database.md, \"When the stamp is lost\"."
        exec "$@"
        ;;
    unstamped)
        echo "[PRESTART] Existing database was created without Alembic -- stamping baseline ${BASELINE_REV}"
        alembic stamp "$BASELINE_REV"
        ;;
    *)
        # `empty`, `known`, and an answer this script does not know.
        ;;
esac

echo "[PRESTART] Applying migrations..."
if ! alembic upgrade head; then
    echo "[PRESTART] FAILED: alembic upgrade head did not finish (its error is above). The upgrade is one transaction, so the upgrade itself changed nothing: none of its migrations is applied. If a deploy is running, it rolls back to the previous image by itself."
    echo "[PRESTART] Do not stamp to get past it. Only when the error says that a column or a table already exists may the stamp be below the schema: docs/database.md, \"When the stamp is lost\"."
    exit 1
fi

echo "[PRESTART] Done. Starting the application."
exec "$@"
