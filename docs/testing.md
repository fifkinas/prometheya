# Tests: philosophy, fixtures, the no-network rule, structural checks

`Backend/tests/` (pytest) and `Frontend/src/**/*.test.ts{,x}` (vitest). Both run in CI before deploy. How to actually run the backend suite (including inside the container) is in the `/backend-tests` skill.

Every test corresponds to a defect that actually shipped — the suite is a record of what went wrong, not a coverage exercise. When fixing a bug here, add the test that would have caught it and say in a comment what the symptom was; the symptom is the part nobody can reconstruct later. The single most valuable file is `tests/test_daily_export.py`: an inner join on a column the foreman panel never fills made the «Виробіток» sheet ship empty for months, with no error anywhere.

## Fixtures and the concurrency exception

Backend fixtures (`tests/conftest.py`) run each test inside a transaction that is rolled back, with `get_db` overridden to the same session, so tests leave nothing behind even when they fail mid-way. **`tests/test_concurrency.py` is the exception and has to be**: one transaction on one connection cannot exhibit a race, so those tests open real sessions, commit, and clean up after themselves. They force the interleaving rather than hoping for it — one session takes the row lock, the racer is started and asserted to be *blocked*, and only then does the first commit. `asyncio.gather` would usually interleave the same way and occasionally would not, which is the one thing a regression test may not do.

`make_worker` sets `tg_chat_id` for management roles on purpose — without it `get_current_user` returns 403 (Telegram is the second factor) and every management test would fail for the wrong reason.

## Nothing leaves the machine during a test run

An autouse fixture stubs `telegram_service.send_message`, the single point every outbound message goes through. `AUTH_BOT_TOKEN` in the container is the factory's *live* bot, and closing a shift, syncing one and requesting a login all notify admins in the background — the suite was posting to api.telegram.org on every run, and a fixture that happened to carry a real `tg_chat_id` would have messaged the plant's management. Tests marked `own_transport` are exempt because they replace httpx itself; `tests/test_notifications.py` is the only one.

## Structural checks

Seven checks are structural rather than behavioural, because the properties they defend cannot be expressed in a type:

1. Query-key literals may appear only in `queryKeys.ts`.
2. The two themes must declare the same tokens.
3. The `admin-code` header must not be read anywhere (checked over the AST, so comments and docstrings recording the history are fine).
4. Neither export service may grow its own copy of the payroll merge rule (`core/timesheet.py` is the only home).
5. `scheduler_service` must not contain a Telegram URL — that would mean notifications without retries again.
6. Every named constraint must have a Ukrainian message in `CONSTRAINT_MESSAGES`.
7. Warehouse quantities must arrive on the wire as JSON numbers (no `response_model` with a Decimal field).
