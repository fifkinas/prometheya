# Full-site audit — 26.08.2026

Phase 1 of the owner's directive of 26.08.2026 («Сначала полный аудит сайта»).
Seven passes over the whole system. **Nothing in this pass was fixed** — that is
the point of it. Every finding carries a file and a line, a severity, and an
estimate of the work.

- Branch `dev`, HEAD `6bea461`.
- The earlier ledger — `docs/audit-2026-08.md` — is a different artefact: it
  tracks the 10–22 August modernization with fix status per row. This document
  is a findings report and holds no statuses.

## Severity, and what it means here

| | Meaning for this plant |
|---|---|
| **High** | Somebody can reach data or capability they should not have, or the system is wrong about who somebody is. Fix before the next deploy. |
| **Medium** | Real defect with a real cost — wrong money, a silent lockout, a leak inside management. Fix in the next batch. |
| **Low** | Consistency and polish. Fix when the file is open for another reason. |

Effort is my own estimate of unhurried work including a test and the gates.

---

## Two parts of the plan that did not run, and I will not pretend otherwise

1. **Pass 5's live-browser sweep.** The plan called for `chrome-devtools-mcp`
   to open the running site and measure real layout, contrast and paint. That
   MCP server is **not connected in this session** — the tool is not in my tool
   list, so no live page was opened. Pass 5 therefore ran as a static sweep of
   the source (below), which finds the classes and the tokens but cannot see a
   rendered pixel. **Contrast ratios under factory lighting and real tablet
   layout remain unverified.**

   *Closed on 26.08.2026, later the same day:* the pass ran with Playwright
   (headless Chromium) against the local stack at 768/1280/390 with a
   management session — computed-style WCAG contrast of every visible text
   run, and the rendered box of every interactive element. It found
   `--p-ink-subtle` under AA in **both** themes (4.47 light, 3.51 dark on the
   raised surface — the dark half is exactly what a source sweep cannot see),
   34px filter chips on the foreman roster, and a 40/42px tab bar and toggle.
   All fixed and re-measured clean; commit `7b05025`. Factory *lighting*
   remains the one thing a headless browser cannot judge.
2. **The CI run for `6bea461`.** `gh` is not installed on this machine (neither
   shell), so the GitHub Actions result was not read. Every gate was instead run
   locally, plus `check_migration_repairs.py` and `check_backup_restore.py` in
   the container. That is parity, not proof.

   *Closed on 26.08.2026, at the end of the closing batch:* the Actions API
   answers with the credential git already stores for this repo, so runs are
   read directly now and `gh` never became necessary. The distinction this
   paragraph draws turned out to be load-bearing on the very next push. Every
   gate passed here and `quality-control` failed anyway: the hosted runner is
   **UTC** and this machine is **Europe/Kyiv**, and `SalaryRunsList` formatted
   the payroll run stamp through `new Date()` — so a run made at 14:33 in the
   plant printed as 11:33. That is a defect in the component and not in the
   test (`formatMarkClock` in `director.utils.ts` had already written down why),
   and it is invisible to every run on a Kyiv clock. Fixed in `03a7450`. Run the
   gates locally, by all means; it is still not the run that gates the deploy.

---

## What has been acted on since

The report itself is a snapshot and keeps no statuses. This one line is the
exception, because a document that goes on describing a fixed hole is worse
than no document:

- **H-1** and **M-1** were fixed in the batch that followed this audit — the two
  auth-lifecycle findings, taken as their own batch as the plan's risk section
  requires. `tests/test_archived_access.py`; the reasoning is written up in
  `docs/auth.md` under «Leaving the plant».
