#!/usr/bin/env bash
# The emulator smoke of the tablet shell («Т-14e»), run by
# .github/workflows/kiosk-android.yml on a GitHub-hosted runner, one API level
# per job. What it proves and what only the bench can: docs/stations.md
# «The emulator smoke («Т-14e»)».
#
#   emulator_smoke.sh boot   makes the AVD and starts the emulator in the background
#   emulator_smoke.sh run    waits for the boot, starts the stub site, runs S1-S8,
#                            prints PASS or FAIL per check and exits 1 on any FAIL
#
# Environment (all required):
#   SMOKE_API           the API level of the system image (34, 35)
#   SMOKE_PORT          the stub's port; both APKs were built with
#                       -PkioskOrigin=http://10.0.2.2:$SMOKE_PORT
#   SMOKE_OUT           a directory for logcat, the stub's log and the dumps
#   SMOKE_EMULATOR      the pinned emulator binary
#   SMOKE_APK_V1        the debug APK installed first
#   SMOKE_APK_V2        the same build with a higher versionCode, offered as the update
#   SMOKE_RESTRICTIONS  Restrictions.always(<sdk>, release = false), one per line
#
# Tools: avdmanager, apkanalyzer (cmdline-tools), emulator, adb -- the SDK's own.
# Nothing touches the screen: no tap, no key, no swipe once the shell runs, so
# every wake and every relock below is the shell's own doing.

set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
STUB="$HERE/smoke_stub.py"
ADB="$ANDROID_HOME/platform-tools/adb"
TOOLS="$ANDROID_HOME/cmdline-tools/latest/bin"
AVD_NAME=smoke

# Under pipefail a `grep -q` that stops at its first match leaves the command
# before it writing into a closed pipe (SIGPIPE, status 141) and the match reads
# as a miss; every pipeline below ends in a plain `grep ... > /dev/null`.
log() { printf '[smoke %s] %s\n' "$(date -u +%H:%M:%S)" "$*"; }

adb_sh() { "$ADB" shell "$@" 2>&1 | tr -d '\r'; }

# wait_for <seconds> <command...>: true as soon as the command is, false at the deadline.
wait_for() {
    local deadline=$((SECONDS + $1))
    shift
    while true; do
        "$@" && return 0
        ((SECONDS >= deadline)) && return 1
        sleep 3
    done
}

# -- boot ---------------------------------------------------------------------

boot() {
    export ANDROID_SDK_ROOT="$ANDROID_HOME"
    export ANDROID_AVD_HOME="${ANDROID_AVD_HOME:-$HOME/.android/avd}"
    mkdir -p "$ANDROID_AVD_HOME" "$SMOKE_OUT"
    local image="system-images;android-${SMOKE_API};default;x86_64"
    local config="$ANDROID_AVD_HOME/$AVD_NAME.avd/config.ini"
    if echo no | "$TOOLS/avdmanager" create avd --force -n "$AVD_NAME" -k "$image" > "$SMOKE_OUT/avdmanager.txt" 2>&1; then
        log "AVD made by avdmanager from $image"
    else
        # The usual road on CI: avdmanager refuses with «"emulator" package must
        # be installed!», as the emulator is the pinned zip outside the SDK, not
        # an sdkmanager package. The AVD is just these two files.
        log "avdmanager refused (see avdmanager.txt); writing the AVD by hand"
        mkdir -p "$ANDROID_AVD_HOME/$AVD_NAME.avd"
        printf 'avd.ini.encoding=UTF-8\npath=%s\ntarget=android-%s\n' \
            "$ANDROID_AVD_HOME/$AVD_NAME.avd" "$SMOKE_API" > "$ANDROID_AVD_HOME/$AVD_NAME.ini"
        printf '%s\n' \
            "abi.type=x86_64" "hw.cpu.arch=x86_64" "tag.id=default" \
            "image.sysdir.1=system-images/android-${SMOKE_API}/default/x86_64/" > "$config"
    fi
    # A landscape tablet-sized screen, small enough for the software renderer.
    printf '%s\n' \
        "hw.lcd.width=1280" "hw.lcd.height=800" "hw.lcd.density=213" \
        "hw.ramSize=3072" "disk.dataPartition.size=4G" "hw.keyboard=yes" \
        "hw.gpu.enabled=yes" "hw.gpu.mode=swiftshader_indirect" >> "$config"
    nohup "$SMOKE_EMULATOR" -avd "$AVD_NAME" -no-window -no-audio -no-boot-anim -no-snapshot \
        -gpu swiftshader_indirect -camera-back none -camera-front none \
        > "$SMOKE_OUT/emulator.txt" 2>&1 &
    echo $! > "$SMOKE_OUT/emulator.pid"
    log "emulator started, pid $(cat "$SMOKE_OUT/emulator.pid")"
}

