# The hundred-point network — the whole hall, cabled

The build-out the pilot leads to: one drop per table, managed switches per zone, an address space
that fits the plant. Designed 18.09.2026 (batch О-2 in the plan file). The three-table pilot is
`docs/network-pilot.md`; the two documents are deliberately separate, and every device the pilot
buys survives into this one.

Nothing here is ordered yet. Three laser measurements and one supply answer are owed first, and
they are named at the end.

**Amended 03.10.2026 by «Т» (the table is a tablet, owner 27.09.2026): one drop per printer and one
per Wi-Fi node — the table itself is on Wi-Fi.** A table tablet has no PC and needs no cable; what
still needs a cable is a network printer (a Godex G500 UES on its own drop, `docs/printing.md`) and
every Deco node on Ethernet backhaul. The node rule below — a node is full at roughly 30 clients in a
peak shift — counts the tablets alone since 30.10.2026 (СК-24 takes the workers' phones off the plant LAN;
the fresh code on the station screen is the presence proof): a hundred tablets is four nodes by the rule,
and the three standing nodes carry about ninety (an estimate, read from the mesh app once tablets stand,
never assumed). Until 30.10 the count added a phone per place and came to «about seven nodes». Whether a
welding zone needs a node of its own is the pilot's ping test on a welding bench, owed until a tablet
stands there. Where that test fails, a USB-C hub with Ethernet and PD at the tablet is the fallback,
and that bench gets its drop back. The port counts and the cable formula below were written for a
drop per table and are an upper bound now.

