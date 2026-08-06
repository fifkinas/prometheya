# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

Prometheya ERP — a shop-floor production management system for a battery manufacturing plant. Two apps in one repo, orchestrated by Docker Compose from the repo root:

- `Backend/` — FastAPI + async SQLAlchemy 2.0 + PostgreSQL + Redis, plus a separate Telegram bot process (`auth_bot.py`).
- `Frontend/` — React 19 + TypeScript + Vite, served by nginx in production.

Code comments, log messages, and all UI strings are Ukrainian (some older Russian). Keep new user-facing text Ukrainian.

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

# Backend — run from inside Backend/ so `from core...`, `from api...` resolve
cd Backend
uvicorn main:app --reload --port 8000
python auth_bot.py           # Telegram bot, separate process

# Migrations (from Backend/, DATABASE_URL must be set)
alembic revision --autogenerate -m "message"
alembic upgrade head
```

There is no test suite, no pytest config, and no CI. Verify changes by running the stack.

`main.py`'s lifespan calls `Base.metadata.create_all` on every boot, so new tables appear without a migration. Alembic is still the source of truth for column changes — `create_all` will not alter existing tables.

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

- `execute_export_for_date` merges the day's closed shifts: presence/absence comes from the **most recently submitted** record, but hours come from the **minimum** among records marking the worker present. It then builds Excel, uploads to Google Drive, Telegrams the admins, and flips the shifts to `exported`.
- `check_and_spam_conflicts` runs every 10 minutes but returns immediately unless the hour is 17 — it pressures foremen to agree before the 17:40 export.
- `catch_up_missed_exports` runs 5 seconds after boot and exports any still-`closed` day, so a server that was down over an evening self-heals.

Which workers a foreman may see is decided by `foreman_service.get_allowed_workers` — management roles are filtered out, and `senior_welder`/`senior_solderer` see only their own specialization.

### Auth — two independent schemes

**Workers** (`api/routers/auth.py`): JWT in an HttpOnly cookie named `worker_code`, 30-day expiry, created by `core/security.create_access_token`. `get_current_user` also accepts a raw `admin-code` header as an alternative. Workers have no password — registration does a "smart merge" onto an existing name-matched row that a foreman created earlier.

**Foremen / management** (`api/routers/foreman.py` → `services/foreman_service.py`): Telegram 2FA. `POST /request-auth` checks code + PIN against Redis rate limits (`rate:`, `fails:`, `lockout:` keys; 3 bad PINs = 15-minute lockout), stores an `auth_session:` in Redis, and the bot DMs a confirm link. `/confirm-auth/{session_id}` flips it to approved; the frontend polls `/auth-status/{session_id}` and receives the cookie. PINs are **sha256**, and comparison also accepts the plaintext value (`foreman.pin_code not in (hashed_input_pin, pin_code)`).

**Authorization**: the `Permission` enum + `ROLE_PERMISSIONS` map in `core/security.py`, enforced with `Depends(RequirePermission(Permission.X))`. Roles are `worker`, `sub_admin` (бригадир/foreman), `super_admin` (director), `shift_supervisor`. Note that `director` and `hr` appear in data and in query filters but have **no** `ROLE_PERMISSIONS` entry, so they resolve to zero permissions.

### Background jobs

APScheduler (`Europe/Kyiv`), all registered in `start_scheduler()`: draft reminder 17:30, conflict detector every 10 min, daily export 17:40, `pg_dump` backup to Drive 04:00, old-shift cleanup 03:00, stock depletion forecast 08:45, weekly defect report Friday 18:30. Every one of them reports out through Telegram to `super_admin`/`sub_admin` chat IDs.

### Warehouse

`BatterySpec` maps a battery name to material quantities. Stock is auto-deducted **only** in `foreman_service.process_offline_sync` (`POST /api/v1/foreman/sync-shift`). Closing a shift via `POST /shift/{id}/close` does not touch stock — this asymmetry is easy to trip over.

The warehouse router has no prefix of its own; `main.py` mounts it under `/api/v1/director`.

### Offline support

The frontend is a PWA (`vite-plugin-pwa`, `autoUpdate`, `NetworkFirst` for `/api/`). `useTabletCore.ts` keeps a `pending_shifts` queue in IndexedDB via `idb-keyval` and retries it every 30 s and on the `online` event. Kiosk UI state uses `usePersistentState` so a reload mid-shift loses nothing.

### Frontend state and API layer

- Server state: TanStack Query, 30 s `staleTime`, `refetchOnWindowFocus`.
- Client state: zustand + `persist` → localStorage keys `auth-storage`, `foreman-ui-storage`.
- HTTP: `src/api/client.ts` — always `credentials: 'include'`, and `ApiError` unwraps FastAPI's `detail` (including Pydantic validation arrays). Base URL from `VITE_API_BASE_URL` (`.env.development` / `.env.production`). Some components bypass this and call `fetch('/api/...')` directly, relying on the Vite dev proxy or nginx; prefer the `api` client for new code.
- Path alias `@/` → `Frontend/src`, declared in both `vite.config.ts` and `tsconfig.app.json`.
- The React Compiler is enabled via `@rolldown/plugin-babel` — it will reject code that violates the Rules of React.

## Known broken/rough spots

These are present in the current code; don't assume they're your change breaking things.

- **`api/routers/stats.py` is never registered** in `main.py`, so the whole `/api/v1/stats/*` surface is unreachable — even though `stats_service.py` holds the only correct "own data or `VIEW_ALL_LOGS`" check in the codebase.
- **`src/api/director.api.ts` and the director widgets call endpoints that don't exist** (all 404): `/analytics/prints`, `/analytics/phases`, `/attendance/{id}/override`, `/director/broadcast`, `/director/batteries`, `/director/action-logs`. `director.py` implements only `shifts/live`, `shifts/live-attendance`, `export/salary`. `useDirectorData.ts` wraps every call in `.catch()`, so these degrade to empty widgets rather than blanking the page.
- **`zod` is imported by `director.api.ts` but is not in `package.json`** — it currently resolves only as a transitive dependency.
- **`WorkLog.order_id` is never written** (`foreman.py` builds `WorkLog` without it) but `admin_service.py` and `scheduler_service.py` inner-join on it — so the "Виробіток" sheet in every export is silently empty.
- **Alembic is not the source of truth.** Migrations know 5 of 11 tables, create `attendance` where the model says `attendances`, and omit `pin_code`, `tg_chat_id`, `hourly_rate`, `hours`, `minutes`, `submitted_at`, and the whole warehouse. The real schema exists only because `main.py` runs `create_all` on boot.
- **`is_hidden` has no NOT NULL/backfill**, so rows predating the column hold NULL. Filter with `.isnot(True)`, never `== False` — `NULL = false` is NULL in SQL and silently drops the row. This is what emptied the director's foreman list.
- **Hardcoded network addresses**: the Windows print-agent URL `192.168.0.208:8001` in `scheduler_service.py`, and `192.168.0.109` in `.env.production` / `auth_bot.py`. (CORS origins now come from `CORS_ORIGINS`.)
- **`Backend/credentials.json` and `Backend/token.json` are committed** — Google OAuth client secrets and a live refresh token. `.gitignore` covers `.env` but not these.
- Auth cookies are set `secure=False` throughout; the code comments flag this as pending HTTPS.
- **The backend image bakes the code in via `COPY . .` with no source volume**, so `docker-compose restart backend` runs the *old* code. Use `docker-compose up -d --build backend` after every backend edit.