# -- the pieces of a run --------------------------------------------------------

booted() { [[ "$(adb_sh getprop sys.boot_completed)" == "1" ]]; }
not_booted() { ! booted; }

wait_boot() {
    local deadline=$((SECONDS + $1))
    timeout "$1" "$ADB" wait-for-device || return 1
    until booted; do
        ((SECONDS >= deadline)) && return 1
        sleep 3
    done
    until adb_sh pm path android | grep '^package:' > /dev/null; do
        ((SECONDS >= deadline)) && return 1
        sleep 2
    done
    return 0
}

LOGCAT_PID=""
start_logcat() {
    "$ADB" logcat -v threadtime > "$SMOKE_OUT/logcat-$1.txt" 2>&1 &
    LOGCAT_PID=$!
}
stop_logcat() {
    if [[ -n "$LOGCAT_PID" ]]; then
        kill "$LOGCAT_PID" 2> /dev/null
        wait "$LOGCAT_PID" 2> /dev/null
        LOGCAT_PID=""
    fi
}

STUB_PID=""
STATE="$SMOKE_OUT/stub-state.json"
stub_url() { echo "http://127.0.0.1:$SMOKE_PORT$1"; }
save_state() { curl -fsS "$(stub_url /smoke/state)" > "$STATE.part" && mv "$STATE.part" "$STATE"; }
control() { curl -fsS -X POST -H 'Content-Type: application/json' -d "$1" "$(stub_url /smoke/control)" > /dev/null; }
# reading <name> [args]: one of smoke_stub.py's readings of the stub's state now.
reading() {
    local name=$1
    shift
    save_state || return 1
    python3 "$STUB" read "$name" "$STATE" "$@"
}
reading_quiet() { reading "$@" > /dev/null; }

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
wakefulness() { adb_sh dumpsys power | sed -n 's/^ *mWakefulness=\([A-Za-z]*\).*/\1/p' | head -n 1; }
awake() { [[ "$(wakefulness)" == "Awake" ]]; }
asleep() { local w; w=$(wakefulness); [[ -n "$w" && "$w" != "Awake" ]]; }
awake_locked_in_front() { awake && locked && in_front; }
installed_code() { adb_sh dumpsys package "$PKG" | sed -n 's/.*versionCode=\([0-9]*\).*/\1/p' | head -n 1; }
has_code() { [[ "$(installed_code)" == "$1" ]]; }

# manifest <apk> <what>: read from the APK itself, never from a copy of the manifest.
manifest() {
    "$TOOLS/apkanalyzer" manifest print "$1" | python3 -c '
import sys, xml.etree.ElementTree as ET
A = "{http://schemas.android.com/apk/res/android}"
root = ET.fromstring(sys.stdin.read())
pkg = root.get("package")
def full(name):
    return pkg + name if name.startswith(".") else name
what = sys.argv[1]
if what == "package":
    print(pkg)
elif what == "admin":
    for r in root.iter("receiver"):
        if r.get(A + "permission") == "android.permission.BIND_DEVICE_ADMIN":
            print(full(r.get(A + "name"))); break
elif what == "home":
    for a in root.iter("activity"):
        cats = [c.get(A + "name") for c in a.iter("category")]
        if "android.intent.category.HOME" in cats:
            print(full(a.get(A + "name"))); break
elif what == "version":
    print(root.get(A + "versionCode"))
' "$2"
}

