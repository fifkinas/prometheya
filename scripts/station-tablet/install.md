# The table tablet — install and acceptance («Т-4»)

One Android tablet in a locked metal box at a bench, running the table's own station
page in Fully Kiosk Browser. It replaces the wall PC's screen at that table; the design
and the reasons are `docs/stations.md`, «The table tablet («Т»)», and the plan's
«Batch Т». This file is the bench procedure: unbox → configure → lock → accept. It is
written for the pilot's one tablet at assembly and holds for every tablet after it.

Nothing here is typed into chat or committed: the Wi-Fi passphrase, the tablet password
(the kiosk unlock) and Fully's exit PIN are typed on the tablet by the owner or the
brigadier, and nowhere else.

## 0. What is on the bench

- The tablet, factory-fresh or factory-reset (a used one is reset before anything else —
  Settings → General management → Reset → Factory data reset on Samsung).
- A USB-C cable to a computer with `adb` (Android platform-tools) — for step 3 only.
- The PD hub (USB-C in, USB-C PD pass-through, USB-A out), the 25 W charger, the
  table's wedge scanner, three tempered-glass protectors, the box and its mount.
- Which table this tablet goes to. Nothing about it is typed on the tablet: the start
  URL is one constant, and the table is chosen on the site after the unlock (step 6).

## 1. The device, before any account

Order matters in this step: Android refuses to make an app the device owner (step 3)
while any account — Google or Samsung — is signed in on the device. Do not sign in to
either during the first-run screens; skip them.

1. First-run: language, the plant Wi-Fi (the owner types the passphrase), skip every
   account, decline every optional service.
2. Settings → Software update: install what is offered, then reboot. Repeat until
   nothing is offered — the WebView the station page runs in updates with the system.
3. Battery protection on. Samsung One UI: Settings → Battery → Battery protection (or
   «Protect battery»; the newest One UI offers Basic / Adaptive / Maximum — take
   **Maximum**). This is the one setting that keeps a tablet on mains all day from
   swelling in its second year; a tablet without it does not go to a bench.
4. Developer options: Settings → About tablet → Software information → tap «Build
   number» seven times; then Developer options → **USB debugging** on.
5. Physical keyboard: Settings → General management → Physical keyboard →
   **Show on-screen keyboard** on, and the layout of the physical keyboard set to
   **English (US)**. The scanner is a keyboard to Android: without the first switch the
   touch keyboard disappears the moment the scanner is plugged in, and the table PIN can
   no longer be typed; without the second, a table sticker's letters arrive in another
   layout and the page reads a wrong code.
6. Display: screen timeout to the maximum offered (Fully keeps the screen on from step
   4 on; this is only the fallback while it is not running), auto-rotate off,
   landscape.

## 2. Fully Kiosk Browser

1. Install Fully Kiosk Browser (Play Store without signing in is not possible — take
   the APK from the vendor's own site, fully-kiosk.com, and allow the install from the
   browser it was downloaded with, once).
2. Start it once and give it what it asks for at first run.
3. The PLUS licence is per device (8.90 €, one-time): buy it from Fully's own «PLUS»
   screen inside the app, so it is bound to this tablet's device id. Kiosk mode, the
   JavaScript interface and the scheduled sleep below are PLUS features.

## 3. Device owner — one command, at the bench

With the tablet on the cable and no account on it (step 1):

```bash
adb devices                      # the tablet listed as «device», not «unauthorized»
adb shell dpm set-device-owner de.ozerov.fully/.DeviceOwnerReceiver
```

The answer begins with «Success: Device owner set». «Not allowed to set the device
owner because there are already some accounts on the device» means an account slipped
in: remove it (Settings → Accounts and backup → Manage accounts) and run the command
again. Device owner is what lets Fully switch the screen off on a schedule and reboot
the tablet when asked; it also means the tablet can be released from kiosk use only by
a factory reset — that is the point.

Accounts may be added after this step if they are ever needed. None is needed for the
station page.

