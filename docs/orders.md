# Orders («Замовлення»)

The orders from Dnipro: the customer sends the components, the plant builds the
packs and ships them back. Until October 2026 an order lived in Google Drive and
Excel; from Batch У it lives here. Designed 02.10.2026 («Batch У» in the plan);
this file describes what is built and grows with each item.

| item | what | state |
|---|---|---|
| У-M | the migration: the orders' rows, the partner's post | deployed 03.10.2026 |
| У-1 | «Менеджер замовлень» — the partner's post and panel | deployed 03.10.2026 |
| У-2 | the order: placed, corrected, shipped, cancelled; the files; the word to everyone | deployed 03.10.2026 |
| У-6 | the components: totals from the bill of material, the stock answer, «Довеземо до», arrivals booked to an order | deployed 03.10.2026 |
| У-3 (+У-3a, У-3b) | the bar by stage, the date by each article's tempo and the queue, the export, productivity per person × stage | deployed 03.10.2026 |
| У-4 (+У-4a) | the pick by order at assembly, the confirmation card with ticks, the model after every scan | deployed 03.10.2026 |
| У-8 | the print by an order stops at its quantity: the mint refuses a run over what is left, the table says whom to ask and leads to the plant's current product | on dev 16.11.2026 |
| У-5 (+У-5a) | the norm as a clock for everybody who scans: what is left, the hour, the day in segments; the assembly and ВТК norms | deployed 03.10.2026 |
| У-5b | the norm only at welding and soldering: the assembly and ВТК norms removed (migration `157880891d9a`) | on dev 13.11.2026 |
| У-7 | the write-off by the assembly scan, behind a «Склад» switch (off until the owner switches it on after a stocktake) | deployed 03.10.2026 |
| ЗВ-1 | shipments by the truck: a count per article capped by the shelf, the order closes itself, a void reopens it (migration `c7e2a9f4b318`) | on dev 15.11.2026 |
| ЗВ-6 | a truck is a row: its number in the order, its waybill number and up to three scans (migration `f2b7d9c4a518`) | on dev 07.12.2026 |
| ЗВ-16 | the register's «Додати ТТН» takes the number, files or both in one form; 10 MiB a file; a scan is taken off with its reason, never deleted (migration `c3e8f1a6b924`) | on dev 17.12.2026 |
| У-9b | the server side of the new order form (P-167): the draft's date, place and pushed-late orders on the check, the clean term, one press one order (migration `b4e8a2d6c915`), the customers, a refusal's field | on dev 25.11.2026 |
| У-2c | money on the order — a price per item and a total | not built: the owner's word; needs a new migration after `b7e3d9a2c614` (`e5b8c2f7a931` is on the plant, so it cannot be amended in place) |

## The rows

`production_orders` — the stub of 2025 extended in place.

- `order_number` = `ORD-{id:05d}`, set right after the insert. The screens say
  «№ {id}» (short enough to say over the phone); the stored number is for the
  export, where a column of bare numbers would read as quantities.
- `customer` (≤ 120, required), `external_number` (≤ 40, the customer's own
  number), `due_date`, `note` (≤ 1000).
- `status` ∈ `placed`, `shipped`, `cancelled`. «Done» is derived, never stored.
- `placed_by_*`, `shipped_*`, `cancelled_*` with `cancel_reason` (≤ 300).

`production_order_items` — one row per article: `quantity` 1…100 000, unique
`(order_id, battery_id)`. **There is no done-counter.** Made and ready are read
from `battery_units` by `order_id` at the moment of the request, so the number
on the screen is the scan log and nobody types it.

- **made** («live») — every unit of the order's article except `discarded`,
  `scrapped` and `defect` (`order_made.LIVE_EXCLUDED`, the one definition; it
  lives apart from `order_reads` so the mint in `production_service` can read
  it too). This is the floor a correction cannot go below, and since «У-8» the
  ceiling a run by order cannot print past (below).
- **ready** — through ВТК (`current_stage = ready`) on the full route. Since «ЗВ-0a» (13.11.2026) a pack is ready for its order when its stage rank reaches the last ticked stage of «Етапи зі сканером» (`core/route.Route.done`: printed 0, assembled 1, welded 2, soldered 3, ready 4, packed 5 since «ЗВ-3») — with assembly alone ticked, every assembled, welded, soldered or ready pack counts. **Since «ЗВ-5» (06.12.2026) the ticks are the order's own** (below, «The scan stages are the order's own»): every order, shipped ones too, is read by its five columns through `services/order_route.order_route`; `shipped_stage` stays a stamp written at the close (the journal's sentence, the export) and nothing that decides reads it.

**The scan stages are the order's own («ЗВ-5», plan P-183, owner 06.12.2026).**
Two customers want two routes — one wants every pack through «ВТК», another
takes them after «Збірка» — so the ticks left the plant's one row
(`production_settings.scan_*`) and sit on each order:
`production_orders.scan_assembly | scan_welding | scan_soldering | scan_testing |
scan_packing`, boolean NOT NULL, CHECK `ck_production_orders_route_not_empty`
(at least one; «Позначте хоча б один етап зі сканером» in `CONSTRAINT_MESSAGES`
and as the service's own refusal with `where: {field: 'route'}`). A new order
takes the four work stages, «Пакування» not (the column defaults); a body
without `route` — an older tab — gets them too. The migration
(`b8f4d2e6a917`) repaired, then constrained: an order placed or cancelled took
the plant's ticks of that moment, a shipped one every stage up to its
`shipped_stage` (`Route.through`, NULL is «ВТК»), a NULL tick its default and
an all-false row the plant's ticks — each counted in its `[MIGRATION]` line.

- **Everything `Route` decided follows the order**: readiness, the shelf, a
  truck's cap and its refusal sentence, the close stage, the bar with its rows
  and the percent, the date (below). `services/order_route.py` is the one
  mapping — `order_route(order)`, `route_values(route)` (the five columns to
  write) and `unit_route(db, unit)`.
- **The table asks the pack's order** (`record_scan`, `record_test_result`,
  `_floor_defect`): `unit_route` reads the five booleans of `unit.order_id` by
  primary key inside the scan's transaction, so one table can scan packs of two
  orders one after the other and judge each by its own. A pack printed without
  an order follows the whole line (`FULL_ROUTE`: «Збірка → Зварювання → Паяння
  → ВТК», packing not required) — the line as it was before 13.11.2026. The
  refusal sentences keep their words.
- **Where they are set: the order's form** (`orders/form/ScanStages.tsx`, one
  block for «Нове замовлення» and «Виправити», and for «Продовжити» when «ЗВ-7»
  opens the same form): five ticks in the line's order, then from the ticks as
  they stand «Виріб готовий до відправки після етапу «{last}».», «Без позначки:
  {the unticked work stages}. Сканувати там можна, але це не обов'язково.» (an
  unticked «Пакування» is never listed) and, with the warning mark and in words,
  «Без «ВТК» вироби поїдуть без перевірки.». The last remaining tick is disabled
  with the title «Потрібен хоча б один етап». The ticks ride in the plant's
  question (`POST /orders/check` gains `route`), so the draft's date redraws
  when a tick moves — asked at once, not after the typing pause. A draft keeps
  them; «Повторити замовлення» starts on the four work stages like any new
  order.
- **A change of ticks is a correction** (`MANAGE_ORDERS`, no confirm window — a
  tick is put back as easily): one revision change `{field: "route", old, new}`
  (the ticked kinds), worded by `change_line` as «етапи: Збірка · Зварювання ·
  Паяння · ВТК → Збірка · ВТК», and the journal and the Telegram correction
  carry it as any other field. A correction without `route` keeps the ticks; the
  same ticks again are «Нічого не змінено». After trucks left, a longer route
  makes fewer packs ready than sent and the shelf reads 0, never negative; a
  truck is still `APPROVE_ORDERS`.
- **The plant card is gone, and so is everything it left behind.** `ScanRouteCard`
  left «Виробництво → Столи» with «ЗВ-5»; for one release a muted line stood
  there, `PUT /production/route` answered 410, `GET /production/settings` kept
  `route`, `ready_stage` and `orders_in_work` filled with the whole line, and
  `production_settings.scan_*` stayed so the deploy's rollback could run the
  old image on the new schema. «ЗВ-5c» (10.12.2026, `c3f8a1d6e924`) removed all
  four: the columns and `ck_production_settings_route_not_empty` are dropped,
  the three keys are gone from the settings answer, `PUT /production/route` no
  longer exists (404), and «Столи» carries no line about it. Its downgrade
  re-adds the five columns as the whole line (NOT NULL, the old defaults) and
  the CHECK, so a rollback image still starts.

`tests/test_order_route.py`, `tests/test_scan_route.py`, `ScanStages.test.tsx`,
`OrderForm.test.tsx` («the scan stages of the order»).

`production_order_revisions` — revision 0 is the placement; every correction
adds one with `changes` (`[{field, battery_id?, old, new}]`) and an optional
`note`. The words («3S4P: 1000 → 1500 шт», «термін: 20.10.2026 → 25.10.2026»)
are composed on the server (`order_reads.change_line`) and shared by the panel
and Telegram, so the two cannot say it differently.

`production_order_files`: `invoice` or `other`, ≤ 10 MiB (5 until «ЗВ-16»), ≤ 10 an order, kept
as bytea like `catalog_media` (the nightly dump carries them; the weight is in
`docs/backups.md`).

## The rules

| act | who | refused when |
|---|---|---|
| place | `MANAGE_ORDERS` | no customer; no item; > 50 items; a duplicate article; a quantity outside 1…100 000; a due date in the past; an article that does not exist; the shelf is short and `acknowledge_short` is not set (409) |
| «Довеземо до» | `MANAGE_ORDERS` | the order is not in work; the date is in the past; the note is over 300 |
| correct | `MANAGE_ORDERS` | cancelled; a quantity below what was sent («ЗВ-1») or what is made; removing an article that has made packs or any shipment row; nothing changed. On a shipped order it is the continue («ЗВ-7»): refused when nothing more is owed or a past term is kept |
| cancel | the placer while nothing is made; `APPROVE_ORDERS` any time | no reason; shipped or cancelled |
| ship («Відвантажено», kept for an old tab since «ЗВ-1») | `APPROVE_ORDERS` | any article with `ready < quantity` — the sentence names the article and the count; on a short route — the order's own («ЗВ-5») — it names the stage, «… — відвантажити можна після етапу «{stage}» решти». The shipment stores `shipped_stage` (CHECK `ck_production_orders_shipped_stage`) and its journal line adds «, готовність за етапом «{stage}»» when it is not ВТК |
| attach a file | `MANAGE_ORDERS` | cancelled; over 10 MiB («Файл більший за 10 МБ. Зменшіть його або зробіть PDF.»); empty; not PDF / PNG / JPEG / xlsx / docx by its bytes; the eleventh |
| delete a file | `MANAGE_ORDERS` | the order is not in work — a shipped order keeps its papers |

