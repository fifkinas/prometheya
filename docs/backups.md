# Database backups — encrypted, and verified by restoring

The 04:00 job uploads `prometheya_db_backup_<date>.sql.enc`, not `.sql`. The dump is the entire personnel file — names, phones, emails, PIN hashes, `tg_chat_id`, hourly rates — so `core/backup_crypto.py` seals it with AES-256-GCM (key from `BACKUP_ENCRYPTION_KEY` via scrypt) before a byte leaves the process, and the plaintext `/tmp` dump is deleted immediately after, not in a cleanup step an upload failure could skip.

- **`BACKUP_ENCRYPTION_KEY` has no default and the job refuses to run without it.** That is deliberate: the alternative is silently shipping the file in the clear. `deploy.yml` checks it alongside `JWT_SECRET_KEY`, so a missing secret fails the deploy instead of the 04:00 job.
- **Store the passphrase somewhere other than the Drive account holding the backups.** Losing it loses every copy — there is no recovery path, by design.
- The format is chunked and each chunk authenticates its own index plus an end-of-file flag, so a truncated or reordered file fails to open rather than restoring as a plausible partial database. `tests/test_backup_crypto.py` proves that.

## What the dump weighs, once the catalogue holds models

Until Ж-2 the dump was text and small. A `catalog_media` row is not: an optimised battery model is about 4.6 MB raw and about 2.0 MB gzipped as it is stored, a photograph a few hundred kilobytes. Eighteen articles with a model each is roughly 36 MB added to the dump, and that figure is paid three times every night rather than once — pg_dump reads it, the AES pass encrypts and uploads it, and the restore-verification writes it into `prometheya_restore_check` and reads it back to compare row counts.

Instructions (З-11) add video. One video can be up to 50 MB, which is more than the whole catalogue's models together, and it costs the same three passes each night.

Orders (У-2) add their papers: an invoice or another document of up to 5 MB, at most ten an order, stored as bytea in `production_order_files` beside the order. At the plan's guess of about twenty orders a month with two files of about 1 MB each, that is roughly 0.5 GB a year (a guess — no order is in the database yet); the size warning below is what says when it has grown past that.

Models compressed on the server («Р-25», `docs/3d-models.md` «The server pipeline») add nothing new to carry. The uploads wait in the `model_spool` volume, which is **not dumped and not backed up**: it is transient by design — an input is deleted the moment its job is `ready` and kept 24 hours when it fails — and a restore that lost it loses only uploads nobody has confirmed, which the uploader sends again. A `ready` job's result is in the dump as bytea in `catalog_media_jobs.content`, a gzip of at most 16 MiB, until it is confirmed into `catalog_media` or deleted; at most one per card, so the queue never weighs more than the catalogue's own models.

**`BACKUP_SIZE_WARN_MB` (default 200) is the one size threshold in the job, and it only warns.** When the dump is bigger than that many megabytes, the nightly Telegram report gains a ⚠️ line under the size: «Дамп більший за N МБ. Найважче в ньому — відео інструкцій: видаліть зайві або стисніть їх, інакше нічний бекап перестане вкладатися у свій час.» The same line goes to the log. The job still uploads, verifies and reports success: the copy is good, and a backup that refused to run because the plant filmed too much would be worse. Nothing is pruned by size. 200 is chosen against the one measured figure above: the catalogue's models are about 36 MB, so 200 leaves more than five times that for the text, the photos and a normal set of videos, and three full-size videos past that are enough to set it off. `0` turns the warning off. Beyond the warning, a night where the dump jumps by more than that day's uploads explain is the signal to look, and a 04:00 window that stops finishing is what growth looks like before anything fails.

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

**Which role dumps (И-8).** The job connects with `BACKUP_DATABASE_URL`, and with `DATABASE_URL` while that is unset or empty (`backup_database_url()`). After the И-8 window it is `prometheya_backup`: it reads every table through `pg_read_all_data`, writes nothing in the plant's database, and holds `CREATEDB` for one reason — the verification above creates `prometheya_restore_check`, restores into it and drops it, all as that role. So the database the role may create is its own, and nothing it creates can touch the plant's. One consequence: a `prometheya_restore_check` left behind by an older run under `admin` cannot be dropped by the backup role, and the check fails until the superuser drops it — step 1 of the window in `docs/database.md`, «Database roles (И-8)». `scripts/check_db_roles.py` runs this same dump → create → restore as the backup role in CI.

## Checking the whole chain

`scripts/check_backup_restore.py` runs dump → encrypt → decrypt → restore → compare by calling the backup job's own functions, so what CI proves is the shipping path and not a copy that could drift from it. It also proves it can fail, by feeding itself a truncated ciphertext.

It must run in the backend container — it is the client version there that matters:

```bash
docker compose cp scripts/check_backup_restore.py backend:/app/
docker compose exec -T -w /app backend python check_backup_restore.py
```

## Rotating the Google Drive credentials

`Backend/token.json` and `Backend/credentials.json` were committed to this repository in five
commits (the earliest is `a699fb8`). They are gitignored and out of `HEAD` now, and the remote is
private — but a Google OAuth **refresh token does not expire**, its scope here is the whole of
`https://www.googleapis.com/auth/drive`, and the folder it reaches holds every nightly dump of the
plant. Anything that reached version control is rotated in full, not in half.

**`BACKUP_ENCRYPTION_KEY` is not part of this and must not be touched.** It was never in a git
tree, and changing it makes every dump already on Drive unopenable — there is no recovery path,
by design (see the top of this document).

Only `token.json` is read at runtime (`services/gdrive_service.py:41`). `credentials.json` is the
OAuth *client* secret: you need it to mint a token, and the plant never reads it, which is why
deploy stopped shipping it there on 05.09.2026. Keep it in the same password manager that holds
the backup passphrase — **not only in GitHub Secrets, which cannot be read back out.**

### The order matters

Mint the new credential first and revoke the old one last. A new OAuth client does not invalidate
the old client's token, so the plant keeps uploading throughout and there is never a window with
no working credential. Revoking first would break the 04:00 and 18:10 jobs for as long as the
rotation takes.

1. **Google Cloud Console → APIs & Services → Credentials → Create credentials → OAuth client ID,
   type «Desktop app».** Download its JSON; this is the new `credentials.json`. Do not delete the
   old client yet.
2. **Save that file outside the repository** — the password manager, or a folder in your own
   profile. A client secret inside the working tree is one `git add .` from the history, which is
   the accident this whole procedure exists to repair.
3. **Mint and prove the new token**, from a workstation (the consent flow opens a browser; the
   factory server has none):

   ```bash
   cd Backend
   venv/Scripts/python ../scripts/rotate_gdrive_token.py \
       --client-secrets ~/prometheya-secrets/credentials.json \
       --out ~/prometheya-secrets/token.json \
       --folder-id <GDRIVE_BACKUP_FOLDER_ID>
   ```

   It refuses to write inside the repository, and it does not report success on a token it has
   not used: after minting it lists the backup folder with the new credential and prints how many
   dumps it can see. A token that mints cleanly and cannot see the folder is the usual failure —
   wrong Google account, or the folder was never shared with it.
4. **Update the GitHub Secret `GDRIVE_TOKEN_JSON`** with the contents of the new `token.json`
   (Settings → Secrets and variables → Actions). `GDRIVE_CREDENTIALS_JSON` is no longer written to
   the server; update or delete it as you prefer, but do not treat it as your copy of the client
   secret — GitHub will not give it back.
5. **Deploy.** Any push to `main` re-writes `Backend/secrets/token.json` on the plant from the
   secret. There is no migration and no schema change in a rotation, so this is a plain container
   swap.
6. **Confirm the plant is actually using the new token** — do not wait for 04:00:

   ```bash
   ssh svob@192.168.0.109
   docker exec prometheya_backend sh -c 'md5sum /app/secrets/token.json'   # changed?
   docker exec prometheya_backend python -c \
     "import asyncio; from services.backup_job import auto_backup_database; asyncio.run(auto_backup_database())"
   ```

   That is the real job: dump, encrypt, upload, restore the ciphertext into
   `prometheya_restore_check`, compare row counts, prune. It Telegrams the director on success and
   raises on failure, so a broken token cannot pass quietly. It leaves one extra dump in the
   folder, which the 30-day prune removes.
7. **Now revoke the old credential**, both halves:
   - Google Cloud Console → Credentials → delete the **old** OAuth client ID.
   - myaccount.google.com → Data & privacy → Third-party apps & sessions → remove the old grant.
8. **Prove the old one is dead.** Re-run step 6 once more; it must still succeed. If it now fails,
   you revoked the client the plant is using — put the previous `token.json` back into the GitHub
   secret and deploy, then start again from step 1.

### Rollback

The previous token stays valid until step 7. Until then, rollback is: restore the old value of
`GDRIVE_TOKEN_JSON` and deploy. After step 7 there is no rollback — mint a new token again. This
is the reason step 6 comes before step 7 and not after it.

### The real fix is not a rotation

A server job should not reach Drive under a *person's* OAuth token at all. This one never expires,
cannot be scoped below full `drive`, and dies silently if the account's password or 2FA changes —
a failure that surfaces on the day a backup is needed. The professional shape is a service account
with a key rotated in IAM, uploading into a Shared Drive that is shared with it, and it is
recorded as **И-7** in `docs/roadmap.md`. Rotating buys time; it does not remove the class of
problem.
