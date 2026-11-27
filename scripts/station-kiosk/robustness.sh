#!/bin/bash
# Section 7c of install.md in one run: the six robustness fixes that live in
# the image and that a station installed before 18.09.2026 does not have.
# station-1 was found without all six on 26.09.2026.
#
#   row 1   no GRUB menu (Shift held through one invisible second opens it)
#   row 2   the power button does nothing
#   rows 6-7  a monitor plugged in after boot shows the page
#   row 8   the kiosk waits for the plant server after a power cut
#   row 9   ...and for a plausible clock, or the certificate reads invalid
#   row 11  a nightly 03:30 restart, so an updated Chromium actually runs
#   row 13  the wired card is armed for a wake from the panel («ПГ-3a»)
#
# Run on the station itself, as root, typing the admin password yourself:
#   sudo bash robustness.sh
# Safe to run twice: every step writes its own file whole instead of
# appending to a shared one. It restarts systemd-logind and the kiosk at the
# end, so the screen blinks once; run it between shifts.
#
#   sudo bash robustness.sh --wake-only
# Row 13 alone, with no restart of anything -- what setup.sh runs on a new box.
set -euo pipefail

if [ "$(id -u)" -ne 0 ]; then
  echo "Run as root: sudo bash $0" >&2
  exit 1
fi

say() { printf '[robustness] %s\n' "$*"; }

# Row 13 («ПГ-3a», docs/stations.md «Wake»). One drop-in to the distro's own
# 99-default.link and NEVER a .link file of our own: an own file that matches
# the card replaces the default for it, the card loses NamePolicy, comes up as
# eth0, ifupdown does not find enp1s0, and the box is off the network until
# somebody sits at it with a keyboard. So the row proves itself before it ends
# -- for every physical wired card, udev must still pick the default link file,
# must name this drop-in, and must keep the card's present name -- and takes its
# file back out when any of that fails. It installs nothing (no ethtool) and
# takes effect at the next boot; after it, device/power/wakeup reads
# `enabled`, which is what the agent reports to «Пристрої».
WAKE_DIR=/etc/systemd/network/99-default.link.d
WAKE_FILE="$WAKE_DIR/50-prometheya-wake.conf"

wired_cards() {
  local path
  for path in /sys/class/net/*; do
    [ -e "$path/device" ] || continue
    [ -e "$path/wireless" ] && continue
    [ -e "$path/phy80211" ] && continue
    basename "$path"
  done
}

wake_undo() {
  rm -f "$WAKE_FILE"
  rmdir "$WAKE_DIR" 2>/dev/null || true
  udevadm control --reload || true
  printf '[robustness] row 13 FAILED: %s -- %s removed, nothing else changed\n' "$1" "$WAKE_FILE" >&2
  exit 1
}

row_wake() {
  local cards card out name
  cards="$(wired_cards)"
  [ -n "$cards" ] || { echo "[robustness] row 13 FAILED: no wired card under /sys/class/net -- nothing written" >&2; exit 1; }
  mkdir -p "$WAKE_DIR"
  printf '[Link]\nWakeOnLan=magic\n' > "$WAKE_FILE"
  chmod 644 "$WAKE_FILE"
  udevadm control --reload
  for card in $cards; do
    out="$(udevadm test-builtin net_setup_link "/sys/class/net/$card" 2>&1)" \
      || wake_undo "udevadm test-builtin net_setup_link failed for $card"
    grep -q 'ID_NET_LINK_FILE=.*/99-default\.link$' <<<"$out" \
      || wake_undo "$card is no longer matched by 99-default.link"
    grep -q "^ID_NET_LINK_FILE_DROPINS=.*$WAKE_FILE" <<<"$out" \
      || wake_undo "udev does not name the drop-in for $card"
    # systemd 257 prints the name the card gets; under NamePolicy=keep it is
    # the present one. Absent or different, the row does not stay.
    name="$(sed -n 's/^ID_NET_NAME=//p' <<<"$out" | tail -n 1)"
    [ "$name" = "$card" ] \
      || wake_undo "$card would be named «${name:-nothing}» at the next boot"
  done
  say "row 13: wake by network armed for $(echo "$cards" | tr '\n' ' ')-- reboot the box between shifts"
}

if [ "${1:-}" = "--wake-only" ]; then
  row_wake
  exit 0
fi

# Row 1. Drop every existing GRUB_TIMEOUT / GRUB_TIMEOUT_STYLE line and write
# the pair once, so a second run does not stack them.
sed -i -E '/^GRUB_TIMEOUT(_STYLE)?=/d' /etc/default/grub
printf 'GRUB_TIMEOUT_STYLE=hidden\nGRUB_TIMEOUT=1\n' >> /etc/default/grub
update-grub
say "row 1: boot menu hidden, one second"

