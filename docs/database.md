# Database: constraints, migrations, indexes

## The database enforces the rules, not only the code

Until migration `d3f1a70c9e42` this schema had two unique constraints — both incidental, from `unique=True` on a column — and **no CHECK constraints at all**. One shift per foreman per day, one timesheet row per worker, stock is not negative, hours are hours: every one of those lived only in Python, on one code path, and none of them held when two requests raced.

So: **a rule about what the data may be belongs in the schema.** The service layer still checks it — that is what produces a Ukrainian 422 a person can act on — but the constraint is what makes it true.

- **Natural keys**: `shifts(foreman_id, date)`, `attendances(shift_id, worker_id)`, `battery_specs(battery_name, material_id)`. Insert against these with `INSERT … ON CONFLICT` (`pg_insert` from `sqlalchemy.dialects.postgresql`), never select-then-insert. Two shifts for one foreman did not merely duplicate: both call sites read the shift with `scalar_one_or_none()`, so from that moment the panel answered **500 to every open and every close** of that day.
- **Anything that violates a constraint reaches the user through `CONSTRAINT_MESSAGES` in `main.py`** as a Ukrainian sentence and a 409/422, not the generic 500. `tests/test_schema_contract.py` fails if a constraint is added without a message.
- Value CHECKs cover `shifts.status` and `material_transactions.tx_type` — closed sets, every writer of which is in this repository. `workers.system_role` was one of them until batch 10; the set stopped being closed when the director gained the ability to create roles, so the CHECK became an FK (see below). **`work_logs.task_type` is deliberately not constrained**: today's code always writes a `TaskType` value, but the column has years of history written by code that did not, and a repair step would have to guess at content nobody here can see.
- `default=` in a model is **client-side** — SQLAlchemy fills it in as the ORM builds the INSERT, and it does not exist in the database. Columns that matter carry `server_default` as well.
- **Every attribute is `name: Mapped[T] = mapped_column(...)`, and `T | None` is what says the column is nullable.** SQLAlchemy reads the annotation when the call does not state `nullable=` — so writing `Mapped[str]` over a column the database lets be NULL quietly proposes a schema change on the next `alembic check`, and writing `Mapped[str]` when it is nullable tells every caller a lie. The lie is not academic: `Worker.unique_code == None` renders as `unique_code IS NULL`, so a lookup by a payroll number that turned out to be missing found whoever *else* has none rather than nobody. Three paths were doing exactly that until 4.4; `tests/test_nullable_columns_are_not_assumed.py` holds them, and `tests/test_model_annotations.py` refuses a new bare `Column()`.
- **Making a column NOT NULL is a migration, not an annotation.** If the annotation and the schema disagree the schema is right — change it the repair-then-constrain way below, and only then narrow the type.

## Migrations

Alembic is the sole source of truth for schema. `Base.metadata.create_all` has been removed from `main.py`; `Backend/prestart.sh` runs `alembic upgrade head` as the container ENTRYPOINT before uvicorn starts. On a pre-existing database with no `alembic_version` **row**, prestart stamps the baseline (`c5e4c87f84ab`) first, so the factory DB adopts migrations without manual steps.

**A migration that fails is the factory not starting.** `prestart.sh` is the ENTRYPOINT, so `alembic upgrade head` runs before uvicorn does — at six in the morning, on a shift day, against data nobody here can inspect. Two rules follow:

1. **Repair, then constrain, in the same migration.** Backfill the NULLs, clamp the out-of-range values, map the unknown enum values, merge the duplicates — and only then add the constraint. Never delete a row that carries information: `d3f1a70c9e42` merges duplicate shifts by moving their output and timesheets onto the survivor, and re-parents the audit trail before dropping a duplicate timesheet row. Every repair prints how many rows it touched.
2. **Prove it on a broken database.** `alembic upgrade head` from empty proves nothing — an empty database satisfies every constraint ever written. `scripts/check_migration_repairs.py` builds a scratch database at the previous revision, damages it every way the constraints would reject (duplicate shifts with output on both, a NULL presence flag, a 99-hour day, `NaN` stock, an `AUTO_SPENT` typo), migrates it, and checks the repairs preserved the data. It runs in CI.
3. **Rehearse it on the plant's own data.** Synthetic damage proves the migration survives the breakage we thought of; it cannot say how many *real* rows the repair is about to change, or how long the factory will wait for it. `python scripts/staging_migrate.py --down` dumps the live database into a staging Postgres on the same machine, runs the migration there, and prints the revision, the elapsed time and every table whose row count moved — exiting non-zero if one came out smaller. Run it before pushing a migration to `main`. Details: `docs/staging.md`.

To run the repair check against the container:

```bash
docker compose cp scripts/check_migration_repairs.py backend:/app/
docker compose exec -T -w /app backend python check_migration_repairs.py
```

Known false positive: `alembic check` always wants to drop `ix_workers_full_name_lower` — a functional index on `lower(full_name)`, created with raw SQL in migration `ac819c646915` because a model cannot declare it in a form autogenerate recognises. Everything else it reports is real.

## Transaction ownership

**Routers never commit.** A service function owns exactly one transaction — it commits, and on failure rolls back and re-raises. A route therefore reads as authorization + service call + dashboard notification, and a partial commit cannot hide inside handler code. `api/routers/foreman.py` was the last holdout (4 commits) until Phase C moved them into `foreman_service`.

## `is_hidden` and the rest of stealth

`is_hidden` is `NOT NULL DEFAULT false` (migration `7cb62549afdc`, which backfills first). Still filter with `.isnot(True)`, never `== False` — `NULL = false` is NULL in SQL and silently drops the row. That is what emptied the director's foreman list, and old code elsewhere may still hold NULLs.

A stealth **level** is a name for a combination of flags and is never stored. Since batch 10 the numbers climb with how much they hide: 1 = `is_hidden_from_status` (off the «Статуси бригадирів» board only), 2 = `is_hidden` + `show_in_status_when_hidden` (hidden everywhere except that board), 3 = `is_hidden` (hidden everywhere, unmarkable). Renumbering them changed labels and test names, no SQL.

`is_hidden_from_rating` (migration `c4e8b7d3f2a6`) is **not** a fourth level but a separate axis: its one reader is `get_public_leaderboard`, so the person keeps their place in every roster, timesheet and export and merely leaves the shop-floor TV board.

The same migration adds the paperwork — `stealth_reason`, `stealth_set_by_id` (self-FK, SET NULL), `stealth_set_at`, `stealth_until`. `stealth_until` has exactly one writer, the 03:05 `expire_stealth` job — every reader stays the plain flag read it always was.