- **H-3**, **M-2**, **M-5**, **M-7** and **M-8** were fixed in the batch after
  that — the five that needed no decision from the owner, only work. Tests in
  `test_leaderboard_rates.py`, `test_exported_shift_immutable.py`,
  `test_auth_security.py`, `test_notifications.py` and `test_auth_bot.py`.

  One correction to M-7 while fixing it: there are **five** hand-kept
  recipient lists, not four. `services/export_job.py:380` (`_admin_chat_ids`,
  the evening export result) has the same defect and was missed in the sweep
  below — it does not match the grep the other four were found with, because
  it hides behind a helper name rather than sitting at the call site. It is
  fixed with them, and a structural test now fails if a sixth appears.
- **L-2**, **L-3** and **L-4** followed in the next batch — the payload
  contract for pay rates (`tests/test_worker_contacts.py`), the ten tablet
  buttons to 44px, and the three emoji glyphs to lucide.
- **H-2**, **M-3**, **M-4**, **M-6** and **L-1** — the five that waited on a
  decision — closed the batch, on the owner's instruction of 26.08.2026 to
  finish everything outstanding. What was decided, and why:

  - **M-6**: the four per-person rate columns came off every screen rather
    than being wired into payroll. The prod data settled it — one person in
    the plant has a rate at all, and it is a monthly salary (20000) typed into
    an hourly field, so wiring it would have printed a 3.6M ₴ payslip. The
    columns and their values stay in `workers`; deleting a figure somebody
    entered on purpose is not this batch's business. Piece rates have data
    waiting for them (`work_logs.task_type` is exactly the three task types),
    and that is a feature to design — starting with whether a defective piece
    is paid, which only the owner can answer.
  - **H-2**: both halves are real, and both are fixed. Every run now writes a
    `salary_report_runs` row (rates, the high-rate set as codes, who, when,
    the totals) and the sheet carries a stamp saying the same, so two copies
    of one period can be told apart. The per-day half needed data that did not
    exist: the post came from the live `workers.specialization`, so
    `attendances.spec_code` now records the post held when each mark was made
    and payroll prices each day by its own stamp. Historic rows were
    backfilled with the current post — exactly what the old report produced
    for them, so no already-issued payslip moves.
  - **M-4**: the payroll workbook has its own right, `export_salary`, seeded
    to «Керівник» and the HR manager. «Бригадир» loses it, which is the point
    of the finding. It is an editable row like every other right, so the owner
    can hand it back in «Системні ролі» without a deploy.
  - **M-3**: a post change now RETURNS the question rather than applying the
    post's default bundle or ignoring it. All three editors ask it at the
    moment the post changes; yes goes through the ordinary role change, with
    its ladder checks, its session revocation and its journal line.
  - **L-1**: the journal is `MANAGE_SYSTEM`, matching the panel's own nav,
    which has always filed «Журнал» under manage_system. The overview's change
    feed and a person's «Журнал» tab hide behind the same flag, so the one
    elite foreman in the plant sees no widget that would answer 403.

  Tests: `test_salary_report.py`, `test_export_salary_right.py`,
  `test_post_role_suggestion.py`, `test_worker_contacts.py`,
  `test_leaderboard_rates.py`, and on the frontend `SalaryRunsList.test.tsx`
  and `WorkerCardModal.test.tsx`.

Nothing in this document is now open. The findings themselves stand as
written — where the fix differs from what a finding proposed, the entry above
says so and why.

---

# Findings

## H-1 — Archiving somebody ends nothing. They keep working. · **High** · ~3 h

`Backend/services/admin_archive.py:78-93` writes `archived_at`, writes
`archived_by_id`, writes a journal row, commits. That is the whole of it.

It does **not** bump `workers.token_version`, and it does **not** end the
person's rows in `worker_sessions`.

And nothing on the way in ever looks at the column. `archived_at` is read by
exactly nine non-test files:

```
alembic/versions/a1c9e4b7d302_workers_archive.py
database/models.py
services/admin_archive.py
services/admin_leaderboard.py
services/admin_people.py
services/broadcast_service.py
services/director_live.py
services/foreman_service.py
services/role_service.py
```