Every refusal is a Ukrainian sentence from `order_service`; the panel draws it
in place and keeps no copy of the rule. Since «У-9b» (P-167 D10) a refusal about
one field or one line of the form says where it stands, beside `detail`:
`where: {field: 'customer' | 'external_number' | 'due_date' | 'note' | 'items',
battery_id?}` (`order_service.where`, carried by `DomainError(extra=…)`). Placing,
correcting and the check carry it — the customer's two sentences, the number,
the note, the term, and on `items` the empty or oversized order and, with the
line's `battery_id`, a duplicate, a quantity out of range, a card that is gone,
and a correction below what is made or sent. A refusal about the whole order
(«Нічого не змінено», a short shelf, a cancelled order) names no field and
stands above the press. The words do not change: one wording, two
places it can stand.

**One press, one order** («У-9b», P-167 D7). The form mints a UUID when it
opens and `POST /orders` carries it as `client_token` (≤ 36). The row goes in
by `INSERT … ON CONFLICT DO NOTHING` on `uq_production_orders_client_token`,
then the read: the same token from the same placer returns the FIRST order —
200, the same body, no second row, journal line or Telegram notice, whatever
the shelf says by now (the token is read before anything is checked again); a
token another placer holds is 409 «Це замовлення вже розміщено — оновіть
список». A body without a token places as it always did. A Redis key for a day
was the alternative and forgets on a restart; the order is a document, so the
guard is one nullable column.

**The customers** — `GET /orders/customers` (`MANAGE_ORDERS`, the read limit):
the distinct customers of the orders not cancelled, newest first by their
newest order, at most 20 (`order_reads.customers`) — the suggestions under
«Замовник», so a typo does not become a second customer. What a viewer may press arrives with the
order as `acts` (`may_edit`, `may_cancel`, `may_ship`, `ship_refusal`, and since
«ЗВ-1» `may_send`, `send_refusal`, `may_void`, since «ЗВ-7» `may_continue`), so a
greyed act says why beside it.
The trucks and their rules: «Shipments by the truck» below.

Writes lock the order row (`SELECT … FOR UPDATE`), so two corrections cannot
both read revision N and both write N + 1.

## Shipments by the truck («ЗВ-1», 15.11.2026)

The plant ships an order in parts: a truck takes what is on the shelf, the next
one the rest. Approved by the owner on the pictures of 12.11.2026.

What a truck takes leaves «Зараз на ділянках» by a presumption, since no pack is
named on it (P-221): `docs/stations.md` «Without what left on a truck».

`production_order_shipments` (`c7e2a9f4b318`) — one row per article per truck:
`item_id`, `quantity` 1…100 000, `shipped_at`, `shipped_by_*`, `note` (≤ 300),
and a void — `voided_at`, `voided_by_*`, `void_reason` (≤ 300, required with the
void, CHECK `ck_production_order_shipments_void`). Nothing is deleted: a voided
row stays and says who voided it and why. **The item belongs to its order in the
schema**: a composite foreign key `(item_id, order_id)` → `production_order_items
(id, order_id)` (`fk_production_order_shipments_item`, over the unique key
`uq_production_order_items_id_order`), so no row can name another order's line.
The key is NO ACTION: an order's delete cascades through both tables, while
removing an article that has shipments is refused (the correction says it first).
The migration carries every order already shipped as one row per article at its
full quantity, its `shipped_at` and its shipper, so the numbers below read the
same before and after.

**Derived, never stored** (`order_reads.shelf`), per article and summed per order:

- `shipped` — Σ the live (not voided) rows;
- `on_shelf` — `max(0, ready − shipped)`: a route that grew after a truck left
  makes fewer packs ready than sent, and the shelf then reads 0, never negative
  (P-106a);
- `remaining` — `quantity − shipped`, never below 0;
- `sendable` — `min(on_shelf, remaining)`, what the form prefills.

`ready` is the last ticked stage of the order's «Етапи зі сканером» (ЗВ-0a;
the order's own since «ЗВ-5»), so «on the shelf» follows the route. With «Пакування» ticked («ЗВ-3») that stage is
`packed`: a truck is capped by the packed packs, the refusal ends «спершу скани
на етапі «Пакування»», and the order that closes records `shipped_stage =
packed`. Unticked, a truck is capped by «ВТК» as before and the packed count is
only shown. The percent and the bar's geometry are production and
do not move when a truck leaves; the bar carries `shipped` (capped at `done`) and
the page draws it as the far-left part of done (below).

| act | who | refused when |
|---|---|---|
| send a truck (`POST /orders/{id}/shipments`, `{lines: [{item_id, quantity}], note?}`) | `APPROVE_ORDERS` | the order is shipped or cancelled; no line; > 50 lines; an article twice; an `item_id` not of this order; a quantity outside 1…100 000; a quantity above what is owed (409, «{article}: замовлено X, відправлено Y — більше Z відправити не можна»); a quantity above the shelf (409, «{article}: готових R, відправлено S — ще N можна відправити, M ні; спершу скани …», «на полиці нічого» when N is 0); the note over 300 |
| void a row (`POST /orders/{id}/shipments/{sid}/void`, `{reason}`) | `APPROVE_ORDERS` | no reason, or over 300; the order is cancelled; the row is not of this order; the row is already voided («Цю відправку вже скасовано — {хто}, {дата}») |

Both run under `_locked_order`, so two trucks cannot both read the same shelf.
A truck writes one journal line «Замовлення» per act — «Замовлення № N
(customer): відправлено 3 × A (залишилось 2), …; примітка: …» — and one Telegram
`order_shipped` per truck: the header, «Відправив(ла)», a line per article
«{їхній номер або № N}: {article} — відправлено n, залишилось r», the note.

**Closing and reopening.** When the last truck leaves `remaining` at 0 on every
article, the same act closes the order: status `shipped`, `shipped_at`/`by` of
that truck, `shipped_stage` = `Route.last`, and the journal and Telegram add
«усе відправлено — замовлення закрито». A void that leaves anything owed on a
shipped order reopens it (`placed`, the `shipped_*` fields cleared, «замовлення
знову в роботі» in the journal). A void is told to the same `order_shipped`
group that saw the truck, so the chat keeps no number that no longer exists:
«Скасовано відправку за замовленням {№ N}» (customer), «Скасував(ла): {хто}»,
«{їхній номер або № N}: {article} — скасовано n від {дата}, залишилось r»
(r counts the live rows after the void), «Причина: …», and «Замовлення знову в
роботі» only when it reopened. A refused void (no reason, already voided, not
found, a cancelled order) tells nobody.

**The correction.** A quantity may not go below what was sent: «{article}: не
нижче відправленого: N» (checked before the made floor). An article with any
shipment row, voided ones included, cannot be removed. A short order is closed by
correcting its quantities down to what was sent: when every article is then
fully sent, the correction closes the order at `Route.last` and says «усе
замовлене відправлено — замовлення закрито».

**The old «Відвантажено».** `POST /orders/{id}/ship` stays for an old tab: the
same `ready < quantity` refusal, then one row per article for what is owed and
the close — the same journal line and Telegram as before.

**What a viewer may press.** `acts` gains `may_send` (in work, `APPROVE_ORDERS`,
something sendable), `send_refusal` (why nothing can leave: «На полиці немає
готових виробів для відправки — спершу скани …») and `may_void`. The panel
shows the old whole-order button only for an older server that sends no
`may_send`.

**The page.** «Відправки» under the order's card: «Відправлено N з M ·
залишилось K», then «Нова відправка» (holders) or the refusal, then every row,
newest first — date · who · article × count · note, a voided row struck through
with «Скасовано {date} · {who}: {reason}». The form: a row per article with «на
полиці N» (and «залишилось відправити R» when fewer are owed), a number field
prefilled with `sendable` and capped at it, a note, «Відправити»; a line at 0 is
left out, and a refused truck keeps the form as typed with the server's sentence
under it. «Скасувати» on a row takes the reason in place and asks with it in the
confirm. Everyone else, the partner included, reads the rows only. The list row
says «Відправлено N · Залишилось K» once a truck has left; the xlsx gains
«Відправлено» and «Залишилось» after «Пройшло ВТК». On the bar (P-99 §6) the
sent packs are a neutral segment (`bg-ink-subtle`, never a stage hue) at the far
left of done, with the row «Відправлено N — на полиці M» under the stage rows;
the bar never carries more than six parts (sent, done, three boundaries, idle).

## A truck is a row, and it carries its waybill («ЗВ-6», 07.12.2026)

Plan P-183 T1–T7. Until «ЗВ-6» a truck was only the rows one press wrote alike;
the waybill («ТТН») had nowhere to live but the note.

**The row.** `production_order_trucks` (`f2b7d9c4a518`): `order_id` (CASCADE,
`fk_production_order_trucks_order`), `number` smallint ≥ 1
(`ck_production_order_trucks_number`, unique per order
`uq_production_order_trucks_order_number`, never reused — a voided truck keeps
its number and the next one takes max + 1, counted under `_locked_order`),
`sent_at`, `waybill_number` varchar(40) NULL — never blank when set
(`ck_production_order_trucks_waybill`) — `waybill_by_name`, `waybill_at`, and the
unique `(id, order_id)` (`uq_production_order_trucks_id_order`) the two composite
keys below point at. `production_order_shipments.truck_id` is NOT NULL with the
key `(truck_id, order_id)` → the truck's `(id, order_id)`
(`fk_production_order_shipments_truck`), so a row cannot ride another order's
truck. The rows keep `shipped_at`, the sender and the note; the truck reads its
sender and note from them. Every act that writes shipment rows makes its truck:
«Відправити», and the old `POST /orders/{id}/ship`.

**The migration** makes one truck per distinct `(order_id, shipped_at,
shipped_by_id, coalesce(note, ''))` of the rows already written, numbered per
order by `shipped_at` then the lowest row id, links the rows (the sender
compared `IS NOT DISTINCT FROM`, so a NULL sender still finds its truck), then
sets NOT NULL. A `truck_id` naming no truck of its order is cleared first and
counted; the harness proves it on a filled database with voided rows (stage
[81/82], `docs/database.md`).

**The waybill is optional at sending and visible while missing** (T2). The send
body gains `waybill_number` (≤ 40 after the trim, «Номер ТТН — до 40 символів»;
blank is none). `order_service.WAYBILL_REQUIRED` is false; set true, a send
without a number is refused with `WAYBILL_MISSING` — the one line that turns
the visible debt into a refusal if the owner says so. A live truck with neither
a number nor a scan is a debt: `order_detail.without_waybill` counts them and
the block's head line gains « · без ТТН: {n}» while n > 0; a fully voided truck
is no debt.

