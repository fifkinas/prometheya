# The hundred places — tablets over Wi-Fi, and the buyer's list («P-42», 30.10.2026)

The owner's word of 30.10.2026 replaced the architecture decided the day before: «я не хочу такую
архитектуру … собери на планшетах по вайфай, так дешевле и удобнее … прикинь цену на 100 и 200 рабочих
мест … до какого максимума планшетов наша сеть может дойти … если нужно будет до 1000 мест … что планшеты
живут до 5 лет — нам всё равно, главное чтобы всё работало стабильно». This document is the engineering
record of the tablet architecture. The buyer-facing list in Russian, with two price tiers per item and the
two networks compared side by side, is the page «Закупка на 100 мест» (the session's artifact registry has
the link); when the two disagree, the page is the one the buyers read and this file is the one the code
follows.

**Amended 14.12.2026 (the owner, plan P-201; roadmap И-15): the hall's Wi-Fi stays on Deco for the hundred
tablets, and the Omada set is not bought this year.** His words: «у нас будет 100 планшетов максимум в этом
году… пока решили не ставить новую проводную систему, остаемся на деко». Where this file marks Omada (B)
with the ★, or says it is bought, read «from place 101». What is bought instead, and the rules that make
Deco hold a hundred, are in `docs/network-100.md`, «The hall on Deco».

**Bought 16.12.2026 (the owner; plan P-227): the first lot is 64 tables.** Paid: 70 Syble XB-D30 scanners with
their stands (six are spares). Reserved, not paid: 64 Samsung tablets; one test unit is ordered. The lot is
paid only after that exact model passes the bench: the shell by its provisioning QR with no account on the
tablet, charging and the scanner at once in both plug orders, a warning left open for ten minutes, the 80 %
battery limit, the table's page without scrolling, a whole shift on the charger. The counts of 77, 100 and 110
places below are the design's, not the order's.

What it supersedes: «P-34» of 29.10.2026 — a fanless mini-PC + a PCAP touch monitor per table, kept below
as the rejected alternative — and, through it, the Ф-W1/W2/W3 purchase waves of `docs/roadmap.md`. What it
builds on: the Batch Т tablet workstation of 27.09–03.10.2026 (`docs/stations.md`, «The tablet
workstation»; `scripts/station-tablet/install.md`), whose software is already on the plant.

## One place

```
   ceiling: Omada EAP (PoE, 5 GHz)  . . . . . . . . . . . . . . . . . .
                                                                      .
   +----------------------------------------+                         .
   | 11" Android tablet, 1920 x 1200        |  <- Wi-Fi . . . . . . . .
   | in a lockable VESA enclosure, glass on |
   | Device Owner, Fully Kiosk PLUS         |--- USB-C ---> PD hub (>= 60 W pass-through)
   +----------------------------------------+                  |         |
            | desk-clamp VESA arm                               |         +-- USB-A --> 2D scanner on its stand
   table ---+---------------------------------------------------+         +-- USB-C <-- 25-30 W PD charger
            one mains socket per place                                     (assembly pair only:)
   the worker's own phone: scans the table's login QR, nothing to buy      Godex G500 UES on its own Cat6 drop,
                                                                           the SERVER prints to it on TCP 9100
```

- **The tablet** runs its table's page (one start address, the site says which table, «СК-38») full screen in Fully Kiosk Browser, provisioned as Device Owner by
  QR at first boot (Т-4, `scripts/station-tablet/install.md`): no navigation bar, no notifications,
  battery protection on, «Перезавантажити планшет» from «Пристрої». It is signed in as nobody; the person
  is whoever holds the table (the phone's QR — СК-9a puts the login QR on the station page itself — or the
  table PIN). It stores nothing but the one-year kiosk cookie; a dead tablet is swapped by re-running the
  provisioning QR, ten minutes.
- **The enclosure and arm**: a lockable VESA 75/100 enclosure (metal or polycarbonate, key lock, keyed
  alike across the lot, a cable cut-out, the buttons covered) on a desk-clamp arm, so the screen stands
  above the hands and outside the spark cone; tempered glass on every screen.
