#!/usr/bin/env bash
# The load test's stack on the plant server: up, status, down.
#
#   scripts/loadtest/setup.sh up       # staging copy + quarantined backend + LAN port + cookie
#   scripts/loadtest/setup.sh status   # what is running, and whether the port answers
#   scripts/loadtest/setup.sh down     # everything below removed, volumes and secrets included
#
# Run it on the plant server from a checkout that is NOT the runner's
# workspace (that directory is production): `git archive` of main unpacked
# into ~/loadtest/repo is what it was written against. docs/network-100.md,
# «Load test of the server and its uplink», is the procedure.
#
# What `up` does, in order:
#   1. mints the run's two secrets under $LT_RUN_DIR (mode 600): the JWT key
#      of the staging backend and the staging kiosk password. Neither is ever
#      printed; both die with `down`.
#   2. dumps the live database with the command docs/staging.md gives for
#      `--from-dump` (the credentials are the db container's own environment,
#      read inside it), and restores it with scripts/staging_migrate.py
#      --keep --secret-dir $LT_RUN_DIR: the staging password is minted by the
#      rehearsal into $LT_RUN_DIR/staging_pg_password (mode 600) and the stack
#      stays up for the test. The
#      migrate image is the plant's backend image under the staging name, so
#      nothing is built on the plant server. The dump file is deleted at once.
#   3. starts docker-compose.loadtest.yml (redis, backend in QUARANTINE, the
#      plant's nginx on LT_BIND:LT_PORT) and wires the staging Postgres into
#      its internal network.
#   4. on the STAGING copy only: every printer row to `usb` + MOCK, the
#      assembly pick mode to «both», the load-test tables (lt_a001… lt_t020),
#      a person bound to each while the copy has people, and the staging kiosk
#      password.
#   5. mints the kiosk cookie through the staging unlock route into
#      $LT_RUN_DIR/kiosk_cookie, ready to be copied to the load PC.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$HERE/../.." && pwd)"
RUN_DIR="${LT_RUN_DIR:-$HOME/loadtest/run}"
export LT_BIND="${LT_BIND:-192.168.0.109}"
export LT_PORT="${LT_PORT:-8180}"
BACKEND_IMAGE="${LT_BACKEND_IMAGE:-prometheya-backend:latest}"
LT_COMPOSE=(docker compose -f "$HERE/docker-compose.loadtest.yml")
STAGING_COMPOSE=(docker compose -f "$REPO/docker-compose.staging.yml")
STAGING_PG=prometheya_staging_postgres
PROD_PG=prometheya_postgres
INTERNAL_NET=prometheya-loadtest_lt-internal
# The table counts per kind. 60 + 60 + 60 + 20 = the 200 places of the brief.
N_ASSEMBLY="${LT_ASSEMBLY:-60}"
N_WELDING="${LT_WELDING:-60}"
N_SOLDERING="${LT_SOLDERING:-60}"
N_TESTING="${LT_TESTING:-20}"

say() { printf '== %s\n' "$*"; }
die() { printf 'FAILED: %s\n' "$*" >&2; exit 1; }

staging_sql() {
    docker exec -i "$STAGING_PG" psql -U staging -d prometheya_staging -v ON_ERROR_STOP=1 -qtA "$@"
}

mint_secret() {
    # $1 file, $2 bytes. Written once per run; never echoed.
    [ -s "$1" ] && return 0
    (umask 077 && python3 -c "import secrets,sys; sys.stdout.write(secrets.token_urlsafe(int(sys.argv[1])))" "$2" > "$1")
}

load_secrets() {
    LT_JWT_SECRET="$(cat "$RUN_DIR/jwt_secret")"
    export LT_JWT_SECRET
}

