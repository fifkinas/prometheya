#!/bin/bash
# touch-egalax.sh -- the eGalax touch controller reaches X once, not three
# times (item «СК-16», 28.10.2026; install.md section 7d says why and how).
#
#     sudo touch-egalax               the fix, proved by a tap test at the screen
#     touch-egalax --dry-run          print what the fix would do; changes nothing
#     touch-egalax --status           nodes, drivers, udev tags, the Xorg lines
#     sudo touch-egalax --calibrate   xinput-calibrator, its snippet into xorg.conf.d
#     sudo touch-egalax --revert      back to usbhid as it came: both files removed
#
# setup.sh installs it as /usr/local/sbin/touch-egalax, and takes the modprobe
# file from it (--print-modprobe), so the two never disagree. On a PC without the
# controller every mode says so and exits 0, so it is safe to run anywhere.
#
# The controller (USB 0eef:0001, D-WAV «Titan6001», a resistive panel) has one
# HID interface whose report descriptor carries two collections: a touch
# screen, and a mouse that emulates it. usbhid splits that into three input
# nodes (HID_QUIRK_MULTI_INPUT); X takes two of them -- the touchscreen and an
# absolute mouse -- so every finger reaches Chromium twice, and a mouse event
# that lands inside a touch sequence cancels the gesture: missed taps, doubled
# clicks, the lag reported at a1_0.
#
# Route A, tried first: the kernel's own driver, usbtouchscreen, one node.
# Its id table lists 0eef:0001 on a HID-class interface as IGNORED
# (driver_info 0, "handled by usbhid", Linux 6.12 usbtouchscreen.c), so a
# plain bind answers ENODEV. A dynamic id that borrows the driver data of the
# eGalax entry 3823:0001 is what binds it. Whether this firmware then speaks
# the eGalax protocol is what the tap test finds out.
# Route B, when A counts fewer than three taps: usbhid keeps the controller,
# and a udev rule tells libinput to ignore every node but the touchscreen.
#
# Never a reboot, never a restart of LightDM or the kiosk: X takes the new
# node by hotplug, and Chromium needs no restart.
set -euo pipefail
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
umask 022

VID=0eef
PID=0001
# new_id fields: vendor product interface-class ref-vendor ref-product
DYNID='0eef 0001 3 3823 0001'
MODPROBE_CONF=/etc/modprobe.d/egalax-touch.conf
UDEV_RULE=/etc/udev/rules.d/71-egalax-touch.rules
CALIB_CONF=/etc/X11/xorg.conf.d/99-calibration.conf
XORG_LOG=/var/log/Xorg.0.log
USBHID=/sys/bus/usb/drivers/usbhid
USBTOUCH=/sys/bus/usb/drivers/usbtouchscreen
TAP_SECONDS=12
TAP_PASS=3

MODE=fix
DRY=0
while [ $# -gt 0 ]; do
    case "$1" in
        --dry-run)       DRY=1 ;;
        --status)        MODE=status ;;
        --calibrate)     MODE=calibrate ;;
        --revert)        MODE=revert ;;
        --print-modprobe) MODE=print_modprobe ;;
        -h|--help)       sed -n '2,9p' "$0"; exit 0 ;;
        *)               printf 'Unknown argument %s -- the modes are --status, --calibrate, --revert, --dry-run\n' "$1" >&2
                         exit 2 ;;
    esac
    shift
done

note() { printf '      %s\n' "$*"; }
say()  { printf '%s\n' "$*"; }
die()  { printf 'STOPPED: %s\n' "$*" >&2; exit 1; }

# run CMD...: the one door for a command that changes the PC.
run() {
    if [ "$DRY" = 1 ]; then
        printf '      + %s\n' "$*"
    else
        "$@"
    fi
}

# sysw VALUE FILE: one write to a sysfs attribute; non-zero when the kernel
# refuses it (the caller decides what a refusal means).
sysw() {
    if [ "$DRY" = 1 ]; then
        printf "      + echo '%s' > %s\n" "$1" "$2"
        return 0
    fi
    { printf '%s\n' "$1" > "$2"; } 2>/dev/null
}

