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

## What the owner owes before this is ordered

1. Three laser measurements: rack → soldering switch, rack → welding switch, rack → second hall.
2. The number of assembly tables N in the second hall.
3. A written confirmation of a hundred t520 at ≤ ₴1,500, or the decision to buy Wyse 5070.
4. Phone quotes for the RB5009 and the CRS326 (the reseller price and the vendor price disagree
   by more than 4×).
5. The lead time on the XB-D30 pre-order.