`core/security.py`, `services/auth_service.py`, `api/routers/auth.py` and
`auth_bot.py` are **all absent from that list**. `get_current_user`
(`core/security.py:558-660`) resolves the cookie, checks `token_version`,
checks the session row, checks the 2FA link, checks the LAN policy — and never
asks whether this person still works here.

Consequences, in order of how bad they are:

- An **archived manager can log in fresh**, today, with their password and
  their Telegram, and the geo-split (`core/security.py:621`) deliberately lets
  management work **from anywhere**. Archiving a foreman who left on bad terms
  removes them from the rosters and leaves their account fully live over the
  internet, indefinitely.
- An archived worker's existing cookie keeps working for its remaining life.
- Their `worker_sessions` rows stay `live`, so «Пристрої» would show the
  account as in use — which is true, and is the only place it shows.

The archive was built as a roster filter and it does that job correctly
everywhere — `get_allowed_workers`, the leaderboard, `director_live`,
`broadcast_service` all filter it. It was never wired to authentication.

**Fix**: `archive_worker` bumps `token_version` and revokes the person's live
sessions with a reason; `get_current_user` refuses a worker whose `archived_at`
is set; `process_login` refuses the same. `restore_worker` needs nothing — a
returning seasonal hand simply logs in again.

## H-2 — The salary report reprices closed history from today's dictionary · **Medium-High** · ~1 day

`Backend/services/director_salary.py`.

Two things move under the report's feet:

1. **The high-rate set is read live.** Lines 289-292 select
   `Specialization.code WHERE is_high_rate IS TRUE` — the flag as it stands at
   the moment the button is pressed. Line 236 then prices every hour in the
   period with it. Flip «Висока ставка» on a post today and **last month's
   already-issued payroll report regenerates with different numbers.** There is
   no record of what the flag was when the money was paid.
2. **The two rates are typed into the modal.** `generate_salary_report(…,
   rate_high, rate_low)` takes them as arguments. Nothing stores what was used,
   so a report cannot be reproduced — only re-guessed.

Also: the person's post is taken from `latest = max(pool, key=submitted_at)`
(line 205) — the most recent record inside the period. Somebody promoted on the
15th is priced at the new post's rate for the whole month, including the first
fourteen days.

**Fix** is a decision before it is code. The honest version stores, per report
run, the rates and the high-rate set used, and reads the post per **day**
rather than per person. The cheap version at least stamps the report with the
parameters so two copies can be told apart. See also M-6 — the per-person rate
columns that exist and are ignored.

> **Fixed 26.08.2026, the honest version — with one thing this finding got
> wrong.** Reading the post «per day» was not a matter of grouping differently:
> the post came from the joined `workers` row, so every day of the period
> carried the same value and no regrouping could have separated them. The post
> a person held on a given day was not recorded anywhere. `attendances.spec_code`
> records it now — every write path stamps the mark — and payroll prices each
> day by its own stamp, falling back to the live post for rows older than the
> column. Alongside it, `salary_report_runs` stores what each run was priced
> with and the sheet prints the same as a stamp under its title.

## H-3 — The leaderboard hands every foreman the stealth apparatus · **Medium-High** · ~2 h

`Backend/services/admin_leaderboard.py:137-160`, route
`Backend/api/routers/admin.py:513-527`, gated on `Permission.VIEW_ALL_LOGS`.

The **pay rates** on this payload are correctly gated — `include_rates` is
`role_rank(...) >= FULL_AUTHORITY_RANK` (admin.py:525), and the comment there
records why. Nothing else is.

Every holder of `VIEW_ALL_LOGS` — which is `super_admin`, `sub_admin`
(«Бригадир») and `hr` — receives, for **every** person on the roster:

```
is_hidden, is_hidden_from_status, show_in_status_when_hidden,
is_hidden_from_rating, stealth_until, stealth_reason,
stealth_set_by_id, stealth_set_at
```

