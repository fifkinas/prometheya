#!/usr/bin/env bash
# The backend gate. Runs inside a throwaway python:3.11 container on the plant's
# self-hosted runner, from a fresh clone of the commit, next to its own
# throwaway postgres:15 and redis:7 on a per-run network (docs/ci.md, «The
# gates on the plant runner»). Run from the repository root; DATABASE_URL and
# REDIS_URL point at those two containers.
#
# The union of what pr.yml's backend job and deploy.yml's backend-tests ran
# before 17.10.2026. CI_STRICT=1 (every ref but main) makes pip-audit blocking;
# on main it is advisory, for the reason given in frontend.sh.
set -euo pipefail

step() { printf '\n==> %s\n' "$*"; }

: "${DATABASE_URL:?DATABASE_URL is not set}"
: "${REDIS_URL:?REDIS_URL is not set}"

step "Python $(python --version 2>&1), TZ=${TZ:-unset} ($(date +%Z))"

# Before anything is installed, because this is what decides whether the
# install is complete (see the script's docstring for the deploy it cost).
step "The dev pins carry the runtime pins"
python scripts/check_requirements_sync.py

# DejaVu Sans: the big labels are DRAWN (services/label_render.py) and `_font()`
# raises instead of falling back. The Postgres client must equal the server's
# major (postgres:15 here and on the plant) for the backup-restore check;
# bookworm's own postgresql-client-15 is exactly that, so no PGDG source.
# openssh-client: `ssh-keygen -Y verify` checks the agent's release signature
# (tests/test_agent_release.py) and the launcher's tests use it («ПГ-6a»).
# ffmpeg: the request-file and instruction tests prove on real bytes what is stored (no metadata, rotation kept); without it they skip («ЗК-4»).
step "DejaVu Sans, the Postgres 15 client, ssh-keygen and ffmpeg (apt)"
apt-get update -qq
DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends \
    fonts-dejavu-core postgresql-client-15 openssh-client ffmpeg > /dev/null
# The versioned directory, not /usr/bin: there pg_dump is Debian's pg_wrapper,
# which picks the highest installed version.
export PATH="/usr/lib/postgresql/15/bin:$PATH"
pg_dump --version
ls /usr/share/fonts/truetype/dejavu/DejaVuSans.ttf

step "Install dependencies"
# rembg 2.0.86 (21.10.2026) declares pillow<14; the override and --no-deps of 22.10.2026 are gone.
pip install -q --root-user-action=ignore -r Backend/requirements-dev.txt

step "Wait for postgres and redis"
python - <<'PY'
import os, time, socket
from urllib.parse import urlparse
for url in (os.environ["DATABASE_URL"].replace("+psycopg", ""), os.environ["REDIS_URL"]):
    u = urlparse(url)
    for _ in range(60):
        try:
            socket.create_connection((u.hostname, u.port), timeout=2).close()
            print(f"  {u.hostname}:{u.port} answers")
            break
        except OSError:
            time.sleep(1)
    else:
        raise SystemExit(f"{u.hostname}:{u.port} never answered")
PY

cd Backend

step "ruff check"
ruff check .

step "ruff format --check"
ruff format --check .

step "mypy"
python -m mypy .

# Migrations apply the schema exactly as on the production server.
step "Apply migrations"
alembic upgrade head

step "pytest"
python -m pytest -q

cd ..

# «Ж-4a»: every material's shelves add up to its total, every transfer has
# two legs — what the suite left behind, and what the migration produced.
step "Stock adds up"
python scripts/check_stock_totals.py

# An empty database satisfies every constraint ever written; this one damages
# a previous-revision database and migrates that (invariant 10).
step "Migrations survive a damaged database"
python scripts/check_migration_repairs.py

# «И-19»: a rollback after a deploy with a migration starts an image older than
# its database. The start script must leave that database alone and still start.
step "The start script survives every database state"
python scripts/check_prestart_states.py

step "The backup restores"
python scripts/check_backup_restore.py

# «И-8»: the three database roles of scripts/db_roles.sql hold.
step "Database roles hold"
python scripts/check_db_roles.py

# PYSEC-2026-2132 (CVE-2026-7246): command injection in click.edit(). Nothing
# here imports click; it arrives under uvicorn's and gTTS's CLIs, neither calls
# edit(), and gTTS 2.5.4 pins click<8.2 while the fix is 8.3.3. Remove the flag
# the day gTTS relaxes that pin (the full note was in pr.yml until 17.10.2026).
#
# rembg 2.0.86 (21.10.2026) declares pillow<14; the override and --no-deps --disable-pip of 22.10.2026 are gone.
pip install -q --root-user-action=ignore pip-audit
#
# CVE-2026-137940 (GHSA-rr9w-vmjp-9cg9, 22.12.2026): Pillow's ImageMath divide
# crashes the process on one crafted pixel. Every Pillow up to 13.0.0, the
# newest, has it, so there is nothing to move to, and nothing here calls
# ImageMath (tests/test_image_math_unused.py holds that). Remove the flag and
# that test the day a fixed Pillow is out.
AUDIT_IGNORES=(
    --ignore-vuln PYSEC-2026-2132
    --ignore-vuln CVE-2026-137940
)
if [ "${CI_STRICT:-1}" = "1" ]; then
    step "pip-audit (blocking)"
    pip-audit -r Backend/requirements.txt "${AUDIT_IGNORES[@]}"
else
    step "pip-audit (advisory)"
    pip-audit -r Backend/requirements.txt "${AUDIT_IGNORES[@]}" || echo "pip-audit reported findings (advisory on main)"
fi

step "backend gate passed"
