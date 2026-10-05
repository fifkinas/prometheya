# Warehouse: stock, Decimal, idempotent deduction

`BatterySpec` maps a battery name to material quantities. Stock is auto-deducted **only** in `foreman_service.process_offline_sync` (`POST /api/v1/foreman/sync-shift`), and only when that payload actually carries `work_logs`. Closing a shift via `POST /shift/{id}/close` does not touch stock — this asymmetry is easy to trip over. Note that no current client sends output through sync-shift (`WorkLogsTab` posts each row to `/shift/{id}/log` as it happens), so in practice this deduction does not fire. The answer to «should recording output move stock» came with Batch У: the write-off by scan («У-7», on the plant since 03.10.2026) charges each pack's components at its `assembled` scan, behind `warehouse_settings.auto_spend_by_scan` — off until the owner switches it on «Склад» after a stocktake, and while it is on the book's path returns early with a journal line, so the two writers never run together (`docs/orders.md`, «The write-off by scan («У-7»)»).

## The deduction is a target, not an increment

`material_transactions.shift_id` is what makes the sync safe to repeat. After a sync, the material charged to that shift equals what its output implies, so the same report arriving twice moves nothing the second time and a corrected report moves only the difference. The tablet retries a queued report every 30 s until the server answers, and a lost *response* is indistinguishable from a lost request — so a report that committed perfectly well comes back. Do not rewrite this as `current_stock -= amount`.

## Quantities are `Numeric(18, 4)` and `Decimal`, never float

The ledger has to agree with the sum of its own movements for as long as the plant runs, and the evidence that `double precision` could not do that is the code it forced: `STOCK_EPSILON = 1e-9`, needed because "already charged" and "should be charged" were the same number computed two ways and did not compare equal. Both are gone. The wire format is unchanged — FastAPI's encoder writes a `Decimal` as a JSON number — but **a route declaring a `response_model` with a Decimal field would serialise it as a string** and break the frontend's zod schema mid-shift; no warehouse route has one, and `tests/test_schema_contract.py` fails if that changes.

## Stock arithmetic happens in SQL

`SET current_stock = current_stock ± :delta` with the balance test in the same `WHERE`, never read-modify-write in Python. Two movements committing together used to lose one of them, and the "is there enough" check tested a value already stale by the time it committed, so both of two issues could pass it. PostgreSQL re-evaluates that `WHERE` against the committed row after waiting for the other writer, so exactly one wins. Pass `synchronize_session=False`: the new value comes from `RETURNING`, and leaving the ORM to synchronise makes it evaluate the expression in Python instead.

The automatic write-off skips a material it cannot deduct rather than failing — `tests/test_concurrency.py` covers the rest. Losing the shift's attendance, which is payroll, over a warehouse record is the wrong trade, and an `IntegrityError` from the CHECK constraint would abort the whole transaction.

## Routing

The warehouse router has no prefix of its own; `main.py` mounts it under `/api/v1/director`. Warehouse **writes** require `MANAGE_WAREHOUSE`; the two reads require `VIEW_WAREHOUSE`, which was split out of `VIEW_ALL_LOGS` so an HR manager could hold the attendance calendar without the stock — see «Two screens on one right» in `docs/auth.md`.
