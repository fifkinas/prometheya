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

When the book fires at all: only in `foreman_service.process_offline_sync` (`POST /api/v1/foreman/sync-shift`), and only when that payload carries `work_logs`. Closing a shift via `POST /shift/{id}/close` does not touch stock, and no current client sends output through sync-shift (`WorkLogsTab` posts each row to `/shift/{id}/log` as it happens), so in practice it does not fire. The write-off by scan («У-7», on the plant since 03.10.2026) charges each pack's components at its `assembled` scan, behind `warehouse_settings.auto_spend_by_scan` — off until the owner switches it on «Склад» after a stocktake — and while it is on the book's path returns early with a journal line, so the two never run together (`docs/orders.md`, «The write-off by scan («У-7»)»).

The book reads the bill of material by the card (since «Ж-4e», `d6a2f8c4b519`): each `battery_name` the report carries is turned into a card by `director_batteries.card_ids_for_names` — the current name, else the newest `battery_renames.old_name` — and that card's `battery_specs` lines are charged. A rename therefore moves nothing in the bill of material, the card keeps charging, and a report recorded before the rename and replayed after it charges what it charged the first time. The warehouse's own `/specs` writes and lists lines by `battery_id` too: `POST` takes the card's id (422 «Невідома батарея» for an id that names no card, one line per card and material by `uq_battery_specs_battery_material`), and `GET` shows the card's name as it reads now.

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

The warehouse router has no prefix of its own; `main.py` mounts it under `/api/v1/director`. **Writes** require `MANAGE_WAREHOUSE`: `POST /transaction`, `POST /transfer`, `POST /warehouses`, `PUT /warehouses/{id}` (rename, keeper, on/off, «Зробити основним»), and the picker `GET /warehouse/people`. **Reads** require `VIEW_WAREHOUSE`, which was split out of `VIEW_ALL_LOGS` so an HR manager could hold the attendance calendar without the stock — see «Two screens on one right» in `docs/auth.md`: `GET /materials` (with `stocks`), `GET /warehouses`, `GET /warehouse/transactions` and `GET /export/warehouse.xlsx`.

- **«Рухи»** (`GET /warehouse/transactions`): newest first; filters by warehouse (a switched-off one included — its history stays readable), material, type and Kyiv days; two weeks when no days are given, 92 at most (413 «Період не більше 92 днів»), `limit` ≤ 1000, and `total` beside the page, so the screen says «Показано N з M».
- **«Excel за період»** (`services/warehouse_export.py`): two sheets, «Залишки» (a column per warehouse and «Разом», as of the moment of the download) and «Рухи» over the period; both days required; the same 92-day bound and a row cap past which it answers 413 with the sentence the screen prints under the button. Built in `asyncio.to_thread` (invariant 21), the filename through `content_disposition()` (invariant 13).

## The screens

- **The control panel's «Склад»** (`WarehouseTab`): «Залишки» — a table with a column per switched-on warehouse and «Разом», search, and «Прихід», «Видати», «Повернення», «Перемістити» per row (`warehouse/StockPanel`); «Рухи» with its filters and the file (`warehouse/MovesPanel`); «Склади» (`warehouse/WarehousesPanel`); «Авто-списання», the «У-7» card. «Перемістити» is greyed, with the reason above the table, while there is one warehouse.
- **`/warehouse`**, the storekeeper's screen at the shelf (`WarehouseApp`): «Я на складі» (remembered on the device — a tablet bolted to a shelf stays in its warehouse; a remembered warehouse switched off since falls back to the default), a card per material with what lies HERE and the total, and the same four movements.
- Both share `warehouse/useStockActions` — one set of forms, so the two screens cannot drift apart. A refused movement keeps its form open with the server's sentence (invariant 29); a done one closes the form and the number on screen changes, flashing the row once (`useChangedRows`, nothing under `prefers-reduced-motion`). There is no «Успішно» toast — the number is the confirmation.