## 4. Fully's settings

The values, by what they do. Find each in Fully's settings menu (its sections shift a
little between versions; the names below are the setting's own).

| Setting | Value | Why |
|---|---|---|
| Start URL | `https://svarog.net.ua/station` | one constant on every tablet, no code: the site says which table («СК-38»). Over https: the plant runs `COOKIE_SECURE=true`, and the kiosk cookie is refused over plain http (`docs/stations.md`, the wall PC section) |
| Kiosk mode | on | the person at the bench cannot leave the page |
| Kiosk exit PIN | the owner's | typed by the owner on the tablet; never in this repository, never in chat |
| Clear cache on start / clear cookies on start | **off** | **load-bearing.** The one-year kiosk cookie lives in Fully's web profile and is the tablet's only credential. A profile cleared at start is a tablet that asks for the tablet password every morning |
| Keep screen on | on | a station is read at a glance; a dark screen is a missed scan result |
| Screensaver | off | the page is the screensaver |
| Scheduled sleep / wake | screen off 19:00, on 06:00, Mon–Sat; off all Sunday | the panel's life; needs device owner (step 3). Without it, keep the screen on and lower the brightness at night |
| Reload on network reconnect / on error | on | a Wi-Fi drop must not leave an error page on the bench |
| JavaScript interface | on, for `https://svarog.net.ua` only | the station page will read the battery and the charger through it («Т-2b»); no other origin may call it |
| Motion detection | off | the front camera records nothing and wakes nothing |
| Camera / microphone access for web pages | denied | the station page asks for neither — the scanner is the door |
| Autoplay of media | on | the station page plays a tone on every answer — accepted, refused («СК-1»); without it the first tones of a page wait for a touch |
| Orientation | landscape, locked | the cabinet panel sits beside the scan surface at 11″ landscape |

**Then save the settings into the repository, once.** After the first tablet passes
step 7, export Fully's settings to a file (Fully's own «Export settings», in its other
settings) and commit it as `scripts/station-tablet/fully-settings.json` **after** opening
it and blanking every PIN and password field — an export carries the kiosk exit PIN and
the remote-admin password if one is set; `grep -i -E "pin|pass" fully-settings.json`
before the commit must show only empty values. Every next tablet imports that file
(«Import settings»), and nothing on it is typed by hand: the start URL is in the file.

## 5. The box, the mount, the scanner

1. A protector on the screen before the tablet goes into the box. Two spares go in the
   brigadier's drawer: spatter pits the protector, and a pitted one is replaced in a
   minute.
2. The tablet into the locked box, the hub inside the base, the charger cable through
   the base. The key stays with the brigadier.
3. The box on its mount: a fixed tilt bracket at a production bench (20–30° toward the
   seated eye, above the hand line, at least 50 cm from the electrode or the iron, on
   the side away from the welding hand); a gas-spring arm at a shared point.
4. The scanner into the hub. If the table had a wall PC, unplug the scanner from it
   first: one scanner, one screen.