`stealth_reason` is free text somebody in management typed about a named
employee. `stealth_set_by_id` names who typed it. A foreman's screen does not
draw any of it — the filtering is client-side — so a foreman opening devtools,
or reading the response in the network tab, reads management's private notes
about their colleagues and about themselves.

Two neighbouring routes already do this correctly and **filter on the server**:
`/director/shifts/live` and `/foreman/workers`.

**Fix**: the stealth block travels only at full authority, exactly as
`include_rates` already does one line above. `is_hidden` itself probably has to
stay (rosters need it) — the reason, the author and the timestamp do not.

## M-1 — Changing a payroll number silently signs the person out · **Medium** · ~2 h

`Backend/services/admin_people.py:285-296`.

The JWT `sub` is the payroll number (`claims.code`), and `get_current_user`
resolves it with `select(Worker).where(Worker.unique_code == claims.code)`
(`core/security.py:577`). Changing `unique_code` therefore invalidates every
cookie the person holds — and the function bumps nothing and revokes nothing,
so nobody is told.

What the person experiences: mid-shift, every request starts answering 401
«Сесія недійсна». What «Пристрої» shows them, if they can reach it: their
device, live. What the person who made the edit sees: a successful save.

There is a sharper edge behind it. The delete path frees the number back into
circulation (`admin_archive.py`: «Табельний номер {code} звільнено»; the
allocator fills gaps from below). A cookie naming a freed number, once that
number is re-issued to a **new hire**, resolves to a different human. The only
thing between them is `session_matches(user, claims.version)` — the new
person's `token_version` versus the old cookie's. That will usually differ and
usually refuse. «Usually» is the wrong word for this.

**Fix**: bump `token_version` and end the person's sessions in the same
transaction that changes the number, with a reason the device list can show.
One line beside the existing `changes.append(...)`.

## M-2 — A supervisor can rewrite an exported day through the foreman routes · **Medium** · ~2 h

`assert_can_edit_shift` (`Backend/services/foreman_service.py:73-95`) waves rank
≥ `SUPERVISOR_RANK` straight through:

```python
if user.system_role in supervisor_roles():
    return shift
```

— before the `if shift.status in ("closed", "exported")` check on line 92. For
a **closed** shift that is deliberate and is exactly what item 2.2 shipped. For
an **exported** shift it is a gap: an exported day's numbers are on Google Drive
and somebody was paid from them.

The director's own panel refuses precisely this. `assert_day_not_exported`
(`Backend/services/director_common.py:22-38`) exists for it, its docstring says
so, and `director_attendance.py` calls it at lines 84, 210, 294 and 351.

The three foreman routes do not:

- `PUT /shift/{id}/attendance/{worker_id}` — `api/routers/foreman.py:288`
- `POST /shift/{id}/log` — `api/routers/foreman.py:304`
- `DELETE /shift/log/{log_id}` — via `foreman_service.py:1419`

So the same edit is refused on one screen and accepted on another, by the same
person, against the same day. Today only rank 6 («Керівник») is affected — this
is not privilege escalation, it is the database and the paid document silently
diverging.

`POST /shift/{id}/close` is fine: `foreman_service.py:640` refuses `exported`
explicitly.

**Fix**: `assert_can_edit_shift` calls `assert_day_not_exported` before the
supervisor return, and `reopen_exported_day` stays the documented way past it.

## M-3 — A post's default role is applied once, at registration, and never again · **Medium** · ~3 h

`default_role_for_specialization` (`Backend/services/role_service.py:558`) has
exactly one caller: `Backend/services/admin_people.py:208`, inside worker
creation.

`update_worker_profile` changes `specialization` (line 276) and never revisits
`system_role`. So the screen the owner photographed — «Посада „Груп лідер“ за
замовчуванням дає „Працівник“» — states a rule that holds for new people only.
Move somebody from «Пакувальник» to «Бригадир» and the dictionary says they get
a foreman's rights; the account does not get them.

