#!/bin/bash
# bootstrap.sh -- the whole station-agent install on a table's PC, in one command.
#
#     sudo bash bootstrap.sh --hostname station-1 AB3K-7XQ2
#
# Everything install.md spells out step by step, done in order and checked:
# python, the service user, the udev rule keyed on the printer's own serial
# (read off the printer, not typed) when a Godex is plugged in, the files, the
# config, the enrolment and the unit. It exists because plugging a printer into
# a table's PC should not be an eight-command procedure typed by whoever happens
# to be standing there (owner, 19.09.2026). The server still cannot install
# anything by itself -- nothing on the plant connects TO a station -- so this is
# the shortest honest form: one line, one password, on a PC that already exists.
#
# Since agent 1.1 («С-1», 27.09.2026) no printer is needed at install: the
# agent reports every USB device on the PC, a Godex plugged in later appears in
# the panel with «Прикріпити», and a job names its printer by serial. The code
# comes from «Додати ПК» (Принтери → Принтери столів), not from a printer card.
#
# Safe to run again: every step is a no-op when it is already done. Run it
# without a code to install and configure only; enrol later with
# `sudo -u printagent prometheya-agent enroll <code>`.
#
# Since «С-4» it also installs the polkit rule that lets the agent restart the
# table's screen and reboot the PC when the site asks -- those two, nothing
# else (50-prometheya-agent.rules says why).
#
# Since installer generation 3 («ПГ-6a», plan P-175, D14) it installs what lets
# the agent update itself: the launcher that picks a signed newer agent.py from
# the agent's state directory on every start, release_signers (the public half
# of the release key, root-owned beside the floor file), installer_generation,
# and the unit with its StateDirectory=. After this run every later agent
# version arrives by itself; a release that needs a newer generation says so in
# the panel and waits for this script again.
#
# What must be beside this file: agent.py and release_signers (from
# Backend/station_agent/), prometheya-agent, prometheya-print-agent.service,
# agent.toml.example, 99-godex.rules, 50-prometheya-agent.rules.
set -euo pipefail

# What this script installs, as a number the agent reports and a release names
# in REQUIRES_INSTALLER. Raised only with a change to the root-side files.
INSTALLER_GENERATION=3

HERE="$(cd "$(dirname "$0")" && pwd)"
HOSTNAME_NEW=""
CODE=""

while [ $# -gt 0 ]; do
    case "$1" in
        --hostname) HOSTNAME_NEW="${2:-}"; shift 2 ;;
        -h|--help)  sed -n '2,38p' "$0"; exit 0 ;;
        *)          CODE="$1"; shift ;;
    esac
done

say() { printf '\n== %s\n' "$*"; }
die() { printf '\nFAILED: %s\n' "$*" >&2; exit 1; }

# The USB serial is a string the device says about itself, and this script is
# root: unchecked, it could close the rule's quoted match and add keys udev acts
# on as root, for good (M2-21a, F21). `local LC_ALL=C` because a range like A-Z
# in a bash regex follows the locale, and this one means ASCII.
serial_is_plain() {
    local LC_ALL=C
    [[ "$1" =~ ^[A-Za-z0-9._-]{1,64}$ ]]
}

# The first Godex's serial under a /sys/class/usbmisc, or nothing. The vendor id
# proves nothing, any device can claim it. The refusal does not repeat what the
# device said: that string could as well be aimed at the installer's terminal.
read_godex_serial() {
    local dev vendor serial
    for dev in "$1"/lp*; do
        [ -e "$dev" ] || continue
        vendor="$(cat "$dev/device/../idVendor" 2>/dev/null || true)"
        [ "$vendor" = "195f" ] || continue          # GODEX INTERNATIONAL CO.
        serial="$(cat "$dev/device/../serial" 2>/dev/null || true)"
        [ -n "$serial" ] || continue
        serial_is_plain "$serial" \
            || die "the USB device $(basename "$dev") claims to be a Godex, but its serial is not 1-64 letters, digits, dots, dashes or underscores, as a real printer's is. Unplug that device and run this again; the install goes on without a printer, and a genuine one is attached from the panel."
        printf '%s' "$serial"
        return 0
    done
}

# The rule from its template with the serial in place. printf and a bash
# substitution rather than sed: no character of the value is a command to anything.
godex_rule() {
    local template
    template="$(cat "$1")"
    printf '%s\n' "${template//<SERIAL>/$2}"
}

[ "$(id -u)" = "0" ] || die "run as root: sudo bash $0 ..."
for f in agent.py release_signers prometheya-agent prometheya-print-agent.service 99-godex.rules 50-prometheya-agent.rules; do
    [ -f "$HERE/$f" ] || die "$f is missing from $HERE -- copy the whole folder over, agent.py and release_signers included"
