# The pilot network — three tables and the server

What the plant buys and wires for the three-table pilot, why the shape is what it is, and the six
tests that end the day. Designed 18.09.2026 (batch О-1 in the plan file). The hundred-point
build-out is a separate document, `docs/network-100.md`, and nothing bought here is thrown away
when that day comes.

## What the machines said on 18.09.2026

Two measured facts decided the whole design.

- **The ERP host is on Wi-Fi.** On `192.168.0.109`: `eno1` reports `speed=-1 state=down`, `wlp1s0`
  reports `state=up`. Every phone, every station and every print agent reaches the database over
  the far router's radio. The pilot's first job is to put the server on a cable.
- **A station has no radio.** The HP t520 (BIOS L41 v01.03) has one network interface, `enp1s0`,
  1000 Mb/s full duplex, and no wireless hardware of any kind — not a PCI device, not a USB
  adapter. A station is cabled or it is not on the network. The offline-install block in
  `scripts/station-kiosk/install.md` is the recovery path for a machine installed before its cable
  arrived, never the route.

This reverses the decision of the morning of 18.09.2026 («the pilot runs on the plant Wi-Fi,
cabling at the 50-plus scale-out»). The owner reversed it the same evening, after the first
station was accepted and the hall was measured.

## The decision

The owner's shape was right: the router sits far from every zone, so pulling one cable per zone
to the router is not the answer. A zone gets its own node, the node receives the network
wirelessly, and inside the zone everything is cable.

What fails in the naive version of that shape is the uplink. An ordinary consumer router in
«client» or «WISP» mode is not a bridge: it NATs or proxy-ARPs the machines behind it, so the
plant's DHCP reservations by MAC — the way every station gets its address — stop reaching the
PCs. Three such islands also put three radios plus every phone on one consumer access point at
the far end of the hall.

The correct form of the same idea is a **mesh whose nodes have wired ports**. Every node is its
zone's access point for phones and its cable outlet for machines; the backhaul between nodes is a
dedicated link and is MAC-transparent, so a reservation by MAC still works; one SSID with
802.11k/v/r roaming means a phone bound at assembly still has the network at soldering; a node
out of reach of the main one chains through its neighbour; and when the cable day arrives the same
nodes take an Ethernet backhaul with no replacement.

Chosen: **TP-Link Deco X50, 3-pack** (Wi-Fi 6 AX3000, three gigabit ports per node). The fallback
the day it is out of stock is the **Deco X20 3-pack** (two ports per node, which the TL-SG108
covers).

Where a node stands: 1.5–2 m above the floor, in line of sight of the node it chains to, never
behind or inside a metal rack. Spot welding is noisy on 5 GHz, so the welding zone's node is
accepted by the ping test from a welding bench while the welder works, not by its position alone.
(Moved 06.10.2026 from the retired owner page «Корзина пилота QR»; nothing else on that page
outlived the cart of 23.09.2026.)

Rejected, and why: three consumer routers in client/WISP mode (they break reservation by MAC);
MikroTik station-bridges (RouterOS on both ends and CAPsMAN, about ₴20,600 against ₴12,600, and
more configuration than a one-day prototype earns — that family is the hundred-point core, named
in `docs/network-100.md`).

## Topology

```
ISP -- TP-Link (router, DHCP, reservations; its own Wi-Fi switched OFF once the mesh is up)
          | cable
       Deco A (main, AP mode) -- cable -- server eno1   (or Deco D beside the server if it is far)
          ) ) )  mesh backhaul, chained where a zone cannot see the main node
       Deco B  soldering  -- TL-SG108 (8 ports) -- PC s1_1  (+ 7 free outlets)
       Deco C  welding    -- TL-SG108 (8 ports) -- PC w1_1  (+ 7 free outlets)
       Deco A  assembly   -- node port          -- PC a1_1  (print host only: the Godex on its USB)
                          ) ) ) Wi-Fi           -- tablet a1_1 (the station page; the scanner on its hub)
```

