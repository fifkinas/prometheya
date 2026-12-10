#!/usr/bin/env bash
# The first real tablet on the bench, by cable («Т-14e» bench, 12.12.2026):
# what the emulator smoke could not prove (docs/stations.md «The emulator smoke
# («Т-14e»)») is read here from the tablet itself, over adb from the laptop.
#
#   bench_by_cable.sh check           reads the tablet; changes nothing. Exit 0 when
#                                     the shell can be made Device Owner, 1 on a
#                                     blocker (an account, a second user, another
#                                     owner), 2 when no single authorised tablet is there
#   bench_by_cable.sh install <apk>   check, then adb install, dpm set-device-owner,
#                                     start the page and wait for lock task
#   bench_by_cable.sh report          step 11 of the bench sheet: crashes, the Wi-Fi
#                                     band, battery and standby state, the lock
#
# No reset is needed: dpm set-device-owner works on a set-up tablet with one user
# and no account (the smoke's S1, and how Fully got it: install.md §3).
#
# Environment (optional):
#   ADB         adb to use; else `adb` on PATH, else D:/android-tools/platform-tools
#   BENCH_OUT   where the dumps go; default ~/prometheya-bench/<date-time>
#
# Every dump is written to BENCH_OUT, never into the repository.

set -uo pipefail

PKG=ua.net.svarog.kiosk
ADMIN=.AdminReceiver
HOME_ACTIVITY=.KioskActivity

if [[ -n "${ADB:-}" ]]; then
    :
elif command -v adb > /dev/null 2>&1; then
    ADB=adb
elif [[ -x /d/android-tools/platform-tools/adb.exe ]]; then
    ADB=/d/android-tools/platform-tools/adb.exe
else
    echo "no adb: set ADB or put platform-tools on PATH" >&2
    exit 2
fi

BENCH_OUT="${BENCH_OUT:-$HOME/prometheya-bench/$(date +%Y%m%d-%H%M)}"
mkdir -p "$BENCH_OUT"

say() { printf '%s\n' "$*" | tee -a "$BENCH_OUT/bench.txt"; }
# Under pipefail a `grep -q` that stops early can make the command before it die
# of SIGPIPE and the match read as a miss; every test below greps to /dev/null.
adb_sh() { "$ADB" shell "$@" 2>&1 | tr -d '\r'; }

wait_for() {
    local deadline=$((SECONDS + $1))
    shift
    while true; do
        "$@" && return 0
        ((SECONDS >= deadline)) && return 1
        sleep 3
    done
}

# [readings]

one_device() {
    local list n
    # Only the «serial<TAB>state» lines: a first run also prints the daemon's
    # «* daemon started successfully» before «List of devices attached».
    list=$("$ADB" devices 2>&1 | tr -d '\r' | awk -F'\t' 'NF >= 2')
    n=$(printf '%s\n' "$list" | sed '/^$/d' | wc -l)
    if ((n == 0)); then
        say "BLOCK  no tablet on the cable: a data cable, and USB debugging on (sheet step 4)"
        return 1
    fi
    if ((n > 1)); then
        say "BLOCK  $n devices on adb; leave only the tablet: $(printf '%s' "$list" | paste -sd';')"
        return 1
    fi
    if printf '%s\n' "$list" | grep 'unauthorized' > /dev/null; then
        say "BLOCK  the tablet has not allowed this laptop: allow USB debugging on its screen"
        return 1
    fi
    if ! printf '%s\n' "$list" | awk '$2 == "device"' | grep . > /dev/null; then
        say "BLOCK  adb sees the tablet as: $list"
        return 1
    fi
    return 0
}

