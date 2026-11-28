#!/bin/bash
# Move the plant server's 192.168.0.109 from Wi-Fi (wlp1s0) to the cable (eno1) and keep
# Wi-Fi as the fallback («И-11a», plan P-171 D4-D6). Written on the server 24.10.2026 as
# /home/svob/to_cable.sh and never run; moved into the repository 28.11.2026.
#
# No router change is needed. The address is set in the server itself: the Wi-Fi profile
# already holds 192.168.0.109/24 as a manual address, and this script writes the same
# manual address, gateway and DNS into the wired profile. The router's DHCP reservation
# for .109 stays exactly as it is - its only job is to keep the address away from every
# other device. (The 24.10 header asked for the reservation to be moved to eno1's MAC;
# that is not needed and is not done.)
#
# Copy this file and 50-prometheya-uplink side by side into /home/svob/, put the cord into
# eno1, then run it detached as root, so a dropped SSH session cannot stop it half-way:
#   sudo systemd-run --unit=prometheya-to-cable --collect /bin/bash /home/svob/to_cable.sh
# The log is to_cable.txt beside the script.
# Exit 0: .109 on the cable, Wi-Fi down, the dispatcher installed.
# Exit 1: refused before the first change - nothing changed.
# Exit 2: a step failed after the first change, and everything was put back on Wi-Fi.
# The on-site acceptance and the rollback by hand: scripts/server/README.md.
set -u
# A fixed PATH for a root script; the seam lets the tests put their stubs first.
PATH="${TO_CABLE_PATH:-/usr/sbin:/usr/bin:/sbin:/bin}"
HERE=$(dirname "$(readlink -f "$0")")
LOG="$HERE/to_cable.txt"
exec >"$LOG" 2>&1
WIFI=ZAKARPATTIA
WIFI_IF=wlp1s0
WIRED="Wired connection 1"
WIRED_IF=eno1
ADDR=192.168.0.109
SITE=svarog.net.ua
DISPATCHER=50-prometheya-uplink
DISPATCHER_DIR="${TO_CABLE_DISPATCHER_DIR:-/etc/NetworkManager/dispatcher.d}"

say() { echo "$(date +%H:%M:%S) $*"; }
on() { ip -4 -o addr show dev "$1" | grep -q " $ADDR/"; }
addrs() { ip -4 -o addr show dev "$1" | awk '{print $4}' | tr '\n' ' '; }
# LOWER_UP is the kernel's carrier flag - the same fact as /sys/class/net/eno1/carrier.
linked() { ip -o link show dev "$1" 2>/dev/null | grep -q LOWER_UP; }
field() { nmcli -g "$2" connection show "$1" 2>/dev/null; }
health() { curl -s -o /dev/null -w '%{http_code}' --max-time 5 "https://$SITE/health"; }
split_dns() { dig +short @"$ADDR" "$SITE" 2>/dev/null | tr '\n' ' '; }
finish() { chmod 644 "$LOG"; exit "$1"; }
refuse() {
  say "REFUSED: $* Nothing changed."
  finish 1
}
# The neighbours (the router's port forward, every station) learn the new MAC for .109 now
# instead of by their own ARP timers.
announce() {
  if command -v arping >/dev/null; then
    arping -q -U -c 2 -I "$1" "$ADDR" >/dev/null 2>&1
    say "ARP: $ADDR announced on $1"
  else
    say "ARP: no arping on this host - neighbours relearn $ADDR by their own timers"
  fi
}

say "start; eno1: $(addrs "$WIRED_IF"); wlp1s0: $(addrs "$WIFI_IF")"

# --- Refusals: each one leaves the server exactly as it was. ---
[ "$(id -u)" = 0 ] || refuse "not root - run it through sudo systemd-run (see the header)."
if ! linked "$WIRED_IF"; then
  refuse "eno1 has no link - the cable is not in, or the Deco port is dead."
fi
if ufw status | grep -q "on $WIFI_IF"; then
  say "REFUSED: a firewall rule is tied to wlp1s0 - it would stop working on the cable. Nothing changed."
  ufw status | grep "on $WIFI_IF"
  finish 1
fi
# D4: the address lives in the profiles, not in the router. Both must carry it.
WIFI_METHOD=$(field "$WIFI" ipv4.method)
WIFI_ADDRS=$(field "$WIFI" ipv4.addresses)
GW=$(field "$WIFI" ipv4.gateway)
DNS=$(field "$WIFI" ipv4.dns)
if [ "$WIFI_METHOD" != manual ] || [ "$WIFI_ADDRS" != "$ADDR/24" ] || [ -z "$GW" ]; then
  refuse "the Wi-Fi profile $WIFI is '$WIFI_METHOD $WIFI_ADDRS gw $GW', not a manual $ADDR/24 with a gateway - the fallback would come up on another address."
fi
[ -n "$(field "$WIRED" connection.id)" ] || refuse "there is no profile '$WIRED'."
# The dispatcher reacts to NetworkManager taking eno1 down when its carrier drops; a config
# that ignores the carrier would keep a dead cable "up" and the fallback would never fire.
# A duplicate-address check would refuse the cable while Wi-Fi still holds .109 at boot.
NM_CONFIG=$(NetworkManager --print-config 2>/dev/null | grep -E '^[[:space:]]*(ignore-carrier|ipv4\.dad-timeout)[[:space:]]*=' | grep -vE '=[[:space:]]*(0|-1|false|no)?[[:space:]]*$')
if [ -n "$NM_CONFIG" ]; then
  refuse "NetworkManager's config sets '$NM_CONFIG' - the fallback depends on the defaults."
