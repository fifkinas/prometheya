# Database backups — encrypted, and verified by restoring

The 04:00 job uploads `prometheya_db_backup_<date>.sql.enc`, not `.sql`. The dump is the entire personnel file — names, phones, emails, PIN hashes, `tg_chat_id`, hourly rates — so `core/backup_crypto.py` seals it with AES-256-GCM (key from `BACKUP_ENCRYPTION_KEY` via scrypt) before a byte leaves the process, and the plaintext `/tmp` dump is deleted immediately after, not in a cleanup step an upload failure could skip.

- **`BACKUP_ENCRYPTION_KEY` has no default and the job refuses to run without it.** That is deliberate: the alternative is silently shipping the file in the clear. `deploy.yml` checks it alongside `JWT_SECRET_KEY`, so a missing secret fails the deploy instead of the 04:00 job.
- **Store the passphrase somewhere other than the Drive account holding the backups.** Losing it loses every copy — there is no recovery path, by design.
- The format is chunked and each chunk authenticates its own index plus an end-of-file flag, so a truncated or reordered file fails to open rather than restoring as a plausible partial database. `tests/test_backup_crypto.py` proves that.

## Restore

```bash
python -m core.backup_crypto decrypt backup.sql.enc backup.sql   # BACKUP_ENCRYPTION_KEY set
createdb -h db -U admin factory_db
psql -h db -U admin -d factory_db -v ON_ERROR_STOP=1 -f backup.sql
```

`ON_ERROR_STOP=1` is not optional. Without it psql walks past a fatal error, exits **0**, and leaves a half-restored database that looks fine — which is how both of the faults below stayed invisible.

## The job verifies its own backup

**A backup is not a backup until it has been restored, so the job restores it.** After uploading, `_verify_backup_restores` decrypts the *ciphertext*, restores it into `prometheya_restore_check` with `ON_ERROR_STOP=1`, compares the row counts table by table against the live database, and drops it. If that fails the job raises, `job_guard` Telegrams the director, and no message claims success. Verification runs after the upload deliberately: an unverified copy still beats no copy, so the file is never withheld. `BACKUP_VERIFY=0` turns it off and says so in the success message.

This exists because the backup had been running for phases, reporting «БЕКАП СИСТЕМИ УСПІШНИЙ» nightly, and **did not restore** — for two independent reasons, neither visible from anything short of restoring the file:

- **The Postgres client major must equal the server major.** `Backend/Dockerfile` installed an unpinned `postgresql-client`, which resolved to 17 from the base image's Debian; the server is `postgres:15-alpine`. pg_dump 17 writes `SET transaction_timeout = 0;` into every dump, and that parameter does not exist before 17, so the restore died on line 13 with **zero tables**. A newer client dumps an older server perfectly well — only the restore fails, and the restore is the half nobody runs. The Dockerfile now pins `ARG PG_MAJOR=15` from PGDG; if you change the `db` image, change that too, and CI's `check_backup_restore.py` will tell you if you forget.
- **`pg_dump --clean` needs `--if-exists`.** Bare `DROP TABLE public.work_logs;` is an error on the freshly created database every real recovery starts from: stopped on line 21, nothing restored. `--no-owner --no-privileges` for the same class of reason — the dump otherwise demands the `admin` role exist on whatever machine you are restoring to. `PG_DUMP_FLAGS` holds all four and `tests/test_backup_restore.py` fails if one is dropped.

## Checking the whole chain

`scripts/check_backup_restore.py` runs dump → encrypt → decrypt → restore → compare by calling the backup job's own functions, so what CI proves is the shipping path and not a copy that could drift from it. It also proves it can fail, by feeding itself a truncated ciphertext.

It must run in the backend container — it is the client version there that matters:

```bash
docker compose cp scripts/check_backup_restore.py backend:/app/
docker compose exec -T -w /app backend python check_backup_restore.py
```
