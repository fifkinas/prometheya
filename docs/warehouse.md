# Warehouse: shelves, one writer, Decimal, idempotent deduction

Since «Ж-4a» (23.10.2026, migration `c8f2a6d4e193`) the plant's stock lies on **shelves**: one `material_stocks` row per material and warehouse, `quantity NUMERIC(18,4) >= 0`. `materials.current_stock` stays, as the maintained **total** — the sum of that material's shelves — so every reader that wanted one number (the battery card, the order reservation, the forecast) still reads one. **Σ shelves = total, for every material, at every commit** is the invariant the rest of this page serves; `scripts/check_stock_totals.py` is the gate that says so (CI runs it after the suite, `scripts/ci/backend.sh`).

## The warehouses

`warehouses`: a name (unique, never blank), a keeper (the person who issues and records, `keeper_worker_id` SET NULL + `keeper_name`), `is_default` (at most one, a partial unique index), `is_active`. The migration seeds **one** row, «Склад 1», the default, and puts every material's whole total on its shelf: nobody knew which material sat in which room, and a guessed split would be a lie on screen. The owner renames it, adds «Склад 2» and moves what belongs there with «Перемістити».

- **No row is ever deleted** — the foreign keys from the shelves and the ledger are RESTRICT and there is no delete route. A warehouse nobody uses is switched off; its history stays readable on «Рухи».
- **The default one** opens first in every form, and it is the one the scan write-off and the foreman's book charge — neither names a warehouse. It can be neither unset nor switched off (`ck_warehouses_default_active`, and the route refuses with the sentence that names the repair: make another one the default first).
- **Switching off needs an empty warehouse** — every shelf at zero — or the stock would sit somewhere no form can reach.
- Every change writes one «Склад» line to the action journal.

## The one writer

`services/warehouse_ledger.apply` is the only code that moves stock. One call, inside the caller's transaction, never committing:

1. **The total** — `UPDATE materials SET current_stock = current_stock + :delta WHERE id = :id AND current_stock + :delta >= 0 RETURNING current_stock` (invariant 6, `synchronize_session=False`). This statement takes the material's row lock, so every writer of one material queues here first.
2. **The shelf** — created on first touch by `INSERT … ON CONFLICT DO NOTHING` against `uq_material_stocks_pair` (invariant 8), then moved by the same rule. A shelf short while the total was not (the stock is on another warehouse) puts the total back and raises — nothing else has moved.
3. **The ledger row** — `material_transactions` with the warehouse, who recorded it (`actor_id` + `actor_name`) and who took or brought it (`counterparty_id` + `counterparty_name`). The ids go SET NULL when a card goes; the names stay, so the ledger keeps saying who.

A short shelf raises `InsufficientStockError` naming that shelf: «Недостатньо на «Склад 1»: залишок 12 рул, потрібно 100». After the caller commits, `warehouse_ledger.announce` sends the `warehouse` signal on the dashboard socket once.

**Before it there were three writers with three copies of the arithmetic**, and every new one was a fresh chance to break invariant 6:

| Former writer | What it did | Now |
|---|---|---|
| the manual movement, `warehouse_service.process_transaction` (`POST /director/transaction`) | SQL with the balance test — the one that was right | calls `apply` on the chosen warehouse |
| the write-off by scan, `scan_write_off.write_off_unit` («У-7») | a Python read-modify-write on the locked row | calls `apply` on the default warehouse, after clamping to that shelf |
| the foreman's book, `foreman_service._charge_shift_for_output` | its own SQL `UPDATE` | calls `apply` on the default warehouse |

