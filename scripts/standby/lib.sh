#!/bin/bash
# lib.sh -- what pull.sh, rehearse.sh and failover.sh share («И-2b»).
#
# Sourced, never run. The caller sets SCRIPT (pull | rehearse | failover) and
# FAIL_WHAT (the Ukrainian words for what did not happen), then sources this.
#
# How a failure is reported. Every script runs under `set -Eeuo pipefail` with
# an ERR trap, and its work is cut into steps (`begin` ... `done_step`). From the
# first step on, the script's stderr goes into run/step-<script>.err, emptied at
# each step, so when a command fails the trap knows the step it was in and the
# last thing the failing command said -- and that pair is the Telegram line,
# the log line and the healthchecks body. Two bash rules the scripts keep so
# the trap sees every failure: a command whose status matters is never the
# condition of an `if`, `&&` or `||` (set -e and ERR are off there), and a
# command substitution is never inside `local` (local's own status hides it).
#
# Nothing here reaches the primary except `primary`, which runs serve.sh's
# verbs over the one restricted key -- or serve.sh itself when PRIMARY_SSH is
# empty, which is how the whole chain is rehearsed on the dev machine.

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# Git Bash on the dev machine: docker is a Windows binary. Automatic path
# conversion would turn "/v" into "C:/Program Files/Git/v", so it is switched
# off and every host path handed to docker goes through `hp` instead.
case "$(uname -s)" in
    MINGW*|MSYS*) export MSYS_NO_PATHCONV=1; ON_WINDOWS=1 ;;
    *) ON_WINDOWS=0 ;;
esac
hp() {
    if [ "$ON_WINDOWS" = 1 ]; then cygpath -m "$1"; else printf '%s\n' "$1"; fi
}

# Byte order for every sort and every comparison of stamps.
export LC_ALL=C
# cron's PATH is /usr/bin:/bin; `ip` and `netplan` live in sbin, and the
# rehearsal's guard against running on the primary's address needs `ip`.
export PATH="$PATH:/usr/local/sbin:/usr/sbin:/sbin"

STANDBY_CONF="${STANDBY_CONF:-$HERE/standby.conf}"
if [ ! -f "$STANDBY_CONF" ]; then
    printf '[РЕЗЕРВ] Немає %s. Скопіюйте standby.conf.example у standby.conf і заповніть (install.md).\n' \
        "$STANDBY_CONF" >&2
    exit 2
fi

# Defaults, then the box's own file over them.
STANDBY_HOME="$HERE"
PRIMARY_SSH=""
PRIMARY_KEY="$HOME/.ssh/id_ed25519_standby"
PRIMARY_ADDRESS="192.168.0.109"
PRIMARY_PREFIX="24"
GATEWAY="192.168.0.1"
PRIMARY_IFACE=""
# Three days covers a weekend nobody looked; thirty matches the Drive copies'
# BACKUP_KEEP_DAYS. A copy is ≈ the size of the nightly dump.
KEEP_HOURLY_DAYS=3
KEEP_NIGHTLY_DAYS=30
# A scan or a mark between the dump and the count query: 1 % of the rows.
COUNT_TOLERANCE=0.01
MIN_FREE_MB=2048
HEALTH_WAIT_SECONDS=300
STANDBY_PING_URL=""
STANDBY_CHAT_IDS=""
# shellcheck source=/dev/null
. "$STANDBY_CONF"

PULLS="$STANDBY_HOME/pulls"
STATE="$STANDBY_HOME/state"
LOGS="$STANDBY_HOME/log"
RUN="$STANDBY_HOME/run"
STACKS="$STANDBY_HOME/stack"
BUNDLE="$STATE/bundle.tar"
LOCK="$RUN/lock"
PROMOTED="$RUN/PROMOTED"

mkdir -p "$PULLS" "$STATE" "$LOGS" "$RUN" "$STACKS"
# The copies, the bundle (.env, the Drive token, the TLS key) and the stack
# that unpacks it are the plant's secrets: nobody else on the box reads them.
chmod 700 "$PULLS" "$STATE" "$STACKS" 2>/dev/null || true

