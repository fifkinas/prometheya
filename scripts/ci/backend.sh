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
step "DejaVu Sans and the Postgres 15 client (apt)"
apt-get update -qq
DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends \
    fonts-dejavu-core postgresql-client-15 > /dev/null
# The versioned directory, not /usr/bin: there pg_dump is Debian's pg_wrapper,
# which picks the highest installed version.
export PATH="/usr/lib/postgresql/15/bin:$PATH"
pg_dump --version
ls /usr/share/fonts/truetype/dejavu/DejaVuSans.ttf

step "Install dependencies"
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

# An empty database satisfies every constraint ever written; this one damages
# a previous-revision database and migrates that (invariant 10).
step "Migrations survive a damaged database"
python scripts/check_migration_repairs.py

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
# The pillow 12.3.0 advisories, fifteen by 21.10.2026 23:46 and still arriving
# (eight at 20:40: CVE-2026-112395, -112397, -112400, -112404, -112895,
# -112896, -112897, -112899 — three TIFF decoder out-of-bounds reads,
# uninitialised memory on short JPEG strips in a TIFF, a GIF seek after
# DecompressionBombError, PDF page-tree recursion, the TIFF encoder's ColorMap,
# `_imagingmorph`, EPS through Ghostscript; seven more by 23:46:
# CVE-2026-112390, -112392, -112402, -112405, -112891, -112893, -112900 — a MIC
# n_frames loop, rank filters on a zero-size image, `Image.transform` on calloc
# failure, `Image.merge` band 0, GIF comments on save, FreeType with a stroker,
# argument injection in the Ghostscript call). The only fix is pillow 13.0.0,
# and rembg 2.0.81–2.0.85 (`services/photo_service.py`, the background removal)
# pins pillow < 13, so the resolver refuses it. None of these paths is reachable
# from a request: every `Image.open` on client bytes passes `formats=` with
# JPEG, PNG and WebP only (`core/image_formats.py`), the backend calls none of
# transform / merge / ImageFilter / stroke_width, and Ghostscript is not in the
# image. A new pillow id is READ before it is added here — one in the JPEG,
# PNG or WebP decoder changes the answer. Drop them all the day rembg allows
# pillow 13 — the roadmap row «M2-26».
pip install -q --root-user-action=ignore pip-audit
AUDIT_IGNORES=(
    --ignore-vuln PYSEC-2026-2132
    --ignore-vuln CVE-2026-112395
    --ignore-vuln CVE-2026-112397
    --ignore-vuln CVE-2026-112400
    --ignore-vuln CVE-2026-112404
    --ignore-vuln CVE-2026-112895
    --ignore-vuln CVE-2026-112896
    --ignore-vuln CVE-2026-112897
    --ignore-vuln CVE-2026-112899
    --ignore-vuln CVE-2026-112390
    --ignore-vuln CVE-2026-112392
    --ignore-vuln CVE-2026-112402
    --ignore-vuln CVE-2026-112405
    --ignore-vuln CVE-2026-112891
    --ignore-vuln CVE-2026-112893
    --ignore-vuln CVE-2026-112900
)
if [ "${CI_STRICT:-1}" = "1" ]; then
    step "pip-audit (blocking)"
    pip-audit -r Backend/requirements.txt "${AUDIT_IGNORES[@]}"
else
    step "pip-audit (advisory)"
    pip-audit -r Backend/requirements.txt "${AUDIT_IGNORES[@]}" || echo "pip-audit reported findings (advisory on main)"
fi

step "backend gate passed"