**The scans** (T3). `production_order_files.truck_id` NULL-able with the key
`(truck_id, order_id)` → the truck (`fk_production_order_files_truck`); the kind
gains `waybill`, and CHECK `ck_production_order_files_waybill_truck` holds
`(kind = 'waybill') = (truck_id IS NOT NULL)`. At most three a truck
(`TRUCK_FILES_MAX`, «До однієї відправки можна додати не більше трьох файлів
ТТН»), 10 MiB each since «ЗВ-16», the same `sniff` allowlist; they do not count in the order's
ten and never appear in the order's own «Файли» (`order_detail.files` holds
only `truck_id IS NULL`; the order-file routes cannot reach a scan by its id).
Attached at sending or any time later while the order is not cancelled;
taken off only while the order is in work, a shipped order keeps its papers.
Since «ЗВ-16» a scan taken off is never deleted (below); only live scans count
in the three, in «без ТТН» and in the register. A scan taken off keeps its
bytes, so a truck carries twelve scans in all, the ones taken off included
(`TRUCK_FILES_EVER_MAX`, ≈ 120 MiB), else upload, take off and upload again
would grow the database without end; the thirteenth is refused with
`TRUCK_FILES_SPENT`, and the number is still typed. Both counts run under the
order's and the truck's row locks (`test_concurrency.py` races two uploads at
the eleventh). The order's own papers need no such bound: their delete is real
and their ten count every row.

| act | who | refused when |
|---|---|---|
| the number (`PUT /orders/{id}/trucks/{tid}/waybill`, `{number}`; null or blank clears) | `APPROVE_ORDERS` or `MANAGE_ORDERS` | over 40; the order is cancelled («Замовлення скасовано — ТТН до нього не додаються»); the truck is not of this order (404, «Відправку не знайдено в цьому замовленні»). The same value again changes nothing and writes nothing |
| a scan (`POST /orders/{id}/trucks/{tid}/files`) | either right | empty, over 10 MiB (413, «Файл більший за 10 МБ. Зменшіть його або сфотографуйте ТТН.»), not an allowed type; cancelled; not of this order; a fourth live scan (409) |
| read a scan (`GET …/files/{fid}`) | either right | the file is not of this truck of this order (404) |
| take a scan off (`POST …/files/{fid}/void`, `{reason}`; «ЗВ-16», it replaced the `DELETE` of «ЗВ-6», which now answers 405) | either right | no reason (422); over 300; the order is not in work (409); already taken off (409, who and when); not of this truck (404) |

**Two requests, one press** (T4). The form sends the truck (JSON, with the
number); the answer names it (`truck: {id, number}` beside `data`), and the
file goes to that truck. A refused file never un-sends the truck: the form
closes and the truck's block says «Відправку № {k} записано. Файл ТТН не
додано: {причина}.» beside «Додати файл». A file over 5 MB is refused in the
browser at the pick, before anything is sent.

**Journal and Telegram** (T7). The truck's line and the `order_shipped` notice
name it: «Замовлення № N (customer), відправка № k: відправлено …», with «; ТТН
№ {номер}» when typed at sending, and the notice's header «Відправка № k за
замовленням № N». The old ship act's line reads «Відвантажив замовлення № N
(customer), відправка № k: …». A number or a scan added later writes the journal
only: «Замовлення № N (customer), відправка № k: ТТН № «X»», «…: ТТН: «X» → «Y»»
(«→ —» when cleared), «…: додано файл ТТН «name»», «…: видалено файл ТТН «name»».
Since «ЗВ-16» the last one reads «…: прибрано файл ТТН «name»: {причина}».

**What a viewer may press.** `acts.may_waybill` — either right and the order not
cancelled; `acts.may_delete_waybill_file`: either right and the order in work
(since «ЗВ-16» it means «may take a scan off»; the key kept its name so an
older panel still reads it).

**The page** (T6). «Відправки» is drawn by truck, newest first (`order.trucks`):
«Відправка № k · {дата о час} · {хто}», its article rows (a void stays per row,
«Скасувати» as before), the note, then «ТТН № {номер}» with the scans by name, or
«ТТН не додано»; for `may_waybill`: «Додати ТТН» / «Змінити номер» (in place,
«Зберегти номер»), «Додати файл»; «Прибрати» takes its reason in place and the
scan stays, struck through, with «Прибрано {коли} · {хто}: {причина}», still
opening («ЗВ-16»). A truck whose every
row is voided reads «Відправку № k скасовано» and keeps its waybill; it offers
no new scan. A server without `trucks` keeps the flat list of rows.

### The waybill in the register: number, files or both («ЗВ-16», 17.12.2026)

Plan P-215 («DESIGN 16.12.2026»). «Додати ТТН» on a register row
(`orders/shipments/TruckRow.tsx`, `WaybillAdd`) is one form: «Номер ТТН,
відправка № k замовлення № N» («До 40 символів.»), «Файли ТТН» with «Додати
файли» (several at once, PDF or a photo; `accept` names `image/*`, so a phone
offers its camera), the hint «PDF або фото, до 10 МБ кожен. Можна номер, файл
або обидва.», and one «Зберегти» beside «Не зараз». A number, a file or both;
neither says «Впишіть номер ТТН або додайте файл.» and sends nothing.

- **Each file is its own line with its own state** (`shipments/waybillFiles.ts`):
  the name; «1,2 МБ, PDF» or «фото, зменшено до 2 560 px, 0,9 МБ»; «Прийнято»
  before the press, then «Збережено» or «Не прийнято» with the reason, the
  browser's («Файл більший за 10 МБ. Зменшіть його або сфотографуйте ТТН.»,
  «Файл має бути PDF або фото.», the fourth live scan) or the server's; and
  «Прибрати» before saving. Every file is sent on its own after the number, so
  one refused file never hides the others.
- **A phone photo is scaled in the browser** to 2 560 px on its long side, as a
  JPEG at 0.85 (`shrinkPhoto`); a photo already that small, or one the browser
  cannot draw, goes as picked and the server reads its bytes.
- **The form closes only when everything it was given is on the server**
  (invariant 29): a refused number or file keeps it open with each line saying
  what happened, «Номер збережено.» under a number that went.
- **The row shows a clip with the live scans' count** («2 файли»); the
  register's read carries them by name (`scan_files`: id, filename, size), a
  press on one file opens it, on several lists them to open each. «є скан» is
  gone; a row with a number and scans shows both.


**Not in this row:** a sheet of trucks in the xlsx export.

## A closed order goes on under the same number («ЗВ-7», 07.12.2026)

The owner, 06.12.2026: «даже если его закрыли, чтобы можно было добавлять еще и
продолжать». A shipped order is not a dead end: the customer adds a batch, and
the plant keeps one number, one history and one row of trucks.

- **The act is the correction** (`PUT /orders/{id}`, `MANAGE_ORDERS`). On a
  `shipped` order `update_order` accepts it when, after it, some article is owed
  more than was sent — a raised quantity or a new article. The order goes back
  to `placed` under its number through `_reopen` (the one reopening, shared with
  the void of a truck row): `shipped_at`, `shipped_by_name` and `shipped_stage`
  are cleared, and the next truck that leaves nothing owed closes it again and
  stamps its stage anew. No new table, no new column, no migration.
- **Refused:** a continue that owes nothing more — a note alone, the same
  quantities — 422 «Щоб продовжити замовлення, збільште кількість або додайте
  виріб» (`where: items`); a quantity below what was sent, as on any correction;
  a stored term already past kept as it is — 422 «Термін {дата} уже минув —
  вкажіть новий або приберіть його» (`where: due_date`); a new term follows the
  placement's rule (not in the past), and a cleared one is accepted. A cancelled
  order is never continued: 409 «Замовлення скасовано — зміни неможливі,
  оформіть нове».
- **The words.** The revision opens with a status marker
  `{field: "status", old: "shipped", new: "placed"}`, and `order_reads` reads
  the revision as one line, «Замовлення продовжено: {the changes}». The journal
  line is the correction's with «; замовлення знову в роботі» at the end; the
  Telegram notice to the correction's recipients opens with «Замовлення
  продовжено: № N» and lists the changes without the marker.
- **The date** (`POST /orders/check` with `order_id`). A shipped order is not in
  the placed queue; `draft_eta` puts it in as the press would — its own scans,
  its own ticks and its placement rank (`_shipped_order`), never as a new draft
  from nothing — so «Завод відповідає» on the continue form dates only what is
  still to make.
- **What a viewer may press.** `acts.may_continue` — `MANAGE_ORDERS` and the
  order `shipped`. The shipped banner of the page carries «Продовжити
  замовлення» beside «Відвантажено …»; it opens the form of «Виправити» titled
  «Продовжити замовлення № N», with the line «Замовлення відвантажено повністю.
  Збільште кількість або додайте виріб — воно повернеться в роботу під тим
  самим номером.» and the press «Повернути в роботу». A term already past opens
  empty, with «Термін {дата} минув — вкажіть новий або залиште порожнім» under
  it until a term is typed. A server without `may_continue` shows no button.

`tests/test_order_continue.py`, `OrderPage.test.tsx` and `OrderForm.test.tsx`
(«a shipped order goes on»).

## Components and the shelf («У-6»)

`services/order_stock.py` — a pure read, no writes, so the form, the list, the
order page and the warehouse picker all ask the same function.

- **Needed** = Σ quantity × the card's per-pack need per material, in the
  material's own unit — metres of strip are decimals. The needs come from
  `card_needs.needs_for` («Ж-10», the one reader): the typed `battery_specs`
  lines (the card's «Комплектуючі») plus the **cells line** — when the card's
  cell model has «Матеріал складу» (`battery_cells.material_id`) and the card
  has S and P, «that material × S·P», derived at read and never stored; a typed
  line for the same material wins. An article with neither makes the answer
  `unknown`, and the sentence names it with the way to fill it
  («Батареї → картка → Комплектуючі»).
- **`partial`** («Ж-10» E5): true when some card of the rows was counted by its
  cells line alone. The form («Завод відповідає») then adds «Перевірено тільки
  елементи — решту складу виробу не внесено.» under the sentence; the sentence
  itself, the list and the order page are unchanged. An answer stored before
  the field, or an older server's, has no key and parses (`partial` optional
  in zod).
- **Reserved** = what the *other* placed orders still need: their need minus the
  `AUTO_SPEND` rows that carry their `order_id` (amounts are stored negative).
  The foreman book's write-offs carry `shift_id` only and belong to no order, so
  two orders never both count one reel. An order's own page shows reserved
  without itself.
- **Short** = max(0, still needed − max(0, in stock − reserved)). Status `short`
  wins over `unknown`; short lines come first.

The materials are read with `populate_existing`: `warehouse_service` moves stock
by a bare UPDATE that bypasses the session, and a stale identity map would
answer the number from before the arrival.

**The latch.** `production_orders.stock_status` / `stock_report` hold the answer
of the last placement or correction; a change of status sends one notice —
`order_stock_short` (important) going into short, `order_stock_ok` (routine)
coming out of it — offered to `MANAGE_ORDERS` and `VIEW_WAREHOUSE`, never the
actor. The list and the order page always draw the live answer; the stored one
is only what the notices compare against.

