# Staging: rehearsing a migration on the plant's own data

## What this is for

Until now a migration's first contact with the factory's data happened inside
`Backend/prestart.sh` — during a deploy, as the container's ENTRYPOINT, with a
shift waiting on the other side. CI does a great deal before that point:
`scripts/check_migration_repairs.py` builds a database at the revision before
the constraints, damages it in every way the constraints would reject, migrates
it, and checks the repairs preserved what they touched.

That damage is synthetic. It proves the migration copes with the shapes of
breakage we thought of. It cannot answer the question that actually decides
whether a deploy is safe — *how many real rows is this about to change, and
which ones* — because it has never seen the real rows. That gap is finding C-9.

The staging stack closes it: a copy of the live database, on the same machine,
migrated first.

## Running it

From the repo root, on the machine that runs the plant:

```bash
python scripts/staging_migrate.py
```

That is the whole procedure. It:

1. mints the run's staging password (`secrets.token_urlsafe`) into a file of
   mode 0600 in a fresh temporary directory, and starts
   `prometheya_staging_postgres` (Postgres 15, its own volume, **no host
   port**) with that file as its `POSTGRES_PASSWORD_FILE`;
2. `pg_dump`s the live database inside `prometheya_postgres`, as the user and
   on the database the container's own environment names, over its socket: the
   script neither reads nor passes the live password. The flags are the ones
   the nightly backup uses, and pg_dump takes no lock that blocks a writer, so
   the shift keeps working;
3. restores the dump into the copy with `ON_ERROR_STOP=1`;
4. counts every table and reads `alembic_version`;
5. runs `alembic upgrade head` **in the shipping backend image**, against the
   copy;
6. counts every table again and prints what moved;
7. removes the stack, its volume and the password file — success or failure.

Exit code 0 means the migration ran and no table lost rows. It exits 1 if the
migration failed, and also if it succeeded while a table came out smaller than
it went in or was dropped with rows in it - see below.

**Teardown is the default** («M2-21b», 10.12.2026). `--keep` leaves the
stack, its volume and the password file standing, so a second `alembic`
command can be run by hand; the script prints where the password file is and
the one command that puts both away
(`STAGING_PASSWORD_FILE=<file> docker compose -f docker-compose.staging.yml down -v`).
Keeping it is fine for an afternoon and wrong overnight, because that volume
holds a full copy of every wage, name and attendance mark in the plant. A kept
stack is removed at the start of the next run: Postgres reads the password
file only on a fresh volume, so the new run's password would not open the old
copy. `--down` — the old opt-in to the teardown — is still accepted and does
nothing, so old notes run as written.

`--secret-dir DIR` writes the password file into `DIR` instead of a fresh
temporary directory, for a caller that keeps the stack and connects to it —
`scripts/loadtest/setup.sh` passes its run directory with `--keep`.

`--no-build` skips rebuilding the migrate image from `Backend/`. Use it only
when re-running against a checkout that has not changed.

### From a machine that is not the plant's

Step 2 is the one that assumes the live database is on this host. On a
developer's machine `prometheya_postgres` is a local scratch copy, so the run
completes, reports cheerfully, and has proved nothing — the whole point is
contact with the real rows. `--from-dump` replaces step 2 with a file:

```bash
ssh svob@192.168.0.109 'docker exec prometheya_postgres sh -c     '"'"'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB"         --clean --if-exists --no-owner --no-privileges'"'"'' > prod.sql
python scripts/staging_migrate.py --from-dump prod.sql
```

Everything after it is unchanged: the same restore with `ON_ERROR_STOP=1`, the
same `alembic upgrade head` in an image built from **this** working tree, the
same before/after counts. The dump flags in the command above are
`PG_DUMP_FLAGS` written out by hand — keep them in step with the script, which
`tests/test_staging_stack.py` keeps in step with the nightly backup.

Delete the file when the run is over. It is every wage, name and telephone
number in the plant, sitting in a developer's home directory, and nothing will
clean it up for you.

## Reading the output

```
== What the migration did to the plant's data
   revision   c8a1e4f60b39  ->  a9e4c7b1d503
   took       1.4s on 100 rows
     +=  role_permissions: 53 -> 57
```

The `took` line is the one that matters most for the deploy window: a migration
that takes 1.4 s on a rehearsal takes about that long in `prestart.sh`, and a
migration that takes four minutes is four minutes of the factory waiting for
the backend to come up.

A line marked `LOST` is the reason this exists:

```
   LOST  work_logs: 900 -> 871
```

So is a `dropped` line with rows in it («И-19», finding A8-7; until then a table
dropped with all its rows ended in exit 0). Its rows join the same total:

```
   dropped    old_marks (900 rows)
```