- **Power**: a USB-C PD hub with ≥ 60 W pass-through and a USB-A port, fed by a 25–30 W PD charger — the
  tablet charges and hosts the scanner at the same time. **The tablet's battery is the table's UPS**: a
  power blip and the 10–20 s deploy gap pass with the screen on, which is what «P-32» (store-and-forward
  of scans) builds on. A place draws 10–15 W average, ≈ 30 W while charging; a hundred places are
  1,5–3 kW, against ≈ 8 kW for the mini-PC plan.
- **The scanner** is the wired Syble XB-D30 class on a stand in «Sensing Mode» (`docs/scanners.md`): a USB
  keyboard that types the label's ten digits and Enter into the page; English layout on the tablet.
- **The printer** is a Godex G500 **UES** (Ethernet) per pair of assembly tables, each on its own drop with
  a DHCP reservation; the server prints to it over `printers.transport = tcp`, port 9100
  (`docs/printing.md`, «TCP printers»). The tablet prints nothing itself — Android's WebView has no
  WebUSB — so there is no print agent at the table and no USB printer.
- **The network** is the hall's Wi-Fi at 5 GHz; every place is **one client** — the tablet. The workers'
  phones are off the plant LAN since 30.10.2026 (СК-24: the fresh code on the station screen is the
  presence proof, the phone stays on its own 4G); until that day the count was two clients a place.
  Cables go to the access points, the assembly printers, the server and the TV — about 28 drops, not a
  hundred.

## The hall

| Zone | Tables | Tablets | Scanners | Printers | Omada APs (B) | Deco nodes (A) |
|---|---|---|---|---|---|---|
| Soldering | 32 | 32 | 32 | — | 3 | 2 |
| Welding | 24 | 24 | 24 | — | 2 | 2 |
| Assembly | 14 | 14 | 14 | 7 (one per pair) | 1 | 1 |
| Second hall: preparation 8, tunnel 2, packing 12, ВТК 2 | 24 | 24 | 24 | — | 2 | 1 |
| Server room and office | — | — | — | 3 (existing) | the 3 Decos stay | 1 |
| **Order** | 94 → **100** | **100 + 10** | **100 + 10** | **7 + 1** | **8 + 1** | 7 = 3 standing + 4 |