**The reason is optional (batch 13, `a4e7c2b9f513`).** `ck_workers_stealth_reason` used to demand one from every row with `is_hidden` or `is_hidden_from_status` set, and the 422 in `update_worker_profile` said the same thing first. Both are gone by owner decision: hiding somebody is usually urgent, and what the reason was standing in for is recorded either way — `stealth_set_by_id` and `stealth_set_at` name who and when, and `AdminActionLog` keeps the line. NULL means «причину не вказано», which is also what a stealth set before `c4e8b7d3f2a6` looks like, so every reader already handled it. A blank reason is stored as NULL, never as `''`.

That migration is one of the few whose dangerous direction is **down**: `downgrade` re-imposes the constraint on rows that were legal without it, so it backfills the same placeholder `c4e8b7d3f2a6` used before re-creating it (invariant 10). Step 8 of `scripts/check_migration_repairs.py` walks that leg for real — it plants a reasonless hidden worker at head, downgrades, and checks both that the constraint came back and that the person is still hidden.

## Roles as data (`roles`, `role_permissions`)

Migration `f2a6c9b4d817` turns the access map into two tables: `roles` (`uq_roles_code`, `ck_roles_rank` bounding the ladder at 0..6) and `role_permissions` (`uq_role_permissions_role_perm`, FK to `roles.code` ON DELETE CASCADE). The rules that made it survivable:

- **The code is the key, not the id.** `workers.system_role` still stores the bundle's `code`, which is why `roles.code` carries a unique constraint for the FK to point at — fourteen places compare that string to a literal.
- **`ck_workers_system_role` is replaced by `fk_workers_system_role` ON DELETE RESTRICT.** The set stopped being closed the moment the director could invent a role; RESTRICT is also the guard that stops a worn bundle from being deleted, even by a hand-written DELETE.
- **`specializations.default_role_code`** — the bundle a person is given when registered onto that post. Every existing post is seeded with `worker`, which is exactly what a post granted before.
- The migration follows invariant 10 end to end: create → seed the seven bundles and their rights from `BUILTIN_ROLES` → seed `default_role_code` → **repair** orphaned `workers.system_role` values by parking them on `worker` and logging each one → only then add the FK. `scripts/check_migration_repairs.py` proves it on a database that already has an orphan.

### A new table that must not sign the plant out (`a9f4d21e6b70`)

`worker_sessions` has nothing to repair — it is new, and every column is either
NOT NULL with a server default or nullable on purpose. What it does have is a
promise, and the promise is the reason the migration's docstring is longer than
its body: **the deploy signs nobody out.** Every cookie the plant held that
morning was minted without a `sid`, there is no row here for any of them, and
`get_current_user` goes on honouring them on `token_version` alone.

Two schema decisions worth knowing before touching it, both pinned by
`check_migration_repairs.py`:

* **`ON DELETE CASCADE`**, unlike every other foreign key to `workers` in this
  schema. A shift or a print is a fact about the plant's history and survives
  the person; a session is a live credential and has no business doing so.
* **`jti` is unique and indexed.** The lookup runs on every authenticated
  request, so a sequential scan here is a sequential scan on the whole site.

Note that `now()` inside a transaction is the transaction's *start* time, so
several rows written by one request carry an identical `created_at` /
`last_seen_at`. `_trim_to_cap` orders by `last_seen_at DESC, id DESC` for
exactly that reason — the tie has to break on something, and insertion order is
the honest tiebreak.

### Retiring a bundle (`e5b2c8a41f36`)

Seven bundles were seeded because seven roles existed in the code; «Директор» duplicated «Керівник» right for right at the same rank, and «Керівник зміни» never had a holder. Both were gone as of 26.08.2026, leaving five, and the migration is the worked example of what deleting a `roles` row costs, because **three** foreign keys point at `roles.code` and two of them are RESTRICT:

| FK | on delete | what has to happen first |
|---|---|---|
| `role_permissions.role_code` | CASCADE | nothing, but the DELETE is written out anyway |
| `workers.system_role` | RESTRICT | every holder moved to a successor |
| `specializations.default_role_code` | RESTRICT | every post default moved to `worker` |

So the order is repair, then constrain (invariant 10): holders → post defaults → rights → the bundle. Reversing any two of those makes the deploy fail on the plant's data, which is `prestart.sh` refusing to start the backend with the shift waiting.

Three details worth knowing before writing the next one:

- **Nobody was logged out.** The session JWT carries `{sub, ver}` — payroll number and revocation counter — and the role is read from the row on every request, so moving somebody between two bundles with identical rights costs no session and no re-login.
- **No `role_notice_from` was stamped.** The notice screen renders the old bundle through `role_label()`, which falls back to the raw code once the row is deleted, so the stamp would have greeted the person with «director → Керівник». An `admin_action_logs` row is written instead, naming everyone moved.
- **The rehearsal is not optional.** `scripts/staging_migrate.py` against a copy of the plant's own database reported the whole change in three numbers — `roles 7 → 5`, `role_permissions 57 → 34`, `admin_action_logs 183 → 184` — and named both real holders on the way past.

`scripts/check_migration_repairs.py` seeds what production does not have: a holder of «Керівник зміни» and a post defaulting to «Директор». A fixture that happens to be empty of both would let a DELETE-first migration pass by having nothing to refuse.

### The org chart (`b6e4d9a2c751`)

Ten days later both names came back, and neither came back as the thing that had been deleted. The owner read «Системні ролі» on 05.09.2026 and did not find his own plant in it — «из главных только программист, нету бригадиров, нет директора» — so `super_admin` was relabelled «Директор» with its code, rank and break-glass protection untouched, a seventh bundle `shift_lead` («Керівник зміни», rank 5, eleven rights) was seeded onto the threshold `e5b2c8a41f36` had deliberately left empty, and the two job titles became posts at last. `docs/auth.md` carries the reasoning about the bundles; four things belong here, because they are what the migration had to do and a schema change would not have prepared anybody for.

**The two posts go in with their codes spelled out — `director` and `shift_supervisor` — which is precisely what `create_specialization` cannot do.** A post made from the panel takes its code from `slugify_post_code`, and that would have turned «Директор» into `dyrektor` and «Керівник зміни» into `kerivnyk_zminy`. Both are perfectly legal codes and both are useless here: `workers.specialization` has held the strings `director` and `shift_supervisor` since before the dictionary existed. **Two people carry them, not four** — the plant's own database was read on 05.09.2026 rather than remembered, and it answered worker 4 on the post `shift_supervisor` and worker 57 on the post `director`, both wearing `super_admin` and the only two wearing it at all; the comments that said four had been counting the code-side list instead of the plant, which made the top two chairs sound like a population. The whole purpose of adding the rows was to make the dictionary and those two rows one fact instead of two. A slugged code would have created a second post standing beside the one people actually carry, the dossier would have offered it, and the plant would have finished the day with «Директор» and «Директор» a letter apart. Everything after the insert is the ordinary Д1 shape written out in raw SQL: `ON CONFLICT (code) DO NOTHING`, the un-retire repair for a row somebody had already made by hand, then the `post_{id}` base bundle cloned from the source — `super_admin` for «Директор», `shift_lead` for «Керівник зміни» — and `default_role_code` repointed at the clone. The source matters as much as the code does: a new post's base is cloned from «Працівник», and either of these two cloned from «Працівник» would demote its holder to rank 0 on the first dossier save.

