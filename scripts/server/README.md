# The plant server's uplink: the cable first, Wi-Fi as the fallback («И-11a»)

The design is plan P-171 (27.11.2026), D4–D6. The server holds one address, `192.168.0.109`. It
is a **manual** address in both NetworkManager profiles. The router's DHCP reservation for .109
stays as it is: its only job is to keep the address away from every other device. The cable
needs **no router change**.

| Thing | On the server |
|---|---|
| Wi-Fi card, profile | `wlp1s0`, `ZAKARPATTIA`: manual 192.168.0.109/24, gateway .1, DNS .1 and 1.1.1.1; since 28.11.2026 09:36 also powersave `disable`, autoconnect-retries `0` (stage 0, D1) |
| Wired card, profile | `eno1`, `Wired connection 1`: DHCP, priority −999 until the script runs |
| Split DNS | `dnsmasq` on the host, `listen-address=192.168.0.109`, `bind-interfaces` (`scripts/host/`, `docs/network-pilot.md`) |
| Firewall | `ufw`, no rule may name `wlp1s0` |

## The two files

- **`to_cable.sh`** — the cutover, run once, as root, detached. It refuses and changes nothing
  (exit 1) when: it is not root; `eno1` has no carrier; a `ufw` rule is tied to `wlp1s0`; the
  Wi-Fi profile is not a manual 192.168.0.109/24 with a gateway; the wired profile is missing;
  NetworkManager's config sets `ignore-carrier` or `ipv4.dad-timeout`; the dispatcher service is
  not enabled; the dispatcher file is not beside it or does not parse; `/health` is not 200 or the
  split DNS does not answer .109 *before* the move. Then it copies the Wi-Fi profile's address,
  gateway and DNS into the wired profile (manual, duplicate-address check off, autoconnect on),
  takes Wi-Fi down, brings the cable up, waits up to 30 s for .109 on `eno1`, pings the gateway
  through `eno1`, announces .109 by ARP, installs the dispatcher, leaves Wi-Fi's autoconnect **on**,
  restarts `dnsmasq`, and requires the split DNS to answer .109 and `https://svarog.net.ua/health`
  to answer 200 within a minute. Any failure after the first change is the full rollback (exit 2):
  the dispatcher removed if this run installed it, the wired profile's own earlier values written
  back, the cable down, Wi-Fi up on .109, `dnsmasq` restarted. The log is `to_cable.txt` beside it.
- **`50-prometheya-uplink`** — the NetworkManager dispatcher, installed as
  `/etc/NetworkManager/dispatcher.d/50-prometheya-uplink`, `root:root 0755`. Cable up holding .109 →
  the Wi-Fi profile down. Wi-Fi up while the cable holds .109 → Wi-Fi down again. Cable down → the
  Wi-Fi profile up. After each switch: `systemctl try-restart dnsmasq` and an ARP announcement of
  .109 on the card that now holds it. It reads only `up`/`down` on `eno1` and `wlp1s0`, changes only
  `ZAKARPATTIA`, and writes one line per act to `journalctl -t prometheya-uplink`; nothing is
  written when no act is needed. During a shutdown it does not bring Wi-Fi up.

Both are pinned by `Backend/tests/test_server_uplink_scripts.py` (stubs on PATH, nothing touches
a network).

## On site (D6), with the plant idle

From the laptop, in the repository:

```
scp scripts/server/to_cable.sh scripts/server/50-prometheya-uplink svob@192.168.0.109:/home/svob/
```

Then the cord goes from a free Deco LAN port into `eno1` (Ш-41). On the server, the owner types
the sudo password:

```
sudo systemd-run --unit=prometheya-to-cable --collect /bin/bash /home/svob/to_cable.sh
```

The SSH session over Wi-Fi drops for a few seconds; reconnect to `192.168.0.109` — the same
address, now on the cable. `cat ~/to_cable.txt` ends in `DONE` (exit 0), `REFUSED` (nothing
changed; the line says why) or the rollback's last line (exit 2; Wi-Fi is back).

| | Step | The reads | Passes when |
|---|---|---|---|
| A | cord in, the script run | `ip -br -4 addr show eno1; ip -br -4 addr show wlp1s0` · `nmcli -t -f NAME,DEVICE connection show --active` · `curl -s -o /dev/null -w '%{http_code}\n' https://svarog.net.ua/health` | .109 on `eno1`, nothing on `wlp1s0`, `ZAKARPATTIA` not active, 200 |
| B | cord out for 20 s; from the laptop on the plant Wi-Fi `ping 192.168.0.109` and the site in a browser | `journalctl -t prometheya-uplink --since -2min` · `ip -br -4 addr show wlp1s0` · `/health` | `cable down on eno1 - Wi-Fi profile ZAKARPATTIA brought up`, then `Wi-Fi carries 192.168.0.109`; .109 on `wlp1s0`; the site answers within 15 s of the cord coming out |
| C | cord back | the same three reads as A, and the journal | `cable up with 192.168.0.109 on eno1 - Wi-Fi profile ZAKARPATTIA taken down`; A's state again |
| D | `sudo reboot` | A's reads, and `journalctl -b -t prometheya-uplink` | A's state; whatever order the cards came up in, at most one line per switch |

If B fails because the journal shows no `cable down` line, NetworkManager kept `eno1` up without
a carrier: `journalctl -u NetworkManager --since -5min | grep eno1` names the state it kept. The
plant is still on the cable then; put the cord back and bring the finding to the plan.

Each step's lines go into `docs/network-pilot.md` the same day; an unmeasured number is not
written there.

## Rollback by hand

The script's own rollback covers a failed run. To undo a run that ended in `DONE`, on the server:

```
sudo rm /etc/NetworkManager/dispatcher.d/50-prometheya-uplink
sudo nmcli con mod "Wired connection 1" ipv4.method auto ipv4.addresses "" ipv4.gateway "" ipv4.dns "" ipv4.dad-timeout -1
sudo nmcli con down "Wired connection 1"
sudo nmcli con up ZAKARPATTIA
sudo systemctl restart dnsmasq
```

and take the cord out. The Wi-Fi profile was never changed except its autoconnect, which stays on.