LOG_FILE="$LOGS/$SCRIPT-$(date +%Y-%m-%d).log"
RUN_LOG="$RUN/$SCRIPT.run.log"
STEP_ERR="$RUN/step-$SCRIPT.err"
: > "$RUN_LOG"

# The same statement serve.sh answers `counts` with (a test keeps the two equal).
COUNTS_SQL="SELECT table_name || '|' || (xpath('/row/c/text()', query_to_xml(format('SELECT count(*) AS c FROM public.%I', table_name), false, true, '')))[1]::text FROM information_schema.tables WHERE table_schema = 'public' AND table_type = 'BASE TABLE' ORDER BY table_name"

STEP="початок"
STEP_STARTED=$SECONDS
STDERR_CAPTURED=0
LOCK_HELD=0
CLEANUP_HOOK=""
PING_ON_FAIL=0

LOG_STDOUT=1
# The terminal, kept on fd 3. Under `set -E` the ERR trap fires inside the
# failing function, and that function's stdout may be a data file
# (`primary bundle > bundle.tar.part`): a log line written to plain stdout
# would land in the file instead of in front of the person who ran the script.
exec 3>&1
log() {
    local line
    line="[$(date '+%Y-%m-%d %H:%M:%S')] $*"
    if [ "$LOG_STDOUT" = 1 ]; then printf '%s\n' "$line" >&3; fi
    printf '%s\n' "$line" >> "$LOG_FILE"
    printf '%s\n' "$line" >> "$RUN_LOG"
}

refuse() {
    log "ВІДМОВА: $1"
    exit 2
}

refuse_if_promoted() {
    if [ -e "$PROMOTED" ]; then
        log "Цей сервер — основний з $(cat "$PROMOTED" 2>/dev/null || echo '?'); $SCRIPT.sh тут більше не працює."
        exit 0
    fi
}

# The last lines a failing command wrote, copied into the log.
flush_err() {
    if [ -s "$STEP_ERR" ]; then
        grep -v '^[[:space:]]*$' "$STEP_ERR" | tail -n 20 | sed 's/^/    ! /' >> "$LOG_FILE" || true
        grep -v '^[[:space:]]*$' "$STEP_ERR" | tail -n 20 | sed 's/^/    ! /' >> "$RUN_LOG" || true
    fi
}

begin() {
    if [ "$STDERR_CAPTURED" = 0 ]; then
        exec 2>>"$STEP_ERR"
        STDERR_CAPTURED=1
    fi
    STEP="$1"
    STEP_STARTED=$SECONDS
    : > "$STEP_ERR"
    log "→ $STEP"
}

done_step() {
    flush_err
    log "  готово за $((SECONDS - STEP_STARTED)) с"
}

fail() {
    set +e
    trap - ERR
    local reason="$1"
    flush_err
    log "ПОМИЛКА на кроці «$STEP»: $reason"
    if [ -n "$CLEANUP_HOOK" ]; then "$CLEANUP_HOOK"; fi
    tell "❌ Резервний сервер: $FAIL_WHAT (крок «$STEP»): $reason"
    if [ "$PING_ON_FAIL" = 1 ]; then ping_fail; fi
    exit 1
}

on_error() {
    local code=$?
    # A subshell (a command substitution, a pipeline member) only passes the
    # status up; the parent's own trap reports it once.
    if [ "$BASHPID" != "$$" ]; then exit "$code"; fi
    local reason
    # cut counts bytes, and a Ukrainian letter is two: the cap is generous, and
    # iconv -c drops a letter the cut split in half, which Telegram would refuse.
    reason="$(grep -v '^[[:space:]]*$' "$STEP_ERR" 2>/dev/null | tail -n 1 | cut -b1-1000 \
        | iconv -c -f UTF-8 -t UTF-8 2>/dev/null || true)"
    if [ -z "$reason" ]; then reason="команда завершилася з кодом $code"; fi
    fail "$reason"
}

