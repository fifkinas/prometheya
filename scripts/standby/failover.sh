#!/bin/bash
# failover.sh -- this standby becomes the plant («И-2b»; docs/failover-runbook.md).
#
#   sudo ./failover.sh                   the primary is dead: the newest copy
#   sudo ./failover.sh --copy <stamp>    an older copy (a suspect newest one)
#   sudo ./failover.sh --planned         a chosen switch: the old box stops its
#                                        stack, a last pull, then it powers off
#
# The first step is always a hand on the other box's power button, and this
# script checks it: while the primary's address answers a ping it refuses,
# because two boxes with the plant's database, bot and scheduler are the split
# brain this whole design exists to avoid.
#
# Then: the copy restored as every night's rehearsal does it; this box takes
# the primary's address by a netplan file of its own; the plant's split DNS
# (dnsmasq) starts if it was installed; and the whole stack starts from the
# base file alone -- bot included, no quarantine -- because from that minute
# this box IS the plant. /health must answer 200 without «quarantine».
#
# Needs root for netplan and dnsmasq only; everything else is docker.
set -Eeuo pipefail

SCRIPT=failover
FAIL_WHAT="перемикання на резервний сервер зупинилося"
# shellcheck source=lib.sh
. "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib.sh"

WANTED=""
PLANNED=0
while [ $# -gt 0 ]; do
    case "$1" in
        --copy) WANTED="${2:-}"; shift 2 || refuse "після --copy потрібна назва копії" ;;
        --planned) PLANNED=1; shift ;;
        *) refuse "невідомий аргумент «$1» (--copy <копія>, --planned)" ;;
    esac
done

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

begin "образи"
check_images
done_step

begin "сертифікат"
restore_certificate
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

# What is lost is known now, before the network moves -- said while the
# terminal that started this can still show it.
copy_name="$(basename "$COPY" .sql.enc)"
copy_epoch="$(date -d "${copy_name:0:10} ${copy_name:11:2}:${copy_name:13:2}" +%s)"
hours_ago=$(( ($(date +%s) - copy_epoch) / 3600 ))
LOSS="останній pull $(stamp_words "$COPY"), $hours_ago год тому — втрачено все, що записано на заводі після нього"
log "$LOSS."
log "Вранці (docs/failover-runbook.md): резервацію DHCP $PRIMARY_ADDRESS на роутері перенести на MAC цього сервера — до того, як старий сервер знову ввімкнуть у мережу;"
log "  раннер GitHub з міткою prod — на цей сервер; перевірку healthchecks основного — подивитися, що пінг іде; репетиційну перевірку — на паузу;"
log "  кабелі USB принтерів Godex — із серверної до цього сервера, правило 99-godex.rules; звук (PipeWire) — якщо оголошення мають звучати."
log "Зараз цей сервер візьме адресу $PRIMARY_ADDRESS. Якщо ви зайшли по SSH, з'єднання обірветься — скрипт продовжить сам."
log "Далі — у журналі $LOG_FILE (на $PRIMARY_ADDRESS) і в Telegram."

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
pulse_dir=""
if [ -f "$STACK/.env" ]; then pulse_dir="$(env_value PULSE_SOCKET_DIR < "$STACK/.env")"; fi
pulse_dir="${pulse_dir:-/run/user/1000/pulse}"
if [ ! -S "$pulse_dir/native" ]; then
    mkdir -p "$RUN/no-audio"
    export PULSE_SOCKET_DIR="$RUN/no-audio"
    export PULSE_COOKIE_FILE=/dev/null
    log "  звукового сервера ($pulse_dir) на цьому сервері немає — оголошення мовчатимуть до налаштування аудіо"
fi
done_step

begin "старт заводу"
compose_base up -d --no-build --wait --wait-timeout "$HEALTH_WAIT_SECONDS"
body="$(health_body)"
if printf '%s' "$body" | grep -E '"scheduler" *: *"quarantine"' >/dev/null; then
    fail "бекенд піднявся в карантині — це не завод; /health: ${body:0:200}"
fi
log "  /health: $body"
done_step

date '+%d.%m.%Y %H:%M' > "$PROMOTED"
summary="✅ Резервний сервер став основним о $(date +%H:%M): $PRIMARY_ADDRESS, повний стек, /health 200. Копія $(stamp_words "$COPY"); $LOSS. Ранкові кроки — docs/failover-runbook.md."
log "$summary"
tell "$summary"