done
# The launcher verifies every downloaded agent with `ssh-keygen -Y verify`.
# openssh-server depends on openssh-client, so a PC reached over ssh has it.
[ -x /usr/bin/ssh-keygen ]     || die "/usr/bin/ssh-keygen is missing, and without it this PC can never check an agent update. Install it with: apt-get install openssh-client -- then run this again."

# ---------------------------------------------------------------- 0. hostname
# Before the agent starts. Agent 1.1 sends the hostname on every poll, so the
# panel follows a later rename by itself; what does not follow is the kiosk and
# the X session below, which is why the rename is done here and not by hand.
if [ -n "$HOSTNAME_NEW" ] && [ "$(hostnamectl --static)" != "$HOSTNAME_NEW" ]; then
    OLD="$(hostnamectl --static)"
    say "Renaming $OLD -> $HOSTNAME_NEW"
    hostnamectl set-hostname "$HOSTNAME_NEW"
    # /etc/hosts carries the old name on the loopback line; sudo warns on every
    # call until it matches, and some services resolve their own name at start.
    if grep -q "[[:space:]]$OLD\$" /etc/hosts; then
        sed -i "s/[[:space:]]$OLD\$/\t$HOSTNAME_NEW/" /etc/hosts
    elif ! grep -qw "$HOSTNAME_NEW" /etc/hosts; then
        printf '127.0.1.1\t%s\n' "$HOSTNAME_NEW" >> /etc/hosts
    fi
    # Two things on this PC remember the old name. Chromium writes it into its
    # profile's Singleton files and refuses to start when they name a machine it
    # is not; and the X server hands every client an authorisation cookie keyed
    # on the hostname, so after a rename Chromium is refused the display with
    # "Authorization required, but no authorization protocol specified" until X
    # itself restarts. Measured on station-1, 19.09.2026: the kiosk crash-looped
    # 195 times after a rename because only the first of the two was cleared.
    kiosks="$(systemctl list-units 'station-kiosk@*' --no-legend --all | awk '{print $1}')"
    for unit in $kiosks; do
        inst="${unit#station-kiosk@}"; inst="${inst%.service}"
        say "Clearing the kiosk profile lock of $inst"
        systemctl stop "$unit" || true
        rm -f "/var/lib/station-kiosk/$inst"/Singleton*
    done
    # The display manager owns the X server and its cookie, so restarting it is
    # what makes the new name usable. It ends the graphical session -- on a
    # station that is only the kiosk stopped just above.
    if systemctl is-active --quiet lightdm; then
        say "Restarting the display manager so X issues a cookie for $HOSTNAME_NEW"
        systemctl restart lightdm
        for _ in 1 2 3 4 5 6 7 8 9 10; do
            [ -S /tmp/.X11-unix/X0 ] && break
            sleep 1
        done
        [ -S /tmp/.X11-unix/X0 ]             || printf '
X did not come back in 10 s -- reboot this PC before leaving it.
'
    fi
    for unit in $kiosks; do
        systemctl start "$unit" || true
    done
fi

# ------------------------------------------------------------------ 1. python
if ! command -v python3 >/dev/null; then
    say "Installing python3"
    apt-get install -y --no-install-recommends python3
fi

# ---------------------------------------------------------------- 2. the user
if ! id printagent >/dev/null 2>&1; then
    say "Creating the printagent service user"
    adduser --system --group --no-create-home printagent
fi
# `lp` is the group Debian's udev gives the printer node to, and the whole of
# this user's permission on the PC.
usermod -aG lp printagent

# ------------------------------------------------ 3. the udev rule, if a Godex
# Optional since agent 1.1: a job names its printer by serial and the agent
# finds the node itself, so the symlink only serves a printer card made before
# «С». Written when a Godex is plugged in now, skipped when none is -- the PC
# still installs, enrols and reports, and the printer is attached from the
# panel the moment it is plugged in. The serial is read off the printer, never
# typed: a wrong character here is a rule that matches nothing.
SERIAL="$(read_godex_serial /sys/class/usbmisc)"
if [ -z "$SERIAL" ]; then
    say "No Godex on USB now -- installing without one"
    printf 'Plug the printer in whenever it arrives: the panel shows it on this PC\n'
    printf 'with «Прикріпити» within half a minute.\n'
else
    say "Godex serial $SERIAL"
    godex_rule "$HERE/99-godex.rules" "$SERIAL" > /etc/udev/rules.d/99-godex.rules
    udevadm control --reload
    udevadm trigger
    for _ in 1 2 3 4 5; do [ -e /dev/godex_assembly ] && break; sleep 1; done
    if [ -e /dev/godex_assembly ]; then
        ls -l /dev/godex_assembly
    else
        # Not fatal any more: the agent prints by serial without the symlink.
        printf '\n/dev/godex_assembly did not appear -- the agent prints by serial anyway.\n'
        printf "To see why: udevadm info -a -n /dev/usb/lp0\n"
    fi