The hall book counts 92 tables plus the two ВТК benches; the order is a hundred places by the owner's word,
the places over 94 are boxed spares. Spares: tablets 10, enclosures 5, arms 5, hubs 10, chargers 10,
glass 20, scanners 10 (the standard's one in ten), printer 1, access point 1. AP counts follow the
≈ 30-clients-per-radio rule of `docs/network-100.md` with ≈ 200 clients on the floor; the vendors' «150+»
and «250+» are ceilings in a clean room, not a planning figure.

## The two networks, compared (the owner's word: «сделай мне 2 системы … и сравни»)

| | A — four more Deco X50 | B — TP-Link Omada (★) |
|---|---|---|
| Bought for 100 places | two 2-packs → 7 nodes with the three standing, every node on an Ethernet drop | 8 + 1 ceiling EAP653, one OC200 controller, one 16-port PoE+ switch (with EAP670: two 8-port switches — nine EAP670 draw 188 W, the 16-port gives 150); the three Decos stay for the office and guests |
| Price for 100 places | ₴16 618 (jabko, 28.10) | ₴63 021 (EAP653) · ₴92 388 (EAP670, two switches) — sellers' pages 01.11 |
| Clients at the shift peak (tablets only since 30.10.2026, СК-24) | 7 × 30 = 210 for 100 tablets — ≈ 14 a node; by clients the three standing nodes (90) would nearly do — the line's limit is TP-Link's six nodes, not the clients | 9 × 30 = 270 for 100 tablets — ≈ 11 an AP, almost 3× headroom; 200 places on 17 APs ≈ 12 an AP |
| 200 places | 14 nodes. TP-Link: «for most Deco models … up to six units in a single Deco mesh network»; the X50 is not among the models allowed more; Ethernet backhaul lifts the limit only «theoretically». **Not recommended.** | 16 + 1 APs, the same controller: ₴115 044 (EAP653, two 16-port switches) · ₴162 179 (EAP670, three 8-port: 354 W) |
| Management | the Deco phone app: one SSID, no VLAN, no per-node client limit, no «who is on which node» | the controller: separate networks for tables / phones / office / guests (VLAN), per-AP client limits, 802.11k/v/r roaming, central firmware and logs |
| Powering the radios | a 220 V socket at every node — seven more power runs in the hall | PoE over the same Cat6 — no power cable at the AP |
| TP-Link's own words | FAQ 1588: «For most Deco models, TP-Link recommends using up to six units in a single Deco mesh network»; Ethernet backhaul: «theoretically no unit limit». X50: «Connects Over 150 Devices†», «not guaranteed and will vary» | EAP653/670: «понад 250 одночасних клієнтів», footnoted as environment-dependent; 802.11k/v/r with an Omada controller; PoE 802.3at, EAP653 ≤ 13,5 W, EAP670 ≤ 20,8 W, no injector in the box |
| The road to 1000 | none — the line's ceiling | add APs and PoE switches zone by zone under the same controller class; the software is unchanged |
| Risk | consumer firmware and the app as the single management plane; the seventh node is over the vendor's recommendation | ₴46–76k more for 100 places (≈ 3 % of the budget); somebody configures the controller once |
| Verdict | good for exactly 100 places and no further | **★** — 200 is already on the owner's table and Deco ends at a hundred. The honest alternative: Deco for the first 100 and Omada at 200 buys the hall's Wi-Fi twice |

**The parallel path (c) — the owner's question of 30.10.2026 ≈ 15:55, «можно сейчас сделать систему на Deco,
чтобы они не пропали, а потом параллельно Omada?»: yes, with «the Deco system» meaning the three X50
already standing and nothing bought in their line.** Cabled (Deco 2 and Deco 3 on Ethernet backhaul, the
server on `eno1`) the three nodes carry ≈ 90 clients by the 30-per-node rule — the first 30–60 tables,
more once СК-24 takes the phones to 4G — for ₴0 in radios; the two 2-packs are the only part of A that
would be bought twice, and the seventh node is past TP-Link's recommendation. Omada starts beside them
as a second system on the same LAN: the OC200 and the first zone's EAPs behind the same gateway and DHCP
(the AX53 today, the RB5009 in wave 3 — the controller never runs DHCP), its own SSID for the tables, the
Decos' SSID for the pilot and the office; the controller plans its channels around the Decos, which it
sees as foreign access points; tablets move zone by zone by SSID, and the server does not care which
radio a tablet hangs on. The Decos end as the office, warehouse and guest access points — the role the
table above already gives them. The Omada core is bought at the owner's word, or when the third node's
client list in a peak shift nears thirty. The work common to A, B and (c) — the cables, the server on
copper, the addressing — is below and does not wait.

Common to both, without which neither carries a hundred tablets:

1. **The server on a cable** before the first thirty tablets: today the server itself sits on Wi-Fi
   (`wlp1s0`; `eno1` has no carrier) and every scan crosses its radio twice. The script is in the
   repository (`scripts/server/to_cable.sh`, Wi-Fi kept as the fallback, no router change); it runs at
   the owner's word, on site (`scripts/server/README.md`).
2. DHCP reservations for the printers and the access points; **re-addressing** `192.168.0.0/24 → /22` at
   200 places (254 addresses hold 100 tablets + printers + APs + the server ≈ 125, not 200 tablets), with
   `FACTORY_LAN_CIDRS` widened — `docs/network-100.md`.
3. A 5 GHz-only SSID for the tables; the workers' phones are not on the LAN at all (СК-24) — the office
   and guests get their own SSID.
4. The **НГ-1 load run** (200 stations against the staging copy, `scripts/loadtest/`) before the order —
   the stand has stood on the server since 28.10; ★ today 18:30 at the owner's word.
5. ≈ 28 Cat6 drops to the APs, the assembly printers, the server and the TV — the electrician's quote, not
   in the sums.

## The ceiling — how many tablets the network takes, and what stops it

| State | Places | What limits it |
|---|---|---|
| Today: three Deco X50, the third on wireless backhaul, the server on Wi-Fi | ≈ 30–35 (an estimate) | the server's radio (every scan crosses it twice) and the third node's; by clients the three nodes hold ≈ 90 tablets |
| A: seven Decos cabled, the server cabled | 100 (by clients up to ≈ 200) | ≈ 14 tablets per node — the limit is the seventh node past TP-Link's recommendation and the app as the only management, not the clients |
| The Deco line's ceiling | ≈ 180 by clients on the six recommended nodes | TP-Link promises nothing further: no per-node limit, no VLAN, no controller |
| B: Omada 8 + 1 APs | 100 with headroom | nothing — ≈ 11 tablets per AP, almost 3× on clients |
| B: 16 + 1 APs, two PoE switches, /22, the server by НГ-1 | 200 | the i3-7100T: НГ-1 says whether it carries 200; a replacement is ₴20–29k |
| B: 60–80 APs, 4–6 PoE switches by zone, a 10G core, a VLAN per zone, a new server (≥ 8 cores, 32 GB, NVMe), two backend replicas behind nginx + pgbouncer, store-and-forward (P-32), a cabling contractor | 1000 | our software is unchanged; the server, the addressing and the hall change |

Throughput never limits: a table tablet averages under 2 kbit/s (a view poll every 30 s, a beat every
60 s, one idle WebSocket, a scan every 4–5 minutes — at soldering in bursts of seven), so a thousand
tablets are under 2 Mbit/s. What limits, in order: clients per radio (our 30-per-node rule), the number of
units in the Deco line, the server (the i3-7100T carries 200 stations — НГ-1 measures it), the /24 pool,
and the server's uplink, which is Wi-Fi today and therefore the bottleneck.

## The decisions, with the alternative named

| # | Decision | Alternative, and why not |
|---|---|---|
| D1 | One brand 11" tablet per table, chosen by specification (Android ≥ 14 with Device Owner by QR, an OS charge limiter, USB-C that charges through a PD hub while hosting OTG, 1920 × 1200 ≥ 400 nits, ≥ 4 GB, 5 GHz, a speaker, Ukrainian warranty) — ★ Galaxy Tab A11+ 6/128, tier 1 Redmi Pad 2 4/128 | No-name Alibaba tablets ($45–52): Device Owner, the limiter and updates unverifiable — refused by the owner's word (brand). Tab A9+ and Lenovo Tab M11, the Т candidates of 27.09: out of stock everywhere on 30.10, cannot be bought ×100. Tab Active5: rugged but 8" — the one screen (СК-17) is laid out for 1280 × 800 at 11". |
| D2 | A lockable VESA enclosure on a desk-clamp arm, tempered glass | Bare «claw» holders or desk stands without a lock: a tablet walks; a wall mount with a lock only for tables against a wall. |
| D3 | A PD pass-through hub (≥ 60 W) + a 25–30 W PD charger | An OTG adapter without power: the tablet dies before the shift ends. |
| D4 | The wired XB-D30 class on a stand, 100 + 10 | Radio scanners: they sleep and lose pairing (16.10), invisible to the device inventory. |
| D5 | Godex G500 **UES** over TCP 9100 per assembly pair, bought in Ukraine (₴12 370, Hottorg, 01.11), 7 + 1 | The G500 U (USB-only) needs a PC at the table — there is none; Alibaba shows no G500 with Ethernet confirmed. Other printer families: the queue speaks EZPL and nothing else. |
| D6 | ~~Omada (B) for the hall's Wi-Fi~~ - withdrawn for this year by the owner, 14.12.2026: six Deco X50 on Ethernet backhaul for the hundred tablets, Omada from place 101 (plan P-201) | Four more Decos (A): ₴46–76k cheaper and good for exactly 100; past that the line ends and the Wi-Fi is bought again. |
| D7 | The server on a cable, /22, DHCP reservations, НГ-1 before the order | Leaving the server on Wi-Fi: it is the bottleneck of every design above. |
| D8 | Device Owner + Fully Kiosk PLUS (8,90 € once per tablet; a volume licence for 10+), an MDM past ≈ 20 tablets — ★ Headwind MDM Community (free, self-hosted) | Samsung Knox Manage: ≈ $24–32 per device per year from resellers → ₴120–178k a year for 110; chosen only if Headwind fails the pilot. |
| D9 | Spares: tablets 10, enclosures 5, arms 5, hubs 10, chargers 10, glass 20, scanners 10, printer 1, AP 1 | A larger electronics spare share buys nothing in year one. |

## Why the 11.10 verdict («the tablet nowhere») is reversed

The 11–12.10 analysis rejected tablets on five-year cost per bench (a tablet replaced in year 3) and on
«no consumer tablet on a stand in big plants». The owner struck the lifetime criterion on 30.10, and the
pilot showed the PC path's own fragility: the RTPOS eGalax touch that sent a finger twice (СК-16, three
days), a Debian image per table, ≈ 8 kW. What makes the tablet table stable is a short list, every item
already built or on this page: one sealed device without a fan or a disk, its battery as the UPS, Device
Owner's lock, the enclosure and the glass, the wired scanner, network printers, the server on a cable, a
planned WLAN, the load test, and P-32.