**The shift supervisor is moved by the migration because nothing else can move him.** Since Д1 the only thing that puts a bundle on a person is their post, and re-selecting the post somebody already holds is a no-op (`old_spec != new_spec` in `admin_people`); `PUT /admin/worker/{id}/role` still exists and no screen calls it. With «Керівник зміни» now the post he has carried all along, there is no click anywhere in the product that would take him off `super_admin`. The alternative was to leave him there, which means the org chart names a shift supervisor while the plant goes on running with two directors — the complaint the batch started from. So the migration does it, and does it as a real change of rights rather than an UPDATE of one column: `system_role` → `shift_lead`, both overlay arrays back to `'{}'`, `token_version + 1` so every cookie he holds answers 401, `role_notice_from = 'super_admin'` with `role_notice_at` beside it — the notice modal draws its date line from the second column and the ack clears both — and one `admin_action_logs` row, `action_type` «Ролі» like every other role change and signed «Система (міграція)», so the move is in the journal the audit reads rather than only in the deploy log. The predicate is `specialization = 'shift_supervisor' AND system_role = 'super_admin'`, both halves: somebody the plant put on a lower bundle on purpose while leaving him the job title is a decision, not a row to be corrected.

**He lands on the builtin `shift_lead`, not on his post's `post_{id}` clone** — the one place this migration departs from the Д1 shape on purpose. The director keeps `super_admin` while the post «Директор» defaults to a clone of it, and the shift supervisor has to read the same way round, or «Системні ролі» lists «Керівник зміни» with zero holders while the only man doing that job is invisible on the very screen whose emptiness started the batch; a right the owner ticks on that row would then reach nobody. `specializations.default_role_code` still points at the clone — every post owning its own bundle is a CI gate, and the clone is what a FUTURE registration onto the post hands out, at whatever rights the post is edited to by then. The model comment on that column calls it a **default** and not a lock, and a person deliberately standing one bundle away from it is what that word is there to allow.

**`check_migration_repairs.py` gets the shape production has exactly one of, and it had to be seeded because nobody already in that file has it.** The workers the retirement seeded are named after the *bundles* they wore — `9010` on «Керівник зміни» and `9011` on «Директор», both of them `roles` rows on that day — and neither carries a job title in `workers.specialization` at all; `9011` came out of `e5b2c8a41f36` on `super_admin` and `9010` on «Бригадир». `9006` («Спец Керівник») is the mirror image and older still: he has carried the post string `shift_supervisor` since before the dictionary existed, on «Працівник», because a human put him there deliberately. Between them they are every half-match this migration must refuse, and none of them is the man it must move.