This is item 2.9's other half. 2.9 asked whether the mechanism fires at all; it
does, on registration. This is the case it does not cover.

**Fix** needs a decision first: silently re-grant on a post change is dangerous
(a post edit becomes a rights edit), and doing nothing is what we have. My
recommendation is the middle: the post-change save shows «Посада „X“ за
замовчуванням дає „Y“ — застосувати?» and applies it only if pressed, journaled
as a rights change like any other.

## M-4 — `/director/export/salary` is the least-gated export in its own file · **Medium** · ~1 h

`Backend/api/routers/director.py`:

| Route | Gate |
|---|---|
| `/export/salary` (line 215) | `VIEW_ALL_LOGS` (line 224) |
| `/export/attendance` (line 263) | `DOWNLOAD_EXCEL` (line 268) |
| `/export/output` (line 289) | `DOWNLOAD_EXCEL` (line 294) |

Payroll — the most sensitive document the plant produces — is gated one notch
**below** the attendance sheet sitting next to it.

Being precise about the effect: `sub_admin` holds **both** rights, so simply
switching to `DOWNLOAD_EXCEL` would change nothing at all. A foreman can
download every person's earnings today, and would still be able to. The finding
is not the wrong constant — it is that this route has no gate of its own.

**Fix**: payroll needs its own right, or `FULL_AUTHORITY_RANK` the way
`include_rates` is done in `admin.py:525`. HR's access is a separate owner
decision — she is plausibly meant to have it.

## M-5 — Login rate limits count the whole plant as one caller · **Medium** · ~1 h

`Backend/api/routers/auth.py`:

- `/login` — `RateLimit("auth_login", limit=30, window=600)` (line 114)
- `/identify` — `RateLimit("auth_identify", limit=20, window=600)` (line 157)

Both key on the address. The plant reaches the network through one NAT hairpin,
so that is **one counter for everybody**. Thirty logins in ten minutes is an
ordinary shift change, and the person who trips it is never the person who
filled it.

This is a solved problem in this very file. `qr_session_subject`
(`auth.py:272-288`) counts `/auth/check` against the QR session with a loose
per-address ceiling stacked underneath, and its docstring explains the NAT
hairpin in full. `core/ratelimit.py:85-92` documents the pattern as the thing to
do. `LoginRequest` already carries `session_id`, and `IdentifyRequest` carries
an optional one (line 152) — so the fix is the existing function, passed as
`key_by`, plus the loose ceiling.

Mitigating: `/login` is behind `require_factory_lan` (line 121), so this is not
an internet-facing lockout. The exposure is that the ceiling costs the shift
more than it costs an attacker who is already on the LAN.

## M-6 — Four pay-rate columns are edited, stored, shipped, and priced into nothing · **Medium** · ~decision, then 1 day or 1 h

`hourly_rate`, `rate_solder`, `rate_weld`, `rate_assemble`.

- Declared: `Backend/database/models.py:104-107`
- Written: `Backend/services/admin_people.py:334-339`, full authority only
- Shipped: `Backend/services/admin_leaderboard.py:180-183`, full authority only
- Edited: `Frontend/.../dossier/DossierFinances.tsx:51-76`, `WorkerCardModal.tsx:151-154`,
  `MobileAuth/components/AdminDashboard.tsx:84-87`

**No calculation anywhere reads them.** Every reference in the codebase is a
form value, a payload key or a schema field. The salary report (H-2) prices from
two numbers typed into a modal and a boolean on the post — never from the
person's own rate.

So the plant has a screen where a director carefully enters four numbers per
employee, and those numbers do nothing. Somebody believes they matter.

**Fix** is a product decision, not a defect: either wire them into the salary
calculation (and H-2 becomes the same job) or take the fields off the screen.
The one outcome that must not continue is the current one.

## M-7 — Notification recipients are picked by role code, not by right · **Medium** · ~2 h