prop() { adb_sh getprop "$1"; }
user_count() { adb_sh pm list users | grep -c 'UserInfo{'; }
account_count() { adb_sh dumpsys account | sed -n 's/^ *Accounts: \([0-9]*\).*/\1/p' | awk '{s += $1} END {print s + 0}'; }
owners() {
    local out
    out=$(adb_sh dpm list-owners)
    if printf '%s' "$out" | grep -iE 'unknown command|usage:' > /dev/null; then
        out=$(adb_sh dumpsys device_policy | grep -A2 -E 'Device Owner' | sed -n 's/.*admin=ComponentInfo{\([^}]*\)}.*/\1/p')
        echo "${out:-no owners}"
    else
        echo "${out:-no owners}"
    fi
}
wifi_mhz() {
    local f
    f=$(adb_sh cmd wifi status | sed -n 's/.*Frequency: \([0-9]*\)MHz.*/\1/p' | head -n 1)
    [[ -z "$f" ]] && f=$(adb_sh dumpsys wifi | grep -m1 'mWifiInfo' | sed -n 's/.*Frequency: \([0-9]*\)MHz.*/\1/p')
    echo "$f"
}
wifi_line() {
    local f
    f=$(wifi_mhz)
    if [[ -z "$f" ]]; then
        echo "WARN   Wi-Fi: not connected (sheet step 2)"
    elif ((f >= 4900)); then
        echo "PASS   Wi-Fi: $f MHz, the 5 GHz band"
    else
        echo "WARN   Wi-Fi: $f MHz, the 2.4 GHz band; the tables must be on 5 GHz"
    fi
}
lock_state() {
    local state
    state=$(adb_sh dumpsys activity activities | sed -n 's/.*mLockTaskModeState=\([A-Z_]*\).*/\1/p' | head -n 1)
    [[ -z "$state" ]] && state=$(adb_sh dumpsys activity | sed -n 's/.*mLockTaskModeState=\([A-Z_]*\).*/\1/p' | head -n 1)
    echo "${state:-unknown}"
}
locked() { [[ "$(lock_state)" == "LOCKED" ]]; }
in_front() { adb_sh dumpsys activity activities | grep -E 'ResumedActivity' | grep " $PKG/" > /dev/null; }
locked_in_front() { locked && in_front; }
home_is_ours() {
    adb_sh cmd package resolve-activity --brief -a android.intent.action.MAIN -c android.intent.category.HOME \
        | tail -n 1 | grep "^$PKG/" > /dev/null
}
installed_version() { adb_sh dumpsys package "$PKG" | sed -n 's/.*versionName=\([^ ]*\).*/\1/p' | head -n 1; }

# [check]

check() {
    say "== check $(date '+%d.%m.%Y %H:%M')  ->  $BENCH_OUT"
    one_device || return 2
    local blockers=0 users accounts own
    say "INFO   $(prop ro.product.manufacturer) $(prop ro.product.model), Android $(prop ro.build.version.release) (API $(prop ro.build.version.sdk)), build $(prop ro.build.display.id), patch $(prop ro.build.version.security_patch)"
    say "INFO   WebView: $(adb_sh dumpsys webviewupdate | sed -n 's/.*Current WebView package (name, version): *//p' | head -n 1)"
    if adb_sh pm path com.google.android.gms | grep '^package:' > /dev/null; then
        say "INFO   Google Play services present"
    else
        say "WARN   no Google Play services: QR setup (path A) may not be offered; use the cable"
    fi
    users=$(user_count)
    if [[ "$users" == "1" ]]; then
        say "PASS   one user on the tablet"
    else
        say "BLOCK  $users users on the tablet; dpm refuses with more than one. Remove the extra user (Settings, Users), or reset"
        blockers=$((blockers + 1))
    fi
    accounts=$(account_count)
    if [[ "$accounts" == "0" ]]; then
        say "PASS   no account on the tablet"
    else
        say "BLOCK  $accounts account(s) on the tablet; remove every one (Settings, Accounts), then check again"
        blockers=$((blockers + 1))
    fi
    own=$(owners)
    if printf '%s' "$own" | grep -i 'no owners' > /dev/null; then
        say "PASS   no Device Owner yet"
    elif printf '%s' "$own" | grep "$PKG" > /dev/null; then
        say "PASS   the shell is already Device Owner: $own"
    else
        say "BLOCK  another Device Owner: $own; clear it in that app first (Fully: its own «Remove device owner»)"
        blockers=$((blockers + 1))
    fi
    say "$(wifi_line)"
    say "INFO   battery saver: $(adb_sh settings get global low_power); OEM power packages: $(adb_sh pm list packages | sed -n 's/^package://p' | grep -iE 'power|battery|guard|doke|optimi|clean|freez' | paste -sd' ' | cut -c1-300)"
    adb_sh dumpsys webviewupdate > "$BENCH_OUT/dumpsys-webviewupdate.txt"
    adb_sh getprop > "$BENCH_OUT/getprop.txt"
    ((blockers == 0)) && return 0 || return 1
}

# [install]

