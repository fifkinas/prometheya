#!/bin/bash
# failover.sh -- this standby becomes the plant («И-2b»; docs/failover-runbook.md).
#
#   sudo ./failover.sh                   the primary is dead: the newest copy
#   sudo ./failover.sh --copy <stamp>    an older copy (a suspect newest one)
#   sudo ./failover.sh --planned         a chosen switch: the old box stops its
#                                        stack, a last pull, then it powers off
#   sudo ./failover.sh --break-in        the primary was broken into: start
#                                        without its keys (with --copy <a
#                                        stamp before the attack>)
#   ... --older-ok                       with --copy: restore that copy's
#                                        password vault too, though it is not
#                                        newer than the last one restored here
#                                        («И-5a-fix-2b»; said in the log, the
#                                        vault's stamp left as it was)
#
# The first step is always a hand on the other box's power button, and this
# script checks it: while the primary's address answers a ping it refuses,
# because two boxes with the plant's database, bot and scheduler are the split
# brain this whole design exists to avoid.
#
# Then: the copy restored as every night's rehearsal does it, with the copy's
# own compose file read by check_compose.py before anything in it starts
# («И-2d»); this box takes the primary's address by a netplan file of its own;
# the plant's split DNS (dnsmasq) starts if it was installed; and the stack
# starts from the base file alone, no quarantine, because from that minute
# this box IS the plant. db, redis, backend and frontend start first and
# /health must answer 200 without «quarantine»; the rest of the file (bot,
# model_worker, certbot) starts after them, and the summary names each one's
# state -- a bot whose token was revoked never stops the switch.
#
# --break-in («И-2d»): the pulled .env is the attacker's too. Before anything
# starts, the stack's JWT_SECRET_KEY is replaced by a new one (every session
# and every kiosk screen signs in again), HIK_WEBHOOK_SECRET too (the portal's
# door pushes are refused until it is given the new one; M2-21a, F23),
# AUTH_BOT_TOKEN is blanked and
# Backend/secrets/ (the Drive token and key) is emptied; the bot is not started and
# Telegram is off for this run. The summary names what is off and the order
# that brings it back -- the first deploy to this box replaces all of it.
#
# Needs root for netplan and dnsmasq only; everything else is docker.
set -Eeuo pipefail

SCRIPT=failover
FAIL_WHAT="перемикання на резервний сервер зупинилося"
# shellcheck source=lib.sh
. "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib.sh"

WANTED=""
PLANNED=0
BREAK_IN=0
while [ $# -gt 0 ]; do
    case "$1" in
        --copy) WANTED="${2:-}"; shift 2 || refuse "після --copy потрібна назва копії" ;;
        --planned) PLANNED=1; shift ;;
        --break-in) BREAK_IN=1; shift ;;
        --older-ok) VAULT_OLDER_OK=1; shift ;;
        *) refuse "невідомий аргумент «$1» (--copy <копія>, --planned, --break-in, --older-ok)" ;;
    esac
done
if [ "$PLANNED" = 1 ] && [ "$BREAK_IN" = 1 ]; then
    refuse "--planned і --break-in разом не буває: плановий перехід — коли основний цілий"
fi

# The services /health proves, started first and waited for; everything else
# in the file starts after them and is reported, never waited for.
CORE_SERVICES=(db redis backend frontend)
# How long the rest get before their state is read: a bot with a dead token is
# restarting by then, a healthy one is running.
REST_SETTLE_SECONDS=20

BREAK_WORDS="Злам: JWT-секрет новий — усі входи й екрани кіосків заново; секрет вебхука Hik новий — портал не передасть проходи, доки йому не дадуть новий; бот не запущено, Telegram і копії на Drive вимкнено — до першого деплою на цей сервер. Порядок: Google — відкликати доступ застосунку; GitHub — видалити старий раннер prod; BotFather — /revoke; нові значення у GitHub Secrets (JWT_SECRET_KEY, HIK_WEBHOOK_SECRET і той самий — у портал, AUTH_BOT_TOKEN, токен Drive, HEARTBEAT_URL після оновлення ключа перевірки); раннер на цьому сервері; деплой. Пароль кіоска — змінити в панелі після деплою."
if [ "$BREAK_IN" = 1 ]; then
    # The bot token in every pulled bundle is the attacker's too: nothing this
    # run sends goes through it. The owner who typed the command reads the log.
    TELL_OFF="злам — токен бота в копії скомпрометовано, журнал: $LOG_FILE"
fi

