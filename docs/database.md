# Database: constraints, migrations, indexes

## The database enforces the rules, not only the code

Until migration `d3f1a70c9e42` this schema had two unique constraints — both incidental, from `unique=True` on a column — and **no CHECK constraints at all**. One shift per foreman per day, one timesheet row per worker, stock is not negative, hours are hours: every one of those lived only in Python, on one code path, and none of them held when two requests raced.

So: **a rule about what the data may be belongs in the schema.** The service layer still checks it — that is what produces a Ukrainian 422 a person can act on — but the constraint is what makes it true.

- **Natural keys**: `shifts(foreman_id, date)`, `attendances(shift_id, worker_id)`, `battery_specs(battery_id, material_id)` (by the card since «Ж-4e», `d6a2f8c4b519`; the name key went with its column). Insert against these with `INSERT … ON CONFLICT` (`pg_insert` from `sqlalchemy.dialects.postgresql`), never select-then-insert. Two shifts for one foreman did not merely duplicate: both call sites read the shift with `scalar_one_or_none()`, so from that moment the panel answered **500 to every open and every close** of that day.
- **Anything that violates a constraint reaches the user through `CONSTRAINT_MESSAGES` in `main.py`** as a Ukrainian sentence and a 409/422, not the generic 500. The rule is schema-wide since «M2-27» (23.10.2026): **every** named CHECK, UNIQUE, unique index and foreign key — CASCADE and SET NULL included, because such a key still refuses an INSERT naming a row deleted between the service's lookup and the write — needs a sentence that says the cause and the repair, and `test_every_named_key_in_the_schema_has_a_ukrainian_message` (`tests/test_schema_contract.py`) fails and lists the names when one is missing. An unnamed constraint is out of its reach; name every new one.
- Value CHECKs cover `shifts.status` and `material_transactions.tx_type` — closed sets, every writer of which is in this repository. `workers.system_role` was one of them until batch 10; the set stopped being closed when the director gained the ability to create roles, so the CHECK became an FK (see below). **`work_logs.task_type` is deliberately not constrained**: today's code always writes a `TaskType` value, but the column has years of history written by code that did not, and a repair step would have to guess at content nobody here can see.
- `default=` in a model is **client-side** — SQLAlchemy fills it in as the ORM builds the INSERT, and it does not exist in the database. Columns that matter carry `server_default` as well.
- **Every attribute is `name: Mapped[T] = mapped_column(...)`, and `T | None` is what says the column is nullable.** SQLAlchemy reads the annotation when the call does not state `nullable=` — so writing `Mapped[str]` over a column the database lets be NULL quietly proposes a schema change on the next `alembic check`, and writing `Mapped[str]` when it is nullable tells every caller a lie. The lie is not academic: `Worker.unique_code == None` renders as `unique_code IS NULL`, so a lookup by a payroll number that turned out to be missing found whoever *else* has none rather than nobody. Three paths were doing exactly that until 4.4; `tests/test_nullable_columns_are_not_assumed.py` holds them, and `tests/test_model_annotations.py` refuses a new bare `Column()`.
- **Making a column NOT NULL is a migration, not an annotation.** If the annotation and the schema disagree the schema is right — change it the repair-then-constrain way below, and only then narrow the type.

## Migrations

Alembic is the sole source of truth for schema. `Base.metadata.create_all` has been removed from `main.py`; `Backend/prestart.sh` runs `alembic upgrade head` as the container ENTRYPOINT before uvicorn starts. Before that it reads every row of `alembic_version` and tells five states apart, printing the one it found (`docs/ci.md`, «A rollback after a migration»): `empty` and `known` go straight to the upgrade; `unstamped`, a schema older than Alembic with no version **row**, is stamped with the baseline (`c5e4c87f84ab`) first, so the factory DB adopted migrations without manual steps; `unknown-revision`, a database newer than the image, and `stamp-lost`, a modern schema whose row is gone or names the baseline, get no stamp and no migration, and the application starts on the schema as it is.

**A migration that fails is the factory not starting.** `prestart.sh` is the ENTRYPOINT, so `alembic upgrade head` runs before uvicorn does — at six in the morning, on a shift day, against data nobody here can inspect. Five rules follow:

1. **Repair, then constrain, in the same migration.** Backfill the NULLs, clamp the out-of-range values, map the unknown enum values, merge the duplicates — and only then add the constraint. Never delete a row that carries information: `d3f1a70c9e42` merges duplicate shifts by moving their output and timesheets onto the survivor, and re-parents the audit trail before dropping a duplicate timesheet row. Every repair prints how many rows it touched.
2. **Prove it on a broken database.** `alembic upgrade head` from empty proves nothing — an empty database satisfies every constraint ever written. `scripts/check_migration_repairs.py` builds a scratch database at the previous revision, damages it every way the constraints would reject (duplicate shifts with output on both, a NULL presence flag, a 99-hour day, `NaN` stock, an `AUTO_SPENT` typo), migrates it, and checks the repairs preserved the data. It runs in CI.
3. **Rehearse it on the plant's own data.** Synthetic damage proves the migration survives the breakage we thought of; it cannot say how many *real* rows the repair is about to change, or how long the factory will wait for it. `python scripts/staging_migrate.py` dumps the live database into a staging Postgres on the same machine, runs the migration there, and prints the revision, the elapsed time and every table whose row count moved — exiting non-zero if one came out smaller. Run it before pushing a migration to `main`. Details: `docs/staging.md`.
4. **SQL built with an f-string interpolates constants only** («M2-20l», 03.10.2026). DDL cannot bind an identifier, so migrations write `op.execute(f"ALTER TABLE {TABLE} …")` — and that is fine while every placeholder is an UPPER_CASE module constant, `_quoted(NAME)` or `", ".join(NAME)`. A value read from a row goes in as a bound parameter (`sa.text("… :value")`), never into the string. `tests/test_sql_surface.py::test_a_migration_interpolates_constants_only` enforces it; the 29 files written before the rule interpolate loop variables over literal tuples and are listed there, and a new file does not join the list — it hoists its names into constants.
5. **Every migration's section in this file carries a rollback line** («И-19», 25.12.2026), written with the migration. A rollback runs the previous image on the new schema (`docs/ci.md`, «A rollback after a migration»), so the line answers two questions:
   - **What fails?** A dropped or a renamed column, or a new NOT NULL column without a server default: the old statement answers 500 and nothing wrong is stored. Name the pages it takes.
   - **Which rows does the previous image write without the new value, and what repairs them after the forward deploy?** A NOT NULL column with a server default takes the default in silence, right only when the default is what the old code meant. A nullable column stays NULL, harmless only where NULL is a true "unknown" for good. Where the migration filled the column once and a reader falls back from NULL to a live value, those rows are wrong for good, because the backfill never runs again: `attendances.spec_code`, where a later promotion reprices the day without a word. The answer is either "nothing: the NULL or the default is true", or one idempotent statement kept in the note, which the forward build carries as its own migration if a rollback really happened.

   **Seven tables are read while the application starts**: `role_permissions`, `roles`, `specializations`, `printers`, `label_kinds`, `label_layouts`, `kiosk_settings`. A column of theirs that a migration drops or renames stays for one release and goes in the next, the way `production_settings.scan_*` did (`docs/orders.md`). The five reads share one session, so the first one the newer schema breaks leaves an aborted transaction and Postgres refuses the reads after it. Printers and label layouts are read again only after an edit, so the plant would print by the image's own map for the whole rollback (the server's three printers, no table PC's printer, no saved layout) with `/health` green all the while.

To run the repair check against the container:

```bash
docker compose cp scripts/check_migration_repairs.py backend:/app/
docker compose exec -T -w /app backend python check_migration_repairs.py
```

To run the start script's check the same way, always naming the script (the container's own `/app/prestart.sh` is whatever the image was built from):

```bash
docker compose cp scripts/check_prestart_states.py backend:/app/
docker compose cp Backend/prestart.sh backend:/tmp/prestart.sh
MSYS_NO_PATHCONV=1 docker compose exec -T -w /app backend python check_prestart_states.py --prestart /tmp/prestart.sh
```

### When the stamp is lost

The log says `[PRESTART] state=stamp-lost`: the schema has `material_transactions.shift_id`, the first thing a replay of the chain trips on, and `alembic_version` has no row or only the first revision, `c5e4c87f84ab`. The script stamps nothing, runs no migration and starts the application, so the plant works; the stamp is repaired by a person.

**A stamp names the last revision the database really reached, and nothing else.** It is read from the record of deploys: the `db=` of a rollback's own line `state=unknown-revision db=...`, or the head of the newest build whose upgrade finished on this database, whether its deploy stayed or not. It is never guessed from the schema: names cannot show a revision that changed only a constraint or data, and a wrong stamp skips a migration without a word, or fails the next one. Four cases:

1. **The head of the running image is that last revision.** Every migration of the image has run, and no newer build has run one since. Run the two commands the log prints, `docker exec prometheya_backend alembic stamp --purge <head>` and `docker restart prometheya_backend`; the restart says `state=known`. `scripts/check_prestart_states.py` proves this pair.
2. **The image carries a migration the database has not run.** Stamp the revision the database reached, the one below; the restart applies the rest. The first line of `docker exec prometheya_backend alembic history` reads `<below> -> <head>`. The sign is that the object the newest revision makes is absent.
3. **A newer build has migrated the database**: a deploy with a migration was rolled back before the stamp was lost. Stamp nothing from this image. Deploy forward the build that has the revision; it starts in `stamp-lost` too, and its own log is then case 1 or 2.
4. **The database is already stamped below its schema.** No state line shows it: the row is a revision the image knows, so the line says `known`. An image whose head is that row starts and works. A build that carries the migration whose objects already exist fails in `alembic upgrade head` with "already exists" (DuplicateColumn, DuplicateTable), nothing is applied, the deploy rolls back cleanly, and no such build can land until the stamp is moved. The running image cannot stamp a revision it does not have, so the cure is one statement through `psql` inside `prometheya_postgres`, `UPDATE alembic_version SET version_num = '<the last revision reached>'`, and then the forward build again. A migration that adopts what exists (`ADD COLUMN IF NOT EXISTS`) passes this state by itself. Run once by hand on a laptop, 25.12.2026: the forward build ended in DuplicateTable and applied nothing, and after the statement the same build said `state=known` and started.

A stamp written by hand is an entry of the deploy log, because after it the state line says `known` whatever the truth is (`docs/ci.md`).

**A dump older than 07.08.2026** carries a revision of the chain deleted that day. It is no longer adopted by itself: it starts as `unknown-revision`, and `alembic stamp --purge c5e4c87f84ab` by hand and a restart adopt it.

Known false positive: `alembic check` always wants to drop `ix_workers_full_name_lower` — a functional index on `lower(full_name)`, created with raw SQL in migration `ac819c646915` because a model cannot declare it in a form autogenerate recognises. Everything else it reports is real.

## Database roles (И-8)

**Until the И-8 window the plant runs everything as one role.** Read on the plant on 03.10.2026: `admin` — the role the postgres image created from `POSTGRES_USER` — is a superuser, owns all 348 objects in `public`, and is what the API, the bot, alembic and the backup's `pg_dump` connect as. No SQL injection is known (`tests/test_sql_surface.py`), but on that connection one would be a shell on the db container: `COPY … TO PROGRAM` runs a command as the postgres user. `scripts/db_roles.sql` splits the one role into three:

| role | connects | variable | may | may not |
|---|---|---|---|---|
| `prometheya_migrate` | alembic in `prestart.sh`, at every container start | `MIGRATION_DATABASE_URL` | own and change the schema in `public` | be a superuser, create roles or databases |
| `prometheya_app` | the API and the bot | `DATABASE_URL` | SELECT, INSERT, UPDATE, DELETE on every table; the sequences; EXECUTE; temporary tables | CREATE, ALTER, DROP, TRUNCATE, `COPY … TO PROGRAM`, move `alembic_version` |
| `prometheya_backup` | the 18:10 and 04:00 `pg_dump` and its restore check | `BACKUP_DATABASE_URL` | read every table (`pg_read_all_data`); create and drop its own throwaway database (`CREATEDB`) | write anything in the plant's database |

What stays: the superuser `admin` (the db entrypoint and a person at `psql` need it; nothing in the backend connects as it once the three URLs are set), and `stas_readonly`, a reporting role that reads every table. The script leaves `stas_readonly` alone and copies the superuser's rule that hands it SELECT on every new table onto `prometheya_migrate` — without that it would stop seeing each table a later migration adds.

**How the code chooses.** `alembic/env.py` and both heredocs of `prestart.sh` read `MIGRATION_DATABASE_URL`; `services/backup_job.py` reads `BACKUP_DATABASE_URL` (`backup_database_url()`); everything else reads `DATABASE_URL`. Empty counts as unset, and unset falls back to `DATABASE_URL` — so every database before the window, CI and a developer's machine run on the one URL as before. `deploy.yml` writes the two lines into `.env` only once their secrets exist: the code reaches the plant with no restart and no change, and the window is what changes it.

**The script.** Pure SQL, idempotent, one transaction under `lock_timeout = '10s'`. It creates the three roles (LOGIN, no password — a role without one cannot sign in yet) and restates their attributes; revokes CREATE on `public` from PUBLIC; walks `pg_class`, `pg_type` and `pg_proc` and hands every object to `prometheya_migrate` (REASSIGN OWNED refuses the bootstrap superuser, which owns the catalogs); grants the app its rows, plus default privileges for whatever a later migration creates; copies the superuser's own default-privileges rules; and checks that the app reads every table — a mismatch raises and the whole file rolls back. Every count prints as `[РОЛІ] …`. A second run moves nothing and prints zeros.

**The check.** `scripts/check_db_roles.py` runs in CI after the migration-repair check, in `scripts/ci/backend.sh` (the `pr.yml` gates, which `deploy.yml` calls). On a scratch database at head, it runs the file twice, then checks six things: the attributes and owners; the app's refusals (CREATE, ALTER, DROP, TRUNCATE, CREATE SCHEMA, `COPY TO PROGRAM`, the revision marker); the newest migrations down and up **as `prometheya_migrate`** — back one revision at a time until one drops a table (a data-only head such as Х-M creates none; at most ten steps), then to head — with the tables it re-creates owned by that role and reachable by the app and by a stand-in for the reporting role through the default privileges; the backup role's reads and refusals; and the backup job's own `pg_dump` → CREATE DATABASE → `psql -f` as the backup role. It never signs in as the roles — `SET ROLE` and `PGOPTIONS=-c role=…` from the superuser's connection — and sets no password. It refuses to run under `APP_ENV=production`.

**What this means for every later migration:** CI replays the head migration as a non-superuser, so a migration that needs superuser rights (`CREATE EXTENSION` of an untrusted extension, `ALTER … OWNER`, anything in `pg_catalog`) fails the PR instead of the plant's 06:30 start. If one is ever needed, the superuser runs that statement by hand before the deploy.

To run it locally against any Postgres whose `DATABASE_URL` names a superuser (it creates and drops only its two scratch databases and the roles it made itself):

```bash
docker compose cp scripts/check_db_roles.py backend:/app/
docker compose cp scripts/db_roles.sql backend:/app/
MSYS_NO_PATHCONV=1 docker compose exec -T -w /app backend python check_db_roles.py
```

### The window (its own 06:30, Monday–Thursday)

About fifteen minutes; the database is down ≈ 13 s at step 6. The owner types every password and every secret — none of them passes through chat, the repository or a log.