cmd_up() {
    [ "$REPO" != "$HOME/actions-runner/_work/prometheya/prometheya" ] \
        || die "this is the runner's workspace (production); unpack a copy elsewhere"
    docker ps --format '{{.Names}}' | grep -qx "$PROD_PG" || die "$PROD_PG is not running"
    (umask 077 && mkdir -p "$RUN_DIR")

    say "1. The run's secrets ($RUN_DIR, mode 600, never printed)"
    mint_secret "$RUN_DIR/jwt_secret" 48
    mint_secret "$RUN_DIR/kiosk_password" 18
    load_secrets

    say "2. A fresh copy of the live data into the staging Postgres"
    local dump="$RUN_DIR/prod.sql"
    trap 'rm -f "$RUN_DIR/prod.sql"' EXIT
    # docs/staging.md, «From a machine that is not the plant's»: the same
    # flags as PG_DUMP_FLAGS, the credentials read inside the container.
    (umask 077 && docker exec "$PROD_PG" sh -c \
        'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists --no-owner --no-privileges' \
        > "$dump")
    [ -s "$dump" ] || die "pg_dump wrote nothing"
    printf '   dump: %s bytes\n' "$(stat -c %s "$dump")"
    # The migrate service's image name under compose v2; tagging the plant's
    # image there makes --no-build use it instead of building on this box.
    docker tag "$BACKEND_IMAGE" prometheya-staging-migrate:latest
    (cd "$REPO" && python3 scripts/staging_migrate.py --from-dump "$dump" --no-build         --keep --secret-dir "$RUN_DIR")
    # «M2-21b» (F22): the staging password is the rehearsal's own, minted per
    # run; the quarantined backend's DATABASE_URL reads it by name, never printed.
    LT_STAGING_PASSWORD="$(cat "$RUN_DIR/staging_pg_password")"
    export LT_STAGING_PASSWORD
    rm -f "$dump"
    trap - EXIT

    say "3. The quarantined backend and the plant's nginx on $LT_BIND:$LT_PORT"
    "${LT_COMPOSE[@]}" up -d lt-redis
    if ! docker inspect -f '{{json .NetworkSettings.Networks}}' "$STAGING_PG" | grep -q "$INTERNAL_NET"; then
        docker network connect --alias staging-db "$INTERNAL_NET" "$STAGING_PG"
    fi

    say "4. The staging copy made fit for the test (staging database only)"
    seed_staging
    # The kiosk password, hashed by the plant's own helper inside a one-shot
    # container; the value travels by environment name, never on a command line.
    LT_KIOSK_PASSWORD="$(cat "$RUN_DIR/kiosk_password")" "${LT_COMPOSE[@]}" run --rm --no-deps \
        -e LT_KIOSK_PASSWORD --entrypoint python lt-backend -c '
import os, secrets
import psycopg
from core.passwords import hash_secret
url = os.environ["DATABASE_URL"].replace("postgresql+psycopg://", "postgresql://")
with psycopg.connect(url) as conn:
    conn.execute(
        "INSERT INTO kiosk_settings (id, password_hash, version_tag) VALUES (1, %s, %s) "
        "ON CONFLICT (id) DO UPDATE SET password_hash = EXCLUDED.password_hash, "
        "version_tag = EXCLUDED.version_tag",
        (hash_secret(os.environ["LT_KIOSK_PASSWORD"]), secrets.token_hex(8)),
    )
print("   kiosk password set on the staging copy")
'
    "${LT_COMPOSE[@]}" up -d
    local i
    for i in $(seq 1 60); do
        if curl -fsS --max-time 5 -o /dev/null "http://$LT_BIND:$LT_PORT/health"; then break; fi
        sleep 3
    done
    curl -fsS --max-time 5 -o /dev/null "http://$LT_BIND:$LT_PORT/health" \
        || die "the staging backend never answered /health on $LT_BIND:$LT_PORT"

    say "5. The kiosk cookie, through the staging unlock route"
    python3 "$HERE/stations_load.py" unlock --base "http://$LT_BIND:$LT_PORT" \
        --password-file "$RUN_DIR/kiosk_password" --cookie-file "$RUN_DIR/kiosk_cookie"
    cmd_status
}

