# Production stations: the wall PCs, the scanners, the pilot

Batch «З» (11.09.2026) puts a PC with a monitor and a barcode scanner at each production table. The PC itself is signed in as nobody. It records what the scanner reads, credits the work to whoever has taken that table (with their phone at the table's QR, or with the table PIN on the station itself), and prints the pack labels at assembly. This document covers setting a station up, the rules for running one, and what to do when it refuses. The install itself is in `scripts/station-kiosk/install.md`; the label and the printer are in `docs/printing.md`; the two books that run side by side during the pilot are in `docs/shifts-and-exports.md`.

## What a station is

- **A page, `/station/<code>`** (`features/stations/StationApp.tsx`), one per table. `<code>` is the table's `workplaces.code`. It is an unattended route (`App/unattendedRoutes.ts`): no session gate, no password-change curtain, no «Сесію завершено» redirect — nobody is standing there to answer one.
- **Its only credential is the kiosk cookie**, the same `kiosk_token` the wall tablets hold, set by the tablet's own `POST /api/v1/auth/kiosk-unlock` and good for a year (`KIOSK_SESSION_EXPIRE_MINUTES`, 525 600). A 401 from `GET /station/<code>` is the lock, and the page puts the tablet's unlock card (`KioskUnlockScreen`) under the gate's own sentence. Nothing about the lock is stored in the browser: only the server knows whether the cookie is still good. The table PIN login (`POST /api/v1/auth/station-login`, «Taking a table without a phone» below) sits behind the same gate and the same cookie.
- **Every station route passes the STATION gate** (`api/routers/production.py`, `station_gate`): the request comes from the factory LAN (`connection_on_factory_lan`) **and** carries a valid kiosk cookie. Both are asked on every request, so a rotated password stops a station at its next poll, not at its next reboot. The three sentences live in `core/netpolicy.py` (`STATION_*`); the WebSocket's `station:<code>` topic asks the same question at its handshake and imports the same constants.
- **The work is credited to whoever holds the table at that moment.** A worker binds themselves by scanning the table's laminated QR with their own phone (`/w/<code>`, below), by scanning their badge on the station's own scanner («Т-1», below) or, with no phone and no badge, by typing a payroll number and the table PIN at the station (below). A scan at a free table is still recorded, credited to nobody, and the station says «Стіл не закріплений — виробіток нікому не зараховано. Відскануйте QR зі столу своїм телефоном.» The header says the same thing all the time the table is free, in the warning colour: «Стіл вільний — відскануйте свій бейдж або QR стола телефоном». At **23:50** the scheduler releases every open binding (`close_open_bindings`, release reason `shift_end`), so a worker who went home bound is not credited tomorrow morning for whoever scans at their table before they bind again.
- **Four kinds of table** (`workplaces.station_kind`):
  - `assembly` — picks the article and the number of labels (1–200), mints the serials and prints one `unit_qr` label per pack; then, once a label is on a filled holder, a scan at this table is what makes that pack «зібрано» («П-1», 20.09.2026). Until that scan the serial exists and nothing is built, so the bench needs a scanner like every other scanning table.
  - `welding`, `soldering` — a scan records the stage. The order is enforced: soldering refuses a pack that was not welded, and both refuse a serial nobody scanned at the assembly bench — «Цей номер ще не зібрано: етикетку надруковано, але на столі збирання її не сканували.»
  - `testing` («ВТК») — **the scan is «Готово»** («СК-15», owner 29.10.2026, plan P-25): a scan at a ВТК table records the ok verdict at once (`POST /production/test-result`, `verdict: ok`), with no tap after it. The packer sits here — there is no packing kind — and scans each pack before boxing it; a tester tests first and scans after the decision, so in both trades the scan comes once the pack is judged. One behaviour for every ВТК table, no per-table switch. **«Брак» is pressed first** and the next scan takes it, the КЯ-1 order of every other table: «Брак» opens the reasons and «Де виявлено» («ВТК» chosen), neither required, a tap on them writes nothing, and the next scan is recorded as the defect (`verdict: defect`) and closes the dialog. The chain rule stands: a pack not yet soldered is refused with «Цей виріб ще не пройшов паяння — відправте його на ділянку паяння.» and nothing is written. A wrong «Готово» is undone at the same table — «Брак», then the same pack: the server takes a defect verdict on a `ready` pack (`_next_stage`), and after ВТК only ВТК or the panel sets a defect (В-41). The flash and the tile are the other stations': green when the verdict was recorded (the defect verdict included — the tile then reads «ВТК: брак»), red when refused. A double beep inside 1.5 s is dropped by the scanner hook; a second scan of the same pack later is a second «Готово» event. A pack that is already ready is accepted here as a second check; welding and soldering refuse it. **The pilot has no testing station** (owner, 17.09.2026): the three mini-PCs stand at assembly, welding and soldering, so packs stop at «спаяно», the «готово» tile on `/tv` reads 0 for the whole pilot, and the combo scanner bought for this table waits with it. **«Готово» means tested, and nothing else writes it** («П-3», owner 19.09.2026, verified 26.09.2026): a pack becomes ready only by «Готово» at a testing table — no scan at assembly, welding or soldering, no rework, scrap, discard or desk defect puts it there — and `tests/test_ready_only_by_testing_verdict.py` holds the stage machine and every writer to that. The heat-shrink tunnel and packing are not scan points; they would be a stage after «готово» the day orders need one.
- **A defect found at a work table («КЯ-1», 25.10.2026).** A welder, a solderer or an assembler who picks up a bad pack puts it aside at their own table: «Брак» beside the manual serial field (at assembly, under the day's figures), with the weight of the testing bench's own «Брак», and the same button on the phone's table card (`BoundCard`, `POST /production/my-table/defect` behind the BIND gate). The station's door is `POST /production/defect` behind the STATION gate, the refusal counter and the per-table scan budget (`services/production_service.record_floor_defect`). The form (`features/stations/FloorDefectDialog.tsx`) opens on the last scan's serial, editable; a scan while it is open fills the serial and records nothing. Reasons are the testing bench's tap targets, optional, and an empty dictionary says «Довідник причин браку порожній. Брак запишеться без причини.» The stage is the table's own or one before it — assembly «Збірка»; welding «Збірка», «Зварювання»; soldering «Збірка», «Зварювання», «Паяння» — opening on the one before the table (soldering → «Зварювання», the others → «Збірка»). The write is the `tested_defect` event a verdict writes, with source **`found`**, the table, its holder and the pass; the pack goes to `defect`, and the card keeps «Брак записано: {serial}, {reason or «без причини»}, етап {stage}. Пакет — на полицю браку.» until the next scan. **A `found` defect counts for nobody**: not the finder's «Перевірено», norm, productivity or tempo (`core/tempo.family_of`, `norms_service.day_norms`, `production_reads._AT_A_TABLE`), while the producer of the named stage is charged exactly as for a testing verdict («П-5»). The defect shelf reads «знайшов(ла) на столі «{table}»: {ПІБ}», the pack's history «знайшов(ла) на столі «{table}»». The testing bench keeps its own «Брак» after a scan and refuses this door. **A table puts aside only a pack it can hold** — the stage it receives or its own, as `_next_stage` reads them (assembly: assembled; welding: assembled or welded; soldering: welded or soldered) — and only a stage the pack has reached on its current pass; a pack short of the table keeps the scan's own refusal («Цей виріб ще не зварений. Спершу зварювання.»). Both refusals are in «When a station refuses». **Since «КЯ-10» (29.10.2026)** the phone's form reads its reasons from `GET /production/my-table/defect-reasons` behind the BIND gate (`FloorDefectDialog` `source="phone"`): the station's `/defect-reasons` asks for the kiosk cookie, and its 401 threw the worker out of the cabinet. A reason whose own words name a later stage is not offered before it — «Погана пайка» is the soldering's, so assembly and welding do not show it (`floorDefect.reasonsAt`). The tile names the table that found the defect, «Збірка: брак», «Зварювання: брак», «Паяння: брак» (`LastScanFeedback` `foundAt`), never the bench's «ВТК: брак»; a refusal at the door is kept as a `scan` row as well as counted (`scan_refusals.route_of`).
- **It survives a backend that is still booting.** The `/station/:code` chunk is in the service-worker precache (`vite.config.ts`, the comment by `globIgnores`), so a Chromium that restarted while the server was down paints its station from the cache and keeps retrying. A 5xx shows «Сервер тимчасово не відповідає. Спробуйте ще раз.»; a failed poll behind a screen that already loaded keeps that screen and turns the header badge to «Немає зв'язку». The station polls every 30 s and refetches at once on a `station:<code>` push.

## One scanner per station

The pilot has three scanners and three tables that scan. A scanner is never shared between two stations: the page reads it as a keyboard, so whichever PC it is plugged into or paired with is the table the scan lands on. Since «П-1» (20.09.2026) assembly scans too, and what it scans with is the combo bought for ВТК: that table has no PC in the pilot, so the machine was standing idle and the assembly bench cost nothing. The spare on the list below is what ВТК gets when its PC arrives. The standard, the acceptance, the register, the spares and «the scanner beeps and the screen is silent» are in `docs/scanners.md` («СК-5»).

| Scanner                           | Table                 | Status     |
| --------------------------------- | --------------------- | ---------- |
| Wired XB-D30                      | soldering             | bought     |
| Combo (stationary and handheld)   | assembly              | bought     |
| Handheld                          | welding               | bought     |
| Spare, configured like the others | kept by the brigadier | **to buy** |

**The standard for the hall («Ф-5», 03.10.2026).** A new bench gets the wired XB-D30 on a stand
(«One bench, eight parts» below); the combo at assembly and the welding handheld stay where they are.
One per bench that scans — assembly 14, welding 24, soldering 32, ВТК 2 — and a tenth again as
spares in the server room: about eighty for the hall. Through a tablet the scanner hangs on the PD
hub; whether that hub charges the tablet and carries the scanner at once is the pilot's first number,
and the Bluetooth twin of the same class is the fallback for a tablet whose hub cannot. The one
exception to «no prefix» is the ВТК defect scanner of «Ф-4», the day it is bought (prefix `D`).

The plan leaves the handheld to «welding _or_ the runner, not both». It goes to **welding** for the pilot: nothing in the product has a runner's screen yet — the API accepts `source: "handheld"`, but no page sends it — and without it welding is the one scanning table with no scanner at all.

**How a scanner must be set up.** USB keyboard (HID) mode, no prefix, an Enter (CR) suffix, QR enabled. The page reads it at document level (`features/stations/useWedgeScanner.ts`): keys that end in Enter, at least six characters, none more than 400 ms after the one before, are a scan. **Since «СК-6» (05.10.2026)** a burst whose longest pause is over 120 ms is still taken, and the station names the scanner slow under the result — «Сканер повільний — перевірте кабель або USB-хаб»: the pack went through, and the cable, the hub or the Bluetooth link is what needs a look. Two to five characters that end in Enter are a scanner that lost part of a label: nothing is sent, the Enter goes nowhere, and the station says «Код закороткий: 4 символи, не 10 — відскануйте етикетку ще раз» above the scan before it; a single key and Enter is a person and is left alone. Either line stays until the next scan. The same serial again within 1.5 s is the trigger held too long and is dropped. A key aimed at a text field is a person typing and is left to the field, under the strict 120 ms rule — a person types slower than any scanner; a field that catches a whole scan anyway (the run quantity on assembly, the typed serial on welding and soldering) hands it to the station as a scan, puts its own value back and lets go of the focus. The payload of a `unit_qr` is the bare ten digits (`docs/printing.md`, «Unit QR label»), so what arrives must be exactly ten digits and an Enter — the acceptance test is a printed label, read by each of the three models at bench distance.

**Typing a number instead of scanning it — removed (owner, 29.10.2026).** Welding and soldering had «Ввести серійний номер вручну» for a label too scuffed to read; the owner had it taken off every table («никто этим заниматся не будет и как сварщица узнает серийный номер без скана»), together with the plant-wide «Надруковано етикеток сьогодні» figure, which no bench acts on (the figure stays on the panel's «Надруковано етикеток» card). A pack whose label will not scan is not recorded at the table; how it is put right is an open design question (plan P-31). **Assembly never had the field**: the numbers it scans came off its own printer seconds earlier, two hundred of them are listed on the screen beside the scanner, and the repair for a label that will not read is «Передрукувати», not a typed digit. **Since «М-16» (19.09.2026) the unit label on the 30 × 20 roll carries the symbol and no digits**, so a code that is torn or rubbed off has no number to read out — it is found in the run that made it, not on the pack: the assembly station's «щойно надруковано» list, the phone's «Стіл» tab, or `label_runs` for a run from an earlier day. On the 65 × 20 and 58 × 40 rolls the serial is still printed beside the symbol. Such an event is recorded with `source: "manual"` and the table it was typed at, credited to whoever holds the table, and counted like a scan everywhere: «Звірка»'s rows, the bind rate, the people board, a person's day counts and the norms. The one `manual` event the reads leave out is a desk decision: a defect marked on the panel (`mark_defect`), which has no table and is written under the name of whoever marked it. `_AT_A_TABLE` in `services/production_reads.py` draws that line once for the board, the people board and the bind rate, `worker_day` applies the same test to a person's day counts, and the module docstring gives the reasons.

## The wall PC and the kiosk unit

A mini-PC running Debian, logged into an unprivileged `station` user by LightDM, with Openbox as its window manager and `scripts/station-kiosk/station-kiosk@.service` enabled for its table's code. The unit's comments explain why it is a system unit that draws on the autologin session's display `:0`; the steps are in `scripts/station-kiosk/install.md`. Since «СК-11» one command runs them on a fresh PC — `scripts/station-kiosk/setup.sh`, idempotent, with the instance-less `station-kiosk.service` of «О-4» (install.md, «One command (СК-11)»). The command line, flag by flag:

| Flag                                        | Why it is there                                                                                                                                                                                                                                                                                                                                                                                                                                                                         |
| ------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `--kiosk`                                   | Full screen with no address bar, tabs or menu. Nothing on the station can be navigated away from by accident.                                                                                                                                                                                                                                                                                                                                                                           |
| `--user-data-dir=/var/lib/station-kiosk/%i` | **Load-bearing.** The one-year kiosk cookie is stored in this profile, and it is the station's only credential. A profile that does not survive a reboot — a temporary directory, an incognito window, a home on tmpfs — is a station that asks the brigadier for the tablet password every morning, and scans nothing until somebody who knows it walks over. The unit's `StateDirectory=` creates the directory, owned by `station`, mode 0700, and it is one directory per instance. |
| `--noerrdialogs`                            | An error dialog over a kiosk is a screen nobody can close without a mouse and the know-how.                                                                                                                                                                                                                                                                                                                                                                                             |
| `--disable-session-crashed-bubble`          | Meant to keep Chromium's offer to restore pages after a power cut off the station, where it would sit until clicked. Current Chromium is reported to ignore the flag in kiosk mode (Chromium issue 41150021), so the acceptance in `scripts/station-kiosk/install.md` pulls the plug and looks. If the offer appears, replacing the flag is the owner's decision: the plan fixes this command line.                                                                                     |
| `--password-store=basic`                    | Without it Chromium asks the desktop keyring for a password on every start, in a dialog the kiosk has no way to answer.                                                                                                                                                                                                                                                                                                                                                                 |
| `--autoplay-policy=no-user-gesture-required` | The station page plays a tone on every answer («СК-1»). Chromium lets a page play sound only after a gesture; the scanner's key presses already count as one, so the flag is the guarantee rather than the mechanism. |
| `--touch-events=enabled`                    | «СК-16»: the page gets touch events whatever Chromium guesses at startup about the panel. Harmless at a table with no touch monitor. |
| `--disable-pinch`                           | «СК-16»: a two-finger brush on a touch monitor does not zoom the station out of shape. |
| `--disable-features=OverscrollHistoryNavigation` | «СК-16»: a horizontal swipe does not navigate back off the page. The old `--overscroll-history-navigation=0` switch is gone from current Chromium (checked 28.10.2026); the feature is what remains. A second `--disable-features` on the line would override this one — merge into it. |
| `https://svarog.net.ua/station/%i`         | See below. It was `http://192.168.0.109/station/%i` until 18.09.2026, when two of the plant's own settings made the bare IP unusable. |

`Restart=always` and `RestartSec=5` bring a crashed or closed Chromium back within five seconds, and `StartLimitIntervalSec=0` means the unit never gives up.

**Why the address is the public name over https.** Because two settings measured on the plant on 18.09.2026, while the first station was being accepted, leave no other choice. First: the plant runs `COOKIE_SECURE=true`, so the kiosk cookie carries `Secure`, and no browser stores such a cookie when it arrives over plain http - the paragraph after next is what that looks like from the floor. Second: `FACTORY_LAN_CIDRS` on the plant reads `127.0.0.0/8,::1/128,192.168.0.0/24,95.46.73.84/32`, so the router's WAN address - the address a hairpinned request carries - already passes the STATION gate, exactly as it does for the wall tablets, which have been on `https://svarog.net.ua` for weeks. The station therefore moves to the https name now and does not wait for split DNS: measured from the station itself, TCP 443 to that address is open and `GET https://svarog.net.ua/station/1_1` answers 200 with the certificate verified against the system CA store.

 The reasoning that put the bare IP there, kept because it is still the reasoning behind the gate. The STATION gate asks whether the request came from `192.168.0.0/24`. A request to `192.168.0.109` goes straight across the switch and arrives from the PC's own `192.168.0.x` address. The public name `svarog.net.ua` resolves to the router's WAN address; a request to it leaves through the router and comes back hairpinned, carrying that address as its source (measured 19.08.2026, `docs/auth.md`, «The factory-LAN policy»). On a plant whose `FACTORY_LAN_CIDRS` does not name that address, every station on the https name would say «Ця станція приймає сканування лише із заводської мережі. Перевірте кабель або Wi-Fi станції.» - so on a new plant, read that variable before changing the unit. Port 80 was right for the bare IP: nginx's `default_server` serves the whole site over plain http to any host name other than the public one (`Frontend/nginx.conf`). Port 3000 reaches the same nginx, but it is a different origin, with its own service worker and precache: use the unit's address and do not bookmark the other.

**What `COOKIE_SECURE=true` over plain http looks like on the floor, so it is recognised.** The kiosk cookie carries the `Secure` flag whenever `COOKIE_SECURE=true` (`KIOSK_COOKIE_PARAMS` in `core/security.py`), and a browser does not store a `Secure` cookie that arrives over plain http. The unlock **succeeds** - the password is right and the server answers 200 - and the very next request goes out with no cookie, so the screen returns to «Станцію заблоковано. Введіть пароль планшета.» Every time, on every station, however many times the password is typed correctly, and with nothing on screen to say why. It was found on station-solder-1 on 18.09.2026 in the server's own log, not on the monitor: `docker logs prometheya_frontend | grep <station address>` shows `POST /api/v1/auth/kiosk-unlock` answering 200 and the `GET /api/v1/production/station/<code>` on the next line answering 401. Which value the plant runs is read from the repository's GitHub Variables, not from this file: `deploy.yml` defaults it to `false`, `docs/https-runbook.md` step 4 switches it to `true`. https to the bare IP is not the repair - the certificate names `svarog.net.ua`.

### The touch monitor at a1_0 lagged and missed taps (28.10.2026)

The owner, about the assembly table's touch monitor (station-1): the touch lagged and did not always register a press. A read-only look at the PC the same evening found three facts, and none of them was the PC's load:

- **One controller, three input nodes.** The eGalax `0eef:0001` has one HID interface carrying a touch-screen collection and a mouse-emulation collection; `usbhid` (with the kernel's `HID_QUIRK_MULTI_INPUT` for it) makes a touchscreen node, a mouse node and a pen-like node from it.
- **Mouse and touch both reached X.** Xorg rejected the pen node and took the other two — `type: MOUSE` and `type: TOUCHSCREEN` — so every finger arrived twice, and Chromium cancels a touch gesture when a mouse event lands inside it.
- **The native driver was there, unbound.** `usbtouchscreen` was loaded and used by nothing, because `usbhid` claims a HID-class interface first — and `usbtouchscreen`'s own id table ignores this VID:PID on a HID interface, so a plain bind is refused.

The repair is `sudo touch-egalax` at the table, proved by a tap test: the native driver first, a udev rule hiding the mouse node when that does not count the taps. The evidence, the two routes, calibration and `--revert` are in `scripts/station-kiosk/install.md` §7d.

## The table tablet («Т»)

The owner's decision of 27.09.2026: the final table is a tablet, not a PC with a monitor,
a keyboard and a mouse. An Android tablet in a locked metal box on a mount runs the
table's own `/station/<code>` page in Fully Kiosk Browser; the person reads it and works
it with their fingers; the table's wedge scanner types into it over a USB-C hub; a print
goes from the server to the printer, never through the tablet. The plan's «Batch Т» holds
the reasoning; what a table needs is here.

- **One class, by specification, not by model.** Nine lines, in the order they matter:
  a charge limiter in the OS (Samsung's battery protection) — a tablet on mains all day
  without one swells in its second year; USB-C OTG and charging through a PD hub at once
  (documented by no maker; the pilot measures it); Android 13+ with a WebView updated from
  the store; 10.5–11″ at 1920 × 1200 or better; ≥ 400 nits; ≥ 4 GB RAM and ≥ 64 GB; Wi-Fi
  on 5 GHz; a maker with a service desk in Ukraine and a printed update date; a body that
  fits an 8–12″ universal box. On 27.09.2026 one model met all nine: Galaxy Tab A11+
  (SM-X230). Gloves are not a requirement (owner, 27.09.2026: the screen is touched bare).
- **Why the PC leaves the table.** Android's web view has no WebUSB, so a tablet cannot
  drive a USB Godex; a printer on a tablet's table is a network printer (`docs/printing.md`
  once «Т-3» lands), and with that the PC has nothing left to do at the bench. Where a USB
  Godex stays — the pilot's assembly table — the PC stays beside it as the print host only,
  with its own kiosk unit switched off so the table has one screen.
- **What the tablet does not see: its scanner.** A wedge over OTG is a keyboard to Android
  and invisible to a web page, so a scanner that falls out of the hub raises no message of
  its own (a PC's agent does — «С»). The signal there is the one «Р-18» already sends: a
  seat with no scan for the idle threshold.
- **Sparks, flux, dust.** A tempered-glass protector on every screen from day one (spatter
  pits the protector, not the screen), the box closing the back, the edges and the port,
  the box mounted outside the spark cone and away from the welding hand, the weekly wipe
  with isopropyl alcohol. A polycarbonate lid only where a protector shows pits within a
  month.
- **The install and the acceptance** — the device-owner command, Fully's settings and
  which of them is load-bearing (the web profile that holds the one-year kiosk cookie is
  never cleared), the box, the unlock, eleven acceptance lines (the badge the last) and the
  pilot's two weeks —
  are `scripts/station-tablet/install.md`.
- **Where the three mini-PCs go («Т-5»).** A PC cannot lend its cores to the server — compute does
  not pool across boxes — so the owner's «join them to the server for power» is answered no. They keep three real jobs: one
  stays the print host for a USB Godex at a table until its printer is a network one (agent 1.1,
  «Пристрої» knows it), one is the PC + touch-monitor bench wave 1 measures beside the tablet
  bench («D11», owner 05.10.2026 — wave 2 is decided on those numbers), and one is the spare.
  The warm standby «И-2» is not one of them: its 15 GB disk cannot hold the images, a restored
  database and thirty days of copies, so the owner picked a new box on 04.10.2026
  (`docs/backups.md` «The second machine (И-2)»). The ВТК bench is no longer one of their jobs: «Ф-4» (03.10.2026)
  makes it a tablet on an arm with one scanner on a stand and the touch verdict, and «П-4»'s
  two-scanner bench waits for the day the tester's count passes about 200 packs a day. The
  monitors are not bought, except the one touch monitor of the D11 bench.
- **The pilot, owner 27.09.2026.** One tablet, at assembly. Welding and soldering stay on
  their mini-PCs, headless: the person binds by phone at the sticker, the wedge on the PC
  types into a page nobody sees, an accepted scan reaches the phone's «Стіл» within 10 s
  while the cabinet is on screen (the tab polls every 10 s and stops in a hidden tab), and a
  refused one is heard at the bench as the refusal tone once the PC has a speaker («СК-1»),
  silent until then.

### One bench, eight parts («Ф-2»)

The owner's question of 03.10.2026 — what stands on one workplace — answered once for every bench
that scans (assembly, welding, soldering, ВТК). The page «Архітектура цеху Прометеї»
(https://claude.ai/artifact/VRhPwM8LFR6vkduwsSRoBR) draws it from the front and from above, numbered as here.

1. **The tablet** in the locked metal box behind the 0.33 mm tempered-glass protector (the
   specification above).
2. **The mount.** A fixed VESA tilt bracket at the far edge of the bench: the screen above the hand
   line, tilted 20–30° to the seated eye, on the side away from the working hand, at least 50 cm from
   the electrode or the iron. A gas-spring arm only at shared points — the foremen's desks, ВТК, the
   warehouse — where the screen moves between people, or between the instrument and the pack.
3. **The scanner on a stand** at the rack-side corner of the bench, in presentation mode where the
   model has one, its coiled cable into the box's base. The gesture is «зробив → провів під сканером →
   на стелаж», one motion in the direction the pack is going anyway; the badge card is held to the
   same stand.
4. **The hub and the charger** inside the box's base: one mains cable out of the back of the box,
   nothing on the bench top.
5. **The table's sticker** (`/w/<code>`, laminated, 100 × 100) on the bench's front edge — the phone
   door stays; while nobody holds the table the tablet draws the same QR.
6. **The rack** — the bench's other end rather than a part of it. A rack is named by the zone that
   takes from it, which is the stage it waits for: «Стелаж зварки» holds assembled packs («чекає на
   зварювання»), «Стелаж пайки» welded ones («чекає на паяння»).
7. **The printer shelf** — assembly only («Ф-6»): a G500 UES between a pair of benches, on its own
   Ethernet drop and mains (`docs/printing.md`, «The printer on the network»).
8. **The care line** on the box: the weekly isopropyl wipe, the protector swapped when pitted, three
   spare protectors per tablet kept in the server room.

The badge travels as a laminated card in a lanyard holder, vertical, 54 × 86 mm, with the 30 × 20
sticker inside: the hand holds it up to the stand without touching the tablet, and the card survives
a shift at a welding bench. Nothing else stands on a bench — no monitor, keyboard, mouse or PC. Where
nothing is scanned (preparation, the tunnel, packing, the feeders) there is no tablet and no scanner
until a stage is scanned there.

### The hall as the book has it («Ф-3»)

The layout is the owner's workbook as «Заповнити з книги залу» seeds it («The hall plan» below):
hall 1, top to bottom, **Пайка 32 → Зварка 24 → Збирання 14**, the welding racks along the
assembly / welding border and the soldering racks along the welding / soldering border; hall 2, the
preparation benches (Балансир 4, Стрічка 4) at the top, the tunnel (2) in the middle, «Стелаж 1–8»
under it, Упаковка 12 at the bottom. A pack walks **up hall 1 and down hall 2**: components →
preparation → assembly → welding → soldering → ВТК → tunnel → racks → packing → the door.

What the book lacks was proposed on 03.10.2026 and is drawn on the page as «пропозиція» until the
owner draws it on «Схема залу» — none of it is code, «Створити стіл» exists:

- **A ВТК zone `t` of two benches** (`t1_1`, `t1_2`) at the top of hall 2, between preparation and
  the tunnel: at the exit of soldering and before shrink-wrap. Sized later as `ceil(packs a day ×
  seconds a test / (8 × 3600))` once the medians of «П-6» give the seconds; two is the pilot's guess
  (one bench measures, one keeps the defect shelf).
- **The shared points.** A foreman's desk at the assembly / welding border of hall 1, one at the top
  of hall 1 (soldering), one in hall 2; the warehouse beside the preparation benches; the TV on hall
  1's long wall, where the three zones see it. The server room's place is in no document — it stands
  where it stands.
- **The network.** Six Wi-Fi nodes and about twenty Ethernet drops (`docs/network-100.md`, the
  «Ф-3» count).
- **The codes.** The pilot's three rows are renamed to hall codes by create-and-retire after the
  pilot («О-3»); every other bench takes its code from its zone the day it is created from the plan.

### The tablet on «Пристрої» («Т-2b»)

A station page that runs on a tablet tells the server about the tablet once a minute
(`POST /production/station/{code}/tablet`, the station gate; `useTabletBeat`), and the
tablet becomes a row in «Пристрої» → «Планшети столів» by itself — nobody adds it.

- **Who beats.** A page in Fully Kiosk, or any page in an Android browser. A station PC
  runs the same page in desktop Chromium and is already on «Пристрої» through its agent,
  so it never beats — a second row for one machine would be a lie.
- **What it reports.** The id it is known by (Fully's own device id; outside Fully one
  made once and kept in the page's storage), the model from the user agent, the app
  («Fully 1.56» or «браузер»), the charge and whether it is on the cable — from Fully
  when the page runs there, from the browser's battery read otherwise — and the address
  the server saw. A field the page cannot read is sent empty and the panel says
  «невідомо»; nothing is guessed.
- **«Не заряджається».** A tablet off the cable is a fault only when two beats say so
  (`TABLET_UNPLUGGED_CONFIRM_SECONDS`, 45 s): a cable pulled and pushed back is nothing.
  The line turns red with «Перевірте кабель живлення в боксі і зарядний блок.» It is
  the charge limiter's other half — a tablet that lives on mains and stops charging
  dies at the bench in the middle of a shift.
- **Silent.** No beat for `TABLET_ONLINE_WITHIN_SECONDS` (150) reads «не на зв'язку з
  HH:MM»; in shift hours the watch that tells about a silent PC tells about a silent
  tablet the same way and only once per silence — `station_offline`, «Планшет «…»
  (стіл «…») не на зв'язку з HH:MM» — and the next beat clears it.
- **The two acts.** «Перезапустити сторінку» (the page reloads its start address; any
  tablet on the line) and «Перезавантажити планшет» (only in Fully, and only with
  Device Owner — without it Fully ignores the call and the tablet stays on the line,
  which the confirm and the result line both say; the page cannot tell in advance).
  Each asks first and names the table that stops. The command rides the answer to the
  tablet's next beat, not the socket: the socket's pushes are coalesced and keep the
  last reason only, so a command there could be lost under the next scan. The station
  view carries `tablet_command_waiting` and the page — which refetches that view on
  every push of its topic — beats at once, so a command lands in seconds, not at the
  minute. The page answers before it acts (a reload or a reboot ends it), and the press
  and the answer are journal rows under «Пристрої».
- **«Забути»** — only a tablet that is silent; one on the line would reappear at its
  next beat. A forgotten tablet that opens the page again comes back as a new row under
  its model's name.
- **The scanner is still not seen** (above): a wedge over OTG is a keyboard to Android;
  what it types is timed by the pilot's meter below.
- **Caps.** `TABLETS_MAX` (300) rows at most, counted only when a new device beats — a
  runaway page cannot fill the table; the beat is limited per device, not per address,
  because the whole floor shares one address through the router's hairpin.

### The pilot's measure («СК-3»)

The pilot of «Т-6» passes or fails on six numbers, and three of them are about the tablet
itself: the charge at the end of a shift with the scanner on the hub (1), whether the
scanner's codes arrive whole and under 120 ms through Android (2), and how often the tablet
drops off the network (6). They come off the server, not off somebody's notes: «Пристрої»
shows «Замір пілоту — сьогодні» under every tablet.

- **What is measured.** The page that beats also runs a meter (`wedgeMeter.ts`): one
  listener on the document, started only where the page beats. A burst runs from its first
  key to Enter and starts over after a second of silence (`WEDGE_IDLE_MS`); for each the
  meter keeps the length, the longest pause between two keys (the pause before Enter
  included), the moment and the shape — a serial, a badge, a table sticker, or none of
  those (`classifyScan`). The text never leaves the page. The bursts ride the next beat; a
  beat that fails hands them to the one after.
- **Why a meter and not the scan hook.** The hook drops a burst with a pause over
  `WEDGE_SLOW_GAP_MS` (400 ms) and takes one over `WEDGE_GAP_MS` (120 ms) with no more than
  a warning («СК-6») — and both are exactly what number 2 asks about;
  three hooks on one page (homing, the badge seat, the station's own kind) would count one
  burst three times; and a PC does not beat. So the meter hears every burst, delivered or
  not, once. *Deviation from the design of 05.10.2026, which put `{len, max_gap_ms, at}` on
  the scan body too: the scan body is untouched.*
- **Where it lives.** Redis, two sorted sets a tablet (`pilot:beats:{id}`,
  `pilot:bursts:{id}`), trimmed to a day and written after the beat's row is committed, so
  Redis down costs the measure and never the beat. The panel reads today since Kyiv
  midnight; with Redis down it says «Замір пілоту недоступний» instead of zeros. «Забути»
  deletes the measure with the row.
- **The three lines.** «Останні 10 сканів цілі й швидші за 120 мс: так» (or «ні — 9 з 10»,
  red) with the day's count, the slowest pause and the bursts of no known shape; under ten
  scans it says how many there are and that ten are needed. «Заряд: 100 % о 08:00 → 87 % о
  16:00 · найменше 85 %» from the first beat that reported a charge to the last. «Зв'язок:
  пропущено 3 з 480 щохвилинних сигналів з 08:00» — a silence between two beats counts the
  beats that should have come inside it (`pilot_meter.missed_in`).
- **Good** is a shape the plant prints (serial, badge, table) with every pause under 120 ms
  — a healthy wedge's rule. Since «СК-6» a wedge that types a 150 ms pause is taken on the
  station page with «Сканер повільний» under the result and still reads «ні» here; one over
  400 ms produces nothing on the page. **The slowest pause a tablet reports is what decides
  the 400 ms ceiling behind Android's USB stack:** if the pilot's slowest whole scan stays
  under it, nothing changes; if it does not, `WEDGE_SLOW_GAP_MS` moves to the number read
  here, never to a guess.

### The pilot's numbers: touches and phone opens («Т-6a»)

The pilot also asks, table by table, whether a screen earns its place: a tablet, a PC with
a touch monitor, or nothing but the worker's own phone. Two numbers answer it at two weeks.

- **Touches.** The station page counts `pointerdown` on the document
  (`touchCounter.ts`, capture phase) — a finger on a tablet and a mouse click on a PC
  alike; never `pointermove` (a hand resting on the glass) and never a key, so never the
  scanner's wedge. Both beats carry the count since the previous one as `touches: n` — the
  tablet's `POST /station/{code}/tablet` and the PC page's `POST /station/{code}/pc-beat` —
  and the counter starts again from zero as the beat leaves. A beat that fails loses its
  delta: a measurement, not money. The server clamps a beat to 2 000 and never refuses
  one for its count.
- **Phone opens.** `GET /production/workplace/{code}` — the phone's view of its table after
  the QR — counts one open: «how often the welder takes his phone out», the number a
  headless table has instead of touches. The screen refetches every 30 s and on focus, so
  one person counts once per table in five minutes (`station:phone_seen:<worker>:<code>`,
  `SET NX EX 300`, before the `INCRBY`); without that guard the number was how long the
  screen stayed open (the Opus review of 19.10.2026).
- **Where.** Redis, `INCRBY station:touches:<code>:<YYYY-MM-DD>` and
  `station:phone_opens:<code>:<YYYY-MM-DD>` (`services/station_touches.py`), the day the
  plant's (`today_kyiv`, invariant 2), `EXPIRE` 35 days set by the increment that made the
  key and never renewed. No table and no migration: if the number is still read a year on,
  it earns a table then. Redis down: the beat and the phone's screen still answer, the
  count is skipped.
- **Where it is read.** «Пристрої»: the tablet row and the PC row say «Дотиків за зміну: N ·
  з телефона: M» for the device's table today — the tablet's own table; the PC's is the
  one its page shows, else its first kiosk screen that names a table (a sticker-homed PC
  reports the code-less unit `""` and draws no line) — and «— (Redis недоступний)» when
  Redis cannot say. Below, «Дотики за 14 днів» (`GET /admin/devices/touches?days=14`,
  `MANAGE_DEVICES`, the `devices_read` rate; `days` 1–35) gives
  `[{code, label, days: [{day, touches, phone_opens}]}]`, newest day first — a row per day,
  a column per table. The columns are every active table that counted anything in the span
  (one `MGET` over the active tables), so a table whose page moved, whose PC is off, or that
  has no screen at all keeps its days; and every table a device stands at now, even at zero.

## Every device on the site («С»)

Batch «С» (designed 27.09.2026; «С-2» is the server half) answers the owner's two asks of 19.09.2026: a new printer finds itself and tells everybody, and every PC, printer, scanner and monitor is on one page, renamed on the site.

**What the agent reports.** Agent 1.1 (`Backend/station_agent/agent.py`, «С-1») sends with every poll, beside the one-printer report 1.0 always sent: the PC's own facts — its hostname (every poll, so a rename by `hostnamectl` reaches the panel within one poll and nobody re-enrols for it), `/proc/uptime`, and the kiosk units it runs — and the device list, a walk over `/sys/bus/usb/devices` and `/sys/class/drm` with no privilege and no third-party module. The server keeps one `station_devices` row per device (`services/device_inventory.py`); the list is compared by fingerprint and synced only when it changed, so a hundred PCs polling every 25 seconds cost one UPDATE each. A 1.0 agent syncs nothing, and «Пристрої» says «агент 1.0 звітує лише про принтер — оновіть до 1.1» instead of listing no devices as if there were none.

**How a device is recognised, and what a scanner without a serial is.** By its USB serial when it has one, so a Godex moved to another port stays the same row; by the port it sits in when it has none. A wedge scanner usually has none: moving it to another port makes a new row, and the old one reads «відсутній з …» until somebody presses «Забути» or the 03:10 job forgets it after `DEVICE_FORGET_DAYS` (30). The kernel cannot tell a wedge scanner from an office keyboard, so a keyboard-class device is shown as «клавіатура або сканер» until a person presses «Це сканер» once; from then on the same model (vendor and product id) is born a scanner on any PC.

**The four messages.** Each is a notification kind a person may mute (`docs/auth.md`, ««Сповіщення» — who hears what»), and each is also a repaint of the page:

| Kind | Who hears it | When |
|---|---|---|
| `printer_appeared` | `MANAGE_PRINTERS` | a Godex attached to no card is plugged in, new or back |
| `printer_lost` | `MANAGE_PRINTERS` | an attached printer has been absent for 30 s — once per disappearance |
| `scanner_lost` | `MANAGE_PRODUCTION` | a device marked «сканер» has been absent for 30 s; never a keyboard-class row, so nobody is woken for an office keyboard |
| `station_offline` | `MANAGE_PRODUCTION` | an enrolled PC silent for 5 minutes, 06:00–19:00 Kyiv, Monday to Saturday — once per silence, cleared by its next poll (`services/station_watch.py`, run by the minute pulse) |

The absence is written at once and the message goes only when it has lasted, so a USB re-enumeration that comes back within a poll says nothing. A PC switched off at the end of the day is not a fault, which is why the watch keeps the plant's hours; there is no «повернувся» message — the page shows the return.

**The PC's name is set on the site.** `print_agents.label_uk` is the name people give the PC on «Пристрої» («Збирання, лівий ПК»); empty shows the hostname. The hostname stays the `station-N` inventory number it was installed with and is never renamed from the site — the SSH rename of 19.09.2026 stops being anybody's errand.

**Who opens what.** «Пристрої» (`GET /admin/devices`) and its renames and «Забути» are `MANAGE_DEVICES` — the director and the programmer only. «Додати ПК» and «Прикріпити» stay on `MANAGE_PRINTERS` («Принтери → Принтери столів»), so whoever added a station printer before «С» still does. `docs/printing.md` «Since «С»» has the attach and the MOCK refusal.

**The page («С-3»).** «Пристрої» lists the server's printers first, then every PC as a group: its name (renamed in place), its state, what it reported about itself — the hostname beside a given name, the table its kiosk shows and whether that screen is open, the address, the uptime, the agent version — its printer cards with «Тестовий друк», and every device under it with the one action its kind has («Прикріпити», «Це сканер», «Забути»). «Принтери → Принтери столів» shows the same PCs cut to their printers, with the band «Новий принтер» and «Прикріпити» for a Godex no card holds. `docs/frontend.md` «Пристрої» in the control panel» has the components.

**A seated table that scans nothing («СК-26b», 30.10.2026).** On 30.10.2026 the soldering table's laptop recorded 40 scans till 12:02, then came back from a reboot with its page polling and beating for 50 minutes while no key of the scanner reached it; the table was seated, «Пристрої» showed a healthy page, and nobody in the office could tell. Every page line on «Пристрої» — under its PC and in «Сторінки без ПК у списку» — now carries `seated` (the table has an open `workplace_bindings` row), `seated_since`, `last_scan_at` (the later of the latest `stage_events.scanned_at` and the latest `scan_refusals.at` at that table since Kyiv midnight — a refusal is the table answering too, a reprint is not) and `quiet_minutes`, counted on the server's clock from the later of the last scan and the seat, because a person who sat down ten minutes ago has had ten minutes to scan. While the page beats and the table is seated, 45 minutes of that (`QUIET_AFTER_MINUTES`, `devices/words.ts`) print «сканів немає N хв» in the warning colour under the page's line. Nothing for a free table (a lunch break frees it), and nothing for a page that does not beat — «Сторінку не бачили понад 3 хв» is that case's line. The read is one statement for the whole page (`device_admin._scan_quiet`): the tables, their open binding and the two day-bounded aggregates, filtered in the order of `ix_stage_events_stage_scanned` and `ix_scan_refusals_workplace_at`. A Telegram line to the foreman was rejected for now: a break would ring it every day; the panel's line first, the bot only if the line proves right.

**The two acts («С-4»).** On a PC that is polling and runs agent 1.1, «Пристрої» offers «Перезапустити екран» (only where the PC runs a kiosk unit) and «Перезавантажити ПК». Each asks first and names what stops: a restart blanks the table's screen, and the wedge scanner types into that screen, so the table does not scan for about a minute while its printer keeps printing; a reboot stops both. The server refuses, with the reason, a PC that is printing («На ПК … триває друк: 2 етикетки у черзі» — a reboot mid-run loses the labels in flight), a PC that is not polling, an agent below 1.1, a restart on a PC with no screen, a second press before the first is answered, and a fourth press within a minute on one PC (`services/station_commands.py`). The command waits in the backend's memory beside the print queue and dies with it on purpose — a reboot that outlives the person who pressed it is not a command anybody gave. It goes out on the PC's next poll, at once when the PC is holding one open. The line under the PC reads «надіслано» → «ПК забрав команду» → the PC's answer; a command nobody took in 90 s reads «ПК не забрав команду», one taken and never answered «не відповів». A reboot's «прийняв» means accepted — the agent answers before it acts — and «Увімкнений» starting again from zero is the proof. The press and the answer are both journal rows under «Пристрої». On the PC the door is a polkit rule, `scripts/station-agent/50-prometheya-agent.rules`, installed by `bootstrap.sh` together with `polkitd`: `printagent` may restart a `station-kiosk` unit and reboot, and nothing else — no other unit, no stop, no hostname, no package. A server that sends a command can blank a screen or reboot a PC, the outage a pulled plug already is, and cannot run code on it. The read-back on a PC is in `scripts/station-agent/install.md`, «Restart and reboot from the site».

## Moving a PC («О-4b»)

Since «О-4» the kiosk unit is instance-less: a PC learns its table from the table's sticker, scanned on its own scanner, and keeps the code in the kiosk profile's `localStorage['station.code']` (`features/stations/stationHoming.ts`, `useStationHoming.ts`: the first sticker seats a PC that has never been told, a working PC asks for the same sticker twice within ten seconds, and a PC whose table somebody holds refuses with «Спершу звільніть стіл «…», потім переносьте ПК.»). That left «Пристрої» blind — the agent's report of its kiosk units is empty for every PC homed by a sticker — and the bench the only place a PC could be moved from. The owner asked for two doors (10.10.2026: «и то и то»).

**Door 2, the move from «Пристрої» — built (18.10.2026).**

- **The page beats.** A station page on a PC (any page that is not a tablet's — `useStationBeat`, generalised from the tablet's `useTabletBeat`, whose branch is unchanged) mints `prometheya.pc.device_id` in its storage and, on load and every 60 s, sends `POST /production/station/{code}/pc-beat {device_id}` behind the STATION gate, rate class `pc_beat` (60 in ten minutes, per page — the hairpin makes an address key one key for the floor). No new agent command: the agent cannot reach the page's storage, and rewriting the unit's URL would be ten dark seconds and a polkit change on every PC.
- **Redis holds it, three keys** (`services/station_pages.py`): `pc:<device_id>` → `{code, address, seen_at[, moving_to]}` for 180 s; `pc:addr:<ip>` → the newest page seen from that address, 180 s; `pc:<device_id>:command` → `{move_to}`, 180 s, taken with GETDEL by the next beat and never delivered twice. The page id admits no colon, so the three never collide.
- **The page finds its PC by address**: `print_agents.address` (the agent's last poll) against the beat's address — one machine, one DHCP reservation. Two PC rows on one address match nothing (a guess there would move the wrong bench's screen). A page no row matches is listed under «Сторінки без ПК у списку» with its address and table, movable all the same. **The match needs split DNS**: through the hairpin every page arrives as `95.46.73.84` (`docs/network-pilot.md`).
- **The panel.** On an enrolled PC's row: «Сторінка: стіл «{label}», бачили {n} с тому», or «Сторінку не бачили понад 3 хв — ПК вимкнений або на іншій адресі»; then «Перенести на стіл…» (the active tables but the current one) and «Перенести» → `POST /admin/devices/agents/{id}/move {to_code}`, or `POST /admin/devices/pages/{device_id}/move` for an unmatched page — `MANAGE_DEVICES`, the PC commands' own `station_command` bucket (three a minute per PC, shared with the restart and the reboot). The row reads «Перенесення надіслано — сторінка перейде за хвилину» until the page's next beat reports the new table, and the page polls every ten seconds meanwhile.
- **What the server refuses**, with the bench's own sentence «Спершу звільніть стіл «…», потім переносьте ПК.» (`code: table_occupied`): a target somebody holds, and — the bench's rule, applied to both doors — the table the PC leaves while somebody holds it. Also a switched-off table, the table the page already shows, a page not seen for three minutes, and Redis down («Стіл сторінки невідомий — Redis недоступний», the panel's disabled reason too). A move is one journal line under «Пристрої»: «Переніс ПК «{label}» зі столу «{from}» на стіл «{to}»» (an unmatched page is named by its address).
- **The page moves itself exactly as a sticker moves it**: `writeHomedCode(move_to)` and a navigation to `/station/<move_to>`, so the next boot opens the new table; the beat on that load reports it.

**Door 1, the leader's badge at the bench, is deferred with the badges** (decision 8 of 11.10.2026); when it is built it shares door 2's refusal and journal type.

### The first seat from «Пристрої» («О-4c», 24.10.2026)

Until «О-4c» a PC out of the box could be seated only by its sticker. The beat lived in `StationHeader`, which renders only once a table is open, and door 2's route sits behind the STATION gate, which wants a kiosk cookie — and a PC cannot hold one before a table, because the cookie is typed in at a table's lock card. So the PC's row on «Пристрої» read «Сторінку не бачили понад 3 хв» with «Перенести на стіл…» greyed, and on 24.10.2026 the owner stood at station-3 scanning a sticker that never reached the page, with no other way in.

- **The bare `/station` beats too.** The unhomed screen mounts `useStationBeat` with no code, and the page sends `POST /production/station/pc-beat {device_id}` — no code in the path — once on load and every 60 s, as a seated page does. `station_pages.beat_unseated` writes the same `pc:<id>` line with `code: None`, the same `pc:addr:<ip>` index and the same 180 s; the answer is the table beat's, the move waiting for that id or nothing. Touches are dropped: the counter is per table.
- **Why the LAN alone** (`station_lan_gate`): the cookie cannot exist yet, and what the route does needs no more. It keeps a three-minute line under an id the page minted itself, answers only a move addressed to that id, sets no cookie, reads no table, and says nothing about any other page. The rate class is the table beat's own `pc_beat`, per page, plus `pc_beat_unseated_addr` (60 in ten minutes per address), and a line already written from another address is left alone — the review of 24.10.2026, `docs/auth.md`. **The kiosk password stays the only door into work**: a move takes the page to `/station/<code>`, whose own GET is behind the STATION gate, so an unlocked PC meets the lock card there exactly as after a sticker. The safety argument is in `docs/auth.md`, «The factory-LAN policy».
- **The panel.** A matched page with no table reads «ПК ще не знає свого стола, бачили {n} с тому» (`station_pages.PAGE_UNSEATED`, carried as `state_uk`), and «Перенести на стіл…» offers every active table — there is no current one to leave out. An unmatched one appears under «Сторінки без ПК у списку», sorted first. The move is door 2's own: the same refusals (a held target, a switched-off table), the same `MANAGE_DEVICES` and `station_command` bucket, and one journal line, «Поставив ПК «{label}» за стіл «{to}» (ПК ще не знав стола)», because there is no table it leaves.
- **The page moves itself as a sticker moves it**: `writeHomedCode(move_to)`, then `/station/<move_to>`. The unhomed screen says so in one line: «Або попросіть керівника: «Пристрої» → цей ПК → «Перенести на стіл…»».

**A sticker on a PC with no kiosk cookie is refused today** — found while building «О-4c», not changed by it: the homing hook asks `GET /station/<code>` before it homes, a PC with no cookie gets the 401 «Станцію заблоковано. Введіть пароль планшета.», and the bare `/station` has no unlock card to type it into. Until that is decided, the panel's door is the one that seats a brand-new PC; a move navigates first and meets the lock card on the table's own page.

### The unhomed screen is never silent about a scan («О-4d», 24.10.2026)

The station-3 morning had a scanner that beeped and a screen that said nothing: a burst without Enter was dropped by `useWedgeScanner`, and anything that is not a sticker was dropped by the homing hook. The bare `/station` now answers every scan with a sentence that stays until the next scan (no toast; the homing hook's own sentences stay there too, while on a work screen they still clear after ten seconds):

- **«Сканер надрукував «…», але не надіслав Enter. Увімкніть у сканері суфікс CR (Enter) — стандарт сканерів, розділ «Суфікс».»** — at least six keys came at a scanner's pace and nothing followed for 400 ms. The scanner is not configured to the standard (`docs/scanners.md`, the «Suffix» row): re-program it from its manual. The quote is the first 24 characters of what it typed. `useWedgeScanner`'s optional `onIncomplete` reports it here. **Since «СК-12» (28.10.2026) every work screen says the same sentence** — the hook raises it as a `no-enter` notice for any caller with `notices`, and `LastScanFeedback` draws it above the last scan with the refusing tone, until the next scan. The owner on 28.10.2026: a scanner that beeped at a work table and a screen that did not change at all. So on any station, a beep with no sentence and no change means the keys never reached the page (`docs/scanners.md`, step 3).
- **«Прочитано «…» — це не наклейка стола. Потрібен QR наклейки з адресою …/w/<код стола>»** — a whole scan, ended by Enter, that is not a sticker: a pack's label, a badge, a vendor's barcode. The scanner works; the person is holding the wrong code. The work screens keep their silence here, because a serial is their business.
- **The server's own sentence** — a sticker whose `GET /station/<code>` failed: off the factory LAN, the kiosk lock (above), or «Стіл «…» не знайдено — перевірте наклейку.» for a code no table has. A switched-off table does not fail the GET: the PC homes and the table's own screen says «Стіл «…» вимкнено. Попросіть керівника зміни увімкнути його.»

### A table the server no longer has («СК-13», 28.10.2026)

`/station/<code>` answered 404 — a table renamed («Т-И», 24.10.2026) or retired under a PC that still opens the old code — used to be a dead end: the page drew the server's sentence and nothing else, mounted no beat, so «Пристрої» could not move it, and the sticker wanted two scans within ten seconds, because the homing hook took the dead code for a working bench. Now `StationApp` treats a 404 as unseated: it draws the bare `/station`'s unhomed screen with the server's sentence («Стіл «…» не знайдено. Перевірте QR на столі.») above it, beats as a PC with no table (`pc-beat` with no code, so «Пристрої» lists it as «ПК ще не знає свого стола» and its move works), and hands the homing hook an empty code, so the **first** sticker homes the page. The remembered `station.code` is forgotten only when it is the missing code (`forgetHomedCode`), so a reboot opens the bare `/station` instead of the same 404; a PC remembered at another table keeps it. The poll goes on asking: a table created again under the old code brings the page back by itself.

### The screen flashes («СК-14», 28.10.2026)

The owner on 28.10.2026: on a scan the whole screen must light green or red for a moment, so people know from the corner of their eye whether it went through. Every scan at a station — the four work screens (assembly, welding, soldering, testing) and the bare `/station`'s sticker scans — flashes the **whole viewport**. **Green** (`bg-success`): solid for 150 ms, then a 600 ms fade to nothing — a recorded scan, credited or not, and a sticker that homes the page. A defect the testing bench records is **red** with its sentence, as a defect written at a work table is («ВТК-1», 29.10.2026: it flashed green until then). **Red** (`bg-danger-solid`): solid for 250 ms, then held at 35 % for 1 500 ms with the sentence large and white on a red panel in the middle, then gone — a refused scan, a defect written («Брак», «КЯ-1»), a burst without Enter («СК-12»), a short burst («СК-6»), a sticker refused, and a scan on the bare `/station` that is not a sticker. Under `prefers-reduced-motion: reduce` there is no fade and no dimming: the solid colour holds for the same total time (750 ms, 1 750 ms) and is gone. Each new scan restarts it from solid.

`ScanFlash.tsx` is mounted once by `StationApp`: `fixed inset-0`, `pointer-events-none` (a scan never stops the next tap), `z-[999997]` — one rung under the update banner and `Modal`, so an open «Брак» form is never covered — and `aria-hidden`, because the card under it already announces the same sentence. The flash is raised (`scanFlashCue.useScanFlash`) where the scan's answer is already received: `LastScanFeedback` hands on the very `StationFeedback` object and scanner notice it shows and plays the tone for, the homing hook raises green on a home and red on a refusal, and the unhomed screen raises red with its own sentences. The prompt for a second sticker scan and «Це наклейка цього стола.» flash nothing — the first is half a move, the second moved nothing. A slow burst flashes nothing of its own: it arrives with the scan's answer. The sound and the card are unchanged. `/tablet` and the phone are out of scope.

### One screen («СК-17», 29.10.2026)

The owner on 29.10.2026: the table's screen and the wall tablet are **one screen** — no scrolling, no zoom, sized to whatever the glass is (a 1024×768 mini-PC panel, a 1280×800 tablet, a 1920×1080 monitor, a portrait 800×1280), minimal and readable from the next table.

**The frame.** `STATION_ROOT` (`stationStyles.ts`) is a grid of exactly the dynamic viewport — `h-dvh overflow-hidden`, rows `auto / minmax(0,1fr) / auto`: the header, the work area, the actions row. Every child sits in an explicit `row-start-N` (an unplaced child would open an implicit fourth row), and every track child carries `min-h-0`, so a long list shrinks into its own box instead of pushing the actions off the screen. Whatever has to scroll scrolls **inside itself** (`STATION_SCROLL`): the orders list, the run card's ticks, the printed batch, the strips under the scan tile, the instructions sheet, the cabinet, a modal's body.

**No zoom, three layers**, all on `/station*` and `/tablet` only and all removed when the page is left (`TabletApp/kioskViewport.ts`, `applyKioskViewport`):

1. the viewport meta becomes `maximum-scale=1, user-scalable=no` (the office, `/` and `/w` keep zoom — WCAG 1.4.4 holds there, and a kiosk at arm's length has the station scale instead);
2. `touch-action: none` on the root (`html.kiosk`, and `touch-none` on the station and tablet roots), with `pan-y` on the inner scroll boxes and on `[role='dialog']`, so a finger scrolls a list and never pinches the page;
3. `overscroll-behavior: none`, so a swipe at the end of a list does not drag or bounce the page. Chromium's own `--disable-pinch` («СК-16») is the fourth, on the kiosk unit only.

**The scale.** Sizes are the `--text-st-*` and `--spacing-st-action` tokens in `index.css` (`docs/frontend.md`): `clamp(floor, N vmin, ceiling)`, so the same screen fills a 1024×768 panel and a 1920×1080 monitor without a breakpoint. The serial is the largest figure on the screen; the action buttons are at least 64 px.

**The header is one line**: the table (the bench's kind before it from 1280 px), the person and the post, «Мій кабінет», «Звільнити стіл» as a small outline button, «QR входу», the printer as a dot (its sentence goes to the strip when it will not print), the connection. Under it a fixed-height **strip row** holds, in priority order, the badge's release question, the badge refusal, the homing word, the printer sentence, the norm clock or today's plan — the row is there when empty, so nothing below it jumps when a strip appears. What gives way on a short line: the kind, then the post — never the name. A portrait screen wraps the buttons to a second line instead.

**The scan tile** (`ScanTile.tsx`): the article on the article's own colour («Ж-8», `battery.color` `{bg, fg}`, an inline style because it is data; the neutral raised surface when the article has none), «рев. NN» small beside it, the serial under it in tabular figures, grouped exactly as the unit label prints it (`scanTileParts.LABEL_SERIAL_GROUPS` — today one unbroken run of ten, `label_render.py`). The day's two counters stand small under the strips. The article's picture is beside the tile, contained, at most two fifths of the width. A refused scan is a red strip above the tile, and the tile under it is the **previous** pack, dimmed — the last good pack stays readable and nobody can take it for the answer. The whole-screen flash («СК-14») is unchanged.

**The instructions** are a tab on the right edge, «Інструкції», vertically centred; it opens a sheet over the right side that scrolls inside itself and closes on «Закрити» or a tap outside it. It no longer remembers being open: a sheet that reopened after a restart would cover the next person's scan tile.

**The login code has two states.** With nobody at the table and nothing scanned yet, the work area **is** the login code (`LoginQrTile`): «Стіл «…» вільний», the code, and one sentence on what to scan. The first scan, or a person sitting down, collapses it into the header's 44 px «QR входу», which opens the code in a `Modal` beside «Увійти паролем». The bind code of a bench without a stage stays that screen's own; the login code is behind «QR входу» there too.

**The actions row**: «Брак» solid red (at the testing bench beside the sentence «Скан записує «Готово». Для браку спершу натисніть «Брак», потім відскануйте виріб.» — its «Готово» button left with «СК-15», because the scan is the verdict); printing, «Передрукувати» and «За замовленням» / «За виробом» outline; all at one clamp height and without icons. A free assembly table opens on the login code and its pick lists are behind the two toggles; a pressed toggle pressed again returns to the scan.

**The fit check.** `npm run e2e:fit` (from `Frontend/`; `e2e/fit.config.ts`) opens both pages in Chromium at 1024×768, 1280×800, 1366×768, 1920×1080 and 800×1280, in both themes, in every state a person meets — a free table, a person at it, after an accepted scan, after a refused one, the unhomed and the locked screens, the assembly run card, and each tablet screen (password, code, waiting, role, run length, printing, result). It asserts that neither the document nor the kiosk root scrolls and that nothing visible lies outside the viewport, and saves a screenshot per case. For the owner's eye it also photographs, at 1024×768 and 1280×800 in both themes, the flash at its peak and the screen it leaves after a good and after a refused scan (`…-scan-ok-peak.png`, `…-scan-ok-settled.png`, `…-scan-refused-peak.png`, `…-scan-refused-settled.png`; the solid step lasts 150 ms green and 250 ms red, shorter than a screenshot on a busy machine, so the case holds back the page's timers of exactly the flash's delays while it takes the shot, releases them with the same delays after, and checks the layer was still up — ScanFlash itself is untouched), and records one ≈ 12 s video per screen and theme (`…-scan-video.webm`): a free table, a sign-in, a good scan, a refused one, a good scan of an article of another colour group. It needs no backend: the Vite dev server is its own, every `/api/` request and the `/ws` socket are answered in the browser from `stationFixtures.ts`, and a request it did not answer fails the case. A host check before a station change ships, not a CI gate (`docs/testing.md`).

### The screen says when it is not listening («СК-26», 30.10.2026)

A wedge scanner types into whatever window holds the keyboard focus, and the station hears it on the document (`useWedgeScanner.ts`) — so a page without the focus hears nothing and, until «СК-26», said nothing: the soldering laptop of 30.10.2026 (a normal browser on `/station/s1_0`, not the kiosk unit) polled and beat for 50 minutes after a reboot while no scan reached it. `useScreenListens.ts` watches `document.hasFocus()`: when the document has been without the focus for 2 s, a line «Екран не слухає сканер — торкніться екрана» is drawn across the top of the screen, and any press on the page (`pointerdown`, `touchstart`, `click`, in the capture phase) asks `window.focus()` and focuses the station root (`tabIndex=-1`); the line goes the moment the focus is back. `focus`, `blur` and `visibilitychange` move it as they happen, a 2 s check catches a page that never had the focus at all, and `window.focus()` is asked once on load (the root takes the focus then when nothing else holds it). The line is `fixed` over the header row — it takes no height from the one screen above and never covers the scan's answer — opaque raised ground with the warning colour on the edge and the words, as `ViewAsBanner`, and under the scan flash's rung. Inside the kiosk unit's Chromium and the tablet's Fully Kiosk the document always holds the focus, so the line never shows there, and no device detection is needed. The office's half of the same case is «сканів немає N хв» on «Пристрої» («СК-26b», «Every device on the site»).

### The station asks for the article after every load («СК-19», 30.10.2026)

On 28.10.2026 thirteen packs were labelled as another article: the assembly station pre-picked the plant-wide «Поточний виріб», the run card showed its name, and nobody read it. Since «СК-19» `AssemblyStation` opens with **no article chosen** after every load. On «За виробом» the run card is not drawn, the print button stands in its place in the actions row disabled, with «Оберіть виріб — нічого не вибрано» under it, and two offers head the list: «Останній на цьому столі: 6S3P (вчора 14:50)» and «Поточний на заводі: …». One tap on either — or on any card in the list — is the pick, and the run card with its ticks opens as before. The pick lives for the page's life (a refetch of the view keeps it); a reload asks again.

The first offer is the newer of two facts (`tableArticle.ts`): the station view's `table_last_battery` — the article of the last «Зібрано» scan at THIS table in the last 30 days, the newest fact the server can pin to a table, because a unit carries no table and a label run no article — and the run this browser printed at the table, kept in `localStorage` (`station.lastArticle.<code>`). That memory names the offer and is never turned into the pick. An offer whose card is out of production is not shown. The plant-wide «Поточний виріб» keeps every other reader (the order pick, the TV); it only stopped choosing for the assembler. `e2e/assembly-print.spec.ts` checks that the print stays disabled across a reload until a tap.

## Signing a phone in at the table («СК-9a», 24.10.2026)

A phone with no cookie yet — a new person, or one whose cookie ran out — cannot open `/w/<code>`: that route wants a signed-in worker, and the only way to sign in is a live QR session. Until «СК-9a» only the wall kiosk `/tablet` drew one. Now every station screen does: the **«Вхід з телефону» card**, bottom-right below the work area (in the flow, not over it — a corner overlay would sit on the testing bench's verdict buttons), a 160 px code of `/?session=<sid>`, the caption «Вхід з телефону (перший раз)» and the line «Код оновлюється сам». It is on the free screen and on the occupied one (two seats: the second person must be able to sign in too); it is gone when the server answers `kiosk_locked`, because the page's lock card takes the screen.

**The two-scan flow.** A new person scans the login card, types a phone number or email once, and is signed in; the card says «Вхід виконано — тепер відскануйте код стола» for six seconds (with the name, unless the person is hidden) and draws the next code. Then they scan the table's own code — the laminated sticker, or the 320 px `/w/<code>` symbol a free bench with no stage draws — exactly as in the tablet era. The two codes were not merged into one `/w/<code>?session=<sid>`: the bind code is printed on paper at some tables, where a code that changes every 90 s cannot live. A phone that already holds a cookie does not need the card at all.

**The socket.** The code rides the station's existing `/ws` (`useStationLoginQr` on `useStationChannel`), refreshed on every open, every 90 s and right after each login; the mechanics and the limits are in `docs/auth.md`, «The station page is a kiosk too». Each login is logged as `on station:<code>` or `on tablet`; one real station login in the plant's log is what lets «СК-9b» retire `/tablet`.

## Phones at the tables (`/w/<code>`)

Each table has a laminated QR of `<PUBLIC_BASE_URL>/w/<code>` (`production_service.qr_base_url`, `https://svarog.net.ua` when the variable is unset). The variable is its own since «М-4»: `FRONTEND_URL` is answered three different ways in this repository — the LAN address in `.env.example`, the public name in the code default, a GitHub secret in the deploy — and a sticker bakes in whichever it was the day it was printed. A phone camera opens exactly what the symbol says, so the symbol says the public name and split DNS (`dnsmasq` on the server, «Pre-pilot step» below) keeps it inside the plant. A worker scans it with the phone camera and lands on `/w/<code>` (`features/workplace/WorkplaceBindScreen.tsx`), an ordinary signed-in route: the worker's own QR session, not the kiosk's. The phone names whoever holds the table now before offering anything. A free table offers «Зайняти стіл»; an occupied one opens «Стіл «…» зайнятий» with «Пересісти сюди» and «Скасувати»; a worker already bound elsewhere is told that the other table will be freed. «Звільнити стіл» asks nothing first, because it is undone by scanning the QR again.

**After the tap, the phone opens the person's own cabinet** («М», 17.09.2026). «Зайняти стіл» says «Відкриваємо ваш кабінет…», waits a second and a fifth so the table's name can be read, and goes to `/cabinet` on the «Стіл» tab; «Залишитися тут» inside that second cancels it. The redirect is armed by the tap and by nothing else: a person who was already bound — opening the page again, a focus refetch, the 30-second poll, or a second scan of their own sticker — stays on the card, with «Відкрити кабінет» to go there deliberately. A displaced person never redirects. The «Стіл» tab is the fifth tab of the cabinet and exists only while the person holds a table: it names the table, the printer beside it and its state, and at an assembly table it is where the labels are printed — the article, the quantity and «Друкувати», on the phone, on the printer at that table. The other kinds show that table's own counts and the last scans. «Звільнити стіл» is there too, and the tab disappears with the next answer.

The phone's three routes — `GET /api/v1/production/workplace/{code}`, `POST /bind` and `POST /release` — pass the BIND gate (`bind_gate` in `api/routers/production.py`), which checks the factory LAN first and then a signed-in worker. Off the LAN the phone says «Заводська мережа не бачить цей телефон. Підключіться до заводського Wi-Fi і відскануйте код ще раз.»

**Pre-pilot step, an owner action: split DNS** (live since 24.10.2026, `docs/network-pilot.md`) — on the server itself, decided 03.10.2026 (`dnsmasq`, the recipe in `docs/network-pilot.md`, «Split DNS on the server»), because the router cannot hold a local record. The QR opens the public name, and a phone inside the plant reaches `svarog.net.ua` through the router's hairpin NAT — which, on this router, replaces the phone's address with the router's WAN address. To the BIND gate every phone in the plant is then off the LAN, and **no table can be bound**. `/bind` and `/release` also share one rate-limit bucket per address (`production_bind`, 30 per 10 minutes), so under the hairpin the whole plant would share thirty binds. The repair is in the network, not in the code: resolve `svarog.net.ua` to `192.168.0.109` inside the plant (split-horizon DNS), so internal traffic never leaves. `docs/auth.md` records the fallback — the router's WAN address in `FACTORY_LAN_CIDRS` as a single host — and what it gives away. **The fallback is what the plant runs**: `FACTORY_LAN_CIDRS` on the server ends in `95.46.73.84/32`, read on 18.09.2026, which is why phones bind and the station reaches its page today. Split DNS is still owed, and it is what lets that single host come back out of the list; until it does, anything that can reach the WAN address passes the factory-LAN gate.

## Taking a table from the cabinet («П-10»)

The cabinet's «Стіл» tab is in the strip for everybody since 26.09.2026 (owner, 19.09.2026). Under «М-5» it appeared only while the person held a table, because the sticker was the only way to one; that rule is reversed. While nobody holds a table for this person, the tab says «Ви зараз не за столом» and offers three doors. All three end in the same `POST /production/bind` as the sticker page, through the same `useTakeTable`, so a colleague at the table is named before «Пересісти сюди» exists anywhere on screen — the sticker page's rule, word for word.

- **The camera** («Сканувати наклейку стола»). The QR is read inside the page the person is already signed into. That is the repair of 19.09, when the phone's camera app handed a sticker's link to Samsung Internet, a browser with no cookie. The camera opens on the tap and never on load, and goes off the moment a code is read, the tab changes or the screen goes. `BarcodeDetector` where the browser has it (Chrome and Samsung Internet on Android), `jsqr` otherwise, downloaded only then. The page never follows a scanned link: it takes the code out of `/w/<code>` on any host, or a bare code, and answers the two other QR codes a worker meets every day with their own sentences — a unit label «Це етикетка виробу, а не стола. Наведіть камеру на наклейку стола.», the tablet's login QR «Це код входу з планшета, а не стіл.» — and anything else with «Це не наклейка стола.» A camera needs a secure context, and the phones have one through the https name (the hairpin plus the `95.46.73.84/32` fallback today, split DNS later); a page opened over plain http says «Камера тут недоступна — введіть код стола.» and puts the code field first. A refused permission says how to allow it.
- **The code field** («Код стола»): the code printed under the symbol, lower-cased as it is typed. A pasted sticker link works too.
- **The hall plan**, when the hall drawing has items: «О-5»'s drawing in read mode, framed on the person's own zone — the zone whose letter matches the post's group (`solderer` → `s`, `welder` → `w`, a trainee through the posts he is heading for when they agree on one). One finger moves the plan, two zoom it; a tap on a table opens a sheet from the bottom with its state and «Зайняти стіл».

Under the doors is every table the person could pick (`GET /api/v1/auth/profile/tables`: behind the BIND gate, counted per person rather than per address). It is grouped by zone, the person's zone first and open, the others folded, tables off the plan under «Поза схемою». Inside a zone the free tables come first, then the occupied ones with the name and the time, then the ones a foreman closed to this post — muted, with the О-4 gate's own sentence on a tap (`production_service.table_refusal`, the same rule the bind applies, so the list never offers what the bind refuses). A switched-off table is left out of the list and drawn grey on the plan. A search over code and name sits above, because the welding zone is forty rows. The list refreshes every 30 s and on returning to the tab.

After a take, the tab turns into the table's own «Стіл» (print at assembly, the day's counts elsewhere). «Звільнити стіл» there goes back to «Огляд»; a table taken by somebody else at the wall leaves the person on «Стіл», now showing the doors.

**A seated person opens the cabinet on «Стіл»** («У-0», owner, 02.10.2026: «стіл має ставати такою великою кнопкою»). Until then only the hand-off from the sticker (`?from=table`) did, and a person who opened the cabinet an hour later at the same bench landed on «Огляд». Now the first answer of `GET /auth/profile/table` that names a binding draws «Стіл», however the cabinet was reached; a person at no table opens on «Огляд» as before. The person's own tap on a tab wins from then on — the 30-second poll never moves the strip back (`MobileAuth/components/Dashboard.tsx`).

**Deferred by the owner (26.09.2026):** a claim on a table a day ahead — designed (`workplace_reservations`, a visible «заявлено на {dd.mm}: {ПІБ}», never a lock) and built the day a foreman asks for it.

## Taking a table without a phone: the table PIN

The phone at the table's QR stays the ordinary way. A person whose phone is in a locker takes the table on the station itself, with their payroll number and a table PIN of 4–6 digits («З-5b»). The person sets the digits in «Мій профіль» → «Налаштування», or HR sets them on the dossier. How they are stored and checked, and the route's whole contract, are in `docs/auth.md`, «The table PIN — taking a station without a phone»; this section is what the station does with them.

- **The button.** The station header carries «Увійти паролем» (`features/stations/StationHeader.tsx`) whoever holds the table, because an occupied table is a question the login itself asks. It opens `StationLoginModal` (`features/workplace/StationLoginModal.tsx`): «Табельний номер», «Пароль для столу» (digits only, at most six), «Увійти і зайняти стіл» and «Скасувати».
- **Signing in is taking the table.** The route calls `production_service.bind_worker` and answers with the phone's own result. A free table is taken, the modal closes and the header shows the name. A table somebody else holds opens «Стіл «{label}» зайнятий» with that person's initials, name, post and «за столом з …», the line «Якщо пересядете сюди, сканування на цьому столі зараховуватимуться вам.», and «Пересісти сюди» / «Скасувати». If a third person sat down between that screen and the press, the server answers with whoever is there now and the modal puts «За столом тепер інша людина. Перевірте ім'я, перш ніж пересідати.» above the new name. A person already bound at another table is moved, exactly as from the phone: that table is freed.
- **The refusals.** A wrong payroll number, a person with no PIN, a wrong PIN and an archived person all get one sentence, on purpose, and the station adds no hint to it: «Номер або пароль невірні. Пароль для столу задається у «Мій профіль» або у відділі кадрів.» The PIN field is emptied after every refusal. The route sits behind the STATION gate and takes the table through the same check a scan does, so the gate's and the table's sentences in «When a station refuses» apply word for word: a table switched off refuses the login as it refuses a scan.
- **Two limiters**, both answered «Забагато спроб. Спробуйте пізніше.»: `station_login`, 10 attempts per 10 minutes per address (each station PC is its own address), and `station_login_number`, 10 per hour per payroll number, whichever station types it. Unknown numbers count as well. The second is the one a worker meets: ten wrong tries on one number keep that number off every station keyboard for up to an hour. The phone at the table's QR is not behind either counter, so it still seats that person.
- **It forgets after 60 seconds.** Anything typed, or the occupied step, left untouched for 60 s (`STATION_LOGIN_IDLE_MS`) is cleared and the modal closes. A number and a PIN left behind «Пересісти сюди» on a shared PC would let the next passer-by seat an absent person and unseat whoever works there.
- **A post that signs in with a password and Telegram is seated, not signed in**, `senior` included. The table is theirs and their scans are credited, but the station gets no session of theirs: a PIN is a weaker credential than the pair their own account asks for.
- **Everyone else leaves a device on the station, and it ends with the seat.** A `bound` answer also puts that person's own 12-hour session into the station's browser, listed among their devices as «Стіл {code}». It is revoked with «Автоматично (стіл звільнено)» the moment the seat ends: «Звільнити стіл» on the phone, somebody else taking the table (by phone or by PIN), the person taking another table, or the 23:50 close (`production_service._end_station_sessions`; why is in `docs/auth.md`).

## Taking a table with a badge («Т-1»)

A badge is a sticker with a QR the station's own scanner reads (`docs/auth.md`,
«The badge»). It does what the table PIN does, with nothing typed, which is what
a tablet without a keyboard needs.

- **The scan.** A burst of exactly twenty-five digits is a badge
  (`classifyScan`, `features/stations/scans.ts`); the work screen drops it
  (`isStationGesture`), and the header's hook (`useBadgeSeat`) sends it to
  `POST /auth/station-badge`. Nothing is recorded as a pack.
- **A free table** is taken, the header shows the name and «Мій кабінет»
  opens for that person by itself. The same badge at the table it already
  holds answers `held` («КЯ-7», below). Another person's badge at an occupied table opens
  the same «Стіл «{label}» зайнятий» step as the PIN (`StationOccupiedModal`,
  shared), «Пересісти сюди» sends the badge again with the occupant's id, and
  the step forgets the badge after 60 seconds untouched.
- **Freeing the table by badge («КЯ-7», 25.10.2026) — two steps, never one.**
  The holder's own badge at the table they hold answers `held`, «Ви вже за
  цим столом. Щоб звільнити стіл — скануйте бейдж ще раз протягом 15 с.», and
  the cabinet does not open by itself (the sentence has to be seen; «Мій
  кабінет» is one press away). A second scan 2–15 s later is sent with
  `release: true`; the server releases the binding with the reason `badge`,
  ends the table session, writes «Звільнив(ла) стіл «{label}» бейджем» into
  the person's journal and answers `released`, and the free-table line comes
  back. Under 2 s the scan is the same badge still under the scanner and is
  ignored; after 15 s the window closes silently. «Звільнити стіл» in the
  header (while the table is held) opens the same window, «Відскануйте свій
  бейдж, щоб звільнити стіл», and there the next badge scan frees it at once.
  Both prompts add «Без бейджа: «Звільнити стіл» на телефоні або в панелі».
  `release` from somebody who does not hold this table changes nothing: an
  occupied table is the occupied step, a free one is taken. The rate limits
  are the badge route's own, unchanged.
- **A badge that does not work** — lost, replaced, an archived person's, or
  not a badge of this plant — is one sentence under the header for ten
  seconds: «Бейдж не діє. Новий видає бригадир або відділ кадрів.»
- **The free-table line** reads «Стіл вільний — відскануйте свій бейдж або QR
  стола телефоном».
- **Who prints badges.** HR from the dossier («Бейдж для входу за столом»:
  «Видати бейдж», «Видати новий бейдж», «Бейдж загублено»), and a foreman or a
  senior for their own people from the phone: «Надрукувати бейдж: {ПІБ}» under
  «Друк за працівника» in the cabinet (since 03.10.2026, `19331ed`), behind a
  confirm that says the badge in hand stops working. The sticker comes off the
  machine the `badge` label kind points at — the people roll in the server room —
  and goes into a lanyard card («One bench, eight parts»). The day a foreman
  wants badges at the floor, the kind is re-pointed on «Принтери та формати»;
  no code.

## Today's plan at the table («И-6d»)

The shift lead plans the day on «Розподіл» (the personnel board, rank 5): a table card there names who may sit at the table that day — up to three people, or a list of posts, or «Будь-хто» — and the seat obeys it. The plan is the day's own document (`personnel_YYYY_MM_DD`), else «Типовий план» (`personnel`), else there is none and every table is open as before (`services/day_plan.py`). The day turns at 00:00 Kyiv.

- **The lock is one check in `bind_worker`**, right after «О-4»'s `allowed_posts` (the floor's standing rule first; the plan narrows it), so every door that seats meets it: the phone's `/production/bind`, the badge, the table PIN. A person outside the card's people is refused «Стіл «{label}» сьогодні закріплено за {ПІБ} — зверніться до керівника зміни» (`code: table_reserved`); a post outside its posts «Стіл «{label}» сьогодні лише для: {посади} — зверніться до керівника зміни» (a trainee is read through `trainee_next_posts`, as «О-4» reads him).
- **A zone can stand for its tables («Я-4», 17.10.2026).** A hall zone carries `payload.posts` (≤ 20 known post codes, «Посади за замовчуванням» in «Схема»). A table whose card names nobody and no post — or that has no card on the day's plan at all — takes its zone's posts: the zone is the topmost one on the scheme whose box holds the table's centre (`day_plan.zone_of`, the same pick as the client's `zoneAt`). A post outside them is refused «Зона «{label}» сьогодні лише для: {посади} — зверніться до керівника зміни» (`code: table_zone_posts`). «О-4»'s `allowed_posts` is checked first, as for a card; a card's own people or posts always win over its zone; a zone rule closes no table to displacement — a held table in such a zone keeps the self-displace with its warning. The station's plan block and the export's «зона» column take the zone's label, and its posts when the rule came from it. A save of the hall drops the seat cache and signals each table whose rule moved.
- **Only people on the floor count** (the «И-6» review, 18.10.2026). A card that still names somebody archived or hidden since reads as if he were not on it: he reserves nothing, is never named on the station, the phone or the plan's sheet, and a card left naming nobody falls to its zone like any other (`day_plan.present_people`, `rules_of(…, present)`). The board's save refuses such a card — and a card naming an id nobody holds — with one nameless sentence, «На картці стола «{label}» є людина, якої немає в списку працівників — приберіть її»: the hidden are not named even in a refusal (N4's stealth rule).
- **A reserved table somebody holds is never displaced by a scan of somebody else.** A scanner the card does not name, or anybody while one of the card's own people sits there, reads «За столом «{label}» зараз працює {ПІБ} (з {HH:MM}). Пересадити може керівник зміни — з панелі або з плану на день» (`code: table_reserved_occupied`), with or without `displace`; there is no «Пересісти сюди». The one exception is the plan's own purpose (the «И-6» review): a person the card names, arriving at his table while somebody it does not name sits there — a stranger who sat down before the plan was saved, or one the foreman seated — gets the ordinary `occupied` answer and «Пересісти сюди» with its warning. The two ways to move a person: the foreman's seat from the panel («Р-18», `seat_worker` → `seated_by`, which passes the plan entirely) and an edit of the day's plan. A table whose card says «Будь-хто» keeps today's self-displace with its warning, and the occupant's own re-scan stays idempotent everywhere. (Decision 4's leader's badge is deferred with the badges, 11.10.2026.)
- **The plan reaches the table in seconds.** `rule_for` caches each (day, table) rule in Redis for 30 s under a version: `day_plan:ver:<YYYY-MM-DD>` (INCRed after a save of that day's own document, kept three days) and `day_plan:ver:default` (after a save of «Типовий план» or of the hall's scheme, which reach every day), both carried in the rule's key, so a read that raced a save writes under a version nobody reads any more and the old entries expire by their TTL (the «И-6» review: the scan-and-delete it replaced could be overwritten stale for 30 s). A cached entry of a shape from before a deploy is dropped and the board read. Every save signals `station:<code>` with reason `plan` for each table whose rule changed — only when the saved document is the one the floor runs on today. No Redis → the document is read (one JSONB row).
- **The screen says it before anybody scans.** `GET /production/station/{code}` and the phone's `GET /production/workplace/{code}` carry `plan` (`people` with name and photo version — never the payroll number, since the «И-6» review —, `posts` as labels, `note`, the containing frame's label for display, `reserved`), null for an open table with no note. The station's free-table header adds «Сьогодні за цим столом: {ПІБ}» (initials — the kiosk cookie reads no photos) or «Сьогодні цей стіл — для: {посади}»; the phone's table screen draws the same with the face, and a phone at a reserved occupied table sends `/bind` for the refusal instead of opening the displace dialog. The cabinet's table list (`tables_for`) refuses by the plan without a name — «Стіл закріплено за іншою людиною» (the «И-6» review: the list reaches every signed-in phone); the single table's `/bind` refusal keeps the names, and a post rule keeps its labels.
- **Neither view carries the occupant's payroll number** («И-6h», 23.10.2026). The station's `binding` and the phone's `occupant` (and `/bind`'s answer, and the panel's table list — one `bound_worker_dict`) are `worker_id`, name, post label, photo version and `bound_at`: the number is half of the table-PIN login and is issued in sequence. A phone recognises its own seat by `worker_id` against `worker_pk`, the card's own id that `/auth/check`, `/auth/login` and `/foreman/check-session` answer beside the payroll number and the auth store keeps as `workerId`.

## Stealth on the hall screens («И-6j», «В-29», 24.10.2026)

A hidden person (`workers.is_hidden`), or an archived one the 23:50 close has not released yet, can still sit at a table. Four surfaces would name him to whoever looks, and each now goes through `core/stealth.py` — `HIDDEN_NAME` («приховано»), `sees_hidden(viewer)` (= `has_supervisor_authority`, «Керівник зміни» and up) and `mask_person(viewer, worker)`; the warehouse and «Доступи» import the same two names, so there is one gate and one word.

- **Who reads the name.** The person himself and a supervisor read the real name, post and photo. Everybody else reads «приховано» with no post and no photo. `worker_id` is kept on every surface: the phone's «is this me» compares it with `worker_pk` («И-6h»), and an id names nobody without a read the stranger is not allowed. No payroll number anywhere, as before.
- **The four surfaces.** (a) `/bind`: the plain `occupied` answer's `occupant` is masked; the reserved table's refusal (`table_reserved_occupied`) for a concealed holder is «Стіл «{label}» зайнятий. Пересадити може керівник зміни — з панелі або з плану на день» — no name and no time, in the `SEAT_NOBODY` style. (b) `station_view.binding`: the station has no viewer, so a concealed occupant is «приховано» on the wall, his own table included. (c) `tables_for` (the cabinet's list): held entries masked unless the entry is the reader's own or the reader `sees_hidden`. (d) `phone_workplace.occupant`: the same rule.
- **What stays as it was.** The panel's table list (`list_workplaces`, `VIEW_PRODUCTION`) and the panel's seat answer name every occupant; the personnel canvas (`day_plan.on_the_floor`, rank ≥ 5) is unchanged. The frontend draws what the server sends — masking there would still let the name leave the server.
- **The table read is counted per person.** `GET /production/workplace/{code}` carries `RateLimit("workplace_view", 240, 600)` keyed by the signed-in person (`cookie_worker_subject`; the hall shares one NAT, so an address limit would be the whole plant's). The phone polls one table a few times a minute and a foreman walking the hall opens perhaps thirty in ten minutes; 240 is four times that. The 241st read answers 429 «Забагато запитів до столів — зачекайте хвилину». It stops one account scraping the hall's seating; a signed-in person on the LAN may still look at any one table, as the hall itself shows who sits where.

## The cabinet on the table's screen («Т-2a»)

The pilot's assembly tablet runs `/station/<code>` itself, so the seated person's own controls have to be on that screen and not only on their phone (option C of the comparison of 02.10.2026, plan «Batch Т»). **The seat opens the reads, the key opens the writes.**

- **«Мій кабінет»** stands in the station header while somebody holds the table (`features/stations/StationHeader.tsx`). It opens a side panel, not a dialog (`features/stations/StationCabinet.tsx`): the scan surface stays live and visible beside it, and a burst while the panel is open still records the pack and flashes its result line.
- **What the panel shows depends on this browser, not on the seat.** It asks `GET /auth/profile/table` with whatever worker session the station's browser holds. When that session holds THIS table — the 12-hour «Стіл {code}» session the table PIN or the badge opens — the panel mounts the phone's «Стіл» tab (`MobileAuth/components/TableTab.tsx`): release, the person's own print run, today's scans. Otherwise (a 401, or a session for another table) it shows the read half: the name, the post, the table's count today, and «Введіть PIN…» with «Ввести PIN», which opens the PIN modal above. A person seated by phone therefore types the PIN once to manage the table from the screen, or keeps using the phone — the screen never acts as somebody who did not touch it. The badge («Т-1», above) opens the same session in the same slot and opens the panel by itself.
- `/api/v1/auth/` is already outside the client's dead-session rule (`api/client.ts`, `PUBLIC_401_PREFIXES`), so a station with no worker session asking the question is not sent to the login screen.
- **It closes itself.** Three minutes without a touch (`TABLET_IDLE_SECONDS = 180`; pointer and wheel events only — a scanner burst is keys and keeps nothing open) close the panel; the seat stays. A seat change closes it at once: the panel is held for one person's id, so the next person never inherits it.
- **A scan is classified once** (`features/stations/scans.ts`, `classifyScan`): ten digits are a unit, a table sticker is the PC-move gesture of «О-4» and is left to the homing hook, twenty-five digits are a badge and are left to the header's seat hook («Т-1»), anything else goes to the server, whose refusal names the repair.

## The pick by order and the card after a scan («У-4», «У-4a»)

The rules live in `docs/orders.md` («The pick by order at assembly»); this is what the floor sees.

- **The assembly table picks a run from an order.** Two tabs on `/station/<code>` — «За замовленням» (opened by default when an order is in work) and «За виробом» (the article list as before). With `assembly_pick_mode = order` the second tab is gone and an empty list reads «Замовлень у роботі немає — зверніться до бригадира.» Each order shows its number, customer, the customer's number, the due date and, when the shelf is short, the stock sentence; each article shows its thumbnail and «залишилось N з M». The list is polled every 30 s.
- **Either tab opens the same confirmation card** (`RunConfirmCard.tsx`): the model turning for twelve seconds (else the photo, else «Моделі й фото цього виробу ще немає.»), the article, the order line, a row to tick per fact the bench can check (the cell code on the box, the holder's S×P count, the look), the quantity, «Друкувати N етикеток» — disabled until every row is ticked — and «Ні, інший виріб». The ticks reset each time the card opens and after every printed run.
- **Every station draws the article after every scan** (`LastScanFeedback.tsx`): the model or the photo, «Присвоєно № …» or «№ … — {stage}», «Перевірте: той самий виріб?». A pack of another article than the scan before it on this station today draws «Інший виріб, ніж попередній: було A, зараз B» (`scanWatch.ts`); it never refuses. The first pack after a printed run holds «Перший виріб партії: звірте з моделлю» until the next scan.
- **The scan card's model fills the card («У-4c», 24.10.2026)** — the owner's «b» on В-38: a bigger model in place, no separate window. `LastScanFeedback` passes `wide` to `BatteryPreview`, which gives the model box, the photo and the «Модель відкривається» fallback the card's full width and the height `h-[clamp(224px,45vh,420px)]`; the serial line and «Перевірте: той самий виріб?» stand under it. The height is clamped rather than fixed because the same card runs on two screens: 45vh is ≈ 345 px on the 15″ station screen (1024 × 768) and ≈ 360 px on the 10″ table tablet (1280 × 800), which leaves the serial figure above and the phrase below on screen without scrolling; 224 px is the floor (never smaller than before) and 420 px the ceiling, so a tall monitor does not push the phrase off. `ModelViewer` takes the height as `heightClass`, separate from `compact` (which still means no snapshot button and no layer list); the rotation rule is unchanged. The confirmation card (`RunConfirmCard`) does not pass `wide` and keeps its 224 px box.
- **Every answer is heard («СК-1», 05.10.2026)** (`scanSound.ts`): two short rising pips for an accepted scan — credited or not — and for a seated badge; two longer falling low tones for a refusal, a short burst and a badge that does not work. The occupied-table question and a slow burst play nothing of their own. The scanner's own beep means the symbol was decoded, never that the plant took the pack. The two WAVs ship inside the bundle and stay over Vite's 4 KiB inline limit (a test pins it), because the CSP's `media-src 'self' blob:` refuses a `data:` URI. A PC plays them through a USB speaker or the jack; the kiosk unit carries `--autoplay-policy=no-user-gesture-required`, and Fully Kiosk on a tablet has «Autoplay of media» on (`scripts/station-tablet/install.md`). A browser that still refuses to play loses the tone and nothing else — the colour and the sentence carry the answer.
- **The phone** shows the same card on «Стіл» («Останнє сканування», `LatestScanCard.tsx`), polling every 10 s while the page is on screen; a phone in a pocket asks nothing.
- **The station reads the catalogue's media with its kiosk cookie on the LAN** — the instructions' reader (`instruction_reader`) gates the two catalogue routes too.
- **A short shelf is said under the scan** («У-7»): with the write-off by scan on, an assembly scan whose pack took less than its bill of material from the shelf draws «Склад не віддав усього:» and one line a material. The scan is recorded all the same.
- **The seat header counts the norm down** («У-5»): under the person's post, one line — «До норми ≈ 1 год 5 хв — о 16:40», «До норми ще 28 шт 8S4P», «Норму виконано» or «Норму збирання для 8S4P не задано» — from the station view's `norm_clock`, the same clock the cabinet reads, with the money taken off on the server. The day's segments and the premium stay on the phone. The rules are in `docs/orders.md` («The norm as a clock»).

## The kiosk-password rule

One password unlocks every wall tablet and every station. It lives in the `kiosk_settings` row and is changed on «Система» → «Пароль планшетів» (on «Принтери та формати» until «И-1») (`docs/auth.md`, «The kiosk password»).

**A tablet-password rotation locks every station mid-shift.** The cookie is measured against the current password on every request, so within half a minute of the change every station in the plant shows «Пароль планшета змінено. Попросіть бригадира ввести новий.» and refuses every scan, and every wall tablet stops issuing login QR codes. It is a shop-floor event, not an office setting:

- it is done **between shifts, with the brigadier present**;
- the brigadier then walks every station and every wall tablet with the new password and the keyboard, and does not leave a station until it shows its table again;
- the unlock is limited to 10 attempts per 10 minutes **per address**. Until split DNS is on the plant, every station and tablet opens `https://svarog.net.ua` through the router's hairpin and reaches the server as the one WAN address `95.46.73.84`, so the whole floor shares this bucket and a round of more than ten screens trips it — raise `RATE_LIMIT_STATION_LOGIN` for the round (the pilot-day list below) or do it after split DNS. Once the floor resolves the name to `192.168.0.109`, each station is its own address and only ten wrong guesses at one PC trip it («Забагато спроб. Спробуйте пізніше.»).

The unlock route writes every success and every failure to the journal with the PC's address, since one shared password has no owner to name otherwise.

**A table tablet is a station for this rule** («Т»). It is unlocked once, on its touch keyboard, and the cookie survives Fully's restarts and a pulled plug because Fully keeps its web profile. A rotation locks it with the rest; the brigadier's round includes every tablet.

## When a station refuses

The station shows the server's sentence verbatim (`features/stations/stationErrors.ts`); each names its cause and its repair. What stands behind each one:

**The gate**

| The station says                                                                               | Cause                                                                                                                                                     | Repair                                                                                                                                                       |
| ---------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| «Станцію заблоковано. Введіть пароль планшета.»                                                | No kiosk cookie: the first start, a new instance, or a profile that was lost.                                                                             | The brigadier types the tablet password into the card underneath. If it comes back after every reboot, see below.                                            |
| «Пароль планшета змінено. Попросіть бригадира ввести новий.»                                   | The password was rotated since this station was unlocked.                                                                                                 | The brigadier types the new one.                                                                                                                             |
| «Невірний пароль планшета»                                                                     | A wrong password on the unlock card.                                                                                                                      | Type it again; after ten tries in ten minutes the card says «Забагато спроб. Спробуйте пізніше.» and the PC waits.                                           |
| «Ця станція приймає сканування лише із заводської мережі. Перевірте кабель або Wi-Fi станції.» | The server sees an address it does not count as the factory: the cable is out, the PC joined another Wi-Fi, or the plant's `FACTORY_LAN_CIDRS` does not name the router's WAN address while the unit is on the https name. | Check the cable and `ip addr` (a `192.168.0.x` address), then `FACTORY_LAN_CIDRS` on the server. The station polls on and comes back by itself. |

**The station asks for the password after every reboot.** The profile is not surviving. Check that the unit still carries `--user-data-dir=/var/lib/station-kiosk/<code>` (`systemctl cat station-kiosk@<code>.service`), that the directory exists and belongs to `station`, and that the unlock is not being dropped by the `COOKIE_SECURE` trap above: a lock that returns _immediately_ after a successful unlock, without a reboot, is that trap.

**The table**

| The station says                                                                                          | Cause                                                                                                                                     | Repair                                                                                                     |
| --------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------- |
| «Стіл «{code}» не знайдено. Перевірте QR на столі.»                                                       | `/station/<code>` names no `workplaces` row: the table was renamed or retired on «Столи» under a PC that still opens the old code.         | Since «СК-13» the sentence stands above the unhomed screen: scan the bench's sticker once, or «Пристрої» → this PC → «Перенести на стіл…». |
| «Стіл «{label}» вимкнено. Попросіть керівника зміни увімкнути його.»                                      | The row is switched off (`is_active = false`).                                                                                            | A `MANAGE_PRODUCTION` holder switches it back on: «Столи», «Увімкнено».                                    |
| «На цьому столі не сканують етапи — це стіл «{label}».»                                                   | A scan at a table with no kind at all, and nobody bound to say which trade sits there. Assembly is no longer one of these («П-1», 20.09.2026).                                                              | Wrong scanner at the wrong table, or the row's `station_kind` is wrong: fix whichever it is.               |
| «Цей номер ще не зібрано: етикетку надруковано, але на столі збирання її не сканували.»                   | «П-1»: a `printed` serial at welding, soldering or testing. The label came off the printer and nobody scanned it on a filled holder.                                                      | Scan the pack at the assembly bench, then scan it here. If the number was mistyped, check the label.           |
| «Цей пакет уже зібрано — він пішов далі по лінії.»                                                        | A pack that is already assembled, welded, soldered or ready, scanned at the assembly bench.                                                                                               | The bench scans only a label just stuck on. Check that this is the right pack.                                 |
| «Цей пакет зібрали {дата} о {час}, {ім'я}.»                                                               | The same pack scanned twice at the assembly bench on one pass.                                                                                                                            | If it is another battery, scan its own label. A pack sent back for rework is opened by the brigadier and scans again. |
| «Етикетку {serial} викинуто {дата} ({ім'я}).»                                                             | «П-8»: the label was thrown away — by the worker on the phone, or by the brigadier in the panel.                                                                                          | A `MANAGE_PRODUCTION` holder puts it back: «Столи» → «Надруковано етикеток» → «Викинуті».                      |
| «Стіл не закріплений — виробіток нікому не зараховано. Відскануйте QR зі столу своїм телефоном.»          | Not a refusal: the scan was recorded and credited to nobody.                                                                              | The worker scans the table's QR with the phone. The unattributed scans already made stay unattributed.     |
| «На столі ВТК брак ставлять на екрані стола: спершу «Брак», потім скан виробу.»                          | «КЯ-1»: «Брак» from a work table's door sent by the testing bench.                                                                        | At «ВТК» press «Брак» on the table's screen, then scan the pack.                                          |
| «На цьому столі етап браку — лише: {allowed}. Виберіть етап, на якому пакет зіпсували.»                   | «КЯ-1»: a stage after this table — a welder cannot have received a pack spoiled at soldering.                                             | Pick one of the stages named.                                                                              |
| «Номер {serial} — ще не зібраний пакет: …»                                                                | «КЯ-1»: «Брак» on a label nobody scanned at assembly.                                                                                    | Put the label in the bin from the phone or the panel; a defect is for a built pack.                       |
| «Пакет {serial} уже пройшов цей стіл — брак ставить стіл, на якому пакет зараз, а після ВТК — ВТК або панель «Виробництво».» | «КЯ-1»: the pack is past this table — assembly with a welded pack, welding with a soldered one, any work table with a `ready` one. Without it the holder (or a free table, with no name at all) would charge the welder or the assembler for a pack the table never had, and «Готово» is ВТК's («П-3»). | Put the defect where the pack is now; after ВТК — at «ВТК» or on «Виробництво». |
| «Пакет {serial} ще не пройшов етап «{stage}» — виберіть етап, який він уже пройшов.» | «КЯ-1»: the stage named is one the pack has not reached on its current pass — «Зварювання» for a pack that is only assembled. A rework pass starts over: the first pass's weld is not this one's. | Pick a stage the pack has passed; the form's default always is one. |
| «Поточний виріб не вибрано. Виберіть батарею зі списку або попросіть керівника зміни встановити поточну.» | Assembly: no article picked and no current battery set.                                                                                   | Pick the battery on the station, or set «Поточний виріб» on «Столи».                                       |
| «Картку «{name}» знято з виробництва. Виберіть іншу батарею або поверніть картку в довіднику.»            | Assembly: the card picked on the station — or the current battery, when nothing is picked — was taken out of production in the catalogue. | Pick another battery on the station, or have the card switched back on in the catalogue.                   |

**Too many requests.** «Забагато спроб. Спробуйте пізніше.» after a scan, a test result or a print is a per-address limit, not the pack: 600 scans and test results per 10 minutes **per table** (`production_scan`, keyed on `workplace_code` since «П-1» — the assembly scan put a third scan on every pack and one plant-wide ceiling would have been shared by every bench), under a loose 3 000 per 10 minutes per address, and 60 label runs and reprints per 10 minutes at assembly (`production_units`), counted per request, not per label. Six hundred in ten minutes is one a second, far past a person's pace, so at a scanning table look for a scanner re-reading one label in a loop — a trigger stuck down, a label left under the combo scanner's stationary head — and unplug it; the station takes scans again once the window runs out (the answer carries `Retry-After`). At assembly, print the labels in fewer, larger runs (up to 200 a run).

A printer refusal at assembly is the printer's own sentence (a switched-off card, a missing device); `docs/printing.md`, «When nothing comes out», is the walk-through.

**The pack.** These are the worker's own, and the sentence already says what to do: «Цей виріб ще не зварений. Спершу зварювання.», «Цей виріб ще не пройшов паяння — відправте його на ділянку паяння.», «Цей виріб уже готовий. Для повторної перевірки скануйте на столі ВТК.», «Виріб списаний — сканування не зараховується.», «Виріб з номером {serial} не знайдено. Перевірте етикетку.», «Номер виробу — рівно 10 цифр. Відскануйте етикетку ще раз.», and the check-digit refusal «Номер {serial} не пройшов перевірку контрольної цифри. Відскануйте етикетку ще раз або введіть номер уважно.» Two of them need the brigadier:

- «Виріб у браку. Бригадир відкриває його на повторний прохід.» — the pack sits on the defect shelf; «На переробку» on the panel opens a new pass, after which welding and soldering accept it again.
- «Цей номер уже відсканований на цьому етапі о {HH:MM}, {ПІБ}. Якщо це інший акумулятор — скануйте його власну етикетку; якщо цей пішов на переробку — бригадир відкриває його на повторний прохід.» — either two packs carry one label (find the one whose label is wrong and reprint it at assembly), or the pack is going round again and needs a rework pass first.

**The refusals are counted and kept («СК-2», 05.10.2026; «КЯ-2», 25.10.2026).** Every refusal of `/production/scan`, `/production/test-result` and `/auth/station-badge` adds one to a Redis counter `scan_refusals:{date}:{code}:{reason}`, kept 7 days (`services/scan_refusals.py`). The server keeps the class — `duplicate` «дублікат», `stage` «не той етап», `defect` «у браку або списаний», `label` «хибний номер», `table` «стіл недоступний», `badge` «бейдж не діє», `rate` «забагато сканів», `other` «інше» — never the sentence, the serial or the badge token. A refusal of the gate (off the plant's network, a locked station, an unknown table) is not counted: there is no table to count it on. «Пристрої» draws «відмов сьогодні: N — дублікат 3, не той етап 2» under the PC or the tablet whose table refused, and nothing under a quiet one; «Звірка» lists every table that refused that day, the most refused first. A Redis that does not answer is said in words («Відмови не прочитано…») and never drawn as a zero; the scans themselves are never held up by the counter. Where to look first: many `duplicate` at one table is a scanner re-reading a label; many `label` is a scuffed or misprinted roll; many `badge` is somebody's dead badge.

**And kept for good («КЯ-2»).** Beside the counter every refusal of the three routes is a row in `scan_refusals`: the time, the table (id and code), whoever held the table at that moment (id and name — a free table is NULL, «стіл вільний» on screen; the table is the one the body's `workplace_code` names, exactly as an accepted scan is credited, since the three doors trust that code behind the same STATION gate and nothing ties it to the sending device), the serial when ten digits were scanned, the scanned text verbatim only when it is a table sticker's address (`…/w/<code>`) and otherwise only its shape — the length and two characters at each end, «37 зн.: ab…9f» — because a string scanned at the wrong screen may be a badge token or a login QR and the ERP never stores a secret value; a badge refusal keeps no text at all — the route, the class, the station's own sentence and, for a scan, its source. A burst the limiter stops (`rate`) is counted every time but kept as at most one row per table (per address when no table is named) per limiter window, 600 s, by a Redis `SET NX EX` marker, so a flood cannot fill the table. The row is written by `scan_refusals.keep` in a session of its own after the request's session rolled back (the unit's row locks are free by then), with `lock_timeout` 2 s, and never raises: a database that cannot take it is a warning in the log, and the station's answer is the same either way. The row is never purged (the Ш rule). `GET /production/refusals?start&end[&worker_id&workplace_id&reason]` (VIEW_PRODUCTION, 92 days at most — 413, a reversed period 422; `worker_id` also needs VIEW_ALL_LOGS, as one person's detail does on `/worker/{id}`, and the panel draws the person filter only for that right — the person's card line rides the card's own VIEW_ALL_LOGS read) answers the rows newest first (500 on screen, `capped` with the real total), the totals per person in the plant's order of people (invariant 28; the free table last) and per table; `refusals.xlsx` is the same rows as the sheet «Відмови сканування» (20 000 at most). «Звірка» draws «Відмови за період» under the day's counters — the period, the person, the table and the class, «Відмови за людиною» first, then the rows, «Завантажити Excel»; the person's card says «Відмов за період: N (…)»; «Знайти виріб» draws the pack's own refusals as grey rows between its steps. The words stay neutral: a refusal is a fact about a scan, not a verdict on a person.

**Chromium does not start at all.** `journalctl -u station-kiosk@<code>.service -b`. A PC renamed after its first start leaves a profile lock Chromium refuses; the repair is in `scripts/station-kiosk/install.md`, «Day-to-day».

## What cannot go wrong on the floor («О-9»)

Seven ways a table's credit could go to the wrong person, closed before the pilot day (19.09.2026). None of them needed a migration; every one is a sentence or a rule, not a switch somebody has to remember.

- **One table per person, one person per table** was already true and is the database's own: the two partial unique indexes `uq_workplace_bindings_open_wp` and `uq_workplace_bindings_open_worker`, each with its Ukrainian sentence in `CONSTRAINT_MESSAGES` — «За цим столом уже хтось закріплений…», «Ви вже закріплені за іншим столом…». Nothing in the application needs to enforce it.
- **Parting with somebody frees their table.** `admin_archive.archive` revokes the sessions, bumps `token_version` **and** closes the open binding (`release_for_worker`, reason `left`). `_credited_worker` reads the table's open binding and never looks at `archived_at`, so without that line a person archived at eleven in the morning went on being credited for every scan at their table until 23:50. The station session opened by that seat ends with it.
- **Switching a table off frees whoever is standing at it.** Until «О-4» this direction was refused while a table was held; now `update_workplace` closes the open binding with the reason `retired` and ends the station session that seat opened, in the same transaction — so no binding outlives its table, and nothing at an inactive table goes on being credited. The panel asks before spending the seat: the question and the journal line are under «Changing one» above.
- **A retired table prints no sticker** — likewise, under «One table's own sticker».
- **The wall says whom it drew.** The station screen has no session of its own, so «Друк N етикеток» sends `expected_worker_id` — the person the page was drawn for. A table that changed hands since is answered rather than credited to the newcomer: «За столом тепер {ПІБ}. Оновіть сторінку і надрукуйте знову.», or «Стіл уже нікому не закріплений. Оновіть сторінку і надрукуйте знову.» when the seat was freed. A wall that drew a **free** table and found somebody bound by the time the button was pressed still mints for them — the harmless direction of the race, and the same rule `BindBody.expected_occupant_id` already follows. The phone needs none of this: its session **is** the binding.
- **A restart across 23:50 does not lose the close.** `close_open_bindings` has an hour of misfire grace against APScheduler's default of one second. Released at 23:52 or at 00:40 it means the same thing: nothing reads `released_at` scoped to a day.
- **A server that was off all night catches up at boot.** `close_stale_bindings` runs once in the lifespan and closes every binding whose `bound_at` is before today's 06:00 Kyiv, with the same `shift_end` reason — this *is* the shift end, caught up late. Today's bindings are kept, so a deploy in the middle of a shift leaves the floor exactly as it was. A failure here is logged («[СИСТЕМА] Столи минулої зміни не звільнено: …») and never stops the boot: the floor works with yesterday's rows open, a dead backend does not.

## What the scans say back («П-2», «П-5», «П-6»)

**The racks by age.** Racks carry no code («О-3»), and a pack moves one way — holders, welding, soldering, ВТК — so the rack a pack stands on is its stage: `assembled` waits for the welders, `welded` for the solderers, `soldered` for ВТК. «Огляд» → «Виробництво» → «Потік», «Зараз на ділянках», names the three columns that way («чекає на зварювання», «чекає на паяння», «чекає на ВТК»), and every count on them says how long the oldest pack has stood («найстаріший: 3 дн») and, past the owner's week (`RACK_AGE_WARN_DAYS = 7`, `services/production_reads.py`), how many («понад тиждень: 2»). A pack's age runs from its latest event — the move onto the rack; a pack sent back for rework runs from the verdict that sent it. A tap on the count lists the packs, oldest first, with who moved each one there and at which table (`GET /production/rack`, 500 rows at most and the list says so).

**«Знайти виріб»** («О-8», built here): the card above the racks takes the ten digits — a wedge scanner at a desk types them and presses Enter, a phone reads the label with the camera of «П-10» — and draws the pack's whole history: printed by whom, then every scan with the person, the table and the time the step took, the defect with its reason and stage, a discard. An erased label answers with its tombstone. `GET /production/units/{serial}/timeline`, behind VIEW_PRODUCTION like the board. The page never follows what a scanned QR says; a table sticker is named as one.

**The corrections on «Знайти виріб»** («КЯ-4», owner 25.10.2026: «груп лидер, управляющий и выше» may change or add). Drawn only for a holder of CORRECT_PRODUCTION — «Старший» and every bundle above him (`docs/auth.md`). On the pack: «Позначити брак» while it is on the floor (assembled, welded, soldered, ready) — a reason and the stage it was made at, both optional, and the stage decides whose −1 it is (below); «На переробку» and «Списати» on a defect, the same two exits the shelf has (`POST /production/units/{serial}/defect | rework | scrap`, all three moved off MANAGE_PRODUCTION). On every work scan — assembled, welded, soldered and the two verdicts, never a reprint — «Зарахувати іншому»: a list of the people who work today (not archived, not hidden, already started; `GET /production/creditable`), filtered by trade — a weld opens on the welders — and by surname, and a reason of at least five characters with a counter. `POST /production/events/{id}/recredit` (`production_service.recredit_event`), in one transaction: a row in `stage_event_corrections` (from whom, to whom, both post snapshots, the reason, who and when), the scan's `worker_id` and post snapshot repointed — the scan is never deleted, and its time, stage, table and pass never move — the journal line «Зараховано іншому: виріб {serial} («{article}»), етап «{stage}» {date} — з {from or «нікого»} на {to}, причина: {reason}», and the floor's screens told to refresh. Refused: a reprint, a person off the floor today, the person it already counts for, a reason under five characters (the schema says so too, `ck_stage_event_corrections_reason`). Three more refusals are about whose pay it is (the security review of 25.10.2026): **nobody credits a scan to himself**, at any rank — «Зарахувати скан собі не можна — попросіть іншого, хто виправляє облік», and the list never offers the corrector; **a corrector acts on his own people only** — `foreman_service.reaches`, the one answer to «чиї це люди»: a holder of `lead_everyone` reaches the plant, a senior his trade and its trainees, anybody else nobody but himself — so «Зарахувати іншому» asks it of the person the scan counts for and of the new one, and «Позначити брак», «На переробку» and «Списати» ask it of the producer the defect charges (below; a defect that charges nobody — «ВТК», no stage — stays open) — for «Позначити брак» the stage being marked and, on a pack already in defect, every stage its current pass's `tested_defect` events name, and for the two exits those events too, never `battery_units.defect_stage`, which a re-mark overwrites (so a senior cannot re-mark a welder's defect as «Паяння» and then reopen it; the field is read only for a pack in defect with no such event, a repair or an import), with «{ПІБ} — не ваша дільниця; виправлення робить бригадир або керівник зміни», and `GET /production/creditable` lists only the people the route would accept; and **a paid day is frozen** («В-43»): a re-credit that would move credit on a Kyiv day paid to either side — a `paid_days` line of a payout, neither voided — is refused; the days are the scan's own and the find day of every defect charged to it (`core.credit.debit_times`), since its −1 moves with the scan; the refusal reads «{дата} у {ПІБ} вже оплачено — виправлення змінило б оплачений день». The defect shelf's three acts are not frozen that way: their −1 lands on the day the defect is found, today. The timeline lists every correction under its scan for anybody who reads the pack. There is no stage editor: «Готово» comes only from ВТК («П-3», `test_ready_only_by_testing_verdict.py`).

**The programmer deletes a test pack («КЯ-8», 25.10.2026).** The owner: «ТОЛЬКО программисту … точечно удалять полностью батареи, если они тестовые». Under a found pack the programmer — the role, not a right, the И-1 door `RequireProgrammer` — sees «Видалити назавжди (тестовий виріб)»; the dialog names what goes (the pack, its scans counted) and what stays (the record that the label existed, the write-offs, the refusals) and opens only on the ten digits typed again. `DELETE /production/units/{serial}` with `{confirm_serial}` (a mismatch: 422 «Введіть номер виробу ще раз — цифри не збігаються»; ten an hour) does, in one transaction: an `erased_labels` tombstone with the bin and the erase both now and both by the programmer (so «надруковано» keeps its number and a later scan answers ERASED_SERIAL — as does a second delete, 409), the corrections of those scans deleted («КЯ-8b», 30.10.2026 — a test pack's corrections are test data too; until then `stage_event_corrections.event_id`, RESTRICT, refused the delete 409 on any pack whose scan was ever re-credited; the key stays RESTRICT, the delete is explicit and counted), the pack's `stage_events` deleted, the unit deleted (`scan_refusals.unit_id` and `material_transactions.unit_id` go NULL by their keys — the stock really moved), a journal line «Видалено тестовий виріб …, подій N» — with «, виправлень: N (ПІБ, …)» naming who corrected when there were any; the tombstone row has no column for them and the journal is kept for all time — the `production` topic. The dialog names the corrections beside the scans. The card then answers «Виріб … видалено назавжди як тестовий» (`erased.deleted_whole`).

**Whose defect it is** («П-5», owner 26.09.2026). The tester who finds a defect names the stage it came from, and the pack's own scan of that stage names the person who made it (`core/defects.producer_stage`, `production_reads.defects_made`): «Зварювання» → whoever scanned it `welded` on **the same pass** — a pack sent back for rework is welded again, by whoever welded it the second time; «Паяння» → `soldered`, the same way; «Збірка» → the latest `assembled` at or before that pass, because a rework never re-assembles a pack; «ВТК», or no stage, → nobody — the tester found it and named no stage, and nobody is charged by a guess. A defect decided at a desk («Позначити брак», `source = manual`) names a pack too, so it is charged the same way, with the foreman as the finder. A defect whose producing scan came from a table nobody was bound to has no name either. On «Люди» the tester's two verdict counts are one column, «Перевірено», and «Брак» is the defects found that day in the person's **own** work; the ones that name nobody are one line under the board, «Брак без винуватця: N», shown only when N > 0. The shelf says «зробив: {ПІБ}» beside «виявив». The cabinet's «Брак» tile counts the person's own defects of the day and lists them under the tiles — number, article, reason, stage, who found it and when — so a welder whose weld failed reads it on their own phone, even on a day they scanned nothing. Until «КЯ-3» it was a read only: a welded pack that later failed still counted as welded. Since 25.10.2026 it costs — the next paragraph. «Звірка», the Friday report and pay are still untouched: the foreman's book pays.

**…and what it costs: the net rule** («КЯ-3», owner 25.10.2026: «тому человеку +батарея, а этому ноль»). A defect is taken off its maker's count, and the redo is put on whoever redid it. One rule in one place, `core/credit.py`; the norm, «Продуктивність», the cabinet and the «Люди» board read its lines (`services/credit_reads`) and none of them keeps a rule of its own. Per person, per task, per Kyiv day:

- a pack's **first** scan of a stage, on any pass: +1. A stage the pack never reached before counts on a later pass too — a weld marked defective at a desk before the soldering table makes the pass-2 soldering the pack's first;
- a **pass-through** — pass N of a stage the pack already went through and nobody faulted: 0. The pack was counted for that stage once, and counting it again pays one pack twice;
- a **redo** — pass N of the stage a defect on pass N−1 named: +1 to whoever did it, the original maker included, and even when the faulty scan was bound to nobody;
- a **debit** — the defect charged as «П-5» charges it, above: −1 to the maker, once per pack, pass and stage (a retest that fails the same pack again is the same fault), on the day the defect was **found**, not the day of the work. A closed day is never reopened by a later discovery, so a day can net below zero;
- «ВТК» or no stage: nobody's −1, and the next pass is pass-throughs;
- testing: every verdict given at a table, on every pass. A desk «Позначити брак» and a defect found at a production table («КЯ-1», source `found`) are judgements, not ВТК work, and count as testing for nobody; the defect they record is charged as any other.

The owner's scenario is a named test (`tests/test_credit.py`, and end to end through every reader in `tests/test_credit_reads.py`):

| Step | P1 | P2 | S1 |
|---|---|---|---|
| pass 1: P1 welds | welding +1 | | |
| pass 1: S1 solders | | | soldering +1 |
| ВТК: defect, stage «Зварювання» | welding −1 | | |
| rework, pass 2: P2 welds | | welding +1 (redo) | |
| pass 2: P2 solders | | soldering 0 (pass-through) | |
| **net** | **0** | **welding 1** | **soldering 1** |

Where it shows: «Люди» has a «Зараховано» column — the day's net across the tasks, a real minus, red below zero, the per-task figures and the redos and debits on hover; the cabinet has «Зарахування за день» — each «брак −1 (знайдено 26.10.2026)» and «переробка +1» with the pack, the article and the pass, listed even on a day with no scans; the percent of norm, the clock, the premium the phone shows and «Продуктивність» follow the net count. The board's clock carries no money since «КЯ-4» (`norms_service.clock_without_money`): a senior reads the board. Still a figure, not pay — `piece_bonus_enabled` stays off.

**The tempo, from the median** («П-6», owner 26.09.2026; `core/tempo.py`). A person's day is cut into runs of consecutive scans of one stage at one table — both testing verdicts are one stage, a change of table or of stage starts a new run, a reprint and a desk decision are not timed — and the seconds between two scans of a run are the time the second pack took. The tempo is the **median** of those intervals: a lunch is one long gap among dozens of short ones and moves it by nothing. A gap is a break when it is longer than `max(BREAK_FACTOR × median, BREAK_MIN_SECONDS)` — three medians, never under ten minutes — so a 20-minute pack and a 2-minute pack get different thresholds by themselves. The owner chose that rule over a setting on 26.09.2026: no pack has been timed on this plant yet, and a setting would be one number for every article; revisit it after a month of intervals. Fewer than two intervals is no tempo, and every screen says so in words, never 0. Where it shows: «Люди» has a «Темп» column («4,2 хв/шт», the family the person scanned most, the count of intervals on hover); «Потік» has «Темп за виробами» under the racks — per article and stage, the median of everybody's intervals with each person's own breaks cut out first, and no names; a person's «Сканування» tab writes «+2 хв» on each scan and a row «перерва 32 хв» under the scan that ended a break; the cabinet reads one line, «Між сканами: 4,2 хв (медіана з 14)». `/tv` shows none of it (З-8: no league on a wall). Recorded, not built: «Р-18b», the idle notice's second half — «no scan for k × the person's median» — once a month of intervals exists.

**What each scan records** («П-7», the checklist). Collected on every scan since «П-1»: the moment, the person (through the table's binding), the table, the article (through the pack), the pass, the source (station, handheld or typed in), and on a defect the verdict, the reason, the stage, who found it and — since «П-5» — who made it. Not collected, by decision: which rack a pack stands on (racks carry no code, «О-3»; the stage says it), why a break happened (the tempo infers that there was one, «П-6»), the tester's measurements (a scan point the day ВТК's instrument can print a value), the tunnel and packing (not scan points, «П-3»). Waiting on hardware, not on code: the ВТК verdict on the plant — until the testing table has a PC and a scanner nothing reaches «готово». The foreman's book stays the pay source until «Звірка»'s two numbers hold.

### Графіки («КЯ-6»)

«Огляд» → «Виробництво» → «Графіки» (VIEW_PRODUCTION, 25.10.2026): one read, `GET /production/charts?start&end` (`services/production_charts.py`, ≤ 92 days, default the last 30, the `production_charts` limit), a period picker of 7 / 30 / 90 days or two dates, then six cards in this order: (1) output per day stacked by stage — assembled, welded, soldered, «ВТК: готово», scans at a table only, every day of the range on the axis; (2) the norm % per person — the eight with the most scans as lines over the period, a chosen day's bars for them, and everyone else that day in a table under it (people in the plant's order, invariant 28; output picks who is drawn, never the order); (3) defects by reason and by producer («П-5»'s rule, «Нікого не названо» for the nameless); (4) refused scans per day by class, stacked; (5) the tempo median per article and stage per week (lines, two intervals at least, breaks cut per person first); (6) reworks per week (a pack's pass > 1, counted once in the week its pass began). **The refusals are the seven-day Redis counters of «СК-2»** whatever period is picked, and the card says «за 7 днів»; a Redis that does not answer is a sentence, never zeros; «КЯ-6b» switches the series to «КЯ-2»'s table of every refusal. Named series leave out stealth people; totals keep them. Every chart that has nothing to draw says its own sentence instead of an empty axis («За цей період сканів зварювання й паяння не було — цех ще не сканував», «Браку не знайдено», «Відмов не було»), and every chart has its numbers as a table under it, because three of the eight light-theme hues sit under 3 : 1 on white. The colours are the eight `--p-chart-*` tokens in a fixed order (validated for colour-blind separation on both surfaces); a ninth series folds into the table, never a new hue. recharts loads in its own lazy chunk (`ProductionChart.tsx`), honours reduced motion, and scrolls sideways only inside a card at 375 px.

## The hall plan («О-5», `/hall`)

«Огляд» → «Виробництво» → «Схема залу» opens the plant drawn to the owner's workbook: every table where it stands, filled with the accent while somebody sits at it (the surname on the table, the whole name and the time they sat down in the panel beside it), plain while it is free, grey while it is switched off, dashed while it is still only on paper. Feeders are tinted, racks hatched, zones are dashed frames carrying their name and the letter their tables are coded by. `features/hall/HallPlan.tsx`; the drawing is one `canvas_documents` row (`docs/database.md`, «The hall plan»).

- **Who sees it.** Anyone with `view_production` reads it; it refreshes on the `production` topic, so a phone taking a table repaints the plan at once, and every 30 s besides. Only `manage_production` arranges it.
- **Arranging.** «Редагувати схему» is a mode of its own, so a finger resting on a tablet never drags a bench across the hall. In it: «Додати» puts a table, zone, feeder, rack, wall, door or note where the plan was last clicked; a drag moves an item on a 20 px snap (half a workbook cell), the square in the corner resizes it or moves a wall's end, the arrows nudge the selected item (Shift for a whole cell), «На передній план» / «На задній план» restack it. Nothing reaches the server until «Зберегти схему»; «Скасувати зміни» asks before it throws an arrangement away, and leaving the page with one unsaved asks too.
- **Two people at once.** A save names the version it was drawn over. If somebody saved in between, the save is refused with their name and the time — «Схему вже зберіг … Ваші зміни не записано» — and «Завантажити нову версію» replaces the drawing on screen with theirs. A plan saved elsewhere while one is being arranged says so above the drawing before the save is even tried.
- **Tables on the plan are the rows of «Столи».** A new table added on the plan is on paper: its code is the next free one in the zone under the click (`s4_9` after `s4_8`), its name and stage follow the zone's letter, and «Створити стіл» in the side panel makes the row — switched on, exactly as «Додати стіл» on «Столи» does, with the code fixed from then on. A table outside every zone is refused with the sentence that says to click inside one. A table that already exists and stands nowhere on the plan is listed under «Столи поза схемою» and placed with «Поставити». «Прибрати зі схеми» takes an item off the drawing; a table removed that way stays a table.
- **What acts at once.** The selected table's «Вимкнути стіл» / «Увімкнути стіл» and «Наклейка стола» act on the row immediately, as on «Столи», and need no save.
- **The first drawing.** An empty plan offers «Заповнити з книги залу»: the committed conversion of «СХЕМА ЗАЛУ НАРЯД.xlsx» (7 zones, 92 tables, 8 feeders, 16 racks — a workbook cell is one 40 px step; there is no metre in the workbook, so the second sheet is laid to the right of the first and the owner moves things to where they really stand). It asks first, because it creates what cannot be deleted: the 56 soldering and welding benches become rows **switched off** — on no QR sheet, taking no scan — and the other 36 tables stay on paper until «Створити стіл». A code that already has a row is linked and left as it is. «Почати з порожньої» starts with nothing instead.

## Creating the tables and printing their QR codes

One `workplaces` row per station, made on the control panel: «Огляд» → «Виробництво» → «Столи» (`features/control-panel/sections/production/WorkplacesCard.tsx`). Only a `MANAGE_PRODUCTION` holder sees that tab, the right the routes themselves ask for. The same tab sets «Поточний виріб», the article the assembly station offers second in its picker — an offer, never the pick, since «СК-19».

- **Adding a table.** The form under the list takes «Код», «Назва на станції» and «Етап»; «Додати стіл» creates it switched on.
  - The code is lower-case latin, digits and underscore, at most 16 characters (the server trims and lower-cases it first). It is what the unit's instance name, the station's address and the table's QR all carry, so **it is never renamed**: neither the screen nor the update route offers it. A table that leaves the floor is switched off, not recoded.
  - The name is the table's name as the workers know it, at most 80 characters, drawn on the station's header and under the table's QR.
  - «Етап» is the `station_kind`: one of the four kinds above, or «Без етапу» for a table that records no stage.
- **The table's printer.** «Принтер» on a row points an assembly table at the machine beside it (`docs/printing.md`, «The printer on the table's own PC»). Several tables may share one machine standing between them. Emptying the field does not stop the labels — it moves them to the plant-wide `unit_qr` printer in the server room — so that one direction asks first and names where the paper would come out.
- **Changing one.** «Змінити» on a row edits the name and the stage, then «Зберегти» or «Скасувати». The «Увімкнено» switch turns a table off or back on at once; a table switched off refuses every scan (the sentence is under «When a station refuses») and drops off the QR sheet. **Switching off a table somebody is standing at spends that seat.** Since «О-4» the server closes the occupant's binding with the reason `retired`, ends the station session that seat opened, and names the person in the journal line: «Змінено стіл «{label}»: вимкнено, звільнено {ПІБ}». Flipping the switch back on does not seat him again — an inactive table answers `INACTIVE_WORKPLACE` to every scan and every bind, and once it is active again it is an empty table that the person binds to from his phone like any other. That is why this is the one direction on the card that asks first, naming the occupant and saying plainly that switching back does not return him. Switching a table **on**, switching off a table nobody holds, and renaming one are never refused. «За столом» shows who holds each table now.
- Every creation and change lands in the journal («Додано стіл …», «Змінено стіл …»).
- **The order** of the list and of the QR sheet is `display_order`, which the screen does not set: a table added there goes last (9999, then by id). Moving one is the only thing left to the API: `PUT /api/v1/production/workplaces/{id}` with `{"display_order": n}`, from a `MANAGE_PRODUCTION` session.

**One table's own sticker.** «Наклейка» on a row opens `/api/v1/production/workplaces/{id}/qr.png`: that table's card alone, 100 × 100 mm at 300 dpi, the QR with the table's name above it and its code in large type underneath — the code is what a person reads out loud when the symbol is scuffed. It is for the sticker that wore out or got soaked, one table at a time, and it is printed on the office printer and taped or laminated like the sheet. Nothing is stored: the code is the stored thing, so any table's sticker can be printed again at any time, and a new one is read exactly like the old one. A table that is switched off prints none: «Стіл вимкнено — наклейка не друкується.» The sheet already skips such a table; a laminated card for one that answers a refusal to every scan is paper spent on the refusal.

**The QR sheet.** «Відкрити аркуш QR-кодів» at the top of «Столи» opens `/api/v1/production/workplaces/qr-sheet.png` in a new tab, versioned by when the list was last read, so a table added a moment ago is on it: one A4 PNG at 300 dpi with a card per **active** table, in `display_order`, 35 to a sheet (`docs/printing.md`, «The table-QR sheet»). A shop past 35 is printed on several sheets and the one button becomes one «Аркуш n з k» per page, in the order the pages are cut («О-3»). Print it on the office printer at 100 % — actual size, not «fit to page» — laminate it in a pouch, and cut on the grey lines. Before a card goes on its table, scan it with a worker's phone and check that it opens that table. Fix it where a phone reaches it without leaning over the work. Adding a table later redraws the whole sheet; only the new card needs laminating — and the table that makes the shop 36 adds a second sheet with one card on it.

## The shopping list

| Item                                              | Status                  | Note                                                                                                                    |
| ------------------------------------------------- | ----------------------- | ----------------------------------------------------------------------------------------------------------------------- |
| 3 mini-PCs                                        | bought                  | assembly, welding, soldering (owner, 17.09.2026). Once the tables are tablets («Т-5»): one stays the print host for a USB Godex at a table until that table's printer is on the network, one is the PC + touch-monitor bench wave 1 measures («D11», 05.10.2026), one is the spare. The И-2 warm standby is a new box (the owner, 04.10.2026), not one of these |
| Wired scanner XB-D30                              | bought                  | soldering                                                                                                               |
| Combo scanner (stationary and handheld)           | bought                  | assembly — moved there for «П-1» (20.09.2026); ВТК gets the spare when its PC arrives                                |
| Handheld scanner                                  | bought                  | welding                                                                                                                 |
| 3 monitors and mounts                             | not bought              | the table is a tablet («Т», owner, 27.09.2026) — the rows below. One touch monitor and an arm are wave 1's, for the D11 PC bench (≈ ₴6–9k, an estimate, priced before buying) |
| A tablet for the assembly table (the pilot)       | to buy                  | Galaxy Tab A11+ 6/128, SM-X230. Re-priced 03.10.2026: no used unit was left; the owner picked a US-import dealer in Shostka, ₴9,500 (ask about Knox Guard / MDM, the exact model, the warranty; run the Device Owner command on day one). The buyer's checklist still holds: the cycle count, battery protection present, OTG with a keyboard, a tight port, no pits on the glass |
| Its locked metal box and a VESA tilt bracket      | to buy                  | ≈ ₴2,400 for the box (ask about VESA and the lock before paying), the bracket ≈ ₴500 (an estimate)                       |
| A USB-C PD hub and a 25 W charger                 | to buy                  | Ugreen CM511 ₴845–1,469, Samsung 25 W ₴979 — whether the hub charges and carries the scanner at once is measured on the bench |
| Three tempered-glass protectors                   | to buy                  | ≈ ₴600 (an estimate); two stay in the brigadier's drawer                                                                   |
| Fully Kiosk Browser PLUS                          | to buy                  | 8.90 € once, per tablet, bought from the app on that tablet                                                             |
| 1 spare scanner                                   | to buy                  | set up like the others, kept by the brigadier                                                                           |
| An Ethernet run per station to its zone node      | to buy                  | a 3 m patch cord per PC; the zone node and its eight-port switch are the network purchase — `docs/network-pilot.md`    |
| Mesh node per zone, plus two eight-port switches  | to buy                  | the zone islands and the server's own cable; the whole list with prices and shops is `docs/network-pilot.md`            |
| `unit_qr` label stock                             | to buy                  | 30 × 20, the badge roll the plant already buys (owner, 19.09.2026): the tight layout of «М-14» prints the unit label on it. The server-room `spec` machine keeps 58 × 40 with the full layout as the plant-wide fallback (`docs/printing.md`) |
| Laminating pouches                                | to buy                  | A4, for the QR sheet                                                                                                    |
| A UPS for the server and the switch               | to buy                  | APC BX1600MI-GR, ₴11,872 — `docs/ups-runbook.md`                                                                        |
| A USB cable, bench to the assembly PC             | to buy                  | a plain 2 m printer cable — the PC stands at the bench (see below)                                                      |

**The first station has no radio at all, measured 18.09.2026.** `station-solder-1` is an HP t520
Flexible Series thin client: AMD GX-212JC, 3.3 GB RAM, a 15 GB SSD, and exactly one network
interface — a Realtek RTL8111 Ethernet port on the `r8169` driver. `lspci` finds no wireless
device, `lsusb` finds no adapter, and `/sys/class/net/` holds `enp1s0` and `lo` and nothing else.
That measurement is what reversed the morning's decision. On the evening of 18.09.2026 the owner
withdrew «the pilot runs on the plant Wi-Fi» and took the cabled zone-node design instead: every
station is on a cable to its zone's mesh node or to the eight-port switch beside it, and a station
is never on Wi-Fi. The design, the purchase list and the six tests that end the pilot day are
`docs/network-pilot.md`; the hundred-point build-out that follows it is `docs/network-100.md`. The
other two mini-PCs are unread — check each with `lspci -nn | grep -i network` before planning its
run, and expect the same answer.

**The server moves onto its own cable in the same evening.** Read 18.09.2026 on `192.168.0.109`:
`eno1` is `state=down` with `speed=-1` and `wlp1s0` is `state=up` — the plant's ERP host reaches
the database over the far router's radio, and so does every phone, station and print agent through
it. The repair is one evening with the plant idle: a **new** DHCP reservation on the router for the
`eno1` MAC at `192.168.0.109` (today's reservation belongs to the Wi-Fi card), the cable into the
main mesh node, then `wlp1s0` down and left down. Read how the host manages its network
(NetworkManager or ifupdown) before writing the two commands; `ip -br addr` afterwards must show
`eno1` up, `wlp1s0` down and exactly one `192.168.0.109`.

**Robustness.** Twelve checks — the boot menu, the power button, a pulled plug, a pulled cable, a
missing monitor, a server that boots slower than the station, a dead CMOS clock and the rest — with
the fix for each and the test that proves it, are `scripts/station-kiosk/install.md`, section 7c.
Run them once per PC before the station goes to its table.

**`station-solder-1` is provisioned and accepted, 18.09.2026.** Debian 13 trixie, kernel
`6.12.107+deb13-amd64`, on the cable at `192.168.0.245/24` (a DHCP reservation on the router).
The instance is `station-kiosk@1_1.service` — the **code** of the soldering table as the
`workplaces` row carries it, not its label `solder_1`. It boots into the kiosk by itself and
answers SSH throughout; three reboots were watched end to end. Steady state, one minute after a
cold start: `lightdm`, `ssh`, `nftables`, `unattended-upgrades` and the kiosk all `active`,
seven to twelve Chromium processes, exactly **one** entry of `Scheduled restart` in the boot's
journal — the unit starts before X exists and `Restart=always` catches it, which the unit file
explains in its own comment. The console keyboard is locked out of the VTs
(`/etc/X11/xorg.conf.d/10-kiosk.conf`, `DontVTSwitch` and `DontZap`), so the machine is reached
over SSH and nowhere else.

**One defect was found by the reboot test and is worth remembering, because it looks like broken
hardware.** `install -d -o station -g station /home/station/.config/openbox` leaves
`/home/station/.config` owned by **root** — the ownership flags reach the last component of the
path only. Chromium keeps its crash-handler database under `~/.config/chromium`, not under
`--user-data-dir`; it could not create the directory, passed an empty path to
`chrome_crashpad_handler`, and died on its own assertion (`status=5/TRAP`) every five seconds
forever. On the screen that is a black desktop with a mouse pointer. The repair is
`chown -R station:station /home/station`, and the check that catches it before the PC leaves the
bench is now the first line of the acceptance list in `scripts/station-kiosk/install.md`.

**Owed — none of these is on either of the plan's lists; each was found while writing this document and needs the owner's answer before the pilot:**

- **The assembly printer itself.** The plan speaks of «the new printer's serial» for the assembly Godex, and neither list says whether that fourth machine is bought.
- **A fourth mini-PC, for testing.** Answered for the pilot rather than owed: there is none, and the ВТК table waits (above) — since «П-1» it waits for its scanner too, because the combo went to the assembly bench. A screen for assembly is no longer owed either — that table has one of the three PCs, and since «П-1» it has a scanner on it.
- **A pointer at assembly and testing.** Answered for assembly by the tablet («Т»): touch. The rest of the line is kept for testing. The plan lists «3 monitors + mounts» and does not say touch. Welding and soldering run on the scanner alone, but assembly (the article, the quantity, «Передрукувати») and testing («Готово», «Брак», the reason and the stage) are driven by buttons: a mouse each, or touch monitors for those two tables.
- **One USB keyboard for the brigadier**, for the unlock after a reboot, a new instance or a password rotation.
- **A way for a worker to type digits at every station**, for «Увійти паролем». The table PIN is a payroll number and 4–6 digits typed at the station, by the worker, every day, since the 23:50 close ends every seat. Welding and soldering run on the scanner alone, and a scanner cannot type them, so without a keyboard, a numeric keypad or a touch monitor at those tables the PIN is usable only where the brigadier's keyboard happens to be.

## The assembly printer on the assembly PC

**The server's USB is not where it goes.** The owner refused that on 17.09.2026, in capitals: the
printer belongs on the PC of the people who print, not on a machine in another room. The cable
from the bench to the server is withdrawn with it, and so is the active repeater that distance
would have needed — the assembly PC stands at the bench, so the cable is the printer's own two
metres.

- **A Godex on the assembly PC's USB**, and a small program beside it — the print agent
  (`Backend/station_agent/agent.py`). It polls the server over https, is handed one label at a
  time, writes it to the device and says whether paper came out. The server never dials into the
  station. How the two halves talk, what they refuse and what is recorded is in `docs/printing.md`,
  «The printer on the table's own PC»; installing it is `scripts/station-agent/install.md`.
- **Nothing on the server changes.** Its `/dev` bind mount, its device-cgroup rule and the three
  udev lines already in `/etc/udev/rules.d/99-godex.rules` are untouched. The proposed fourth line
  there, for an assembly Godex on the server, is withdrawn.
- **One udev line on the station** instead — `scripts/station-agent/99-godex.rules`, keyed on that
  printer's USB serial, so the node has a stable name and the group the agent runs in can open it.
  The install page has the commands.
- **The card is made in the panel first**, on «Принтери» → «Принтери столів»: pick the assembly
  table, pick the roll, and the panel creates the printer, its agent row and the table's pointer at
  it, then shows a one-time enrolment code that is typed once on the station. Until the agent
  enrols, the card reads «очікує реєстрації» and a print run is refused with that sentence — no
  serial is minted.
- **Run the `unit_qr` diagnostic on this machine**, through its agent, before the first real run:
  the render verdict is per machine (`docs/printing.md`, «Running the diagnostic»).

## Rollout, week 0

Before any worker binds a table (plan, «З-10»):

1. Migrations on staging, then production, with the `down` rehearsed (`docs/staging.md`).
2. Printers on `MOCK` on staging; the real ones only on the plant.
3. One `workplaces` row per pilot station, the QR sheet printed, laminated and on the tables.
4. **The per-address rate buckets raised for the pilot day**, while the hairpin is still there: every phone and tablet in the plant arrives from one address, so `production_bind` (30 per 10 min), `station_login` (10 per 10 min) and `station_badge` (30 per 10 min — every badge seat at every table) are one plant-wide ceiling, not a per-person one. `RATE_LIMIT_PRODUCTION_BIND=300`, `RATE_LIMIT_STATION_LOGIN=100` and `RATE_LIMIT_STATION_BADGE=300` in `.env` for the day. `station_login_number` counts by payroll number, not by address, and stays where it is — it is the guard against guessing one person's PIN. Note that an `.env` change recreates db, backend and bot: about 13 s with the database down, so it rides a deploy window, not a shift.
5. The split DNS — `dnsmasq` on the server, `docs/network-pilot.md` «Split DNS on the server». `COOKIE_SECURE=true` and the move to the https name are **already done** — the wall tablets weeks ago, station-solder-1 on 18.09.2026 — because a `Secure` cookie is not stored over plain http and anything left on `http://192.168.0.109` asks for the password for ever. What split DNS still adds: the name resolves to `192.168.0.109` inside the plant, the hairpin disappears, the per-address rate buckets stop being shared, and `95.46.73.84/32` can come out of `FACTORY_LAN_CIDRS`.
6. Each station installed and passing the acceptance in `scripts/station-kiosk/install.md`: the kiosk cookie survives a Chromium restart and a reboot; and, at assembly, the print agent installed and enrolled (`scripts/station-agent/install.md`), its card reading «на зв'язку · принтер видно», «Тестовий друк» printing on it.
7. On staging: the 23:50 `close_open_bindings` job observed once, and a kiosk-password rotation showing «Пароль планшета змінено. Попросіть бригадира ввести новий.» on every station.
8. A `unit_qr` printed at assembly, scanned once on its filled holder at the assembly bench, and read by every scanner at bench distance. **The exit from week 0: a serial printed at assembly is scanned at the bench and then scans clean at welding.** Before that bench scan welding refuses it by design — that refusal is «П-1» working, not a fault.

Weeks 1–2 are the dual run, and how it ends is in `docs/shifts-and-exports.md`, «Two books during the pilot». The verdict is on the screen: «Звірка» → «Вихід із подвійного обліку» turns green after five working days in a row that pass both numbers («З-10»).
