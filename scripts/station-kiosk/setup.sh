#!/bin/bash
# setup.sh -- install.md sections 2 to 7d on a table's PC, in one command
# (item «СК-11», 24.10.2026).
#
#     ssh -t svob@192.168.0.<n> 'sudo bash ~/prometheya-station/setup.sh'
#
#     --enrol    also install the print agent (station-agent/bootstrap.sh) and
#                enrol it; the code from «Додати ПК» is typed at the terminal,
#                never passed as an argument, never shown, never logged
#     --dry-run  print every change instead of making it; changes nothing
#     --reboot   reboot at the end, only when every check passed
#
# The folder comes from scripts/station-kiosk/bundle.sh. install.md stays the
# specification: every step below names its section and runs that section's
# commands in its order, and every step is a no-op when its result is already
# there -- running the script again after a failure is the repair.
#
# Before anything changes it refuses a PC that is not Debian 12+, a run that
# is not root, a PC with no wired 192.168.0.x address (a station is never on
# Wi-Fi), and a hostname not of the form station-N (it never renames: install.md
# «Do not rename the PC after the first start»).
#
# It never locks the admin out: the sshd drop-in that turns passwords off is
# written only when the admin's authorized_keys holds a key sshd will accept,
# the firewall only when every open SSH session comes from 192.168.0.0/24, and
# each is validated (sshd -t, nft -c) before it is loaded.
#
# What it does not do: the BIOS (section 0), the Debian installer (section 1),
# the router's DHCP reservation, the tablet password at the first start
# (section 6, a person at the screen) and the acceptance by a person (section 8).
set -euo pipefail
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
export DEBIAN_FRONTEND=noninteractive
umask 022

HERE="$(cd "$(dirname "$0")" && pwd)"
DRY=0
ENROL=0
REBOOT=0

usage() { sed -n '2,31p' "$0"; }

while [ $# -gt 0 ]; do
    case "$1" in
        --dry-run) DRY=1 ;;
        --enrol)   ENROL=1 ;;
        --reboot)  REBOOT=1 ;;
        -h|--help) usage; exit 0 ;;
        # Not echoed: a stray argument may be the enrolment code itself.
        *)         printf 'Unknown argument (not shown) -- the options are --enrol, --dry-run, --reboot; the enrolment code is typed when asked, never passed.\n' >&2
                   exit 2 ;;
    esac
    shift
done

TOTAL=24
[ "$ENROL" = 1 ] && TOTAL=25
STEP=0
BOOT_NEEDED=0
SSH_SKIPPED=0
FIREWALL_SKIPPED=0
APT_UPDATED=0
ADMIN=""
LAN_IF=""

step() { STEP=$((STEP + 1)); printf '[%d/%d] %s\n' "$STEP" "$TOTAL" "$*"; }
note() { printf '      %s\n' "$*"; }
die()  { printf 'STOPPED: %s\n' "$*" >&2; exit 1; }

# run CMD...: the one door for a command that changes the PC.
run() {
    if [ "$DRY" = 1 ]; then
        printf '      + %s\n' "$*"
    else
        "$@"
    fi
}