seed_staging() {
    staging_sql <<SQL
-- Nothing on the staging copy may reach paper: the backend has no /dev and no
-- route out, and every row says MOCK as well.
UPDATE printers SET transport = 'usb', address = NULL, agent_id = NULL, device_fallback = 'MOCK';
-- The harness mints by article, never by order.
UPDATE production_settings SET assembly_pick_mode = 'both';
INSERT INTO workplaces (code, station_kind, label_uk, is_active, display_order)
SELECT 'lt_' || k.letter || lpad(n::text, 3, '0'), k.kind,
       'Навантаження ' || k.letter || lpad(n::text, 3, '0'), true, 9000 + n
FROM (VALUES ('a', 'assembly', $N_ASSEMBLY), ('w', 'welding', $N_WELDING),
             ('s', 'soldering', $N_SOLDERING), ('t', 'testing', $N_TESTING)) AS k(letter, kind, total),
     LATERAL generate_series(1, k.total) AS n
ON CONFLICT (code) DO NOTHING;
-- A person at each table while the copy has people to spare, so a scan takes
-- the credited path («Зараховано: …») rather than the free-table one.
INSERT INTO workplace_bindings (workplace_id, worker_id, bound_at)
SELECT w.id, p.id, now()
FROM (SELECT id, row_number() OVER (ORDER BY code) AS rn FROM workplaces
      WHERE code LIKE 'lt\_%'
        AND id NOT IN (SELECT workplace_id FROM workplace_bindings WHERE released_at IS NULL)) w
JOIN (SELECT id, row_number() OVER (ORDER BY id) AS rn FROM workers
      WHERE is_hidden IS NOT TRUE
        AND id NOT IN (SELECT worker_id FROM workplace_bindings
                       WHERE released_at IS NULL AND worker_id IS NOT NULL)) p ON p.rn = w.rn;
SQL
    printf '   tables: %s, of them held: %s\n' \
        "$(staging_sql -c "SELECT count(*) FROM workplaces WHERE code LIKE 'lt\_%'")" \
        "$(staging_sql -c "SELECT count(*) FROM workplace_bindings b JOIN workplaces w ON w.id = b.workplace_id WHERE w.code LIKE 'lt\_%' AND b.released_at IS NULL")"
}

cmd_status() {
    say "Containers"
    docker ps --format '{{.Names}}\t{{.Status}}\t{{.Ports}}' | grep -E 'prometheya_(lt_|staging_)' || echo "   none"
    say "Port"
    if curl -fsS --max-time 5 -o /dev/null "http://$LT_BIND:$LT_PORT/health"; then
        echo "   http://$LT_BIND:$LT_PORT/health answers"
    else
        echo "   http://$LT_BIND:$LT_PORT/health does not answer"
    fi
    if [ -s "$RUN_DIR/kiosk_cookie" ]; then echo "   cookie: $RUN_DIR/kiosk_cookie"; fi
}

cmd_down() {
    say "Load-test stack down"
    if docker inspect "$STAGING_PG" >/dev/null 2>&1 \
        && docker inspect -f '{{json .NetworkSettings.Networks}}' "$STAGING_PG" | grep -q "$INTERNAL_NET"; then
        docker network disconnect "$INTERNAL_NET" "$STAGING_PG"
    fi
    LT_JWT_SECRET=unused LT_STAGING_PASSWORD=unused "${LT_COMPOSE[@]}" down -v
    say "Staging stack down (its volume holds the plant's payroll data)"
    "${STAGING_COMPOSE[@]}" down -v
    # A tag of the plant's image, not an image of its own: this only untags.
    docker image rm prometheya-staging-migrate:latest >/dev/null 2>&1 || true
    rm -f "$RUN_DIR/jwt_secret" "$RUN_DIR/kiosk_password" "$RUN_DIR/kiosk_cookie" "$RUN_DIR/prod.sql"         "$RUN_DIR/staging_pg_password"
    echo "   the run's secrets removed from $RUN_DIR"
}

case "${1:-}" in
    up) cmd_up ;;
    status) cmd_status ;;
    down) cmd_down ;;
    *) die "usage: $0 up|status|down" ;;
esac