So a fourth worker is seeded at the stage just before `b6e4d9a2c751` — `9016`, `system_role = 'super_admin'`, `specialization = 'shift_supervisor'`, `token_version` already at 3 and **one hand-made right in each overlay array**: `delete_action_logs` granted to him, `export_salary` taken away from him. Both are why the fixture is worth writing, and the revocation is the sharper half. A repoint that carries the stale grant forward leaves a shift supervisor able to delete lines out of the audit journal; a repoint that carries the stale revocation forward holds a right off a man whose new bundle never gave it to him in the first place, and that one is invisible from every screen, because nothing in the product draws a right that is absent twice. The assertions then read the whole shape: the bundle he came out on (`shift_lead` itself, not his post's clone), two empty arrays, the counter one higher at 4, `role_notice_from` with its date beside it, one journal line naming his payroll number — and the three controls exactly where they were, each held back by a different part of the predicate: `9006` by its bundle half, `9011` by its post half, `9010` by both.

### A print that belongs to nobody (`print_logs.trainee_code`)

A trainee on a trial day has no worker card — nobody is registered for a day — but the batteries they build still need labels. Such a print row carries `worker_id NULL`, `printed_by_id` naming the senior who pressed the button, `role = 'trainee'` and `trainee_code` — the hand-typed number, zero-padded like a worker's code, that goes on the sticker as «Ст_021». `ck_print_logs_trainee` keeps the two halves together: a trainee row must have a number, and any other row must not. It is written with `IS DISTINCT FROM` so that years of existing rows (role «welder» or NULL, no code) satisfy it untouched — there was nothing to repair, and `check_migration_repairs.py` seeds a legacy print row to prove exactly that.

The consequence to remember is in the reports: a row with no worker is dropped by an inner join, so `get_print_analytics` uses `outerjoin` (invariant 3) and the Excel log labels the row «Стажер 021» instead of «Видалений/Невідомий». Leaderboards and `get_today_prints` do join `workers` and drop these rows on purpose — a trainee is not on the leaderboard and has no counter to pre-fill.

A wiped `roles` table does not lock the plant out: `core/role_registry.py` falls back to the map that ships in the image (`docs/auth.md`).

### Three columns a promotion writes while the person is signed out (`c1f7b4e3d902`)

Changing somebody's role bumps `token_version`, which retires their cookie on the spot — so anything the change has to tell them cannot be told in the session it happened in. All three columns are written by somebody else and read by the subject on their way back in.

- **`must_change_password`** — `BOOLEAN NOT NULL DEFAULT false`, NOT NULL with a server default for the same reason as `is_hidden` (invariant 4: a NULL silently breaks the filter). **Nothing sets it any more** — `issue_temp_password` was deleted on 28.08.2026 with the rest of the temporary-password idea. It stays because accounts issued one before that date and not signed into since still hold a password a second person knows, and those people must still be made to replace it. While it is true the frontend holds every panel shut behind the change form; `change_own_pin`, `change_worker_password`, `reset_worker_password` and `set_first_password` all clear it.
- **`role_notice_from`** — `VARCHAR NULL`, the role code the person wore **before**. The new one is `system_role`, so a second column would only be a copy that can disagree with it.
- **`role_notice_at`** — `TIMESTAMP WITH TIME ZONE NULL`, written with `now_kyiv()` (invariant 2). Cleared together with `role_notice_from` by `POST /auth/role-notice/ack`.

The migration is `ADD COLUMN IF NOT EXISTS` throughout, then repair-then-constrain on the boolean (invariant 10) — `UPDATE … WHERE must_change_password IS NULL` before the `ALTER … SET NOT NULL`, so it survives a database where an earlier partial run left the column nullable. `tests/test_schema.py` lists all three among the columns the application writes, so dropping one fails a test rather than a shift.

### Which kind of «no password» this is (`workers.password_reset_required`, `e7a4d1c9b380`)

`BOOLEAN NOT NULL DEFAULT false`. A promoted manager and a manager whose password was just reset are **identical in the columns** — no hash, no pin — and the login screen owes them two different sentences: «Вас підвищено, придумайте пароль» and «Ваш пароль скинуло керівництво». There is no way to tell them apart from `password_hash IS NULL`, which is the whole reason this is a column.

Everybody starts `false`, including the accounts already sitting there without a password: an existing credential-less account is a promotion nobody finished, not a reset. `reset_worker_password` is the only writer that raises it; `set_first_password` and `change_worker_password` clear it. Same repair-then-constrain shape as above.

## When a person was marked (`attendances.marked_at`, `e4a9c7b2f651`)

The owner asked the HR calendar to say who marked each person **and when**. «Who» was already there; «when» was not, because `attendances` had no time column at all and the board answered with `shifts.submitted_at` — one value shared by every row on the statement, and NULL while the shift is still a draft. It is a fact about the shift, not about the person.

- **Nullable, and it stays nullable.** The backfill takes the best thing the shift can honestly say (`COALESCE(submitted_at, last_activity_at)`) and leaves the rest empty. A stamp invented for a shift that has neither would read on the calendar as a precise fact; the card drops the hour instead and names only the foreman.
- **The order of the two ALTERs is the whole migration.** Since PostgreSQL 11, `ADD COLUMN` with a `DEFAULT` fills every existing row with it — here that would stamp the plant's entire attendance history with the moment of the deploy. So: add bare → backfill → `SET DEFAULT now()`. `check_migration_repairs.py` asserts all four cases, including that no historic row carries the deploy time.
- **A server default does not survive `ON CONFLICT DO UPDATE`** — an update path takes only the columns it names. All four writers therefore set it explicitly: `_upsert_attendance` and `upsert_attendance` in `foreman_service.py`, `override_all_shifts` and `update_attendance` in `director_service.py`. A director's correction re-stamps the row on purpose: the mark that stands is the one that was made last.

## The post a mark was made under (`attendances.spec_code`, `e5c9d7a2b148`)

Payroll prices a day at the post's rate, and the post came from the live
`workers.specialization` — so a promotion repriced every day already worked
(audit H-2). The post held **at the time of the mark** was recorded nowhere;
this column is the record, and the same four writers that set `marked_at` set
it, plus the two insert paths that create rows without a person deciding
anything (the auto-self row a submit writes, and the present-9h defaults a
shift opens with).

- **Nullable, and it stays nullable.** The report falls back to the live post
  when it is NULL, which is exactly the old behaviour. A row written by some
  path this change missed must price the old way rather than fall out of
  payroll — a person missing from the sheet is worse than a person priced by
  yesterday's rule.
- **The backfill copies the current post onto every historic row**, which is
  the figure the old report already produced for them. Repair-then-use in the
  same migration (invariant 10); no already-issued payslip moves because of it.
- **A server default would be wrong here, so there is none.** There is no one
  post to default to, and `ON CONFLICT DO UPDATE` would not apply it anyway
  (see `marked_at` above) — every writer names the column.

## A photograph keeps its source frame (`worker_photos.original`, `a1c4e7b92d50`)

The pipeline used to throw the uploaded picture away: cut the person out,
composite them on white, take a centred square, store that. Two complaints
followed from it and they are the same complaint (owner, 27.08.2026) — the face
was off centre, and it could not be fixed by hand. Re-cropping needs pixels
outside the square that was kept, and of a 4000px photograph the only thing
left was a 480px square of the wrong part of it.

- **`original` is the source frame**, decoded, uprighted and
  background-replaced, capped at the same 1600px the segmentation model already
  works at. A couple of hundred kilobytes rather than the full phone upload, in
  a table nothing reads unless a browser asks for an image — the reason
  `worker_photos` is a table and not two columns on `workers` in the first
  place.
- **`crop_x`/`crop_y`/`crop_size` are the window taken from it**, in the
  original's own pixel coordinates, so the editor opens where the last crop
  left off instead of resetting to the middle each time.
- **All four are nullable and stay NULL for every photograph stored before
  this.** There is nothing to backfill from: those source frames are gone. Such
  a row keeps the picture it has, the crop button is not drawn on it at all,
  and the source route answers «Вихідне фото не збережено — завантажте фото ще
  раз» to anybody who asks anyway. A button that is refused when pressed is
  worse than no button.
- **`downgrade()` drops the four and touches neither `full` nor `thumb`.** A
  downgrade costs the ability to re-crop and no faces.

Where the crop itself comes from is not a database question, and it is in
«A face is a control» in `docs/frontend.md`: the cut-out's alpha channel is a
person-shaped mask, and the three landmarks read off it are what put the eye
line at 41% of the frame.

## A box count and a label that is a list (`a7d2e4f81c93`)

`battery_configs.units_per_box` is nullable on purpose and `battery_label_lines` is seeded empty on purpose — both are the same rule as everywhere else in this file: a migration may repair, it may not invent. What the columns mean, and why an empty value is an instruction rather than a gap, is in `docs/printing.md`.

The one thing worth repeating here: the CHECK forbidding a carriage return or a newline in `label` and `value` belongs to the schema (invariant 9). Those two characters are commands to a label printer, and the router pattern that also rejects them guards one route, while the constraint guards the table.

## The two office columns (`workers.employment_kind`, `workers.employed_since`, `a3d7f1c9e582`)

Both were kept on paper until 27.08.2026, and they are asked and answered
differently, which is why one is backfilled and the other is not.

- **`employment_kind` is «офіційно» / «неофіційно» / «стажер» / NULL, with the
  CHECK in the schema** (invariant 9). Three screens write it — registration,
  the worker card, the dossier — and a typo in any one of them would tint the
  HR calendar by a string nobody recognises. NULL is a real answer meaning
  «не вказано», drawn as no tint at all.
- **«Стажер» (D2, `d7a3f9c2e815`) is the PAPER status, and it has nothing to do
  with the trainee POSTS.** `specializations.is_trainee` decides what somebody
  does on the floor and what they graduate into; `employment_kind = 'trainee'`
  records how the office carries them meanwhile. The two axes are independent
  and routinely disagree — somebody can solder unsupervised and still be a paper
  trainee for a week, and «Стажер паяльщик» can be filed as «офіційно» from the
  first day. Nothing joins them, and nothing may: the post's trial ends by
  itself in a foreman's prompt (`services/trainee_promotions.py`), while the
  paper status ends only when the office types something else in. What the two
  DO share is the owner's rule for what counts as a worked day —
  `core.trainee_policy.qualifying_mark`, one predicate used by both counts, so
  «п'ять відпрацьованих днів» cannot come to mean two different things.
- **Nobody's employment changes automatically.** After five qualifying days a
  paper trainee appears on HR's second worklist — «Стажування закінчено»,
  `services/admin_incomplete.finished_paper_trainees`, computed on every request
  and never stored — and that is the whole mechanism. Re-filing somebody is a
  decision with money in it, so the software names it and a person makes it.
- **Nothing about it is backfilled.** This database holds no evidence of how
  anybody is employed, and guessing «official» for the roster would be
  inventing a fact about sixty people's paperwork. They land on «До заповнення»
  instead (`services/admin_incomplete.py`).
- **`employed_since` IS backfilled**, from the earliest shift the person was
  marked present on: `is_present IS TRUE` only, through `shifts.date` rather
  than the mark's own timestamp. An absence is not evidence somebody worked,
  and a correction typed on Monday about Friday is Friday. Whoever has never
  been marked present comes out NULL and lands on the same worklist.
- **`WHERE employed_since IS NULL` in the backfill is load-bearing, not an
  optimisation.** The correlated MIN returns NULL for somebody with no marks,
  so without it the UPDATE would erase a date the office had already typed in.
- **`starts_on` is the plan, `employed_since` is the fact.** The first is
  cleared the morning it arrives (see «Дата виходу» in `docs/shifts-and-exports.md`),
  so it can never answer «відколи ця людина працює».
- **Both columns are added with `ADD COLUMN IF NOT EXISTS`, and the CHECK is
  dropped before it is created.** These two are the likeliest hand-added
  columns in the schema, for the reason above: the office was already keeping
  them, and this schema was built by `create_all()` once. `check_migration_repairs.py`
  seeds exactly that — a column added by hand carrying «офіційно» in Ukrainian,
  a legitimate value beside it, and a typed-in first working day — and asserts
  the first is NULLed, the second survives, and the third is not overwritten.
- **The columns leave the server only for `EXPORT_SALARY`.** That is the
  office/shop-floor line the plant already draws (audit M-4); see
  `get_leaderboard_data`'s `office` argument.

## What the action journal may forget (`admin_action_logs.keep_forever`, `b2e7f4a9c135`)

Nothing had ever deleted from this table — no job, no route, no policy. Since
27.08.2026 that is a written rule rather than an accident: **the journal is
never cleared wholesale**, and a monthly pass removes only cosmetic entries
older than thirty days.

- **`keep_forever` is a GENERATED column** (`sa.Computed(..., persisted=True)`),
  not a flag a writer sets. Forty-six places in this codebase create a journal
  row, and migrations create them in raw SQL past the ORM entirely
  (`e5b2c8a41f36` records who lost a role on deploy day). A column every writer
  must remember is a column that will one day be wrong on exactly the row
  somebody needs.
- **It is a NOT IN, so the default is «kept».** `core/journal_policy.py` lists
  the three types that may go — «Профіль», «Паролі», «Фото» — and everything
  else, including a kind of entry invented next year, is kept without anybody
  having edited that file.
- **«Ролі» and «Доступ» are deliberately NOT on the list**, though the owner's
  own wording grouped them with contact edits. In this codebase «Ролі» is also
  «Змінено роль 'Іваненко': Бригадир → Директор» and «Доступ» is «Надано доступ
  до Панелі керування» — the two lines the audit of 26.08.2026 existed to be
  able to read. «Фото» takes their place: the owner's list said «Профіль
  (контакты/аватар)», and an avatar change is logged under its own type here.
- **The consequence is deliberate: changing the policy is a migration, not an
  edit.** A generated expression is frozen into the schema, so editing
  `KEEP_FOREVER_SQL` changes nothing in the database until a migration says so.
  `tests/test_journal_retention.py` compares the constant against
  `pg_get_expr(...)` — against what PostgreSQL stored, not against the migration
  file, which could be edited after it ran.
- **`ix_admin_action_logs_purgeable` is partial** — `(timestamp) WHERE NOT
  keep_forever`. This is the one table in the schema that only ever grows, and
  the monthly pass reads it the opposite way from every other reader: the oldest
  of a shrinking minority. The majority of rows are `keep_forever` and have no
  business in that index.
- **One row can still be deleted by hand**, through `DELETE
  /director/action-logs/{id}` behind `delete_action_logs` — seeded to
  «Програміст» and to nobody else, the single right «Директор» does not hold.
  It works on `keep_forever` rows too; that is the point of it. Both mechanisms
  write a «Журнал» line about what they did, and that line is itself never
  cosmetic, so the record of a deletion outlives what it recorded.

## One person's journal (`worker_journal`, `b5d8e2c1a794`)

The dossier's «Журнал» tab used to filter the plant-wide `admin_action_logs`
by name on the client — five hundred rows of everything, searched for a
surname, with «Іваненко» catching every line that mentioned an Іваненко
anywhere. `worker_journal` is keyed by the person instead, and six decisions
shape it:

- **Every write is a copy, never a move.** `services/worker_journal.record`
  runs in the same transaction as the AdminActionLog line about the same
  change — beside it, not instead of it. The reason is the retention gap:
  this table forgets at sixty days (`WORKER_JOURNAL_RETENTION_DAYS`), the
  plant-wide journal never does, so a payout line purged here still stands
  there forever.
- **`action_type` is an English code, `details` a finished Ukrainian
  sentence.** The program's global rule (enum-like values in the database are
  English) meets the house rule for rendered history (compose the wording at
  write time, where the old and new values are still in scope). The
  vocabulary is a CHECK — `ck_worker_journal_action`, seven codes with
  `'other'` as the honest catch-all — because the tab renders a Ukrainian
  label per code and a typo'd writer would otherwise put an English token on
  a director's screen (invariant 9).