# put PATH < content: write PATH whole unless it already holds exactly that.
# 0 when it wrote (or would), 1 when nothing changed. A symlink is refused.
put() {
    local path=$1 content new
    content="$(cat; printf x)"
    content="${content%x}"
    [ -L "$path" ] && die "$path is a symlink -- refusing to write through it"
    if [ -f "$path" ] && printf '%s' "$content" | cmp -s - "$path"; then
        return 1
    fi
    if [ "$DRY" = 1 ]; then
        printf '      + write %s (%s bytes)\n' "$path" "$(printf '%s' "$content" | wc -c)"
        return 0
    fi
    mkdir -p "$(dirname "$path")"
    new="$(mktemp "$(dirname "$path")/.$(basename "$path").XXXXXX")"
    printf '%s' "$content" > "$new"
    chmod 0644 "$new"
    mv -f -T "$new" "$path"
    return 0
}

need_root() {
    [ "$DRY" = 1 ] && return 0
    [ "$(id -u)" = 0 ] || die "run it as root: sudo touch-egalax (only --status and --dry-run run without root)"
}

modprobe_conf_text() {
    cat <<'EOF'
# /etc/modprobe.d/egalax-touch.conf -- written by touch-egalax and setup.sh
# (item «СК-16», scripts/station-kiosk/install.md section 7d). Inert on a PC
# without the eGalax 0eef:0001 touch controller.
#
# usbhid lets go of the controller (HID_QUIRK_IGNORE = 0x0004), so it no longer
# becomes a touchscreen, a pen and a mouse at once. usbhid loads from the
# initramfs on Debian, so this file is read there: `update-initramfs -u` after
# every change to it, or the old setting is what boots.
options usbhid quirks=0x0eef:0x0001:0x0004
# usbtouchscreen takes the controller instead, as one touchscreen node. Its own
# id table ignores 0eef:0001 on a HID interface, so the moment udev loads it
# (by the interface's modalias, at every boot) it is given a dynamic id that
# borrows the eGalax entry of 3823:0001.
install usbtouchscreen /sbin/modprobe --ignore-install usbtouchscreen $CMDLINE_OPTS && { echo '0eef 0001 3 3823 0001' > /sys/bus/usb/drivers/usbtouchscreen/new_id || :; }
EOF
}

udev_rule_text() {
    cat <<'EOF'
# /etc/udev/rules.d/71-egalax-touch.rules -- written by touch-egalax (item
# «СК-16», scripts/station-kiosk/install.md section 7d), route B: usbhid keeps
# the eGalax 0eef:0001 controller, and libinput ignores every node it makes
# except the touchscreen, so a finger reaches X once. Numbered after
# 60-input-id.rules, which sets the ID_INPUT_* tags this rule reads.
ACTION=="add|change", SUBSYSTEM=="input", KERNEL=="event*", ATTRS{idVendor}=="0eef", ATTRS{idProduct}=="0001", ENV{ID_INPUT_TOUCHSCREEN}!="1", ENV{LIBINPUT_IGNORE_DEVICE}="1"
EOF
}

# ------------------------------------------------------------ the controller
DEV=""
IFACE=""
DRIVER=""

