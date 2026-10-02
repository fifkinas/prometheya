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
| У-3…У-7 | progress bar and ETA, pick by order, norm clock, components, write-off by scan | planned |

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
| place | `MANAGE_ORDERS` | no customer; no item; > 50 items; a duplicate article; a quantity outside 1…100 000; a due date in the past; an article that does not exist |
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
the placers, the foremen and the plant — and never to the actor. Each is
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
that fails then is named on the order page. The order page: the items with a
count per stage (the spoiled columns only when one is not zero), the acts, the
files, and the history.

`GET /orders/articles` exists because the catalogue read is `VIEW_ALL_LOGS` and
the partner holds only `MANAGE_ORDERS`; it answers the active cards with what
the picker needs and nothing else.

**Live.** The plant's panels refetch on the dashboard socket. The partner signs
in from outside the plant, where the socket handshake is refused to a holder
without `view_all_logs`, so the section also polls every 30 s and on focus.

`GET /foreman/orders/active` reads the placed orders, due first.
