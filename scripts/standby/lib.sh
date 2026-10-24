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
#
# What the primary sends is not trusted to be the plant's («И-2d»): a root on
# the primary writes the bundle and the compose file in it. So the bundle is
# listed by check_bundle.py before a byte is unpacked, and every compose file
# is rendered and read by check_compose.py before anything in it starts --
# both run by this box's own python, never by an image the primary built. The
# rehearsal's override is this box's own file beside these scripts.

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
# The private key the vault's copies are sealed to («В-32»): made on this box
# by `python3 vault_seal.py keygen` (install.md, «Ключ копій сховища»), owned
# by this box's user, 0600, never on the primary. Read only by the host's
# python and the vault_seal.py beside these scripts, and never mounted into a
# container: every image on this box is the primary's («И-5a-fix-2»).
VAULT_KEY_FILE="/etc/prometheya-standby/vault_backup.key"
# The sidecar's signing key, pinned from the first copy that arrives (TOFU,
# like SSH's known_hosts): a copy signed by any other key is refused until the
# owner replaces this file by hand (install.md, «Закріплений ключ підпису»).
VAULT_SIGN_PUB="$HERE/vault_sign.pub"
# The nightly report says when the newest copy of the vault this box restored
# is older than this («И-5a-fix-2b»): a signature proves who made a copy, not
# that copies are still being made.
VAULT_STALE_DAYS=2
# The two judges and the vault's opener run on the host's python: the backend
# image is the primary's.
PYTHON="$(command -v python3 || command -v python || true)"
# Every `docker run` here starts an image the primary sent, so each is caged
# the same way: no capability, no privilege gained by exec, and never a mount
# of this box's own files -- the vault key, standby.conf, the pinned signing
# key, anything under these scripts' directory (tests/test_standby_scripts.py
# greps for both). `--network none` and `--read-only` where they already were.
# Spelled out on each line, not kept in a variable standby.conf could change.
# The override the rehearsal starts under: this box's, installed with the
# scripts, never the primary's to write. (The dev rehearsal points it at the
# repository's own file.)
STANDBY_OVERRIDE="$HERE/docker-compose.standby.yml"
# shellcheck source=/dev/null
. "$STANDBY_CONF"

PULLS="$STANDBY_HOME/pulls"
STATE="$STANDBY_HOME/state"
LOGS="$STANDBY_HOME/log"
RUN="$STANDBY_HOME/run"
STACKS="$STANDBY_HOME/stack"
LOCK="$RUN/lock"
PROMOTED="$RUN/PROMOTED"
# The bundle of the copy in hand: pulls/<stamp>.bundle.tar beside the copy's
# .sql.enc and .counts («И-2d»), so an older copy restores with the compose
# file, the .env and the certificate of its own hour. Set by use_copy, and by
# pull.sh to the bundle it is fetching.
BUNDLE=""
# A bundle is kilobytes and one certificate volume; check_bundle.py holds the
# same number (a test keeps the two equal).
BUNDLE_MAX_MB=64
# Set (to the reason) when nothing may go out through the pulled bot token --
# failover.sh --break-in. Not a standby.conf setting.
TELL_OFF=""
# The stamp of the last vault copy this box restored («И-5a-fix-2b»), beside
# the pinned signing key and as plain as it: a copy whose stamp is not newer is
# refused, so a primary that was taken over cannot hand back an older copy it
# once signed. Not a standby.conf setting.
VAULT_LAST_STAMP="$(dirname "$VAULT_SIGN_PUB")/vault_last_stamp"
# 1 under rehearse.sh / failover.sh --older-ok: a copy that is not newer is
# restored on purpose, said in the log, and the stamp is left as it was. Not a
# standby.conf setting.
VAULT_OLDER_OK=0

mkdir -p "$PULLS" "$STATE" "$LOGS" "$RUN" "$STACKS"
# The copies, the bundles (.env, the Drive keys, the TLS key), the stack that
# unpacks them and the run directory the judges unpack into are the plant's
# secrets: nobody else on the box reads them.
chmod 700 "$PULLS" "$STATE" "$STACKS" "$RUN" 2>/dev/null || true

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

