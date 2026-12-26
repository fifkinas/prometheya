# Production stations: the wall PCs, the scanners, the pilot

Batch «З» (11.09.2026) puts a PC with a monitor and a barcode scanner at each production table. The PC itself is signed in as nobody. It records what the scanner reads, credits the work to whoever has taken that table (with their phone at the table's QR, or with the table PIN on the station itself), and prints the pack labels at assembly. This document covers setting a station up, the rules for running one, and what to do when it refuses. The install itself is in `scripts/station-kiosk/install.md`; the label and the printer are in `docs/printing.md`; the two books that run side by side during the pilot are in `docs/shifts-and-exports.md`.

## What a station is

- **A page, `/station/<code>`** (`features/stations/StationApp.tsx`), one per table. `<code>` is the table's `workplaces.code`. It is an unattended route (`App/unattendedRoutes.ts`): no session gate, no password-change curtain, no «Сесію завершено» redirect — nobody is standing there to answer one.
- **Its only credential is the kiosk cookie** (`kiosk_token`), set by the lock card's `POST /api/v1/auth/kiosk-unlock` and good for a year (`KIOSK_SESSION_EXPIRE_MINUTES`, 525 600). A 401 from `GET /station/<code>` is the lock, and the page puts the unlock card (`features/stations/KioskUnlockScreen.tsx`, born on the wall kiosk `/tablet`, which was retired on 11.11.2026, «СК-9b») under the gate's own sentence. Nothing about the lock is stored in the browser: only the server knows whether the cookie is still good. The table PIN login (`POST /api/v1/auth/station-login`, «Taking a table without a phone» below) sits behind the same gate and the same cookie.
- **Every station route passes the STATION gate** (`api/routers/production.py`, `station_gate`): the request comes from the factory LAN (`connection_on_factory_lan`) **and** carries a valid kiosk cookie. Both are asked on every request, so a rotated password stops a station at its next poll, not at its next reboot. The three sentences live in `core/netpolicy.py` (`STATION_*`); the WebSocket's `station:<code>` topic asks the same question at its handshake and imports the same constants.
- **The work is credited to whoever holds the table at that moment.** A worker binds themselves by scanning the table's laminated QR with their own phone (`/w/<code>`, below), by scanning their badge on the station's own scanner («Т-1», below) or, with no phone and no badge, by typing a payroll number and the table PIN at the station (below). A scan at a free table is still recorded, credited to nobody, and the station says «Стіл не закріплений — виробіток нікому не зараховано. Відскануйте QR зі столу своїм телефоном.» The header says «Стіл вільний» all the time the table is free, in the warning colour, beside «Увійти паролем»; the ways to sit down are in the work area under the table's code (`StationHeader.tsx`, `StationLoginQrCard.tsx`). At **23:50** the scheduler releases every open binding (`close_open_bindings`, release reason `shift_end`), so a worker who went home bound is not credited tomorrow morning for whoever scans at their table before they bind again.
- **Five kinds of table** (`workplaces.station_kind`; the fifth, `packing`, since «ЗВ-3»):
  - `assembly` — picks the article and the number of labels (1–200), mints the serials and prints one `unit_qr` label per pack; then, once a label is on a filled holder, a scan at this table is what makes that pack «зібрано» («П-1», 20.09.2026). Until that scan the serial exists and nothing is built, so the bench needs a scanner like every other scanning table.
  - `welding`, `soldering` — a scan records the stage. The order is enforced: soldering refuses a pack that was not welded, and both refuse a serial nobody scanned at the assembly bench — «Цей номер ще не зібрано: етикетку надруковано, але на столі збирання її не сканували.» **Since «ЗВ-0a» (13.11.2026) the chain is the ticked stages'.** «Етапи зі сканером» ticks the stages packs are scanned at — **since «ЗВ-5» (06.12.2026) each order's own**, set in the order's form (`docs/orders.md` «The scan stages are the order's own»; the plant card on «Виробництво → Столи» is gone; since «ЗВ-5c» (10.12.2026) so are `PUT /production/route` and the `production_settings.scan_*` columns). A scan is judged by the ticks of the pack's order, read inside the scan's transaction (`services/order_route.unit_route`), so one table judges packs of two orders each by its own; a pack printed without an order follows the whole line, packing not required. A table requires the highest ticked stage below its own (`core/route.Route.required`); with nothing ticked below it, it takes a pack as it comes, a printed one included. An unticked stage still scans and is required by nobody. The refusal names the stage that is missing — «ще не зібрано» while assembly is ticked, else «ще не зварений» or «ще не пройшов паяння» for the ticked stage below. A pack already past the table, with no scan of its own there, is told «Цей виріб уже пройшов далі — зараз він «{stage}».» (`PASSED_ON`), not the double-scan sentence. With all four ticked nothing changed: `tests/test_route_next_stage.py` compares `_next_stage` with its frozen copy over 96 cases (8 stages × 4 kinds × 3 verdicts).
  - `testing` («ВТК») — **the scan is «Готово»** («СК-15», owner 29.10.2026, plan P-25): a scan at a ВТК table records the ok verdict at once (`POST /production/test-result`, `verdict: ok`), with no tap after it. Until «ЗВ-3» the packer sat here and scanned each pack before boxing it — a plant without a packing table still may; a tester tests first and scans after the decision, so in both trades the scan comes once the pack is judged. One behaviour for every ВТК table, no per-table switch. **«Брак» is pressed first** and the next scan takes it, the КЯ-1 order of every other table: «Брак» opens the reasons and «Де виявлено» («ВТК» chosen), neither required, a tap on them writes nothing, and the next scan is recorded as the defect (`verdict: defect`) and closes the dialog. The chain rule stands: a pack not yet soldered is refused with «Цей виріб ще не пройшов паяння — відправте його на ділянку паяння.» and nothing is written. A wrong «Готово» is undone at the same table — «Брак», then the same pack: the server takes a defect verdict on a `ready` pack (`_next_stage`), and after ВТК only ВТК or the panel sets a defect (В-41). The flash and the tile are the other stations': green when the verdict was recorded (the defect verdict included — the tile then reads «ВТК: брак»), red when refused. A double beep inside 1.5 s is dropped by the scanner hook; a second scan of the same pack later is a second «Готово» event. A pack that is already ready is accepted here as a second check; welding and soldering refuse it. **The pilot has no testing station** (owner, 17.09.2026): the three mini-PCs stand at assembly, welding and soldering, so packs stop at «спаяно», the «готово» count (the tile on `/tv` until that page was retired, 11.11.2026, «Р-27b»; «Огляд» now) reads 0 for the whole pilot, and the combo scanner bought for this table waits with it. **«Готово» means tested, and nothing else writes it** («П-3», owner 19.09.2026, verified 26.09.2026): a pack becomes ready only by «Готово» at a testing table — no scan at assembly, welding or soldering, no rework, scrap, discard or desk defect puts it there — and `tests/test_ready_only_by_testing_verdict.py` holds the stage machine and every writer to that. The heat-shrink tunnel is not a scan point; packing is one since «ЗВ-3» (next line).
  - `packing` («Пакування», «ЗВ-3», 15.11.2026, P-91 §3 and P-127 §1, card В-116) — a scan records the unit stage `packed` (event `packed`) and nothing else: **no label, no norm, no clock, no premium credit** — the packer's scans are listed on their scans page and counted by no money, tempo or productivity read (`norms_service.STAGE_TASK`, `core/tempo.FAMILY_OF_STAGE`, `core/credit.CREDIT_STAGES` and `productivity.WORK_STAGES` leave `packed` out, one test each in `tests/test_packing_stage.py`). The table requires `Route.required("packing")`: «ВТК» whenever ВТК is ticked, and on the full route too, so an unchecked pack is refused with «Цей виріб ще не пройшов ВТК — спершу ВТК, потім пакування.» (`NOT_TESTED`, a chain refusal a queued scan waits on); with packing ticked alone it takes any live pack. A packed pack scanned again at packing is the same pass; at «ВТК» it is checked again and goes back to `ready`/`defect`; a work table sends it the past-the-table sentence. There is no defect verdict at packing — «На столі пакування брак не записують — віднесіть виріб на стіл ВТК, там його перевірять.» (`NO_DEFECT_AT_PACKING`) — and the screen has no «Брак» button. **«Етапи зі сканером» has a fifth tick «Пакування»** (on the order since «ЗВ-5»), off by default; ticked, packing is `Route.last` and readiness, the percent, the date, the shipment cap and the first-scan write-off follow it; unticked, packing still scans and «Упаковано» is only a number. The kiosk (`features/stations/PackingStation.tsx`) is the welding screen less «Брак»: the table's login code, the scan tile, «Упаковано на цьому столі сьогодні»; the norm ring and the clock are absent because the server sends `day: null` and `norm_clock: null` for a packing table — hidden by kind, never by a flag. A table in the hall's zone «p» is created as `packing`.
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

**What `COOKIE_SECURE=true` over plain http looks like on the floor, so it is recognised.** The kiosk cookie carries the `Secure` flag whenever `COOKIE_SECURE=true` (`KIOSK_COOKIE_PARAMS` in `core/security.py`), and a browser does not store a `Secure` cookie that arrives over plain http. The unlock **succeeds** - the password is right and the server answers 200 - and the very next request goes out with no cookie, so the screen returns to «Стіл заблоковано. Введіть пароль планшета.» Every time, on every station, however many times the password is typed correctly, and with nothing on screen to say why. It was found on station-solder-1 on 18.09.2026 in the server's own log, not on the monitor: `docker logs prometheya_frontend | grep <station address>` shows `POST /api/v1/auth/kiosk-unlock` answering 200 and the `GET /api/v1/production/station/<code>` on the next line answering 401. Which value the plant runs is read from the repository's GitHub Variables, not from this file: `deploy.yml` defaults it to `false`, `docs/https-runbook.md` step 4 switches it to `true`. https to the bare IP is not the repair - the certificate names `svarog.net.ua`.

### The touch monitor at a1_0 lagged and missed taps (28.10.2026)

The owner, about the assembly table's touch monitor (station-1): the touch lagged and did not always register a press. A read-only look at the PC the same evening found three facts, and none of them was the PC's load:

- **One controller, three input nodes.** The eGalax `0eef:0001` has one HID interface carrying a touch-screen collection and a mouse-emulation collection; `usbhid` (with the kernel's `HID_QUIRK_MULTI_INPUT` for it) makes a touchscreen node, a mouse node and a pen-like node from it.
- **Mouse and touch both reached X.** Xorg rejected the pen node and took the other two — `type: MOUSE` and `type: TOUCHSCREEN` — so every finger arrived twice, and Chromium cancels a touch gesture when a mouse event lands inside it.
- **The native driver was there, unbound.** `usbtouchscreen` was loaded and used by nothing, because `usbhid` claims a HID-class interface first — and `usbtouchscreen`'s own id table ignores this VID:PID on a HID interface, so a plain bind is refused.

The repair is `sudo touch-egalax` at the table, proved by a tap test: the native driver first, a udev rule hiding the mouse node when that does not count the taps. The evidence, the two routes, calibration and `--revert` are in `scripts/station-kiosk/install.md` §7d.

## The table tablet («Т»)

The owner's decision of 27.09.2026: the final table is a tablet, not a PC with a monitor,
a keyboard and a mouse. An Android tablet in a locked metal box on a mount runs the
table's own page in Fully Kiosk Browser (one start address on every tablet, and the site
says which table, «СК-38» below); the person reads it and works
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
  seat with no scan for the idle threshold, counted inside the shift and outside the
  breaks since «АВ-2» (below, «The silent table»).
- **Sparks, flux, dust.** A tempered-glass protector on every screen from day one (spatter
  pits the protector, not the screen), the box closing the back, the edges and the port,
  the box mounted outside the spark cone and away from the welding hand, the weekly wipe
  with isopropyl alcohol. A polycarbonate lid only where a protector shows pits within a
  month.
