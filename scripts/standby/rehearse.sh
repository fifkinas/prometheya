#!/bin/bash
# rehearse.sh -- every night the standby proves it can be the plant («И-2b»).
#
#   rehearse.sh                  the newest complete copy (cron: 04:35)
#   rehearse.sh --copy <stamp>   a named one, e.g. 2026-10-04_0430
#   rehearse.sh --copy <stamp> --older-ok
#                                and its password vault, though that copy is
#                                not newer than the last one restored here --
#                                on purpose, said in the log («УВАГА»), and
#                                vault_last_stamp is left as it was
#                                («И-5a-fix-2b»)
#
# The copy is restored into this box's own Postgres, the roles and their
# passwords are set as the plant's .env names them, the restored rows are
# counted against the primary's count at the dump, and then the stack starts
# for real -- db, redis, backend, frontend -- with docker-compose.standby.yml
# over the base file, so the backend runs under QUARANTINE=1 and sends nothing.
# The copy is restored with its own stamp's bundle, and nothing in it starts
# before check_bundle.py has listed it and check_compose.py has read the
# render; the override is this box's own file in ~/standby («И-2d»).
# /health must answer 200 and say «quarantine»; anything else stops the stack
# at once. Then everything goes down; the restored database stays in the
# volume, so between nights this box holds a copy at most a day old and
# already proven.
#
# The report is one Telegram line to STANDBY_CHAT_IDS and the healthchecks.io
# ping with the run's log, `/fail` on failure.
set -Eeuo pipefail

SCRIPT=rehearse
FAIL_WHAT="репетицію не пройдено"
# shellcheck source=lib.sh
. "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib.sh"
PING_ON_FAIL=1

WANTED=""
while [ $# -gt 0 ]; do
    case "$1" in
        --copy) WANTED="${2:-}"; shift 2 || refuse "після --copy потрібна назва копії" ;;
        --older-ok) VAULT_OLDER_OK=1; shift ;;
        *) refuse "невідомий аргумент «$1» (--copy <копія>, --older-ok)" ;;
    esac
done

refuse_if_promoted
# The guard that matters most: a box that holds the primary's address is the
# plant, and a rehearsal drops and recreates the database it finds.
# (grep without -q in a pipe: -q would close it early, and pipefail would read
# the writer's SIGPIPE as «no match».)
if command -v ip >/dev/null 2>&1 && ip -4 -o addr show | grep -F " $PRIMARY_ADDRESS/" >/dev/null; then
    tell "❌ Резервний сервер: репетицію скасовано — цей сервер має адресу основного $PRIMARY_ADDRESS."
    refuse "цей сервер має адресу основного ($PRIMARY_ADDRESS) — репетиція тут не виконується"
fi
# Waits for the 04:30 pull; half an hour is far more than a pull without images takes.
if ! take_lock 1800; then
    fail "pull тримає замок понад 30 хв"
fi
refuse_if_promoted

STACK_UP=0
stack_down() {
    if [ "$STACK_UP" = 1 ]; then
        compose_standby down --remove-orphans >> "$RUN_LOG" 2>&1 || true
        STACK_UP=0
    fi
}
CLEANUP_HOOK=stack_down

begin "вибір копії"
if [ -n "$WANTED" ]; then
    if ! COPY="$(copy_named "$WANTED")"; then fail "копії «$WANTED» немає або вона неповна"; fi
else
    COPY="$(newest_copy)"
    if [ -z "$COPY" ]; then fail "ще не було жодного повного pull: у $PULLS немає копії з .sql.enc, .counts і .bundle.tar"; fi
fi
use_copy "$COPY"
LATEST="$(newest_copy)"
log "  копія $(basename "$COPY" .sql.enc)"
done_step

begin "розпакування"
load_bundle_facts
assert_stack_is_ours
unpack_bundle
done_step

begin "образи і карантин"
# The file on disk, as it will start: QUARANTINE, the six blanks, the
# primary-only profile, and no host access anywhere («И-2d»). First, before a
# single image of the primary's runs.
judge_stack "$STACK" quarantine
check_images db redis backend frontend
# The backend image must know QUARANTINE: an image built before «И-2a» would
# start its scheduler here and send the plant's export from this box.
if ! docker run --rm --network none --cap-drop ALL --security-opt no-new-privileges \
    --entrypoint python "$BACKEND_IMAGE" -c "import core.quarantine" >/dev/null 2>&1; then
    fail "образ бекенда не знає QUARANTINE — спершу треба викласти «И-2a» на завод"
fi
done_step

begin "сертифікат"
restore_certificate
done_step

begin "сховище паролів"
restore_vault
# The newest copy this box holds, too old: said in the night's report
# («И-5a-fix-2b»).
VAULT_STALE="$(vault_stale_words)"
if [ -n "$VAULT_STALE" ]; then log "  УВАГА: $VAULT_STALE"; fi
done_step

begin "база"
# A rehearsal that died before its `down` leaves this stack running; it is ours
# (assert_stack_is_ours said so), so it goes.
compose_standby down --remove-orphans > /dev/null
start_db
done_step

begin "відновлення копії"
restore_copy "$COPY"
done_step

begin "ролі та паролі"
apply_roles
done_step

begin "звірка рядків"
check_counts "$COPY"
log "  таблиць $COUNT_TABLES, рядків $COUNT_ROWS, різниця з основним $COUNT_DIFF"
done_step

begin "старт стека в карантині"
# No audio in a rehearsal: a backend in quarantine announces nothing. The same
# values the judge rendered with.
choose_sound quarantine
STACK_UP=1
stack_started=$SECONDS
compose_standby up -d --no-build --wait --wait-timeout "$HEALTH_WAIT_SECONDS" db redis backend frontend
STACK_SECONDS=$((SECONDS - stack_started))
body="$(health_body)"
if ! printf '%s' "$body" | grep -E '"scheduler" *: *"quarantine"' >/dev/null; then
    stack_down
    fail "бекенд піднявся НЕ в карантині — стек зупинено одразу; /health: ${body:0:200}"
fi
front="$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 http://127.0.0.1:3000/ || true)"
case "$front" in
    2??|3??) ;;
    *) fail "фронтенд на :3000 відповів «$front»" ;;
esac
log "  /health: $body; фронтенд: $front"
done_step

begin "зупинка"
compose_standby down --remove-orphans > /dev/null
STACK_UP=0
docker image prune -f > /dev/null
done_step

backend_id="$(docker image inspect --format '{{.Id}}' "$BACKEND_IMAGE")"
backend_id="${backend_id#sha256:}"
report="✅ Резервний сервер: копію $(stamp_words "$COPY") відновлено (таблиць: $COUNT_TABLES, рядків: $COUNT_ROWS, різниця з основним: $COUNT_DIFF), стек піднявся за $STACK_SECONDS с; останній pull $(stamp_words "$LATEST"); образ бекенда ${backend_id:0:7}."
if [ -n "$VAULT_STALE" ]; then report="$report $VAULT_STALE."; fi
log "$report"
tell "$report"
ping_ok