declare -A RESULT DETAIL
record() {
    RESULT[$1]=$2
    DETAIL[$1]=$3
    log "$1 $2 -- $3"
}
NOT_PROVABLE=()

dump() { adb_sh dumpsys "$1" > "$SMOKE_OUT/dumpsys-$1-$2.txt"; }

# -- S1-S8 ---------------------------------------------------------------------

s1() {
    local out
    out=$("$ADB" install -r "$SMOKE_APK_V1" 2>&1)
    log "adb install: $(echo "$out" | tail -n 1)"
    if ! grep -q '^Success' <<< "$out"; then
        record S1 FAIL "the debug APK did not install: $(echo "$out" | tail -n 1)"
        return
    fi
    if [[ -z "$ADMIN" ]]; then
        record S1 FAIL "the APK's manifest names no BIND_DEVICE_ADMIN receiver"
        return
    fi
    out=$(adb_sh dpm set-device-owner "$PKG/$ADMIN")
    log "dpm: $out"
    if grep -q 'Success' <<< "$out" && adb_sh dumpsys device_policy | grep "package=$PKG" > /dev/null; then
        record S1 PASS "installed; dpm set-device-owner accepted $PKG/$ADMIN"
    else
        record S1 FAIL "dpm set-device-owner refused $PKG/$ADMIN: $out"
    fi
}

s2() {
    adb_sh am start -W -n "$PKG/$HOME_ACTIVITY" | sed 's/^/  am: /'
    if wait_for 60 locked_in_front && wait_for 30 home_is_ours; then
        record S2 PASS "lock task $(lock_state), $HOME_ACTIVITY resumed and the HOME activity"
    else
        record S2 FAIL "lock task $(lock_state); in front: $(in_front && echo yes || echo no); HOME: $(adb_sh cmd package resolve-activity --brief -a android.intent.action.MAIN -c android.intent.category.HOME | tail -n 1)"
    fi
    dump activity s2
}

s3() {
    local fields gate refusals post
    if wait_for 120 reading_quiet table; then
        fields="$(reading table)"
    else
        fields=""
    fi
    # The page asks for the two probes on its next beats; give the gate its time.
    wait_for 60 reading_quiet gate
    sleep 10
    gate="$(reading gate)"
    local gate_ok=$?
    refusals=$(cat "$SMOKE_OUT"/logcat-*.txt | grep -cE '(navigation|main-frame load) refused: .*10\.0\.2\.2/panel')
    post=$(cat "$SMOKE_OUT"/logcat-*.txt | grep -cE 'main-frame load refused: POST .*10\.0\.2\.2/panel')
    if [[ -z "$fields" ]]; then
        record S3 FAIL "the stub got no table reading: $(reading table)"
    elif ((gate_ok != 0)); then
        record S3 FAIL "$fields; load gate: $gate"
    elif ((refusals < 2 || post < 1)); then
        record S3 FAIL "$fields; $gate, but logcat shows $refusals refusals of /panel ($post of the POST)"
    else
        record S3 PASS "$fields; $gate; logcat: $refusals refusals ($post of the POST)"
    fi
}

s4() {
    local off on
    control '{"screen": "off"}'
    if wait_for 60 asleep; then off="off: $(wakefulness)"; else off=""; fi
    control '{"screen": "on"}'
    if wait_for 60 awake_locked_in_front; then on="on: Awake, locked, in front"; else on=""; fi
    dump power s4
    if [[ -n "$off" && -n "$on" ]]; then
        record S4 PASS "$off; $on"
    else
        record S4 FAIL "${off:-off: still $(wakefulness) after 60 s}; ${on:-on: $(wakefulness), lock $(lock_state)}"
    fi
}

