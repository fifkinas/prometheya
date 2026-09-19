# Production stations: the wall PCs, the scanners, the pilot

Batch «З» (11.09.2026) puts a PC with a monitor and a barcode scanner at each production table. The PC itself is signed in as nobody. It records what the scanner reads, credits the work to whoever has taken that table (with their phone at the table's QR, or with the table PIN on the station itself), and prints the pack labels at assembly. This document covers setting a station up, the rules for running one, and what to do when it refuses. The install itself is in `scripts/station-kiosk/install.md`; the label and the printer are in `docs/printing.md`; the two books that run side by side during the pilot are in `docs/shifts-and-exports.md`.

## What a station is

- **A page, `/station/<code>`** (`features/stations/StationApp.tsx`), one per table. `<code>` is the table's `workplaces.code`. It is an unattended route (`App/unattendedRoutes.ts`): no session gate, no password-change curtain, no «Сесію завершено» redirect — nobody is standing there to answer one.
- **Its only credential is the kiosk cookie**, the same `kiosk_token` the wall tablets hold, set by the tablet's own `POST /api/v1/auth/kiosk-unlock` and good for a year (`KIOSK_SESSION_EXPIRE_MINUTES`, 525 600). A 401 from `GET /station/<code>` is the lock, and the page puts the tablet's unlock card (`KioskUnlockScreen`) under the gate's own sentence. Nothing about the lock is stored in the browser: only the server knows whether the cookie is still good. The table PIN login (`POST /api/v1/auth/station-login`, «Taking a table without a phone» below) sits behind the same gate and the same cookie.
- **Every station route passes the STATION gate** (`api/routers/production.py`, `station_gate`): the request comes from the factory LAN (`connection_on_factory_lan`) **and** carries a valid kiosk cookie. Both are asked on every request, so a rotated password stops a station at its next poll, not at its next reboot. The three sentences live in `core/netpolicy.py` (`STATION_*`); the WebSocket's `station:<code>` topic asks the same question at its handshake and imports the same constants.
- **The work is credited to whoever holds the table at that moment.** A worker binds themselves by scanning the table's laminated QR with their own phone (`/w/<code>`, below) or, with no phone, by typing a payroll number and the table PIN at the station (below). A scan at a free table is still recorded, credited to nobody, and the station says «Стіл не закріплений — виробіток нікому не зараховано. Відскануйте QR зі столу своїм телефоном.» The header says the same thing all the time the table is free, in the warning colour: «Стіл вільний — відскануйте QR стола телефоном». At **23:50** the scheduler releases every open binding (`close_open_bindings`, release reason `shift_end`), so a worker who went home bound is not credited tomorrow morning for whoever scans at their table before they bind again.
- **Four kinds of table** (`workplaces.station_kind`):
  - `assembly` — picks the article and the number of labels (1–200), mints the serials and prints one `unit_qr` label per pack. It scans nothing, so it needs no scanner.
  - `welding`, `soldering` — a scan records the stage. The order is enforced: soldering refuses a pack that was not welded.
  - `testing` («ВТК») — a scan, then «Готово» or «Брак» (the defect with its reason and stage). A pack that is already ready is accepted here as a second check; welding and soldering refuse it. **The pilot has no testing station** (owner, 17.09.2026): the three mini-PCs stand at assembly, welding and soldering, so packs stop at «спаяно», the «готово» tile on `/tv` reads 0 for the whole pilot, and the combo scanner bought for this table waits with it.
- **It survives a backend that is still booting.** The `/station/:code` chunk is in the service-worker precache (`vite.config.ts`, the comment by `globIgnores`), so a Chromium that restarted while the server was down paints its station from the cache and keeps retrying. A 5xx shows «Сервер тимчасово не відповідає. Спробуйте ще раз.»; a failed poll behind a screen that already loaded keeps that screen and turns the header badge to «Немає зв'язку». The station polls every 30 s and refetches at once on a `station:<code>` push.

## One scanner per station

The pilot has three scanners and two tables that scan. A scanner is never shared between two stations: the page reads it as a keyboard, so whichever PC it is plugged into or paired with is the table the scan lands on. Assembly scans nothing and needs none; testing has no PC in the pilot, so its scanner is set up and put aside rather than left plugged into a table whose scans it would then read.

| Scanner                           | Table                 | Status     |
| --------------------------------- | --------------------- | ---------- |
| Wired XB-D30                      | soldering             | bought     |
| Combo (stationary and handheld)   | testing — no PC yet   | bought     |
| Handheld                          | welding               | bought     |
| Spare, configured like the others | kept by the brigadier | **to buy** |

The plan leaves the handheld to «welding _or_ the runner, not both». It goes to **welding** for the pilot: nothing in the product has a runner's screen yet — the API accepts `source: "handheld"`, but no page sends it — and without it welding is the one scanning table with no scanner at all.

**How a scanner must be set up.** USB keyboard (HID) mode, no prefix, an Enter (CR) suffix, QR enabled. The page reads it at document level (`features/stations/useWedgeScanner.ts`): keys less than 120 ms apart that end in Enter, at least six characters, are a scan; the same serial again within 1.5 s is the trigger held too long and is dropped. A key aimed at a text field is a person typing and is left to the field. The payload of a `unit_qr` is the bare ten digits (`docs/printing.md`, «Unit QR label»), so what arrives must be exactly ten digits and an Enter — the acceptance test is a printed label, read by each of the three models at bench distance.

**Typing a number instead of scanning it.** Welding and soldering have «Ввести серійний номер вручну» for a label too scuffed to read. **Since «М-16» (19.09.2026) the unit label on the 30 × 20 roll carries the symbol and no digits**, so a code that is torn or rubbed off has no number to read out — it is found in the run that made it, not on the pack: the assembly station's «щойно надруковано» list, the phone's «Стіл» tab, or `label_runs` for a run from an earlier day. On the 65 × 20 and 58 × 40 rolls the serial is still printed beside the symbol. Such an event is recorded with `source: "manual"` and the table it was typed at, credited to whoever holds the table, and counted like a scan everywhere: «Звірка»'s rows, the bind rate, the people board, a person's day counts and the norms. The one `manual` event the reads leave out is a desk decision: a defect marked on the panel (`mark_defect`), which has no table and is written under the name of whoever marked it. `_AT_A_TABLE` in `services/production_reads.py` draws that line once for the board, the people board and the bind rate, `worker_day` applies the same test to a person's day counts, and the module docstring gives the reasons.

## The wall PC and the kiosk unit

A mini-PC running Debian, logged into an unprivileged `station` user by LightDM, with Openbox as its window manager and `scripts/station-kiosk/station-kiosk@.service` enabled for its table's code. The unit's comments explain why it is a system unit that draws on the autologin session's display `:0`; the steps are in `scripts/station-kiosk/install.md`. The command line, flag by flag:

| Flag                                        | Why it is there                                                                                                                                                                                                                                                                                                                                                                                                                                                                         |
| ------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `--kiosk`                                   | Full screen with no address bar, tabs or menu. Nothing on the station can be navigated away from by accident.                                                                                                                                                                                                                                                                                                                                                                           |
| `--user-data-dir=/var/lib/station-kiosk/%i` | **Load-bearing.** The one-year kiosk cookie is stored in this profile, and it is the station's only credential. A profile that does not survive a reboot — a temporary directory, an incognito window, a home on tmpfs — is a station that asks the brigadier for the tablet password every morning, and scans nothing until somebody who knows it walks over. The unit's `StateDirectory=` creates the directory, owned by `station`, mode 0700, and it is one directory per instance. |
| `--noerrdialogs`                            | An error dialog over a kiosk is a screen nobody can close without a mouse and the know-how.                                                                                                                                                                                                                                                                                                                                                                                             |
| `--disable-session-crashed-bubble`          | Meant to keep Chromium's offer to restore pages after a power cut off the station, where it would sit until clicked. Current Chromium is reported to ignore the flag in kiosk mode (Chromium issue 41150021), so the acceptance in `scripts/station-kiosk/install.md` pulls the plug and looks. If the offer appears, replacing the flag is the owner's decision: the plan fixes this command line.                                                                                     |
| `--password-store=basic`                    | Without it Chromium asks the desktop keyring for a password on every start, in a dialog the kiosk has no way to answer.                                                                                                                                                                                                                                                                                                                                                                 |
| `https://svarog.net.ua/station/%i`         | See below. It was `http://192.168.0.109/station/%i` until 18.09.2026, when two of the plant's own settings made the bare IP unusable. |

`Restart=always` and `RestartSec=5` bring a crashed or closed Chromium back within five seconds, and `StartLimitIntervalSec=0` means the unit never gives up.

**Why the address is the public name over https.** Because two settings measured on the plant on 18.09.2026, while the first station was being accepted, leave no other choice. First: the plant runs `COOKIE_SECURE=true`, so the kiosk cookie carries `Secure`, and no browser stores such a cookie when it arrives over plain http - the paragraph after next is what that looks like from the floor. Second: `FACTORY_LAN_CIDRS` on the plant reads `127.0.0.0/8,::1/128,192.168.0.0/24,95.46.73.84/32`, so the router's WAN address - the address a hairpinned request carries - already passes the STATION gate, exactly as it does for the wall tablets, which have been on `https://svarog.net.ua` for weeks. The station therefore moves to the https name now and does not wait for split DNS: measured from the station itself, TCP 443 to that address is open and `GET https://svarog.net.ua/station/1_1` answers 200 with the certificate verified against the system CA store.

 The reasoning that put the bare IP there, kept because it is still the reasoning behind the gate. The STATION gate asks whether the request came from `192.168.0.0/24`. A request to `192.168.0.109` goes straight across the switch and arrives from the PC's own `192.168.0.x` address. The public name `svarog.net.ua` resolves to the router's WAN address; a request to it leaves through the router and comes back hairpinned, carrying that address as its source (measured 19.08.2026, `docs/auth.md`, «The factory-LAN policy»). On a plant whose `FACTORY_LAN_CIDRS` does not name that address, every station on the https name would say «Ця станція приймає сканування лише із заводської мережі. Перевірте кабель або Wi-Fi станції.» - so on a new plant, read that variable before changing the unit. Port 80 was right for the bare IP: nginx's `default_server` serves the whole site over plain http to any host name other than the public one (`Frontend/nginx.conf`). Port 3000 reaches the same nginx, but it is a different origin, with its own service worker and precache: use the unit's address and do not bookmark the other.

**What `COOKIE_SECURE=true` over plain http looks like on the floor, so it is recognised.** The kiosk cookie carries the `Secure` flag whenever `COOKIE_SECURE=true` (`KIOSK_COOKIE_PARAMS` in `core/security.py`), and a browser does not store a `Secure` cookie that arrives over plain http. The unlock **succeeds** - the password is right and the server answers 200 - and the very next request goes out with no cookie, so the screen returns to «Станцію заблоковано. Введіть пароль планшета.» Every time, on every station, however many times the password is typed correctly, and with nothing on screen to say why. It was found on station-solder-1 on 18.09.2026 in the server's own log, not on the monitor: `docker logs prometheya_frontend | grep <station address>` shows `POST /api/v1/auth/kiosk-unlock` answering 200 and the `GET /api/v1/production/station/<code>` on the next line answering 401. Which value the plant runs is read from the repository's GitHub Variables, not from this file: `deploy.yml` defaults it to `false`, `docs/https-runbook.md` step 4 switches it to `true`. https to the bare IP is not the repair - the certificate names `svarog.net.ua`.

## Phones at the tables (`/w/<code>`)

Each table has a laminated QR of `<PUBLIC_BASE_URL>/w/<code>` (`production_service.qr_base_url`, `https://svarog.net.ua` when the variable is unset). The variable is its own since «М-4»: `FRONTEND_URL` is answered three different ways in this repository — the LAN address in `.env.example`, the public name in the code default, a GitHub secret in the deploy — and a sticker bakes in whichever it was the day it was printed. A phone camera opens exactly what the symbol says, so the symbol says the public name and the router's split DNS keeps it inside the plant. A worker scans it with the phone camera and lands on `/w/<code>` (`features/workplace/WorkplaceBindScreen.tsx`), an ordinary signed-in route: the worker's own QR session, not the kiosk's. The phone names whoever holds the table now before offering anything. A free table offers «Зайняти стіл»; an occupied one opens «Стіл «…» зайнятий» with «Пересісти сюди» and «Скасувати»; a worker already bound elsewhere is told that the other table will be freed. «Звільнити стіл» asks nothing first, because it is undone by scanning the QR again.

**After the tap, the phone opens the person's own cabinet** («М», 17.09.2026). «Зайняти стіл» says «Відкриваємо ваш кабінет…», waits a second and a fifth so the table's name can be read, and goes to `/cabinet` on the «Стіл» tab; «Залишитися тут» inside that second cancels it. The redirect is armed by the tap and by nothing else: a person who was already bound — opening the page again, a focus refetch, the 30-second poll, or a second scan of their own sticker — stays on the card, with «Відкрити кабінет» to go there deliberately. A displaced person never redirects. The «Стіл» tab is the fifth tab of the cabinet and exists only while the person holds a table: it names the table, the printer beside it and its state, and at an assembly table it is where the labels are printed — the article, the quantity and «Друкувати», on the phone, on the printer at that table. The other kinds show that table's own counts and the last scans. «Звільнити стіл» is there too, and the tab disappears with the next answer.

The phone's three routes — `GET /api/v1/production/workplace/{code}`, `POST /bind` and `POST /release` — pass the BIND gate (`bind_gate` in `api/routers/production.py`), which checks the factory LAN first and then a signed-in worker. Off the LAN the phone says «Заводська мережа не бачить цей телефон. Підключіться до заводського Wi-Fi і відскануйте код ще раз.»

**Pre-pilot step, an owner action on the router: split DNS.** The QR opens the public name, and a phone inside the plant reaches `svarog.net.ua` through the router's hairpin NAT — which, on this router, replaces the phone's address with the router's WAN address. To the BIND gate every phone in the plant is then off the LAN, and **no table can be bound**. `/bind` and `/release` also share one rate-limit bucket per address (`production_bind`, 30 per 10 minutes), so under the hairpin the whole plant would share thirty binds. The repair is on the router, not in the code: resolve `svarog.net.ua` to `192.168.0.109` inside the plant (split-horizon DNS), so internal traffic never leaves. `docs/auth.md` records the fallback — the router's WAN address in `FACTORY_LAN_CIDRS` as a single host — and what it gives away. **The fallback is what the plant runs**: `FACTORY_LAN_CIDRS` on the server ends in `95.46.73.84/32`, read on 18.09.2026, which is why phones bind and the station reaches its page today. Split DNS is still owed, and it is what lets that single host come back out of the list; until it does, anything that can reach the WAN address passes the factory-LAN gate.

## Taking a table without a phone: the table PIN

The phone at the table's QR stays the ordinary way. A person whose phone is in a locker takes the table on the station itself, with their payroll number and a table PIN of 4–6 digits («З-5b»). The person sets the digits in «Мій профіль» → «Налаштування», or HR sets them on the dossier. How they are stored and checked, and the route's whole contract, are in `docs/auth.md`, «The table PIN — taking a station without a phone»; this section is what the station does with them.

- **The button.** The station header carries «Увійти паролем» (`features/stations/StationHeader.tsx`) whoever holds the table, because an occupied table is a question the login itself asks. It opens `StationLoginModal` (`features/workplace/StationLoginModal.tsx`): «Табельний номер», «Пароль для столу» (digits only, at most six), «Увійти і зайняти стіл» and «Скасувати».
- **Signing in is taking the table.** The route calls `production_service.bind_worker` and answers with the phone's own result. A free table is taken, the modal closes and the header shows the name. A table somebody else holds opens «Стіл «{label}» зайнятий» with that person's initials, name, post and «за столом з …», the line «Якщо пересядете сюди, сканування на цьому столі зараховуватимуться вам.», and «Пересісти сюди» / «Скасувати». If a third person sat down between that screen and the press, the server answers with whoever is there now and the modal puts «За столом тепер інша людина. Перевірте ім'я, перш ніж пересідати.» above the new name. A person already bound at another table is moved, exactly as from the phone: that table is freed.
- **The refusals.** A wrong payroll number, a person with no PIN, a wrong PIN and an archived person all get one sentence, on purpose, and the station adds no hint to it: «Номер або пароль невірні. Пароль для столу задається у «Мій профіль» або у відділі кадрів.» The PIN field is emptied after every refusal. The route sits behind the STATION gate and takes the table through the same check a scan does, so the gate's and the table's sentences in «When a station refuses» apply word for word: a table switched off refuses the login as it refuses a scan.
- **Two limiters**, both answered «Забагато спроб. Спробуйте пізніше.»: `station_login`, 10 attempts per 10 minutes per address (each station PC is its own address), and `station_login_number`, 10 per hour per payroll number, whichever station types it. Unknown numbers count as well. The second is the one a worker meets: ten wrong tries on one number keep that number off every station keyboard for up to an hour. The phone at the table's QR is not behind either counter, so it still seats that person.
- **It forgets after 60 seconds.** Anything typed, or the occupied step, left untouched for 60 s (`STATION_LOGIN_IDLE_MS`) is cleared and the modal closes. A number and a PIN left behind «Пересісти сюди» on a shared PC would let the next passer-by seat an absent person and unseat whoever works there.
- **A post that signs in with a password and Telegram is seated, not signed in**, `senior` included. The table is theirs and their scans are credited, but the station gets no session of theirs: a PIN is a weaker credential than the pair their own account asks for.
- **Everyone else leaves a device on the station, and it ends with the seat.** A `bound` answer also puts that person's own 12-hour session into the station's browser, listed among their devices as «Стіл {code}». It is revoked with «Автоматично (стіл звільнено)» the moment the seat ends: «Звільнити стіл» on the phone, somebody else taking the table (by phone or by PIN), the person taking another table, or the 23:50 close (`production_service._end_station_sessions`; why is in `docs/auth.md`).

## The kiosk-password rule

One password unlocks every wall tablet and every station. It lives in the `kiosk_settings` row and is changed on «Принтери та формати» → «Пароль планшетів» (`docs/auth.md`, «The kiosk password»).

**A tablet-password rotation locks every station mid-shift.** The cookie is measured against the current password on every request, so within half a minute of the change every station in the plant shows «Пароль планшета змінено. Попросіть бригадира ввести новий.» and refuses every scan, and every wall tablet stops issuing login QR codes. It is a shop-floor event, not an office setting:

- it is done **between shifts, with the brigadier present**;
- the brigadier then walks every station and every wall tablet with the new password and the keyboard, and does not leave a station until it shows its table again;
- the unlock is limited to 10 attempts per 10 minutes **per address**. Each station is its own address, so one round of the floor does not trip it; ten wrong guesses at one PC do («Забагато спроб. Спробуйте пізніше.»).

The unlock route writes every success and every failure to the journal with the PC's address, since one shared password has no owner to name otherwise.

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
| «Стіл «{code}» не знайдено. Перевірте QR на столі.»                                                       | The unit's instance name matches no `workplaces` row.                                                                                     | Enable the instance whose name is the row's code (and disable the wrong one), or add the table on «Столи». |
| «Стіл «{label}» вимкнено. Попросіть керівника зміни увімкнути його.»                                      | The row is switched off (`is_active = false`).                                                                                            | A `MANAGE_PRODUCTION` holder switches it back on: «Столи», «Увімкнено».                                    |
| «На цьому столі не сканують етапи — це стіл «{label}».»                                                   | A scan at a table whose kind records no stage (assembly, or no kind at all).                                                              | Wrong scanner at the wrong table, or the row's `station_kind` is wrong: fix whichever it is.               |
| «Стіл не закріплений — виробіток нікому не зараховано. Відскануйте QR зі столу своїм телефоном.»          | Not a refusal: the scan was recorded and credited to nobody.                                                                              | The worker scans the table's QR with the phone. The unattributed scans already made stay unattributed.     |
| «Поточний виріб не вибрано. Виберіть батарею зі списку або попросіть керівника зміни встановити поточну.» | Assembly: no article picked and no current battery set.                                                                                   | Pick the battery on the station, or set «Поточний виріб» on «Столи».                                       |
| «Картку «{name}» знято з виробництва. Виберіть іншу батарею або поверніть картку в довіднику.»            | Assembly: the card picked on the station — or the current battery, when nothing is picked — was taken out of production in the catalogue. | Pick another battery on the station, or have the card switched back on in the catalogue.                   |

**Too many requests.** «Забагато спроб. Спробуйте пізніше.» after a scan, a test result or a print is a per-address limit, not the pack: 600 scans and test results per 10 minutes (`production_scan`), and 60 label runs and reprints per 10 minutes at assembly (`production_units`), counted per request, not per label. Six hundred in ten minutes is one a second, far past a person's pace, so at a scanning table look for a scanner re-reading one label in a loop — a trigger stuck down, a label left under the combo scanner's stationary head — and unplug it; the station takes scans again once the window runs out (the answer carries `Retry-After`). At assembly, print the labels in fewer, larger runs (up to 200 a run).

A printer refusal at assembly is the printer's own sentence (a switched-off card, a missing device); `docs/printing.md`, «When nothing comes out», is the walk-through.

**The pack.** These are the worker's own, and the sentence already says what to do: «Цей виріб ще не зварений. Спершу зварювання.», «Цей виріб ще не пройшов паяння — відправте його на ділянку паяння.», «Цей виріб уже готовий. Для повторної перевірки скануйте на столі ВТК.», «Виріб списаний — сканування не зараховується.», «Виріб з номером {serial} не знайдено. Перевірте етикетку.», «Номер виробу — рівно 10 цифр. Відскануйте етикетку ще раз.», and the check-digit refusal «Номер {serial} не пройшов перевірку контрольної цифри. Відскануйте етикетку ще раз або введіть номер уважно.» Two of them need the brigadier:

- «Виріб у браку. Бригадир відкриває його на повторний прохід.» — the pack sits on the defect shelf; «На переробку» on the panel opens a new pass, after which welding and soldering accept it again.
- «Цей номер уже відсканований на цьому етапі о {HH:MM}, {ПІБ}. Якщо це інший акумулятор — скануйте його власну етикетку; якщо цей пішов на переробку — бригадир відкриває його на повторний прохід.» — either two packs carry one label (find the one whose label is wrong and reprint it at assembly), or the pack is going round again and needs a rework pass first.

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

## Creating the tables and printing their QR codes

One `workplaces` row per station, made on the control panel: «Огляд» → «Виробництво» → «Столи» (`features/control-panel/sections/production/WorkplacesCard.tsx`). Only a `MANAGE_PRODUCTION` holder sees that tab, the right the routes themselves ask for. The same tab sets «Поточний виріб», the article the assembly station prints for when nobody picks one.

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
| 3 mini-PCs                                        | bought                  | assembly, welding, soldering (owner, 17.09.2026)                                                                        |
| Wired scanner XB-D30                              | bought                  | soldering                                                                                                               |
| Combo scanner (stationary and handheld)           | bought                  | testing — waits for a fourth PC                                                                                         |
| Handheld scanner                                  | bought                  | welding                                                                                                                 |
| 3 monitors and mounts                             | to buy                  |                                                                                                                         |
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
- **A fourth mini-PC, for testing.** Answered for the pilot rather than owed: there is none, and the ВТК table waits (above). A screen for assembly is no longer owed either — that table has one of the three PCs.
- **A pointer at assembly and testing.** The plan lists «3 monitors + mounts» and does not say touch. Welding and soldering run on the scanner alone, but assembly (the article, the quantity, «Передрукувати») and testing («Готово», «Брак», the reason and the stage) are driven by buttons: a mouse each, or touch monitors for those two tables.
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
4. **The per-address rate buckets raised for the pilot day**, while the hairpin is still there: every phone in the plant arrives from one address, so `production_bind` (30 per 10 min) and `station_login` (10 per 10 min) are one plant-wide ceiling, not a per-person one. `RATE_LIMIT_PRODUCTION_BIND=300` and `RATE_LIMIT_STATION_LOGIN=100` in `.env` for the day. `station_login_number` counts by payroll number, not by address, and stays where it is — it is the guard against guessing one person's PIN. Note that an `.env` change recreates db, backend and bot: about 13 s with the database down, so it rides a deploy window, not a shift.
5. The split DNS on the router. `COOKIE_SECURE=true` and the move to the https name are **already done** — the wall tablets weeks ago, station-solder-1 on 18.09.2026 — because a `Secure` cookie is not stored over plain http and anything left on `http://192.168.0.109` asks for the password for ever. What split DNS still adds: the name resolves to `192.168.0.109` inside the plant, the hairpin disappears, the per-address rate buckets stop being shared, and `95.46.73.84/32` can come out of `FACTORY_LAN_CIDRS`.
6. Each station installed and passing the acceptance in `scripts/station-kiosk/install.md`: the kiosk cookie survives a Chromium restart and a reboot; and, at assembly, the print agent installed and enrolled (`scripts/station-agent/install.md`), its card reading «на зв'язку · принтер видно», «Тестовий друк» printing on it.
7. On staging: the 23:50 `close_open_bindings` job observed once, and a kiosk-password rotation showing «Пароль планшета змінено. Попросіть бригадира ввести новий.» on every station.
8. A `unit_qr` printed at assembly and read by every scanner at bench distance. **The exit from week 0: a serial printed at assembly scans clean at welding.**

Weeks 1–2 are the dual run, and how it ends is in `docs/shifts-and-exports.md`, «Two books during the pilot».