on_exit() {
    if [ "$LOCK_HELD" = 1 ]; then rm -rf "$LOCK"; fi
}

trap on_error ERR
trap on_exit EXIT

# One lock for every script that touches the copies, the bundle or the stack.
# A holder that died is noticed by its pid; /proc rather than `kill -0`, which
# answers «no» for a live process of another user (failover runs as root).
take_lock() {
    local wait="$1" waited=0 holder
    while ! mkdir "$LOCK" 2>/dev/null; do
        holder="$(cat "$LOCK/pid" 2>/dev/null || true)"
        if [ -n "$holder" ] && [ ! -d "/proc/$holder" ]; then
            log "Знято замок процесу $holder, якого вже немає."
            rm -rf "$LOCK"
            continue
        fi
        if [ "$waited" -ge "$wait" ]; then return 1; fi
        sleep 10
        waited=$((waited + 10))
    done
    echo $$ > "$LOCK/pid"
    LOCK_HELD=1
}

# One of serve.sh's five verbs, its answer on stdout.
primary() {
    if [ -z "$PRIMARY_SSH" ]; then
        env -u SSH_ORIGINAL_COMMAND bash "$HERE/serve.sh" "$1"
    else
        ssh -i "$PRIMARY_KEY" -o BatchMode=yes -o ConnectTimeout=10 \
            -o ServerAliveInterval=15 -o ServerAliveCountMax=4 \
            "$PRIMARY_SSH" "$1"
    fi
}

# NAME's value in a .env read on stdin: the last assignment, quotes and a
# Windows line end stripped. Never printed by any caller.
env_value() {
    awk -v name="$1" '
        { sub(/\r$/, "") }
        index($0, name "=") == 1 { value = substr($0, length(name) + 2) }
        END {
            if (value ~ /^".*"$/ || value ~ /^'\''.*'\''$/) value = substr(value, 2, length(value) - 2)
            print value
        }'
}

# The same from the pulled bundle's Backend/.env, without unpacking it.
bundle_env() {
    tar -xOf "$BUNDLE" ./Backend/.env | env_value "$1"
}

bundle_project() {
    local project
    project="$(tar -xOf "$BUNDLE" ./STANDBY_PROJECT | tr -d '\r\n')"
    case "$project" in
        ''|*[!a-z0-9_-]*) echo "назва проєкту в пакеті «$project» не схожа на назву compose" >&2; return 1 ;;
    esac
    printf '%s\n' "$project"
}

# Seal and unseal with the backend's own core/backup_crypto, inside the backend
# image the standby already holds -- the format of the Drive copies, the key of
# the plant's .env, nothing installed on the box. The key reaches the container
# through the environment, never through argv.
SEAL_PY='
import os, sys
from core.backup_crypto import decrypt_stream, encrypt_stream
action = encrypt_stream if sys.argv[1] == "encrypt" else decrypt_stream
action(sys.stdin.buffer, sys.stdout.buffer, os.environ["BACKUP_ENCRYPTION_KEY"])
sys.stdout.buffer.flush()
'

seal_with() {
    local action="$1"
    if [ -z "${SEAL_KEY:-}" ]; then
        echo "немає BACKUP_ENCRYPTION_KEY у .env основного — копію нічим зашифрувати" >&2
        return 1
    fi
    BACKUP_ENCRYPTION_KEY="$SEAL_KEY" docker run --rm -i --network none --read-only \
        -e BACKUP_ENCRYPTION_KEY --entrypoint python "$BACKEND_IMAGE" -c "$SEAL_PY" "$action"
}
seal() { seal_with encrypt; }
unseal() { seal_with decrypt; }

# Reads the project, the key and the backend image out of the bundle into
# PROJECT, SEAL_KEY and BACKEND_IMAGE. Never logs the key.
load_bundle_facts() {
    PROJECT="$(bundle_project)"
    STACK="$STACKS/$PROJECT"
    BACKEND_IMAGE="$PROJECT-backend"
    SEAL_KEY="$(bundle_env BACKUP_ENCRYPTION_KEY)"
}