At assembly the table is the tablet since «Т-6» (owner, 27.09.2026): it runs the station page in
Fully Kiosk on Wi-Fi and the Combo scanner hangs on its USB-C hub; the mini-PC beside it stays only
the print host for the USB Godex until that table's printer is a network one.

## The six rules that make it work

1. The main Deco is **wired** to the TP-Link and set to **AP mode**. The TP-Link keeps DHCP, the
   reservations and the 80/443 forwards; the split DNS runs on the server itself until the
   gateway exists (below, «Split DNS on the server») — the gateway decision of batch М
   (`docs/stations.md`, week-0 step 4) is untouched by this document.
2. A satellite is placed where the app shows a good link to its previous node. A zone that cannot
   see the main node gets a hop, not a longer cable.
3. **The TP-Link's own radio is switched off** once the mesh carries every phone. Two access points
   with one SSID and different behaviour is the class of fault that hid the router's hairpin for a
   week in August.
4. The server goes on the **cable with Wi-Fi as its fallback** (P-171, 27.11.2026, replacing the
   reservation-and-Wi-Fi-left-down of 18.09). The host runs NetworkManager, and `192.168.0.109` is
   a **manual** address in the Wi-Fi profile `ZAKARPATTIA`; `scripts/server/to_cable.sh` writes
   the same manual address, gateway and DNS into the wired profile and installs a dispatcher that
   keeps the address on one card — the cable while it has a carrier, Wi-Fi when it does not. **No
   router change**: the AX53's reservation for .109 stays the Wi-Fi card's and only keeps the
   address away from every other device. The order on site, the four acceptance reads and the
   rollback: `scripts/server/README.md`. With the plant idle.
5. **A station is never on Wi-Fi.** It has no radio. Its cable goes to its zone's node or to the
   TL-SG108 beside it.
6. The two TL-SG108 give each zone the eight outlets the owner asked for now, and become the desk
   switches of the hundred-point design later, when a zone switch takes their uplink.

## Installing the Deco X50 set (the owner's steps, 16.10.2026)

The 3-pack arrived on 16.10.2026; the layout is the owner's of 11.10 (the plan file, «11.10.2026 ≈
14:30», decision 7). Checked against TP-Link's own pages (FAQ 1464 the LEDs, 1842 and 2399 AP mode
and what stops working in it, 1794 wired backhaul, 1446 the signal, 3753 the old router's radio,
1447 a unit that will not join; the X50 setup guide, document 27326).

1. **Where.** Deco 1 (main) beside the AX53 on a 2 m cable into any AX53 LAN port — all three X50
   ports are auto-sensing. Deco 2 at soldering and holder assembly, near the server; no cable to
   the router. Deco 3 at welding, at the far end of the hall; it takes its signal from Deco 2 by
   itself. All three on a shelf or a table at one height, never on the floor, a metal rack or
   inside a cabinet.
2. **Setup.** The Deco app under the owner's own TP-Link ID (a «manager» account cannot add
   units). Deco 1 powered first; after ≈ 2 min its LED pulses blue → «Add Deco» → Deco X50;
   connection type DHCP. **The SSID and the password are the AX53's own** (the owner types them),
   so phones, the TV and the server reconnect without being touched. Then Deco 2 and Deco 3 one
   at a time, each powered at its place, each «Add Deco» when it pulses blue. A firmware update
   offered by the app is installed (pulsing green — do not unplug).
3. **AP mode.** More → Advanced → Operation Mode → Access Point; ≈ 2 min, solid green. The AX53
   keeps DHCP, the MAC reservations and the forwards; nothing is configured on the Decos
   (rule 1 above). In AP mode the Deco's own parental controls, QoS, reservations and port
   forwarding are off — the plant uses none of them.
4. **The AX53's radio off the same hour** (rule 3): Wireless → untick «Enable» on 2.4 GHz and
   5 GHz → Save. A minute later a phone on Wi-Fi opens the site and the server answers on
   `192.168.0.109`.
5. **The PCs.** The solderer's and the holder assembler's PCs into two ports of Deco 2; the
   welder's into a port of Deco 3. The server stays on Wi-Fi until its cable (rule 4), an
   idle-hour step of its own.