address_answers() {
    # A re-run after the network step finds the address on this box: that is
    # this script's own earlier half, not the primary, and refusing it would
    # leave a stopped failover with no way to finish it.
    if ip -4 -o addr show 2>/dev/null | grep -F " $PRIMARY_ADDRESS/" >/dev/null; then
        return 1
    fi
    ping -c 2 -W 1 "$PRIMARY_ADDRESS" >/dev/null 2>&1
}

# The order of the three refusals is the runbook's: the power button first.
if [ "$PLANNED" = 0 ] && address_answers; then
    refuse "основний сервер $PRIMARY_ADDRESS відповідає. Крок 1 — вимкніть його (кнопка живлення або кабель живлення), тоді запустіть знову. Плановий перехід — failover.sh --planned."
fi
if [ "$(id -u)" != 0 ]; then
    refuse "потрібні права root для мережі: sudo $0 $*"
fi
refuse_if_promoted

OWNER="$(stat -c %U "$STANDBY_HOME")"

if [ "$PLANNED" = 1 ]; then
    log "Плановий перехід. На СТАРОМУ сервері зупиніть стек (дані лишаються в томі):"
    log "    docker compose stop backend bot model_worker frontend"
    log "у каталозі, з якого він запущений. Коли зупинено — натисніть Enter тут."
    read -r _
    log "Останній pull зі старого сервера…"
    if ! sudo -u "$OWNER" env STANDBY_CONF="$STANDBY_CONF" bash "$HERE/pull.sh"; then
        refuse "останній pull не вдався — перехід не почато. На старому сервері: docker compose start backend bot model_worker frontend"
    fi
    log "Тепер вимкніть старий сервер (кнопка живлення). Чекаю, поки $PRIMARY_ADDRESS замовкне (до 10 хв)."
    waited=0
    while address_answers; do
        if [ "$waited" -ge 600 ]; then
            refuse "$PRIMARY_ADDRESS відповідає вже 10 хв — старий сервер не вимкнено, перехід не почато"
        fi
        sleep 5
        waited=$((waited + 5))
    done
    log "$PRIMARY_ADDRESS мовчить."
fi

if ! take_lock 1800; then
    fail "pull або репетиція тримає замок понад 30 хв"
fi

begin "вибір копії"
if [ -n "$WANTED" ]; then
    if ! COPY="$(copy_named "$WANTED")"; then fail "копії «$WANTED» немає або вона неповна"; fi
else
    COPY="$(newest_copy)"
    if [ -z "$COPY" ]; then fail "на цьому сервері ще не було жодного повного pull — відновлювати нічого"; fi
fi
# The copy's own bundle: its compose file, .env and certificate («И-2d»).
use_copy "$COPY"
log "  копія $(basename "$COPY" .sql.enc)"
done_step

begin "розпакування"
load_bundle_facts
assert_stack_is_ours
unpack_bundle
# Root unpacked it; the box's user (uid 1000, the backend's) owns it again.
chown -R "$OWNER": "$STACK"
done_step

begin "compose і образи"
# The copy's own compose file, as it will start: no host access anywhere
# («И-2d»). First, before a single image of the primary's runs -- the
# certificate step below runs the db image. The sound it renders with is the
# sound the stack starts with (choose_sound, never the pulled .env's).
judge_stack "$STACK" base
check_images
done_step

begin "сертифікат"
restore_certificate
done_step

begin "сховище паролів"
# A refused or failed vault copy never stops the switch: the plant runs
# without its password vault, and the night's Drive copy restores it later.
# A copy no newer than the last one restored here is refused unless
# --older-ok («И-5a-fix-2b»); the volume then keeps what the last restore put
# there -- the same copy, when the night's rehearsal restored it.
restore_vault || log "  сховище паролів не відновлено — перемикання йде далі без нього"
done_step

begin "база"
compose_base down --remove-orphans > /dev/null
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
log "  таблиць $COUNT_TABLES, рядків $COUNT_ROWS, різниця з копією основного $COUNT_DIFF"
done_step

# A fresh signing secret on stdout, or a sentence on stderr and a failure.
new_secret() {
    local secret
    secret="$(openssl rand -hex 32 | tr -d '\r\n')"
    if [[ ! "$secret" =~ ^[0-9a-f]{64}$ ]]; then
        echo "openssl не дав нового секрету (потрібні 64 шістнадцяткові знаки)" >&2
        return 1
    fi
    printf '%s' "$secret"
}

