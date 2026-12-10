# CLAUDE.md

Prometheya ERP — shop-floor production management for a battery plant. Two apps in one repo, orchestrated by Docker Compose from the repo root:

- `Backend/` — FastAPI + async SQLAlchemy 2.0 + PostgreSQL + Redis, plus a separate Telegram bot process (`auth_bot.py`).
- `Frontend/` — React 19 + TypeScript + Vite, served by nginx in production.

Before opening source files for a task, find its subject in the [Read before touching](#read-before-touching) table below — this repo's documentation map — and read the doc it names first.

## Language policy — read this before writing a single line

**If a worker, foreman, or director can see it, it is Ukrainian — never Russian. Everything only developers read is English.**

- English: comments, docstrings, identifiers, commit messages, test names (`describe`/`it`/`test` descriptions), infra-file comments, log messages, conversation with the user.
- Ukrainian: every UI string, validation messages, `HTTPException(detail=...)` (rendered straight to the user), Telegram bot messages, Excel headers and sheet names, printed labels, anything in the DB a person reads.

Ukrainian **in quotes** inside English text is allowed and encouraged — `# Fallback for a plain "Ні"` names the string a worker sees. Ordinary string literals are the UI and are supposed to be Ukrainian. CI enforces this via `python scripts/check_comment_language.py`; full mechanics and exemptions: `docs/language-policy.md`. Older files may still contain Russian — replace it when you touch that code, never add more.

## Commands

All paths relative to the repo root (the directory holding `docker-compose.yml`).

```bash
docker-compose up -d --build           # full stack (db, redis, backend, bot, frontend)
docker-compose logs -f backend
./deploy.sh                            # PROD: copies .env.prod over .env, rebuilds, restarts
python scripts/staging_migrate.py --down   # rehearse a migration on a copy of the live data

cd Frontend
npm run dev                            # port 5173
npm test                               # vitest; `npm test -- Modal` for one file
npm run lint
npm run build                          # tsc -b && vite build — fails on type errors

cd Backend                             # run from inside Backend/ so `from core...` resolves
uvicorn main:app --reload --port 8000
python auth_bot.py                     # Telegram bot, separate process
python -m pytest                       # needs db + redis up; details: /backend-tests skill
alembic revision --autogenerate -m "message"    # DATABASE_URL must be set
alembic upgrade head
```

- Backend tests inside Docker need a docker-cp dance (tests are excluded from the image) — use the `/backend-tests` skill.
- Reproducing CI's exact Node version locally — use the `/ci-parity` skill.

## Git workflow — owner rule, no exceptions

**Exactly two long-lived branches exist: `main` and `dev`. Never create others that outlive their task.**

- All code is written on `dev`. A short-lived sub-branch off `dev` is allowed for one task, but it merges back into `dev` and is deleted (local AND remote) the moment it merges — a branch left behind after its merge is a bug.
- `main` is the production deploy trigger (`deploy.yml` runs on every push to it, no path filter). The session pushes `dev` → `main` on its own decision once a batch is ready (the owner's decision, 07.11.2026). Ready means three things. Dev CI is green on that exact sha. Every migration in the batch has been rehearsed on a copy of the live data (`docs/staging.md`). The Kyiv clock is outside 17:20–18:20 and 02:50–03:45. Report after the push, with the run number. A stop for the day from the owner holds every `main` push until he lifts it. Pushing `dev` to origin is never asked about either (owner, 08.10.2026).
- Dependabot version-update PRs are disabled in `.github/dependabot.yml` (`open-pull-requests-limit: 0`) precisely to stop `dependabot/*` branch spam. Do not re-enable them. If a security PR appears, merge or close it and delete its branch immediately.

## The roadmap is always current — owner rule (06.10.2026), no exceptions

`docs/roadmap.md` and its artifact (https://claude.ai/artifact/XvMfxvutXUNQKMU7vzMPe3, source `roadmap.html` in the session scratchpad) are the owner's live picture of the programme. **The moment an item is done, its row says so** — in the same commit as the change (`planned` → `on dev`), and the artifact is republished in the same turn. There is no «Where we are» block since 24.10.2026 (the owner's word): the rows and their dates carry the state — never add a running log back. Never batch roadmap updates to the end of a pass, never leave them for «later»: a deploy flips its rows to `deployed` the moment it is green, a design lands its rows the turn it is approved. **Only open rows stay in `docs/roadmap.md`** (owner, 15.11.2026): in the commit that records a deploy, every row it finished moves to `docs/roadmap-archive.md` under the same batch heading, and on the page into the folded «Архів» at the bottom; a deployed row that still waits on keys, a purchase or an owner step stays until that is done.

## «Нововведення» — owner rule (17.10.2026)

A change somebody on the floor or in the office would notice gets one entry appended to `Backend/data/changes.json` **in the same commit** — `{at, kind, section, text, by}`, the time read from the clock, one Ukrainian sentence ≤ 400 characters, «Стас, програміст». The format and the vocabulary: `docs/frontend.md` «Нововведення»; `tests/test_changes.py` checks it.

## Read before touching

The deep rules live in `docs/`; each records defects that actually shipped. Read the matching doc **before** editing that area.

| Touching | Read first |
|---|---|
| Anything at all, before walking the files — which module owns what | `docs/CODEMAP.md` |
| Migrations, `alembic/`, schema, constraints, indexes, timezones | `docs/database.md` |
| Rehearsing a migration on real data, `docker-compose.staging.yml` | `docs/staging.md` |
| Backup job, restore, `core/backup_crypto.py`, pg_dump | `docs/backups.md` |
| Auth, QR login, `ws_manager.py`, 2FA, rate limits, permissions | `docs/auth.md` |
| Shift close/export/merge, timesheets, scheduler jobs, reports | `docs/shifts-and-exports.md` |
| Warehouse, stock, `BatterySpec`, material transactions | `docs/warehouse.md` |
| Printers, EZPL, label layouts, the print queue | `docs/printing.md` |
| Production stations, `/station`, `/w`, scanners, the kiosk unit, the QR pilot | `docs/stations.md` |
| Scanner standard, acceptance, register, spares, «beeps but the screen is silent» | `docs/scanners.md` |
| What the pilot's network is, what it costs, and the tests that end the day | `docs/network-pilot.md` |
| Cabling, switches and addressing for the hundred-table hall, and the way to 1 000 places | `docs/network-100.md` |
| Buying the hardware for the hundred tables: the place, the hall, the buyer's spec and what is refused | `docs/hardware-100.md` |
| Catalogue photos and 3D models, the GLB validator, the viewer | `docs/3d-models.md` |
| Reading a catalogue spreadsheet onto the battery cards | `docs/battery-import.md` |
| The radio, announcements, ducking, TTS, the «Звук» tab | `docs/audio-runbook.md` |
| Frontend styling, state, API layer, dashboards, PWA | `docs/frontend.md` |
| The panel's assistant, its key file, its limits, what it sends out | `docs/assistant.md` |
| CI, tsconfigs, Node version, `deploy.yml`, Dockerfiles, secrets | `docs/ci.md` |
| Health checks, the deploy swap and rollback, the outside watchdog, UPS | `docs/monitoring.md` |
| Rotating a secret: what breaks and in which order | `docs/secrets-rotation.md` |
| A compromised server, a lost key or phone, ransomware — the incident order | `docs/incident-runbook.md` |
| Test fixtures, concurrency tests, structural checks | `docs/testing.md` |

## Architecture map

`Frontend/src/App/App.tsx` routes by device role, not by user:

| Route | Device | Purpose |
|---|---|---|
| `/` | phone | worker login (scans the code on a table's screen; a live cookie signs in automatically) |
| `/station/<code>` | table tablet or PC | station kiosk: scanner, the table's login code, labels |
| `/foreman-dashboard`, `/foreman-confirm` | tablet | foreman shift entry |
| `/director`, `/hr-dashboard`, `/warehouse` | desktop | management dashboards |

- **QR pairing over WebSocket** is the central mechanism: a station screen draws its table's rotating code from `/ws` (`get_table_qr`); the phone sends it to `/api/v1/auth/check` (a live cookie signs in and takes the table) or `/api/v1/auth/login`; the backend pushes `auth_success` to whatever socket that **screen** is on right now. Codes live in Redis and outlive the socket. There is no `/auth/register` — a phone cannot create an account. Labels are printed over HTTP only. Details: `docs/auth.md`.
- **Label printers**: three Godex printers, described by rows in `printers` (`core/printer_registry.py` holds the map that ships in the image as a floor), EZPL encoded **cp1251**. One queue in, one drain task per printer, and **no failover** — each machine carries its own roll. Every sticker is EZPL text commands — the big labels on the third printer too, since 21.08.2026 (sent as a bitmap they came off blank) — and the browser preview is drawn with Pillow from the same placed items the bytes are built from, so the preview is the label. Which sticker goes to which machine, and every roll size, is edited in the control panel («Принтери та формати», `MANAGE_SYSTEM`) — a roll change is not a deploy. `PRINTER_DEVICE=MOCK` (the default) emulates printing off-hardware; the real thing needs the `/dev` mount and the `device_cgroup_rules` in `docker-compose.yml` — never explicit `devices:`, and the comment there says why. Details: `docs/printing.md`.
- **The shop floor's sound**: the 24/7 radio is **MPD on the host** (a system service with a watchdog cron), so the music survives a deploy; the ERP switches stations over the MPD protocol on 6600 and degrades to a yellow line on the «Звук» tab when the port is closed. Announcements are rows in `announcement_slots` — text plus the mp3 made from it — dispatched by an APScheduler job every minute; ElevenLabs synthesises, two-pass `ffmpeg loudnorm` makes them audible over the radio (level, not tone — an equaliser was the wrong instrument), and each PulseAudio sink-input is ducked to 10% and restored exactly. Ducking goes through PulseAudio, never MPD, so announcements are unaffected by the firewall. Details: `docs/audio-runbook.md`.
- **Shifts**: status `draft` → `closed` → `exported`; several foremen own separate `Shift` rows per date, merged at the 17:40 export. The merge rule lives in `core/timesheet.py` and nowhere else. Details: `docs/shifts-and-exports.md`.
- **Auth**: a signed cookie is the only identity. Workers — QR-only JWT cookie; management — password + Telegram 2FA with two distinct single-use tokens. Details: `docs/auth.md`.
- **Background jobs**: APScheduler (`Europe/Kyiv`), all in `start_scheduler()`, every one wrapped in `job_guard` and reporting via Telegram. Details: `docs/shifts-and-exports.md`.

## Hard invariants — each one shipped as a real bug

The "why" for each lives in the matching doc.

1. `tsc -b`, never bare `tsc --noEmit` — the solution-style tsconfig compiles zero files and exits 0.
2. `core/timeutils` (`now_kyiv`, `today_kyiv`, `as_aware`), never bare `datetime.now()` / `date.today()` / `datetime.min`.
3. Report queries `outerjoin(Worker)`, never `join` — a deleted worker's output vanishes from payroll otherwise.
4. Filter `is_hidden` with `.isnot(True)`, never `== False` — legacy NULLs drop rows silently.
5. Warehouse quantities are `Decimal` / `Numeric(18,4)`, never float; no route may declare a `response_model` with a Decimal field (it would serialise as a string and break zod).
6. Stock arithmetic in SQL — `SET current_stock = current_stock ± :delta` with the balance test in the same `WHERE`, `synchronize_session=False` — never read-modify-write in Python.
7. The stock deduction is a **target, not an increment**; reports retry and must stay idempotent — never rewrite as `-= amount`.
8. Insert against natural keys with `INSERT … ON CONFLICT` (`pg_insert`), never select-then-insert.
9. A rule about what the data may be belongs in the schema, not only the service layer; every named constraint needs a Ukrainian message in `CONSTRAINT_MESSAGES`.
10. Migrations: repair, then constrain, **in the same migration**; prove it on a broken database (`scripts/check_migration_repairs.py`), never only from empty.
11. `docker compose up -d --build backend` after every backend edit — the image bakes code in; `restart` runs the old code.
12. The `bot` service must never run locally while the factory server is up — two pollers on one token steal each other's Telegram updates.
13. Ukrainian filenames via `core.timeutils.content_disposition()`, never an f-string — HTTP headers are latin-1.
14. bcrypt via `core/passwords.py`, never passlib (1.7.4 raises against bcrypt 5.x).
15. Never reintroduce an `admin-code` header path — sequential codes were effectively a public password.
16. Query keys only in `src/api/queryKeys.ts`, never literal at a call site.
17. Semantic tokens (`bg-surface`), never colour-named (`bg-zinc-900`); no hardcoded hex outside `index.css`.
18. Every modal goes through the `Modal` primitive; `Tabs` + `TabPanel` ship together; `useToast()` / `useConfirm()`, never `alert()` / `confirm()`.
19. Tailwind v4: configure via `@theme` in CSS (`tailwind.config.js` is not read); `mt-30` is 120px — write `mt-[30px]` when you mean pixels.
20. Keep WHERE-clause column order aligned with the composite indexes; exports stay bounded — no unfiltered `select(PrintLog)` into pandas.
21. Anything synchronous and slow (pandas, xlsxwriter, pg_dump, serial writes) goes through `asyncio.to_thread`.
22. New scheduler jobs re-raise after logging — a job that swallows its exception defeats `job_guard`.
23. Sync-shift with empty `work_logs` means "leave the output alone", not "delete it".
24. Keep `useDirectorData`'s 120 s refetch safety net — don't remove it, don't lower it.
25. The table code's redraw (`TABLE_QR_REFRESH_MS`, and the `refresh_ms` the server names) must stay under `TABLE_QR_TTL`, or workers scan dead codes.
26. Tests must never reach api.telegram.org — the autouse stub guards the factory's **live** bot token; read `docs/testing.md` before touching notification code.
27. Anything added under `Backend/` ships inside the image unless `.dockerignore` says otherwise — secrets are mounted, never baked in.
28. People are ordered by «посада → прізвище → id» and nothing else — `compareWorkers` (frontend) / `worker_sort_key` (backend); attendance, conflicts and output may never enter a sort key, and Ukrainian names collate through `localeCompare(_, 'uk')` / `name_sort_key`, never code points. See «Порядок людей» in `docs/frontend.md`.
29. A write the server refused is never reported as done — clear the field and close the modal in `onSuccess`, say `error.message` in `onError`, and queue for replay only a genuine network failure (an `ApiError` means the server answered). See «A write that was refused is never reported as done» in `docs/frontend.md`.

## Known broken / rough spots

Present in the current code; don't assume they're your change breaking things.

- `alembic check` always wants to drop two indexes, and neither is real: `ix_workers_full_name_lower` is a functional index autogenerate can't recognise, and `ix_battery_label_lines_battery_position` was created by `a7d2e4f81c93` alongside the unique constraint that already covers the same two columns, so the models file never declared it. Everything else it reports is real.
- The foreman panel doesn't use production orders: it sends `order_id: null` and identifies work by `battery_name`. The reports column is therefore named "Виріб (Батарея)" and prefers the battery, falling back to the order number (owner decision D-7, 22.08.2026).
- Hardcoded addresses: `192.168.0.109` as the fallback `FRONTEND_URL` default in `auth_bot.py` / `telegram_service.py`. The server's `192.168.0.109` has to be a DHCP **reservation** on the router, not a lease — a reboot moved it on 24.08.2026 and took the whole plant offline while every container stayed healthy (`docs/https-runbook.md` §2).
- Auth cookies carry `Secure` on the plant since 18.09.2026 (`COOKIE_SECURE=true`); the code default stays `false` for a local http stack. `docs/https-runbook.md` is the switch as it was done.
- The foreman book's warehouse deduction never fires today (the shift close sends `work_logs: []` through sync-shift) — `docs/warehouse.md`. The write-off by scan («У-7») exists behind `warehouse_settings.auto_spend_by_scan`, off until the owner switches it on «Склад» after a stocktake; while it is on, the book's path returns early — `docs/orders.md` «The write-off by scan («У-7»)».