- **Stealth is never written here.** The tab sits behind `VIEW_ALL_LOGS`,
  which foremen hold; the stealth paperwork is director-only since the audit
  of 26.08.2026 (H-3). A journal line saying somebody was hidden would leak
  through the weaker gate, so hiding and unhiding stay in the plant-wide
  journal and the dossier's own gated fields.
- **Money, employment kind and contact history are written, then filtered on
  the way out.** `VIEW_ALL_LOGS` opens the tab and nothing more: it is
  «Бригадир»'s right, and since audit L-1 it no longer opens
  `/director/action-logs`, which the lines here are verbatim copies of. So a
  reader without `EXPORT_SALARY` never receives the `payout`, `registration`
  and `profile` rows (`SENSITIVE_ACTION_TYPES`) — the payout sentence carries
  the sum and the plant's rate pair, registration carries
  «оформлення: неофіційно», a profile edit carries the old and the new
  telephone number, and each of those is behind `EXPORT_SALARY` or
  `MANAGE_SYSTEM` everywhere else (M-6 stripped the same rate pair off the
  leaderboard). Post, rights, archive and other entries and the whole
  attendance history stay visible to a foreman. The read takes
  `include_sensitive` with no default, so a caller must answer the rights
  question rather than inherit an answer.
- **A row's `action_type` must name the most sensitive thing in its
  `details` — and a writer that mixes classes splits the row.** The filter
  above keys on the code while the secret lives in the sentence, so the two
  only agree if every write site decides sensitivity when it writes. This is
  not hypothetical: `admin_people.update_worker_profile` saves the whole card
  at once and wrote a single row typed «post if the post moved, else profile».
  One «Картка працівника» PATCH — which always sends `specialization` and the
  changed fields beside it — that moved a post and corrected a telephone number
  therefore landed as `post`, a code the filter keeps, and carried the number
  out to a foreman. It now composes the save into audience lists as the fields
  are read and writes up to two rows: the operational half (post, name, payroll
  number, «дата виходу») as `post`/`other`, the office half (the employment
  columns and the contacts) as `profile`. The plant-wide log still gets one
  undivided sentence.