Four places select who gets told by naming role codes:

| Where | What it says |
|---|---|
| `Backend/services/telegram_service.py:330` | `Worker.system_role == "super_admin"` |
| `Backend/services/broadcast_service.py:324` | `Worker.system_role.in_(["sub_admin", "super_admin"])` |
| `Backend/services/stealth_expiry.py:88` | `Worker.system_role == "super_admin"` |
| `Backend/auth_bot.py:455` | `Worker.system_role.in_(["sub_admin", "super_admin"])` |

Roles are editable at runtime in this system — the owner can create a bundle and
grant it rights. A bundle created tomorrow that holds every right a director
holds will be told about nothing, because it is not spelled `super_admin`.

`roles_with(permission)` exists at `Backend/core/role_registry.py:416` and its
docstring says it exists exactly for this: «used to pick notification targets by
what a person may see rather than by a list somebody has to maintain».
`workers_with_permission` is already used correctly by
`foreman_service.py:_notify_other_admins`.

Two of the four also miss the `archived_at` filter, so an archived manager is
still messaged (compare H-1 — they can also still log in).

## M-8 — The Telegram bot authorizes by role code too · **Medium** · ~1 h

- `Backend/auth_bot.py:69` — `if not worker or worker.system_role not in ["sub_admin", "super_admin"]`.
  This guards `/shout`, which is **the plant's loudspeaker**.
- `Backend/auth_bot.py:223` — same shape, `super_admin` only.

Same root cause as M-7, but this one is an authorization check rather than a
recipient list, which is why it is listed separately. A runtime bundle holding
`MANAGE_SYSTEM` cannot speak through the loudspeaker; a legacy holder of
`sub_admin` who has had rights stripped still can.

The bot is a separate process and reads roles through `ensure_roles_fresh`, so
`permissions_for` is available to it. This is a swap, not a new mechanism.

## L-1 — `/director/action-logs` shows foremen the security journal · **Low-Medium** · ~1 h

`Backend/api/routers/director.py:614-618`, gated on `VIEW_ALL_LOGS` — so every
foreman.

The journal carries temporary-password issues, role changes, archive and
deletion events, stealth reasons, and — since item 2.8 shipped — the old and new
values of edited phone numbers and email addresses in plain text
(`admin_people.py:330`: `changes.append(f"{label}: '{old}' на '{new}'")`).

An audit log is a management artefact. Whether a foreman should read it is an
owner decision rather than an obvious bug, which is why this is Low-Medium and
not Medium — but the contact-detail rows are new as of yesterday and were never
weighed against this gate.

## L-2 — `SpecUpdate`'s rate defaults zero the rates on an omitted key · **Low (latent)** · ~30 min

`Backend/api/routers/admin.py:63-66`:

```python
hourly_rate: float = 0.0
rate_solder: float = 0.0
rate_weld: float = 0.0
rate_assemble: float = 0.0
```

`update_worker_profile` then assigns them unconditionally inside the
full-authority branch (`admin_people.py:336-339`). A full-authority caller who
omits the four keys **erases all four rates**, and the journal records only
«фінансові ставки».

Three fields in the same function get this right — `starts_on`, `phone` and
`email` all read `data.model_fields_set` and treat an omitted key as «не
чіпати» (lines 304, 320). The rates are the one field group that does not.

No live path hits it: all three frontend callers send all four values, and the
one that could be missing them (`MobileAuth/AdminDashboard.tsx`) is below full
authority, where the branch does not run — a comment there
(`AdminDashboard.tsx:71-74`) reasons through exactly this and is correct.

So this is a trap in the API contract, not a bug on screen. Filed because the
next caller written against this route will fall into it.

## L-3 — `Button size="sm"` is 36px, under the 44px this app sets everywhere else · **Low** · ~2 h

`Frontend/src/components/ui/Button.tsx:42-48`:

