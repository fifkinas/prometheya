# Roadmap — improvement program of 03.09.2026

The owner's brain-dump («Prometeya Improvements») decoded into four batches. One line per
item; the status column is updated **in the same commit** as the change it describes, so this
file is always the live state of the program. Statuses: `planned` → `in progress` → `on dev` →
`deployed`, and `deferred` for an item the owner has set aside without cancelling it.

**Program change, 11.09.2026 (owner).** Management set one urgent task: the whole QR production
system («QR-облік виробництва»). Ж-4…Ж-7 are deferred, not cancelled. The order is now **F → З →
К**: a small fix-first batch, then З complete (with the instructions KB pulled in from И as З-11),
then the owner's seventeen items of the same day. The design is the plan file of 11.09.2026.

Global rule for the whole program: roles/specializations and every enum-like value stored in
the database are English codes only; Ukrainian stays in the UI layer (see
docs/language-policy.md).

## Batch Е — fixes & quick wins

| Item | What | Status | Date |
|---|---|---|---|
| Е1 | Sound: versioned slot/gong URLs (stale-playback bug), ▶ disabled while voicing, ffmpeg label | deployed | 04.09.2026 |
| Е2 | «Статуси бригадирів»: capability-driven filter (seniors appear, incl. /tv — owner OK), `?date=` | deployed | 04.09.2026 |
| Е3 | Archive: «Видалити назавжди» button behind `delete_workers` | deployed | 04.09.2026 |
| Е4 | Defect reasons: hard delete behind `manage_system` with typed confirmation | deployed | 04.09.2026 |
| Е5 | Migration A: English spec codes + single `trainee` post merge, `label_uk`, spec registry | deployed | 04.09.2026 |
| Е6 | Migration B: internship/employment dates, always-ask promotions, force-complete hook | deployed | 04.09.2026 |
| Е7 | Migration C: per-worker journal (2-month retention), 24 h attendance-history window | deployed | 04.09.2026 |
| Е8 | Migration D: worker cabinet tabs, «Оплата» tab, payout/raise/dispute requests | deployed | 04.09.2026 |
| Е9 | HR «Оплати» tab (renders existing PaymentsTab behind `export_salary`) | deployed | 04.09.2026 |

## Batch Ж — catalog / warehouse / orders / exports

| Item | What | Status | Date |
|---|---|---|---|
| Ж-0 | Permissions `manage_orders` / `approve_orders` + seed | deployed | 05.09.2026 |
| Ж-1b | System roles = org chart: «Керівник» → «Директор», new bundle `shift_lead` «Керівник зміни» (rank 5) with the shift supervisor moved onto it, posts «Директор»/«Керівник зміни» in the dictionary, legacy management list removed | deployed | 05.09.2026 |
| Ж-1 | Battery constructor: article compose/parse, cells + components directories, config fields, bonus rates | deployed | 14.09.2026 |
| Ж-1c | Currency code in payroll settings + per-user «показувати копійки» toggle — deferred by the owner to ship with З-7 | planned | |
| Ж-2a | Backend for photos/3D: `catalog_media`, the upload validator with its eleven refusals, layer stamping, the material repair — see the note below | deployed | 14.09.2026 |
| Ж-2b | The viewer on the card: lazy three.js chunk, layer switches, automatic thumbnail | deployed | 14.09.2026 |
| Ж-3 | Generic xlsx importer with dry-run diff report, three bench-fact columns on the card | deployed | 14.09.2026 |
| Ж-4 | Multi-warehouse: warehouses, per-warehouse stocks, RETURN/TRANSFER, history, export, URL fetch | deferred | 11.09.2026 |
| Ж-5 | Orders: state machine, external `/orders` page, control-panel approval tab. З ships `battery_units.order_id` nullable and unwritten, so this fills it later without a migration. **Superseded by Batch У** (the orders from Dnipro, designed 02.10.2026) — no approval step, the partner places and corrects orders himself | superseded | 02.10.2026 |
| Ж-6 | Period exports + per-person export behind `export_salary` | deferred | 11.09.2026 |
| Ж-7 | Remarks journal + Excel export | deferred | 11.09.2026 |

### Ж-2 — what the measurements of 05.09.2026 changed

The Ж-2 line as first written said «`catalog_media` (bytea + version), model-viewer wrapper
(plain GLB)». Both halves are wrong, and the owner's own export — `6S3P_50S_STR.glb`, 145,808,700 B
— is what disproved them. Recorded here so the item is not built from the old sentence.

- **Not `<model-viewer>`.** Ruled out on capability, not on bytes: its public API reaches
  materials but never nodes, so «сховати силовий провід» is unreachable without a private
  `Symbol('scene')` handle, and its material `Nickel` spans eleven distinct parts. It also
  defaults its decoders to gstatic/jsdelivr, which `connect-src 'self'` blocks. The viewer is
  hand-written three.js 0.185.x in a lazy chunk, ~158 KB gzip.
- **Not «plain GLB».** Plain is 139 MB and **874.6 MiB of texture VRAM** — undisplayable on a
  shop-floor phone at any download speed. The pipeline
  `metalrough → dedup → prune → resize 512 → webp q80 → weld → quantize` measured 4,605,292 B on
  disk, 1,972,050 B gzipped, 45.3 MiB VRAM, with all 245 mesh nodes and all 19 CAD part names
  intact. Never bare `optimize` (113 MB), and never `instance` — it deletes the node names the
  checkboxes stand on to save 17 KB.
- **No Draco, meshopt or KTX2.** Their decoders are WebAssembly; `nginx-ssl.conf:34` is
  `script-src 'self'` with no `wasm-unsafe-eval` (Draco additionally needs `worker-src blob:`).
  The trap: `nginx.conf` on port 80 — what the wall tablets are bookmarked to — carries no CSP at
  all, so such a model works on the tablet and is silently blank on svarog.net.ua.
  `client_max_body_size 15m` needs no change; 4.6 MB fits.
- **`catalog_media` needs more than bytea + version**: `content_encoding` (store the gzipped
  bytes, serve `Content-Encoding: gzip` — 57 % saved, no nginx change, no per-request CPU),
  `byte_size`, `sha256` (goes in the URL so the response can be `immutable`), `layers` jsonb (the
  checkbox manifest) and `frame_box` jsonb — the owner's file contains the flat preparation
  layout beside the pack, so the scene bbox is 13× the battery's width and naive auto-framing
  draws the battery at a third of its size.
- **Upload validator, eleven Ukrainian refusals**, each naming cause and repair — among them:
  over 6 MB; an extension the browser will not load (this is the CSP guard — it rejects
  Draco/meshopt/KTX2 before they can blank the panel); textures over 512; over 500k triangles;
  still on
  `KHR_materials_pbrSpecularGlossiness`, dropped by three.js in r147, which renders every metal
  flat matte with no error anywhere; a part the classifier cannot place; a flattened export with
  no named group; a buffer or an image that points at an external file, which arrives as a model
  the viewer cannot complete; more mesh nodes than the classifier and the checkbox manifest are
  built for; and a scene whose bounding box is more than four times the box of the cells — the
  preparation-layout guard the owner chose on 05.09.2026, because the flat pre-assembly layout
  lying beside the pack is exactly what `frame_box` exists to survive, and a file where it
  dominates the scene is a file that was exported by mistake. ~60 lines of stdlib Python over
  the glTF JSON chunk — no Node in the backend image. There is no «model-budget gate in CI», as
  this note first said: no model is committed to the repository, so CI has nothing to weigh. The
  budget is pinned by `tests/test_catalog_media.py::TestTheBudget`, which runs on every push, and
  by `scripts/check_model.py`, which is the same validator run from a shell on the engineer's PC
  before a file is ever uploaded.
- **The triangle ceiling is 500 000, not 300 000.** An 8S4P pack — the next article the owner
  intends to put on a card — is about 400 000 triangles, so a 300 000 ceiling would refuse the
  owner's own next model on the day it is uploaded, and the refusal a validator gets wrong is
  worse than the file it was written to stop. The headroom costs nothing on the wire, because
  `gltf-transform simplify` is what brings a heavy export under the ceiling and it keeps the node
  names the checkboxes stand on.
- **The exporter's metals are corrected server-side**, by a look table keyed on the material
  name. The owner reported it twice: the nickel strip blazes white and the weld and the solder
  points disappear into it. Measured cause — those materials leave the exporter with
  `metallicFactor` 0 and `ior` 1000 over near-white textures, which is a mirror of the
  environment rather than metal, and no lighting change in the viewer can separate the strip from
  the points it carries. The correction is written into the stored glTF at upload beside the
  layer codes, so what the browser loads is already right and the viewer has no material rules
  of its own.
- **The checkboxes need no CAD rename.** Walking up from each mesh to the first ancestor not
  named `Geom3D*` resolves 286/286 nodes, on the source and on every optimised output. Seven
  layers over the pack: `cells` Комірки 21700 (162 nodes), `weld_strip` Нікелева стрічка (14),
  `balancer` Балансир (24), `holder` Холдер (6, CAD name `Difference`), `power` Силовий провід
  (14), `insulation` Ізоляційні кільця (18), `solder` Точки пайки (7). The layer code is written
  into glTF `extras` at upload and read back from `object.userData`; matching on the CAD name in
  the browser silently does nothing, because `GLTFLoader` sanitises `JST XH2.54 7P` into
  `JST_XH254_7P`.
- **The viewer is not lazy unless the service worker agrees.** three.js is its own 622 KB chunk
  and `ModelViewer` is behind `lazy()`, but the PWA precache swallowed the chunk whole on the
  first build — 2,633 KiB downloaded on a first visit for a viewer nobody had opened. One
  `globIgnores` line in `vite.config.ts` puts it back to 2,026 KiB. The other trap is
  `renderer.setSize(w, h, false)`: the buffer resizes, the element does not, and the model renders
  outside the visible corner of a canvas that reports itself healthy. Both are in
  `docs/3d-models.md` («The viewer on the card»).
- **Still owed on Ж-2**: the owner's 8S4P export through `scripts/check_model.py`, which is what
  tells us whether the layer rule table has to grow; and the plant-hardware measurements — first
  load on a phone from the floor and on a wall tablet — since every render number so far comes
  from headless Chromium on a developer desktop.
- **The picture half is the larger job**: 31 instruction workbooks, 179 photos, 186.5 MB,
  filenames that are WhatsApp timestamps and Windows GUIDs, five spellings of the same inner
  folder, seven empty folders, and no machine-readable article key except the folder name.