- **`attendance_history` joined the same retention clock** — the deliberate
  contract change of 03.09.2026, recorded on its model. Both tables feed one
  tab, merged newest-first by `GET /admin/worker/{id}/journal`; two retention
  clocks over one screen would make «чому цього немає» unanswerable. On the
  attendance record itself the change history shows for one day only; older
  entries are the journal tab's to show.

`worker_id` is SET NULL like the tombstones around it: deleting the card
keeps the lines and forgets only which card they pointed at — the sixty-day
purge is this table's only eraser. `tests/test_worker_journal.py`.

## A worker's ask (`worker_requests`, `c2d7f4b8e163`)

The cabinet's «Оплата» tab (owner, 03.09.2026 — reversing the 25.08.2026
decision that kept money off the phone) has three buttons: request a payout,
request a raise, dispute a day. Each lands here as a worklist row for the
office, never as a transaction — resolving one moves no money and corrects no
day; the payment happens in «Оплати», the override in the dossier. The row
records what was asked and what was answered, both halves dated.

- **`kind` and `status` are English codes** (`payout|raise|dispute`,
  `open|resolved|declined`) per the program's global rule; every Ukrainian
  word a person reads is composed in the frontend or, for journal lines and
  Telegram, at write time on the server. The worker's own words ride in
  `message` verbatim.
- **Duplicates are the schema's problem.** One open request per kind per
  person (`uq_worker_requests_open_kind`, partial, disputes excluded) and one
  open dispute per day (`uq_worker_requests_open_dispute`) — the second tap
  of an impatient thumb is refused by name through CONSTRAINT_MESSAGES
  instead of opening a second row for the office to answer twice.
- **A dispute names its day, the other kinds must not**
  (`ck_worker_requests_dispute_date` — `(kind = 'dispute') = (work_date IS
  NOT NULL)`), and **closed means signed**: `ck_worker_requests_resolved`
  requires `resolved_at` and `resolved_by_name` together or not at all, so a
  half-closed row — an ask nobody can tell was answered — cannot exist.
- **The worker's own pay reads through `payments.worker_payments`**, the same
  function the office panel uses (`GET /auth/profile/pay` strips only the
  plant-wide rate pair). One function on purpose: the phone and the office
  must never name two different sums for the same day. The `totals` block
  (today / three days / seven days / the viewed month) exists for the
  cabinet's header and slides from the real today, not the viewed month.
- A decline requires a comment (service-level): «відхилено» alone on a phone
  screen is the notebook problem the table exists to end. Verdicts land in
  the plant journal («Оплати»), the person's own journal (`worker_journal`,
  `payout` for the money kinds, `other` for disputes), and the worker's
  Telegram when the bot knows them.

`tests/test_worker_requests.py`.

## When a trial period ends (`specializations.is_trainee`, `trainee_promotions`, `c4d8b1f7a293`)

The plant has had trainee posts since `d7f2c5e8a9b4` and, until 27.08.2026, no
notion of a trial period ending: somebody stayed «Стажер зварник» until a person
remembered, which on the shop floor means until payroll noticed. The owner's
rule is five different days with at least an hour on each, and on the sixth day
the period is over.

- **Two columns say what the dictionary knows.** `is_trainee` is a flag, not a
  prefix match: «Стажер паяльщик» and «Стажер зварник» were typed in by hand as
  Ukrainian codes, `trainee` is seeded English, and the next one will be
  whatever somebody types. The migration's backfill IS a prefix match, because
  that is the only evidence the database holds today — but it runs once, and
  after it the answer is a column somebody can correct. «Студент» is
  deliberately not caught: a student goes back to school in September.
- **`trainee_next_posts` is an array, and its shape narrows the offer.** One
  element means the foreman is asked with exactly that one on offer, several
  mean he picks between exactly those, NULL means he picks from every ordinary
  post. Until 03.09.2026 a single element was applied automatically; the owner
  ended that («день 6 всегда спрашивает» — a machine notices the five days,
  a person says what somebody now is), and since the trainee merge
  (`f3b8d2c6a917`) left one `trainee` post the column is normally NULL anyway.
  The plan for this batch called the column `trainee_result` and gave it a
  single code; it is plural because «Стажер паяльщик» had two ends, and a
  singular column would have needed a second column beside it to say so.
- **No foreign key on the array's elements** — PostgreSQL has none for array
  members. The consequence is handled where it lands: `services/trainee_promotions.py`
  filters the offered posts against the live dictionary at the moment of asking,
  so a code since retired or renamed drops out of the list instead of reaching a
  tablet.
- **`trainee_promotions` is a worklist, not a log.** The journal already records
  the post change. What this table adds is the interval between the rule being
  satisfied and a human deciding — the days the plant would otherwise keep
  paying a trainee rate to somebody who has stopped being a trainee.
- **`uq_trainee_promotions_open` is partial**: unique on `worker_id`
  `WHERE resolved_at IS NULL`. One OPEN question per person and any number of
  closed ones, so somebody rehired onto a trial post a year later gets a second
  trial period. It is also what lets the nightly job insert with `ON CONFLICT DO
  NOTHING` (invariant 8) rather than select-then-insert, which would open a
  second row for the same person the night a run overlapped.