```
sm:   px-4 h-9        →  36px
md:   px-6 h-11       →  44px
lg:   px-8 h-14       →  56px
xl:   px-10 h-[72px]  →  72px
icon: w-11 h-11       →  44px
```

44px is the target this codebase already committed to: `icon` is 44, `md` is 44,
`TopBar.tsx:24`'s `ICON_BUTTON` is `h-11 w-11`, and the Modal close button was
deliberately raised to it.

Measured usage: **62** `<Button size="sm">` across the app, of which **10** are
on tablet or foreman screens — the ones touched with gloves on.

(An earlier count of 103 in my notes was wrong: it matched `size="sm"` on
`Badge` and `Spinner` too. 62/10 is the real figure.)

**Fix** is not «delete the size». It is: `sm` stays for desktop-dense panels,
and the ten tablet sites move to `md`. Worth doing while the tablet screens are
open for something else.

## L-4 — Three UI glyphs are emoji where the app uses lucide everywhere else · **Low** · ~20 min

- `features/control-panel/sections/dossier/DossierAttendance.tsx:117` — `💬 {m.comment}`
- `features/control-panel/sections/dossier/DossierAttendance.tsx:128` — `🔒 Закріплено керівництвом`
- `TabletApp/components/tabs/AttendanceTab.tsx:545` — `🔒 Закріплено керівництвом`

Both carry meaning, so this is not decoration and not slop in the sense the
Phase 0 rule targets. It is inconsistency: everything else in the app draws
state with a lucide icon, sized and coloured with the tokens, and these three
render at whatever the platform emoji font decides — which on the shop-floor
tablets is not the same font as on the director's desktop.

`MessageSquare` and `Lock` are already imported elsewhere in the codebase.

---

# Found, and I recommend **not** fixing — with the reason

**The one gradient.** `TabletApp/components/ShopDashboard.tsx:393` —
`bg-gradient-to-br from-accent-hover to-accent` on the «Кінець зміни через»
panel of the shop-floor TV. It is the single gradient in the entire codebase,
it is on a wall display read from across a room, and making one panel louder
than the rest of a dashboard is what a wall display is for. This is not the
purple-hero slop the Phase 0 rule bans.

**`/auth/check`'s rate limiting.** Already solved properly (`auth.py:272-300`),
with the reasoning written down. Leave it exactly as it is; M-5 is about copying
it, not changing it.

**Fail-open rate limiting when Redis is down** (`core/ratelimit.py:94`). The
comment argues the plant must not stop because a supporting service broke, and
that password, 2FA and lockout are all still in front. I agree. Do not "harden"
this.

**Recharts and the bundle.** Measured on the last build: gzipped, PhasesChart
97 KB / vendor 93 KB / ControlPanel 67 KB / index 25 KB / CSS 10 KB, PWA
precache 1753 KiB. Recharts is correctly lazy — it is in `PhasesChart`, not in
`index`. The shop tablets load `index` + CSS = 35 KB gzipped and never touch the
charts. There is nothing to win here that is worth a refactor.

**The `assert_can_edit_shift` supervisor bypass itself.** Deliberate, and item
2.2 depends on it («Здати за бригадира»). M-2 narrows it to the exported case
and nothing more — do not remove the bypass.

**The hardcoded print-agent address** `192.168.0.208:8001`
(`scheduler_service.py`). Already in CLAUDE.md's known-rough list, already
survived one DHCP incident, and the real fix is the router reservation the owner
already made. Config-ifying it moves the problem into a file nobody edits.

**Number reuse after `mode="delete"`** beyond what M-1 already says. The
allocator refilling gaps is a deliberate design («Табельний номер {code}
звільнено»), the archive path exists precisely so a person's number can be
reserved forever, and the owner has both options on the confirmation screen. Fix
M-1 and the residual risk goes with it.

---

# What was checked and is clean

Worth writing down, because «we looked» is a finding too.