A writer that must never refuse — the scan (a pack exists whatever the shelf says) and the book (it carries the shift's attendance, which is payroll) — clamps or catches before the refusal can reach its transaction.

## The movements

| Type | Sign | Who | Where |
|---|---|---|---|
| `IN` «Прихід» | + | optionally «До замовлення» (`order_id`, «У-6») | the chosen warehouse |
| `OUT` «Видача» | − | «Кому видаємо» — optional; a person with a chat gets the Telegram confirmation, as the foreman did before | the chosen warehouse |
| `RETURN` «Повернення» | + | «Хто повертає» — required (`ck_material_transactions_return_counterparty`; the route says «Вкажіть, хто повертає») | the chosen warehouse |
| `TRANSFER` «Переміщення» | − then + | — | two legs, see below |
| `AUTO_SPEND` | − | the scan or the book | the default warehouse; the route's schema refuses it from a client |

The sign is the server's, from the type; the client sends a positive amount. The counterparty picker is `GET /director/warehouse/people`: everybody not archived and not hidden, in «посада → прізвище → id» (invariant 28), sorted again on the screen with `compareWorkers`. It replaced the foreman-only list, because the person who takes a reel is whoever takes it. The old modal's `target_foreman_id` is still read as an issue's counterparty until every client sends `counterparty_id`.

**A transfer is two legs of one group** (`transfer_group` UUID; `ck_material_transactions_transfer_group`: a transfer leg — and only a transfer leg — carries one): `apply(−q)` at the source, `apply(+q)` at the destination, inside one `begin_nested`, so a failure in the second leg leaves the first to the rollback. The source's balance test is what refuses moving more than lies there; the total does not change. `stock_prediction` and the order reservation skip `TRANSFER` rows — moving a reel across the room is not consumption. The forecast also nets a `RETURN` against the issues of the same material (10 taken and 4 brought back is 6 used, floored at 0), so a return does not call the warehouse short. The Σ gate also checks that every group is exactly two legs summing to zero; a transfer with one leg is stock created or destroyed.

## The deduction is a target, not an increment

`material_transactions.shift_id` is what makes the book's sync safe to repeat. After a sync, the material charged to that shift equals what its output implies, so the same report arriving twice moves nothing the second time and a corrected report moves only the difference. The tablet retries a queued report every 30 s until the server answers, and a lost *response* is indistinguishable from a lost request — so a report that committed perfectly well comes back. Do not rewrite this as `current_stock -= amount` (invariant 7); since «Ж-4a» the difference goes through `apply`, unchanged in meaning.

When the book fires at all: only in `foreman_service.process_offline_sync` (`POST /api/v1/foreman/sync-shift`), and only when that payload carries `work_logs`. Closing a shift via `POST /shift/{id}/close` does not touch stock, and no current client sends output through sync-shift (`WorkLogsTab` posts each row to `/shift/{id}/log` as it happens), so in practice it does not fire. The write-off by scan («У-7», on the plant since 03.10.2026) charges each pack's components at its `assembled` scan (since «ЗВ-0a», 13.11.2026: at the pack's first scan, whichever ticked or unticked table makes it — the assembly scan on the full route), behind `warehouse_settings.auto_spend_by_scan` — off until the owner switches it on «Склад» after a stocktake — and while it is on the book's path returns early with a journal line, so the two never run together (`docs/orders.md`, «The write-off by scan («У-7»)»).

The book reads the bill of material by the card (since «Ж-4e», `d6a2f8c4b519`): each `battery_name` the report carries is turned into a card by `director_batteries.card_ids_for_names` — the current name, else the newest `battery_renames.old_name` — and that card's `battery_specs` lines are charged. A rename therefore moves nothing in the bill of material, the card keeps charging, and a report recorded before the rename and replayed after it charges what it charged the first time. The warehouse's own `/specs` writes and lists lines by `battery_id` too: `POST` takes the card's id (422 «Картки батареї з таким id немає — оберіть батарею зі списку» for an id that names no card, one line per card and material by `uq_battery_specs_battery_material`), and `GET` shows the card's name as it reads now.