do_install() {
    local apk="${1:-}" out rc
    if [[ -z "$apk" || ! -f "$apk" ]]; then
        echo "install needs the APK path, e.g. D:/prometheya-release/prometheya-kiosk.apk" >&2
        return 2
    fi
    check
    rc=$?
    if ((rc != 0)); then
        say "STOP   not installing: fix the BLOCK lines above and run install again"
        return "$rc"
    fi
    say "== install $apk"
    out=$("$ADB" install -r "$apk" 2>&1 | tr -d '\r')
    if ! printf '%s\n' "$out" | grep '^Success' > /dev/null; then
        say "FAIL   adb install: $(printf '%s\n' "$out" | tail -n 1)"
        say "       INSTALL_FAILED_UPDATE_INCOMPATIBLE = another signature is installed: «Зняти кіоск» first"
        return 1
    fi
    say "PASS   installed, version $(installed_version)"
    if ! owners | grep "$PKG" > /dev/null; then
        out=$(adb_sh dpm set-device-owner "$PKG/$ADMIN")
        if printf '%s' "$out" | grep 'Success' > /dev/null; then
            say "PASS   Device Owner: $PKG/$ADMIN"
        else
            say "FAIL   dpm set-device-owner: $out"
            return 1
        fi
    fi
    adb_sh am start -W -n "$PKG/$HOME_ACTIVITY" > "$BENCH_OUT/am-start.txt"
    if wait_for 60 locked_in_front && wait_for 30 home_is_ours; then
        say "PASS   the page in front, lock task $(lock_state), HOME is the shell (sheet step 5)"
    else
        say "FAIL   lock task $(lock_state); in front: $(in_front && echo yes || echo no); HOME: $(adb_sh cmd package resolve-activity --brief -a android.intent.action.MAIN -c android.intent.category.HOME | tail -n 1)"
        return 1
    fi
}

# [report]

report() {
    say "== report $(date '+%d.%m.%Y %H:%M')  ->  $BENCH_OUT"
    one_device || return 2
    local crashes anrs level ac usb status bucket
    "$ADB" logcat -d -v threadtime 2>&1 | tr -d '\r' > "$BENCH_OUT/logcat.txt"
    "$ADB" logcat -d -b crash 2>&1 | tr -d '\r' > "$BENCH_OUT/logcat-crash.txt"
    for d in battery power deviceidle wifi device_policy; do
        adb_sh dumpsys "$d" > "$BENCH_OUT/dumpsys-$d.txt"
    done
    crashes=$(grep -c "Process: $PKG," "$BENCH_OUT/logcat-crash.txt")
    anrs=$(grep -c "ANR in $PKG" "$BENCH_OUT/logcat.txt")
    if ((crashes == 0 && anrs == 0)); then
        say "PASS   no crash and no ANR of the shell in the logs on the tablet"
    else
        say "FAIL   $crashes crash(es), $anrs ANR(s) of the shell: logcat-crash.txt, logcat.txt"
    fi
    say "INFO   shell version $(installed_version); Device Owner: $(owners)"
    if locked_in_front; then
        say "PASS   the page in front, lock task LOCKED"
    else
        say "FAIL   lock task $(lock_state); in front: $(in_front && echo yes || echo no)"
    fi
    say "$(wifi_line)"
    level=$(sed -n 's/^ *level: \([0-9]*\).*/\1/p' "$BENCH_OUT/dumpsys-battery.txt" | head -n 1)
    ac=$(sed -n 's/^ *AC powered: \([a-z]*\).*/\1/p' "$BENCH_OUT/dumpsys-battery.txt" | head -n 1)
    usb=$(sed -n 's/^ *USB powered: \([a-z]*\).*/\1/p' "$BENCH_OUT/dumpsys-battery.txt" | head -n 1)
    status=$(sed -n 's/^ *status: \([0-9]*\).*/\1/p' "$BENCH_OUT/dumpsys-battery.txt" | head -n 1)
    # BatteryManager: 2 charging, 3 discharging, 4 not charging, 5 full.
    say "INFO   battery $level %, AC $ac, USB $usb, status $status (2 = charging, 5 = full)"
    bucket=$(adb_sh am get-standby-bucket "$PKG")
    # 5 exempted, 10 active; 40+ (rare, restricted) would starve the shell's alarms.
    say "INFO   standby bucket $bucket (5 exempted, 10 active); background: $(adb_sh cmd appops get "$PKG" RUN_ANY_IN_BACKGROUND | head -n 1)"
    if grep "$PKG" "$BENCH_OUT/dumpsys-deviceidle.txt" > /dev/null; then
        say "INFO   the shell is on the Doze allow-list"
    else
        say "INFO   the shell is not on the Doze allow-list"
    fi
}

case "${1:-}" in
    check) check ;;
    install) do_install "${2:-}" ;;
    report) report ;;
    *)
        sed -n '2,20p' "$0"
        exit 2
        ;;
esac