# The stack's own .env after a break-in: new JWT and door-webhook secrets, no
# bot token, no Drive token. Every signing secret the backend reads belongs
# here: tests/test_break_in_secrets.py lists them from the code and fails when
# one is missed (M2-21a, F23). A secret goes from openssl into the file and
# nowhere else -- to awk through its environment, never argv, never the log --
# and the file is rewritten in place so it keeps its owner and mode.
rotate_after_break_in() {
    local env_file="$STACK/Backend/.env" tmp="$RUN/env.rotated" secret hik_secret
    secret="$(new_secret)" || return 1
    hik_secret="$(new_secret)" || return 1
    (
        umask 077
        NEW_JWT_SECRET="$secret" NEW_HIK_SECRET="$hik_secret" awk '
            { sub(/\r$/, "") }
            index($0, "JWT_SECRET_KEY=") == 1 { print "JWT_SECRET_KEY=" ENVIRON["NEW_JWT_SECRET"]; jwt = 1; next }
            index($0, "HIK_WEBHOOK_SECRET=") == 1 { print "HIK_WEBHOOK_SECRET=" ENVIRON["NEW_HIK_SECRET"]; hik = 1; next }
            index($0, "AUTH_BOT_TOKEN=") == 1 { print "AUTH_BOT_TOKEN="; bot = 1; next }
            { print }
            END {
                if (!jwt) print "JWT_SECRET_KEY=" ENVIRON["NEW_JWT_SECRET"]
                if (!hik) print "HIK_WEBHOOK_SECRET=" ENVIRON["NEW_HIK_SECRET"]
                if (!bot) print "AUTH_BOT_TOKEN="
            }' "$env_file" > "$tmp"
    )
    cat "$tmp" > "$env_file"
    rm -f "$tmp"
    if [ -d "$STACK/Backend/secrets" ]; then
        find "$STACK/Backend/secrets" -mindepth 1 -delete
    fi
    log "  JWT_SECRET_KEY — новий, HIK_WEBHOOK_SECRET — новий, AUTH_BOT_TOKEN — порожній, Backend/secrets/ — порожній"
}

if [ "$BREAK_IN" = 1 ]; then
    begin "ключі після зламу"
    rotate_after_break_in
    done_step
fi

# What is lost is known now, before the network moves -- said while the
# terminal that started this can still show it.
copy_name="$(basename "$COPY" .sql.enc)"
copy_epoch="$(date -d "${copy_name:0:10} ${copy_name:11:2}:${copy_name:13:2}" +%s)"
hours_ago=$(( ($(date +%s) - copy_epoch) / 3600 ))
LOSS="останній pull $(stamp_words "$COPY"), $hours_ago год тому — втрачено все, що записано на заводі після нього"
log "$LOSS."
if [ "$BREAK_IN" = 1 ]; then log "$BREAK_WORDS"; fi
log "Вранці (docs/failover-runbook.md): резервацію DHCP $PRIMARY_ADDRESS на роутері перенести на MAC цього сервера — до того, як старий сервер знову ввімкнуть у мережу;"
log "  раннер GitHub з міткою prod — на цей сервер; перевірку healthchecks основного — подивитися, що пінг іде; репетиційну перевірку — на паузу;"
log "  кабелі USB принтерів Godex — із серверної до цього сервера, правило 99-godex.rules; звук (PipeWire) — якщо оголошення мають звучати."
log "Зараз цей сервер візьме адресу $PRIMARY_ADDRESS. Якщо ви зайшли по SSH, з'єднання обірветься — скрипт продовжить сам."
if [ "$BREAK_IN" = 1 ]; then
    log "Далі — лише в журналі $LOG_FILE (на $PRIMARY_ADDRESS): Telegram цього разу вимкнено."
else
    log "Далі — у журналі $LOG_FILE (на $PRIMARY_ADDRESS) і в Telegram."
fi

# The SSH session that started this may die with the old address: nothing
# from here on writes to its terminal, and its hangup does not stop the run.
trap '' HUP
exec </dev/null >/dev/null 3>/dev/null
LOG_STDOUT=0

begin "адреса основного"
iface="$PRIMARY_IFACE"
if [ -z "$iface" ]; then
    iface="$(ip route show default | awk 'NR == 1 { print $5 }')"
fi
if [ -z "$iface" ]; then fail "не знайдено мережевого інтерфейсу (PRIMARY_IFACE порожній, маршруту за замовчуванням немає)"; fi
netplan_file=/etc/netplan/90-prometheya-primary.yaml
printf 'network:\n  version: 2\n  ethernets:\n    %s:\n      dhcp4: false\n      addresses: [%s/%s]\n      routes:\n        - to: default\n          via: %s\n      nameservers:\n        addresses: [%s]\n' \
    "$iface" "$PRIMARY_ADDRESS" "$PRIMARY_PREFIX" "$GATEWAY" "$GATEWAY" > "$RUN/netplan.yaml"
