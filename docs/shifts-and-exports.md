# Shifts, the merge rule, exports, background jobs

## Shift lifecycle and the merge

Status flows `draft` → `closed` → `exported`.

Several foremen each get their **own** `Shift` row for the same date and independently mark attendance for overlapping sets of workers. Reconciliation happens in `services/scheduler_service.py`:

- `execute_export_for_date` merges the day's closed shifts, builds Excel, uploads to Google Drive, Telegrams the admins, and flips the shifts to `exported`.
- `check_and_spam_conflicts` runs every 10 minutes but returns immediately unless the hour is 17 — it pressures foremen to agree before the 17:40 export.
- `catch_up_missed_exports` runs 5 seconds after boot and exports any still-`closed` day, so a server that was down over an evening self-heals.

**The merge rule lives in `core/timesheet.py` and nowhere else.** Presence comes from the **most recently submitted** record; hours come from the **minimum among the records that say present**. That last qualifier is the whole subtlety: a minimum over *all* records would let an earlier absence's zero win, so a worker marked present for a full day by the foreman who closed last would be paid nothing, with the timesheet still showing them present. `consolidate_attendance` was written twice — once in the 17:40 export and once in the admin's on-demand export — and the two copies happened to agree while nothing kept them agreeing. They are the same day's payroll in two documents. `tests/test_timesheet_merge.py` pins the rule and asserts neither service has grown its own copy again.

## A draft belongs to the foreman

**Attendance reaches management when the foreman submits the shift, not while he is filling it in.** `director_service.get_live_attendance_board(db, target_date, include_drafts=False)` reads `closed`/`exported` only; `GET /director/shifts/live-attendance?drafts=true` is the explicit ask behind «Показати чернетки» in the control panel, and only then do marks come back flagged `is_preliminary`. The same split already governs the day merge (`admin_service._day_shifts`) and the salary report.

This is a **reversal of an earlier owner decision** — drafts used to be included unconditionally, on purpose. The numbers moved under the director's eyes as the foreman typed, and «Зберегти зміну» decided nothing because everything was already upstairs. The docstring on `get_live_attendance_board` says so; do not "fix" the default back. `tests/test_live_attendance.py` pins both halves.

Two consequences worth knowing before they surprise someone:

- **«На зміні» reads 0 for most of the day**, until the brigades submit. That is the intended behaviour, not a broken counter.
- A director override on a draft row used to lose a race against the foreman's very next autosave `PUT`. By default that row is no longer visible to override — but «Корекція явки» in the dossier still works, because it writes by `worker_id` + date and never depended on what the board shows.

Deliberately unchanged: **output (`Виробіток`) still flows live.** `get_phases_analytics` and `get_live_shifts_status` are untouched, so the phases chart and «Бригадир в процесі» keep moving during the day — only the marks are held back.

## Closing a shift

Closing goes through `POST /foreman/sync-shift`, not `POST /shift/{id}/close` — no client calls the latter. Its payload replaces the shift's output **only when it actually carries `work_logs`**; an empty list means "leave the output alone", because the panel records output during the shift via `/shift/{id}/log` and sends `work_logs: []` at close. Treating that empty list as authoritative deleted every output row on the shift, so the act of closing a shift erased what it had produced — and the «Виробіток» sheet came out empty again, this time with the rows genuinely gone rather than merely unjoined. `tests/test_shift_close.py`.

Which workers a foreman may see is decided by `foreman_service.get_allowed_workers` — management roles are filtered out, and `senior_welder`/`senior_solderer` see only their own specialization.

## Reports must not lose people or orders

- **Both report queries must `outerjoin` `Worker`, not `join`.** Workers are hard-deleted (`admin_service.remove_worker`), and `work_logs.worker_id` is `ON DELETE SET NULL` — an inner join silently drops a departed worker's entire output from the daily export and the shop total. Rows with no worker are labelled "Видалений працівник". The single most valuable regression file is `tests/test_daily_export.py`: an inner join on a column the foreman panel never fills made the «Виробіток» sheet ship empty for months, with no error anywhere.
- **The foreman panel does not use production orders at all.** It sends `order_id: null` and identifies work by `battery_name`; reports `outerjoin` `ProductionOrder` and fall back to the battery name, so the "Замовлення" column shows a battery rather than an order number. (It used to send `0` — a reference to a non-existent order, now nulled by migration `a006a978024a` and blocked by an FK.)
- **HTTP headers are latin-1.** Any Ukrainian filename in `Content-Disposition` raises `UnicodeEncodeError` and 500s the whole response. Use `core.timeutils.content_disposition()`, never an f-string.

## Background jobs

APScheduler (`Europe/Kyiv`), all registered in `start_scheduler()`: draft reminder 17:30, conflict detector every 10 min, daily export 17:40, `pg_dump` backup to Drive 04:00 (see `docs/backups.md`), old-shift cleanup 03:00, stock depletion forecast 08:45, weekly defect report Friday 18:30. Every one of them reports out through Telegram to `super_admin`/`sub_admin` chat IDs.

Every job is wrapped in `job_guard("name")` at registration: an escaping exception is logged with a traceback, sent to Sentry, and Telegrammed to `super_admin`/`director`. **A job that swallows its own exception defeats this** — the export and backup deliberately re-raise after logging, and new jobs should too. A silent nightly failure used to be indistinguishable from success.

Sentry (`core/observability.py`, and `Sentry.init` in `main.tsx`) is a no-op unless `SENTRY_DSN` / `VITE_SENTRY_DSN` is set; both scrub cookies and headers so the `worker_code` session token never leaves the plant.

Structural check: `scheduler_service` must not contain a Telegram URL — that would mean it had gone back to sending notifications without retries. Everything goes through `telegram_service.send_message`.

## What the cleanup may delete

`cleanup_old_shifts` (03:00) deletes shifts older than `SHIFT_RETENTION_DAYS` (60) **only when `status == 'exported'`**. A Shift carries the day's attendance, which is payroll, its output, which is piece rate, and an `attendance_audit` trail that cascades away with it.

It used to delete by date alone. For an exported shift there is at least an Excel report on Drive; for one still in `draft` there is nothing — the 17:40 export takes `status == 'closed'` only, and so does the catch-up. Backups are kept 30 days. So a shift a foreman never closed left the backup rotation at day 30 and was deleted at day 60, after which it existed nowhere. Anything old enough to delete but unexported is now Telegrammed to the admins instead: it is a payroll day nobody reconciled, not garbage. `tests/test_shift_retention.py`.

## Known rough spot

The Windows print-agent URL `192.168.0.208:8001` is hardcoded in `scheduler_service.py`, and `192.168.0.109` remains the fallback `FRONTEND_URL` default in `auth_bot.py` / `telegram_service.py`. (CORS origins now come from `CORS_ORIGINS`; the frontend is same-origin since the HTTPS switch — `docs/https-runbook.md`.)