fi

# ------------------------------------------------------------- 4. the files
say "Installing the agent"
install -d -m 0700 -o printagent -g printagent /etc/prometheya-agent
install -d -m 0755 /usr/local/lib/prometheya-agent
install -m 0644 "$HERE/agent.py" /usr/local/lib/prometheya-agent/agent.py
install -m 0644 "$HERE/release_signers" /usr/local/lib/prometheya-agent/release_signers
printf '%s\n' "$INSTALLER_GENERATION" > /usr/local/lib/prometheya-agent/installer_generation
chmod 0644 /usr/local/lib/prometheya-agent/installer_generation
install -m 0755 "$HERE/prometheya-agent" /usr/local/bin/prometheya-agent
install -m 0644 "$HERE/prometheya-print-agent.service" /etc/systemd/system/prometheya-print-agent.service
systemctl daemon-reload

# The two acts from the site («С-4»). `polkitd` is Debian 12's package for the
# daemon that reads the rule; it picks a new file up by itself, no restart. The
# directory is the package's own (mode 0700, owner polkitd) and is left as it is.
if ! dpkg -s polkitd >/dev/null 2>&1; then
    say "Installing polkitd"
    apt-get install -y --no-install-recommends polkitd
fi
install -m 0644 "$HERE/50-prometheya-agent.rules" /etc/polkit-1/rules.d/50-prometheya-agent.rules

# The config is written, not copied: the serial the rule was keyed on is also
# the agent's fallback for a job that names no printer. Without a Godex it is
# the server line alone. An existing file is left alone -- somebody may have
# pointed it at a second printer by hand.
if [ ! -f /etc/prometheya-agent/agent.toml ]; then
    if [ -n "$SERIAL" ] && ! serial_is_plain "$SERIAL"; then
        die "the printer serial is not plain text, so agent.toml was not written. Unplug that device and run this again."
    fi
    {
        printf '# Written by bootstrap.sh. The page that explains every line:\n'
        printf '# scripts/station-agent/install.md\n'
        printf 'server = "https://svarog.net.ua"\n'
        if [ -n "$SERIAL" ]; then
            printf 'device = "/dev/godex_assembly"\n'
            printf 'serial = "%s"\n' "$SERIAL"
        fi
    } > /etc/prometheya-agent/agent.toml
    chown printagent:printagent /etc/prometheya-agent/agent.toml
    chmod 0640 /etc/prometheya-agent/agent.toml
fi

# ----------------------------------------------------------- 5. the enrolment
# As the service user and with the unit stopped: the key file must be its own,
# and the running unit mounts /etc/prometheya-agent read-only.
if [ -n "$CODE" ]; then
    say "Enrolling with $CODE"
    systemctl stop prometheya-print-agent 2>/dev/null || true
    if ! runuser -u printagent -- /usr/local/bin/prometheya-agent enroll "$CODE"; then
        printf '\nThe code was refused -- it is single-use and lives 15 minutes.\n'
        printf 'Mint another in the panel and run:\n'
        printf '    sudo -u printagent prometheya-agent enroll <code>\n'
        printf '    sudo systemctl enable --now prometheya-print-agent\n'
        exit 1
    fi
elif [ ! -f /etc/prometheya-agent/agent.key ]; then
    printf '\nInstalled, not enrolled. Take the code from the panel and run:\n'
    printf '    sudo -u printagent prometheya-agent enroll <code>\n'
    printf '    sudo systemctl enable --now prometheya-print-agent\n'
    exit 0
fi

# ------------------------------------------------------------------ 6. start
say "Starting"
# enable + restart, not `enable --now`: --now starts a stopped unit and leaves a
# running one on the code it loaded at boot, so an update would keep the old
# agent in memory. Measured on station-1, 03.10.2026: agent.py 1.1 on disk, the
# process still 1.0 from the boot before the update.
systemctl enable prometheya-print-agent
systemctl restart prometheya-print-agent
sleep 3
systemctl is-active --quiet prometheya-print-agent \
    || die "the unit is not running -- journalctl -u prometheya-print-agent -n 40"
systemctl status prometheya-print-agent --no-pager -n 10 || true

printf "\nDone. Within half a minute the PC turns «на зв'язку» in the panel\n"
printf "(Принтери → Принтери столів), with every device plugged into it. A Godex\n"
printf "not yet on a card shows «Прикріпити»; once attached, press «Тестовий друк».\n"