# put PATH MODE [VALIDATOR] < content
# Writes stdin to PATH unless PATH already holds exactly that with that mode.
# Returns 0 when it wrote (or, in a dry run, would write), 1 when nothing
# changed. The new file is written beside the target under a mktemp name,
# checked by VALIDATOR (called with the new file's path) when one is named,
# and moved into place whole, so nothing ever reads half a file or an
# unchecked one.
#
# The script is re-run by design, so a planted symlink must never steer a
# root write: a target that is a symlink is refused, the temporary name is
# never a fixed one, and a file under /home/station -- a directory the kiosk
# user controls -- is written by that user, not by root.
put() {
    local path=$1 mode=$2 validator=${3:-} content new dir
    content="$(cat; printf x)"
    content="${content%x}"
    [ -L "$path" ] && die "$path is a symlink -- refusing to write through it; look at who planted it before anything else"
    if [ -f "$path" ] && [ "$(stat -c %a "$path")" = "${mode#0}" ] \
        && printf '%s' "$content" | cmp -s - "$path"; then
        return 1
    fi
    if [ "$DRY" = 1 ]; then
        printf '      + write %s (mode %s, %s bytes)\n' "$path" "$mode" "$(printf '%s' "$content" | wc -c)"
        [ -n "$validator" ] && printf '      + %s <a mktemp file beside %s>\n' "$validator" "$path"
        return 0
    fi
    dir="$(dirname "$path")"
    case "$path" in
        /home/station/*)
            [ -z "$validator" ] || die "put: a validator for a file under /home/station is not supported"
            # shellcheck disable=SC2016  # $1, $2 and $t belong to the inner sh
            printf '%s' "$content" | runuser -u station -- sh -c \
                'umask 077; t="$(mktemp "$1.XXXXXX")" && cat > "$t" && chmod "$2" "$t" && mv -f -T "$t" "$1"' \
                _ "$path" "$mode" \
                || die "$path: could not be written as the station user"
            return 0
            ;;
    esac
    mkdir -p "$dir"
    new="$(mktemp "$dir/.$(basename "$path").XXXXXX")"
    printf '%s' "$content" > "$new"
    chmod "$mode" "$new"
    if [ -n "$validator" ] && ! "$validator" "$new"; then
        rm -f "$new"
        die "$path: the new file did not pass $validator -- nothing was replaced"
    fi
    mv -f -T "$new" "$path"
    return 0
}

missing_pkgs() {
    local p
    for p in "$@"; do
        if [ "$(dpkg-query -W -f='${Status}' "$p" 2>/dev/null || true)" != "install ok installed" ]; then
            printf '%s ' "$p"
        fi
    done
}

# ensure_pkgs PKG...: install the ones that are missing, without Recommends.
ensure_pkgs() {
    local miss
    miss="$(missing_pkgs "$@")"
    if [ -z "$miss" ]; then
        note "installed already: $*"
        return 0
    fi
    if [ "$APT_UPDATED" = 0 ]; then
        run apt-get update
        APT_UPDATED=1
    fi
    # shellcheck disable=SC2086  # one word per package, on purpose
    run apt-get install -y --no-install-recommends $miss
}

unit_state() { systemctl is-enabled "$1" 2>/dev/null || true; }

# The instances of the older station-kiosk@.service this PC has enabled, read
# off the enablement symlinks themselves.
enabled_instances() {
    find /etc/systemd/system -path '*.wants/station-kiosk@?*.service' -printf '%f\n' 2>/dev/null | sort -u || true
}

# The wired card that holds the plant's 192.168.0.x address. A wireless card,
# a bridge, a veth or a tunnel never counts: a station is on a cable.
wired_lan_if() {
    local ifc addr
    while read -r _ ifc _ addr _; do
        case "$addr" in 192.168.0.*) ;; *) continue ;; esac
        [ "$ifc" = lo ] && continue
        [ -e "/sys/class/net/$ifc/wireless" ] && continue
        [ -e "/sys/class/net/$ifc/phy80211" ] && continue
        [ -e "/sys/class/net/$ifc/device" ] || continue
        printf '%s\n' "$ifc"
        return 0
    done < <(ip -o -4 addr show 2>/dev/null || true)
    return 1
}

# ------------------------------------------------------------ the refusals
preflight() {
    local refusals=() os_id os_ver hn
    printf 'Checking the PC before anything changes\n'

    [ "$(id -u)" = 0 ] || refusals+=("not root -- run it as: ssh -t svob@<ip> 'sudo bash ~/prometheya-station/setup.sh'")

    # shellcheck source=/dev/null
    os_id="$(. /etc/os-release 2>/dev/null && printf '%s' "${ID:-}" || true)"
    # shellcheck source=/dev/null
    os_ver="$(. /etc/os-release 2>/dev/null && printf '%s' "${VERSION_ID:-}" || true)"
    if [ "$os_id" != debian ] || ! [[ "$os_ver" =~ ^[0-9]+$ ]] || [ "$os_ver" -lt 12 ]; then
        refusals+=("not Debian 12 or later (this is ${os_id:-unknown} ${os_ver:-?}) -- install Debian as install.md section 1 says, never Ubuntu")
    fi

    hn="$(hostnamectl --static 2>/dev/null || cat /etc/hostname 2>/dev/null || true)"
    if ! [[ "$hn" =~ ^station-[0-9]+$ ]]; then
        refusals+=("the hostname is '${hn:-none}', not station-N -- set the next free station-N in the Debian installer; this script never renames a PC (install.md, «Do not rename the PC»)")
    fi

    LAN_IF="$(wired_lan_if || true)"
    if [ -z "$LAN_IF" ]; then
        refusals+=("no wired interface holds a 192.168.0.x address -- plug the cable into the zone's node or switch and check the router's reservation; a station is never on Wi-Fi")
    fi

    ADMIN="${SUDO_USER:-}"
    if [ -z "$ADMIN" ] || [ "$ADMIN" = root ]; then
        ADMIN="$(getent passwd 1000 2>/dev/null | cut -d: -f1 || true)"
    fi
    if [ -z "$ADMIN" ] || [ "$ADMIN" = station ] || ! getent passwd "$ADMIN" >/dev/null 2>&1; then
        refusals+=("cannot tell the admin account (the installer's first user, svob) -- run it through sudo from that account")
        ADMIN="${ADMIN:-svob}"
    fi

    [ -f "$HERE/station-kiosk.service" ] \
        || refusals+=("station-kiosk.service is not beside setup.sh -- build the folder with scripts/station-kiosk/bundle.sh and copy all of it")
    [ -f "$HERE/touch-egalax.sh" ] \
        || refusals+=("touch-egalax.sh is not beside setup.sh -- build the folder with scripts/station-kiosk/bundle.sh and copy all of it")
    [ -f "$HERE/robustness.sh" ] \
        || refusals+=("robustness.sh is not beside setup.sh -- build the folder with scripts/station-kiosk/bundle.sh and copy all of it")
    if [ "$ENROL" = 1 ] && [ ! -f "$HERE/station-agent/bootstrap.sh" ]; then
        refusals+=("--enrol, but station-agent/bootstrap.sh is not beside setup.sh -- build the folder with scripts/station-kiosk/bundle.sh")
    fi

    if [ "$DRY" = 1 ]; then
        note "+ check TCP 443 to svarog.net.ua (not probed in a dry run)"
    elif timeout 5 bash -c 'exec 3<>/dev/tcp/svarog.net.ua/443' 2>/dev/null; then
        note "svarog.net.ua answers on 443"
    else
        note "WARNING: svarog.net.ua does not answer on 443 from here -- the kiosk waits for it at every start; check DNS and the cable before the brigadier comes"
    fi

    if [ "${#refusals[@]}" -gt 0 ]; then
        local r
        for r in "${refusals[@]}"; do
            printf 'REFUSED: %s\n' "$r"
        done
        if [ "$DRY" = 1 ]; then
            printf 'Dry run: the plan below is printed anyway; a real run stops here and changes nothing.\n'
            DRY_REFUSED=1
        else
            exit 1
        fi
    else
        note "Debian ${os_ver}, ${hn}, ${LAN_IF} on 192.168.0.x, admin ${ADMIN}"
    fi
}
DRY_REFUSED=0

# ------------------------------------------------------------------ section 2
step_packages() {
    step "packages: X, LightDM, Openbox, Chromium (section 2)"
    # python3, nftables and systemd-timesyncd come with Debian's standard
    # system; they are named so a later step never finds one missing.
    ensure_pkgs xserver-xorg xserver-xorg-video-all xserver-xorg-input-libinput xinit \
        lightdm lightdm-gtk-greeter openbox chromium fonts-dejavu-core \
        python3 nftables systemd-timesyncd
}

step_locale() {
    step "the Ukrainian locale uk_UA.UTF-8 (section 2)"
    ensure_pkgs locales
    if grep -qix 'uk_UA\.utf8' <<<"$(locale -a 2>/dev/null || true)"; then
        note "generated already"
        return 0
    fi
    run sed -i 's/^# *uk_UA.UTF-8 UTF-8/uk_UA.UTF-8 UTF-8/' /etc/locale.gen
    run locale-gen
}

# ------------------------------------------------------------------ section 3
step_user() {
    step "the station user, no password, no sudo (section 3)"
    if id station >/dev/null 2>&1; then
        note "exists already"
        return 0
    fi
    run adduser --disabled-password --gecos "" station
}

# ---------------------------------------------- section 2, after the user
step_openbox_menu() {
    local wrote=0 stray=""
    step "an empty Openbox menu, and /home/station owned by station (section 2)"
    # Made by the station user itself, not by root: the home is that user's,
    # so a root mkdir or write there could be steered by a planted symlink.
    # It also owns every component it creates, which `install -d -o` does not.
    if [ ! -d /home/station/.config/openbox ]; then
        run runuser -u station -- mkdir -p /home/station/.config/openbox
    fi
    if put /home/station/.config/openbox/menu.xml 0644 <<'EOF'
<openbox_menu>
  <menu id="root-menu" label="Menu"></menu>
</openbox_menu>
EOF
    then wrote=1; fi
    # A root-owned .config crash-loops Chromium (18.09.2026) -- so the whole
    # home, every time it is not already right. -h: a symlink is chowned
    # itself, never what it points at; -R does not descend through one.
    if [ -d /home/station ]; then
        stray="$(find /home/station \( ! -user station -o ! -group station \) -print -quit 2>/dev/null || true)"
    fi
    if [ -n "$stray" ]; then
        run chown -hR station:station /home/station
    elif [ "$wrote" = 0 ]; then
        note "in place already"
    fi
}

# ------------------------------------------------------------------ section 4
step_autologin() {
    local target
    step "log station in automatically, never blank the screen (section 4)"
    [ -d /etc/lightdm/lightdm.conf.d ] || run install -d /etc/lightdm/lightdm.conf.d
    if put /etc/lightdm/lightdm.conf.d/50-station.conf 0644 <<'EOF'
[Seat:*]
autologin-user=station
autologin-user-timeout=0
autologin-session=openbox
xserver-command=X -s 0 -dpms
EOF
    then BOOT_NEEDED=1; else note "the LightDM drop-in is in place already"; fi
    target="$(systemctl get-default 2>/dev/null || true)"
    if [ "$target" = graphical.target ]; then
        note "boots into graphical.target already"
    else
        run systemctl set-default graphical.target
        BOOT_NEEDED=1
    fi
}

# ----------------------------------------------------------------- section 4b
step_policy() {
    step "Chromium's managed policy: no DevTools, files, downloads or printing (section 4b)"
    [ -d /etc/chromium/policies/managed ] || run install -d /etc/chromium/policies/managed
    if ! put /etc/chromium/policies/managed/10-station.json 0644 <<'EOF'
{
  "DeveloperToolsAvailability": 2,
  "URLBlocklist": ["file://*"],
  "DownloadRestrictions": 3,
  "PrintingEnabled": false,
  "IncognitoModeAvailability": 1,
  "BrowserSignin": 0,
  "PasswordManagerEnabled": false,
  "TranslateEnabled": false,
  "DefaultNotificationsSetting": 2,
  "DefaultGeolocationSetting": 2,
  "SpellcheckEnabled": false,
  "BookmarkBarEnabled": false,
  "ShowHomeButton": false
}
EOF
    then note "in place already"; fi
    run python3 -c "import json,io; json.load(io.open('/etc/chromium/policies/managed/10-station.json', encoding='utf-8')); print('      policy json ok')"
}

# ------------------------------------------------------------------ section 5
step_unit() {
    local enabled_at state
    step "the kiosk unit, station-kiosk.service, homed by the table's sticker (section 5, «О-4»)"
    if put /etc/systemd/system/station-kiosk.service 0644 < "$HERE/station-kiosk.service"; then
        run systemctl daemon-reload
        BOOT_NEEDED=1
    else
        note "the unit file is current"
    fi
    # Two kiosks on one display fight over it: a PC already running an
    # instance of the older station-kiosk@.service keeps that one.
    enabled_at="$(enabled_instances)"
    if [ -n "$enabled_at" ]; then
        note "this PC runs ${enabled_at//$'\n'/ } -- left as it is, station-kiosk.service is not enabled beside it"
        return 0
    fi
    state="$(unit_state station-kiosk.service)"
    if [ "$state" = enabled ]; then
        note "enabled already"
    else
        run systemctl enable station-kiosk.service
        BOOT_NEEDED=1
    fi
}

# ------------------------------------------------------------------ section 6
step_first_start() {
    local f
    step "the first start: what can be readied without a person at the screen (section 6)"
    # The Secure-cookie trap of 18.09.2026: an instance unit that still opens
    # the bare http address gets a good unlock and a 401 for ever after.
    f=/etc/systemd/system/station-kiosk@.service
    if [ -f "$f" ] && grep -q 'http://192.168.0.109/station/%i' "$f"; then
        run sed -i 's|http://192.168.0.109/station/%i|https://svarog.net.ua/station/%i|' "$f"
        run systemctl daemon-reload
    fi
    if [ "$DRY" = 1 ] || grep -q 'https://svarog.net.ua/station' /etc/systemd/system/station-kiosk.service 2>/dev/null; then
        note "the unit opens https://svarog.net.ua/station"
    else
        note "WARNING: /etc/systemd/system/station-kiosk.service does not open https://svarog.net.ua/station"
    fi
    note "at the first start the brigadier types the tablet password at the screen -- nobody can do that from here"
}

# ------------------------------------------------------------------ section 7
# A key sshd will accept: a key line, and StrictModes satisfied -- the home,
# ~/.ssh and the file owned by the admin and writable by nobody else. A key
# file with a byte-order mark in front of the key fails the first test on
# purpose (install.md section 7: the BOM is invisible and sshd refuses it).
admin_key_ok() {
    local home ak p perms
    home="$(getent passwd "$ADMIN" | cut -d: -f6)"
    ak="$home/.ssh/authorized_keys"
    [ -f "$ak" ] && [ ! -L "$ak" ] || return 1
    grep -Eq '^(ssh-(ed25519|rsa)|ecdsa-sha2-nistp(256|384|521)|sk-(ssh-ed25519|ecdsa-sha2-nistp256)@openssh\.com) [A-Za-z0-9+/]{40,}={0,3}( |$)' "$ak" || return 1
    for p in "$home" "$home/.ssh" "$ak"; do
        [ "$(stat -c %U "$p")" = "$ADMIN" ] || return 1
        perms="$(stat -c %a "$p")"
        (( (8#$perms & 8#022) == 0 )) || return 1
    done
}

step_ssh() {
    local dropin=/etc/ssh/sshd_config.d/10-station.conf old="" had_old=0 effective
    step "SSH: keys only, the admin alone (section 7)"
    if ! admin_key_ok; then
        SSH_SKIPPED=1
        note "SKIPPED: $(getent passwd "$ADMIN" | cut -d: -f6)/.ssh/authorized_keys holds no key sshd would accept (missing, a BOM, or the wrong owner or mode)"
        note "passwords stay on; copy the key as install.md section 7 says and run setup.sh again"
        return 0
    fi
    if [ -f "$dropin" ]; then old="$(cat "$dropin"; printf x)"; old="${old%x}"; had_old=1; fi
    if ! put "$dropin" 0644 <<EOF
PermitRootLogin no
PasswordAuthentication no
KbdInteractiveAuthentication no
AllowUsers $ADMIN
EOF
    then
        note "the drop-in is in place already"
        return 0
    fi
    [ "$DRY" = 1 ] && { note "+ sshd -t; sshd -T must name allowusers $ADMIN; systemctl restart ssh"; return 0; }
    # sshd -t checks the syntax only; sshd -T is the configuration sshd will
    # use, and it must name the real account -- a literal or wrong name in
    # AllowUsers passes -t and locks everybody out.
    effective="$(sshd -t && sshd -T 2>/dev/null || true)"
    if ! grep -qx "allowusers $ADMIN" <<<"$effective" || ! grep -qx 'passwordauthentication no' <<<"$effective"; then
        if [ "$had_old" = 1 ]; then printf '%s' "$old" > "$dropin"; else rm -f "$dropin"; fi
        die "sshd did not accept the drop-in, or it would not let $ADMIN in -- the previous state is restored and ssh was not restarted"
    fi
    grep -Ei '^(allowusers|passwordauthentication|permitrootlogin|kbdinteractiveauthentication) ' <<<"$effective" | sed 's/^/      /'
    run systemctl restart ssh
    note "keep this session open and prove a second ssh with the key before closing it"
}

nft_check() { nft -c -f "$1"; }

step_firewall() {
    local peers p a outside="" state
    step "the firewall: out open, in only SSH from 192.168.0.0/24 (section 7)"
    # Every SSH session open right now must still be allowed by the new
    # ruleset after it. A session from anywhere else -- a tunnel, IPv6 --
    # would survive as an established connection, and the next one would not.
    peers="$(ss -Htn state established '( sport = :22 )' 2>/dev/null | awk '{print $4}' || true)"
    for p in $peers; do
        a="${p%:*}"; a="${a#[}"; a="${a%]}"; a="${a#::ffff:}"
        case "$a" in 192.168.0.*|127.*) ;; *) outside="$outside $a" ;; esac
    done
    if [ -n "$outside" ]; then
        FIREWALL_SKIPPED=1
        note "SKIPPED: an SSH session is open from${outside}, outside 192.168.0.0/24 -- run setup.sh again from the plant's LAN"
        return 0
    fi
    local changed=0
    if put /etc/nftables.conf 0755 nft_check <<'EOF'
#!/usr/sbin/nft -f
flush ruleset

table inet filter {
  chain input {
    type filter hook input priority 0; policy drop;
    ct state established,related accept
    iif lo accept
    ip protocol icmp accept
    meta l4proto ipv6-icmp accept
    # The programmer, from the office subnet only. Drop this rule on a station
    # nobody administers over the network.
    ip saddr 192.168.0.0/24 tcp dport 22 accept
  }
  chain forward {
    type filter hook forward priority 0; policy drop;
  }
  chain output {
    type filter hook output priority 0; policy accept;
  }
}
EOF
    then changed=1; else note "the ruleset file is current"; fi
    state="$(unit_state nftables)"
    [ "$state" = enabled ] || run systemctl enable nftables
    if [ "$changed" = 1 ] || ! systemctl is-active --quiet nftables 2>/dev/null; then
        run systemctl restart nftables
    fi
    if [ "$DRY" = 0 ]; then
        nft list ruleset | grep -q 'tcp dport 22 accept' \
            || die "the loaded ruleset has no SSH rule -- read nft list ruleset now, from this session"
    fi
}

step_cable() {
    local f=/etc/network/interfaces
    step "the cable comes up at boot, plugged in or not (section 7)"
    if [ -z "$LAN_IF" ]; then
        note "no wired 192.168.0.x interface (a real run refuses before this)"
        return 0
    fi
    if [ ! -f "$f" ]; then
        note "SKIPPED: no $f -- this PC does not use ifupdown; read install.md section 7 by hand"
        return 0
    fi
    if grep -Eq "^auto([[:space:]]+[^[:space:]]+)*[[:space:]]+$LAN_IF([[:space:]]|\$)" "$f" /etc/network/interfaces.d/* 2>/dev/null; then
        note "auto $LAN_IF is there already"
        return 0
    fi
    # The installer that took DHCP on the cable wrote `allow-hotplug <if>` and
    # its iface stanza into the main file. A second stanza for the same card
    # in interfaces.d would declare it twice; the installer's line becomes
    # `auto` instead. A PC installed without a network (section 1b) has no
    # stanza, and gets install.md's file.
    if grep -Eq "^iface[[:space:]]+${LAN_IF}[[:space:]]+inet" "$f"; then
        run sed -i -E "s/^allow-hotplug[[:space:]]+${LAN_IF}[[:space:]]*\$/auto ${LAN_IF}/" "$f"
        if [ "$DRY" = 0 ] && ! grep -Eq "^auto[[:space:]]+$LAN_IF\$" "$f"; then
            note "WARNING: $f declares $LAN_IF but not as allow-hotplug -- set it to auto by hand (install.md section 7)"
        fi
    else
        printf 'auto %s\niface %s inet dhcp\n' "$LAN_IF" "$LAN_IF" | put /etc/network/interfaces.d/eth 0644 || true
    fi
}

step_updates() {
    local state
    step "security updates, never a reboot during a shift (section 7)"
    ensure_pkgs unattended-upgrades
    put /etc/apt/apt.conf.d/52-station 0644 <<'EOF' || note "the no-reboot rule is in place already"
Unattended-Upgrade::Automatic-Reboot "false";
EOF
    state="$(unit_state unattended-upgrades)"
    if [ "$state" = enabled ] && systemctl is-active --quiet unattended-upgrades 2>/dev/null; then
        note "enabled and running already"
    else
        run systemctl enable --now unattended-upgrades
    fi
}

step_sleep() {
    local t todo=()
    step "never sleep (section 7)"
    for t in sleep.target suspend.target hibernate.target hybrid-sleep.target; do
        [ "$(unit_state "$t")" = masked ] || todo+=("$t")
    done
    if [ "${#todo[@]}" -eq 0 ]; then
        note "masked already"
    else
        run systemctl mask "${todo[@]}"
    fi
}

step_journal() {
    local f=/etc/systemd/journald.conf
    step "the journal bounded at 200M (section 7)"
    if grep -qx 'SystemMaxUse=200M' "$f" 2>/dev/null; then
        note "bounded already"
        return 0
    fi
    run sed -i 's/^#\?SystemMaxUse=.*/SystemMaxUse=200M/' "$f"
    if [ "$DRY" = 0 ] && ! grep -qx 'SystemMaxUse=200M' "$f"; then
        note "WARNING: $f has no SystemMaxUse line to set -- add SystemMaxUse=200M under [Journal] by hand"
        return 0
    fi
    run systemctl restart systemd-journald
}