# The last line the failing command wrote to the step's stderr. cut counts
# bytes, and a Ukrainian letter is two: the cap is generous, and iconv -c drops
# a letter the cut split in half, which Telegram would refuse.
last_err() {
    grep -v '^[[:space:]]*$' "$STEP_ERR" 2>/dev/null | tail -n 1 | cut -b1-1000 \
        | iconv -c -f UTF-8 -t UTF-8 2>/dev/null || true
}

on_error() {
    local code=$?
    # A subshell (a command substitution, a pipeline member) only passes the
    # status up; the parent's own trap reports it once.
    if [ "$BASHPID" != "$$" ]; then exit "$code"; fi
    local reason
    reason="$(last_err)"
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

# The same from a bundle's Backend/.env, without unpacking it: the copy in
# hand's, or the one named second.
bundle_env() {
    tar -xOf "${2:-$BUNDLE}" ./Backend/.env | env_value "$1"
}

bundle_project() {
    local project
    project="$(tar -xOf "$BUNDLE" ./STANDBY_PROJECT | tr -d '\r\n')"
    # compose's own rule; a leading «-» would also read as a flag to docker.
    case "$project" in
        ''|[!a-z0-9]*|*[!a-z0-9_-]*) echo "назва проєкту в пакеті «$project» не схожа на назву compose" >&2; return 1 ;;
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
        --cap-drop ALL --security-opt no-new-privileges -e BACKUP_ENCRYPTION_KEY --entrypoint python "$BACKEND_IMAGE" -c "$SEAL_PY" "$action"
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

# A complete copy is three files of one stamp: the .sql.enc, its .counts and
# its .bundle.tar.
copy_bundle() { printf '%s\n' "${1%.sql.enc}.bundle.tar"; }

copy_complete() {
    [ -f "$1" ] && [ -f "${1%.sql.enc}.counts" ] && [ -f "${1%.sql.enc}.bundle.tar" ]
}

newest_copy() {
    local file newest=""
    for file in "$PULLS"/*.sql.enc; do
        if copy_complete "$file"; then newest="$file"; fi
    done
    printf '%s\n' "$newest"
}

copy_named() {
    local file
    for file in "$PULLS/$1".sql.enc "$PULLS/$1"-nightly.sql.enc; do
        if copy_complete "$file"; then printf '%s\n' "$file"; return 0; fi
    done
    return 1
}

# COPY chosen: its bundle is the one everything after reads.
use_copy() {
    COPY="$1"
    BUNDLE="$(copy_bundle "$COPY")"
}

# What tell reads the bot token from: the copy in hand's bundle, else the
# newest complete copy's -- never a bundle still being fetched and judged.
token_bundle() {
    local newest
    case "$BUNDLE" in
        *.part) ;;
        ?*) if [ -f "$BUNDLE" ]; then printf '%s\n' "$BUNDLE"; return 0; fi ;;
    esac
    newest="$(newest_copy)"
    if [ -n "$newest" ]; then copy_bundle "$newest"; fi
}

# --- What the primary sent, judged before it runs («И-2d») ---------------------

judge_python() {
    if [ -z "$PYTHON" ]; then
        echo "на резервному немає python3 — встановіть пакет python3 (install.md)" >&2
        return 1
    fi
}

# The bundle into $BUNDLE, never more than the cap and one byte: a stream past
# the cap is cut here (the primary then dies of SIGPIPE) and refused by
# check_bundle.py by its size, so only a failure under the cap is the pipe's.
fetch_bundle() {
    local status=0 size
    primary bundle | head -c $((BUNDLE_MAX_MB * 1048576 + 1)) > "$BUNDLE" || status=$?
    chmod 600 "$BUNDLE"
    size="$(stat -c %s "$BUNDLE")"
    if [ "$status" != 0 ] && [ "$size" -le $((BUNDLE_MAX_MB * 1048576)) ]; then
        return "$status"
    fi
}

# check_bundle.py over $BUNDLE. Every refusal goes to the log; the first is the
# reason the Telegram line names.
judge_bundle() {
    local status=0 verdict="$RUN/bundle.verdict"
    judge_python
    "$PYTHON" "$(hp "$HERE/check_bundle.py")" "$(hp "$BUNDLE")" > "$verdict" || status=$?
    case "$status" in
        0) rm -f "$verdict" ;;
        1)
            cat "$verdict" >&2
            printf '%s; serve.sh такого не пакує. Якщо це після оновлення скриптів — оновіть ~/standby на обох серверах (install.md)\n' \
                "$(head -n 1 "$verdict")" >&2
            return 1
            ;;
        *) return "$status" ;;
    esac
}

# The sound the stack mounts, set here and never taken from the pulled .env,
# whose PULSE_* would otherwise name two bind sources of the primary's choice
# (the shell's value wins over .env in compose's render and in `up` alike). No
# cookie on the standby, ever; the box owner's own pulse socket for the plant
# (base, when one is running), else an empty directory.
choose_sound() {
    local mode="$1" uid
    mkdir -p "$RUN/no-audio"
    PULSE_SOCKET_DIR="$(hp "$RUN/no-audio")"
    PULSE_COOKIE_FILE=/dev/null
    if [ "$mode" = base ]; then
        uid="$(stat -c %u "$STANDBY_HOME")"
        if [ -S "/run/user/$uid/pulse/native" ]; then PULSE_SOCKET_DIR="/run/user/$uid/pulse"; fi
    fi
    export PULSE_SOCKET_DIR PULSE_COOKIE_FILE
}

# The compose files in DIR rendered as `up` would run them and read by
# check_compose.py: MODE base -- the plant's own file (the failover), or
# quarantine -- with this box's override (the rehearsal). The render holds the
# .env's interpolated values, so it lives in $RUN only while it is read.
judge_stack() {
    local dir="$1" mode="$2" status=0 verdict="$RUN/compose.verdict"
    local -a files flags
    judge_python
    choose_sound "$mode"
    files=(-f "$(hp "$dir/docker-compose.yml")")
    flags=()
    if [ "$mode" = quarantine ]; then
        if [ ! -f "$STANDBY_OVERRIDE" ]; then
            echo "на резервному немає ~/standby/docker-compose.standby.yml — скопіюйте його разом зі скриптами (install.md)" >&2
            return 1
        fi
        files+=(-f "$(hp "$STANDBY_OVERRIDE")")
        flags=(--quarantine)
    fi
    docker compose -p "$PROJECT" --project-directory "$(hp "$dir")" "${files[@]}" \
        --profile '*' config --format json --no-env-resolution > "$RUN/compose.json"
    "$PYTHON" "$(hp "$HERE/check_compose.py")" --stack "$(hp "$dir")" \
        --allow-source "$PULSE_SOCKET_DIR" --allow-source "$PULSE_COOKIE_FILE" \
        ${flags[@]+"${flags[@]}"} < "$RUN/compose.json" > "$verdict" || status=$?
    rm -f "$RUN/compose.json"
    case "$status" in
        0)
            rm -f "$verdict"
            log "  compose ($mode): перевірено"
            ;;
        1)
            cat "$verdict" >&2
            printf '%s; так завод не запускають. Якщо це після деплою — оновіть ~/standby на резервному (install.md)\n' \
                "$(head -n 1 "$verdict")" >&2
            return 1
            ;;
        *) return "$status" ;;
    esac
}

# pull.sh, the moment the bundle lands: both renders the standby will ever
# start, read from a scratch unpack. The copy is not written when either is
# refused.
judge_pulled_stack() {
    local check="$RUN/check"
    rm -rf "$check"
    mkdir -p "$check"
    chmod 700 "$check"
    tar -x --no-same-owner --no-same-permissions -C "$check" -f "$BUNDLE"
    judge_stack "$check" base
    judge_stack "$check" quarantine
    rm -rf "$check"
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
    compose -f "$(hp "$STACK/docker-compose.yml")" -f "$(hp "$STANDBY_OVERRIDE")" "$@"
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

# Into a fresh directory every time: the last run's stack holds whatever its
# containers wrote into their bind mounts, a symlink included. The bundle is
# listed by check_bundle.py first; owners and modes from the archive are not
# kept, so even root's unpack makes files of root's own umask.
unpack_bundle() {
    judge_bundle
    rm -rf "$STACK"
    mkdir -p "$STACK"
    chmod 700 "$STACK"
    tar -x --no-same-owner --no-same-permissions -C "$STACK" -f "$BUNDLE"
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
    docker run --rm -i --network none --cap-drop ALL --security-opt no-new-privileges \
        -v "$volume:/v" --entrypoint tar "$db_image" -x -C /v -f - < "$STACK/certbot-etc.tar"
    rm -f "$STACK/certbot-etc.tar"
}

# The password vault («И-5a», «В-32»): its copy back into this box's own
# volume, the way the certificate goes. The copy arrives SEALED to this box's
# public key (vault-data.enc, beside vault-meta.json): it is held to its meta's
# sha256 first, then its signature (vault-data.sig) to the sidecar's signing
# key this box pinned the first time (VAULT_SIGN_PUB; TOFU, «И-5a-fix-2»), the
# name the signature holds is bound to the meta's core file and its stamp held
# against the last copy restored here, never older (VAULT_LAST_STAMP,
# «И-5a-fix-2b» -- the signature alone would let a primary that was taken over
# replay an older copy it once signed), and only then is it opened with
# VAULT_KEY_FILE -- by this box's own python3 and the
# vault_seal.py beside these scripts, a byte-identical copy of the backend's
# core/vault_seal.py. Never in a container: every image here is the primary's,
# and running the primary's code with this box's key in reach would hand the
# key to whoever controls the primary. The sealed bytes go in on stdin and the
# tar comes out on stdout.
#
# The volume is EMPTIED first: a db.sqlite3-wal left from an earlier restore
# would be replayed over the restored database and corrupt it -- the copy is a
# whole database and needs no log beside it. Attachments are not in the
# bundle (serve.sh); a failover's vault has every item and no attached files
# until the nightly Drive copy is restored.
#
# The opened copy is a tar the primary wrote, and root unpacks it into a
# volume: it is listed by check_bundle.py --vault first (only Vaultwarden's own
# names, regular files and directories, no link, no `..`, no special bit), and
# the owners and modes in it are not kept. Then its users and items are
# counted with the host's sqlite3 and held to the meta -- the restore proof
# the primary cannot give, since it cannot open its own copies. A refused copy
# stops the step before the volume is touched -- the box's previous vault
# stays as it was.
# A vault copy's stamp as the sidecar writes it: YYYYMMDD-HHMM for a night,
# YYYYMMDD-HHMMSS for the bundle's on-demand copy (services/vault_backup.py).
vault_stamp_valid() {
    [[ "$1" =~ ^[0-9]{8}-[0-9]{4}([0-9]{2})?$ ]]
}

# The same stamp with seconds, so a night's and an on-demand copy's compare
# in byte order (LC_ALL=C): 20261024-0220 is 20261024-022000.
stamp_seconds() {
    if [ "${#1}" = 13 ]; then printf '%s00\n' "$1"; else printf '%s\n' "$1"; fi
}

# The nightly report's warning («И-5a-fix-2b»), or nothing: freshness is the
# one thing a signature cannot prove, and a primary that was taken over can
# simply stop making copies -- the bundle then comes without the vault and
# every check above stays quiet. Measured on the newest copy this box restored
# (VAULT_LAST_STAMP); before the first restore there is nothing to measure.
# The stamp is Kyiv time on any box; STANDBY_NOW stands in for the clock in
# the tests, as it does for the retention.
vault_stale_words() {
    local last full then_s now_s age
    if [ ! -f "$VAULT_LAST_STAMP" ]; then return 0; fi
    last="$(tr -d '\r\n' < "$VAULT_LAST_STAMP")"
    if ! vault_stamp_valid "$last"; then
        echo "файл $VAULT_LAST_STAMP пошкоджено («${last:0:40}») — у ньому один рядок на кшталт 20261024-110509; виправте його або видаліть (install.md, «Закріплений ключ підпису»)" >&2
        return 1
    fi
    full="$(stamp_seconds "$last")"
    then_s="$(TZ=Europe/Kyiv date -d "${full:0:4}-${full:4:2}-${full:6:2} ${full:9:2}:${full:11:2}:${full:13:2}" +%s)"
    now_s="$(TZ=Europe/Kyiv date -d "${STANDBY_NOW:-now}" +%s)"
    age=$((now_s - then_s))
    if [ "$age" -gt $((VAULT_STALE_DAYS * 86400)) ]; then
        printf 'Найновішій копії сховища %s дн. — обробник копій на основному сервері міг зупинитися\n' \
            "$((age / 86400))"
    fi
}

# Everything of the bundle's vault copy, gone: a refused copy leaves nothing behind.
vault_drop() {
    rm -f "$STACK/vault-data.enc" "$STACK/vault-meta.json" "$STACK/vault-data.sig" \
        "$STACK/vault-sign.pub" "$RUN/vault.verdict"
}

restore_vault() {
    local sealed="$STACK/vault-data.enc" meta="$STACK/vault-meta.json"
    local sig="$STACK/vault-data.sig" pulled_pub="$STACK/vault-sign.pub"
    if [ ! -f "$sealed" ]; then
        vault_drop
        log "  сховища паролів у пакеті немає — пропущено"
        return 0
    fi
    # Explicit returns throughout: failover.sh calls this under `||`, where
    # set -e is off, and a half-done restore must not go on to the next line.
    local verdict="$RUN/vault.verdict" opened="$RUN/vault-data.tar"
    local rebuilt="$RUN/vault-data.rebuilt.tar" status=0 counted signed pub fingerprint
    local first_sight=0 stamp last refusal advance=1
    judge_python || { vault_drop; return 1; }
    if [ ! -f "$meta" ]; then
        vault_drop
        echo "у пакеті є копія сховища паролів без опису — том не змінено" >&2
        return 1
    fi
    "$PYTHON" "$(hp "$HERE/check_bundle.py")" --vault-sealed "$(hp "$sealed")" "$(hp "$meta")" \
        > "$verdict" || status=$?
    if [ "$status" != 0 ]; then
        cat "$verdict" >&2
        vault_drop
        echo "копію сховища паролів відхилено (код $status) — том не змінено" >&2
        return 1
    fi
    if [ ! -e "$VAULT_KEY_FILE" ]; then
        vault_drop
        echo "немає ключа копій сховища $VAULT_KEY_FILE (install.md, «Ключ копій сховища») — том не змінено" >&2
        return 1
    fi
    # The opener is this box's python with `cryptography` -- Ubuntu's package,
    # never anything the primary sent.
    "$PYTHON" -c "import cryptography" > /dev/null 2>&1 || status=$?
    if [ "$status" != 0 ]; then
        vault_drop
        echo "на резервному немає python3-cryptography — встановіть: sudo apt install -y python3-cryptography (install.md) — том не змінено" >&2
        return 1
    fi
    # The signature («И-5a-fix-2»): the pinned key once there is one; the
    # first copy ever pins the key it came with, as SSH pins a host key.
    if [ ! -f "$sig" ]; then
        vault_drop
        echo "копія сховища паролів прийшла без підпису (vault-data.sig) — том не змінено" >&2
        return 1
    fi
    if [ -f "$VAULT_SIGN_PUB" ]; then
        pub="$VAULT_SIGN_PUB"
    elif [ -f "$pulled_pub" ]; then
        pub="$pulled_pub"
        first_sight=1
    else
        vault_drop
        echo "у пакеті немає ключа підпису (vault-sign.pub), а закріпленого ключа ще немає — том не змінено" >&2
        return 1
    fi
    "$PYTHON" "$(hp "$HERE/vault_seal.py")" verify "$(hp "$sealed")" "$(hp "$sig")" \
        --pub "$(hp "$pub")" > "$verdict" || status=$?
    if [ "$status" != 0 ]; then
        vault_drop
        if [ "$first_sight" = 1 ]; then
            echo "підпис копії сховища паролів не збігається з ключем із пакета — ключ не закріплено, том не змінено" >&2
        else
            echo "підпис копії не збігається із закріпленим ключем (vault_sign.pub) — зміну ключа підтверджує власник руками" >&2
        fi
        return 1
    fi
    signed="$(cat "$verdict")"
    # The signed name, bound to the meta («И-5a-fix-2b»): exactly the meta's
    # core file, of the one shape the sidecar writes. The checker prints the
    # stamp in it.
    "$PYTHON" "$(hp "$HERE/check_bundle.py")" --vault-name "$signed" "$(hp "$meta")" \
        > "$verdict" || status=$?
    if [ "$status" != 0 ]; then
        refusal="$(head -n 1 "$verdict")"
        vault_drop
        echo "${refusal:-назву підписаної копії сховища не звірено з описом (код $status)} — том не змінено" >&2
        return 1
    fi
    stamp="$(cat "$verdict")"
    # Never older («И-5a-fix-2b»): the stamp against the last copy restored
    # here. A missing file is this box's first copy, and any copy is accepted.
    if [ -f "$VAULT_LAST_STAMP" ]; then
        last="$(tr -d '\r\n' < "$VAULT_LAST_STAMP")" || last=""
        if ! vault_stamp_valid "$last"; then
            vault_drop
            echo "файл $VAULT_LAST_STAMP пошкоджено («${last:0:40}») — у ньому один рядок на кшталт 20261024-110509; виправте його або видаліть (install.md, «Закріплений ключ підпису»), том не змінено" >&2
            return 1
        fi
        if [[ ! "$(stamp_seconds "$stamp")" > "$(stamp_seconds "$last")" ]]; then
            if [ "$VAULT_OLDER_OK" != 1 ]; then
                vault_drop
                echo "копія сховища паролів $stamp не новіша за останню відновлену $last ($VAULT_LAST_STAMP) — старішу копію відновлюють лише навмисно, з --older-ok; том не змінено" >&2
                return 1
            fi
            advance=0
            log "  УВАГА: навмисно (--older-ok) відновлюю копію сховища паролів $stamp, НЕ НОВІШУ за останню відновлену $last; $VAULT_LAST_STAMP лишається $last"
        fi
    fi
    "$PYTHON" "$(hp "$HERE/vault_seal.py")" fingerprint "$(hp "$pub")" > "$verdict" || status=$?
    if [ "$status" != 0 ]; then
        vault_drop
        echo "ключ підпису копій сховища не читається (код $status) — том не змінено" >&2
        return 1
    fi
    fingerprint="$(cat "$verdict")"
    if [ "$first_sight" = 1 ]; then
        cp "$pulled_pub" "$VAULT_SIGN_PUB.partial" || { vault_drop; return 1; }
        chmod 644 "$VAULT_SIGN_PUB.partial" || { vault_drop; return 1; }
        mv -f "$VAULT_SIGN_PUB.partial" "$VAULT_SIGN_PUB" || { vault_drop; return 1; }
        log "  ключ підпису копій сховища закріплено вперше (TOFU): $VAULT_SIGN_PUB, відбиток $fingerprint — звірте його з «Доступами» і нічним звітом"
    else
        log "  підпис копії $signed перевірено закріпленим ключем, відбиток $fingerprint"
    fi
    rm -f "$sig" "$pulled_pub"
    "$PYTHON" "$(hp "$HERE/vault_seal.py")" open - - --key "$(hp "$VAULT_KEY_FILE")" \
        < "$sealed" > "$opened" || status=$?
    rm -f "$sealed"
    if [ "$status" != 0 ]; then
        rm -f "$opened" "$meta" "$verdict"
        echo "копію сховища паролів не відкрито ключем $VAULT_KEY_FILE (код $status) — том не змінено" >&2
        return 1
    fi
    # The checker writes the copy AGAIN from the members it accepted, and only
    # that rebuilt file reaches the volume: the db image's tar never parses a
    # byte of the primary's archive (no parser differential).
    "$PYTHON" "$(hp "$HERE/check_bundle.py")" --vault "$(hp "$opened")" \
        "$(hp "$rebuilt")" > "$verdict" || status=$?
    rm -f "$opened"
    if [ "$status" = 0 ]; then
        "$PYTHON" "$(hp "$HERE/check_bundle.py")" --vault-counts "$(hp "$rebuilt")" \
            "$(hp "$meta")" > "$verdict" || status=$?
    fi
    rm -f "$meta"
    if [ "$status" != 0 ]; then
        cat "$verdict" >&2
        rm -f "$rebuilt" "$verdict"
        echo "копію сховища паролів відхилено (код $status) — том не змінено" >&2
        return 1
    fi
    counted="$(cat "$verdict")"
    rm -f "$verdict"
    local volume="${PROJECT}_vault_data" db_image
    db_image="$(compose_base config --images db)" || return 1
    if ! docker volume inspect "$volume" >/dev/null 2>&1; then
        docker volume create --label "com.docker.compose.project=$PROJECT" \
            --label "com.docker.compose.volume=vault_data" "$volume" >/dev/null || return 1
    fi
    docker run --rm --network none --cap-drop ALL --security-opt no-new-privileges \
        -v "$volume:/v" --entrypoint find "$db_image" /v -mindepth 1 -delete || return 1
    docker run --rm -i --network none --cap-drop ALL --security-opt no-new-privileges \
        -v "$volume:/v" --entrypoint tar "$db_image" -x -o --no-same-permissions -C /v -f - < "$rebuilt" || { rm -f "$rebuilt"; return 1; }
    rm -f "$rebuilt"
    log "  $counted"
    log "  сховище паролів відновлено в том $volume"
    # Only now, and through a temp file and a rename: a restore that stopped
    # half way never moves the stamp.
    if [ "$advance" = 1 ]; then
        printf '%s\n' "$stamp" > "$VAULT_LAST_STAMP.partial" || return 1
        chmod 644 "$VAULT_LAST_STAMP.partial" || return 1
        mv -f "$VAULT_LAST_STAMP.partial" "$VAULT_LAST_STAMP" || return 1
        log "  остання відновлена копія сховища: $stamp ($VAULT_LAST_STAMP)"
    fi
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
    docker run --rm -i --network none --cap-drop ALL --security-opt no-new-privileges \
        --entrypoint python "$BACKEND_IMAGE" -c "$ROLES_PY" \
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

# Telegram, with the token from the pulled .env (token_bundle). curl reads its
# settings from stdin, so the token never stands on a command line. No chat
# ids -- nothing sent, one log line.
tell() {
    local text="$1" token chat escaped token_from
    if [ -n "$TELL_OFF" ]; then
        log "  Telegram: вимкнено ($TELL_OFF) — не надіслано"
        return 0
    fi
    if [ -z "$STANDBY_CHAT_IDS" ]; then
        log "  Telegram: STANDBY_CHAT_IDS порожній — не надіслано"
        return 0
    fi
    token_from="$(token_bundle 2>/dev/null || true)"
    token=""
    if [ -n "$token_from" ]; then token="$(bundle_env AUTH_BOT_TOKEN "$token_from" 2>/dev/null || true)"; fi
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
    # A copy's .counts and .bundle.tar go with its .sql.enc.
    for file in "$PULLS"/*.counts; do
        if [ -f "$file" ] && [ ! -f "${file%.counts}.sql.enc" ]; then rm -f "$file"; fi
    done
    for file in "$PULLS"/*.bundle.tar; do
        if [ -f "$file" ] && [ ! -f "${file%.bundle.tar}.sql.enc" ]; then rm -f "$file"; fi
    done
    rm -f "$PULLS"/*.part
    # The one bundle of «И-2b», before every copy carried its own.
    rm -f "$STATE/bundle.tar"
    find "$LOGS" -name '*.log' -mtime +60 -delete 2>/dev/null || true
    log "  видалено старих копій: $removed"
}