# Row 2. A drop-in, not an append to logind.conf: rerunnable, and a package
# update of logind.conf never undoes it.
mkdir -p /etc/systemd/logind.conf.d
printf '[Login]\nHandlePowerKey=ignore\nHandleSuspendKey=ignore\nHandleHibernateKey=ignore\n' \
  > /etc/systemd/logind.conf.d/station.conf
say "row 2: power, suspend and hibernate keys ignored (a 4 s hold still cuts power)"

# Rows 8 and 9, as install.md writes them.
cat > /usr/local/bin/wait-for-server <<'SH'
#!/bin/bash
# Hold the kiosk until the plant server answers TLS, and until the clock is
# plausible -- a wrong clock makes the certificate invalid and Chromium then
# shows an interstitial that never reloads itself. No cap on the server wait:
# a kiosk with no server has nothing to show, and somebody is coming anyway.
#
# bash, not sh: /dev/tcp is a bash feature and dash (Debian's /bin/sh) does
# not have it. Testing the port this way keeps the script dependency-free --
# curl and nc are not installed on a minimal station.
for _ in $(seq 1 90); do
  [ "$(timedatectl show -p NTPSynchronized --value)" = yes ] && break
  sleep 1
done
until timeout 3 bash -c 'exec 3<>/dev/tcp/svarog.net.ua/443' 2>/dev/null; do sleep 2; done
SH
chmod 755 /usr/local/bin/wait-for-server

systemctl enable systemd-time-wait-sync
mkdir -p /etc/systemd/system/systemd-time-wait-sync.service.d
printf '[Service]\nTimeoutStartSec=90s\n' \
  > /etc/systemd/system/systemd-time-wait-sync.service.d/cap.conf

# Both kiosk units: the instance-less station-kiosk.service («О-4») and the
# older station-kiosk@.service, whichever this PC runs.
for d in station-kiosk.service.d station-kiosk@.service.d; do
  mkdir -p "/etc/systemd/system/$d"
  printf '[Unit]\nAfter=time-sync.target\n\n[Service]\nExecStartPre=/usr/local/bin/wait-for-server\n' \
    > "/etc/systemd/system/$d/wait.conf"
done
say "rows 8-9: the kiosk waits for the server and for NTP (90 s cap on the clock)"

# Row 11. install.md names the 1_1 instance; the pattern restarts whichever
# kiosk this PC runs -- station-kiosk.service or any station-kiosk@ instance,
# never station-kiosk-restart.service itself -- so one script fits every PC.
# try-restart: a kiosk that is not running is not started by the timer.
cat > /etc/systemd/system/station-kiosk-restart.timer <<'SH'
[Unit]
Description=Restart the station kiosk nightly, so a replaced Chromium actually runs

[Timer]
OnCalendar=*-*-* 03:30:00
Persistent=true

[Install]
WantedBy=timers.target
SH
cat > /etc/systemd/system/station-kiosk-restart.service <<'SH'
[Unit]
Description=Restart the station kiosk

[Service]
Type=oneshot
ExecStart=/usr/bin/systemctl try-restart station-kiosk[.@]*
SH
say "row 11: nightly restart at 03:30"

# Rows 6 and 7. Harmless where X already picks the output up by itself.
cat > /usr/local/bin/kiosk-hotplug <<'SH'
#!/bin/sh
export DISPLAY=:0 XAUTHORITY=/home/station/.Xauthority
su -s /bin/sh station -c 'xrandr --auto'
SH
chmod 755 /usr/local/bin/kiosk-hotplug
printf 'ACTION=="change", SUBSYSTEM=="drm", RUN+="/usr/local/bin/kiosk-hotplug"\n' \
  > /etc/udev/rules.d/99-kiosk-hotplug.rules
udevadm control --reload
say "rows 6-7: a monitor plugged in later is switched on"

systemctl daemon-reload
systemctl enable --now station-kiosk-restart.timer
systemctl restart systemd-logind
systemctl try-restart 'station-kiosk[.@]*'

say "done. What is now in place:"
grep -E '^GRUB_TIMEOUT' /etc/default/grub
cat /etc/systemd/logind.conf.d/station.conf
systemctl is-enabled systemd-time-wait-sync
systemctl list-timers --no-legend station-kiosk-restart.timer

# Row 13 last: a failed self-check leaves rows 1-11 whole and in place.
row_wake
cat "$WAKE_FILE"
