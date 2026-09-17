# Tests: philosophy, fixtures, the no-network rule, structural checks

`Backend/tests/` (pytest) and `Frontend/src/**/*.test.ts{,x}` (vitest). Both run in CI before deploy. How to actually run the backend suite (including inside the container) is in the `/backend-tests` skill.

Every test corresponds to a defect that actually shipped — the suite is a record of what went wrong, not a coverage exercise. When fixing a bug here, add the test that would have caught it and say in a comment what the symptom was; the symptom is the part nobody can reconstruct later. The single most valuable file is `tests/test_daily_export.py`: an inner join on a column the foreman panel never fills made the «Виробіток» sheet ship empty for months, with no error anywhere.

## Fixtures and the concurrency exception

Backend fixtures (`tests/conftest.py`) run each test inside a transaction that is rolled back, with `get_db` overridden to the same session, so tests leave nothing behind even when they fail mid-way. **`tests/test_concurrency.py` is the exception and has to be**: one transaction on one connection cannot exhibit a race, so those tests open real sessions, commit, and clean up after themselves. They force the interleaving rather than hoping for it — one session takes the row lock, the racer is started and asserted to be *blocked*, and only then does the first commit. `asyncio.gather` would usually interleave the same way and occasionally would not, which is the one thing a regression test may not do.

**The rollback covers the database and nothing else.** Redis is shared across the whole run, and `core/redis_client.py` builds one asynchronous client at import time whose pool binds each connection to the event loop that first used it — while every async fixture here is function-scoped. A pooled connection therefore outlives the loop it was opened on, and closing it raises `RuntimeError: Event loop is closed` at the *setup* of some later, innocent test. An autouse fixture in `conftest.py` empties the pool around every test with a synchronous `connection_pool.reset()`: synchronous because pytest-asyncio never awaits an async fixture for a sync test, and `reset()` rather than `disconnect()` because it drops the pooled objects without touching the dead transport. Before it existed, 29 test files had each grown a private copy of that cleanup and the Backend gate was red on dev for five days — nine copies suppressed the error and twenty did not, so it surfaced on a different test each week and read as a regression in whatever had just been edited (08–12.09.2026).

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

## Browser flows run on their own stack

**Every browser flow runs against the dedicated `docker-compose.e2e.yml` stack — its own compose project, its own database volume, `down -v` after — and never against the local dev database.** Two reasons, one old and one that batch «З» made permanent:

- **The backend suite shares the local dev database.** `tests/conftest.py` takes `engine` from `database.config`, and the isolation is one rolled-back transaction per test, so every row already in the database is visible to every test. Opening the foreman panel in a browser writes today's `shifts` row, and a presence toggle writes an `attendances` row; five date-sensitive attendance tests then failed and looked like a regression in whatever had just been edited (28.08.2026).
- **A station writes `stage_events`, and that table is append-only by design** (`a3f7d1c5e982`): one row per scan, a fact about a physical pack, RESTRICT on the pack so that deleting the pack cannot erase it, and no route that deletes a scan. Rows a Playwright run scanned into the dev database cannot be taken back by the application, and the dashboard, «Звірка» and the norms read them as the day's work from then on.

A throwaway stack has neither problem: bring it up, run the flow, `down -v`. It needs its own `name:` line for the reason `docker-compose.staging.yml` has one (`docs/staging.md`): without it both files land in the compose project named after the directory and share its volumes. It needs two settings the dev stack does not. **Printers on `MOCK`**, because no browser flow may print on a real roll. **A `FACTORY_LAN_CIDRS` that covers the docker network**, because a browser on the host reaches a published port through docker's gateway: the backend sees that address, not a `192.168.0.x` one, and without it the STATION and BIND gates refuse every station and phone request the flow makes.

**How to run it.** From `Frontend/`, with Docker running: `npx playwright install chromium` once, then `npm run e2e`. That one command builds the stack's own images (`prometheya-e2e-backend:local`, `prometheya-e2e-frontend:local`; the local app's images are never touched), starts Postgres and Redis, runs `scripts/e2e_seed.py` in a one-shot container (migrations, the `e2e_` fixtures, the kiosk password through `kiosk_service`, one session cookie per person), starts the backend and nginx on `http://localhost:3099`, runs the specs in `Frontend/e2e/` headless in Chromium, and ends with `down -v` whether they passed or not (`e2e/global-setup.ts`, `e2e/global-teardown.ts`). A failed spec leaves its trace and screenshot under `Frontend/e2e/.output/results/`. A run killed before its teardown is cleaned up by the next run's first step; by hand it is `docker compose -p prometheya-e2e -f docker-compose.e2e.yml down -v`, and the `-p` is not optional: compose ranks a `COMPOSE_PROJECT_NAME` set in the shell above the file's `name:`, and the e2e services share their names with the dev stack's.

**One published port that is not the browser's** («М», 18.09.2026). The stack also publishes the backend itself on `127.0.0.1:8099`, and exactly one caller may use it: the print-agent double in `Frontend/e2e/phone-print.spec.ts`. The agent routes refuse a request nginx has stamped `X-Forwarded-Proto: http`, and this stack serves no certificate, so through 3099 every agent call is refused by design — which is the rule working, not a bug to route around. A direct connection carries no such header at all, the case the routes allow for a developer's own uvicorn, so that is how the double dials in. Nothing else may: a browser goes through `BASE_URL`, exactly as a phone and a station do on the plant. The same flow seeds a second assembly table and an assembler of its own, because a table pointed at an agent printer prints nothing until that agent answers, and pointing the existing `e2e_asm` at one would have taken the wall's assembly flow and `mintUnits()` down with it.