### Ж-3 — what the reference workbook turned out to be

The item was planned as «add the sheet's columns to the model and import them». Reading the
plant's own «Справочник аккумуляторов "ПРОМЕТЕЯ"» against the schema Ж-1 actually built changed
what it writes.

- **Most of the sheet is already in the database, one table over.** Chemistry, capacity, current
  and voltage are `battery_cells` facts arriving a second time: capacity is the cell's capacity ×
  P and current is its discharge × P on every row of the book. Copying them onto the card would
  make a second place for the same number to be wrong in, so the importer compares them and warns.
  Six of the eighteen recognised columns are read and never written for that reason.
- **The directory is in milliamps and the sheet is in amps.** `battery_cells.max_discharge_ma`
  holds 45 000 where the sheet writes «135» for the same 3P pack. The cross-check divides by
  1 000 and compares within half a percent — without the division it would have warned on every
  correct row, which is a report nobody reads twice.
- **Three columns were genuinely missing**, and they are bench facts nothing derives: the length
  of the power lead, the length of the balancer lead and the weld strip. Migration
  `d5c9b3e7a142` adds them, in millimetres, and the card shows centimetres — the sheet spells one
  unit three ways («15 см», «7,5 см», «10см»).
- **The connector, the balancer model and the wire gauge stay out.** They are BOM lines
  (`battery_specs`), and a flat sheet that names a part without a quantity cannot write one. The
  importer reports them as recognised-and-ignored with that sentence, so «my connector column did
  nothing» is answered on the screen.
- **`update_battery_config` is a full replace**, so «fill only the empty cells» could not ride on
  it: the importer overlays the cells the file names onto the card as it stands and validates the
  merged card through `BatteryConfigPayload` — the same model the editing modal posts, which is
  what stops the two drifting apart.
- **A bad row does not stop the file.** One weight typed without a unit in a book of two thousand
  articles is one listed error and 1 999 imports. The rules, the alias table and every refusal
  sentence are in `docs/battery-import.md`.

## Batch F — fix-first, before any З code (11.09.2026)

| Item | What | Status | Date |
|---|---|---|---|
| F1 | Naming for З settled in the plan: `production_settings.current_battery_id`, `PUT /current-battery`, `GET /reconcile`, WS acks `subscribed` / `subscribe_error`, `unit_qr` at position 5 | deployed | 11.09.2026 |
| F2 | N4: right `print_for_others` «Друкує етикетки за інших» — a senior prints for his own trade; seed reaches the post clones and every bundle that could print for others before | deployed | 14.09.2026 |
| F3 | N2 trainee post suggests «Стажер» in «Оформлення»; N7 rights tab: one toast per burst, row disabled in flight, search above 24 rows, test timeout; N11 two switches «Присутні» / «Відсутні»; N10 repo read-deny list | deployed | 14.09.2026 |
| F4 | Station kit is scanner-only for the pilot: the LAN host is plain http, so the tablet camera cannot scan (owner question 2) | planned | |

## Batch З — QR production, complete (redesigned 11.09.2026)

