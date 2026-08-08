# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

Prometheya ERP — a shop-floor production management system for a battery manufacturing plant. Two apps in one repo, orchestrated by Docker Compose from the repo root:

- `Backend/` — FastAPI + async SQLAlchemy 2.0 + PostgreSQL + Redis, plus a separate Telegram bot process (`auth_bot.py`).
- `Frontend/` — React 19 + TypeScript + Vite, served by nginx in production.

## Language policy — read this before writing a single line

Two languages, split by audience. Getting this wrong is a real bug, not a style nit: the people using this system are Ukrainian factory workers.

**English** — everything only developers ever read:
- code comments and docstrings
- variable, function, class, file, and branch names
- commit messages, PR descriptions, this file
- migration docstrings
- conversation with the user

**Ukrainian — and only Ukrainian** — everything a human at the factory can see:
- every UI string: buttons, labels, placeholders, headings, menus, tooltips
- validation messages, toasts, confirmation dialogs, empty states
- API error text in `HTTPException(detail=...)` — it is rendered straight to the user
- Telegram bot messages
- Excel report headers and sheet names (`Виробіток`, `Явка`, …)
- printed label text
- anything stored in the database that a person reads

Not Russian. Older files still contain Russian comments and a few Russian UI strings — replace them with Ukrainian when you touch that code, don't add more.

Rule of thumb: **if a worker, foreman, or director can see it, it is Ukrainian. Everything else is English.**

Log messages are for developers, so English — but keep them greppable against the Ukrainian UI they describe.

**CI enforces this.** `python3 scripts/check_comment_language.py` fails the build on Cyrillic in developer-facing text, and runs in `quality-control` before the tests. Until it existed this section was a document rather than a rule, and it had drifted to 878 comment lines across 98 files — most of them written *after* the policy was agreed. Three things are checked:

- **comments and docstrings** in `Backend/` and `Frontend/src` (`.py`, `.ts`, `.tsx`);
- **test names** — the description passed to `describe`/`it`/`test` in a `*.test.ts(x)` file. Those are string literals, so the comment rule cannot see them, and 76 of them were Ukrainian while the check reported everything clean;
- **comments in the infrastructure files** — `docker-compose.yml`, both Dockerfiles, `prestart.sh`, `nginx.conf`, `.dockerignore`, `.npmrc`, the tsconfigs, `.gitattributes`, the three `.gitignore` files, both `requirements` files and `.github/workflows/deploy.yml`, listed explicitly in `INFRA_FILES`. The first sweep covered only source files, which left the ones somebody reads at three in the morning when a deploy has failed — and several of those were in *Russian*.

Deliberately **not** checked, and Ukrainian on purpose: `Frontend/index.html` and `public/manifest.json` (page title and app name, which a worker sees), the `.md` documents, and the `echo` lines in `deploy.sh` and `deploy.yml` — progress output for whoever is deploying the factory and watching it happen. Only the `#` comments in those two are checked.

Ukrainian **in quotes** is allowed and encouraged: naming the string a worker actually sees is the clearest way to describe it. Text inside `'…'`, `"…"`, `` `…` `` or `«…»` is exempt, so both of these pass:

```python
# Fallback for a plain "Ні"
# A single shared string put "Оберіть посаду" under the name field.
```

Outside test names, the checker never reads a string literal: those are the UI and are supposed to be Ukrainian. Ukrainian *inside* a test stays Ukrainian too — `getByText('ЗМІНУ ЗАКРИТО')` is asserting real UI text.

## Commands

All paths below are relative to the repo root (the directory holding `docker-compose.yml`).

```bash
# Full stack (db, redis, backend, bot, frontend)
docker-compose up -d --build
docker-compose logs -f backend
./deploy.sh                  # prod: copies Backend/.env.prod over Backend/.env, rebuilds, restarts

# Frontend (port 5173 in dev, 3000 -> nginx:80 in Docker)
cd Frontend
npm install
npm run dev
npm run build                # tsc -b && vite build — build fails on type errors
npm run lint
npm test                     # vitest run
npm test -- Modal            # a single file / pattern
npm run test:watch

# Backend — run from inside Backend/ so `from core...`, `from api...` resolve
cd Backend
uvicorn main:app --reload --port 8000
python auth_bot.py           # Telegram bot, separate process

# Backend tests — need db + redis up (they use the real schema)
pip install -r requirements-dev.txt
python -m pytest                       # everything
python -m pytest tests/test_daily_export.py -q
python -m pytest -k "ownership"        # by name

# `docker compose exec backend pytest` does NOT work on its own: .dockerignore
# keeps tests/, pytest.ini and requirements-dev.txt out of the image
# deliberately, so pytest itself is not installed either. Copy them in first.
docker compose cp Backend/tests backend:/app/
docker compose cp Backend/pytest.ini backend:/app/
docker compose cp Backend/requirements-dev.txt backend:/app/
docker compose exec -T backend pip install -q -r /app/requirements-dev.txt
docker compose exec -T backend python -m pytest -q

# The backend image bakes the code in, so after editing anything under Backend/
# rebuild before running tests against it:
docker compose up -d --build backend

# Does a migration survive a database that is already broken? (See "Migrations".)
docker compose cp scripts/check_migration_repairs.py backend:/app/
docker compose exec -T -w /app backend python check_migration_repairs.py

# Does the nightly backup restore? (See "Database backups are encrypted".)
# Must run in the backend container: it is the client version there that matters.
docker compose cp scripts/check_backup_restore.py backend:/app/
docker compose exec -T -w /app backend python check_backup_restore.py

# Migrations (from Backend/, DATABASE_URL must be set)
alembic revision --autogenerate -m "message"
alembic upgrade head
```