## The buyer's specification

Every «must» below is a property the plant's software already depends on. The price tiers live on the
page, each with its source URL and date (re-read on the sellers' pages 01.11.2026; rows whose page
refused or that were not re-read keep their 28–30.10 date).

### A. Tablet 11" — 110

- Android ≥ 14, provisionable as **Device Owner by QR at first boot** (Android Enterprise QR provisioning;
  Fully Kiosk Browser as the DPC). The unit must be **new and never set up** — a tablet somebody signed
  into cannot become Device Owner without a factory reset.
- An **OS charge limiter** (Samsung «Захист батареї» 85 %, or the vendor's equivalent) — the tablet lives
  on the charger around the clock.
- USB-C that **charges through a PD hub while hosting OTG** at the same time.
- 11", 1920 × 1200, ≥ 400 cd/m²; ≥ 4 GB RAM (★ 6–8 GB), 128 GB; Wi-Fi 5 GHz (802.11ac; Wi-Fi 6 preferred
  for 200 places); a speaker (the refusal tone); an official Ukrainian warranty; one revision per lot.
- Refused: no-name tablets; no charge limiter; 2,4 GHz-only; < 400 nits; 8" or 10,1" 1280 × 800;
  refurbished.
- Sample check: `dpm set-device-owner` succeeds on a fresh unit; the limiter exists; 24 h on the hub with
  the scanner plugged in — the charge rises; the station page fits without scrolling; readable at the
  soldering bench; the speaker plays the tone.