| Item | What | Status | Date |
|---|---|---|---|
| З-0 | Printer verification day: native EZPL QR on `spec` first, bitmap only if `GW` prints there, the `batteries` printer as the pre-agreed third option; the owner signs the verdict | in progress (software deployed 14.09.2026; printer day owed — and since «М» it is re-run on the station's own Godex through its agent, because the verdict is per machine) | 11.09.2026 |
| З-1 | Migration `a3f7d1c5e982`: `production_settings`, `workplaces`, `workplace_bindings`, `battery_units` (first PG sequence), append-only `stage_events`, two payroll columns, `view_production` / `manage_production`, `unit_qr` label kind | deployed | 14.09.2026 |
| З-2 | Serials (9 digits + Luhn), `unit_qr` label, reprint never mints, table QR sheet | deployed (the label's printer verdict is З-0's) | 14.09.2026 |
| З-3 | WS topics (signal-only, 2 s coalescing, ack frames) + `useStationChannel` | deployed | 14.09.2026 |
| З-4 | Production router/service: units, scan, test result, defect at any stage, rework, scrap, bind/release, 23:50 binding close, dashboard, reconciliation, public `/tv` counts | deployed | 14.09.2026 |
| З-5 | Phone binding `/w/:code`: occupant shown before displacing, move notice, off-LAN sentence | deployed (phones reach the app through the router: split DNS owed before the pilot) | 14.09.2026 |
| З-5b | Station PIN login: migration `e7b3c9d5a216`, `POST /auth/station-login` (per-address and per-number limits), PIN set in «Мій профіль» and the dossier, the table's device ends with the seat | deployed (switched on for phase 2, after the pilot starts) | 14.09.2026 |
| З-6 | Station pages `/station/:code`: document-level wedge scanner, assembly / weld-solder / testing layouts | deployed (instructions drawer in the З-11 frontend) | 14.09.2026 |
| З-7 | Percent-of-norm engine: NULL norm is «не задана», mixed-article rule, rework never paid twice, bonus computed but off until reconciliation | deployed | 14.09.2026 |
| З-8 | «Виробництво» panel replaces «Виробіток»: flow, people, reconciliation joined on `worker_id` with the foreman's own lines in the drilldown, «Столи» for tables and the current article; PersonCard «Сканування»; `/tv` count tiles | deployed | 14.09.2026 |
| З-9 | Pilot hardware: one scanner per station, kiosk unit with `--user-data-dir`, `docs/stations.md`. **The assembly printer goes on the assembly PC through the print agent («М»)** — the server-USB plan, its udev line and the bench-to-server cable are withdrawn (owner, 17.09.2026); the three mini-PCs are assembly, welding and soldering, so the pilot has no testing station | in progress (kiosk unit and `docs/stations.md` deployed 14.09.2026; purchases owed) | 11.09.2026 |
| З-10 | Dual-run rollout; exit = bind rate ≥ 95 % and ≤ 2 % per-person-per-article delta for five working days | planned (week-0 checklist in `docs/stations.md`; split DNS owed before the pilot) | 11.09.2026 |
| З-11 | Instructions KB (was И-4): by product and by post, photos/video/3D, admin tab, station drawer | deployed | 14.09.2026 |

## Batch К — the owner's items of 11.09.2026 (after З)

| Item | What | Status | Date |
|---|---|---|---|
| К-N1 | Drive report uploads paused for 1–14 days from today in one press (a closed range), cancelled in one; the card names the day the files come back and says backups never pause | deployed | 14.09.2026 |
| К-N5 | Retention windows are a row the four cleanups read at run time; `GET/PUT /director/retention-settings` and the «Зберігання даних» card with its floors and the never-purged list | deployed | 14.09.2026 |
| К-N6 | Post change offers «Застосувати права посади» / «Залишити персональні винятки»; «Повернути права посади» | deployed | 14.09.2026 |
| К-N8 | The senior's print list with faces (after F2) | deployed | 14.09.2026 |
| К-N11 | The foreman's «Присутні» / «Відсутні» switches saved on the account and read back on any tablet | deployed | 14.09.2026 |
| К-N12 | A slot may be read at its own speed, empty meaning «як загальний»; the plant-wide slider now re-voices only the slots that follow it. Amended the same evening («К-N12b», the owner's question 8): «Прослухати» reads at the tempo the editor shows — the slot's own while its field is filled, even before the row has been saved, and the plant-wide one while it is empty — and the caption under the button names which of the two it is about to use; an uploaded recording is never stretched at all, and the sentence says so rather than leaving the button to imply otherwise. The button is disabled while the typed tempo is not a whole number inside 60–110, so a paid synthesis is never spent on a refusal | deployed | 14.09.2026 |
| К-N13 | Server load meters + the «Система» tab | deployed (the card says «Диск контейнера» until the owner approves the `/hostfs` mount, question 16) | 14.09.2026 |
| К-N14 | ElevenLabs character quota on the sound tab | deployed | 14.09.2026 |
| К-N15 | «Дивитися сайт очима іншого»: `POST/DELETE /admin/view-as` mint and clear a second 30-minute cookie beside the session one; `get_current_user` returns the target on GET and refuses every other method; both session routes report `viewing_as`; `/ws` refuses the cookie; two «Права» journal lines under the actor; the banner in `App.tsx` and «Подивитися очима» in the dossier. Amended the same evening («К-N15b», the owner's question 7): the key sits on «Директор» and «Програміст» and nowhere else, it cannot be ticked onto a bundle, a post or a person below rank 6, and it is re-asked at entry and on every request — the actor must still stand at rank 6 and the target may hold no right the actor lacks, or the mode dies quietly without costing the session. Switched off by unticking it in «Системні ролі», which is a one-way door per bundle: the other holder puts it back | deployed | 14.09.2026 |
| К-N16 | One status rule «Працює / Звільнений / Не пройшов стажування» in `core/worker_status.py` and `lib/workerStatus.ts`, pinned by name on both sides; a trial answered «Не пройшов стажування» archives the person with that reason, stamps the end of the internship and closes the question; archiving anybody now closes their open trial (bug 1) and the tablets' list skips archived people (bug 2); the archive carried a «Причина» column and filtered on it. Amended the same evening («К-N16b», the owner's questions 4, 5 and 5-b): the failed trainees leave «Архів» for a fourth sub-tab of «Люди» with a count, a search, a card and a way back of their own — «Повернути на стажування» clears the end of the internship and leaves its start where it was, so the next question comes five qualifying days after the previous trial rather than from scratch; «Архів» keeps leavers only and lost both the reason chips and the per-row badge with them; the word «архів» is never written about a failed trainee, «Оплати» included, where the mark beside the name reads «Не пройшов стажування»; «Штат» badges a future hire «Вийде 16.09» and nobody else, which is the only status word left on a live screen; and the answer itself needs rank ≥ 3, with the tablet offering «Пізніше» to anybody below it instead of a question they cannot close. The split reached the plant with an empty list: the census of 14.09.2026 found all ten archived people carrying `archive_reason` NULL, so nobody moved out of «Архів» and its count did not drop | deployed | 14.09.2026 |
| К-N17 | Notification preferences: «Усі / Лише важливі / Вимкнено» plus a switch per kind, over a catalogue of 30 kinds audited from every Telegram send in `Backend/`, the bot's own `bot.send_message` included (`core/notification_kinds.py`, the table in `docs/auth.md`); the filter runs at 22 call sites, a test resolves every `sent_by` name, and the never-mutable set cannot be silenced | deployed | 14.09.2026 |

## Batch Л — «старший, бригадир і права» (12.09.2026)

The owner's three complaints of 12.09.2026: seniors cannot print for their own people, there is
no minimal phone-shaped foreman screen, and rights read differently on different screens. Designed
in the plan file of 12.09.2026 after a read-only workflow; the plant could not be read that day,
so every yield figure there was a hypothesis. **It was read on 14.09.2026**, and the census
rewrote Л-2c: no senior wears «Бригадир» (both already sit on their post's own base since Д1), the
plant's one `sub_admin` is the group leader, and the HR manager carries the post «Груп лідер»
while wearing the `hr` bundle. Order: Л-0 inside К wave 1's commit → Л-1 with F's `main` push,
both on the plant since 14.09.2026 → Л-2d, on the plant since 17.09.2026 (it is what stops three
client screens reading the literal `sub_admin` and reading a post base as rank 0) → **Л-2c next**,
in its own 06:30 window now that Л-2d is on the plant → Л-3 beside З; Л-2a after З.

| Item | What | Status | Date |
|---|---|---|---|
| Л-0 | «Повернути права посади» names every right it takes, the password login with it, and why a post without a dictionary row has «Працівник» for its base | deployed | 14.09.2026 |
| Л-1 | One reach rule on the server (`reach_of`), `print_for` in check-session, the label role prefilled from the post, the person list inline on the cabinet's «Друк» (3 taps), `PrintTargetList` shared by both screens | deployed | 14.09.2026 |
| Л-2a | A post that knows its trade (`specializations.leads_post_codes`), `SENIOR_TRADES` retired — after З (owner, 12.09.2026) | deferred | 12.09.2026 |
| Л-2b | The control panel right inside «Бригадир» — not built: the panel stays per person, К-N6 keeps a hand tick across a post change (owner, 12.09.2026) | deferred | 12.09.2026 |
| Л-2c | Ranks follow the post: «Груп лідер»'s own base raised to rank 4 with «Бригадир»'s whole set and its one wearer seated on it, both personal deviations kept; the HR manager gets the post «HR-менеджер» (owner, 14.09.2026) and is pinned seventh in `_MANAGEMENT_HEAD`; no senior moved — the census found none on «Бригадир». Data migration `c7e3a1d9b620`, harness stage `[32/35]`, `tests/test_ranks_follow_the_post.py`. HR loses three doors on that one card — rank 4 does not clear rank 4. Deployed off its window at the owner's word mid-shift; the plant printed `піднято до рівня 4: 1`, `Прав скопійовано з «Бригадир» на «Груп лідер»: 11`, `Посаду «HR-менеджер» додано: 1`, `Набір прав посади «HR-менеджер» створено (post_31), прав: 9`, `Переведено на посаду «HR-менеджер»: 1`, `Переведено на набір своєї посади: 1` and every other count 0, and the deployed code then answered rank 4 / 14 rights / `AdminDashboard` for Шпак Жанна and rank 4 / 9 rights / `hr` for Сайкевич Галина, with `can_manage` false in both directions | deployed | 17.09.2026 |
| Л-2d | Bundle honesty in the UI: eight fixes, `landing` / `admin_view` computed by the server, `FOREMAN_ROLES` → `runs_a_brigade` (= `submit_reports` without the panel, read off the bundle so a hand tick never changes who receives material), and the rank travelling with every staff row so a post base is no longer read as rank 0. No migration of its own | deployed | 17.09.2026 |
| Л-3 | The foreman's and the senior's phone, all four parts. **(a)** one docked tablist moved by CSS, `--dock-h` shared by the dock, the column's padding and the save bar, the shift chrome gated on `submit_reports`, the roster and shift queries silenced for a visitor who only prints, and `Tabs.scrollHint` (live on the control panel's mobile strip and on «Друк»). **(b)** the attendance rail is `hidden` below `md` and its presence switches and post groups move into the bottom sheet the tab already had, «Всі фільтри» carries a badge of what is hiding people, and the two states that had no way back on a phone — «Обидва списки вимкнено» and «Показати всіх» — now offer one; the shared constants live in `tabs/rosterFilters.ts`. **(c)** the worker picker is one column below `sm` with the payroll number in front of an untruncated name, and «Записуємо: …» says the row back in an `aria-live` line before «Додати» writes it, naming one missing value at a time until it can. **(d)** «Оплати» draws a list instead of thirty-one day columns below `sm`, both figures captioned, the tap opening the same calendar the table opens | deployed | 19.09.2026 |

## Batch М — the table, the phone and the printer beside it (17.09.2026)

The owner's shop floor, described on 17.09.2026: a person scans the table's sticker with their own
phone, lands in their own cabinet, and the one who fills cell holders picks the pack, types how
many labels and prints — on the printer at their own table, driven by that table's PC. And, in
capitals: the assembly printer on the **server's** USB is a terrible idea. Designed on Fable the
same day against a read-only workflow and a refuter pass; the design is in the plan file. Two
owner steps are prerequisites and not code: split DNS on the router, then `COOKIE_SECURE=true`
with the tablets and stations moved to the https name in the same hour.

| Item | What | Status | Date |
|---|---|---|---|
| М-1 | The print agent's server half: `/agent/enroll`, `/agent/poll` and `/agent/jobs/{id}/ack` behind https + factory LAN + a per-device bearer, the `agent` branch in `_attempt_print`, presence read off the `print_agents` row instead of a device node, the awaited run with fail-fast, a 240 s budget and the partial-run sentence, `label_runs` | deployed | 19.09.2026 |
| М-2 | The agent itself (`Backend/station_agent/agent.py`, standard library only): long-poll, a non-blocking device write with a 10 s deadline, backoff that never re-enrols, the systemd unit, the station-side udev rule, `scripts/station-agent/install.md` | deployed | 19.09.2026 |
| М-3 | Migration `d4f8b2c6e910`: `printers.transport`, `print_agents`, `workplaces.printer_id`, `label_runs`; eleven constraint messages, harness stage 35 of 36 | deployed | 19.09.2026 |
| М-4 | One table's own sticker, reprintable any time: `GET /production/workplaces/{id}/qr.png`; the QR payload moves from `FRONTEND_URL` to `PUBLIC_BASE_URL`, so a LAN address never lands on paper | deployed | 19.09.2026 |
| М-5 | The phone: `/auth/profile/table` and `/auth/profile/production`, the cabinet's fifth tab «Стіл» (print at an assembly table, that table's counts elsewhere), the bind→cabinet redirect armed by the tap and by nothing else, «зібрано» counted per person and per article | deployed | 19.09.2026 |
| М-6 | The panel: «Принтери столів» (five states, the enrolment code shown once, revoke, test print through the agent), the table's «Принтер» select and its «Наклейка» link | deployed | 19.09.2026 |
| М-7 | The security model written down: three identity classes, what an agent may and may not do, the threats and where each is answered | deployed (split DNS still owed) | 19.09.2026 |
| М-8 | Tests: the agent protocol and its refusals, the partial run and the finish route, the phone's own routes, the sticker, the agent loop, one Playwright flow against a MOCK agent double | deployed | 19.09.2026 |
| М-9 | Docs: `printing.md` «The printer on the table's own PC», `stations.md` corrected to the real pilot, `auth.md`'s third identity class, `database.md`, this table, and the owner's Russian «Агент печати» page | deployed | 19.09.2026 |
| М-13 | A deadline on the server's own USB write: `send_to_hardware` opens the node `O_NONBLOCK` and waits on `select()` for at most 10 s per 512-byte chunk, then raises the same sentence the agent produces for a stalled write. A printer out of paper no longer holds its queue until the backend is restarted | deployed | 19.09.2026 |
| М-14 | The unit label's third layout tier: on 30 × 20 the symbol sits beside the serial split into two rows of five, multiplier 5 (0.625 mm modules, a 13.1 mm symbol), no date and no article. 58 × 40 and 65 × 20 keep their bytes. `STATION_ROLLS` gains the roll and «Додати принтер столу» defaults to it (owner, 19.09.2026: the unit label goes on the smallest sticker the plant buys) | deployed | 19.09.2026 |
| М-15 | The trailing label leaves the unit label. A run of five came off the station roll as five printed and five blank on the plant (19.09.2026): the envelope's near-empty trailer rides every job and a unit job is one label, so a run of N cost 2N. `ezpl_items` takes `trailer`; the two unit-QR builders pass `False`, the four older kinds keep theirs and do not move a byte. The bench is «Тестовий друк» on the station printer, then on `spec` — count the labels, expect no blank | deployed | 19.09.2026 |
| М-16 | The unit label on 30 × 20 carries the symbol and nothing else (owner: «давай печатать только QR-код»). The symbol stays 13.1 mm — the quiet zone, not the digits, is what caps it on this roll. Stated cost: a scuffed code has no number to type, so the serial is found in the run that made it, which `docs/stations.md` now says | deployed | 19.09.2026 |

## Batch О — the floor: network, hall, universal station, robustness (18.09.2026)

The evening of 18.09.2026, after the first station was accepted and the Godex bench answered
`~S,CHECK`, the owner asked for the whole floor at once: what exactly to buy, how to run it, where
the solderers and welders sit, and «максимальная защита дураков» — boot straight into Debian, work
with no monitor, survive a pulled cable and a pulled plug. Designed on Fable the same evening; the
design is in the plan file.

**Two decisions of that evening reverse earlier ones and are recorded here so nobody re-derives
them.** (1) The morning's «the pilot runs on the plant Wi-Fi, cabling at the 50-plus scale-out» is
withdrawn: the stations have no radio at all and the ERP host itself was found on Wi-Fi, so the
pilot is cabled to a mesh node per zone. (2) **Batch Н — the switch to Zebra and native ZPL II,
designed the same day — is withdrawn by the owner** («пока что проектируемся систему только под то,
что имеем»). No printer is bought; what is built instead is О-7, the state channel measured on the
plant's own Godex. The Н design is kept in the plan file as reference, the way Ж-4…Ж-7 are, and the
one argument that survived it (ZPL has an offline renderer, EZPL has none) is in
`docs/future-ideas.md`.

| Item | What | Status | Date |
|---|---|---|---|
| О-1 | The pilot network: mesh nodes in AP mode per zone with wired ports, two eight-port switches, the server moved onto `eno1` with its own reservation, the router's radio switched off; six connection rules, six day tests, a purchase list of ≈₴42,300 with live listings — `docs/network-pilot.md` | deployed | 19.09.2026 |
| О-2 | The hundred-point build-out: gateway → core → one zone switch per zone → one drop per table, `/22` at the cut-over, ports counted from the hall workbook, cable by formula (three owner measurements owed), ≈₴860k with used thin clients or ≈₴1,475k with new — `docs/network-100.md` | deployed | 19.09.2026 |
| О-3 | Hall codes (`s2_5`, `w1_3`, `a1_1`), placement by product flow, the three pilot rows renamed by create-and-retire (a code is immutable), sticker sheet paged past 35 tables | in progress (the paged sheet went out with the 20.09.2026 push; the codes and the rename are owner acts the week after the pilot) | 20.09.2026 |
| О-4 | Per-table access, rewritten 19.09.2026 (owner: a table is open to everyone until a foreman narrows it): `workplaces.allowed_posts`, no `universal` literal and `station_kind` kept as a settable field, the refusal at bind naming the allowed posts and the repair, «Хто працює за столом» in the panel and on the foreman's phone; a kind-less table takes its stage from the bound person's trade; the PC learns its table by scanning that table's own sticker. Migration `b5d9a2c7e134_table_access`, harness 37 → 38, and the release reason `retired` that lets a busy table be switched off at all — the panel asks first and names whose seat it spends | deployed | 20.09.2026 |
| О-5 | The hall constructor: И-6's canvas pulled forward with hall item kinds, tables created on the plan with the right code, stickers printed from the same place, the live «who is where» board. One migration. Built: `/hall` («Огляд» → «Виробництво» → «Схема залу»), one `canvas_documents` drawing saved whole under a version lock (`b8e4f1a6c357`, harness `[42/43]`), an edit mode of its own, tables on paper coded by their zone's letter and created with «Створити стіл», «Заповнити з книги залу» from the committed conversion of the workbook — 56 benches as rows switched off, 36 tables on paper | deployed | 26.09.2026 |
| О-6 | Robustness: twelve checks with a fix and a test each — the boot menu, the power button, a pulled plug, a pulled cable, a missing monitor, a server slower to boot than the station, a dead CMOS clock, a nightly restart. `scripts/station-kiosk/install.md` section 7c | deployed | 19.09.2026 |
| О-7 | The Godex state channel, replacing batch Н: four literals from the bench (`00` ready, `04` paper-or-cover, `01` busy, unknown), refusing a write before the first byte and never resolving a job, on both transports. Migration `f2c6a4e8b1d3_printer_condition`, harness 36 → 37 | deployed | 20.09.2026 |
| О-8 | Docs: the two network documents, `install.md` reversed to cable and given section 7c, `stations.md`, the UPS model, four new entries in `future-ideas.md`, this table. «Знайти виріб», its idea for returned packs, was built inside П-2 (on dev 26.09.2026) | deployed | 19.09.2026 |
| О-9 | The pilot day: the naming table (a PC is `station-N`, a table is its place, a printer belongs to its table), the 30 × 20 roll, and seven traps closed without a migration — archiving somebody frees their table, switching a busy table off frees its occupant with the reason `retired` and the panel asks first («О-4»), a retired table prints no sticker, the wall says whom it drew (`expected_worker_id`), the 23:50 job gains an hour of misfire grace and a boot-time catch-up, the pilot-day rate buckets are env-tunable. Plus the PWA navigation denylist that made every `/api` link open black | deployed | 20.09.2026 |

## Batch П — the floor as the owner sees it (19.09.2026)

| # | What | Status | Date |
|---|---|---|---|
| П-0 | «Надруковано» is not «зібрано». The count of minted labels leaves «Зараз на ділянках», the word for the unit stage becomes «Надруковано», the read layer's key is renamed `assembled` → `printed` end to end, and the figure gets a card of its own on «Столи» with a period picker (сьогодні / вчора / 3 дні / тиждень / свій проміжок, ceiling 92 days) over `GET /production/printed`, split by article, by person and by run. `/tv` drops the tile. The database stage literal is untouched, so no migration | deployed | 19.09.2026 |
| П-1 | A printed label is a blank until it is scanned on a filled holder. A serial is minted at `printed`; the assembly bench scans the filled holder and that scan is the `assembled` event, on the unique index widened to three stages; welding, soldering and ВТК refuse a `printed` number by name, the bench refuses a pack that has gone past it, and a second scan on the same pass names the day, the time and the person. The scanner is the combo bought for ВТК, moved to the assembly PC at ₴0. Legacy `assembled` rows with no scan on them are backfilled to `printed`, so the deploy is a Saturday morning and the brigadier walks the racks once. One migration `e4c9a7b2f150` with П-8, harness stage `[38/39]`. Out on Saturday 26.09.2026, 11:28, as its own push (`6e140a5`, nothing of Batch Р with it): rehearsed up and down on the plant's dump, `pg_dump` taken on the server first, and on the plant 24 labels with no scan on them went back to «надруковано» while the one pack with a scan stayed «зібрано» — the same counts as the rehearsal | deployed | 26.09.2026 |
| П-2 | Live work in progress on the racks, per article and per age: how many stand waiting for welding, soldering and testing, and how long the oldest has stood. Built as a read, no migration: the rack is the stage (racks carry no code), each count says how long its oldest pack has stood and how many passed a week, and opens the list; «Знайти виріб» of О-8 came with it — a pack's whole history by its serial, typed, scanned at a desk or read by a phone camera | deployed | 26.09.2026 |
| П-3 | «Готово» only after the testing scan — already З-4's `tested_ok → ready`, verified 26.09.2026 and pinned by `test_ready_only_by_testing_verdict.py` (the stage machine answers «ready» to one input, no writer sets it by a literal). The tunnel and packing are not scan points. On the plant nothing reaches «готово» until ВТК has a PC and a scanner | deployed | 26.09.2026 |
| П-4 | The testing station with two scanners: one scan is OK, the other is a defect. A browser cannot tell two keyboards apart, so the defect scanner carries a programmed prefix (or WebHID, which needs a permission prompt on a kiosk) | planned | — |
| П-5 | A person's own defects in their cabinet and a defect column on «Люди» — a read of what `stage_events` already stores. Built as a read: the stage the tester names points at the pack's own scan of that stage (the same pass for welding and soldering, the latest assembly for «Збірка», nobody for «ВТК»); «Люди» shows «Перевірено» for the tester's verdicts and «Брак» for the person's own defects, the shelf names who made each, the cabinet lists them. Norms and pay untouched | deployed | 26.09.2026 |
| П-6 | Timing per person: the interval between consecutive scans, the tempo per stage and per article, with a threshold that cuts a break out of the average. Built as a read, no setting: the tempo is the median between consecutive scans of one stage at one table, and a gap past three medians (never under ten minutes) is a break. «Люди» has «Темп», «Потік» has «Темп за виробами», a person's day marks each pack's time and each break, the cabinet has one line. «Р-18b» (idle against the person's own median) waits for a month of intervals | deployed | 26.09.2026 |
| П-7 | Collect everything: every scan already carries its time, person, table and article. What is missing is the assembly scan (П-1) and the reads above, not a new store. Answered by П-1, П-2, П-5 and П-6 with no new store: the checklist of what is collected and what is not, by decision, is in `docs/stations.md` («What each scan records»). Waiting on hardware, not on code: the ВТК verdict on the plant | answered | 26.09.2026 |
| П-8 | Two ways to be rid of a label nobody used, each explained on the screen that offers it. **Викинути** (soft, reversible): a never-scanned label of one's own day goes to the `discarded` stage from the phone, or by the foreman over a range and the «нікому не зараховано» bucket; the row keeps the day and the name, every bench refuses it with them, and one press restores a serial or a whole sweep from the «Викинуті» list under the П-0 card. **Стерти назавжди** (hard): the row is deleted with its `reprint` events and a tombstone row in `erased_labels` keeps the print facts, so «надруковано» never moves; behind the new rank-6 right `erase_labels` (директор, програміст), only past seven days in the bin and only with no scan on it. One migration `e4c9a7b2f150` with П-1 | deployed | 26.09.2026 |
| П-9 | The label editor: QR alone by default, optional fields (article, date, digits) switched on and dragged into place in an explicit «Редагувати» mode, the preview is the server's render of the draft so it prints exactly as shown, undo / cancel / save, and an append-only history of layout versions with «Повернути цю версію». Storage on И-6's `canvas_documents` shape; the roll's tier rules and `title_fits` stay validators the editor cannot override; font G's cell is measured with a caliper first | planned | — |
| П-10 | A table from the cabinet: an in-site camera scanner (the repair of the 19.09 browser hand-off — the scan happens in the signed-in page), a code field with the list of tables the person may take, the hall plan of О-5 in read mode, and a soft day-ahead reservation that is a visible claim, never a lock. Two repairs ride the next push regardless: the bind screen says the browser matters, and the Telegram-approval poll uses `GETDEL` so a password + Telegram login opens one session, not two. Built without a migration: «Стіл» always in the cabinet's strip, and while unbound three doors onto one `useTakeTable` shared with the sticker page — the camera inside the page (`BarcodeDetector`, else `jsqr`; nothing follows a scanned link), the code field, the hall plan in read mode with the person's zone first — over `GET /auth/profile/tables` behind the BIND gate, counted per person. The two repairs were already on the plant. The day-ahead claim is designed and deferred by the owner (26.09.2026) until a foreman asks | deployed | 26.09.2026 |
| П-11 | The printer finds itself — built as Batch С with the owner's device panel of 19.09.2026: see «Batch С» below, С-2 carries the attach and the messages | on dev (as С-1…С-4) | 27.09.2026 |

## Batch Р — the owner's 34 items of 20.09.2026

Dictated in one message the evening of the 20.09 deploy. Р-1…Р-14 are the defects, in the order
he gave them, no migration among them; Р-15…Р-27 are the design items, three migrations in the
chain after `e4c9a7b2f150`. Four of his points needed no work and are answered in the plan file
(the roll, the station over SSH, returned packs, the artifact); three are П-9, П-10 and П-11 with
his new wording.

Р-1…Р-13 went out on Saturday 26.09.2026, 15:11, as their own push (`6e140a5..2ac6dbc`, the
Р-26a code map with them, no migration; the plant's head stays `e4c9a7b2f150`); a `pg_dump` was taken on
the server first. Everything from Р-M1 on stays on dev for its own window.

| # | What | Status | Date |
|---|---|---|---|
| Р-1 | «Друк → Працівники» read its own closed default instead of the server's answer, so the two people who may print for the whole plant were told they have no trade. Check-session's `print_for` now reaches the panel | deployed | 26.09.2026 |
| Р-2 | A senior prints for his trade or himself, never for management — reversing the owner's own rule of 19.08.2026, and the test that pinned it is rewritten rather than deleted | deployed | 26.09.2026 |
| Р-3 | The fixed-coordinate labels learn the roll they were written for instead of running off a narrower one; a battery card may be saved without an article; the catalogue gets a search and groups by cell manufacturer | deployed | 26.09.2026 |
| Р-4 | «Показати всіх» leaves the attendance screen — the reset lives in the filters sheet, where the filters are | deployed | 26.09.2026 |
| Р-5 | A second submit is the whole book: reopening a shift and handing in fewer marks now takes the dropped rows off, through the attendance history, instead of leaving the first submit's rows in the export | deployed | 26.09.2026 |
| Р-6 | «Скинути явку» — the whole roster present at nine hours in one tap, behind a confirm, reversible until the shift is handed in | deployed | 26.09.2026 |
| Р-7 | A present person is never stored for no hours by accident: every path that marks somebody present seeds the nine, and an emptied hours field restores its previous value rather than zero | deployed | 26.09.2026 |
| Р-8 | Somebody archived after the morning marks leaves the conflict board; the hours of that morning stay in the export and the merge, which is the decision, not an oversight | deployed | 26.09.2026 |
| Р-9 | No line leaves the action journal: the per-entry delete route and its button are gone, the right stays for «Очистити журнал» and says so | deployed | 26.09.2026 |
| Р-10 | A person may change their own password from «Мій профіль», which ends every other device and writes the journal line; a QR-only account is refused by name | deployed | 26.09.2026 |
| Р-11 | The face on a print-picker row opens full screen — a sibling button, because the row is itself a button | deployed | 26.09.2026 |
| Р-12 | A paid day says who marked it and when, on the tooltip and in the day modal | deployed | 26.09.2026 |
| Р-13 | The tablet stops asking a welder what a welder prints: the unlock frame carries the post's sticker series, the kiosk opens on the run length with the start number continued from today's counter, and the picker stays for a post that answers nothing | deployed | 26.09.2026 |
| Р-14 | Verification only — the archive stamp «В архіві з {дата} · {хто}» and «HR-менеджер» in the post dropdown. Both confirmed in the source and in the seed; the two screenshots need a signed-in plant session | in progress | 24.09.2026 |
| Р-15 | The rights ladder for posts: a new `ASSIGN_TRADE_POSTS` lets a senior assign his own trade's posts to his own people and nothing above them; the group leader's half is verified, not changed. Migration Р-M1 seeds the right, the route takes either door, the four refusals live in `assert_may_assign_trade_post`, check-session ships `assignable_posts` and the cabinet's person list draws the «Посада» control from it — the К-N8 hint stops sending a senior to the foreman for something he can now do | deployed | 26.09.2026 |
| Р-16 | The group leader's control panel narrowed to «Огляд», «Принтери», «Журнал» by a new `roles.control_panel_sections`; post deletion becomes a request with a notification to whoever decides. Migration Р-M1 on dev — the column, the two gate splits' seeds, the requests table. «Журнал» moved onto a right of its own, `view_action_logs`, not `view_all_logs` (owner, 24.09.2026; audit L-1 stands) — seed, route and the three readers on dev. «Принтери» opens on `manage_printers` — every route under `/admin/printers`, the label-kind assignment, the nav entry and the search rows; the tablet-password card on that tab stays on `manage_system` and is not drawn without it. The nav draws only the sections on the bundle's `control_panel_sections` list (check-session ships it as `sections`; null = every section the rights allow, never a widening), and search offers nothing from a section the list leaves out. The list is edited by the row «Розділи панелі керування» in «Системні ролі» and «Права посади» (absent — left alone, null — every section, refused empty, unknown or on rank 5 and up; journalled in words; the dossier's panel row names the overlap). **Posts by request (owner's answers of 25.09.2026):** nothing is ever deleted — an accepted «Запросити видалення» retires the post, and only rank 5 and above retire one directly or answer; the HR manager and the group leader ask with a reason, the deciders are told, the asker hears the answer with the decider's line. The ladder on every dictionary field: a post at or above the actor's rank is not theirs to edit. `a7d2e9c4b163` amended in place — `manage_posts` to «Керівник зміни» and the group leader's base, `decision_note` on the requests; routes `GET /admin/post-requests`, `POST /admin/specializations/{id}/deletion-request`, `POST /admin/post-requests/{id}/decide`; «Посади» on «Огляд» is drawn only for `manage_posts` holders | deployed | 26.09.2026 |
| Р-17 | The trainee-end question goes to rank 4 and 5 only, gains a close, and comes back an hour later — withdrawing the on-mount, undismissable rule of `docs/frontend.md`. Two answers from the server: who may end a trial (`may_end_trial`, «Груп лідер» and above — the director excused, not refused) and who is asked (`asked_about_trials`, rank 4–5 with `submit_reports`); the tablet requests the list only when asked, the cross («Пізніше, через годину») hides every waiting question for an hour in `sessionStorage`, the panel counts them on «Люди» with a push from the night that opens one, and the Telegram notice reaches the same two ranks. No migration | deployed | 26.09.2026 |
| Р-18 | Seating somebody without a phone from the foreman's own screen, with the actor recorded; and an idle notice when a bound person has not scanned for a configurable time. Migration Р-M2 on dev (harness stage 40 of 41) — `workplace_bindings.bound_by_id`, `production_settings.idle_after_minutes` (30–480, default 120) and the columns Р-19, Р-24 and Р-25 will read. Routes behind `manage_production`: `GET /production/seatable` (the seat route's own filter, so the dialog offers nobody it would refuse), `POST /production/workplaces/{code}/seat` and `/release`, `PUT /production/idle-threshold`; the seat goes through the phone's `bind_worker`, so «О-4»'s access gate and the «occupied» answer are the same code, and the journal names who seated whom. The panel's «Столи» and the foreman's phone carry «Посадити / Пересадити / Звільнити» (an occupied table asks, naming who sits there; releasing asks); the threshold field sits under the tables; «Люди» marks «простій N» on today's board only and counts them under it. A 15-minute job (06:00–22:45 Kyiv) sends `worker_idle` once per silence — to the foremen and seniors whose trade the table is and to `manage_production` holders, never to the person himself; a scan starts a new silence. Not built: the «anomalously low against the norm» half, which waits for П-6's tempo numbers | deployed | 26.09.2026 |
| Р-19 | One «Батареї» print tab: the battery picked once (search, grouped by cell maker), the sticker size preselected from the card's «Наклейка» field, asked when the card does not say. «Авто» not built — the small sticker carries none of the spec rows, so the rule is the owner's question. Column from Р-M2 | deployed | 26.09.2026 |
| Р-20 | Posts in four groups, the internship end asking the group first; a new post imports its rights from another post or from a named person. Migration Р-M1 on dev — `group_code`, `is_group_default` and the derivable backfill. The dictionary card sets the group and the group's «типова посада» (one per group; never without a group, in management or on a retired post; dropped on retire or regroup). «Права як у» copies a post's base or a person's effective set, bounded by the creator's rank and rights with «Працівник»'s two rights as the floor. The internship end asks the group, then optionally the post, on the tablet and in «Люди»; an empty post ends on the group's default, management is never offered. Not built: ordering the dictionary by group — it conflicts with the owner's rule that the drag order is the one order, and waits for his word | deployed | 26.09.2026 |
| Р-21 | «Оплати» gains a surname search, a post and employment-kind filter, any period up to 92 days, and the sum owed under the column | deployed | 26.09.2026 |
| Р-22 | The attendance merge rule becomes a setting. Migration Р-M3 `d9a4c7e2f318` on dev (harness stage 41 of 42): the one-row `merge_settings` — `hours_rule` (`lowest` / `highest`) and `absence_order` (the four codes, most important first), seeded with the owner's rule «менше; Лікарняний, Відпустка, Відгул, Прогул». **The reason half changes what a day says:** until now the most recently submitted reason won; from this commit the more important one does. Every payer and reporter — the 17:40 export, the admin's download, the payments grid and salary, the cabinet's month, the live board — loads the row once per request, so no two of them settle one day two ways; a director's locked mark still stands above the rule. The card «Правила злиття явки» in «Система» (`manage_system`, journaled under «Система»); the dossier groups identical marks and badges the variant the rule settles to «У звіт піде». **The manual pick (owner, 25.09.2026) is the director's lock itself:** «Закріпити цей варіант» in each row of a disputed day, for `override_attendance` holders, writes `PUT /director/attendance/override-day` with that variant's values — every foreman's row takes them, the lock already stands above the rule and the tablets cannot overwrite it; a wrong pick is corrected with the form «Перезаписати явку» below it, and «Скинути явку» erases the day for the foremen to mark again; no migration, and the `attendance_resolutions` table the plan sketched is not built | deployed | 26.09.2026 |
| Р-23 | The second foreman's notice, editing a merged day, one merge per date, and a re-merged file named by its revision. **The notice:** the tablet's shift carries `others_marks` (closed and exported shifts of the date, never a draft), the row compares them with its own draft and, only on a difference, says «{бригадир} відмітив(ла) інакше: …» with «Повідомити про розбіжність» — `POST /foreman/shift/{id}/conflict-notice`, the `conflict_warning` kind to the other foremen and not the sender, journaled «Явка», one per person per shift in ten minutes (429 with how long ago). The 17:00 job stops repeating itself: a set is sent when first seen and once more from 17:30 (the owner's «дважды»; 17:30 because the 17:40 export claims every closed shift), a changed set is news. **The merge's author:** `day_exports.triggered_by_name` in Р-M3 `d9a4c7e2f318` amended in place (harness stage 41 of 42 plants a hand-made TEXT column); the press stamps it, journals «Табель», and answers 409 when the 17:40 job got the day first; Telegram adds «Запустив(ла): …» / «Запущено автоматично.»; «Закриття дня» shows «Не зведено» / «Зведено {дата} о {час}, {хто}[, корекція №N]» and names each file's author. **Editing a merged day** is the existing unlock; its modal now says what comes after it. **The re-merged file** was already named `_Корекція_{n}` with «КОРЕКЦІЯ №N» in Telegram — verified, unchanged | deployed | 26.09.2026 |
| Р-24 | «Нововведення» above every section of the control panel. The entries are a typed module in the bundle (`Frontend/src/data/changes.ts`), each added in the same commit as its change and never dated ahead of the clock; the account keeps one timestamp, `worker_ui_settings.seen_changes_at` (Р-M2), read through check-session and written by `PUT /auth/changes-seen`. «Прочитано» sends the newest entry shown, not the time of the press, so an entry written before a read but deployed after it still appears; the stamp only moves forward and never passes the server's clock. Ten entries at launch, one per change of 20–24.09 a person would notice; Р-16's posts by request joined them on 25.09.2026 | deployed | 26.09.2026 |
| Р-25 | 3D models up to 500 MB, compressed by a pipeline container and confirmed by the uploader before the plant sees them. Migration Р-M2, one new container | planned | — |
| Р-26 | `docs/CODEMAP.md`, which the global rule says to read first and which did not exist: 172 modules, one line each, held true by `tests/test_codemap.py` on three claims — every module named, nothing named that is gone, every symbol really defined where the map says. The other half, the owner's own timer whose ten-minute gap rule undercounts a long request, is his tool and waits on his word | deployed (the code map, with Р-1…Р-13 at 15:11; the timer is owner-gated) | 26.09.2026 |
| Р-27 | The minimalist redesign, last and on Fable, one screen per pass with a before and after | planned | — |

## Batch С — every device on the site (27.09.2026)

П-11 and the owner's device panel of 19.09.2026, designed together on Fable on 27.09.2026: one migration at the tail of the chain (`c6e2a9d4f871_station_devices`, harness `[43/44]`) and one agent release (1.1) installed with `bootstrap.sh`. All four items on dev 27.09.2026 (head `f6802af`, CI green); nothing on the plant until the owner's window, after which `bootstrap.sh` is re-run on station-1 and the polkit rule read back there.

| # | What | Status | Date |
|---|---|---|---|
| С-1 | Agent 1.1: the PC reports its hostname, uptime and kiosk units on every poll, and every USB device and display on it (a sysfs walk, no privilege, no third-party module); a job names its printer by serial; `bootstrap.sh` no longer needs a Godex at install; the two acts (restart the kiosk, reboot) through one seam, their server half in С-4 | on dev | 27.09.2026 |
| С-2 | The server: the PC is the row (`printers.agent_id`, RESTRICT) and each device is a row (`station_devices`); the poll syncs only a changed inventory; four messages (`printer_appeared`, `printer_lost`, `scanner_lost`, `station_offline`) debounced and once each; «Прикріпити» makes a reported Godex a table's card `st_<n>` with the serial nobody typed, taking over a table's MOCK card; «Додати ПК» replaces «Додати принтер столу»; `agent_mock` is a state and a run into MOCK is refused unless `PRINT_EMULATION_ALLOWED`; `manage_devices` for the director and the programmer; absent devices forgotten after 30 days | on dev | 27.09.2026 |
| С-3 | «Пристрої»: one page, every PC and what hangs on it, renamed where it stands; «Принтери столів» regrouped PC → printers with the new-printer band and the MOCK state; «Додати ПК» inline, «Прикріпити» a sheet with the table and the roll; the page refetches on the `devices` push only; a devices category in the global search; the frontend now knows `agent_mock` (С-2 emitted it before the schemas did) | on dev | 27.09.2026 |
| С-4 | Two acts from the site — restart the kiosk, reboot the PC — through a polkit rule that allows the agent exactly those two and nothing else; the polkit read-back on station-1 is owed before the buttons are used there | on dev | 27.09.2026 |

## Batch Т — the table is a tablet (27.09.2026)

The owner's final workstation, designed on Fable on 27.09.2026 after Batch С was pushed: a tablet in a locked metal box on a mount runs the station page as a kiosk, the person's badge on the table's scanner seats them and opens their cabinet on that screen, the printer stands on the network, and the monitor, keyboard, mouse and mini-PC leave the table. Cameras are a separate future system (recorded in `docs/future-ideas.md`, nothing here). Nothing is built; the pilot's two tablets are the first purchase. One migration at the tail of the chain after С's `c6e2a9d4f871` (harness `[44/45]`). The design is the plan file's «Batch Т».

| # | What | Status | Date |
|---|---|---|---|
| Т-0 | The kit of a table, final: a tablet in a locked metal box behind a tempered-glass protector, on a fixed tilt (production benches) or a gas-spring arm (shared points), its own scanner, a charger, a Godex on Ethernet where the table prints; **one class by specification, not an SKU** (charge limiter, OTG + charge, Android ≥ 13, 11″ 1920 × 1200, ≥ 400 nits, ≥ 4 GB, Wi-Fi 5 GHz, a service desk in Ukraine) — on 27.09.2026 only the Galaxy Tab A11+ meets all of it (the Lenovo Tab M11 and the base Redmi Pad 2 have no charge limiter); no rugged class (nobody works the screen in gloves); the PoE panel-PC class from China priced and not taken (a compliant panel lands at ≈ ₴22,000, the cheap ones fail the spec); sparks, flux and dust answered by the protector, the box, the placement and a flip-up lid where pits appear | planned | 27.09.2026 |
| Т-1 | The badge: a `worker_badges` token that exists on paper and nowhere else, printed as the `badge` label kind on the 30 × 20 roll, issued and reissued from the dossier and the foreman's phone; scanned at a table it is the З-5b seat with the person's session, no typing; a table session (`worker_sessions.station_code`) never opens pay. **Built** in `a8d3f1c6e529` in place (harness `[45/46]`): the code is **25 random digits, not `PMB.<token>`** (a Ukrainian keyboard layout mangles letters; numeric QR like the unit label; the length tells it from a serial), sha256-stored, written only after the sticker printed; `POST /auth/station-badge` (one refusal sentence, 30/600 per address); the dossier card «Бейдж для входу за столом» (issue, reissue, «Бейдж загублено»); `POST /print/badge/{id}` for one's own people — **the phone button landed 03.10.2026**: «Надрукувати бейдж» under «Друк за працівника» in the cabinet, behind a confirm that says the badge in hand stops working; archiving revokes; the station seats on a 25-digit burst and opens the cabinet; a table session is refused pay, requests, profile and its own PIN, and reads production without the premium | on dev | 03.10.2026 |
| Т-2 | The table tablet: `/station/<code>` grows the scan classifier (serial, badge, table sticker), the person's cabinet in a panel (own table, print, instructions), a 180-s idle lock, a seat change by a second badge (**Т-2a**, first of all Т — the pilot's one tablet needs it; **re-scoped 02.10.2026 to option C of four compared**: the seat opens the reads, the table PIN — later the badge — opens the writes on the tablet, ≈ 1–1,5 d, no migration, no new route; **built 02.10.2026**: «Мій кабінет» side panel on the station header, the phone's «Стіл» tab mounted when the station browser holds the seated person's PIN session for this table, the read half and «Ввести PIN» otherwise, closed after 180 s without a touch and on a seat change; `classifyScan` sends a non-serial, non-sticker burst to the server, whose refusal already names the repair, instead of a second local sentence); the tablet's heartbeat into `station_tablets` and a «Планшети» group on «Пристрої» with the battery, the offline notice and two acts (**Т-2b**, after; **built 03.10.2026** in `a8d3f1c6e529` in place, harness `[45/46]`: the page beats every 60 s **only in Fully or an Android browser** — a station PC is on «Пристрої» through its agent; the row carries the table, model, app, charge, cable and the address the server saw; «не заряджається» after two beats off the cable; a silent tablet is `station_offline` once per silence in shift hours; **the two acts ride the beat's answer, not the socket** — the topic push is coalesced and lossy — with `tablet_command_waiting` on the station view making the page beat at once; «Перезавантажити планшет» only in Fully and, because Device Owner cannot be read from a page, said in the confirm instead of checked; **«Забути»** for a silent tablet added; the beat limited per device id, not per address (the hairpin puts the floor on one address); `TABLETS_MAX = 300` new devices) | on dev | 03.10.2026 |
| Т-3 | `TRANSPORT_TCP`: a printer card with an address (`printers.address`, `a8d3f1c6e529` — the first part of «Т-M»), raw 9100, `~S,CHECK` before every run, before a unit run and in the condition poller as for USB; three silent sweeps → «не відповідає» and `printer_lost` once; the address only inside the plant's private ranges, one card per address; «Додати мережевий принтер» on «Принтери»; a table may point at it; the plant's five USB printers untouched. Not built: `printer_appeared` for a network card, `^XGET,CONFIG` read back; the status command unverified on a machine | on dev | 03.10.2026 |
| Т-4 | The tablet's install: one Fully Kiosk settings file, one `install.md` (Device Owner by one `adb` command at the bench, the unlock once, the acceptance list); no MDM until twenty tablets. Built: `scripts/station-tablet/install.md` — no account before the device-owner command, battery protection, the on-screen keyboard kept with the scanner plugged in and the scanner's layout English (US), Fully's settings by purpose with the web profile never cleared, the box, the PC's kiosk unit off where it stays as the print host, nine acceptance lines; `docs/stations.md` «The table tablet («Т»)». **The settings file is exported from the first accepted tablet and committed then** (PINs blanked) — not written by hand before a tablet exists | on dev | 03.10.2026 |
| Т-5 | What leaves the table: the three mini-PCs become the И-2 warm standby, the USB print host and the spare; the monitors are not bought; the shopping list and the network docs rewritten. Written: `docs/stations.md` (the PCs' three jobs, the shopping list), `docs/network-100.md` (one drop per printer and per node, the tablet on Wi-Fi; the welding-bench test owed) | on dev | 03.10.2026 |
| Т-6 | The pilot (owner, 27.09.2026): soldering and welding stay on their mini-PCs, headless — bind by phone, scan through the PC as today; assembly gets **one tablet** in a locked box on the fixed tilt, the Combo scanner on its hub, the mini-PC as the print host only, the assembler seated by phone or table PIN, picking the battery and printing on the tablet; needs Т-2a and nothing else; two weeks, six measured numbers; buy list ≈ ₴16,700 with a Galaxy Tab A11+ 6/128 (гипотеза, prices of 27.09.2026) — owner-gated | planned (hardware) | 27.09.2026 |

## Batch У — the orders from Dnipro, the pick by order, the model after every scan (02.10.2026)

The owner's message of 02.10.2026: the Dnipro distributor sends orders and invoices and supplies the components, the plant builds and ships back, and today it all lives in Google Drive and Excel. Designed on Fable the same day and approved by the owner; У-0, the migration У-M, the partner's post У-1, the orders У-2 and the stock answer У-6 are on dev, nothing is on the plant. The verification pass of the same evening re-read the owner's request from the transcript: of his 22 ideas 15 stood and 7 were thin or changed — closed by У-0b, У-2b, У-2c and the reworded У-3, У-4, У-5. **The scan stays one, after the work** — the owner's question «before, after or twice» answered in the design: the article check moves to what the screen shows at the pick and after every scan. One migration at the tail of the chain (`e5b8c2f7a931_orders`, after `c6e2a9d4f871` — Т-M does not exist yet; harness `[44/45]`). Supersedes Ж-5. The design is the plan file's «Batch У».

| # | What | Status | Date |
|---|---|---|---|
| У-0 | The cabinet opens on «Стіл» whenever the person is seated (the comment of the hand-off decision reversed with the date); unbound → «Огляд»; the person's own tap wins afterwards | on dev | 02.10.2026 |
| У-0b | The table as the big button (the owner's second half of the same sentence, found by the verification pass of 02.10.2026): while seated, «Стіл · {table}» stands first in the strip, twice the width, filled in the accent; the other four tabs stay beside it; unbound, the strip is today's | on dev | 03.10.2026 |
| У-M | The migration `e5b8c2f7a931_orders`, one file for the post and the orders: `roles.is_external` (never on a builtin), `assign_external_posts` seeded to the programmer, the post «Менеджер замовлень» with its own rank-0 bundle (two rights, the one section «orders»), `production_orders` grown from the stub (`active` → `placed`), its items, corrections and files, the order index over the packs, `assembly_pick_mode` (`both`), a `warehouse_settings` row with the write-off by scan off, `material_transactions.order_id` / `unit_id`; adopts hand-made tables and words, counts every repair and every loss on the way down; harness 45/45 | on dev | 02.10.2026 |
| У-1 | The partner's post «Менеджер замовлень»: a rank-0 bundle marked `roles.is_external`, one panel section «Замовлення», password + Telegram from the internet; a new right `assign_external_posts` held by the programmer alone, checked at grant, card edits, registration and the bundle-rights edit; absent from every floor list, `/tv` and the roster sheet, listed last in HR «Люди» under «Зовнішні партнери»; lands on the panel at rank 0, no «Кабінет працівника», the panel asks only the reads his rights allow and opens no socket without `view_all_logs` | on dev | 02.10.2026 |
| У-2 | The order: number, customer, the customer's number, due date, items, revisions with «було → стало», invoices attached (PDF, images, Office; ≤ 5 MB, ≤ 10 an order, checked by bytes), cancel by the placer, «Відвантажено» by the plant; four Telegram kinds — placed, changed, shipped, cancelled — to the placers, the foremen and the plant (the stock-short and stock-covered kinds land with У-6); `docs/orders.md` | on dev | 02.10.2026 |
| У-2b | «Очікуйте — рахуємо комплектуючі й перевіряємо склад…» in the «Склад» section of the order form while the check runs (the owner's own word; today a spinner inside the button and the old hint), on both «Перевірити склад» and «Розмістити замовлення» | on dev | 03.10.2026 |
| У-2c | No price and no sum on the order — the plant builds from the customer's components and the invoice file is the money document. A price per item (integer kopecks, one nullable column) is ≈ 0,5 d the day the owner says the order must carry money | decided | 02.10.2026 |
| У-3 | The bar per order weighted by stage (холдер · зварено · спаяно · ВТК) with the ready count beside it; the ETA from **each article's own median time per stage** over the last 7 working days (the stage median while an article has fewer than 20 intervals, said on screen) and **the orders ahead of it in the queue** (due date first), the bottleneck stage named, «невідомо» until a stage is scanned; each item's standard minutes per stage on the order page; the xlsx export; productivity per person and stage for any period, and one person's own card across all trades (search by surname, by day, «Брак» made, xlsx). As built: «Хто робив» is shown to the plant (`VIEW_PRODUCTION`) and not to the partner; the person's card reads on `VIEW_ALL_LOGS`, the named-person rule of that router | on dev | 03.10.2026 |
| У-4 | The pick by order on the assembly station (both modes; «orders only» when the owner says); the confirmation card — the model turning, and **tick-fields the assembler checks with his hands**: the cell code on the table, the holder's S×P count, «виріб на вигляд як модель» — «Друкувати N етикеток» unlocks when all are ticked; the card opens from «За виробом» too; `battery_units.order_id` written at last; after every scan the model and the serial on the station page, «Перший виріб партії: звірте з моделлю» on a run's first pack, a band when the article differs from the previous scan, the same card on the phone's «Стіл» by a 10-s poll | on dev | 03.10.2026 |
| У-5 | The norm as a clock for **everybody who scans**: new assembly and ВТК norms on the battery card (two nullable columns, added to `e5b8c2f7a931` in place while unshipped) beside welding and soldering; «до норми ≈ 1 год 05 хв за вашим темпом — ≈ о 16:40»; the day in segments by article («08:05–14:30 · 3S4P × 60 · 0,40 норми»); «понад норму N шт · премія ≈ ₴X — показ, не нарахування» from the per-article rates already on the cards. Packers and feeders have no coefficient — nothing is scanned there | on dev | 03.10.2026 |
| У-6 | The components: the totals from the battery's BOM (balance wires, power wires, metres of nickel strip), the stock answer at placement — green, or red in units and metres, placeable anyway («Розмістити попри нестачу»); reserved by other orders; «Довеземо до» on the order and an arrival booked to the order («До замовлення» on «Склад») turns it green; `order_stock_short` / `order_stock_ok`; also fixed: buttons inside the order form submitted it (`Button` sets no type); `docs/orders.md` | on dev | 02.10.2026 |
| У-7 | The write-off by the assembly scan behind a «Склад» switch, off until an inventory count; the foreman's book stops spending while it is on, a short shelf never aborts a scan | on dev | 03.10.2026 |

## Batch И — infrastructure

| Item | What | Status | Date |
|---|---|---|---|
| И-1 | «Система» tab (programmer-only), kiosk-password card moves there | planned | |
| И-2 | Warm local standby + failover runbook + guided DB export/import + cloud checklist | planned | |
| И-3 | Bluetooth speakers: host bt-agent, hardened pairing, sink routing | planned | |
| И-4 | Instructions KB — moved into З as З-11 (11.09.2026); this row stays so the inventory's K8 still resolves | deferred | 11.09.2026 |
| И-5 | Vaultwarden + offboarding checklist engine | planned | |
| И-6 | Personnel distribution canvas (rank-6 only) | planned | |
| И-7 | Drive uploads leave the personal OAuth token for a service account + Shared Drive: a key rotated in IAM instead of a refresh token that never expires, cannot be scoped below full `drive`, and dies silently when the account's password or 2FA changes. Rotating the token (M2-17-2) buys time; this removes the class | planned | |
| И-8 | Three Postgres roles instead of the image's superuser (M2-20's one HIGH gap): `app` (DML only — no CREATE, DROP or `COPY … TO PROGRAM`) for the API and the bot, `migrate` (schema owner) for the alembic step at container start, `backup` (read only) for `pg_dump`; a second DSN in `.env` (recreates db, backend and bot — the base is down ≈ 13 s); the roles from an idempotent SQL script run once by hand, rehearsed on the plant dump; `\du` on the plant read first to confirm the premise | planned | 27.09.2026 |

## Cross-cutting

| Item | What | Status | Date |
|---|---|---|---|
| M2 | Full site audit (security scan, code review, Lighthouse mobile/SEO) — after Е, re-run before И ships | in progress | 03.09.2026 |
| M2-1 | Audit fix: real robots.txt (Disallow all — internal ERP must not be indexed) | deployed | 04.09.2026 |
| M2-2 | Audit fix: print-agent URL moved to env (`PRINT_AGENT_URL`, default unchanged) | deployed | 04.09.2026 |
| M2-3 | Code review of dev vs main: 23 findings confirmed, 1 refuted — the fixes are M2-4…M2-10 | deployed | 04.09.2026 |
| M2-4 | Audit fix: a card owed wages cannot be hard-deleted, and the confirm text says what the delete really does | deployed | 04.09.2026 |
| M2-5 | Audit fix: the per-worker journal splits a card save by audience, so pay-gated facts stop reaching foremen | deployed | 04.09.2026 |
| M2-6 | Audit fix: person-typed text escaped in every HTML Telegram message (18 sites, 8 files) | deployed | 04.09.2026 |
| M2-7 | Audit fix: Migration A stops repricing historic days, keeps `label_uk` on downgrade, repoints `chosen_spec` | deployed | 04.09.2026 |
| M2-8 | Audit fix: the cabinet uses Kyiv's day, repeats the server's refusal, and can dispute a day with no row | deployed | 04.09.2026 |
| M2-9 | Audit fix: the ask limit is keyed to the person, not to the plant's one NAT address; disputes bounded by the employment start | deployed | 04.09.2026 |
| M2-10 | Audit fix: Ukrainian counts agree with their number (`core/plural.py`) | deployed | 04.09.2026 |
| M2-11 | Security scan (Opus, 13 components, two adversarial voters per finding): 30 confirmed, 11 refuted — 6 of the 30 were already closed by M2-4…M2-10 | deployed | 04.09.2026 |
| M2-12 | Scan fix: the offline replay honours the roster for attendance **and** output — either could be written for any worker id | deployed | 04.09.2026 |
| M2-13 | Scan fix: the uncropped photo source goes through the rank ladder its three siblings enforce | deployed | 04.09.2026 |
| M2-14 | Scan fix: `/print/mobile`, `/print/battery`, `/print/trainee` carry the shared `label_print` rate limit | deployed | 04.09.2026 |
| M2-15 | Scan fix: photo upload refuses a decompression bomb by pixel count instead of exhausting memory | deployed | 04.09.2026 |
| M2-16 | Scan fix: Sentry no longer captures exception frame locals — the backup passphrase and PGPASSWORD were leaving with every backup failure | deployed | 04.09.2026 |
| M2-17-1 | Scan fix: CI and pre-commit refuse a commit carrying a credential file — the guard that stops the next one | deployed | 05.09.2026 |
| M2-17-2 | Scan finding — **owner decision, owner-run**: the Google Drive refresh token and the service-account key are still in git history (private repo, files since gitignored). Rotating them is a production action; the runbook is now written — «Rotating the Google Drive credentials» in `docs/backups.md`, with `scripts/rotate_gdrive_token.py` as its step 3, which proves a new token on a real Drive call before anything is swapped. `credentials.json` stopped being deployed to the plant (05.09.2026): nothing there reads it. **`BACKUP_ENCRYPTION_KEY` is not rotated** — it was never in a git tree, and changing it makes every dump on Drive unopenable. **Done 05.09.2026**, all eight runbook steps: new client `prometheya-drive-2026-09`, `GDRIVE_TOKEN_JSON` replaced, deployed, the real backup job proven twice on the plant (40 tables / 7848 rows restored from the ciphertext) — once before revoking the old client and once after | deployed | 05.09.2026 |
| M2-18 | Scan fix (scheme D): the first password lives in a bounded window. `workers.first_password_open_until`, stamped by the four events that leave an account passwordless and cleared when it is used; outside it `/auth/identify` answers as it answers a stranger. `POST /admin/worker/{id}/reopen-first-password` (ASSIGN_ROLES) opens another hour. `set-first-password` stops handing back the Telegram binding link | deployed | 05.09.2026 |
| M2-19-1 | Scan fix: HR cannot promote a card she has just minted — an upward grant needs an appointee who already holds a credential and a bound Telegram | deployed | 05.09.2026 |
| M2-19-2 | Scan fix: every payroll number reaches the bot's password step with one prompt, a `real` flag decides silently, and the empty path spends what bcrypt spends. The lockout is charged to the chat, and to the account only from the chat that owns it — so a stranger can no longer hold a manager out. **The bot stops saying «Акаунт заблоковано на 15 хвилин»** | deployed | 05.09.2026 |
| M2-19-3 | Scan fix: `/foreman/auth-status` becomes a POST — it burns a session and mints a cookie. GET answered for one release, until the wall tablets take the new bundle | deployed | 05.09.2026 |
| M2-19-4 | Scan fix: the kiosk question is asked per action, so a rotated password reaches sockets that are already open; a cookie minted against the old password no longer names a tablet, so it can no longer take delivery of somebody else's unlock. Frame size (1009), frames per minute (1008) and open sockets — global and per address (1013, before `accept()`) — are capped in-process, with `--ws-max-size 262144` on uvicorn above them | deployed | 05.09.2026 |
| M2-19-5 | Scan fix: contacts leave the foreman's «Працівники» sheet — the two columns follow EXPORT_SALARY, the route stays on DOWNLOAD_EXCEL | deployed | 05.09.2026 |
| M2-19-6 | Scan fix: a path that merely exists is no longer a printer — `is_char_device()` decides in `send_to_hardware` and in `probe_printer`, `NotAPrinterDeviceError` (an `OSError`, never a `FileNotFoundError`) carries it, and the card mistake gets its own message instead of sending somebody to the machine for the cable. Layer C not shipped: it needs a look at the live rows | deployed | 05.09.2026 |
| M2-19-7 | Scan fix: `- /dev:/dev:ro`, so the container can no longer create, delete or repoint anything in the host's `/dev` — the three godex symlinks it depends on included; writing a character device is not a filesystem write, so printing is untouched. `c 116:* rmw` (ALSA) leaves `device_cgroup_rules`: it was a hedge, and the `bot` service plays announcements with no device access at all. **Owner: a test print on all three machines after the deploy — done 05.09.2026, all three printed correctly** | deployed | 05.09.2026 |
| M2-19-8 | Scan fix: all three doors into an appeal — the deep link, the button, the broadcast — ask `_brigade_leader` for SUBMIT_REPORTS; «Невідомий бригадир» is gone | deployed | 05.09.2026 |
| M2-20 | Vibe-code attack census (owner, 27.09.2026): the four classes of his first list and the eighteen items of his slides checked against the code by four read-only passes and a web survey of the 2025–2026 incidents. None of the five attacks that broke vibe-coded apps (a secret in the tree, a route without a right, another person's object by id, SQLi / XSS, an invented package) is present; 298 routes, 280 behind a gate, 18 public by design. One HIGH gap (И-8), six MEDIUM, seven LOW — the rows below; the whole map in `docs/security-checklist.md` | verified | 27.09.2026 |
| M2-20a | `tests/test_route_gates.py`: every route carries a known gate dependency or stands in the checklist's allowlist of 18 — a new route without a right fails CI; the walk reads the resolved dependency tree through included routers (320 method-path pairs on 03.10.2026, 301 gated, 19 public) | on dev | 03.10.2026 |
| M2-20b | nginx: security headers `always` on both vhosts (today only `/api/*` gets them, from middleware), `Permissions-Policy` with `camera=(self)`, `server_tokens off`, dotfiles → 404, `sourcemap: 'hidden'` so no map ships to the docroot; the CSP untouched. Built: the four headers with `always` on both servers and every answer (the backend's copies hidden at the proxy, so none is sent twice), `server_tokens off`, dotfiles → 404 with the ACME block `^~`, the maps built `hidden` and deleted from the image; the CSP untouched; checked against `nginx:stable-alpine` 1.30.4 with a stub backend; `tests/test_nginx_hardening.py` | on dev | 03.10.2026 |
| M2-20c | Formula injection: the xlsx exports stop turning a cell that starts with `=` into a live formula (`strings_to_formulas` / `strings_to_urls` off at the four writers), pinned by a test that reads `=HYPERLINK(…)` back as text — five builders, one `SAFE_STRINGS` in `excel_service` | on dev | 03.10.2026 |
| M2-20d | Log injection: one logging filter renders `\r` / `\n` inside a message visibly, so person-typed text (printer labels, an agent's hostname) cannot forge a log line; the five modules that logged under `__name__` (outside «prometheya», so nothing reached `app.log`) moved under it | on dev | 03.10.2026 |
| M2-20e | An `Origin` check on every write and the `/ws` handshake («Запит прийшов з чужого сайту»), CORS methods and headers narrowed to the used set; SameSite lax already holds, this is the second layer — `core/origin.py`, `tests/test_origin_check.py` | on dev | 03.10.2026 |
| M2-20f | `security_admin_change` (important, rank ≥ 5, not mutable): a Telegram line and a «Безпека» journal row on every new power — a rank ≥ 4 account, a grant of `MANAGE_SYSTEM` / `MANAGE_DEVICES` / `DELETE_ACTION_LOGS` / `VIEW_AS_OTHER` / `ERASE_LABELS` / `ASSIGN_EXTERNAL_POSTS`, a kiosk-password change, a `view_as_other` session, somebody else's password changed or reset. Built as a minute census (`services/power_watch.py`, the pulse) rather than a hook per writer, so a change made around the panel is caught and named as such; the acts are told by their writers | on dev | 03.10.2026 |
| M2-20g | `docs/incident-runbook.md` (isolate → revoke → restore → notify for the server, a laptop with the key, a management phone, ransomware at 03:00; who holds which credential, never a value) and `docs/secrets-rotation.md` (per secret: where it lives, what breaks, the order; `BACKUP_ENCRYPTION_KEY` never rotated without a re-encryption plan). Written: the database password goes `ALTER ROLE` first because `POSTGRES_PASSWORD` applies only to a new volume; a leaked bot token is revoked at once, not in a window; a rotated JWT key means every tablet and station is unlocked again; the holders table has six rows for the owner to fill in | on dev | 03.10.2026 |
| M2-20i | Containers: a non-root `USER` in both Dockerfiles (the backend in group `lp` — the server-room Godex test-printed on the bench before the window; the host `/dev` mount and `device_fallback` untouched), certbot pinned to the tag the plant runs, healthchecks, memory limits. Its own 06:30 window | planned | 27.09.2026 |
| M2-20j | `limit_req` on `/api/` in nginx, sized from the access log's peak minute — the whole plant arrives as one address through the hairpin; a CDN not now (it rewrites the source addresses the LAN gates read). Built in **dry run**: the zone `api_per_address` (30 r/s, burst 300, 429) on `/api/` and the upload location of the 443 server; nginx logs what it would refuse and refuses nothing until the busiest minute is read from the access log (`docs/auth.md`, «The flood guard») — 600 parallel requests in the check: 600 × 200, 288 dry-run lines | on dev | 03.10.2026 |
| M2-20k | Management passwords (the `password_2fa_roles()` bundles): minimum 8 at the next change, no forced reset; the station PIN stays 4–6. Built: `MIN_PASSWORD_LENGTH = 8` and `password_too_short` in `core/passwords.py`, read by the first password (before the ticket is spent), the own change and a manager's change; the request models keep `min_length=1` so the refusal is the sentence, not a 422; the login path never reads it — no forced reset; the screens share the server's sentence (`passwordRules.ts`) | on dev | 03.10.2026 |
| M2-20l | `test_sql_surface.py` covers `Backend/alembic/`: f-string SQL in a migration interpolates UPPER_CASE constants only (`_quoted(NAME)`, `", ".join(NAME)`), the 29 files written before the rule listed and kept honest both ways; `/docs`, `/redoc` and `/openapi.json` off when `APP_ENV=production` (`main.schema_pages`) | on dev | 03.10.2026 |
| M2-20m | A rule in `docs/testing.md`: `actions/*` stay on tags (GitHub-owned, 11 sites), any third-party action is pinned by SHA (none today); held by `tests/test_workflow_actions.py` | on dev | 03.10.2026 |
| M2-20n | **Owner:** a fine-grained token for this repository only (`contents: write`, `actions: read`, `workflows: write`) in Git Credential Manager instead of the broad OAuth token | planned | 27.09.2026 |
| M3 | This document | deployed | 04.09.2026 |
| ДФ-1 | The programmer's own «Моя явка сьогодні» disappeared after the foreman panel was opened and closed (owner, 02.10.2026). Cause: opening the panel is a GET that put the self-marked closed shift back to a draft and prefilled the whole roster at 9 h — the board, the export and the merge read closed shifts only. Fix: a look never changes a shift; a crew after a self-mark comes through «Відкрити зміну для бригади»; the cabinet card says when a mark sits in a draft. On the plant four drafts of the programmer hold his own mark (no line-paid person affected); their repair is the owner's, after the deploy — `scripts/repair_self_marked_drafts.py` (dry run by default, `--apply` writes; refuses any shift not of that shape; landed 03.10.2026) | on dev | 03.10.2026 |