**Counted 03.10.2026 from the hall book («Ф-3»): six nodes and about twenty drops.** Hall 1 takes
three nodes (soldering — 32 tablets; welding — 24; assembly — 14 with the foremen; the phones are off the
LAN since 30.10.2026, СК-24), hall 2 two (preparation, ВТК, the tunnel, packing and the warehouse — about
25 clients), and
the main node stands in the server room; «about seven» above stays as the upper bound. The drops: one
per network printer (the seven G500 UES on the assembly shelves, «Ф-6»; the server room's three stay
on the server's USB), one per node (six), the server, the PCs that stay (the «И-2» standby), the TV —
about twenty with spares, against the hundred and more below. The core switch carries them alone; the
zone switches fall away unless the welding Wi-Fi fails, and then the welding zone gets its 24 drops
and one zone switch. Where the welding node stands is the pilot's ping test.

**P-60 (the owner's В-64 «b», 31.10.2026; roadmap И-11):** the server moves next to the gateway, onto the
cable, instead of a cable run to the room it stands in now; the three Godex stay in that room on the spare
Debian client running the «М» print agent (`scripts/station-agent`), so that room keeps one drop — for the
print host — and every «beside the server» placement above (the core, the UPS, the standby) is re-read on
the day the server moves. The day is the owner's.

## The hall on Deco (P-201, 14.12.2026; roadmap И-15)

The owner's decision of 14.12.2026: a hundred tablets at most this year, so the hall stays on Deco and the
Omada set is not bought. He has four X50; one 2-pack makes six.

**16.12.2026 (plan P-227): the first lot is 64 tablets, and the 2-pack waits.** Four nodes carry sixteen tablets
each against the rule of thirty. The extra pair is bought only if the walk with a tablet finds a table under
-65 dBm or a node over thirty clients. The switch, a cable to every node and the two network names stay.

```
AX53 (router: DHCP, reservations, the 80/443 forwards)
 |- the server, on a LAN port of the router itself
 |- one unmanaged 8-port gigabit switch
     |- six Deco X50 in AP mode, one cable each, a 220 V socket at each
```

- **Six nodes, about seventeen tablets each**, against the rule of thirty. Until the hall is scanned: two in
  soldering, two in welding, one in assembly, one in the second hall.
- **The switch.** The router has four LAN ports, and the server and six nodes need seven. One switch for the
  hall, seven of its eight ports used; a larger one would stand empty, and Omada would replace it with a PoE
  switch. The TL-SG108 is the unmanaged model TP-Link names; the TL-SG1008D belongs to its «most switches».
  **Never a D-Link**: TP-Link's FAQ 1794 names it as the usual cause of a broken Deco backhaul. If the mesh
  turns unstable behind the switch, cable the nodes one to the next, which AP mode allows; then a dead node
  takes the ones behind it with it.
- **Order of work:** every node is added in the Deco app first and cabled after.
- **The Deco name carries the tablets and nothing else**, on 5 GHz, Fast Roaming off. The printers, the 3D
  printers and the office go to the AX53's own 2,4 GHz radio under another name; its 5 GHz radio stays off,
  because all the nodes share one 5 GHz channel. The line is built for about a hundred devices, so place 101
  is the day Omada is bought.
- **The split is by name, not by address.** A Deco in router mode would hide a hundred tablets behind one
  address, and the per-address rate limits (`core/ratelimit.py`) and the tablets' register read that address.
- **Before buying:** the hardware version («Ver») on the label of the four units, and the same one asked of
  the shop. The AX53's DHCP pool holds at least 150 addresses.
- **The proof before the hundred:** at most thirty clients on every node over a shift, read in the Deco app,
  and at least -65 dBm at every table on a walk with a tablet.

The topology below is the drop-per-table plan of 18.09.2026, kept as the upper bound.

## Topology

```
ISP -- RB5009 (gateway: DHCP, reservations, split DNS — wave 3; until then dnsmasq on the server)
         |
       core CRS326-24G-2S+RM, in a small rack beside the server and the UPS
         |  one uplink per zone
       zone CRS326 -- one drop per table, per feeder, per printer
         |
       Deco nodes on Ethernet backhaul, as the phone access points (the pilot's, reused)
```

A station's cable goes to the **nearest zone switch**, never to the core. A row that sits far from
its zone switch gets a TL-SG108 and one uplink — the pilot's two switches are the first of those.
Zone uplinks stay inside Cat6's 90 m; a run longer than that takes an SFP+ multimode leg, priced
when a run is actually measured.

More access points are bought only when a node's client list in a peak shift passes roughly 30
devices — a rule of thumb, read from the Deco app, never assumed.

## Addressing — the one change that cannot wait for the cable

`192.168.0.0/24` holds 254 addresses. A hundred tablets, eight printers, nine access points, the
switches, the server, the standby and the TV are about 125 — inside it, since the workers' phones left
the LAN on 30.10.2026 (СК-24). Two hundred places are past it, so the change below is the 200-place
step, not the 100-place one.

The network becomes **`192.168.0.0/22`** on the gateway's cut-over day — wave 3 since 03.10.2026, when the RB5009 arrives (the AX53 serves wave 2). The DHCP
scope widens, every reservation keeps its address, and on the plant `FACTORY_LAN_CIDRS` becomes
`127.0.0.0/8,::1/128,192.168.0.0/22`. The repo default `FACTORY_NETWORKS` stays `/24` and the
plant overrides it; `docs/auth.md` records why.

## Ports per zone, from the hall workbook

Counted from the v2 sheets of `СХЕМА ЗАЛУ НАРЯД.xlsx`, plus one access point and two spare ports
per zone. Racks are not workplaces — nobody scans at a rack — so they get no drop.

| Zone | Tables | Feeders | AP | Spare | Ports | Switches |
|---|---|---|---|---|---|---|
| Soldering | 32 | 4 | 2 | 4 | 42 | two CRS326 |
| Welding | 24 | 4 | 2 | 4 | 34 | two CRS326 |
| Second hall (prep 8, tunnel 2, packing 12, assembly N) | 22 + N | — | 2 | 4 | ≈ 30 + N | one CRS326, two when N > 14 |
| Core | — | — | — | — | — | one CRS326 |

**Six CRS326 = ₴57,174** ([technotrade](https://www.technotrade.com.ua/Products/MikroTik-CRS326-24G-2SplusRM.php),
in stock). The alternative, named honestly: five unmanaged
[TL-SG1024D](https://ktc.ua/goods/komutator_tp_link_tl_sg1024d.html) at ₴4,299 (₴21,495) plus one
CRS326 core is ₴31,024 — **₴26,150 less**, and a dead port is then found by walking the hall
instead of by reading the panel. A CRS354-48G per large zone costs more than two CRS326 and
leaves no second uplink.

## Cable, by formula

The workbook carries no metres, so the quantity is a formula with three measurements the owner
takes with a laser meter before the order:

```
drops     = 100 × average drop length
backbone  = rack→soldering switch + rack→welding switch + rack→second hall
order     = (drops + backbone) × 1.15   (slack, terminations, re-pulls)
```

The average drop is taken as **12 m — a hypothesis**: a table sits a few metres from its row's
switch when the switch is at the end of the row. With that, and a backbone of about 180 m: 1,200
+ 180, plus 15 % ≈ **1,600 m = six boxes of 305 m**.

| Cable | ₴ per box | Six boxes | Shop |
|---|---|---|---|
| [ЗЗКМ UTP indoor Cat6](https://hikvision.co.ua/kabel-vita-para-zzkm-utp-mid-vnutrishnij-cat6-buhta-305m/) | 9,916 | **59,496** | hikvision.co.ua |
| [Odeskabel U/UTP Cat6](https://cms.ua/catalogue/copper_cable/lan_cable/oc-u-utp6-250-54-pe-7933096/) | 15,982 | 95,892 | cms.ua |

The Ukrainian copper box is the pick unless the measured runs say otherwise.

Terminations and trunking, per hundred drops:

| Item | Qty | ₴ each | ₴ | Shop |
|---|---|---|---|---|
| [Cat6 keystone module](https://ntools.com.ua/premium-oem-modul-keystone-rj45-cat-6) | 100 | 81 | 8,100 | ntools (Panduit at ₴405 = ₴40,500 buys nothing a factory wall needs) |
| [Surface outlet box](https://cms.ua/catalogue/copper_system/rozetki_lan/1054/) | 100 | 130.50 | 13,050 | cms.ua |
| [24-port Cat6 patch panel](https://e-server.com.ua/patch-paneli-taywan/patch-paneli-utp/patch-panel-24-porta-utp-kat-6-19-detail) | 5 | 1,040 | 5,200 | e-server |
| [Patch cord 0.5 m](https://www.moyo.ua/patch-kord_digitus_cat_6_utp_0_5m_awg_26_7_cu_lszh_seryyi/344784.html) (panel side) | 100 | 50 | 5,000 | moyo |
| [Patch cord 3 m](https://telemart.ua/products/cablexpert-utp-rj45-cat6-3m-pp6u-3m-grey/) (table side) | 100 | 109 | 10,900 | telemart |
| [Cable duct 40 × 25 mm, 2 m](https://epicentrk.ua/shop/kanal-kabelnyy-schneider-electric-40x25-mm-ult-pvkh-2-m-belyy-etk40325.html) | 150 bars ≈ 300 m (hypothesis) | 195 | 29,250 | epicentrk |

A certified tester pass on every drop and the electrician's labour are part of the installation
contract, not a purchase row. Both are priced once the three measurements exist.

## Endpoints

**Thin clients — decided by supply, not by preference.** The pilot proves the HP t520 image. If a
seller confirms a hundred units in writing at ≤ ₴1,500, the fleet is t520 and the image is
byte-identical to the pilot's. Today one [prom.ua listing](https://prom.ua/ua/p3123045544-tonkij-klient-t520.html)
says ₴1,000 and «велика кількість» with no number, and a
[Dnipro shop](https://shop.vortex.dp.ua/ua/p2774345714-tonkij-klient-t520.html) has **two** at
₴1,320. Without that written confirmation the fleet is the
[Dell Wyse 5070](https://compbest.com.ua/ua/nettop_dell_wyse_5070_usff_intel_celeron_j4105_4_yadra_po_1.5_-_2.5_ghz_8_gb_ddr4_256_gb_ssd_m.2_intel_uhd_graphics_600_65w_windows_10_pro/)
at ₴7,151 (new, DisplayPort and VGA), and the image is re-proven once on one unit — drivers and
BIOS steps — before the order.

| Item | Qty | ₴ each | ₴ |
|---|---|---|---|
| Monitor Philips 24E1N1200A/00 | 100 | 3,551 | 355,100 |
| VESA bracket Brateck KL21G-22T | 100 | 289 | 28,900 |
| Scanner Syble XB-D30 (pre-order — ask the lead time with the order) | 100 | 1,760 | 176,000 |
| Thin client, t520 by supply | 100 | 1,000 | 100,000 |
| Thin client, Wyse 5070 if supply fails | 100 | 7,151 | 715,100 |

Printers: one Godex per assembly table, the family the plant already runs. The current SKU and
price are read on the day of the order — «only what we have» is the rule, so no new brand enters
here.

**One UPS**, the pilot's (₴11,872), for the server, the gateway and the core. Zone switches are
deliberately not on a UPS: when the plant loses power the irons and the welders are off too, and a
switch that outlives the shift protects nothing. The server's own BIOS «After Power Loss: Power
On» is in `docs/ups-runbook.md`.

## The total

| Group | ₴ |
|---|---|
| Switches (six CRS326) | 57,174 |
| Cable (six boxes ЗЗКМ) | 59,496 |
| Keystones | 8,100 |
| Outlet boxes | 13,050 |
| Patch panels | 5,200 |
| Patch cords | 15,900 |
| Cable duct | 29,250 |
| Scanners | 176,000 |
| Monitors | 355,100 |
| Brackets | 28,900 |
| UPS | 11,872 |
| Thin clients (t520 by supply) | 100,000 |
| **Total, t520** | **≈ 860,000** |
| **Total, Wyse 5070 instead** | **≈ 1,475,000** |

Plus the gateway by quote (₴9,400 at a reseller against ₴42,048 on mikrotik.ua — the two disagree
by 4.5×, so a phone quote decides), the assembly printers by count, and the installation contract
by measurement. Every price is a listing of 18.09.2026 and is re-read on the day of the order.

Stated as **+X**: nothing in this document saves money. What it buys is a hall where a hundred
tables are reachable, addressable and diagnosable from the control panel.

## Load test of the server and its uplink: how to run, what it can and cannot tell

Asked by the owner on 28.10.2026, with the hundred-place purchase on the table: put the load of two
hundred workplaces on the network and see whether the network and the server hold. The harness is
`scripts/loadtest/` (procedure, flags and safety walls in its `README.md`): `setup.sh up` on the
plant server brings up a fresh staging copy of the live data with the plant's own backend and nginx
images in front of it, quarantined and walled off, on `192.168.0.109:8180`; `stations_load.py` on
station-1 drives N virtual station pages; `server_probe.sh` samples the server every 10 s;
`report.py` folds both into one Markdown report.

**What one virtual station is** — read from the code, not assumed: the view polled every 30 s, a PC
beat every 60 s, one `/ws` subscribed to `station:<code>` that asks for a login code every 90 s,
answers the server's `ping` and refetches the view on a push; the assembly bench also polls its orders
and its run every 30 s and prints a label run (MOCK) whenever its labels run out; a scan per pack at
assembly, welding and soldering, a verdict at testing, against packs that really exist on the copy. The
default mix is 60 assembly, 60 welding, 60 soldering, 20 testing; the default rhythm is the plant's,
and `--speed` multiplies the work (never the polls) for a headroom run.

**What it can tell.** Whether the server — one i3-7100T, four threads, 8 GB, one uvicorn worker by
the scheduler rule, Postgres and Redis beside it — answers two hundred stations' polls, beats,
sockets and scans in time, burst and steady, with the plant's own code; how much of the server's CPU
and memory that costs while production runs beside it; and how many bytes the server's single uplink
carries for it, with the link's signal and bit rate measured at the same moment. The load PC
(station-1, on the cable) sits behind the Deco mesh exactly where a table's traffic comes from, so
the path a request takes — switch, mesh, the server's Wi-Fi — is the real one.

**What it cannot tell.** It is one machine with one radio-less cable, not two hundred radios: it says
nothing about two hundred clients contending for air on the Deco nodes, roaming, a node's client
ceiling (the «about 30 clients» rule above stays a rule to be read from the mesh app), interference
in the welding zone, or a tablet's own Wi-Fi. Those are the pilot's ping tests at the benches
(`docs/network-pilot.md`), a test per node, not a server test. It also drives every station from one
address, so the staging backend lifts the four per-address ceilings (`production_units`,
`production_scan_addr`, `instructions_read`, sockets per address) — per-table and per-page limits stay
at the plant's values.

**What the per-address ceilings mean for the real hall.** Until split DNS is on the plant, every
station and tablet reaches the server through the router's hairpin as the one WAN address
(`docs/stations.md`, «The kiosk-password rule»). Then the whole hall shares the per-address budgets
the harness lifts: **40 open sockets** (`WS_MAX_CONNECTIONS_PER_IP`) for every station, tablet and
phone together, 60 label runs per 10 minutes (`production_units`) for every assembly bench together,
120 instruction reads a minute, 3 000 scans per 10 minutes. At a hundred places the socket ceiling is
crossed on the first morning — screens would show «Немає зв'язку» with nothing wrong on the network.
Split DNS (each PC its own address) removes the problem; raising the variables is the stopgap.

The dry run on 28.10.2026 (5 stations, 60 s, both phases, work at ×10) proved the chain — the
staging cookie, the `lt_*` tables, scans and verdicts accepted, every socket open — before any
full-size run.

The full run on 18.12.2026 22:15-22:30 Kyiv (main 5ce409a3, 200 stations 60/60/60/20, 900 s, both
phases, plant pace, against a fresh copy of the live data; the report is kept off the repo because
the run directory held the copy's cookie): 14 314 requests, no network error, no 5xx, 200 sockets
open the whole window with no refusal and no drop, 711 scans and verdicts accepted, none refused. p95
by route: the station view 233 ms, its orders 190 ms, scans 101-142 ms, the PC beat 102 ms, a label
run (`POST /production/units`) 409 ms - the slowest, 62 calls; p99 of the view 364 ms, its worst 590
ms. Three label runs met the harness's shared printer busy (409), as the queue rule says they must.
The server: load average 0.73 mean, 1.28 at worst of 4 threads; at least 4.2 GB free; the production
backend beside it stayed at 1.3 % CPU. The uplink carried at most 244 kbit/s in and 562 kbit/s out at
-59 dBm. Against T7 below the run passes on latency, sockets and errors, and the machine passes on CPU;
the one uvicorn process (one worker, the scheduler rule) averaged 42 % of a core and touched 100 % in
peaks. That process, not the box, is the next ceiling: at the same pace it saturates somewhere past
400 stations, so the run at 500 waits for a design that lets the web process have several workers
(the scheduler moved out of it).

## What the owner owes before this is ordered

1. Three laser measurements: rack → soldering switch, rack → welding switch, rack → second hall.
2. The number of assembly tables N in the second hall.
3. A written confirmation of a hundred t520 at ≤ ₴1,500, or the decision to buy Wyse 5070.
4. Phone quotes for the RB5009 and the CRS326 (the reseller price and the vendor price disagree
   by more than 4×).
5. The lead time on the XB-D30 pre-order.

## The way to 1 000 places (P-60, 04.11.2026; roadmap И-12)

The owner asked for a system «як Deco», fully wireless, with no limit on access points, for 1 000+ places. Two
designs were written independently and compared on the page «Сеть на 1 000 мест» (https://claude.ai/artifact/676Rqsuayk1VTZZjoGuCW1), which also holds
the four fact sheets. This section keeps what an installer or the next session acts on. Prices are listings read on
04.11.2026 and are re-read on the day of the order. Nothing here is ordered.

**The answer.** Every tablet is on the air, at any scale; every access point is on a PoE cable. A point that gets its
data over the air spends about half the airtime talking to its neighbour (Omada Mesh: up to three hops, ≈ −50 % each),
TP-Link itself advises at most six Deco in one system, and every vendor's dense-hall guide says «cable to the point».
At 1 000 places that is ≈ 44 cables to the ceiling, not 1 000 to the tables. «No limit on points» is the Omada Software
Controller: no cap on points (TP-Link's table runs to 10 000 devices). The OC200 box is rated to 100 devices, TP-Link
recommends far fewer (≈ 25), and it is replaced by a backup-restore without touching the points (test T5, before the
500-place order). The network is 1,5–2,5 % of what the places themselves cost, so there is nothing to save on it.

| Places | Points EAP653 | PoE switches TL-SG2210MP | Data / core CRS326 | Controller | Network, ₴ (cumulative) | Per place |
|---|---|---|---|---|---|---|
| 100 | 9 (by zone coverage) | 2 | 1 | OC200 | ≈ 94,700–102,800 | ≈ 950–1,030 |
| 200 | 17 by plan (capacity alone needs 9–12; recount at the survey) | 3 | 1 | OC200 | ≈ 158,100–173,400 | ≈ 790–870 |
| 500 | 22 | 4 | 2 | software, on its own mini-server (₴19,600–20,000) | ≈ 230,200–250,500 | ≈ 460–500 |
| 1 000 | 44 (28 at N = 40) | 6 | 4 | software | ≈ 416,900–457,000 (≈ 290,100–315,800 with 28) | ≈ 420–460 |

Not in the table: the ERP server after НГ-1 (₴19,600–20,000 for the i5 / 32 GB class at 200–500, ₴42,000–57,000 for the
T340 class at 1 000), the RB5009 in wave 3 (the price disagrees 4.5×, a phone quote decides), UPS and electrics.

**Points per tablets.** N = 25 per point until the pilot's T1 says otherwise: the working radio is one (5 GHz), and
Meraki's norm of «25 per radio, 50 per point» counts both. Lay the ceiling cable for 44 points, hang 28 first, add by T1;
the difference is ₴80,000.

**Radio.** The tablets' SSID on 5 GHz only, 20 MHz channels, DFS on, power 8–12 dBm, minimum rate 12 Mbit/s, 802.11r off;
2,4 GHz stays with the office and the Deco. 6 GHz (5945–6425 MHz) is still being cleared in Ukraine: no 6E or 7 points
while the tablets cannot use it.

**Mesh policy.** None in a hall with tables; at most 10 % of the points; only for a warehouse or yard, or for up to 30
days until the cable arrives; one hop; EAP670.

**Addressing.** VLANs by device class, one change, on the RB5009 day: the server, printers and TV stay in
`192.168.0.0/24`, so the server's address does not move; tablets `10.20.0.0/22` growing to `/21`; management
`10.10.0.0/24`; office and guests apart. DHCP and DNS move to the RB5009 that day, and dnsmasq on the server stays as the
spare until that is checked. At 1 000 places this replaces the flat plan in «Addressing» above.

**Core.** 1 GbE: a thousand tablets carry under 2 Mbit/s. No 10G.

**The wired table is rejected as the mass path** (≈ ₴7,850 a place against ≈ ₴1,400–1,700 on Wi-Fi; data by cable with
power from the socket is still ≈ ₴2,500–3,400). It stays as the fallback for a single table where the radio fails, and
that needs a hub with RJ45: the Ugreen CM511 has none, the CM512 has one at +₴300. Card В-88, test T6.

**The software, by step.** 100: split DNS holds (each tablet its own address, otherwise 40 sockets for the whole hall).
200: НГ-1 on 200 stations decides the server (run 18.12.2026: 0 errors, p95 ≤ 409 ms, the one uvicorn process at 42 % of
a core and 100 % in peaks, so the ceiling is about 400). 300: `TABLETS_MAX` 300 → 2 000. 500: `WS_MAX_CONNECTIONS` 1 500,
nginx `worker_connections` 8 192, the socket broadcast in parallel with a timeout, and the reader processes of «И-17»
(plan P-241): the three hot table GETs, 70 % of requests, on their own workers, the core keeping sockets, printing and
the jobs; the scheduler leaves the core only if it still peaks after that, because the ceiling measured is request CPU,
not the jobs. 1 000:
Postgres `max_connections` 200, Redis 1 GB, the station watchdog in batches, two backend copies behind pgbouncer, and only
after pushes go through Redis pub/sub: `ws_manager.py` has none today, so this is code, not a setting.

**What the pilot measures.**

| Test | What | Pass |
|---|---|---|
| T1 | Clients per point: the soldering zone, 32 tablets on one point for an hour, then on two | missed beats ≤ 1 of 60, ping loss ≤ 1 %, airtime ≤ 50 % |
| T2 | Welding: ping from a welding table during welding, on a DFS and a non-DFS channel | the readings decide the channel |
| T3 | DFS radars | Omada's log over 14 days |
| T4 | A point fails | tablets on the neighbour in ≤ 30 s, scans from the outbox arrive |
| T5 | The controller moves: one point from OC200 to software and back | no reset |
| T6 | The CM512 hub: scanner + 30 W charging, Wi-Fi off, one hour | the charge rises, the station works on the cable |
| T7 | НГ-1 on 200, then 500 and 1 000 | p95 ≤ 500 ms, no socket refusals, no 5xx, CPU ≤ 70 % |
| T8 | The tablets' addresses in the frontend's logs | their own, not the WAN's |

**Do not buy:** more Deco; mesh points «for capacity»; 6E or 7 points; PoE-to-USB-C splitters (₴2,000–4,900 each) and
48-port PoE switches under the tables; OC300 and TL-SG2218P (discontinued); unmanaged switches; a 10G core.