### Type-checking

Use `tsc -b`, never bare `tsc --noEmit`. `Frontend/tsconfig.json` is a solution
file (`"files": []` plus `references`), so `tsc --noEmit` compiles **zero files**
and exits 0. CI carried that mistake for months: the "strict type check" gate
that `deploy` depended on could never fail. There are three referenced projects —
`tsconfig.app.json` (the app), `tsconfig.node.json` (build configs),
`tsconfig.test.json` (tests, the only one with node types).

### CI

`.github/workflows/deploy.yml` runs two jobs before `deploy`, which `needs` both:
`quality-control` (`tsc -b --force`, eslint at `--max-warnings=0`, the comment
language guard, vitest, production build) and `backend-tests` (postgres + redis
service containers, `alembic upgrade head` from empty, pytest, and
`scripts/check_migration_repairs.py` — migrating a deliberately damaged
database, and `scripts/check_backup_restore.py` — restoring the nightly backup,
which needs a Postgres client whose major matches the service container's).

**Node version: `Frontend/.nvmrc` is the one place that says it, and
`Frontend/.npmrc` sets `engine-strict=true` so a wrong one fails at install.**
CI reads `.nvmrc` through `node-version-file`, and `Frontend/Dockerfile` pins the
same major. The workflow used to hardcode `20` while `package.json` requires
Node 22+: `npm ci` installed jsdom 30 and undici 8 anyway — an engine mismatch is
only a warning by default — and the run then died eight times over with

    TypeError: webidl.util.markAsUncloneable is not a function

which names neither Node nor the version. undici reads that symbol from
`node:worker_threads`, where it does not exist before Node 22. Nothing about it
was reproducible locally, because local was Node 26.

So: **"green on my machine" says nothing about CI unless the Node major matches.**
To check a change against the version CI actually runs, without installing it:

```bash
docker run --rm -v "$PWD/Frontend:/src:ro" -w /work node:24 bash -c \
  'cd /src && tar cf - --exclude=./node_modules --exclude=./dist . | (cd /work && tar xf -); \
   cd /work && npm ci && npx tsc -b --force && npm run lint -- --max-warnings=0 && npm test && npm run build'
```

### The database enforces the rules, not only the code

Until migration `d3f1a70c9e42` this schema had two unique constraints — both
incidental, from `unique=True` on a column — and **no CHECK constraints at all**.
One shift per foreman per day, one timesheet row per worker, stock is not
negative, hours are hours: every one of those lived only in Python, on one code
path, and none of them held when two requests raced.

So: **a rule about what the data may be belongs in the schema.** The service
layer still checks it — that is what produces a Ukrainian 422 a person can act
on — but the constraint is what makes it true.

- **Natural keys**: `shifts(foreman_id, date)`, `attendances(shift_id, worker_id)`,
  `battery_specs(battery_name, material_id)`. Insert against these with
  `INSERT … ON CONFLICT` (`pg_insert` from `sqlalchemy.dialects.postgresql`),
  never select-then-insert. Two shifts for one foreman did not merely duplicate:
  both call sites read the shift with `scalar_one_or_none()`, so from that moment
  the panel answered **500 to every open and every close** of that day.
- **Anything that violates a constraint reaches the user through
  `CONSTRAINT_MESSAGES` in `main.py`** as a Ukrainian sentence and a 409/422, not
  the generic 500. `tests/test_schema_contract.py` fails if a constraint is added
  without a message.
- Value CHECKs cover `shifts.status`, `workers.system_role` and
  `material_transactions.tx_type` — closed sets, every writer of which is in this
  repository. **`work_logs.task_type` is deliberately not constrained**: today's
  code always writes a `TaskType` value, but the column has years of history
  written by code that did not, and a repair step would have to guess at content
  nobody here can see.
- `default=` in a model is **client-side** — SQLAlchemy fills it in as the ORM
  builds the INSERT, and it does not exist in the database. Columns that matter
  carry `server_default` as well.

### Migrations

Alembic is the sole source of truth for schema. `Base.metadata.create_all` has been removed from `main.py`; `Backend/prestart.sh` runs `alembic upgrade head` as the container ENTRYPOINT before uvicorn starts. On a pre-existing database with no `alembic_version` **row**, prestart stamps the baseline (`c5e4c87f84ab`) first, so the factory DB adopts migrations without manual steps.

**A migration that fails is the factory not starting.** `prestart.sh` is the
ENTRYPOINT, so `alembic upgrade head` runs before uvicorn does — at six in the
morning, on a shift day, against data nobody here can inspect. Two rules follow:

1. **Repair, then constrain, in the same migration.** Backfill the NULLs, clamp
   the out-of-range values, map the unknown enum values, merge the duplicates —
   and only then add the constraint. Never delete a row that carries
   information: `d3f1a70c9e42` merges duplicate shifts by moving their output and
   timesheets onto the survivor, and re-parents the audit trail before dropping a
   duplicate timesheet row. Every repair prints how many rows it touched.
2. **Prove it on a broken database.** `alembic upgrade head` from empty proves
   nothing — an empty database satisfies every constraint ever written.
   `scripts/check_migration_repairs.py` builds a scratch database at the previous
   revision, damages it every way the constraints would reject (duplicate shifts
   with output on both, a NULL presence flag, a 99-hour day, `NaN` stock, an
   `AUTO_SPENT` typo), migrates it, and checks the repairs preserved the data. It
   runs in CI.

## Architecture

### Three clients, one backend

`Frontend/src/App/App.tsx` routes by device role, not by user:

| Route | Device | Purpose |
|---|---|---|
| `/` | phone | worker self-registration / login (scans the tablet's QR) |
| `/tablet` | wall-mounted tablet | kiosk: shows QR, prints labels |
| `/foreman-dashboard`, `/foreman-confirm` | tablet | foreman shift entry |
| `/director`, `/hr-dashboard`, `/warehouse` | desktop | management dashboards |
| `/tv` | shop-floor display | leaderboard |

### QR pairing over WebSocket — the central mechanism

The tablet has no keyboard login. `useTabletCore.ts` opens `/ws`, sends `{action:'get_qr'}`, receives a `session_id`, and renders it as a QR code. The worker scans it with a phone, which opens `/` and posts `session_id` to `/api/v1/auth/login` or `/register`. The backend then looks up that tablet's socket in `ConnectionManager.sessions` (`services/ws_manager.py`) and pushes `auth_success` with the worker's name and `today_prints`, advancing the tablet's UI. The tablet uses `today_prints[role]` to pre-fill the label counter's starting number.

Label printing itself also goes over the same socket (`{action:'print'}`), not over HTTP.

### Label printers

Two Godex printers are identified by hardcoded USB serial numbers in `services/printer_service.py` (`SERIAL_PEOPLE`, `SERIAL_BATTERIES`), resolved to `/dev/usb/lpN` by scanning `/sys/class/usbmisc/lpN/device/serial`. EZPL command strings are encoded **cp1251** for Cyrillic. Jobs flow through a single `asyncio.Queue` drained by `print_worker()`, started in the FastAPI lifespan. If the target printer is missing, `_attempt_print` fails over to the other one.

`PRINTER_DEVICE` / `PRINTER_BATTERIES` default to `"MOCK"`, which emulates printing — that is what you get off-hardware. `docker-compose.yml` runs the backend `privileged: true` with `/dev` and `/sys` bind-mounted for the real thing.

### Shift lifecycle and the merge

Status flows `draft` → `closed` → `exported`.

Several foremen each get their **own** `Shift` row for the same date and independently mark attendance for overlapping sets of workers. Reconciliation happens in `services/scheduler_service.py`:

- `execute_export_for_date` merges the day's closed shifts, builds Excel, uploads to Google Drive, Telegrams the admins, and flips the shifts to `exported`.
- `check_and_spam_conflicts` runs every 10 minutes but returns immediately unless the hour is 17 — it pressures foremen to agree before the 17:40 export.
- `catch_up_missed_exports` runs 5 seconds after boot and exports any still-`closed` day, so a server that was down over an evening self-heals.

**The merge rule lives in `core/timesheet.py` and nowhere else.** Presence comes from the **most recently submitted** record; hours come from the **minimum among the records that say present**. That last qualifier is the whole subtlety: a minimum over *all* records would let an earlier absence's zero win, so a worker marked present for a full day by the foreman who closed last would be paid nothing, with the timesheet still showing them present. `consolidate_attendance` was written twice — once in the 17:40 export and once in the admin's on-demand export — and the two copies happened to agree while nothing kept them agreeing. They are the same day's payroll in two documents. `tests/test_timesheet_merge.py` pins the rule and asserts neither service has grown its own copy again.

Closing a shift goes through `POST /foreman/sync-shift`, not `POST /shift/{id}/close` — no client calls the latter. Its payload replaces the shift's output **only when it actually carries `work_logs`**; an empty list means "leave the output alone", because the panel records output during the shift via `/shift/{id}/log` and sends `work_logs: []` at close. Treating that empty list as authoritative deleted every output row on the shift, so the act of closing a shift erased what it had produced — and the «Виробіток» sheet came out empty again, this time with the rows genuinely gone rather than merely unjoined. `tests/test_shift_close.py`.

Which workers a foreman may see is decided by `foreman_service.get_allowed_workers` — management roles are filtered out, and `senior_welder`/`senior_solderer` see only their own specialization.

### Auth — two independent schemes

A signed cookie is the **only** way to identify a user. The `admin-code` header path is gone — do not reintroduce a "code in a header" shortcut; unique codes are sequential (001, 002, …) and were effectively a public password.

**Workers — QR only** (`api/routers/auth.py`). JWT in an HttpOnly cookie named `worker_code`, `ACCESS_TOKEN_EXPIRE_MINUTES` (default 12 h). Workers have no password; registration does a "smart merge" onto an existing name-matched row a foreman created earlier.

`POST /login` and `POST /register` **require a live QR session** — `require_qr_session()` rejects with 401 otherwise. QR sessions live in `services/ws_manager.py` (process memory, keyed to the tablet's socket):

- created by `{action:'get_qr'}` with `secrets.token_urlsafe(12)`, TTL `QR_SESSION_TTL` (120 s);
- **claimed** on the phone's first `GET /auth/check?session_id=…`, which extends the deadline to `QR_CLAIM_TTL` (600 s) so there is time to fill in the form;
- **consumed** by `send_auth_success` — one login per QR, no replay;
- destroyed when the tablet's socket drops, and capped at `MAX_SESSIONS_PER_SOCKET`.

The tablet therefore **must** keep reissuing its QR; `useTabletCore.ts` does this every `QR_REFRESH_MS` (90 s) while on the QR screen. If you lengthen the refresh interval past the TTL, workers will scan dead codes.

**Management — password + real Telegram 2FA** (`api/routers/foreman.py` → `services/foreman_service.py`). `POST /request-auth` checks code + password against Redis limits (`rate:`, `fails:`, `lockout:`; 3 bad attempts = 15-minute lockout) and returns a **`poll_token`**. A *separate* `confirm_token` goes only to the Telegram DM. `/confirm-auth/{confirm_token}` approves; `/auth-status/{poll_token}` hands back the cookie and burns the session. Both tokens are single-use and expire after `AUTH_SESSION_TTL` (300 s).

The two tokens must stay distinct: when one value did both jobs, an attacker completed both 2FA steps from one machine.

Passwords are **bcrypt** in `workers.password_hash` (`core/passwords.py`, shared with `auth_bot.py`). The legacy `pin_code` column (unsalted sha256, sometimes plaintext) is accepted exactly once per account and immediately rehashed to bcrypt with `pin_code` nulled — so the factory is not locked out on deploy day. Once `password_hash` is set, `pin_code` is never read again. Self-service change: `POST /foreman/change-pin`.

Note: `passlib` is **not** usable here — 1.7.4 raises `ValueError` against bcrypt 5.x. Call `bcrypt` directly via `core/passwords.py`.

**Rate limiting**: `Depends(RateLimit(bucket, limit, window))` from `core/ratelimit.py` on every auth route, Redis-backed and per-IP, fail-open if Redis is down. `X-Forwarded-For` is read **rightmost-first** and only when the peer is in `TRUSTED_PROXY_CIDRS`. Any limit is overridable via `RATE_LIMIT_<BUCKET>` / `RATE_LIMIT_<BUCKET>_WINDOW`.

**Authorization**: the `Permission` enum + `ROLE_PERMISSIONS` map in `core/security.py`, enforced with `Depends(RequirePermission(Permission.X))`. Roles: `worker`, `sub_admin` (бригадир), `super_admin`, `shift_supervisor`, `director`, `hr` — all six now have explicit entries. `MANAGEMENT_ROLES` is the set that may hold a password and must have Telegram linked. Warehouse **writes** require `MANAGE_WAREHOUSE`, not the read permission.

### Performance notes

Indexes were added in migration `ac819c646915` — before it the database had none beyond primary keys and a few unique columns. The composites are shaped for specific hot queries, so **keep WHERE-clause column order aligned with them**: `print_logs(worker_id, timestamp)` serves `get_today_prints` (runs on every QR login — measured 274× faster at 150k rows), `shifts(foreman_id, date)` serves `get_or_create_shift`, `shifts(date, status)` the evening export. `workers` and `shifts` are small enough that Postgres still prefers a seq scan on them today; that is correct, and the indexes are there for growth.

Exports must stay bounded. `print_logs` gains a row per printed label and is the one table that grows without limit: `/export/logs` defaults to the last `DEFAULT_EXPORT_DAYS` (90) and refuses more than `MAX_EXPORT_ROWS` with a 413, while `/export/stats` aggregates in SQL and never materialises the table. Do not reintroduce an unfiltered `select(PrintLog)` into pandas.

Anything synchronous and slow (pandas, xlsxwriter, `pg_dump` reads, serial-port writes) must go through `asyncio.to_thread`. The 17:40 export used to build Excel inline in an `async def`, freezing every request — including tablet label printing — at exactly the busiest minute of the shift.

### Background jobs

APScheduler (`Europe/Kyiv`), all registered in `start_scheduler()`: draft reminder 17:30, conflict detector every 10 min, daily export 17:40, `pg_dump` backup to Drive 04:00, old-shift cleanup 03:00, stock depletion forecast 08:45, weekly defect report Friday 18:30. Every one of them reports out through Telegram to `super_admin`/`sub_admin` chat IDs.

Every job is wrapped in `job_guard("name")` at registration: an escaping exception is logged with a traceback, sent to Sentry, and Telegrammed to `super_admin`/`director`. **A job that swallows its own exception defeats this** — the export and backup deliberately re-raise after logging, and new jobs should too. A silent nightly failure used to be indistinguishable from success.

Sentry (`core/observability.py`, and `Sentry.init` in `main.tsx`) is a no-op unless `SENTRY_DSN` / `VITE_SENTRY_DSN` is set; both scrub cookies and headers so the `worker_code` session token never leaves the plant.

### Database backups are encrypted

The 04:00 job uploads `prometheya_db_backup_<date>.sql.enc`, not `.sql`. The dump is the entire personnel file — names, phones, emails, PIN hashes, `tg_chat_id`, hourly rates — so `core/backup_crypto.py` seals it with AES-256-GCM (key from `BACKUP_ENCRYPTION_KEY` via scrypt) before a byte leaves the process, and the plaintext `/tmp` dump is deleted immediately after, not in a cleanup step an upload failure could skip.

- **`BACKUP_ENCRYPTION_KEY` has no default and the job refuses to run without it.** That is deliberate: the alternative is silently shipping the file in the clear. `deploy.yml` checks it alongside `JWT_SECRET_KEY`, so a missing secret fails the deploy instead of the 04:00 job.
- **Store the passphrase somewhere other than the Drive account holding the backups.** Losing it loses every copy — there is no recovery path, by design.
- The format is chunked and each chunk authenticates its own index plus an end-of-file flag, so a truncated or reordered file fails to open rather than restoring as a plausible partial database. `tests/test_backup_crypto.py` proves that.

**Restore:**

```bash
python -m core.backup_crypto decrypt backup.sql.enc backup.sql   # BACKUP_ENCRYPTION_KEY set
createdb -h db -U admin factory_db
psql -h db -U admin -d factory_db -v ON_ERROR_STOP=1 -f backup.sql
```

`ON_ERROR_STOP=1` is not optional. Without it psql walks past a fatal error, exits **0**, and leaves a half-restored database that looks fine — which is how both of the faults below stayed invisible.

**A backup is not a backup until it has been restored, so the job restores it.** After uploading, `_verify_backup_restores` decrypts the *ciphertext*, restores it into `prometheya_restore_check` with `ON_ERROR_STOP=1`, compares the row counts table by table against the live database, and drops it. If that fails the job raises, `job_guard` Telegrams the director, and no message claims success. Verification runs after the upload deliberately: an unverified copy still beats no copy, so the file is never withheld. `BACKUP_VERIFY=0` turns it off and says so in the success message.

This exists because the backup had been running for phases, reporting «БЕКАП СИСТЕМИ УСПІШНИЙ» nightly, and **did not restore** — for two independent reasons, neither visible from anything short of restoring the file:

- **The Postgres client major must equal the server major.** `Backend/Dockerfile` installed an unpinned `postgresql-client`, which resolved to 17 from the base image's Debian; the server is `postgres:15-alpine`. pg_dump 17 writes `SET transaction_timeout = 0;` into every dump, and that parameter does not exist before 17, so the restore died on line 13 with **zero tables**. A newer client dumps an older server perfectly well — only the restore fails, and the restore is the half nobody runs. The Dockerfile now pins `ARG PG_MAJOR=15` from PGDG; if you change the `db` image, change that too, and CI's `check_backup_restore.py` will tell you if you forget.
- **`pg_dump --clean` needs `--if-exists`.** Bare `DROP TABLE public.work_logs;` is an error on the freshly created database every real recovery starts from: stopped on line 21, nothing restored. `--no-owner --no-privileges` for the same class of reason — the dump otherwise demands the `admin` role exist on whatever machine you are restoring to. `PG_DUMP_FLAGS` holds all four and `tests/test_backup_restore.py` fails if one is dropped.

`scripts/check_backup_restore.py` runs the whole chain in CI — dump, encrypt, decrypt, restore, compare — by calling the backup job's own functions, so what CI proves is the shipping path and not a copy that could drift from it. It also proves it can fail, by feeding itself a truncated ciphertext.

### What the cleanup may delete

`cleanup_old_shifts` (03:00) deletes shifts older than `SHIFT_RETENTION_DAYS` (60) **only when `status == 'exported'`**. A Shift carries the day's attendance, which is payroll, its output, which is piece rate, and an `attendance_audit` trail that cascades away with it.

It used to delete by date alone. For an exported shift there is at least an Excel report on Drive; for one still in `draft` there is nothing — the 17:40 export takes `status == 'closed'` only, and so does the catch-up. Backups are kept 30 days. So a shift a foreman never closed left the backup rotation at day 30 and was deleted at day 60, after which it existed nowhere. Anything old enough to delete but unexported is now Telegrammed to the admins instead: it is a payroll day nobody reconciled, not garbage. `tests/test_shift_retention.py`.

### Warehouse

`BatterySpec` maps a battery name to material quantities. Stock is auto-deducted **only** in `foreman_service.process_offline_sync` (`POST /api/v1/foreman/sync-shift`), and only when that payload actually carries `work_logs`. Closing a shift via `POST /shift/{id}/close` does not touch stock — this asymmetry is easy to trip over. Note that no current client sends output through sync-shift (`WorkLogsTab` posts each row to `/shift/{id}/log` as it happens), so in practice the automatic deduction does not fire; whether recording output should move stock is a business decision nobody has made.

`material_transactions.shift_id` is what makes the sync safe to repeat. The deduction is expressed as a **target, not an increment**: after a sync, the material charged to that shift equals what its output implies, so the same report arriving twice moves nothing the second time and a corrected report moves only the difference. The tablet retries a queued report every 30 s until the server answers, and a lost *response* is indistinguishable from a lost request — so a report that committed perfectly well comes back. Do not rewrite this as `current_stock -= amount`.

**Quantities are `Numeric(18, 4)` and `Decimal`, never float.** The ledger has to
agree with the sum of its own movements for as long as the plant runs, and the
evidence that `double precision` could not do that is the code it forced:
`STOCK_EPSILON = 1e-9`, needed because "already charged" and "should be charged"
were the same number computed two ways and did not compare equal. Both are gone.
The wire format is unchanged — FastAPI's encoder writes a `Decimal` as a JSON
number — but **a route declaring a `response_model` with a Decimal field would
serialise it as a string** and break the frontend's zod schema mid-shift; no
warehouse route has one, and `tests/test_schema_contract.py` fails if that
changes.

**Stock arithmetic happens in SQL**, `SET current_stock = current_stock ± :delta`
with the balance test in the same `WHERE`, never read-modify-write in Python.
Two movements committing together used to lose one of them, and the "is there
enough" check tested a value already stale by the time it committed, so both of
two issues could pass it. PostgreSQL re-evaluates that `WHERE` against the
committed row after waiting for the other writer, so exactly one wins. Pass
`synchronize_session=False`: the new value comes from `RETURNING`, and leaving
the ORM to synchronise makes it evaluate the expression in Python instead.

The automatic write-off skips a material it cannot deduct rather than failing —
`tests/test_concurrency.py` covers the rest. Losing the shift's attendance, which
is payroll, over a warehouse record is the wrong trade, and an `IntegrityError`
from the CHECK constraint would abort the whole transaction.

The warehouse router has no prefix of its own; `main.py` mounts it under `/api/v1/director`.

### Offline support

The frontend is a PWA (`vite-plugin-pwa`, `autoUpdate`, `NetworkFirst` for `/api/`). `useTabletCore.ts` keeps a `pending_shifts` queue in IndexedDB via `idb-keyval` and retries it every 30 s and on the `online` event. Kiosk UI state uses `usePersistentState` so a reload mid-shift loses nothing.

### Design system

`src/index.css` is the single source of truth for colour, and the only stylesheet — there is no `.scss` left in `src/`. It replaced three competing `:root` blocks (a dead light palette in `App.scss`, a dark one in `TabletApp.scss`, and `--dir-*` in `DirectorDashboard.scss`) that all shipped together, with the cascade deciding the winner. The Sass toolchain (`sass-embedded`, `sass-loader`, `scss`) and `autoprefixer` are gone with them; Tailwind v4 prefixes on its own.

Tokens are **semantic, not colour-named** — write `bg-surface`, never `bg-zinc-900`. The `@theme inline` block maps Tailwind utilities onto `var(--p-*)`; `inline` is what makes runtime theme switching possible, since without it Tailwind bakes literal colours into the utilities. Themes are `[data-theme="dark"]` (default) and `[data-theme="light"]`, set on `<html>`.

Available: `canvas`, `surface`, `surface-raised`, `surface-hover`, `ink`, `ink-muted`, `ink-subtle`, `line`, `line-strong`, `accent`, `accent-hover`, `accent-text`, `on-accent`, `success`, `danger`, `warning`, `info`. Note `accent` vs `accent-text` — amber is fine as a background in both themes but unreadable as text on white, so the text role has its own darker value.

Theme state lives in `src/theme/useTheme.ts`, outside React (localStorage + an attribute on `<html>`) because it must apply before first paint; `applyThemeEarly()` runs in `main.tsx` before render. Choices are `dark` / `light` / `system`.

Primitives are in `src/components/ui` (barrel export). **Every** modal in the app goes through `Modal` — it owns the portal, the backdrop, Escape, the focus trap and focus restore. Do not hand-roll `fixed inset-0 z-[999999]`; the primitive existed for a phase while twelve components ignored it, and none of those twelve closed on Escape. Two props exist so the awkward cases don't become exceptions: `placement="bottom"` for thumb-reachable sheets on the tablet, and `chrome={false}` when the content draws its own card. `Tabs` + `TabPanel` always ship together — a tab's `aria-controls` points at the panel's id, so `Tabs` alone is a dangling ARIA reference. `useToast()` and `useConfirm()` replace `alert()`/`confirm()`; both providers wrap the app in `main.tsx`. `useConfirm` is promise-based: `if (await confirm({ title, danger: true })) …`.

`eslint-plugin-jsx-a11y` is on. `jsx-a11y/no-autofocus` is deliberately disabled — every `autoFocus` here is inside a just-opened dialog or the first step of the shop-floor kiosk, where focusing the field is the point.

Two traps specific to Tailwind v4 here: `tailwind.config.js` is **not read** (no `@config` directive) and has been deleted — configure via `@theme` in CSS. And bare numeric classes use the spacing scale, so `mt-30` means `30 × 0.25rem = 120px`, not 30px; several screens silently rendered 4× too large. Use `mt-[30px]` when you mean pixels.

Hardcoded hex is gone from components: the only literals left in `src/` are the token definitions in `index.css` itself. `src/test/theme.test.ts` asserts the two themes declare an identical set of tokens — a token present in one theme and missing in the other leaves text with no colour, which breaks nothing at build time and everything on screen.

### Frontend state and API layer

- Server state: TanStack Query, 30 s `staleTime`, `refetchOnWindowFocus`.
- Client state: zustand + `persist` → localStorage keys `auth-storage`, `foreman-ui-storage`.
- HTTP: `src/api/client.ts` is the **only** place that calls `fetch`. It always sends `credentials: 'include'`, and `ApiError` unwraps FastAPI's `detail` (including Pydantic validation arrays), so a caller can show `error.message` directly — it is already Ukrainian. Base URL from `VITE_API_BASE_URL`. `api.download()` handles the two Excel routes, which answer with a file on success and JSON on failure.
- Endpoints live in `src/api/*.api.ts`, one module per backend router. Components never write a `/api/v1/...` path.
- **Query keys live in `src/api/queryKeys.ts`** and nowhere else. Writing a key literal at a call site is how `['director']` ended up not matching `['director_dashboard', date]`, so registering a worker refreshed everything except the dashboard.
- Responses are checked against zod schemas via `src/api/validate.ts`, which **reports and passes through** rather than throwing. A strict `schema.parse()` inside a query function turns a renamed backend field into a blank screen mid-shift; contract drift goes to the console and Sentry instead, with the field paths.
- Path alias `@/` → `Frontend/src`, declared in both `vite.config.ts` and `tsconfig.app.json`.
- `strict` is on in `tsconfig.app.json`. It only earns its keep where `any` isn't, so prefer a real type — the payload types are exported from the `.api.ts` modules.
- The React Compiler is enabled via `@rolldown/plugin-babel` — it will reject code that violates the Rules of React. In particular `eslint` here fails on writing a ref during render and on `setState` inside an effect; both have idiomatic replacements (`useId`, a lazy initializer, or adjusting state during render against a "previous value" state).

### Live dashboard updates

The management dashboards do **not** poll. `/ws` accepts `{"action":"subscribe_dashboard"}`, checks the same cookie and `VIEW_ALL_LOGS` permission as the HTTP routes, and thereafter receives `{"type":"dashboard_update","reason":…}` whenever attendance, output, a shift or the warehouse changes (`manager.notify_dashboard(...)`, fired from the routers after commit).

The socket carries a **signal, not data** — the dashboard is assembled from seven endpoints with different permissions, and pushing payloads would mean reimplementing that authorization inside the message bus. `useDashboardChannel` invalidates the query and lets the normal fetch path re-check who may see what.

`useDirectorData` keeps a slow `refetchInterval` (120 s) as a safety net: a socket can die quietly behind a proxy, and a dashboard that looks live while showing this morning's numbers is worse than a slow one. Do not remove it, and do not lower it back toward the old 15 s.

## Tests

`Backend/tests/` (pytest) and `Frontend/src/**/*.test.ts{,x}` (vitest). Both run in CI before deploy.

Every test corresponds to a defect that actually shipped — the suite is a record of what went wrong, not a coverage exercise. When fixing a bug here, add the test that would have caught it and say in a comment what the symptom was; the symptom is the part nobody can reconstruct later. The single most valuable file is `tests/test_daily_export.py`: an inner join on a column the foreman panel never fills made the «Виробіток» sheet ship empty for months, with no error anywhere.

Backend fixtures (`tests/conftest.py`) run each test inside a transaction that is rolled back, with `get_db` overridden to the same session, so tests leave nothing behind even when they fail mid-way. **`tests/test_concurrency.py` is the exception and has to be**: one transaction on one connection cannot exhibit a race, so those tests open real sessions, commit, and clean up after themselves. They force the interleaving rather than hoping for it — one session takes the row lock, the racer is started and asserted to be *blocked*, and only then does the first commit. `asyncio.gather` would usually interleave the same way and occasionally would not, which is the one thing a regression test may not do. `make_worker` sets `tg_chat_id` for management roles on purpose — without it `get_current_user` returns 403 (Telegram is the second factor) and every management test would fail for the wrong reason.

**Nothing leaves the machine during a test run.** An autouse fixture stubs `telegram_service.send_message`, the single point every outbound message goes through. `AUTH_BOT_TOKEN` in the container is the factory's *live* bot, and closing a shift, syncing one and requesting a login all notify admins in the background — the suite was posting to api.telegram.org on every run, and a fixture that happened to carry a real `tg_chat_id` would have messaged the plant's management. Tests marked `own_transport` are exempt because they replace httpx itself; `tests/test_notifications.py` is the only one.

Seven checks are structural rather than behavioural, because the properties they defend cannot be expressed in a type: query-key literals may appear only in `queryKeys.ts`; the two themes must declare the same tokens; the `admin-code` header must not be read anywhere (checked over the AST, so comments and docstrings recording the history are fine); neither export service may grow its own copy of the payroll rule; `scheduler_service` must not contain a Telegram URL, which would mean it had gone back to sending notifications without retries; every named constraint must have a Ukrainian message; and warehouse quantities must arrive on the wire as JSON numbers.

## Known broken/rough spots

These are present in the current code; don't assume they're your change breaking things.

- **`alembic check` reports one false positive.** `ix_workers_full_name_lower` is a functional index on `lower(full_name)`, created with raw SQL in migration `ac819c646915` because a model cannot declare it in a form autogenerate recognises — so `check` always wants to drop it. Everything else it reports is real.
- **`.gitattributes` pins `*.sh` to LF.** Development is on Windows with `core.autocrlf=true` and there was no `.gitattributes`, so a checkout would have handed `prestart.sh` CRLF endings, and the container would have died with `exec /app/prestart.sh: no such file or directory` — a message that names the file it just found. It had never happened only because the server and the CI runner are Linux.
- **`is_hidden`** is now `NOT NULL DEFAULT false` (migration `7cb62549afdc`, which backfills first). Still filter with `.isnot(True)`, never `== False` — `NULL = false` is NULL in SQL and silently drops the row. That is what emptied the director's foreman list, and old code elsewhere may still hold NULLs.
- **The foreman panel does not use production orders at all.** It sends `order_id: null` and identifies work by `battery_name`; reports `outerjoin` `ProductionOrder` and fall back to the battery name, so the "Замовлення" column shows a battery rather than an order number. (It used to send `0` — a reference to a non-existent order, now nulled by migration `a006a978024a` and blocked by an FK.)
- **Both report queries must `outerjoin` `Worker`, not `join`.** Workers are hard-deleted (`admin_service.remove_worker`), and `work_logs.worker_id` is `ON DELETE SET NULL` — an inner join silently drops a departed worker's entire output from the daily export and the shop total. Rows with no worker are labelled "Видалений працівник".
- **HTTP headers are latin-1.** Any Ukrainian filename in `Content-Disposition` raises `UnicodeEncodeError` and 500s the whole response. Use `core.timeutils.content_disposition()`, never an f-string.
- **Timezones**: the container runs `TZ=Europe/Kyiv` and columns are `timestamptz`. Never use bare `datetime.now()`, `date.today()`, or `datetime.min` — use `core/timeutils.py` (`now_kyiv`, `today_kyiv`, `start_of_day_kyiv`, `as_aware`). Naive values silently shift query windows by 2–3 hours, and `datetime.min` next to an aware value crashes `sorted()`.
- **Hardcoded network addresses**: the Windows print-agent URL `192.168.0.208:8001` in `scheduler_service.py`, and `192.168.0.109` in `.env.production` / `auth_bot.py`. (CORS origins now come from `CORS_ORIGINS`.)
- **Google keys are mounted, never baked in.** `Backend/secrets/{token,credentials}.json` is bind-mounted read-only at `/app/secrets`; `Backend/.dockerignore` keeps them, `.env` and `venv/` out of the image. Docker ignores `.gitignore`, so **anything you add to `Backend/` ships inside the image unless `.dockerignore` says otherwise** — this is how a non-expiring Drive refresh token and the DB password used to sit in a public image layer. CI writes these files into `Backend/secrets/`, and a deploy step fails the build if they reappear at `/app`.
- Auth cookies are `secure=False` until the factory has HTTPS. Flip `COOKIE_SECURE=true` (one env var, already wired) at that point.
- **The backend image bakes the code in via `COPY . .` with no source volume**, so `docker-compose restart backend` runs the *old* code. Use `docker-compose up -d --build backend` after every backend edit.
- **The `bot` service must never run locally** while the factory server is up: two pollers on one Telegram token steal each other's updates. It shares the backend image but overrides `entrypoint: ["python"]` so only the backend applies migrations.