1. **Read first**, at `psql` as the superuser: `\du` (still `admin` and `stas_readonly`?) and `\l prometheya_restore_check`. The backup's throwaway database must not exist: a leftover owned by `admin` cannot be dropped by the backup role, and the next restore check would fail. If it is there: `DROP DATABASE prometheya_restore_check;`.
2. **A dump** into `~/predeploy_dumps`, as before every migration window.
3. **Run the file** — nothing changes for the running app, because `admin` stays a superuser. Copy `scripts/db_roles.sql` to the server, then `docker exec -i prometheya_postgres sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v ON_ERROR_STOP=1' < db_roles.sql`. It prints the counts. `lock timeout` means a long request held a table: run it again.
4. **Three passwords**, hex only (`python -c "import secrets; print(secrets.token_hex(24))"`, or the password manager's letters-and-digits) — alembic's config parser reads `%` as interpolation, and hex needs no URL-encoding. Typed at the prompt, never on a command line: `docker exec -it prometheya_postgres sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"'`, then `\password prometheya_app`, `\password prometheya_migrate`, `\password prometheya_backup`.
5. **GitHub Secrets:** a new `MIGRATION_DATABASE_URL` = `postgresql+psycopg://prometheya_migrate:<password>@db:5432/<POSTGRES_DB>`, a new `BACKUP_DATABASE_URL` the same with `prometheya_backup`, and `DATABASE_URL` changed to `prometheya_app`. `POSTGRES_USER` and `POSTGRES_PASSWORD` stay as they are — the superuser keeps its own. **All three in one sitting:** `DATABASE_URL` on the app role without `MIGRATION_DATABASE_URL` passes this deploy (no migration is pending, so alembic only reads) and breaks the next one that carries a migration — the app role is refused every DDL (`must be owner`), and the backend does not start.
6. **Re-run the last deploy.** The `.env` changes, so `db`, `backend` and `bot` are recreated.
7. **Verify:** the deploy's health gate passes (alembic in `prestart.sh` connected as `prometheya_migrate`); the site answers and a mark saves; `select usename, count(*) from pg_stat_activity group by 1` shows `prometheya_app` and no `admin` but your own `psql`; the next backup's Telegram «БЕКАП СИСТЕМИ УСПІШНИЙ» carries the restore proof.

*Rehearsed 03.10.2026 on a copy of the plant's database* (a read-only dump, restored under a superuser named `admin` with `stas_readonly` present, deleted afterwards): the file ran in ≈ 1.2 s and handed `prometheya_migrate` 68 tables, 1 sequence and 3 types — all 348 relations of `public` with their indexes; a second run moved nothing; alembic signed in as `prometheya_migrate` and took the head migration down and up on the plant's rows; `prestart.sh` with both URLs reached «Starting the application»; `prometheya_app` signed in, read and wrote rows and was refused CREATE, ALTER, DROP, TRUNCATE, `COPY TO PROGRAM` and the revision marker; `prometheya_backup` dumped 28 MB in 1 s, restored it into `prometheya_restore_check` as itself and dropped it; `stas_readonly` still read every table after the round trip.

**Rollback is the secrets, never the database:** `DATABASE_URL` back to the `admin` URL, the two new secrets deleted, the deploy re-run. The roles and the new owner stay where they are and stop mattering — a superuser passes every check whatever owns the table.

## Transaction ownership

**Routers never commit.** A service function owns exactly one transaction — it commits, and on failure rolls back and re-raises. A route therefore reads as authorization + service call + dashboard notification, and a partial commit cannot hide inside handler code. `api/routers/foreman.py` was the last holdout (4 commits) until Phase C moved them into `foreman_service`.

## `is_hidden` and the rest of stealth

`is_hidden` is `NOT NULL DEFAULT false` (migration `7cb62549afdc`, which backfills first). Still filter with `.isnot(True)`, never `== False` — `NULL = false` is NULL in SQL and silently drops the row. That is what emptied the director's foreman list, and old code elsewhere may still hold NULLs.

A stealth **level** is a name for a combination of flags and is never stored. Since batch 10 the numbers climb with how much they hide: 1 = `is_hidden_from_status` (off the «Статуси бригадирів» board only), 2 = `is_hidden` + `show_in_status_when_hidden` (hidden everywhere except that board), 3 = `is_hidden` (hidden everywhere, unmarkable). Renumbering them changed labels and test names, no SQL.

`is_hidden_from_rating` (migration `c4e8b7d3f2a6`) was **not** a fourth level but a separate axis: it kept a person off the shop-floor TV board and nowhere else. Since «M2-31» (11.11.2026) nothing reads or writes it — the board, its sessionless route and the dossier switch «Поза рейтингом» went with the TV — and the column stays so that nothing anybody set is deleted (0 people were flagged on the plant).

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

**The shift supervisor is moved by the migration because nothing else can move him.** Since Д1 the only thing that puts a bundle on a person is their post, and re-selecting the post somebody already holds is a no-op (`old_spec != new_spec` in `admin_people`); `PUT /admin/worker/{id}/role` still exists and no screen calls it. With «Керівник зміни» now the post he has carried all along, there is no click anywhere in the product that would take him off `super_admin`. **That sentence expired on 11.09.2026 and the date matters more than the correction**: «К-N6» added «Повернути права посади» (`POST /admin/worker/{id}/rights/apply-post-base`), which is exactly such a click, with the «Л-0» dialog naming every right it would take. It was true when `b6e4d9a2c751` was written, and it is why `c7e3a1d9b620` — three weeks later, with the button built — moves a person only where the census proved a button would never be pressed, and leaves every other shape to a human with a dialog in front of them. The alternative was to leave him there, which means the org chart names a shift supervisor while the plant goes on running with two directors — the complaint the batch started from. So the migration does it, and does it as a real change of rights rather than an UPDATE of one column: `system_role` → `shift_lead`, both overlay arrays back to `'{}'`, `token_version + 1` so every cookie he holds answers 401, `role_notice_from = 'super_admin'` with `role_notice_at` beside it — the notice modal draws its date line from the second column and the ack clears both — and one `admin_action_logs` row, `action_type` «Ролі» like every other role change and signed «Система (міграція)», so the move is in the journal the audit reads rather than only in the deploy log. The predicate is `specialization = 'shift_supervisor' AND system_role = 'super_admin'`, both halves: somebody the plant put on a lower bundle on purpose while leaving him the job title is a decision, not a row to be corrected.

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
- **The post is the one held on the shift's date, not today's** («Х-12»,
  16.12.2026). Every writer asks `services/day_post.posts_on`: today, the live
  post; a past day, the stamp already on that date (the one the pay merge takes
  the day's identity from), else the last stamped mark before it, unless the
  card's internship began or ended between that mark and the day, in which case
  the first stamped mark after the day, else the live post. Stamping the live
  post re-priced an old day at a post reached later the moment a director
  corrected its hours.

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

**A crop lands only on the photograph it was cut from** («Ж-16d», 24.12.2026). The
squares are cut on a thread, outside the transaction, and an upload or a removal may
commit meanwhile. `photo_service.set_photo_crop` writes them with one conditional
UPDATE: `sha256(original)` equals the digest of the bytes that were cut, and
`version` equals the one the page sent, when it sent one. No row matched is 409
«Фото вже замінили або видалили. Відкрийте картку ще раз.», with nothing written and
no journal line. No lock and no column: an upload that commits after the crop replaces
the row whole. The editor prints the refusal in its own line and stays open.

## A box count and a label that is a list (`a7d2e4f81c93`)

`battery_configs.units_per_box` is nullable on purpose and `battery_label_lines` is seeded empty on purpose — both are the same rule as everywhere else in this file: a migration may repair, it may not invent. What the columns mean, and why an empty value is an instruction rather than a gap, is in `docs/printing.md`.

The one thing worth repeating here: the CHECK forbidding a carriage return or a newline in `label` and `value` belongs to the schema (invariant 9). Those two characters are commands to a label printer, and the router pattern that also rejects them guards one route, while the constraint guards the table.

## A name that is five facts (`e8b3d5f2a7c4`)

`PRO-6S3P-21700-EVE50E-01` was a string somebody typed into a text field. Every part of it is a fact about the battery — six groups in series, three cells in parallel, the 21700 form factor, the cell `EVE50E`, revision 01 — and not one of those facts was stored anywhere: the column was `name` and nothing else, the parts lived in the head of whoever typed them, and the foreman tablet's brand filter was three string literals in the frontend, one of which matched no card at all. Ж-1 turns the five parts into columns, gives the cells and the components their own dictionaries, and leaves `name` exactly where it is — it is the string the foreman panel identifies work by (`work_logs.battery_name`, `battery_specs.battery_name`), and a migration does not rewrite a join key. `down_revision` is `b6e4d9a2c751`, the org chart above.

Two counts shape the whole migration. The plant has **12 live `battery_configs` rows**, every one of which spells its revision `-01`, and **0 `battery_specs` rows** — no connector part number, no balancer number and no wire gauge is written down anywhere the plant keeps its papers. So the parts are backfilled by re-reading those twelve names, and the BOM ships empty and stays empty until somebody fills it in (Ж-3). A migration may repair, it may not invent — the rule that left `battery_label_lines` empty in the section above.

### The schema

**`cell_manufacturers`** — `code` (a slug, transliterated the way `core/spec_registry.py` does it), `name` as written, `is_active`, `display_order`. `uq_cell_manufacturers_code`, `uq_cell_manufacturers_name`, `ck_cell_manufacturers_code_slug`, `ck_cell_manufacturers_name_not_blank` (which refuses a blank name and a newline in the same breath). **3 rows seeded**: EVE, Samsung, Molicel. Molicel arrives without a cell of its own and that is correct — the directory answers «чиї це елементи», and a manufacturer with nothing under it yet is one dropdown entry, while a cell whose electrical values nobody has typed would be a wrong number on a sticker.

**`battery_cells`** — `code` String(7), `manufacturer_code` String(40) **nullable** (`fk_battery_cells_manufacturer` → `cell_manufacturers.code`, RESTRICT on delete / CASCADE on update), `model`, `form_factor` String(8), `chemistry`, `capacity_mah`, `nominal_voltage_mv`, `max_discharge_ma`, `datasheet_url`, `material_id` nullable (`fk_battery_cells_material` → `materials.id`, SET NULL), `is_active`. `uq_battery_cells_code`; `ck_battery_cells_code` (`^[A-Z0-9]{1,7}$`); `ck_battery_cells_form_factor` (`^[A-Z0-9]{3,8}$`); `ck_battery_cells_capacity`, `ck_battery_cells_voltage`, `ck_battery_cells_discharge`, each `IS NULL OR > 0`. **2 rows seeded** — `EVE50E` and `50S`, both 21700 — with every electrical value NULL, and the migration prints how many cells it left without characteristics instead of copying figures off a datasheet nobody in this repository has read. `material_id` has no reader in Ж-1 at all; it is a declared attach point, see the contract at the end of this section.

**`material_kinds`** and **`materials.kind`** — `code` (slug), `label_uk`, `display_order`, `is_active`; `uq_material_kinds_code`, `ck_material_kinds_code_slug`; `materials.kind` String(40) nullable with `fk_materials_kind` → `material_kinds.code` RESTRICT / CASCADE. **7 kinds seeded**: `connector`, `balancer`, `wire`, `weld_strip`, `insulation`, `heat_shrink`, `holder`. Every material the warehouse already holds keeps `kind` NULL, and NULL means «вид не вказано» — there is deliberately no «інше» row, because a catch-all row and a NULL are the same answer stored twice, and the report that groups by kind would then have to merge them.

**`battery_role_bonuses`** — `battery_id`, `specialization_code`, `bonus_kopecks`. `fk_battery_role_bonuses_battery` CASCADE (a bonus without its card is nothing), `fk_battery_role_bonuses_specialization` → `specializations.code` **RESTRICT** / CASCADE on update, which is the house rule for that column; `uq_battery_role_bonuses_battery_role`; `ck_battery_role_bonuses_amount` (`bonus_kopecks > 0`). Kopecks rather than hryvnia because this column will be summed by the payroll engine (З-7) and a fraction of a hryvnia in a float is how a payslip comes out four kopecks short; the form takes «20,50» and the card prints kopecks only when they are non-zero. The table ships empty — nothing computes with a bonus until З-7 exists.

**`battery_renames`** — `battery_id` (SET NULL), `old_name`, `new_name`, `renamed_at`, `renamed_by_id` (SET NULL), `renamed_by_name`; `ck_battery_renames_differ`; `ix_battery_renames_old_name`. Nothing in the database could answer «як ця картка називалася раніше»: an article is immutable in the card by owner decision, a typo is repaired by an explicit «Перейменувати» that repoints the BOM, and past output stays under the old name on purpose. The rename route is behind its own right, `manage_battery_articles`, and not behind `MANAGE_SYSTEM` with the rest of card editing — a free-text article is a join key for every report, so the right to type one is narrower than the right to edit a card. The row is what makes the old name findable afterwards; the tombstone columns beside `renamed_by_id` are there for the same reason they are everywhere else in this file — deleting the person must not delete the record of what they did.

**`battery_configs`** gains fourteen nullable columns: the identity five (`cells_series`, `cells_parallel`, `form_factor` String(8), `cell_code` String(7), `revision`), `norm_weld`, the two further weights (`weight_gross`, `weight_box`), and the six description columns (`display_name`, `modification`, `options`, `geometry`, `cell_layout`, `video_url`). Four of its constraints carry a decision worth reading before touching them:

- **`ck_battery_configs_article_parts` is all five or none**, and when they are set it spells `compose()` out in SQL: `name = 'PRO-' || cells_series::text || 'S' || cells_parallel::text || 'P-' || form_factor || '-' || cell_code || '-' || lpad(revision::text, 2, '0')`. A card whose name is not by the scheme keeps five NULLs and prints exactly as it did yesterday; a card that has parts cannot have parts that disagree with what is printed on the label. **Dropped by «Ж-1e»** (`f3c8a1d6e924`, 28.10.2026) — see «The article is any text» below.
- **`fk_battery_configs_cell` has no `ON UPDATE` at all**, unlike every other FK to a code in this schema. Cascading a renamed cell code onto `battery_configs.cell_code` would leave `name` still spelling the old one, and the CHECK above would then refuse the very UPDATE the cascade was performing — a rename of a cell would fail with a sentence about article parts. So the cell code is immutable at the route instead («Код елемента не змінюється: він є частиною артикулів»), and the FK is left with nothing to cascade.
- **`ix_battery_configs_name` gets a `CONSTRAINT_MESSAGES` line** («Батарея з таким артикулом уже є») rather than being replaced by a named unique constraint. The precedent is `ix_materials_name` (`main.py:146`): the effect on the user is identical and there is no index churn on a column every report joins by.
- **There was no CHECK on the length of `name` until «Ж-1e»** (`ck_battery_configs_name_shape`, below). `test_a_name_too_long_for_the_roll_runs_off_the_edge_visibly` renders a 40-character name on purpose, and the parts CHECKs no longer bound a composed article either — since the form factor widened to `[A-Z0-9]{3,8}`, the worst case a legal composition can produce is `PRO-99S99P-ABCDEFGH-ABCDEFG-99`, which is 30 characters. The bound is `title_fits()` in `core/battery_article.py` (`SPEC_TITLE_MAX = 27`, pinned by a test to what `plan_label` accepts on the 58 × 40 roll), it is called on **every** create path rather than only on a hand-typed name, and the builder shows «30 з 27» and refuses to save before the request is sent.

`ck_battery_configs_text_no_newlines` covers all six description columns for the reason `ck_battery_label_lines_no_newlines` exists (invariant 9): EZPL is a line protocol and those two characters are commands. The six ship empty and stay empty — the workbook they were designed against never arrived, so there is nothing to backfill and nothing to place there but a director's typing.

**`battery_specs`** gains `battery_id` (`fk_battery_specs_battery` CASCADE), `uq_battery_specs_battery_material` and `ix_battery_specs_battery_id`. `battery_name` stays NOT NULL, and the service and the rename route keep it equal to the card's name; the natural key named at the top of this file, `battery_specs(battery_name, material_id)`, therefore had a twin keyed by id, and both were enforced until Ж-4e (`d6a2f8c4b519`, 23.10.2026) dropped the name — see «One key for a bill of material» below.

Every constraint above has its Ukrainian sentence in `CONSTRAINT_MESSAGES`, and `scripts/check_migration_repairs.py` gains a stage that damages a database every way this list can refuse — a lowercase name, a foreign prefix, a zero group count, a leading zero in front of one, an unknown cell code, a bonus of zero, a `materials.kind` that is not in the dictionary, a description carrying `chr(10)`, and a spec row whose battery name matches no card. The repair runs before any of it is created (invariant 10): the twelve names are re-read into parts, an unknown cell code is **captured** as a `battery_cells` row with `is_active = false` and no manufacturer so the card can still be linked and printed, `battery_specs.battery_id` is filled in by name, and nothing is deleted — a name that cannot be parsed is left byte-identical with its reason printed. `downgrade()` drops the five tables and the columns and does not undo the backfill, because it never wrote to `name` in the first place.

### The grammar is frozen in four places, and they must agree byte for byte

The article's shape is written down four times, and there is no way to reduce that to one:

1. `Backend/core/battery_article.py` — `ARTICLE`, `compose()`, `parse()`, `resolve()`. What the server writes.
2. **The migration's own copy of the same regex and its own `_compose`.** A migration imports nothing from the application: it has to keep producing the same result years from now, against whatever `core/` has become by then, and an import would make the meaning of a shipped migration change under it.
3. **`ck_battery_configs_article_parts`** — the same rule spelled as SQL, and the only one of the four that holds against a hand-written UPDATE, a `psql` session or a future migration. Dropped by «Ж-1e»: since then the scheme is a suggestion, and the schema holds the name's shape (`ck_battery_configs_name_shape`), not its spelling.
4. **The TypeScript mirror** (`Frontend/src/features/control-panel/sections/batteries/article.ts`). The builder composes the article and shows it, with its character count, before anything is sent; a browser that composed it differently would show a director an article the server then refuses.

Drift between any two of them costs a shift rather than a lint run. If the module and the CHECK disagree, the service composes a name the database refuses and the card cannot be saved. If the migration and the CHECK disagree, the backfill writes parts the constraint created three steps later rejects — and `prestart.sh` runs `alembic upgrade head` as the container ENTRYPOINT, so that is the backend not starting, at six in the morning, with the shift waiting.

Nothing can make four hand-written copies identical by construction, so the gate is a **shared fixture**: `Backend/tests/fixtures/battery_articles.json` and `Frontend/src/features/control-panel/sections/batteries/battery_articles.fixture.json` are the same bytes, one pytest asserts that they are, and both article implementations run every case in it — the names that must parse, the ones that must not, and the `resolve` section below. A regex changed on one side then fails a test in both languages, which is what a drift gate is for; comparing the migration's regex text against the module's constant was the first idea and it only proves that two strings written on the same afternoon match.

### The article is any text («Ж-1e», `f3c8a1d6e924`, 28.10.2026)

The owner, 28.10.2026: a Starlink order needs a card called exactly «PRO-6S3P-21700-EVE50E-01 (стрлк)» — the same pack as -01, for another customer — with «максимальний контроль і гнучкість». So the rule «name = compose(parts)» is gone, and the scheme only suggests.

- **The name** is one line, trimmed, inner runs of whitespace one space, 1–48 characters, printable (`normalise_name` / `name_problem` in `core/battery_article.py`, mirrored in `article.ts` and pinned by the shared fixture's `names` cases). The schema holds the shape: **`ck_battery_configs_name_shape`** — `char_length(name) BETWEEN 1 AND 48`, no leading, trailing or doubled whitespace, no tab or line break.
- **The parts** are the card's own fields. **`ck_battery_configs_parts_together`** keeps only the all-or-none half of the old CHECK. A request may carry them; it keeps them as given, whatever the name says, and the card answers `by_scheme: false` — nothing is refused. A request without them gets them read off a name spelled by the scheme (`parse`), as before; an edit or rename without them, of a name off the scheme, keeps what the card has (`_apply_article`).
- **Unique ignoring case, in the service only.** `_name_clash` compares `lower(name)` on both sides and the refusal names the card. A case-blind unique index was built and taken out again: the migration harness keeps a deliberate lower-case twin of a live card (9753), and making the index hold would mean rewriting a name — which no migration here may do, because `battery_configs.name` is the join key every report matches output on. The exact-match `ix_battery_configs_name` stays.
- **The repair writes nothing.** Names are never rewritten, so the upgrade counts the rows the new shape would refuse, prints each one («картка #id «name» — reason») and refuses to run while any exists, with the sentence to rename them first; on the plant data the count is 0 and the line printed says so. A half set of parts is refused the same way. The harness stage [62/64] proves both refusals on planted rows and the upgrade after they are put right.
- **The downgrade** restores `ck_battery_configs_article_parts` byte for byte. It cannot hold for a card whose parts no longer spell its name, so it prints each such card and clears its five parts first — the names are not touched, and every card that still parses keeps its parts.

### The article's layout on the stickers («Ж-1f», `c7e4a1f9d362`, 30.10.2026)

Two nullable columns, both NULL being «Автоматично»: **`label_title_break`** SMALLINT, how many words of the article print on line 1 (**`ck_battery_configs_label_title_break`**, 1–7), and **`label_title_font`** CHAR(1), a narrower internal face (**`ck_battery_configs_label_title_font`**, `'B'` or `'C'`). Both CHECKs have their sentences in `CONSTRAINT_MESSAGES`, and `BatteryConfigPayload` mirrors them. Whether a setting fits the rolls is not a schema fact — it moves with «Принтери та формати» — so the save asks the label builders (`printer_service.title_setting_refusal`); a face is chosen only once `label_render.MEASURED_FONTS` names it. **No repair**: both columns arrive NULL. The downgrade prints how many cards forget their setting, then drops. The why and the fit order: `docs/printing.md` «The card's own setting for its article».

### `parse()` is strict, `resolve()` forgives, and they have different callers

The owner's catalog delivery writes the same three batteries both ways: its article codes and its folder names spell the revision `-001`, while the reference workbook and all twelve live cards spell it `-01` without exception. The three-digit form is also what stands inside the instruction workbooks, and that is what the shop floor reads off a printed sheet. So a director will one day type `PRO-6S3P-21700-EVE50E-001` into the article field, and the only acceptable outcome is that it **finds** the existing `-01` card. If it created a second one, that battery would have two rows, two norms and two output totals, and the reports would answer twice.

- **`parse(name)` is strict.** Exactly two revision digits, no leading zeros, no zero counts, and it links a name to parts only when `compose(parse(name)) == name` byte for byte. Every **writer** uses it: the migration's backfill, `_apply_article` on create, update and rename. A stored `…-001` therefore keeps five NULL parts, which is the correct answer — the canonical spelling is two digits, and a forgiving `parse()` would let one battery be stored under two names that both claim the same parts, which is the article ceasing to be a key.
- **`resolve(name)` forgives.** It accepts two or three revision digits, normalises `001` to `1`, and refuses a revision above 99 rather than truncating it. Exactly three **readers** use it: `GET /director/batteries/parse?name=`, the «Вставити артикул» paste path in the builder, and Ж-3's importer when it matches a workbook row to a card. None of the three writes anything: they resolve a typed string onto a card that already exists, `compose()` emits the canonical two digits, and what is saved is the spelling the CHECK requires.

The round-trip law is the reason the two functions are not one. `resolve()` is a lookup, `parse()` is what decides what a row means; the fixture pins both directions, `parse(compose(x)) == x` and `resolve("…-001").revision == 1`.

### One `weight_unit` serves all three weights

`weight_gross` and `weight_box` join `weight`, each nullable, each under its own copy of the number-only CHECK (`ck_battery_configs_weight_gross`, `ck_battery_configs_weight_box`, both `^[0-9]+([.,][0-9]{1,3})?$`), and `ck_battery_configs_weight_unit` widens to `(weight IS NULL AND weight_gross IS NULL AND weight_box IS NULL) OR weight_unit IS NOT NULL`.

There is exactly one unit column on purpose. The column exists at all because of the «кг кг» stickers of 04.09.2026, where the card carried the unit inside the number and the template appended it again; three unit dropdowns on one card invite the next member of that family — «1,95 кг» beside «2100 г» on the same sticker, each individually correct and the pair unreadable. One card, one unit: the form shows it once, beside the net weight. Only «Вага нетто» prints on a label today; the other two are card data that nothing prints yet.

### Li-ion is a chemistry, not a manufacturer

The reference workbook groups its rows into bands by manufacturer, and its fourth band is labelled `Li-ion` — not because anyone decided that, but because nobody wrote the factory down. Reading that band as a manufacturer row was the first answer and it is wrong in a way that would have been permanent: every cell this plant uses is lithium-ion, so a `cell_manufacturers` row named «Li-ion» gives every battery in the catalogue two manufacturers at once, and the directory stops being able to answer the one question it exists for. Settled by the owner on 05.09.2026, after what «chemistry» meant was spelled out.

So `Li-ion` goes into `battery_cells.chemistry`, which is what that column is for, and never into `cell_manufacturers`. **The three prismatic cards carry a NULL manufacturer on purpose** — `battery_cells.manufacturer_code` is nullable exactly so they can, `CellsPanel` renders «Виробник не вказано» against them, and naming the factory later is a row typed into the manufacturers dictionary, not a migration. The same nullability is what lets the migration capture an unknown cell code out of a legacy name (an unknown code is a cell whose maker nobody has said). Ж-3 inherits the rule as a refusal: a row band whose name is not already in the seeded directory goes to the dry run's `unresolved` list, and the importer never invents a manufacturer from a heading.

### What attaches here later — the contract

These columns and tables have readers in later batches and none in Ж-1. They are here so that the attach point exists before the thing that attaches to it, which is the only order that does not need a second migration over live data; they are a contract, not a wish list, and renaming or dropping one is that batch's decision to make.

| Batch | attaches by | to |
|---|---|---|
| Ж-2 — media | three nullable FK columns on `catalog_media` — `battery_id`, `cell_id`, `material_id` — one of them set per row; the `(owner_kind, owner_id)` shape promised here landed as real foreign keys, and the API still speaks `owner_kind`/`owner_id` | `battery_configs.id`, `battery_cells.id`, `materials.id` |
| Ж-3 — importer (landed 08.09.2026) | `battery_cells.code` and `material_kinds.code` | matches a workbook row to a card without a name to guess at; the three columns it added are below, and `material_kinds` stayed a report line rather than a write — a flat sheet cannot fill a BOM |
| Ж-4 — warehouses (landed 23.10.2026) | Ж-4a gave the stock its warehouses (`c8f2a6d4e193`); Ж-4e dropped `battery_specs.battery_name` (`d6a2f8c4b519`) | `battery_specs.battery_id` is the half that survived; `battery_cells.material_id` is what puts the S×P cells into the BOM |
| З-7 — percent norm | reads `norm_weld` and `battery_role_bonuses` | the two columns nothing computes with today |

## A picture and a model, owned by exactly one card (`catalog_media`)

A photograph of a finished battery and an optimised `.glb` of the same battery are the same
thing to this table: bytes that belong to one row of one catalogue, answered to a browser and
read by nothing else in the database. They live in `bytea` for the reason `worker_photos` does —
a file on disk is a second thing to back up, a second thing to restore in the right order, and a
second way for a card to point at something that is no longer there, while a column is covered by
the nightly dump and by the restore-verification that proves it. What that costs is in
`docs/backups.md`, and it is not nothing.

- **Three owner columns, not a polymorphic pair.** `battery_id`, `cell_id` and `material_id` are
  each nullable, each a real FK (to `battery_configs.id`, `battery_cells.id` and `materials.id`)
  and each `ON DELETE CASCADE` — deleting a card deletes its pictures, which is the only
  behaviour that is not a lie, because a media row whose owner is gone is unreachable from every
  screen and would sit in the dump forever. `ck_catalog_media_one_owner` requires that exactly
  one of the three is NOT NULL. The alternative — an `owner_kind` string beside an `owner_id`
  integer — cannot be a foreign key at all, so a typo in the kind, or a card deleted in `psql`,
  leaves rows the database has no way to notice. The API keeps speaking `owner_kind`/`owner_id`,
  because one upload route and one image route for three catalogues is the right shape for a
  client; the translation to a column happens in the service, once.
- **The three unique constraints are plain, not partial**, and that is a fact about Postgres
  rather than a shortcut. The instinct is a partial unique index with `WHERE battery_id IS NOT
  NULL`, on the grounds that every cell's media row and every material's media row would
  otherwise collide on a shared NULL. They do not: in a unique index NULL is distinct from every
  other NULL, so rows that leave a column empty never conflict in the constraint that carries it.
  A partial index would buy nothing and would have to be written three times, each one a chance
  to spell the predicate differently.
- **The model bytes are stored gzipped**, with `content_encoding` recording it, and the route
  answers them with `Content-Encoding: gzip` and no decompression on the server. 4.6 MB becomes
  about 2.0 MB in the row, on the wire and in the dump, and the per-request CPU is zero because
  nothing is compressed at request time. **This needs no nginx change**, which is the part worth
  writing down: neither `nginx.conf` nor `nginx-ssl.conf` turns `gzip` on, so nginx has no reason
  to re-encode or to strip what it did not produce, and neither of them touches `Accept-Encoding`
  on the proxied request, so the header the browser sent is the header the backend reads. Every
  browser that can run the viewer sends `gzip`; a client that does not is the one case the route
  has to decompress for, and it is not a case that exists on this plant.
- **`sha256` is the cache key and it stands in the URL.** The image and model routes are
  addressed by the digest of the stored bytes, so the response can be `immutable` with a long
  max-age and a re-upload changes the URL rather than needing a purge — the versioned-sound-URL
  lesson of Е1, applied to a 2 MB file that a phone on the shop floor must not fetch twice.
  `byte_size` is the pre-compression length, kept so a list of media can be totalled without
  reading a single blob out of the table.
- **`layers` and `frame_box` are jsonb and they are viewer instructions, not metadata.** `layers`
  is the checkbox manifest — the seven layer codes with their Ukrainian labels and their node
  counts, written at upload from the classification that also puts each layer code into the glTF
  `extras`, because matching a CAD name in the browser silently does nothing (`GLTFLoader`
  sanitises it). `frame_box` is the box the camera must frame: the owner's export carries the
  flat preparation layout beside the pack, so the scene's own bounding box is 13× the battery's
  width and a naive auto-frame draws the battery at a third of its size. Both are computed once,
  on a machine with time, rather than on every phone that opens the card.
- **`downgrade()` drops the table, and that is not a rollback.** Every picture and every model a
  director uploaded is in it and in nothing else — there is no file on disk to re-import from, and
  the source `.glb` that produced the stored one is on somebody's workstation, not on the server.
  Going down past this revision is a decision to lose the catalogue's pictures, and it must be
  taken as one: dump the table first, or accept that the uploads are gone. A downgrade that costs
  data is written down here rather than discovered at six in the morning.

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
  The columns stay independent in the forms too: picking a trainee post on the
  registration form, the worker card or the dossier only suggests «Стажер» for
  an empty «Оформлення» and never overwrites a filled one (owner, 11.09.2026).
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
never cleared wholesale**. From then until «Ш-1» (owner, 16.10.2026) a monthly
pass removed cosmetic entries older than thirty days; Ш-1 removed the pass, so
nothing leaves this table at all and the cosmetic class below is a label.

- **`keep_forever` is a GENERATED column** (`sa.Computed(..., persisted=True)`),
  not a flag a writer sets. Dozens of places in this codebase create a journal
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
  keep_forever`. It served the monthly pass, which read the table the opposite
  way from every other reader: the oldest of a shrinking minority. The pass left
  the code with «Ш-1» (16.10.2026); the index stays until a migration drops it.
- **No row is deleted by hand any more** («Р-9», the owner, 20.09.2026).
  `DELETE /director/action-logs/{id}` behind `delete_action_logs` removed one
  line by id, `keep_forever` rows included, and that was the point of it; the
  route and the service function are gone, and the right stays only as the
  marker separating «Програміст» from «Директор» (`docs/auth.md`). Since «Ш-1»
  (owner, 16.10.2026) the monthly pass over cosmetic rows is gone too: no line
  leaves `admin_action_logs` at all, and `keep_forever` is a class, not a clock.

### Whom a line is about (`admin_action_logs.subject_worker_id`, `c3e8a5d1f794`)

Nullable, `fk_admin_action_logs_subject_worker` to `workers`, **`ON DELETE SET NULL`**: the
journal is kept forever, so a line outlives the card it was about. «Ж-15c» reads it
to leave a hidden person's lines out below the stealth gate (`docs/auth.md`).

- **No backfill.** Who an old line is about stands in its words alone, and a guess
  out of words would be a second, wrong record. NULL means «not known»: the read
  matches names in the words of every line, with the column or without.
- **No index.** Nothing looks a line up BY its person: the read walks
  `ix_admin_action_logs_timestamp` newest first and tests the column on the way. The
  FK pays for that once, when a card is deleted, which only the merge and «Видалити
  порожню картку» do.
- **The downgrade** counts the lines that will forget their person and drops the
  column; the words stay.

## One person's journal (`worker_journal`, `b5d8e2c1a794`)

The dossier's «Журнал» tab used to filter the plant-wide `admin_action_logs`
by name on the client — five hundred rows of everything, searched for a
surname, with «Іваненко» catching every line that mentioned an Іваненко
anywhere. `worker_journal` is keyed by the person instead, and six decisions
shape it:

- **Every write is a copy, never a move.** `services/worker_journal.record`
  runs in the same transaction as the AdminActionLog line about the same
  change — beside it, not instead of it. Until «Ш-1» (16.10.2026) the reason
  was a retention gap — this table forgot at sixty days, the plant-wide
  journal never did. Since Ш-1 both are kept for all time; the plant-wide
  journal stays the record and this table one person's view of it.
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
- **`attendance_history` shares the journal's retention** — from 03.09.2026 a
  sixty-day clock, since «Ш-1» (16.10.2026) none: both tables are kept for all
  time. Both feed one tab, merged newest-first by
  `GET /admin/worker/{id}/journal` (the newest 200, `JOURNAL_READ_LIMIT`). On
  the attendance record itself the change history shows for one day only;
  older entries are the journal tab's to show.

`worker_id` is SET NULL like the tombstones around it: deleting the card
keeps the lines and forgets only which card they pointed at. Since «Ш-1»
(16.10.2026) nothing erases this table. `tests/test_worker_journal.py`.

The rows the sixty-day purges took before Ш-1 — exported shifts with their marks, work logs and
audit, and both journals — are brought back from a September copy by
`scripts/restore_purged_days.py` («Ш-2»): `docs/backups.md`, «Restoring days a purge removed (Ш-2)».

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

### The written kinds and their files («ЗК-1», `e4a7c9d2f816`)

«Мій профіль › Звернення» writes into the same table rather than a second
worklist (P-180 D1): three more kinds, `pay` («питання про оплату»), `other`
(«інше») and `bug` («помилка в програмі»).

- **`message` widens to 2 000** and is required for the three
  (`ck_worker_requests_message`); the old three keep 500 in the service.
  **A closed written row carries its answer in words**
  (`ck_worker_requests_answer_words`) — an answer with no words is not an
  answer.
- **`uq_worker_requests_open_kind` narrows to `kind IN ('payout', 'raise')`**:
  one open payout ask is a rule, one open bug report is not — two bugs are two
  rows. The written kinds are bounded instead by a count of five a person a
  Kyiv day, read from the rows in SQL (`worker_requests.WRITTEN_PER_DAY`) so it
  survives a Redis flush.
- **New columns:** `worker_post` (the author's post at writing, for the
  programmer's Telegram line and the office card), `context` (JSONB, a bug's
  whitelisted description of where it was written — version, page, browser,
  screen, online, table; never a name, token or cookie), `seen_at` and
  `seen_by_name` (`ck_worker_requests_seen`: both or neither), `handed_at`,
  `handed_by_name` and `handed_from` (`ck_worker_requests_handed`: all three
  or none, and only between the written kinds).
- **`worker_request_files`** holds one row per photo or video: the request
  (`fk_worker_request_files_request_id`, `ON DELETE CASCADE`), `kind`, the
  allowlisted `content_type` (`ck_worker_request_files_type`: a photo is
  `image/webp`, a video `video/mp4` or `video/webm`), `byte_count`, `sha256`,
  `storage_path` (`<request id>/<uuid>.<ext>`, unique), the label `filename`,
  `width`/`height` or `duration_ms`, the uploader and the time. **The bytes are
  not in the database** — they live on the `request_media` volume, outside the
  dump (`docs/backups.md`); nothing deletes a row or a file.
- **The downgrade** takes both new rights off every bundle and personal array,
  drops the files table, deletes the rows of the three new kinds and cuts any
  message over 500 characters back to 500 before the old CHECK and index
  return — each count printed. The repair checker proves upgrade, downgrade
  and re-upgrade on a database holding a written row and a file.

`tests/test_staff_requests.py`.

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
  for exactly that reason. No door deletes a card since «Ш-3»: archiving closes
  the OPEN row (`outcome = 'failed'`) and every row keeps its `worker_id`. The
  key stays SET NULL for a row removed by hand outside the site; resolved rows
  then survive with `worker_id = NULL`.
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
  were typed the second time. **Since «Ш-6» (`f3a8c6d2e914`) the rule is over
  live lines:** the constraint became the partial unique index
  `uq_paid_days_worker_date_live … WHERE voided_at IS NULL`, and `pay_days()`
  targets it with `index_elements` + `index_where`.
- **A cancelled receipt stays («Ш-6»).** «Скасувати виплату» stamps
  `payouts.voided_at` / `voided_by_id` / `voided_by_name` and the same
  `voided_at` on its `paid_days`; nothing is deleted. The readers count live
  lines only, so the days are a debt again and can be paid on a new receipt;
  the old one is listed under its day, struck through, «Скасовано: {ПІБ},
  {дата}», with no button. A second cancel answers 409 «Виплату вже скасовано:
  {ПІБ}, {дата}». See «What the director voids is kept».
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
- **`ck_payouts_rates`** exists because the panel's rate fields could be
  cleared. Since «Щ» (`c5e8a2f4d716`) nothing is typed: a new receipt writes the
  NULL pair and its lines carry the rate (`paid_days.rate_amount` /
  `rate_label`), so the CHECK reads «both NULL or both > 0».
- **`payroll_settings` (`a1e5c93b7d40`) was what the NEXT calculation started
  from** until «Щ» made the rates a list (`c5e8a2f4d716`, below — the pair
  became the rates «Висока» / «Звичайна» and the row keeps the default rate), and
  the only row in the schema that was: one row pinned by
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
- **A debt is counted from a date somebody names («БХ-5», `a4e7c2b9d153`).**
  The plant pays cash outside the system, so «worked, no live receipt line»
  alone printed millions of «Борг заводу» (4 receipts for 2 people, read
  15.11.2026). `payroll_settings.payouts_from` DATE NULL is «Виплати ведуться
  з», set on «Оплати» through `PUT /director/payments/settings`
  (`EXPORT_SALARY`, journaled «було → стало», «не вказано» for empty). Every
  worked day carries `pay_state` — `paid` (a live receipt), `owed` (no receipt,
  worked on or after the date) or `untracked` (no receipt, the date empty or
  later: «до обліку виплат») — from `payments.pay_state`, the one place the
  rule lives. Debt sums count `owed` only (`worker_payments`, `period_grid`;
  both return the date as top-level `payouts_from`, null = no screen names a
  debt). The office's `unpaid` keeps every unsettled day, so an old day can
  still be paid; the worker's own routes (`/auth/profile/pay`, `/home/pay`,
  `payments.own_payments`) list `owed` days only. A void says «дні повернуто в
  борг» only when a returned day is `owed`. The migration leaves the column
  NULL, so after it no debt shows until the office names the date.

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
- What the row does **not** control is in `docs/shifts-and-exports.md` §«Days the plant does not want a file on Drive»: the claim, the merge, both workbooks and the `day_exports` row all still happen.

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

## Three facts measured against a bench (`battery_configs`, `d5c9b3e7a142`)

`wire_length_mm`, `balancer_length_mm` and `weld_strip` — how far the power leads stick out of the
pack, how far the balancer lead does, and what strip the cells are welded with. All three
nullable, all three purely additive.

**Only these three, and that is a decision rather than a shortfall.** The catalogue spreadsheet
«Ж-3» reads also carries chemistry, capacity, current, voltage and a datasheet link, and every one
of those is a fact about the CELL, which `battery_cells` already stores: the sheet's «Емкость (mA)»
is the cell's capacity multiplied by P and its «Токоотдача» is the cell's discharge multiplied by
P, on every row of the reference workbook. Copying them onto the card would create a second place
for the same number to be wrong in, so the importer compares them and warns. The connector, the
balancer model and the wire gauge are bill-of-material lines (`battery_specs`), which a flat sheet
naming a part with no quantity cannot write.

**Lengths are stored in MILLIMETRES as integers, and the panel shows centimetres.** The sheet
writes «15 см», «7,5 см» and «10см» — three spellings of two units in one column — so a text column
would hand the same disagreement to every reader downstream, and a float would invite arithmetic on
a figure measured with a tape against a bench. Millimetres make 7,5 см exactly 75 and leave nothing
to round. `ck_battery_configs_wire_length` and `ck_battery_configs_balancer_length` are both
`… IS NULL OR … > 0`: zero would mean the lead does not leave the case, and NULL is «nobody has
measured it», which is what every existing card carries the moment the migration runs.

`ck_battery_configs_text_no_newlines` is **dropped and recreated** to cover `weld_strip` beside the
six description columns, for the same reason it covers them (invariant 9): any of these can reach
an EZPL field, where a newline starts a new command to the printer. There is nothing to repair
before it goes back on — the six have been under it since `e8b3d5f2a7c4` and `weld_strip` is empty
one statement after it is created — and the migration says so rather than leaving a reader to
wonder why a repair-then-constrain migration has no repair. A recreate is exactly the operation
that can silently come back covering the wrong set of columns, so `check_migration_repairs.py`
stage `[35/61]` writes a newline into `weld_strip` at head and asserts the refusal.

What the plant's database prints: three columns added and no value invented. Every card comes out
of this migration exactly as it went in.

Reading a workbook onto those columns — the alias table, the two-row header, the refusals — is
`docs/battery-import.md`.

## The colour a battery is picked by (`battery_color_groups`, `e2b7c4f9a531`)

«Ж-8», 29.10.2026. A group is a name and a colour; a card belongs to at most one and may carry
its own colour. What a screen draws is computed from these three facts and the revision
(`core/battery_colors.py`, the rule in `docs/frontend.md` «Колір батареї») — the derived
`{bg, fg}` is never stored.

- `battery_color_groups(id, name String(40), color CHAR(7), created_at)`.
  - `ck_battery_color_groups_color`: `color ~ '^#[0-9a-f]{6}$'` — lower case only, so two
    spellings of one colour cannot both exist; the API lower-cases before it writes.
  - `ck_battery_color_groups_name_not_blank`: `char_length(btrim(name)) > 0`.
  - `uq_battery_color_groups_name`: a unique index on `lower(name)` — «samsung» and «Samsung» are
    one group. It is the natural key the create path inserts against (`pg_insert … ON CONFLICT DO
    NOTHING`, a `None` back is the 409).
- `battery_configs.color_group_id` → `fk_battery_configs_color_group`, `ON DELETE SET NULL`,
  indexed (`ix_battery_configs_color_group_id`): deleting a group leaves its cards neutral and
  never touches a card.
- `battery_configs.color_override CHAR(7)`, `ck_battery_configs_color_override` — the same
  pattern, NULL allowed.

Every one of the five names has its Ukrainian sentence in `CONSTRAINT_MESSAGES`.

**The seeding rule.** The migration groups the cards that exist by `cell_code`, trimmed and
upper-cased: a code starting with `EVE` joins «EVE» (graphite `#52525b`); `50S`, `50E`, `40T`,
`30T`, `35E`, `48G`, `50G` join «Samsung» (green `#226e36`); any other code becomes a group named
by the code itself, coloured in turn from sky, amber, coral, lavender, mint and sand (the
light-theme hexes, cycling past six); a card with no code joins nothing. Groups are inserted with
`ON CONFLICT DO NOTHING` against the lower-case name index and cards are assigned by an `UPDATE`
that touches only `color_group_id IS NULL` — so a second run, or a run after a director has
already re-grouped a card, changes nothing. The downgrade prints how many groups and assignments
it drops, then drops them.

## The shop floor, scanned (`a3f7d1c5e982`)

Batch З, 11.09.2026. Every pack carries a QR label from the moment it is assembled, and every
station that touches it — welding, soldering, the test bench — scans it. Five tables hold that, one
sequence numbers it, and `payroll_settings` gains the two columns a piece bonus will one day read.

| Table | One row is |
|---|---|
| `production_settings` | the plant's single «what are we making now» switch — `id = 1` and nothing else (`ck_production_settings_singleton`); `current_battery_id` is SET NULL when the card is deleted |
| `workplaces` | a physical table on the floor: `code` is a slug (`^[0-9a-z_]{1,16}$`, printed on the table's own QR), `station_kind` is `assembly` / `welding` / `soldering` / `testing` or NULL |
| `workplace_bindings` | one person standing at one table for a stretch of time; `released_at` and `release_reason` are set together or not at all |
| `battery_units` | one physical pack: a 10-digit `serial`, its card, its stage (`assembled` → `welded` → `soldered` → `ready`, or `defect` / `scrapped`) and its rework pass (1-9) |
| `stage_events` | one scan: which pack, which stage, which pass, who, at which table, from which `source` (`station`, `handheld`, `manual`) |

**Two partial unique indexes carry the rules a service check cannot.** `uq_workplace_bindings_open_wp`
and `uq_workplace_bindings_open_worker` (both `WHERE released_at IS NULL`) mean a table has at most
one person on it and a person stands at one table at most — two stations binding in the same second
cannot both win. `uq_stage_events_unit_stage_pass` (`WHERE stage IN ('welded', 'soldered')`) means a
pack is welded once and soldered once per rework pass: the same label scanned twice at a station is
refused by the schema, which is the race no «already scanned?» SELECT can see. Test results and
reprints are not in the predicate — a pack may be tested again, and a label may be printed again.

**The serial is `battery_unit_serial_seq` plus a Luhn digit.** Nine digits of running number, one
check digit, ten characters (`ck_battery_units_serial`, `uq_battery_units_serial`). The sequence is
created by the migration (`START 1 MAXVALUE 999999999 NO CYCLE`) and the model declares no server
default for `serial`: the application mints it, because the check digit is part of the value. A
sequence that wrapped would hand out a number already on a pack, so it refuses instead.

**Defect fields belong to a defect.** `ck_battery_units_defect_fields` allows a reason and a stage
only while the pack is `defect` or `scrapped`; `ck_stage_events_defect_fields` only on a
`tested_defect` event. A pack that comes back out of rework keeps its history in `stage_events` and
loses the fields on its own row.

**Foreign keys that decide what a delete means.** `fk_battery_units_battery` and
`fk_stage_events_unit` are RESTRICT: a card with scanned packs, or a pack with scans, cannot be
deleted — the card is taken out of production instead, and the scans are the payroll record of
somebody's day. Workers and workplaces are SET NULL on events and units: a person archived and
deleted, or a table taken off the floor, leaves the scan standing with nobody attributed.

**Repair-then-constrain, for a floor somebody started by hand** (invariant 10). The five tables are
new, but the plan was readable before the deploy, and `check_migration_repairs.py` stage `[20/61]`
builds the shapes a psql session would have left:

- `production_settings`: every row but `id = 1` is deleted (named in the log) before the singleton
  CHECK, a `current_battery_id` naming no card is emptied before the foreign key, and row 1 is
  seeded with `ON CONFLICT DO NOTHING`.
- `workplaces`: an unknown `station_kind` becomes NULL; a `code` the slug CHECK would refuse is
  transliterated (the table `f3b8d2c6a917` froze), lowercased, stripped to `[0-9a-z_]`, cut to 16
  and de-duplicated with a numeric suffix — «стіл_1» becomes `stil_1`, and of `t1_2` / `T1_2` the
  already-legal one keeps its code. A table is never deleted by the repair, and its label keeps
  what the person typed — a label over 80 characters is cut to 80 only after the whole text is
  printed to the log.
- `battery_units`: serials of one to nine digits are zero-padded rather than renumbered (they are
  written on packs). A serial that is not digits, whose last digit is not the Luhn digit of the
  other nine (every station refuses it, so the pack could never be scanned), or that a lower id
  already holds, is re-minted from the sequence with its old text in the log and a reprint asked
  for. The sequence is `setval`'d past the highest running number that stays, so the first pack
  the station mints cannot collide with a hand-made one. An `order_id` or `created_by_id` naming
  nothing is emptied (both are SET NULL). An unknown stage becomes `assembled`, the pass is
  clamped into 1-9, and a pack carrying defect fields is moved to `defect` rather than losing them.
- **One shape is refused, not repaired:** a pack whose `battery_id` is NULL or names no card. The
  card cannot be guessed and the pack cannot be dropped, so the migration stops with every such
  pack named, nothing applied, and the fix left to a person (point it at its card, or delete a
  row that is no pack). The harness rehearses the refusal and the deploy after it in `[21/61]`.
- Each adopted table gets the `id` the rest relies on: a primary key on `id` (a NULL or repeated
  id renumbered past the highest first, counted in the log) and a sequence default set past the
  ids typed in by hand, so the application's first INSERT cannot land on one.

`workplace_bindings` and `stage_events` are created plainly: they are only ever written by the
application, and a hand-made copy of either would be a psql session writing scans, which nothing in
the plan asked anybody to do.

**Rights and label, seeded.** `view_production` and `manage_production` are new rights, not a
split, so they are seeded in two arms and no more — the four builtin codes that run the floor while
the row is still `is_builtin`, and every post base bundle holding `access_control_panel` or both
`submit_reports` and `view_all_logs`. There is no per-person arm: nobody can have held half of a
right that did not exist (see `docs/auth.md`). `label_kinds` gains `unit_qr` «Етикетка виробу» at
position 5 on the `spec` printer — the 58x40 roll — even if it is switched off. On a plant without
one: an active printer before an inactive one, among them the one carrying the highest-placed label
kind, then the lowest id (`UNIT_QR_PRINTER_PICK`). A plant with no printers gets no row and the log
says so; the registry's `BUILTIN_LABEL_KINDS` carries the same entry.

**`payroll_settings.piece_bonus_enabled` (false) and `piece_bonus_threshold` (105, within 100-200
by `ck_payroll_settings_bonus_threshold`).** Off by default: a bonus paid from a count nobody has
reconciled against the floor is a payroll dispute waiting for a date. `piece_bonus_enabled` was
dropped by `f6b3d8a2c917` («ПР-4», 07.11.2026), read by nothing; the threshold became «Премія від».

**The downgrade is a rehearsal step, not a rollback plan.** It drops the five tables and the
sequence, removes the two columns, the `unit_qr` row, and both rights from every bundle and from
both personal arrays. Every scan dies with the tables, so on a plant that has started scanning
going back means going forward with a fix; the downgrade exists so the chain can be walked both
ways in CI and in the staging rehearsal (`staging_migrate.py`).

## The instructions (`c6e2a8d4f175`)

Batch З, item З-11 (И-4 until 11.09.2026). A knowledge base read at the bench: a markdown text
filed under a post, an article, or both, with photographs, videos and 3D models hung on it.

| Table | One row is |
|---|---|
| `instructions` | one text: `title` (1-160, `ck_instructions_title_not_blank`), `body_md`, `kind` (`process` / `safety` / `quality` / `equipment`, `ck_instructions_kind`), `spec_code` and/or `battery_id`, `display_order`, `is_published` (false until somebody publishes it) |
| `instruction_media` | one attached file: `kind` (`photo` / `video` / `model3d`), `content` bytea, `content_type`, `filename`, `bytes` (1 to 52 428 800, `ck_instruction_media_bytes`), `sha256`, an optional `thumb`, `display_order` |

**Filed somewhere, or not at all.** `ck_instructions_scope` wants `spec_code` or `battery_id`.
Both keys are SET NULL (`fk_instructions_spec` also `ON UPDATE CASCADE`, so renaming a post's code
follows through). With the CHECK on top, deleting the only post or card an instruction is filed
under is refused: SET NULL would leave a row the CHECK forbids. Refile the instruction, or delete
it, first. The two indexes, `(spec_code, display_order)` and `(battery_id, display_order)`, are the
two ways a person looks for an instruction.

**What a row holds depends on its kind.** A photo is WebP with a 512 px WebP `thumb`, re-encoded by
the catalogue's photo pipeline. A video is the uploaded bytes as they came, after ffprobe has
decoded them and found a codec a phone plays (in an MKV/WebM file only VP8, VP9 or AV1, since it is
served as `video/webm`), and its `thumb` is a WebP poster frame or NULL. A
model is a GLB stored gzipped, as the catalogue stores one; it has no `thumb`, and `bytes` and
`sha256` describe the unzipped file. `instruction_media.instruction_id` is CASCADE: an instruction
deleted takes its files with it.

**Repair-then-constrain, for an instructions table somebody started by hand** (invariant 10).
`instruction_media` is created plainly, because its rows are files the upload route decoded.
`instructions` is adopted, and `check_migration_repairs.py` stage `[22/61]` plants a table with no
key, TEXT columns and no `is_published`:

- the `id` is made whole as in `a3f7d1c5e982`, and missing columns are added with their defaults.
  `is_published` defaults to false, so nothing typed in by hand reaches the shop floor unread;
- an empty or unknown `kind` becomes `process`, and a `spec_code` or `battery_id` that names nothing
  is emptied. Each one is named in the deploy log;
- a blank title is repaired, not deleted. It becomes the body's first non-empty line with the
  markdown marks stripped, cut to 160, or «Інструкція №<id>» when the body is empty too;
- a row that still names no post and no card is the one shape that cannot be repaired. It is
  deleted, and first its title and whole body are written to the action journal as an
  «Інструкції» line from «Система (міграція)», which `KEEP_FOREVER_SQL` keeps forever, and to the
  deploy log. The alternative, refusing the deploy the way `a3f7d1c5e982` refuses a pack with no
  card, would stop the plant on a shift morning over a text that can be kept word for word.

The downgrade drops both tables. The journal lines stay.

## The table PIN (`workers.station_pin_*`, `e7b3c9d5a216`)

Batch З, item З-5b. A person takes a station with a payroll number and 4-6 digits, for the day the
phone is in a locker. Two nullable columns on `workers`:

| Column | Holds |
|---|---|
| `station_pin_hash` VARCHAR(128) | the bcrypt hash of the digits (`core/passwords.py`), never the digits |
| `station_pin_set_at` timestamptz | when they were last set, by the person or by HR |

**Both or neither** — `ck_workers_station_pin_pair`: `(station_pin_hash IS NULL) = (station_pin_set_at
IS NULL)`, message «Пароль для входу за столом збережено неповно. Задайте пароль заново у картці
працівника.». The screens read the date as the answer to «is there a PIN at all», so a date with no
hash would promise a PIN nobody can use, and a hash with no date would be a PIN no screen admits to.
`services/station_pin.set_pin` writes both in one statement and clears both in one statement.

**Repair-then-constrain, for two columns somebody added by hand** (invariant 10). Two nullable
columns are the easiest thing in the plan to add from psql, so both are adopted, and
`check_migration_repairs.py` stage `[23/61]` plants them as TEXT and a naive TIMESTAMP with four rows:

- a hash that is not a bcrypt string is cleared first. The login checks nothing else, so it never
  worked, and a hand-made value is most likely the digits themselves, which must not stay in the
  table. The deploy log names the row by id and payroll number, never by its value;
- the hash is narrowed to VARCHAR(128), and the date made timestamptz — a naive time is read as
  Kyiv's;
- a date with no hash is cleared (the plan's `SET station_pin_set_at = NULL WHERE station_pin_hash IS
  NULL`);
- a hash with no date keeps the hash and is stamped with the deploy's time: the digits still work,
  and a missing timestamp is no reason to lock a person out of a table;
- only then the CHECK.

The downgrade drops the CHECK and both columns, and every PIN with them; the people stay
(`[61/61]` checks both). The `worker_sessions` rows a PIN opened are ordinary sessions and expire on
their own. How the digits are used — the login, the rank ladder on the dossier's set, the journal —
is `docs/auth.md`, «The table PIN».

## A Drive pause that lasts N days (`export_settings.skip_upload_until`, `f2a8c4e6b391`)

Batch К, item К-N1 (owner, 11.09.2026). The reports could be kept off the Drive one day at a time;
the plant wants several days in one press. `skip_upload_date` stays the first day and the new
`skip_upload_until DATE NULL` is the last, inclusive — a closed range, and «skip today» is both set
to today. Backups never read this row, so nothing here can pause them.

**`ck_export_settings_skip_range`**: `skip_upload_until IS NULL OR (skip_upload_date IS NOT NULL AND
skip_upload_until >= skip_upload_date)`, message «Кінець паузи не може бути раніше за її початок».
An end with a start of NULL is refused too: a range with no first day matches nothing, and a
screen that showed it would promise a pause the export never applies.

**Repair-then-constrain** (invariant 10), for a column somebody may have added from the plan:

- the column is added only where missing; a hand-made column of another type is read value by value
  — ISO or «dd.mm.yyyy» survive, anything else is cleared with a log line;
- an end with no start is cleared: nothing ever read the column, so that pause never kept a file off
  the Drive, and inventing a first day would start a pause nobody pressed;
- the plan's repair, `skip_upload_until = skip_upload_date`, for a start with no end **and for an end
  before its start**; a valid longer range typed by hand is left alone rather than overwritten;
- only then the CHECK.

`check_migration_repairs.py` stage `[24/61]` plants the column as TEXT holding «08.09.2026» against a
start of 10.09.2026 and asserts the end becomes the start; the other cases are in
`tests/test_k_schema.py`. The downgrade drops the CHECK and the column (`[61/61]`); a pause running
at that moment shrinks to its first day, which `skip_upload_date` still holds.

## How long the plant remembers (`retention_windows`, `b9d4e2a7c813`)

**The rule since «Ш-5» (owner, 16.10.2026 ≈ 12:25): a window per kind of record, «назавжди» a
value, chosen by rank 5 and up.** «Ш-1» had removed the business purges that morning («нічого не
видаляється»); Ш-5 gives them back as a choice that includes «never», and his answer of ≈ 12:30 makes
«назавжди» the business default — nothing business is deleted after the deploy until somebody
chooses a window. Only what was ever purged has a kind (his answer of ≈ 12:50): the non-cosmetic
action journal, print logs, scans (`stage_events`), day exports, payouts, stock movements, persons
and the label bin have no window, so no setting anywhere can shorten them.

The kinds are a registry in code (`services/retention_windows.RETENTION_KINDS`), each with its label,
explanation, group, floor, ceiling, default, and ONE predicate its count and its purge share:

| Kind | What goes | Group | Bounds | Default |
|---|---|---|---|---|
| `exported_shifts` | exported shifts by `Shift.date`, with their `work_logs`, `attendances` and (by CASCADE) `attendance_audit`; drafts and closed shifts never; `material_transactions.shift_id` SET NULL | business | 30–3650 | назавжди |
| `attendance_history` | `attendance_history` by `created_at` | business | 30–3650 | назавжди |
| `worker_journal` | `worker_journal` by `created_at` | business | 30–3650 | назавжди |
| `cosmetic_journal` | `admin_action_logs` with `keep_forever = false` («Профіль», «Паролі», «Фото») by `timestamp` | business | 7–3650 | назавжди |
| `sessions` | revoked or expired `worker_sessions` unused for the window (`core.sessions.prunable`) | technical | 7–365 | 30 |
| `absent_devices` | `station_devices` absent for the window with no printer card (`device_admin.forgettable`) | technical | 7–365 | 30 |

The table holds the choices, not the kinds: `kind VARCHAR(32)` PRIMARY KEY, `days INTEGER NULL`
(**NULL = назавжди**), `changed_at TIMESTAMPTZ NOT NULL DEFAULT now()`, `changed_by_id` →
`workers.id` ON DELETE SET NULL (NULL is «з міграції»). **No row is the kind's default; a row is
somebody's choice**, a change back to the default included. One CHECK, `ck_retention_windows_days`
«`days IS NULL OR days BETWEEN 1 AND 3650`», message «Вікно зберігання — від 1 до 3650 днів або
назавжди»; the per-kind floors are the registry's and the service refuses by kind
(«„{label}“ — від {floor} до {ceiling} днів або назавжди»). No CHECK on `kind`: a row of a kind the
registry does not know is ignored and named in the log; a row below its kind's floor (written
straight into the table) is read at the floor.

- **The migration changes nothing the plant runs on.** It carries
  `retention_settings.session_history_days` into a `sessions` row and writes `absent_devices` = 30
  (the constant `device_admin.DEVICE_FORGET_DAYS`), both `changed_by_id` NULL; the business kinds get
  no row. A database with no `retention_settings` seeds `sessions` = 30. Then it **drops
  `retention_settings`** with its three columns unread since Ш-1 and its five CHECKs.
- **Repair-then-constrain** for a `retention_windows` started by hand: a row with no kind (or one
  longer than 32 characters) goes; a kind held twice keeps the first row (compared trimmed, before the
  trim); a `days` that is not a whole number or lies outside 1–3650 is **emptied to NULL**, never
  clamped — the direction nothing is lost in is «назавжди»; a business kind's row is emptied too (the
  code never read the table before, so nobody chose that window on the site); the two technical rows
  take the values the code ran on whatever the hand table said; an author naming nobody is emptied; a
  key on another column is replaced; then NOT NULL, the key, the foreign key and the CHECK. Each
  emptied value is named in the deploy log. `check_migration_repairs.py` stage `[50/61]` plants a text
  window, a word, a zero, a business window, a twin, a row with no kind, an author who does not exist
  and a SERIAL key; `tests/test_sh_schema.py` runs `apply` / `revert` over the same shapes.
- **The downgrade** recreates `retention_settings` exactly as `a4c6e8f1d257` made it, with
  `session_history_days` from the `sessions` row (clamped into 7–365; «назавжди» becomes 365, the
  longest the old card allowed; 30 with no row) and the business columns 60 / 60 / 30 (unread one
  release back, as since Ш-1), and names every other choice before it drops `retention_windows`.
- **The night job** is 03:10 «Очищення за вікнами зберігання»
  (`services/retention_job.apply_retention_windows`): for each kind in registry order, «назавжди» is
  skipped without a query and a window runs the kind's purge in its own transaction; a failing kind
  is logged by name, the others still run, and the job re-raises at the end for `job_guard`. When any
  business kind removed anything, ONE line goes into the action journal under «Система»: «Нічне
  очищення за вікнами зберігання: 12 експортованих змін до 17.08.2026 (з явкою і виробітком), …».
  The technical kinds log only. The 03:00 reminder about unexported days is not a window
  (`UNEXPORTED_REMINDER_DAYS` = 60, a constant).
- **The routes** (`api/routers/director.py`), all behind `RequireRank(5, …)`, not a right:
  `GET /director/retention-windows` (every kind with its window, who and when, and `tonight` — what
  the next run would remove), `GET /director/retention-windows/preview?kind=&days=` (a window not yet
  saved; `RateLimit("retention_preview", 60, 600)`), `PUT /director/retention-windows`
  `{changes: [{kind, days}]}` (every change checked before the first write; one journal line per save
  under «Система», «Зберігання даних: «…» назавжди → 60 днів; «Історія сеансів» 30 → 90 днів»;
  `RateLimit("retention_settings", 30, 600)`). The old `/director/retention-settings` pair is gone: a
  bundle of the morning calling it gets a 404 and its own error sentence.

`tests/test_retention_windows.py`, `tests/test_sh_schema.py`, `tests/test_scheduler_jobs.py`.

`retention_settings` (`a4c6e8f1d257`, «К-N5», 11.09.2026 — dropped by `b9d4e2a7c813`) held four
windows in one row, seeded from the code's constants and env `SHIFT_RETENTION_DAYS`, with a floor
CHECK per column and a singleton CHECK; its repair is still rehearsed by `check_migration_repairs.py`
stage `[25/61]` on the real chain, because every older database passes through it.

## What is never deleted (Ш, 16.10.2026)

The owner, 16.10.2026: «журнал на сайте полный, абсолютно полный; ничего не удаляется; вся
информация за всё время». The windows above are the one deliberate way a business row leaves (a
choice somebody makes on the card, journaled); everything else follows three rules, by what the row
is. «Ш-3» applied them site by site with no migration; the columns two sites needed came with
«Ш-6» (`f3a8c6d2e914`, below).

- **History** — something that happened (a mark, an output line of a handed-in shift, a scan, a
  payout, a print, a journal line, a pass through the door in `door_events` since «ХК-6»). Never deleted: a correction writes a new row or a status and the
  journal names who and why.
- **A draft** its author has not handed in (an output line before the shift is submitted, a mark
  before the sheet is locked) may be removed by that author, as before (fork f).
- **A dictionary row** (a battery card, a cell, a defect reason, an instruction, a role, a printer,
  catalogue media, an order file, a plant break in `work_breaks`) is retired (`is_active` / `is_retired`) while history names it, and
  deleted only when nothing does. A RESTRICT key refuses by itself; a name kept as text (no key) is
  refused by the service with «Є записи історії з … : виведіть … замість видалення».
- **A truck's waybill scan** («ЗВ-16», `c3e8f1a6b924`) is history: «Прибрати» marks it
  (`voided_at`, `voided_by_name`, `void_reason`) and it stays listed, struck through, and still
  opens; the `DELETE` of «ЗВ-6» answers 405.

**A person** is archived, never deleted: `DELETE /admin/worker/{id}` defaults to `mode=archive`,
`mode=delete` answers 422 «Людей не видаляють — архівуйте з причиною. Архівна картка зберігає всю
історію людини», and the hard-delete branch (which cascaded `print_logs`, `worker_photos`, badges and
the open promotion row) left `admin_archive.py`. A duplicate registration is archived with
`archive_reason = 'duplicate'` (since «Ш-6»; NULL before it) and the journal line «Архівовано як
дубль реєстрації» — see the table under «Why somebody left». `delete_workers` stays in the enum and the seeded bundles and opens nothing.

| Site | Kind | What it does now |
|---|---|---|
| `admin_archive.remove_worker` | person | archive only; `mode=delete` → 422 |
| `director_attendance.reset_worker_attendance` / `reset_day_attendance` | history | **done («Ш-6»):** the day's marks are copied with their `attendance_audit` lines (JSONB) into `voided_attendances` first, then deleted from the live table as before (tombstone, journal line kept); the `attendance_history` line names the marks («скинув явку — було: …») |
| `payments.void_payout` | history | **done («Ш-6»):** a status — `payouts.voided_at` / `voided_by_id` / `voided_by_name` and `paid_days.voided_at` stamped together; the receipt stays listed «Скасовано: {ПІБ}, {дата}», its days return to the debt and can be paid again (`uq_paid_days_worker_date_live`); a second void answers 409 «Виплату вже скасовано: …» |
| `foreman_service.remove_work_log`, `clear_attendance` | draft | refused on a handed-in shift by `assert_can_edit_shift` («Зміну вже здано — зміни неможливі»; a supervisor walks past `closed`, nobody past `exported`) — unchanged |
| `foreman_service._delete_rows_the_payload_left_out`, `_replace_shift_output` (the submit replayed) | draft → history | on a draft, the whole book as before; on a handed-in shift (`exported`, or `closed` with `submitted_at` for a non-supervisor) a replay may add rows but a removal answers 409 «Зміну вже здано — виправлення робить керівник зміни»; an identical replay keeps the rows and their ids |
| `director_batteries.delete_battery_config` | dictionary | RESTRICT from `battery_units`, `erased_labels`, `production_order_items`; refused by the service while `work_logs.battery_name` names the card (repair: «В архів») |
| `director_cells.delete_cell` | dictionary | refused while a card is built on it, `fk_battery_configs_cell` RESTRICT — unchanged |
| `defect_service.delete_reason` | dictionary | refused while `work_logs`, `battery_units` or `stage_events` name it as text (repair: «Вивести») |
| `instruction_service.delete_instruction` | dictionary | nothing history-side references it; its files go with it — unchanged |
| `catalog_media_service.remove` | dictionary | nothing references a picture or a model — unchanged |
| `photo_service.delete_worker_photo` | dictionary | the person's current photo; no print keeps a photo — unchanged |
| `role_service.delete_role` | dictionary | refused while a person or a post holds it, RESTRICT — unchanged |
| `printer_admin_service.delete_printer` | dictionary | refused while a label kind points at it; refused by the service while `label_runs.printer_code` names it (repair: switch it off) |
| `order_service.delete_file` | dictionary | allowed only while the order is in work — unchanged |
| `production_service` «Стерти назавжди» (П-8) | label bin | stays: the tombstone in `erased_labels` is the record (Ш-4) |

Nothing is owed: the `duplicate` literal and both status sites came with «Ш-6».

`tests/test_worker_archive.py`, `tests/test_worker_removal.py`, `tests/test_history_rule.py`,
`tests/test_battery_label_config.py`, `tests/test_voided_history.py`.

## What the director voids is kept (`voided_attendances`, the payout void, `f3a8c6d2e914`)

«Ш-6», 16.10.2026 — the migration bundle «Ш-3» owed. All additive.

- **`voided_attendances`** — where «Скинути явку» (one person, `reason = 'reset_worker'`) and
  «Скинути явку всім за день» (`'reset_day'`) put the marks they remove. Every column of
  `attendances` except `id`, same name and type, no foreign key but `worker_id` → workers SET NULL
  (`shift_id` stays a plain integer — the shift may leave by a window later); plus `id` SERIAL,
  `original_id` (the live row's id), `work_date` (from the shift), `shift_foreman_name` (copied),
  `audit` JSONB NOT NULL DEFAULT `'[]'` (the row's `attendance_audit` lines, oldest first, frozen as
  a list of objects — the live ones cascade with the delete), `voided_at`, `voided_by_id` → workers
  SET NULL, `voided_by_name`, `reason` VARCHAR(16) with `ck_voided_attendances_reason`; indexes
  `ix_voided_attendances_worker_date (worker_id, work_date)` and `ix_voided_attendances_voided_at`.
  Both resets copy with one INSERT … SELECT and delete after, in one transaction. **A column added to
  `attendances` must be added here too** — `tests/test_voided_history.py` compares the two column
  sets and fails until it is. Read by nothing yet: the dossier's «Журнал» line names the removed
  marks (the first five, «та ще N»), and the table is for a future screen or a script.
  The live table is deliberately untouched: a `voided_at` there would have made
  `uq_attendances_shift_worker` partial, rewritten three ON CONFLICT writers and put a filter into
  fourteen readers of the payroll path.
- **The payout void is a status.** `payouts.voided_at` TIMESTAMPTZ NULL, `voided_by_id` → workers
  SET NULL, `voided_by_name` VARCHAR(120) NULL; `paid_days.voided_at` TIMESTAMPTZ NULL, stamped with
  the payout's. The constraint `uq_paid_days_worker_date` is replaced by the partial unique index
  **`uq_paid_days_worker_date_live` ON `paid_days (worker_id, work_date) WHERE voided_at IS NULL`**
  (message «Цей день уже оплачено — оновіть сторінку»); `pay_days` targets it with `index_elements` +
  `index_where`. The two readers (`_paid_by_date`, `period_grid`) read live lines only, so «a day
  worked with no live receipt line» is still the whole definition of an unsettled day (a debt only on or after «Виплати ведуться з», «БХ-5»); `worker_payments`
  carries each day's `voided_receipts` (payout, hours, amount, `voided_at`, `voided_by_name`).
- **`ck_workers_archive_reason`** admits `'duplicate'` (message «Причина архівації — «звільнено», «не
  пройшов стажування» або «дубль реєстрації»»); archived rows with a NULL reason whose latest
  `archive` line in `worker_journal` starts «Архівовано як дубль реєстрації» are backfilled.
- **Repair-then-constrain.** A hand-made `voided_attendances` gets every missing column; a TEXT
  `audit` that is not JSON is emptied to `[]` and named, a JSON value that is not a list becomes a
  one-item list; NOT NULL columns are filled (flags and hours as the payroll merge reads a NULL; a
  date from the shift, else the void; an unknown reason as `reset_worker`, named); then the keys,
  the CHECK, the indexes. A TEXT `voided_at` on `payouts` / `paid_days` is read as the instant it
  spells, a word as a void at the deploy (named); the days then follow their payout. Two live lines
  for one day keep the first and void the later (named). A hand-made index of the canonical
  definition is adopted. An archive reason the CHECK does not know is named and left: the CHECK is
  created NOT VALID and validated only when no such row remains. `check_migration_repairs.py` stage
  `[51/61]` plants a voided table with a text audit (not JSON, not a list, no reason), a text
  `payouts.voided_at` (a date, a word, nothing), the CHECK already holding `'duplicate'` and a
  duplicate stored as NULL; `tests/test_sh_schema.py` runs `apply` / `revert` over the same shapes.
- **The downgrade is the one place the rule yields**, and says so in the log: `voided_attendances`
  is dropped with its rows, a voided receipt is deleted with its days (one release back a voided
  receipt does not exist, and keeping it would make its days look paid), the constraint returns,
  the five columns go, `'duplicate'` becomes NULL and the two-word CHECK is restored.
- **The newcomer rule** (no schema): `employment_dates.unarchive_started` and `not_yet_started` read
  `archive_reason IS NULL` — a pre-registered card archived with a reason is never released by its
  date and lists in «Архів», not «Штат». `remove_worker` on such a card whose `starts_on` is still
  ahead takes the reason (`duplicate` / `dismissed`) and journals «Архівовано як дубль реєстрації (до
  дати виходу)» instead of 409; every other archived card keeps the 409.

## Salary rates as a list (`pay_rates`, `pay_rate_amounts`, `worker_pay_rates`, `c5e8a2f4d716`)

Batch «Щ» (the owner, 16.10.2026: «Ставки зарплати почему сейчас на сайте нельзя добавлять или
удалять»). The pair of integers on `payroll_settings` and the flag `specializations.is_high_rate`
became rows; one migration after `f3a8c6d2e914`, its own 06:30 window.

- **`pay_rates`** — the dictionary: `label_uk` VARCHAR(60) with `uq_pay_rates_label` on
  `lower(label_uk)` over every row (a retired name comes back through «Повернути», never as a
  second row), `created_at` / `created_by_id` (SET NULL) / `created_by_name`, `retired_at` /
  `retired_by_*`. Retired, never deleted: days were priced by it. `services/pay_rates.py` refuses
  to retire a rate a post points at («На цій ставці N посад: … — спершу переведіть їх на іншу») or
  the default («Ця ставка типова — спершу зробіть типовою іншу»).
- **`pay_rate_amounts`** — a rate's amount from a date: `rate_id` (RESTRICT), `amount`
  NUMERIC(10,2) with `ck_pay_rate_amounts_amount` (> 0), `valid_from` DATE,
  `uq_pay_rate_amounts_from (rate_id, valid_from)`, `set_at` / `set_by_*`. The amount on a day is
  the row with the greatest `valid_from` not after it, or the earliest row when the day precedes
  them all. A row that has not started may be replaced or withdrawn; a started one is history
  (409 «Сума з {дата} уже діяла — задайте нову з іншої дати»).
- **`worker_pay_rates`** — one person's own amount from a date: `worker_id` (CASCADE — persons are
  archive-only since «Ш-3»), `amount` NUMERIC(10,2) NULL with `ck_worker_pay_rates_amount`
  (`amount IS NULL OR amount > 0`; NULL is the entry «за посадою» that ends a personal rate),
  `valid_from`, `note` VARCHAR(200), `set_at` / `set_by_*`, `uq_worker_pay_rates_from`.
- **`specializations.pay_rate_id`** NOT NULL, `fk_specializations_pay_rate_id` RESTRICT, indexed;
  `is_high_rate` is dropped. The ORM column carries a SQL default — the singleton's default rate —
  so a row written without a rate is born on it; raw SQL names the rate.
- **`payroll_settings.default_pay_rate_id`** NOT NULL (RESTRICT): what prices a day whose post is
  unknown, legacy or empty and the pooled deleted rows. `rate_high` / `rate_low` and
  `ck_payroll_settings_rate_high` / `_low` are dropped; the piece-bonus columns stay.
- **What a receipt freezes.** `paid_days.rate_amount` NUMERIC(10,2) / `rate_label` VARCHAR(60)
  (NULL on every line paid before «Щ»; «вручну» for the one-off amount); `payouts.rate_high` /
  `rate_low` nullable, `ck_payouts_rates` = both NULL or both > 0; a new receipt writes NULL there.
  `salary_report_runs.rate_high` / `rate_low` nullable, `pricing_note` VARCHAR (the stamp's
  sentence); `high_rate_codes` kept for old rows, '' on new ones.
- **The seed.** «Висока» = the singleton's `rate_high`, «Звичайна» = its `rate_low`, both
  `valid_from = 2026-10-16`; a post flagged high → «Висока», every other → «Звичайна»; the default
  «Звичайна». No receipt and no workbook row moves.
- **Repair-then-constrain.** A missing singleton row is created at 180/150 (named); a hand-made
  `pay_rates` / `pay_rate_amounts` / `worker_pay_rates` gets every missing column, a nameless rate
  becomes «Ставка N», a case twin with no amounts goes and one with amounts is renamed with its
  id, an amount row that is empty, non-positive or orphaned is removed (each named).
  `check_migration_repairs.py` stage `[52/61]` plants the office's pair at 205/165, a hand-started
  `pay_rates` («висока», «ВИСОКА», a nameless row), a high-flagged post that is retired, an old
  receipt and an old workbook row, then reads every link, the default, the dropped columns, the
  untouched receipts (counts and sums equal) and five refusals; `tests/test_sh_schema.py` holds the
  constraint names and their sentences.
- **The downgrade is lossy and says so in the log**: the pair comes back from the amounts in force
  today of «Висока» and «Звичайна» (whole hryvnia, half up), `is_high_rate` = «the post's rate is
  «Висока»» (a post on a third rate comes back LOW), a receipt with the NULL pair takes the highest
  and lowest amount of its lines, a workbook row the restored pair; every personal rate and every
  third rate is dropped and counted.

## The door's portal mirror (`hik_persons`, `hik_settings`, `d7c3a9e5f182`)

«ХК-1», 17.10.2026. The staff mirrored into the Hik-Connect for Teams portal that opens the plant's
door (`docs/hik-connect.md`; the reconciler is `services/hik_sync.py`).
- `hik_persons` — one row per person the ERP knows in the portal: `hik_person_id` (the
  platform's own id, the row's identity — the API may not let the caller set the code;
  `uq_hik_persons_person_id`), `hik_code` (the portal's «Идентификатор», `E%07d` of `workers.id`
  for a person the ERP or the Excel bridge made, `Prs…` for one linked by hand, whatever the
  platform generated, or NULL when the portal keeps none; `uq_hik_persons_code` — Postgres lets
  many NULLs by), `worker_id` (NULL for a stranger; `uq_hik_persons_worker`,
  `fk_hik_persons_worker` with no cascade — people are never deleted), `status` in seven states
  (`ck_hik_persons_status`), what was last written (the name as «Прізвище Ім'я», the photo
  version, the level), how the door was taken away (`revoked_via`: `validity`, `department` or
  `level`, `ck_hik_persons_revoked_via` — the restore undoes that way) and the retry ladder.
  Index on `status`.
- `hik_settings` — one row (`ck_hik_settings_singleton`), NOT seeded: a missing row reads as the
  switch off. `archive_department_id` / `archive_department_name` name the department without
  access an archived person is moved to when the portal has no effective period (the level sits
  on the root department, so a person's own unassign takes nothing away).
- **No repair**: both tables are new. `check_migration_repairs.py` stage `[53/61]` goes down over
  the empty tables, up, plants one row in every state (one without a code) and the switch on,
  proves seven refusals and that a second NULL code is legal, and goes down (the log counts the
  records and the ones with access, and says the switch was on) and up again.
- **The downgrade drops both tables.** The portal keeps its own copy of every person; one release
  back the portal is run by hand, as before the batch.

## The door's events, the days, the breaks (`door_events`, `presence_days`, `work_breaks`, `f4b7d2e9a516`)

«ХК-6» / «ХК-7», 18.10.2026, chained after `a4c7e2f9b318` (the trainee stage). What the terminal saw, the day computed
from it, and the plant's breaks the day subtracts (`docs/hik-connect.md`, «Прохідна»).

- **`door_events`**: one row per pass, never deleted.
  - **Columns.**
    - `source` (`ck_door_events_source`: `webhook`, `poll`, `import`, `manual`);
    - `external_id` (the portal's id, else a computed `sha1:` / `raw:` key);
    - `occurred_at timestamptz`;
    - `hik_person_id`;
    - `worker_id` (NULL for a stranger; `fk_door_events_worker`, no cascade);
    - `device_id`, `device_name`;
    - `direction` (`ck_door_events_direction`: `in`, `out`, `unknown`);
    - `event_code`, `verify_mode`;
    - `parsed` (false for a record kept but not understood);
    - `payload` JSONB (`ck_door_events_payload_size`: at most 4 KB as text, images stripped
      before).
  - **Indexes.**
    - `uq_door_events_source_external`: unique on (`source`, `external_id`), partial where the key
      is present. The `ON CONFLICT DO NOTHING` target.
    - `ix_door_events_worker_occurred`: on (`worker_id`, `occurred_at`). A day's reads filter in
      that order (invariant 20).
    - `ix_door_events_occurred`.
    - `ix_door_events_unlinked`: on `hik_person_id`, where `worker_id IS NULL`. The relink and
      «Невідомі особи» read it.
- **`presence_days`**: one row per (person, Kyiv day), `uq_presence_days_worker_day`, the upsert
  target of the recompute.
  - **Columns.**
    - `id`;
    - `worker_id` (`fk_presence_days_worker`);
    - `first_in`, `last_out`;
    - `events_count`;
    - `span_minutes`, `break_minutes`, `net_minutes`;
    - `status` (`ck_presence_days_status`: `at_work`, `closed`, `no_exit`).
  - **Index.** `ix_presence_days_day`.
  - **Derived.** Rewritten by a recompute (a target, invariant 7) from `door_events` and the
    breaks in force that day. It is never the source of anything.
- **`work_breaks`**: a dictionary of dated rows.
  - **Columns and checks.**
    - `name` (40);
    - `starts`, `ends` (`ck_work_breaks_span`: the end after the start);
    - `days_mask` (Mon = 1 … Sun = 64; `ck_work_breaks_days`: 1–127);
    - `deducted`;
    - `valid_from`, `retired_on` (`ck_work_breaks_retired`: not before `valid_from`).
  - **Seed.** Six breaks, 70 minutes a day, from 2026-08-29 (the day the announcements
    started), so imported history is computed with its breaks.
  - **Retired, never deleted.** Past days were computed with these rows.
- **`hik_settings.events_since`**: where the poll's watermark starts, NULL by default.
- **No repair.** All three tables are new, and the column is nullable.
  - **The harness stage.** `check_migration_repairs.py` stage `[55/61]` goes down and up. It
    plants a matched event, a stranger from an import, an unparsed record, a day and a retired
    break beside a new one.
    It proves each check refuses (a second identical `(source, external_id)` too, while two NULL
    keys are legal). It goes down, with the log counting the events, the strangers, the days and
    the breaks, and up again.
  - **The downgrade drops the three tables and the column.** The portal keeps its own events.

## What kind of payroll run, and for whom (`salary_report_runs.kind` / `worker_id`, `b3e8d1f4a627`)

«Ж-6», 22.10.2026, chained after `f4b7d2e9a516` (the door's events); amended in place on
23.10.2026 while unshipped (the «Р-23» precedent) after the review found the first version's
discriminator was a SET NULL key. One person's pay sheet
(`GET /director/export/salary/worker/{id}`, `docs/shifts-and-exports.md`) writes a
`salary_report_runs` row like the workbook does; these columns say which kind of run it was and
whose sheet.

- **`salary_report_runs.kind`** VARCHAR(16) NOT NULL DEFAULT 'workbook',
  `ck_salary_report_runs_kind` IN ('workbook', 'person') with its line in `CONSTRAINT_MESSAGES`.
  The pay sheet writes 'person'; the workbook takes the default. **`list_salary_runs` reads
  `kind = 'workbook'` only**, so the run list in «Оплати» stays the payroll's — never
  `worker_id IS NULL`, which a deleted person's sheets also are.
- **`salary_report_runs.worker_id`** INTEGER NULL, `fk_salary_report_runs_worker_id` →
  `workers.id` ON DELETE SET NULL. The run happened and keeps having happened after the card is
  gone — the pattern of `generated_by_id` beside it. A SET NULL key refuses nothing, so it needs
  no `CONSTRAINT_MESSAGES` entry (`tests/test_schema_contract.py`).
- **`ix_salary_report_runs_worker_id`**: one person's runs.
- **Repair, then constrain.** `kind` arrives 'workbook' on every row, then a row whose
  `pricing_note` starts with a person sheet's own sentence («Відомість за період для …») is
  marked 'person' (`starts_with`, no pattern characters), then the CHECK. On the plant that is
  none; after a downgrade it is every person sheet, so the round trip keeps the kind. The log
  counts them.
  - **The harness stage.** `check_migration_repairs.py` stage `[56/61]` goes down over the
    workbook runs alone (the log counts 0), up (a third kind refused, every run 'workbook'),
    plants two person runs and deletes one of the two people (his run stays 'person', its person
    NULL, off the workbook list), goes down with the log counting both person sheets, and up
    again — both read back as 'person' from their notes, the log counting 2.
  - **The downgrade drops the index, the key, the CHECK and both columns**, and keeps the rows: a
    person sheet's `pricing_note` reads «Відомість за період для {ПІБ}: …», so one release back
    the run still says whose it was, and the upgrade reads the kind back from it.

## Which roster lists a person sees (`worker_ui_settings.show_present` / `show_absent`, `b5d7f9a2c368`)

Batch К, item К-N11, the persistence half (owner, 11.09.2026). F3 gave the roster's «присутні» /
«відсутні» / both choice a control; this gives it a home on the account rather than in the
browser, because a shared tablet's `localStorage` would be the last foreman's choice (question 14).
Two columns of the shape every column in this table has, `BOOLEAN NOT NULL DEFAULT true` — no row,
or the default, is both lists shown.

- **No named constraint, so no CONSTRAINT_MESSAGES line.** A NOT NULL boolean refuses nothing a
  person can send; the migration's docstring says so, so the next reader does not go looking.
- **Repair-then-constrain** for two switches added by hand: each column added where missing; a
  non-boolean one read as a boolean where it is one (true/false, t/f, 1/0, «так»/«ні») and emptied
  where it is not; an empty switch becomes TRUE — «nobody said», not «hide this list» — while a
  deliberate FALSE stays; then NOT NULL and the default. `check_migration_repairs.py` stage
  `[26/61]` plants a TEXT column holding «ні» and an unreadable word, and a NULL beside a deliberate
  false, on the two settings rows stage `[9/61]` left behind.
- The downgrade drops both columns (`[61/61]`); the tint preference beside them stays.

## One announcement read slower than the rest (`announcement_slots.tempo`, `c7e9b1d3f479`)

Batch К, item К-N12 (owner, 11.09.2026). How fast the synthesiser reads was one number for the
whole plant (`audio_settings.speech_tempo`); the safety notice and the lunch call are not the same
reading-speed decision. `tempo INTEGER NULL` is this slot's own speed in percent, and NULL is «як
загальний» — the row follows the plant-wide knob and keeps following it when that knob moves.

**`ck_announcement_slots_tempo`**: `tempo IS NULL OR (tempo >= 60 AND tempo <= 110)`, message
«Темп мовлення цього оголошення — від 60 до 110 %, або порожньо (як загальний)». The bounds are
`ck_audio_settings_speech_tempo`'s, for the same reasons; the shape is `gain`'s exactly — a
nullable per-slot override of a plant-wide knob rather than a value copied down into every row.

- **The deploy changes no sound.** Every existing row arrives with `tempo` NULL, so
  `effective_tempo` reads what it read yesterday and no `audio_hash` moves. What changes after it
  is only which rows a move of the global slider re-voices: the ones that never asked for a tempo
  of their own (question 15a).
- **Repair-then-constrain** for a column added from the plan: it is added only where missing; a
  hand-made column of another type is read as a whole number where it is one and emptied where it
  is not (an unreadable tempo is «як загальний», which is what the row was already doing); a number
  outside 60–110 is clamped into the range rather than emptied, the way `d7a3f9c2e815` clamped a
  hand-typed 150 on the global knob — the direction was somebody's decision and only the distance
  is the rule's — and each clamp is named in the deploy log with the value it had; then the CHECK.
  `check_migration_repairs.py` stage `[27/61]` plants the column as TEXT holding 150, «повільно»,
  30 and 90 across four slots; `tests/test_k_schema.py` runs the repair itself over the same shapes.
- The downgrade drops the CHECK and the column (`[61/61]`); one release back every announcement is
  read at the plant-wide tempo again, which is what all of them were read at before.

## Why somebody left, and how a trial ended (`workers.archive_reason`, `trainee_promotions.outcome`, `d8f1a3c5e580`)

Batch К, item К-N16 (owner, 11.09.2026) — **the one non-additive migration in the batch**: it drops
and rewrites `ck_trainee_promotions_resolved`, a rule the plant is already running on, so its
downgrade is rehearsed rather than assumed.

| Column | Values | CHECK | Message |
|---|---|---|---|
| `workers.archive_reason` VARCHAR(32) NULL | `dismissed`, `internship_failed`, `duplicate` («Ш-6») | `ck_workers_archive_reason` | «Причина архівації — «звільнено», «не пройшов стажування» або «дубль реєстрації»» |
| — | a reason belongs to an archived person | `ck_workers_archive_reason_archived` | «Причину архівації вказують лише для архівованого працівника» |
| `trainee_promotions.outcome` VARCHAR(16) NULL | `promoted`, `failed` | `ck_trainee_promotions_outcome` | «Невідомий результат стажування» |

- **Derived status, stored reason.** What a screen shows («Працює» / «Не пройшов стажування» /
  «Звільнений») is computed from `archived_at` and `archive_reason` by one rule on each side
  (`core/worker_status.py`, `lib/workerStatus.ts`), so the database never stores a sentence and two
  writers cannot disagree about one. NULL on everybody archived before this column existed: the
  plant knows they left and not why, which is the truth rather than a guess.
- **A duplicate registration («Ш-3», 16.10.2026; stored since «Ш-6»).** The archive door takes
  the reason «Дубль реєстрації» (`duplicate`). Until `f3a8c6d2e914` this CHECK did not admit it, so
  the row was stored with `archive_reason = NULL` and read «Звільнений»; that migration added the
  literal and backfilled those rows from their journal line «Архівовано як дубль реєстрації». The
  status now reads «Дубль реєстрації».
- **`ck_trainee_promotions_resolved`, rewritten.** `c4d8b1f7a293` demanded `resolved_at` +
  `chosen_spec` + `resolved_by_name` of every closed row; a failed trial ends in no post, so the
  rule now reads: resolved rows carry `resolved_at` + `resolved_by_name` + (`outcome = 'failed'` OR
  `chosen_spec IS NOT NULL`), and an open row carries none of them and no outcome either — a
  question nobody has answered cannot already have a result. The sentence was reworded to match:
  «Стажування закривають разом: хто, коли і результат; посаду вказують, якщо стажера підвищено».
- **`outcome = 'failed'` means «not promoted», not «the trial was failed».** Archiving anybody —
  from the dossier, for any reason — closes their open trial row, and the rule above allows a closed
  row exactly one shape when there is no post to name. So a person the plant simply parted with
  leaves a row marked `failed` behind them. Why somebody left is read from `workers.archive_reason`
  and never from this column: counting «скільки людей не пройшло стажування» off `outcome` would
  count every archived trainee, dismissals included.
- **Repair-then-constrain** (invariant 10), all of it before the four constraints: a reason or an
  outcome typed in Ukrainian («звільнено», «не пройшов стажування») is read as the code it means and
  a word neither column knows is cleared with a log line; a reason on somebody who is not archived
  is cleared, because the other repair — archiving that person — is a decision nobody pressed; the
  plan's repair `outcome = 'promoted' WHERE resolved_at IS NOT NULL` runs where the outcome is
  empty, since every trial closed before today was closed by somebody choosing a post (a `failed`
  typed in by hand is left alone); an outcome on a row that is still open is cleared; and a closed
  row that still cannot satisfy the rewritten rule — no name on it, or promoted with no post — is
  **reopened**, so the question goes back onto the tablet, or deleted where that person already has
  an open question, because the partial unique index allows exactly one.
  `check_migration_repairs.py` stage `[28/61]` plants both columns as TEXT with the words above;
  the reopen path cannot be planted there (the old constraint still stands one revision below and
  would refuse the row), so it is `tests/test_k_schema.py` that runs it — and the downgrade that
  runs it for real.
- **The downgrade** puts `c4d8b1f7a293`'s rule back word for word, which it can only do after
  reopening the failed trials: below this revision a closed row must name a post and a failed one
  names none. That is the honest way down — one release back the plant has no word for a failed
  trial, so the question is open again while the person stays archived. Stage `[61/61]` plants a
  failed trial beside a person who already has an open question, so the delete-instead-of-reopen
  branch is rehearsed too.

### The storage did not change; the screen did (К-N16b, 12.09.2026)

The owner, the same evening: «не должны в архив попадать; отдельная колонка, отдельный фильтр, в
отдельном всём». Nothing above was rewritten for it — no migration, no new column, no third state
— because `archived_at` **plus** a reason is exactly the pair that takes somebody off the
attendance, off the tablets, out of the QR login and off the shop-floor board. Nine raw
`archived_at IS NULL` predicates, the `token_version` bump and `revoke_all` in
`admin_archive.archive()`, and `get_current_user`'s own refusal all read that pair; a third state
would mean editing every one of them, and each edit is a place somebody could go on signing in
after a trial ended.

What changed is who reads which list:

- `list_archived_workers` excludes `archive_reason = 'internship_failed'`, and
  `list_failed_trainees` is its mirror. Both go through one private helper, so the rule about
  future hires (`not_yet_started`) cannot drift between them.
- `GET /admin/workers/failed-trainees` answers the second list. Restore and delete stay the
  routes they already were — the data says which restore this is, so `restore_worker` branches on
  the stored reason rather than taking a mode: for a failed trainee it also clears
  `internship_ended_on` and **leaves `internship_started_on` alone**, which is what makes the next
  question fall five qualifying days after the previous trial instead of restarting the count.
- The word «архів» is not written about these people anywhere a person can read it: not in the
  tablet's dialog, not in HR's, not in the journal line `_fail_promotion` writes, not on the card,
  and not in the payments grid — where they do still appear, because the plant goes on paying for
  days already worked, and the mark there reads «Не пройшов стажування».
- Who may give that answer: rank ≥ 4 («Груп лідер» and above; rank ≥ `FOREMAN_RANK` from
  12.09.2026 until «Р-17» on 20.09.2026), decided in `may_end_a_trial` in the service rather than
  at either route, so the tablet door (`SUBMIT_REPORTS`) and the office door (`REGISTER_WORKERS`)
  cannot disagree. Who is asked unprompted is narrower — rank 4–5 with `SUBMIT_REPORTS`
  (`asked_about_trials`) — and `GET /foreman/check-session` ships both, so the tablet opens the
  dialog and the panel draws the button only where the server would take the answer.

`outcome = 'failed'` still means «not promoted» and is still not a count of failed trials — that
reading is `workers.archive_reason`, and it is now also what decides which of the two lists a
person is in.

## Who wants to hear what (`worker_notification_prefs`, `e9a2b4d6f691`)

Batch К, item К-N17 (owner, 11.09.2026). Being sent a notification was a matter of rights and
nothing else: `core/notification_kinds.py` names the Permission each kind is offered to, and
everybody holding it got every kind. A foreman who wanted the shift notices but not the draft
reminders had no way to say so, so the loud kinds got muted at the phone and the important ones
went quiet beside them.

One row per person, keyed by `worker_id` and cascading with the card:

| Column | Meaning |
|---|---|
| `mode` | `'all'`, `'important'` (the routine kinds stop, the important ones do not) or `'off'` |
| `muted_kinds` | `TEXT[]`, the codes this person turned off one by one, on top of `mode` |
| `updated_at` | when they last changed it |

**`ck_worker_notification_prefs_mode`**: `mode IN ('all', 'important', 'off')`, message «Режим
сповіщень — «усі», «лише важливі» або «вимкнено»». `muted_kinds` carries no CHECK on purpose: a
kind code is a catalogue entry in `core/notification_kinds.py`, and a code retired next year must
not make somebody's existing row unwritable. The never-mutable set (2FA, a password change, the
answer to your own request, a shift closed for you) is enforced where the preference is written and
read, because that is a rule about what a kind IS rather than about the shape of a row.

- **No row means «all» and nothing muted**, the same shape `worker_ui_settings` uses. Every account
  has no row the day this lands, so the deploy changes not one message.
- **Repair-then-constrain** (invariant 10), all of it before the key and the CHECK: a three-column
  table is easy to start by hand from the plan, so a hand-made one is adopted — a row naming a card
  that is gone, or nobody at all, is deleted before the foreign key can refuse the whole deploy; a
  second row for the same person is deleted, keeping the one saved last, because without a primary
  key psql takes any number of them and the service reads one; a `mode` typed as the words a person
  here says («усі», «лише важливі», «вимкнено») is read as the code it means and an empty or
  unreadable one becomes `'all'`, which is what that account was already getting, with a log line
  naming it; `muted_kinds` arrives as a list however it was written — a real array, a
  comma-separated string, or nothing at all, which becomes the empty list. `check_migration_repairs.py`
  stage `[29/61]` plants all five shapes; `tests/test_k_schema.py` runs the repair itself.
- **The downgrade** drops the table, and with it every mute (`[61/61]`): one release back everybody
  hears everything they are eligible for again, which is where this plant was before today. That is
  louder, never quieter — nothing about a rollback may silence a message somebody needs.

## Seeing the site as somebody else (`view_as_other`, `f1b3c5e7a802`)

Batch К, item К-N15 (owner, 11.09.2026, question 18a) — **a seed, not a schema change**: no column,
no table, no constraint. What it writes is rows of `role_permissions`, which is data a director
edits from «Системні ролі», so what this migration has to get right is what it does *not* touch.

`Permission.VIEW_AS_OTHER` («Дивиться сайт очима іншого») is appended to the enum, last, because
`PERMISSION_ORDER` is declaration order and that order is the column order of the rights matrix —
a right inserted in the middle moves every column the director already knows. It is seeded to
**`super_admin` and `programmer`, and no other bundle** (owner, the evening of 12.09.2026,
«К-N15b»: «только у программиста и у директора; отключить можно в настройках»). For one day it was
seeded to `programmer` alone on the `DELETE_ACTION_LOGS` precedent, which is about a different
thing: erasing a journal line is a right the journal's own subject may not hold, while wearing a
screen read-only writes nothing — and the director is who gets told «у мене цього не видно».
Seeding him is also the switch-off, since a right nobody holds cannot be unticked by anybody.
`BUILTIN_ROLES` carries it on both bundles too, which is the floor the application falls back to
when `roles` cannot be read. The route it guards ships with the rest of the item; a right whose
route is not built yet guards nothing and hands out nothing, which is the order
`delete_action_logs` shipped in.

- **One arm, by code, and only while `is_builtin`.** A new capability rather than a split, so
  nobody could hold a piece of it yesterday and there is no per-person arm to carry (the reason
  `e3a9f6c1b724` needed two does not arise). A row under a builtin code that is not the image's is
  somebody's own bundle, and this file does not reach into it.
- **`ON CONFLICT DO NOTHING`, and the count in the deploy log.** The row may be there already — a
  re-run, or a director who ticked the right between a deploy and a rollback — and
  `uq_role_permissions_role_perm` must not be what stops the backend from starting. A zero in the
  log is a fact about that database (an empty `roles` table means the plant is on `BUILTIN_ROLES`),
  not a failure.
- **The downgrade** strips the code from `role_permissions` wherever it was ticked, the director's
  own bundles included, and from `granted_permissions` / `revoked_permissions`: one release back the
  enum has no such member, and the registry warns on an unknown code at every refresh.
- **Rank 6 and nothing below it.** The seed plants the code only where the application would let it
  sit: `role_service.TOP_TIER_ONLY_PERMISSIONS` refuses the tick on a bundle under rank 6 and
  `admin_rights.set_worker_permission` refuses it on a person under rank 6 — grants only, so taking
  the key away is never blocked. A row seeded lower would be one nobody could use, and the two
  bounds `view_as_service` re-asks at use time (the actor still at rank 6, the target holding no
  right the actor lacks) are written up in `docs/auth.md`.
- `check_migration_repairs.py` stage `[30/61]` plants the three shapes the seed must leave exactly
  as found — the right already ticked onto a bundle of the director's own, one person granted it by
  hand and one refused it — and checks the deploy log counted **2** builtin bundles reached;
  `[61/61]` proves all three lose the code on the way back down;
  `tests/test_k_schema.py` holds the migration's strings against the enum, runs the arm twice for
  the conflict path, and runs it against rows somebody has un-builtined.

### Ranks follow the post (`c7e3a1d9b620`)

Data only — no DDL, so no `CONSTRAINT_MESSAGES` line and no new table. It exists because of the
owner's decision of 12.09.2026 («Груп лідер» one step above «Бригадир», with a brigadier's whole
set of rights) and because of what the plant census of 14.09.2026 found when that decision was
written against real rows.

**The census is why the file looks like this.** The only live wearer of the builtin «Бригадир» was
the group leader herself; both senior welders and solderers already wore their own post's base, so
the «seniors off the foreman bundle» arm the 12.09 design was built around would have moved
**nobody** and was dropped. `post_12` — «Груп лідер»'s own base — stood at rank 0 with two rights
and **no wearers**, so raising it and stopping there would have delivered nothing either: the
decision is only delivered by moving the person onto the row that was raised. And the head of HR
carried the post `group_leader` while wearing the bundle `hr`, which is the dictionary telling the
plant she is a group leader.

Three steps, each idempotent, each printing its own count:

1. **The post's base is raised, never lowered.** `rank` is set to 4 only `WHERE rank < 4`, the two
   flags are OR-ed up to «Бригадир»'s (`long_session` above all — without it the phone is answered
   with no permission list at all and the password login dies), and the rights are copied
   `ON CONFLICT DO NOTHING` **from the live `sub_admin` row**, so what a director ticked onto
   «Бригадир» travels with it and a right ticked onto the post by hand survives. Nothing is
   deleted. Existing wearers of the base have their `token_version` bumped only when the rank or a
   flag actually moved, so a second run signs nobody out. When the dictionary row is missing, is
   pointed at a builtin bundle, or names a base that is not `post_{id}`, steps 1 and 3 are skipped
   with a printed refusal: cutting a base out of nothing is a security decision no migration makes.
2. **The post `hr_manager` («HR-менеджер») is seeded**, cloned from `hr` the way `b6e4d9a2c751`
   cloned «Керівник зміни» — dictionary row `ON CONFLICT (code) DO NOTHING`, un-retire repair,
   `post_{id}` clone carrying HR's rank, flags and nine rights, `default_role_code` repointed at
   it. Then the relabel, by a two-column key and nothing wider: a live worker whose post is
   `group_leader` **and** whose bundle is `hr`. `system_role` is untouched — she stays on the
   builtin «HR-Менеджер», which is the row the owner opens in «Системні ролі» — and no token is
   bumped, because a post label is not a right.
3. **The group leader is seated on the base that was raised**, by the `b6e4d9a2c751` chair move:
   `system_role`, `token_version + 1`, `role_notice_from = 'sub_admin'`, `role_notice_at = NOW()`,
   one `admin_action_logs` row per person. One deliberate subtraction from that idiom: the two
   personal arrays are **not** wiped. Owner decision 26 keeps the control panel a per-person tick
   and «К-N6» was built to carry such a tick across a post change, so a deploy may not take by
   force what a click is designed to preserve. The token is bumped even though she keeps every
   right, because `RoleChangeNotice` reads `/auth/role-notice` once per page load with
   `staleTime: Infinity` — without a new cookie she would never be told.

Three things it deliberately does not write, and the reasons are the same ones every other
migration in this tree gives: `worker_journal` (the dossier history of what a **human** did to a
person), `worker_sessions.revoked_at` (the token bump already locks every cookie, and a revocation
reason would have to be invented), and `'Права'` as an `action_type` — no such type exists, bundle
changes write `'Ролі'` and post changes `'Посади'`.

**Two live behaviours change with rank 4, and both are the price of the decision rather than a
defect.** `trainee_policy` refuses a tablet promotion onto a post whose base outranks «Працівник»,
so «Груп лідер» stops being a promotion target; and rank 4 does not clear rank 4, so the head of HR
can no longer open the group leader's card, edit that post's «Права посади», or register a hire
onto it — only «Керівник зміни» (5) and the top tier can. `docs/auth.md` states both.

**The downgrade is a rehearsal step, not a rollback plan**, and it says so: the people it moved
come back by the compound mark (`system_role` = the base **and** `role_notice_from` = `sub_admin`),
so a hire registered onto the post since the deploy stays where the plant put him; the copied
rights are stripped only when nobody live still wears the base, and only «Бригадир»'s set **minus**
«Працівник»'s floor, so a rollback never leaves the post barer than it found it; the rank and the
two flags stay, because this file never stored what they were; and a right the post held before the
deploy that «Бригадир» also holds cannot be told from a copied one and goes with them.

`check_migration_repairs.py` stage `[33/61]` is the rehearsal: it runs this migration's own
downgrade first (`main()` reaches `head` twice before the stage, so the fixture cannot assume rank
0), plants a base a director left at rank 2 with `export_salary` ticked onto it and five people
around it, upgrades, reads every count, then takes it down over a base whose one remaining wearer
has stepped off. `tests/test_ranks_follow_the_post.py` drives both halves over a savepoint for the
shapes the harness cannot hold at once — a rank set to 5 by hand, a flag already true, a
`default_role_code` repointed at a builtin bundle — and pins the two constants against
`BUILTIN_ROLES`, so the day the shipped foreman set moves, that file fails rather than the plant.

## Station printers and their agents (`d4f8b2c6e910`)

Batch «М», item М-3. The owner, on 17.09.2026, in capitals: the assembly printer hanging off the
**server's** USB is a terrible idea — it belongs on the PC of the people who print. That withdraws
З-9's cable across the shop floor and its server-side udev line, and it needs the schema to be able
to say two things it could not say before: **which machine a printer is attached to**, and **which
table a printer belongs to**. Four objects, one migration, no data moved.

**`printers.transport`** is the fork. `usb` is the three machines in the server room, reached by
opening a device node in this process, exactly as before; `agent` is a printer standing on a
station PC that dials out for its jobs and is never touched by this server's filesystem. It ships
`NOT NULL DEFAULT 'usb'`, so every row that exists on the plant answers «as it always was» without
anybody typing anything. `device_fallback` keeps its meaning for `usb` and is **ignored** for
`agent` — the device is chosen by the station's own udev rule, and `printer_admin_service` refuses
an edit to that column on an agent printer rather than letting the panel write a path nothing
reads.

**`print_agents`** is the station PC itself — one row per printer until `c6e2a9d4f871` («С-2»,
27.09.2026) turned the link round; see «Every device on a station PC» below — and it is a credential table, so
the shapes it refuses matter more than the ones it holds. The key is 32 random bytes; only
`sha256(key)` is stored, in `key_hash`, and the reason it is a plain hash rather than bcrypt is
written in the model: a 256-bit random secret has nothing to slow an attacker down *for* — bcrypt
is for the secrets people choose. **A NULL `key_hash` is a state, not a gap**: the panel creates
the row when it mints an enrolment code, and until an agent trades that code for a key the row
means «registered in the panel, waiting for an agent» — which is the card the panel draws and the
refusal `queue_unit_labels` gives. `ck_print_agents_enrolled_pair` makes that state honest by
tying `key_hash` and `enrolled_at` together in both directions, and
`ck_print_agents_revoked_pair` does the same for `revoked_at` and the name of whoever revoked it:
an agent taken off the plant always says who took it off. Re-enrolment after a revoke reuses the
row — the history of it is the «Принтери» journal, not a second row — which is what
`uq_print_agents_printer` enforced until «С-2» dropped it with `printer_id`.

**`workplaces.printer_id`** is `ON DELETE SET NULL` and nullable on purpose, because NULL already
means something the plant does today: no printer of its own, so the labels come off the plant-wide
`printer_for_kind('unit_qr')`. Several tables may point at one machine (two assembly benches with
the Godex between them), so it is N:1 by construction and no unique index guards it.

**`label_runs`** is the audit row nothing wrote before. `PrintLog` means staff badges and keeps
meaning that; a run of unit labels or a reprinted table sticker left no trace at all, so the
question «who printed 300 labels at three in the morning» had no answer. One row per **run**, never
per label: `requested`, `printed` (NULL for a `usb` run — the server's own printers never
acknowledge anything, and a number nobody measured is not written down), the `unprinted` serials an
agent run did not confirm, and the actor. `ck_label_runs_printed` is written as
`printed IS NULL OR printed BETWEEN 0 AND requested` so the NULL keeps passing; the 200-per-run
ceiling is in the CHECK as well as in the route, because a run of 300 that silently costs 600
labels is the case the cap exists for.

**The repairs, and why each direction is the one it is.** Every table here is new, so the repair
half is about the shapes a person types by hand from a plan — which is what the harness plants:

- An unreadable `transport` is **read as `usb`**, one printed line per row naming the machine and
  the word, then the CHECK. A word this release has never heard of must not be what stops a deploy
  at half past six; the director reads the log and puts the right one back from the panel.
- An agent row whose `key_hash` is the empty string **goes back to «waiting»** (`key_hash` and
  `enrolled_at` both NULL) rather than failing the length rule. That row can never be enrolled as
  it stands, and «waiting» is a state the panel has a button for.
- A real 64-character hash with no date beside it **gets the date**, never the reverse. The working
  key is not thrown away to satisfy a constraint, and the stamp is
  `COALESCE(registered_at, now())` because in the adoption path the defaults have not been filled
  in yet when the repair runs.
- A revocation with nobody's name on it **is completed**, with `«Невідомо (до міграції)»`. Filling
  the name is the only direction this table may repair in: un-revoking would put an agent back on
  the plant that somebody took off it.
- Orphans go: an agent on a printer that is not there, a second agent for one printer (the later
  `id` loses), a `workplaces.printer_id` pointing at nothing. Each is named in the log by id or by
  the code on the table's sticker before it is removed.
- An adopted `print_agents` typed by hand has **no primary key and no sequence**, so
  `_ensure_id_sequence` gives it both and sets the sequence past the highest id already there. The
  defect this closes would otherwise have surfaced at the first «Додати принтер столу», long after
  the deploy that caused it.

The ordering is the one invariant 10 exists for, and it bites here: the column loop adds and
loosens the shape, **then** `_repair_agents` runs, **then** the defaults are filled and the
`SET NOT NULL`s and CHECKs go on. A `SET NOT NULL` on `printer_id` before the repair would fail on
exactly the rows the repair exists to delete.

`check_migration_repairs.py` stage `[36/61]` is the rehearsal, and it sits **before** the final
downgrade stage rather than after it: `[61/61]` ends below this revision, so a stage numbered after
it would be reading a database that no longer has these tables. It takes the site down to
`c7e3a1d9b620`, plants four printers of its own (one carrying `transport = 'lan'`), a keyless
all-TEXT `print_agents` with the five shapes above, and two tables — one pointing at a printer that
is not there, one pointing at a real one — then upgrades and reads every count, every refusal and
every line of the log. `verify_station_printers_downgrade` runs first in the final block and proves
the two tables and the two columns are gone while the four machines outlive the rollback.

**The downgrade is a rehearsal step, not a rollback plan**, and it says so: the key hashes die with
`print_agents`, so after a rollback and a redeploy **every agent enrols again** from a fresh code
in the panel. That is a two-minute job per station and it is the honest cost; nothing in this file
pretends a key can be brought back.

## What is wrong with the printer (`printers.last_condition`, `f2c6a4e8b1d3`)

Batch «О», item О-7 — what replaces batch «Н». On the evening of 18.09.2026 the owner withdrew the
Zebra transition — «пока что проектируемся систему только под то, что имеем» — and the same evening
the bench answered the question that batch had existed to solve. `~S,CHECK`, written to
`/dev/godex_spec` opened `O_RDWR | O_NONBLOCK`, comes back as two digits: `00` is ready, `04` is the
head cover open **and** the roll pulled (one code for both — the printer cannot tell them apart, and
neither can we, so one sentence names both repairs), `01` is busy, and nothing at all comes back
when the interface will not talk. One read in 135 over 170 seconds came back empty, which is «no
change» and never a state. The machines the plant already owns do have a state channel, and these
two columns are where it is kept.

**`last_condition` is one literal, never a set of flags** — `ready`, `attention`, `busy`,
`unknown` — picked by a fixed precedence from whatever a read returned, in the order a person
repairs them in. `NULL` is not a fifth literal: it means «never read», which is a different fact
from `unknown` («asked, no answer»), and that is why the column is nullable rather than defaulted.

**`last_condition_at` is not optional detail.** A state with no timestamp is a claim about now that
nobody can check, so `ck_printers_condition_pair` ties the two together in both directions: both, or
neither. The card can print «стан на 14:32:07» because the row always answers when.

**The rule the column serves, and the one it must never break:** a state may refuse a job *before*
any byte is written; it may never resolve one that was. The ack stays the agent's own completed
write, and `label_runs.printed` never comes from a status read.

**`ck_label_runs_source` gains `tablet`.** Until this release only unit-label runs and the browser
sticker wrote a `label_runs` row, so the table could size one label kind out of five; the staff
badge, `battery_small`, `box` and `battery_spec` start writing rows in the same commit, and the
foreman's wall tablet is a fourth source beside the station, the phone and the panel. The set is
widened, never narrowed, so no row that already exists can fail the new CHECK.

**Adoption.** Both columns are repaired before the CHECKs go on: a literal this release has never
heard of is cleared, with the printer named in the log, and a half-filled pair — a state with no
time, or a time with no state — is cleared too, because half of that fact is no fact. A hand-typed
`source` nobody can read becomes `panel`, the value that claims the least: somebody pressed a button
somewhere in the office.

`check_migration_repairs.py` stage `[37/61]` is the rehearsal, and it sits **before** the final
downgrade stage rather than after it. In that final block `verify_printer_condition_downgrade` runs
second, under `verify_table_access_downgrade` — newest link first.

**The downgrade is a rehearsal step, not a rollback plan.** It drops the two columns, printing every
state it is about to lose, and narrows `ck_label_runs_source` back to three values — so the rows
this release wrote from a tablet become `station`: of the three, the wall tablet is the one that
stands on the shop floor, and the run's `printer_code` and `workplace_id` still say where the paper
came out. The distinction between a tablet and a station is lost, and that is the price of the
rollback, said out loud rather than discovered afterwards.

## Who may sit at which table (`workplaces.allowed_posts`, `b5d9a2c7e134`)

Batch «О», item «О-4». A table is open to everybody, and a foreman narrows one when he wants to: only welders at this bench, only solderers at that one, or a list of posts he picks himself. He does it while the shift is running, from the panel or from his phone, and `workplaces.allowed_posts` is where the answer lives — a `VARCHAR[]` of post codes, `NULL` for «anyone».

**`station_kind` is untouched by this release.** It stays what it has always been: a settable field of the row, the table's place in the flow, set and changed by a foreman. It is never derived from who is standing there, and there is no `universal` literal — «universal» is not a kind, it is a table whose restriction is empty, which is every table until somebody narrows one.

- **An array, no foreign key, no CHECK** — the `specializations.trainee_next_posts` shape. A post the dictionary retires later still shows its Ukrainian label on the card and still refuses outsiders, because «only welders work here» stays a true statement about that bench until a person changes it; a FK with `ON DELETE` would quietly re-open the table the morning HR tidied the dictionary. A code is checked against the dictionary in the panel, at the moment a human types it and can answer for it (`UNKNOWN_POST`, and the retired post's own refusal reused word for word).
- **`NULL` and `{}` mean the same thing, so only one of them is stored.** The migration normalises `{}` to `NULL`, and so does every write. Two spellings of «anyone» is one too many for a column three screens read.
- **The backfill is `NULL` on every row, and that is a decision.** `bind_worker` read no post before this release, so no table on the plant refuses anybody. Welding tables narrowed to welders would manufacture, on the morning of the deploy, a refusal that could not happen the evening before — at benches where the plant's own tests bind a welder to a soldering table on purpose. Restrictions are set by hand, one table at a time, by the person who knows the bench. `[МІГРАЦІЯ] Столів з обмеженням доступу: {n}` is `0` on a plant that never had the column, and the count plus one line per narrowed bench on a database where somebody added it early.
- **The gate sits in `bind_worker` and nowhere else.** It is the only writer of `WorkplaceBinding`, and both doors — the phone's `/bind` and the table PIN — go through it. It runs **after** the idempotent «you already hold this table» return, so a restriction written while somebody is bound leaves that binding re-enterable rather than trapping their page in a refusal they cannot act on, and **before** the occupancy logic. A trainee whose next posts are undecided passes; one whose next posts intersect the list passes. Management gets no exemption: a foreman who wants to scan at a narrowed table opens it in the panel, one tap.
- **A scan with nobody bound is still written**, credited to nobody, exactly as before. The 23:50 job unbinds the whole plant every night, so refusing an unbound scan would be a 06:00 production stop at benches with no keyboard.

**`ck_workplace_bindings_reason` gains `retired`.** Switching a table off while somebody is bound to it now releases that binding itself, and none of the four existing reasons is true of it: `left` is the worker's own «Звільнити стіл», `moved` is his next table, `displaced` is another worker, `shift_end` is the nightly job. A table retired under a person is the panel's act, and the release says so. The migration repairs any reason it cannot read to `left` first, naming the binding and the word in the log, then drops and recreates the CHECK over all five.

`check_migration_repairs.py` stage `[38/61]` is the rehearsal, and it sits **before** the final downgrade stage rather than after it: `[61/61]` ends below this revision. It takes the site down to `f2c6a4e8b1d3` and plants the three shapes worth rehearsing — a column somebody added by hand against a plan he had read, carrying a default and a NOT NULL this release does not want; an empty list where `NULL` is the only spelling; and a release reason typed in while the old CHECK was off — then upgrades and reads every count, every restriction the log names, and both refusals. `verify_table_access_downgrade` runs first in the final block.

**The downgrade is a rehearsal step, not a rollback plan**, and it says so twice over. It prints every restriction before it drops it, because the column is the only place that list lives and there is no journal row to rebuild it from: after a rollback and a redeploy every table is open again, and whoever narrowed a bench narrows it a second time, from that log. And it re-reads every `retired` release as `left`, because the old CHECK admits nothing else — the distinction between «the table was switched off under me» and «I stood up» is what the rollback costs.

## A printed label is a blank (`battery_units.current_stage`, `erased_labels`, `e4c9a7b2f150`)

Batch «П», items «П-1» and «П-8», in one file because both widen
`ck_battery_units_stage` and a second migration over one constraint is a second
deploy over one column.

**What «зібрано» used to mean.** `create_units` stamped `assembled` at the
moment the label came off the printer, so a sticker in the bin and a pack on a
rack were the same row. The board read thirteen printed stickers as «Зібрано 13»
— which is what the owner saw on 19.09.2026, and what «П-0» could only patch in
words. This revision makes the stage true. A minted serial is now `printed`: the
number exists and nothing is built. The assembly bench gains a scan, written as
`stage_events.stage = 'assembled'`, and **that scan is what moves the unit**.
Every other station refuses a `printed` serial with a sentence naming the one
repair — scan the pack at the assembly bench first, then come back.

`current_stage` therefore carries eight literals in flow order: `printed`,
`assembled`, `welded`, `soldered`, `ready`, `defect`, `scrapped`, `discarded`.
The column's server default moves from `'assembled'` to `'printed'` in the same
statement, because a default that disagrees with the code is a trap for the next
person who inserts a row by hand.

**The backfill folds `assembled` down, and the consequence is stated rather than
hidden.** After this revision `assembled` means «a human scanned a filled
holder», and no row created before it can honestly claim that. A row on its
first pass with no `stage_events` at all is a label and nothing more, so it is
folded to `printed`; a row carrying any event was really built, whatever the
stage string said, and it is left alone. `[МІГРАЦІЯ] Етикеток без жодного
сканування переведено з «зібрано» у «надруковано»` and `[МІГРАЦІЯ] Пакетів зі
скануваннями залишено «зібрано»` are the two numbers to read in the deploy log.
The cost: a real pack assembled before the deploy and never scanned anywhere
reads «Надруковано» and is refused at welding until somebody scans it once at
the assembly bench. That is why this revision goes out on a Saturday morning
with the plant idle, the `a3f7d1c5e982` precedent — it changes what every scan
on the floor means, and the brigadier walks the racks once before the shift.

**The unique index widens instead of gaining a sibling.**
`uq_stage_events_unit_stage_pass` already says «one scan per unit, per stage,
per pass», and assembly is a stage like the other two, so the predicate gains a
literal and the constraint keeps its name, its Ukrainian sentence in
`CONSTRAINT_MESSAGES` and the savepoint backstop in `record_scan` that keys on
that name. A second index would have needed all three duplicated. The repair
before the recreate deletes assembly scans that duplicate an earlier one on the
same unit and pass — the one `DELETE` on `stage_events` any migration in this
repository is allowed, and it is allowed only because no such row can exist on
a plant that had no assembly scan the day before.

**A label thrown away is a stage, not a deleted row.** «П-8» gives the bin the
same shape as the flow: `current_stage = 'discarded'` with `discarded_at` and
`discarded_by_name` beside it, held together by
`ck_battery_units_discarded_fields` — the stage, the date and the name are
present together or absent together, so no row can say «викинуто» without
saying when and by whom. The name is a text copy, the `revoked_by_name` idiom
of «М-3»: a worker card deleted later must not orphan the fact that somebody
threw this paper away. A discarded number is refused at every door —
`record_scan`, `record_test_result`, `reprint_unit` and `mark_defect` all read
the row and answer with the date and the name — and the foreman puts it back
from the panel with one click, because a stage change is reversible and a
`DELETE` is not.

**`erased_labels` is a tombstone, and it is what keeps «надруковано»
honest.** The hard erase deletes the `battery_units` row outright, which is the
only shape under which the bin stops growing; every printed figure in the
product counts those rows, so a bare `DELETE` would silently shrink last
month's «надруковано». The row is therefore copied into `erased_labels` first —
serial, article, the print day, who printed it, who binned it, who erased it,
and how many times it had been reprinted — and the printed reads add the
tombstone back in. The card's total does not move when somebody erases; only
the «стерто» column beside it does. `uq_erased_labels_serial` records the number
rather than reserving it: `nextval` never hands the same serial out twice, and
this index is the audit's own uniqueness, not a lock on the sequence.
`ck_erased_labels_order` pins the three dates in the order the world produced
them — printed, then discarded, then erased — and
`ck_erased_labels_reprints` keeps the reprint count non-negative. The one
`stage_events` exception in the schema lives here: a `reprint` row is a print
fact, not a scan, so it is deleted together with its label; every other event
type makes a label unerasable.

**Erasing is a rank-6 key.** `Permission.ERASE_LABELS` is seeded to
`super_admin` and `programmer` only and joins `TOP_TIER_ONLY_PERMISSIONS`, so a
director cannot tick it onto a foreman's bundle — the «К-N15b» bounds apply
unchanged. The migration prints
`[МІГРАЦІЯ] Вбудованих наборів, що отримали «erase_labels»: 2`; on a plant whose
bundles were edited by hand the number is what to read.

`scripts/check_migration_repairs.py` covers this revision at stage `[39/61]`,
placed before the final downgrade stage the way «М-3» placed its own: the stage
plants the shapes a hand would leave — assembled rows with no events, a
duplicate assembly scan on one pass, a half-written discard — upgrades, asserts
the counts and the refusals, then downgrades and asserts the losses it declared.
The stage sits before `[61/61]` because that last stage ends at the cascade
bottom, and a stage numbered after it would run against a database downgraded
past its own revision.

**The downgrade is a rehearsal step, not a rollback plan.** It refuses to run
while any assembly scan exists unless `ALLOW_LOSSY_DOWNGRADE=1` says out loud
that those scans may be deleted; then it deletes them, folds `printed` and
`discarded` back into `assembled`, drops the two discard columns and the
tombstone table, narrows both CHECKs and the scan index, and restores the old
default. Every one of those steps loses something the upgrade created — the
assembly scans, the reason a label was binned, the record of what was erased —
so the honest order on a plant is `pg_dump` first, downgrade second.

## Posts, their groups, and the sections a bundle opens (`a7d2e9c4b163`)

Batch «Р», items «Р-15», «Р-16» and «Р-20» — one file, because all three land in
one 06:30 window and two of them touch the same two tables.

**Two rights are seeded, both appended to the enum rather than inserted.**
`assign_trade_posts` is what lets a senior assign the posts of his own section
of the floor; until it existed he could assign nobody's, because the route asked
for `register_workers`, which opens the whole plant and which a senior rightly
does not hold. It is deliberately not that right cut smaller: it opens one route
over people already inside `foreman_service.reach_of`, and the service is what
refuses everything else. The seed reaches the builtin `senior`, the three
bundles of rank 5 and above, **and** every post base whose post is one of the
two senior posts — since «Д1» a live senior wears his post's own clone, so the
builtin arm alone would change nothing on the floor.

`manage_printers` is «Принтери» split off `manage_system`, so that a group
leader can be handed the machines without the audit log, the kiosk password and
the retention settings that `manage_system` also opens. It is seeded to every
bundle that already held `manage_system`, to the three top builtins (because
«Керівник зміни» never held `manage_system` and the first arm would pass over
him), and to the group leader's own base — so nobody lost a screen on the
morning of the split.

**`roles.control_panel_sections VARCHAR[] NULL` is how a bundle opens fewer
sections than its rights allow.** The panel's nav is gated one permission per
section, which cannot say «Огляд yes, Якість no» when both read `view_all_logs`.
NULL is the rule that held before the column existed — every section the
bundle's rights already allow — and a list narrows that further. It never
widens: the per-section permission stays the floor, so a value here can take a
section away and can never hand one out. There is no CHECK over the ids: they
are the client's nav, which gains and loses a section with a deploy, and a
constraint over them would turn a frontend rename into a failed migration; an id
the nav does not recognise is skipped, which is the narrowing direction. An
empty array is repaired to NULL first — «жодного розділу» is not something a
director can mean from the screen. The file seeds one bundle, the group
leader's, with `{main, printers, audit}`, and leaves every hand-typed list
exactly as typed.

Two rights leave the group leader's base in the same file, `download_excel` and
`view_warehouse`: a section list can only narrow, so the day export and the
warehouse had to go from the bundle itself or they would still be one URL away.
They are taken off the **bundle**, not off a person — a director who wants
either back ticks it in «Права посади», and a personal override is untouched.

**`post_deletion_requests` is «Видалити посаду» below rank 5.** The post is
named by a text copy and not by a foreign key on purpose: an accepted request
ends with that row gone from `specializations`, and the request is the record of
why — a cascade would erase the answer together with the question. One open
request per post, by the partial unique index `uq_post_deletion_requests_open`,
so two foremen asking twice is one question.

**`specializations.group_code` and `is_group_default` are «Р-20».** Four trade
groups and management. The backfill fills in only what the repository already
knew — the two trades from `core/print_roles.py`, management from the fixed head
of every roster in `services/spec_order.py`, and the two groups whose default
post carries the group's own name. Everything else is left NULL and **counted
out loud**, because inventing a group for «Пакувальник» or «Комірник» is a
decision the head of HR makes on the post card, not one a migration makes at
06:30 on the plant's behalf. `is_group_default` is what the trainee picker falls
back to when somebody answers with a group and no post inside it: one per group,
enforced by the partial unique index `uq_specializations_group_default` rather
than by hope, and only on a post that has a group
(`ck_specializations_group_default_in_a_group`).

The mark follows the dictionary card (`admin_posts._apply_group_edits`): making
a post the default takes the mark off the previous holder in the same save,
retiring the default or moving it to another group takes the mark off it, and
the card refuses the mark on a post with no group, in management or retired —
each change a «Посади» journal line naming both posts. The picker reads the two
columns in `services/trainee_promotions.py`. A post filed under management never
reaches the offer: the bundle rule already keeps a post that hands out authority
off it, and the group says the same thing one step earlier for a management post
cloned from «Працівник». `list_open_promotions` ships `groups` beside `choices`,
each with `default_code` only when that default is itself on this trial's offer —
a default the narrowing took away cannot be the answer. Posts nobody has filed
under a group yet arrive as a last group «Інші посади» with no default, instead
of dropping off an offer somebody narrowed on purpose. `resolve_promotion` takes
`chosen_group`: alone, it ends the trial on the group's default and refuses a
group that has none («У групі «…» немає типової посади — оберіть посаду зі
списку»); beside a post, the post must be one of that group's; a bare post is
still accepted from a tablet that has not reloaded since the deploy.

**The sixth group, `office` «Інше», is «БХ-1»** (`b8d4f2a6c913`, 13.11.2026).
`ck_specializations_group_code` admits six codes; a stray code is first filed
back to NULL and counted (repair, then constrain). `hr_manager` and
`order_manager` move into it and lose any default mark; `accountant` (the post
and a builtin bundle of the same code) and `order_clerk` (a post with its own
`post_{id}` bundle) are inserted beside them next to HR in the drag-order, each
with the plant's default `pay_rate_id`. The group has no default
post, and the card refuses one. The downgrade refuses while anybody wears
`accountant` or `order_clerk`; otherwise it removes them, puts `hr_manager`
back under management, leaves `order_manager` with no group and narrows the
CHECK to five. Who may appoint into the group: `docs/auth.md` «The office posts
and their key». The harness: stage [71/73] first reads at head the bundles the
key was seeded onto, each one right above what [32/73] reads at
`BEFORE_TWO_NORMS` (below this revision); then it goes down to `a9d3f7c2e514`, drops
the CHECK, files one post under a group nobody knows and marks «HR-менеджер»
management's default; up clears the stranger (counted) before the CHECK goes
back on and moves «HR-менеджер» with the mark off (counted); down is refused
while somebody wears «Бухгалтер», then runs once nobody does; up again.

`scripts/check_migration_repairs.py` stage `[40/61]` is the rehearsal, and it
sits **before** the final downgrade stage rather than after it: `[61/61]` ends
below this revision, and a stage numbered after it would run against a database
downgraded past its own. It takes the site down to `e4c9a7b2f150`, adds the
three columns by hand — two of them carrying a default this release does not
want — and plants the four shapes worth rehearsing: an emptied section list, a
group nobody has heard of, a default post standing outside any group, and two
default posts inside one. Then it upgrades, reads every count in the log, both
seeded arms, the three refusals the new constraints owe and the two the requests
table owes. `verify_posts_and_sections_downgrade` runs first in the final block.

**The downgrade is honest about one thing.** Sections, groups and defaults are
values a person typed; dropping the columns drops them, and no rollback can
guess them back — so they are printed row by row before the drop, and a morning
that goes backwards leaves the list in the deploy log that a morning going
forwards again has to retype. The two rights are deleted from
`role_permissions`, which is reversible by re-running the file. The two rights
the group leader lost do **not** come back: taking them was a decision about her
post rather than a schema change, and «Права посади» is where a person undoes
it.

## The floor's extras (`c3f8b1d6e295`)

Batch «Р», the schema half of «Р-18», «Р-19», «Р-24» and «Р-25»: five columns
on five tables, in one file because they land in one 06:30 window and nothing
here depends on anything else here.

- **`workplace_bindings.bound_by_id`** (`fk_workplace_bindings_bound_by`, ON
  DELETE SET NULL) — who put this person at the table, when it was not the
  person. Until «Р-18» the only way onto a table was one's own phone, so a
  worker without one was never bound and every scan at his bench went to
  «нікому не зараховано». The foreman now seats him from the panel, and a
  disputed credit is answered by who did the seating. NULL is the person's own
  scan — every row before this file and every phone binding after it. A deleted
  card takes its name off the seatings it made and leaves the seatings.
- **`production_settings.idle_after_minutes`** (NOT NULL, default 120,
  `ck_production_settings_idle_after` 30..480, 15..480 since «АВ-2»,
  `bb9d82922acd`) — the minutes without a scan
  after which the foremen are told. 120 is the owner's «два часа» of
  20.09.2026. A hand-typed value outside the range is clamped rather than
  reset: somebody who typed 10 meant «soon», and 30 keeps that.
- **`battery_configs.preferred_label_kind`** (`ck_battery_configs_preferred_label_kind`:
  NULL or `battery_small` / `battery_spec`) — which battery sticker the card
  prints by default. NULL is «не задано», and it is what every card carries
  after the deploy: nobody has chosen, and a migration may not choose for them,
  so a default on the column is dropped rather than kept. The print tab
  preselects nothing for a NULL card and asks. The plan's «Авто» (small when the
  spec rows fit) is not built: the small sticker prints name, weight and date
  and none of the rows, so «the rows fit» decides nothing — the rule is the
  owner's question, and NULL keeps its meaning whatever he answers.
- **`worker_ui_settings.seen_changes_at`** — when this person last pressed
  «Прочитано» under «Нововведення». The one nullable column of that table:
  NULL is «never», which shows every entry once.
- **`catalog_media.status`** (NOT NULL, default `confirmed`,
  `ck_catalog_media_status`: `queued`, `processing`, `ready`, `failed`,
  `confirmed`) with **`confirmed_at`** and **`confirmed_by_name`**
  (`ck_catalog_media_confirmed`: the two together, and only on a confirmed row).
  The schema half of the model pipeline of «Р-25» as first drafted. Every row
  already stored is `confirmed` — the plant has been serving each of them — and
  its stamp pair stays NULL: it was confirmed by being uploaded, and a second
  date nobody pressed a button at would be invented. **`status` and
  `ck_catalog_media_status` are dropped again by `b7e3d9a2c614`** (below, «The
  model queue»): «Р-25» as designed keeps a pending model in a table of its own,
  so the column only ever said one word. The stamp pair stays.

`scripts/check_migration_repairs.py` stage `[41/61]` is the rehearsal, and it
sits **before** the final downgrade stage for the reason every stage since
`[36/61]` gives. It takes the site down to `a7d2e9c4b163`, adds the five columns
by hand — the sticker column with a default this release does not want — and
plants a seating by an id nobody holds, a threshold of ten minutes, a sticker
size nobody has heard of, a file with an unreadable state and half a stamp, and
a stamp on a failed job. Then it upgrades and reads every count, the default
that must be gone, the SET NULL of the new key and the refusals each constraint
owes. `verify_floor_extras_downgrade` runs first in the final block.

**The downgrade is honest.** The threshold, the per-card sticker choices, the
seatings' authors and the read-stamps are values a person typed or an act a
person made; each is printed before its column goes. A file still waiting for
its uploader's «Підтвердити» becomes visible to everyone one release back —
that release has no state to hide it with — and the count of such files is
printed too.

## The merge rule (`d9a4c7e2f318`)

Batch «Р», the schema half of «Р-22» (owner #32, 20.09.2026): the rule a day two
foremen marked differently is settled by, moved out of `core/timesheet.py` and
into one row the director edits from «Система» → «Правила злиття явки».

- **`merge_settings`** — the singleton shape `retention_settings` had (dropped by «Ш-5»)
  (`ck_merge_settings_singleton`: `id = 1`).
- **`hours_rule`** (NOT NULL, default `lowest`, `ck_merge_settings_hours_rule`:
  `lowest` or `highest`) — which of two present claims is paid. `lowest` is the
  owner's rule of 18.08.2026 and the seed, so the deploy changes no figure that
  was settled by hours; under it an absence beats any presence, because zero is
  the smallest figure a record can carry. `highest` turns both round: the larger
  claim is paid and any presence beats an absence.
- **`absence_order`** (NOT NULL, `varchar(16)[]`, `ck_merge_settings_absence_order`:
  the four codes `sick`, `vacation`, `personal`, `truancy`, each exactly once) —
  which reason a doubly-absent day carries, most important first. Seeded in the
  owner's order «Лікарняний, Відпустка, Відгул, Прогул». **This half does change
  what a day says:** until the deploy the most recently submitted reason won;
  from it the more important one does, which is what the owner asked for. An
  array rather than four rank columns because the order is the fact — four
  integers would admit two reasons at one rank. A reason the order does not name
  ranks after all four; a missing one reads as `truancy`, as it does everywhere.

Every payer and reporter reads the row once per request through
`services/merge_settings.load_rule` — the 17:40 export, the admin's download,
the payments grid and salary (`worked_days`), the cabinet's month
(`stats_service`) and the live board — and hands it to `consolidate_attendance`,
so no two of them settle one day two ways. A database without the row reads the
default rule, which is the seed. A director's locked mark still stands above the
rule, as it did above the minimum.

`scripts/check_migration_repairs.py` stage `[42/61]` is the rehearsal, before the
final downgrade stage for the reason every stage since `[36/61]` gives. It first
reads the seeded row a fresh chain leaves, then takes the site down to
`c3f8b1d6e295` and plants a table started by hand: TEXT columns, a second row, an
hours rule typed as a Ukrainian word and an order of three that names
«Лікарняний» twice. Then it upgrades and reads each repair's count, the canon's
column types, the four refusals the CHECKs owe and the one reordering they must
let through. `verify_merge_settings_downgrade` runs first in the final block.

**«Р-23», amended in place on 25.09.2026 (unshipped — the К-N15b precedent): who
ran the day's merge.** The same file adds **`day_exports.triggered_by_name`**
(`VARCHAR(120)` NULL): the person who pressed «Фінальне зведення дня», copied at
the press; NULL is the scheduler, and every row older than the column, which
cannot be told apart and is counted out loud («Вивантажень дня без імені того,
хто їх запустив …: N»). Adoption-shaped: a column somebody made by hand as TEXT is
brought to `VARCHAR(120)` keeping the first 120 characters, and says so. The
rehearsal plants exactly that — a TEXT column on one export whose name is 130
characters long — and reads the type, the kept length and both log lines; the
downgrade drops the column after printing how many named rows it loses, and the
final block checks it is gone.

**The downgrade is honest.** It drops the table; one release back the rule is code
again — the lowest figure, and the most recent reason. A rule the director had
changed is printed before the drop.

## The hall plan (`canvas_documents`, `b8e4f1a6c357`)

Batch «О», item «О-5» (the hall constructor, designed 19.09.2026), which pulls
И-6's drawings table forward. Until this file the plant's tables were rows
without a place; the owner kept the hall in «СХЕМА ЗАЛУ НАРЯД.xlsx».

- **`canvas_documents`** — one row per drawing, `doc_key` a slug
  (`uq_canvas_documents_key`, `ck_canvas_documents_key`: `^[a-z][a-z0-9_]{0,31}$`).
  `hall` is seeded empty by the migration; `personnel` («Розподіл персоналу»,
  И-6, 08.10.2026) is the second key, with no migration — its row is created
  by the first save and never by a read (a missing row reads as an empty
  version 0), and its items (`person`, `frame`, `text`, `table`) keep their own
  rules in `canvas_service`'s `personnel` profile. Since «И-6d» (16.10.2026) it
  is «Типовий план», and a day's own plan is a row `personnel_YYYY_MM_DD`
  (20 characters; the CHECK admits no colon or hyphen, so the design's
  `personnel:YYYY-MM-DD` became underscores rather than a migration), created
  by that day's first save; until then the day reads as the default's items at
  version 0. The board gained the kind `workplace` — a table by id with the
  day's rule (`people` ≤ 3 worker ids, `posts` codes, `note` ≤ 120), checked
  against `workplaces`, `workers` and `specializations` on every save; it is
  what `services/day_plan.py` reads at every seat. Since «Я-1» (17.10.2026, no
  schema change) a board `workplace` carries exactly one of `workplace_id` and
  `planned_code` (a table still on paper in the hall; a code twice on one board
  is refused, and it is re-keyed to the row by the hall save or refill that gives the code a row — in the typical plan and every day, versions bumped; a board save never re-keys), and its box is
  copied from the hall item it stands on at every save. A hall `zone` carries
  `posts` (≤ 20 `specializations` codes, deduplicated): the default posts its
  tables take when their card names nobody and no post («Я-4»), unless the card says `open_to_all: true` («Будь-хто (замість зони)», kept only on a card with no people and no posts). Since «Я-3» a `zone` carries `color` (one of eight: graphite, amber, sky, green, sand, lavender, coral, mint), a `wall` and a `room` carry `material` (concrete, brick, partition, glass) and `thickness` (thick, thin), a `door` `swing` (left, right), a `fixture` its `kind` (tunnel, belt, machine, column, cabinet, other); a missing key reads as the first value, so a drawing saved before keeps its meaning.
- **`items`** (JSONB NOT NULL, default `[]`, `ck_canvas_documents_items`: an
  array) — the whole drawing, `{id, kind, x, y, w, h, z, payload}` per item, in
  pixels of the constructor's 40 px grid. One document rather than a row per
  item because the constructor saves the drawing whole. The database promises
  only a list; every rule an item keeps lives in `services/canvas_service.py`,
  the only writer: the kinds (`room`, `zone`, `workplace`, `feeder`, `rack`,
  `fixture`, `wall`, `door`, `window`, `text`), integer coordinates within ±100 000, sizes of at least one
  pixel except on a line, labels up to 60 characters, and a table that is either
  a `workplaces` row by id or a code still on paper (`planned_code`) — never
  both, each row and each code once. Since «Я-19» only the row: a stub is refused
  by the service and by `ck_canvas_documents_hall_no_paper`.
- **`version`** (NOT NULL, default 1, `ck_canvas_documents_version`: ≥ 1) — the
  optimistic lock. A save names the version it was drawn over; an older one is
  a 409 (`code: stale_version`) that names who saved last and when.
- **`updated_by_name`** (`VARCHAR(120)` NULL) — the copied name, like every
  actor column.

A table on the plan points at its `workplaces` row by id inside `payload`: the
row stays the one truth about code, label, kind and who sits there, and the plan
only says where it stands. A table still on paper whose code has since been
given a row elsewhere is linked to it at the next save rather than refused.

**The seed is a button, not a script on the plant.** `scripts/seed_hall_from_xlsx.py`
converts the workbook's two «(2)» sheets on the owner's machine into the
committed `Backend/services/hall_layout.json`. Since «Я-5b» (17.10.2026) it is
140 items: 2 rooms side by side with a 6-cell corridor, 7 coloured zones, 100
tables 2 × 1 cells (56 benches + 44 on paper: the tunnels' operator seats
`u{n}_l` / `u{n}_r` and the rack seats `u_s1…u_s6` among them), 8 feeders, 16
racks and 7 fixtures (tunnels, belts, three unnamed boxes «?»); the codes of
the earlier layout all stay except `u1` / `u2`, which are tunnels now. A cell is
one grid step, 0,5 m. `POST /api/v1/production/hall/seed` («Заповнити з книги залу» on an
empty plan) gives the 56 soldering and welding benches `workplaces` rows,
**switched off** — on no QR sheet, taking no scan — links a code that already
has a row without touching it, and leaves the other 44 tables on paper until
somebody presses «Створити стіл». A plan that is not empty is refused unless
the body says `{replace: true, version}` («Перезаповнити зі схеми заводу»,
«Я-2»): then the drawing is replaced whole at that version, nothing merged.

**The second button turns paper into rows.** `POST /api/v1/production/hall/mint-paper`
(«Створити всі заготовки (N)» beside the fill, «Я-7», 24.10.2026) gives every table
still on paper on the saved scheme its `workplaces` row in one press: the stage and
the name from the paper (the name falls back to the code), **switched off** like the
seed's benches — a row that is off is on no QR sheet and takes no scan, so nothing on
the floor changes until somebody switches a table on in «Столи». The body names the
version it was pressed over (`{version}`; an older one is the scheme save's 409);
the hall document is locked first, so two presses run one after the other, and the
rows go in by `INSERT … ON CONFLICT` on `uq_workplaces_code`, so a code that already
has a row is linked and that row left as it was. A code the table rule
(`production_service.clean_workplace`, the one «Створити стіл» obeys) refuses is
skipped and named, never failing the rest; the plans' cards follow their stubs
(`_rekey_plans`) and one journal row counts what was done. Nothing on paper writes
nothing and leaves the version where it was.


**«Я-19» (`d4a9e2c7b158`, 26.11.2026): the stub is gone.** Plan P-161 D10, repair
then constrain in one migration. (1) Every stub of the `hall` document becomes a
row by `mint_paper_tables`' rule frozen into the migration — code trimmed and
lower-cased, the stub's name with whitespace folded or the code, a stage outside
the five dropped, `INSERT … ON CONFLICT (code) DO NOTHING` switched off, so a code
that already has a row (the `a1_1` case) is linked and left as it is — the item
rewritten to `{workplace_id}`, `personnel` and every `personnel_*` re-keyed (a
card by the stub's code takes the row's id unless that plan already names the
row), each rewritten document's version bumped. A stub the rule cannot make a row
of (a code that is not a code, one code on two stubs, a code whose row already
stands elsewhere on the scheme) **stops the migration with the list**; nothing
drawn is deleted. (2) `workplaces.first_on_at` (TIMESTAMPTZ): the earliest trace
— a scan, a refusal, a quality alert, a seat, a label run, a tablet — for every
row that is on or has one, the migration's moment for a row that is on with none,
NULL for a row that never worked; the server default is `now()` after the
back-fill, and the service writes NULL for a new table. (3)
`ck_workplaces_first_on` (`is_active = false OR first_on_at IS NOT NULL`) and
`ck_canvas_documents_hall_no_paper` (`doc_key <> 'hall' OR NOT (items @?
'$[*].payload.planned_code')`), each with its sentence in `CONSTRAINT_MESSAGES`.
Down: both constraints and the column go, the lost dates counted; minted rows
stay rows. `workplaces.display_order` stays in the schema, unread. The rehearsal
is `scripts/check_migration_repairs.py` stage `[79/82]`: a stub «Стіл 1» stops
the migration with the revision and the scheme untouched; then three stubs (one
over a switched-on row, spelled «Y19_Have »), a dated plan keyed by them and a
day that already names the row — two rows minted off and undated, one linked and
dated, the plan re-keyed with its people, the other day left, both CHECKs bite.

`scripts/check_migration_repairs.py` stage `[43/61]` is the rehearsal, before the
final downgrade stage. It first reads the empty hall a fresh chain leaves, then
takes the site down to `d9a4c7e2f318` and plants a table started by hand: the
hall twice (an object that is not a list at version 0, and a real drawing at
version 4), a Cyrillic key and a row with nothing in it. Then it upgrades and
reads each repair's count, that the newer hall survives whole, the canon's
columns, the four refusals and the one new key they must let through; then it
draws a hall, goes down again and reads the line that counts what is lost.
`verify_canvas_documents_downgrade` runs in the final block, after
`verify_station_devices_downgrade`.

**The downgrade is honest.** It drops the table after printing each drawing's
version and item count. The tables themselves are `workplaces` rows and stay:
one release back the hall is the list it always was.

## Every device on a station PC (`station_devices`, `c6e2a9d4f871`)

Batch «С», item «С-2» (designed 27.09.2026), which carries «П-11» — the printer
that finds itself — and the owner's device panel. Until this file a station PC
existed on the server only as the agent of one printer.

- **The PC is the row.** `print_agents.printer_id` and `uq_print_agents_printer`
  are gone; **`printers.agent_id`** (NULL, `fk_printers_agent` ON DELETE
  **RESTRICT**, `ix_printers_agent_id`) says which PC a station printer hangs
  on, so one PC may carry two printers and a PC may be enrolled before any
  printer is plugged in. `ck_printers_agent_transport` keeps a server printer
  off a PC: `agent_id IS NULL OR transport = 'agent'`.
- **Four columns join `print_agents`:** `hostname` (`VARCHAR(80)` NOT NULL
  DEFAULT `''`, backfilled from `label_uk`, read on every poll from agent 1.1),
  `address` (`VARCHAR(45)`, the client address as nginx forwards it),
  `last_inventory_hash` (`VARCHAR(40)` — a poll whose device list has not
  changed writes no device row) and `offline_notified_at` (one «ПК не на
  зв'язку» per silence). `label_uk` becomes the name people give the PC on the
  site and is emptied by the migration, so every PC shows its hostname until
  somebody names it.
- **`station_devices`** — one row per device a PC reports. `agent_id` (NOT NULL,
  `fk_station_devices_agent` ON DELETE **CASCADE**: a forgotten PC takes its
  devices), `kind` (`ck_station_devices_kind`: `printer`, `scanner`, `hid`,
  `display`, `other`), `device_key` (`VARCHAR(160)`; `usb:<vid>:<pid>:<serial>`
  when the device has a serial, else `usb:<bus_path>:<vid>:<pid>` — a scanner
  without one is recognised by its port — and `drm:<connector>` for a display;
  `uq_station_devices_agent_key` per PC), what the kernel calls it (`bus_path`,
  `vendor_id`, `product_id`, `manufacturer`, `product`, `serial`), the name
  people give it (`label_uk`), `present` with `absent_since`
  (`ck_station_devices_absent_pair`: `(absent_since IS NULL) = present`),
  `first_seen_at`, `last_seen_at`, `lost_notified_at`, and for a printer the
  card it prints for — `printer_id` (`fk_station_devices_printer` ON DELETE SET
  NULL, `uq_station_devices_printer`, `ck_station_devices_printer_kind`: a card
  on a printer only). `ix_station_devices_agent_present` serves the panel.
- **`manage_devices`** is seeded to `super_admin` and `programmer` by code (the
  `f1b3c5e7a802` arm, `ON CONFLICT DO NOTHING`, the count printed).

**Adoption.** A hand-added `printers.agent_id` in words is read as a number or
dropped, the printer named; the old `printer_id` link wins over it, because it
is the one that printed; a link to a PC that is not there and a server printer
hung on a PC are cut, each printer named by code. A `station_devices` somebody
started by hand gets a key and a numbering, the canon's columns and lengths,
and then, each counted: a device on a PC that is not there and a device with no
key removed, a kind in words written as `other`, a presence that contradicts
its date settled, a printer card on a device that is not a printer cut, the
older of one device written twice removed, and of two devices claiming one card
the first keeps it. Only then the constraints.

`scripts/check_migration_repairs.py` stage `[44/61]` is the rehearsal, before the
final downgrade stage: it takes the site down to `b8e4f1a6c357`, plants five
printers, three agents and an eight-row device table in every shape above, then
upgrades and reads each count, every printer code the log names, the refusals,
the cascade and the seed; then it names a PC on the site, hangs a second printer
on it and enrols a PC with none, goes down again and reads the four lines that
count what is lost. `verify_station_devices_downgrade` runs in the final block,
after `verify_orders_downgrade`. Stage `[36/61]` now reads `d4f8b2c6e910`'s own rules at that revision
before going on to head, because the link it pins is gone from `c6e2a9d4f871` on.

**The downgrade is honest.** It counts the device rows before the table goes,
gives every PC back the lowest of its printers and counts the printers that
lose their PC because it carried two, removes the PCs that carry none (the old
table cannot hold one) and counts them, and counts the names given on the site
that the old `label_uk` cannot keep — it holds the hostname again.

## The orders from Dnipro (`production_orders` and its rows, `e5b8c2f7a931`)

Batch «У», migration «У-M» (designed 02.10.2026): the roles half and the orders
half in one file, because the partner's post and the order he places are one
deliverable. Until this file `production_orders` was the baseline's three-column
stub that nothing wrote.

- **`roles.is_external`** (BOOLEAN NOT NULL DEFAULT false) — a bundle worn by
  somebody who is not staff: no attendance, no table, no roster, no TV.
  `ck_roles_external_not_builtin` keeps it off the seven builtins. The rank
  ladder is the wrong word for it — rank 5 would pull a partner into shift
  alerts he cannot mute — so it is a flag of its own.
- **`assign_external_posts`** is seeded to `programmer` by code (the
  `f1b3c5e7a802` arm, the count printed): only its holder gives, edits or takes
  away an external post.
- **«Менеджер замовлень»** (`order_manager`) and its own bundle `post_<id>`:
  rank 0, `is_management`, `long_session` (password + Telegram from anywhere),
  `is_post_base`, `is_external`, `control_panel_sections = {orders}`, and two
  rights — `access_control_panel` and `manage_orders`. A post typed in and
  retired before the migration is put back in use, and a bundle that is already
  there gets its flags again.
- **`production_orders`** grows into the order: `external_number`
  (`VARCHAR(40)`, the customer's own), `customer` (`VARCHAR(120)` NOT NULL),
  `placed_by_id` (`fk_production_orders_placed_by` ON DELETE SET NULL) with
  `placed_by_name` and `placed_at`, `due_date`, `note` (`VARCHAR(1000)`),
  `status` (`VARCHAR(12)`, `ck_production_orders_status`: `placed`, `shipped`,
  `cancelled` — «done» is read from the units, never stored), `shipped_at` /
  `shipped_by_name` and `cancelled_at` / `cancelled_by_name` / `cancel_reason`
  (`ck_production_orders_shipped_fields` and `_cancelled_fields`: a state and
  its date go together both ways), `stock_status` (`ck_production_orders_stock_status`:
  `ok`, `short`, `unknown`) with `stock_report` (JSONB — the stock answer as it
  was at placement), and `shortage_note` / `shortage_eta` («довеземо до»).
  `order_number` is `ORD-{id:05d}`, set by the service after the insert.
- **`production_order_items`** — one article per row: `order_id`
  (`fk_production_order_items_order` ON DELETE CASCADE), `battery_id`
  (`fk_production_order_items_battery` ON DELETE **RESTRICT** — a card in an
  order is retired, never deleted), `quantity` (`ck_production_order_items_quantity`:
  1..100 000), `position`; `uq_production_order_items_order_battery`. There is
  no «made» counter: made and ready are read from `battery_units` by `order_id`,
  and **`ix_battery_units_order_stage`** (partial, `order_id IS NOT NULL`) makes
  the order's bar one `GROUP BY`.
- **`production_order_revisions`** — every correction as a diff: `order_id`
  (CASCADE), `revision` (`ck_production_order_revisions_revision`: ≥ 0;
  `uq_production_order_revisions_order_revision` — two people correcting the
  same order at once is one refusal, not two revision 3s), `changed_by_id`
  (SET NULL) with the name copy, `changed_at`, `changes` (JSONB,
  `[{field, battery_id?, old, new}]`), `note`.
- **`production_order_files`** — the invoice and the rest: `order_id`
  (CASCADE, `ix_production_order_files_order`), `kind`
  (`ck_production_order_files_kind`: `invoice`, `other`), `filename`,
  `content_type`, `size_bytes` (`ck_production_order_files_size`: 1 byte to
  5 MiB), `sha256`, `data` (bytea, deferred on the model — the list never loads
  it), `uploaded_by_name`, `uploaded_at`. In the database like the catalogue
  media, so the nightly dump carries it.
- **`production_settings.assembly_pick_mode`** (`VARCHAR(8)` NOT NULL DEFAULT
  `both`, `ck_production_settings_pick_mode`: `both`, `order`) — `order` is the
  owner's word on the settings card, never inferred.
- **`warehouse_settings`** — a new singleton (`ck_warehouse_settings_singleton`:
  `id = 1`), because the warehouse had no settings row: `auto_spend_by_scan`
  (BOOLEAN NOT NULL DEFAULT false — switched on by the director after an
  inventory count, never by a migration) and `updated_at`.
- **`material_transactions.order_id`** (`fk_material_transactions_order` ON
  DELETE SET NULL, partial `ix_material_transactions_order_id`) — an arrival
  booked for an order — and **`unit_id`** (`fk_material_transactions_unit` →
  `battery_units`, SET NULL, partial `ix_material_transactions_unit_id`) — the
  pack a scan wrote a component off for.
- **`battery_configs.norm_assemble`** and **`norm_test`** (INTEGER NULL,
  `ck_battery_configs_norm_assemble` / `_norm_test`: NULL or > 0) — the
  assembly and the testing norms beside `norm` (soldering) and `norm_weld`
  («У-5a», added to this file in place on 03.10.2026 while it was unshipped).
  NULL is «не задана»; a hand-typed text column is read as a number, and a zero
  or a negative figure is cleared and counted. The downgrade counts the norms
  typed on the cards before it drops them. **Both columns are gone since
  `157880891d9a` («У-5b»)** — see «Norms for welding and soldering only» below.

**Adoption.** A stub whose states were typed in words: `active` becomes
`placed`, the words for shipped and cancelled are read as what they mean, and
anything else is `placed` with every word named. A shipped or cancelled order
without its date takes the placing date; a date that contradicts the state is
cleared. A hand-added column is cut to the canon's length, a stock answer in
words is `unknown`, a placer who is not there is unlinked, and an order without
a number gets `ORD-{id}` unless another order already holds that number — then
it stays without one and is counted. The partner's flag typed as text is yes for
«так» / «true» and no for everything else, and a builtin loses it by name. The
three order tables, started by hand, get a key and a numbering and the canon's
types, and then, each counted: rows of an order or a card that is not there
removed, items without a quantity removed, one article written twice merged
with its quantities summed, a quantity past the cap clamped, positions and
correction numbers renumbered in order, files that are empty or past 5 MiB
removed (the heavy ones by name), size and digest read from the bytes, a kind
in words written as `other`. A hand-made warehouse settings table keeps its
lowest row as row 1, and a write-off switched on in it is switched off and said
so. A warehouse movement whose order or pack is a word or is not there is
unlinked, counted. Only then the constraints.

`scripts/check_migration_repairs.py` stage `[45/61]` is the rehearsal, before the
final downgrade stage: it takes the site down to `c6e2a9d4f871`, plants five
orders in words beside the base seed's, the partner's flag as text, the post
typed in and retired, the three order tables, the pick mode and the warehouse
settings in every shape above, then upgrades and reads each count, the named
states and files, the refusals and the cascade; then it gives one more order a
customer, turns both switches on and seats a wearer on the post with its key
granted by hand, goes down again and reads every line that counts what is lost.
At head again it removes the wearer, so the final block takes the post down
whole. `verify_orders_downgrade` runs first in the final block. `verify()` now
reads the base seed's order as `placed`, because head writes `active` that way.

**The downgrade is honest.** It counts the movements that lose their order or
pack, says whether the write-off by scan and the order-only pick were on,
counts the orders that lose their items, corrections and files and the ones
that lose their customer, due date and state dates, gives `placed` back its old
word `active`, keeps the partner's post while anybody wears it (and says how
many do — one release back they are on the floor lists and the TV again),
removes `assign_external_posts` from every bundle and every person's own list,
and counts the external bundles that become ordinary.

## One press, one order (`production_orders.client_token`, `b4e8a2d6c915`)

«У-9b» (P-167 D7, 25.11.2026). `client_token` `VARCHAR(36)` NULL, under
`uq_production_orders_client_token` (its sentence in `CONSTRAINT_MESSAGES`):
the UUID the order form mints when it opens. Postgres never counts two NULLs
equal, so every order placed before it — and every one placed without a token
— sits under the key untouched; the placement inserts against it with `ON
CONFLICT DO NOTHING` and reads the holder (invariant 8; `docs/orders.md` «The
rules»). Nothing to repair: the column is new and arrives NULL on every row; a
hand-made column of that name is not adopted, and the `ADD COLUMN` failing on
one stops the deploy loudly. The downgrade drops both and counts the orders
that lose their token.

## The printer on the network (`printers.address`, `a8d3f1c6e529`)

Batch «Т» (the table is a tablet), migration «Т-M». The plan gives it four parts — the
badge, the table session, the tablet heartbeat and the network printer — in one file and
one window; this revision carries the part built first, «Т-3», and the others are added to
the same file in place while it is unshipped (the «Р-M1» precedent).

- `printers.address VARCHAR(45) NULL` — the IPv4 address of a printer that takes its bytes
  on TCP port 9100 straight from this server. A tablet cannot drive a USB Godex (Android's
  web view has no WebUSB), so a printer at a tablet's table is on the network.
- `ck_printers_transport` widens to `usb`, `agent`, `tcp`.
- `ck_printers_tcp_address`: `(transport = 'tcp') = (address IS NOT NULL)` — a network card
  has an address and no other card has one.
- `uq_printers_address`: two cards on one address would send two tables' labels to one
  machine. The card refuses it with a sentence first; the index holds when two people press
  «Додати» at once.

Which addresses a card may carry is decided on the card, not in a CHECK
(`printer_admin_service.check_network_address`): an IPv4 inside one of the private,
non-loopback `FACTORY_LAN_CIDRS` ranges, never its network or broadcast address. The ranges
are a setting, and a CHECK cannot read one; the rule is the SSRF line of the M2-20 census —
a holder of `MANAGE_PRINTERS` must not be able to point the server's socket at anything but
a printer on the floor.

**Adoption-shaped.** An `address` column started by hand is cut to 45 characters and trimmed,
a blank becomes NULL; a transport spelled with capitals or spaces is lowered and trimmed; a
network card with no address is read as the emulation (`usb` + `MOCK`); an address on a USB
or agent card is removed; of two network cards on one address the oldest keeps it and the
others become the emulation. Every repair is counted before the constraints.

`scripts/check_migration_repairs.py` stage `[46/61]` is the rehearsal, before the final
downgrade stage: it takes the site down to `e5b8c2f7a931`, drops the transport CHECK by hand,
adds the column as text and plants five cards — a blank address, an address on a USB card, a
network card with none, one spelled ` TCP` with a padded address, and a second card on that
address — then upgrades and reads each count and the four refusals; then it goes down again
and reads the network card kept as a USB card on `MOCK`, and the old two-word CHECK. At head
again it removes the five cards. `verify_table_tablets_downgrade` runs first in the final
block.

**The downgrade is honest.** A network printer has no shape below this revision, so each one
becomes a USB card on `MOCK` with an empty serial — the row, its label kinds and its table
survive, and the print path refuses a run to it with the MOCK sentence instead of losing
paper in silence. The count is printed.

### A worker's known phones («СК-30», `c3d7e1a95b26`)

- `worker_devices` — one row per phone a person has signed in or asked to sign in from: `worker_id` (CASCADE), `token_hash VARCHAR(64)` (sha256 of `<worker_id>:<cookie>`, never the cookie), `label`, `place`, `created_at`, `last_seen_at`, `trusted_at`, `trusted_by`, `revoked_at`, `revoked_reason`. A row with neither time is waiting on a request.
- `uq_worker_devices_token_hash` — unique among the live rows (partial on `revoked_at IS NULL`), so a refused phone asks again on a new row and the old one stays as the record.
- `uq_worker_devices_one_first` — one live first-use phone per person (partial on `trusted_by='first' AND revoked_at IS NULL`): this is what settles two logins racing for the first row.
- `ck_worker_devices_trusted_pair` — a trust time and a voucher together or neither; `ck_worker_devices_trusted_by` — `first`, `telegram`, `device` or `chief:<id>`; `ck_worker_devices_revoked_pair` — a time and a reason together or neither.
- `worker_sessions.device_id` (SET NULL) with a partial index — the phone a session came from, so forgetting the phone ends its sessions by `jti`.

**No backfill, nothing to repair.** The table is new and starts empty, so every person's first phone after the deploy is a first use; a session already open keeps `device_id` NULL and ends on its own within 12 h. Rows are never deleted by the code.

### A worker's chat remembers its phone («СК-35», `d1f4a8c3e672`)

- `workers.tg_bound_device_id INTEGER NULL`, `fk_workers_tg_bound_device_id` → `worker_devices(id)` ON DELETE SET NULL — the phone whose cabinet link bound the chat. The two tables now point at each other, so the model's key is `use_alter=True` and `WorkerDevice.worker` names its `foreign_keys`. A person with such a row can still be deleted: the CASCADE takes the phones and the row they would have emptied is already gone.
- An empty `tg_chat_id` beside a filled `tg_bound_device_id` means the chat went with that phone, and `_settle_chat` is the only writer of that pair (`docs/auth.md` «A chat stands on a live trusted phone, or on nothing»).

**No backfill, nothing to repair.** The column arrives empty: nothing on the plant says which phone an existing chat was bound from, and a guess would drop a person's chat over a phone that never bound it. NULL means «bound from a password, or before the column», and such a chat never goes with a phone. The downgrade drops the key and the column, keeps every chat and prints how many phones it forgot. `scripts/check_migration_repairs.py` [65/66].

### The badge and the table session («Т-1», the same file)

- `worker_badges` — one row per badge ever printed: `worker_id` (CASCADE),
  `token_hash VARCHAR(64)` (the sha256 of the code; unique), `issued_at`,
  `issued_by_name`, `revoked_at`, `revoked_reason` CHECK IN (`lost`,
  `reissued`, `archived`). `uq_worker_badges_open` — one badge in force per
  person (partial on `revoked_at IS NULL`, «У цієї людини вже є чинний бейдж»);
  `ck_worker_badges_revoked_pair` — a time and a reason together or neither.
- `worker_sessions.station_code VARCHAR(16) NULL` — the table a session was
  opened at by the PIN or the badge; the reads that refuse a shared screen
  (`docs/auth.md`) look at it. Backfilled from the «Стіл {code}» label the PIN
  route has written since «З-5b»; a label whose tail is not a table code stays
  NULL. Count printed.
- The `badge` label kind, pointed at the printer the `people` kind names, else
  the `people` card; «немає» printed when neither exists.

**Adoption-shaped.** A table started by hand with two badges in force for one
person keeps the newest and revokes the others as `reissued`; a revoked badge
with no time gets one, and one with no reason or an unknown word is read as
`lost` — in that order, the time first, so the reason's repair never meets a
row the pair CHECK would still refuse. Each count is printed.

The harness stage `[46/61]` plants the badge half too: two badges in force for
«Бейдж Двічі», two revoked badges of «Бейдж Загублений» (one with no reason, one
with a reason and no time), and three sessions — two «Стіл …» labels and a
phone. It reads the repairs, the four refusals (a second badge in force, a
duplicate hash, an unknown reason, a reason without a time), the session codes
`1_1` / NULL / NULL and the badge kind's printer; going down it reads «Бейджів
прибрано разом із таблицею: 4» and no `station_code` column.

**The downgrade** drops the table and the column and removes the `badge` kind:
below this revision nothing reads them, and a badge printed again after the
upgrade is a new code. The count of badges dropped is printed.

### The table tablet («Т-2b», the same file)

- `station_tablets` — one row per tablet that has run a station page: `device_id
  VARCHAR(64)` (Fully's device id, else one the page made; `uq_station_tablets_device`),
  `workplace_id` (`fk_station_tablets_workplace`, ON DELETE SET NULL — a deleted table
  leaves the tablet and its name), `model`, `label_uk` (the name on the site; empty shows
  the model), `app`, `battery SMALLINT` (`ck_station_tablets_battery`: NULL or 0–100),
  `plugged BOOLEAN`, `unplugged_since` (`ck_station_tablets_unplugged_pair`: only on a
  tablet off the cable), `address VARCHAR(45)`, `first_seen_at`, `last_seen_at`,
  `offline_notified_at` (the watch's «told once per silence»). The beat is one
  `INSERT … ON CONFLICT (device_id) DO UPDATE`; a command waiting for a tablet is not a
  row — it lives in the backend's memory beside the PC commands and dies with it on
  purpose.

**Adoption-shaped.** A table started by hand is repaired before its constraints: a charge
outside 0–100 becomes NULL, an «off the cable since» on a tablet that is not off the cable
is removed, of two rows on one device the one seen last stays, and a tablet pointing at a
table that does not exist points at none. Each count is printed in one line, then «Планшетів
столів: N».

The harness stage `[46/61]` plants four rows by hand — a tablet at 140 % on the cable with
an «off the cable since», two rows of one device an hour apart, and one pointing at table
999999 — and reads the four repairs, «Планшетів столів: 3» and four refusals (a charge of
101, «off the cable since» on a charging tablet, a second row for one device, a missing
table). Going down it reads «Планшетів прибрано разом із таблицею: 3» and no table.

**The downgrade** drops the table: below this revision no page beats, and a tablet that
opens the page after the next upgrade is a new row under its model's name.

## The model queue (`catalog_media_jobs`, `b7e3d9a2c614`)

«Р-25», designed 03.10.2026: an export up to 500 MB is uploaded from the card, compressed on
the server by `services/model_worker.py` with the seven passes of
`scripts/model-pipeline/prepare.sh`, and reaches the floor only when a person presses
«Підтвердити». The owner's answer of the same evening — the floor keeps the old model while a
new one waits — is kept by the shape: the pending model is a row of its own table, and
`catalog_media` holds only what the floor reads, so no reader of it (the kiosk's included) can
meet a model nobody confirmed.

- `catalog_media_jobs` — one row per pending model: `battery_id` / `cell_id` / `material_id`
  (the three owners of `catalog_media`, each `fk_catalog_media_jobs_{battery,cell,material}`
  ON DELETE CASCADE, `ck_catalog_media_jobs_one_owner`: exactly one), `status VARCHAR(10)`
  NOT NULL (`ck_catalog_media_jobs_status`: `queued`, `processing`, `ready`, `failed`),
  `size_in BIGINT` (`ck_catalog_media_jobs_size_in` > 0 — the bytes that were sent),
  `original_name`, `uploaded_by_id` (`fk_catalog_media_jobs_uploader`, ON DELETE SET NULL)
  with `uploaded_by_name` (the name survives the person), `created_at`, `started_at`,
  `finished_at`, `attempts`, `report JSONB`, and — once `ready` — the compressed result in
  the shape `catalog_media` keeps: `content`, `byte_size`, `sha256`, `layers`, `frame_box`.
- `ck_catalog_media_jobs_result`: a ready job has the whole result and no other job has any of
  it. `ck_catalog_media_jobs_finished`: a finished time on `ready` and `failed`, none on a job
  still waiting or running.
- `uq_catalog_media_jobs_{battery,cell,material}` — one job per card, PLAIN uniques on the
  owner column alone (NULLs are distinct), for the reason `catalog_media` gives: a partial
  index is invisible to the schema-contract test. The upload route replaces an older job
  itself; the unique is the backstop for two uploads at once.
- `catalog_media.status` and `ck_catalog_media_status` are dropped; `ck_catalog_media_confirmed`
  becomes the pair alone.

**A loud stop, not a repair.** A `catalog_media` row whose status is not `confirmed` cannot
exist by the code; if one does, somebody is mid-way through a flow this revision removes. The
upgrade prints «Файлів каталогу не в стані «confirmed»: N» and refuses, rather than deciding
whether that file becomes visible to the floor.

**Adoption-shaped.** A jobs table started by hand is repaired before its constraints, in this
order: a job with no card or with two removed; an empty upload removed; of two jobs on one card
the newest kept (by `created_at`, then `id`); a word the CHECK does not know, no state at all,
or a `ready` job missing any part of its result becomes `failed`, and the column is set NOT
NULL (a CHECK lets a NULL through); a result on a job that is not ready cleared; a finished
time written on a finished job that lacks one (`coalesce(started_at, created_at)`) and removed
from a job still running; a job on a card that does not exist removed; an uploader nobody is
unlinked, the name kept. One line counts every repair, then «Завдань на стиснення моделей: N».

`scripts/check_migration_repairs.py` stage `[47/61]` is the rehearsal, before the final
downgrade stage: it takes the site down to `a8d3f1c6e529` and puts the photo of card 9790
back to `queued` — the upgrade must refuse with the count and leave the database at the old
revision with no queue. Then the photo is confirmed and a table started by hand goes in with
eleven jobs in the shapes above (two of them on cell 9771 and material 9772 of the catalogue
stage); the upgrade reads each count, card 9790's live model still in `catalog_media` beside
its ready job, eleven refusals and the two deletes (a card takes its job, a person leaves the
job and the name). Going down it reads «Завдань на стиснення видалено: 5», `status` back as
`confirmed` on every file and both old CHECKs biting. Stage `[41/61]` now upgrades only to
`c3f8b1d6e295` before it reads its own rows, because one of them is the `failed` file this
revision would refuse; the final upgrade passes because `c3f8b1d6e295` runs again over a
column it re-adds as `confirmed`. `verify_model_jobs_downgrade` runs second in the final block,
after the supervisor rights below.

**The downgrade is honest.** A job has no shape below this revision: the jobs are deleted with
their table and counted (an upload in the queue is sent again after the upgrade). `status`
comes back as `confirmed` on every row, which is what every row is, with both CHECKs.

## The shift lead as the director, one rung lower (`d4a8f2c6e917`)

Batch «Х», item «Х-M», designed 07.10.2026. The owner's words of the same afternoon: «у
управляющего смены должны быть абсолютно такие же права, как и у директора» — over everybody
strictly below him. Data only: no table, no column, no constraint. Every value is spelled out in
the file rather than imported from `core.*`.

In order, each count printed as `[МІГРАЦІЯ] …`:

1. The ten rights «Директор» held and «Керівник зміни» lacked (`approve_orders`, `assign_roles`,
   `delete_workers`, `erase_labels`, `export_salary`, `manage_devices`, `manage_orders`,
   `manage_system`, `manage_warehouse`, `view_as_other`) go onto the builtin `shift_lead`.
   `ON CONFLICT DO NOTHING`, so one already ticked by hand is not counted twice. From here on
   every bundle of rank 5 and up holds every right but `PROGRAMMER_ONLY_PERMISSIONS`
   (`delete_action_logs`, `assign_external_posts`) — `test_permissions.py` asserts it over the
   whole enum.
2. `lead_everyone` («Веде всіх працівників») goes to the three rank-5-and-up builtins by code and
   to every bundle that holds `view_all_logs`, except the group leader's own post base. The
   roster used to read `view_all_logs` for «sees everybody» and reads this right now, so the
   foremen and HR keep what they had and the group leader — who keeps `view_all_logs` for
   «Огляд» and «Люди» — stops seeing the solderers and the welders.
3. `lead_outside_trades` («Веде всіх поза ділянками старших») goes to the three builtins and to
   the group leader's post base (`specializations.code = 'group_leader'`, `is_post_base`).
4. A card that was given or refused `view_all_logs` by hand gets the same tick of
   `lead_everyone` in the same array (`granted_permissions` / `revoked_permissions`), so the
   roster reads what the card said. None on the plant on 07.10.2026; the two counts say so.
5. `assign_trade_posts` leaves the builtin `senior` and the two senior post bases
   (`senior_welder`, `senior_solderer`): a senior marks and prints for his trade and changes no
   post. The right stays with rank 5 and up and as a personal tick.
6. `can_mark_self` is switched on for every live wearer of an `is_management` bundle who had it
   off — the seniors no longer see management, so each management person marks his own day (two
   on the plant: the shift lead and HR). An archived card is left as it is.

**The downgrade** deletes the two new rights from every bundle (counted) and every card, takes
the ten off `shift_lead` (counted — all ten, a hand-ticked one included: nothing in the row says
who put it there), and gives `assign_trade_posts` back to the three senior bundles (counted). It
leaves `can_mark_self` alone: a switch somebody may have flipped by hand since is not the
migration's to flip back.

`scripts/check_migration_repairs.py` stage `[48/61]` is the rehearsal, before the final
downgrade stage. At `b7e3d9a2c614` it ticks `manage_orders` onto `shift_lead` by hand, builds a
bundle `x_watch` on `view_all_logs`, and plants five cards (9941–9945): a live shift lead and an
archived director with the switch off, a line worker, a worker given `view_all_logs` by hand and
a foreman refused it. The counts it reads are taken from the database just before the upgrade,
never written into the script: «Прав директора…: 9» (the hand-ticked one is not counted), the
`view_all_logs` holders with `x_watch` among them, the mirror and the switch. Going down it reads
the three downgrade counts, the ten gone from `shift_lead`, the senior bundles holding
`assign_trade_posts` again, the given card keeping `view_all_logs` and the shift lead keeping
the switch. `verify_supervisor_rights_downgrade` runs first in the final block: at the bottom no
bundle and no card carries either new right.

## The label editor's versions (`label_layouts`, `e6b2c9f4a713`)

Item «П-9», designed 10.10.2026 on Fable. The owner's words of 19.09.2026: the fields of a sticker
switched on and dragged into place with the mouse, printed exactly as shown, every change kept
with a way back. Three kinds take part — `unit_qr`, `battery_small`, `box` (the owner's pick of
10.10.2026); the worker sticker, the badge and the big spec label keep the code's layout.

- **The key is a kind on a roll**: `label_kind` (`VARCHAR(32)`, `ck_label_layouts_kind`:
  `^[a-z][a-z0-9_]{0,31}$`; no FK — `label_kinds.code` is not the shape to point at, and the
  service checks the kind against the three it edits), `roll_w_mm` and `roll_h_mm` (`SMALLINT`,
  `ck_label_layouts_roll`: both > 0). Not a printer: one roll is held by many station printers, and
  a layout drawn for 58 × 40 must not follow the kind onto a 30 × 20 roll when somebody repoints
  it.
- **`version`** (`ck_label_layouts_version`: ≥ 1; `uq_label_layouts_version` on the key and the
  version) — 1, 2, 3 … per key.
- **`items`** (JSONB NOT NULL, `ck_label_layouts_items`: an array) — the template:
  `{kind: "qr", field: "qr", x, y, mul}` or `{kind: "text", field, x, y, font, mult, bold}` plus
  `text` for a free line. The database promises a list; every rule an element keeps lives in
  `services/label_layouts.py` (`clean_items`, `validate_layout`).
- **`is_active`** (NOT NULL, default false) — the printing version. **`uq_label_layouts_active`**,
  a partial unique index on the key `WHERE is_active`, is what keeps one per key: the database,
  not the service.
- **`note`** (`VARCHAR(200)` NOT NULL, default `''`), **`created_by_name`** (`VARCHAR(120)`),
  **`created_at`** — what was changed, by whom, when; the copied name, like every actor column.

**Append-only.** A save INSERTs the next version and moves `is_active` to it; «Повернути цю
версію» INSERTs a copy with `note = «Повернуто версію N»`. Nothing UPDATEs `items` and nothing
deletes a row, so the history is the table read top to bottom. «Як у коді» switches the printing
version off and inserts nothing: with no active row the code's builders print again, byte for
byte. **Nothing is seeded** — a fresh chain has an empty table and every label prints as the code
lays it out. The saves of one key are serialised by `pg_advisory_xact_lock(hashtext(…))` in
`services/label_layout_admin.py`, so two first saves cannot both be version 1.

`scripts/check_migration_repairs.py` stage `[49/61]` is the rehearsal, before the final
downgrade stage. It first reads the empty table and the partial index a fresh chain leaves, then
takes the site down to `d4a8f2c6e917` and plants a table started by hand with `roll_h_mm` typed
as text: the unit label on 58 × 40 with versions 2 and 3 both printing and version 3 written
twice, a Cyrillic kind, a roll of zero, a roll in words, a template that is not a list, a row
with no version and a battery sticker whose flag is NULL. Then it upgrades and reads the four
counts (five rows that are not layouts, one twin, one printing version switched off, four kept),
that the newer of the two printing versions prints, the canon's columns, six refusals and the
one next version they must let through; then it goes down again and reads the line that counts
each key's versions with the one that printed. `verify_label_layouts_downgrade` runs first in the
final block.

**The downgrade is honest.** It prints, per key, how many versions go with the table and which
one printed. The labels lose nothing: one release back every kind prints as the code lays it
out, which is what it did before the first save.

## The trainee stage (`specializations.trainee_days`, the extension, `a4c7e2f9b318`)

Batch «Э» (owner, 17.10.2026). Until this revision a trial was five marked days on every trainee
post — a constant in `core/trainee_policy.py` — and an ended trial had two answers. The behaviour
lives in `docs/shifts-and-exports.md` «The trainee stage»; this is the schema under it.

| Column | Values | CHECK | Message |
|---|---|---|---|
| `specializations.trainee_days` INTEGER NOT NULL DEFAULT 5 | 1…60 | `ck_specializations_trainee_days` | «Днів стажування — від 1 до 60» |
| `trainee_promotions.extended_days` INTEGER NULL | NULL or 1…60 | `ck_trainee_promotions_extended_days` | «Продовження — від 1 до 60 днів» |
| `trainee_promotions.extension_reason` VARCHAR(120) NULL | the reason typed with the extension | — | — |
| `trainee_promotions.outcome` | `promoted`, `failed`, **`extended`** | `ck_trainee_promotions_outcome` | «Невідомий результат стажування» |
| `trainee_promotions.qualifying_days` | **`>= 0`** (was `> 0`) | `ck_trainee_promotions_days` | «Кількість відмічених днів стажування не може бути від'ємною» |

- **`trainee_days` is read only on a post flagged `is_trainee`.** Every other post carries the
  default and nothing reads it; the dictionary route refuses to set it on one («Посада «X» не
  стажерська — днів стажування в неї немає»). The extension form's own bound is 1…30
  (`trainee_promotions.EXTENSION_MAX_DAYS`); the column admits 60 so that a later owner decision
  is not a migration.
- **`ck_trainee_promotions_resolved`, widened again.** A closed row may now name no post when
  `outcome = 'extended' AND extended_days IS NOT NULL`, besides the `failed` shape `d8f1a3c5e580`
  allowed; the open shape is unchanged. The message gains «…а кількість днів — якщо стажування
  продовжено».
- **Zero qualifying days is a real row.** «Завершити стажування зараз» opens the question on
  somebody with no marked day, so the days CHECK became `>= 0`.
- **A literal is a migration** (the «Ш-6» lesson): `'extended'` could not reach the plant as a
  code change alone.
- **Repair, then constrain** (invariant 10). Nothing at `d7c3a9e5f182` can violate these rules —
  the columns are new, and the old CHECKs were strictly narrower — so the repairs exist for a
  column somebody added by hand from the plan: an empty or out-of-range `trainee_days` becomes 5,
  an out-of-range `extended_days` is cleared, an outcome neither CHECK knows is cleared, each
  with a `[МІГРАЦІЯ]` count. `check_migration_repairs.py` stage `[54/61]` takes the site down to
  `d7c3a9e5f182` (the Hik-Connect mirror, the revision this one follows), plants three hand-added posts (NULL, 99, 7) and a promotion, upgrades, reads
  every count and every refusal (`verify_trainee_stage`).
- **The downgrade is lossy and says so.** One release back there is no word for an extension: an
  `extended` row folds into `failed` (closed with no post — reopening it is impossible beside the
  open question the extension led to) and its reason leaves the row, though the journal keeps it;
  a zero-day row comes back as 1; the post's own days go with the column. All three are counted
  in the log. `[61/61]` checks it (`verify_trainee_stage_downgrade`).

## Several warehouses (`warehouses`, `material_stocks`, the ledger's who and where, `c8f2a6d4e193`)

Item «Ж-4a» (designed 23.10.2026). Until this revision the stock was one number per material
(`materials.current_stock`), and its ledger said what moved and when — not where, not who
recorded it, not who took it. The behaviour lives in `docs/warehouse.md`; this is the schema
under it. All three changes are additive; `down_revision` is `b3e8d1f4a627`.

| Table / column | Rule | Constraint | Message |
|---|---|---|---|
| `warehouses.name` VARCHAR(60) | unique, not blank | `uq_warehouses_name`, `ck_warehouses_name_not_blank` | «Склад з такою назвою вже є», «Назва складу не може бути порожньою» |
| `warehouses.is_default` | at most one (partial unique index `WHERE is_default`) | `uq_warehouses_default` | «Основний склад може бути лише один» |
| `warehouses.is_active` | the default one is never switched off | `ck_warehouses_default_active` | its sentence names the repair |
| `warehouses.keeper_worker_id` + `keeper_name` | SET NULL; the name stays | `fk_warehouses_keeper` | its sentence |
| `material_stocks` (material CASCADE, warehouse RESTRICT) | one shelf per pair | `uq_material_stocks_pair` | «Цей матеріал уже має полицю на цьому складі» |
| `material_stocks.quantity` NUMERIC(18,4) NOT NULL DEFAULT 0 | `>= 0` | `ck_material_stocks_non_negative` | «Недостатньо матеріалу на цьому складі» |
| `material_transactions.warehouse_id` NOT NULL | RESTRICT — a warehouse with history is never deleted | `fk_material_transactions_warehouse` | its sentence |
| `material_transactions.actor_id` + `actor_name` NOT NULL | who recorded it (SET NULL; the name stays); «—» on every legacy row | `fk_material_transactions_actor` | its sentence |
| `material_transactions.counterparty_id` + `counterparty_name` | who took or returned it; a return names one | `ck_material_transactions_return_counterparty`, `fk_material_transactions_counterparty` | «Вкажіть, хто повертає», its sentence |
| `material_transactions.transfer_group` UUID | a transfer leg, and only a transfer leg, carries one | `ck_material_transactions_transfer_group` | its sentence |
| `material_transactions.tx_type` | widened to `IN`, `OUT`, `RETURN`, `TRANSFER`, `AUTO_SPEND` | `ck_material_transactions_tx_type` | its sentence |

Four indexes serve the new reads: `ix_material_stocks_warehouse_material (warehouse_id,
material_id)`, `ix_material_transactions_warehouse_ts (warehouse_id, timestamp)` for «Рухи» by
warehouse (invariant 20), `ix_material_transactions_ts (timestamp)` for «Рухи» across every
warehouse, the file and the morning forecast's seven days, and the partial
`ix_material_transactions_transfer_group`.

Every key on the three tables has a Ukrainian sentence, the CASCADE and SET NULL ones included:
they refuse an INSERT that names a card deleted after the service resolved it, and on the
warehouse that INSERT is a movement somebody is waiting at the shelf for. «M2-27» (23.10.2026)
made that rule schema-wide (`test_every_named_key_in_the_schema_has_a_ukrainian_message`).

- **Seeded with one warehouse.** «Склад 1», the default and switched on; every material's
  `current_stock` is copied onto its shelf there. Nobody knew which material sat in which room,
  and a guessed split would be a lie on screen — the owner adds the second warehouse and moves
  what belongs there by transfer.
- **Σ shelves = total.** `materials.current_stock` stays as the maintained total, and from the
  migration's first second it equals the sum of the material's shelves. The only code that
  moves either is `services/warehouse_ledger.apply`, both in SQL in one transaction (invariant
  6); `scripts/check_stock_totals.py` reads every material and every transfer group (two legs
  summing to zero) and exits 1 on any drift. CI runs it in `scripts/ci/backend.sh`; it reads
  only and never repairs — which of two numbers is true is a person's decision.
- **Repair, then constrain** (invariant 10). The ledger's new columns arrive nullable, every
  legacy row is stamped with the default warehouse and «—» for its author, and only then do
  they become NOT NULL. Nothing at `b3e8d1f4a627` can violate the new CHECKs — the old set was
  strictly narrower and no row carries a counterparty or a group. Every count is printed with
  `[МІГРАЦІЯ]`.
- **The downgrade is lossy and says so in the log.** One release back there is one number per
  material and three kinds of movement: a return folds into `IN` and a transfer leg into `IN`
  or `OUT` by its sign (the pair still sums to zero, so the total is unchanged), each with its
  kind written in front of its comment; the warehouse, the author and the counterparty leave
  the rows; the shelves go and the totals stay. Every fold is counted.

`scripts/check_migration_repairs.py` stage `[57/61]` is the rehearsal, before the final downgrade
stage. It takes the site down to `b3e8d1f4a627` over the plant's ledger alone and reads the
downgrade's shape, upgrades and reads what the migration made (one default warehouse, every
material's shelf holding exactly its total, every legacy row stamped, the CHECKs biting), then
plants a second warehouse, a split shelf, an issue and a return naming people and a transfer
pair, goes down over them (the folds counted, every total unchanged) and up again — every total
back on «Склад 1». `verify_warehouses_downgrade` runs in the final block, after
`verify_one_bom_key_downgrade`.

## One key for a bill of material (`battery_specs.battery_id`, `d6a2f8c4b519`)

Item «Ж-4e» (designed 23.10.2026). Since Ж-1 a bill-of-material line carried two keys — `battery_name`, the string the warehouse screen wrote and the foreman book read, and `battery_id`, the card the components editor, «У-6» and «У-7» read — with a natural unique each and a rename that had to repoint the string, or the book stopped charging the card's materials. This revision keeps the id and drops the name; `down_revision` is `c8f2a6d4e193`.

- **Repair, then constrain** (invariant 10). Every line without `battery_id` is linked by the name it carries: the exact name first, then the name with the case and the outer spaces ignored — that second pass only when exactly one card answers — and then a name the card was renamed away from: the newest `battery_renames` row with that old name (exact, then case- and space-blind) whose card still exists, the rule `card_ids_for_names` reads a replayed report by, so a name the app resolves never refuses the deploy. Lines that land on one (card, material) pair fold onto the newest (the largest id), each printed with its card, material and norm before it goes; every loose link is printed as well. Then `battery_id` becomes NOT NULL, and the column, `uq_battery_specs_name_material` and `ix_battery_specs_battery_name` go. `uq_battery_specs_battery_material`, `fk_battery_specs_battery` and `ix_battery_specs_battery_id` came with `e8b3d5f2a7c4` and stay; the unique's sentence is now «Для цієї батареї такий матеріал уже є у специфікації».
- **A line no card answers to refuses the deploy.** A name no card carries and no rename to a living card places, or one that two cards answer to once the case is ignored, is not guessed. Before anything is written the migration prints each such line — «картки з такою назвою немає», or the cards it could be with «оберіть одну» — and raises «[МІГРАЦІЯ] N специфікацій без відповідної батареї: …» with the first ten names and «Нічого не змінено.» The upgrade is one transaction, so the database stays at `c8f2a6d4e193`. The repair is a person's: correct each line's name to its card's (or create the card) and deploy again. **The plant's dump is rehearsed before the `main` push** (`docs/staging.md`): the plant had no lines at Ж-1, and what the warehouse screen has written since is not known here.
- **The downgrade** puts the column back as `c8f2a6d4e193` had it — refilled from each line's card, NOT NULL, indexed, unique with the material — and lets `battery_id` be NULL again. It cannot collide: card names are unique and so is (card, material). The id unique belongs to `e8b3d5f2a7c4` and is not touched. A spelling the warehouse screen typed comes back as the card spells it — the link was the fact, the spelling was the defect.

The readers moved with it. `warehouse_service.get_all_specs` joins the card and shows the name it has now; `create_or_update_spec` takes `battery_id` and answers an id that names no card with 422 «Картки батареї з таким id немає — оберіть батарею зі списку». The foreman book's write-off (`foreman_service._consumption_for_output`) turns each recorded `work_logs.battery_name` into a card through `director_batteries.card_ids_for_names` — the current name, else the newest `battery_renames.old_name` — so a report recorded before a rename and replayed after it charges what it charged the first time (invariant 7). A rename no longer touches `battery_specs` at all.

`scripts/check_migration_repairs.py` has two stages for it. `[31/61]` runs over every line the older stages left without a card — the seed's «6СТ-190» and «6СТ-100», Ж-1's «PRO-ЗНИКЛА-КАРТКА» and one that two cards answer to by case — and must be refused with all four named and nothing changed; a person then points each at its card and the upgrade goes through. The passes before it stop at `c8f2a6d4e193` (`BEFORE_ONE_BOM_KEY`). `[58/61]`, before the final downgrade, goes down over the linked lines and plants the legacy shapes (`BOM_LINES_AS_TYPED`: an exact name, a lower-cased article with spaces around it, two spellings of one pair, a typed line over one the editor wrote, a line with no material, a line under a card's former name, one under a former name whose card is gone, one naming no card); the upgrade is refused over the last two, and once they are removed it links two by name, three loosely and one by the former name and folds two pairs, printing each. Down and up again over lines that all have their card links and folds nothing. `verify_one_bom_key_downgrade` runs first in the final block.

## Shared accesses and the leaver's list (`shared_accesses`, `shared_access_holders`, `offboardings`, `offboarding_steps`, `e3b7c9d2a614`)

Item «И-5b» (designed 23.10.2026 on Fable, decisions 5–8 and 10; `down_revision` `d6a2f8c4b519`). The owner's line of 03.09.2026: a person leaves, and the shared mailboxes and services he knew must be closed to him. Nothing in the schema knew which shared credentials exist or who holds them, and archiving a person left no record of what was closed.

- **`shared_accesses`** — one row per shared credential: `name` String(120), unique (`uq_shared_accesses_name` → «Доступ з такою назвою вже є») and never blank (`ck_shared_accesses_name_not_blank`); `kind` mailbox / service / device / key / site_account (`ck_shared_accesses_kind`); `rotation` api_google / manual / retrieve (`ck_shared_accesses_rotation` — a key or a device is retrieved, not rotated); `owner_worker_id` NOT NULL, the named person responsible — the incident runbook's «—» refused by the schema; `vault_item_hint` (the vault item's *name*), `last_rotated_at`, `notes`, `is_active`, `created_at`. **No column holds a password, token or key**; `tests/test_accesses.py` reads the columns of all four tables to keep it so.
- **`shared_access_holders`** — who holds which, from `granted_at` until `revoked_at` (`ck_shared_access_holders_span`), with `granted_by_id`. One open row per person per access: `uq_shared_access_holder_open`, partial on `revoked_at IS NULL` («Ця людина вже тримає цей доступ»). `ix_shared_access_holders_worker_open` (the same predicate) answers the archive hook's question — what does this person hold right now. A closed row is never deleted (Ш): it is the history of who could open what.
- **`offboardings`** — the list archiving one person leaves: `status` open / done / cancelled (`ck_offboardings_status`), `closed_at` set exactly when it is not open (`ck_offboardings_closed`), at most one open per person (`uq_offboardings_open`, partial on `status = 'open'`).
- **`offboarding_steps`** — its lines: `kind` sessions / badge / seat / hik / access / vault / drive (`ck_offboarding_steps_kind`), `status` open / done / skipped (`ck_offboarding_steps_status`), a reason whenever skipped (`ck_offboarding_step_skip_note` → «Поясніть, чому крок пропущено»), `done_at` exactly when not open (`ck_offboarding_steps_done`), `access_id` exactly on an `access` line (`ck_offboarding_steps_access`), `due_at`, `assignee_worker_id`, `done_by_id` (NULL when the system closed it — the Hik door settled by the 09:00 job). `ix_offboarding_steps_open_due` (partial on `status = 'open'`) is the reminder's read.
- **`ck_worker_journal_action`** gains `access`; the person's journal sends those lines only to a reader holding `MANAGE_ACCESSES`.
- **`manage_accesses`** is seeded to the builtin «Директор» and «Програміст» bundles only.

All six FKs to `workers` are plain (no cascade): a person is never deleted, and an archived holder stays on the row he held. Every named constraint has its sentence in `CONSTRAINT_MESSAGES` (invariant 9).

- **No repair.** The four tables are new and nothing on the plant ever wrote them; the journal CHECK only widens, so every existing row passes. An archive older than this file opens no list retroactively — the upgrade prints how many archived people there are and that none got one.
- **The downgrade** prints what goes (accesses, holders and how many were open, lists and how many were open, steps), folds every `access` journal line into `other` before narrowing the CHECK — the line stays, only its code becomes the honest catch-all — takes the right off every bundle and every per-person array, and drops the four tables.

`scripts/check_migration_repairs.py` stage `[59/61]` is the rehearsal, before the final downgrade stage for the reason every stage since `[36/61]` gives. It goes down to `d6a2f8c4b519` (`BEFORE_ACCESSES`) over an empty registry, plants three people there (`ARCHIVED_BEFORE_ACCESSES` — one archived as «Звільнений», one as a trial that ended, one active) and goes up: the four tables, their constraints and the seed are read back, and no list exists for the two archived. It then fills the registry at head (`REGISTRY_AT_HEAD`: an access, a closed and an open holder, an open list with its access step, an `access` journal line, the right granted to one person and revoked from another by hand), goes down over it — every row counted in the log, the line folded into `other`, the right gone from both bundles and from both personal arrays — and up again. `verify_accesses_downgrade` runs in the final block.

### The Google account a Workspace access rotates (`f7c2a9d4b815`)

Item «И-5c» (24.10.2026; `down_revision` `e3b7c9d2a614`). `users.update` needs the account's address, and `shared_accesses` had no column naming it.

- **The column**: `account_address String(254) NULL`, stored lower-case by the service.
- **Repair, then constrain** (invariant 10): every `api_google` row with no address becomes `manual`, counted in the log («Доступів «через Google» без адреси акаунта переведено на ручну зміну пароля: N») — on the plant that is a row the card could not yet give an account to, and it keeps working by hand. Then `ck_shared_accesses_api_google_address` (`rotation <> 'api_google' OR account_address IS NOT NULL`, «Для автоматичної зміни пароля вкажіть адресу акаунта Google») and `ck_shared_accesses_address_format` (`account_address IS NULL OR account_address ~ '^[^@\s]+@[^@\s]+$'`, «Адреса акаунта має вигляд name@domain»), both in `CONSTRAINT_MESSAGES`.
- **The step kind `google`**: `ck_offboarding_steps_kind` widens by one value for «Призупинити акаунт Google: …», the leaver's own account.
- **The downgrade** counts the addresses it drops («Буде втрачено адрес акаунтів Google: N»), folds every `google` step into `drive` with its title and status kept («Кроків «google» переведено в «drive»: N»), narrows the CHECK and drops the two CHECKs and the column.

`scripts/check_migration_repairs.py` stage `[60/61]` is the rehearsal, before the final downgrade stage: down to `e3b7c9d2a614` (`BEFORE_ACCOUNT_ADDRESS`) over an empty registry, two `api_google` rows with no account and a manual one planted (`WORKSPACE_ROWS_WITHOUT_ADDRESS`), up — both repaired and counted, nothing lost, the CHECKs bite; then an address and an open suspension step at head (`ADDRESS_AT_HEAD`), down — counted, the step folded into `drive` and `google` refused — and up again, where the automatic row whose address the way down dropped is made manual once more and counted. `verify_account_address_downgrade` runs in the final block.

## Every refused scan, kept (`scan_refusals`, `c4a8e2f6d913`)

Item «КЯ-2» (25.10.2026; `down_revision` `a9d3f7c1e5b2`). The Redis counters of «СК-2» live a week and keep only the class; this table keeps each refusal for good — the Ш rule, no purge.

- **Columns**: `at` (timestamptz, `now()`), `workplace_id` → `workplaces` SET NULL (`fk_scan_refusals_workplace`) with `workplace_code String(16)` copied, `worker_id` → `workers` SET NULL (`fk_scan_refusals_worker`) with `worker_name String(120)` copied — the holder at that moment, NULL for a free table — `unit_id` → `battery_units` SET NULL (`fk_scan_refusals_unit`), `serial String(10)`, `scanned_text String(64)` (a table sticker's address verbatim, anything else only its shape — never a value that could be a token), `route`, `reason`, `detail String(400) NOT NULL` (the station's sentence), `source`. Copies, because a deleted card or a deleted test pack («КЯ-8») must not take its refusals with it.
- **CHECKs**, each in `CONSTRAINT_MESSAGES`: `ck_scan_refusals_route` (scan / test-result / station-badge), `ck_scan_refusals_reason` (the eight classes of `scan_refusals.REASONS`), `ck_scan_refusals_serial` (NULL or ten digits), `ck_scan_refusals_one_text` (a serial or a text, never both), `ck_scan_refusals_source` (NULL or station / handheld / manual).
- **Indexes**: `ix_scan_refusals_at`, `(worker_id, at)`, `(workplace_id, at)`, `(unit_id, at)` — the period read, the person's card, the table filter, the pack's timeline.
- **Since «СК-20»** (`a6d4f2c8e135`, 30.10.2026): `client_id` UUID NULL, unique where set (`uq_scan_refusals_client_id`, partial), and `http_status` SMALLINT NULL, a 4xx when set (`ck_scan_refusals_http_status`) — so a resend of the same beep is answered with this row and its status. A `rate` row never keeps the id.
- **The write** is `scan_refusals.keep`, in its own session after the request's rolled back, `SET LOCAL lock_timeout = '2s'`, and it never raises. A new table, so there is nothing to repair; the downgrade counts the rows it drops («Буде втрачено записаних відмов сканування: N»).

## The station's id for a beep (`stage_events.client_id`, `a6d4f2c8e135`)

Item «СК-20» (30.10.2026; `down_revision` `c4e7a2d9f316`). A scan the station kept through an outage carries a `client_id`, and a resend must be answered with what the first send wrote, never with a second row (`docs/stations.md`, «Scans that survive an outage»).

- `stage_events.client_id` UUID NULL, `uq_stage_events_client_id` a partial unique index `WHERE client_id IS NOT NULL`; the two `scan_refusals` columns above; `ix_workplace_bindings_workplace_bound (workplace_id, bound_at)` for the first read of a table's closed bindings (`production_reads.binding_at`).
- Every name has its sentence in `CONSTRAINT_MESSAGES`. **No repair**: every column arrives NULL, which the CHECK and both partial uniques accept. The downgrade counts the ids it forgets; the rows stay.

## Corrections of the production book (`stage_event_corrections`, `c9e4a7d2f158`)

Item «КЯ-4» (designed 25.10.2026 on Fable; `down_revision` `c4a8e2f6d913`, «КЯ-2»). The owner: whoever is «груп лидер, управляющий и выше» may put the production book right, and a scan credited to the wrong person — a badge left at a table, a table nobody re-bound — is the commonest thing wrong in it.

- **`stage_event_corrections`** — one row per scan credited to somebody else by hand: `event_id` NOT NULL → `stage_events` (`fk_stage_event_corrections_event`, **RESTRICT** — a scan may not disappear from under its correction, «Сканування з виправленням обліку не можна видалити — виправлення зберігаються назавжди»); `from_worker_id` / `to_worker_id` (SET NULL) with `from_worker_name` (NULL for a scan bound to nobody) and `to_worker_name` as text copies; both post snapshots, `from_specialization_code` / `to_specialization_code`; `reason` String(300), at least five characters after trimming (`ck_stage_event_corrections_reason`, «Причина виправлення — щонайменше 5 символів»); `corrected_at`, `corrected_by_id` (SET NULL) and `corrected_by_name`. `ix_stage_event_corrections_event` is the timeline's read. Every named constraint has its sentence in `CONSTRAINT_MESSAGES`.
- **A correction never rewrites the scan's facts.** The row is the history; the scan's `worker_id` and `specialization_code` are repointed in the same transaction (`production_service.recredit_event`), so every reader of `stage_events` — the norm, «Продуктивність», the board, the cabinet — counts the right person without knowing this table exists. The scan's time, stage, table and pass never move, and nothing here is ever deleted (Ш). A pack with a corrected scan cannot be deleted with its scans: the RESTRICT is the point.
- **`correct_production`** is seeded in four arms (`docs/auth.md`): the builtin «Директор», «Програміст», «Керівник зміни», «Бригадир» and «Старший» by code while `is_builtin`; every bundle holding `manage_production`; the senior bundles (the builtin and the bases of `senior_welder` and `senior_solderer`) with `access_control_panel`, `view_production` and the `production` section — `control_panel_sections` set where it was NULL, appended where a director had narrowed it; and a card's own grant or refusal of `manage_production`, copied for the new right. Each arm is `ON CONFLICT DO NOTHING` or guarded by `NOT … @>`, so a second run changes nothing; `tests/test_production_corrections.py` runs every arm twice on planted bundles and cards.

- **No repair.** The table is new and the seed only adds.
- **The downgrade** counts the corrections it drops (the scans keep the person they were repointed to — what goes is the history of the repoint), drops the table, takes the right off every bundle and both per-person arrays, and takes the door, the read and the section back off the senior bundles, which held none of the three before this file.

## The norm balance resets (`norm_balance_resets`, `f3a9c6e2d814`)

«КЯ-12» (30.10.2026; `down_revision` `a6d4f2c8e135`, «СК-20»). «Скинути баланс з дати…»: the norm balance («КЯ-5», `docs/orders.md`) counts only days on or after the person's latest reset.

- **`norm_balance_resets`** — one row per reset: `worker_id` → `workers` (`fk_norm_balance_resets_worker`, SET NULL, as `paid_days.worker_id`); `reset_from` Date NOT NULL; `reason` String(200), at least three characters after trimming (`ck_norm_balance_resets_reason`, «Напишіть причину скидання балансу — щонайменше 3 символи»); `by_id` (`fk_norm_balance_resets_by`, SET NULL) with `by_name` frozen; `at` TIMESTAMPTZ default `now()`. `ck_norm_balance_resets_from` — `reset_from <= (timezone('Europe/Kyiv', at))::date + 1`: tomorrow in Kyiv at the latest, read from the row's own `at` so the rule does not drift with the clock. `ix_norm_balance_resets_worker_at` on `(worker_id, at)` is every read's «latest row per person». Every named constraint has its sentence in `CONSTRAINT_MESSAGES`.
- **Never edited, never deleted** (Ш): a wrong reset is undone by a newer one with an earlier date.
- **No repair.** The table is new.
- **The downgrade** counts the resets it forgets, drops the index and the table; the balances read as before «КЯ-12».

## Article changes (`unit_corrections`, `d8b3f6a1e472`)

«КЯ-14» (31.10.2026; `down_revision` `f3a9c6e2d814`, «КЯ-12»). «Змінити виріб»: a pack scanned under the wrong article is moved to the right one by hand, with a reason, on the record (the owner, 28.10.2026 — thirteen packs under PRO-3S6P-21700-50S-01 that were 6S3P).

- **`unit_corrections`** — one row per pack moved: `unit_id` NOT NULL → `battery_units` (`fk_unit_corrections_unit`, **RESTRICT** — «Виріб зі зміною виробу не можна видалити — записи про зміну зберігаються назавжди»); `from_battery_id` / `to_battery_id` → `battery_configs` (`fk_unit_corrections_from_battery`, `fk_unit_corrections_to_battery`, SET NULL) with `from_battery_name` / `to_battery_name` frozen in VARCHAR(120); `reason` String(300), at least five characters after trimming (`ck_unit_corrections_reason`, «Причина зміни виробу — щонайменше 5 символів»); `corrected_at` TIMESTAMPTZ default `now()`; `corrected_by_id` (`fk_unit_corrections_corrected_by`, SET NULL) with `corrected_by_name` frozen. `ix_unit_corrections_unit` is the timeline's read, `ix_unit_corrections_corrected_at` a period's. Every named constraint has its sentence in `CONSTRAINT_MESSAGES`.
- **The row is the history; the pack's `battery_id` is the fact.** `services/unit_article.change_battery` writes the row and `UPDATE battery_units SET battery_id = :to WHERE id = :unit AND battery_id = :from` in the same transaction — the `WHERE` on the old article is the race guard (a pack somebody moved first answers «Виріб щойно змінив інший…» and is left alone). Every reader that counts by article — the board, the norm, «Продуктивність», the orders — follows `battery_units.battery_id` without knowing this table exists. Nothing is ever deleted (Ш), except by the programmer's test-pack delete (`production_service.delete_test_unit`), which removes the pack's rows by name in its own transaction and counts them in the journal line («, виправлень артикула: N»).
- **No repair.** The table is new; nothing existing can violate it.
- **The downgrade** counts the records it forgets, drops both indexes and the table; the packs keep the article they were moved to.

## A battery's norms, dated (`battery_norms`, `b4e8c2a6f193`)

«КЯ-18» (31.10.2026; `down_revision` `d8b3f6a1e472`, «КЯ-14»). The owner on card В-47: «только а что будет если норму поменяют на батарею, нужно как то более незавсимо записовать». The four norms were integer columns of `battery_configs` (`norm` the soldering one, `norm_weld`, `norm_assemble`, `norm_test`) with no history, and `norms_service` read them live for whatever day it priced — so a norm typed today re-priced every unpaid day of the norm balance back to the last reset and every past day's percent on the board and the timeline.

- **`battery_norms`** — one row per card, task and date: `battery_id` → `battery_configs` (`fk_battery_norms_battery`, **RESTRICT**); `task` String(16), one of `assembly` / `welding` / `soldering` / `testing` (`ck_battery_norms_task`, `norms_service.TASKS`; **`welding` / `soldering` only since `157880891d9a`, «У-5b»**); `norm` INTEGER NULL with `ck_battery_norms_norm` (`norm IS NULL OR norm > 0`; NULL is «не задана» from that date, a cleared welding, assembly or testing norm) and `ck_battery_norms_soldering` (never NULL for soldering, whose column is NOT NULL); `valid_from` DATE with `ck_battery_norms_valid_from` — `valid_from <= (timezone('Europe/Kyiv', set_at))::date`, the shape of `ck_norm_balance_resets_from`: no future rows, read from the row's own `set_at`; `set_at` TIMESTAMPTZ, `set_by_id` → `workers` (`fk_battery_norms_set_by`, SET NULL) with `set_by_name` frozen; `note` String(200). `uq_battery_norms_from (battery_id, task, valid_from)` is the natural key and the index every read uses; a second write for the same day replaces that day's row (`INSERT … ON CONFLICT DO UPDATE`, invariant 8). Every named constraint has its sentence in `CONSTRAINT_MESSAGES`.
- **The norm on a day** is `services/battery_norms.py` and nowhere else (`norms_on`, one `DISTINCT ON (battery_id, task)` query ordered `valid_from <= day` DESC, then `valid_from` DESC among the started rows, then `valid_from` ASC): «Щ»'s rule for a salary amount (`services/pay_rates.py`), one rule for both tables — the row with the **greatest `valid_from` not after the day**, else the **earliest** row; `uq_battery_norms_from` leaves no ties. A correction lasts until the next dated change, as a salary rate does: the seed, then «діє з 10.11» = Z (set 10.11), then on 20.11 a slice of October, «діє з 15.10» = X and «діє з 20.10» = Y, give X for 15–19.10, Y for 20.10–09.11 and Z from 10.11 on. «КЯ-18» first shipped to dev with «the row set last» (today became Y, the 10.11 change silently lost); «КЯ-18b» (31.10.2026, P-50, card В-70 ★ b) restored the rule. A day before every row is priced by the earliest row, so where a task's **first** row starts moves no day's price — only whether a correction typed later reaches today. «КЯ-18c» (01.11.2026, P-52, card В-72 ★ a): with no date typed, `set_norm` dates a task's first row at the floor (`HISTORY_FLOOR`) and every later one Kyiv today; a typed date is checked (`check_valid_from`, the future and before-the-floor refusals) and kept. Before it a new card's rows were dated the creation day, so a correction «діє з» four days back typed the same week was cut by them and the card kept the creation number while the journal said «20 → 24». A correction dated behind a newer dated row still ends where that row starts — the rule — and the card names it: `card_norms` carries per task in `in_force` a `correction` `{norm, from, to}` when the task's row written last (greatest `set_at`, ties by `id`) has started and is not the row in force today — `from` its `valid_from` (null at the floor), `to` the day before the next row by date — else null; the card prints «виправлено: 20 з 29.10 по 31.10». `norms_service._cards(day)` reads it, so `norm_balance` and every day percent follow without a change of their own; a paid day stays frozen as before.
- **The column is today's cache.** `battery_norms.set_norm` writes the row, then reads the norm in force today back from the rows (`in_force_on(today)`) and writes **that** into the card's column, in one transaction — not the value just written: a correction behind a newer dated change ends at that change and leaves the column alone. `cache_drift` lists any card where it does not, and `tests/test_battery_norms.py` holds it at zero after create, update and import. Every screen that shows today's norm — the pickers, the current battery, the station, the xlsx comparison — keeps reading the column («today» in a `«КЯ-18»` comment at each site); only a reader that prices a day reads the rows («a day»). A card with no row for a task (a fixture, raw SQL — every writer in this repository goes through `set_norm`) is read from its column, today's behaviour. `test_every_norm_column_read_is_classed` fails on a new reader of the columns until it is classed.
- **The writers.** The card (`director_batteries.create/update`): a changed norm is written from the request's `norm*_valid_from`, or with none from `set_norm`'s default (the floor for a task's first row — every norm of a new card, a first welding norm on an old one — else Kyiv today; «КЯ-18c»); a past date is an explicit correction and its journal line says so — «Змінив норму паяння батареї «X»: 20 → 24, діє з 15.10.2026 — виправлення заднім числом»; a future date is refused («Дата «діє з» не може бути пізнішою за сьогодні …») before any row is written, and so is a date before the floor («Дата «діє з» не може бути раніше 01.01.2020», a typo guard in the service — no CHECK); a date beside an unchanged norm writes nothing. The importer: `docs/battery-import.md`. The delete of a card nothing was recorded against removes its rows by name (the RESTRICT is the point elsewhere) and counts them in its journal line.
- **The seed — repair, then constrain** (invariant 10). One row per card per task whose column is set, `valid_from` = **2020-01-01, the floor of the record** (`battery_norms.HISTORY_FLOOR`), `set_by_name` «картка батареї», `note` «перенесено з картки», `set_by_id` NULL. Every day reads the seed until the first dated change: exactly the behaviour before «КЯ-18», no history invented; and a correction dated before the migration day is not cut by the seed. The route sends a row at the floor as `valid_from: null`, and the card prints «від початку обліку». Since «КЯ-18c» every first row `set_norm` writes with no date typed runs from the same floor (a new card, a card's first norm for a task, an import onto a task with no row); a second floor row for a task cannot happen, as the floor is written only when the task has no row, and `ck_battery_norms_valid_from` holds (the floor is before any `set_at`). No migration: the seed was already at the floor. **Amended in place on 31.10.2026 while unshipped** («КЯ-18b», the «Р-23» / «Ж-6» precedent; the file had been rehearsed on a plant dump, never applied there): the seed was first dated the migration's Kyiv day, which is what pushed the builder to «the row set last». A soldering norm of zero or below has no row the CHECK accepts; such a card is counted in the log («карток із нормою паяння 0 або менше, лишених на картці: N») and left to its column, which reads it as «не задано» as it always did. `check_migration_repairs.py` stage `[63/64]`: down to `d8b3f6a1e472` (`BEFORE_DATED_NORMS`), a card with four norms, one with the soldering norm alone and one with a zero (`DATED_NORM_CARDS`), up — four rows, one, none, each at the floor, each column equal to the row in force today (the greatest `valid_from` ≤ today, read in SQL), the seed's names, five refusals; down — counted, the columns kept; up again — the same rows, not doubled.
- **The downgrade** counts the rows it forgets («Буде втрачено рядків історії норм батарей: N») and drops the table; the columns hold today's values, so every screen reads as before.

## Norms for welding and soldering only (`157880891d9a`)

«У-5b» (13.11.2026; `down_revision` `c2e8a4f6b913`). The owner, 07.11.2026 14:45: «у нас на этапе сборки нормы нет … лучше полностью убрать норму для сборки … только у пайки и сварки»; approved 12.11.2026 (plan P-91 §7). The assembly and the ВТК norms are **removed, not made optional**: a hidden nullable column is a trap for the next card import. Assembly and ВТК keep their scans, counts, credit and the station's count; they lose only the norm and what is computed from it.

- **Census first.** The migration counts the cards with `norm_assemble` or `norm_test` set and the `battery_norms` rows for `assembly` or `testing` — any row, a NULL norm included, because a row is somebody's dated act. If either count is above zero it **raises** (`RetiredNormsInUseError`) with both counts and changes nothing: the removal waits for the owner's word on that data. No repair is invented for it.
- **Then** it drops `ck_battery_configs_norm_assemble`, `ck_battery_configs_norm_test` and both columns, and narrows `ck_battery_norms_task` to `welding` / `soldering` (`models.BATTERY_NORM_TASKS`, `core/norms.NORM_TASKS`). The two dead keys left `CONSTRAINT_MESSAGES`; `ck_battery_norms_task` keeps its sentence.
- **The downgrade** re-adds both columns nullable with their CHECKs and widens the task CHECK to four; it restores no values (there were none to drop).
- **The harness.** `scripts/check_migration_repairs.py`'s broken database carries assembly and testing norms by design (9981's «40», the orders rehearsal's testing norm of 30, «КЯ-18»'s seed of both), so every earlier stage climbs to `BEFORE_TWO_NORMS` (`c2e8a4f6b913`), and stage [69/73] meets that data at head: refused over cards and rows, refused over rows alone, nothing changed; cleared as the owner's word would; up, down and up again.
- **What stays four.** The credit and stage task lists (`core/norms.Task`, `STAGES`, `STATION_KINDS`, `CREDIT_TASKS`) and `norms_service.TASKS`, the day's task blocks: an assembler's and a tester's day keeps its counts with `percent: null`. `battery_import.py` never read the two columns.

## The scanned stages and the stage an order shipped by (`a9d3f7c2e514`)

«ЗВ-0a» (13.11.2026; `down_revision` `157880891d9a`). The owner, 12.11.2026: an order closes by any stage while the plant lacks scanners for every bench (card В-111 ★ a). The rule itself lives in `core/route.py`; the schema holds only what the rule reads.

- **`production_settings.scan_assembly`, `scan_welding`, `scan_soldering`, `scan_testing`** — BOOLEAN NOT NULL, server default `true`, so the plant wakes up on today's route. `ck_production_settings_route_not_empty` (`scan_assembly OR scan_welding OR scan_soldering OR scan_testing`), its sentence «Потрібен хоча б один етап зі сканером.» in `CONSTRAINT_MESSAGES`.
- **`production_orders.shipped_stage`** — TEXT NULL, the last ticked stage at the moment of the shipment (`assembled` / `welded` / `soldered` / `ready`, `ck_production_orders_shipped_stage`, «Невідомий етап відвантаження.»). NULL — shipped before the setting — reads as `ready`; nothing is back-filled. A shipped order is read by `Route.through(shipped_stage)`, so a later route change never reopens it.
- **Repair, then constrain.** The columns are added `IF NOT EXISTS`: a column somebody added by hand is adopted — a NULL tick becomes `true` and the column NOT NULL with its default, a settings row with nothing ticked gets all four back, a `shipped_stage` outside the four is cleared — each counted in «[МІГРАЦІЯ] Етапи зі сканером: …» before its CHECK is created. The downgrade drops both CHECKs and the five columns and counts the shipped stages it forgets.
- **The harness.** Stage [70/73] runs after [69/73] has brought the two norms to head: down to `157880891d9a`, the five columns planted nullable and default-less with nothing ticked and an unknown shipped stage, up (repaired, counted, both CHECKs and NOT NULL bite), down (the kept stage counted), up again over a NULL tick (only the NULL counted).

## The scan stages on each order (`production_orders.scan_*`, `b8f4d2e6a917`)

«ЗВ-5» (06.12.2026; `down_revision` `a4e7c2b9d153`; plan P-183 S1). The owner: the ticks leave the plant's settings and sit on each order, every work stage ticked from the start. The rule stays in `core/route.py`; `services/order_route.py` maps the five columns onto it.

- **`production_orders.scan_assembly`, `scan_welding`, `scan_soldering`, `scan_testing`, `scan_packing`** — BOOLEAN NOT NULL, server default `true` for the four work stages and `false` for packing (a new order is the line itself; packing is a tick an order adds where the plant packs by scan). `ck_production_orders_route_not_empty` (at least one), its sentence «Позначте хоча б один етап зі сканером» in `CONSTRAINT_MESSAGES` — the same words the service refuses with before the database sees the row.
- **Repair, then constrain, in the same migration.** The columns are added `IF NOT EXISTS` and nullable, a CHECK of the same name somebody made by hand is dropped, then: an order `placed` or `cancelled` whose five ticks are all NULL (a column just added) takes the plant's ticks of that moment (`production_settings.scan_*`), a `shipped` one with all five NULL every stage up to its `shipped_stage` (NULL = through «ВТК», `Route.through`), a NULL tick left after that its column default, a row with every tick off the plant's ticks — each counted in its `[MIGRATION]` line — and only then the defaults, NOT NULL and the CHECK. `production_settings.scan_*` stay (a rollback runs the old image on the new schema); «ЗВ-5c» drops them.
- **The downgrade** drops the CHECK and the five columns and counts the orders whose route was anything but the four work stages — what it forgets.
- **The harness.** Stage `[80/82]` goes down to `a4e7c2b9d153`, plants under a plant route of «Збірка · ВТК» an order in work, a cancelled one and three shipped ones (by «Збірка», with no stage, by «Пакування»), and migrates: the placed and the cancelled read the plant's ticks, the shipped ones their stages up to their stage, the CHECK and NOT NULL bite and a new row takes the four work stages. Down again, the five columns made by hand nullable and default-less with a CHECK of the same name that allows anything, NULL ticks beside set ones and a row with every tick off; up: the NULL ticks take their defaults, the empty row the plant's route, the real CHECK replaces the false one. The planted rows and the plant's ticks are put back for the stages after it.

## The plant-wide ticks dropped (`production_settings.scan_*`, `c3f8a1d6e924`)

«ЗВ-5c» (10.12.2026; `down_revision` `c5e9a3d71f24`, «ПМ-1a»; plan P-183 S5). One release after «ЗВ-5» reached the plant (run 451) nothing reads the plant's row of ticks, so it goes.

- **Dropped:** `ck_production_settings_route_not_empty` (its sentence leaves `CONSTRAINT_MESSAGES` with it) and `production_settings.scan_assembly`, `scan_welding`, `scan_soldering`, `scan_testing`, `scan_packing`. Every statement is `IF EXISTS`, so a database where somebody already dropped a column or the CHECK by hand migrates all the same. The `[MIGRATION]` line says whether the plant's row held a route other than the whole line — the one thing this revision forgets, and nothing has shown it since «ЗВ-5». The row is read as `to_jsonb(s)` so a column already gone is absent, not a failed SELECT.
- **The downgrade** re-adds the five columns NOT NULL with their old defaults (the four work stages `true`, packing `false` — the whole line, which «ЗВ-5»'s image reports anyway) and the CHECK, so a rollback image starts and the revisions below narrow or drop the CHECK as they always did.
- **The harness.** The stages that read or plant the plant's ticks above their own revision — `[70/86]` («ЗВ-0a»), `[73/86]` (packing) and `[80/86]` («ЗВ-5») — now stop at `c5e9a3d71f24` to read them, then go on to head. Stage `[85/86]` checks the columns and the CHECK gone at head, goes down (the whole line back, the CHECK refusing no tick), plants a route of «Збірка» alone and drops `scan_packing` and the CHECK by hand, and goes up over that: the forgotten route is named and nothing fails.

## The truck as a row, and its waybill (`production_order_trucks`, `f2b7d9c4a518`)

«ЗВ-6» (07.12.2026; `down_revision` `b8f4d2e6a917`; plan P-183 T1, T3). One truck was the rows one press wrote alike; now it is a row that carries the waybill («ТТН») and its scans. What it means on the page: `docs/orders.md` «A truck is a row».

- **`production_order_trucks`** — `order_id` → `production_orders` CASCADE (`fk_production_order_trucks_order`), `number` SMALLINT ≥ 1 (`ck_production_order_trucks_number`) unique per order (`uq_production_order_trucks_order_number`), `sent_at` TIMESTAMPTZ, `waybill_number` VARCHAR(40) NULL and never blank when set (`ck_production_order_trucks_waybill`, `char_length(btrim(…)) >= 1`), `waybill_by_name`, `waybill_at`, and `uq_production_order_trucks_id_order` on `(id, order_id)` for the composite keys below.
- **`production_order_shipments.truck_id`** — NOT NULL, `(truck_id, order_id)` → the truck's `(id, order_id)` (`fk_production_order_shipments_truck`, NO ACTION), index `ix_production_order_shipments_truck`. A row cannot ride another order's truck; an order's delete cascades through all three tables.
- **`production_order_files.truck_id`** — NULL-able, the same composite key (`fk_production_order_files_truck`; MATCH SIMPLE, so the order's own papers with NULL are unchecked), index `ix_production_order_files_truck`; `ck_production_order_files_kind` gains `waybill`, and `ck_production_order_files_waybill_truck` holds `(kind = 'waybill') = (truck_id IS NOT NULL)`. Every constraint has its sentence in `CONSTRAINT_MESSAGES`.
- **Repair, then constrain, in the same migration.** Both columns are added `IF NOT EXISTS`, a key, CHECK or index of the same name made by hand is dropped, a `truck_id` naming no truck of its own order is cleared (counted), and a `waybill` file left without a truck becomes `other` (counted). Then one truck per distinct `(order_id, shipped_at, shipped_by_id, coalesce(note, ''))` of the rows still without one, numbered per order by `shipped_at` then the group's lowest row id (`ROW_NUMBER()` in an UPPER_CASE constant, `tests/test_sql_surface.py`); the rows are linked by joining the same groups back to their truck on `(order_id, number)`, the sender compared `IS NOT DISTINCT FROM`. Only then NOT NULL, the keys, the CHECKs and the indexes. The `[MIGRATION]` line says how many trucks were made, rows linked, values cleared and files turned to `other`.
- **The downgrade** deletes the waybill files (counted — the old kind CHECK cannot hold them), counts the trucks that forget their number, drops the files' key, CHECKs, index and column and restores the old kind CHECK, then the shipments' key, index and column, then the table.
- **A rollback after the deploy is not clean.** The old image on the new schema cannot write a shipment row — it does not know `truck_id`, which is NOT NULL — so «Відправити» and «Відвантажено» fail until the schema goes down too; and an order with a waybill scan breaks the old panel's zod (`kind` outside `invoice | other`) on that order's page. The schema does not go back with the image: the way out is a forward build (`docs/ci.md`, «A rollback after a migration»). `alembic downgrade` is not the cure, it deletes the scans.
- **The harness.** Stage `[81/82]` plants at head a truck with a waybill number, a scan and an invoice beside it, and goes down to `b8f4d2e6a917`: the scan deleted and counted, the number counted, the invoice kept, the old kind CHECK back. Below, it plants shipment rows of six sendings on one order (two articles on one press, two presses at one moment by two senders, a press with a voided row and no sender, a press differing only by its note) and one on a second order, a hand-added `truck_id` naming no truck on a row and on a file, and a waybill file with no truck under a dropped kind CHECK; up: one truck per sending, numbered by moment then lowest row id, each repair counted, and NOT NULL, the composite keys, the number's key and both CHECKs bite. Stage `[72/82]` (the shipments' own stage) now writes the truck its carried rows ride.

## The management shift (`shifts.is_management`, `e7b3d9f2a614`)

«Х-10» (29.10.2026). A manager's override of a person no shift of the date holds, written while the manager's own shift is a draft with a real crew, has nowhere honest to go: the crew's draft would carry it into a statement the foreman has not handed in, and a new shift of the manager's own is impossible beside the draft (`uq_shifts_foreman_date`). So each date may have **one management shift**: `is_management = true`, `foreman_id NULL`, `closed`, `submitted_at NULL`.

- `uq_shifts_management_date` — a **partial** unique index on `(date) WHERE is_management`, so `services/own_shift.management_shift` creates it with `INSERT … ON CONFLICT (date) WHERE is_management DO NOTHING` and two concurrent overrides land in the same row (invariant 8). `uq_shifts_foreman_date` does not cover it: its `foreman_id` is NULL, and NULLs are distinct.
- `ck_shifts_management_shape` — `NOT is_management OR (foreman_id IS NULL AND status IN ('closed', 'exported'))`: a management shift is never a draft and never anybody's, so no panel opens it and the 17:40 claim takes it like any closed shift.
- The column is `NOT NULL DEFAULT false`, so every existing row is an ordinary shift and nothing needed repairing. The downgrade counts the management shifts it turns into ordinary foreman-less ones and says so; their rows stay.

The same migration seeds `correct_exported_day` (`docs/auth.md`). `tests/test_own_shift.py`.

## When the shift starts (`production_settings.shift_start`, `seat_notice_minutes`, `e4a7c2f91d58`)

«ТГ-1», 05.11.2026. `shift_start` (TIME NOT NULL DEFAULT 08:45) and `seat_notice_minutes` (INTEGER NOT NULL DEFAULT 30) on the one settings row, read by `services/seat_notice.py` and set on «Система». Three named CHECKs, each with its sentence in `CONSTRAINT_MESSAGES`: `ck_production_settings_shift_start` (06:00 to 18:59, whole minutes), `ck_production_settings_seat_notice` (5 to 240, and so no value that turns the message off, on the owner's word), and `ck_production_settings_seat_notice_window` (`start − N` not before 06:00, the hour the job starts sending: a message that could never go at its own time would be a setting that lies). The third is safe from `TIME` arithmetic's wrap at midnight because the first two keep `start − N` at 02:00 or later.

Nothing to repair: both columns arrive with defaults that pass all three. `assigned_by_id` needs no migration although the design said one, because a plan's assignment is a list inside `canvas_documents.items` and the key lives there; see `docs/shifts-and-exports.md`. `stock_prediction.py`'s 08:45 is unchanged.

## The quality signals and the idle floor (`quality_alerts`, `bb9d82922acd`)

«АВ-1» and «АВ-2», 06.11.2026 (P-78). One migration after `e4a7c2f91d58`.

- **Three thresholds on the settings row**, INTEGER NOT NULL with server defaults: `defect_alert_percent` 10 (`ck_production_settings_defect_alert_percent`, 1..50), `defect_alert_window_days` 7 (`ck_production_settings_defect_alert_window`, 1..31), `refusal_streak` 3 (`ck_production_settings_refusal_streak`, 2..10). Set on «Якість» by `production_service.set_quality_alerts` (MANAGE_PRODUCTION), journaled «Сигнали якості: …» with only what moved.
- **The idle floor drops from 30 to 15 minutes.** `ck_production_settings_idle_after` is dropped and re-created under its own name as 15..480, after a clamp that brings any hand-typed value into the range and counts it («виправлено значень N»). The downgrade raises a value under 30 back to 30 (counted) before it restores 30..480.
- **`quality_alerts`**: one row per signal sent — `at` timestamptz `now()`, `kind` String(8) (`ck_quality_alerts_kind`: person / article / streak), `worker_id`, `battery_id`, `workplace_id` each SET NULL (`fk_quality_alerts_worker`, `fk_quality_alerts_battery`, `fk_quality_alerts_workplace`), `window_days` SMALLINT NULL (the streak has none), `defects` NOT NULL (the refusals, for a streak), `total` NULL and `percent` NUMERIC(5,1) NULL (a share only), `threshold` NOT NULL, `text` String(1000) NOT NULL (the line as sent, unescaped — the record outlives the card it names), `recipients` (`ck_quality_alerts_recipients` ≥ 0; 0 is a signal nobody could be told, kept anyway).
- **Indexes**: `ix_quality_alerts_at` for the period list and the digest's count; `ix_stage_events_workplace_scanned (workplace_id, scanned_at)` for the streak's «last accepted scan at this table».
- Every name above has its sentence in `CONSTRAINT_MESSAGES`. The downgrade counts the signals it forgets. Proven on a broken base by stage [66/67] of `scripts/check_migration_repairs.py` (an idle value of 5 is clamped to 15 and counted; the downgrade raises 20 to 30).

## The premium for exceeding the norm (`premium_payouts`, `premium_paid_days`, `f6b3d8a2c917`)

«ПР-1» and «ПР-4», 07.11.2026 (P-85). One migration after `bb9d82922acd`. The rule and its surfaces: `docs/shifts-and-exports.md` «Премія за перевиконання норми».

- **Two columns on `payroll_settings`.** `premium_coefficient` NUMERIC(4,2) NOT NULL DEFAULT 1.30, `ck_payroll_settings_premium_coefficient` 1.00..3.00 («Коефіцієнт премії — від 1,00 до 3,00»); `premium_from` DATE NULL — the switch: NULL is off, and **the migration leaves it NULL**, so the deploy moves no money. `piece_bonus_threshold` stays and is now «Премія від»; its CHECK `ck_payroll_settings_bonus_threshold` (100..200) is dropped and re-created under its own name after a clamp, and its sentence reads «Премія від» since this migration.
- **`piece_bonus_enabled` is dropped** («ПР-4»): the retired piece bonus's switch, read by nothing. The upgrade prints whether it was on. The downgrade gives it back, `BOOLEAN NOT NULL DEFAULT false`. `battery_role_bonuses` is untouched — its rows stay, read by nothing.
- **`premium_payouts`**: one premium handed over — `worker_id` RESTRICT (`fk_premium_payouts_worker`: a person with a receipt is archived, never deleted), `date_from`/`date_to` (`ck_premium_payouts_dates`, to ≥ from), `base_amount` NUMERIC(12,2) (Σ Δ rounded once), `coefficient` NUMERIC(4,2) (`ck_premium_payouts_coefficient`, frozen), `amount` NUMERIC(12,2) (`ck_premium_payouts_amount` ≥ 0), `percent` NUMERIC(6,1), `days_count` (`ck_premium_payouts_days` > 0), `paid_by_id`/`voided_by_id` SET NULL, `paid_at` timestamptz `now()`, `voided_at`, `void_reason` String(200), `note` String(500). The void is a status: `ck_premium_payouts_void` — no reason on a live receipt, and a reason of at least 3 characters after `btrim` on a voided one. Indexes `ix_premium_payouts_worker_paid (worker_id, paid_at)` (a person's receipts) and `ix_premium_payouts_paid_at` (the workbook's «by paid_at»).
- **`premium_paid_days`**: a line per settled day — `payout_id` CASCADE, `worker_id` RESTRICT, `day`, `percent` NUMERIC(6,1) NULL (NULL on a debit-only day), `hours` NUMERIC(6,2) (`ck_premium_paid_days_hours` ≥ 0), `rate_amount` NUMERIC(10,2) (`ck_premium_paid_days_rate` > 0), `delta_amount` NUMERIC(12,2), `void` BOOLEAN NOT NULL DEFAULT false, mirrored from the receipt in the void's transaction.
- **One live premium per day**: the partial unique index `uq_premium_paid_days_worker_day_live (worker_id, day) WHERE NOT void` («Цей день уже оплачено премією»). The payout inserts its lines `ON CONFLICT DO NOTHING` against it with `index_where=text("NOT void")` — word for word: Postgres picks a partial index by implication, and `void IS false` does not imply `NOT void` to it («there is no unique or exclusion constraint matching the ON CONFLICT specification»).
- **Repair, then constrain.** A coefficient added by hand is adopted: NULL becomes 1,30 and a value outside the range is clamped, each counted; a `premium_from` somebody typed is cleared and counted; a threshold outside 100..200 is clamped and counted. Every name above has its sentence in `CONSTRAINT_MESSAGES`. The downgrade counts the receipts and lines it forgets. Proven on a broken base by stage [67/69] of `scripts/check_migration_repairs.py` (250 clamped to 200, 0,50 to 1,00, a typed date cleared, the old switch on and reported; every CHECK and the partial index bite; down counts one receipt and two days).

## A part's name and layer as data (`part_rules`, `layer_labels`, `catalog_stage_views`, `c2e8a4f6b913`)

«Р-25g-a», 07.11.2026. One migration after `f6b3d8a2c917`. The rule they serve: `docs/3d-models.md` «Names, layers and views as data (Р-25g)».

- **`part_rules`**: one rule per row — `scope` String(5) plant / card with `battery_id` NULL for the plant and set for a card (`ck_part_rules_scope`; `fk_part_rules_battery` CASCADE: a card's rules go with the card), `match_kind` name / appearance / node (`ck_part_rules_match_kind`; `ck_part_rules_card_only_kinds`: only a name may be the plant's), `match_key` String(300) not blank (`ck_part_rules_match_key`), `media_sha` String(64) — set exactly for a node rule (`ck_part_rules_media_sha`), and it is the sha of the BIN chunk, not of the file, because the file's sha changes at every publish while the geometry does not — `layer_code` NULL or one of the nine (`ck_part_rules_layer_code`), `name_uk` NULL or 1–60 characters after `btrim` (`ck_part_rules_name_uk`), `state` draft / live (`ck_part_rules_state`), `created_by_name`, `created_at`, and `retired_at` / `retired_by_name` set together (`ck_part_rules_retired`). Never DELETEd by the application.
- **One unretired rule per key and state**: the partial unique index `uq_part_rules_key (scope, battery_id, match_kind, match_key, state) WHERE retired_at IS NULL`, `NULLS NOT DISTINCT` so two plant rules (both `battery_id` NULL) collide. The service inserts against it with `pg_insert … ON CONFLICT DO NOTHING` and `index_where=retired_at IS NULL`; a retired row frees its key and stays. One live and one draft rule may coexist for a key: the publish retires the live one and turns the draft live.
- **`layer_labels`**: the nine layers' Ukrainian labels — `code` String(20) PK, one of the nine (`ck_layer_labels_code`), `label_uk` 1–40 characters after `btrim` (`ck_layer_labels_label`), `updated_by_name` NULL for a seeded row, `updated_at`. Seeded with the nine labels of `core/battery_layers.LAYERS`, `ON CONFLICT DO NOTHING`. The nine codes live in `database/models.LAYER_CODES_SQL`; a test holds them equal to the classifier's.
- **`catalog_stage_views`**: a stage's view of a card's layers — `battery_id` CASCADE NOT NULL (`fk_catalog_stage_views_battery`), `stage` assembly / welding / soldering / testing (`ck_catalog_stage_views_stage`), `layers` JSONB whose every key is one of the nine and every value shown / ghost / hidden (`ck_catalog_stage_views_layers`), `updated_by_name`, `updated_at`; one row per card and stage (`uq_catalog_stage_views_battery_stage`). The table only; the screen that writes it is a later batch.
- **Repair, then constrain.** A `layer_labels` made by hand is adopted: a code outside the nine is dropped and a blank or over-long label reset to the seed, each counted («підписів скинуто до початкових N, кодів поза дев'ятьма відкинуто M»); a label a person typed within the limits is kept. Every name above has its sentence in `CONSTRAINT_MESSAGES`. The downgrade drops the three tables and counts the rules and stage views it forgets. Proven on a broken base by stage [68/69] of `scripts/check_migration_repairs.py` (a blank label and a tenth code repaired and counted, a person's label kept, the six missing seeded; every CHECK and the partial index bite, and a retired rule frees its key; down counts two rules and one view; up again repairs nothing).

## Shipments by the truck (`production_order_shipments`, `c7e2a9f4b318`)

«ЗВ-1», 15.11.2026. One migration after `b8d4f2a6c913`. The rule and its surfaces: `docs/orders.md` «Shipments by the truck».

- **The item belongs to its order, in the schema.** `uq_production_order_items_id_order (id, order_id)` on `production_order_items` — redundant with the primary key, there only so a composite foreign key can point at it — and `fk_production_order_shipments_item (item_id, order_id) → production_order_items (id, order_id)` NO ACTION («Цього виробу немає в замовленні, або для нього вже є відправки — оновіть сторінку замовлення»). A row naming another order's line cannot exist; an order's delete cascades through `fk_production_order_shipments_order` (CASCADE) and the items alike, while deleting an item that has shipments is refused (the correction's sentence says it first).
- **The table.** `quantity` (`ck_production_order_shipments_quantity` 1..100 000), `shipped_at` timestamptz NOT NULL, `shipped_by_id` / `voided_by_id` SET NULL with the names kept beside them (`shipped_by_name` String(120) NOT NULL DEFAULT '', `voided_by_name` String(120)), `note` String(300), `voided_at`, `void_reason` String(300). The void is a status, never a DELETE: `ck_production_order_shipments_void` — no reason on a live row, a reason of at least one character after `btrim` on a voided one. The partial index `ix_production_order_shipments_order_live (order_id, item_id) WHERE voided_at IS NULL` serves the sums every read takes. Nothing is stored about `shipped`, `on_shelf` or `remaining`: they are summed on read.
- **The carry.** Every order already `shipped` with no row yet gets one row per article at its full quantity, its `shipped_at` (or `now()`), `left(shipped_by_name, 120)` and the note «Відвантажено цілим замовленням до відправок частинами» — so `remaining` reads 0 and the order stays closed. Counted: «рядків відправок для вже відвантажених замовлень перенесено N». An order that already has a row is skipped.
- **Down** counts the rows it forgets and drops the index, the table and the unique key.
- **The harness.** Stage [72/74] of `scripts/check_migration_repairs.py`: down to `b8d4f2a6c913`, plant a shipped order and an order in work, up (the shipped order carried at its full quantity, the order in work untouched; the composite key, both CHECKs bite), down (the rows counted), up again (carried again, one row), the planted rows removed.

## Packing, the fifth route stage (`production_settings.scan_packing`, `e3c9a5d1f742`)

«ЗВ-3», 15.11.2026. One migration after `c7e2a9f4b318`. The rule and its surfaces: `docs/orders.md` «Packing, the fifth stage», `docs/stations.md` «Five kinds of table».

- **Five CHECKs widen, none narrows.** `ck_battery_units_stage` gains `packed` after `ready`; `ck_stage_events_stage` gains the event `packed`; `ck_workplaces_station_kind` gains `packing`; `ck_production_orders_shipped_stage` gains `packed`; `ck_production_settings_route_not_empty` is rewritten over five flags (its Ukrainian sentence in `CONSTRAINT_MESSAGES` is unchanged — «Потрібен хоча б один етап зі сканером.» — so a save with no tick is a 422 with that sentence, never a 500). No row the old CHECKs admit is refused by the new ones, so there is nothing to repair before constraining; the column `scan_packing` is added `IF NOT EXISTS`, a hand-made NULL becomes false and is counted («порожніх позначок пакування заповнено N»), then NOT NULL DEFAULT false — the deploy ticks nothing.
- **Left alone, with why.** `uq_stage_events_unit_stage_pass` does not take `packed`: a packed pack re-checked at «ВТК» goes back to `ready` and is packed again on the same pass, like a repeated verdict, and the pack's row lock already refuses a second beep. `ck_catalog_stage_views_stage` stays the four kinds — a 3D view per stage is for the benches that build a pack. `ck_battery_norms_task` stays welding and soldering — packing has no norm.
- **Down narrows, so it repairs first and counts each repair:** a `packed` pack back to `ready` (it was checked before it was packed), the `packed` scans deleted (calling them a verdict would invent a test), a packing table's kind cleared, an order shipped by `packed` read by `ready`, a route of packing alone given the four back — «[МІГРАЦІЯ] Пакування як етап прибрано: …» — then the CHECKs narrow and the column goes.
- **The harness.** Stage [73/74]: at head plant a packed pack with its verdict and its packing scan, a packing table, an order shipped by `packed` and a route of packing alone; the CHECKs still refuse a stranger and a route with no tick; down (all five repairs counted, the verdict kept, the column gone, `packed` refused again), up again (the tick back, unticked), the planted rows removed.

## The door from home (`home_sessions`, `auth_settings`, `a4d8f2c6e913`)

«СК-45», 16.11.2026. One migration after `e3c9a5d1f742`. The rule and its surfaces: `docs/auth.md` «Вхід з дому».

- **`workers.home_password_hash`, `home_password_set_at`, `home_password_chat_id`** - the bcrypt of the home password, when, and the chat bound at that moment; all three or none (`ck_workers_home_password_whole`). **`workers.tg_bound_at`** (nullable timestamptz) - when `tg_chat_id` last became a chat, stamped by both bind sites (`telegram_binding.write_binding` when the chat changes, for the bot and the site's bind code alike, `undo_promotion_password`); the door needs `home_password_set_at >= tg_bound_at`, because a private chat's id is the person's own and comes back unchanged after a clear. NULL (bound before the column) passes; a value is never repaired, a wrong one only shuts a door. **`home_sessions`** - one row per phone signed in from home; the cookie names its `jti` (`uq_home_sessions_jti`), `expires_at > created_at` and «a revoked row names why» are CHECKs, `fk_home_sessions_worker_id` cascades, `ix_home_sessions_worker_id(worker_id, created_at)`. **`auth_settings`** - one row (`ck_auth_settings_singleton`), `home_login_enabled` default false, written `ON CONFLICT DO NOTHING`. Every name has its sentence in `CONSTRAINT_MESSAGES`.
- **Up repairs before it constrains:** the columns are adopted where somebody added them; a hash that is not bcrypt-shaped clears the whole triple (a hand-made value is most likely the password itself), types are normalised (a naive time read as Kyiv's), any incomplete triple is cleared, then the CHECK — each counted by id and payroll number, never by value. A hand-made `home_sessions` is dropped with its rows (no cookie can name them); a hand-made `auth_settings` keeps row 1's value and loses the rest.
- **Down** drops both tables and the four columns: every home password and session goes, the door is shut; nothing on the floor reads them.
- **The harness.** Stage [74/78]: down to `e3c9a5d1f742`, the four columns added by hand in the wrong types (a naive `tg_bound_at` among them) with a plain password, a whole bcrypt-shaped triple and one without its chat, a `home_sessions` with a row no server issued, an `auth_settings` turned on by hand with a second row; up (both repairs counted and the password never printed, the whole triple kept with its time read as Kyiv's, `tg_bound_at` timestamptz with its time read as Kyiv's, the session gone, the switch still on, the extra row gone, three constraints bite), the planted values cleared.

## «Оформлення» by date (`worker_employment_kinds`, `f1c7a3e9b258`)

«Ж-9», 16.11.2026, P-138 D2/D3. One migration after `a4d8f2c6e913` («СК-45»). The card's
`employment_kind` says what a person is filed as today; a list by kind for a
past day needs what they were filed as THEN, so the kind gets a dated table in
the shape of `worker_pay_rates`: `worker_id` (CASCADE), `kind` (NULL =
«не вказано», else the three of `ck_worker_employment_kinds_kind`),
`valid_from`, `set_at`, `set_by_id` (SET NULL) and `set_by_name`;
`uq_worker_employment_kinds_from` keeps one row per person and date. The four
constraint names have Ukrainian sentences in `CONSTRAINT_MESSAGES`.

- **The rule** (`services/employment_history.resolve`): the greatest
  `valid_from` not after the day; a day before every row takes the earliest
  row; no row is «не вказано». `1970-01-01` (`SINCE_BEFORE_RECORDS`) stands for
  «before any record» and is never shown.
- **The table is the office's current statement** (P-154 B1, wave 2 of
  17.11.2026), not an append-only log: who filed what and when lives in
  `worker_journal` / `admin_action_logs`. It has exactly two moves, both in
  `employment_history`: `record` (an `ON CONFLICT` upsert on the natural key,
  invariant 8; the caller commits) and `refile` (re-file the rows of a span to
  another kind, one `UPDATE … synchronize_session=False`). Nothing deletes a
  row and nothing edits a `valid_from`. The readers are `kinds_on`, `history`,
  `previous_runs` (one query for a list) and `card_block` (the card's three
  keys); `run_start` / `previous_run` name the runs. Nothing else names the
  table (`tests/test_employment_history.py`). `admin_people` writes at
  registration (dated by the typed `employment_kind_since` since «Ж-11», else
  `starts_on` or today) and at the card's acts, in the
  same transaction as the column, after `FOR UPDATE` on the worker's row
  (`tests/test_concurrency.py`).
- **Terms.** The current run: the trailing rows that carry the card's kind. S:
  the card's «Діє з» (else the run's first row; never `1970-01-01`). The
  previous run: the block before it — kind prevK, first row P. L: today, or a
  waiting hire's first day.
- **The three acts on the card** (B2), all behind `EXPORT_SALARY` like the
  column on every screen (without it either key is a 403 that names neither
  the kind nor a date, raised before the history is read; a foreman holds
  `REGISTER_WORKERS`):
  1. *A change to K from D*, S ≤ D ≤ L: upsert (D, K), then `refile(K,
     first=D)` so no later row of the old run hands the old kind back. D > L —
     «Дата оформлення не може бути пізніше за сьогодні»; D < S - «Нинішнє
     оформлення діє з S - зміна не може бути раніше…» (a hire who has not started:
     «Перший робочий день — …»). D = S with K = prevK is act 3.
  2. *«Діє з» moved to D′* for an unchanged kind, P < D′ ≤ L (else «Раніше,
     P, оформлення вже змінювали — дата має бути пізнішою»): moved later, the
     run's days before D′ go back to prevK (`refile(prevK, first=run_first,
     until=D′)`); then upsert (D′, K) and `refile(K, first=D′)` — the last
     step keeps a repeat of the previous run after D′ (the leftover of an
     earlier correction) from leaking prevK back into the run. Journaled
     «оформлення 'K': діє з … (було з …)».
  3. *Cancel the last change*: `POST
     /api/v1/admin/workers/{id}/employment-kind/undo` (the save's two
     doors: `REGISTER_WORKERS` at the route, then `EXPORT_SALARY` with the
     save's refusal before the row is read — an accountant may not undo what
     she may not set; rate-limited; refused under view-as by
     `core/security.py`) re-files the whole current run to
     prevK; the card says prevK from P (no date when P is before the
     records). No previous run — 409 «Скасовувати нічого: це перше оформлення
     в історії…». Journaled «оформлення: скасовано зміну на 'K' з S — знову
     'prevK'[ з P]» in both journals. The answer is the card's block, the
     same three keys the save returns (the save adds them under `employment`
     for an office reader).
  A change, a correction and a cancel each leave the rows the journal replay
  would build (the property test: 200 seeded sequences of the three acts,
  rebuilt through the migration's `_apply_line` and compared row by row).
- **A week back at most** («Ж-11b», P-239 D3, 18.12.2026). Every writer of
  this table (the registration and the three acts) asks
  `admin_authority.employment_backdate_refusal` first: below full authority the
  earliest day a write changes - the typed date, or the first day of a run it
  re-files - may not be before `today_kyiv() - 7`; and nobody acts on their
  own card (`assert_not_own_employment`). A 403 in both cases, the texts and
  the order in `docs/auth.md`; `tests/test_employment_backdate.py` fails on a
  caller of `record` / `refile` that skips the rule. A rule about who may
  write, not about what the data may be, so it lives in the service and not in
  the schema. «Ж-11c»: the registration of a trainee with a typed date sets
  `internship_started_on` to it, and act 2 on a «Стажер» kind moves it while
  the person is on a trainee post and `internship_ended_on` is NULL (so
  `ck_workers_internship_dates` cannot be crossed by it); no repair migration,
  the rows already on the plant stay as they are.
- **Repair, then constrain.** Up reads `worker_journal` per person in order:
  each line is applied by the acts' own rules (`_apply_line`): «оформлення: 'X'
  на 'Y' [з dd.mm.yyyy]» is act 1 (a same-day pair keeps the later), a
  correction «діє з … (було з …)» is act 2, «скасовано зміну … — знову …» is
  act 3; the first change's «from» opens the history (dated by
  the registration line when it names the same kind, else 1970; a correction
  with no rows yet seeds from «було з»), an unknown label is skipped and counted, a line whose
  person is gone is counted; a card whose newest row disagrees with it gets a
  closing row, counted. Only then the CHECK. «[МІГРАЦІЯ] Оформлення за датами:
  рядків заповнено N (людей M); … пропущено U; закривальних рядків … C; …
  без працівника пропущено G». Down drops the table and counts the rows.
- **The harness.** Stage [75/78] of `scripts/check_migration_repairs.py`:
  down to `e3c9a5d1f742`, plant D2's seven shapes (a chain of changes, a same-day
  pair, a card that contradicts its journal, an undated kind, the unknown
  label «Офіціально», a line with no worker, and the card's own dated lines —
  «з dd.mm.yyyy», «діє з», a change inside the corrected run — and since
  wave 2 a date moved later, a cancelled change and a change cancelled the
  same day; people 9281–9289), up (the counts, the expected
  rows, the CHECK and the unique key bite), down (counted, the journal kept),
  up again (the same), the planted rows removed.

## The tablets' screens and the service PIN (`tablet_screen_settings`, `tablet_shell_settings`, `d2a6f9c4e817`)

«Т-13a» and the site half of «Т-14», 17.11.2026. One migration after `f1c7a3e9b258` («Ж-9»). The rule and its surfaces: `docs/stations.md` «The tablets' screens («Т-13»)» and «The tablet's own shell («Т-14»)».

- **`tablet_screen_settings`** — one row (`ck_tablet_screen_settings_singleton`): `by_schedule` (default true), `on_at` 07:00 / `off_at` 19:00 (`time`, `ck_…_hours`: `on_at < off_at` — no night shift), `weekdays` 0…127 (`ck_…_weekdays`, bit 0 = Monday, default 63 = Mon–Sat), the manual `override` `on`/`off` or NULL (`ck_…_override`) with `override_until` only beside an override (`ck_…_until`), `updated_by_id` (`fk_tablet_screen_settings_updated_by`, SET NULL) and the name kept as text. Written as an upsert on `id`; a missing row reads as the defaults.
- **`station_tablets.screen_on`** (nullable boolean — what the page last read, NULL when it cannot tell) and **`dark_beat_at`** (nullable timestamptz — the first beat on which the page under Fully said `dark_proven: true`, its own count of three beats in a row in the dark; one dark beat proves nothing; a lit beat keeps it, `dark_proven: false` clears it, P-143a).
- **`tablet_shell_settings`** — one row (`ck_tablet_shell_settings_singleton`): the service PIN as PBKDF2-HMAC-SHA256 — `pin_salt` (≥ 16 bytes), `pin_hash` (32 bytes), `pin_iterations`, `pin_set_at`: all four or none (`ck_tablet_shell_settings_pin_whole`), rounds 600 000…2 000 000 (`ck_tablet_shell_settings_pin_rounds`). `pin_set_by_id` (`fk_tablet_shell_settings_pin_set_by`, SET NULL) stays outside «all or none» — the setter's removal must not break the CHECK. The PIN itself is never stored. Every name has its sentence in `CONSTRAINT_MESSAGES`.
- **Up repairs before it constrains:** columns somebody added by hand are adopted — a non-boolean `screen_on` cast, a naive `dark_beat_at` read as Kyiv's; a hand-made screens table or shell table gets an integer `id` under a primary key (a row with no number or a second copy goes), the screens table's columns of another type are replaced empty (a naive moment read as Kyiv's) and it keeps row 1 and loses the rest, its bad hours, override, end, weekdays and stranger author each counted and set right; a hand-made shell table keeps a whole, valid PIN record and clears an incomplete or malformed one whole (the doors fall back to shut, never to a guess) — then the CHECKs. Each repair is printed as a count, never a value.
- **Down** drops both tables and both columns: the plan goes back to the defaults the shell keeps, and the PIN to «not set» — the shell's emergency door stays shut.
- **The harness.** Stage [76/78]: down to `f1c7a3e9b258`, `screen_on` added as text and `dark_beat_at` naive on a planted tablet, a hand-made screens table with no primary key, `weekdays` as text, a naive override end, reversed hours, a stray override word and a second row, a hand-made shell table with a 31-byte hash; up (every repair line printed, the cast and the Kyiv reading, the plan's column types and its primary key, row 1 repaired, row 2 gone, the half PIN record cleared, six statements refused by the new CHECKs and a second row 1 by the key), the planted tablet removed.

## The kind of sticker a printer makes (`printers.print_mode`, `e5b8c2d7f413`)

«НЛ-1a», 25.11.2026. One migration after `d2a6f9c4e817`. The rule and its surfaces: `docs/printing.md` «The drawn sticker («НЛ-1a»)».

- **`printers.print_mode`** — `varchar(8)`, NOT NULL, default `'text'`: `text` is the printer's own font, what the plant has always printed; `picture` sends the sticker drawn by the server. `ck_printers_print_mode` holds it to those two words, with its sentence in `CONSTRAINT_MESSAGES`. Every card that exists on the day reads `text`, so the deploy changes nothing on paper until somebody switches a card.
- **Up repairs before it constrains:** a column somebody added by hand is adopted if it is text; of any other type it is dropped and added empty. A hand-made `ck_printers_print_mode` is dropped first. NULL becomes `text`, and so does any word other than the two — then the type, the default, NOT NULL and the CHECK. Each repair is printed as a count, never a value.
- **Down** counts the cards on `picture`, says how many go back to the printer's font, and drops the CHECK and the column.
- **The harness.** Stage [77/78]: down to `d2a6f9c4e817`, the column added by hand as `TEXT` under a `ck_printers_print_mode` that holds another rule, three planted printers (one on `picture`, one misspelt `Picture `, one empty); up (every empty value and the misspelt one counted onto `text`, `picture` kept, the hand-made CHECK replaced, a third word and an empty value refused); down counts the picture printers; up again leaves every printer on `text`; the planted printers removed so [78/78] meets the database it knew.

## A removed card's tombstone and the «different people» pairs (`worker_removals`, `worker_distinct_pairs`, `c8e3f1a7d529`)

«ДЛ-1b», 25.11.2026. One migration after `b4e8a2d6c915`. The merge and the empty-card removal that write these rows: `docs/frontend.md` «Two cards of one person become one».

- **`worker_removals`** — one row per card a merge or the empty-card removal deleted. `kind` is `merged` or `empty` (`ck_worker_removals_kind`); `unique_code` is the payroll number the removal claims — NULL or never blank (`ck_worker_removals_code`) and unique (`uq_worker_removals_code`; NULLs stand side by side). A removal claims its number only when no `workers` row (archived and hidden included) holds it; then the uniqueness keeps the number from being issued again once the card row is gone. A number some other card holds is not claimed, the column stays NULL, and the number is always in `plan->>'number'` (P-159 amendment 1, A6). The old placeholder `id<N>` is withdrawn: a card without a number files NULL. A merge or a removal whose number a tombstone already claims refuses with «Табельний номер N уже записано за видаленою карткою — змініть номер цієї картки й повторіть». `removed_worker_id` is a plain integer (the row it named no longer exists); `kept_worker_id` → `workers` ON DELETE SET NULL, and only a `merged` row may carry one (`ck_worker_removals_kept`), indexed for the chain a later merge of the kept card repoints; `removed_by_id` → `workers` SET NULL beside `removed_by_name`; `removed_at`; `plan` JSONB — what moved, what was voided, every row kept aside, and the removed card's own fields, never a credential or a binary column.
- **`worker_distinct_pairs`** — «Це інша людина» said over a similar-name warning, one row per pair: `worker_a_id < worker_b_id` (`ck_worker_distinct_pairs_order`), both → `workers` ON DELETE CASCADE (an empty card's pairs go with it; a merge repoints the duplicate's pairs first, A5), `uq_worker_distinct_pairs`, an index on `worker_b_id` for the other side's reads; `created_by_id` SET NULL beside the name. Written by `similar_people.record_distinct_pair` with `ON CONFLICT DO NOTHING` (invariant 8).
- **`voided_attendances.reason`** gains `merge` (the losing mark of a shift both cards were marked on) and `empty_card` (an empty card's absence marks and prefills). The CHECK is dropped, any reason outside the four is repaired to `reset_worker` and counted, then the wider CHECK goes on (invariant 10).
- **The back-fill of 18.11.2026.** Four duplicate cards were deleted by hand on the plant that day; their marks were voided with `voided_by_name` reading «Стас, програміст — дубль картки № N, видалено вручну 18.11.2026» and reason `reset_worker`. Up reads those notes and files one `merged` tombstone per number: the kept card is the card those rows sit beside (most marks, then the smaller id; a card that still exists beats none), `removed_worker_id` NULL, `removed_by_name` «Стас, програміст», `removed_at` the earliest note, `plan = {"source": "manual 18.11.2026", "number": N, "marks": n}`; those rows are relabelled `merge`. A number some live card holds today (on the plant: all four) is filed with `unique_code` NULL — the number stays that card's — and the line says so. **Idempotent by the record, not by the unique:** NULL codes are not held by `uq_worker_removals_code`, so the insert is `… WHERE NOT EXISTS (SELECT 1 FROM worker_removals WHERE plan->>'source' = :source AND plan->>'number' = :code)` and a second run over the same notes files nothing. A number noted beside two cards, a number whose kept card is gone, and a number some live card holds today are each printed; none stops the deploy. Without notes nothing is filed.
- **The locks (A1).** Both acts — `worker_merge.merge` and `remove_empty`, through `lock_cards` — take the cards' `workers` rows `FOR UPDATE NOWAIT` in id order, then every `attendances` row of those cards `FOR UPDATE NOWAIT` in id order, before the plan is built or `empty_card_holds` is asked. The card lock alone was not enough: the foreman's autosave on an existing mark is `ON CONFLICT DO UPDATE` and changes no foreign key, so it never waits on the card row. A later statement of the act can still meet a row a save holds — a reset the save already deleted, a new mark the save put in the unique index before its foreign-key check — so the whole act runs under `never_waits`: a local `lock_timeout` of 500 ms (`set_config(..., true)`, `ACT_LOCK_TIMEOUT`, below the server's `deadlock_timeout` of 1 s, pinned by a test; `LOCAL`, so it ends with the act's transaction and never reaches the next request on a pooled connection — also pinned) inside a savepoint. A lock that cannot be taken — NOWAIT or the timeout, sqlstate 55P03, in any statement — refuses with nothing written, and the act withdraws before the deadlock detector could make the foreman's save the victim: «Зараз хтось зберігає явку однієї з цих карток — повторіть за хвилину». A save that arrives after the locks waits; for the kept card it then applies over the merged mark, for the removed card it meets `attendances_worker_id_fkey` and answers 409 «Картку цієї людини щойно об’єднано з іншою або видалено — оновіть сторінку» (`CONSTRAINT_MESSAGES`). `tests/test_concurrency.py` holds the windows.
- **Which mark stays (A3, A4).** Where both cards are marked in one shift: locked beats unlocked, then edited beats prefill, otherwise the kept card's stays; the loser is copied to `voided_attendances` with reason `merge` (a mark without a shift is copied too — the date falls back to its Kyiv mark time), a moved mark keeps its lock, author and time. A duplicate's mark in a shift on a date the kept card was reset is voided (`merge`), never moved; the duplicate's own `attendance_resets` are set aside into the tombstone and deleted. The preview names those days.
- **A hand-made table of either name** is renamed aside as `<name>_hand_made` with its indexes and the sequences it owns, its rows untouched and counted, and the real table is created beside it. Down puts it back.
- **The right.** `merge_workers` is seeded into the built-in «Програміст» bundle; down takes it from every bundle and from every person's granted and revoked arrays. Since `d6b3f9a2c847` («ДЛ-2», 06.12.2026) it is seeded on the director, the shift lead, HR and the posts `director`, `shift_supervisor`, `group_leader`, `hr_manager` too (`ON CONFLICT DO NOTHING`); that downgrade takes it off every bundle but «Програміст» and out of the grants of everybody who does not wear it.
- **Down** counts the tombstones and pairs it drops (their numbers become free again), relabels `merge` and `empty_card` marks to `reset_worker` (counted) and restores the two-reason CHECK.
- **The harness.** Stage [78/79]: down to `b4e8a2d6c915`, a hand-made `worker_removals` with a row, two kept cards, the notes (one number three times beside two cards, one beside a card that is gone, one a live card holds today) and a void reason nobody allowed with the CHECK dropped; up (the hand-made table aside and counted, the stray reason repaired, the three numbers said, three tombstones with the right kept cards and mark counts — the held number filed without a code, its number in the plan — five notes relabelled, six statements refused by the new constraints, two removals without a number accepted); down (three tombstones counted, the hand-made table back with its row, the notes `reset_worker` again); up again (the same three tombstones); the planted rows and the hand-made table removed so [79/79] meets the database it knew.

## A label run is numbered labels (`label_run_items`, `e7c2a9d4b381`)

«ДР-1», 26.11.2026. One migration after `c8e3f1a7d529`. What the states mean and who writes them: `docs/printing.md` «A run is numbered labels».

- **`label_run_items`** — one row per label of a unit run: `run_id` (→ `label_runs` ON DELETE CASCADE) and `position` 1…200 (`ck_label_run_items_position`) are the key; `serial` is a text copy, because a dropped label's unit is deleted; `state` is one of queued, sent, printed, failed, unconfirmed, dropped (`ck_label_run_items_state`); `confirmed_by` (printer, ack, person, scan) only on a printed label (`ck_label_run_items_confirmed_by`); `sent_at`, `done_at`, `error`. A serial once per run (`uq_label_run_items_run_serial`) and an index on `serial`.
- **`label_runs`** gains `state` (printing, stopped, done, closed — `ck_label_runs_state`), `stop_detail`, `confirm_mode` (printer, ack — `ck_label_runs_confirm_mode`), `parent_run_id`, `battery_id`, `order_id` (each SET NULL) and `finished_at`, all NULL. Two partial indexes read only the open rows: `ix_label_runs_printing_printer` (`printer_code` WHERE `state = 'printing'`, the one-run-per-printer check) and `ix_label_runs_open_workplace` (`workplace_id` WHERE the run is printing or stopped, the table's unfinished run).
- **Nothing to repair (invariant 10).** The table is new; every new column arrives NULL and NULL passes both CHECKs — a run written before is a run with no state, which is how the code reads it (`unprinted` keeps its meaning there). A hand-made table or column of these names is not adopted: the deploy stops on it. `scripts/check_migration_repairs.py` therefore has no stage of its own for this revision; it still walks the chain through it.
- **Every constraint** has its Ukrainian sentence in `CONSTRAINT_MESSAGES`.
- **Down** counts the label rows and the stated runs it drops and drops them; the runs keep `requested`, `printed` and `unprinted`, everything the code before reads.

## How many labels a run offers first (`production_settings.label_run_default_quantity`, `c5e1a7d93f42`)

«ДР-7», 28.11.2026. What it does: `docs/printing.md` «How many labels a run offers first».

- **`production_settings.label_run_default_quantity`** — `Integer NOT NULL`, server default 10, with `ck_production_settings_label_run_default_quantity` (`BETWEEN 1 AND 200`). Its Ukrainian sentence in `CONSTRAINT_MESSAGES` is «Кількість етикеток спочатку — від 1 до 200.»
- **Nothing to repair (invariant 10).** The column is new, and the server default fills the one row with 10, inside the CHECK.
- **Down** drops the CHECK and the column.

## The person's switch «Вхід без QR-коду» (`workers.entry_without_qr`, `d9f3b6a2c418`)

«СК-48», 04.12.2026 (plan P-179, amendment 1; «СК-49» dropped the same day). One migration after `c5e1a7d93f42`. The rule and its surfaces: `docs/auth.md` «Вхід без QR-коду».

**Retired by «СК-54» (P-187.4, 11.12.2026): the column stays, unread.** The one road to a password made the switch pointless, so its route, service and every reader went; the column was left in the schema rather than dropped, so the retirement carries no migration and can be rolled back by code alone. Only the model, the migrations and `worker_merge.CARD_FATES` name it, and `tests/test_first_password_road.py` keeps it that way. A later migration may drop it once nobody wants the code back.

- **`workers.entry_without_qr`** — `BOOLEAN NOT NULL DEFAULT false`, the shape of `must_change_password` (`Boolean, default=False, server_default="false", nullable=False`). It counts on a password post only, read from the bundle at use: the partner's road for a plant account. A card that held it and moved to a floor post keeps the column, and it opens nothing there; it never touches the home door. In a merge it is `KEPT` (`worker_merge.CARD_FATES`): the kept card keeps its own, like the two rights arrays.
- **No named constraint, so no `CONSTRAINT_MESSAGES` line.** A NOT NULL boolean refuses nothing a person can send.
- **Nothing to repair (invariant 10).** The column is new, and the server default fills every row with false — today's behaviour for everybody.
- **Down** drops the column and prints how many switches were on; nothing else reads it.

## One kind's «Малюнком» (`label_kinds.drawn`, `f2c7a9d4e851`)

«НЛ-1b», 05.12.2026 (plan P-160, amendment N1). One migration after `d9f3b6a2c418`. The rule and its surfaces: `docs/printing.md` «Every sticker on the drawing engine, one switch per kind».

- **`label_kinds.drawn`** — `BOOLEAN NOT NULL DEFAULT false`. A kind is drawn when its printer is on `picture` and this is true and no saved layout is active for it (`printer_service.drawn_kind`).
- **The seed.** Up sets it true for `battery_spec` alone and prints the count (0 or 1): the spec sticker has been drawn on a `picture` printer since «НЛ-1a», and it must keep printing exactly so. Every other kind reads false, so the deploy changes no byte on paper.
- **No named constraint, so no `CONSTRAINT_MESSAGES` line.** A NOT NULL boolean refuses nothing a person can send.
- **Nothing to repair (invariant 10).** The column is new, and the server default fills every row. A hand-made column of this name is not adopted: the deploy stops on it, as for `e7c2a9d4b381`.
- **Down** prints how many switches were on and drops the column; the code before reads only `print_mode`.

## The post is written «Паяльщик» (`c9f4e2a7b318`)

«Л-4», 10.12.2026 (plan P-192). One migration after `e4b8c2f6a917`. The person who solders is «Паяльщик», the form of ДК 003:2010 «Класифікатор професій», code 7212; the tool stays «паяльник». The rule: `docs/language-policy.md` «A job title is the official one».

- **The two label columns, and no others.** `specializations.label_uk` (the post) and `roles.label_uk` (the bundle; for a post's own bundle `post_{id}` with `is_post_base`, the post's name again). The groups' names («Паяльщики») are code in `core/post_groups.py`. Materials, instructions, the action journal, past exports, `post_deletion_requests.spec_label` and `worker_requests.worker_post` (a request's copy of the day) are not read at all; `workers.specialization` holds codes, and up only prints how many people still carry a free-text post naming the old word.
- **Seeded rows by code.** `solderer`, `connector_solderer`, `senior_solderer` still carrying their seeded label (f3b8d2c6a917's snapshot) take «Паяльщик», «Паяльщик конекторів», «Старший паяльщик», and so do their own bundles, joined on `'post_' || id` as `e1a9d7c3b204` joined them.
- **Hand-typed labels.** Any other label in those two columns naming the person has every «паяльник» / «паяльниця» rewritten with its case kept — only the sixth letter changes («паяльника» → «паяльщика», «ПАЯЛЬНИК» → «ПАЯЛЬЩИК»), so a label keeps its length and `roles.label_uk` (VARCHAR(60)) cannot overflow. The matching is Python's, not `~*`: Cyrillic case folding in SQL depends on the database's locale.
- **What the rename could meet.** No constraint or index on either label column: `uq_specializations_code` and `uq_roles_code` are on the codes, and the one unique label index, `uq_pay_rates_label`, is on the rates. But `create_specialization` refuses a duplicate post by reading one row by its label (`scalar_one_or_none`), so a post whose new label would equal another post's, case ignored, keeps its label, and so does its own bundle; the deploy log names it («Посаду «…» не перейменовано …») for HR to settle on the post card.
- **Nothing to repair (invariant 10).** Labels only; nothing is constrained.
- **Down** puts the seeded labels back by code, with their bundles, wherever they still read the new word, and prints how many labels carrying «паяльщик» stay as typed — nothing records how a hand-typed one was written, and «Стажер паяльщик» was typed that way long before.
- **Proof.** `scripts/check_migration_repairs.py` [88/90] plants hand-typed posts in four case forms (one with its bundle), a pair that would collide, and a material, an instruction and a journal line naming the tool, then goes up, down and up again.

## A password's date (`workers.password_set_at`, `d3a7f1c9e254`)

«СК-52», 11.12.2026 (plan P-187.2). One migration after `c9f4e2a7b318`. The rule and its surfaces: `docs/auth.md` «The card's standing («СК-52»)».

- **`workers.password_set_at`** (nullable timestamptz): when the password in `password_hash` was chosen. Stamped by `core.passwords.store_password`, cleared by `drop_password`; the legacy rehash inside `verify_and_upgrade_secret` leaves it, since the password is the same. The card reads it «Пароль: задано {date}». In a merge it is `_SECRET` (`worker_merge.CARD_FATES`), like the hash beside it.
- **`ck_workers_password_stamp_needs_password`**: `password_set_at IS NULL OR password_hash IS NOT NULL`, a date only beside a password. Its sentence in `CONSTRAINT_MESSAGES`: «Дата пароля не може стояти без пароля.» A hash with no date is legal: every password set before the column, read «Пароль: є».
- **No backfill.** No honest date exists for a password set before 11.12.2026; one read out of the action journal's wording would break on the first reworded line.
- **Repair, then constrain (invariant 10).** The column is adopted where somebody added it by hand; a type without a zone is converted, a naive time read as Kyiv's (`AT TIME ZONE 'Europe/Kyiv'`, said in the statement); a date beside no password is cleared and counted («Дат пароля без пароля очищено: N»); only then the CHECK.
- **Down** drops the constraint, then the column: every date is forgotten, no password goes with it.
- **Proof.** `scripts/check_migration_repairs.py` [89/90]: the CHECK bites at head; down, the column is gone and the hash stays; a hand-made column without a zone holding a date beside no password and one beside a password; up clears and counts the first, keeps the second at its Kyiv minute, and the CHECK bites again.
- **The rule in the code.** `tests/test_password_stamp.py` walks every source under `Backend/` (not `tests/`, not `alembic/`) and refuses a write of `password_hash` outside `core/passwords.py`; `services/kiosk_service.py` is allowed by name, since it writes `kiosk_settings.password_hash`, another table's column.

## Order drafts, the close by hand and the archive (`production_order_drafts`, `a9c4e7b2d815`)

«ЗВ-8» and «ЗВ-9», 14.12.2026 (plan P-211). One migration after `f5b9d2c8a417`, the only one of its batch. The rules: `docs/orders.md`.

- **`production_order_drafts`**: `owner_id` → `workers.id` (`fk_production_order_drafts_owner`, CASCADE: a draft is its author's scratch and goes with the card), `token` VARCHAR(36), the one-press token of `b4e8a2d6c915`, not blank (`ck_production_order_drafts_token`), `payload` JSONB holding an object (`ck_production_order_drafts_payload_object`), `created_at`, `updated_at`. One row per person and token (`uq_production_order_drafts_owner_token`), which the upsert conflicts on. The list reads `ix_production_order_drafts_owner_updated (owner_id, updated_at DESC)`. In a merge the drafts move to the kept card (`MOVE_KEEP_KEPT`).
- **`production_orders.closed_short`** (NOT NULL, default false) and **`close_reason`** VARCHAR(300): `ck_production_orders_closed_short` lets a reason stand only beside the mark, and the mark only on a shipped order with a reason that is not blank.
- **`production_orders.cancel_kind`** VARCHAR(16): `ck_production_orders_cancel_kind`, one of `mistake`, `customer`, `replaced`, `other`, and only on a cancelled order. NULL is an order cancelled before the list existed; nothing is guessed from the old texts.
- **`production_orders.archived_at`**, `archived_by_id` (`fk_production_orders_archived_by`, SET NULL), `archived_by_name`: `ck_production_orders_archived`, a shipped or a cancelled order only.
- **`ix_production_order_trucks_sent (sent_at DESC, id DESC)`**: the register of every truck («ЗВ-10») reads newest first by it.
- **Repair, then constrain (invariant 10).** The order's columns are adopted where somebody added them by hand: a mark that is NULL, on an order not shipped or with no reason is taken off; a reason with no mark, a kind off the list or on an order not cancelled, an archive mark on an order in work and an archiver who is no card are cleared. Each is counted in the deploy log. The drafts' table is new and is not adopted.
- **Down** counts the drafts, the closes by hand, the kinds and the archive marks it forgets. An order closed by hand stays `shipped`.
- **Proof.** `scripts/check_migration_repairs.py` [92/93]: every CHECK and key bites at head; down; the order's columns made by hand with one of each wrong thing; up repairs and counts each, the one honest close stays, and all of it bites again.

## A waybill file up to 10 MiB, taken off with its reason (`production_order_files.voided_at`, `c3e8f1a6b924`)

«ЗВ-16», 17.12.2026 (plan P-215 «DESIGN 16.12.2026»). One migration after `a9c4e7b2d815`. The rules: `docs/orders.md` «The waybill in the register».

- **`ck_production_order_files_size`** goes from 5 MiB to 10 MiB (`size_bytes BETWEEN 1 AND 10485760`): a waybill photographed on a phone and a scanned PDF of several sheets did not fit. The service's `ORDER_FILE_MAX_BYTES` and the routes' read limit move with it; nginx lets 15m through on `/api/`. Its sentence in `CONSTRAINT_MESSAGES` names the new limit.
- **`voided_at`** TIMESTAMPTZ, **`voided_by_name`** VARCHAR(120), **`void_reason`** VARCHAR(300): «Прибрати» on a truck's scan is a status, never a delete («Ш»). `ck_production_order_files_void`: a live file carries no mark and no reason; a mark stands only on a truck's file (`truck_id IS NOT NULL`) and carries a reason that is not blank. The order's own papers keep their `DELETE` (a dictionary row by «Ш»), so the mark is refused on them.
- **Repair, then constrain (invariant 10).** The columns are adopted `IF NOT EXISTS`; a mark on a file with no truck, a mark without a reason and a reason without a mark are taken off (the file stays live, as the code before read it), each counted in the deploy log; the size CHECK is dropped and made again.
- **Down** counts the scans taken off that come back live and drops the columns. The 5 MiB CHECK comes back `NOT VALID` when a file above 5 MiB is stored, so no bytes are lost and the count is in the log; every new row meets it.
- **Proof.** `scripts/check_migration_repairs.py` [93/95]: both CHECKs bite at head; down, the scan comes back live and the 7 MiB one stays under the NOT VALID CHECK (an UPDATE of that row is checked again, so nothing below touches it); below, the columns made by hand with one wrong thing each; up repairs and counts each, and both CHECKs bite again.

## The assistant's presets, its models and the price of each answer (`assistant_models`, `c3d8f1a6b294`)

«ПМ-3», 18.12.2026 (plan P-214). One migration after `c3e8f1a6b924`. The rules: `docs/assistant.md`.

- **`assistant_models`**: one row per model id, its family, the name a person reads, four prices per million tokens (input, output, cache write, cache read), `is_current` with one current model per family (a partial unique index), the release date, the daily check's last trial and who changed the row. Seeded with the three models of the day, current. A newer model is a row, never a migration.
- **`assistant_messages.preset`** (VARCHAR(12)) and **`cost_usd`** (NUMERIC(12, 6)): the preset a question was asked with (one of three, `ck_assistant_messages_preset`) and the answer's price, written once, so a later price change never rewrites an old answer (`ck_assistant_messages_cost`, not below zero).
- **`assistant_usage_days.cost_usd`** (NUMERIC(14, 6), NOT NULL, 0): the day's money, which outlives the purge of conversations; the month's limit reads it.
- **`assistant_settings.monthly_usd_limit`** (60), **`hardest_per_day`** (10) and **`warned_month`**: the month's limit in dollars, «Найскладніших задач за день» per person, and the month whose 80 % notice has gone. `ck_assistant_settings_model` and `ck_assistant_settings_public_models` go back to the shape of a model id; the old columns `model`, `public_models`, `public_max_effort`, `price_per_million`, `monthly_token_budget` and `price_per_thousand_searches` stay one more migration, because the deploy swap runs the old code on the new schema.
- **Repair, then constrain (invariant 10).** Each column is adopted where somebody made it by hand and filled from what the rows already say: an answer whose model and level are exactly a preset's gets that preset, a finished answer of a seeded model is priced from its stored tokens plus $0,01 a search, and each day's money is the sum of that Kyiv day's answers, so the month's limit counts the answers made before the deploy. Out-of-range values become the defaults, each counted in the deploy log; only then the defaults, NOT NULL and the CHECKs.
- **Down** drops the table and the new columns and restores «ПМ-2e»'s CHECKs: a card model outside those three becomes Sonnet 5.5 and «Моделі для всіх» keeps only the three, each counted in the log.
- **Proof.** `scripts/check_migration_repairs.py` [94/95].

## The journal of announcements and a slot for one day (`announcement_plays`, `announcement_slots.play_on`, `d4f8a1c6e372`)

«ОГ-1», «ОГ-2», 24.12.2026 (plan P-244a). One migration after `a7c4e2f9d318`. The rules: `docs/audio-runbook.md` «Did it play».

- **`announcement_plays`**: one row per announcement sent to the speakers, written after it ended, also when it failed. `slot_id` (`fk_announcement_plays_slot`, ON DELETE SET NULL) is NULL for free text and for a slot deleted since, so the history outlives its slot; `slot_time` and `text` (200 characters) are copies of the moment. `ck_announcement_plays_source`: `schedule` or `manual`. `ck_announcement_plays_error_iff_failed`: a cause on every failed play and on no other. The length is not stored, it is `finished_at - started_at`. A table and not columns on the slot, because «missed» is a question about a day. ≈ 6 600 rows a year, kept for good («Ш»).
- **Indexes**: `ix_announcement_plays_started_at` (DESC) and `ix_announcement_plays_slot_started` (`slot_id`, `started_at` DESC), the panel's question per slot. The list of slots reads the latest play, the device before it and today's scheduled play of every slot in one query (`announce_service.plays_of`).
- **`announcement_slots.play_on`** DATE, NULL is every day. That the moment is still ahead is the route's rule: a CHECK does not know the clock.
- **No repair.** The table is new and empty, the column is new and NULL.
- **Down** switches off every slot for one day that is still on, because the image below knows no dates and would play it every day; it counts them and the plays it forgets.
- **Proof.** `scripts/check_migration_repairs.py` [97/98]: both CHECKs and the key bite at head and after the way back up, a deleted slot leaves its play, down switches off the dated slot and leaves the daily one on.

## Every device's contact by day and every silence (`station_contact_days`, `backend_starts`, `station_contact_losses`, `c6e1a9f4d273`)

«ЗС-1a», 24.12.2026 (plan P-250, `p250-table-contact-losses.md`). One migration after `c3e8a5d1f794`. The rules and how to read it: `docs/stations.md` «Lost connections, device by device».

- **`station_contact_days`**: one row a device, Kyiv day and table; the key is (`device_id`, `day`, `workplace_code`), '' for a tablet at no table. This is the exposure: only a device with a row was on contact that day. No serial id, because the row is upserted every minute and an upsert burns a sequence value each time. `last_addr` (String(45), as `print_agents.address`) is the address of a PC's beats, NULL for a tablet. `boot_id`, `boots`, `reports_losses` and `records_dropped` wait for «ЗС-1b», `rssi_min`, `rssi_sum` and `rssi_n` for «Т-17b» of P-234.
- **`backend_starts`**: one row a start of the app, with its version, kept for good; a silence is told from a deploy by it.
- **`station_contact_losses`**: one row a loss. This half writes only the server's rows (`source` 'server': causes 'dark' and 'unknown'); the page's rows, with a `client_id` of its own and the causes 'network', 'server', 'stall', join in «ЗС-1b», and so does 'restart'. `ck_station_contact_losses_cause_source` keeps the two sides apart. `uq_station_contact_losses_server` is partial (`source = 'server'`) over (`device_id`, `started_at`): two beats that judge one silence write one row. `ap_before` and `ap_after` are lower-case MACs by `ck_station_contact_losses_ap`.
- **Text, not keys**, for the device and the table's code: «Забути планшет» deletes the tablet's row and a table can go, and the history stays. `workplace_id` is SET NULL.
- **Indexes**: the days' key serves the one read a beat makes (the device's newest row, a backward scan of the key), `ix_station_contact_days_day` the period; the losses have (`workplace_code`, `started_at`) and `started_at`. No index serves «a loss that overlaps the period» by its end; «ЗС-2» measures before it adds one.
- **Growth.** ≈ 130 devices on 26 days are ≈ 40 000 day rows a year and one update a device a minute; `fillfactor` stays the default until «ЗС-2» reads it. Nothing is pruned («Ш»).
- **No repair.** The tables are new and empty; nothing is guessed about the days before.
- **Down** counts the losses, days and starts it forgets, and drops the three.
- **Rollback line** (rule 5). Nothing fails: the previous image neither reads nor writes the three. It writes no row at all, so the first beat after the forward deploy ends a silence as long as the rollback for every device that was alive when it began. Those rows are wrong for good, and one statement removes them; the forward build carries it with the two moments out of the deploy log (this code's last beat, the forward build's start), and it leaves alone a silence that had begun earlier:

  ```sql
  DELETE FROM station_contact_losses
   WHERE source = 'server' AND ended_at >= timestamptz '<forward start>'
     AND started_at > timestamptz '<rolled back at>' - interval '150 seconds'
     AND started_at <= timestamptz '<rolled back at>';
  ```

  The beats of those hours are not in the days either, and nothing brings them back.
- **Proof.** `scripts/check_migration_repairs.py` [100/101]: every CHECK bites at head and after the way back up, one silence is one row, a deleted table leaves its history with its code, and the way down is counted.

## Indexes and performance

Indexes were added in migration `ac819c646915` — before it the database had none beyond primary keys and a few unique columns. The composites are shaped for specific hot queries, so **keep WHERE-clause column order aligned with them**: `print_logs(worker_id, timestamp)` serves `get_today_prints` (runs on every QR login — measured 274× faster at 150k rows), `shifts(foreman_id, date)` serves `get_or_create_shift`, `shifts(date, status)` the evening export. `workers` and `shifts` are small enough that Postgres still prefers a seq scan on them today; that is correct, and the indexes are there for growth.

Exports must stay bounded. `print_logs` gains a row per printed label and is the one table that grows without limit: `/export/logs` defaults to the last `DEFAULT_EXPORT_DAYS` (90) and refuses more than `MAX_EXPORT_ROWS` with a 413, while `/export/stats` aggregates in SQL and never materialises the table. Do not reintroduce an unfiltered `select(PrintLog)` into pandas.

Anything synchronous and slow (pandas, xlsxwriter, `pg_dump` reads, serial-port writes) must go through `asyncio.to_thread`. The 17:40 export used to build Excel inline in an `async def`, freezing every request — including tablet label printing — at exactly the busiest minute of the shift.

## Timezones

The container runs `TZ=Europe/Kyiv` and columns are `timestamptz`. Never use bare `datetime.now()`, `date.today()`, or `datetime.min` — use `core/timeutils.py` (`now_kyiv`, `today_kyiv`, `start_of_day_kyiv`, `as_aware`). Naive values silently shift query windows by 2–3 hours, and `datetime.min` next to an aware value crashes `sorted()`.