6. **Check.** All three units green in the app; Deco 2 and Deco 3 each show their source and
   ≥ 2 bars («Fair Signal» = move it closer); each PC appears in «Пристрої» within a minute of
   booting.
7. **If.** A unit that will not join: bring it next to Deco 1 (or cable it to Deco 1) while it
   is added, then take it back. Pulsing red: it lost the main — closer to Deco 2 or Deco 1. Solid
   red: press Reset for 1 s, wait 2 min, add it again. Deco 3 weak from Deco 2: move Deco 2
   towards the middle of the hall or run a cable Deco 2 → Deco 3 into any port — in AP mode a
   satellite may be wired to another satellite and the cable takes over by itself. A TL-SG108
   between a Deco and the PCs is on TP-Link's verified list.
8. **Later, not on install day:** a long cable AX53 → Deco 2 (a wired backhaul: the wireless hop
   halves the throughput — nothing for scans, something for the TV and the phones); the server's
   cable into a Deco port near it (rule 4, no router change); the split DNS step below does not depend on the
   Decos.

What the app showed (the bars per unit, the hops) is written back here when the owner reports it.

**Done on 24.10.2026, ≈ 12:30–12:56, by the owner (card Ш-14, В-33 «a»).** The app shows the
network «ZAKARPATTIA» — the AX53's own name and password — on three nodes in AP mode (only the
«Сетевое» and «Подробнее» tabs are left; the router-only «Защита» and «Родительский контроль» are
gone): «Главный» with 13 clients, `Deco_8A90` with 6–7 and a green link icon, `Deco_CA0C` with 2
and a yellow one. Both satellites link straight to the main by air, so Deco 3 does **not** take its
signal from Deco 2 as step 1 planned. Read from the server at 13:00: `wlp1s0` on BSSID
`EC:B9:31:CB:8A:93` (`Deco_8A90`, 5 GHz, channel 48, signal 73 against 60 on the AX53), still
`192.168.0.109`, `/health` 200; the AX53's BSSID `3C:78:95:1E:C5:1E` is gone from the scan, so its
radio is off; the last hour's access log has 10 hairpin lines against 371 direct (split DNS above).
The HomeShield / Norton 360 offer (a free year, then ₴6,599.99 a year) is declined — it does nothing
in AP mode. Still open: which node is Deco 2 and which Deco 3 (the label's last four MAC
characters); `Deco_CA0C`'s bars — two or more stays as it is, «Fair Signal» goes to «Connection
Preference» → the source Deco ([TP-Link FAQ 3480](https://www.omadanetworks.com/ca/support/faq/3480/);
absent on X50 hardware v2 by TP-Link forum reports) or to the cable Deco 2 → Deco 3 of step 7;
steps 5 and 6 (the PCs, «Пристрої»).

## The six tests that end the pilot day

| # | Test | Passes when |
|---|---|---|
| 1 | `ping -c 200 192.168.0.109` from each PC while the welder welds and the solderer solders | loss ≤ 1 % — the welding-EMI question, answered by measurement rather than assumed |
| 2 | On the server: `ip -br addr`, then the cord out and back (`scripts/server/README.md`, A–D) | `eno1` up, `wlp1s0` down, one address `192.168.0.109`; with the cord out the same address on `wlp1s0` |
| 3 | A phone bound at `a1_1` is carried to `s1_1` | the cabinet still loads, and `docker compose logs frontend` shows the phone's own `192.168.0.x`, not the WAN address |
| 4 | A table sticker scanned from each zone | the bind screen opens |
| 5 | The TP-Link's radio switched off | every phone is still on the plant SSID |
| 6 | The twelve robustness checks of `scripts/station-kiosk/install.md` («Robustness») | run once per PC |

What each test measured is written back into this file the same evening. An unmeasured number is
not recorded here.

## Split DNS on the server

Decided 03.10.2026 (the owner's pick of three, plan row A3). The TP-Link cannot hold a local
record and the Deco in AP mode serves no DNS, so until the gateway of `docs/network-100.md` is
bought, `dnsmasq` on the server answers `svarog.net.ua → 192.168.0.109` and forwards every other
name to the router and to 1.1.1.1. It costs nothing and is undone in one command.

**Why it is needed.** Without it a phone, a tablet or a station inside the plant resolves the
public address and goes out through the router's hairpin NAT, which replaces its address with the
WAN address. Measured on 03.10.2026: of 626 frontend access-log lines in 24 hours, **421 came from
`95.46.73.84` and none from a `192.168.0.x` address** — the whole floor reaches the server as one
client. The per-address limits (`production_bind`, `station_badge`, `label_print`) then count the
plant as one person, and the factory-LAN gate passes only because `FACTORY_LAN_CIDRS` lists that
WAN address — which also passes anything else that can reach it.

**The PC move from «Пристрої» depends on it too** («О-4b» door 2, `docs/stations.md` «Moving a
PC»). A station page is matched to its PC row by address: the page's beat arrives from the
browser's address, the agent's poll from the agent's, and on one machine with one DHCP
reservation the two are the same. Through the hairpin every page arrives as `95.46.73.84`, no PC
row holds that address, and every page is listed under «Сторінки без ПК у списку» instead of on
its PC — still movable from there by its own id, but nothing on the PC's row says which table it
shows. The match starts working on the day a station resolves `svarog.net.ua → 192.168.0.109`.

**What the server looked like before** (read-only, 03.10.2026): Linux Mint 22.3; `dnsmasq-base`
2.90 installed (`network-manager` and `ubuntu-fan` depend on it), no `dnsmasq` service; port 53 held only by
`systemd-resolved` on `127.0.0.53` and `127.0.0.54`; `ufw` active; `/etc/dnsmasq.d/ubuntu-fan`
present with `bind-interfaces`; `/sbin/resolvconf` is `resolvectl`; the server's address on
`wlp1s0` (Wi-Fi), `eno1` down.

**The two files**, both in `scripts/host/`, each explaining its own lines:
- `dnsmasq-prometheya.conf` → `/etc/dnsmasq.d/prometheya.conf`: listens on `192.168.0.109`
  only, `bind-interfaces` (the fan file sets it, and dnsmasq refuses `bind-dynamic` beside it),
  upstreams `192.168.0.1` and `1.1.1.1`, `no-hosts`, the one `address=` record.
- `dnsmasq-prometheya-unit.conf` → `/etc/systemd/system/dnsmasq.service.d/prometheya.conf`:
  `Restart=on-failure` every 5 s, because with `bind-interfaces` dnsmasq exits with code 2 when
  the Wi-Fi address is not up yet after a power loss; and `DNSMASQ_EXCEPT=lo`, which stops the
  package from registering `127.0.0.1` as the host's own resolver.

Rehearsed in an `ubuntu:24.04` container with the package the server would install
(`dnsmasq 2.91-0ubuntu0.24.04.1`), the fan file and the package's own start helper: the syntax
check passes; started before the address exists it exits 2; started after it listens on
`192.168.0.109:53` (UDP and TCP) and nothing else; `svarog.net.ua` and `www.svarog.net.ua` answer
the server's address, AAAA answers empty (NOERROR), other names are forwarded, a PTR for a
`192.168.0.x` address answers NXDOMAIN, and the resolvconf step is skipped.

**The name is never asked outside (14.12.2026).** The rehearsal above read «AAAA answers empty» with
a live upstream, and that empty answer came from the upstream: since dnsmasq 2.86 an `address=` line
with an IPv4 address answers A only, and AAAA and HTTPS are forwarded. On 14.12.2026 the plant was
without internet from 14:26:31 to 14:40:02 (NetworkManager, `CONNECTED_SITE` to `CONNECTED_GLOBAL`),
so every lookup of `svarog.net.ua` waited 5 s for the AAAA. The print agent opens a connection per
request, two per sticker: runs 647 (table 1_1) and 648 (table 1_0), 50 stickers each, took 6 min 57 s
and 6 min 33 s, 10.2 s a sticker against 0.2 s; every page on the floor was slower the same way.
`local=/svarog.net.ua/` keeps the whole name on the server. Proved with the server's own dnsmasq 2.91
and a dead upstream: AAAA and HTTPS no answer in 5 s without the line, 0.1 ms with it. Installed on
the server at 14:54 the same day. The check: the AAAA of a subdomain nobody has asked for
(`dig @192.168.0.109 t123456.svarog.net.ua AAAA`) answers in under 1 ms; a name that goes outside
takes 10 ms and more.

**The steps.** The two files are copied to the server's `/tmp` over SSH (no password). The owner
then types, on the server — the order matters: the files go in first, so the package's own first
start already uses them:

```
sudo install -D -m 0644 /tmp/dnsmasq-prometheya.conf /etc/dnsmasq.d/prometheya.conf
sudo install -D -m 0644 /tmp/dnsmasq-prometheya-unit.conf /etc/systemd/system/dnsmasq.service.d/prometheya.conf
sudo systemctl daemon-reload
sudo ufw allow from 192.168.0.0/24 to any port 53 comment 'plant DNS'
sudo apt install -y dnsmasq
```

`apt` starts and enables the service. Then, still on the server:

| Check | Passes when |
|---|---|
| `systemctl is-active dnsmasq` | `active` |
| `dig +short @192.168.0.109 svarog.net.ua` | `192.168.0.109` |
| `dig +short @192.168.0.109 google.com` | an address |
| `getent hosts github.com` | an address — the host's own DNS is untouched |
| from another PC on the LAN: `nslookup svarog.net.ua 192.168.0.109` | `192.168.0.109` — this is the check of the `ufw` rule |

Then on the TP-Link: **DHCP Server → Primary DNS `192.168.0.109`, Secondary DNS `192.168.0.1`**,
saved. A device takes the new DNS at its next lease renewal; switching its Wi-Fi off and on (or
rebooting a station) applies it now. On a station: `getent hosts svarog.net.ua` → `192.168.0.109`.

**Done on 24.10.2026, with the owner at the plant.** `dnsmasq` 2.91 installed and active at 11:4x (the owner typed `sudo` in the laptop's terminal; the files' checksums matched the repo), listening on `192.168.0.109:53` beside `systemd-resolved` on `127.0.0.53`/`.54`; the four server checks passed; at 11:54 the LAN check from the laptop with its tunnel off returned `192.168.0.109` (the `ufw` rule works). The router's two fields were empty (the router handed out itself) and were saved at ≈ 12:00; the laptop renewed its lease and got `192.168.0.109, 192.168.0.1`, `https://svarog.net.ua/health` → 200 directly. The week's reading starts from **508 hairpin lines and 1 direct** in the 24 hours to 12:00 24.10.2026.

**The week that follows.** The Secondary DNS is the router, which answers the public address; a
device that asks it goes through the hairpin again and still works, because `95.46.73.84/32` stays
in `FACTORY_LAN_CIDRS` for this week. An Android phone whose Private DNS is set to a provider's
hostname asks neither and always takes the hairpin; the automatic setting is fine. The share is read from the
log every day, the same command as the measurement above:

```
docker logs prometheya_frontend --since 24h 2>/dev/null | awk '{print $1}' | grep -c '^95\.46\.73\.84$'
docker logs prometheya_frontend --since 24h 2>/dev/null | awk '{print $1}' | grep -c '^192\.168\.0\.'
```

When the first number has fallen to the stray few for a week of working days, `95.46.73.84/32`
leaves the GitHub Variable `FACTORY_LAN_CIDRS` in an ordinary 06:30 window — an `.env` change
recreates db, backend and bot (≈ 13 s of database downtime). The per-address limits can then be
lowered back (`docs/auth.md`).

**When the server moves to `eno1`** (rule 4): after the address moves, `sudo systemctl restart
dnsmasq` and the five checks again. `scripts/server/to_cable.sh` does the restart and checks the
`svarog.net.ua` answer itself, and its dispatcher restarts `dnsmasq` at every later switch between
the cable and Wi-Fi.

**Rollback**, in this order so no device is left asking a stopped server: the TP-Link's DNS fields
back to automatic; then `sudo systemctl disable --now dnsmasq`. The files may stay; `sudo apt
purge dnsmasq` removes the package.

**When the gateway arrives** (wave 3 of the doc «Сеть по волнам: шлюз и цена каждой» — moved there
from wave 2 on 03.10.2026), the record moves to it and this service is disabled the same way. Until
then the plant's own router carries the network: an **Archer AX53 EU/1.0** holds the DHCP
reservations, and its four LAN ports take one TL-SG108 for the wired devices of wave 2 (the server,
the three Deco nodes on wired backhaul, the printer, the TV, the standby PC). The RB5009 earns its
place at wave 3 — about two hundred addresses, VLANs for the floor, the office and the cameras, a
second provider.

## Remote access from home — WireGuard on the AX53

The router's own WireGuard server («Додатково → VPN Сервер → WireGuard», switched on by the owner on
03.10.2026) is the way in from outside, so a `main` push can be checked on the plant without being
there. The server side: tunnel address `10.5.5.1/32`, UDP port 51820, DNS off, keepalive 25 s.
**«Оновити ключ» is never pressed** — it replaces the server key and every client config stops working.

- One client per device, named for it (`laptop`); the router fills the address (`10.5.5.2/32`).
- «Клієнтський доступ» = «Лише домашня мережа», and the client's «Дозволені IP (клієнт)» =
  `192.168.0.0/24, 10.5.5.0/24` — a split tunnel; `0.0.0.0/0` would send all of the laptop's traffic
  through the plant's provider.
- The exported `.conf` holds the client's private key: it lives on that laptop only — never in a chat,
  this repository, Drive or a ticket. A lost laptop is one client deleted on the router.
- The tunnel network is **not** added to `FACTORY_LAN_CIDRS`: through the tunnel the site still treats
  the owner as outside the plant (no binding, no station gate), which is what remote access is for.
- SSH from the tunnel: if the server's `ufw` limits port 22 to the LAN, one rule —
  `sudo ufw allow from 10.5.5.0/24 to any port 22 proto tcp`.
- PPTP and OpenVPN stay off; the router's remote management from the WAN stays off; WPS off.

Check from outside the plant (home or a phone hotspot — never the plant Wi-Fi): the WireGuard window
shows bytes received, then `ping 192.168.0.109` and `ssh -i ~/.ssh/id_ed25519_prometheya_srv
svob@192.168.0.109`. Rollback: untick «WireGuard: Увімкнуто» and save; nothing else on the network
changes. At wave 3 the tunnel moves to the RB5009.

## Purchase list

Every row is a listing seen on 18.09.2026. **Re-read the listing on the day of the order** — one
row was already out of stock when the prices were re-checked that evening, and the mesh 3-pack is
marked «закінчується», so it is ordered first.

| # | Item | Qty | ₴ | Shop | Why exactly this |
|---|---|---|---|---|---|
| 1 | TP-Link Deco X50 3-pack (mesh, 3 × GbE per node) | 1 | 10,459 | SenseTech on Epicentr, 12-month warranty — re-priced 03.10.2026 (Epicentr's own listing ₴11,599; moyo's ₴12,599 of 18.09 is gone); call before paying | the wireless-uplinked island that still bridges; Ethernet backhaul later without replacement |
| 1b | [TP-Link Deco X20 3-pack](https://telemart.ua/products/tp-link-deco-x20-ax1800-whole-home-mesh-wi-fi-system-3-pack/) — the fallback | — | 10,999 | telemart, in stock on 03.10.2026 (the X20 order was cancelled twice elsewhere — ntools, itel.ua, 28.09); call before paying | two ports per node instead of three; the TL-SG108 covers the difference |
| 2 | [TP-Link TL-SG108](https://ntools.com.ua/tp-link-tl-sg108) (8-port gigabit, unmanaged) | 2 | 2,390 | ntools | the eight outlets per zone now; desk switches later |
| 3 | [Cat6 patch cord 3 m, Cablexpert PP6U-3M](https://telemart.ua/products/cablexpert-utp-rj45-cat6-3m-pp6u-3m-grey/) | 8 | 872 | telemart | a drop inside a zone is a patch cord; nothing is crimped on the day |
| 4 | ~~Philips 24E1N1200A/00 monitor~~ — struck | 0 | — | — | not bought: the table is a tablet («Т», owner, 27.09.2026). The one touch monitor and arm of the D11 PC bench («D11», 05.10.2026) are wave 1's, priced before buying |
| 5 | ~~Cablexpert DP→HDMI adapter~~ — struck | 0 | — | — | row 4 is struck |
| 6 | ~~Brateck KL21G-22T VESA bracket~~ — struck | 0 | — | — | row 4 is struck; the tablet's box and bracket are on `docs/stations.md`'s shopping list |
| 7 | [APC BX1600MI-GR](https://defis.ua/bbzh-apc-back-ups-1600va-schuko-bx1600mi-gr) (UPS, USB, NUT `usbhid-ups`) | 1 | 11,872 | defis.ua | server + TP-Link + Deco A; the model `docs/ups-runbook.md` now names |
| 8 | [Syble XB-D30](https://impal.com.ua/ruchnye-skanery-shtrih-koda/skaner-shtrih-kodiv-syble-xb-d30-2d-wired) (spare wedge scanner) | 1 | 1,760 | impal, **pre-order** | the day's third scanner is the handheld already owned; the spare arrives when it arrives |
| 9 | Thermal labels **30 × 20** — the badge roll the plant already buys | 2 | the badge roll's price, read at the order | the plant's badge supplier | the unit-label roll (owner, 19.09.2026): the smallest sticker the plant stocks, and «М-14»'s tight layout prints the unit label on it — symbol plus the serial in two rows, no article, no date. The server-room `spec` machine keeps 58 × 40 with the full layout as the plant-wide fallback |
| 10 | Laminating pouches A4 | 1 pack | office supply | — | table stickers |
| 11 | [Cable duct Schneider 40 × 25 mm, 2 m](https://epicentrk.ua/shop/kanal-kabelnyy-schneider-electric-40x25-mm-ult-pvkh-2-m-belyy-etk40325.html) | 6 | 1,170 | epicentrk | the patch cords off the floor at the three tables |
| | **Total** | | **≈ 28,600** | | rows 4–6 struck, row 1 re-priced 03.10.2026 (18.09: ≈ 42,300) |

The order the owner buys by is «Сеть по волнам» (https://claude.ai/code/artifact/cb98f950-4c49-4ff0-94b8-389ac357e488):
there the pilot is wave 1 — the Deco 3-pack, the cords and one tablet kit, ≈ ₴26k new — and the UPS
(row 7) is bought with wave 2. The tablet kit itself is on `docs/stations.md`'s shopping list.

**Not bought for the pilot, said plainly:** no switch larger than eight ports, no rack, no patch
panel, no cable box, no new gateway (the MikroTik of М-10 keeps its own decision and its own
quote), no fourth PC, no new printer, no spare thin client. The used-t520 listings in
`docs/network-100.md` are there to answer the supply question for the hundred-point order, not to
buy anything now.

## What the owner still owes before the order

- The Deco 3-pack: the X50 at SenseTech on Epicentr ₴10,459 or the X20 at Telemart ₴10,999
  (03.10.2026) — call the shop and hear «в наявності» before paying.
- BIOS «After Power Loss: Power On» on every station and on the server (`install.md` §0).
- One BIOS Administrator password for the whole station fleet, in Bitwarden.
- A new DHCP reservation on the TP-Link for the server's `eno1` MAC.

## What this gives

Before: the plant's ERP host reached the database over a distant consumer router's radio, and the
three stations had no network in their own zones. After: the server is on cable with its own
reservation, each zone has wired outlets and one roaming SSID for phones, and every device bought
survives the cable day. Cost: **≈ +₴28,600** at the listings re-read 03.10.2026 (18.09: ₴42,300,
before the monitors and their brackets were struck for the tablet), of which the UPS is ₴11,872 and
is bought with wave 2. No direct saving; what closes is the failure class «everything
is down because the server's Wi-Fi dropped» — how often that happened is not counted anywhere, so
the frequency is a hypothesis.
