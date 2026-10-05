#!/bin/bash
# pull.sh -- the standby takes a copy of the plant («И-2b»).
#
#   pull.sh               an hourly copy (cron: :30, 06:30-20:30)
#   pull.sh --nightly     the copy kept thirty days (cron: 04:30)
#   pull.sh --prune-only  only the retention pass
#
# In order: the images when the primary's differ from this box's (minutes and
# gigabytes, after a deploy); the bundle -- what compose needs to start the
# stack -- listed by check_bundle.py and both its compose renders read by
# check_compose.py («И-2d»), so a file the standby would refuse to run fails
# this pull, at the hour it changed, and not the 04:35 rehearsal; the dump,
# sealed on arrival with the plant's own backup key; the row counts at the
# moment of the dump; the retention pass. A copy exists only when its
# .sql.enc, its .counts and its .bundle.tar are all in place.
#
# A failure is one Telegram line, once: the next failures are logged and kept
# quiet until a pull succeeds again, which is said once too.
set -Eeuo pipefail

SCRIPT=pull
FAIL_WHAT="копію не забрано"
# shellcheck source=lib.sh
. "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib.sh"

NIGHTLY=0
PRUNE_ONLY=0
for arg in "$@"; do
    case "$arg" in
        --nightly) NIGHTLY=1 ;;
        --prune-only) PRUNE_ONLY=1 ;;
        *) refuse "невідомий аргумент «$arg» (--nightly, --prune-only)" ;;
    esac
done

FAILING_FLAG="$STATE/pull-failing"

refuse_if_promoted
if ! take_lock 0; then
    log "Попередній pull або репетиція ще триває — цей пропущено."
    exit 0
fi
refuse_if_promoted

if [ "$PRUNE_ONLY" = 1 ]; then
    begin "прибирання"
    prune_copies
    done_step
    exit 0
fi

# Said once per outage: the first failure tells, the rest only log.
quiet_after_first() {
    if [ -e "$FAILING_FLAG" ]; then
        STANDBY_CHAT_IDS=""
    else
        date '+%d.%m %H:%M' > "$FAILING_FLAG"
    fi
    rm -f "$PULLS"/*.part
    rm -rf "$RUN/check"
}
CLEANUP_HOOK=quiet_after_first

STAMP="$(date +%Y-%m-%d_%H%M)"
if [ "$NIGHTLY" = 1 ]; then STAMP="$STAMP-nightly"; fi
STARTED=$SECONDS

begin "місце на диску"
free_mb="$(df -Pm "$STANDBY_HOME" | awk 'NR == 2 { print $4 }')"
if [ "$free_mb" -lt "$MIN_FREE_MB" ]; then
    fail "вільно ${free_mb} МБ, потрібно щонайменше ${MIN_FREE_MB} МБ"
fi
done_step

begin "образи"
primary image-ids > "$STATE/image-ids.new"
need_load=0
while read -r name id; do
    if [ -z "$name" ] || [ "$id" = missing ]; then continue; fi
    if [ "$(docker image inspect --format '{{.Id}}' -- "$name" 2>/dev/null || true)" != "$id" ]; then
        need_load=1
    fi
done < "$STATE/image-ids.new"
if [ "$need_load" = 1 ]; then
    log "  образи основного змінилися — завантажую"
    primary images | docker load > /dev/null
    while read -r name id; do
        if [ -z "$name" ] || [ "$id" = missing ]; then continue; fi
        if [ "$(docker image inspect --format '{{.Id}}' -- "$name" 2>/dev/null || true)" != "$id" ]; then
            fail "після завантаження образ $name не той, що на основному"
        fi
    done < "$STATE/image-ids.new"
else
    log "  образи ті самі"
fi
mv "$STATE/image-ids.new" "$STATE/image-ids"
done_step

begin "налаштування стека"
BUNDLE="$PULLS/$STAMP.bundle.tar.part"
fetch_bundle
judge_bundle
load_bundle_facts
judge_pulled_stack
done_step

begin "дамп бази"
primary dump | seal > "$PULLS/$STAMP.sql.enc.part"
done_step

begin "лічильники рядків"
primary counts | tr -d '\r' > "$PULLS/$STAMP.counts.part"
if [ ! -s "$PULLS/$STAMP.counts.part" ]; then
    fail "основний не назвав жодної таблиці"
fi
# The .sql.enc last: newest_copy looks for it first, so the copy appears whole.
mv "$PULLS/$STAMP.bundle.tar.part" "$PULLS/$STAMP.bundle.tar"
mv "$PULLS/$STAMP.counts.part" "$PULLS/$STAMP.counts"
mv "$PULLS/$STAMP.sql.enc.part" "$PULLS/$STAMP.sql.enc"
BUNDLE="$PULLS/$STAMP.bundle.tar"
chmod 600 "$PULLS/$STAMP.sql.enc" "$PULLS/$STAMP.counts" "$BUNDLE"
done_step

begin "прибирання"
prune_copies
done_step

size_bytes="$(wc -c < "$PULLS/$STAMP.sql.enc")"
size_mb="$(awk -v b="$size_bytes" 'BEGIN { printf "%.1f", b / 1048576 }')"
log "Копію $STAMP забрано: $size_mb МБ, таблиць $(wc -l < "$PULLS/$STAMP.counts"), за $((SECONDS - STARTED)) с."

if [ -e "$FAILING_FLAG" ]; then
    since="$(cat "$FAILING_FLAG")"
    rm -f "$FAILING_FLAG"
    tell "✅ Резервний сервер: копію знову забрано о $(date +%H:%M) (не вдавалося з $since)."
fi
