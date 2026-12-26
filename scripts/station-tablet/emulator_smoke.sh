#!/usr/bin/env bash
# The emulator smoke of the tablet shell («Т-14e»), run by
# .github/workflows/kiosk-android.yml on a GitHub-hosted runner, one API level
# per job. What it proves and what only the bench can: docs/stations.md
# «The emulator smoke («Т-14e»)».
#
#   emulator_smoke.sh boot   makes the AVD and starts the emulator in the background
#   emulator_smoke.sh run    waits for the boot, starts the stub site, runs S1-S7,
#                            S10, S11, S9 and S8 last (it reads the whole run's logcat),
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
#   SMOKE_CUTS          how many times S9 cuts a retire short (3)
#
# Tools: avdmanager, apkanalyzer (cmdline-tools), emulator, adb -- the SDK's own.
# S1-S8 touch nothing: no tap, no key, no swipe once the shell runs, so every wake
# and every relock there is the shell's own doing. S10 presses Home in the open window,
# S11 taps the corner, and S9 holds the retire card's button, as the person at the
# tablet does.

set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
STUB="$HERE/smoke_stub.py"
ADB="$ANDROID_HOME/platform-tools/adb"
TOOLS="$ANDROID_HOME/cmdline-tools/latest/bin"
AVD_NAME=smoke
SMOKE_CUTS="${SMOKE_CUTS:-3}"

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
# The activity in front, as Android writes it: com.android.launcher3/.uioverrides.QuickstepLauncher
front_now() {
    adb_sh dumpsys activity activities | grep 'ResumedActivity' \
        | sed -n 's/.* u[0-9]* \([^ ]*\/[^ }]*\).*/\1/p' | head -n 1
}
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