- **The install and the acceptance** — the device-owner command, Fully's settings and
  which of them is load-bearing (the start URL is the one constant
  `https://svarog.net.ua/station` on every tablet, «СК-38»; the web profile that holds the one-year kiosk cookie is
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
  (стіл «…») не на зв'язку з HH:MM» — and the next beat clears it. A silence that began
  on an earlier day carries the date, «з 01.11 о 10:15», on a PC and a tablet alike: the
  watch sleeps on Sunday and overnight, so its first minute of a morning reports the past
  (`station_watch.silent_since`, the owner 02.11.2026).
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

### A tablet gets its table from the site («СК-38», on dev 05.11.2026)

The owner, 04.11.2026 (plan P-62): typing a code into Fully on every tablet is a mistake
waiting to happen, and moving a tablet meant walking to it with the exit PIN. So the link
no longer says where a tablet stands.

- **The start address is one constant:** `https://svarog.net.ua/station`, the same on every
  tablet, and the imported Fully settings carry it. Nothing is typed per tablet.
- **The bare address asks.** A tablet on `/station` beats `POST /production/station/tablet-beat`
  (the station gate, the tablet beat's own rate; `useTabletHome`), and the answer carries its
  name, its commands and `bound`, the table its kiosk cookie is bound to (`kiosk_table`). A
  bound tablet writes its homed code and opens the table. An unbound one says «Планшет «X» ще
  не закріплений за столом — закріпіть його на «Пристрої → Планшети»» and keeps beating, so
  its row is on «Пристрої» and a move can reach it. No cookie: the lock card, and the cookie
  the password buys is unbound. The server's word beats the homed code; the code is used only
  when nobody has answered since the page loaded, so a tablet rebooted in an outage still
  reaches its table and a Wi-Fi blip does not walk an unbound one to a table typed long ago.
  A PC's bare `/station` is untouched: it still goes to its homed code or waits for a sticker.
- **«Поставити на стіл…» / «Перенести на стіл…»** on the tablet's row
  (`POST /devices/tablets/{id}/move`, `device_admin.move_tablet`, the same right and rate as
  the two acts). The third kind in the command box, `move_table {to_code}`, rides the next
  beat's answer: at once for a seated tablet through `tablet_command_waiting`, within a minute
  for an unbound one, which reads no station view. The beat that hands it over re-mints the
  kiosk cookie bound to the new table, as `pc_beat` does since «СК-28»; the page answers, writes
  its homed code and navigates.
- **The refusals are the PC page's** (`_refuse_move`, one rule with the tablet's words): an
  occupied target, a table the tablet leaves while somebody holds it, a switched-off table,
  a tablet off the line. «Off the line» is `TABLET_ONLINE_WITHIN_SECONDS` (150), the moment the
  row stops reading «на зв'язку», which is inside the block's three minutes. Its own table is
  refused too, and a second command while one is on its way is `TABLET_BUSY`.
- **The addressee stands («СК-29»).** The row prints the kiosk identity a tablet last beat under
  and the page prints it in its corner; a press names it, and a different one is refused and
  the row reloaded. A command in the box goes only to that identity: another cookie beating
  under the same device id gets nothing and the move stays. The identity is kept in memory
  like the box itself, so after a restart the row offers no identity until the next beat, and
  a press in between is refused as a stale page. There is no schema: no migration.
- **The journal has two lines.** The press, under who pressed: «Надіслав планшет «X» (стіл «A»)
  на стіл «B»». The landing, when the page answers: «Планшет «X» переставлено зі столу «A» на
  стіл «B»», or «Планшет «X» поставлено на стіл «B»» from no table.
- **An old start URL keeps working.** `/station/<code>` on a tablet nobody moved runs exactly
  as it did and needs no visit. A move through the site notes the table it left
  (`station.moved_off`, `recordTabletMove`), so a tablet whose Fully still names that table
  goes to the bare address at its next boot instead of walking back to it. The note clears when
  the tablet is moved back. `fully.setStartUrl` is not used: Fully's own setting stays as typed.
- **Who sits there is unchanged:** the zone's posts and the day plan already say it.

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

### Lost connections, device by device («ЗС-1a»)

The question is whether a table's Wi-Fi is good enough or the table needs a cable. What was
there could not answer it: `scan_replay.record_contact` notes that a TABLE was silent, for
72 hours, so a living tablet hid a dead PC beside it, a table that never beat read as «без
обривів», and no silence had a cause. `services/contact_losses.py` keeps both halves for
good; no screen reads them yet («ЗС-2»).

- **One row a device, day and table** (`station_contact_days`): how many beats came, the
  first and the last. Only a device with a row was on contact that day. A tablet on the bare
  `/station` with no table has a row under the code `''`.
- **One row a silence** (`station_contact_losses`, `source` 'server'): a beat more than
  150 s after the device's previous one, two missed beats and half a beat of patience. It
  carries the table where the silence BEGAN: a tablet carried to another bench overnight
  charges the bench it left, and one that began at no table is nobody's loss. Beside it: a
  tablet's charge, «на зарядці» and screen at both ends, and `backend_started_inside`.
- **The cause is what the server can know.** `dark`: the tablets' screen plan
  (`tablet_screen`) kept the tablet dark all that time. The two ends of such a night are
  beats of a lit tablet, up to a minute before «Вимикати о» and after «Вмикати о», so a lit
  piece of up to 150 s is let through; a manual «вимкнути всі» counts from the last change of
  the plan (the press, or hours saved after it). A tablet in a bare browser cannot be darkened
  and never reads `dark`. Everything else is `unknown`: a dead network and a tablet switched
  off look the same from here. **Never read `unknown` as «мережа»**; only the page can say
  that («ЗС-1b»). A PC has no screen plan, so its nights are `unknown`.
- **After the beat, never inside it.** The beat's service commits, the route hands the beat
  to `contact_losses.record` on the same session, and a failure there is a rollback and one
  `[CONTACT]` warning; the page is answered as ever. A held row is given up after 3 s, and
  that beat is written before the device's next one (kept in memory, sixty beats a device), so
  up to an hour of failed records neither reads as a silence nor hides one; a restart of the
  backend forgets them. A beat the schema refuses is dropped alone. One device's beats are
  written by one request at a time: two windows of one PC share its id.
- **The server's clock is taken at its word.** Set back, it hides a device's silences until it
  passes that device's last beat again. Ahead by a day or more, for one beat, it leaves a day
  row in the future and a silence that ends there. The next beat looks no further than its own
  day, so the silences go on being written; whoever reads the two tables must stop at today too.
- **A PC page's id is its own**, minted again by a page whose storage fails and free to any
  caller on the LAN. An id not seen for 30 days gets a row only while fewer than 300 PC ids
  have one; over that the beat is answered, nothing is written, and the log says so once a day.
- **A PC that lost its table** (it was renamed, retired or the page forgot it) shows a page
  with no table, and nothing vouches for that page's id. Its beat moves the last beat of the
  row the PC already has TODAY, from the same address, and does nothing else. Two effects:
  a PC still unseated the next day gets, once somebody seats it, one `unknown` loss on its OLD
  table from that day's last beat, though the page was beating; and a silence that ends at
  such a page is not written at all.
- **How to read it until the screen exists**, on the plant, inside `BEGIN READ ONLY`:

```sql
SELECT workplace_code, device_kind, left(device_id, 8) AS device,
       started_at AT TIME ZONE 'Europe/Kyiv' AS began,
       ended_at - started_at AS lasted, cause, backend_started_inside,
       battery_before, plugged_before
FROM station_contact_losses
WHERE started_at > now() - interval '7 days' AND cause <> 'dark'
ORDER BY workplace_code, started_at;
```

  Nights of a PC, hours outside the shift and the days a PC stood without a table are in it;
  the shift's window is «ЗС-2»'s work.

### The tablet's own shell («Т-14»)

The owner, 16.11.2026: «без фули мы не можем? Fully мы можем самим написать? потому что это 50000 на 100 мест». Fully PLUS is
8,90 € a tablet, ≈ ₴49 600 for 110 (`docs/hardware-100.md`); the shell is ours instead (plan
P-144, card В-120 «a»). Fully stays the fallback until the pilot has spoken: seven working
days on one table beside a Fully tablet. Built as «Т-14a» on 16.11.2026 and changed by its
second pass «Т-14a-2» (P-154 block D, 17.11.2026) — **no tablet has run it yet**; the bench
«Т-14b» is the first.

- **What it is.** `kiosk-android/`, Kotlin, package `ua.net.svarog.kiosk`, «Прометея: стіл»,
  minSdk 28, target 34, one activity, `androidx.webkit` and nothing else. The pure logic —
  the plan clock, the message codec, the PIN door, the scanner test and its counters, the
  origin check and the load gate, the update offer, the restriction list, the floors, the
  Wi-Fi card's state machine, the corner's seven taps and the orders client — is the plain-Kotlin module
  `kiosk-android/core`, tested on the JVM with no Android. The CI job is
  `.github/workflows/kiosk-android.yml` (`docs/ci.md`).
- **The lock is Android's own.** The app is the Device Owner (`.AdminReceiver`), the lock-task
  package (no home, recents, notifications or power menu inside it) and the persistent HOME;
  keyguard and status bar off; system updates only 22:00–05:00. The lock-task allowlist is
  the shell alone, always — no Settings package ever joins it.
- **The location permission, for one id** («Т-17a», P-234, version 1.1.0). Android gives an app
  the id of the Wi-Fi access point only with `ACCESS_FINE_LOCATION`, with the tablet's location
  switched on and with the app in front of a lit screen. So the Device Owner grants it to itself
  (fine and coarse, never the background one), switches location on (`setLocationEnabled`) and
  shuts its settings (`DISALLOW_CONFIG_LOCATION`), all of it from Android 11. **Satellite location
  stays refused**: the shell calls no location service at all and a test reads the sources for one
  (`NoLocationServiceTest`), and the page's own geolocation stays off in the WebView. Whether the
  owner may grant it is decided by the enrolment (`canAdminGrantSensorsPermissions`, Android 12+):
  a refused grant throws nothing, so `ap.grant` says what is really held. **Nobody else is told**:
  our readings go to our server only. Every phone in the hall whose Google switch «Точність
  геолокації» is on already sends the same ids to Google; what holds is that the tablets are not set
  up to send them, by a hand step of the cable route on `/planshet`. A tablet set up by QR, or one
  that got 1.1.0 over 1.0.0 at night, has no such step: there the switch can be reached only in
  door 1's ten minutes.
- **One restriction list, always on** (P-154 D1.2, `core/Restrictions.kt`). Not «for the
  window»: a restriction lifted and set again is one a crash leaves lifted. `DISALLOW_SAFE_BOOT`,
  `_ADD_USER`, `_MOUNT_PHYSICAL_MEDIA`, `_USB_FILE_TRANSFER`, `_INSTALL_UNKNOWN_SOURCES`,
  `_FACTORY_RESET`, `_NETWORK_RESET`, `_CONFIG_DATE_TIME`, `_MODIFY_ACCOUNTS`,
  `_CONFIG_CREDENTIALS`, `_APPS_CONTROL`, `_CONFIG_VPN`, `_SYSTEM_ERROR_DIALOGS`,
  `_CREATE_WINDOWS`; `_CONFIG_PRIVATE_DNS` from Android 10; `_CONFIG_LOCATION` from Android 11, the
  one exception, lifted for door 1's window and set again at its end; `_DEBUGGING_FEATURES` in a release
  build (a debug build clears it, so the bench keeps adb). Beside the list: no accessibility
  service but the system's own (`setPermittedAccessibilityServices(admin, [])`) and the
  clock from the network (`setAutoTimeEnabled` on 11+, `setAutoTimeRequired` below).
  `Policies.apply` sets exactly the list and `Doors.retire` lifts exactly it. **Never** in it,
  and a test says so: `_INSTALL_APPS` (it would stop the shell's own update), `_ADJUST_VOLUME`
  (it mutes the scan tone), `_CONFIG_WIFI` and `_CONFIG_BLUETOOTH` (door 1 exists for them),
  `_CHANGE_WIFI_STATE`, `_ADD_WIFI_CONFIG`. The app's unit test holds each string equal to its
  `UserManager` constant.
- **A screen lock nobody may keep** (P-154 D1.3). Door 1 leads into Settings, and no
  restriction stops a hand setting a PIN there, which would strand the tablet at its next
  reboot. At the first start as the owner the shell makes a reset token (32 random bytes, in
  the app's device-protected storage only, so it is readable before the first unlock); when a
  door closes, at every start and on a locked boot (`BootReceiver` is direct-boot aware and
  answers `LOCKED_BOOT_COMPLETED` with this alone, touching no credential-encrypted storage) a
  secure lock is cleared with `resetPasswordWithToken(admin, "", token, 0)` and the keyguard disabled again.
  `info.screen_lock` says what the last check found: `none`, `cleared` (with
  `screen_lock_cleared_at`) or `stuck` (no token yet, or Android refused). `ProvisioningActivity` answers `GET_PROVISIONING_MODE` (fully
  managed) and `ADMIN_POLICY_COMPLIANCE`, without which QR provisioning fails on Android 12+.
- **The page, and the gate on the load** (P-154 D2.4). One WebView on `<origin>/station`. The
  origin is a build field: `https://svarog.net.ua` in a release build, always, and in a debug
  build unless `-PkioskOrigin=https://…` names another for a staging run. A main-frame
  document may load only if it is ours **and at `/station` or below** (`Origin.mayLoad`, a pure
  function with a table of cases): the same origin serves the vault's web app, uploaded files
  and `/panel`, and none of them ever runs inside a kiosk, so none can reach the bridge. The
  gate is asked in `shouldInterceptRequest` for every main-frame request whatever its method
  (a refusal gets an empty 403 and the page goes back to `/station`), in
  `shouldOverrideUrlLoading` (a link or a redirect; refused, never handed to a browser or an
  `intent:`) and in `onPageStarted` (the backstop). A sub-frame stays on the origin by the same
  hook and by the site's CSP (`default-src 'self'`). Https only, system CAs only, no cleartext; cookies and storage persist (the kiosk cookie
  outlives an update of the app); media without a gesture; no camera or microphone permission in the
  manifest at all, and the location one never reaches the page; `textZoom` 100; landscape; Safe Browsing and the
  WebView's metrics off; the user agent ends with ` PrometheyaKiosk/<version>`. A scanner
  plugged in is a keyboard: the activity takes that configuration change instead of
  recreating itself and reloading the page.
- **When things go wrong.** A failed main-frame load (a network error, an SSL error, a 5xx
  such as a deploy's 502) draws the native card «Немає зв'язку із сервером» with «Пробую ще
  раз о HH:MM:SS», retrying after 5 s, 15 s, then every 60 s; a tap on that line retries now.
  **After one good load a lost server is no failed load**: the site's own service worker answers
  `/station` from its cache, so the page comes up, says itself that it has no connection, and this
  card is not drawn (A13-1, 24.12.2026). The card is for a tablet that never loaded the page and for
  a broken certificate; the way to the Wi-Fi card is the corner (door 2 below).
  A renderer that dies is rebuilt. Five minutes without `alive` reload the page — armed only
  once the page has ever sent `alive`, so today's page, which does not know the shell, is
  never reloaded by it. The same 30-second watchdog relocks a door past its window and a
  tablet that is out of the lock task with no door open. The app is HOME: a crash or a
  reboot comes back to it. After a crash Android shows what is left on the home screen, and once
  door 1 was used that is the launcher; so the keep-alive service, which Android starts again by
  itself a second or two later, opens the shell's screen (`KeepAliveService`, 24.12.2026). A shell that
  crashes twice within a minute is not started again by Android (its own rule, not tried here): then
  the Home button or a restart brings it back.
- **The focus rule** (P-150 D1). The WebView takes the focus after every resume, every window
  focus and after the card closes, and a key that arrives while it is unfocused gives it the
  focus first.

**The bridge.** The WebView injects `window.PrometheyaKiosk` into frames of the one origin
only (`WebViewCompat.addWebMessageListener`, the allowed-origin rule set to the build's
origin); the shell also drops a message from a sub-frame. Which documents exist at all is the
load gate's question above, not the listener's. The page posts a JSON string and reads the
answer from `PrometheyaKiosk.onmessage` (`event.data`, a JSON string):

    PrometheyaKiosk.postMessage(JSON.stringify({ id: 'b17', call: 'info', args: {} }))
    // → {"id":"b17","ok":true,"value":{…}}  or  {"id":"b17","ok":false,"error":"unknown_call"}

`id` is a string of 1–64 characters or an integer, echoed back. Every request gets exactly
one answer; error words: `malformed`, `unknown_call`, `bad_args`, `not_device_owner`,
`unsupported`, `too_soon`, `failed`. The reply channel is renewed by each message, so **the page says
`hello` on every load** — nothing documents it across a navigation.

| Call | Args | Does / answers |
|---|---|---|
| `hello` | — | the `info` object, its scanner counters untouched |
| `info` | — | `carrier: "prometheya"`, `app` («Прометея 1.1.0»), `version`, `version_code`, `debug`, `device_id` (32 hex, made once and kept by the app, so the tablet keeps its row on «Пристрої» across updates), `model`, `manufacturer`, `android`, `sdk`, `charge` (0–100), `cable`, `plugged` (`none`/`ac`/`usb`/`wireless`), `battery_status` (`charging`/`full`/`not_charging`/`discharging`, null when Android says none of them: a cable that is in does not mean a battery that is charging), `ap` (the access point, below), `screen: {on, want, until, width, height}`, `device_owner`, `locked`, `unlocked_until` (the open door's end, wall time, for display), `door` (`site`/null), `screen_lock` (`none`/`cleared`/`stuck`), `screen_lock_cleared_at`, `scanner: {present, name, lost_at, returned_at, losses, absent_ms}`, `usb_pulse` (`supported`/`unsupported`), `update`. **Each `info` takes the two counters** (`losses`, `absent_ms` — since the previous read) and starts them again; a beat that fails hands them to the next, as with the wedge bursts |
| `reload` | — | answers, then loads `<origin>/station` |
| `reboot` | — | answers, then reboots (Device Owner only, else `not_device_owner`); `too_soon` within ten minutes of the previous one the page ordered, a floor kept across the reboot (P-154 D2.5) |
| `setScreenPlan` | `{screen, usb?, shell_mark?}` | keeps each part it can use (a missing or malformed part leaves the last one), flips the screen now, arms the next alarm; a `pin` or `shell` still sent is ignored. Answers `{screen: {want, until}, accepted: {screen, usb, shell_mark, pin: false, shell: false}}` |
| `alive` | `{seated?: bool}` | the page's «I am alive»; `seated` says whether a worker sits at the table (an update waits for `false` or a dark screen) |
| `usbPulse` | — | USB data signaling off for 2 s, then on, where `canUsbDataSignalingBeDisabled()` (API 31+, Device Owner); else `unsupported`; `too_soon` within a minute of the last one (P-154 D2.5). Only on the site's command (P-150 D5) |

**`ap`, the access point** («Т-17a», `core/WifiPlace.kt`, `AccessPoint.kt`). One object on two roads:
in `info`, which the page copies onto both beats, and in the shell's own request below, which works
under a dead page too. The key is always sent; the value is null until the first reading and on a
tablet the shell does not own:

    {"state": "ok", "via": "callback", "id": "9c:53:22:0a:1b:2c", "rssi": -51, "freq": 5180,
     "age": 4, "grant": true, "can_grant": true, "loc_on": true}

- `state`: `ok` (an id in lower case); `refused` (Android gave the placeholder `02:00:00:00:00:00`
  or refused the call); `no_wifi` (by the connection, never by the id); `unsupported` (below
  Android 11).
- **One gate**: the shell reads only while the screen is lit and its activity is in front. Outside
  that Android refuses the id, and a refusal would wipe the place the tablet is known to stand at,
  so the kept reading goes out with its growing `age` (whole seconds). Inside it an `ok` younger
  than 90 s is not replaced by a `refused` either.
- `via` is the way that **first** saw this answer: `callback` (Android's notice of a changed
  network, Android 12+) or `read` (the shell's own question at every `info` and every request of its
  own). The question comes with each beat and would always be the newer, so the same answer keeps the
  old word; the bench reads from it which way sees a move between two units.
- `grant` is the permission as held now, `can_grant` whether the enrolment lets the owner grant it
  (null below Android 12), `loc_on` the tablet's location switch.
- **The server** takes `ap` and `battery_status` in any shape, stores neither and answers as before:
  «Т-17b» is their reader. Until then `services/tablet_shell.note_access_point` writes one info line
  when a tablet's (`state`, `via`, `id`, `grant`, `loc_on`) or its `battery_status` differs from the
  last this process saw for it («[ПРИСТРОЇ] tablet … access point: … battery_status=…»), never one per
  beat. A place gone (`access point: none`) or back and a kept one that passes an hour (`age`) are
  changes too, so a night can be read from the log. A failed deploy prints the backend's last 80
  lines without these (`deploy.yml`). «Т-17b» removes the line.

`unlock` and `retire` left the codec in «Т-14a-2» (P-154 D2.1): any other call, those two
included, is `unknown_call`.

The shell also pushes, unasked, `{"event":"scanner","present":false,"at":"…"}` at every
change of the scanner's presence. The parts of `setScreenPlan`:

- `screen` — the beat's `{want, until, by_schedule, on_at, off_at, weekdays, server_now}`
  (P-143 D3). `want` is `"on"`/`"off"`, the times `HH:MM`, `until` and `server_now` ISO 8601
  with an offset, `weekdays` a bitmask with **bit 0 = Monday … bit 6 = Sunday** (Mon–Sat =
  63). `want` holds until `until`; past it (or with `until: null`, never — it holds until the
  next plan) the schedule decides in Kyiv time; the shell corrects for the difference between
  `server_now` and its own clock. No plan ever received means «on», as Fully's «keep screen
  on». A scan or a touch lights a dark screen for 30 minutes after the last one (P-143 D5).
  `kiosk-android/core/.../ScreenClock.kt` and its tests are the table of moments the
  server's `services/tablet_screen.py` must agree with.
- `usb` — `{ignore: ['vvvv:pppp', …]}`: a hub that shows up as a keyboard itself (P-150 D1).
- `shell_mark` — 1–64 of `A–Z a–z 0–9 . _ : -`, the server's word that the shell's orders
  changed. A mark the shell has not served makes it ask its own route (below), not oftener
  than once in 20 s. The mark carries nothing itself.

**What a page can and cannot ask** (P-154 D2.6, said plainly). A script injected into the
station page can still do everything the page can (scans included): a reload, a reboot every
ten minutes, a USB pulse a minute, a wrong screen plan until the next beat. It **can no longer**
open the tablet, retire it, replace its PIN or feed it an update offer: those come only by the
shell's own request.

**The shell's own orders route** (P-154 D2.2, `core/ShellOrders.kt`, `Orders.kt`). The shell
asks `POST <origin>/api/v1/production/station/tablet-shell` itself, with the body
`{"device_id": "…", "ap": {…} | null}` and the kiosk cookie the WebView holds (read from `CookieManager`, so an
HttpOnly cookie counts). System trust only, no redirect followed, an answer of at most 64 KB
and of type JSON — anything else is refused and the last state kept. The answer, bare or in
the site's `{"status": "success", "data": …}`:

    {"commands": [{"id": "c41", "kind": "open_tablet", "minutes": 10}],
     "pin": {"salt": "…", "hash": "…", "iterations": 600000} | null,
     "shell": {"version_code": 3, "sha256": "…", "path": "/kiosk/prometheya-kiosk.apk"} | null}

- `pin` — the record the offline door checks: lowercase hex, `hashlib.pbkdf2_hmac('sha256',
  pin.encode(), salt, iterations)` with a salt of ≥ 16 bytes, a 32-byte hash and 600 000 –
  2 000 000 iterations. `null` clears it (no PIN on the site, the door shut); a part missing
  or malformed keeps the last one. The site sends it only here (P-154 D5).
- `shell` — the update offer, only when the server's APK is newer; `null` clears it.
- `commands` — at most eight, ids of `A–Z a–z 0–9 _ -`, each acted on once (the last 32 ids
  are remembered). `open_tablet` opens door 1 for its `minutes` (1–10). `retire_kiosk` draws
  the native card below. An unknown kind is acked `failed`.
- **When it asks:** at start; on a new `shell_mark`; every five minutes while the screen is
  lit; at each screen boundary. A 404 means «no orders» — quietly, one log line when the
  outcome changes, never a crash loop.
- **The ack** goes back natively by the beat's existing route,
  `POST …/station/tablet-beat/commands/{id}/ack` with `{device_id, status, error}`; `status` is
  `done`, `failed`, `declined` or `expired`.

**The site's half** (Brief 3S, `services/tablet_shell.py`, `station_tablets`):

- **The route** `POST /api/v1/production/station/tablet-shell` sits behind `station_gate` (the
  kiosk cookie) and its own bucket, `tablet_shell`, 30 in ten minutes per tablet. A device the
  site has no row for answers 404. The answer is the three parts above in the `{status, data}`
  envelope; `shell` is read from `Backend/data/kiosk_shell.json` (cached by its mtime), which
  `check_release.py` writes beside `Frontend/public/kiosk/version.json` with the path nginx
  serves — the backend image holds no `Frontend/`. No file, or a malformed one, means no offer.
  nginx serves `/kiosk/` from the built `public/kiosk/` with `try_files $uri =404`, never the
  SPA's `index.html`.
- **The two acts** `open_tablet` and `retire_kiosk` go through the row's command route
  (`MANAGE_DEVICES`, the `tablet_command` limit) with the kiosk identity the row showed, and
  are refused for a carrier that is not our shell («…уміє лише вона»), for a tablet not on the
  line or with a command on its way, and for another identity (`PAGE_STALE`, `TABLET_CHANGED`,
  as a move is). They are addressed to that identity and live ten minutes unfetched. **The
  page's beat never hands them and never marks them fetched** (`take` returns nothing for
  them); only `take_shell`, under the addressed identity, does — once. `command_waiting` still
  counts them, so the page beats and carries the new `shell_mark` to the bridge. A fetched
  `retire_kiosk` waits eleven minutes for its answer (the card's ten and the trip), and the
  row's card carries `deadline` for «Підтвердьте на самому планшеті до 14:10: тримайте кнопку
  3 секунди». The answers read «Кіоск знято о 14:07» · «На планшеті відмовилися» · «Час вийшов
  — кіоск не знято».
- **`shell_mark`** rides the beat's answer for a tablet whose `app` says «Прометея…»: the first
  16 hex of a sha256 over the waiting shell act's id, the PIN's `pin_set_at` and the offer's
  `version_code`. It says nothing itself.
- **The service PIN** («Сервісний PIN планшетів» on «Пристрої» → «Планшети столів»; `GET`/`PUT
  /api/v1/admin/devices/tablets/pin`, `MANAGE_SYSTEM`, refused under view-as, journaled
  «Змінив сервісний PIN планшетів»): 12–32 digits, not one digit over and over, not a run up or
  down (`0123…`, `9876…`, wrapping through 0), typed twice. Kept as PBKDF2-HMAC-SHA256, 600 000
  rounds, a 16-byte salt and a 32-byte hash, derived in `asyncio.to_thread`. The record leaves
  the server only in the shell's own answer; `test_tablet_shell.py` walks every beat answer
  for the key `pin`. The page reads only when it was set and by whom.
- **A reboot** is offered for our shell as for Fully (P-154 D2.5); only a bare browser is
  refused («…показує стіл у звичайному браузері…»). The shell answers `too_soon` within ten
  minutes of the last one, and the page acks that as `failed` with the word.
- **The screen lock** (P-154 D1.3): the page passes `info.screen_lock` and
  `screen_lock_cleared_at` on its beat; the row carries `screen_lock: {state, cleared_at}`
  (kept in process memory like the kiosk identity) and reads «На планшеті було встановлено
  блокування екрана — оболонка зняла його о 14:12» or, for `stuck`, «…після перезавантаження
  планшет не відкриється. Зніміть блокування на самому планшеті.»

**The scanner** (P-150 D1). Android hides a wedge from `UsbManager`, so the shell watches the
input layer (`InputManager.registerInputDeviceListener`): «the scanner» is an external device
(`isExternal()`; on API 28, not virtual and with a vendor id) with the keyboard source and an
alphabetic layout, not on `usb.ignore`. A Bluetooth scanner passes the same test. The page
draws nothing from it yet — the band, the row and the watch are «Т-14c».

**The screen** (P-144 D6). The shell darkens with `lockNow()` and lights by starting its
activity with `setTurnScreenOn` under a ten-second wake lock; a foreground service holds the
process so the page keeps beating in the dark — whether it does through twelve dark hours on
the A8 is the bench's question.

**Updates** (P-144 D8). The shell downloads `<origin><path>` with no redirect followed,
checks the announced sha256, and checks the archive is ours — the same package, the announced
`version_code`, the signer of the running shell — then installs it through `PackageInstaller`,
silently as the Device Owner, only while the screen is dark or `alive` said `seated: false`.
Android itself refuses an APK signed by another key, so a debug build (the committed debug
key) can never replace a release one, nor the reverse.

**The way out — three doors** (P-144 D9 as P-154 D1 and D2 changed it).

1. «Відкрити планшет на 10 хвилин» on the tablet's row → the order `open_tablet` on the
   shell's own route: the lock task and the status bar open, and an exact alarm relocks after
   the minutes asked (≤ 10). The restriction list stays on inside the window, but for the location
   settings. **Home leaves the shell** («Т-14f», `KioskActivity.passHomeOn`): Android's bars are shown,
   and the shell, still the persistent HOME, hands every press of the button on to the system's
   launcher. HOME itself is never given away in the window, on any Android: a tablet restarted inside
   it would otherwise show Android's desktop, unlocked, until the shell's boot receiver ran (24.12.2026).
   The end of the window, a reboot and an update switch location on again and shut its settings; a
   shell started again inside the window leaves the location settings open as the window has them and
   switches location itself on again, and it leaves the lock task Android puts a fresh start into by
   itself (`if_whitelisted`); a press of Home that starts the shell anew is passed on a second later, once
   that lock is off. **Only «Зняти кіоск» names the launcher** (`core/OwnerActs.kt`
   `HomeDoor.handOver`), where Android still leads Home back to the shell or would ask. **Android 14 needs
   one thing more there** (the smoke on API 34, 24.12.2026): it adds a copy of the shell's HOME preference
   at every boot and removes one copy at a time (`Settings.clearPersistentPreferredActivity`, fixed in
   Android 15), so the launcher's preference outranks ours by its priority, and a retired shell that
   still gets the Home button passes it on.
2. With no server: **seven quick taps in the screen's top left corner**, over any page (A13-1,
   `core/CornerTaps.kt`: a square of 96 dp, three seconds, a tap elsewhere starts the count again;
   nothing is drawn there, and the first six taps reach the page). They open the PIN box over the page,
   and «Скасувати» gives the page back. The version line of the «Немає зв'язку» card opens the same box
   by seven taps. Then the
   service PIN → **the shell's own Wi-Fi card** (P-154 D1.1), never Android's Settings: «Wi-Fi
   цього планшета», «Назва мережі», «Пароль мережі», «Показати пароль», «Мережа прихована»,
   «Підключити», «Закрити». WPA2-PSK, added by `addNetworkPrivileged` (Android 12+) or
   `addNetwork` + `enableNetwork`; no known network is ever removed. It says «Підключаюсь до
   «{назва}»…», then the page loads and the card closes; or, after 30 s, «Не вдалося
   підключитися до «{назва}» за 30 секунд. Перевірте назву й пароль.»; or «Планшет не прийняв
   цю мережу (код {код}). Покличте програміста.» The tablet never leaves the lock task. The
   state machine is `core/WifiCard.kt`, tested on the JVM. Android keys a saved network by
   its name: the plant's own name typed with a wrong password overwrites the working entry,
   and typing the right password again is the repair. The PIN is checked against the
   record the shell's own route last delivered; five wrong tries close the door for five
   minutes, each next five double it (to ≈ 3½ days at most), the count survives a restart. A PIN whose
   check ends after its box was closed opens nothing. An empty PIN is refused and is no try.
   **Neither box stays open by itself**: the PIN's closes a minute after the last touch, the Wi-Fi card
   after two, and a dark screen closes both. Typing on the touch keyboard counts as a touch (for five
   minutes after the last finger on the card itself), a scan does not. What was typed is thrown away and
   the page has the focus again. Over the card a scanner's Enter does
   nothing, only a finger presses a button: before, its Enter walked to «Відкрити Wi-Fi…», and five scans
   on a box left open were five wrong tries (25.12.2026). A scan made while a box is open is lost. No
   PIN ever set on the site — the door does not open. A found PIN can take one tablet off the
   plant's network and nothing else; the same door brings it back.
3. «Зняти кіоск» → the order `retire_kiosk` → a native card over the page (P-154 D2.3) with
   the title «Зняти кіоск із цього планшета?», its line, the button «Тримайте 3 секунди, щоб
   зняти кіоск» and «Не знімати». Only a hand held on the button for three seconds retires the
   tablet (acked `done`); «Не знімати» acks `declined`; ten minutes untouched ack `expired`.
   Retiring clears exactly the restriction list, the accessibility rule, the reset token and
   the other policies and gives up Device Owner, so a tablet can be retired — and the fleet
   rescued if the signing key is ever lost — without 110 factory resets. **The order** (P-234 A2,
   `Retire`, tested with a kill at every step): a mark in device-protected storage before the first
   step, cleared after the last; every start that finds it (the activity, the boot, the service, an
   alarm) finishes the retire and applies nothing. Home goes back to the launcher and location is switched off. The
   location permission is handed back to its default state and never denied, because Android ends
   the process of an app whose permission is taken away, half-way through; from Android 13
   `revokeSelfPermissionsOnKill` takes it once the shell has been left with Home (its keep-alive
   service stops with the retire, or it would hold the process and the permission for good), below it
   the grant stays and `/planshet` says where a hand removes it.

A window is timed on the boot clock (`elapsedRealtime`, `ELAPSED_REALTIME_WAKEUP`), never the
wall clock, and remembers the boot it was opened in: setting the date back cannot stretch it,
a reboot or an update of the shell ends it (`BootReceiver` closes it before anything else),
and one that claims more than ten minutes ahead counts as closed. The logic is
`core/UnlockWindow.kt`, tested on the JVM.

A refused update — a download whose hash does not match, an archive that is not ours, an
install Android refuses — waits before the same `(version_code, sha256)` is tried again: an
hour, then two, four, to 32 hours at most (`core/UpdateBackoff.kt`). A new offer starts clean.

**What is the owner's alone**, and nothing in the repository creates, reads or stores it: the
release keystore (`scripts/station-tablet/release.md`: one `keytool` command, his password,
two copies, one offline; CI builds the release APK unsigned and he signs it), the service PIN
(typed on «Пристрої» in a password field), the provisioning QR with Wi-Fi in it
(`scripts/station-tablet/make_provisioning_qr.py`: the signer's checksum read from the APK's
own signing block in plain Python, the name and passphrase asked on the keyboard and never
printed, the picture refused inside a git work tree, destroyed after the rollout).
`check_release.py` refuses an APK signed by any key but the one in
`kiosk-android/release-cert.sha256` (pinned 11.12.2026, the day he made the key: `3c45d26f…e32e5`) and
writes `version.json` beside the committed APK and the backend's offer
`Backend/data/kiosk_shell.json`; the two are committed together. The committed `kiosk-android/app/debug.keystore`
(PKCS#12, alias `androiddebugkey`, the stock password `android`) signs only the bench's debug
builds and is not a secret.

**The steps for a person at the bench** («Т-16», 19.12.2026) are an open static page, `/planshet` (`Frontend/public/planshet/`, served like `/skaner`): the cable route, the one-QR route, the hand steps after either, and what the Samsung bench still owes. The service worker leaves the address, `/skaner` and the APK under `/kiosk/` to nginx (`navigateFallbackDenylist` in `vite.config.ts`); until 24.12.2026 a device with the ERP installed got the ERP instead, and `src/test/static-pages.test.ts` fails when a static page of nginx is missing from that list.

**Provisioning** (P-144 D10). At the bench, on a tablet with one user and no account (no
reset needed; a reset only when an account cannot be removed or another Device Owner cannot be
cleared): `scripts/station-tablet/bench_by_cable.sh install <apk>` reads the tablet first
(model, Android, WebView, Play services, users, accounts, owners, the Wi-Fi band, the vendor's
power packages) and refuses on a blocker, then runs `adb install` and
`dpm set-device-owner ua.net.svarog.kiosk/.AdminReceiver` and waits for lock task;
`check` is the reading alone and `report` is the bench sheet's step 11 (crashes and ANRs, lock,
band, battery, standby bucket, the Doze list), every dump into `BENCH_OUT`, never the repository.
Its tests drive it against a stand-in adb (`test_bench_by_cable.py`). The lot: Android's own
setup QR, once the bench has passed.

**What only the bench proves** («Т-14b», `scripts/station-tablet/install.md` §7 plus P-144 and
P-150's lines): the lock against every gesture; Device Owner by adb and by QR; the screen
flipping at two typed boundaries and lit within two minutes from the site; the page beating
through a dark night; what wakes a dark A8 in its box; reboot, charger, Wi-Fi and a deploy
each coming back unlocked; one update from the site (and whether
`DISALLOW_INSTALL_UNKNOWN_SOURCES` lets the Device Owner's own install through); ten hub
re-plugs counted; whether the hub is a keyboard itself; the word `usb_pulse` says on the A8;
a PIN set in door 1, then a restart from the power menu inside the window — the locked boot's
`resetPasswordWithToken` clears it before the first unlock.

**And for 1.1.0** («Т-17a», «Т-14f»), on one SM-X130: 1 lit, the server's log line names an id,
`grant` true and what `can_grant` says after a cable enrolment; 2 carried from one Deco unit to
another, the other unit's id within two minutes, and which `via` saw it; 3 beside each of the four
units, their ids written down; 4 a night on the screen plan, and what `ap` said in the dark; 5 in the
ten-minute window, what the location switch and «Точність геолокації» show; 6 «Захист акумулятора» at
its maximum holds about 80 %, and which `battery_status` the tablet sends then; 7 after «Зняти кіоск»
and Home, within two minutes no location permission for the shell in the settings; 8 Home leaves the
shell inside the window and returns to it after the end; 9 restarted from the power menu inside the
window, the tablet comes up with the shell and never shows Android's desktop; 10 carried
to where no known Wi-Fi reaches (never the plant's own switched off, the tables work over it), seven taps in
the top left corner open the PIN box over the page, and the Wi-Fi card joins a phone's hotspot;
11 a restart with the scanner in the hub, and the scanner reads after it («Перезапустити USB» with the shell
killed within its two seconds waits: the site has no such button yet and a release build closes adb);
12 with the scanner in the hub, the touch keyboard comes up for the PIN box and the PIN can be typed (`install.md` step 5 switches it on by hand, the shell cannot); 13 seven
taps over a working page, six scans, a minute without a touch: the box is gone and the next scan reaches
the page (then the same with a scan into the Wi-Fi card, two minutes); and the PIN typed slowly on the
touch keyboard, for longer than a minute: the box stays; 14 a long press on a word of the page, and each
item of the menu that comes: does another app's screen open over the locked shell, and does «Back» return
from it. 1.1.0 does not set `LOCK_TASK_FEATURE_BLOCK_ACTIVITY_START_IN_TASK`; the next APK tries it if a
screen opens. Point 7 comes last in time: it takes the kiosk off.

**The emulator smoke** («Т-14e», job `smoke` in `kiosk-android.yml`, `docs/ci.md`). Before the
shell meets a tablet, every push runs the debug APK on Android's emulator, API 34 and 35, against a
stub site on the runner (`scripts/station-tablet/smoke_stub.py`: the station page speaking the
bridge as `tabletShell.ts` does, the beat, orders and ack routes in the plant's own shapes, which
its tests read from `Backend/`). `scripts/station-tablet/emulator_smoke.sh` proves, S1 to S8 with no touch:
S1 the APK installs and `dpm set-device-owner` takes the admin named in its manifest; S2 lock task
`LOCKED` and the shell the HOME activity; S3 the page loads, `info` answers and the beat carries
version, device id, battery, `battery_status`, the scanner flag and the key `ap` (absent from either
road is a FAIL, null is not), and a GET and a form POST to `/panel` are refused
by the load gate (logcat) without reaching the site; S4 the plan's «off» puts the screen to sleep
and «on» wakes it; S5 after `adb reboot` the shell is in front and locked; S6 a second debug APK with
a higher versionCode is offered through the shell's own route, downloaded, installed in the dark,
dark again by itself after the new version starts, then lit and locked at «on» — so on AOSP 14 and
15 `DISALLOW_INSTALL_UNKNOWN_SOURCES` does not stop the Device Owner's own install (the bench still
checks the vendor's build); S7 every restriction `Restrictions.always(<sdk>, release = false)` names
is set by the owner — since Android 14 `dumpsys device_policy` prints `userRestrictions: null` and
they sit under «Device policy restrictions:» and «Device policy global restrictions:» in `dumpsys
user`; S8 no `FATAL EXCEPTION` and no ANR for the package, but for the one race of Android's told below; S9 «Зняти кіоск» («Т-17a»): the order draws
the card, a three-second hold on it ends with no Device Owner, another HOME (on API 34 the resolver may
still name the shell, there the Home key leaving it is the proof), location off and, once
Home has left the shell, no location permission; then the tablet is enrolled again, the mark of a retire
is written, the process killed, and the next start finishes it and leaves the lock task, three times over
(a fresh start is locked by Android and told so a moment later: a retire finished in between left the tablet
locked with no owner in run 40, 26.12.2026; the shell looks again after a second and every 30 s,
`leaveStrayLock`). **That stuck lock was never met again**, by chance or by force, so nobody has seen the
cure work on one: the cause is read in Android 14's `LockTaskController` and fits run 40's log, and 85
retires cut short with the cure in place (runs 41 to 52) all ended unlocked, three more jobs' logs unread.
S9 stays strict: the next stuck lock turns the run red. A tablet enrolled again over such a lock hears «not
permitted» too, as its first `apply` came before the ownership and set nothing: the guard then sets the
rules and keeps the lock (read in the code, not run). The line «in a lock task nobody permits: leaving it»
is counted by check, and must be zero until the first cut: a kiosk that is on never leaves its lock this
way (S11 holds it on for minutes, past two of those looks, and on API 34 turns
`enable_device_policy_engine` off under it: Android then answers «not permitted» for the kiosk's own lock,
and the cure's first form did let it go, runs 50 and 52; for 65 s it stays locked and the shell sets its
rules again, once); S10 door 1's window («Т-14f»): out of
the lock task, HOME still the shell's, the Home key leads to the launcher, the location settings open, and
after the end all of it back, also when the shell's process was killed inside the window; the shell killed
after the window comes back by itself, locked; `adb reboot`
inside a third window with the launcher in front brings up the shell alone, locked, and the launcher is
never started; S11 door 2 over a loaded page (A13-1): the stub lets the browser keep its page and stops
answering, the shell started again shows the page with no server and no card, seven taps in the corner
open the PIN box; six scans with Enter and an empty PIN count no try, a wrong PIN counts one; «Скасувати», a
minute alone, two minutes alone on the Wi-Fi card behind the right PIN, and a dark screen over either each
give the page back, and a digit typed then reaches it, in one process and locked all along (the plant's page comes from a service worker, which
`http://10.0.2.2`, no secure context, cannot have). S10 and S11 run before S9 and S8 last. For the smoke alone a debug build
takes `-PkioskOrigin=http://10.0.2.2:<port>`, the one cleartext origin (`Origin.parse`,
`src/debug/res/xml/network_security_emulator.xml`); the release build ignores the property, and job
`shell` fails if its origin, versionCode or network-security file moves. **Not provable there**, so
still the bench's: QR provisioning on a reset tablet; a real scanner present; the glass actually
dark and the power key; the A8's own wake sources, Wi-Fi, the charger and the hub. The first run
found one defect: the shell's own wake came back as SCREEN_ON and opened the 30-minute local wake,
so an «off» within half an hour of «on» was ignored (S6 waited lit, the update never installed) and
a night update or boot lit the tablet for half an hour. A SCREEN_ON within ten seconds of the
shell's own wake now re-runs the plan instead (`ScreenClock.isOwnWake`).
**A crash that is Android's and not the shell's**: run 34 (25.12.2026, API 34) failed S8 with one
`FATAL EXCEPTION` in the middle of the silent update (S6). Read from the run's logcat on 26.12.2026:
the installer kills the shell, and because the shell is HOME, Android asks for it again at once, 26
times in 0.7 s while the package is «currently frozen». The last of these starts got a process that
still carried the old APK's path, already gone from the disk, so Android's own `handleBindApplication`
fell with a `NullPointerException` on `Resources.getConfiguration()`: no class of ours was loaded, so
no code of ours can guard against it. Android started the next process 36 ms later and the new version
was on the glass 1.1 s after the crash. Android then also clears the package's preferred activities;
the shell stays HOME, because the device owner's persistent preference is another list. The updater
installs only while the screen is dark or the table is free, and `no_system_error_dialogs` hides
Android's box, so nobody is stopped at work by it.
53 silent updates in a row on API 34 (run 36) did not repeat it. Giving HOME away for the update is
no cure: it shows Android's desktop, and Android 14 keeps old copies of the preference. So S8
lets exactly this through, once a run (`replaced_home_race` in `smoke_stub.py`): the old path unknown to
the class loader and refused as an asset path, the path the update had just replaced, that exception in
`handleBindApplication` with none but Android's own frames; and then a new process from the new APK, on
the glass within five seconds, with S6 green, which reads the version and HOME from the device. It prints
«SEEN: Android's own race» and the crash whole. Anything else, or the same twice, is red and a defect to cure.

### The tablets' screens («Т-13»)

The owner, 16.11.2026: every tablet lights at 7 and goes dark at 19, the hours are set from
the site, and one button lights or darkens them all (plan P-143, P-143a). Before, the hours
were Fully's «Scheduled sleep / wake» typed on each tablet — 110 visits for one change.

- **One plan, one row.** `tablet_screen_settings` (`id = 1`): `by_schedule`, `on_at` 07:00,
  `off_at` 19:00, `weekdays` (bit 0 = Monday, Mon–Sat = 63), the manual `override`
  (`on`/`off`) with `override_until`, who changed it. `on_at < off_at` is a CHECK — the plant
  has no night shift; the day one appears the rule is redesigned, not bent.
- **One rule.** `services/tablet_screen.py: target(settings, now) → (want, until)`, pure, Kyiv
  time: the override while it lasts (no end = until the next press); the schedule off →
  «on»; no working day chosen → «off»; else the hours, `until` the next boundary. The shell's
  `ScreenClock.kt` is its copy and both are tested on the same table of moments (the boundary
  minute, Saturday 19:00 → Monday 07:00, an override across midnight, both clock changes of
  2027 — 35 and 37 hours from Saturday evening to Monday morning).
- **The wire is a target, not a command.** Both beat answers carry `screen: {want, until,
  by_schedule, on_at, off_at, weekdays, server_now, manual}` — nothing to acknowledge, a missed
  minute heals at the next beat, and the shell keeps the last plan and flips by its own clock
  with the network down. `manual` is the page's (P-143a below); the shell ignores it. The beat
  body gains `screen_on` (what the page read, null when it cannot tell) and `dark_proven`
  (the Fully page's own count, below): `true` stamps `station_tablets.dark_beat_at`, which
  later lit beats do not clear; `false` clears it; a page that says nothing keeps it. One
  dark beat proves nothing.
- **A press reaches the floor in seconds.** Every write changes `tablet_screen.mark()`; the
  station view carries it as `tablet_screen_mark` and every seated tablet's topic is nudged,
  so each page refetches its view, sees a new mark and beats at once. An unbound tablet
  follows within its minute. The mark is process memory, like the command box.
- **«Пристрої» → «Планшети столів» → «Екрани планшетів»** (`GET`/`PUT
  /api/v1/admin/devices/tablets/screens`, `POST …/screens/override` with `{action: on|off}`;
  `MANAGE_DEVICES`, the `printer_admin` write bucket, refused under view-as, journaled under
  «Пристрої»: «Змінив розклад екранів планшетів: 07:00–19:00, пн–сб» · «Вимкнув екрани всіх
  планшетів до пн 07:00» · «Увімкнув екрани всіх планшетів до 21:10» · «Скасував ручне
  вимкнення екранів планшетів — далі за розкладом»). «Вимкнути» holds until the next «Вмикати
  о» (with the schedule off, until somebody lights them). «Увімкнути» outside the hours holds
  two hours; inside them it only cancels a manual «off». The answer's `line` is the state in
  words («Увімкнені до 19:00» · «Вимкнені до пн 07:00» · «Увімкнені вручну до 21:10, далі за
  розкладом»), `working_now` says whether «Вимкнути» must ask first, and `reach` counts the
  tablets at tables: `seated`, `online`, `can_darken` (ours or Fully, on the line) and
  `can_light` (ours, a Fully that has beaten in the dark, or a bare browser, which never goes
  dark). A press answers `result`: «Екрани гаснуть на N з M столів до вт 07:00.» or «Увімкнено
  N з M. Решта K увімкнуться самі за годинником планшета.» — never a tablet it cannot reach;
  K counts only the tablets on the line (`online - can_light`), a silent one lights nothing.
- **The watch** (P-143 D8). `station_watch` calls no tablet silent while the plan says «off»
  or said «off» five minutes ago (`tablet_screen.told_dark`), and stamps nothing then: a
  tablet still silent five minutes after its screen lit is told. While the schedule alone
  says «off» (`tablet_screen.schedule_dark`) — a manual «Увімкнути» before «Вмикати о» — it
  skips every tablet the site cannot light (`can_light` false): it stays dark until its own
  clock. `STATION_WATCH_HOURS` stays the watch's own rule. A Fully tablet whose own clock wakes it later than a moved «Вмикати о»
  can be called silent in that gap — the recipe sets Fully's wake to the plan's «Вмикати о»
  of the day it was installed (P-143a).
- **The page's side («Т-13b»).** `features/stations/tabletShell.ts` is the one interface the
  beat reads the tablet through, with three carriers, chosen afresh each beat: our shell
  (`window.PrometheyaKiosk`; `hello` on the first read of a load, `info` after, `alive` with
  every read, every plan and `shell_mark` handed to `setScreenPlan`), Fully (`fully.*`), and a
  bare browser, which reads the battery and never touches the screen. `useTabletBeat` and
  `useTabletHome` hand every answer's `screen` and `shell_mark` to the carrier, and a new
  `tablet_screen_mark` in the station view makes the page beat at once. Under Fully, P-143a to
  the letter: the page counts its dark beats in its own storage (`prometheya.tablet.dark_beats`,
  three in a row while `getScreenOn()` was false prove it, and only then does the beat say
  `dark_proven: true`); until proven it calls
  `turnScreenOff(true)` only on a manual «off» or after «Вимикати о», so a screen Fully lit
  early stays lit; a key or a touch keeps it lit 30 minutes (P-143 D5); it lights with
  `turnScreenOn()` when the plan says «on». A reboot is the carrier's and is always answered
  before it happens: Fully answers then reboots; for our shell the page refuses first what
  the shell would refuse — not the device owner (from the last `info`), or a reboot asked
  less than ten minutes after the last (kept in `prometheya.tablet.last_reboot`) — answers
  `done`, and only then calls `reboot`; any other bridge code reaches the panel as a
  Ukrainian sentence. A failed `info` reuses the last device id the shell named, and before
  the shell has named one the beat is skipped — never a phantom row under the page's own id.
  `info.screen_lock_cleared_at` arrives as an ISO moment and is sent on as epoch ms.
- **The block** above the tablets' list: the state line, «Увімкнути всі екрани» / «Вимкнути
  всі екрани» (the second asks «Зараз робочий час: екрани згаснуть на N столах. Вимкнути?»
  only when `working_now`, N = `can_darken`), the result line kept on the block, then
  «За розкладом», «Вмикати о», «Вимикати о», the days and «Зберегти розклад» (enabled only on a
  change; a refusal under the form). Each row: «екран увімкнено» / «екран вимкнено», nothing
  when unknown, and «ранкове ввімкнення — за годинником самого планшета» for a Fully tablet
  with no `dark_beat_at`.

## Two devices swap tables in one press («Щ-8», 28.11.2026)

This is plan P-176 D6, card «В-138». The table read behind «Поставити на стіл…» (`device_admin.tables_with_devices`) names each table's `occupants`: `{kind, id, label}` for the one tablet and the one PC standing there. It is null when there is none or more than one, and `id` is given only to a holder of `MANAGE_DEVICES`. Picture an option in the picker (`TablePicker`, its `swap` prop) where exactly one *other* device of the same kind stands. It offers a single action instead of the move: «Поміняти місцями з «{label}»». The device being moved must stand somewhere already, since the other one goes to its table. The press is the choice: there is no dialog. An option with no occupant of the kind is an ordinary move.

**One route, both moves or neither.** `POST /admin/devices/swap` needs `MANAGE_DEVICES` and takes the station-command rate limit.

- **PCs** (`device_admin.swap_pages`) must first pass the single move's guards for both pages: the stale-row check (`kiosk_id`), a held table on either side, and «the other PC must still stand at that table». Then both Redis move commands go in one `MULTI/EXEC`; a Redis failure writes neither.
- **Tablets** (`device_admin.swap_tablets`): both moves are journaled and committed once, and only then do both commands go to the box.

The journal gets two lines, one per device. Afterwards «Пристрої» and the table list repaint (`staffKeys.devices`, `productionKeys.tableDevices`).

**What dev did not have.** The brief assumed a refusal like «a device of this kind already stands here» for the swap to replace. Dev has no such refusal: a second PC or tablet could be put on an occupied table. So the swap is offered on the occupied option itself, and a pick on a table with exactly one device of the kind now swaps instead of doubling up.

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
| `station_offline` | `MANAGE_SYSTEM` (since «АВ-2», 06.11.2026; `MANAGE_PRODUCTION` before) | an enrolled PC silent for 5 minutes, 06:00–19:00 Kyiv, Monday to Saturday — once per silence, cleared by its next poll (`services/station_watch.py`, run by the minute pulse) |

The absence is written at once and the message goes only when it has lasted, so a USB re-enumeration that comes back within a poll says nothing. A PC switched off at the end of the day is not a fault, which is why the watch keeps the plant's hours; there is no «повернувся» message — the page shows the return. A dead screen is the programmer's and the director's errand, so `station_offline` goes to `MANAGE_SYSTEM` since «АВ-2» (P-78); the foreman learns of the person at that table through the idle line below.

**The watch tells only with proof the server was on the air** («И-14», P-172, 28.11.2026; `services/station_watch.py`, `services/uplink.py`). On 27.11.2026 18:10 a table tablet was told «не на зв'язку з 18:05» while the server itself had been off its own Wi-Fi 18:05:13 → 18:10:23. Since then:

- **Two witnesses, kept in the process, updated every minute (also outside the watch hours).** The ear — since when the hall has reached the server without a gap over 90 s (`EAR_GAP_SECONDS`; the newest `last_seen_at` over enrolled unrevoked PCs and all tablets); the uplink — since when the server reaches the outside: one TCP connect a minute to `api.telegram.org:443`, 3 s, no TLS, or the watchdog ping's own answer where `HEARTBEAT_URL` is set (it is not on the plant). After a restart both start «now», so nothing is told for three minutes after a deploy.
- **Proof.** A: somebody is heard and the ear is 180 s old (`SETTLE_SECONDS`: three tablet beats, seven PC polls). B: nobody is heard and the uplink has answered for 480 s (the 300 s of silence plus 180). In both, the uplink answers this minute. Otherwise nothing is stamped and the next minute looks again.
- **Devices that fell silent together are one message.** Silent devices whose last contacts lie within 120 s of the group's first are one event: «Одночасно замовкли {n} пристроїв (о {HH:MM}): {list}. Схоже на спільну причину — Wi-Fi цеху, роутер або живлення. Перевірте їх, а не кожен пристрій окремо.» (the noun agrees with its number: «2 пристрої», «5 пристроїв»). The list names «ПК «…» (стіл «…»)» and «планшет «…» (стіл «…»)», six at most, then «і ще {k}». A device still on its way to the five minutes whose last contact lies inside that window holds the group back for at most two minutes, so a dead access point is one message and not one per device. A single device keeps its two sentences word for word.
- **The stamp follows the send** (`device_inventory.deliver_now`): the watch awaits the message, and when no chat took it the devices stay unstamped and the next minute tries again. An audience with no chat at all counts as told.
- Unchanged: the hours and weekdays, the dark-screen rules, the audience, the kind `station_offline`, the PC row and the panel. Tests: `tests/test_device_witnesses.py` (the plan's eleven scenarios, a simulated hall with a frozen clock and a faked probe); the autouse fixture `no_uplink_probe` keeps every other test off the network and puts both witnesses long ago.

**The alert follows the need** («ПГ-1», P-168 D3, 26.11.2026; `services/table_printer_alert.py`, kind `table_printer_not_ready`). `station_watch` above tells of a silence once, when it begins — on 24.11.2026 that was one message at an evening switch-off and then nothing for two days while two tables could not print. So a second message is tied to the moment somebody needs the printer, and `station_watch` is unchanged. Three callers: **a seat** (`production_service.bind_worker`, after its commit — the foreman's seat and the table-code login both go through it); **a refused print** (`unit_labels._refuse_unless_ready`, `printer_service.refuse_unless_ready`); and **the shift start** — the minute pulse, at «Початок зміни» plus ten minutes, Monday to Saturday, once a day: every active table with its own printer card that holds an open binding or a seat in today's plan and whose printer is not ready, in ONE message with a line per table; nothing planned or seated and dark, nothing sent, and the day's key is written either way. Only a table with its own printer card is told about. The text names the table and carries the whole not-ready sentence (docs/printing.md); no person is named. The audience is `MANAGE_SYSTEM` and `MANAGE_PRODUCTION` — the errand is a button on the floor — and a chat holding both rights is told once (`device_inventory.Notice.audience` takes a tuple). One message per table and cause in two hours: Redis `SET NX EX 7200` on `tg:table_printer:{table}:{cause}`, the shift start's own key per date — no column, no migration; Redis down sends nothing. Since «ПГ-7» (10.12.2026) a seat and a refusal wait five minutes on a queue and the printer is read again, a seat on a working morning before the shift check is left to its list, and the list writes each listed table's two-hour key — docs/printing.md «When the Telegram alert is sent». The two request callers can never be failed by it: it reads in a session of its own after their commit, every error is logged and swallowed, and the send is `device_inventory.deliver`'s detached task.

**The silent table** («Р-18», amended by «АВ-2», 06.11.2026; `services/idle_watch.py`). A person bound to a table that records something, with no work scan for `production_settings.idle_after_minutes` (15–480 since «АВ-2», 120 on the plant until the owner sets another; edited on «Столи», `IdleThresholdForm`), is told to the foremen and seniors who reach him and to `MANAGE_PRODUCTION`, never to himself — once per binding and «since» (Redis `SET NX`; Redis down sends nothing). The silence is `production_service.idle_minutes`: `now − since − Σ(break ∩ [since, now])` over every break in force that day, deducted or not (`presence.seconds_in_breaks`), so a `since` inside a break starts at its end, and nothing counts before the day's `shift_start`. The quarter-hour pass (cron 06–22) returns at once outside `station_watch.in_watch_hours` — Monday to Saturday, 06:00–18:59 — so Sunday and the evening send nothing. One line per person: «{ПІБ} за столом «{стіл}»: 45 хв без сканувань (перерви не рахую). Останній скан: 10:05, PRO-48V.», or «Від посадки о 08:02 сканів не було.» when there was none. Each crossing told adds to `idle_notice:count:{day}` (eight days), the evening digest's «Простої». «Люди» marks «простій N» by the same clock.

**The PC's name is set on the site.** `print_agents.label_uk` is the name people give the PC on «Пристрої» («Збирання, лівий ПК»); empty shows the hostname. The hostname stays the `station-N` inventory number it was installed with and is never renamed from the site — the SSH rename of 19.09.2026 stops being anybody's errand.

**Who opens what.** «Пристрої» (`GET /admin/devices`) and its renames and «Забути» are `MANAGE_DEVICES` — the director and the programmer only. «Додати ПК» and «Прикріпити» stay on `MANAGE_PRINTERS` («Принтери → Принтери столів»), so whoever added a station printer before «С» still does. `docs/printing.md` «Since «С»» has the attach and the MOCK refusal.

**The page («С-3»).** «Пристрої» lists the server's printers first, then every PC as a group: its name (renamed in place), its state, what it reported about itself — the hostname beside a given name, the table its kiosk shows and whether that screen is open, the address, the uptime, the agent version — its printer cards with «Тестовий друк», and every device under it with the one action its kind has («Прикріпити», «Це сканер», «Забути»). «Принтери → Принтери столів» shows the same PCs cut to their printers, with the band «Новий принтер» and «Прикріпити» for a Godex no card holds. `docs/frontend.md` «Пристрої» in the control panel» has the components.

**A seated table that scans nothing («СК-26b», 30.10.2026).** On 30.10.2026 the soldering table's laptop recorded 40 scans till 12:02, then came back from a reboot with its page polling and beating for 50 minutes while no key of the scanner reached it; the table was seated, «Пристрої» showed a healthy page, and nobody in the office could tell. Every page line on «Пристрої» — under its PC and in «Сторінки без ПК у списку» — now carries `seated` (the table has an open `workplace_bindings` row), `seated_since`, `last_scan_at` (the later of the latest `stage_events.scanned_at` and the latest `scan_refusals.at` at that table since Kyiv midnight — a refusal is the table answering too, a reprint is not) and `quiet_minutes`, counted on the server's clock from the later of the last scan and the seat, because a person who sat down ten minutes ago has had ten minutes to scan. While the page beats and the table is seated, 45 minutes of that (`QUIET_AFTER_MINUTES`, `devices/words.ts`) print «сканів немає N хв» in the warning colour under the page's line. Nothing for a free table (a lunch break frees it), and nothing for a page that does not beat — «Сторінку не бачили понад 3 хв» is that case's line. The read is one statement for the whole page (`device_admin._scan_quiet`): the tables, their open binding and the two day-bounded aggregates, filtered in the order of `ix_stage_events_stage_scanned` and `ix_scan_refusals_workplace_at`. A Telegram line to the foreman was rejected for now: a break would ring it every day; the panel's line first, the bot only if the line proves right.

**The two acts («С-4»).** On a PC that is polling and runs agent 1.1, «Пристрої» offers «Перезапустити екран» (only where the PC runs a kiosk unit) and «Перезавантажити ПК». Each asks first and names what stops: a restart blanks the table's screen, and the wedge scanner types into that screen, so the table does not scan for about a minute while its printer keeps printing; a reboot stops both. The server refuses, with the reason, a PC that is printing («На ПК … триває друк: 2 етикетки у черзі» — a reboot mid-run loses the labels in flight), a PC that is not polling, an agent below 1.1, a restart on a PC with no screen, a second press before the first is answered, and a fourth press within a minute on one PC (`services/station_commands.py`). The command waits in the backend's memory beside the print queue and dies with it on purpose — a reboot that outlives the person who pressed it is not a command anybody gave. It goes out on the PC's next poll, at once when the PC is holding one open. The line under the PC reads «надіслано» → «ПК забрав команду» → the PC's answer; a command nobody took in 90 s reads «ПК не забрав команду», one taken and never answered «не відповів». A reboot's «прийняв» means accepted — the agent answers before it acts — and «Увімкнений» starting again from zero is the proof. The press and the answer are both journal rows under «Пристрої». On the PC the door is a polkit rule, `scripts/station-agent/50-prometheya-agent.rules`, installed by `bootstrap.sh` together with `polkitd`: `printagent` may restart a `station-kiosk` unit and reboot, and nothing else — no other unit, no stop, no hostname, no package. A server that sends a command can blank a screen or reboot a PC, the outage a pulled plug already is, and cannot run code on it. The read-back on a PC is in `scripts/station-agent/install.md`, «Restart and reboot from the site».

## Moving a PC («О-4b»)

Since «О-4» the kiosk unit is instance-less: a PC learns its table from the table's sticker, scanned on its own scanner, and keeps the code in the kiosk profile's `localStorage['station.code']` (`features/stations/stationHoming.ts`, `useStationHoming.ts`: the first sticker seats a PC that has never been told, a working PC asks for the same sticker twice within ten seconds, and a PC whose table somebody holds refuses with «Спершу звільніть стіл «…», потім переносьте ПК.»). That left «Пристрої» blind — the agent's report of its kiosk units is empty for every PC homed by a sticker — and the bench the only place a PC could be moved from. The owner asked for two doors (10.10.2026: «и то и то»).

**Door 2, the move from «Пристрої» — built (18.10.2026).**

- **The page beats.** A station page on a PC (any page that is not a tablet's — `useStationBeat`, generalised from the tablet's `useTabletBeat`, whose branch is unchanged) mints `prometheya.pc.device_id` in its storage and, on load and every 60 s, sends `POST /production/station/{code}/pc-beat {device_id}` behind the STATION gate, rate class `pc_beat` (60 in ten minutes, per page — the hairpin makes an address key one key for the floor). No new agent command: the agent cannot reach the page's storage, and rewriting the unit's URL would be ten dark seconds and a polkit change on every PC.
- **Redis holds it, three keys** (`services/station_pages.py`): `pc:<device_id>` → `{code, address, seen_at[, moving_to]}` for 180 s; `pc:addr:<ip>` → the newest page seen from that address, 180 s; `pc:<device_id>:command` → `{move_to, kid}`, 180 s, taken by the next beat under the kiosk identity it is addressed to and never delivered twice (since «СК-29», below; before it, a blind GETDEL). The page id admits no colon, so the three never collide.
- **The page finds its PC by address**: `print_agents.address` (the agent's last poll) against the beat's address — one machine, one DHCP reservation. Two PC rows on one address match nothing (a guess there would move the wrong bench's screen). A page no row matches is listed under «Сторінки без ПК у списку» with its address and table, movable all the same. **The match needs split DNS**: through the hairpin every page arrives as `95.46.73.84` (`docs/network-pilot.md`).
- **The panel.** On an enrolled PC's row: «Сторінка: стіл «{label}», бачили {n} с тому», or «Сторінку не бачили понад 3 хв — ПК вимкнений або на іншій адресі»; then «Перенести на стіл…» (the active tables but the current one) and «Перенести» → `POST /admin/devices/agents/{id}/move {to_code}`, or `POST /admin/devices/pages/{device_id}/move` for an unmatched page — `MANAGE_DEVICES`, the PC commands' own `station_command` bucket (three a minute per PC, shared with the restart and the reboot). The row reads «Перенесення надіслано — сторінка перейде за хвилину» until the page's next beat reports the new table, and the page polls every ten seconds meanwhile.
- **What the server refuses**, with the bench's own sentence «Спершу звільніть стіл «…», потім переносьте ПК.» (`code: table_occupied`): a target somebody holds, and — the bench's rule, applied to both doors — the table the PC leaves while somebody holds it. Also a switched-off table, the table the page already shows, a page not seen for three minutes, and Redis down («Стіл сторінки невідомий — Redis недоступний», the panel's disabled reason too). A move is one journal line under «Пристрої»: «Переніс ПК «{label}» зі столу «{from}» на стіл «{to}»» (an unmatched page is named by its address).
- **The page moves itself exactly as a sticker moves it**: `writeHomedCode(move_to)` and a navigation to `/station/<move_to>`, so the next boot opens the new table; the beat on that load reports it. Since «СК-28» the beat that takes the move also re-mints the page's kiosk cookie bound to the new table (`pc_beat`), so a moved PC keeps its bench time at the table it was sent to.
- **«Закріпити за столом»** («СК-28»). The page's line carries `bound` — the table its kiosk cookie is bound to (`kiosk_table`, null for none) — and the row reads «Закріплений за столом «X»» when that is the table it shows, or «Не закріплений за столом — час стенда після збою не зараховується» with a «Закріпити за столом «X»» button (a seated page only). The press is `POST /admin/devices/pages/{device_id}/bind` with the move route's gates exactly (`MANAGE_DEVICES`, the `printer_admin` write bucket, the page's `station_command` three a minute; `tests/test_route_gates.py`). `device_admin.bind_page` refuses a page with no table («ПК ще не знає стола — спершу посадіть його за стіл») and one already bound there («ПК уже закріплений за столом «X»»), then leaves the page a move to its own table (`send_move`) and writes «Закріпив ПК «{label}» за столом «{table}»» under «Пристрої». `record_beat` delivers a move to the table the page shows only while the cookie is not bound there; the page, already home, stays (`useStationBeat` ignores a target equal to its code), and the row reads «Закріплення надіслано — ПК закріпиться за хвилину» until that beat.
- **The addressee** («СК-29», plan P-51, card В-71 ★ a, the security reviews of «СК-28» `6a23c88a`). The command was addressed to the page's `device_id` — the page's own word, printed on «Пристрої» — so any holder of a valid kiosk cookie on the LAN who knew a PC's id and beat under it within a minute of the press took the move or «Закріпити» and had its own cookie re-minted bound to that table. Now every beat writes the kiosk identity it came under onto the page's line (`kid` = `core.security.kiosk_device_id(kiosk_token)`: the `tid`, `legacy-<hash>`, or null with no cookie; both beat routes, the unseated one included), `page_dict` carries it as `kiosk_id`, and a changed identity repaints the panel. The row prints it under the address — «Пристрій {first six characters}», «Пристрій: старий кук» for a `legacy-` identity, «Пристрій: без кука» for none — and the station prints the same words beside its table code at the right of the header's second row (`StationHeader`; the bare `/station` under its sentences; nothing for none; the wall tablet, retired 11.11.2026, printed nothing). The move body carries `kiosk_id`, the bind body `kiosk_id` and `code` (the table the button named); `device_admin` refuses a press whose identity or table the line no longer shows with `PAGE_CHANGED` «Рядок ПК оновився — за цим номером тепер інший пристрій або інший стіл; перегляньте рядок і натисніть ще раз» and writes no command, and the panel re-reads the row. An explicit `kiosk_id: null` is checked too (the row said «без кука»). A press that cannot name its addressee is refused with `PAGE_STALE` «Оновіть сторінку «Пристрої» і натисніть ще раз — цей рядок застарів» and writes no command («В-76», M2-21a): a body without the field (a panel from before «СК-29»), and a line no beat has stamped yet (`Page.identified`: no `kid` key, so `kiosk_id` reads null and the row says «без кука» for a page that may hold a cookie). That press used to pass, the command waited for a beat that never came, and it expired with nobody told. The next beat stamps the line, so the sentence lasts a minute at most. `send_move(device_id, to_code, kid)` writes `{move_to, kid}`, and `record_beat` takes it in one Lua step (`station_pages._TAKE_ADDRESSED`: GET; the beat's own → DEL and hand it over; no `kid` field → DEL and hand it to nobody; otherwise leave it) — never GET then DEL in two trips, never a blind GETDEL. A beat under another identity is answered `{command: null}`, leaves the command for its addressee, and is logged at WARNING («command for page … is addressed to kiosk …, a beat came from …»). A command with no `kid` was written before «СК-29» and is nobody's («В-76»): it lived 180 s at most, so none is on the plant. The beat's answer carries `kiosk_id` for the corner; `pc_beat`'s re-mint still follows a delivered command only. **Ш-21, at each PC: порівняйте код у рядку з кодом у кутку екрана, потім «Закріпити».** Two `legacy-` cookies read alike, so a PC that says «старий кук» is bound by typing the password at its table's lock card instead. `tests/test_command_addressee.py`.

**Door 1, the leader's badge at the bench, is deferred with the badges** (decision 8 of 11.10.2026); when it is built it shares door 2's refusal and journal type.

### The first seat from «Пристрої» («О-4c», 24.10.2026)

Until «О-4c» a PC out of the box could be seated only by its sticker. The beat lived in `StationHeader`, which renders only once a table is open, and door 2's route sits behind the STATION gate, which wants a kiosk cookie — and a PC cannot hold one before a table, because the cookie is typed in at a table's lock card. So the PC's row on «Пристрої» read «Сторінку не бачили понад 3 хв» with «Перенести на стіл…» greyed, and on 24.10.2026 the owner stood at station-3 scanning a sticker that never reached the page, with no other way in.

- **The bare `/station` beats too.** The unhomed screen mounts `useStationBeat` with no code, and the page sends `POST /production/station/pc-beat {device_id}` — no code in the path — once on load and every 60 s, as a seated page does. `station_pages.beat_unseated` writes the same `pc:<id>` line with `code: None`, the same `pc:addr:<ip>` index and the same 180 s; the answer is the table beat's, the move waiting for that id or nothing. Touches are dropped: the counter is per table.
- **Why the LAN alone** (`station_lan_gate`): the cookie cannot exist yet, and what the route does needs no more. It keeps a three-minute line under an id the page minted itself, answers only a move addressed to that id, sets no cookie, reads no table, and says nothing about any other page. The rate class is the table beat's own `pc_beat`, per page, plus `pc_beat_unseated_addr` (60 in ten minutes per address), and a line already written from another address is left alone — the review of 24.10.2026, `docs/auth.md`. **The kiosk password stays the only door into work**: a move takes the page to `/station/<code>`, whose own GET is behind the STATION gate, so an unlocked PC meets the lock card there exactly as after a sticker. The safety argument is in `docs/auth.md`, «The factory-LAN policy».
- **The panel.** A matched page with no table reads «ПК ще не знає свого стола, бачили {n} с тому» (`station_pages.PAGE_UNSEATED`, carried as `state_uk`), and «Перенести на стіл…» offers every active table — there is no current one to leave out. An unmatched one appears under «Сторінки без ПК у списку», sorted first. The move is door 2's own: the same refusals (a held target, a switched-off table), the same `MANAGE_DEVICES` and `station_command` bucket, and one journal line, «Поставив ПК «{label}» за стіл «{to}» (ПК ще не знав стола)», because there is no table it leaves.
- **The page moves itself as a sticker moves it**: `writeHomedCode(move_to)`, then `/station/<move_to>`. The unhomed screen says so in one line: «Або попросіть керівника: «Пристрої» → цей ПК → «Перенести на стіл…»».

**A sticker on a PC with no kiosk cookie is refused today** — found while building «О-4c», not changed by it: the homing hook asks `GET /station/<code>` before it homes, a PC with no cookie gets the 401 «Стіл заблоковано. Введіть пароль планшета.», and the bare `/station` has no unlock card to type it into. Until that is decided, the panel's door is the one that seats a brand-new PC; a move navigates first and meets the lock card on the table's own page.

### The unhomed screen is never silent about a scan («О-4d», 24.10.2026)

The station-3 morning had a scanner that beeped and a screen that said nothing: a burst without Enter was dropped by `useWedgeScanner`, and anything that is not a sticker was dropped by the homing hook. The bare `/station` now answers every scan with a sentence that stays until the next scan (no toast; the homing hook's own sentences stay there too, while on a work screen they still clear after ten seconds):

- **«Сканер надрукував «…», але не надіслав Enter. Увімкніть у сканері суфікс CR (Enter) — стандарт сканерів, розділ «Суфікс».»** — at least six keys came at a scanner's pace and nothing followed for 400 ms. The scanner is not configured to the standard (`docs/scanners.md`, the «Suffix» row): re-program it from its manual. The quote is the first 24 characters of what it typed. `useWedgeScanner`'s optional `onIncomplete` reports it here. **Since «СК-12» (28.10.2026) every work screen says the same sentence** — the hook raises it as a `no-enter` notice for any caller with `notices`, and `LastScanFeedback` draws it above the last scan with the refusing tone, until the next scan. The owner on 28.10.2026: a scanner that beeped at a work table and a screen that did not change at all. So on any station, a beep with no sentence and no change means the keys never reached the page (`docs/scanners.md`, step 3).
- **«Прочитано «…» — це не наклейка стола. Потрібен QR наклейки з адресою …/w/<код стола>»** — a whole scan, ended by Enter, that is not a sticker: a pack's label, a vendor's barcode. The scanner works; the person is holding the wrong code. The work screens keep their silence here, because a serial is their business.
- **«Спершу відскануйте наклейку стола, потім бейдж»** — a badge, on this screen where there is no table to seat anybody at (M2-21a, F13).
- **The server's own sentence** — a sticker whose `GET /station/<code>` failed: off the factory LAN, the kiosk lock (above), or «Стіл «…» не знайдено — перевірте наклейку.» for a code no table has. A switched-off table does not fail the GET: the PC homes and the table's own screen says «Стіл «…» вимкнено. Попросіть керівника зміни увімкнути його.»

### A table the server no longer has («СК-13», 28.10.2026)

`/station/<code>` answered 404 — a table renamed («Т-И», 24.10.2026) or retired under a PC that still opens the old code — used to be a dead end: the page drew the server's sentence and nothing else, mounted no beat, so «Пристрої» could not move it, and the sticker wanted two scans within ten seconds, because the homing hook took the dead code for a working bench. Now `StationApp` treats a 404 as unseated: it draws the bare `/station`'s unhomed screen with the server's sentence («Стіл «…» не знайдено. Перевірте QR на столі.») above it, beats as a PC with no table (`pc-beat` with no code, so «Пристрої» lists it as «ПК ще не знає свого стола» and its move works), and hands the homing hook an empty code, so the **first** sticker homes the page. The remembered `station.code` is forgotten only when it is the missing code (`forgetHomedCode`), so a reboot opens the bare `/station` instead of the same 404; a PC remembered at another table keeps it. The poll goes on asking: a table created again under the old code brings the page back by itself.

### The screen flashes («СК-14», 28.10.2026)

The owner on 28.10.2026: on a scan the whole screen must light green or red for a moment, so people know from the corner of their eye whether it went through. Every scan at a station — the four work screens (assembly, welding, soldering, testing) and the bare `/station`'s sticker scans — flashes the **whole viewport**. **Green** (`bg-success`): solid for 150 ms, then a 600 ms fade to nothing — a recorded scan, credited or not, and a sticker that homes the page. A defect the testing bench records is **red** with its sentence, as a defect written at a work table is («ВТК-1», 29.10.2026: it flashed green until then). **Red** (`bg-danger-solid`): solid for 250 ms, then held at 30 % for 1 750 ms with the sentence large and white on a red card in the middle, then a faint trace (8 %) with the card still up, and the whole of it gone **eight seconds from the scan** («Р-27p», below) — a refused scan, a defect written («Брак», «КЯ-1»), a burst without Enter («СК-12»), a short burst («СК-6»), a sticker refused, and a scan on the bare `/station` that is not a sticker. Under `prefers-reduced-motion: reduce` there is no fade: the steps change on the same clock. Each new scan restarts it from solid. The timings live in one table, `scanFlashCue.FLASH_TIMING`.

#### The refusal card's life and the printer's test label («Р-27p», P-163, 27.11.2026)

The owner's photo of 25.11.2026: a refusal card left on a table's glass for minutes, because «until the next scan» never came. Now:

- **It ends.** Solid 250 ms + rest 1 750 ms + hold 6 000 ms = eight seconds from the scan, then the card and the trace leave together.
- **A touch takes it down.** After the solid quarter-second a `pointerdown` anywhere (a capture-phase, passive listener on `window`) closes it, and the touch still does its job — the layer stays `pointer-events-none` and nothing is cancelled, so a press on «Брак» closes the card and opens the form. A finger already on its way during the solid step does not erase the red. Escape closes it; no other key does, because the scanner types as a keyboard.
- **The sentence stays readable.** «Останнє сканування» draws the refusal as a visible red strip (`border-danger bg-danger/10`) with «Прочитано: № … · ЧЧ:ХХ», wrapping, until the next scan; the tile under it is the pack before, dimmed. A scan kept on the device keeps its yellow strip.
- **The printer's test label.** `0000000000` (`core.serials.ALL_ZERO_SERIAL`) at `/production/scan` answers **200** `{diagnostic: true, detail: "Сканер працює. Це тестова етикетка принтера — виробу за нею немає."}` right after the table is found and before every holder and stage rule: no event, no refusal row, no counter, no refusal streak, live or replayed from the outbox. The route's rate limiters run before its body, so a test label counts toward them like any scan. The station draws the `neutral` tone: no wash, a card on the raised surface «Сканер працює» / «Це тестова етикетка принтера, не виріб.», gone after four seconds or a touch, the accepting tone (never the refusal's), and a neutral strip in «Останнє сканування» that leaves the pack before it bright. «Брак» keeps the last real pack. `/production/test-result` and the floor-defect route keep their refusal of the all-zero serial — a test or a defect needs a pack. A switched-off table still answers its 409 first. There is no phone scan route; the handheld source at the table door is covered.

`ScanFlash.tsx` is mounted once by `StationApp`: `fixed inset-0`, `pointer-events-none` (a scan never stops the next tap), `z-[999997]` — one rung under the update banner and `Modal`, so an open «Брак» form is never covered — and `aria-hidden`, because the card under it already announces the same sentence. The flash is raised (`scanFlashCue.useScanFlash`) where the scan's answer is already received: `LastScanFeedback` hands on the very `StationFeedback` object and scanner notice it shows and plays the tone for, the homing hook raises green on a home and red on a refusal, and the unhomed screen raises red with its own sentences. The prompt for a second sticker scan and «Це наклейка цього стола.» flash nothing — the first is half a move, the second moved nothing. A slow burst flashes nothing of its own: it arrives with the scan's answer. The sound and the card are unchanged. The phone is out of scope (and so was the wall kiosk `/tablet`, retired 11.11.2026).

### One screen («СК-17», 29.10.2026)

The owner on 29.10.2026: the table's screen (and the wall tablet, until it was retired on 11.11.2026) is **one screen** — no scrolling, no zoom, sized to whatever the glass is (a 1024×768 mini-PC panel, a 1280×800 tablet, a 1920×1080 monitor, a portrait 800×1280), minimal and readable from the next table.

**The frame.** `STATION_ROOT` (`stationStyles.ts`) is a grid of exactly the dynamic viewport — `h-dvh overflow-hidden`, rows `auto / minmax(0,1fr) / auto`: the header, the work area, the actions row. Every child sits in an explicit `row-start-N` (an unplaced child would open an implicit fourth row), and every track child carries `min-h-0`, so a long list shrinks into its own box instead of pushing the actions off the screen. Whatever has to scroll scrolls **inside itself** (`STATION_SCROLL`): the orders list, the printed batch, the strips under the scan tile, the instructions sheet, the cabinet, a modal's body. The run card's ticks are **not** on that list since «Р-27t» (below, under the confirmation card). `STATION_SCROLL` draws its scrollbar always (`station-scrollbar` in `index.css`, 03.12.2026): 12 px, a muted-ink thumb on the raised track, its gutter kept free, no fade. Chrome on a tablet hides its own until the finger is already moving, so a list that went on looked like a list that ended.

**No zoom, three layers**, all on `/station*` only and all removed when the page is left (`features/stations/kioskViewport.ts`, `applyKioskViewport`; `/tablet` carried them too until «СК-9b», 11.11.2026):

1. the viewport meta becomes `maximum-scale=1, user-scalable=no` (the office, `/` and `/w` keep zoom — WCAG 1.4.4 holds there, and a kiosk at arm's length has the station scale instead);
2. `touch-action: none` on the root (`html.kiosk`, and `touch-none` on the station and tablet roots), with `pan-y` on the inner scroll boxes and on `[role='dialog']`, so a finger scrolls a list and never pinches the page;
3. `overscroll-behavior: none`, so a swipe at the end of a list does not drag or bounce the page. Chromium's own `--disable-pinch` («СК-16») is the fourth, on the kiosk unit only.

**The scale.** Sizes are the `--text-st-*` and `--spacing-st-action` tokens in `index.css` (`docs/frontend.md`): `clamp(floor, N vmin, ceiling)`, so the same screen fills a 1024×768 panel and a 1920×1080 monitor without a breakpoint. The serial is the largest figure on the screen; the action buttons are at least 64 px.

**The header is one line**: the table (the bench's kind before it from 1280 px), the person and the post, «Мій кабінет», «Звільнити стіл» as a small outline button, «QR входу», the printer as a dot (its sentence goes to the strip when it will not print), the connection. Under it a fixed-height **strip row** holds, in priority order, the badge's release question, the badge refusal, the homing word, the printer sentence, the norm clock or today's plan — the row is there when empty, so nothing below it jumps when a strip appears. What gives way on a short line: the kind, then the post — never the name. A portrait screen wraps the buttons to a second line instead.

**The scan tile** (`ScanTile.tsx`): the article on the article's own colour («Ж-8», `battery.color` `{bg, fg}`, an inline style because it is data; the neutral raised surface when the article has none), «рев. NN» small beside it, the serial under it in tabular figures, grouped exactly as the unit label prints it (`scanTileParts.LABEL_SERIAL_GROUPS` — today one unbroken run of ten, `label_render.py`). The day's two counters stand small under the strips. The article's picture is beside the tile, contained, at most two fifths of the width. A refused scan is a red strip above the tile, and the tile under it is the **previous** pack, dimmed — the last good pack stays readable and nobody can take it for the answer. The whole-screen flash («СК-14») is unchanged.

**The instructions** are a tab on the right edge, «Інструкції», vertically centred; it opens a sheet over the right side that scrolls inside itself and closes on «Закрити» or a tap outside it. It opens on «Допомога за столом» («ПГ-5b»: «Початок зміни» and the five groups of what to do when something does not work), the table's own instructions under it; every «Що робити?» on the screen opens the same sheet at its card (see «Допомога за столом» below). It no longer remembers being open: a sheet that reopened after a restart would cover the next person's scan tile.

**The login code has two states.** With nobody at the table and nothing scanned yet, the work area **is** the login code (`LoginQrTile`): «Стіл «…» вільний», the code, and one sentence on what to scan. The first scan, or a person sitting down, collapses it into the header's 44 px «QR входу», which opens the code in a `Modal` beside «Увійти паролем». The bind code of a bench without a stage stays that screen's own; the login code is behind «QR входу» there too.

#### The free screen and the planned person («Р-27n», P-165, 27.11.2026)

The free tile itself has two states since «Р-27n» — the owner's grid **B, «дві половини»** (card «В-129», 26.11.2026; grid A was not built):

- **Nobody planned** (`data-testid="free-table-open"`): the code large in the centre, «Стіл «…» вільний», the how-to, «Сідає будь-хто з постом: …» (today's plan's posts, else the table's own `allowed_posts_labels`; nothing for an open table), the plan's note, «Код оновлюється сам».
- **Somebody planned** (`free-table-planned`, `PlannedTile` in `StationLoginQrCard.tsx`): the code on the left with one line under it («Сісти за стіл з телефону», or the sign-in or the error in its place); on the right «Стіл «…» вільний», the overline «Сьогодні за цим столом» and the person: the photo 3:4 as tall as the code, the full name (`text-st-title`, wraps, never cut) and the post (`text-st-header`, muted) beside it — under it where the half is too narrow (1024×768). The note and «Розсадив: …» stand under the post. Two or three people share the code's height in equal rows; the code never shrinks for them. The measures are the approved picture's: the tile is measured (`ResizeObserver`), a 96 px band above the code, 44 px for the line under it, side = min(height − 140, 46 % of the width, 56 % of the screen's height) — never below the picture's 52 % at 1280×800, and the width it leaves lets a patronymic stand beside the photo on the tablet. The name goes beside only when its longest word fits the column at the title size (`nameFitsBeside`), so a long double surname goes under rather than being cut mid-word. The fit cases (`e2e/station-fit.spec.ts`, «Р-27n») prove one person, a long name and two people at every size: the code's minimum side, beside at 1280×800 and 1920×1080, under at 1024×768, no clipped line.
- **The face** comes through the kiosk's own narrow read, `GET /production/station/{code}/people/{worker_id}/photo?size=full&v={photo_version}` (STATION gate, `production_service.station_person_photo`): 200 only for a person on the floor (not archived, not hidden) who is in today's plan for THIS table or seated at it now, and only to a kiosk cookie bound to this table — a cookie bound to another table, and a cookie with no table claim at all (the wall tablet's, or one minted before «СК-28»), fail closed; anything else — another table's person, yesterday's plan, a hidden person, no photo — is the same 404 «Фото не знайдено». `Cache-Control: private, max-age=43200`, half a day, because the permission is daily. No photo, or a refused one → the initials in the same box (`AvatarInitials`), never a torn image.
- **«Брак» exists only while somebody is seated** (`view.binding`) at the assembly, welding, soldering and testing tables (the testing bench's line about it goes with it), and the header's «Сьогодні за цим столом: …» line leaves while the tile is up — the big block says it. The seating rules are unchanged.

**The actions row**: «Брак» solid red (at the testing bench beside the sentence «Скан записує «Готово». Для браку спершу натисніть «Брак», потім відскануйте виріб.» — its «Готово» button left with «СК-15», because the scan is the verdict); printing, «Передрукувати» and «За замовленням» / «За виробом» outline; all at one clamp height and without icons. A free assembly table opens on the login code and its pick lists are behind the two toggles; a pressed toggle pressed again returns to the scan.

**The fit check.** `npm run e2e:fit` (from `Frontend/`; `e2e/fit.config.ts`) opens both pages in Chromium at 1024×768, 1280×800, 1366×768, 1920×1080 and 800×1280, in both themes, in every state a person meets — a free table, a person at it, after an accepted scan, after a refused one, the unhomed and the locked screens, the assembly run card, and each tablet screen (password, code, waiting, role, run length, printing, result). It asserts that neither the document nor the kiosk root scrolls and that nothing visible lies outside the viewport, and saves a screenshot per case. For the owner's eye it also photographs, at 1024×768 and 1280×800 in both themes, the flash at its peak and the screen it leaves after a good and after a refused scan (`…-scan-ok-peak.png`, `…-scan-ok-settled.png`, `…-scan-refused-peak.png`, `…-scan-refused-settled.png`; the solid step lasts 150 ms green and 250 ms red, shorter than a screenshot on a busy machine, so the case holds back the page's timers of exactly the flash's delays while it takes the shot, releases them with the same delays after, and checks the layer was still up — ScanFlash itself is untouched), and records one ≈ 12 s video per screen and theme (`…-scan-video.webm`): a free table, a sign-in, a good scan, a refused one, a good scan of an article of another colour group. It needs no backend: the Vite dev server is its own, every `/api/` request and the `/ws` socket are answered in the browser from `stationFixtures.ts`, and a request it did not answer fails the case. A host check before a station change ships, not a CI gate (`docs/testing.md`).

### The screen says when it is not listening («СК-26», 30.10.2026)

A wedge scanner types into whatever window holds the keyboard focus, and the station hears it on the document (`useWedgeScanner.ts`) — so a page without the focus hears nothing and, until «СК-26», said nothing: the soldering laptop of 30.10.2026 (a normal browser on `/station/s1_0`, not the kiosk unit) polled and beat for 50 minutes after a reboot while no scan reached it. `useScreenListens.ts` watches `document.hasFocus()`: when the document has been without the focus for 2 s, a line «Екран не слухає сканер — торкніться екрана» is drawn across the top of the screen, and any press on the page (`pointerdown`, `touchstart`, `click`, in the capture phase) asks `window.focus()` and focuses the station root (`tabIndex=-1`); the line goes the moment the focus is back. `focus`, `blur` and `visibilitychange` move it as they happen, a 2 s check catches a page that never had the focus at all, and `window.focus()` is asked once on load (the root takes the focus then when nothing else holds it). The line is `fixed` over the header row — it takes no height from the one screen above and never covers the scan's answer — opaque raised ground with the warning colour on the edge and the words, as `ViewAsBanner`, and under the scan flash's rung. Inside the kiosk unit's Chromium and the tablet's Fully Kiosk the document always holds the focus, so the line never shows there, and no device detection is needed. The office's half of the same case is «сканів немає N хв» on «Пристрої» («СК-26b», «Every device on the site»).

### The station asks for the article after every load («СК-19», 30.10.2026)

On 28.10.2026 thirteen packs were labelled as another article: the assembly station pre-picked the plant-wide «Поточний виріб», the run card showed its name, and nobody read it. Since «СК-19» `AssemblyStation` opens with **no article chosen** after every load. In the articles' pane («Друк без замовлення» since «Р-27x») the run card is not drawn, the print button stands in its place in the actions row disabled, with «Оберіть виріб — нічого не вибрано» under it, and two offers head the list: «Останній на цьому столі: 6S3P (вчора 14:50)» and «Поточний на заводі: …». One tap on either — or on any card in the list — is the pick, and the run card with its ticks opens as before. The pick lives for the page's life (a refetch of the view keeps it); a reload asks again.

**The one event that leads to «Поточний виріб» («У-8», 16.11.2026).** When an order's print closes — the page's own run answers `order_left: 0`, the half-minute poll reads the picked article at 0, or the server refuses with `order_item_full` — the order's card closes and «За замовленням» opens on a notice in place of the card (`docs/orders.md` «When the order fills»). With the whole order printed, the plant in mode `both` and its current product in production, the notice carries ONE large button «Далі — поточний виріб заводу: «{M}»». The tap is the pick: the pane turns to «За виробом» and M's run card opens with every tick empty. Nothing is picked without that tap — the button names the product the way the offers do, which is the rule above (card В-123 ★ a; the card opening by itself was refused as the move of 28.10 again). No current product: «Поточний виріб заводу не вибрано — зверніться до керівника зміни або старшого.» and no button; mode `order`: «Виберіть наступне замовлення.» A current product that is set but out of production is a case D4 does not cover, so it has no sentence of its own: the notice keeps its «Потрібно ще — зверніться до керівника зміни або старшого.» and shows no button, because the button would lead to a product that is not running. A newer poll that reads the article open again (a pack written off to «Брак») drops the notice.

The first offer is the newer of two facts (`tableArticle.ts`): the station view's `table_last_battery` — the article of the last «Зібрано» scan at THIS table in the last 30 days, the newest fact the server can pin to a table, because a unit carries no table and a label run no article — and the run this browser printed at the table, kept in `localStorage` (`station.lastArticle.<code>`). That memory names the offer and is never turned into the pick. An offer whose card is out of production is not shown. The plant-wide «Поточний виріб» keeps every other reader (the order pick, the TV); it only stopped choosing for the assembler. `e2e/assembly-print.spec.ts` checks that the print stays disabled across a reload until a tap.

## Signing a phone in at the table («СК-9a», 24.10.2026)

A phone with no cookie yet — a new person, or one whose cookie ran out — cannot open `/w/<code>`: that route wants a signed-in worker, and the only way to sign in is a live QR session. Until «СК-9a» only the wall kiosk `/tablet` drew one. Now every station screen does: the **«Вхід з телефону» card**, bottom-right below the work area (in the flow, not over it — a corner overlay would sit on the testing bench's verdict buttons), a 160 px code of `/?session=<sid>`, the caption «Вхід з телефону (перший раз)» and the line «Код оновлюється сам». It is on the free screen and on the occupied one (two seats: the second person must be able to sign in too); it is gone when the server answers `kiosk_locked`, because the page's lock card takes the screen.

**The two-scan flow.** A new person scans the login card, types a phone number or email once, and is signed in; the card says «Вхід виконано — тепер відскануйте код стола» for six seconds (with the name, unless the person is hidden) and draws the next code. Then they scan the table's own code — the laminated sticker, or the 320 px `/w/<code>` symbol a free bench with no stage draws — exactly as in the tablet era. The two codes were not merged into one `/w/<code>?session=<sid>`: the bind code is printed on paper at some tables, where a code that changes every 90 s cannot live. A phone that already holds a cookie does not need the card at all.

**The socket.** The code rides the station's existing `/ws` (`useStationLoginQr` on `useStationChannel`), refreshed on every open, every 90 s and right after each login (that was this card; since «СК-23» the table's code is redrawn every `refresh_ms` the server names, 30 s by default, `TABLE_QR_REFRESH_MS` — below). The mechanics and the limits are in `docs/auth.md`, «The station page is a kiosk too». Each login was logged as `on station:<code>` or `on tablet`; the plant's log showed no load on `/tablet` after the 09.11 deploy, and «СК-9b» retired it on 11.11.2026.

## One code at the table: signed in AND seated («СК-23», on dev 01.11.2026)

P-10 (decided on Fable 30.10.2026) replaces the two-scan flow above with one code. Both halves are on dev. The station draws the table's code where the «СК-9a» card was — the free table's work area (`LoginQrTile`), and the header's «QR входу» window while somebody works there — and the corner card and the bench-without-a-stage `/w/<code>` symbol are gone from the screen: one symbol per screen, and it is the one that signs in. The wall kiosk's `get_qr` stayed until «СК-9b» (11.11.2026) retired the kiosk with it.

**What the station screen says** (`features/stations/StationLoginQrCard.tsx`, `hooks/useStationLoginQr.ts`): the free tile «Стіл «{label}» вільний» / «Сісти за стіл з телефону» / «Наведіть камеру телефона на цей код — ви увійдете і сядете за цей стіл. Першого разу телефон попросить ваш номер. Без телефона — прикладіть бейдж до сканера столу або натисніть «Увійти паролем».»; the header window «Сісти за цей стіл з телефону» / «Наведіть камеру телефона на код. Якщо стіл зайнятий, телефон запитає, чи пересісти.»; under the code «Код оновлюється сам». A `table_qr_error` puts the server's sentence where the code would be. After a seat: «Вхід виконано — {ім'я} за столом», or «Вхід виконано — ви за столом» for a hidden worker, for six seconds — in the header's strip, since the taken table has folded the tile away.

**What the phone says** (`MobileAuth/MobileAuth.tsx` → `features/workplace/TableSeatScreen.tsx`): the scan opens `/?session=<sid>`. A live cookie is seated by `/auth/check` itself; without one the form asks for the number and `/auth/login` signs in and seats in one call. Then «Ви за столом «{label}»» with «Сканування на цьому столі зараховуються вам.» and «Відкриваємо ваш кабінет…», and the cabinet opens on «Стіл» 1.5 s later (or at «Відкрити кабінет»). An occupied table names the person first and offers «Пересісти сюди» — the same code again with `displace` and `expected_seat_id`, within the code's claim window; «Скасувати» leaves the person signed in, not seated, with the move still one press away. Refused, used or gone: the server's sentence as it came, «Ви увійшли в систему, але стіл не зайняли.» and «Відкрити кабінет». A code the server will not take at all (401/409 before sign-in) is said over the form, not as a toast.

- **The station asks** `{action:'get_table_qr'}` on its `/ws` — on every open, every `refresh_ms` (30 000) and at once on `qr_claimed` or `auth_success` — and draws `/?session=<sid>` from `{type:'new_table_qr', session_id, workplace_code, ttl: 60, refresh_ms: 30000}`. The table is the kiosk cookie's `tbl` (else the socket's one `station:<code>` topic), never the page's word: a frame naming another table answers `{type:'table_qr_error', message:'Ця станція прив'язана до іншого стола — оновіть сторінку'}`, and a station that knows no table `«Станція не знає свого стола — оновіть сторінку або прив'яжіть її в «Пристроях»»`. The LAN and kiosk-cookie gates are `get_qr`'s.
- **The first phone that opens it** makes the server send `{type:'qr_claimed', session_id}`: draw the next code now.
- **A seat** arrives as `auth_success` with `seated: true` and `workplace_code` (the name and, since «Ж-15c», `worker_id` blank for a hidden worker): «Вхід виконано — {ім'я} за столом» for six seconds, then the next code. A refused phone (occupied, «present today», the table's own rule) sends the station nothing.
- **The phone's side** — `/auth/check`, `/auth/login`, `/production/bind` with `session_id`, the refusals and «present today» — is `docs/auth.md`, «The table's one code».
- **The sticker `/w/<code>` stays** as the fallback: its bind needs a device proved at a table today (`require_floor_proof`), so a phone that has not scanned a screen's code today hears «Спочатку відскануйте код зі столу — так завод бачить, що ви тут». A dead screen is a dead scanner too — the badge and the PIN are that case's doors, and a PIN or badge session is born proved at its table.

## Phones at the tables (`/w/<code>`)

Each table has a laminated QR of `<PUBLIC_BASE_URL>/w/<code>` (`production_service.qr_base_url`, `https://svarog.net.ua` when the variable is unset). The variable is its own since «М-4»: `FRONTEND_URL` is answered three different ways in this repository — the LAN address in `.env.example`, the public name in the code default, a GitHub secret in the deploy — and a sticker bakes in whichever it was the day it was printed. A phone camera opens exactly what the symbol says, so the symbol says the public name and split DNS (`dnsmasq` on the server, «Pre-pilot step» below) keeps it inside the plant. A worker scans it with the phone camera and lands on `/w/<code>` (`features/workplace/WorkplaceBindScreen.tsx`), an ordinary signed-in route: the worker's own QR session, not the kiosk's. The phone names whoever holds the table now before offering anything. A free table offers «Зайняти стіл»; an occupied one opens «Стіл «…» зайнятий» with «Пересісти сюди» and «Скасувати»; a worker already bound elsewhere is told that the other table will be freed. «Звільнити стіл» asks nothing first, because it is undone by scanning the QR again.

**After the tap, the phone opens the person's own cabinet** («М», 17.09.2026). «Зайняти стіл» says «Відкриваємо ваш кабінет…», waits a second and a fifth so the table's name can be read, and goes to `/cabinet` on the «Стіл» tab; «Залишитися тут» inside that second cancels it. The redirect is armed by the tap and by nothing else: a person who was already bound — opening the page again, a focus refetch, the 30-second poll, or a second scan of their own sticker — stays on the card, with «Відкрити кабінет» to go there deliberately. A displaced person never redirects. The «Стіл» tab is the fifth tab of the cabinet and exists only while the person holds a table: it names the table, the printer beside it and its state, and at an assembly table it is where the labels are printed — the article, the quantity and «Друкувати», on the phone, on the printer at that table. The other kinds show that table's own counts and the last scans. «Звільнити стіл» is there too, and the tab disappears with the next answer.

The phone's three routes — `GET /api/v1/production/workplace/{code}`, `POST /bind` and `POST /release` — pass the BIND gate (`bind_gate` in `api/routers/production.py`), which checks the factory LAN first and then a signed-in worker. Since «СК-24» the network is no longer the phone's gate: a phone that has not scanned a screen's code today hears «Спочатку відскануйте код зі столу — так завод бачить, що ви тут», on the sticker page and on the cabinet's «Стіл» tab alike, said in place. A signed-out phone at the sticker is sent to the screen's code («Щоб увійти і зайняти стіл {label}, відскануйте код з екрана цього стола»), because the sticker no longer signs anybody in.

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

- **The button.** The station header carries «Увійти паролем» (`features/stations/StationHeader.tsx`) whoever holds the table, because an occupied table is a question the login itself asks. It opens `StationLoginModal` (`features/workplace/StationLoginModal.tsx`): «Табельний номер», «Пароль для столу» (digits only, at most six), «Увійти і зайняти стіл» and «Скасувати». Under the fields, and in the «QR входу» window above its «Увійти паролем», stands «Пароль для столу задають у «Мій профіль» на телефоні або у відділі кадрів.» («СК-55» E10): the person at the keyboard may have none yet. The header's own button gets no line under it, because the header's first line never wraps.
- **Signing in is taking the table.** The route calls `production_service.bind_worker` and answers with the phone's own result. A free table is taken, the modal closes and the header shows the name. A table somebody else holds opens «Стіл «{label}» зайнятий» with that person's initials, name, post and «за столом з …», the line «Якщо пересядете сюди, сканування на цьому столі зараховуватимуться вам.», and «Пересісти сюди» / «Скасувати». If a third person sat down between that screen and the press, the server answers with whoever is there now and the modal puts «За столом тепер інша людина. Перевірте ім'я, перш ніж пересідати.» above the new name. A person already bound at another table is moved, exactly as from the phone: that table is freed.
- **The refusals.** A wrong payroll number, a person with no PIN, a wrong PIN and an archived person all get one sentence, on purpose, and the station adds no hint to it: «Номер або пароль невірні. Пароль для столу задається у «Мій профіль» або у відділі кадрів.» The PIN field is emptied after every refusal. The route sits behind the STATION gate and takes the table through the same check a scan does, so the gate's and the table's sentences in «When a station refuses» apply word for word: a table switched off refuses the login as it refuses a scan.
- **Two limiters**, both answered «Забагато запитів із цього пристрою. Спробуйте знову через {n} с.»: `station_login`, 10 attempts per 10 minutes per address (each station PC is its own address), and `station_login_number`, 10 misses per hour per payroll number, whichever station types it. Unknown numbers count as well. The second is the one a worker meets: ten wrong tries on one number keep that number off every station keyboard for up to an hour. Since «СК-55» (E2) it counts misses only: a right entry hands its hit back, so right entries never lock and nine misses still let the right digits in (`docs/auth.md`). The phone at the table's QR is not behind either counter, so it still seats that person.
- **It forgets after 60 seconds.** Anything typed, or the occupied step, left untouched for 60 s (`STATION_LOGIN_IDLE_MS`) is cleared and the modal closes. A number and a PIN left behind «Пересісти сюди» on a shared PC would let the next passer-by seat an absent person and unseat whoever works there.
- **A post that signs in with a password and Telegram is seated, not signed in**, `senior` included. The table is theirs and their scans are credited, but the station gets no session of theirs: a PIN is a weaker credential than the pair their own account asks for.
- **Everyone else leaves a device on the station, and it ends with the seat.** A `bound` answer also puts that person's own 12-hour session into the station's browser, listed among their devices as «Стіл {code}». It is revoked with «Автоматично (стіл звільнено)» the moment the seat ends: «Звільнити стіл» on the phone, somebody else taking the table (by phone or by PIN), the person taking another table, or the 23:50 close (`production_service._end_station_sessions`; why is in `docs/auth.md`).

## Taking a table with a badge («Т-1»)

A badge is a sticker with a QR the station's own scanner reads (`docs/auth.md`,
«The badge»). It does what the table PIN does, with nothing typed, which is what
a tablet without a keyboard needs.

A phone can be the badge too («Т-7», `docs/auth.md`, «The badge on the phone»):
the same twenty-five digits to the scanner and the same route. Since «Т-9»
(06.11.2026, plan P-70) the first read claims the code, and since «Т-10» (plan
P-74) the claim is the kiosk's that read it (the kiosk cookie's device id), not
the table the page names: on that kiosk it is good for every step of its 90
seconds, on any other it is dead. So the card still on screen answers both second
steps exactly as a printed badge does — «Пересісти сюди» after `occupied`, and the
second scan after `held` that frees the table — and neither is counted as a
refusal, while a photo of it shown on another kiosk is refused. A new seat and a
release spend the code; a seat the table refused (a bench for another post, the
day plan) hands it back, and the same card takes the right table on any kiosk.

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
- **With the station offline** the badge is refused at once with «Немає мережі:
  нічого не надіслано…» and the refusal tone, and is never kept («АУ-1»,
  24.12.2026). Paused, it used to block every later badge at that table and
  take the table by itself when the link returned. Unlike a scan it has no
  outbox: who sits here is true now or not at all.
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
  seconds: «Бейдж не діє. Зверніться до бригадира.» («СК-55» E3). A dead
  phone code — expired, spent, or claimed on another kiosk, minted in the last
  fifteen minutes — says the phone's own sentence instead («Т-11»): «Код із
  телефону вже не діє. Відкрийте «Мій бейдж» ще раз і покажіть новий код.»
- **The free-table line** reads «Стіл вільний» (`StationHeader.tsx`); the
  sentence that names the badge, the phone and «Увійти паролем» stands under
  the table's code in the work area (`StationLoginQrCard.tsx`).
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
- **The screen says it before anybody scans.** `GET /production/station/{code}` and the phone's `GET /production/workplace/{code}` carry `plan` (`people` with name, `post_label` and photo version — never the payroll number, since the «И-6» review —, `posts` as labels, `note`, the containing frame's label for display, `reserved`, and since «Р-27n» `seated_by`: the saver of today's own plan, only when that copied name is exactly one person on the floor and nobody hidden or archived carries it — never for the standing plan), null for an open table with no note. The station's free table draws the planned person large on its tile since «Р-27n» (above, «The free screen and the planned person»); its header adds «Сьогодні цей стіл — для: {посади}», and «Сьогодні за цим столом: {ПІБ}» only where the tile is not up; the phone's table screen draws the same with the face, and a phone at a reserved occupied table sends `/bind` for the refusal instead of opening the displace dialog. The cabinet's table list (`tables_for`) refuses by the plan without a name — «Стіл закріплено за іншою людиною» (the «И-6» review: the list reaches every signed-in phone); the single table's `/bind` refusal keeps the names, and a post rule keeps its labels.
- **Neither view carries the occupant's payroll number** («И-6h», 23.10.2026). The station's `binding` and the phone's `occupant` (and `/bind`'s answer, and the panel's table list - one `bound_worker_dict`) are `seat_id` (the sitting's own key, `docs/auth.md` «A sitting has its own key»), `worker_id`, name, post label, photo version and `bound_at`: the number is half of the table-PIN login and is issued in sequence. `worker_id` is null beside the word «приховано» («Ж-15c», 26.12.2026). A phone recognises its own seat by `worker_id` against `worker_pk`, the card's own id that `/auth/check`, `/auth/login` and `/foreman/check-session` answer beside the payroll number and the auth store keeps as `workerId`.

## Stealth on the hall screens («И-6j», «В-29», 24.10.2026)

A hidden person (`workers.is_hidden`), or an archived one the 23:50 close has not released yet, can still sit at a table. Several surfaces would name him to whoever looks, and each now goes through `core/stealth.py` — `HIDDEN_NAME` («приховано»), `sees_hidden(viewer)` (= `has_supervisor_authority`, «Керівник зміни» and up) and `mask_person(viewer, worker)`; the warehouse and «Доступи» import the same two names, so there is one gate and one word.

- **Who reads the name.** The person himself and a supervisor read the real name, post and photo. Everybody else reads «приховано» with no post, no photo and, since «Ж-15c» (26.12.2026), no `worker_id`: the id beside the word named him to whoever read that id elsewhere. The phone's «is this me» («И-6h») still holds, because nobody is masked from himself, and the table is told taken by `seat_id`. No payroll number anywhere, as before.
- **The surfaces.** (a) `/bind` and the panel's seat: the plain `occupied` answer's `occupant` is masked for whoever reads it - the actor at the panel (`seated_by`), else the person sitting down; the reserved table's refusal (`table_reserved_occupied`) for a concealed holder is «Стіл «{label}» зайнятий. Пересадити може керівник зміни — з панелі або з плану на день» — no name and no time, in the `SEAT_NOBODY` style. (b) `station_view.binding`: the station has no viewer, so a concealed occupant is «приховано» on the wall, his own table included. (c) `tables_for` (the cabinet's list): held entries masked unless the entry is the reader's own or the reader `sees_hidden`. (d) `phone_workplace.occupant`: the same rule. Since «Ж-15c» (24.12.2026) also (e) the panel's table list, `list_workplaces(db, reader)`: `VIEW_PRODUCTION` opens it below the gate; (f) a scan at the table: «Зараховано: приховано.», with the event's `worker_name` and `credited` masked, a replayed answer too, while «Брак» sent from the holder's own cabinet names him to himself; (g) `station_view.last_scan`: the word, with `seat_id` still saying the pack is of this sitting.
- **What stays as it was.** The panel's release answer names nobody (`release_table`: the table alone), and the journal's lines keep the real name; the personnel canvas (`day_plan.on_the_floor`, rank ≥ 5) is unchanged. The frontend draws what the server sends — masking there would still let the name leave the server.
- **The table read is counted per person.** `GET /production/workplace/{code}` carries `RateLimit("workplace_view", 240, 600)` keyed by the signed-in person (`cookie_worker_subject`; the hall shares one NAT, so an address limit would be the whole plant's). The phone polls one table a few times a minute and a foreman walking the hall opens perhaps thirty in ten minutes; 240 is four times that. The 241st read answers 429 «Забагато запитів до столів — зачекайте хвилину». It stops one account scraping the hall's seating; a signed-in person on the LAN may still look at any one table, as the hall itself shows who sits where.

## The cabinet on the table's screen («Т-2a»)

The pilot's assembly tablet runs `/station/<code>` itself, so the seated person's own controls have to be on that screen and not only on their phone (option C of the comparison of 02.10.2026, plan «Batch Т»). **The seat opens the reads, the key opens the writes.**

- **«Мій кабінет»** stands in the station header while somebody holds the table (`features/stations/StationHeader.tsx`). It opens a side panel, not a dialog (`features/stations/StationCabinet.tsx`): the scan surface stays live and visible beside it, and a burst while the panel is open still records the pack and flashes its result line.
- **What the panel shows depends on this browser, not on the seat.** It asks `GET /auth/profile/table` with whatever worker session the station's browser holds. When that session holds THIS table — the 12-hour «Стіл {code}» session the table PIN or the badge opens — the panel mounts the phone's «Стіл» tab (`MobileAuth/components/TableTab.tsx`): release, the person's own print run, today's scans. Otherwise (a 401, or a session for another table) it shows the read half: the name, the post, the table's count today, and «Введіть PIN…» with «Ввести PIN», which opens the PIN modal above. A person seated by phone therefore types the PIN once to manage the table from the screen, or keeps using the phone — the screen never acts as somebody who did not touch it. The badge («Т-1», above) opens the same session in the same slot and opens the panel by itself.
- `/api/v1/auth/` is already outside the client's dead-session rule (`api/client.ts`, `PUBLIC_401_PREFIXES`), so a station with no worker session asking the question is not sent to the login screen.
- **It closes itself.** Three minutes without a touch (`TABLET_IDLE_SECONDS = 180`; pointer and wheel events only — a scanner burst is keys and keeps nothing open) close the panel; the seat stays. A seat change closes it at once: the panel is held for one person's id, so the next person never inherits it. Today's scans on that tab are cached under the same id (`authKeys.myProductionAtStation`), because no logout clears the cache between two people at one table: the last person's list is never drawn for the next one, neither before the refetch lands nor after it fails.
- **A scan is classified once** (`features/stations/scans.ts`, `classifyScan`): ten digits are a unit, a table sticker is the PC-move gesture of «О-4» and is left to the homing hook, twenty-five digits are a badge and are left to the header's seat hook («Т-1»), anything else goes to the server, whose refusal names the repair.
- **The person sees the short number, the machine keeps ten digits** («З-12», 31.10.2026, owner card В-52 ★ a). The column, its CHECK, the QR payload, the wedge path, `classifyScan` and the detector's lengths are unchanged — no migration, every printed label still reads. Every place a person reads the number shows it without its leading zeros, «№ 2808» for `0000002808` (`lib/serial.ts` `serialForPeople`, the twin of `core/serials.py` `serial_for_people`): the scan tile and the lines under it, the outbox list, the run's list and «Передрукувати», the phone's «Стіл» tab and «Мій день», «Знайти виріб», the racks, the defect shelf, «Сканування» and the КЯ-15 strip's tooltip, «Звірка», the moves panel. Every place a person types it takes 1–10 digits and «№ 2808» and left-pads them (`readTypedSerial`/`padSerial`; the server's `pad_serial` on `GET /production/units/{serial}/timeline`): Luhn ignores leading zeros, so «2808» carries its own check digit and a wrong one is refused by name. The scan route never pads — a wedge read that lost digits stays a malformed read — and the «Брак» field pads only what a person could have typed (a run starting with zero that is not ten digits long is sent as read). Left at ten digits on purpose: the stored journal lines (`Скан 0000002808 …` are records; the journal search pads «№ 2808») and the server's own sentences (refusals, «Брак записано: …»), which still name the ten digits.

## The pick by order and the card after a scan («У-4», «У-4a»)

The rules live in `docs/orders.md` («The pick by order at assembly»); this is what the floor sees.

- **The assembly table picks a run from an order.** One button in the actions row, «Замовлення», opens the orders' list (the default when an order is in work). Printing without an order is «Друк без замовлення» at the foot of that list, and «Назад до замовлень» leads back: until «Р-27x» (14.12.2026) two buttons «За замовленням» and «За виробом» stood side by side and the floor pressed one for the other. With `assembly_pick_mode = order` the button at the foot is gone and an empty list reads «Замовлень у роботі немає — зверніться до бригадира.» Each order shows its number, customer, the customer's number, the due date and, when the shelf is short, the stock sentence; each article shows its thumbnail and «залишилось N з M». Since «У-8» an article with nothing left is a line with a tick, «надруковано все — M з M», not a button; orders printed in full fold into one quiet line at the foot; and the orders' list is the default pane only while some order has something left to print. The list is polled every 30 s; a poll that fails keeps the rows and stays pressable, with one line under an amber edge above them that they are the last ones read and «Завантажити ще раз» (`docs/frontend.md`, «A poll that fails keeps what it had»). The article list does the same.
- **Either tab opens the same confirmation card** (`RunConfirmCard.tsx`): the model turning for twelve seconds (else the photo, else «Моделі й фото цього виробу ще немає.»), the article, the order line, a row to tick per fact the bench can check (the cell code on the box, the holder's S×P count, the look), the quantity (by order, held to what the order still needs since «У-8»), «Друкувати N етикеток» — disabled until every row is ticked — and «Ні, інший виріб». The ticks reset each time the card opens and after every printed run.
- **The check rows never scroll; what gives way, and in which order («Р-27t», P-178, 03.12.2026).** The reason is the director's report of 02.12.2026 from the pilot tablet (SM-X200 in Chrome, table a1_1, the table's PC off): the three-line printer notice and the quantity left the rows «Звірте з тим, що на столі» one row of height, they scrolled inside it, and no scrollbar said so, while «Друкувати» waits for every row. The rule, at every viewport from 1024×560 up:
  1. **the picture** shrinks, and the quantity moves under it, so the rows have the whole right side; under 112 px of height the picture leaves and the controls take its place;
  2. **the long printer notice** folds to the server's one line, `folded` (the cause and the repair), in the header strip, in place of the short «Принтер: …», so it is said once (`docs/printing.md`); the last run's tiles under the card close and their heading stays;
  3. **the gaps** go to their floor: 4 px between rows and inside the card's edge, 48 px for a row, «−» and «+».

  Never: a check row, «Підтвердіть N пункти вище», the quantity, «Друкувати N етикеток», «Ні, інший виріб», the refusal, the «Увага» line, the article band. Below 560 px the card's body scrolls **as one box**, never the rows alone. Steps 1 and 2 hang on the variant `st-short` (the card is open and the screen is at most 1100 px tall, or portrait: the station scale grows with the glass, so a 1080p monitor was as full as the tablet), step 3 on `st-tight` (660 px or less, or a 4:3 and 5:4 screen); both are in `index.css`. The proof is the «confirm card» block of `e2e/station-fit.spec.ts`, which measures every part against the box that clips it; `RunConfirmCard.test.tsx` refuses `overflow-y-auto` around the rows.
- **Every station draws the article after every scan** (`LastScanFeedback.tsx`): the model or the photo, «Присвоєно № …» or «№ … — {stage}», «Перевірте: той самий виріб?». A pack of another article than the scan before it on this station today draws «Інший виріб, ніж попередній: було A, зараз B» (`scanWatch.ts`); it never refuses. The first pack after a printed run holds «Перший виріб партії: звірте з моделлю» until the next scan.
- **The scan card's model fills the card («У-4c», 24.10.2026)** — the owner's «b» on В-38: a bigger model in place, no separate window. `LastScanFeedback` passes `wide` to `BatteryPreview`, which gives the model box, the photo and the «Модель відкривається» fallback the card's full width and the height `h-[clamp(224px,45vh,420px)]`; the serial line and «Перевірте: той самий виріб?» stand under it. The height is clamped rather than fixed because the same card runs on two screens: 45vh is ≈ 345 px on the 15″ station screen (1024 × 768) and ≈ 360 px on the 10″ table tablet (1280 × 800), which leaves the serial figure above and the phrase below on screen without scrolling; 224 px is the floor (never smaller than before) and 420 px the ceiling, so a tall monitor does not push the phrase off. `ModelViewer` takes the height as `heightClass`, separate from `compact` (which still means no snapshot button and no layer list); the rotation rule is unchanged. The confirmation card (`RunConfirmCard`) does not pass `wide` and keeps its 224 px box.
- **The model opens in the table's own stage view («Р-25g-c», 11.11.2026).** Every caller of `BatteryPreview` — `LastScanFeedback` on the assembly, welding, soldering and testing tables, `RunConfirmCard`, and the phone's `LatestScanCard` under «Мій стіл» — passes the table's stage (`view.effective_kind`, falling back to `workplace.station_kind`). Welding sees the strip and the cells, soldering the solder points, the balancer, the wire and the strip; the rest is pale or hidden. One line under the model names the shown layers and one button, «Увесь виріб», shows everything (and back: «Вигляд зварювання», «Вигляд пайки», «Вигляд збірки»). A touch on a part names it for six seconds. The testing table, and a model stamped before the views, show the whole product as before. The views and their defaults: `docs/3d-models.md` «Stage views».
- **Every answer is heard («СК-1», 05.10.2026)** (`scanSound.ts`): two short rising pips for an accepted scan — credited or not — and for a seated badge; two longer falling low tones for a refusal, a short burst and a badge that does not work. The occupied-table question and a slow burst play nothing of their own. The scanner's own beep means the symbol was decoded, never that the plant took the pack. The two WAVs ship inside the bundle and stay over Vite's 4 KiB inline limit (a test pins it), because the CSP's `media-src 'self' blob:` refuses a `data:` URI. A PC plays them through a USB speaker or the jack; the kiosk unit carries `--autoplay-policy=no-user-gesture-required`, and Fully Kiosk on a tablet has «Autoplay of media» on (`scripts/station-tablet/install.md`). A browser that still refuses to play loses the tone and nothing else — the colour and the sentence carry the answer.
- **The phone** shows the same card on «Стіл» («Останнє сканування», `LatestScanCard.tsx`), polling every 10 s while the page is on screen; a phone in a pocket asks nothing.
- **The station reads the catalogue's media with its kiosk cookie on the LAN** — the instructions' reader (`instruction_reader`) gates the two catalogue routes too.
- **A short shelf is said under the scan** («У-7»): with the write-off by scan on, an assembly scan whose pack took less than its bill of material from the shelf draws «Склад не віддав усього:» and one line a material. The scan is recorded all the same.
- **The run is followed label by label («ДР-2», 27.11.2026).** «Друкувати N етикеток» sends `follow: true`, and the scan column becomes the run card (`LabelRunCard.tsx`) for as long as the run is open: the counter, «Зараз друкується № …», «Зупинити друк» and the last five labels, polled every second; stopped, the cause and «Наклейка № … вийшла цілою?», then «Продовжити друк: ще N» on the same run or «Не друкувати решту (N)»; done, «Надруковано k із n». A scan of the uncertain label answers «так» before the scan path sees it. While the run is open the order and battery picks, «Передрукувати», the print button and the three pane toggles are out of reach — a stopped run is decided before another starts, and a reload reads the table's open run (`GET /table-run`) and shows the same card. The phone's «Мій стіл» carries the same card (`variant="phone"`). States, the B2 pick and the limits: `docs/printing.md` «The run card».
- **«Передрукувати» reads the server («ДР-6», 28.11.2026, plan P-169).** The pane used to be the page's memory of its last run: a reload, a slept tablet, a second screen or the next morning emptied it, and a label scanned an hour ago sat beside the paper with the same button. Now it is `GET /production/table-labels?workplace_code=` (the wall, behind the station gate) or `GET /production/my-table/table-labels` (the phone, behind `bind_gate`), one read, `services/production_reads.table_labels`. A table's labels are the ones its own runs minted — the run's `label_run_items` (a reprint writes no item, so a label reprinted elsewhere stays this table's; a label minted before «ДР-1» has no item and is in neither list, only in the search). **Open** (F1–F2): items that reached paper (`printed`, `sent`, `unconfirmed`) whose unit is still `printed`, grouped by run, newest run first, each run in print order, the newest 200 with «Показано 200 з {n} — найновіші»; a head per run «{DD.MM} о {HH:MM} · {виріб} · Замовлення № {id} | без замовлення · не відскановано {k} із {n}», counted over the whole run; a «Передрукувати» on every row; «Усі надруковані наклейки відскановано.» when none is left; the head's right end carries «Вийшли не всі» («ДР-4», `docs/printing.md`), which opens that run's picker on the card while the table has no run in progress. A reprint run of «Вийшли не всі» is left out of the pane (`parent_run_id IS NULL`), so a reprinted label is listed once, under the run that minted it. **Scanned** (F3): «Відскановані наклейки · {m}», folded and read only when opened (`history=50`, then «Показати ще 50», capped at 500); a row has no button, a tap opens its steps (the print, then every scan and reprint with time and table) and one «Надрукувати цю наклейку ще раз» (card В-134 «a»), the existing reprint route, its refusal said under the row. **Search** (F4): «Номер наклейки», digits only, from three (`?q=`, 422 «Номер наклейки — від трьох до десяти цифр.» otherwise), any live label of the plant (a binned one never), this table's first, 20 at most, each with «надруковано на «{стіл}» {DD.MM}»; any active table may reprint any live label («М-1»), so the search is plant-wide on purpose. On the wall the field takes keys through `fieldKeyDown`, so a scan into it stays a scan. The toggle stands whenever the table has a label of its own or the page printed a run; the pane is read once on opening the station, every 30 s while it is open, and again after every scan, print, finish and reprint of the table (`productionKeys.tableLabelsAll`). `HELD_ROW` «Очікує» still marks a serial whose scan is held on the device. **F7:** a server from before «ДР-6» — a 404, or a 200 without `open` — leaves the pane on the page's own last-run list (`unitRow` per serial, as before), so a frontend deployed ahead of its backend draws what it drew yesterday. The limits are the scan's: 600 reads in ten minutes per table on the wall (`table_labels`, keyed by the normalised code), 240 per device on the phone, and an address ceiling of 3 000 under both (`table_labels_addr`) so a caller rotating invented codes is still counted. The search is `ltrim(serial, '0') LIKE '%digits%'`, measured on 200 000 invented labels (50 tables × 20 runs × 200): p95 57 ms for three digits, 151 ms for eight that match nothing (the whole scan), the open list 61 ms — under the 300 ms bar, so no reversed-number index was built. The read starts from `ix_label_runs_workplace_created` (migration `8fce5dea8225`). Code: `features/stations/TableLabelsPane.tsx`, `useTableLabels.ts`, the words in `features/production/tableLabels.ts`; tests `tests/test_table_labels.py`, `AssemblyStation.test.tsx`, `TableTab.test.tsx`.
- **The seat header counts the norm down** («У-5»): under the person's post, one line — «До норми ≈ 1 год 5 хв — о 16:40», «До норми ще 28 шт 8S4P», «Норму виконано» or «Норму паяння для 8S4P не задано» — from the station view's `norm_clock`, the same clock the cabinet reads, with the money taken off on the server. The day's segments and the premium stay on the phone. The rules are in `docs/orders.md` («The norm as a clock»). At an assembly or a ВТК table there is no norm at all since «У-5b» (13.11.2026): the seat shows the count, `day.norm_missing` stays false there (`station_day.day_block` raises it only for welding and soldering), and the header says «Для збирання норми немає — рахуються вироби».

## The kiosk-password rule

One password unlocks every station screen, PC or tablet (the wall tablets it also unlocked were retired on 11.11.2026, «СК-9b»). It lives in the `kiosk_settings` row and is changed on «Система» → «Пароль планшетів» (on «Принтери та формати» until «И-1») (`docs/auth.md`, «The kiosk password»).

**A tablet-password rotation locks every station mid-shift.** The cookie is measured against the current password on every request, so within half a minute of the change every station in the plant shows «Пароль планшета змінено. Попросіть бригадира ввести новий.» and refuses every scan — and with it the table's login code, the one door a phone signs in by. It is a shop-floor event, not an office setting:

- it is done **between shifts, with the brigadier present**;
- the brigadier then walks every station with the new password and the keyboard, and does not leave a station until it shows its table again;
- the unlock is limited to 10 attempts per 10 minutes **per address**. Until split DNS is on the plant, every station and tablet opens `https://svarog.net.ua` through the router's hairpin and reaches the server as the one WAN address `95.46.73.84`, so the whole floor shares this bucket and a round of more than ten screens trips it — raise `RATE_LIMIT_STATION_LOGIN` for the round (the pilot-day list below) or do it after split DNS. Once the floor resolves the name to `192.168.0.109`, each station is its own address and only ten wrong guesses at one PC trip it («Забагато запитів із цього пристрою. Спробуйте знову через {n} с.»).

The unlock route writes every success and every failure to the journal with the PC's address, since one shared password has no owner to name otherwise.

**A table tablet is a station for this rule** («Т»). It is unlocked once, on its touch keyboard, and the cookie survives Fully's restarts and a pulled plug because Fully keeps its web profile. A rotation locks it with the rest; the brigadier's round includes every tablet.

## When a station refuses

The station shows the server's sentence verbatim (`features/stations/stationErrors.ts`); each names its cause and its repair. What stands behind each one:

**The gate**

| The station says                                                                               | Cause                                                                                                                                                     | Repair                                                                                                                                                       |
| ---------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| «Стіл заблоковано. Введіть пароль планшета.»                                                | No kiosk cookie: the first start, a new instance, or a profile that was lost.                                                                             | The brigadier types the tablet password into the card underneath. If it comes back after every reboot, see below.                                            |
| «Пароль планшета змінено. Попросіть бригадира ввести новий.»                                   | The password was rotated since this station was unlocked.                                                                                                 | The brigadier types the new one.                                                                                                                             |
| «Невірний пароль планшета»                                                                     | A wrong password on the unlock card.                                                                                                                      | Type it again; after ten tries in ten minutes the card says «Забагато запитів із цього пристрою. Спробуйте знову через {n} с.» and the PC waits.                                           |
| «Ця станція приймає сканування лише із заводської мережі. Перевірте кабель або Wi-Fi станції.» | The server sees an address it does not count as the factory: the cable is out, the PC joined another Wi-Fi, or the plant's `FACTORY_LAN_CIDRS` does not name the router's WAN address while the unit is on the https name. | Check the cable and `ip addr` (a `192.168.0.x` address), then `FACTORY_LAN_CIDRS` on the server. The station polls on and comes back by itself. |

**The station asks for the password after every reboot.** The profile is not surviving. Check that the unit still carries `--user-data-dir=/var/lib/station-kiosk/<code>` (`systemctl cat station-kiosk@<code>.service`), that the directory exists and belongs to `station`, and that the unlock is not being dropped by the `COOKIE_SECURE` trap above: a lock that returns _immediately_ after a successful unlock, without a reboot, is that trap.

**The table**

| The station says                                                                                          | Cause                                                                                                                                     | Repair                                                                                                     |
| --------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------- |
| «Стіл «{code}» не знайдено. Перевірте QR на столі.»                                                       | `/station/<code>` names no `workplaces` row: the table was renamed or retired on «Столи» under a PC that still opens the old code.         | Since «СК-13» the sentence stands above the unhomed screen: scan the bench's sticker once, or «Пристрої» → this PC → «Перенести на стіл…». |
| «Стіл «{label}» вимкнено. Попросіть керівника зміни увімкнути його.»                                      | The row is switched off (`is_active = false`).                                                                                            | A `MANAGE_PRODUCTION` holder switches it back on: «Столи», «Увімкнено».                                    |
| «На цьому столі не сканують етапи — це стіл «{label}».»                                                   | A scan at a table with no kind at all, and nobody bound to say which trade sits there. Assembly is no longer one of these («П-1», 20.09.2026).                                                              | Wrong scanner at the wrong table, or the row's `station_kind` is wrong: fix whichever it is.               |
| «Цей номер ще не зібрано: етикетку надруковано, але на столі збирання її не сканували.»                   | «П-1»: a `printed` serial at welding, soldering or testing. The label came off the printer and nobody scanned it on a filled holder. Since «ЗВ-0a» only while assembly is ticked in «Етапи зі сканером»; otherwise the sentence names the ticked stage below the table, and a table with none takes the pack.                                                      | Scan the pack at the assembly bench, then scan it here. If the number was mistyped, check the label.           |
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

**Too many requests.** «Забагато запитів із цього пристрою. Спробуйте знову через {n} с.» after a scan, a test result or a print is a per-address limit, not the pack: 600 scans and test results per 10 minutes **per table** (`production_scan`, keyed on `workplace_code` since «П-1» — the assembly scan put a third scan on every pack and one plant-wide ceiling would have been shared by every bench), under a loose 3 000 per 10 minutes per address, and 60 label runs and reprints per 10 minutes at assembly (`production_units`), counted per request, not per label. Six hundred in ten minutes is one a second, far past a person's pace, so at a scanning table look for a scanner re-reading one label in a loop — a trigger stuck down, a label left under the combo scanner's stationary head — and unplug it; the station takes scans again once the window runs out (the answer carries `Retry-After`). At assembly, print the labels in fewer, larger runs (up to 200 a run).

A printer refusal at assembly is the printer's own sentence (a switched-off card, a missing device); `docs/printing.md`, «When nothing comes out», is the walk-through.

**The pack.** These are the worker's own, and the sentence already says what to do: «Цей виріб ще не зварений. Спершу зварювання.», «Цей виріб ще не пройшов паяння — відправте його на ділянку паяння.» (since «ЗВ-0a» each only while that stage is ticked and is the highest ticked one below the table), «Цей виріб уже пройшов далі — зараз він «{stage}».» (a pack past the table, scanned where it never was), «Цей виріб уже готовий. Для повторної перевірки скануйте на столі ВТК.», «Виріб списаний — сканування не зараховується.», «Виріб з номером {serial} не знайдено. Перевірте етикетку.», «Номер виробу — рівно 10 цифр. Відскануйте етикетку ще раз.», and the check-digit refusal «Номер {serial} не пройшов перевірку контрольної цифри. Відскануйте етикетку ще раз або введіть номер уважно.» Two of them need the brigadier:

- «Виріб у браку. Бригадир відкриває його на повторний прохід.» — the pack sits on the defect shelf; «На переробку» on the panel opens a new pass, after which welding and soldering accept it again.
- «Цей номер уже відсканований на цьому етапі о {HH:MM}, {ПІБ}. Якщо це інший акумулятор — скануйте його власну етикетку; якщо цей пішов на переробку — бригадир відкриває його на повторний прохід.» — either two packs carry one label (find the one whose label is wrong and reprint it at assembly), or the pack is going round again and needs a rework pass first.

**The refusals are counted and kept («СК-2», 05.10.2026; «КЯ-2», 25.10.2026).** Every refusal of `/production/scan`, `/production/test-result` and `/auth/station-badge` adds one to a Redis counter `scan_refusals:{date}:{code}:{reason}`, kept 7 days (`services/scan_refusals.py`). The server keeps the class — `duplicate` «дублікат», `stage` «не той етап», `defect` «у браку або списаний», `label` «хибний номер», `table` «стіл недоступний», `badge` «бейдж не діє», `rate` «забагато сканів», `other` «інше» — never the sentence, the serial or the badge token. A refusal of the gate (off the plant's network, a locked station, an unknown table) is not counted: there is no table to count it on. «Пристрої» draws «відмов сьогодні: N — дублікат 3, не той етап 2» under the PC or the tablet whose table refused, and nothing under a quiet one; «Звірка» lists every table that refused that day, the most refused first. A Redis that does not answer is said in words («Відмови не прочитано…») and never drawn as a zero; the scans themselves are never held up by the counter. Where to look first: many `duplicate` at one table is a scanner re-reading a label; many `label` is a scuffed or misprinted roll; many `badge` is somebody's dead badge.

**And kept for good («КЯ-2»).** Beside the counter every refusal of the three routes is a row in `scan_refusals`: the time, the table (id and code), whoever held the table at that moment (id and name — a free table is NULL, «стіл вільний» on screen; the table is the one the body's `workplace_code` names, exactly as an accepted scan is credited, since the three doors trust that code behind the same STATION gate and nothing ties it to the sending device), the serial when ten digits were scanned, the scanned text verbatim only when it is a table sticker's address (`…/w/<code>`) and otherwise only its shape — the length and two characters at each end, «37 зн.: ab…9f» — because a string scanned at the wrong screen may be a badge token or a login QR and the ERP never stores a secret value; a badge refusal keeps no text at all — the route, the class, the station's own sentence and, for a scan, its source. A burst the limiter stops (`rate`) is counted every time but kept as at most one row per table (per address when no table is named) per limiter window, 600 s, by a Redis `SET NX EX` marker, so a flood cannot fill the table. The row is written by `scan_refusals.keep` in a session of its own after the request's session rolled back (the unit's row locks are free by then), with `lock_timeout` 2 s, and never raises: a database that cannot take it is a warning in the log, and the station's answer is the same either way. The row is never purged (the Ш rule). `GET /production/refusals?start&end[&worker_id&workplace_id&reason]` (VIEW_PRODUCTION, 92 days at most — 413, a reversed period 422; `worker_id` also needs VIEW_ALL_LOGS, as one person's detail does on `/worker/{id}`, and the panel draws the person filter only for that right — the person's card line rides the card's own VIEW_ALL_LOGS read) answers the rows newest first (500 on screen, `capped` with the real total), the totals per person in the plant's order of people (invariant 28; the free table last) and per table; `refusals.xlsx` is the same rows as the sheet «Відмови сканування» (20 000 at most). «Звірка» draws «Відмови за період» under the day's counters — the period, the person, the table and the class, «Відмови за людиною» first, then the rows, «Завантажити Excel»; the person's card says «Відмов за період: N (…)»; «Знайти виріб» draws the pack's own refusals as grey rows between its steps. The words stay neutral: a refusal is a fact about a scan, not a verdict on a person.

**Chromium does not start at all.** `journalctl -u station-kiosk@<code>.service -b`. A PC renamed after its first start leaves a profile lock Chromium refuses; the repair is in `scripts/station-kiosk/install.md`, «Day-to-day».

## Scans that survive an outage («СК-20»)

The owner, 29.10.2026: the server dies or deploys, the scans are kept on the device and sent by themselves when the server is back, credited to the right person at the right minute. The station page keeps an outbox (the frontend half, built after the server); the server's half is `services/scan_replay.py`, `production_service.record_scan` / `record_test_result` and `scan_refusals.keep`, and this is the contract between them.

- **The fields.** `POST /production/scan` and `POST /production/test-result` take three optional fields beside today's body: `client_id` (a UUID the page mints once per beep and sends with every retry of that beep), `scanned_at` (the page's clock at the beep, ISO with an offset) and `sent_at` (the page's clock at this send). A body with none of them is today's path, answer included, byte for byte.
- **The answer** to a body carrying any of them adds `replayed` (false for a new write), `time_corrected`, `queued_seconds` (arrival − bench time, 0 without `scanned_at`) and `drift_seconds` (the page's clock − the server's, from `sent_at`; 0 without it) to `data`.
- **The evidence** (the review of 30.10.2026, plan P-32). A device's word about when it beeped decides who is paid, so it is believed only where the server itself saw the device out of contact. Every station beat — the PC page's `/station/{code}/pc` and the tablet's `/station/{code}/tablet`, once a minute — calls `scan_replay.record_contact`: the last beat in `station:lastbeat:{code}`, and when a beat arrives more than 120 s (`CONTACT_GAP_SECONDS`) after the previous one, the gap `[previous, this]` in the sorted set `station:gaps:{code}` scored by its start, trimmed past 72 h on every write. `device_was_silent_at(redis, code, at)` is true only when `at` lies inside a recorded break in contact, with a beat before it and a beat after it, and no later than the server's now; a table whose page merely stopped beating is not evidence (the session's ruling of 31.10.2026). The client contract that follows: the station beats first (its once-a-minute page beat, `POST /station/{code}/pc-beat` or the tablet's `POST /station/{code}/tablet`) and flushes its outbox only after that beat is answered, so the gap is closed on record before the replays arrive; the WS `subscribed` message records nothing. Only the server's own record decides — never `sent_at` or any time in the body. A table with no beat history, or Redis that cannot answer, is never silent.
- **The declaration** («СК-20c», P-32 amendment 4, ruled 31.10.2026 after the third review: with the gap as the only evidence, any client that knew a table had been silent could backdate any number of scans into it). The seated PC beat sends `outbox_ids` — the held scans' `client_id`s in FIFO order, at most 500 (`PcBeat.outbox_ids`, `max_length=500`: 501 is a foreign client and gets 422; an empty list or none is an ordinary beat). `record_contact(code, device_id=…, declared=…)` keeps each id in the hash `station:declared:{code}` → `"{device_id} {tid} {stamp}"` (since «СК-27», below) in the beat's own pipeline, the key's TTL 72 h refreshed by every declaring beat, a field older than 72 h read as absent, and past 2 000 fields (`DECLARED_MAX`) the hash starts over with that beat's ids. The tablet beat declares nothing (it has no outbox fields). The scan and the verdict carry `device_id` (`BenchFields.device_id`, 8–64 characters, the id the page beats with; the page sends it with every scan, live or replayed — `setOutboxBeat(beat, deviceId)`). A bench time is believed only when its `client_id` was declared for this table by a beat at or after the end of the gap it falls in (`was_declared`), **by the same `device_id`** the scan carries; a scan without `device_id`, an id declared by another device, one never declared, or one declared only before the silence closed is stored at the arrival with `time_corrected: true`. A trusted write spends its declaration after the commit (`consume_declaration`, `HDEL`), so N declared ids buy at most N backdated scans. The chain wait below needs the same evidence. A `client_id` already written is the replay and never consults the declaration: its answer is judged on the silence alone (`BenchClock.ignoring_declaration`), so a resend after the declaration was spent is not told «час сервера» for a time it was given. The kept refusal's clock (`clock_of_body`) reads `device_id` off the body the same way.
- **Declared from the same device the server knows, seen at this table before the silence** («СК-27», plan P-46, card В-67 ★ a′, the automated review of `f1c3be57`, finding 1). `device_id` is the page's own word, so until then a holder of any kiosk cookie on the LAN could declare up to 500 ids a beat for ANY table and backdate that many scans into its last closed gap. The identity the page cannot forge is the kiosk cookie's `tid` (`create_kiosk_token`, read back by `core.security.kiosk_device_id`; `legacy-<sha256[:16]>` for a cookie minted before the claim): the seated beat, `/production/scan` and `/production/test-result` read it off the `kiosk_token` cookie (`api/routers/production.py` `bench_tid`; never a body field) and so does the kept refusal's clock. The declaration stores it as the middle field, and every seated beat that carries a `tid` notes the FIRST time that device beat for the table in `station:seen:{code}` (`tid` → stamp, `HSETNX` — never overwritten, since the last stamp would be the post-outage beat; the hash's TTL 72 h refreshed by every beat, at most `SEEN_MAX` = 50 devices, past which a new `tid` is not recorded). A bench time is believed only when the stored `device_id` is the scan's, the stored `tid` is the request's (None never matches), the declaration is fresh and at or after the gap's end, AND the table first saw that `tid` EARLIER than the start of the gap — the device was at the table before the silence began. Anything else lands at the arrival with `time_corrected: true`; the replay, the outbox, `consume_declaration` and the exported-day mark are unchanged. A two-field value left from before the rule never matches (one beat's worth of ids, fail closed); the LAN-only unseated beat declares nothing, as before. **A stack with no kiosk password trusts no bench time at all**: the gate lets every device through there, so `bench_tid` answers None whatever cookie arrives, and every queued scan is stored at its arrival. Since «СК-28» the `tid` is handed down only at the table the cookie is bound to (below), so a cookie cannot become first-seen at a table by beating for it. The same review's finding 3: a collision on `uq_stage_events_client_id` in `record_scan`'s insert — two sends of one beep that each missed the other's row — is answered as the replay (`_replayed`), not a 500; `uq_stage_events_unit_stage_pass` keeps `_duplicate_refusal`.
- **Declared from a device whose cookie the password-holder bound to this table** («СК-28», plan P-49, card В-69 ★ a, the automated review of «СК-27» `4fbd75d6`, MEDIUM). The table a beat names is the page's word, so until then a cookie holder could beat for table X ahead of an outage, become first-seen there and backdate into X's next gap, and several cookies could fill `SEEN_MAX`. **The bond rule: a kiosk cookie's `tid` counts for a table's bench time only when the cookie's signed `tbl` claim is that table's code — `bench_tid(kiosk_token, code)` (`api/routers/production.py`) answers the `tid` only when a kiosk password is set, the cookie still authorises AND `kiosk_table(kiosk_token) == code.strip().lower()`, and None otherwise; with None the beat declares nothing and notes nobody, and the scan is stored at its arrival.** The server writes `tbl` in two places and nowhere else: the lock card at `/station/<code>` (`POST /api/v1/auth/kiosk-unlock {password, code}`, the table must exist — 404 «Стіл «{code}» не знайдено. Перевірте QR на столі.» and no cookie otherwise — journal «Екран QR розблоковано на столі «{label}» (пристрій {tid}).»), and the seated beat whose answer carries `command.move_to` (a move or «Закріпити за столом» from «Пристрої»), which re-mints `kiosk_token` for the move's table under the same identity — a legacy cookie's `legacy-<hash>` becomes its `tid` claim, so the QR sessions and «Пристрої» rows keyed by it survive. The seated beat, `/production/scan`, `/production/test-result`, the kept refusal and the chain-wait row pass their table code (the body's `workplace_code`); `services/scan_replay.py` is unchanged. The wall tablet's unlock sent no code (until it was retired on 11.11.2026, «СК-9b»): its cookie was unbound and bought no bench time anywhere. **The transition**: every cookie minted before «СК-28» is unbound, so until it is bound a station PC keeps working as before but its queued scans land at their arrival; the pilot's PCs are bound by «Закріпити за столом» on «Пристрої» (below) or by typing the password at each table's lock card. `tests/test_kiosk_bond.py`.
- **The bench time** is `scanned_at` − drift. The device's time is accepted only in the past and only when the server's own beat record shows silence and the device declared the scan (the security review of 30.10.2026, the declaration above). Up to 120 s before the arrival (`LIVE_TOLERANCE`) it is a live send and the arrival is stored, nothing corrected. Otherwise it is stored only when it lies inside [arrival − 72 h, arrival] (`CLIENT_TIME_PAST`; a bench time later than the arrival is never taken) **and** the device was silent then **and** declared the scan; anything else stores the arrival time with `time_corrected: true` (the page shows «(час сервера)»), and the backend log names the scan and the clock it said.
- **The clamp.** A stored bench time is never earlier than the pack's previous step (the newest non-reprint `stage_events.scanned_at` of the pack); an earlier one takes that step's time and says `time_corrected: true`. A device whose clock ran behind cannot file a solder before its weld.
- **The credit** goes by the binding in force at the bench time — `production_reads.binding_at(db, workplace_id, at)` over `workplace_bindings WHERE bound_at <= at AND (released_at IS NULL OR released_at > at)`, the table's first read of its closed rows (index `ix_workplace_bindings_workplace_bound`; «КЯ-13» reuses it). A person who left the table before the queue flushed keeps the scan; whoever sits there when the server returns does not get it. The table's kind is read for that person too. `source` stays what the body says. A corrected time credits the holder at the arrival, as today.
- **The journal line** («Виробництво», actor «Система»): when a stored bench time pays someone who is not the table's holder at the arrival, or the table is free now — «Скан {serial} зараховано {ПІБ} за прив'язкою на {HH:MM}; пристрій надіслав о {HH:MM}; за столом зараз {ПІБ|нікого}» (`production_service.CREDIT_BY_BINDING`). Silent when the same person still holds the table: that is the one case a person could dispute.
- **A trusted time on an exported day** (card В-65 ★ a, built 31.10.2026 under the owner's deferred-verdict rule; a «b» or «c» answer reworks it). When the bench time's Kyiv date is already exported (`exported_day.day_is_exported`), the scan is still written backdated and paid to the holder at that minute, and the day takes Х-9's one mark — `exported_day.mark_changed_after_export(db, date, None, reason)`, the very unlock the confirmed press makes, set by «Система» and never through anybody's rights (`may_correct` is not asked): the date's shifts back to `closed` with `reopened_at`, a «Табель» line «Розблокував вивантажений табель за {dd.mm.yyyy} (змін: N). Причина: скан {serial} із черги пристрою на {HH:MM} — змінено після вивантаження», and «Закриття дня» shows the correction waiting. The «Виробництво» line says it too: the credit line above gains «; день {dd.mm.yyyy} уже вивантажено — позначено «змінено після вивантаження»», and when there is no credit line (the same person still at the table) the scan gets its own «Скан {serial} записано на {HH:MM} {dd.mm.yyyy} ({ПІБ}); пристрій надіслав о {HH:MM}; день уже вивантажено — позначено «змінено після вивантаження»». After the commit the supervisors get the «ТАБЕЛЬ РОЗБЛОКОВАНО» Telegram, read in the request and sent detached (`exported_day.tell_day_marked`), so the scan's answer never waits on Telegram. No correction is started automatically: a flushing queue may land several scans on the date, and one correction after them is the office's press. A scan at the arrival time never marks a day. `tests/test_scan_replay_declared.py`.
- **The replay.** A `client_id` already in `stage_events` (`uq_stage_events_client_id`) answers 200 with the event it wrote and `replayed: true` — never a fresh «вже відсканований о …» for the device's own earlier write, and never a refusal because the table was retired since. A `client_id` already in `scan_refusals` (`uq_scan_refusals_client_id`) answers the kept refusal with the same status (`scan_refusals.http_status`) and sentence, `{"detail": …, "replayed": true}`, and is neither counted nor kept again. A `rate` refusal (429) keeps no `client_id`: the scan behind it was never looked at, so its retry is recorded. The check runs first and again after the pack's row lock, so a resend that waited behind its own first send answers the first send.
- **The chain rule** (D3). Devices flush independently, so a soldering scan may arrive before the welding scan of the same pack from another device's queue. A chain refusal — «ще не зібрано», «ще не зварений», «ще не пройшов паяння» (`production_service.CHAIN_REFUSALS`) — of a scan whose bench time is older than 10 min (`CHAIN_WAIT_AFTER`), no older than 24 h (`CHAIN_WAIT_UNTIL`) **and inside the device's silence** (the evidence above) is answered **409** `{"detail": «Попередній етап цього виробу ще не надійшов на сервер — скан чекає на пристрої і повториться за хвилину.», "code": "chain_wait", "retry_after": 60, "attempts": N}` and keeps nothing — no event, no refusal row, no counter; the page retries every 60 s (`CHAIN_RETRY_SECONDS`). `attempts` counts the answers for that beep (`INCR scan:chainwait:{client_id}`, TTL 25 h; null when Redis cannot count), so the page can say how long it has waited. The fifth wait of one beep keeps **one** refusal row on «Відмови» — class `stage`, «чекає на попередній етап: 5 спроб», that serial and table, without the `client_id` so the retries still wait or land (`scan_replay.chain_wait_row_due`, the mark `scan:chainwait:kept:{client_id}`, TTL 25 h; `api/routers/production._kept_waiting`); the 409 is unchanged and the row stays after the scan lands. Older than a day, the refusal is kept and answered as today («КЯ-2»). Without the evidence the ordinary chain refusal is answered and kept — a made-up old time buys no wait. A fresh scan (no `scanned_at`, or younger than 10 min) is refused as today, so the rule still catches a real mistake at once.
- **The kept refusal** of a body with the fields is stored at its bench time (when the evidence lets it be taken) with the holder at that time, the `client_id` and the status.
- **Redis down never costs a scan.** The scan touches Redis only through its two rate limits, which let the request through when Redis does not answer (logged once per outage, `core/ratelimit.py`), and the refusal counter, which swallows its own failure.
- **The device panel** («Пристрої»): the PC page's beat carries `outbox` (scans still held) and `clock_drift_seconds`; the page line says «Стіл w1_0: 3 у черзі» while the outbox is not empty and «годинник розходиться з сервером на N хв» when the clock is more than 120 s off.
- **The build** («СК-21», the server half): the station channel's `subscribed` answer and every server `ping` on `/ws` carry `build_id` — `services/changes.app_version()`, `1.02.NN` on a release image, `dev` otherwise.

### The station's outbox (the client half of «СК-20» and «СК-21»)

The page side lives in `features/stations/scanOutbox.ts` (the store and the flusher), `outboxWords.ts` (every sentence), `useOutbox.ts` (the hooks the screens use) and `OutboxList.tsx` (the list under the tile).

- **The row.** IndexedDB key `scan_outbox` (idb-keyval), one array: `{client_id, serial, workplace_code, source, kind: 'scan'|'test-result', scanned_at, enqueued_at, attempts, next_try_at, last_error}`, plus the verdict fields of a ВТК decision and `chain_attempts` once the chain rule has answered. `client_id` (`crypto.randomUUID`) and `scanned_at` are minted at the beep, before the first request; every send, the first and each retry, adds its own `sent_at`. At 3 000 rows (`OUTBOX_CAP`, «СК-56», P-236a; 500 before 18.12.2026) a new beep is refused on the screen with «Черга повна (3 000) - зупиніться і покличте бригадира» and nothing already held is dropped. The shape stays one value, rewritten whole on each beep: the laptop reference (18.12.2026: Node 24, fake-indexeddb 6.2.9, 3 CPUs) is one append at 3 000 rows, about 950 KB, in a median of 12-18 ms and a p90 of about 25 ms, and the SM-X200 bench must show the same write under 50 ms. An IndexedDB that cannot write is a red line, never a silent loss.
- **What is kept.** `isRetriable` (`api/client.ts`): a `NetworkError` (the fetch threw, or the 8 s `SCAN_TIMEOUT_MS` ran out) or any 5xx — 502/503/504 from nginx while the backend is down, and the app's own 500. Every 4xx is the server's answer and is shown red at once, as before; a 429 too. While the server is known to be down (`downSince`), a new beep is kept at once without a request, so a burst does not wait 8 s per scan.
- **Offline by the device's own word** («АУ-1», 24.12.2026). React Query's default `networkMode: 'online'` holds a mutation while the browser reports offline and never calls its function. So from 31.10.2026 a beep made with the device's own network down, the very outage the outbox was built for, never reached `deliver`: the last answer stayed on the screen, IndexedDB got no row, «Черга» stayed at 0, and a reload lost the scan for good. A scan that did go out when the link returned carried the time of sending as the time of the beep. The scan mutation of every bench (assembly, weld and solder, testing, packing) names `networkMode: 'always'`: the request fails at once, `deliver` keeps the row with the beep's own moment, and the person reads «Збережено на цьому пристрої». A `deliver(` outside a mutation that says so fails `offlinePresses.test.ts`.
- **The flush.** FIFO, one request at a time, one flusher per page (`startOutboxFlusher`, refcounted): on `online`, every 10 s while rows wait, after every live success and when the page becomes visible. A row with a future `next_try_at` is skipped, not moved. The pass stops at the first retriable failure. A 2xx or `replayed: true` removes the row and turns its line green; a kept refusal (`{detail, replayed: true}`) or any other 4xx removes it, turns it red and lists it under the tile; `code: 'chain_wait'` keeps it with `next_try_at` = now + `retry_after` and the line «Чекає на попередній етап — спробує ще раз через 60 с (спроба N)»; a 429 keeps it for 60 s, because the server looked at nothing.
- **Beat before flush.** A pass starts only after the page's beat (`useStationBeat` on a PC, `useTabletBeat` on a tablet, both registered through `setOutboxBeat`) has been answered 2xx — the server believes a device time only inside a silence a beat has closed (the evidence above). A beat answered less than 60 s ago with no failure since is enough; a failed beat ends the pass.
- **What the person sees.** A kept scan's line is amber, never green: «Збережено на цьому пристрої — сервер не відповідає. Піде само, коли зв'язок повернеться», with the accepted sound and no flash. The header says «Черга: N» and «Сервер недоступний з HH:MM». The flush's answer replaces that same line when it is still on screen: green «Записано о HH:MM (надіслано HH:MM)», or «(час сервера)» when `time_corrected`; red with the kept sentence. A row the chain rule has kept waiting for more than 24 h reads «не прийнято» — the server refuses it for good after a day. Under the tile the list «На цьому пристрої чекає N сканів» names up to five rows with their state, and an assembly batch shows a held pack as «Очікує».
- **The device panel** (D10-4, no backend change): the seated PC beat sends `outbox` = the rows held and `clock_drift_seconds` = the latest scan answer's `drift_seconds` (0 until one has answered). While anything is held it also sends `outbox_ids` — the held scans' `client_id`s in FIFO order, at most 500 (P-32 amendment 4, 31.10.2026): the server binds a backdated bench time to the ids declared at or after the beat that closed the silence (the declaration, above). Every scan names the beating device (`device_id`, registered with `setOutboxBeat(beat, pcDeviceId())`; the tablet registers its own id, which declares nothing); with no beat registered no id is sent and no queued time is believed.
- **The long queue** («СК-56», P-236a, 18.12.2026). From 500 held rows (`OUTBOX_WARN_AT`) the header strip and the desk notice stand a yellow line with a warning mark: «Сервер не відповідає: у черзі N сканів. Працюйте далі і покличте бригадира» while the server is silent, «Зв'язок є, черга відправляється: у черзі N сканів. Працюйте далі» while it drains. The flush sends at most 400 rows per 10 minutes (`FLUSH_PER_WINDOW`), below the scan rate limit of 600 per 10 minutes per table, so live beeps keep their room while 3 000 drain (about 75 minutes for a full queue); a PC beat names at most the first 500 held ids (`DECLARE_MAX`, the server's `max_length`), and 400 rows a window keeps every replayed row among them. The drain's summary «Відправлено з черги: прийнято N, відхилено M» and every refused row (serial, time, the server's sentence) stay under the tile until «Прочитано», kept in IndexedDB under `scan_outbox_replay` because the page may reload for a new build the moment the queue empties; a short clean drain (under 500, nothing refused) leaves no summary. The server keeps every refusal in `scan_refusals` («КЯ-2») as before. At start the station asks `navigator.storage.persist()`; the answer of `persisted()` is on the PC's service line («сховище: постійне / звичайне») and rides every beat as `storage_persisted`, shown on «Пристрої» for PC pages and tablets. The tablet beat also says `outbox` (kept in memory like the lock line, no column), shown as «У черзі на планшеті: N», and «Зняти кіоск» is refused while it is above nought, since a retired tablet is reset next and a reset takes the queue. No web path clears `scan_outbox`: sign-out clears the query cache only, the update reload waits for an empty queue, and our shell's in-place update keeps the WebView's data.
- **The build** («СК-21», the client half): `useStationChannel` hands `build_id` from `subscribed` and every `ping` to `appUpdate.noteServerBuild`; a build other than `bundleVersion()` asks the worker to look for the update at once (at most every 10 s), and Ю-7's safe-moment rule applies it. `isSafeToReload` is false while the outbox holds a row, even on a hidden tab; the outbox reaching 0 re-reads the rule. Since «АУ-1» an open write holds a hidden tab as well: a scan still being answered is not in the outbox yet.
- Pinned by `scanOutbox.test.ts`, `offlinePresses.test.ts`, the four station tests, `StationHeader.test.tsx`, `useStationBeat.test.tsx`, `useStationChannel.test.tsx` and `appUpdate.test.ts`.

### «Готово» twice at ВТК («СК-22»)

A packer scans each pack before boxing it and a tester after the decision, so a second beep within minutes is the same pack scanned again. A second ok verdict for a pack that is `ready` and whose last `tested_ok` is less than `READY_REPEAT_MINUTES` = 10 min before the new one is answered 409 «Виріб уже готовий о HH:MM — повторний тест можливий через N хв» with no new event, and kept in `scan_refusals` as `duplicate`. A pack failed in between is re-tested as freely as ever; after 10 min a re-test of a ready pack stays what the 11.09.2026 decision allows. A replay of the same `client_id` is the original answer, not this.

## What cannot go wrong on the floor («О-9»)

Seven ways a table's credit could go to the wrong person, closed before the pilot day (19.09.2026). None of them needed a migration; every one is a sentence or a rule, not a switch somebody has to remember.

- **One table per person, one person per table** was already true and is the database's own: the two partial unique indexes `uq_workplace_bindings_open_wp` and `uq_workplace_bindings_open_worker`, each with its Ukrainian sentence in `CONSTRAINT_MESSAGES` — «За цим столом уже хтось закріплений…», «Ви вже закріплені за іншим столом…». Nothing in the application needs to enforce it.
- **Parting with somebody frees their table.** `admin_archive.archive` revokes the sessions, bumps `token_version` **and** closes the open binding (`release_for_worker`, reason `left`). `_credited_worker` reads the table's open binding and never looks at `archived_at`, so without that line a person archived at eleven in the morning went on being credited for every scan at their table until 23:50. The station session opened by that seat ends with it.
- **Switching a table off frees whoever is standing at it.** Until «О-4» this direction was refused while a table was held; now `update_workplace` closes the open binding with the reason `retired` and ends the station session that seat opened, in the same transaction — so no binding outlives its table, and nothing at an inactive table goes on being credited. The panel asks before spending the seat: the question and the journal line are under «Changing one» above.
- **A retired table prints no sticker** — likewise, under «One table's own sticker».
- **The wall says whom it drew.** The station screen has no session of its own, so «Друк N етикеток» sends `expected_seat_id` - the sitting the page was drawn for (a page from before «Ж-15c»: `expected_worker_id`, the person's id). A table that changed hands since is answered rather than credited to the newcomer: «За столом тепер {ПІБ}. Оновіть сторінку і надрукуйте знову.» («За столом тепер інша людина. …» when the wall may not name the newcomer), or «Стіл уже нікому не закріплений. Оновіть сторінку і надрукуйте знову.» when the seat was freed. A wall that drew a **free** table and found somebody bound by the time the button was pressed still mints for them - the harmless direction of the race, and the same rule `BindBody.expected_seat_id` already follows. The phone needs none of this: its session **is** the binding.
- **A restart across 23:50 does not lose the close.** `close_open_bindings` has an hour of misfire grace against APScheduler's default of one second. Released at 23:52 or at 00:40 it means the same thing: nothing reads `released_at` scoped to a day.
- **A server that was off all night catches up at boot.** `close_stale_bindings` runs once in the lifespan and closes every binding whose `bound_at` is before today's 06:00 Kyiv, with the same `shift_end` reason — this *is* the shift end, caught up late. Today's bindings are kept, so a deploy in the middle of a shift leaves the floor exactly as it was. A failure here is logged («[СИСТЕМА] Столи минулої зміни не звільнено: …») and never stops the boot: the floor works with yesterday's rows open, a dead backend does not.

## What the scans say back («П-2», «П-5», «П-6»)

**The racks by age.** Racks carry no code («О-3»), and a pack moves one way — holders, welding, soldering, ВТК — so the rack a pack stands on is its stage: `assembled` waits for the welders, `welded` for the solderers, `soldered` for ВТК. «Огляд» → «Виробництво» → «Потік», «Зараз на ділянках», names the three columns that way («чекає на зварювання», «чекає на паяння», «чекає на ВТК»), and every count on them says how long the oldest pack has stood («найстаріший: 3 дн») and, past the owner's week (`RACK_AGE_WARN_DAYS = 7`, `services/production_reads.py`), how many («понад тиждень: 2»). A pack's age runs from its latest event — the move onto the rack; a pack sent back for rework runs from the verdict that sent it. A tap on the count lists the packs, oldest first, with who moved each one there and at which table (`GET /production/rack`, 500 rows at most and the list says so).

**Without what left on a truck** (P-221, the owner 16.12.2026: a shipped pack must leave the card). A truck is a count per order article, and no pack is named on it, so the board's counts, the racks' ages and the list behind a rack cell leave out the packs presumed gone: for each (order, article) with live shipments, that many of the packs the order's own route calls done, the furthest stage first (`packed`, `ready`, `soldered`, `welded`, `assembled`) and the oldest first inside a stage. One rule, `core/shipped_presumption.py`, read by `production_reads.presumed_shipped`; a group gone whole is dropped by its (order, article, stage), only a partly shipped one is ranked. Nothing is stored and no unit is marked as sent, so a void puts its packs back by itself and a pack's own history never claims a truck; a pack without an order is never touched. The card says «Без відвантажених.», and a truck, a void, a truck's correction, a close by hand and a continued order refresh it (`orderMoves.ts`).

**«Знайти виріб»** («О-8», built here): the card above the racks takes the ten digits — a wedge scanner at a desk types them and presses Enter, a phone reads the label with the camera of «П-10» — and draws the pack's whole history: printed by whom, then every scan with the person, the table and the time the step took, the defect with its reason and stage, a discard. An erased label answers with its tombstone. `GET /production/units/{serial}/timeline`, behind VIEW_PRODUCTION like the board. The page never follows what a scanned QR says; a table sticker is named as one.

**The corrections on «Знайти виріб»** («КЯ-4», owner 25.10.2026: «груп лидер, управляющий и выше» may change or add). Drawn only for a holder of CORRECT_PRODUCTION — «Старший» and every bundle above him (`docs/auth.md`). On the pack: «Позначити брак» while it is on the floor (assembled, welded, soldered, ready) — a reason and the stage it was made at, both optional, and the stage decides whose −1 it is (below); «На переробку» and «Списати» on a defect, the same two exits the shelf has (`POST /production/units/{serial}/defect | rework | scrap`, all three moved off MANAGE_PRODUCTION). On every work scan — assembled, welded, soldered and the two verdicts, never a reprint — «Зарахувати іншому»: a list of the people who work today (not archived, not hidden, already started; `GET /production/creditable`), filtered by trade — a weld opens on the welders — and by surname, and a reason of at least five characters with a counter. `POST /production/events/{id}/recredit` (`production_service.recredit_event`), in one transaction: a row in `stage_event_corrections` (from whom, to whom, both post snapshots, the reason, who and when), the scan's `worker_id` and post snapshot repointed — the scan is never deleted, and its time, stage, table and pass never move — the journal line «Зараховано іншому: виріб {serial} («{article}»), етап «{stage}» {date} — з {from or «нікого»} на {to}, причина: {reason}», and the floor's screens told to refresh. Refused: a reprint, a person off the floor today, the person it already counts for, a reason under five characters (the schema says so too, `ck_stage_event_corrections_reason`). Three more refusals are about whose pay it is (the security review of 25.10.2026): **nobody credits a scan to himself**, at any rank — «Зарахувати скан собі не можна — попросіть іншого, хто виправляє облік», and the list never offers the corrector; **a corrector acts on his own people only** — `foreman_service.reaches`, the one answer to «чиї це люди»: a holder of `lead_everyone` reaches the plant, a senior his trade and its trainees, anybody else nobody but himself — so «Зарахувати іншому» asks it of the person the scan counts for and of the new one, and «Позначити брак», «На переробку» and «Списати» ask it of the producer the defect charges (below; a defect that charges nobody — «ВТК», no stage — stays open) — for «Позначити брак» the stage being marked and, on a pack already in defect, every stage its current pass's `tested_defect` events name, and for the two exits those events too, never `battery_units.defect_stage`, which a re-mark overwrites (so a senior cannot re-mark a welder's defect as «Паяння» and then reopen it; the field is read only for a pack in defect with no such event, a repair or an import), with «{ПІБ} — не ваша дільниця; виправлення робить бригадир або керівник зміни», and `GET /production/creditable` lists only the people the route would accept; and **a paid day is frozen** («В-43»): a re-credit that would move credit on a Kyiv day paid to either side — a `paid_days` line of a payout, neither voided — is refused; the days are the scan's own and the find day of every defect charged to it (`core.credit.debit_times`), since its −1 moves with the scan; the refusal reads «{дата} у {ПІБ} вже оплачено — виправлення змінило б оплачений день». The defect shelf's three acts are not frozen that way: their −1 lands on the day the defect is found, today. The timeline lists every correction under its scan for anybody who reads the pack. There is no stage editor: «Готово» comes only from ВТК («П-3», `test_ready_only_by_testing_verdict.py`).

**A run of nobody's scans at once** («КЯ-13», the owner 28.10.2026: a whole batch made at a table nobody signed in to goes to one person). For a holder of CORRECT_PRODUCTION the board's «Не зараховано нікому: N» is a button that opens «Нічиї скани»: the day's nobody's work scans by table (`GET /production/unattributed?day=`, `production_reads.unattributed_runs`, the same `nobodys_work` filter as the board's number, so the two never disagree), cut into runs where the gap between two scans is 30 minutes or less (`UNATTRIBUTED_RUN_GAP_MINUTES`); a named person's scans neither split nor join a run, and a handheld scan with no table is only counted in words — it is credited one at a time. On the pack's timeline a nobody's scan also offers «Зарахувати разом із сусідніми…», which opens the run holding it. The dialog (`RecreditRunModal`) opens on the run's bounds, which move minute by minute, the same people list as «Зарахувати іншому» opened on the run's trade (`CreditablePicker`), and the reason «Людина працювала за столом без входу», which may be rewritten. «Переглянути» is `POST /production/unattributed/recredit` with `preview: true` and writes nothing: every scan in the window gets the «КЯ-4» verdict in the server's words (`production_service._recredit_refusal` — the single route's checks, factored out, so a paid day, the reach, oneself and a person off the floor refuse the same way). «Зарахувати N» is drawn only over a preview of exactly what is on screen and sends `preview: false`: the scans are locked in id order and checked again under the lock — one credited meanwhile is refused as «вже зараховано» — and what passes is credited in one transaction, partially: one `stage_event_corrections` row per scan, one journal line for the batch («Зараховано {k} сканів столу …», the refused listed after it), one refresh signal. More than 200 scans in the window is refused whole — «Забагато сканів (N) — звузьте проміжок, за раз не більше 200». The answer stays in the dialog as a list, each scan credited or refused with its reason, until «Закрити». No migration. **A nobody's scan is the trade's only by its stage** («КЯ-17», plan P-47, card В-68 ★ a, the push review of `f1c3be57`, finding 2): a nobody's scan has no «before» side for `_assert_reached` to ask about, so `_recredit_refusal` asks `_nobodys_scan_refusal` instead — a plant reach (the shift lead, the director) credits any stage; any other reach credits only the stage its posts scan (`welded` ← «welding», `soldered` ← «soldering», `core.print_roles.production_role_for` over `post_roles.post_trades`, a trainee counting as the post he trains for), and assembly and ВТК (`assembled`, `tested_ok`, `tested_defect`) never: «Нічий скан не з вашої дільниці: зарахувати його може старший тієї дільниці або керівник зміни» / «Нічий скан збирання чи ВТК зараховує лише керівник зміни або директор», 403. Both routes inherit it — «Зарахувати іншому» raises it; a run here is refused whole on the first such scan, preview and commit alike, with its position («…: скан 2 з 4»): nothing credited, no correction row, no journal line (the other refusals stay listed per scan as before). The «Не зараховано нікому» rows and the button stay; a refused click shows `error.message`. A named scan keeps the two-sided reach.

**The station says when nobody is paid.** A scan recorded at a table nobody holds (`credited: null` in the answer) is a pack that went through, so it sounds and flashes as accepted, but the line under it is amber, not green: «Записано, але нікому не зараховано — за столом нікого. Увійдіть бейджем або QR» (`LastScanFeedback`, `kind: 'unattributed'`, set by `AssemblyStation` and `WeldSolderStation`), so the person sitting there signs in now rather than at the end of the day.

**«Змінити виріб» («КЯ-14», owner 28.10.2026: «поменять артикул … и причина»).** A pack scanned under the wrong article — the table showed another current article, the worker picked the wrong one — is moved to the right one in the panel, not by a programmer's SQL. Under CORRECT_PRODUCTION only, on the desktop and the tablet (not the phone): on a person's «Сканування» tab (`people/PersonScans`, in «Люди» and in the dossier) a tap on a row chooses that pack, a press held for half a second or «Вибрати кілька» turns on a column of boxes, and the bar «Обрано N · Змінити виріб…» opens the dialog; «Знайти виріб» has the same «Змінити виріб…» for its one pack (`production/UnitTimeline`). The dialog (`production/ChangeArticleModal`) lists the packs (serial, article, stage, maker, time), offers the active cards with their colour and the plant's current one marked «поточний» (`GET /production/units/change-battery/options`), a reason from `unit_article.UNIT_CHANGE_REASONS` — «Працівник обрав не той виріб», «Стіл стояв на іншому поточному виробі», «Змінено замовлення», «Інше…» with the person's own words — stored as one text of 5–300 characters, then «Переглянути» (`POST /production/units/change-battery` with `preview: true`) answers every pack «можна змінити» or its refusal, and «Змінити N» writes the packs that pass; a changed choice drops the verdicts. The body keys by serial, as every unit route does. Per pack, refused in this order: a binned label («Етикетку викинуто …»), a shipped order, the same article, **the corrector's own pack** — any work scan of it his — «Свої вироби змінює бригадир або керівник зміни», a maker outside his reach (`foreman_service.reaches`, every maker of the pack, the «КЯ-4» sentence), a pack with no named maker or a maker whose card cannot be read unless the reach is the whole plant — fail closed, the review of 31.10.2026 — **a paid day** over every work scan's day and every credit line of the pack (`core.credit.pack_lines`), an order with no line for the new article, and components written off by scan (`docs/orders.md`). A test verdict is no refusal. The batch commits partially: the passing packs move, each with its `unit_corrections` row (`docs/database.md`), one journal line «Змінено виріб N шт (серійні…): з «A» на «B»; причина: …» and one `unit_changed` push to the production screens; a commit where nothing passes is a 409 «Жоден виріб не змінено. …», so the dialog can never report it done. The timeline lists «Виріб змінено: A → B» with who and why among the steps, by time, under the stealth mask and the «КЯ-16» scope. Then the labels still name the old article: «Етикетки N шт надруковано для «A». Передрукувати для «B»?» with a printer choice — by default the printer of the table the pack's first event was scanned at, else the plant-wide one — «Передрукувати» (`POST /production/units/change-battery/labels`, not `/units/{serial}/reprint`, which the station's route already owns) takes the same per-pack gate — only packs this person changed himself, no binned label or shipped order, every maker in reach, a printer switched on — and queues the labels under the new article (`unit_labels.queue_unit_labels`) and adds a `reprint` event per pack with no worker and source `manual`; «Пізніше» closes. The day's percent and the board read the same count before and after (`tests/test_unit_article.py`).

**The programmer deletes a test pack («КЯ-8», 25.10.2026).** The owner: «ТОЛЬКО программисту … точечно удалять полностью батареи, если они тестовые». Under a found pack the programmer — the role, not a right, the И-1 door `RequireProgrammer` — sees «Видалити назавжди (тестовий виріб)»; the dialog names what goes (the pack, its scans counted) and what stays (the record that the label existed, the write-offs, the refusals) and opens only on the ten digits typed again. `DELETE /production/units/{serial}` with `{confirm_serial}` (a mismatch: 422 «Введіть номер виробу ще раз — цифри не збігаються»; ten an hour) does, in one transaction: an `erased_labels` tombstone with the bin and the erase both now and both by the programmer (so «надруковано» keeps its number and a later scan answers ERASED_SERIAL — as does a second delete, 409), the corrections of those scans deleted («КЯ-8b», 30.10.2026 — a test pack's corrections are test data too; until then `stage_event_corrections.event_id`, RESTRICT, refused the delete 409 on any pack whose scan was ever re-credited; the key stays RESTRICT, the delete is explicit and counted), the pack's `stage_events` deleted, the unit deleted (`scan_refusals.unit_id` and `material_transactions.unit_id` go NULL by their keys — the stock really moved), a journal line «Видалено тестовий виріб …, подій N» — with «, виправлень: N (ПІБ, …)» naming who corrected when there were any, and «, виправлень артикула: N» for the pack's `unit_corrections` rows («КЯ-14»), deleted by name in the same transaction; the tombstone row has no column for them and the journal is kept for all time — the `production` topic. The dialog names the corrections beside the scans. The card then answers «Виріб … видалено назавжди як тестовий» (`erased.deleted_whole`).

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

**The tempo, from the median** («П-6», owner 26.09.2026; `core/tempo.py`). A person's day is cut into runs of consecutive scans of one stage at one table — both testing verdicts are one stage, a change of table or of stage starts a new run, a reprint and a desk decision are not timed — and the seconds between two scans of a run are the time the second pack took. The tempo is the **median** of those intervals: a lunch is one long gap among dozens of short ones and moves it by nothing. A gap is a break when it is longer than `max(BREAK_FACTOR × median, BREAK_MIN_SECONDS)` — three medians, never under ten minutes — so a 20-minute pack and a 2-minute pack get different thresholds by themselves. The owner chose that rule over a setting on 26.09.2026: no pack has been timed on this plant yet, and a setting would be one number for every article; revisit it after a month of intervals. Fewer than two intervals is no tempo, and every screen says so in words, never 0. Where it shows: «Люди» has a «Темп» column («4,2 хв/шт», the family the person scanned most, the count of intervals on hover); «Потік» has «Темп за виробами» under the racks — per article and stage, the median of everybody's intervals with each person's own breaks cut out first, and no names; a person's «Сканування» tab writes «+2 хв» on each scan and a row «перерва 32 хв» under the scan that ended a break; the cabinet reads one line, «Між сканами: 4,2 хв (медіана з 14)». `/tv` showed none of it (З-8: no league on a wall) until it was retired, 11.11.2026 («Р-27b»). Recorded, not built: «Р-18b», the idle notice's second half — «no scan for k × the person's median» — once a month of intervals exists.

**Batches («КЯ-11», owner 29.10.2026; `core/tempo.py`).** A solderer solders seven packs and then scans them in a row, so «П-6»'s gap-per-scan read six gaps of seconds and one of seven packs' work: the board said «20 с/шт», every real gap was «перерва», and the phone's clock promised the norm in minutes. Since 30.10.2026 a run is cut further into **batches**: consecutive scans whose gap is under `BATCH_GAP_SECONDS` (60 s, strictly less — no stage here takes a pack in under a minute, and a scanner goes through a pile in 3–5 s) are one batch of k packs. The gap before a batch, less the deducted breaks of «ХК-7» that overlap it (`work_breaks`, read by `norms_service.break_spans`; a gap that lies wholly inside a break keeps its length), divided by k, is the time **each** of its packs took; the first batch of a run is untimed, as the first scan was. The median, `n` (packs timed, not scans) and the break threshold read those per-pack values, so pack-by-pack work reads exactly as before. A break is judged on the gap before the batch and marked once, on the batch's first scan — one «перерва» before the pile, never seven. Every reader goes through the same functions — the board's «Темп», the person's day, «Продуктивність», the article cards and «Графіки», the order ETA and the phone's clock to the norm (`seconds_left = packs_left × median`) — and each passes the day's breaks. The person's «Сканування» tab writes «7 шт за 35 хв · 5,0 хв/шт» on a pile's first scan and «пачками по 7, 5, 7» beside the day's tempo (`batch_size`, `batch_sizes` in `GET /production/worker/{id}`). No setting: the 60 s and the break factor are revisited after a month of batch sizes. **The day as a strip** («КЯ-15», 31.10.2026): the same marks, drawn — a person's «Сканування» tab and the phone's «Мій день» open a timeline of the day with a lane per table, a bracket per pile («7 шт · 35 хв · 5,0 хв/шт»), the tempo's breaks hatched and the deducted scheduled breaks as grey bands; the picture is `docs/frontend.md` «День людини».

**What each scan records** («П-7», the checklist). Collected on every scan since «П-1»: the moment, the person (through the table's binding), the table, the article (through the pack), the pass, the source (station, handheld or typed in), and on a defect the verdict, the reason, the stage, who found it and — since «П-5» — who made it. Not collected, by decision: which rack a pack stands on (racks carry no code, «О-3»; the stage says it), why a break happened (the tempo infers that there was one, «П-6»), the tester's measurements (a scan point the day ВТК's instrument can print a value), the tunnel and packing (not scan points, «П-3»). Waiting on hardware, not on code: the ВТК verdict on the plant — until the testing table has a PC and a scanner nothing reaches «готово». The foreman's book stays the pay source until «Звірка»'s two numbers hold.

### Графіки («КЯ-6»)

«Огляд» → «Виробництво» → «Графіки» (VIEW_PRODUCTION, 25.10.2026): one read, `GET /production/charts?start&end` (`services/production_charts.py`, ≤ 92 days, default the last 30, the `production_charts` limit), a period picker of 7 / 30 / 90 days or two dates, then six cards in this order: (1) output per day stacked by stage — assembled, welded, soldered, «ВТК: готово», scans at a table only, every day of the range on the axis; (2) the norm % per person — the eight with the most scans as lines over the period, a chosen day's bars for them, and everyone else that day in a table under it (people in the plant's order, invariant 28; output picks who is drawn, never the order); (3) defects by reason and by producer («П-5»'s rule, «Нікого не названо» for the nameless); (4) refused scans per day by class, stacked; (5) the tempo median per article and stage per week (lines, two intervals at least, breaks cut per person first); (6) reworks per week (a pack's pass > 1, counted once in the week its pass began). **The refusals are the seven-day Redis counters of «СК-2»** whatever period is picked, and the card says «за 7 днів»; a Redis that does not answer is a sentence, never zeros; «КЯ-6b» switches the series to «КЯ-2»'s table of every refusal. Named series leave out stealth people; totals keep them. Every chart that has nothing to draw says its own sentence instead of an empty axis («За цей період сканів зварювання й паяння не було — цех ще не сканував», «Браку не знайдено», «Відмов не було»), and every chart has its numbers as a table under it, because three of the eight light-theme hues sit under 3 : 1 on white. The colours are the eight `--p-chart-*` tokens in a fixed order (validated for colour-blind separation on both surfaces), except the output-by-stage series, which since «ЗВ-2a» take the stage tokens — assembled violet, welded blue, soldered amber, «ВТК: готово» green, the colours of the order's bar and a person's day strip (`docs/frontend.md` «Кольори етапів»); a ninth series folds into the table, never a new hue. recharts loads in its own lazy chunk (`ProductionChart.tsx`), honours reduced motion, and scrolls sideways only inside a card at 375 px.

## The station screen after «Р-27», pass 1

Built 07.11.2026 from the owner's approved pictures (S2 and the batch-fill clip of round 2) and his notes on them.

- **One shell for every station type.** While somebody holds the table the work row is two columns (`StationWorkArea`): the station's own work on the left, «Людина за столом» on the right (`StationPerson`). A free table keeps the whole row for its login code. The header no longer names the person; it names the table, «Комірки від: …» (or «Виробник не вказано») and a clock.
- **The person column.** Initials, name, post, «за столом з HH:MM»; the day's percent as «Заряд» (below); the tempo; «Сьогодні» — the runs of one task and one article, the current one marked; «Стіл сьогодні». No money: the screen is shared. The time estimate «До норми ≈ …» left the strip.
- **«Заряд» — the day's percent since «Р-27g»** (13.11.2026; the owner on S1a, 12.11: «побольше, массивнее и интереснее», his pick of the three variants 13.11; design P-108…P-115, round 8 the last). One 27vmin block: on the left a cell of ten segments of 10 %, drawn from the figure's own floored percent — the segment in progress fills partly (89 % = eight full and the ninth nine tenths), so every scan moves it and the level reads without the digits; orange (`bg-st-accent`) under 100 %, the accent at 100 % and over. Past 100 % a short second cell of three segments of the same height stands above the cap in green (`bg-success`), filling the same way (112 % = one full and two tenths); its room is kept in every state, so the cell never moves. On the right the figure at `text-st-charge` — the largest that fits, one size in every state (≈ 102 px digits at 1280 × 800, ≈ 75 px at 1024 × 768 in Plex since «Р-27f» and the tab fix, against 59 / 56 px before) — «за день від норми» under it, then the lines in a box as tall as the tallest state: «До норми N шт» + «цього виробу · M %» (remainder ceiled, so the two add up to a hundred); at 100 % and over «Норму виконано» once (the percent is not repeated) and «+N шт понад норму» — the whole part of (percent − 100) / 100 × the article's norm, absent under one piece. **An article in hand without a norm** (`day.norm` null: a welding or soldering card without one, or an assembly / ВТК run after a run that had a norm) keeps the figure and the gauge — they are about the day — and says «Цей виріб без норми — у відсоток дня не входить.» A day with no percent at all draws no figure and no gauge, never «0 %»: a welding or soldering card says the same sentence, assembly and ВТК say nothing here (the header already says «Для збирання норми немає — рахуються вироби»). The norm strip — «Норма дня · у перерахунку на …» and «N з M шт» — is gone; the remainder stays. The gauge is CSS (no image), `aria-hidden`; its only motion is a plain height change, none under reduced motion. Everything comes from the `day` block the screen already received (`percent`, `remaining`, `norm`), no new key.
- **The card clears the «Інструкції» tab** («Р-27g» fix, 13.11.2026): the work area's 44 px gutter (`STATION_WORK_MAIN`) is narrower than the tab, which sets its word in two vertical lines (64.7 px at 1280 × 800, 62.2 at 1024 × 768), so the card's right border ran 3–5 px under it. In landscape the person card takes a right margin of tab − 44 px − 2vmin + 12.5 px (`2.7 × --text-st-body − 14.5px − 2vmin`), so it stands ≥ 12 px clear on both plant screens, and reaches 1vmin into the 2vmin gap on its left to win the width back, so «Норму виконано» (251 px at 1024 × 768) stays on one line. The work column and the tab are untouched; the figure follows the column (`40cqi`).
- **«Сьогодні» in a narrow column** («Р-27g», the rounds' rule): when the person column is under 520 px (both plant screens — 457 and 358 px) a run takes two lines — the time and the task, then the article in the row's own size (whole, or ending in «…», never clipped) with the count and the percent right-aligned, at least 12 px between them; the current run's marking covers both lines. Wider, a run stays one line. The list shows whole rows only (its height is a whole number of rows, two in sight on both screens), scrolls to its end, and scrolled away from its top it draws a 1 px line there — no fade and no mask over a row. The label and the rows keep one 6 px gap. Two articles of one scheme («PRO-6S3P-21700-EVE50E-01», «PRO-6S3P-21700-50S-01») no longer read alike at 1280 × 800.
- **The strip.** The last print job on an assembly table («Останній друк 11:52 — № 2893–2912, 20 етикеток»), and always the break chip, `aria-live="polite"`: «До перерви 42 хв» / «Перерва до 10:25 · сканування працює» / «Перерв сьогодні більше немає». The row is `whitespace-nowrap`; the priority notices (badge, printer, homing) still take the left of it.
- **The data.** `GET /production/station/{code}` carries four new keys, all read in `Backend/services/station_day.py`: `day` (from the same `worker_norms` read as `norm_clock`, so the two never disagree), `batch` (assembly only: the last `LabelRun` today and its units, grouped by the shared `created_at` and `created_by_id` of one mint; scanned = an «assembled» event anywhere, refused = a `ScanRefusal` at this table since the print), `next_break` (the merged break rules) and `cells_from` (the card's cell maker through `BatteryCell` → `CellManufacturer`, outer-joined).
- **The batch panel** (`BatchPanel`, assembly, under the work area): one tile per label in scan order; scanned tiles at half-strength green (`bg-batch-ok/50` — the owner: the green too loud, the red right), refused full red, waiting dashed; numbers only up to four rows; a tile that changes while the screen is up fills left to right in 240 ms (`.batch-fill`, a step under reduced motion). The heading is one row.
- **The flashes.** The accepted flash is half as opaque (`opacity-50`). The refusal shows solid 250 ms, rests 1.75 s at 30 %, then stays faint (8 %) with its card — since «Р-27p» for six seconds more (eight from the scan), or until a touch, Escape, the next scan or a press of «Брак» (`raiseFlash(null)`).
- **«Брак»** (`DefectButton`) is outlined at rest with «спершу натисніть, потім скануйте» under the word, and red while armed.
- **The pick pane** shows the list until a run is picked, then the confirmation card alone; «Ні, інший виріб» brings the list back.
- **The run card** opens with S2's article band — the article at `text-st-battery` on the card's colour, «рев. NN» beside it — and «Замовлення № … · залишилось …» under it. The ticks scroll in their own box; the quantity row and «Ні, інший виріб» are pinned under them, and the batch panel is capped at 26 % of the work column with its tiles scrolling, so at 1280×800 with 100 labels the print controls never give way. The print button is S2's orange (`bg-st-accent`) once the card is ticked, grey before; the norm bar takes the same token.
- **One refusal on the glass.** The red strip above the scan tile was hidden (`sr-only`) while the centred card of `ScanFlash` stayed up until the next scan. Since «Р-27p» the card ends after eight seconds, so the strip is visible again, red, with the serial and the time — the card is what the eye catches, the strip what it reads later. A scan kept on the device keeps its yellow strip.
- **The scanner and a focused tick.** A tapped tick keeps the keyboard focus; the wedge listens on the document in the capture phase and prevents the Enter, so the scan lands and the tick is not toggled (`useWedgeScanner.test.ts`, «reads a scan while a check mark of the run card holds the focus»).

### Who sits is part of the screen («Р-27r», P-176 D7, 28.11.2026)

On 28.11.2026 a person refused twice left a1_0 by taking another table; the tablet kept the working screen with no code, and when the next person sat down three minutes later it played the first person's red card again. Two causes. `StationWorkArea` returned a different tree for a free and a held table, so `LastScanFeedback` was remounted on the change and replayed the sound and the flash of the answer it still held; and the work screens kept that answer (`feedback`) across the binding change, while the free tile shows only when there is no answer. The server was not at fault: `bind_worker` already notifies `station:<previous code>` on a move, and the page refetched — it drew the new binding over the old person's state.

The rule now (`features/stations/sitting.ts`): a sitting is the binding itself, by its own number (`seat_id` since «Ж-15c», 24.12.2026; `worker_id@bound_at` before), so a person who leaves and sits back down is a new one, and two hidden people one after another are two. Every change — somebody → nobody, nobody → somebody, A → B — clears, while rendering, what belonged to the person: the answer and its card, the page's flash, the open pane (pick, order, battery), «Брак»'s dialog, the testing bench's defect form, and the scanner's last burst word. An answer that arrives after its sender left is dropped (`isCurrent`), so nothing is shown or heard for a card that is not on screen. The table's last scan is drawn only when the person sitting made it during this sitting (`scanOfSitting`: the server says so with `last_scan.seat_id`). What belongs to the table survives: a label run printing, the printer line, the lock. `StationApp.sitting.test.tsx` holds one case per change.

### The product's picture is large, and a press opens it on the whole glass («Р-27x», P-212, 14.12.2026)

The owner's photos of 14.12.2026 (the 11" tablet at a1_2, a page of 962 x 601 CSS px): the 3D model on the confirm card was a strip about 22 px high. The cell was about 200 x 150 px, and the viewer's own row («Увесь виріб: …» with its button) wrapped to five lines inside it and took the rest. Four changes, all in the browser:

- **The card draws the picture bare.** `BatteryPreview` with `fill` passes `bare` to `ModelViewer`: no legend, no button, the canvas has the whole cell. The legend and the button are on the whole-screen view.
- **The card is wider while it is open.** On a landscape screen short of room (`st-short`) the person column goes from 1.55 : 1 to 2.9 : 1, and the two halves of the card are 13 : 12, so the quantity and «Ні, інший виріб» share one line. At 962 x 601 the cell is 321 x 224 px. In a column under 230 px the initials leave and the name may take two lines.
- **One press opens it whole.** «Відкрити на весь екран: {назва}» is a transparent button over the picture with the sign in its corner; the modal holds the same picture, the name and «Закрити». The viewer is one DOM node moved between the two places, never a second one: a weak tablet has one WebGL context and parses the file once. A photo opens the same way. The next scan closes it, so the verdict of a scan is never behind a model.
- **The camera stands closer.** `turntableFit` in `useModelScene.ts`: `docs/3d-models.md` «The frame of a turning pack».

**The model turns under a finger on the card itself («Р-27z-3», the owner 19.12.2026: «пальцем покрутить нельзя»).** The transparent button still covers the canvas and decides what the press was (`features/stations/turnInPlace.ts`), once, by its first 8 px: less than that is a tap and opens the whole screen as before; sideways turns the model where it stands (`ModelViewer`'s `ref` lends `turnBy`), up and down belongs to the list (`touch-pan-y`) and never turns anything. A photograph has nothing to turn, so every press opens it. A drag ends the opening turn for good; the whole screen and the way back frame the model afresh. The model's saved picture (`model3d_thumb`, else the photo) stands in the box until the model is ready and stays there when the model never opens - the reason is said on the whole screen. One turned model at a time: when another card's model is turned, this one gives its scene up for its picture until a drag, a tap or the next scan. Chrome swallows the tap right after a fling, on any button; that is not ours.

### The last-scan block never overlaps («Р-27s», P-176 D8, 28.11.2026)

The finished run card (`shrink-0`) stood above the last scan and squeezed it; the tile (`shrink-0` as well) overflowed its `min-h-0` column without clipping, and the batch line was painted over its last rows. Now: a finished run card folds on the next scan (the run panel keeps it); the column clips at its own edge; and when the content is taller than the column it gives way in the order P-110…P-116 set — the credited name to the surname first, then the article to one line with «…» (`useTightBox`, measured by `ResizeObserver`, given back only when the column has the room the whole content needed). The batch heading wraps rather than clipping. Nothing fades and nothing lies under another line. Motion is off on the kiosk, so a scan replaces the tile at once and two scans inside a second leave one block.

## The hall plan («О-5», `/hall`)

«Огляд» → «Виробництво» → «Схема залу» opens the plant drawn to the owner's workbook: every table where it stands, filled with the accent while somebody sits at it (the surname on the table, the whole name and the time they sat down in the panel beside it), plain while it is free, grey while it is switched off, dashed while it is still only on paper. Feeders are tinted, racks hatched, zones are dashed frames carrying their name and the letter their tables are coded by. `features/hall/HallPlan.tsx`; the drawing is one `canvas_documents` row (`docs/database.md`, «The hall plan»).

- **Who sees it.** Anyone with `view_production` reads it; it refreshes on the `production` topic, so a phone taking a table repaints the plan at once, and every 30 s besides. Only `manage_production` arranges it.
- **Arranging.** «Редагувати схему» is a mode of its own, so a finger resting on a tablet never drags a bench across the hall. In it: «Додати» puts a table, zone, feeder, rack, wall, door or note where the plan was last clicked; a drag moves an item on a 20 px snap (half a workbook cell), the square in the corner resizes it or moves a wall's end, the arrows nudge the selected item (Shift for a whole cell), «На передній план» / «На задній план» restack it. Nothing reaches the server until «Зберегти схему»; «Скасувати зміни» asks before it throws an arrangement away, and leaving the page with one unsaved asks too.
- **Two people at once.** A save names the version it was drawn over. If somebody saved in between, the save is refused with their name and the time — «Схему вже зберіг … Ваші зміни не записано» — and «Завантажити нову версію» replaces the drawing on screen with theirs. A plan saved elsewhere while one is being arranged says so above the drawing before the save is even tried.
- **Tables on the plan are the rows of «Столи».** A new table added on the plan is on paper: its code is the next free one in the zone under the click (`s4_9` after `s4_8`), its name and stage follow the zone's letter, and «Створити стіл» in the side panel makes the row — switched on, exactly as «Додати стіл» on «Столи» does, with the code fixed from then on. A table outside every zone is refused with the sentence that says to click inside one. A table that already exists and stands nowhere on the plan is listed under «Столи поза схемою» and placed with «Поставити». «Прибрати зі схеми» takes an item off the drawing; a table removed that way stays a table.
- **What acts at once.** The selected table's «Вимкнути стіл» / «Увімкнути стіл» and «Наклейка стола» act on the row immediately, as on «Столи», and need no save.
- **The first drawing.** An empty plan offers «Заповнити з книги залу»: the committed conversion of «СХЕМА ЗАЛУ НАРЯД.xlsx» (7 zones, 92 tables, 8 feeders, 16 racks — a workbook cell is one 40 px step; there is no metre in the workbook, so the second sheet is laid to the right of the first and the owner moves things to where they really stand). It asks first, because it creates what cannot be deleted: the 56 soldering and welding benches become rows **switched off** — on no QR sheet, taking no scan — and the other 36 tables stay on paper until «Створити стіл». A code that already has a row is linked and left as it is. «Почати з порожньої» starts with nothing instead.

## What a table is since «Я-19» (26.11.2026, plan P-161 D1, D2, D5, D7–D9)

**A table drawn on the hall's scheme is a `workplaces` row from the first press.** The paper stub (`planned_code`) is gone — from the editor, from the `hall` document (the jsonpath CHECK `ck_canvas_documents_hall_no_paper` refuses one) and from the plans the migration re-keyed. «Стіл» in «Розподіл» → «Схема» sends `POST /api/v1/production/workplaces {zone_item_id, x, y, version}`: the server (`canvas_service.create_table`) takes the code from the zone's letter (`core/hall_codes.suggest_code`, the next free `a1_N`), the name and the stage from the same letter, snaps the box to the 20 px grid inside the zone or finds a free cell (a full zone puts it in the zone's corner and says so), writes the row **switched off** and its box in one transaction, bumps the scheme's version and journals «Додано стіл …, вимкнений». A body with a typed `code` and no zone (the «Столи» form) makes the row too; with no zone of its letter on the scheme it stands off the scheme and the answer says «Стіл створено поза схемою…». «Створити стіл» and «Створити всі заготовки» are gone; `POST /hall/mint-paper` answers «nothing to do» for one release, then goes.

- **A draft until it has worked.** `workplaces.first_on_at` is when the table was first switched on (NULL: never). While it is NULL the code may be changed (`PUT /workplaces/{id} {code}`) and the table deleted; once set, the code is for ever («Стіл {code} уже працював…»). `ck_workplaces_first_on`: an active table always has the date.
- **It switches on when it starts to work.** A tablet, a PC or a page put on an off table switches it on in the same press, and the move's journal line says so («… і ввімкнув цей стіл»). A sticker for an off table is a write first — `POST /workplaces/{id}/switch-on-for-sticker` (journal «Увімкнено стіл … для друку його наклейки»), then the PNG: `GET /workplaces/{id}/qr.png` changes nothing, whatever its query, so a link opened in a manager's browser cannot switch a table on (the foreign-Origin check guards only writes). Switching off stays a hand's decision.
- **Taking one away** (`DELETE /workplaces/{id}`). Never on → the row, its box and its plan cards go («Видалено стіл …»). Ever on → off and out of the drawing, history kept («Прибрано стіл … зі схеми залу й вимкнено»). Refused while a device stands on it, a day plan (or «Типовий план») seats somebody there, or somebody sits there now. The board's tables carry `can_delete` for the button's label. The button itself is «Я-20» (the table's card).
- **The stage while seated.** A stage change at a table somebody sits at is refused («За столом працює {name}. Звільніть стіл…»); moving a table off assembly takes its printer off and says so.
- **The order** of every list of tables — «Столи», the board's list, the QR sheet, the plan's export, the idle seats, the phone's list — is the scheme's (`core/table_order.py`, its twin `features/hall/tableOrder.ts`): zones top to bottom then left to right, codes naturally (`a1_2` before `a1_10`), tables outside every zone after them, tables off the scheme last. `display_order` is dead: no screen or route reads or writes it.

## Creating the tables and printing their QR codes

One `workplaces` row per station, made on the control panel: «Огляд» → «Виробництво» → «Столи» (`features/control-panel/sections/production/WorkplacesCard.tsx`). Only a `MANAGE_PRODUCTION` holder sees that tab, the right the routes themselves ask for. The same tab sets «Поточний виріб», the article the assembly station offers second in its picker — an offer, never the pick, since «СК-19».

- **Adding a table.** The form under the list takes «Код», «Назва на станції» and «Етап»; «Додати стіл» creates it switched off since «Я-19» — on its first device or its sticker it switches on.
  - The code is lower-case latin, digits and underscore, at most 16 characters (the server trims and lower-cases it first). It is what the unit's instance name, the station's address and the table's QR all carry, so **it is never renamed**: neither the screen nor the update route offers it. A table that leaves the floor is switched off, not recoded.
  - The name is the table's name as the workers know it, at most 80 characters, drawn on the station's header and under the table's QR.
  - «Етап» is the `station_kind`: one of the four kinds above, or «Без етапу» for a table that records no stage.
- **The table's printer.** «Принтер» on a row points an assembly table at the machine beside it (`docs/printing.md`, «The printer on the table's own PC»). Several tables may share one machine standing between them. Emptying the field does not stop the labels — it moves them to the plant-wide `unit_qr` printer in the server room — so that one direction asks first and names where the paper would come out.
- **Changing one.** «Змінити» on a row edits the name and the stage, then «Зберегти» or «Скасувати». The «Увімкнено» switch turns a table off or back on at once; a table switched off refuses every scan (the sentence is under «When a station refuses») and drops off the QR sheet. **Switching off a table somebody is standing at spends that seat.** Since «О-4» the server closes the occupant's binding with the reason `retired`, ends the station session that seat opened, and names the person in the journal line: «Змінено стіл «{label}»: вимкнено, звільнено {ПІБ}». Flipping the switch back on does not seat him again — an inactive table answers `INACTIVE_WORKPLACE` to every scan and every bind, and once it is active again it is an empty table that the person binds to from his phone like any other. That is why this is the one direction on the card that asks first, naming the occupant and saying plainly that switching back does not return him. Switching a table **on**, switching off a table nobody holds, and renaming one are never refused. «За столом» shows who holds each table now.
- Every creation and change lands in the journal («Додано стіл …», «Змінено стіл …»).
- **The order** of the list and of the QR sheet is the scheme's since «Я-19» (above); `display_order` is no longer read or written.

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

## Wake: a table PC switched on from the panel («ПГ-3a», plan P-168 amendment 1, D6)

**Why.** On 26.11.2026 station-3 stood dark for a night and a morning and the only answer was a hand at the box. A silent PC is now switched on from «Пристрої» → «Увімкнути ПК» (`MANAGE_DEVICES`, the right that already reboots a PC). The triggers before the shift and at a refused print (T1, T2) are «ПГ-3b», merged only after the bench proof below.

**Arming, once per box, by root — row 13 of `scripts/station-kiosk/robustness.sh`.** (The plan calls it row 12; row 12 of section 7c was already the VT lock, so the arming row is numbered 13.) One drop-in, `/etc/systemd/network/99-default.link.d/50-prometheya-wake.conf` = `[Link]` + `WakeOnLan=magic`. A drop-in to the distro's default link file and **never a link file of its own**: an own file that matches the card replaces the default for it, loses `NamePolicy`, the card comes up as `eth0`, ifupdown does not find `enp1s0`, and the box is off the network until somebody sits at it with a keyboard. The row proves itself before it ends: `udevadm test-builtin net_setup_link` per wired card must still name the card as it is named now, must still pick `99-default.link` and must list the drop-in; otherwise the row removes its file and exits non-zero naming the failed check. It takes effect at the next boot and does not reboot by itself — reboot the box between shifts. On a box already running, `sudo bash robustness.sh --wake-only` runs the row alone; on a new box `setup.sh` runs it (step «wake by network») and asks for the reboot it ends with anyway.

**Agent 1.2 says what the card is.** `station.net`: one entry per physical wired card — `{name, mac, ipv4, prefix, wake}`, `wake` read from `device/power/wakeup` (`enabled` → `armed`, `disabled` → `off`, anything else `unknown`). Kept in `print_agents.last_report`, so it outlives the silence it is needed for. Every PC row says it: «Вмикання по мережі: готове» · «не налаштоване» · «невідомо — це показує агент від 1.2» (since «ПГ-6c»; the cure stands on the agent's update line right above it) (and, for a 1.2 agent whose card did not say, «невідомо — ПК цього не повідомив» — the wake is still sent).

**Two senders.** `waker` (`Backend/waker/__main__.py`), a compose sidecar on the backend image in the host's network, reached by the backend over the Unix socket `/run/waker/wake.sock` (volume `waker_sock`): three magic packets to UDP 9 of the directed broadcast of every IPv4 network the host is on. And every live neighbour PC on agent ≥ 1.2 that reported the same network — two at most — relays the same packets to `255.255.255.255:9` from its poll answer's `wake` list. `services/pc_wake.py` decides: it refuses an on-line PC, a revoked one, one that never reported a card, one whose card said `off`, a second press within 30 s, and a wake nobody can send — each with its sentence. The row then reads «Сигнал надіслано о … — із сервера і через ПК «…». ПК вмикається до двох хвилин.» and settles by the PC's next poll: within 150 s «на зв'язку з …», otherwise «не відповів на сигнал о … — перевірте живлення і мережевий кабель». The press is a «Пристрої» journal row naming who and through what.

**BIOS, by hand at the box, once — the commissioning list.** F10 on the HP t520:

1. «After Power Loss → Power On»
2. «S5 Wake on LAN → Enable»
3. «S5 Maximum Power Savings → Disable»
4. наклейка «ПК столу · …» на корпусі — not a BIOS line: «Пристрої» → the PC → «Надрукувати наклейку на ПК» («ПГ-4», below), stuck on the box before it goes under the table

The floor answered proof (D) before the bench did: on 02.12.2026 station-3 had been off since 29.11, its card reported `armed`, the owner pressed «Увімкнути ПК» three times in three minutes (both senders, the «Пристрої» journal), and the box stayed dark until a hand pressed its button. An armed card is not enough on this box as it stands — HP's defaults, or no standby power; the three lines above cover both, so they are a required step of commissioning (owner step Ш-50), not an option. «After Power Loss» is needed in either case for a hall whose strips are switched off for the night (card В-133 — answered «не знаю» on 27.11, so it stays on the list).

**What a wake cannot do (D6.8).** A pulled plug, a strip switched off, a pulled network cable, a dead box: no packet helps, and the «ПГ-1» sentence already names the hand's errand. A box that never ran agent 1.2 has no known card. The first power-on of every box is a hand.

**The bench proof — on ONE box with a person beside it, each line filled at the box (D6.9).** Nothing is switched on by belief; «ПГ-3b» is merged only after (A)–(C) pass.

| | Step | Expected | Box, date | Result |
|---|---|---|---|---|
| A | After the reboot that follows row 13 | the row reads «Вмикання по мережі: готове» | | |
| B | A clean power-off (root) → «Увімкнути ПК» | the PC polls within two minutes | | |
| C | A four-second press on the button → «Увімкнути ПК» | the PC polls within two minutes | | |
| D | The plug out for 10 s and back | the box starts by itself; if not → «Увімкнути ПК»; if neither → that box needs the BIOS visit | | |

## Return: a revoked PC comes back in one press («ПГ-2», plan P-168 D4)

**Why.** station-1 was revoked on 21.11.2026, stood switched on with its printer plugged in, and was refused every ten minutes for five days — seen only in its own journal. Its key had never left the plant, so the only way back, «Зареєструвати знову», cost a person at the box with a new code for nothing. It was returned on 26.11 by a hand-written UPDATE.

**The knock.** A poll with a revoked PC's key is still a 401 with `AGENT_REVOKED_DETAIL`; before it, `print_agent_service.note_knock` writes Redis `agent:knock:{agent_id}` = `{at, ip}` for 25 minutes. Best effort: a Redis failure is logged and the refusal is the same. An unknown key leaves nothing — there is no row to say it about. Both PC lists (`GET /admin/devices`, `GET /admin/printers/agents`) carry `knock` on a revoked row only (optional; a stale knock on a returned PC is not shown), and the row says «Прибрано з системи 21.11. ПК увімкнений і просить доступ — востаннє о 21:52, адреса 192.0.2.45.» or, without a knock, «Прибрано з системи 21.11. ПК не на зв'язку.»

**«Повернути ПК».** `POST /admin/printers/agents/{id}/restore`, the revoke's own guard (`MANAGE_PRINTERS`, the `printer_admin` bucket). It clears `revoked_at`, `revoked_by_name` (the pair `ck_print_agents_revoked_pair` holds together) and `offline_notified_at`, keeps `key_hash`, and journals «Повернув агента ПК «…»» under «Принтери». The PC is accepted at its next retry, within ten minutes. A row with no stored key, or one that is not revoked, is a 409: «Цей ПК не зареєстровано — видайте новий код.» No confirmation — «Відкликати» undoes it — and no success toast: the row's own state is the proof. On a knocking row the button is the first act; on a silent one it stands after «Зареєструвати знову». Every revoked row carries «Якщо ключ цього ПК міг потрапити до чужих рук — не повертайте, а зареєструйте знову: це видасть новий ключ.» — the return trusts the old key, the new code replaces it. The station's refusal (`not_ready_detail`) now ends «… Покличте адміністратора: Панель → Пристрої → ПК «{pc}» → «Повернути ПК».» Tests: `tests/test_agent_restore.py`, `devices/PcRestore.test.tsx`.

## The PC's sticker («ПГ-4», plan P-168 D5)

**Why.** The station's refusal names its PC, and the box under the table said nothing. «Пристрої» → a PC → «Надрукувати наклейку на ПК» prints one sticker «ПК столу · {pc}» (`pc_name`: the site name, else the hostname) on a printer the person picks from the page's active cards, the PC's own card first.

**Nothing new is laid out.** `services/pc_sticker.py` puts the line through `plan_label` with no rows — the search every sticker uses — so it is centred at the largest multiplier the roll holds; the bytes are `ezpl_items` (cp1251 text commands, queued at that machine's code as a `test` job through `refuse_unless_ready` and `print_and_wait`, the checks «Тестовий друк» makes), and the preview (`GET /admin/devices/pcs/{id}/sticker?printer_code=`, a base64 PNG) is `render_items` of the same list. `POST` the same path prints and journals «Надрукував наклейку «…» на принтері «…»» under «Пристрої»; both are `MANAGE_DEVICES`. One line only — a name broken over two lines on a box reads as two names — so a roll too narrow is a 422: «Наклейка «ПК столу · …» не вміщається в один рядок на рулоні 30 × 20 мм. Оберіть принтер із ширшою наклейкою.» On today's rolls that is every 30 × 20 table printer; the 58 × 40 holds a PC name of 16 characters, the 65 × 20 of 19. Tests: `tests/test_pc_sticker.py` (the bytes and the preview from one item list), `devices/PcSticker.test.tsx`.

## The agent's own update: the server and the panel («ПГ-6b», «ПГ-6c», plan P-175)

**Why.** On 28.11.2026 station-1 still ran agent 1.1 while 1.2 had shipped the day before: a new agent was one root line with the administrator's password per PC, typed by the owner. The PC side (download, signature, trial, fallback) is «ПГ-6a»; this is what the server decides — **when** a PC is told that a newer version exists — and what «Пристрої» says. The server cannot make a PC run anything: the PC checks every file against a key that is not on the server.

**The release is this image's own file.** `services/agent_release.py` reads `station_agent/agent.py`, `agent.py.sig` and `release_signers` once per process. A build without the signature offers nothing, and the strip above the PCs says «Оновлення агентів вимкнено: у цій збірці сайту немає підпису агента.» A deploy that brings a new signed file is the release; there is no upload.

**The guards, in plain words — an automatic offer needs all nine at the moment of the poll** (`check`, which names the first that said no):

1. nobody is seated at any of the PC's tables (the tables its printers print for and the tables its screen shows);
2. no scan and no refused scan at those tables for ten minutes;
3. no label waiting or in hand, no print answered in ten minutes, no label run still printing or stopped;
4. no «Перезапустити екран» / «Перезавантажити ПК» waiting, and none answered in the last two minutes;
5. the PC has polled without a gap for three minutes and has been up for three;
6. the server itself started more than five minutes ago (its memory of prints and polls is empty after a deploy, and empty is not «idle»);
7. the order: the canary first, the rest after it (below);
8. the switch «Оновлювати агентів самостійно, коли стіл вільний» is on and the PC's own «Не оновлювати цей ПК» is off;
9. nothing repeats: a version that failed on this PC is never offered to it again; after a `busy` refusal two minutes pass, after `download` / `disk` / `network` ten, and three such troubles in a day end the day.

The agent then keeps its own ten idle minutes before it acts. A PC on agent below 1.3 or an installer below generation 3 «сам не оновлюється» and never gets an offer or a row.

**«Оновити зараз».** A person's decision: it skips 1, 5, 6, 7, the switch and 9, and keeps the rest. A refusal is the server's sentence, said beside the button, with the table and the minutes: «За столом «Пайка 3» сканували 3 хв тому. Агент оновлюють, коли стіл не працює 10 хвилин.», «На ПК «…» друкували 2 хв тому. …», «… триває друк: 5 етикеток у черзі …», «… не на зв'язку …». The button stands only on a PC that waits and is on-line. A held PC refuses it too — release the hold first.

**The canary and the waves.** The PC named under «Нову версію першим перевіряє», or else the one with the lowest number — skipping one that has been silent for a day while an update waits, and always skipping a held PC and one whose installer is below the release's: neither can take the version, and the rest would wait on it for ever. The others wait until its attempt has been `done` for thirty minutes and it still polls with the new version; then at most five PCs are in flight at once, not counting the asking PC's own open attempt.

**The halt.** One PC whose start failed because of the version itself — `signature`, `sha256`, `version`, `compile`, `selftest`, `crash`, `hang` — stops that version for every PC, the button included: «Версію 1.4 зупинено: вона не запустилась на ПК «…». Чекаємо наступну версію.» The next signed version clears it. `download`, `disk`, `network` and `installer` are the PC's own trouble and halt nobody.

**`staged` is checked once more.** The PC's `staged` ack re-runs the same guards as the poll that repeated the offer; one that says no (somebody sat down or scanned in between) answers 409 with a sentence, the row stays `offered` and the PC undoes its trial and answers `refused busy`. A `rolled_back` (`crash` or `hang`) on a `done` row is the launcher's fall-back after promotion: the row turns `failed` and the halt applies as for a trial that crashed.

**Every attempt is a row** (`agent_updates`: offered → staged → done | failed | refused | deferred; one open row per PC by a partial unique index). An `offered` row nobody took within five minutes becomes `deferred`, a `staged` one that never said «running» within fifteen becomes `failed (hang)` — closed lazily, at the next poll or page read. A late «running» from the PC still turns either into `done`. While an attempt is staged, a print to that PC that times out says «ПК «…» саме оновлює агент — повторіть друк за хвилину.» instead of sending somebody to the cable.

**Journal and Telegram.** «Пристрої»: «Агент на ПК «…» оновлено 1.3 → 1.4 (сам)» / «(кнопкою — {хто})», «Агент на ПК «…»: версія 1.4 не запустилась (…), ПК працює на 1.3», the switch and the hold by name. Telegram (`agent_update`, `MANAGE_SYSTEM`, the device alerts' channel): a failure once per PC and version, a halt once per version, the end of the rollout once («Агент 1.4 стоїть на всіх ПК, що оновлюються самі: 3.», a Redis `SET NX` per version). A `busy` refusal and a `deferred` are rows and nothing else.

**The routes.** The agent's: the poll answer's `update {attempt, version, sha256, size}` (only on a poll that brought no job, command or relay), `GET /api/v1/agent/release/agent.py` and `…/agent.py.sig` (Bearer key, transport gate, 30 per ten minutes per key; 404 with the sentence above when unsigned), `POST /api/v1/agent/update/ack`. The panel's, under `MANAGE_DEVICES`: `POST /admin/devices/agents/{id}/update`, `PUT /admin/devices/agents/{id}/update-hold`, `PUT /admin/devices/agent-updates`. The switch and the canary live on `production_settings` (`agent_auto_update`, `agent_canary_id`), the hold on `print_agents.update_hold`. Tests: `tests/test_agent_updates.py`, `devices/AgentUpdate.test.tsx`.

## «Допомога за столом» — the start of a shift and what to do («ПГ-5b», plan P-174)

It replaced the per-table workers' sheet of «ПГ-5» on 07.12.2026, after the owner read those sheets (28.11.2026: too much text, too few pictures). One guide for every table, kept in the app and drawn three ways from one file, `Frontend/src/features/guide/guide.uk.json`:

- **The station's «Інструкції» tab opens on it.** At the top «Допомога за столом»: «Початок зміни» first, then the five groups («Екран планшета», «ПК столу і принтер», «Сканер», «Вхід за стіл», «Під час роботи») with their counts; under them «Інструкції цього столу», the director's knowledge base as before. A table with no printer hides the printer group and says so in one line; a table whose printer is not its own PC's hides the PC step (`stationDevices`).
- **«Що робити?» beside every lasting problem sentence** opens the sheet on that problem's card, and «Назад» goes to the guide's top: the header's printer strip (`printerHelp`), the refusal strip over the scan tile and the scanner's own notices (`LastScanFeedback`), the code tile's «Код з'явиться, щойно стіл з'єднається з сервером». On a phone, a refused seat («Ви увійшли в систему, але стіл не зайняли.») carries the same press, a link to `/help/<card>`. Never beside good news. Each pair is a literal `guideCard('…')` at the call site, so CI resolves it.
- **`/help` on a phone needs no sign-in** (q1 = «a»): it asks the server nothing. A plain search («Напишіть, що не працює») over the titles, the screen sentences and the ways a worker says it; every card is shown, since a phone does not know its table. At the bottom the home line of «СК-50»: «Зарплату й виробіток можна дивитися з дому: «Мій профіль» → «Вхід з дому».»
- **The paper is three A4 pages** (q2 = «a»), `/help/print`, printed to `docs/worker-guide/dopomoha-za-stolom.pdf`: page 1 «Початок зміни» — six pictures with one line each, the scanner's check code (a QR of `0000000000`, the printer's own test label: «Сканер працює» at any table, nothing recorded) and the QR to the phone's help; pages 2–3 «Якщо не працює», the twelve commonest cards (`PAPER_CARDS`), six a page.

**The start of a shift, as the guide teaches it.** 1 «Живлення»: the extension on, the tablet charging. 2 «Екран»: touch it, it must say «Стіл вільний». 3 «ПК столу і принтер»: only while the strip says «Принтер: ПК вимкнений з …», press the PC's button (the step leaves when the wake is proven, «ПГ-3b»). 4 «Сядьте за стіл»: the phone's camera on the screen's code. 5 «Сканер»: the check code, «Сканер працює». 6 «Працюйте»: look at the screen after every scan. After the shift: «Звільнити стіл» and the badge. Every failure ends in «Не допомогло — покличте бригадира.» and nothing else — no phone numbers, no names (В-135 = «a»).

**Pictures.** Screens are real screenshots of a stand, never drawn and never the plant: `scripts/worker_guide/stand_seed.py` writes a free table and a table with a made-up person seated into an empty `*_pg5b` database, `shoot.mjs` takes the four screens at 1280×800 from the Vite dev server pointed at that stand's backend (`VITE_PROXY_TARGET`, and `VITE_API_BASE_URL` set to the dev server's own origin), and `to_webp.py` writes them into `pictures/` with the stand's login code blurred — a code in a picture on the paper must not scan; the paper's two codes are the live ones. Hardware is the maker's photo (the Samsung SM-X200, the Godex G500; `S/pg5b_pics/photos/sources.txt` at the design) with numbered marks drawn from coordinates in the JSON, never painted in; the table PC and the scanner, whose maker's photo is not to be had, are drawn outlines. All pictures together stay under 1.5 MB: they are precached (`webp` in the service worker's patterns), so the drawer opens with no server.

**When it is rebuilt.** `scripts/check_worker_guide.py` runs in the language gate: a quoted screen sentence gone from its file, a card past its word budget (a title ≤ 6 words, a step ≤ 9, at most three actions of ≤ 12), a phone number, an address or a person's name in a card, a missing picture, a mark with no action, or a «Що робити?» naming no card fails CI. A reworded screen sentence means: edit the card, `npm run build`, `node scripts/worker_guide/build.mjs` (it opens the page at the plant's public address with every file served from `Frontend/dist`, so the QR says that address and nothing reaches the network), print, laminate. The page never takes its QR's address from the URL: a crafted `?origin=` would print a code that leads elsewhere, and workers are taught to scan.

**What the build could not read (07.12.2026).** The plant's refusal counts, by which D7 ranks the paper's twelve, and the plant's `station_devices`, which would name the PC model: no plant access from the build. The first six are the approved page's pick, the other six the builder's judgement; the PC stays an outline. The AI search over the same cards is «ПМ-1», later.

## The agent updates itself — the PC side («ПГ-6a», plan P-175)

**What an update is.** It replaces the agent's one file and restarts the agent's one process — about 7 s without printing (`RestartSec=5` plus the start); a print pressed in that gap waits, because the server waits 15 s for the ack. It never reboots the PC, never restarts the table's screen (the kiosk is another unit), and never touches the unit, the launcher, udev, polkit, the wake drop-in or a package: those are root's, and stay a hand's job with `bootstrap.sh`. A release that needs a root-side change says so in the file itself — `REQUIRES_INSTALLER = <n>` — and a PC whose installed generation is lower refuses it with `installer`. Scanning never passes through the PC, so the worst an update can do to a working table is delay a label.

**The files on a PC.**

| Path | Owner | What it is |
|---|---|---|
| `/usr/local/bin/prometheya-agent` | root | the launcher (`scripts/station-agent/prometheya-agent`): picks what runs on every start, supervises a trial |
| `/usr/local/lib/prometheya-agent/agent.py` | root | the floor: what `bootstrap.sh` installed; nothing overwrites it |
| `/usr/local/lib/prometheya-agent/release_signers` | root | the public half of the release key (`Backend/station_agent/release_signers`) |
| `/usr/local/lib/prometheya-agent/installer_generation` | root | `3` since this design — the number the agent reports and a release names |
| `/var/lib/prometheya-agent/` | printagent, 0750 | the unit's `StateDirectory=`: `versions/<v>/agent.py` + `agent.py.sig`, `current` (version and the attempt that promoted it), `current.quick` (the launcher's count of quick exits), `trial` (version and attempt id), `trial.starts`, `trial.alive`, `failed`, `incoming/`, `last_fallback`, `unheard` (a `staged` that got no answer) |

Nothing in the state directory is trusted: the agent's own user can write all of it. **The launcher runs a version from there only when** its signature verifies against the root-owned signers file (`ssh-keygen -Y verify -I prometheya-agent-release -n prometheya-agent`), the file declares the version its folder is named for, that version is above the floor's, and it is not in `failed`; otherwise it runs the floor. A version is up to four numbers compared as integers — «1.10» is above «1.9» — read off the line `AGENT_VERSION = "…"` by one `sed` expression in the launcher and `VERSION_LINE_RE` in the agent (one test feeds both the same lines). Any subcommand other than `run` (`enroll`, `selftest`) goes to the chosen version untouched.

**The agent's checks, on its own clock (D7).** An offer (`update` in the poll answer) is acted on only at the end of a round that brought no label and no command, and only after ten minutes without a label on the agent's monotonic clock (a fresh start counts as idle). Then, in order, and the first «no» is acked `refused` with its word: A1 the version is newer and not in `failed` (`version`); A2 at most 512 KB and the offered sha256 (`download`, `sha256`); A3 the signature verifies (`signature`; a PC without `ssh-keygen` answers `installer` — a hand's job that halts nobody else); A4 the file names the offered version and an installer generation the PC has (`version`, `installer`); A5 it compiles and `python3 -I <file> selftest` exits 0 within 15 s (`compile`, `selftest`); A6 staged through temp file, fsync and rename with room to spare (`disk`); A7 one more poll round brings no work and repeats the same offer — the server re-checks its guards on that poll and drops the offer when somebody sat down or scanned since (`busy` either way; a label in it is printed first). Then `trial` is written, `staged` is acked and the process exits 0. Without a 200 the trial is undone and the agent keeps running: a 409 (the server's guards said no once more) is acked `refused busy` at once; no answer at all, or a 5xx, leaves the note `unheard`, because the server may have written `staged` and lost only the answer — the next round sends `refused busy` for it and removes the note once the server answers, so the row never ages into `failed (hang)` and halts the version for everybody.

**The trial (D5).** With `trial` present the launcher stays the parent of the new version. The version's first act is the `running` ack; on 200 it writes `current` and removes the trial files — promoted. Before that: the child exits → a failed start, and the second one puts the version in `failed`; `trial.alive` unchanged for 60 s → a hang, killed and `failed`; alive but not promoted for 10 minutes → the network, killed and the trial cleared **without** `failed`. Each fall-back leaves `last_fallback` and starts the previous version at once; that version sends `rolled_back` (`crash`, `hang` or `network`) once and removes the note. The launcher counts its own one-second ticks, not the wall clock, so NTP setting the time after boot is not read as a hang. **The heartbeat cannot be starved:** the version on trial touches `trial.alive` before every request it makes (poll, acks, downloads, `systemctl`) and at the start of every slice of every sleep, slices of at most 10 s; no request outlasts the poll's 40 s timeout, so a server that times out on every request still leaves `trial.alive` under a minute old, and the ten-minute network rule — not the hang rule — ends such a trial. A truly hung loop touches nothing and is killed after 60 s. After promotion the last two good versions are kept, and `current` carries the promoting attempt on its second line.

**After promotion (review «pg6r», 28.11.2026).** A version that answered `running` and then dies on, say, its first label would otherwise restart from `current` every 5 s for ever. So `run` on a promoted version keeps the launcher as its parent too and counts quick exits — each within 60 s of its start by the boot clock (`/proc/uptime`; without it nothing counts). The third in a row puts the version in `failed`, leaves `last_fallback` (version, `crash`, the promoting attempt), points `current` at the previous usable version (else removes it, and the floor runs) and starts that at once. A run that lasts 60 s resets the count; an exit that staged a newer version is not counted; the floor is never counted; exit 2 — the agent's own refusal of a broken config — is never counted and resets the count, since a config broken on the PC is not a bad release (A5's selftest already loaded the config with the new version) and counting it would halt a good version for the whole fleet. The version that runs next reports `rolled_back crash` on its first poll.

**`selftest`.** `prometheya-agent selftest` reads the config, resolves the printer node without writing to it and builds a poll body — no network, no paper, no key — and exits 0 or 1. The previous version runs it on every download before anything changes.

**A release.** `bash scripts/station-agent/sign_release.sh <key>` signs the **staged** blob of `agent.py` (a Windows checkout's CRLF would sign other bytes than every PC receives), refuses unstaged edits and a version not above `origin/main`'s while the bytes differ, verifies its own output against `release_signers`, stages `agent.py.sig` and prints the version and the sha256. `.gitattributes` pins the three files to LF. `tests/test_agent_release.py` is the gate: the tree's signature verifies (marked `release_signature` — red from the moment `agent.py` changes until it is signed; a missing `ssh-keygen` under CI fails it), the version and `REQUIRES_INSTALLER` parse and the latter is not above what `bootstrap.sh` writes, `.dockerignore` keeps the three files in the image, and no private key is anywhere in the tree. The key itself: `docs/secrets-rotation.md`, «The agent's release key».

**The last hand install (D14).** Agent 1.3 brings the launcher, so it cannot deliver itself: each PC gets `bootstrap.sh` generation 3 once (the files beside it now include `release_signers`), which installs the launcher, the signers file, `installer_generation` and the unit with `StateDirectory=prometheya-agent`, stops with a sentence when `/usr/bin/ssh-keygen` is missing, keeps the enrolment and restarts the unit. A PC built from `scripts/station-agent/install.md` after this has generation 3 on its first day. The proof that the path works is 1.4 arriving by itself (D15).

**Tests.** `tests/test_agent_update.py` (A1–A7 each with its word and nothing staged, the happy path, the trial, `rolled_back` once, the idle clock, `selftest`; the offered release is always the tree's own `AGENT_VERSION` plus one, never a literal — the literal "1.4" turned «not newer» the day the tree was signed 1.4, and the main-loop case polled until the gate was OOM-killed, dev run 676 — and the fake server stops any loop after 500 calls), `tests/test_agent_launcher.py` (the real launcher under `sh` with a throwaway key and stand-in versions: `current` picked, a bad signature, a version not above the floor, two crashes, a hang, a dead network, three quick exits after promotion, `enroll` untouched; and `sign_release.sh` in a scratch repository), `tests/test_agent_release.py` (the gate).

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