**Placing short.** The form asks `POST /orders/check` by itself as the lines
are typed (a read; since «У-9b» it takes `due_date` and `order_id` and answers
the date and the queue too — «The draft's date» below; «Перевірити склад» is
gone since «У-9a»). A press while the answer is still being computed waits for
it and stops once on a short answer; the button then reads «Розмістити попри
нестачу» and only that press sends `acknowledge_short`. The server checks again
whatever the form showed and refuses a short answer without the flag.

**«Довеземо до».** `PUT /orders/{id}/shortage {note, eta}` — the placer's word
on the missing parts, journaled, drawn on the order page and in the list row.

**Arrivals.** The warehouse's receipt (`POST /director/transaction`, `IN`) may
carry `order_id` («До замовлення» in the receipt dialog, listed by `GET
/director/arrival-orders` with what each order is short of that material). An
issue with an order, an unknown order or one no longer in work is refused. After
any receipt the orders stored short are read again (`order_service.recheck_short`,
rows locked): one that turned green is stored `ok` and said once. The order page
lists «Надійшло для цього замовлення».

**The caveat, said on the card.** The stock is the «Склад» book: receipts are
typed by hand and nothing leaves by scan until «У-7» is switched on after an
inventory count, so the answer is as true as the book.

## Files

The type is read from the bytes, never the name or the browser's word
(`order_service.sniff`): `%PDF-`, the PNG and JPEG signatures, and a zip whose
listing has `[Content_Types].xml` plus `xl/` (xlsx) or `word/` (docx). Only the
listing is read, never a member, so a zip bomb costs a directory read. The
stored name is the basename with unsafe characters replaced and the extension
forced to match the bytes — «рахунок.exe» that is a PDF is stored and served as
«рахунок.exe.pdf». The route reads at most 10 MiB + 1 bytes of the body (nginx
lets 15m through on `/api/`, both `nginx.conf` and `nginx-ssl.conf`). Download
is always `Content-Disposition: attachment` with `Cache-Control: private,
no-store`; `nosniff` is global.

The kind (`invoice` / `other`) is a query parameter, because the panel's upload
helper sends the file alone, as every other upload on the site does. The third
kind, `waybill`, is a truck's scan and goes only through its truck («ЗВ-6» above).

## How far, and when («У-3», «У-3a»)

Pure arithmetic in `core/eta.py`; `services/order_reads.py` reads the scan log
once and hands it over. Nothing is stored — every number is recomputed on the read.

**The bar.** Each work stage is a quarter of a pack (`STAGE_WEIGHTS`: assembled
0.25, welded 0.5, soldered 0.75, ready 1.0); `percent = Σ weight / Σ ordered`,
each row capped at its quantity (spares printed over an order are packs too). A
ready-only bar would read 0 % for days on a large order, so the words beside it
are the ready count — «готово 312 з 1 500» — and both truths show. `passed` is
cumulative per stage (a ready pack was welded too); `defect`, `scrapped` and
`discarded` sit outside the bar and are named beside it. A `defect` pack has
passed nothing: it is back on somebody's bench before it ships.

**The percent and the bar by stage («ЗВ-2a», 15.11.2026; owner 11.11.2026, marks of 12.11.2026 on P-91 q3 «а»).** `core/eta.stage_bar(passed, quantity, route)` turns a row's cumulative `passed` into a `StageBar`: each ticked stage capped per article at the ordered quantity, `c_s = min(passed_s, quantity)`. «Виконано N %» is the **mean of the ticked stages' capped shares**, `Σ_s c_s / (n_ticked × quantity)`, summed over the articles of an order before the division; `weighted_percent` is re-expressed through it — one rule, one place. Under the full route and without over-printing it is the quarter rule number for number; an over-printed row reads lower by design (100 ordered, 50 ready + 60 soldered: 95 % → 87,5 %). `STAGE_WEIGHTS` and the date are untouched. Every item and the order carry `bar` — `done` (at or past the last ticked stage), `waiting` (one segment per ticked boundary, most finished first: past `stage`, not past `next`), `idle` (before the first ticked stage) and `passed` (the capped counts), summing exactly to the quantity — and `stage_percent` per ticked stage; the order also carries `route_stages`, `route_words` (`Route.words()`, «Збірка · ВТК») and `unscanned_words` (`Route.unscanned_words()`). The page draws them and adds nothing up (the 3 px floor is pixels, `docs/frontend.md` «Кольори етапів»). The bar: 8 px, rounded ends, a 2 px gap in the surface colour between segments, no text inside a segment, a stage with no packs draws nothing; done is green, a waiting segment takes the colour of the stage its packs are past. Nothing past the first ticked stage is the empty track and «Ще не розпочато» — no row of zeros, no «0 %»; a cancelled order draws no bar; an older server without `bar` gets the single bar of «У-3».

**The stage table counts what the bar counts («ЗВ-2b», 05.12.2026; plan P-131 and its amendment).** The items table under the bar draws what each article has *passed*, never where its packs stand now: «Надруковано» is the sum of all its `counts` (every labelled pack, uncapped — the one place an over-print shows), then one column per ticked stage with `item.bar.passed[stage]` under `STAGE_LOOK[stage].word` («Холдер · Зварено · Спаяно · ВТК»), read through `stageBar.passedByStage` — the same helper the bar's rows read, so the two cannot disagree — then «Упаковано» once a pack is packed and packing is not already a ticked column (`bar.packed`, held under done as the bar's own row holds it), then «Відправлено» (`item.shipped`) once a truck has left — what is still owed is no stage passed and stays in the «Відправки» subtitle, then the spoiled end states when non-zero. No column for a stage the route does not scan; the foot sums the cells; one muted line under the table says what a column counts. An item without `bar` reads `item.passed` for the four work stages; one without both keeps the old occupancy columns («Зібрано · … · Готово») and no line. `OrderPage.test.tsx`, `stageBar.test.ts`.