A dropped table that was empty is printed and loses nothing. A renamed table is
seen as one dropped and one new, so it exits 1 as well; the `new tables` line
above names its other half.

That may be exactly right — repair-then-constrain sometimes has to delete what
it cannot fix — but it is a decision, and the point of the rehearsal is that it
gets made before the deploy instead of discovered after it. The script exits 1
so a script that wraps it cannot ignore the line, and it has no switch that
silences it: exit 1 means a person reads the line and decides.

## What the stack deliberately does not contain

`docker-compose.staging.yml` holds one Postgres and one one-shot migration
runner. Not a backend, not a bot, not Redis. The reasons are in the file's own
header, and `Backend/tests/test_staging_stack.py` fails if any of them stops
being true, because none of them fail visibly:

- **A second backend is a second APScheduler.** The API starts the scheduler
  inside the process (that is why `docker-compose.yml` says "NO `--workers`
  here, ever"). A staging backend would run the 17:40 export and the 04:00
  backup a second time, reading a stale copy of the database and writing to the
  real Google Drive and the real Telegram chat. Nothing errors; the export just
  runs twice and the second one wins. The warm standby (`scripts/standby/`) does
  start a backend every night, and may only because of `QUARANTINE=1`
  (`docker-compose.standby.yml`: no scheduler, no Telegram, no Drive, no
  heartbeat); staging has no such override and still may not.
- **A second bot is invariant 12.** Two pollers on one Telegram token steal each
  other's updates, and the plant's logins begin failing at random.
- **The stack is its own compose project** (`name: prometheya-staging`).
  Without that line both files land in the project named after the directory,
  every staging command reports the plant's containers as orphans, and one
  `down --remove-orphans` typed at that warning stops the factory.
- **No port, and a password per run** («M2-21b», finding F22, 10.12.2026).
  Until then the staging superuser was `staging`/`staging` in a committed file
  and the copy listened on `127.0.0.1:5433`, left standing unless `--down` was
  typed. Now nothing is published: every step runs through `docker exec` or the
  stack's own network. The password is minted for each run into a 0600 file,
  reaches Postgres as a compose secret (`/run/secrets/staging_pg_password`, so
  `docker inspect` shows a path, not the value), reaches every `psql` inside
  the container from that secret (never `-e PGPASSWORD=…` on the host's
  command line, where `ps` shows it to every account), and reaches the
  one-shot migrate container as `STAGING_PASSWORD` in the environment of that
  one `docker compose run`. It is never printed or logged. The data behind it
  is exactly as sensitive as production's, because it *is* production's.
  The **live** password is not here at all («И-19», finding A14-14): until then
  the script read it from `Backend/.env` and passed it as `-e PGPASSWORD=…` on
  the host's command line; now the dump runs inside the live container, whose
  socket asks for none.
  `tests/test_staging_stack.py` pins all of it: a new password every run, the
  file's 0600, no `ports:` and no `-p`, the password on no command line, the
  teardown after a success and after a failure, and the live password neither
  read nor passed.

### The load test's door onto the LAN (28.10.2026)

The staging stack has no HTTP at all, so a load test cannot reach it as it
stands, and the database port stays on loopback for the test too. The load
test (`scripts/loadtest/`, `docs/network-100.md`) adds a second compose project
beside it, `prometheya-loadtest`: the plant's backend image under `QUARANTINE=1`
with no `.env` and a JWT key of its own, its own Redis, and the plant's nginx
image published on **`192.168.0.109:8180`** — the one LAN door, and only nginx
stands in it. The backend's network is `internal: true`, and the staging
Postgres is attached to it with `docker network connect --alias staging-db`
for the test; the backend's `DATABASE_URL` takes the run's staging password
from `$LT_RUN_DIR/staging_pg_password` (`setup.sh` runs the rehearsal with
`--keep --secret-dir "$LT_RUN_DIR"`). Every bullet above still holds for this file; each one is
answered in `scripts/loadtest/docker-compose.loadtest.yml`'s header rather than
broken. Undoing it is one command, which also removes this stack's volume:
`scripts/loadtest/setup.sh down` (it disconnects the network, downs both
projects with `-v`, untags `prometheya-staging-migrate` and deletes the run's
minted secrets). `setup.sh up` also feeds the restore from a dump taken with
the `--from-dump` command above, never from the runner's workspace.

## Where it fits

Before pushing `dev` → `main` with a migration in it. The deploy itself is
unchanged: `prestart.sh` still runs `alembic upgrade head` against the live
database. What changes is that by then the same migration has already run once
against the same data, and the numbers are known.

CI's `check_migration_repairs.py` stays exactly as it is. The two answer
different questions — one asks *does this survive damage*, the other asks *what
does this do here* — and neither replaces the other.