**The cells line counts by itself** («Ж-10», 06.12.2026; the owner's «a» to card В-130). A card's needs are read in one place, `services/card_needs.needs_for`: the typed `battery_specs` lines plus, when the card names a cell (`cell_code`) whose model is linked to a material and the card has S and P, one line «that material × S·P» (`Decimal`). It is derived at read and never stored — a stored copy would need the link, the article and the editor kept in step — and a typed line for the same material wins. The link is «Матеріал складу» on the cell's card (`battery_cells.material_id`, `MANAGE_SYSTEM` like the rest of the cell form; an edit that leaves the key out keeps the link, so a form that predates it cannot unlink a cell). «Комплектуючі» on the battery card shows the derived line first, read-only — «Елементи {код} — {n} шт на виріб (за артикулом {S}S{P}P)» with «Задати вручну», which adds it as a typed line; a typed line for the cells' material reads «Задано вручну: {n} шт (за артикулом {S·P})»; a cell with no material says «Елементи не рахуються: модель «{код}» не прив'язана до матеріалу складу» with the link to the cell's card. Linking spends nothing: the write-off by scan stays behind `auto_spend_by_scan` and the book's early return is untouched; what changes at once is the order form's answer (`docs/orders.md`, `partial`).

A name freed by a rename and later given to a new card resolves to the new card, so a report recorded under the old card and replayed after that charges the new card's bill of material. It is left as is: the by-name book before «Ж-4e» did exactly the same, and a replay is the tablet retrying until the server answers, so it lands in that window only when a rename and a new card under the freed name happen while the tablet is still waiting.

A material the book cannot deduct is skipped with a log line rather than failing: losing the shift's attendance over a warehouse record is the wrong trade, and the next sync of the same report tries again once the shelf is restocked.

## Quantities are `Numeric(18, 4)` and `Decimal`, never float

The ledger has to agree with the sum of its own movements for as long as the plant runs, and the evidence that `double precision` could not do that is the code it forced: `STOCK_EPSILON = 1e-9`, needed because "already charged" and "should be charged" were the same number computed two ways and did not compare equal. Both are gone. The shelves are `NUMERIC(18,4)` like the total. The wire format is unchanged — FastAPI's encoder writes a `Decimal` as a JSON number, and `GET /director/materials` answers each material's `stocks` as `[{warehouse_id, quantity}]` numbers — but **a route declaring a `response_model` with a Decimal field would serialise it as a string** and break the frontend's zod schema mid-shift; no warehouse route has one, and `tests/test_schema_contract.py` fails if that changes. On screen a quantity goes through `amount()` (`features/control-panel/sections/orders/amount.ts`, the uk-UA comma, up to four places), never `toFixed(1)`; an input is `inputMode="decimal"` and takes a comma.

## Concurrency, proved

`tests/test_concurrency.py` runs real parallel transactions on committed rows: two issues from one shelf while the total could cover both (one wins, the other is told which shelf), a transfer whose second leg fails (the source untouched), a transfer and its reverse at once (no deadlock — each takes the material row before either shelf — and nothing lost). `tests/test_warehouses.py::test_shelves_add_up_to_the_total_after_any_run_of_movements` is the property test: 200 random receipts, issues, returns and transfers over three seeds, refusals included, and Σ shelves = total after every step.

## Hidden people

A movement names people, and a person in stealth (`is_hidden`) must not leak through the warehouse to somebody who may not see them. The gate is `warehouse_service.sees_hidden(viewer)` = `has_supervisor_authority` (rank 5 and up: «Керівник зміни», the director, the programmer). Below it:

- **a hidden person given by id is a missing one** — `_person(db, id, viewer=…)` answers the very 404 «Людину не знайдено…» a nonexistent id gets, for a counterparty and for a keeper; an archived person stays refused for everybody;
- **every person id the client sends is resolved through `_person` before anything is compared** — `update_warehouse` once compared the keeper id with the stored one first, so the hidden keeper's own id answered differently from another hidden id: an oracle;
- **«Рухи», its Excel sheet and «Склади» mask the name** — actor, counterparty, keeper — as «приховано», send no id, and replace the stored name inside the comment too. The flag is read at request time (`outerjoin(Worker)` on the ids), so hiding somebody hides their past movements at once and lifting it shows them again;
- **the picker lists nobody hidden**, for any viewer.

`tests/test_warehouses.py::TestHiddenPeople`.

## Routing and rights

The warehouse router has no prefix of its own; `main.py` mounts it under `/api/v1/director`. **Writes** require `MANAGE_WAREHOUSE`: `POST /transaction`, `POST /transfer`, `POST /warehouses`, `PUT /warehouses/{id}` (rename, keeper, on/off, «Зробити основним»), and the picker `GET /warehouse/people`. **Reads** require `VIEW_WAREHOUSE`, which was split out of `VIEW_ALL_LOGS` so an HR manager could hold the attendance calendar without the stock — see «Two screens on one right» in `docs/auth.md`: `GET /materials` (with `stocks`), `GET /warehouses`, `GET /warehouse/transactions` and `GET /export/warehouse.xlsx`. The foreman's take and return have their own door under `/api/v1/foreman/warehouse`, behind `SUBMIT_REPORTS` — «The foreman's phone» below.

- **«Рухи»** (`GET /warehouse/transactions`): newest first; filters by warehouse (a switched-off one included — its history stays readable), material, type and Kyiv days; two weeks when no days are given, 92 at most (413 «Період не більше 92 днів»), `limit` ≤ 1000, and `total` beside the page, so the screen says «Показано N з M».
- **«Excel за період»** (`services/warehouse_export.py`): two sheets, «Залишки» (a column per warehouse and «Разом», as of the moment of the download) and «Рухи» over the period; both days required; the same 92-day bound and a row cap past which it answers 413 with the sentence the screen prints under the button. Built in `asyncio.to_thread` (invariant 21), the filename through `content_disposition()` (invariant 13).

## The screens

- **The control panel's «Склад»** (`WarehouseTab`): «Залишки» — a table with a column per switched-on warehouse and «Разом», search, and «Прихід», «Видати», «Повернення», «Перемістити» per row (`warehouse/StockPanel`); «Рухи» with its filters and the file (`warehouse/MovesPanel`); «Склади» (`warehouse/WarehousesPanel`); «Авто-списання», the «У-7» card. «Перемістити» is greyed, with the reason above the table, while there is one warehouse.
- **`/warehouse`**, the storekeeper's screen at the shelf (`WarehouseApp`): «Я на складі» (remembered on the device — a tablet bolted to a shelf stays in its warehouse; a remembered warehouse switched off since falls back to the default), a card per material with what lies HERE and the total, and the same four movements.
- Both share `warehouse/useStockActions` — one set of forms, so the two screens cannot drift apart. A refused movement keeps its form open with the server's sentence (invariant 29); a done one closes the form and the number on screen changes, flashing the row once (`useChangedRows`, nothing under `prefers-reduced-motion`). A movement pressed with the device offline is refused at once and never goes out by itself when the link returns («АУ-1», 24.12.2026; `docs/frontend.md`, «A write that was refused is never reported as done»). There is no «Успішно» toast — the number is the confirmation.

## Smart registration by URL («Ж-4d»)

«Новий матеріал» on «Склад» opens with «Посилання на товар» and «Заповнити з сайту»: the storekeeper pastes the shop's link, presses the button (disabled while the field is empty, «Читаю сторінку…» while it runs), and the server reads the page. Nothing is fetched on a paste alone, and nothing is fetched by the browser.

- **What is read** (`core/urlfetch.py`, `parse_page`): `og:title` over `<title>`, `og:description` over `meta name="description"`, and `og:image` resolved against the page's final address. A `<title>` inside an `<svg>` is an icon's name and is skipped. `html.parser` only, so no script runs and no price is read — a page's `product:price`, its JSON-LD offer and the «1 450 ₴» in its body are all ignored on purpose (prices: «У-2c»). The title is cut to the 120 characters `MaterialCreate.name` takes.
- **What the form does with it**: the name goes into the form's own «Назва» field, editable like anything typed; a page without a title leaves what was typed alone and says so. The description is shown under the button **for reference only** — a material has no description column and «Ж-4d» adds no migration, so it is not an editable box whose text would never be saved. The photo is shown as a preview with «Зберегти фото з сайту», ticked by default.
- **The preview is a `data:` URL made on our server.** The panel's CSP is `img-src 'self' data: blob:`, so a picture on the shop's host could not be shown at all; `POST /fetch-info` fetches the photo once, runs it through the same decode a stored photo goes through (`prepare_photo`: JPEG, PNG, WebP, the pixel bomb guard) and answers its 512-pixel WebP thumbnail. A photo that fails — too large, not an image, a GIF — never fails the page: `image_preview` is empty and `image_note` says why in a sentence.
- **The photo is stored after the material exists, and only when the box is still ticked**: `POST /materials` first, then `POST /materials/{id}/photo-from-url` on the id it answered. That route looks the material up before anything leaves the server (404 «Матеріал не знайдено» costs no fetch), fetches the image again through the guard, and stores it exactly as an uploaded material photo is stored (`catalog_media_service.store`, the «Каталог» journal line, the same answer as the upload route via `stored_view`). Its failure is told in its own toast and does not undo the material — that write was accepted, and reopening the form to try again would make a second one (invariant 29).

**Rights and the bucket.** Both routes take `MANAGE_WAREHOUSE` first and `RateLimit("urlfetch", 30, 600)` second, as parameters, so a refused right spends nothing of the storekeeper's budget (`docs/auth.md`). One bucket for both: a material with its photo is two calls. The 31st call in ten minutes is 429.

**The guard** — the reason the module exists. A link a person types makes the SERVER fetch it, and to a fetcher with no guard `http://169.254.169.254/` (a cloud's metadata), `http://127.0.0.1:6379/` (our Redis) and `http://192.168.0.1/` (the plant's router) are pages like any other. So, on the first link and again on every redirect:

1. http or https, a host, and a port a shop serves pages on (80, 443, 8080, 8443);
2. an address typed into the link is checked as typed; a name is resolved once with `getaddrinfo` and **every** address it answers is checked — loopback, private, link-local (169.254.169.254 among them), unique-local, site-local, shared (100.64/10), unspecified, multicast, reserved, and the IPv4 inside an IPv4-mapped, NAT64, 6to4 or Teredo address. One bad address refuses the whole name: a name that answers one public and one private address is what a rebinding attack registers;
3. the connection goes to the address that was checked, never to the name again (DNS rebinding), with `Host` and the TLS SNI carrying the name, so the certificate is verified against it;
4. at most three redirects, each through 1–3 again; a redirect keeps its scheme or upgrades http to https;
5. ten seconds for everything after the lookup, checked before every receive — a server that drips a byte every nine seconds is cut off at ten; the route bounds the whole call (lookup included) at eleven;
6. 1 MiB for a page and 5 MiB for a photo, counted on the bytes as they arrive — Content-Length only refuses early, a server that declares a hundred bytes and keeps sending is cut off at the cap; a gzip body is inflated under the same cap;
7. the Content-Type: HTML for a page, an image for a photo.

HTTP/1.1 is spoken by hand rather than through `http.client`, whose blocking `readline` cannot be bounded in total. Two things a hostile page could make expensive after the deadline are bounded by construction (post-review, 23.10.2026): a chunked body is parsed incrementally, each byte once, with a 4 KiB ceiling on a chunk-size line; and a declared charset — the header's or the `<meta>`'s — reaches `bytes.decode` only if `codecs.lookup` names it one of utf-8, utf-16, windows-1251, cp1252, koi8-u, koi8-r, iso-8859-1, iso-8859-5; anything else (`punycode` decodes a megabyte in half a minute, in a thread `wait_for` cannot stop) is read as UTF-8 with replacement characters. The fetch runs in `asyncio.to_thread` (invariant 21).

| The answer | When |
|---|---|
| 422 «Посилання має починатися з http:// або https://» | not a web address |
| 422 «Адресу не вдалося відкрити — перевірте посилання» | any refused address or port, whatever the reason, AND a name that does not resolve — byte for byte the same body (security amendment, 23.10.2026): told apart, «no such name» and «a name inside» would map our network's names one guess at a time. The class, the host and the address go to the log only (`[URLFETCH]`, a warning) |
| 504 «Сайт не відповів за 10 секунд — спробуйте пізніше або заповніть картку вручну» | the deadline (for the photo, without the repair: the toast or the note adds «…в картці матеріалу») |
| 413 «Сторінка завелика (понад 1 МБ)» / «Фото завелике (понад 5 МБ)» | the cap |
| 415 «За посиланням не сторінка сайту» / «За посиланням не зображення» | the content type |
| 502 «Сайт відповів помилкою N — спробуйте пізніше або заповніть картку вручну» | a status other than 2xx after the redirects (the photo's, likewise, without the repair) |
| 502 (three more sentences) | a fourth redirect, a public address that would not connect, an answer that is not HTTP — none says anything about the inside, the guard having passed |

**Tests never touch the network.** `tests/test_urlfetch.py` replaces `getaddrinfo` and `create_connection` with an autouse guard that raises, and serves a pretend internet (`tests/urlfetch_fakes.py`: names → addresses, (Host, path) → bytes); the route tests replace only the `socket` that `core.urlfetch` sees, because the database and Redis are real sockets they need. The three parser fixtures are in `tests/fixtures/urlfetch/`.

## The foreman's phone

«Ж-4b», 23.10.2026. The foreman records what he took from the warehouse and what he brought back himself, on the «Склад» tab of the foreman panel. Before this, a take was written by the storekeeper by hand, after the fact, or not at all.

- **The routes** (`api/routers/foreman_warehouse.py`, mounted at `/api/v1/foreman/warehouse`) are all behind `SUBMIT_REPORTS`, the right that opens the panel, and none is behind `VIEW_WAREHOUSE`:
  - `POST /take` writes an `OUT` and `POST /return` a `RETURN`. The body is `{material_id, quantity, warehouse_id?, note?}`.
  - `GET /materials` is the picker, `[{id, name, unit}]` without a number of stock.
  - `GET /warehouses` lists the switched-on warehouses, the default first.
  - `GET /my-moves` is «Мої рухи».
- **The row** goes through `warehouse_ledger.apply` like every other movement:
  - The signed-in person is both the actor and the counterparty. The body carries no person id, so a phone cannot record a take in somebody else's name.
  - It goes to the default warehouse unless the body names one; a switched-off one is refused by name.
  - The quantity is positive with at most four places; the note is at most 500 characters.
  - An overdraw is refused with 409 and moves nothing. A `VIEW_WAREHOUSE` holder (the «Бригадир» bundle) reads the shelf's own sentence with its remainder. Anybody else, a senior with `SUBMIT_REPORTS` alone, reads «Недостатньо «…» на складі — зверніться до комірника» with no number in it, because the remainder is stock (`SHORTAGE_WITHOUT_STOCK`, a security amendment of 23.10.2026).
  - `shift_id` stays empty. The book's target counts only its shift's rows, so a take never nets against the book.
- **A return is capped at what is out on him** (`foreman_warehouse.outstanding`, from the review of 23.10.2026). Before the cap, anybody with `SUBMIT_REPORTS` could put any amount of a material he never took on a shelf before a storekeeper saw it, and `recheck_short` turned short orders green on it.
  - What is out on him is every `OUT` with him as the counterparty, by any path (his own phone takes and the storekeeper's issues to him), less every `RETURN` from him. It is counted per material and per warehouse, and read under the material's lock, which every write of that material waits for.
  - Over the cap, the answer is 409 «Повернути можна не більше, ніж узято на вас: 2,5 м з цього складу». With nothing out it is the same sentence with 0 and «— повернення оформлює комірник». The number is his own, so the sentence discloses no stock.
  - The twin look-up runs first, so a retry of the return that used the cap up still answers its row.
  - **Material taken before «Ж-4a» cannot be returned by phone.** Those rows name no counterparty id (`c8f2a6d4e193` did not backfill them), so they count for nobody, and the storekeeper records such a return on the panel.
- **A retry is the same movement.** The same person, material, warehouse, type and quantity within 60 seconds (`DEDUPE_SECONDS`) answers the row already written: 200, the same body, nothing written, nothing sent.
  - The case it covers is a phone that lost the answer to «Записати видачу» and was pressed again. Two real takes of the same amount within one minute are rarer than that retry, so no migration and no client key were added.
  - The look-up runs after the material's row is locked (the warehouse `FOR SHARE` first, then the material, as `process_transaction` does). Two taps in flight at once are therefore one movement (`tests/test_concurrency.py::test_a_double_tap_on_the_foremans_phone_is_one_take`).
  - A different quantity, the other type, or the 61st second is a new row.
  - An issue the same person wrote from the panel to somebody else is never the twin, because the counterparty must be himself.
  - There is no offline queue. A stock write is something the foreman sees answered. A network failure keeps the form open with «Немає зв'язку - перевірте «Мої рухи», перш ніж повторити» and reads «Мої рухи» again, because a lost answer may hide a written row. Pressed while the phone itself is offline it says «Немає мережі: нічого не надіслано…» at once and is not written later by itself (`networkMode: 'always'`, «АУ-1»).
- **After the commit nothing answers with an error** (`_after_the_write`). Three steps run once the row is committed: the storekeepers' prompt, the panels' refresh (`warehouse_ledger.announce`), and a return's re-check of short orders (`order_service.recheck_short`, «У-6»). A failure in any of them is a `[WAREHOUSE]` warning in the log, and the answer is still the row. A 5xx there would tell the phone the take was not written, and a retry after the dedupe window would write a second one.
- **The storekeepers are asked to confirm.** Every new movement sends `warehouse_confirm` (`telegram_service.send_warehouse_confirmation` with `recorded_by`). It goes to each `MANAGE_WAREHOUSE` holder with a chat who has not muted it, and never to the actor himself.
  - The message says who records it from the phone, «видачу зі складу» or «повернення на склад», which warehouse, how much of what, and the note, with the button «✅ Підтверджую».
  - A hidden foreman appears as «приховано» to a recipient below the stealth gate.
  - The button is the bot's existing `confirm_tx_{id}`. `auth_bot.callback_confirm_tx` prefixes the row's comment with «[ПІДТВЕРДЖЕНО]» once, in SQL, so two storekeepers pressing together stamp it once, and edits the message («ВИ ПІДТВЕРДИЛИ ЦЕЙ РУХ» on a phone move, «ВИ ПІДТВЕРДИЛИ ОТРИМАННЯ!» on an issue).
  - **«Підтвердження в Telegram — хто може натиснути».** A callback's data is whatever the client sends, so until this amendment (23.10.2026) anybody holding one message from the bot could confirm any row by its id. The presser is now resolved by `from_user` to the one live person with that `tg_chat_id`; nobody, or two people, means a refusal. On a phone move (`actor_id == counterparty_id`) only a `MANAGE_WAREHOUSE` holder who is not the actor may press. On the storekeeper's issue (`OUT`) only its counterparty may press. Anything else answers «Це підтвердження не для вас», leaves the row untouched and logs a `[BOT]` warning with the Telegram id and the row. A second press on a stamped row answers «Вже підтверджено» and edits nothing (`auth_bot._may_confirm`, `tests/test_auth_bot.py`).
  - Two consequences of that rule. A storekeeper who issues to himself from the panel still receives the issue prompt, but only another storekeeper can confirm it. A row written before «Ж-4a» carries no counterparty and can no longer be confirmed from an old message.
  - Because the stamp in the comment is the confirmation, **a note containing «[ПІДТВЕРДЖЕНО]» is refused** (422); otherwise a foreman could confirm his own take.
- **«Мої рухи»** shows the signed-in person's last 20 takes and returns about himself, newest first, over the last 92 days (the `timestamp` index first).
  - Each line has the type, material, quantity, warehouse, time, the note without the stamp, and `confirmed`, which means the stamp is present.
  - Issues the storekeeper made to him are not in it; they are in «Рухи».
- **The screen** is `TabletApp/components/tabs/ForemanWarehouseTab.tsx` with `TabletApp/components/modals/ForemanMoveModal.tsx`. «Взяв зі складу» and «Повернув на склад» open one form, whose button says «Записати видачу» or «Записати повернення». It has:
  - the material, sorted with `localeCompare(_, 'uk')`;
  - the quantity (`inputMode="decimal"`, a comma accepted);
  - the warehouse, only when more than one is switched on;
  - the note.

  A refused write keeps the form open with the server's sentence (invariant 29). A written one closes it and «Мої рухи» refreshes; the new line on top is the confirmation, and there is no «Успішно» toast. Quantities on screen go through `amount()`.