**Packing, the fifth stage («ЗВ-3», 15.11.2026; P-91 §3 ★ a, P-127 §1, card В-116 ★ a).** `core/route.Route` has a fifth flag `packing` (`production_settings.scan_packing`, default false; the order's own `scan_packing` since «ЗВ-5») and the unit stage `packed` ranks 5, after `ready`. **Unticked** — the deploy's state — every number is the old one (`Route.is_full` is true only for the four work stages with packing unticked, and `Route.through(None)` is still «through ВТК»): a packed pack is past `ready`, so it counts as ready, and «Упаковано» is a number per article (`item.packed`, `counts.packed`) and per order (`order.packed`) — a column on the order page, a line «Упаковано N з M» in the list, a row «Упаковано N · з готових M» beside the bar, all shown only once a pack is packed. **Ticked**, packing is `Route.last` and everything that reads the route follows it with no special case: the chain (a packing table requires «ВТК» when ВТК is ticked), readiness and «Відвантажено» (only packed packs are ready), the percent (a checked pack is 80 % on five stages, 50 % with ВТК and packing), the date (the queue walks `packed` too; the per-article minutes gain a `packed` key only while it is ticked, and with no packing intervals the date is unknown naming «Пакування»), the shipment cap and «На полиці» (packed − shipped), and the first-scan write-off (with packing ticked alone, the packing scan of a printed pack spends its bill of material once). Every wire field keyed by stage keeps its four keys (`eta.WORK_STAGES`): `passed` and the order-level sums never carry `packed`, which travels in its own `packed` field, so a bundle from before «ЗВ-3» parses every answer. The bar gives the packed packs their own part, neutral, between the sent part and the done green (`stageBar.barSegments`; seven parts at most); see `docs/frontend.md` «Кольори етапів». `tests/test_route.py`, `tests/test_packing_stage.py`, `OrderProgress.test.tsx`.

**On a short route («ЗВ-0a»; the order's own ticks since «ЗВ-5»).** A pack is worth the ticked stages it has passed over the ticked stages (`Route.pack_share`): with assembly and ВТК ticked, an assembled, welded or soldered pack is half. All four ticked is the quarter rule above, number for number. The date walks the ticked stages only, and `done` then carries `last`, the last ticked stage, so the line says «усе пройшло збирання» rather than ВТК. Since «ЗВ-5» every order in the queue has its own route (`eta.QueuedOrder.route`): `estimate_queue` keys the rates and the work waiting ahead by every stage of the line, an order adds work only on its own ticked stages, and its slowest stage and its «done» are read over those — an order that skips «Паяння» waits for nobody there. The draft is walked over the form's ticks (`draft_eta(…, route)`). The order page says «Скануємо: {route_words}. Готовність рахується за етапом «{stage}».» under the bar (since «ЗВ-2a», card В-117 ★ a: the whole route, not only its last stage; an older server without `route_words` gets the second sentence alone) and drops the quarter sentence; the bar and its rows show the ticked stages only, and the rest is one muted line «не скануємо: {unscanned_words}»; a shipped order says «Відвантажено за етапом «{stage}».» when it went out before ВТК.

**The date.** For a stage `s` and an article `a`:

- `t(s, a)` — the median interval of that article at that stage over the last
  7 working days (Sundays skipped, today included), everybody's intervals with
  each person's own breaks left out (`core.tempo`, the П-6 rule). Under 20
  intervals the stage's median over every article stands in, and the page marks
  it «*»; a stage nobody scanned has no number.
- `out(s)` — the standard seconds the stage turns out a working day: `Σ scans ×
  t` over the window ÷ the days the stage had a scan.
- `work(k, s)` — the order's packs not yet past `s` (unprinted ones too) × `t`.
- `ahead(k, s)` — the same over the orders in work before it, in the list's
  order: due date first, undated last, then placement.
- `days = max_s (ahead + work) / out` over the stages the order still needs; the
  slowest is named the bottleneck; `at` = the working day it ends on.

Three answers: `done` (every pack is past ВТК), `unknown` with the stage that has
no tempo — no date is said, a guessed one would be read as a promise — or the
date with its basis. A working day is eight hours for the words «3 дні 4 год»
(the plant has no shift-hours setting). One article and one order give exactly
remaining ÷ packs a day. The window is cached in Redis for 5 minutes under a key
that carries the newest scan's id, so a scan is never answered with a stale date.

**The draft's date and its queue** («У-9b», P-167 D3, D11). `POST
/orders/check {items, due_date?, order_id?}` answers the shelf as before and two
keys beside it: `eta` — the draft's answer in the `OrderEta` shape — and
`queue: {ahead: [ids], late: [{id, at, due_date}]}`. `order_reads.draft_eta`
loads the placed queue as `order_eta` does and puts the draft in where its term
places it (`eta.with_draft`): orders stand by term, earliest first, no term
last; the draft goes after every order whose term is not later than its own —
it is the newest placement — and with no term after every order. With the
`order_id` of an order in work that order is MOVED there with the rows as typed
and its own scans, keeping its own placement rank among equal terms (the
order the list sorts it by), never added a second time; and the shelf answer
(`order_stock.check(…, order_id)`) does not count it against itself. The walk
runs with and without the draft: `late` (`eta.pushed_late`) is every order
whose date crosses its own term only because of the draft — an order already
late is not blamed on it, an undated one is never late. The same arithmetic
as the placed orders', so the date before the press is the date the order
gets once placed (`tests/test_order_draft.py` pins it). A pure read: nothing is
stored or journaled, and the scan log's week comes from the cached window.

**The clean term** (amendment A of «У-9b»). When the draft's term is set and
not clean — the draft late itself, or somebody pushed — `eta.clean_due` is
`eta.earliest_clean_due(window, queue, draft, today)`: the earliest
term at which the draft is ready in time AND nobody is pushed past their own.
One candidate a place among the orders with a term, earliest first: at place
k the term is the draft's own date there, raised to the first day that keeps
it after order k − 1; it holds when that day keeps it before order k and
nobody's date crosses their term. The date at a place only grows with k, so
the first candidate that holds is the earliest; the place after every order
with a term always holds, so a draft with a date always gets an answer. For a
queue of n that is at most n + 1 walks with the draft plus one without. Set
the term to `clean_due`, ask again, and the answer has no `clean_due`, the
draft in time and `late` empty. `clean_due` is absent when the term is already
clean, when there is no term, and when the draft has no date (`unknown`).

**«Хто робив»** on the order page is `services/productivity.people` filtered by
the order's packs, without the norm (a norm is a day's whole work, not one
order's). It names the plant's people and their tempo, so it is shipped to a
`VIEW_PRODUCTION` holder only; the partner gets `null` and no card. Below the
stealth gate a hidden person is a row of «приховано» with no id and no post
(`masked_people`, M2-21a, F12): the output stays, the person does not.

**The export.** `GET /orders/export.xlsx?status=` — one sheet «Замовлення», a
line an order × an article: the counts past each stage, the percent, the date in
words, the stock word. Written with `strings_to_formulas` off: the customer's
number is where an `=` would arrive.

**Productivity** («У-3», «У-3b»; `services/productivity.py`). `GET
/production/people/productivity?start&end` (`VIEW_PRODUCTION`, ≤ 92 days, the
«Р-21» sentence): per person × stage family — packs, days with a scan, packs a
day, the median tempo of the range (each day timed on its own), and for welding
and soldering the norm fraction summed over the days. A person who welded and
then soldered is two rows of one name. `GET
/production/people/{id}/productivity` adds the days (a day without a scan is
absent, not a row of zeros) and the defects ВТК traced back to them; it is a
named person's days and needs `VIEW_ALL_LOGS`, the rule of every named-person
read on that router. Both answer `?format=xlsx`. On screen: «Огляд →
Виробництво → Люди → За період», a name opens the card.

## The pick by order at assembly («У-4», «У-4a»)

**The mode.** `production_settings.assembly_pick_mode` ∈ `both` (the default)
and `order`, switched on «Огляд → Виробництво → Столи» («Друк на збиранні лише
за замовленням», `PUT /production/pick-mode`, `MANAGE_PRODUCTION`). In `order`
mode a run without an order is refused on the station and on the phone's «Стіл»
alike («Друк лише за замовленням: виберіть замовлення…»); the switch is the
owner's word and is never flipped by a deploy. The phone does not wait for that
refusal: `GET /auth/profile/table` carries `orders_only` (true at an assembly
table in `order` mode), and the «Стіл» tab then shows «Друк за замовленням — на
планшеті столу» instead of the run form, because the phone's run never carries
an order; inside «Мій кабінет» on the table's own screen the same card says to
close the cabinet and pick in the list «Замовлення» (E1 (c), 05.10.2026).

**The station's orders.** `GET /production/station/{code}/orders` (the station
gate) — `{mode, orders}`: the placed orders, due first, each with its stock
word and its items as `{battery_id, article, quantity, made, remaining,
battery}`. `made` is `order_made.live_units` — the definition the order page
and a correction share — and `battery` is the card the confirmation needs (the
cell, the scheme, the media digests). The station polls it every 30 s; there is
no socket for it.

**The run.** `POST /production/units` takes `order_id`; an order that is not
`placed` is refused («Замовлення № {n} вже відвантажено або скасовано»), so is
an article the order does not hold. The pick «Друк без замовлення» leaves
`order_id` empty. The mint has no actor, so the order is named in the server's log line
of the run, not in the journal.

**The print by an order stops at its quantity («У-8», 16.11.2026; the owner's
note on card В-116, plan P-152).** `create_units` with an order takes the
order row `FOR KEY SHARE`, then the order's item row `FOR UPDATE` — order
before item, the order `_locked_order` and every other order writer take, so a
mint racing an office correction of the same article waits instead of
deadlocking (`test_a_mint_and_an_office_correction_of_the_same_article_do_not_deadlock`;
with the item taken first, the unit insert's key-share lock on `orders` met the
correction's row lock and Postgres answered "deadlock detected", a 500 on one
side). Key share still lets two tables mint one order side by side. It reads
the order's status again under the lock, counts `made` for that order and article
(`order_made.made_of`, the definition above) and then refuses, 409:

- nothing left — `order_item_full`: «Замовлення № {n} закрито для друку:
  «{name}» надруковано повністю — {q} з {q}. Потрібно більше — зверніться до
  керівника зміни або старшого.»
- the run is larger than what is left — `run_over_order`: «Замовленню № {n}
  потрібно ще {r} шт. «{name}» — більше за ним не друкуємо. Надрукуйте {r} або
  зверніться до керівника зміни чи старшого.»

The lock is held to the commit, across the print: two tables printing the same
last labels wait for each other, one prints and the other is answered with the
number (`test_two_tables_cannot_print_the_same_last_labels`). The answer
carries `order_left` — what the order still needs of the article after the run
— so the station need not wait for its poll. A run by article, the phone's
«Стіл» (it never carries an order), a reprint and «Надрукувати решту» mint
nothing against an order and are not capped. A run is never trimmed to what is
left without a word: a write the server changed is not the one that was asked.

*What «зверніться» means in practice.* More labels for the same order come by
themselves when a pack is written off — «Брак», or «Знищити етикетку» of
«П-8»: the pack leaves `made`, `remaining` rises and the article is back in the
list. More than was ordered means the order's quantity is raised by whoever
keeps the orders (a correction, `MANAGE_ORDERS`). Nothing about the order is
stored as «printed»: it is derived from the units, as «done» is, and no
Telegram line or journal row says it.

**The confirmation card.** One row to tick per fact the card has — «Комірки на
столі — {cell}», «Холдер — {S}S{P}P, {S×P} комірок», «Виріб на вигляд як
модель» (or «…як на фото»); a card with neither a cell nor a scheme asks about
the article itself. «Друкувати {N} етикеток» stays disabled, with «Підтвердіть
{k} пункти вище» under it, until every row is ticked; the ticks reset each time
the card opens, after every printed run too. The quantity opens on what the
order still needs, at most 200, and since «У-8» it is held there: the plus
stops at `min(remaining, 200)`, and a larger number typed in draws
«Замовленню потрібно ще {r} — більше за ним не друкуємо.» in the danger tone
and holds the button. The model turns for twelve seconds and stops.

**When the order fills («У-8»).** The station learns it from its own run's
`order_left`, from the half-minute poll (another table printed the rest) or
from the refusal `order_item_full` — one event for all three: the order's card
closes with its ticks; after the page's own last run the printed-run pane heads
with «Останні етикетки замовлення № {id}: «{article}» надруковано повністю —
{q} з {q}.»; and the pick area «Замовлення» opens with a notice in place of
the card, until the assembler picks something. No band over the screen, no
tone, no modal. Every article printed: «Замовлення № {id} закрито для друку» —
««{article}»: надруковано всі {q} шт. Більше за цим замовленням не друкуємо.
Потрібно ще — зверніться до керівника зміни або старшого.» Other articles
left: «Замовлення № {id}: «{article}» надруковано повністю» — «{q} з {q}. У
цьому замовленні ще є що друкувати — виберіть виріб зі списку.» and the list
under it. With the whole order printed, mode `both` and a current product in
production, the notice carries one button «Далі — поточний виріб заводу:
«{M}»»; the tap is the pick — the pane turns to the articles and M's card opens
with every tick empty (card В-123 ★ a, so «СК-19» stands). Mode `order`:
«Виберіть наступне замовлення.» over the list. No current product: «Поточний
виріб заводу не вибрано — зверніться до керівника зміни або старшого.» and no
button. A current product that is set but out of production: D4 does not name
this case, so no sentence of its own was invented (that would be the owner's) —
the notice keeps its own «Потрібно ще — зверніться до керівника зміни або
старшого.» and shows no button, because the button would lead to a product
that is not running. A pack written off to «Брак» opens the article again: a
poll answered after the event that reads something left drops the notice, so
it never says «не друкуємо» beside a list that offers the article; a poll in
flight while the labels printed is answered before the event and not believed.
In the list an article with nothing left is a line, not a button
(a tick and «надруковано все — {q} з {q}»), orders printed in full fold into
one quiet line at the foot («Надруковано повністю, чекають наступних етапів:
№ 12, № 14»), and only an order with something left opens the station on its
tab — every placed order printed and mode `both`, the station opens on «За
виробом».

**After every scan.** The scan answer carries `battery` (the same card), and
every station draws it under the result line: the model or the photo,
«Присвоєно № {serial}» on the assembly scan or «№ {serial} — {stage}», and
«Перевірте: той самий виріб?». A pack of another article than the scan before
it draws a band «Інший виріб, ніж попередній: було {A}, зараз {B}» — a line,
never a refusal. The first pack scanned after a printed run holds «Перший виріб
партії: звірте з моделлю» until the next scan (page state, forgotten on
reload). The phone's «Стіл» tab draws the same card from
`own_production.latest`, polling every 10 s while the page is visible.

**The media.** The two catalogue reads (`/api/v1/catalog/{kind}/{id}/{media}`
and `…/thumb`) admit a worker cookie or the station's kiosk cookie on the plant
LAN (`catalog_media_reader = instruction_reader`); the immutable cache behind
the `?v=` digest stays, so fifty scans of one article fetch the model once.

## The norm as a clock («У-5», «У-5a», «У-5b»)

**A norm for welding and soldering only.** A battery card carries two norms a
shift: `norm_weld` (welding) and `norm` (soldering). «У-5a» added assembly and
ВТК norms; «У-5b» (13.11.2026) removed them — the owner, 07.11.2026: «у нас на этапе сборки нормы нет … лучше полностью убрать норму для сборки … только у пайки и сварки». An
assembler's and a tester's day keeps its count, its credit and the station's
count; it has no share, no clock to a norm, «Норма %» is «—», and the balance
and the premium count nothing for it. Their clock's words are «Для збирання
норми немає — рахуються вироби», never «не задано». An empty welding norm is
«не задано» and the clock says so instead of counting; a soldering norm of 1 is
the old placeholder and reads the same. Packers and feeders have no
coefficient: nothing is scanned there.

**What counts** (`services/norms_service.day_norms`). Since «КЯ-3» (25.10.2026)
the clock nets: it reads the lines of `core/credit` — a pack's first scan of a
stage +1, the faulty stage redone on the next pass +1, a pass-through 0, a defect
−1 to its maker on the day it was found (`docs/stations.md` «…and what it costs:
the net rule»); ВТК counts every verdict given at a table — a retest is the
tester's work. The foreman's book still
answers for welding and soldering when the person scanned nothing; assembly and
ВТК come from the scans alone, and «Звірка» stays on the two book tasks.

**The clock** (`core/norms.norm_clock`, pure). The task and the article are those
of the last counted pack. `done` is the day's packs of that task as fractions of
each article's norm — 60 × 3S4P at 150 and 27 × 8S4P at 90 is 0,40 + 0,30 =
0,70. What is left is counted in the article in hand: `packs_left = ⌈(1 − done)
× norm⌉`, `seconds_left = packs_left × median` (the person's median between scans
of that stage today, `core/tempo`; under two intervals there is no tempo and no
time, and the screen says «темп ще не виміряно»). `finish_at` is now plus that
time, on today's date only. Past the norm: «Норму виконано», then «до премії ще
N шт» while below `payroll_settings.piece_bonus_threshold` («Премія від»). The
day in segments: consecutive packs of one article are one segment, a
return to an earlier article opens a new one, each with its share of the norm —
«08:05–14:30 · 3S4P × 60 · 0,40 норми».

**Where it shows.** The cabinet's «Норма» block: the headline («До норми ≈ 1 год
5 хв — о 16:40»), the article and the tempo, the segments when there are two or
more. No money since «ПР-4» (07.11.2026): the piece bonus over
`battery_role_bonuses` is retired, and the premium is the period's
(`docs/shifts-and-exports.md` «Премія за перевиконання норми»). The «Люди» board:
a «До норми» column, the sentence on hover. The station's seat header: one line,
never money — `production_service._seat_clock` strips the money keys
(`clock_without_money`) before the wall reads it.

### The balance over the unpaid days («КЯ-5»)

The owner, 25.10.2026: a short day may be made up on a good one while the days
are not yet paid. `services/norm_balance.py` carries the norm across days; it
never changes what a day counts (`day_norms` owns that, and «КЯ-3»'s net rule
is inherited from there).

- **A day's Δ.** The day's percent is `norms_service.day_percent` — Σ count /
  norm × 100 over every (task, article) with a norm, the board's figure — and
  Δ = percent − 100. A day counts only with a norm and some output: a day with
  no scan and no book line is the timesheet's (absence, day off), never −100.
  Per article Δ is also in units, `count − norm`.
- **Premium-paid days are frozen.** A day named by a live `premium_paid_days`
  line of a live premium receipt (`void IS FALSE`; since ПР-1 of 07.11.2026 the
  salary receipt no longer freezes the balance — the premium receipt does, and
  the balance starts anew from its `date_to` + 1) is listed, marked «оплачено»,
  and left out. The balance is Σ Δ over the **unpaid** counted days; `since` is
  the first of them. Worked: −20 % on Monday, +30 % on Tuesday, a paid −50 %
  last week → +10 % = «+0,1 дня».
- **Days and units.** Days = Σ Δ ÷ 100, one decimal, a real minus, the
  Ukrainian comma («−0,4 дня»; a zero is «0 днів»). Units are counted in the
  dominant article — the (task, article) with the most counted units that has
  a norm — as round(Σ Δ / 100 × its norm): «−0,4 дня ≈ −9 шт PRO-6S3P».
- **Which days.** The person card in «Люди → За період» and the «Ж-6» sheet
  use their own range (≤ 92 days); the board's «Баланс» column and the
  person's own phone, which have no period, use the last `WINDOW_DAYS` (31)
  days ending on the day shown, and skip a day already paid for everybody it
  concerns.
- **Who reads it.** One person's days, `GET /production/people/{id}/norm-balance?start&end`,
  are a named person's detail and sit on VIEW_ALL_LOGS, like
  `/people/{id}/productivity` and `/norms/{id}`; the board's one figure a
  person, `GET /production/people/norm-balance?date`, sits on VIEW_PRODUCTION
  beside the board's other per-person totals and leaves out people in stealth
  (`is_hidden.isnot(True)`, as the below-norm line and the charts do; their own
  phone still reads their own line). Both share the `production_charts`
  limit, 60 in 10 min.
- **Where it shows.** The person card's «Баланс норми»
  block with a row a day (date, task, done / norm, %, Δ, «оплачено») and a
  30-day bar chart with the 100 % line; the board's «Баланс» column (± days,
  red short, green ahead, «—» without a norm day — its own query, never in the
  dashboard every scan refetches); one line on the phone («Норма за період:
  …», silent with no norm day, `self_production.own_production` →
  `norm_balance`); one line on the «Ж-6» sheet; the 17:40 Telegram line
  (`docs/shifts-and-exports.md`). Nothing is paid by it.

- **A day with a debit and no work («КЯ-5b», 30.10.2026).** «КЯ-3» charges
  a defect on the day it was **found**; a producer with no scan and no book
  line that day never saw the −1. Such a day is now listed and counted: its
  Δ is the units it carries over the norm of their article, −units ÷ norm ×
  100 % (one found weld of a 40-a-shift card = −2,5 %), **without** the −100
  base, without a day percent (`percent` null, «—» on the card), and not a
  worked day — `unpaid_days` and the dominant article leave it out,
  `debit_days` counts it. The card's row reads «брак знайдено: −1 шт → −2,5 %
  (день без сканів)». Paid days and resets treat it like any counted day. The
  debits are `credit_reads.pack_histories` → `credit.credit_lines` with
  Δ < 0, grouped by the Kyiv day of the find.

### «Скинути баланс з дати…» («КЯ-12»)

The owner, 29.10.2026: «нужно будет добавить возможность убрать, очистить,
сбросить баланс». Until then only a payout closed it.

- **A reset is a dated row** in `norm_balance_resets` (`docs/database.md`):
  the person, `reset_from` — the first day that counts again, tomorrow at the
  latest — the reason (3–200 characters, required), who and when. It is
  never edited and never deleted: a wrong one is undone by a newer reset with
  an earlier date.
- **The arithmetic.** The reset in force is the person's latest row by `at`
  whose `reset_from` ≤ the range's end (`norm_balance.latest_resets`, one query
  for everybody). The card, the board and the phone count only unpaid days
  on or after `reset_from`; the days before stay listed, marked «до скидання»,
  exactly as paid days stay marked «оплачено». `since` is the first counted
  day, else `reset_from`; with a reset in force and nothing counted yet the
  balance is 0 («0 днів»), not silence. The summary carries `reset_from`,
  `reset_at`, `reset_by`, `reset_reason` and the server's sentence
  `reset_note`, «скинуто 30.10.2026, Іваненко О.: причина».
- **Who.** `POST /production/people/{id}/norm-balance/reset` on
  CORRECT_PRODUCTION, the right of «КЯ-4»'s corrections, and since the
  «БХ-2a» review (10.12.2026) MANAGE_PAY_RATES beside it — a reset raises the
  premium (its period starts no earlier than `reset_from`), so it changes pay
  by rule; «Бригадир» and «Старший» see the button disabled with the reason
  unless granted the right personally. The reach stays: a
  senior resets his own people only, nobody resets himself («Скинути власний
  баланс не можна — попросіть іншого, хто виправляє облік.»), a person outside
  the reach is refused by name. The person must be on the floor today
  (`foreman_service.on_the_floor_today`): a hidden, archived or
  not-yet-started card is answered as missing, as «КЯ-4»'s recredit does —
  one answer, no oracle — so the journal names floor people only. A journal line under «Баланс норми»: «Скинуто
  баланс норми: {ПІБ}, з {дата}, причина: {текст}».
- **Where it shows.** The person card's «Баланс норми» has «Скинути баланс з
  дати…» for holders of the right (`ResetNormBalanceModal.tsx`: the date,
  tomorrow by default; the reason with a counter; the sentence «Дні до цієї
  дати перестануть рахуватися в балансі і залишаться в списку як «до
  скидання». Оплачених днів це не стосується.»); its line reads «Баланс за
  неоплачені дні з 31.10.2026 (скинуто 30.10.2026, Іваненко О.: причина)».
  The board's cell names the reset on hover, the phone says «(з 31.10)», the
  «Ж-6» sheet line ends «… з 31.10.2026 (скинуто 30.10.2026)».

## The write-off by scan («У-7»)

**The switch.** `warehouse_settings.auto_spend_by_scan`, off from the migration,
turned on by a `MANAGE_WAREHOUSE` holder on «Склад» («Списання за скануванням на
збиранні», `PUT /director/warehouse-settings`, a journal row under «Склад»). The
sentence beside it is the condition: the shelf is counted first, or the
write-off starts from a wrong number. A warning line under it, while it is off,
says when: «Вмикайте до першого скану дня» — the scan takes only the packs
scanned after the switch, so packs assembled earlier that day are written off by
nobody. Nobody else flips it; a deploy never does.

**What the scan does** (`services/scan_write_off.write_off_unit`, inside
`production_service.record_scan`'s transaction). On the pack's first scan — the
`assembled` scan on the full route; since «ЗВ-0a» whichever table scans a printed pack first, ВТК's verdict included, and still the `assembled` scan of a pack hand-set past printed — the pack takes its bill of material off the shelf: one `AUTO_SPEND`
row per material, carrying `unit_id` and the pack's `order_id`, each material
row locked in id order. A pack writes off once — any `AUTO_SPEND` row already
naming the unit ends it. A printed label takes nothing, a defect gives nothing
back, a rework writes no second assembly.

**Through the one writer, from the default warehouse** («Ж-4a», 23.10.2026).
The scan names no warehouse, so it takes from the default one's shelf, and each
row goes through `warehouse_ledger.apply` like every other movement — the total
and that shelf in SQL with the balance test in the `WHERE` (invariant 6), the
row stamped with the warehouse and «Сканування на збиранні» or the scanning
person as its author. Until then this was the plant's one Python
read-modify-write on stock (`material.current_stock = … - taken` on the locked
row); it is gone. `docs/warehouse.md` «The one writer».

**A short shelf.** The row takes what the default warehouse's shelf holds — not
the total: stock lying on another warehouse is not on the line's shelf — so the
writer's balance test never refuses it, and its comment names the
rest («списано 1 з 4 шт — на складі 1»); the scan answer carries
`stock_shortage`, and every station draws it under the result line («Склад не
віддав усього: …»). The scan is never refused for it: the pack exists, and the
warehouse book being wrong is the news. Nor is it refused when no warehouse is
the default (`uq_warehouses_default` allows none, though no route unsets it):
nothing is written off, and the log says «основний склад не визначено».

**The book steps aside.** While the switch is on, `_charge_shift_for_output`
charges nothing and writes one journal line per submit that carries output
(«Списання за сканами увімкнено — книга бригадира склад не списує (зміна #N)»).
The path is kept so the switch goes back. **Switching it off mid-day** leaves the
packs assembled after it written off by nobody: the book charges only the output
a submit carries, and no client sends any — the panel's close sends
`work_logs: []` (output goes in through `POST /shift/{id}/log` as it happens,
which charges nothing), so in practice the book never touches the shelf and the
journal line is never written. The card says so beside the switch (corrected
05.10.2026; until then it said the day's shifts would be charged in full).

**One bill of material for both** («Ж-4e», 23.10.2026). The scan finds the
pack's lines by its card's id. The book records output by
`work_logs.battery_name`, and since `d6a2f8c4b519` dropped the name from
`battery_specs` it turns each name into a card first
(`director_batteries.card_ids_for_names`: the current name, else the newest
`battery_renames.old_name`) and charges that card's lines. So the two read the
same lines, a renamed card keeps charging, and a report replayed after a rename
charges what it charged before it (invariant 7;
`test_the_book_finds_a_renamed_card_by_either_name`). Both — and the stock
answer — read a card's needs through `card_needs.needs_for` («Ж-10»), so the
cells line derived from the article is written off by the scan and charged by
the book like a typed line; `tests/test_card_needs.py` greps that no other
service names `BatterySpec` for a need.

**«Списано за сканами»** (`GET /director/scan-write-offs`, `VIEW_WAREHOUSE`): per
Kyiv day, newest first, the packs and what they took — «03.10: 148 шт → Стрічка
44,4 м, Провід 296 шт». Only rows with a pack; the book's own write-offs belong
to its shift report. A day with no scan write-off is absent.

**A pack moved to another article («КЯ-14»).** «Змінити виріб» (`docs/stations.md`) refuses two packs this section owns. A pack in an order with no line for the new article: «Виріб у замовленні № N (вироби: …) — спочатку змініть замовлення» — the order is put right first, so its «Зроблено» never counts a pack of an article it did not ask for. A pack with an `AUTO_SPEND` row: «Комплектацію списано зі складу за старим виробом — спочатку поверніть її на складі» — the shelf gave the old article's bill of material, and moving the pack would leave the ledger naming components the pack does not hold. A shipped order's pack is refused outright. A pack that passes keeps its `order_id`; the order's counts follow `battery_units.battery_id`.

## The word to everyone

Four notification kinds (`docs/auth.md`, «Сповіщення»): `order_placed`,
`order_changed`, `order_cancelled` (important) and `order_shipped` (routine),
offered to `MANAGE_ORDERS`, `SUBMIT_REPORTS` and `MANAGE_PRODUCTION` holders —
the placers, the foremen and the plant — and never to the actor. Two more for the
shelf, `order_stock_short` and `order_stock_ok` («Components and the shelf»
above), go to `MANAGE_ORDERS` and `VIEW_WAREHOUSE`. Each is
mutable in «Сповіщення». After every write the plant's panels are told on the
dashboard socket (`notify_dashboard("orders")`) and the station pickers on the
`production` topic.

## The section

`orders` «Замовлення», after «Батареї», gated on `manage_orders`
(`PANEL_SECTIONS` and `nav.ts`). «У роботі» (due date first, undated last) is
the board «В роботі» of «ЗВ-2» (below); «Відвантажено» and «Скасовано» (newest
first) stay a list, each row the whole order in one read: number, customer, the items in one line, placed, due (in red
when gone by on an order in work), the bar by stage with «Виконано N %» and
«готово N з M» («ЗВ-2a»; the single bar and the stage line for an older
server), the date in one sentence, and the last correction in words; «Завантажити
xlsx» writes the chosen status as a workbook. «Нове замовлення» is a page, not a modal («У-9a», P-167 layout A,
«Рядки»): «Вироби» first — one search over `GET /orders/articles` (the article,
the plain name, the cell code; the hyphen part that starts with the typed key
first), Enter adds the article and lands in its quantity, Enter there returns
to the search; «Кому і коли» — the customer prefilled from the newest order with
`GET /orders/customers` as suggestions, the customer's number, «Термін» («Раніший
термін — раніше в чергу. Без терміну — в кінець черги.»); «Завод відповідає» —
`POST /orders/check` asked 600 ms after the last change of a line or the term
(at once on leaving a field), answering the shelf in one sentence with the table
folded unless something is short, the date with the slowest stage, the orders
ahead, the orders this one would push late and «Поставити термін {clean_due}»;
then the note, the files (attached right after the placement — a file that
fails then is named on the order page) and the press, whose label is what it
places: «Розмістити замовлення: 2 700 шт до 12.12». Below 1 280 px it is one
column and the press is a bar stuck to the bottom; below 640 px a line is a
card and the shelf is blocks. Since wave 2 of «У-9a» a new order is a draft in
the browser until it is placed (per signed-in card, 14 days, the token with
it), «Термін» is typed as «дд.мм.рррр» in any browser language, the files are
dropped or picked with a kind per file, and the order page has «Повторити
замовлення» in any status — the customer and the lines into a new form, a
retired card skipped by name; the server is unchanged, the token of «One press,
one order» simply survives a reload now. The frontend rules: `docs/frontend.md`
«The order form». The order page: the percent large, the bar
by stage and a row per ticked stage — key · stage · packs past it · its share ·
«чекають {наступного етапу} N» (the last: «готово») — then «Не розпочато N»,
«брак / списано» with the danger key when not zero, and what a quarter means
(«ЗВ-2a»), the date with «На чому базується» (per stage: packs left, the order's
work, the queue before it, the stage's day; the minutes per article), the items
with the thin bar and percent on every article line and a count per stage (the spoiled columns only when one is not zero), «Хто
робив» for the plant, the acts, «Склад» (the
live lines, «Довеземо до», the arrivals), the files, and the history. Each list
row carries the stock in one line — «не вистачає: …» in red until it is
covered.

Buttons inside these forms carry `type="button"`: the `Button` primitive sets
no type, and a bare `<button>` in a form submits it — «Вибрати файл» would
otherwise have placed the order.

`GET /orders/articles` exists because the catalogue read is `VIEW_ALL_LOGS` and
the partner holds only `MANAGE_ORDERS`; it answers the active cards with what
the picker needs and nothing else.

**Live.** The plant's panels refetch on the dashboard socket. The partner signs
in from outside the plant, where the socket handshake is refused to a holder
without `view_all_logs`, so the section also polls every 30 s and on focus.
Since «ЗВ-2» the board also listens on the `production` topic, where scans
speak (`reason: units`): `useStationChannel(…, { minIntervalMs: 5000 })`
refetches the placed list and every open packs page at most once in five
seconds, the last scan of a burst never lost — a busy floor scans every second,
and the list read dates the whole queue.

### The board «В роботі» («ЗВ-2», 10.12.2026; pictures approved 12.11.2026, P-91 §2, P-131, P-183)

The default view of the section: one table, a row per order in work, opened
into a line per article. The row: the customer's number as the name with «№ id»
small (an order without one is «№ id»), the customer, «термін» (red with
«— минув» when gone by), the date in two words («≈ 14.11», «готово», «дата
невідома» in amber) and the stock in one word («складу вистачає», «не
вистачає» in red, «склад не перевірено» in amber). Opened, the row says the
date in its sentence (`etaSentence`), the stock in full (`StockWord`, «довеземо
до» beside it), «Відкрити замовлення» (the order page, where the acts live),
then the article lines.

The columns: «Замовлено» · one per stage of the route · «Відправлено» · «На
полиці» · «Залишилось» · the spoiled end states. A stage cell is **the order
page's own number**: `stageBar.itemPassed` — packs past that stage, capped at the
ordered quantity, over the order's own ticked stages — the helper the table of
«ЗВ-2b» reads too, so «Зварено» is one number on both screens. The counts are
cumulative (P-131), so an order's row never rises left to right. «Упаковано» is a
column when packing is ticked or any pack is packed (`bar.packed` when
unticked, «ЗВ-3»); «На полиці» is `on_shelf`, «Залишилось» `remaining` (an older
server: the ready packs and the quantity less the shipped). The stage columns
are the union of the routes on screen (P-183) in the line's order, with an empty
cell (read aloud «немає в маршруті») where a stage is not on that order's route;
«Брак», «Списано», «Викинуто» are muted columns shown only when not zero — the
order page's own columns. «Всього» in the foot is the sum of the rows on screen,
nothing else; a column every row leaves empty stays empty.

**«Усі замовлення» / «За артикулом».** Two chips. «За артикулом» is a row per
article across every order in work (by article, Ukrainian collation, numbers
as numbers), opened into its orders. Across orders with different routes a
stage sum covers only the orders that tick that stage, so an article row or
«Всього» may rise left to right where a short-route order adds packs to a
later stage only; a single order's row never does.

**The packs behind a line.** An article line opens into its packs:
`GET /orders/{id}/units?item_id=&stage=&page=` (`order_reads.order_units`,
`_orders_read` + `_may_order`), 200 a page in serial order, one stage or every
stage — the serial, the stage in the board's word (`packStageWord`: a bar
stage takes `STAGE_LOOK`'s word, the rest the unit words), the last scan (the
newest `stage_events` row of the pack that is not a reprint, Kyiv date and
time). The person comes only to a `VIEW_PRODUCTION` holder (`shows_people`; the
key is absent for the partner), the «Хто робив» rule of «У-3»: below the stealth
gate a hidden person reads «приховано» with no id, a scan with nobody bound is
`null` («—»). Three queries a page whatever its size (count, page, last scans;
`ix_battery_units_order_stage`, `ix_stage_events_unit_scanned`), plus the names.
A page past the end answers the last page; an item of another order is 404.
The frontend: `sections/orders/board/` — `boardRows.ts` (columns, cells, sums,
grouping; pure), `OrdersBoard.tsx`, `OrderPacks.tsx`. Tests:
`tests/test_order_board.py`, `boardRows.test.ts`, `OrderPacks.test.tsx`,
`OrdersTab.test.tsx`.

P-91 named the read `GET /orders?view=board`; the existing `?status=placed`
read already carries every number the board draws (`bar`, `packed`, `shipped`,
`on_shelf`, `remaining`, `counts`, `route_stages`, `eta`, `stock`), grouped,
bounded by 200, so no second read was added.

`GET /foreman/orders/active` reads the placed orders, due first.

### The drafts on the server («ЗВ-8», 14.12.2026, plan P-211)

An order begun and not placed lives in `production_order_drafts`, one row per
person and per the form's one-press token. The browser's own copy kept one
draft on one computer, and a second order begun wrote over the first.

**Whose.** A draft is its author's alone. Every query of
`services/order_drafts.py` carries `owner_id`, and another person's token
answers 404 in the same words as one that never existed. The right is the
placement's, `MANAGE_ORDERS`. A draft is scratch and not the plant's record:
`DELETE` really deletes it, and neither the journal nor Telegram hears of it.

| Route | What it does |
|---|---|
| `GET /order-drafts` | own drafts, the newest change first: `token`, `updated_at`, `customer`, `items` (one line), `total`, `due` |
| `GET /order-drafts/{token}` | the payload as stored |
| `PUT /order-drafts/{token}` | saves it: a new row or the same one written over, answers `token` and `updated_at` |
| `DELETE /order-drafts/{token}` | removes it; the second press is 404 |

**What is stored.** The form's `DraftFields` as typed
(`form/useOrderDraft.ts`), an empty customer and a quantity not filled in
included. `DraftPayload` refuses an unknown key; `save` refuses, in a
sentence, a text over the order's own limit, a term that is not a date, more
than 200 lines, more than 64 KB, and a payload whose `token` is not the one in
the address. The browser copy's `saved_at` is accepted and kept. A 51st draft
of one person is refused («Чернеток уже 50…»); writing over an old one never
is. The count is taken under an advisory lock on the owner, so two tabs cannot
both be the fiftieth.

**The list's line.** Articles are named by the card as it is today. A card no
longer ordered reads «{артикул} більше не замовляється», the form's own words,
and its pieces are not in `total`, since the form drops that line on opening.

**The placement.** `place_order` deletes the draft of (the placer, the token)
in its own transaction: a refused placement leaves the draft, a placed order
never leaves one. A save under a token already placed is refused, so an
autosave that arrives after the press does not bring the draft back; both take
the owner's lock (`lock_drafts`) first, so one that arrives during it does not either.

Tests: `tests/test_order_drafts.py`. The table: `docs/database.md` «Order
drafts, the close by hand and the archive».

### The close by hand, the kinds of a cancel and the archive («ЗВ-9», 14.12.2026, plan P-211)

**Closing with something still owed.** `POST /orders/{id}/close` `{reason}`,
the plant's act (`APPROVE_ORDERS`). The order becomes `shipped` at the stage
its route ends on, with `closed_short` and `close_reason` (1 to 300
characters). **The quantities are not changed**: closing by a correction
(«ЗВ-1») cut them down to what was sent and the number ordered was lost. What
did not go is read from them, per article, as `unsent`. With no live shipment
the act is refused: «Нічого не відправлено. Таке замовлення скасовують, а не
закривають.» The journal line and the word to everyone (kind `order_shipped`)
are one sentence: «Замовлення № N закрито вручну: {хто}. Причина: … Не
відвантажено: {артикул} × k, …».

The mark goes with the close. A continue («ЗВ-7») and a void that leaves
something owed both pass through `_reopen`, which clears `closed_short`,
`close_reason` and the archive mark. Since a closed order still owes its rest,
a continue with the same quantities is enough to reopen it, and any voided
truck of it reopens it too. Until then nothing is sent from it.

**Why it was cancelled.** `POST /orders/{id}/cancel` takes `kind`: `mistake`,
`customer`, `replaced`, or `other`, which is the default and needs its text as
before. A listed kind may come without a text, and its phrase is then stored
as `cancel_reason` («Помилка при введенні», «Клієнт відмовився», «Замінено
іншим замовленням»), so every reader of the reason goes on reading one field.
An order cancelled before 14.12.2026 keeps `cancel_kind` NULL.

**The archive.** `POST /orders/{id}/archive` and `/unarchive`
(`MANAGE_ORDERS`), for a shipped or a cancelled order only; archiving twice is
refused with who did it and when. Each is a journal line and no Telegram word.

**The lists.** `GET /orders?status=shipped` and `=cancelled` answer what is not
archived; `=archived` answers both statuses, the newest archived first. These
three take `q` (every word must be in the order's number, the customer, the
customer's number, an article or one of the reasons; «№» is ignored and «%» is
a percent sign), `date_from` and `date_to` (Kyiv days of `shipped_at` or
`cancelled_at`, both ends in), `limit` (100 by default, at most 200) and
`offset`. The orders in work are always answered whole, because their list is
the queue the estimate walks. `GET /orders/export.xlsx` takes the same
selector, with 200 as its default `limit`. `GET /orders/counts` answers
`{placed, shipped, cancelled, archived, drafts}`, the last being the caller's
own drafts.

**What the page may do.** `acts` gained `may_close` with `close_refusal` (the
sentence beside the greyed button), `may_archive` and `may_unarchive`.

Tests: `tests/test_order_close_archive.py`.

## «Відвантаження»: the register of every truck («ЗВ-10», P-211)

`GET /api/v1/shipments?q=&date_from=&date_to=&waybill=&limit=&cursor=`
(`services/shipment_register.py`, `MANAGE_ORDERS` or `APPROVE_ORDERS`, the
`orders_read` budget) is every truck of every order, the newest `sent_at`
first, 50 a page and 200 at most. Pages go by a keyset cursor over
`(sent_at, id)`, so a truck sent while somebody scrolls neither repeats nor
hides one.

**One search box.** `q` is at most ten words and every word has to match. A
word shaped like a date (`14.12`, `14.12.2026`, `12.2026`) is the truck's
sending day or month in Kyiv; `14.12` is that day of any year; a shape that
names no real day is text. Any other word is looked for, whatever its case, in
the waybill number, the order's number and id (the id only as a whole, with or
without «№»), the customer, the customer's own number, the articles on the
truck, who sent it and the note. `%`, `_` and `\` are searched as themselves.

**The period.** `date_from` and `date_to` are whole Kyiv days, both included.
With neither a word nor a date asked the read covers the last 90 days and says
so: `period_default: true` with the two dates. The waybill filter alone is not
a period.

**«без ТТН»** is the order page's own rule: a live truck with neither a number
nor a scan. `waybill=with` is a truck with either. A voided truck owes no paper
and is in neither filter.

`summary` (`trucks`, `pieces`, `without_waybill`) counts the whole filter, not
the page. A voided truck is listed with `voided: true`, its rows and who, when
and why under `voided_rows`, and adds nothing to the summary.

## Correcting a truck that already left («ЗВ-11», P-211)

`PUT /api/v1/shipments/{truck_id}` (`services/shipment_edit.py`, the rights and
the `orders_write` budget of the sending) takes the truck as it should be:
`{items: [{battery_id, count}], sent_at, reason, waybill_number, note}` and
answers the whole order as `GET /orders/{id}` does.

- **The counts are targets, never increments.** An article not named in the
  body is left as it is, `count: 0` takes it off the truck, an article of the
  order that was not on the truck is added to it. The same body sent twice
  writes nothing the second time.
- **Nothing is deleted.** A changed article is its wrong row voided («Виправлення:
  …» with the reason, the corrector and the moment) and a right row written on
  the same truck with the truck's time, sender and note. A waybill scan stays.
- **The caps are the sending's**, with the truck's own packs given back first
  and only the added part checked: no more than ordered, no more than ready. A
  lowered count always passes, even where fewer packs are ready today than left
  that day.
- **The order's state follows the result** (`settle_after_correction`): a
  closed order that now owes packs is back in work, an order that now has
  everything sent is closed. A change of the paper or the time never moves it.
  An order closed by hand («ЗВ-9») stays closed whatever its truck is corrected
  to: its rest was given up when it was closed. A voided truck still reopens it.
- **`sent_at`** moves the truck and its live rows. It may not be ahead of now
  nor before the order was placed. It is compared to the minute, because the
  form shows minutes: sending the shown time back is no change. A time without
  a zone is Kyiv's.
- **A reason (at most 300 characters) is owed for a count or a time**, not for
  the waybill number or the note. A key left out of the body is unchanged; null
  or a blank string clears it.
- **Refused in words:** every count at zero (that is a void, and the sentence
  sends the person there), a battery outside the order, the same battery twice,
  a cancelled order, a truck already voided.
- **The trace.** A count or a time is a revision of the order
  («Відправка № k, <артикул>: 500 → 480») with the reason as its note, one
  journal line, and the «Замовлення» message to everyone but the corrector. The
  paper alone is the journal line only, as `PUT …/trucks/{id}/waybill` is.

The order row is locked first (`order_service.lock_order`), as every write of an
order locks it, so a correction and a sending cannot both pass the caps.

## The trend of the orders («ЗВ-13», P-211)

`GET /api/v1/order-insight/trend?period=day|week|month`
(`services/order_insight.py`, the orders' rights) answers for the plant, for
every order in work and for each of its articles `{now, prev, prev_whole}`:
packs made ready in the period so far, in the SAME span of the period before
(yesterday by this minute, last week by this weekday and minute, last month by
this day and minute) and in the whole period before. `spans` carries the bounds.
Where the month before has no such day (31 March) its span is all of it. Counts
only; a percent, and the word for «there was nothing to compare», are the
screen's.

**What counts as made ready.** The first scan of a pack at its order's last
ticked stage or past it (`Route.last`; a pack of no order follows the whole
line, so «ВТК»). First only: a second test or the packing after it is the same
pack. A pack now spoiled, written off or thrown away is not counted, as it is
not in «готово». `plant` counts every pack, also of closed orders and of none,
so it is not the sum of the rows.

**`last_worked`** stands beside `prev` for `period=day` only (null for the
week and the month): `{date, count, whole}` of the latest day before today on
which the plant made at least one pack ready, at most 14 days back, counted to
the same clock time and whole; null when there was none. The date is ONE for the
plant, every order and every article, so the rows stay comparable. After a
worked yesterday it is yesterday with the numbers of `prev`; on a Monday it
looks past an empty Sunday. The screen chooses which of the two it shows.

**The column and the index.** The time is `stage_events.scanned_at`. The window
(two months at most) is read through `ix_stage_events_stage_scanned (stage,
scanned_at)`; «was it ready before the window» is one probe of
`ix_stage_events_unit_scanned` per pack found. No index was added.

## The battery page («ЗВ-14», P-211)

`GET /api/v1/order-insight/battery/{id}` (the orders' rights; 404 for an unknown
card) is one article on one screen. `card` is the card's own fields with its
photo, 3D model and colour; every other block is `{data, why}`: the numbers with
`why: null`, or `data: null` with the code of the cause, which the screen words.
Nothing here is stored and nothing is estimated.

| Block | Data | `why` |
|---|---|---|
| `orders` | the placed orders that carry it with stages in the order's own route, ready, sent, on the shelf and left, plus the totals | `not_ordered` |
| `tempo` | per stage the packs an hour and the seconds over the dates' own window of 7 working days, beside the norm of the card | `no_scans`; inside a stage `no_scans`, `few_scans`, `no_norm`, `norm_hidden` |
| `made` | today, yesterday by the same minute, the last seven days by day | none: nothing made is the number 0 |
| `scrap` | the defects of 30 days, the packs scanned, the causes by count | `no_scrap` |
| `stock` | the components of ONE pack against the shelf, the order check's own lines | `no_bom` |
| `people` | who scanned it today by stage, in the plant's order of people | `no_right`, `no_scans` |

A norm of 1 on soldering is the form's default, so it reads as `no_norm`, and a
median needs the same number of intervals as everywhere (`tempo.MIN_INTERVALS`),
below it the stage says `few_scans`. The norm comes only to a reader with
`VIEW_ALL_LOGS` (`norm_hidden` otherwise), because the order picker already
withholds norms from the partner. The people come only to `VIEW_PRODUCTION`, and
a hidden person is left out below the stealth gate.

Tests: `tests/test_shipment_register.py`, `tests/test_shipment_edit.py`,
`tests/test_order_insight.py`.