5. **If the table keeps its PC as the print host** (the pilot's assembly table: its
   Godex stays on the PC's USB until a network printer replaces it), the PC's own
   kiosk unit is switched off so the table has one screen — over SSH, by the
   programmer, never by the person at the bench:
   `sudo systemctl disable --now station-kiosk@<code>.service`. The print agent stays.

## 6. The unlock

The page opens on «Стіл заблоковано. Введіть пароль планшета.» The brigadier types
the tablet password on the touch keyboard, once. The kiosk cookie is then good for a
year, and it survives Fully's restarts and a pulled plug because Fully keeps its web
profile (step 4, «Clear cache on start» off).

The page then says «Планшет «…» ще не закріплений за столом — закріпіть його на «Пристрої →
Планшети»». On «Пристрої» → «Планшети столів», at this tablet's row, choose the table in
«Поставити на стіл…» and press «Поставити». Compare «Пристрій …» on the row with the corner
of the tablet's screen first. The tablet opens the table within a minute. Moving it later
is the same field, «Перенести на стіл…», with nobody walking to the tablet.

A rotation of the tablet password locks this tablet with every station and every wall
tablet (`docs/stations.md`, «The kiosk-password rule»): the brigadier's round of the
floor includes it, on the touch keyboard.

## 7. Acceptance — before the tablet is left at the bench

Each line is done and seen, not assumed.

1. **The page.** The table's label in the header, the scan surface below it.
2. **A serial.** Print a run at this table (or take a printed label from the shelf);
   scan it: the result line and the article card (`docs/stations.md`, «The pick by
   order and the card after a scan») appear within a second.
3. **The wedge is whole.** Ten serials in a row arrive whole — no dropped or doubled
   digit. A broken one is a hub or a layout fault (step 1.5), not the server's.
4. **The PIN.** «Увійти паролем» → payroll number and PIN on the touch keyboard (with
   the scanner plugged in — step 1.5 is what makes that keyboard appear) → the seat.
5. **The cabinet.** «Мій кабінет» opens the side panel with the person's «Стіл» tab;
   one reprint from it; three minutes without a touch close the panel and leave the
   seat («Т-2a»).
6. **A seat change.** A second person's PIN asks «Пересісти сюди» with the first person
   named.
7. **Power.** The charger's indicator on the tablet says it is charging with the
   scanner on the hub. Not every hub charges and carries a device at once — this is the
   pilot's first measurement, and a tablet that does not charge here goes back to the
   bench with another hub.
8. **The plug.** Pull the charger, then the Wi-Fi (switch the node off for a minute):
   the page comes back by itself, still unlocked.
9. **Restart.** Reboot the tablet: Fully starts by itself on the table's page, still
   unlocked.
10. **«Пристрої» («Т-2b»).** Within a minute of the page opening, «Пристрої» →
    «Планшети столів» shows the tablet: the table, the model, «Fully …», the charge with
    «заряджається». Give it its name there. Pull the charger for two minutes: the line
    turns to «не заряджається з …»; plug it back. Press «Перезапустити сторінку»: the
    page reloads within seconds and the line under the tablet reads «виконано».
    «Перезавантажити планшет» once: the tablet drops off the line for about a minute and
    comes back — if it does not drop, Device Owner was not given (section 3), and the reboot
    from the site will never work on this tablet.
11. **The badge («Т-1»).** Print the assembler's badge from the dossier, or with
    «Надрукувати бейдж» on the foreman's phone, and put it in its lanyard card. Hold it to the
    scanner's stand: the header names the person and «Мій кабінет» opens by itself, the
    «Стіл» tab inside it. Close the panel and hold the badge again: it reopens with no
    dialog. A badge printed before the last «Видати новий бейдж» answers «Бейдж не діє.
    Новий видає бригадир або відділ кадрів.» — that is the old one, and it goes in the bin.

**With our own shell instead of Fully** (A13-S3), once on the first Samsung: «Перезапустити USB» from
the tablet's row, and within its two seconds the shell killed (the crash is played with
`adb shell am crash ua.net.svarog.kiosk` on the debug build, with adb over Wi-Fi: the restart cuts
the cable's adb too). The shell starts again by itself and
switches the USB data lines on; the scanner must read after it. If it stays dead, the lines are still
off: write it down before the tablet is restarted.

## 8. The two weeks (the pilot, «Т-6»)

Read on the one table, written down daily by the brigadier: the battery level at the
end of the shift with the scanner on the hub (five days); ten of ten serials whole; the
cookie after a Fully restart and after one pulled plug; «не бачу» / «не дістаю» counts
and the seconds from the seat to the first print; twenty print runs from the tablet,
zero lost (`label_runs` is the proof); the tablet's ping loss through a shift. All six
pass → the specification goes to the distributor for the lot. The numbers go into
`docs/stations.md` beside the tablet section.