### B. Lockable enclosure, VESA 75/100 — 105

- Sized to the chosen tablet; metal or polycarbonate; a key lock, **keyed alike** across the lot; a
  USB-C cable cut-out; the power and volume buttons covered; VESA 75/100 for the arm.
- Refused: claw holders without a lock, desk stands without VESA, snap-fit plastic.
- Sample check: mounts on the arm; the tablet cannot be removed without the key; the cable reaches the
  hub; no button can be pressed through the shell.
- The weak line: Ukraine sells no VESA enclosure with a key lock on 30.10 or 01.11 (a marked-down wall
  mount with a lock ₴1 899, VESA unstated; a metal VESA 75 wall mount ₴1 700 with no lock); Alibaba's metal VESA enclosure is $11,80–12,54 at MOQ 300; the fallback is a local
  metal shop.

### C. Desk-clamp VESA arm — 105

- Clamp for a 10–80 mm table edge, VESA 75/100, rated 2–8 kg (enclosure + tablet ≈ 2 kg), tilt and swivel;
  the screen above the hands and outside the spark cone. Tables against a wall: a wall tilt bracket,
  decided on site. Refused: plastic, VESA 200-only, no tilt.

### D. PD hub and charger — 110 + 110

- Hub: **PD pass-through ≥ 60 W**, at least one USB-A (USB 2.0 suffices) for the scanner, USB working
  while charging. Charger: USB-C PD 25–30 W, EU plug (CEE 7/7), cable ≥ 1 m; both hidden behind the
  enclosure. Refused: hubs without PD, unpowered OTG adapters, 10 W USB-A chargers.
- Sample check: scanner plugged in, screen on — the charge rises over an hour.
- 01.11: Ugreen CM511 6-in-1 ₴1 050 (pass-through confirmed, up to 85 W to the tablet); the Ugreen X513
  30 W charger ₴379 ships without a cable and its page does not state the EU plug.