step_admin_groups() {
    local groups
    step "the admin reads the journal without root: adm, systemd-journal, no sudoers rule (section 7b)"
    groups=" $(id -nG "$ADMIN" 2>/dev/null || true) "
    if [[ "$groups" == *" adm "* && "$groups" == *" systemd-journal "* ]]; then
        note "$ADMIN is in both already"
    else
        run usermod -aG adm,systemd-journal "$ADMIN"
    fi
}

step_vt_lock() {
    step "lock the screen to the kiosk: no VT switch, no zap (section 7, last)"
    [ -d /etc/X11/xorg.conf.d ] || run install -d /etc/X11/xorg.conf.d
    if put /etc/X11/xorg.conf.d/10-kiosk.conf 0644 <<'EOF'
Section "ServerFlags"
    Option "DontVTSwitch" "true"
    Option "DontZap"      "true"
EndSection
EOF
    then BOOT_NEEDED=1; else note "in place already"; fi
}

# ----------------------------------------------------------------- section 7d
# The eGalax 0eef:0001 controller's interface directory, when there is one.
egalax_iface() {
    local d i
    for d in /sys/bus/usb/devices/*; do
        [ "$(cat "$d/idVendor" 2>/dev/null)" = 0eef ] || continue
        [ "$(cat "$d/idProduct" 2>/dev/null)" = 0001 ] || continue
        for i in "$d":*; do
            [ -e "$i" ] && { printf '%s\n' "$i"; return 0; }
        done
    done
    return 1
}
# The driver that interface is on now: usbhid, usbtouchscreen, or none.
egalax_driver() {
    local i
    i="$(egalax_iface)" || return 1
    if [ -L "$i/driver" ]; then basename "$(readlink -f "$i/driver")"; else printf 'none\n'; fi
}

step_touch() {
    local conf=/etc/modprobe.d/egalax-touch.conf
    step "an eGalax touch controller: one touch device, not three (section 7d)"
    # By name, so the admin runs the tap test as `sudo touch-egalax`.
    if put /usr/local/sbin/touch-egalax 0755 < "$HERE/touch-egalax.sh"; then
        note "touch-egalax is in /usr/local/sbin"
    fi
    # A PC where the tap test chose route B keeps usbhid: the file would undo it.
    if [ -f /etc/udev/rules.d/71-egalax-touch.rules ]; then
        note "route B is in place on this PC (71-egalax-touch.rules) -- $conf is not written"
        return 0
    fi
    # Always: on a PC without the controller the quirk and the install line
    # name a VID:PID that is not there, and nothing ever reads them. The text
    # comes from touch-egalax itself, so the two never disagree.
    if bash "$HERE/touch-egalax.sh" --print-modprobe | put "$conf" 0644; then
        # usbhid loads from the initramfs on Debian and reads its options there.
        run update-initramfs -u
        if egalax_iface >/dev/null; then
            note "the next boot puts the eGalax controller on usbtouchscreen; sudo touch-egalax does it now, with the tap test"
        else
            note "inert here: no eGalax controller on this PC"
        fi
    else
        note "$conf is in place already"
    fi
}

# ----------------------------------------------------------------- section 7c
step_grub() {
    local f=/etc/default/grub want
    step "row 1: no boot menu, one invisible second, a quiet console (sections 1 and 7c)"
    if [ ! -f "$f" ]; then
        note "SKIPPED: no $f"
        return 0
    fi
    want="$(grep -Ev '^(GRUB_TIMEOUT|GRUB_TIMEOUT_STYLE|GRUB_CMDLINE_LINUX_DEFAULT)=' "$f" || true)"
    want="${want}"$'\n''GRUB_TIMEOUT_STYLE=hidden'$'\n''GRUB_TIMEOUT=1'$'\n''GRUB_CMDLINE_LINUX_DEFAULT="quiet loglevel=3"'
    if [ "$want" = "$(cat "$f")" ]; then
        note "set already"
        return 0
    fi
    [ -f "$f.bak" ] || run cp "$f" "$f.bak"
    printf '%s\n' "$want" | put "$f" 0644 || true
    run update-grub
}

step_power_button() {
    step "row 2: the power button does nothing (section 7c)"
    # A drop-in, as robustness.sh writes it: an append to logind.conf stacks on
    # every run.
    if put /etc/systemd/logind.conf.d/station.conf 0644 <<'EOF'
[Login]
HandlePowerKey=ignore
HandleSuspendKey=ignore
HandleHibernateKey=ignore
EOF
    then BOOT_NEEDED=1; note "logind reads it at the next boot"; else note "in place already"; fi
}

step_wait_for_server() {
    local changed=0
    step "rows 8-9: the kiosk waits for the server and for the clock (section 7c)"
    put /usr/local/bin/wait-for-server 0755 <<'SH' && changed=1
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
    [ "$(unit_state systemd-time-wait-sync)" = enabled ] || run systemctl enable systemd-time-wait-sync
    printf '[Service]\nTimeoutStartSec=90s\n' \
        | put /etc/systemd/system/systemd-time-wait-sync.service.d/cap.conf 0644 && changed=1
    printf '[Unit]\nAfter=time-sync.target\n\n[Service]\nExecStartPre=/usr/local/bin/wait-for-server\n' \
        | put /etc/systemd/system/station-kiosk.service.d/wait.conf 0644 && changed=1
    # An older instance unit on this PC waits the same way.
    if [ -f /etc/systemd/system/station-kiosk@.service ]; then
        printf '[Unit]\nAfter=time-sync.target\n\n[Service]\nExecStartPre=/usr/local/bin/wait-for-server\n' \
            | put /etc/systemd/system/station-kiosk@.service.d/wait.conf 0644 && changed=1
    fi
    if [ "$changed" = 1 ]; then run systemctl daemon-reload; else note "in place already"; fi
}

step_nightly() {
    local changed=0
    step "row 11: the kiosk restarts at 03:30, so an updated Chromium runs (section 7c)"
    put /etc/systemd/system/station-kiosk-restart.timer 0644 <<'SH' && changed=1
[Unit]
Description=Restart the station kiosk nightly, so a replaced Chromium actually runs

[Timer]
OnCalendar=*-*-* 03:30:00
Persistent=true

[Install]
WantedBy=timers.target
SH
    # try-restart and a pattern: whichever kiosk unit this PC runs, the
    # instance-less one or an older instance, and never this service itself.
    put /etc/systemd/system/station-kiosk-restart.service 0644 <<'SH' && changed=1
[Unit]
Description=Restart the station kiosk

[Service]
Type=oneshot
ExecStart=/usr/bin/systemctl try-restart station-kiosk[.@]*
SH
    [ "$changed" = 1 ] && run systemctl daemon-reload
    if [ "$(unit_state station-kiosk-restart.timer)" = enabled ]; then
        note "the timer is enabled already"
    else
        run systemctl enable --now station-kiosk-restart.timer
    fi
}

step_hotplug() {
    local changed=0
    step "rows 6-7: a monitor plugged in later is switched on (section 7c)"
    put /usr/local/bin/kiosk-hotplug 0755 <<'SH' && changed=1
#!/bin/sh
export DISPLAY=:0 XAUTHORITY=/home/station/.Xauthority
su -s /bin/sh station -c 'xrandr --auto'
SH
    printf 'ACTION=="change", SUBSYSTEM=="drm", RUN+="/usr/local/bin/kiosk-hotplug"\n' \
        | put /etc/udev/rules.d/99-kiosk-hotplug.rules 0644 && changed=1
    if [ "$changed" = 1 ]; then run udevadm control --reload; else note "in place already"; fi
}

step_wake() {
    step "row 13: the wired card is armed for a wake from «Пристрої» (section 7c, «ПГ-3a»)"
    # The same row robustness.sh runs on an older box, called rather than
    # copied: it writes the 99-default.link drop-in, proves udev still names
    # the card as it is now, and takes the file back out when it does not.
    if run bash "$HERE/robustness.sh" --wake-only; then
        BOOT_NEEDED=1
        note "takes effect at the next boot"
    else
        note "FAILED: the card is not armed; the drop-in was taken back out -- the box is switched on by its button until this row passes"
        FAILS=$((FAILS + 1))
    fi
}

# ------------------------------------------------------------------ section 8
FAILS=0
CHECKS=0
check() {
    local label=$1
    shift
    CHECKS=$((CHECKS + 1))
    if "$@" >/dev/null 2>&1; then
        printf '      ok    %s\n' "$label"
    else
        printf '      FAIL  %s\n' "$label"
        FAILS=$((FAILS + 1))
    fi
}
owned_by_station() { [ "$(stat -c '%U %G' "$1")" = "station station" ]; }
is_enabled() { [ "$(unit_state "$1")" = enabled ]; }
is_masked() { [ "$(unit_state "$1")" = masked ]; }
kiosk_enabled() {
    is_enabled station-kiosk.service \
        || [ -n "$(enabled_instances)" ]
}
graphical_default() { [ "$(systemctl get-default 2>/dev/null)" = graphical.target ]; }
policy_parses() { python3 -c "import json,io; json.load(io.open('/etc/chromium/policies/managed/10-station.json', encoding='utf-8'))"; }
has_uk_locale() { grep -qix 'uk_UA\.utf8' <<<"$(locale -a 2>/dev/null || true)"; }
sshd_says() { grep -qx "$1" <<<"$(sshd -T 2>/dev/null || true)"; }
ruleset_has_ssh() { grep -q 'ip saddr 192.168.0.0/24 tcp dport 22 accept' <<<"$(nft list ruleset 2>/dev/null || true)"; }

step_acceptance() {
    step "the acceptance that needs no person (section 8, read-only)"
    check "/home/station is station station" owned_by_station /home/station
    check "/home/station/.config is station station" owned_by_station /home/station/.config
    check "Chromium is the Debian package at /usr/bin/chromium" test -x /usr/bin/chromium
    check "a kiosk unit is enabled" kiosk_enabled
    check "the PC boots into graphical.target" graphical_default
    check "LightDM logs station in" grep -qx 'autologin-user=station' /etc/lightdm/lightdm.conf.d/50-station.conf
    check "Chromium's policy parses" policy_parses
    check "uk_UA.UTF-8 is generated" has_uk_locale
    if [ "$SSH_SKIPPED" = 1 ]; then
        note "skip  sshd keys-only: no usable key yet (step above)"
    else
        check "sshd allows $ADMIN alone" sshd_says "allowusers $ADMIN"
        check "sshd refuses passwords" sshd_says "passwordauthentication no"
        check "sshd refuses root" sshd_says "permitrootlogin no"
    fi
    if [ "$FIREWALL_SKIPPED" = 1 ]; then
        note "skip  the firewall: an SSH session from outside 192.168.0.0/24 (step above)"
    else
        check "nftables is enabled" is_enabled nftables
        check "the loaded ruleset lets SSH in from 192.168.0.0/24" ruleset_has_ssh
    fi
    check "unattended-upgrades is enabled" is_enabled unattended-upgrades
    check "sleep.target is masked" is_masked sleep.target
    check "the VT lock is in place" test -f /etc/X11/xorg.conf.d/10-kiosk.conf
    check "GRUB waits one hidden second" grep -qx 'GRUB_TIMEOUT=1' /etc/default/grub
    check "the power button is ignored" grep -qx 'HandlePowerKey=ignore' /etc/systemd/logind.conf.d/station.conf
    check "wait-for-server is in place" test -x /usr/local/bin/wait-for-server
    check "systemd-time-wait-sync is enabled" is_enabled systemd-time-wait-sync
    check "the 03:30 restart timer is enabled" is_enabled station-kiosk-restart.timer
    check "touch-egalax is in place" test -x /usr/local/sbin/touch-egalax
    # A note, never a refusal: the PC works with the old touch, only worse.
    case "$(egalax_driver || true)" in
        "") ;;
        usbtouchscreen)
            printf '      ok    the eGalax controller is on usbtouchscreen, one touch device\n' ;;
        usbhid)
            if [ -f /etc/udev/rules.d/71-egalax-touch.rules ]; then
                printf '      ok    the eGalax controller is on usbhid, its mouse node ignored (route B)\n'
            else
                note "note  eGalax controller still on usbhid -- run touch-egalax"
            fi
            ;;
        *)
            note "note  the eGalax controller is on no driver, so there is no touch -- run touch-egalax" ;;
    esac
    if ! command -v xrandr >/dev/null 2>&1; then
        note "note  xrandr is not installed (x11-xserver-utils): the hotplug rule of rows 6-7 does nothing until it is -- test the monitor first, as install.md says"
    fi
    if [ "$FAILS" = 0 ]; then
        note "all $CHECKS checks passed"
    else
        note "$FAILS of $CHECKS checks failed -- read the lines above, repair, and run setup.sh again"
    fi
}

# ---------------------------------------------------- the agent, optional, last
step_agent() {
    local dir="$HERE/station-agent" code=""
    step "the print agent, and its enrolment by a code typed here (scripts/station-agent)"
    # Without a code bootstrap.sh installs and configures and enrols nothing.
    # The code is never handed to it: bootstrap.sh would carry it in its argv
    # and print it.
    run bash "$dir/bootstrap.sh"
    if [ -f /etc/prometheya-agent/agent.key ]; then
        note "enrolled already: the key is in place"
        return 0
    fi
    if [ "$DRY" = 1 ]; then
        note "+ read the enrolment code at the terminal (not shown), enrol as printagent, bootstrap.sh again to start the agent"
        return 0
    fi
    [ -r /dev/tty ] || die "no terminal to type the code at -- run it with ssh -t"
    printf '      The enrolment code from «Додати ПК» (Принтери -> Принтери столів), not shown as you type: '
    IFS= read -r -s code </dev/tty || code=""
    printf '\n'
    if [ -z "$code" ]; then
        note "no code typed: the agent is installed, not enrolled -- mint a code and run setup.sh --enrol again"
        return 0
    fi
    if ! [[ "$code" =~ ^[A-Za-z0-9-]{4,40}$ ]]; then
        code=""
        die "that is not an enrolment code (letters, digits, a dash) -- nothing was sent; run setup.sh --enrol again"
    fi
    systemctl stop prometheya-print-agent 2>/dev/null || true
    # In the environment, not the argv: /proc/<pid>/environ is readable by the
    # process's own user and root only, the argv by everybody on the PC.
    if ! AGENT_ENROLL_CODE="$code" runuser -u printagent -- /usr/local/bin/prometheya-agent enroll; then
        code=""
        die "the code was refused (single-use, 15 minutes) -- «Новий код» on the PC's row, then setup.sh --enrol again"
    fi
    code=""
    # The key is there now, so this run starts the agent and checks it.
    run bash "$dir/bootstrap.sh"
}

# ---------------------------------------------------------------------- main
preflight
step_packages
step_locale
step_user
step_openbox_menu
step_autologin
step_policy
step_unit
step_first_start
step_ssh
step_firewall
step_cable
step_updates
step_sleep
step_journal
step_admin_groups
step_vt_lock
step_touch
step_grub
step_power_button
step_wait_for_server
step_nightly
step_hotplug
step_wake
step_acceptance
[ "$ENROL" = 1 ] && step_agent

printf '\nWhat is left for a person (install.md):\n'
printf '  - reboot; the brigadier types the tablet password at the screen once (section 6)\n'
printf '  - the table sticker scanned on this PC tells it which table it is («О-4»)\n'
printf '  - section 8, items 2-8, and the thirteen rows of 7c, at the PC\n'

if [ "$DRY" = 1 ]; then
    printf '\nDry run: nothing was changed.\n'
    [ "$DRY_REFUSED" = 1 ] && exit 1
    exit 0
fi
if [ "$REBOOT" = 1 ]; then
    if [ "$FAILS" = 0 ]; then
        printf '\nRebooting now.\n'
        systemctl reboot
    else
        printf '\nNot rebooting: %s checks failed.\n' "$FAILS"
        exit 1
    fi
elif [ "$BOOT_NEEDED" = 1 ]; then
    printf '\nReboot to start the kiosk: sudo reboot\n'
fi
[ "$FAILS" = 0 ]