find_controller() {
    local d i found=()
    for d in /sys/bus/usb/devices/*; do
        # Interface directories have no idVendor and are skipped here.
        [ -f "$d/idVendor" ] || continue
        [ "$(cat "$d/idVendor")" = "$VID" ] || continue
        [ "$(cat "$d/idProduct" 2>/dev/null)" = "$PID" ] || continue
        found+=("$(basename "$d")")
    done
    [ "${#found[@]}" -gt 0 ] || return 1
    [ "${#found[@]}" -eq 1 ] || die "${#found[@]} eGalax 0eef:0001 controllers on this PC (${found[*]}) -- one monitor per station is the layout this script knows; nothing changed"
    DEV="${found[0]}"
    for i in /sys/bus/usb/devices/"$DEV":*; do
        [ -e "$i" ] || continue
        IFACE="$(basename "$i")"
        case "$IFACE" in *:1.0) break ;; esac
    done
    [ -n "$IFACE" ] || die "the controller $DEV shows no USB interface in sysfs -- unplug and replug its cable, then run it again"
    read_driver
}

read_driver() {
    DRIVER=""
    if [ -L "/sys/bus/usb/devices/$IFACE/driver" ]; then
        DRIVER="$(basename "$(readlink -f "/sys/bus/usb/devices/$IFACE/driver")")"
    fi
}

# The eventN nodes made from the controller's interface, by sysfs ancestry.
event_nodes() {
    local e base real
    base="$(readlink -f "/sys/bus/usb/devices/$IFACE")"
    for e in /sys/class/input/event*; do
        [ -e "$e" ] || continue
        real="$(readlink -f "$e")"
        case "$real" in "$base"/*) basename "$e" ;; esac
    done
}

node_name() { cat "/sys/class/input/$1/device/name" 2>/dev/null || printf '?'; }

node_prop() {
    udevadm info -q property -p "/sys/class/input/$1" 2>/dev/null | sed -n "s/^$2=//p"
}

touchscreen_node() {
    local n
    for n in $(event_nodes); do
        if [ "$(node_prop "$n" ID_INPUT_TOUCHSCREEN)" = 1 ]; then
            printf '%s\n' "$n"
            return 0
        fi
    done
    return 1
}

show_nodes() {
    local n tags
    for n in $(event_nodes); do
        tags="$(udevadm info -q property -p "/sys/class/input/$n" 2>/dev/null \
            | grep -E '^(ID_INPUT_[A-Z]+=1|LIBINPUT_IGNORE_DEVICE=|LIBINPUT_DEVICE_GROUP=)' | tr '\n' ' ' || true)"
        note "$n  «$(node_name "$n")»  ${tags:-no udev tags}"
    done
}

# usbhid was loaded with this file's quirk, so it cannot take the controller
# back before the next boot (the parameter is read-only once loaded).
usbhid_ignores_now() {
    grep -qi '0x0*eef:0x0*1:' /sys/module/usbhid/parameters/quirks 2>/dev/null
}

dynid_present() {
    grep -qi '^0eef 0001' "$USBTOUCH/new_id" 2>/dev/null
}

remove_dynid() {
    local i
    [ "$DRY" = 1 ] && { sysw '0eef 0001' "$USBTOUCH/remove_id"; return 0; }
    # remove_id drops one matching entry per write.
    for i in 1 2 3 4 5; do
        dynid_present || return 0
        sysw '0eef 0001' "$USBTOUCH/remove_id" || return 0
        : "$i"
    done
}

# wait_one_node: up to 3 s for exactly one event node with its /dev entry.
WAITED_NODE=""
wait_one_node() {
    local i nodes count
    WAITED_NODE=""
    for i in $(seq 1 30); do
        nodes="$(event_nodes)"
        count="$(printf '%s' "$nodes" | grep -c . || true)"
        if [ "$count" = 1 ] && [ -c "/dev/input/$nodes" ]; then
            udevadm settle -t 3 2>/dev/null || true
            WAITED_NODE="$nodes"
            return 0
        fi
        sleep 0.1
        : "$i"
    done
    note "after 3 s the interface has ${count:-0} event node(s): ${nodes//$'\n'/ }"
    return 1
}

# tap_test NODE: counts BTN_TOUCH presses on /dev/input/NODE for TAP_SECONDS,
# each tap printed as it lands; the total is the only line on stdout.
tap_test() {
    local node=$1
    if [ "$DRY" = 1 ]; then
        note "+ the tap test: $TAP_SECONDS s of BTN_TOUCH presses on /dev/input/$node" >&2
        printf '%s\n' "$TAP_PASS"
        return 0
    fi
    {
        printf '\nTap the screen five times, anywhere, in the next %s seconds\n' "$TAP_SECONDS"
        note "(on an empty part of the page: every tap reaches the kiosk too)"
    } >&2
    python3 - "/dev/input/$node" "$TAP_SECONDS" <<'PY'
import os, select, struct, sys, time

path, secs = sys.argv[1], float(sys.argv[2])
# struct input_event on 64-bit: struct timeval (two longs), type, code, value
fmt = "llHHi"
size = struct.calcsize(fmt)
EV_KEY, BTN_TOUCH = 1, 330

def say(text):
    print("      " + text, file=sys.stderr, flush=True)

count = 0
try:
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
except OSError as err:
    say(f"cannot open {path}: {err.strerror}")
    print(0)
    sys.exit(0)
end = time.monotonic() + secs
buf = b""
while True:
    left = end - time.monotonic()
    if left <= 0:
        break
    ready, _, _ = select.select([fd], [], [], left)
    if not ready:
        continue
    try:
        chunk = os.read(fd, size * 64)
    except BlockingIOError:
        continue
    except OSError as err:
        say(f"{path} went away: {err.strerror}")
        break
    if not chunk:
        break
    buf += chunk
    while len(buf) >= size:
        _sec, _usec, etype, code, value = struct.unpack(fmt, buf[:size])
        buf = buf[size:]
        if etype == EV_KEY and code == BTN_TOUCH and value == 1:
            count += 1
            say(f"tap {count}")
os.close(fd)
say(f"{count} tap(s) in {int(secs)} s")
print(count)
PY
}

# ------------------------------------------------------------ the two routes
# route_a_live: usbhid lets go, usbtouchscreen takes the interface. 0 with
# WAITED_NODE set when exactly one node came up; non-zero after putting the
# controller back where it was.
route_a_live() {
    run modprobe usbtouchscreen || { note "modprobe usbtouchscreen failed -- this kernel has no usbtouchscreen module"; return 1; }
    if [ "$DRY" = 1 ] || ! dynid_present; then
        sysw "$DYNID" "$USBTOUCH/new_id" \
            || { note "usbtouchscreen refused the dynamic id «$DYNID»"; return 1; }
    fi
    if [ "$DRIVER" = usbhid ]; then
        sysw "$IFACE" "$USBHID/unbind" || die "usbhid would not let go of $IFACE -- nothing else was changed"
    fi
    if [ "$DRY" = 1 ]; then
        sysw "$IFACE" "$USBTOUCH/bind"
        note "+ wait up to 3 s for one event node under $IFACE"
        WAITED_NODE="event<N>"
        return 0
    fi
    read_driver
    # The new_id above may already have attached it.
    if [ "$DRIVER" != usbtouchscreen ] && ! sysw "$IFACE" "$USBTOUCH/bind"; then
        note "usbtouchscreen would not bind $IFACE"
        back_to_usbhid || true
        return 1
    fi
    read_driver
    if [ "$DRIVER" != usbtouchscreen ] || ! wait_one_node; then
        back_to_usbhid || true
        return 1
    fi
    return 0
}

# back_to_usbhid: the controller on usbhid again, the dynamic id gone. 2 when
# usbhid ignores the controller until the next boot (the controller is then
# left on usbtouchscreen rather than on no driver at all).
back_to_usbhid() {
    if [ "$DRY" = 1 ]; then
        sysw "$IFACE" "$USBTOUCH/unbind"
        remove_dynid
        sysw "$IFACE" "$USBHID/bind"
        return 0
    fi
    read_driver
    [ "$DRIVER" = usbhid ] && { remove_dynid; return 0; }
    if usbhid_ignores_now; then
        note "usbhid was loaded at boot with the ignore quirk: it takes the controller back only at the next boot"
        return 2
    fi
    if [ "$DRIVER" = usbtouchscreen ]; then
        sysw "$IFACE" "$USBTOUCH/unbind" || true
    fi
    remove_dynid
    read_driver
    [ "$DRIVER" = usbhid ] || sysw "$IFACE" "$USBHID/bind" || true
    read_driver
    [ "$DRIVER" = usbhid ] \
        || die "the controller is on no driver now -- unplug its USB cable and plug it back (usbhid takes it), then run touch-egalax again"
    note "the controller is back on usbhid"
}

INITRAMFS_DONE=0
update_initramfs() {
    [ "$INITRAMFS_DONE" = 1 ] && return 0
    if ! command -v update-initramfs >/dev/null 2>&1; then
        note "WARNING: no update-initramfs on this PC -- the initramfs still carries the old usbhid setting"
        return 0
    fi
    run update-initramfs -u
    INITRAMFS_DONE=1
}

FILES_WRITTEN=()

make_a_permanent() {
    if modprobe_conf_text | put "$MODPROBE_CONF"; then
        FILES_WRITTEN+=("$MODPROBE_CONF")
        update_initramfs
    fi
    if [ -e "$UDEV_RULE" ]; then
        run rm -f "$UDEV_RULE"
        run udevadm control --reload
    fi
    note "permanent; no reboot needed, the next boot uses the same driver"
}

drop_a_permanence() {
    if [ -e "$MODPROBE_CONF" ]; then
        run rm -f "$MODPROBE_CONF"
        update_initramfs
    fi
}

# Re-announce the controller's nodes that are not the touchscreen, so X drops
# them and, under the new rule, does not take them back.
retrigger_other_nodes() {
    local n
    for n in $(event_nodes); do
        [ "$(node_prop "$n" ID_INPUT_TOUCHSCREEN)" = 1 ] && continue
        run udevadm trigger --action=remove "/sys/class/input/$n"
        run udevadm trigger --action=add "/sys/class/input/$n"
    done
    run udevadm settle -t 5 || true
}

route_b() {
    if udev_rule_text | put "$UDEV_RULE"; then
        FILES_WRITTEN+=("$UDEV_RULE")
    fi
    run udevadm control --reload
    retrigger_other_nodes
}

# ------------------------------------------------------------------- modes
mode_status() {
    local f
    say "eGalax 0eef:0001 touch controller"
    if find_controller; then
        note "USB $DEV, interface $IFACE, driver ${DRIVER:-none}"
        show_nodes
        if [ "$DRIVER" = usbtouchscreen ]; then
            note "route A: usbtouchscreen, one node"
        elif [ "$DRIVER" = usbhid ] && [ -f "$UDEV_RULE" ]; then
            note "route B: usbhid, libinput ignores all but the touchscreen"
        elif [ "$DRIVER" = usbhid ]; then
            note "not fixed: usbhid, and X takes the mouse node as well as the touchscreen -- run sudo touch-egalax"
        else
            note "on no driver: no touch at all -- run sudo touch-egalax"
        fi
    else
        note "no eGalax 0eef:0001 controller on this PC"
    fi
    for f in "$MODPROBE_CONF" "$UDEV_RULE" "$CALIB_CONF"; do
        if [ -e "$f" ]; then note "present  $f"; else note "absent   $f"; fi
    done
    if [ -r "$XORG_LOG" ]; then
        say "$XORG_LOG, the eGalax lines (since X last started)"
        grep -i 'egalax' "$XORG_LOG" | tail -n 20 | sed 's/^/      /' || note "none"
    else
        note "$XORG_LOG is not readable here"
    fi
}

mode_fix() {
    local route="" node="" taps=0 taps_a="-" taps_b="-" before="$DRIVER" rc=0
    need_root
    command -v python3 >/dev/null 2>&1 || die "no python3 on this PC -- the tap test needs it (apt-get install python3); nothing changed"
    say "eGalax 0eef:0001 at USB $DEV, interface $IFACE, driver ${DRIVER:-none}"
    show_nodes

    if [ "$DRIVER" = usbhid ] && [ -f "$UDEV_RULE" ]; then
        say "Route B is already in place: checking it"
        route=B
        route_b
        node="$(touchscreen_node || true)"
        [ -n "$node" ] || die "route B is in place but no node is tagged ID_INPUT_TOUCHSCREEN=1 -- read touch-egalax --status"
        taps="$(tap_test "$node")"
        taps="${taps:-0}"
        taps_b="$taps"
    else
        if [ "$DRIVER" = usbtouchscreen ]; then
            say "Route A is already live: usbtouchscreen holds the controller"
            node="$(event_nodes | head -n 1)"
            [ -n "$node" ] || die "usbtouchscreen holds $IFACE but made no event node -- unplug and replug the controller's cable"
        else
            say "Route A: usbtouchscreen, one touchscreen node"
            if route_a_live; then
                node="$WAITED_NODE"
            else
                node=""
            fi
        fi
        if [ -n "$node" ]; then
            if [ "$DRY" = 0 ]; then
                if [ "$(node_prop "$node" ID_INPUT_TOUCHSCREEN)" = 1 ]; then
                    note "node $node: ID_INPUT_TOUCHSCREEN=1"
                else
                    note "node $node: NOT tagged ID_INPUT_TOUCHSCREEN=1"
                fi
                show_nodes
            fi
            taps="$(tap_test "$node")"
            taps="${taps:-0}"
            taps_a="$taps"
        fi
        if [ -n "$node" ] && [ "$taps" -ge "$TAP_PASS" ]; then
            route=A
            if [ "$DRY" = 1 ]; then
                note "when the tap test counts $TAP_PASS or more:"
            fi
            make_a_permanent
            if [ "$DRY" = 1 ]; then
                note "otherwise: usbtouchscreen lets go, usbhid takes it back, and route B:"
                back_to_usbhid || true
                drop_a_permanence
                route_b
            fi
        else
            say "Route A did not pass ($taps of $TAP_PASS taps): back to usbhid, then route B"
            route=B
            back_to_usbhid || rc=$?
            drop_a_permanence
            route_b
            if [ "$rc" = 2 ]; then
                read_driver
                note "the rule is written; usbhid takes the controller back, under it, at the next boot -- until then it stays on ${DRIVER:-no driver}"
            else
                node="$(touchscreen_node || true)"
                [ -n "$node" ] || die "back on usbhid, but no node is tagged ID_INPUT_TOUCHSCREEN=1 -- read touch-egalax --status"
                taps="$(tap_test "$node")"
                taps="${taps:-0}"
                taps_b="$taps"
            fi
        fi
    fi

    read_driver
    say ""
    say "Summary"
    note "route:   $route (driver before: ${before:-none}, now: ${DRIVER:-none})"
    note "node:    ${node:-none}"
    note "taps:    route A $taps_a, route B $taps_b, in $TAP_SECONDS s each ($TAP_PASS needed; - = not run)"
    if [ "${#FILES_WRITTEN[@]}" -gt 0 ]; then
        note "written: ${FILES_WRITTEN[*]}"
    else
        note "written: nothing new"
    fi
    note "the kiosk keeps running; Chromium needs no restart"
    if [ "$route" = B ] && [ "$rc" != 2 ] && [ "$taps" -lt "$TAP_PASS" ]; then
        note "WARNING: the touchscreen node counted fewer than $TAP_PASS taps on route B as well -- the panel or its cable, not the driver; read install.md section 7d"
        return 1
    fi
    note "a tap must land under the finger: if it lands elsewhere, run sudo touch-egalax --calibrate"
}

mode_calibrate() {
    local out snippet
    need_root
    if [ "$DRIVER" = usbhid ] && [ ! -f "$UDEV_RULE" ]; then
        die "the controller still reaches X as a mouse and a touchscreen -- run sudo touch-egalax first, then calibrate"
    fi
    if ! command -v xinput_calibrator >/dev/null 2>&1; then
        if [ "$DRY" = 1 ]; then
            note "+ apt-get install -y xinput-calibrator"
        elif ! apt-get install -y xinput-calibrator; then
            # The package lists may only be stale: once more after an update.
            if ! { apt-get update && apt-get install -y xinput-calibrator; }; then
                die "apt-get could not install xinput-calibrator -- check the PC reaches the Debian mirror (apt-get update), then run --calibrate again"
            fi
        fi
    fi
    if [ "$DRY" = 1 ]; then
        note "+ DISPLAY=:0 XAUTHORITY=/var/run/lightdm/root/:0 xinput_calibrator --output-type xorg.conf.d"
        note "+ write its Section ... EndSection to $CALIB_CONF"
        return 0
    fi
    say "Touch each cross on the screen, as it appears, with a fingertip"
    out="$(DISPLAY=:0 XAUTHORITY=/var/run/lightdm/root/:0 xinput_calibrator --output-type xorg.conf.d 2>&1)" \
        || die "xinput_calibrator failed: $(printf '%s' "$out" | tail -n 3 | tr '\n' ' ')"
    printf '%s\n' "$out" | sed 's/^/      | /'
    snippet="$(printf '%s\n' "$out" | sed -n '/^[[:space:]]*Section "InputClass"/,/^[[:space:]]*EndSection/p')"
    [ -n "$snippet" ] || die "xinput_calibrator printed no Section ... EndSection -- nothing was written"
    if { printf '# %s -- written by touch-egalax --calibrate (item «СК-16», install.md section 7d), %s.\n' "$CALIB_CONF" "$(date '+%d.%m.%Y %H:%M')"
         printf '%s\n' "$snippet"; } | put "$CALIB_CONF"; then
        note "written: $CALIB_CONF"
    else
        note "$CALIB_CONF holds this calibration already"
    fi
    note "X applies it at the next kiosk start; systemctl restart lightdm is the admin's choice, between shifts -- this script does not restart it"
}

mode_revert() {
    local had_conf=0 had_rule=0
    need_root
    [ -e "$MODPROBE_CONF" ] && had_conf=1
    [ -e "$UDEV_RULE" ] && had_rule=1
    [ "$had_conf" = 1 ] && run rm -f "$MODPROBE_CONF"
    if [ "$had_rule" = 1 ]; then
        run rm -f "$UDEV_RULE"
        run udevadm control --reload
    fi
    if [ -n "$IFACE" ]; then
        back_to_usbhid || true
        # The nodes the rule hid come back to X.
        [ "$had_rule" = 1 ] && retrigger_other_nodes
    fi
    [ "$had_conf" = 1 ] && update_initramfs
    if [ "$had_conf" = 0 ] && [ "$had_rule" = 0 ]; then
        note "removed: nothing -- neither $MODPROBE_CONF nor $UDEV_RULE was there"
    else
        note "removed: $([ "$had_conf" = 1 ] && printf '%s ' "$MODPROBE_CONF")$([ "$had_rule" = 1 ] && printf '%s' "$UDEV_RULE")"
    fi
    [ -e "$CALIB_CONF" ] && note "kept: $CALIB_CONF (remove it by hand if the calibration goes too)"
    note "the kiosk keeps running; Chromium needs no restart"
}

# ---------------------------------------------------------------------- main
case "$MODE" in
    print_modprobe) modprobe_conf_text; exit 0 ;;
    status)         mode_status; exit 0 ;;
esac

if ! find_controller; then
    if [ "$MODE" = revert ]; then
        mode_revert
        note "no eGalax 0eef:0001 controller on this PC: nothing to rebind"
        exit 0
    fi
    say "no eGalax 0eef:0001 controller on this PC"
    exit 0
fi

case "$MODE" in
    fix)       mode_fix ;;
    calibrate) mode_calibrate ;;
    revert)    mode_revert ;;
esac
[ "$DRY" = 1 ] && say "Dry run: nothing was changed."
exit 0