# A complete copy is a .sql.enc with its .counts beside it.
newest_copy() {
    local file newest=""
    for file in "$PULLS"/*.sql.enc; do
        if [ -f "$file" ] && [ -f "${file%.sql.enc}.counts" ]; then newest="$file"; fi
    done
    printf '%s\n' "$newest"
}

copy_named() {
    local file
    for file in "$PULLS/$1".sql.enc "$PULLS/$1"-nightly.sql.enc; do
        if [ -f "$file" ] && [ -f "${file%.sql.enc}.counts" ]; then printf '%s\n' "$file"; return 0; fi
    done
    return 1
}

# "2026-10-04_0430-nightly" → "04.10 04:30"
stamp_words() {
    local stamp
    stamp="$(basename "$1")"
    stamp="${stamp%%.*}"
    printf '%s.%s %s:%s\n' "${stamp:8:2}" "${stamp:5:2}" "${stamp:11:2}" "${stamp:13:2}"
}

compose() {
    docker compose -p "$PROJECT" --project-directory "$(hp "$STACK")" "$@"
}
compose_base() { compose -f "$(hp "$STACK/docker-compose.yml")" "$@"; }
compose_standby() {
    compose -f "$(hp "$STACK/docker-compose.yml")" -f "$(hp "$STACK/docker-compose.standby.yml")" "$@"
}

# Refuses when containers of this project run from any other directory: the
# dev stack on the dev machine, or -- the case this exists for -- the plant's
# own stack on a box that is the primary. Containers of this standby's own
# stack (a rehearsal that did not get to its `down`) are fine.
assert_stack_is_ours() {
    local ours dir
    ours="$(hp "$STACK" | tr 'A-Z\\' 'a-z/')"
    while read -r dir; do
        if [ -z "$dir" ]; then continue; fi
        if [ "$(printf '%s' "$dir" | tr 'A-Z\\' 'a-z/')" != "$ours" ]; then
            echo "контейнери «$PROJECT» запущено з $dir, а не з $STACK — це не стек резервного сервера, його не чіпаю" >&2
            return 1
        fi
    done < <(docker ps --filter "label=com.docker.compose.project=$PROJECT" \
        --format '{{.Label "com.docker.compose.project.working_dir"}}' | sort -u)
}

unpack_bundle() {
    mkdir -p "$STACK"
    chmod 700 "$STACK"
    tar -x -C "$STACK" -f "$BUNDLE"
    if [ ! -f "$STACK/docker-compose.yml" ] || [ ! -f "$STACK/Backend/.env" ]; then
        echo "у пакеті немає docker-compose.yml або Backend/.env" >&2
        return 1
    fi
    # Made here, by the box's own user (uid 1000, the backend's uid), before
    # compose would make it as root and leave the backend unable to write its
    # log -- the trap deploy.yml's «M2-20i» step repairs on the plant.
    mkdir -p "$STACK/Backend/logs"
}

# The certificate goes back into this box's own volume, with the db image's
# busybox tar. The volume is created with compose's labels so compose later
# owns it as if it had made it.
restore_certificate() {
    if [ ! -f "$STACK/certbot-etc.tar" ]; then
        log "  сертифіката в пакеті немає — пропущено"
        return 0
    fi
    local volume="${PROJECT}_certbot-etc" db_image
    db_image="$(compose_base config --images db)"
    if ! docker volume inspect "$volume" >/dev/null 2>&1; then
        docker volume create --label "com.docker.compose.project=$PROJECT" \
            --label "com.docker.compose.volume=certbot-etc" "$volume" >/dev/null
    fi
    docker run --rm -i --network none -v "$volume:/v" --entrypoint tar "$db_image" \
        -x -C /v -f - < "$STACK/certbot-etc.tar"
    rm -f "$STACK/certbot-etc.tar"
}

# Every image the named services run, present on this box; a digest-pinned
# one (certbot) is fetched by compose itself when it is needed.
check_images() {
    local images image missing=""
    # Captured first: a failing substitution inside a `for` list is ignored.
    images="$(compose_base config --images "$@")"
    for image in $images; do
        case "$image" in *@sha256:*) continue ;; esac
        if ! docker image inspect "$image" >/dev/null 2>&1; then missing="$missing $image"; fi
    done
    if [ -n "$missing" ]; then
        echo "на цьому сервері немає образів:$missing — дочекайтеся pull після виходу на основному" >&2
        return 1
    fi
}

db_super() { env_value POSTGRES_USER < "$STACK/Backend/.env"; }
db_name() { env_value POSTGRES_DB < "$STACK/Backend/.env"; }

start_db() {
    compose_base up -d --no-build --wait --wait-timeout 180 db
}

psql_db() {
    docker exec -i -e "PGOPTIONS=-c client_min_messages=warning" prometheya_postgres \
        psql -U "$DB_SUPER" -d "$DB_NAME" -X -q -v ON_ERROR_STOP=1 -v VERBOSITY=terse "$@"
}

restore_copy() {
    local copy="$1"
    DB_SUPER="$(db_super)"
    DB_NAME="$(db_name)"
    docker exec prometheya_postgres dropdb -U "$DB_SUPER" --if-exists --force "$DB_NAME"
    docker exec prometheya_postgres createdb -U "$DB_SUPER" "$DB_NAME"
    unseal < "$copy" | psql_db > /dev/null
}

# The dump carries no roles (--no-owner --no-privileges). When the plant's .env
# names the «И-8» roles, db_roles.sql makes them here as it did there; then
# every role a URL names gets the URL's password -- the superuser's too, whose
# password this volume may have from an older .env. The passwords travel on
# stdin into python and from python into psql, never on a command line.
ROLES_PY='
import sys
from urllib.parse import unquote, urlsplit
Q, DQ = chr(39), chr(34)
env = {}
for raw in sys.stdin.read().splitlines():
    line = raw.strip()
    if "=" in line and not line.startswith("#"):
        key, value = line.split("=", 1)
        env[key.strip()] = value.strip().strip(DQ).strip(Q)
roles = {}
for key in ("DATABASE_URL", "MIGRATION_DATABASE_URL", "BACKUP_DATABASE_URL"):
    parts = urlsplit(env.get(key, ""))
    if parts.username and parts.password is not None:
        roles[unquote(parts.username)] = unquote(parts.password)
for user, password in roles.items():
    print("ALTER ROLE " + DQ + user.replace(DQ, DQ + DQ) + DQ
          + " WITH LOGIN PASSWORD " + Q + password.replace(Q, Q + Q) + Q + ";")
'

apply_roles() {
    if grep -Eq '^(DATABASE_URL|MIGRATION_DATABASE_URL|BACKUP_DATABASE_URL)=[^:]+://prometheya_(app|migrate|backup)[:@]' \
        "$STACK/Backend/.env"; then
        psql_db < "$STACK/scripts/db_roles.sql" > /dev/null
        log "  ролі «И-8» створено (scripts/db_roles.sql)"
    fi
    docker run --rm -i --network none --entrypoint python "$BACKEND_IMAGE" -c "$ROLES_PY" \
        < "$STACK/Backend/.env" | psql_db > /dev/null
}

# The restored tables against the primary's count at the dump: the same table
# list, and the row total within COUNT_TOLERANCE. Sets COUNT_TABLES,
# COUNT_ROWS and COUNT_DIFF for the report.
check_counts() {
    local copy="$1" theirs ours verdict
    theirs="${copy%.sql.enc}.counts"
    ours="$RUN/counts.restored"
    psql_db -tA -c "$COUNTS_SQL" | tr -d '\r' > "$ours"
    verdict="$(awk -F'|' -v tol="$COUNT_TOLERANCE" '
        FNR == NR { if ($1 != "") { primary[$1] = $2; ptotal += $2 }; next }
        { if ($1 != "") { restored[$1] = $2; rtotal += $2 } }
        END {
            for (t in primary) if (!(t in restored)) missing = missing " " t
            for (t in restored) if (!(t in primary)) extra = extra " " t
            n = 0; for (t in restored) n++
            diff = rtotal - ptotal; if (diff < 0) diff = -diff
            if (missing != "") { print "FAIL не відновлено таблиць:" missing; exit }
            if (extra != "") { print "FAIL зайві таблиці:" extra; exit }
            if (diff > tol * ptotal) {
                printf "FAIL рядків %d, на основному %d — різниця %d понад %.0f%%\n", rtotal, ptotal, diff, tol * 100
                exit
            }
            printf "OK %d %d %d\n", n, rtotal, diff
        }' "$theirs" "$ours")"
    case "$verdict" in
        OK*)
            read -r _ COUNT_TABLES COUNT_ROWS COUNT_DIFF <<< "$verdict"
            ;;
        *)
            echo "${verdict#FAIL }" >&2
            return 1
            ;;
    esac
}

health_body() {
    curl -fsS --max-time 5 http://127.0.0.1:8000/health
}

# Telegram, with the token from the pulled .env. curl reads its settings from
# stdin, so the token never stands on a command line. No chat ids -- nothing
# sent, one log line.
tell() {
    local text="$1" token chat escaped
    if [ -z "$STANDBY_CHAT_IDS" ]; then
        log "  Telegram: STANDBY_CHAT_IDS порожній — не надіслано"
        return 0
    fi
    token="$(bundle_env AUTH_BOT_TOKEN 2>/dev/null || true)"
    if [ -z "$token" ]; then
        log "  Telegram: у пакеті немає AUTH_BOT_TOKEN — не надіслано"
        return 0
    fi
    escaped="$(printf '%s' "$text" | sed -e 's/\\/\\\\/g' -e 's/"/\\"/g')"
    for chat in $STANDBY_CHAT_IDS; do
        printf 'url = "https://api.telegram.org/bot%s/sendMessage"\ndata-urlencode = "chat_id=%s"\ndata-urlencode = "text=%s"\n' \
            "$token" "$chat" "$escaped" \
            | curl -sS --max-time 15 -o /dev/null --config - \
            || log "  Telegram: не вдалося надіслати в чат $chat"
    done
}

# healthchecks.io «standby-rehearsal»: the run's log as the body.
ping_send() {
    local suffix="$1"
    if [ -z "$STANDBY_PING_URL" ]; then return 0; fi
    tail -c 90000 "$RUN_LOG" | curl -fsS --max-time 15 --retry 3 -o /dev/null \
        --data-binary @- "$STANDBY_PING_URL$suffix" \
        || log "  healthchecks: не вдалося надіслати"
}
ping_ok() { ping_send ""; }
ping_fail() { ping_send "/fail"; }

prune_copies() {
    local now cut_hourly cut_nightly newest file stamp removed=0
    now="${STANDBY_NOW:-now}"
    cut_hourly="$(date -d "$now $KEEP_HOURLY_DAYS days ago" +%Y-%m-%d_%H%M)"
    cut_nightly="$(date -d "$now $KEEP_NIGHTLY_DAYS days ago" +%Y-%m-%d_%H%M)"
    newest="$(newest_copy)"
    for file in "$PULLS"/*.sql.enc; do
        if [ ! -f "$file" ] || [ "$file" = "$newest" ]; then continue; fi
        stamp="$(basename "$file" .sql.enc)"
        case "$stamp" in
            *-nightly) if [[ "${stamp%-nightly}" < "$cut_nightly" ]]; then rm -f "$file"; removed=$((removed + 1)); fi ;;
            *)         if [[ "$stamp" < "$cut_hourly" ]]; then rm -f "$file"; removed=$((removed + 1)); fi ;;
        esac
    done
    for file in "$PULLS"/*.counts; do
        if [ -f "$file" ] && [ ! -f "${file%.counts}.sql.enc" ]; then rm -f "$file"; fi
    done
    rm -f "$PULLS"/*.part
    find "$LOGS" -name '*.log' -mtime +60 -delete 2>/dev/null || true
    log "  видалено старих копій: $removed"
}