- 02.11, read on each listing's own page (a prom search pairs sellers with the wrong rows): the X513 set with a
  1 m cable, UGR-65012, EU in the title, ₴609 (the cable's rating is not stated); the Ugreen L524 cable, 60 W, 3 A,
  1 m, ₴229; the same with one 90° connector, ₴280, only where a plug has no room — it never reaches the tablet's
  port, the hub's own cable sits there. HDMI is not required, and a hub need not carry it: Orico PAPW2AC-C3, 2 USB-A
  + 1 USB-C + PD 100 W, ABS, 12 months, ₴999; Vention TNBHB, 4 USB-A + PD 100 W, aluminium, ₴701; Ugreen CM478,
  3 USB-A + HDMI + PD 100 W, ₴804. None of those pages states pass-through to a tablet in so many words.
  The only written promise for this tablet is RAM's Tough-Dock for the Tab A9+/A11+ (≈ $276 + a $119 sleeve).
  Whether a tablet takes charge while it hosts USB is the tablet's own behaviour, and Samsung states it for neither
  the A8 nor the A9+: the hour's sample check decides, one hub first (`docs/stations.md`).
- 05.11: the owner ordered one Orico PAPW2AC-C3 and one Ugreen CM478 as samples; the hour's check at a table picks the
  hub for the order. Neither has RJ45, so the CM512 check (T6 in `docs/network-100.md`) waits until the radio fails at a table.

### E. Tempered glass — 120

- For the chosen model, applied before the tablet goes into the enclosure. 01.11: ₴49,50 for the Tab A11+
  (X230), ₴161 for the Redmi Pad 2 — the glass follows the tablet tier.

### F. Wired 2D scanner with a stand — 110

- USB, **USB-KBW (HID keyboard)**, Enter (CR) suffix and an empty prefix set by the manual's codes; reads
  QR model 2 at a 0,625 mm module (a 13,1 mm symbol) from the working distance; Code 128 and DataMatrix
  for the setup sheets and the badge; **a stand in the box and hands-free reading on it** («Sensing
  Mode»); cable ≥ 1,8 m. Class: Syble XB-D30 (the plant's standard, proven 24.10).
- Refused: Bluetooth / 2,4 GHz radio; no stand; 1D-only; a forced prefix.
- Sample check: the `docs/scanners.md` acceptance — ten of ten reads of the 30 × 20 label, each exactly
  ten digits and Enter; one beep, one read on the stand; the Sensing recipe survives a power cycle.

### G. Label printer Godex G500 UES — 8

- **Godex G500 UES** (USB + RS232 + Ethernet): EZPL, 203 dpi, 104 mm print width, thermal transfer, new;
  an EU adapter; a Cat6 drop to the assembly pair and a DHCP reservation. Bought in Ukraine (01.11:
  ₴12 370 at Hottorg, discounted until ≈ 26.11, then ₴13 899; Tech Solutions ₴12 499, СМАРТ СКАН ₴12 496;
  TOPSCAN ₴11 653 «Недоступний»; the Hottorg page mixes the G500 UES with the G530 UES — the invoice names
  the G500 UES) — Alibaba's G500 listings ($90–190) do not confirm
  Ethernet.
- Refused: the G500 U (USB-only — no PC at the table); Zebra, TSC, Xprinter and every other language
  (ZPL/TSPL/ESC-POS); 300 dpi units.
- Sample check: answers on TCP 9100; «Тестовий друк» from the server prints three labels with no blank
  between them; Ukrainian text in cp1251 intact (`docs/printing.md`, «Running the diagnostic»).

### H. Consumables for the G500 — by monthly use (the owner's number)

- Labels 30 × 20 mm (the unit label) and 58 × 40 mm (the `spec` fallback), 1" core, roll OD ≤ 127 mm;
  wax/resin ribbon 110 mm × 300 m on a 1" core, the ink side as the G500 takes it. Hypothesis from the
  database (≈ 90 units a day): ≈ 2 000 unit labels a month. Chinese listings found on 29.10 are direct
  thermal. On 01.11 Ukrainian sellers stock thermal transfer: 58 × 40 at ₴105 per 1 000, 30 × 20 at ₴55 a
  roll (count unstated), a wax/resin ribbon 110 × 300 1" OUT at ₴378 — the core, the roll count and the ink
  side are asked of the seller and checked on a sample.

### I. The network

- **A**: Deco X50 2-pack ₴8 309 (jabko, 28.10) × 2.
- **B** (re-read on the sellers' own pages 01.11.2026): EAP653 ₴4 999 (Moyo; Epicentr ₴5 774) or EAP670
  ₴7 599 (Telemart; Moyo ₴8 074) × 9; OC200 ₴5 999 (KTC, Moyo). A PoE+ switch with ≥ 9 PoE ports and a
  budget for the APs' draw: nine EAP653 ≤ 122 W (13,5 W each), nine EAP670 ≤ 188 W (20,8 W each).
  TL-SG2218P (16 PoE+, 150 W, 2 SFP) ₴12 031 (Moyo, «Закінчується») carries nine EAP653 but not nine
  EAP670, and TP-Link marks it **End of Life**; 2 × TL-SG2210MP (8 PoE+, 150 W) ₴8 999 each (Telemart)
  carry either. The TL-SG2016P (8 PoE, 120 W) fails the budget. Which switch: card В-77 — **decided 01.11.2026 on Fable: ★ two TL-SG2210MP** (an End-of-Life model gets no firmware and darkens the whole hall with one failure; +₴5 967, ≈ 0,3 % of the budget, buys the EAP670 headroom and half a hall on one failure); the purchase at the owner's word. For 200: 17 APs —
  EAP653 on two 16-port switches (230 W of 300), EAP670 on three 8-port (354 W of 450). EAP650 not
  re-read.

### J. Software and licences

- Fully Kiosk Browser PLUS: «Single License costs 8.90 €» per device plus tax, one-time, lifetime
  (≈ ₴451 at NBU 50,68); a volume licence for 10+ devices exists with an unquoted discount — ask for 110
  (979 € ≈ ₴49 600 before the discount).
- MDM past ≈ 20 tablets: ★ Headwind MDM Community — «Free & Open Source», runs on-premises; the
  alternative Samsung Knox Manage ≈ $24–30 / €31,97 per device per year from resellers (no price on
  Samsung's page) → ≈ ₴120–178k a year for 110.

### K. The server (for 200 and 1000, by НГ-1)

- Class prices, not a choice: a new i5-12400 / 32 GB / 1 TB desktop ₴19 599–20 099 (PowerCube, unavailable
  on 30.10; NVMe unstated); a used HP ProLiant ML30 Gen10 ₴28 499–28 500 (OLX, Kyiv); a used Dell
  PowerEdge T340 ₴56 500 (OLX); a new T340 from ₴42 096 (unavailable). For 1000: ≥ 8 cores, 32 GB, NVMe,
  two backend replicas behind nginx, pgbouncer, Postgres tuned — a separate design.

### L. One socket per place — 105

- A 220 V socket in the table from the electrician, or a 4–5-socket Schuko strip with surge protection
  under the top (01.11: Gembird SPG5-G-6G ₴199 in Ukraine; Alibaba 29.10: $2,00 ≈ ₴90; LDNIO SC5415
  $8,54 ≈ ₴390).

## The budget (UA prices incl. VAT and in stock, re-read 01.11; Chinese rows ex-shipping and duties)

| | Minimum, ₴ | With headroom ★, ₴ |
|---|---|---|
| One place (tablet, enclosure, arm, hub, charger, glass, scanner, socket strip) | 14 457 | 19 346 |
| 100 places | 1 445 700 | 1 934 600 |
| Spares (tablets 10, enclosures 5, arms 5, hubs 10, chargers 10, glass 20, scanners 10, strips 5) | 138 340 | 177 870 |
| Printers G500 UES 7 + 1 at ₴12 370 | 98 960 | 98 960 |
| Network A (four Decos) | 16 618 | 16 618 |
| Network B (9 APs + OC200 + PoE switch; 01.11) | 63 021 | 92 388 |
| **100 places with A** | **1 699 618 (≈ $37 300)** | **2 228 048 (≈ $48 900)** |
| **100 places with B ★** | **1 746 021 (≈ $38 300)** | **2 303 818 (≈ $50 600)** |
| Fully Kiosk PLUS, 110 × 8,90 € | 979 € ≈ 49 600 | 979 € ≈ 49 600 |
| **200 places with B** (places × 2, spares × 2, printers 14 + 1, 17 APs + 2–3 switches) | **3 468 674 (≈ $76 200)** | **4 572 669 (≈ $100 400)** |

Plus, for 200: the server by НГ-1 (₴20–29k), the /22 re-addressing, the cabling by quote. Versus P-34
(Alibaba ex-VAT/shipping; landed ≈ +25–35 %, a hypothesis): the PC minimum ₴1 730k → ≈ ₴2 160–2 340k
landed against the tablets' ₴1 700k incl. VAT; the PC ★ 21,5" IP65 ₴2 270k → ≈ ₴2 840–3 060k against the
tablets' ★ ₴2 304k — the tablet architecture is 19–27 % cheaper at equal tier once import costs are
counted, at 1,5–3 kW instead of 8.

## Samples before the main order

One tablet of each tier (Device Owner, the limiter, 24 h on the hub with the scanner, the page without
scrolling, readable at the bench, the tone); one enclosure + arm (no removal without the key, the cable
reaches, the buttons covered); one hub + charger (the charge rises with the scanner working); one scanner
of the lot (ten of ten, Sensing after a power cycle); one G500 UES (TCP 9100, three labels, cp1251); one
EAP653 + the OC200 on the pilot's three tables (adopted, PoE, the pilot's tablets and phones hold) —
then the hundred.

## Not in this list

The UPS for the server, the gateway and the switches; ≈ 28 Cat6 drops and patch cords (the electrician's
quote); badges (Ц, deferred); the workers' phones (their own); the server for 200 (НГ-1 decides).

## What the owner owes

1. **Re-answered 14.12.2026: Deco for the hundred tablets, no Omada this year (plan P-201, roadmap И-15).** Before the 2-pack is bought the owner reads the «Ver» on the four units he has. The earlier answer, kept for the day place 101 comes: ~~The network: B Omada (★) or A four more Decos — card В-54.~~ Answered 31.10.2026 «a»: Omada, with «собери полную архитектуру… протести» and four Decos to place — the Decos stay the office, warehouse and transition network (P-42 addendum 2); the test is on the first batch's sample. Omada is bought in Ukraine, not in China: TP-Link's Chinese line (TL-XAP…) runs Chinese firmware and cloud and is not the global EAP/OC SKU — card В-81.
2. The tablet tier: Galaxy Tab A11+ 6/128 (★) or Redmi Pad 2 4/128 — card В-55.
3. The samples above before the main order; the enclosure's path (MOQ 300 abroad, or a local metal shop).
4. The monthly label use, for line H.
5. **Answered 31.10.2026 В-64 «b»: the server moves next to the gateway, onto the cable, and the three Godex stay where they are on the spare Debian client as the «М» print host (plan P-60, roadmap И-11).** The day the server moves (the script is ready; the owner on site) and the НГ-1 slot —
   ★ 30.10 18:30.
6. The MDM at order time: ★ Headwind, or Knox Manage.

## Appendix — the rejected alternative: «P-34», a mini-PC and a touch monitor per table (29.10.2026)

The kit: a fanless x86 mini-PC (N100, 8/128, an Intel Wi-Fi 6 card) + a 15,6" PCAP 10-point touch monitor
(21,5" priced too) + a desk-clamp arm + the XB-D30 + a surge strip; a Godex G500 on the assembly PC's USB
through the print agent; the Debian 13 kiosk image (`scripts/station-kiosk/setup.sh`) on every table.
Prices read on Alibaba 29.10 (ex-shipping and taxes): PC ₴6 030–7 070, monitor ₴7 200 (15,6"), ₴17 690
(15,6" IP65), ₴9 350 (21,5" IP65), scanner ₴2 100 (Ukraine), arm ₴550–910, strip ₴90–390 → a place
₴15 970–29 430 → 100 places ₴1 730 000–3 150 000 (≈ $38 000–69 000); ≈ 8 kW across the hall. Rejected
30.10 by the owner's word; on the merits: three devices and an OS image per table instead of one sealed
tablet, the touch controller as a separate failure source (the a1_0 eGalax lesson), no battery against a
power blip, 8 kW, and — once duties and VAT are counted — 20–25 % dearer than the tablets at equal tier.
What survives from it: the scanner, the Godex printer, Wi-Fi at the tables, one socket per table, and the
sample-acceptance lists.
