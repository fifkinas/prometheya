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
python scripts/staging_migrate.py --down
```

That is the whole procedure. It:

1. starts `prometheya_staging_postgres` (Postgres 15, loopback `5433`, its own
   volume);
2. `pg_dump`s the live database out of `prometheya_postgres` — the same flags
   the nightly backup uses, and pg_dump takes no lock that blocks a writer, so
   the shift keeps working;
3. restores the dump into the copy with `ON_ERROR_STOP=1`;
4. counts every table and reads `alembic_version`;
5. runs `alembic upgrade head` **in the shipping backend image**, against the
   copy;
6. counts every table again and prints what moved.

Exit code 0 means the migration ran and no table lost rows. It exits 1 if the
migration failed, and also if it succeeded while a table came out smaller than
it went in — see below.

`--down` removes the stack and its volume afterwards. Without it the stack
stays up so a second `alembic` command can be run by hand, and the script says
so; leaving it standing is fine for an afternoon and wrong overnight, because
that volume holds a full copy of every wage, name and attendance mark in the
plant.

`--no-build` skips rebuilding the migrate image from `Backend/`. Use it only
when re-running against a checkout that has not changed.

### From a machine that is not the plant's

Step 2 is the one that assumes the live database is on this host. On a
developer's machine `prometheya_postgres` is a local scratch copy, so the run
completes, reports cheerfully, and has proved nothing — the whole point is
contact with the real rows. `--from-dump` replaces step 2 with a file:

```bash
ssh svob@192.168.0.109 'docker exec prometheya_postgres sh -c     '"'"'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB"         --clean --if-exists --no-owner --no-privileges'"'"'' > prod.sql
python scripts/staging_migrate.py --from-dump prod.sql --down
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

That may be exactly right — repair-then-constrain sometimes has to delete what
it cannot fix — but it is a decision, and the point of the rehearsal is that it
gets made before the deploy instead of discovered after it. The script exits 1
so a script that wraps it cannot ignore the line.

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
- **The port is `127.0.0.1:5433`.** The staging credentials are throwaway and
  sit in a committed file; that is acceptable only because nothing off this
  machine can reach the socket. The data behind it is exactly as sensitive as
  production's, because it *is* production's.

### The load test's door onto the LAN (28.10.2026)

The staging stack has no HTTP at all, so a load test cannot reach it as it
stands, and the database port stays on loopback for the test too. The load
test (`scripts/loadtest/`, `docs/network-100.md`) adds a second compose project
beside it, `prometheya-loadtest`: the plant's backend image under `QUARANTINE=1`
with no `.env` and a JWT key of its own, its own Redis, and the plant's nginx
image published on **`192.168.0.109:8180`** — the one LAN door, and only nginx
stands in it. The backend's network is `internal: true`, and the staging
Postgres is attached to it with `docker network connect --alias staging-db`
for the test. Every bullet above still holds for this file; each one is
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