s5() {
    stop_logcat
    "$ADB" reboot
    # The device must go down first, or the wait below sees the old boot.
    wait_for 90 not_booted
    if ! wait_boot 600; then
        record S5 FAIL "the emulator did not boot again within 10 minutes"
        return
    fi
    start_logcat 2
    if wait_for 180 locked_in_front; then
        record S5 PASS "after adb reboot, with no touch: lock task $(lock_state), the shell in front"
    else
        record S5 FAIL "after adb reboot: lock task $(lock_state); in front: $(in_front && echo yes || echo no)"
    fi
    dump activity s5
}

s6() {
    local served installed back version
    control "{\"offer_apk\": \"$SMOKE_APK_V2\", \"offer_version\": $V2_CODE}"
    # The beat's shell_mark moves; the page carries it; the shell asks its own route.
    if wait_for 150 reading_quiet served; then served="$(reading served)"; else served=""; fi
    control '{"screen": "off"}'
    local dark
    if wait_for 60 asleep; then dark="went dark"; else dark="still $(wakefulness) under «off»"; fi
    # It installs only in the dark; the package manager says when.
    if wait_for 240 has_code "$V2_CODE"; then installed="versionCode $V2_CODE installed"; else installed=""; fi
    # The new version's start lights the screen (setTurnScreenOn); with the plan
    # still «off» the shell must put it out again itself -- a night update may
    # not leave the tablet lit.
    local after=""
    if [[ -n "$installed" ]] && wait_for 60 locked_in_front && wait_for 60 asleep; then
        after="dark again after the update: $(wakefulness)"
    fi
    control '{"screen": "on"}'
    if wait_for 120 awake_locked_in_front; then back="back: Awake, locked, in front"; else back=""; fi
    if wait_for 60 reading_quiet version "$V2_CODE"; then version="$(reading version "$V2_CODE")"; else version=""; fi
    dump activity s6
    if [[ -n "$served" && -n "$installed" && -n "$after" && -n "$back" && -n "$version" ]]; then
        record S6 PASS "$served; $dark; $installed; $after; $back; $version"
    else
        record S6 FAIL "served: ${served:-$(reading served)}; $dark; installed: ${installed:-no, versionCode $(installed_code)}; ${after:-after the update: $(wakefulness), lock $(lock_state)}; ${back:-back: $(wakefulness), lock $(lock_state)}; ${version:-$(reading version "$V2_CODE")}"
    fi
}

# Android 14's policy engine keeps the owner's restrictions in UserManager, so
# `dumpsys device_policy` alone says `userRestrictions: null`; smoke_stub.py
# reads both dumps (restriction_reading).
s7() {
    local detail
    adb_sh dumpsys device_policy > "$SMOKE_OUT/dumpsys-device_policy-s7.txt"
    adb_sh dumpsys user > "$SMOKE_OUT/dumpsys-user-s7.txt"
    if detail=$(python3 "$STUB" restrictions "$SMOKE_RESTRICTIONS" \
        "$SMOKE_OUT/dumpsys-device_policy-s7.txt" "$SMOKE_OUT/dumpsys-user-s7.txt"); then
        record S7 PASS "Restrictions.always($SMOKE_API, release = false): $detail"
    else
        record S7 FAIL "Restrictions.always($SMOKE_API, release = false): $detail"
    fi
}

s8() {
    local found
    stop_logcat
    "$ADB" logcat -d -b crash > "$SMOKE_OUT/logcat-crash.txt" 2>&1
    found=$(python3 "$STUB" crashes "$PKG" "$SMOKE_OUT"/logcat-*.txt)
    if [[ -z "$found" ]]; then
        record S8 PASS "no FATAL EXCEPTION and no ANR for $PKG in $(cat "$SMOKE_OUT"/logcat-*.txt | wc -l) logcat lines"
    else
        record S8 FAIL "$(echo "$found" | head -n 3 | paste -sd';')"
    fi
}

