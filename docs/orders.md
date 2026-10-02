# Orders («Замовлення»)

The orders from Dnipro: the customer sends the components, the plant builds the
packs and ships them back. Until October 2026 an order lived in Google Drive and
Excel; from Batch У it lives here. Designed 02.10.2026 («Batch У» in the plan);
this file describes what is built and grows with each item.

| item | what | state |
|---|---|---|
| У-M | the migration: the orders' rows, the partner's post | on dev |
| У-1 | «Менеджер замовлень» — the partner's post and panel | on dev |
| У-2 | the order: placed, corrected, shipped, cancelled; the files; the word to everyone | on dev |
| У-6 | the components: totals from the bill of material, the stock answer, «Довеземо до», arrivals booked to an order | on dev |
| У-3, У-4, У-5, У-7 | progress bar and ETA, pick by order, norm clock, write-off by scan | planned |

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
  `scrapped` and `defect` (`order_reads.LIVE_EXCLUDED`). A spare printed over
  the order is made too. This is the floor a correction cannot go below.
- **ready** — through ВТК (`current_stage = ready`).

`production_order_revisions` — revision 0 is the placement; every correction
adds one with `changes` (`[{field, battery_id?, old, new}]`) and an optional
`note`. The words («3S4P: 1000 → 1500 шт», «термін: 20.10.2026 → 25.10.2026»)
are composed on the server (`order_reads.change_line`) and shared by the panel
and Telegram, so the two cannot say it differently.

`production_order_files` — `invoice` or `other`, ≤ 5 MiB, ≤ 10 an order, kept
as bytea like `catalog_media` (the nightly dump carries them; the weight is in
`docs/backups.md`).

## The rules

| act | who | refused when |
|---|---|---|
| place | `MANAGE_ORDERS` | no customer; no item; > 50 items; a duplicate article; a quantity outside 1…100 000; a due date in the past; an article that does not exist; the shelf is short and `acknowledge_short` is not set (409) |
| «Довеземо до» | `MANAGE_ORDERS` | the order is not in work; the date is in the past; the note is over 300 |
| correct | `MANAGE_ORDERS` | shipped or cancelled; a quantity below what is made; removing an article that has made packs; nothing changed |
| cancel | the placer while nothing is made; `APPROVE_ORDERS` any time | no reason; shipped or cancelled |
| ship («Відвантажено») | `APPROVE_ORDERS` | any article with `ready < quantity` — the sentence names the article and the count |
| attach a file | `MANAGE_ORDERS` | cancelled; over 5 MiB; empty; not PDF / PNG / JPEG / xlsx / docx by its bytes; the eleventh |
| delete a file | `MANAGE_ORDERS` | the order is not in work — a shipped order keeps its papers |

Every refusal is a Ukrainian sentence from `order_service`; the panel draws it
in place and keeps no copy of the rule. What a viewer may press arrives with the
order as `acts` (`may_edit`, `may_cancel`, `may_ship`, `ship_refusal`), so a
greyed «Відвантажено» says why beside it.

Writes lock the order row (`SELECT … FOR UPDATE`), so two corrections cannot
both read revision N and both write N + 1.

## Components and the shelf («У-6»)

`services/order_stock.py` — a pure read, no writes, so the form, the list, the
order page and the warehouse picker all ask the same function.

- **Needed** = Σ quantity × `battery_specs.quantity_per_unit` per material, over
  `battery_specs.battery_id` (the card's «Комплектуючі»), in the material's own
  unit — metres of strip are decimals. An article with no spec rows makes the
  answer `unknown`, and the sentence names it with the way to fill it
  («Батареї → картка → Комплектуючі»).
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

**Placing short.** The form's «Перевірити склад» is `POST /orders/check` (a
read). «Розмістити замовлення» without a fresh check of the same rows checks
first and stops on a short answer; the button then reads «Розмістити попри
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
«рахунок.exe.pdf». The route reads at most 5 MiB + 1 bytes of the body. Download
is always `Content-Disposition: attachment` with `Cache-Control: private,
no-store`; `nosniff` is global.

The kind (`invoice` / `other`) is a query parameter, because the panel's upload
helper sends the file alone, as every other upload on the site does.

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
(`PANEL_SECTIONS` and `nav.ts`). A list by status — «У роботі» (due date first,
undated last), «Відвантажено», «Скасовано» (newest first) — each row the whole
order in one read: number, customer, the items in one line, placed, due (in red
when gone by on an order in work), «готово N з M», and the last correction in
words. «Нове замовлення» is a page, not a modal: the customer (prefilled from
the newest order), the customer's number, the due date, the articles from
`GET /orders/articles` grouped by cell maker with a search, the quantities, a
note, and the files, which are attached right after the order is placed — a file
that fails then is named on the order page; «Склад» under the items checks the
shelf before anything is placed. The order page: the items with a count per
stage (the spoiled columns only when one is not zero), the acts, «Склад» (the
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

`GET /foreman/orders/active` reads the placed orders, due first.