- **`ck_trainee_promotions_resolved` is all-three-or-none.** Two different
  writers close these rows — a person answering on a tablet or in the panel
  (`resolve_promotion`), and a dossier post change that makes the question moot
  (`note_post_change`, the force-complete) — and a half-closed row is a person
  who is neither promoted nor on anybody's list. In the schema (invariant 9)
  for exactly that reason. A deleted card takes its OPEN row with it (the one
  manual child delete in `remove_worker`, because SET NULL must keep the
  resolved rows and one FK cannot carry two ondeletes); resolved rows survive
  with `worker_id = NULL`.
- **The counting query lives in `_finished_trials_query()`** and reads
  `attendances.spec_code`, not `workers.specialization`: five days IN the trial
  post, so a packer of two years moved onto one does not finish it the same
  night on the strength of days worked as a packer. The count is
  attendance-derived and nothing else — editing somebody's post back and forth
  cannot reset it, because no counter is stored anywhere to reset (owner rule
  B2: the five days belong to the person).
- **The internship dates live on the person** (`a6e3d9c2b571`):
  `workers.internship_started_on` / `internship_ended_on`, plus
  `employment_kind_since` for the paperwork. All three nullable — NULL is
  «невідомо», and the backfill read evidence only (first qualifying day,
  last resolved promotion) rather than inventing history. One writer going
  forward: `services/trainee_promotions.note_post_change`, called from the
  dossier save; `resolve_promotion` stamps the end too. The CHECK
  `ck_workers_internship_dates` keeps the pair from reading backwards,
  because two writers that can never disagree in the schema can always
  disagree in the code.

## What has already been paid for (`payouts`, `paid_days`, `e5a3c92d17b8`)

Payroll could always say what a period was worth. Nothing said what had been
handed over — so «за які дні ми йому вже заплатили» was answered from memory,
and the person most often asked about is the one who has already left. Two
tables, added 27.08.2026:

- **`paid_days` is the receipt, and `UNIQUE(worker_id, work_date)` is the whole
  point of it.** A day is paid once. The constraint is in the schema rather than
  a check in the service (invariant 9) because two directors settling the same
  arrears from two machines is not a hypothetical — the debt list is exactly the
  screen two people open when somebody is leaving. Its Ukrainian message is in
  `CONSTRAINT_MESSAGES`, and `pay_days()` inserts with `ON CONFLICT DO NOTHING
  … RETURNING work_date` (invariant 8), diffs the dates that came back against
  the dates asked for, and **rolls the whole payout back** if any is missing. A
  clash names the days: «Ці дні вже оплачені: 04.08.2026». Half a payout is
  worse than none — the second attempt would then pay the rest at whatever rates
  were typed the second time.
- **`paid_days.hours` and `.amount` are frozen copies, not a view.** A day
  corrected afterwards — a foreman's override, a resubmitted shift — does not
  move a figure already handed over in cash. The screens read the receipt for a
  settled day and recompute only the unsettled ones, so a correction shows up as
  a NEW debt or an overpayment somebody can see, never as a silently different
  history.
- **`payouts` records what it was priced by**: both rates and the totals, the
  same pair `salary_report_runs` records, because the arrears are paid at a rate
  somebody typed and «за якою ставкою це рахували» is asked months later.
  `worker_id` is `SET NULL` with `worker_name` beside it, as everywhere else
  here: deleting a person must not delete the record that they were paid.
- **`ck_payouts_rates` (`rate_high > 0 AND rate_low > 0`)** exists because the
  panel's rate fields can be cleared. The frontend falls back to the last run's
  figures rather than sending a zero, and the constraint is what makes that a
  belt rather than the only strap.
- **`payroll_settings` (`a1e5c93b7d40`) is what the NEXT calculation starts
  from**, and the only row in the schema that is: one row pinned by
  `ck_payroll_settings_singleton` (`id = 1`), the shape `audio_settings` and
  `kiosk_settings` already use. Until batch «Д6» the pair lived in
  `localStorage` under `director_rate_high`/`_low`, so the office computer and
  the laptop priced the same fortnight differently and clearing a browser reset
  the plant's prices to 180/150 without saying so. Nothing historical reads it —
  `salary_report_runs` and `payouts` keep the pair each past figure was priced
  by, and moving this row must never move a payslip already issued.
- **The debt is not month-bounded, and the tables are not indexed as if it
  were.** `ix_paid_days_worker_date` serves the per-person lookup that scans a
  whole employment; `ix_payouts_worker_paid` serves the history under one name.
  A grid month is drawn from a full pass over closed shifts — see
  `services/payments.py`, whose docstrings name that cost — because forgotten
  money is by definition not in the month on screen.

## One person's own screens (`worker_ui_settings`, `b8c2f47e91d3`)

One row per account, `worker_id` both primary key and `ON DELETE CASCADE`
foreign key, holding what somebody has asked their own screens to look like —
today the single column `show_employment_tint BOOL NOT NULL DEFAULT true`.

- **A table, not columns on `workers`.** `select(Worker)` runs every two minutes
  on every open panel and returns the whole roster; a settings column would ride
  along on all of it forever. `worker_photos` is the precedent and the reasoning
  is identical. The read here is one `db.get` by primary key on a route that was
  already answering.
- **Missing is the answer, so nothing is backfilled.** No row means the shipped
  defaults, which is what everybody saw before the tab existed. Seeding sixty-six
  rows would be a migration inventing a preference for people who have never
  expressed one, and the service would still need the default branch for the next
  account registered.
- **Every future setting is one more `NOT NULL` column with a server default,
  and there is no JSON.** The schema holds no JSON column anywhere and this is
  where that would have been easiest to start: a blob is unconstrainable, so a
  typo in a key name becomes a silent default and a boolean written as `"false"`
  becomes true. A column takes a CHECK, and `alembic check` sees it.
- **`downgrade()` drops the table**, and what that costs is everybody's switches
  going back to the shipped state. That is a preference, not data — the reason
  this migration needs no repair pass of its own beyond adopting a hand-made
  table (orphan rows deleted, NULLs repaired to true, then constrained; the
  scenario is step 9 of `check_migration_repairs.py`).

## When the reports reach the Drive (`export_settings`, `c7a4e18b6f92`)

One row, `ck_export_settings_singleton` (`id = 1`), the shape `audio_settings`, `kiosk_settings` and `payroll_settings` already use. Seeded with every day on, because a migration that guessed which days a plant wants quiet would be a migration that stopped its paperwork.