install -m 600 -o root -g root "$RUN/netplan.yaml" "$netplan_file"
netplan apply
waited=0
until ip -4 -o addr show dev "$iface" | grep -F " $PRIMARY_ADDRESS/" >/dev/null; do
    if [ "$waited" -ge 60 ]; then fail "за 60 с інтерфейс $iface так і не отримав $PRIMARY_ADDRESS"; fi
    sleep 2
    waited=$((waited + 2))
done
log "  $iface: $PRIMARY_ADDRESS (файл $netplan_file)"
done_step

begin "DNS заводу"
if [ -f /etc/dnsmasq.d/prometheya.conf ]; then
    systemctl enable dnsmasq > /dev/null
    # Restarted, not just started: it binds the address this box has had for a minute.
    systemctl restart dnsmasq
    log "  dnsmasq: svarog.net.ua → $PRIMARY_ADDRESS усередині заводу"
else
    log "  /etc/dnsmasq.d/prometheya.conf немає — svarog.net.ua усередині заводу йде через роутер, як до розділеного DNS"
fi
done_step

begin "звук"
# What the judge rendered with at «compose і образи» (choose_sound base) --
# not chosen again, so the stack starts with exactly what was read.
if [ "$PULSE_SOCKET_DIR" = "$(hp "$RUN/no-audio")" ]; then
    log "  звукового сервера на цьому сервері немає — оголошення мовчатимуть до налаштування аудіо"
else
    log "  звук: $PULSE_SOCKET_DIR"
fi
done_step

begin "старт заводу"
compose_base up -d --no-build --wait --wait-timeout "$HEALTH_WAIT_SECONDS" "${CORE_SERVICES[@]}"
body="$(health_body)"
if printf '%s' "$body" | grep -E '"scheduler" *: *"quarantine"' >/dev/null; then
    fail "бекенд піднявся в карантині — це не завод; /health: ${body:0:200}"
fi
log "  /health: $body"
done_step

# Ukrainian for a container state, as `docker compose ps` names it.
state_words() {
    case "$1" in
        running) echo "працює" ;;
        restarting) echo "перезапускається" ;;
        exited|dead) echo "зупинився" ;;
        created) echo "не стартував" ;;
        paused) echo "призупинено" ;;
        "") echo "не запущено" ;;
        *) echo "$1" ;;
    esac
}

service_words() {
    case "$1" in
        bot) echo "бот" ;;
        model_worker) echo "обробник 3D-моделей" ;;
        certbot) echo "оновлення сертифіката" ;;
        vault) echo "сховище паролів" ;;
        *) echo "$1" ;;
    esac
}

begin "решта сервісів"
# The list follows the file: whatever `up` would start beyond the four.
# Captured first: a failing substitution inside a `for` list is ignored.
services="$(compose_base config --services | tr -d '\r')"
rest=()
for service in $services; do
    case " ${CORE_SERVICES[*]} " in *" $service "*) continue ;; esac
    if [ "$BREAK_IN" = 1 ] && [ "$service" = bot ]; then continue; fi
    rest+=("$service")
done
REST_WORDS=""
if [ "$BREAK_IN" = 1 ]; then REST_WORDS="бот: не запущено (злам)"; fi
if [ ${#rest[@]} -gt 0 ]; then
    # Not waited for and never fatal: the plant is up; what follows is reported.
    compose_base up -d --no-build "${rest[@]}" \
        || log "  решта сервісів: compose up завершився з кодом $? — стан нижче"
    sleep "$REST_SETTLE_SECONDS"
    states="$(compose_base ps --all --format '{{.Service}} {{.State}}' "${rest[@]}" | tr -d '\r')" \
        || states=""
    for service in "${rest[@]}"; do
        # No early exit in awk: printf would then die of SIGPIPE under pipefail.
        state="$(printf '%s\n' "$states" | awk -v s="$service" '$1 == s && !found { print $2; found = 1 }')"
        line="$(service_words "$service"): $(state_words "$state")"
        if [ "$service" = bot ] && [ "$state" != running ]; then
            line="$line — токен відкликано? Новий токен — у GitHub Secrets, далі деплой на цей сервер"
        fi
        log "  $line"
        REST_WORDS="${REST_WORDS:+$REST_WORDS; }$line"
    done
fi
done_step

date '+%d.%m.%Y %H:%M' > "$PROMOTED"
summary="✅ Резервний сервер став основним о $(date +%H:%M): $PRIMARY_ADDRESS, /health 200${REST_WORDS:+; $REST_WORDS}. Копія $(stamp_words "$COPY"); $LOSS. Ранкові кроки — docs/failover-runbook.md."
if [ "$BREAK_IN" = 1 ]; then summary="$summary $BREAK_WORDS"; fi
log "$summary"
tell "$summary"