# -- run ------------------------------------------------------------------------

run() {
    mkdir -p "$SMOKE_OUT"
    PKG=$(manifest "$SMOKE_APK_V1" package)
    ADMIN=$(manifest "$SMOKE_APK_V1" admin)
    HOME_ACTIVITY=$(manifest "$SMOKE_APK_V1" home)
    V1_CODE=$(manifest "$SMOKE_APK_V1" version)
    V2_CODE=$(manifest "$SMOKE_APK_V2" version)
    log "package $PKG, admin $ADMIN, home $HOME_ACTIVITY, versionCode $V1_CODE then $V2_CODE"

    python3 "$STUB" serve --port "$SMOKE_PORT" --log "$SMOKE_OUT/stub-log.txt" > "$SMOKE_OUT/stub-stdout.txt" 2>&1 &
    STUB_PID=$!
    wait_for 30 save_state || { log "the stub did not start"; cat "$SMOKE_OUT/stub-stdout.txt"; exit 1; }

    log "waiting for the boot"
    if ! wait_boot 600; then
        log "the emulator did not boot within 10 minutes"
        tail -n 50 "$SMOKE_OUT/emulator.txt"
        exit 1
    fi
    start_logcat 1
    log "booted: $(adb_sh getprop ro.build.fingerprint)"
    adb_sh dumpsys webviewupdate | grep -iE 'current webview package|valid package' | sed 's/^/  /'
    # Before the shell exists: the screen on and the stock keyguard away, so the
    # shell's first start owes nothing to a wake of its own.
    adb_sh input keyevent KEYCODE_WAKEUP > /dev/null
    adb_sh wm dismiss-keyguard > /dev/null

    s1
    s2
    s3
    s4
    s5
    s6
    s7
    s8

    NOT_PROVABLE+=("S1: QR provisioning (the Android 12+ admin-integrated flow) needs a factory-reset device and a camera; the smoke makes the owner with dpm, the bench by QR")
    NOT_PROVABLE+=("S3: a scanner present -- the emulator has no USB HID scanner, so only the flag's delivery is proved (present=false)")
    NOT_PROVABLE+=("S4: the panel's own darkness and the power key -- the emulator reports wakefulness, not a backlight; the bench looks at the glass")

    save_state
    kill "$STUB_PID" 2> /dev/null

    local failed=0 check
    {
        echo "### Emulator smoke, API $SMOKE_API"
        echo ""
        echo "| Check | Result | What it saw |"
        echo "|---|---|---|"
        for check in S1 S2 S3 S4 S5 S6 S7 S8; do
            echo "| $check | ${RESULT[$check]:-FAIL} | ${DETAIL[$check]:-not run} |"
        done
        echo ""
        for line in "${NOT_PROVABLE[@]}"; do echo "NOT PROVABLE HERE: $line"; echo ""; done
    } > "$SMOKE_OUT/summary.md"
    [[ -n "${GITHUB_STEP_SUMMARY:-}" ]] && cat "$SMOKE_OUT/summary.md" >> "$GITHUB_STEP_SUMMARY"

    echo ""
    echo "API $SMOKE_API"
    for check in S1 S2 S3 S4 S5 S6 S7 S8; do
        printf '%s %s  %s\n' "$check" "${RESULT[$check]:-FAIL}" "${DETAIL[$check]:-not run}"
        [[ "${RESULT[$check]:-FAIL}" == "PASS" ]] || failed=1
    done
    for line in "${NOT_PROVABLE[@]}"; do echo "NOT PROVABLE HERE: $line"; done
    exit "$failed"
}

case "${1:-}" in
    boot) boot ;;
    run) run ;;
    *)
        echo "usage: $0 boot|run" >&2
        exit 2
        ;;
esac