# A «not» is proved by an answer: silence from adb, or Android's own chooser, is no launcher.
adb_alive() { [[ "$(adb_sh echo up)" == "up" ]]; }
home_is_not_ours() {
    local home
    home=$(home_now)
    [[ "$home" == */* && "$home" != "$PKG"/* && "$home" != android/* ]]
}
# After «Зняти кіоск» on Android 14 the resolver still names the shell: copies of its HOME
# preference that no call of the owner's removes (OwnerCalls.kt). There the shell hands Home
# on, and the Home key is the check; from Android 15 both hold.
home_given_up() { ((SMOKE_API <= 34)) || home_is_not_ours; }
home_now() {
    adb_sh cmd package resolve-activity --brief -a android.intent.action.MAIN -c android.intent.category.HOME | tail -n 1
}
is_owner() { adb_sh dumpsys device_policy | grep "package=$PKG" > /dev/null; }
not_owner() { adb_alive && ! is_owner; }
unlocked() { [[ "$(lock_state)" == "NONE" ]]; }
not_in_front() { adb_alive && ! in_front; }
locked_and_home() { locked_in_front && home_is_ours; }
# location_shut: `no_config_location` is in force, read as S7 reads its list.
location_shut() {
    adb_sh dumpsys device_policy > "$SMOKE_OUT/dumpsys-device_policy-now.txt"
    adb_sh dumpsys user > "$SMOKE_OUT/dumpsys-user-now.txt"
    echo no_config_location > "$SMOKE_OUT/one-restriction.txt"
    python3 "$STUB" restrictions "$SMOKE_OUT/one-restriction.txt" \
        "$SMOKE_OUT/dumpsys-device_policy-now.txt" "$SMOKE_OUT/dumpsys-user-now.txt" > /dev/null
}
location_open() { adb_alive && ! location_shut; }
location_mode() { adb_sh settings get secure location_mode; }
place_granted() { adb_sh dumpsys package "$PKG" | grep 'ACCESS_FINE_LOCATION: granted=true' > /dev/null; }
place_not_granted() {
    adb_sh dumpsys package "$PKG" | grep 'ACCESS_FINE_LOCATION: granted=false' > /dev/null && ! place_granted
}
# kill_shell: the process dies as it does when Android takes its memory back; `am
# force-stop` would drop its alarms too. The system images are userdebug: `su 0` works.
KILLED=""
killed_gone() { adb_alive && ! adb_sh pidof "$PKG" | grep -w "$KILLED" > /dev/null; }
kill_shell() {
    KILLED=$(adb_sh pidof "$PKG" | awk '{print $1}')
    [[ -n "$KILLED" ]] || return 1
    adb_sh su 0 kill -9 "$KILLED"
    log "killed the shell's process $KILLED"
    wait_for 15 killed_gone
}
# A start sent while Android still clears a killed process is handed to the dying screen and
# lost with it (run 27, API 34: 12 ms after the kill), so it is sent until the shell is in front.
started_again() {
    in_front && return 0
    adb_sh am start -W -n "$PKG/$HOME_ACTIVITY" > /dev/null
    in_front
}

# shell_story <since>: what the shell and Android's own starter said of it, from the smoke's
# clock <since> on, into the job's log: the artifact is not at hand where the log is.
shell_story() {
    log "the shell's own story since $1:"
    cat "$SMOKE_OUT"/logcat-*.txt | awk -v since="$1" '$2 >= since' \
        | grep -E "PrometheyaKiosk|(ActivityManager|LockTaskController|DevicePolicyManager).*$PKG|ActivityTaskManager: (START|Attempted|Force|Displayed)|LockTask" \
        | grep -v 'Changing user restriction no_[^c]' \
        | tail -n 70 | cut -c1-330 | sed 's/^/  | /'
}
device_clock() { adb_sh date +%H:%M:%S; }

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

CHECKS=(S1 S2 S3 S4 S5 S6 S7 S8 S9 S10 S11)
declare -A RESULT DETAIL
record() {
    RESULT[$1]=$2
    DETAIL[$1]=$3
    log "$1 $2 -- $3"
    local now
    now=$(stray_locks)
    STRAY+="$1 $((now - STRAY_SEEN)), "
    STRAY_SEEN=$now
}

# How many times so far the shell left a lock nobody permits (`leaveStrayLock`). Only a retire cut
# short may need that: s9 fails on one before its first cut, and the summary counts them by check.
STRAY="" STRAY_SEEN=0
stray_locks() { cat "$SMOKE_OUT"/logcat-*.txt | grep -c 'in a lock task nobody permits: leaving it'; }
NOT_PROVABLE=()

dump() { adb_sh dumpsys "$1" > "$SMOKE_OUT/dumpsys-$1-$2.txt"; }

# -- S1-S11 --------------------------------------------------------------------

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
    local served installed back version kept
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
    if home_is_ours; then kept="HOME still ours"; else kept=""; fi
    dump activity s6
    if [[ -n "$served" && -n "$installed" && -n "$after" && -n "$back" && -n "$version" && -n "$kept" ]]; then
        record S6 PASS "$served; $dark; $installed; $after; $back; $kept; $version"
    else
        record S6 FAIL "served: ${served:-$(reading served)}; $dark; installed: ${installed:-no, versionCode $(installed_code)}; ${kept:-HOME $(home_now)}; ${after:-after the update: $(wakefulness), lock $(lock_state)}; ${back:-back: $(wakefulness), lock $(lock_state)}; ${version:-$(reading version "$V2_CODE")}"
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

# «Т-14f» and P-234 A9, A11: «Відкрити планшет на 10 хвилин». The Home button leaves the
# shell and the location settings can be opened while the window is open; both are back at
# its end, also when the shell's process died inside it. HOME itself stays the shell's all
# along: a tablet restarted inside the window must come up with the shell and nothing else.
window_closed_again() { locked_and_home && location_shut; }
window_says() {
    echo "lock $(lock_state), HOME $(home_now), location settings $(location_shut && echo shut || echo open)"
}
LAUNCHER=""
launcher_open() { adb_sh dumpsys activity activities | grep -F " $LAUNCHER " > /dev/null; }
s10() {
    local bad="" since
    since=$(device_clock)
    control '{"command": "open_tablet", "minutes": 2}'
    wait_for 150 reading_quiet acked open_tablet 1 || bad+="the order was not taken: $(reading acked open_tablet 1); "
    wait_for 20 unlocked || bad+="lock task still $(lock_state) in the window; "
    home_is_ours || bad+="HOME given away in the window: $(home_now); "
    location_open || bad+="no_config_location still in force in the window; "
    adb_sh input keyevent KEYCODE_HOME > /dev/null
    wait_for 20 not_in_front || bad+="the Home key did not leave the shell; "
    sleep 2
    LAUNCHER=$(front_now)
    # So that its absence after the restart below says something.
    { [[ -n "$LAUNCHER" ]] && launcher_open; } || bad+="the launcher in front is not in Android's own list: $LAUNCHER; "
    adb_sh input keyevent KEYCODE_HOME > /dev/null
    sleep 4
    not_in_front || bad+="the Home key on the launcher came back to the shell; "
    wait_for 210 window_closed_again || bad+="after the window: $(window_says); "

    # The launcher the window opened is still there, behind the locked shell. A shell that died
    # must come back by itself, not leave Android's desktop: no start here.
    kill_shell || bad+="the locked shell's process was not killed; "
    sleep 3
    wait_for 60 locked_and_home || bad+="after the locked shell was killed: $(window_says), in front $(front_now); "

    control '{"command": "open_tablet", "minutes": 2}'
    if wait_for 150 reading_quiet acked open_tablet 2 && wait_for 20 unlocked && kill_shell; then
        sleep 1
        wait_for 30 started_again || bad+="the shell did not start again inside the window; "
        sleep 5
        wait_for 20 unlocked || bad+="the shell started again inside the window locked it; "
        adb_sh input keyevent KEYCODE_HOME > /dev/null
        wait_for 20 not_in_front || bad+="the Home key did not leave the shell started again inside the window; "
        wait_for 210 window_closed_again || bad+="after a window with a killed process: $(window_says); "
    else
        bad+="the second window did not open, or its process was not killed: $(window_says); "
    fi

    # Restarted with the launcher in front, as from the power menu. Its alarm dies with the
    # restart; the five minutes only have to outlast the way down.
    control '{"command": "open_tablet", "minutes": 5}'
    if wait_for 150 reading_quiet acked open_tablet 3 && wait_for 20 unlocked; then
        adb_sh input keyevent KEYCODE_HOME > /dev/null
        wait_for 20 not_in_front || bad+="the Home key did not leave the shell in the third window; "
        stop_logcat
        "$ADB" reboot
        wait_for 90 not_booted
        if wait_boot 600; then
            start_logcat 3
            wait_for 180 window_closed_again || bad+="after a restart inside the window: $(window_says); "
            launcher_open && bad+="after a restart inside the window Android opened $LAUNCHER; "
        else
            bad+="the emulator did not boot again after a restart inside the window; "
        fi
    else
        bad+="the third window did not open: $(window_says); "
    fi
    dump activity s10
    if [[ -z "$bad" ]]; then
        record S10 PASS "in the window: unlocked, HOME still ours, the Home key leads to $LAUNCHER, location settings open; after its end locked, in front, location settings shut; the locked shell killed after it comes back by itself; the same after a process killed inside it; after a restart inside it the shell alone came up, locked"
    else
        record S10 FAIL "$bad"
        shell_story "$since"
    fi
}

# words <name>: a sentence of the shell's, read from the app's own strings.
words() {
    sed -n "s/.*<string name=\"$1\">\(.*\)<\/string>.*/\1/p" \
        "$HERE/../../kiosk-android/app/src/main/res/values/strings.xml" | sed "s/\\\\'/'/g"
}
# on_screen <name>: that sentence is drawn now, and $BUTTON is its middle, «x y».
BUTTON=""
read_window() {
    adb_sh rm -f /data/local/tmp/window.xml
    adb_sh uiautomator dump /data/local/tmp/window.xml > /dev/null
    "$ADB" exec-out cat /data/local/tmp/window.xml > "$SMOKE_OUT/window.txt" 2> /dev/null
}
on_screen() {
    read_window
    BUTTON=$(python3 "$STUB" centre "$SMOKE_OUT/window.txt" "$(words "$1")")
}
# A «not» needs a window that was read: a dump that failed proves nothing.
not_on_screen() { ! on_screen "$1" && grep '<node' "$SMOKE_OUT/window.txt" > /dev/null; }

# A13-1: the service PIN over a page that loads without its server. The plant's page comes
# from its service worker, so there a lost server is no failed load and draws no card; here
# it comes from the browser's own cache (the stub's `keep_page` says why).
seven_taps() {
    local started
    started=$(date +%s%N)
    adb_sh 'for i in 1 2 3 4 5 6 7; do input tap 40 40; done' > /dev/null
    # The box's minute runs from here; the window's dump below may take ten seconds of it.
    TAPPED=$SECONDS
    log "seven taps in the corner took $((($(date +%s%N) - started) / 1000000)) ms"
    on_screen pin_title
}
# digit_reaches_page: the page has the focus back, so a scan lands in it and in no box.
digit_reaches_page() {
    local before
    before=$(reading typed 0 | tr -dc 0-9)
    adb_sh input keyevent KEYCODE_7 > /dev/null
    sleep 1
    reading_quiet typed "${before:-0}"
}
page_is_back() { not_on_screen pin_title && not_on_screen wifi_title && digit_reaches_page; }
# The PIN door as the shell keeps it: is the site's record there, and «<wrong tries> <locks>».
# No «0 0» without a file that was read.
SMOKE_PIN=482913
shell_prefs() { adb_sh su 0 cat "/data/user/0/$PKG/shared_prefs/kiosk.xml"; }
pin_stored() { shell_prefs | grep 'name="pin"' > /dev/null; }
pin_tries() {
    local kept name value said=""
    kept=$(shell_prefs)
    grep -q '<map' <<< "$kept" || { echo "unread"; return; }
    for name in pin_failures pin_level; do
        value=$(sed -n "s/.*name=\"$name\" value=\"\([0-9]*\)\".*/\1/p" <<< "$kept")
        said+="${value:-0} "
    done
    echo "${said% }"
}
pin_tries_are() { [[ "$(pin_tries)" == "$1" ]]; }
# press <name>: a finger on the button with that sentence, where it stands now.
press() {
    on_screen "$1" || return 1
    # $BUTTON is «x y».
    # shellcheck disable=SC2086
    adb_sh input tap $BUTTON > /dev/null
}
# The box over a page nobody asked for a PIN on: six scans change nothing, a finger with an
# empty field counts nothing, and a wrong PIN still counts. Both parts add to s11's own $bad:
# what they print is the smoke's log.
s11_scans() {
    adb_sh 'for i in 1 2 3 4 5 6; do input text 4820000123457; input keyevent KEYCODE_ENTER; done' > /dev/null
    sleep 3
    reading_quiet typed 0 && bad+="a digit typed into the PIN box reached the page; "
    on_screen pin_title || bad+="six scans closed the PIN box; "
    pin_tries_are "0 0" || bad+="six scans into the PIN box counted as tries: $(pin_tries); "
    not_on_screen pin_empty || bad+="a scan's Enter pressed the button; "
    press pin_cancel || bad+="no «Скасувати» on the PIN box; "
    wait_for 30 not_on_screen pin_title || bad+="«Скасувати» did not close the PIN box; "
    wait_for 20 digit_reaches_page || bad+="after «Скасувати» a scanner's digit does not reach the page; "

    wait_for 60 seven_taps || bad+="the PIN box did not open again; "
    press pin_open || bad+="no button to open the Wi-Fi card; "
    wait_for 20 on_screen pin_empty || bad+="an empty PIN got no answer; "
    pin_tries_are "0 0" || bad+="an empty PIN counted: $(pin_tries); "
    adb_sh input text 1111 > /dev/null
    press pin_open || bad+="no button to open the Wi-Fi card for a wrong PIN; "
    wait_for 40 pin_tries_are "1 0" || bad+="a wrong PIN did not count: $(pin_tries); "
}
# type_pin: the right PIN and a finger on the button; true when the Wi-Fi card is up.
type_pin() {
    adb_sh input text "$SMOKE_PIN" > /dev/null
    press pin_open || return 1
    wait_for 40 on_screen wifi_title
}
# dark_closes <title> <seconds>: a dark screen closes the box, so soon that it was not its own time.
dark_closes() {
    local since=$SECONDS
    adb_sh input keyevent KEYCODE_SLEEP > /dev/null
    wait_for 20 asleep || bad+="the screen did not go dark over $1; "
    sleep 2
    adb_sh input keyevent KEYCODE_WAKEUP > /dev/null
    wait_for 20 awake || bad+="the screen did not light again over $1; "
    wait_for 15 not_on_screen "$1" || bad+="a dark screen did not close the box of $1; "
    ((SECONDS - since < $2)) || bad+="the dark took $((SECONDS - since)) s, so $1 may have closed by its own time; "
    wait_for 20 digit_reaches_page || bad+="after the dark over $1 a scanner's digit does not reach the page; "
}
# Nobody's: the PIN box closes a minute after the last touch, the Wi-Fi card behind the right
# PIN after two, both when the screen goes dark, and the next scan reaches the page. A scan
# late in each box's time must not give it that time again: the deadlines are shorter than that.
s11_left_alone() {
    local opened
    opened=$SECONDS
    type_pin || bad+="the right PIN did not open the Wi-Fi card: $(pin_tries); "
    sleep $((opened + 100 > SECONDS ? opened + 100 - SECONDS : 0))
    on_screen wifi_title || bad+="the Wi-Fi card closed before its two minutes; "
    adb_sh input text 4820000123457 > /dev/null
    wait_for 60 page_is_back || bad+="the Wi-Fi card left alone did not give the page back; "

    wait_for 60 seven_taps || bad+="the PIN box did not open for its minute; "
    opened=$TAPPED
    sleep $((opened + 40 > SECONDS ? opened + 40 - SECONDS : 0))
    on_screen pin_title || bad+="the PIN box closed before its minute; "
    adb_sh input text 4820000123457 > /dev/null
    wait_for $((opened + 90 - SECONDS)) page_is_back || bad+="the PIN box left alone did not give the page back; "
    log "the PIN box left alone was closed, and a scan reached the page, $((SECONDS - opened)) s after the taps"

    wait_for 60 seven_taps || bad+="the PIN box did not open before the dark; "
    dark_closes pin_title 45
    wait_for 60 seven_taps || bad+="the PIN box did not open for the Wi-Fi card and the dark; "
    type_pin || bad+="the right PIN did not open the Wi-Fi card before the dark: $(pin_tries); "
    dark_closes wifi_title 60
}
# Android 14 answers «is this package permitted» from one of two lists, by a flag Google turns from
# afar. Turned under a kiosk that is on, the answer is no: the shell must set its rules again and
# keep its lock, not take itself for a stray one. Watched past two of its looks, then the flag goes back.
rules_set_again() { cat "$SMOKE_OUT"/logcat-*.txt | grep -c 'Android does not permit it: setting the rules again'; }
s11_told_no() {
    ((SMOKE_API == 34)) || return 0
    local flag="device_policy_manager enable_device_policy_engine" from looks=0 open=0
    adb_sh su 0 device_config put $flag false
    [[ "$(adb_sh su 0 device_config get $flag)" == false ]] || bad+="Android's flag did not turn; "
    from=$SECONDS
    while ((SECONDS - from < 65)); do
        looks=$((looks + 1))
        locked || open=$((open + 1))
        sleep 2
    done
    ((open == 0)) || bad+="told its own lock is not permitted, the kiosk was out of the lock task in $open of $looks looks; "
    adb_sh su 0 device_config delete $flag > /dev/null
    [[ "$(adb_sh su 0 device_config get $flag)" == null ]] || bad+="Android's flag did not go back; "
    sleep 35
    # Once, not at every look: each time Android 14 would keep one more copy of our HOME preference.
    (($(rules_set_again) == 1)) || bad+="the rules were set again $(rules_set_again)x, not once; "
    log "Android's flag turned for 65 s: locked in $((looks - open)) of $looks looks, the rules set again $(rules_set_again)x"
}

s11() {
    local bad="" since page_pid page_since
    since=$(device_clock)
    control "{\"keep_page\": true, \"pin\": \"$SMOKE_PIN\"}"
    kill_shell || bad+="the shell's process was not killed; "
    sleep 1
    wait_for 30 started_again || bad+="the shell did not start again; "
    if wait_for 90 reading_quiet kept; then
        wait_for 60 pin_stored || bad+="the site's PIN did not reach the shell; "
        pin_tries_are "0 0" || bad+="the PIN door was not fresh: $(pin_tries); "
        # For the page's first words and the cache's last byte.
        sleep 5
        control '{"down": true}'
        kill_shell || bad+="the shell's process was not killed a second time; "
        sleep 1
        wait_for 30 started_again || bad+="the shell did not start again without the server; "
        wait_for 60 reading_quiet offline || bad+="no page from the cache without the server: $(reading offline); "
        page_pid=$(adb_sh pidof "$PKG") page_since=$SECONDS
        wait_for 30 not_on_screen offline_title || bad+="the «no server» card is up, so this proves nothing of the corner; "
        if wait_for 60 seven_taps; then
            wait_for 10 not_on_screen offline_title || bad+="the PIN box over a loaded page speaks of a lost server; "
            s11_scans
            s11_left_alone
        else
            bad+="seven taps in the corner did not open the PIN box; "
        fi
        s11_told_no
        locked_in_front || bad+="lock task $(lock_state), in front: $(front_now); "
        # The kiosk on, one process, past two of the shell's own looks at its lock (every 30 s).
        page_since=$((SECONDS - page_since))
        ((page_since >= 65)) || bad+="only ${page_since} s with the kiosk on; "
        [[ -n "$page_pid" && "$(adb_sh pidof "$PKG")" == "$page_pid" ]] || bad+="not one process all along; "
        (($(stray_locks) == 0)) || bad+="the shell left the lock of a kiosk that is on; "
        control '{"down": false}'
    else
        bad+="the shell never loaded the page to keep: $(reading kept); "
    fi
    control '{"keep_page": false, "pin": null}'
    dump activity s11
    if [[ -z "$bad" ]]; then
        record S11 PASS "$(reading offline); seven taps in the corner opened the service PIN over it; six scans into it and an empty PIN counted nothing, a wrong PIN counted; «Скасувати», a minute alone, a dark screen, and two minutes alone on the Wi-Fi card each gave the page back, and a digit typed then reached it; one process and locked after ${page_since} s, a stray lock let go: 0x"
    else
        record S11 FAIL "$bad"
        shell_story "$since"
    fi
}

mark_file() { echo "/data/user_de/0/$PKG/shared_prefs/kiosk_device.xml"; }
mark_gone() {
    local kept
    kept=$(adb_sh su 0 cat "$(mark_file)")
    grep -q '<map' <<< "$kept" && ! grep -q 'name="retiring" value="true"' <<< "$kept"
}

# Android takes the admin away a moment after the ownership, and refuses a new owner until then.
enrolled_again() {
    local said
    said=$(adb_sh dpm set-device-owner "$PKG/$ADMIN")
    is_owner || return 1
    log "dpm again: $(tail -n 1 <<< "$said")"
}

# cut_retire N: «Зняти кіоск» killed after its first step, and the next start finishes it. Several
# times, because Android locks a fresh start and reports it a moment later: run 40 lost that race
# once and stayed locked with no owner. Adds to s9's `bad`; false when the next one makes no sense.
cut_retire() {
    local at="cut $1: "
    wait_for 60 enrolled_again || bad+="${at}dpm set-device-owner refused for a minute; "
    adb_sh am start -W -n "$PKG/$HOME_ACTIVITY" > /dev/null
    if ! wait_for 60 locked_and_home; then
        bad+="${at}the shell did not lock again (owner: $(is_owner && echo yes || echo no)); "
        return 1
    fi
    # The state a kill after the first step leaves: the mark, everything else in force.
    {
        echo "f=$(mark_file)"
        echo "t=/data/local/tmp/kiosk_device.xml"
        echo "grep -v 'name=\"retiring\"' \"\$f\" | sed 's#</map>#<boolean name=\"retiring\" value=\"true\" /></map>#' > \$t"
        echo "grep -q retiring \$t || exit 1"
        echo "cat \$t > \"\$f\""
        echo "kill -9 \$(pidof $PKG)"
    } > "$SMOKE_OUT/cut-retire.txt"
    "$ADB" push "$SMOKE_OUT/cut-retire.txt" /data/local/tmp/cut-retire.sh > /dev/null 2>&1
    log "the ${at}$(adb_sh 'su 0 sh /data/local/tmp/cut-retire.sh; echo status $?')"
    adb_sh am start -W -n "$PKG/$HOME_ACTIVITY" | sed 's/^/  am: /'
    local before="$bad"
    wait_for 60 not_owner || bad+="${at}a retire cut short was not finished by the next start; "
    wait_for 20 mark_gone || bad+="${at}the mark of the retire is still there; "
    # A look at once would pass on a lock Android has yet to report; the shell's own two looks
    # come a second after the retire and every 30 s.
    sleep 3
    wait_for 40 unlocked || bad+="${at}lock task $(lock_state); "
    wait_for 20 home_given_up || bad+="${at}HOME still ours; "
    adb_sh input keyevent KEYCODE_HOME > /dev/null
    wait_for 20 not_in_front || bad+="${at}the Home key did not leave the shell; "
    # The left process ends by itself within two minutes and would do so inside the next cut.
    adb_sh "su 0 kill -9 \$(pidof $PKG)" > /dev/null
    [[ "$bad" == "$before" ]]
}

# P-234 A2: «Зняти кіоск». First by the hand on the card, whole; then with the process
# killed right after the mark was written, and the next start must finish it.
s9() {
    local bad="" since
    since=$(device_clock)
    place_granted || bad+="the location permission was not held before the retire; "
    [[ "$(location_mode)" != "0" ]] || bad+="location was off before the retire; "
    control '{"command": "retire_kiosk"}'
    if wait_for 180 on_screen retire_hold; then
        # $BUTTON is «x y»: a swipe from the point to itself is a hold.
        # shellcheck disable=SC2086
        adb_sh input swipe $BUTTON $BUTTON 3800 > /dev/null
    else
        bad+="the retire card was not found on the screen; "
    fi
    wait_for 60 reading_quiet acked retire_kiosk 1 || bad+="no ack «done»: $(reading acked retire_kiosk 1); "
    wait_for 30 not_owner || bad+="still the device owner; "
    wait_for 20 unlocked || bad+="lock task still $(lock_state); "
    wait_for 20 home_given_up || bad+="HOME still ours; "
    [[ "$(location_mode)" == "0" ]] || bad+="location still on ($(location_mode)); "
    log "the permission while the shell is in front: $(place_granted && echo held || echo gone)"
    # As a person does it: Home, and nothing of the shell is left running. No force-stop.
    adb_sh input keyevent KEYCODE_HOME > /dev/null
    wait_for 20 not_in_front || bad+="the Home key did not leave the retired shell; "
    wait_for 120 place_not_granted || bad+="ACCESS_FINE_LOCATION still granted two minutes after the shell was left; "
    log "after Home: the process $(adb_sh pidof "$PKG" | grep . || echo ended)"
    dump package s9

    # Everything until here ran with the kiosk on, in a door, or whole in its retire.
    (($(stray_locks) == 0)) || bad+="the shell left its lock $(stray_locks)x before any retire was cut short; "
    local cut
    for ((cut = 1; cut <= SMOKE_CUTS; cut++)); do cut_retire "$cut" || break; done
    cat "$SMOKE_OUT"/logcat-*.txt | grep 'an unfinished retire: still the owner false' > /dev/null \
        || bad+="logcat has no word of the unfinished retire; "
    dump activity s9
    if [[ -z "$bad" ]]; then
        record S9 PASS "retired by the hold: no device owner, HOME $(home_now), location off, the permission gone once the process ended; a retire cut short by a kill was finished by the next start, $SMOKE_CUTS of $SMOKE_CUTS, unlocked each time (a stray lock let go: $(stray_locks)x, before the cuts 0x)"
    else
        record S9 FAIL "$bad"
        shell_story "$since"
    fi
}

# One crash is not the shell's and is let through once a run, printed: Android starting HOME
# with the old APK's path while the update replaces it (smoke_stub.py, replaced_home_race).
# S6 has read the version and HOME from the device itself, so it must have passed.
s8() {
    local found race
    stop_logcat
    "$ADB" logcat -d -b crash > "$SMOKE_OUT/logcat-crash.txt" 2>&1
    found=$(python3 "$STUB" crashes "$PKG" "$SMOKE_OUT"/logcat-*.txt)
    if [[ -z "$found" ]]; then
        record S8 PASS "no FATAL EXCEPTION and no ANR for $PKG in $(cat "$SMOKE_OUT"/logcat-*.txt | wc -l) logcat lines"
    else
        if race=$(python3 "$STUB" race "$PKG" "$SMOKE_OUT"/logcat-*.txt) && [[ "${RESULT[S6]:-}" == "PASS" ]]; then
            record S8 PASS "$race"
        else
            record S8 FAIL "$(echo "$found" | head -n 3 | paste -sd';'); $race"
        fi
        log "the crash, whole:"
        python3 "$STUB" crashes --story "$PKG" "$SMOKE_OUT"/logcat-*.txt | head -n 200 | sed 's/^/  /'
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
    # The window before the retire: after S9 there is no kiosk left. S8 reads it all.
    s10
    s11
    s9
    s8

    NOT_PROVABLE+=("S1: QR provisioning (the Android 12+ admin-integrated flow) needs a factory-reset device and a camera; the smoke makes the owner with dpm, the bench by QR")
    NOT_PROVABLE+=("S3: a scanner present -- the emulator has no USB HID scanner, so only the flag's delivery is proved (present=false)")
    NOT_PROVABLE+=("S3: a real access point's id, and which way saw a new one -- the emulator's Wi-Fi is one simulated point; the bench carries a tablet between two units")
    NOT_PROVABLE+=("S4: the panel's own darkness and the power key -- the emulator reports wakefulness, not a backlight; the bench looks at the glass")

    save_state
    kill "$STUB_PID" 2> /dev/null

    local failed=0 check
    {
        echo "### Emulator smoke, API $SMOKE_API"
        echo ""
        echo "| Check | Result | What it saw |"
        echo "|---|---|---|"
        for check in "${CHECKS[@]}"; do
            echo "| $check | ${RESULT[$check]:-FAIL} | ${DETAIL[$check]:-not run} |"
        done
        echo ""
        echo "Stray locks let go, by check: ${STRAY%, }"
        echo ""
        for line in "${NOT_PROVABLE[@]}"; do echo "NOT PROVABLE HERE: $line"; echo ""; done
    } > "$SMOKE_OUT/summary.md"
    [[ -n "${GITHUB_STEP_SUMMARY:-}" ]] && cat "$SMOKE_OUT/summary.md" >> "$GITHUB_STEP_SUMMARY"

    echo ""
    echo "API $SMOKE_API"
    for check in "${CHECKS[@]}"; do
        printf '%s %s  %s\n' "$check" "${RESULT[$check]:-FAIL}" "${DETAIL[$check]:-not run}"
        [[ "${RESULT[$check]:-FAIL}" == "PASS" ]] || failed=1
    done
    echo "stray locks let go, by check: ${STRAY%, }"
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
