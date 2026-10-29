# The hundred places — hardware architecture and the buyer's list («P-34», 29.10.2026)

The owner's word of 29.10.2026: the architecture for a hundred tables is decided today from what the
pilot has already shown, and the buyers get a requirements list they can source in China. This document
is the engineering record of that decision. The buyer-facing list in Russian, with two price tiers per
item, is the page «Закупка на 100 мест» (the session's artifact registry has the link); when the two
disagree, the page is the one the buyers read and this file is the one the code follows.

What it supersedes: the «decide after the pilot» stance of 11–12.10.2026 (stage 1 = a headless PC + a
scanner + the phone, the touch monitor later) and the Ф-W1/W2/W3 purchase waves of `docs/roadmap.md`.
The pilot now confirms the decision rather than making it. Everything in `docs/network-100.md` about
cabling a hundred tables is history since the «Т» amendment of 03.10.2026: the table device is on Wi-Fi.

## One place

```
            Deco X50 node (Wi-Fi 6, 5 GHz)  . . . . . . . . . . . . . . .
                                                                         .
   +----------------------------------+                                  .
   |  15.6" PCAP touch monitor (FHD)  |   <- HDMI + USB (touch) ---+     .
   |  on a desk-clamp VESA arm        |                            |     .
   +----------------------------------+        fanless mini-PC  <--+ . . .
            |  (the mini-PC hangs on the arm's VESA plate)  |
            |                                                +-- USB --> 2D scanner on its stand
            |                                                +-- USB --> Godex G500 (assembly pair only)
   table ---+------------------------------------------------+
            power strip, 4 x Schuko with surge, screwed under the table
   the worker's own phone: scans the table's login QR, nothing to buy
```

- **The PC** runs the Debian 13 kiosk of `docs/stations.md` (`scripts/station-kiosk/setup.sh`): Chromium
  full screen on `https://svarog.net.ua/station`, the one-year kiosk cookie in `/var/lib/station-kiosk`.
  It is signed in as nobody; the person is whoever holds the table (phone QR, badge or the table PIN).
- **The monitor** is a touch screen because the tables are small and a mouse is refused (the owner,
  12.10.2026); the touch is projected-capacitive and the controller is one HID multitouch digitizer
  (`hid-multitouch`), because the pilot's eGalax `0eef:0001` taught what a second input node does to a
  finger (`docs/stations.md`, «The touch monitor at a1_0 lagged»).
- **The scanner** is the wired Syble XB-D30 class on a stand in «Sensing Mode» (`docs/scanners.md`): a
  USB keyboard that types the label's ten digits and Enter into the page.
- **The printer** is a Godex G500 on the assembly PC's USB, one per pair of assembly tables, driven by
  the print agent (`docs/printing.md`, «The printer on the table's own PC»). Only EZPL is spoken.
- **The network** is the Deco X50 mesh: the PC joins on Wi-Fi 6 at 5 GHz; its RJ45 is the fallback for
  a zone the ping test refuses (welding, decided on the pilot bench). Cables go to the nodes' backhaul,
  the server, the TV and the server-room printers — about twenty drops in the hall, not a hundred.

## The hall

| Zone | Tables | Touch PCs | Scanners | Printers | Deco nodes |
|---|---|---|---|---|---|
| Soldering | 32 | 32 | 32 | — | 2 |
| Welding | 24 | 24 | 24 | — | 2 |
| Assembly | 14 | 14 | 14 | 7 (one per pair) | 1 |
| Second hall: preparation 8, tunnel 2, packing 12, ВТК 2 | 24 | 24 | 24 | — | 1 |
| Server room | — | — | — | 3 (existing) | 1 |
| **Order** | 94 → **100** | **100 + 5** | **100 + 10** | **7 + 1** | 7 = 3 standing + 4 |

The hall book counts 92 tables plus the two ВТК benches; the order is a hundred places by the owner's
word, and the places over 94 are boxed spares. Node counts follow the 30-clients-per-node rule of
`docs/network-100.md` with a phone beside every PC; two more 2-packs make seven. The welding zone's
Wi-Fi is the one open measurement; its fallback is a drop into the PC's own RJ45 — no adapter is bought.

Power: a place draws about 60–80 W (PC ≈ 36 W, monitor 20–30 W, scanner 2.5 W, a printing G500 ≈ 50 W);
a hundred places are ≈ 8 kW across the hall. That is the electrician's line plan, not a purchase row.

## The decisions, with the alternative named

| # | Decision | Alternative, and why not |
|---|---|---|
| D1 | Separate parts: fanless x86 mini-PC + PCAP touch monitor + scanner | A 15.6" N100 panel PC: one brick, fewer cables — but the Wi-Fi card is rarely choosable, a dead panel takes the PC and its cookie with it, and the kiosk image is proven on separate PCs. Priced for comparison only; bought only if a sample passes the same Linux checks. |
| D2 | Touch on every table, 15.6" FHD on a VESA arm | Plain monitors at the 56 scanner-only tables save the touch premium but leave the table PIN and «Увійти паролем» unusable there. Rejected by the owner's 12.10 word. 21.5" priced too; the owner picks per zone. |
| D3 | Wi-Fi 6 per table, seven Deco nodes, ≈ 20 drops | Cabling every table (`docs/network-100.md`, ≈ ₴190k of switches, cable and labour) — refused by the owner 29.10 («minimum wires»). |
| D4 | Wired XB-D30 class on a stand, 100 + 10 | Radio scanners: the owner's wireless unit sleeps after minutes and Bluetooth is invisible to the device agent. |
| D5 | Godex G500 USB per assembly pair, 7 + 1 | Any other printer family: the queue speaks EZPL and nothing else. The UES (Ethernet) variant only where no PC hosts the printer. |
| D6 | Desk-clamp VESA arm + a 4-socket surge strip per table | Wall tilt brackets for tables against a wall — decided on site, bought locally. |
| D7 | Spares: PCs 5, monitors 5, scanners 10, printers 1, arms 5, strips 5 | A larger electronics spare share buys nothing in year one; scanners keep the standard's one-in-ten. |

## The buyer's specification

Every «must» below is a property the plant's software already depends on. The price tiers (the minimum
that works, and the one with headroom) live on the page, each with its source URL and date.

### A. Fanless mini-PC — 105

- x86-64, Intel N100 / N97 / N5095 / J4125 class; **passive cooling, no fan** (the hall's dust).
- 8 GB RAM; 128 GB SSD (M.2 SATA or NVMe), **not eMMC**; no operating system (the image is ours).
- **Wi-Fi 6 (802.11ax, 2×2, 5 GHz) on an Intel AX200/AX201/AX210/AX211 or MediaTek MT7921/MT7922 M.2
  card** — Debian ships their firmware; a Realtek RTL8852/RTL8821 card is refused or replaced before shipping.
- Gigabit Ethernet RJ45; two video outputs, at least one HDMI; ≥ 4 × USB-A; HDMI audio or a 3.5 mm jack.
- 12 V DC input with a 220 V adapter and an EU (CEE 7/7) plug; a socketed CR2032 for the RTC.
- BIOS: «Restore on AC power loss: power on»; Secure Boot off or Debian-signed; USB boot.
- VESA 75/100 plate or holes, so the box hangs behind the monitor on the arm.
- Refused: a fan, eMMC, ARM «TV boxes», VGA-only, two USB ports, a Realtek radio.
- Sample check: boot a Debian 13 live stick; `lspci -nn | grep -i net` names Intel or MediaTek; `iw list`
  lists HE capabilities; every USB port and both video outputs work; pull the plug and put it back — it
  boots unasked; `scripts/station-kiosk/setup.sh` brings the station page up over Wi-Fi.

### B. PCAP touch monitor — 105 (15.6"; 21.5" priced as the alternative)

- 1920 × 1080 IPS, ≥ 250 cd/m², anti-glare glass, ≥ 3 mm tempered.
- **Projected-capacitive, ≥ 10 points, the controller a standard USB HID multitouch digitizer**
  (Windows «HID-compliant touch screen», Linux `hid-multitouch`, no vendor driver). Thin-glove mode welcome.
- HDMI in; USB-B or USB-C for the touch; built-in speakers ≥ 2 × 1.5 W (the station's refusal tone);
  12 V adapter, EU plug; VESA 75 or 100.
- Tier 2: industrial open-frame or desktop in metal with an IP65 front.
- Refused: resistive (4/5-wire), SAW, infrared frames; the eGalax `0eef:0001` or any single-touch /
  mouse-emulation controller; two-point controllers; Windows-only drivers; VGA-only.
- Sample check: on Debian `xinput list` shows exactly one touchscreen device and **no mouse twin**;
  `evtest` reports `ABS_MT_SLOT` and `ABS_MT_POSITION_X/Y`; a finger drag scrolls the station page without
  selecting text; ten fingers register in a multitouch test page; the speaker plays the refusal tone.

### C. Wired 2D scanner with a stand — 110

- USB, **USB-KBW (HID keyboard)**, Enter (CR) suffix and an empty prefix, both set by the manual's codes.
- Reads QR model 2 at a 0.625 mm module (a 13.1 mm symbol) from the working distance; Code 128 and
  DataMatrix for the setup sheets and the 25-digit badge.
- **A stand in the box and hands-free reading on it** (auto-sense / «Sensing Mode»: reads when a label is
  raised under the head, no trigger); the same-code re-read delay adjustable 1–3 s.
- Class: Syble XB-D30 (the plant's standard) or an OEM twin with the same modes; tier 2 Zebra DS2208 + stand.
- Refused: Bluetooth / 2.4 GHz radio; no stand; a fixed Tab or empty suffix; 1D-only (laser); a forced prefix.
- Sample check: the `docs/scanners.md` acceptance — ten of ten reads of the 30 × 20 label at the bench
  distance, each exactly ten digits and Enter (the station counts them: «Замір пілоту»); on the stand in
  Sensing Mode one beep, one read.

### D. Label printer Godex G500 — 8

- Godex G500 or G500 UES: **EZPL**, 203 dpi, 104 mm print width, thermal transfer and direct thermal, USB-B;
  EU adapter, a USB cable ≥ 1.8 m.
- Refused: Zebra, TSC, Xprinter and every other language (ZPL/TSPL/ESC-POS); receipt printers; 300 dpi units.
- Sample check: on the assembly PC through the print agent, «Тестовий друк» prints three labels in the
  native mode with no blank label between them (`docs/printing.md`, «Running the diagnostic»).
- Bought abroad only if cheaper than the Ukrainian seller with shipping (G500 UES ₴11 559 on 11.10.2026).

### E. Consumables for the G500 — by monthly use (the owner's number)

- Labels 30 × 20 mm (the unit label's roll, the «tight» layout) and 58 × 40 mm (the `spec` fallback),
  1" (25.4 mm) core, roll outer diameter ≤ 127 mm; wax/resin ribbon 110 mm × 300 m on a 1" core, the ink
  side as the G500 takes it (confirm against the Godex manual at order time).
- Hypothesis from the database (180 units 27–29.10.2026, ≈ 90 a day): ≈ 2 000 unit labels a month.

### F. Monitor arm — 105

- Desk clamp for a 10–80 mm table edge, VESA 75/100, rated 2–8 kg (monitor + the mini-PC on its plate),
  tilt and swivel; tier 1 a fixed arm with tilt, tier 2 a gas-spring arm. Refused: plastic, VESA 200-only, no tilt.

### G. Power strip — 105

- 4–5 Schuko (type F) sockets, 16 A, 1.8–3 m cable with a CEE 7/7 plug, surge protection, screw holes for
  mounting under the table, CE-marked; tier 2 adds a switch and two USB-C PD ports.

## Not in this list

The four Deco X50 nodes (two 2-packs, a Ukrainian shop), the UPS, ≈ 20 Cat6 drops and patch cords,
three USB keyboards for the brigadiers (the unlock after a reboot), badges (Ц, deferred), the server
(the НГ-1 load test says whether it needs memory), phones (the workers' own).

## What the owner owes

1. 15.6" everywhere or 21.5" at assembly and ВТК — by the two price reads.
2. The monthly label use, for the consumables line.
3. One sample of A, B and C bought first and checked by the lists above before the main order.