fi
case "$(systemctl is-enabled NetworkManager-dispatcher.service 2>/dev/null)" in
  enabled | static | alias | indirect) ;;
  *) refuse "NetworkManager-dispatcher.service is not enabled - the fallback would never run." ;;
esac
if [ ! -f "$HERE/$DISPATCHER" ] || ! bash -n "$HERE/$DISPATCHER"; then
  refuse "$DISPATCHER is not beside this script, or bash cannot parse it."
fi
# The checks after the move are compared with these; a failing one now would prove nothing.
HEALTH_BEFORE=$(health)
[ "$HEALTH_BEFORE" = 200 ] || refuse "https://$SITE/health answers '$HEALTH_BEFORE' before the move."
if command -v dig >/dev/null; then
  DNS_BEFORE=$(split_dns)
  case " $DNS_BEFORE" in
    *" $ADDR "*) ;;
    *) refuse "the split DNS on $ADDR answers '$DNS_BEFORE' for $SITE before the move." ;;
  esac
fi

# --- The move. From here on a failure puts everything back. ---
OLD_METHOD=$(field "$WIRED" ipv4.method)
OLD_ADDRS=$(field "$WIRED" ipv4.addresses)
OLD_GW=$(field "$WIRED" ipv4.gateway)
OLD_DNS=$(field "$WIRED" ipv4.dns)
OLD_DAD=$(field "$WIRED" ipv4.dad-timeout)
OLD_WIRED_AUTO=$(field "$WIRED" connection.autoconnect)
OLD_WIFI_AUTO=$(field "$WIFI" connection.autoconnect)
INSTALLED_NOW=0
[ -e "$DISPATCHER_DIR/$DISPATCHER" ] || INSTALLED_NOW=1

rollback() {
  say "ROLLBACK: $1 - Wi-Fi back on $ADDR"
  if [ "$INSTALLED_NOW" = 1 ]; then
    rm -f "$DISPATCHER_DIR/$DISPATCHER"
    say "dispatcher removed"
  fi
  nmcli con mod "$WIRED" ipv4.method "$OLD_METHOD" ipv4.addresses "$OLD_ADDRS" \
    ipv4.gateway "$OLD_GW" ipv4.dns "$OLD_DNS" ipv4.dad-timeout "$OLD_DAD" \
    connection.autoconnect "$OLD_WIRED_AUTO"
  nmcli con mod "$WIFI" connection.autoconnect "$OLD_WIFI_AUTO"
  nmcli con down "$WIRED"
  nmcli con up "$WIFI"
  for _ in $(seq 1 30); do on "$WIFI_IF" && break; sleep 1; done
  if ! on "$WIFI_IF"; then
    # The profile is a manual .109 (refused otherwise above), so a second activation is the repair.
    say "Wi-Fi came up as '$(addrs "$WIFI_IF")' - one more activation"
    nmcli con up "$WIFI"
    for _ in $(seq 1 30); do on "$WIFI_IF" && break; sleep 1; done
  fi
  announce "$WIFI_IF"
  systemctl restart dnsmasq
  say "after rollback: wlp1s0 $(addrs "$WIFI_IF"); health $(health)"
  finish 2
}

say "wired profile: manual $ADDR/24, gateway $GW, DNS $DNS (copied from $WIFI)"
nmcli con mod "$WIRED" ipv4.method manual ipv4.addresses "$ADDR/24" ipv4.gateway "$GW" \
  ipv4.dns "$DNS" ipv4.dad-timeout 0 connection.autoconnect yes ||
  rollback "the wired profile could not be written"
say "Wi-Fi down"
nmcli con down "$WIFI"
say "cable up"
nmcli con up "$WIRED"
for _ in $(seq 1 30); do on "$WIRED_IF" && break; sleep 1; done

if ! on "$WIRED_IF" || ! ping -c 3 -W 1 -I "$WIRED_IF" "$GW" >/dev/null; then
  rollback "the cable did not carry $ADDR to the gateway (eno1: '$(addrs "$WIRED_IF")')"
fi
announce "$WIRED_IF"

# D5: Wi-Fi is not switched off for good - the dispatcher keeps it as the fallback.
install -o root -g root -m 0755 "$HERE/$DISPATCHER" "$DISPATCHER_DIR/$DISPATCHER" ||
  rollback "the dispatcher could not be installed"
say "dispatcher installed: $DISPATCHER_DIR/$DISPATCHER"
nmcli con mod "$WIFI" connection.autoconnect yes
systemctl restart dnsmasq
sleep 2

if command -v dig >/dev/null; then
  DNS_AFTER=$(split_dns)
  say "DNS on $ADDR: $DNS_AFTER"
  case " $DNS_AFTER" in
    *" $ADDR "*) ;;
    *) rollback "the split DNS answers '$DNS_AFTER' on the cable" ;;
  esac
else
  say "DNS: no dig on this host - $(getent hosts "$SITE")"
fi
# The public name goes out through the router's hairpin and back over the cable; the
# router may take a few seconds to drop the Wi-Fi card's MAC.
HEALTH_AFTER=""
for _ in $(seq 1 12); do
  HEALTH_AFTER=$(health)
  [ "$HEALTH_AFTER" = 200 ] && break
  sleep 5
done
say "health: $HEALTH_AFTER"
[ "$HEALTH_AFTER" = 200 ] || rollback "https://$SITE/health answers '$HEALTH_AFTER' on the cable"

say "DONE: $ADDR on eno1; Wi-Fi down, its profile kept with autoconnect on; $DISPATCHER brings it back if the cable drops"
finish 0