**Every route is gated.** A sweep of all thirteen route files for handlers with
no permission dependency and no `current_user` returned 13 hits, and every one
of them is either the login flow (`/auth/login`, `/auth/identify`,
`/auth/kiosk-unlock`, `/auth/check`, `/auth/logout`, `/foreman/request-auth`,
`/foreman/auth-status`, `/foreman/check-session`, `/foreman/confirm-auth`,
`/foreman/deny-auth`) or a deliberately public TV route (`/public/leaderboard`,
`/public/shifts/live`, `/public/quality/today`). **Every one carries a rate
limiter.** There is no forgotten open endpoint.

**The concurrency work holds up.** `_get_or_insert_shift`
(`foreman_service.py:387`) is `INSERT … ON CONFLICT DO NOTHING` on
`uq_shifts_foreman_date`, with the two-rows-then-500 failure recorded in its
docstring. `upsert_attendance` (line 1292) and `_upsert_attendance` (line 1064)
are both single-statement `ON CONFLICT DO UPDATE` with
`where=Attendance.locked_at.is_(None)` — the lock is checked against the row in
the table, not in Python. `_upsert_attendance` deduplicates a replayed payload
by worker before the statement, because `DO UPDATE` cannot touch one row twice.
`process_offline_sync` bounds the backdate window, honours invariant 23 (empty
`work_logs` means leave output alone), and refuses to regress a shift out of
`exported`. Two panels editing one shift cannot clobber each other into a
duplicate; the only clobber left is the exported one, which is M-2.

**The device/session work from item 2.6 is sound.** A cookie with no `sid`
still works (`core/security.py:594-598`) and the comment says why. A session
whose `worker_id` disagrees with the cookie is refused rather than trusted (line
603). Renewal moves the session row with the cookie so the nightly prune cannot
delete a live login (line 636). `session_cleanup.py` deletes only rows whose
cookie died more than ninety days ago, and logs only when it did something.

**Accessibility labelling is clean.** Across 112 `.tsx` files: **zero**
unlabelled icon buttons — every `<button>` in the codebase has either visible
text or an `aria-label`. Five raw `<input>` elements without an `id` came up and
all five are false positives: two are the `Input`/`Select` primitives that wire
`htmlFor` themselves, and three are wrapped in a `<label>` (implicit
association, valid).

**The anti-slop sweep is essentially clean.** Across all `.tsx`/`.ts`/`.css`:
4 emoji (one of them in a docstring, three are L-4), 1 gradient (the TV, above),
**0** `backdrop-blur` — the single match is a comment in `Modal.tsx:194`
explaining why the blur was removed and what it cost — and **0** hardcoded hex
outside `index.css`; the single match is inside a comment describing a past bug.
Toasts name what happened rather than saying «Успішно!».

**The geo-split is coherent.** Workers (QR, no password) are LAN-only; management
(password + Telegram 2FA) works from anywhere, enforced per request at
`core/security.py:621`. `require_factory_lan` is applied to `/auth/login` and
`/auth/kiosk-unlock` and correctly *not* to the management password flow.

---

# Fix order I would take

1. **H-1** — an archived person keeping a working account is the only finding
   here that is a security incident waiting for a date.
2. **M-1** — same family, one transaction, and it is currently a silent lockout
   somebody will report as «сайт сломался».
3. **H-3**, then **L-1** — the two leaks inside management, both an hour each.
4. **M-2** — small, and it stops the database drifting from a paid document.
5. **M-5** — one `key_by` argument, and it is the finding most likely to bite on
   an ordinary Monday.
6. **M-7** and **M-8** together — one substitution, four call sites plus two.
7. **M-6** and **H-2** as one piece of work, after the owner decides what the
   rates are for. This is the largest item and the only one that needs an answer
   before code.
8. **M-3** — needs the owner's answer on whether a post change may move rights.
9. **L-2**, **L-3**, **L-4** — when those files are next open.