- **Seven boolean columns, not a bitmask and not an array.** A weekday reads as its own name in every query, in `alembic check` and on the screen; `upload_sun = false` needs no decoder. The seventh bit of an integer needs one, and gets it wrong in a fortnight.
- **`skip_upload_date DATE NULL`, not `skip_today BOOL`.** A date expires by itself: «пропустити сьогодні» pressed on Friday matches Friday and stops matching at midnight, with no cleanup job to fail. A flag would need one, and a nightly job that dies leaves the plant silently not uploading for a week.
- **The repair direction on an empty weekday is TRUE.** A column that arrived nullable and was never filled means «nobody said», and the wrong reading of it is a folder that stays quietly empty every Wednesday. Step 10 of `check_migration_repairs.py` builds exactly that table by hand — nullable days, one NULL, one day deliberately off, a second row and no CHECK — and asserts the NULL comes back on, the deliberate `false` survives, the extra row goes before the CHECK is created, and no skip is invented.
- What the row does **not** control is in `docs/shifts-and-exports.md` §«Days the plant does not want a file on Drive»: the claim, the merge, both workbooks, the `day_exports` row and the office print copy all still happen.

## A voice heard before it is chosen (`voice_previews`, `d9c4e7b1a086`)

One row per ElevenLabs voice, holding that voice reading one fixed sentence.
The voice id is the primary key with no surrogate beside it, because «this
voice, that line» is exactly one row and a second would be two answers to one
question. Nothing is backfilled — an empty table means every voice is simply
unheard yet, and the first press of the play button fills its row. Dropping the
table costs one call per voice somebody auditions again, which is why
`downgrade()` may simply drop it. The reasoning, and why the sentence must not
change, is in `docs/audio-runbook.md`.

## Who may put themselves in a roster (`workers.can_mark_self`, `f1b6d3e9c257`)

The column was already there and already meant one thing: a foreman appears in
his own crew list. From 27.08.2026 it also gates «Моя явка» — the route on
which management records its own hours (`docs/auth.md`). Nothing about the
column changed; what changed is that it now has somewhere to lead, so the
migration turns it on for the ranks that were the reason for the feature.

Which ranks is read from the database, not written into the migration: the
`roles` table is queried for every code at `rank >= 1` and those are what the
`UPDATE` matches. A plant that renamed its bundles, or seated a new one, is
backfilled correctly without anybody editing this file. `FALLBACK_CODES` — the
five shipped management codes — is used only if `roles` is missing or empty,
which is the state a database restored from before `a9f4d21e6b70` is in.

Deliberately **not** touched: `worker`, and every `system_role` that is not a
row in `roles` at all. `role_rank` answers 0 for an unknown code, and a mark on
a line worker's card is somebody else's statement about them — that is what
«Явка» is for. The migration prints how many rows it moved, and
`check_migration_repairs.py` asserts both halves on a broken database: the
`sub_admin` fixture reads true, the `worker` and invented-code fixtures read
false, and so does the row whose `system_role` is `NULL`.

`downgrade()` is deliberately empty, with a comment saying why: the column
outlives this migration in both directions, and switching it back off would
also take away the foreman rosters it was serving before any of this.

## The senior who submits, and the HR manager who does not (`a3f7c81b5d24`)

Two corrections to what a bundle means, both reported on 28.08.2026, and the
reason they travel together is that the migration above is half of each.

**«Старший» gains `submit_reports`.** The bundle shipped with two printers and
a view of its holder's own logs, and every route behind `/foreman-dashboard`
is gated on this right — so a clean «Старший» was bounced off the only screen
a promotion to it was for. It is a row in `role_permissions`, inserted `ON
CONFLICT (role_code, permission_code) DO NOTHING`, so a director who had
already ticked it in «Системні ролі» is left alone. `BUILTIN_ROLES` carries the
same grant, and `test_permissions.py` names it: `SENIOR_EXTRAS` is the list of
everything a senior holds that a line worker does not, and it fails the moment
that list grows without somebody writing down why.

**HR stops marking their own day.** `f1b6d3e9c257` switched `can_mark_self` on
for every rank at or above 1, which swept HR in with the seniors and the
director. The owner drew the line by name — HR keeps everybody else's
calendar, and their own hours are not theirs to enter. Rank cannot express it:
HR sits at 4, between the foreman at 3 and the director at 6, and both of
those do mark themselves. So it is a code, in two places that must agree —
`SELF_MARK_EXCLUDED_ROLES` in `services/self_attendance.py`, which is what
actually refuses the write, and this `UPDATE`, which clears the switch the
earlier migration set. The dossier stops drawing the switch on an HR card for
the same reason it never drew it on a line worker's: a control that saves and
then does nothing.

Both halves touch only rows that disagree with them, so a second run is a
no-op. `downgrade()` removes the grant — it is a row this migration wrote —
and deliberately does **not** hand the switch back: which of those rows said
true beforehand is recorded nowhere, and guessing would restore a right the
owner asked to have taken away.

`check_migration_repairs.py` asserts all four claims on a broken database, and
carries an HR fixture (`9012`) for the purpose: without a row for the `UPDATE`
to bite, «no HR manager marks themselves» passes over an empty table.

## Indexes and performance

Indexes were added in migration `ac819c646915` — before it the database had none beyond primary keys and a few unique columns. The composites are shaped for specific hot queries, so **keep WHERE-clause column order aligned with them**: `print_logs(worker_id, timestamp)` serves `get_today_prints` (runs on every QR login — measured 274× faster at 150k rows), `shifts(foreman_id, date)` serves `get_or_create_shift`, `shifts(date, status)` the evening export. `workers` and `shifts` are small enough that Postgres still prefers a seq scan on them today; that is correct, and the indexes are there for growth.

Exports must stay bounded. `print_logs` gains a row per printed label and is the one table that grows without limit: `/export/logs` defaults to the last `DEFAULT_EXPORT_DAYS` (90) and refuses more than `MAX_EXPORT_ROWS` with a 413, while `/export/stats` aggregates in SQL and never materialises the table. Do not reintroduce an unfiltered `select(PrintLog)` into pandas.

Anything synchronous and slow (pandas, xlsxwriter, `pg_dump` reads, serial-port writes) must go through `asyncio.to_thread`. The 17:40 export used to build Excel inline in an `async def`, freezing every request — including tablet label printing — at exactly the busiest minute of the shift.

## Timezones

The container runs `TZ=Europe/Kyiv` and columns are `timestamptz`. Never use bare `datetime.now()`, `date.today()`, or `datetime.min` — use `core/timeutils.py` (`now_kyiv`, `today_kyiv`, `start_of_day_kyiv`, `as_aware`). Naive values silently shift query windows by 2–3 hours, and `datetime.min` next to an aware value crashes `sorted()`.
