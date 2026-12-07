# Database backups — encrypted, and verified by restoring

The 04:00 job uploads `prometheya_db_backup_<date>.sql.enc`, not `.sql`. The dump is the entire personnel file — names, phones, emails, PIN hashes, `tg_chat_id`, hourly rates — so `core/backup_crypto.py` seals it with AES-256-GCM (key from `BACKUP_ENCRYPTION_KEY` via scrypt) before a byte leaves the process, and the plaintext `/tmp` dump is deleted immediately after, not in a cleanup step an upload failure could skip.

- **`BACKUP_ENCRYPTION_KEY` has no default and the job refuses to run without it.** That is deliberate: the alternative is silently shipping the file in the clear. `deploy.yml` checks it alongside `JWT_SECRET_KEY`, so a missing secret fails the deploy instead of the 04:00 job.
- **Store the passphrase somewhere other than the Drive account holding the backups.** Losing it loses every copy — there is no recovery path, by design.
- The format is chunked and each chunk authenticates its own index plus an end-of-file flag, so a truncated or reordered file fails to open rather than restoring as a plausible partial database. `tests/test_backup_crypto.py` proves that.

## What the dump weighs, once the catalogue holds models

Until Ж-2 the dump was text and small. A `catalog_media` row is not: an optimised battery model is about 4.6 MB raw and about 2.0 MB gzipped as it is stored, a photograph a few hundred kilobytes. Eighteen articles with a model each is roughly 36 MB added to the dump, and that figure is paid three times every night rather than once — pg_dump reads it, the AES pass encrypts and uploads it, and the restore-verification writes it into `prometheya_restore_check` and reads it back to compare row counts.

Instructions (З-11) add video. One video can be up to 50 MB, which is more than the whole catalogue's models together, and it costs the same three passes each night.

Orders (У-2) add their papers: an invoice or another document of up to 5 MB, at most ten an order, stored as bytea in `production_order_files` beside the order. At the plan's guess of about twenty orders a month with two files of about 1 MB each, that is roughly 0.5 GB a year (a guess — no order is in the database yet); the size warning below is what says when it has grown past that.

Trucks («ЗВ-6») add the waybill scans: up to three a truck of up to 5 MB each, outside the order's ten, in the same table (`production_order_files.truck_id`). The ceiling is 15 MB a truck; a scan of a printed waybill is usually a few hundred kilobytes (a guess — no scan is in the database yet), so the weight follows how many trucks leave, and the same size warning catches it.

Models compressed on the server («Р-25», `docs/3d-models.md` «The server pipeline») add nothing new to carry. The uploads wait in the `model_spool` volume, which is **not dumped and not backed up**: it is transient by design — an input is deleted the moment its job is `ready` and kept 24 hours when it fails — and a restore that lost it loses only uploads nobody has confirmed, which the uploader sends again. A `ready` job's result is in the dump as bytea in `catalog_media_jobs.content`, a gzip of at most 16 MiB, until it is confirmed into `catalog_media` or deleted; at most one per card, so the queue never weighs more than the catalogue's own models.

**`BACKUP_SIZE_WARN_MB` (default 200) is the one size threshold in the job, and it only warns.** When the dump is bigger than that many megabytes, the nightly Telegram report gains a ⚠️ line under the size: «Дамп більший за N МБ. Найважче в ньому — відео інструкцій: видаліть зайві або стисніть їх, інакше нічний бекап перестане вкладатися у свій час.» The same line goes to the log. The job still uploads, verifies and reports success: the copy is good, and a backup that refused to run because the plant filmed too much would be worse. Nothing is pruned by size. 200 is chosen against the one measured figure above: the catalogue's models are about 36 MB, so 200 leaves more than five times that for the text, the photos and a normal set of videos, and three full-size videos past that are enough to set it off. `0` turns the warning off. Beyond the warning, a night where the dump jumps by more than that day's uploads explain is the signal to look, and a 04:00 window that stops finishing is what growth looks like before anything fails.

## What is NOT in the copy: the files of «Звернення» («ЗК-1»)

The photos and videos workers attach to their «Звернення» live on the named
volume `request_media` (`/var/lib/prometheya/request_media`, the backend's
alone; on the plant's host `/var/lib/docker/volumes/prometheya_request_media/_data`),
**not in the database and so not in any dump, on Drive or on the standby**.
The owner chose this on 06.12.2026 (P-180 D5, question 2 «a»): every dump would
otherwise carry every video into each of the dozens of copies Drive holds, for
ever. The price, said plainly: **a dead disk loses these files.** The words of
every request, its answer and the file rows (name, size, sha256) are in the
dump and survive; a restored database shows each lost file as «Файл не знайдено
на диску сервера. Слова звернення збереглися, а файл — ні.» Nothing deletes a
file (rule «Ш»). The guard is the volume's size: from 16 GiB the programmer gets
one Telegram line a day, from 20 GiB a new file is refused while the words
still go. Expected growth is a hypothesis: 5–20 videos a month at about 30 MB,
2–7 GB a year. The standby does not pull the volume either, as it does not pull
`model_spool`. Copying it is a manual `docker run --rm -v
prometheya_request_media:/m -v "$PWD":/out alpine tar -C /m -czf
/out/request_media.tgz .` when somebody wants one.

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

## From the panel (И-1)

«Система» → «Резервна копія» (`BackupPanel.tsx`, 18.10.2026) answers «when was the last good copy» on screen and offers the two things somebody does about it. Until it existed the only record of a night was its Telegram message, and a copy before a risky step was `ssh` and `pg_dump` by hand.

**The programmer alone.** Every route below in `api/routers/director.py` sits behind `core/security.RequireProgrammer(«Резервні копії бази робить і завантажує лише програміст»)` — the card's system role, not a rank and not a right, so «Директор» at the same rank 6 is refused and no tick in «Права посади» opens it (`docs/auth.md`, «The programmer's door»). The card is drawn for `viewerRole === 'programmer'` only; nobody else is told it exists. **The gate comes before the bucket**: each `RateLimit` is a parameter of the route declared after `_programmer`, which FastAPI resolves in order, so a director's refused calls from the plant's one NAT address spend none of the programmer's three an hour (the review of 19.10.2026; a route-level `dependencies=[…]` would run first).

| Route | What it does |
|---|---|
| `GET /director/backup` | `{running, last, schedule, keep_days, keep_minimum, key_set, drive}`. `schedule` is `BACKUP_SCHEDULE` rendered as «04:00», «18:10» — the same constant `start_scheduler()` unpacks into the two cron triggers, so the card cannot name a time the scheduler does not run. `key_set` says whether `BACKUP_ENCRYPTION_KEY` is there, never the key; without it the card turns both buttons off and prints the job's own refusal under them. `drive` is `{kind, email, key_id}`, the Drive identity the uploads go out under, read from the key file without the network («The Drive credential» below). Bucket `backup_status`, 120 per 60 s. |
| `POST /director/backup/run` | 202 and the night's whole chain in a background task: dump, encrypt, Drive, prune, restore-verification, the Telegram report. Bucket `backup_run`, 3 per hour. One journal line «Резервна копія» / «Створив копію вручну». |
| `POST /director/backup/download` | Step one of the download: a fresh dump sealed with the same key, answered as JSON `{token, file_name}`. Google is not in the chain. Bucket `backup_download`, 3 per hour. One journal line «Завантажив копію (.sql.enc)». |
| `GET /director/backup/download/{token}` | Step two: the sealed file, once, streamed as `prometheya_db_backup_<stamp>_manual.sql.enc` with `Content-Disposition`. 404 «Цю копію вже завантажено або вона застаріла…» for a token already fetched, older than `SEALED_COPY_TTL_SECONDS` (600) or not 32 hex characters. No bucket: the token is 128 random bits handed only to the programmer who sealed it. |

**Why the download is two requests** (the review of 19.10.2026). The first build had one `GET` the card opened in a new tab; every refusal — no key, the door, the bucket, a failed `pg_dump` — then showed that tab raw JSON and the card said nothing. Now the POST does everything that can fail and answers JSON, so each refusal is an `ApiError` and its sentence stands on the card; only a sealed file gets a token, and the card hands the token's address to the browser's own download (an `<a download>` click — no new tab, and no blob of the whole plant in the page's memory). The sealed file waits in `/tmp` as `prometheya_db_backup_<stamp>_manual_<token>.sql.enc`; `take_sealed_copy` claims it by a rename, so two fetches of one token cannot both get it, and the response's background task deletes it once sent. A copy nobody fetched — a closed tab, or nginx's 300 s ending a long dump before the POST's answer arrived — is deleted once it is older than the TTL by the next seal, the next fetch, or the sweep job «Прибирання незавантажених копій бази» every five minutes (`sweep_sealed_copies_job`, the same sweep, under `job_guard`). The sweep takes claimed `.sending` files too, by the same TTL counted from the claim: FileResponse skips its background unlink when it answers a malformed `Range` with 400/416, so a claimed copy can outlive its response.

**Under view-as** the writes are the mode's own refusal (`VIEW_AS_WRITE_REFUSAL`: every method but GET), and the fetch — a GET, which the mode lets through as the viewed person — refuses on its own: «Копію бази не завантажують у режимі перегляду очима іншого…». Without that a programmer wearing another programmer's screen would carry the database home under that person's name in the journal.

**What the job remembers** lives in Redis, written by `auto_backup_database` for every run — scheduled or pressed:

- `backup:last` — `{at, ok, size_bytes, verify_note, link, started_by, error}`, overwritten by each run, no TTL. `verify_note` is the restore-verification sentence without its leading mark; `error` is the job's own sentence when it failed. `started_by` is the presser's name, `null` for the schedule. While Redis holds no record — after a restart, or before the first copy — the card says so («Остання копія невідома: у Redis немає запису про жодну копію…») instead of guessing; the Telegram report is still the record of every night.
- `backup:running` — the lock, `{since, by}`, `SET NX EX 1800`. The route claims it **before** answering 202 and hands the job `claimed=True`, so two presses a second apart get one copy and one 409 «Копія вже створюється — почав … о …» (or «…за розкладом — почалася о …»). A scheduled run that finds the lock held logs one line and returns: the pressed copy that holds it is the same chain. The job deletes the lock in a `finally`; the route lets it go itself (`release_backup_lock`) when its journal write fails, since no run will start; the 30-minute expiry is only for a process killed mid-run.

Without Redis the lock is skipped (`claim_backup_lock` answers yes): a backup that refused to run because the cache was down would be worse than two overlapping ones.

**Refusals, all 409 in the job's words:** no `BACKUP_ENCRYPTION_KEY` (on the run the job's own sentence; on the download «…відкритий дамп із ПІБ, телефонами й ставками сервер не видає» — the download never falls back to plaintext); a held lock (the run only — the download is a separate dump and does not wait); the standby machine (`core.quarantine.is_quarantined`, «На резервній машині копій не створюють» — И-2's box restores copies, it never makes them).

**The download leaves nothing behind.** `seal_manual_copy` dumps through the job's own `_dump_database`, encrypts in `asyncio.to_thread`, and deletes the plaintext at once; any failure deletes both files before the 409, and a journal write that fails deletes the sealed file too. Opening it is the same `python -m core.backup_crypto decrypt` as «Restore» above.

Tests: `tests/test_gdrive_service.py` (the credential, the request shapes, the named failures, the prune — «The Drive credential» below), `tests/test_backup_panel.py` (the door, the buckets left alone by a refused director, the lock and its release, the 409s, a pressed run that fails — `backup:last` with `ok: false` and one Telegram alert —, the download decrypting back to the dump with no file left in `/tmp`, one fetch per token, the sweep, view-as), `tests/test_backup_job.py` (`backup:last` after a good night and after a failed one that still raises; an upload failure carries the upload's reason into the raise and `backup:last.error`).

## The copy that waits on the server («И-13»)

**A sealed copy Drive did not take is kept and sent again; it is never deleted for a missing link.** On 27.11.2026 the 18:10 copy (44 642 808 B, verified by restore) was deleted four seconds before the server's own Wi-Fi came back, because the run's `finally` removed both files before raising (plan P-170).

- **Where it waits.** The named volume `backup_spool` at `/var/spool/prometheya/backups` (backend only; the image creates the directory owned by `app`, the `models` line's twin). On the plant's host it is `/var/lib/docker/volumes/prometheya_backup_spool/_data`. It outlives every deploy and every rollback: `up` never removes a named volume, and the rollback reuses the same compose file, so its list needs nothing new. The dump is sealed straight into the spool (`_backup_once`); the plaintext still dies in `/tmp` before anything leaves the process. Where the spool is not a writable directory (a local stack without the volume) the sealed file goes to `/tmp` and the run behaves exactly as before.
- **What is kept.** The sealed `prometheya_db_backup_<stamp>.sql.enc` under its own name plus a sidecar `<name>.json` — `{made_at, dump_size, verify_note, reason, first_reason, tries, failed_at, next_try_at, alerted, evicted}`, written temp-file-then-rename. It is kept on any upload failure, verified or not. A sealed file found without a sidecar and older than the 30-minute lock (a process killed mid-run) is adopted with the reason «запуск копії перервано до завантаження на Диск».
- **A kept copy restores exactly like a Drive copy** and opens with the key of its day — the `BACKUP_ENCRYPTION_KEY` the server held when it was made: copy the file off the host and run «Restore» above.
- **The retry job «Довантаження копії бази»** (`retry_kept_copies_job`, every minute, `job_guard`, re-raises): for each kept copy, oldest first, whose `next_try_at` has come — one upload try. The steps after the failed run: 2, 5, 10, 20, 40 and 60 minutes, then every 60. A good scheduled or pressed copy delivers the waiting ones right after its own upload, ignoring `next_try_at`, oldest first; every kept copy is uploaded, none is skipped because a newer one is up. One `asyncio.Lock` serialises the deliveries; nothing runs under quarantine. Delivery (`_deliver`) is the run's own tail: the vault's copy, the prune, the success message, `backup:last` = ok, the file and its sidecar unlinked.
- **At most six wait** (`BACKUP_SPOOL_KEEP`, three days of two runs). A seventh deletes the oldest.
- **The card** («Система» → «Резервна копія») reads the spool at request time: `GET /director/backup` carries an optional `kept: [{name, made_at, size_bytes, reason, next_try_at}]`, and each copy is one line under the last run: «На сервері чекає завантаження: копія від {DD.MM HH:MM} ({size}). Причина: {reason}. Наступна спроба о {HH:MM}.» `backup:last` of a kept run carries `kept: true` and `next_try_at`.

**Who is told, and in which words.**

- A cause that can heal (a timeout, a dropped link, a 5xx — `DriveUpload.retryable`) does not raise: the run logs at ERROR, writes `backup:last` with `ok: false` and the kept flag, and the retry job owns the alarm. A copy still not on Drive 20 minutes after it was made is told once (the sidecar gets `alerted` first, then the job raises): «Копія бази від {DD.MM HH:MM} збережена на сервері, але на Google Диск не завантажилась: {reason}. Спроб: {n}. Сервер пробує далі сам — наступна спроба о {HH:MM}.» Later failures of that copy are WARNING lines.
- A cause that cannot heal by itself (a rejected key, a full Drive, a missing folder) raises at once, as before, plus «Копію збережено на сервері — після виправлення сервер довантажить її сам.» So does a failed restore check with no link: the copy waits, the alarm is immediate.
- The copy could not be kept either: the old delete-and-raise, plus «Зберегти копію на сервері теж не вдалося: {чому}.»
- A copy that arrives late: the usual «БЕКАП СИСТЕМИ УСПІШНИЙ» plus «⏱ Копію від {HH:MM} довантажено о {HH:MM} з {n}-ї спроби. Перша спроба: {reason}.»
- The run that evicts the oldest adds to its alarm: «Найстарішу збережену копію від {DD.MM HH:MM} видалено: на сервері лишаються останні 6.»

Not built: a «Довантажити зараз» button (the next press of «Зробити копію зараз» delivers the waiting ones), a long-term local archive (the spool is a waiting room). Tests: `tests/test_backup_spool.py`; the compose check knows the volume (`tests/test_check_compose.py`).

## Restoring days a purge removed (Ш-2)

Until «Ш-1» (16.10.2026) two night jobs deleted business rows: at 03:00 every **exported** shift older than sixty days with its `attendances` and `work_logs` (`attendance_audit` went with the attendances by `ON DELETE CASCADE`; `material_transactions` kept their rows and lost only `shift_id`, `ON DELETE SET NULL`), at 03:35 `attendance_history` and `worker_journal` rows older than sixty days. On the plant on 16.10.2026 the exported shifts started at 18.08 although the first shift is 28.07. Every Drive copy dated **16.09–26.09.2026** still holds those rows: the first night the sixty-day rule deleted a day was 27.09.

`scripts/restore_purged_days.py` brings them back from one such copy. It decrypts the file with the container's own `BACKUP_ENCRYPTION_KEY`, restores it into `prometheya_restore_check` with the night check's own helpers (`ON_ERROR_STOP=1`; it refuses when that database already exists — the 04:00 or 18:10 job may be using it — and never drops one it did not create), and copies into the live database **only what the purge took**:

| Table | Copied | Reported, never copied |
|---|---|---|
| `shifts` | absent live, `exported` in the copy | absent live and not exported (a draft, a closed day) |
| `attendances`, `work_logs` | of those shifts, absent live | absent live while their shift is live — the author removed them |
| `attendance_audit` | of the attendances above, absent live | any other absent row |
| `attendance_history`, `worker_journal` | absent live and older than the live table's oldest row (the purge's edge) | absent live and newer than that edge |
| `material_transactions` | nothing | the count of live rows with `shift_id` NULL whose copy row points at a shift being restored — the owner decides about them later |

Columns go by the names the copy and the live table share, so a copy older than the live schema works: a live column the copy lacks takes its server default, and a live NOT NULL column without a default that the copy lacks stops the run. Original ids are kept, sequences are not touched (the ids are below the live maximum). A row whose foreign key points at a row absent live — a worker deleted before «Ш-3», or a shift skipped for that reason — is skipped and listed by id, and so is a row that would collide with a live row on a unique key. Before anything is planned, every foreign key in the copy to `shifts.id` or `attendances.id` is listed; a table the script does not know stops the run, because it may have cascaded too. Nothing is updated, nothing is deleted. The dry run prints per table the count, the days and the skipped and reported counts; `--apply` writes the same rows in one transaction and one line in the action journal under «Система» from «Скрипт «Ш-2»»: «Відновлено з копії від 26.09.2026: N змін, M відміток явки, …». Exit 0 on success, «nothing to restore» included; 1 on a refusal, with nothing written.

**The owner's steps, in order:**

1. **Download one copy.** In the Drive backup folder (the link is in every night's Telegram report) take one `prometheya_db_backup_2026-09-DD_HH-MM.sql.enc` dated **16.09–26.09.2026**, keeping its name — the date in the name goes into the journal line. Each one holds every shift since 28.07; a later one holds the rows as they were later (a correction made after 16.09 is in it), so 26.09 is the best if it is still there. The rotation removes one a day; the 26.09 copy leaves the Drive ≈ 26.10.
2. **Put it and the script on the server** — from the computer the file was downloaded to, in the repo checkout (`dev` holds the script; it needs nothing the plant's image lacks):

   ```bash
   scp ~/Downloads/prometheya_db_backup_2026-09-26_04-00.sql.enc scripts/restore_purged_days.py svob@192.168.0.109:/tmp/
   ```

3. **Into the backend container:**

   ```bash
   ssh svob@192.168.0.109
   docker cp /tmp/prometheya_db_backup_2026-09-26_04-00.sql.enc prometheya_backend:/tmp/
   docker cp /tmp/restore_purged_days.py prometheya_backend:/app/
   ```

4. **The dry run** — it restores the copy into the scratch database (a minute or two), reads, prints, and writes nothing:

   ```bash
   docker exec -w /app prometheya_backend python restore_purged_days.py \
       /tmp/prometheya_db_backup_2026-09-26_04-00.sql.enc
   ```

5. **Read the counts.** «Зміни: до копіювання N (дні 28.07.2026 – 17.08.2026)» is the expected shape; the days must end before the live table's oldest exported day (18.08 on 16.10.2026). Skipped and reported rows are listed by id only. The run ends with «Сухий прогін: нічого не записано. Для запису — --apply». A refusal names its cause and writes nothing.
6. **`--apply` at a quiet hour** — not 17:20–18:20 (the reminder, the 17:40 export, the 18:10 backup), not 02:50–03:45 (the night jobs), not while the 04:00 or 18:10 backup is running; the plan's window is 06:30:

   ```bash
   docker exec -w /app prometheya_backend python restore_purged_days.py \
       /tmp/prometheya_db_backup_2026-09-26_04-00.sql.enc --apply
   ```

   A second `--apply` with the same copy restores nothing (every id is live by then) and writes no journal line, so running it again is harmless; a second copy can be run the same way and adds only what the first did not have.
7. **Remove the file** — it is the whole plant, encrypted:

   ```bash
   docker exec -u 0 prometheya_backend rm -f /tmp/prometheya_db_backup_2026-09-26_04-00.sql.enc /app/restore_purged_days.py
   rm -f /tmp/prometheya_db_backup_2026-09-26_04-00.sql.enc /tmp/restore_purged_days.py
   ```

The script drops the scratch database and the decrypted plaintext (`/tmp/prometheya_restore_check_sh2.sql`, not the night job's path) in `finally`, after a refusal too; if the drop itself fails it says so, and the next night's job drops it. Pinned by `Backend/tests/test_restore_purged_days.py` — two real databases in the test server, a copy built from the models with a column missing, and the whole run (pg_dump → encrypt → the script) where the client tools match the server.

## The password vault («И-5a»)

**What is copied.** «Сховище паролів (Vaultwarden)» — the `vault` service in `docker-compose.yml` — keeps everything in the `vault_data` volume: `db.sqlite3` (every account, item, organisation and event), `rsa_key.pem` (the key that signs logins — without it everyone is signed out, nothing is lost), `config.json` (what was saved on `/vault/admin`; absent until then), `attachments/` and `sends/`. `icon_cache/` is a cache and stays behind. This is the list in the Vaultwarden wiki's «Backing up your vault». Since «В-32» the backend does **not** mount the volume: read access to `vault_data` is the vault's server side (the items stay encrypted by each person's key, but the file is everything an offline attack on a weak master password needs), and a backend compromise is the likeliest one on this server. Two containers mount it — the vault, its only writer, and the `vault_backup` sidecar, read-only.

**How.** The vault runs SQLite in WAL mode, so its last commits sit in `db.sqlite3-wal` until a checkpoint, and a file copy of `db.sqlite3` restores without them — or not at all. `services/vault_backup.py` takes `sqlite3.Connection.backup()` — SQLite's online backup, consistent while the vault keeps writing — into memory, proves it with `PRAGMA integrity_check`, and writes the tar with the key, the config and the files. Nothing unsealed is written anywhere: the tar goes straight into `core/vault_seal.py`, and only the sealed stream reaches a disk. `tests/test_vault_backup.py` holds a writer open with commits never checkpointed and proves the copy has them.

**The sidecar («В-32»).** `vault_backup` in `docker-compose.yml` is the backend image running `python -m services.vault_backup --daemon` under the `vault-backup` profile: `network_mode: none`, a read-only root, `user: app`, every capability dropped, no `env_file` — it holds no secret at all. Its four mounts are `vault_data:/vault-data:ro`, `vault_backups:/vault-backups` (where the copies go), `vault_sign:/sign` (its own signing key, «И-5a-fix-2» — no other service mounts that volume, `test_check_compose.py` holds it so) and `./vault/backup.pub` → `/run/vault_backup.pub`, the **public** key deploy.yml writes from the GitHub Variable `VAULT_BACKUP_PUBLIC_KEY` (`create_host_path: false`, so a missing key is a failed start, not an empty directory). At 02:20 Kyiv it seals one snapshot twice — `vault_<YYYYMMDD-HHMM>.full.enc` (everything) and `.core.enc` (without `attachments/` and `sends/`) — beside `vault_<stamp>.meta.json` (stamp, `sealed_at`, users, items, files, size, the key's id, each copy's sha256) and `latest.meta.json`; it keeps 7 days and always the newest night. At start it seals at once if `latest.meta.json` is missing or older than 26 hours. `--seal-now --core` writes one on-demand copy under `now/` (stamp with seconds, kept 24 h, never `latest`) and prints its meta's name — the standby's bundle uses it.

**The seal.** `core/vault_seal.py`: an ephemeral X25519 key against the standby's static one, HKDF-SHA256 into an AES-256-GCM key, the stream cut into 1 MiB chunks, each authenticated with its counter and a final flag, so a truncated, reordered or appended copy is refused, never half-opened. The 56-byte header (`PRMVLT1`, the ephemeral public key, the recipient key's 8-byte id, the nonce prefix, the chunk size) is authenticated too. The private key exists only on the standby (`/etc/prometheya-standby/vault_backup.key`) and on the owner's offline copy — the plant never holds anything that opens a vault copy. `python -m core.vault_seal keygen --dir D` / `seal IN OUT --pub P` / `open IN OUT --key K`; `-` is stdin or stdout. The module imports only the standard library and `cryptography`, and `scripts/standby/vault_seal.py` is a byte-for-byte copy of it (a test holds the two equal): the standby opens copies with its own `python3`, never with an image the primary built.

**The signature («И-5a-fix-2»).** Sealing proves nothing about who sealed — anyone can seal to a public key. So the sidecar also signs: at its first start it makes an Ed25519 key in its own volume (`/sign/vault_sign.key`, 0600, made once and kept), writes the public half to `/vault-backups/sign.pub`, and beside every copy writes `<copy>.sig` — two lines, the name the copy was signed under and the base64 Ed25519 signature over `sha256(file bytes) || name`, so a copy renamed on the way (the bundle's `vault-data.enc`, Drive's `prometheya_vault_backup_<date>.tar.enc`) still verifies and says which file it was. The key's **fingerprint** is the first 16 hex characters of the sha256 of the raw public key: `python3 vault_seal.py fingerprint sign.pub`. `verify FILE SIG --pub sign.pub` prints the signed name or refuses with «підпис копії … не збігається з ключем підпису …». The format of the sealed file itself (`PRMVLT1`) is unchanged; the signature is a separate file.

**On Drive, with the dump.** `backup_job._backup_vault` runs once the dump is on Drive. The backend mounts `vault_backups` read-only and uploads the newest night's `.full.enc` **as it is** — `prometheya_vault_backup_<date>.tar.enc`, in the same Drive folder — and beside it its signature `prometheya_vault_backup_<date>.tar.enc.sig` and the signing key `prometheya_vault_backup_<date>.sign.pub` («И-5a-fix-2»), all three pruned by their own prefix with the same 30 days and a floor of seven nights — 21 files, three a night (`VAULT_DRIVE_FILES_PER_NIGHT`, `prune_old_backups(prefix=…)`), so the vault's files never halve the dumps' floor. It checks the file's sha256 against its meta and its signature against `sign.pub` first (a copy without its `.sig` is not uploaded) and cannot check more: it holds no key that opens it. The success message says what the meta says and names the signing key — «🔐 Сховище паролів: копія від 24.10 02:20 — користувачів N, записів M, файлів K, X МБ; ключ підпису <fingerprint>; перевірку відкриттям робить резервний бокс.» That fingerprint is what the standby's pin and the «Доступи» entry are compared with. The proof by opening is the standby's: every rehearsal opens the bundle's copy and counts it (below). Both backups of the day (04:00 and 18:10, `BACKUP_SCHEDULE`) upload the same night's copy; Drive's prune keeps it bounded.

**A vault that cannot be copied does not fail the night.** The dump is up and verified by then, and «бекап не вдався» would be a lie about it: the message says «⚠️ Сховище паролів: копію не вивантажено — <the reason>» instead — «запечатаної копії немає — обробник копій не запущено або не задано ключ VAULT_BACKUP_PUBLIC_KEY», or the sha256 mismatch by file name — and that night's vault copies on Drive are not pruned. No `/vault-backups` at all — a laptop, the e2e stack, a plant before the deploy — is one log line and no line in the message. The heartbeat watches the same folder (`heartbeat.vault_copy_state`). Neither `latest.meta.json` nor `sidecar.started` is the sidecar that never started — the plant before the owner's step «Ш-15» (no `VAULT_BACKUP_PUBLIC_KEY`, so deploy.yml leaves the `vault-backup` profile off): **not configured**, no alarm, and the «Резервна копія» card in «Система» says in yellow «Копії сховища паролів не налаштовано: немає ключа VAULT_BACKUP_PUBLIC_KEY. Крок Ш-15 — …» («И-5a-quiet»). The marker is there because the backend cannot see `vault/backup.pub` itself — only the sidecar mounts it: `vault_backup.daemon` writes `sidecar.started` (`SIDECAR_STARTED`, the Kyiv time inside, through a temp file and a rename) at every start before its first sleep; a marker it cannot write is one log line, never a stopped daemon, and the prune never takes it. A sidecar that ran but left no copy, or a copy older than 26 hours, is the alarm «копії сховища паролів немає — обробник копій запущено, але жодної копії він не зробив …» / «копія сховища не робилася з DD.MM.YYYY HH:MM» (`docs/monitoring.md`), red on the same card.

**Ownership.** The vault's image runs as root with the default umask, so its files are `0644` and the sidecar's uid 1000 (`app`) reads them (checked on 1.37.4, 23.10.2026). Setting `UMASK` on the vault would stop every night's copy with «Permission denied». The image creates `/vault-backups` owned by `app`, so a fresh `vault_backups` volume is the sidecar's to write.

### Restoring the vault

The order matters: a `db.sqlite3-wal` left beside a restored database would be replayed over it.

From Drive, take the night's three files — the `.tar.enc`, its `.tar.enc.sig` and its `.sign.pub`. **Before anything is opened**, compare the fingerprint with the «Доступи» entry (kind `key`, «Ключ підпису копій сховища») and with the standby's pin; a different fingerprint is a copy somebody else signed — stop and ask the owner.

```bash
# on the standby (or wherever the offline private key is): the key never goes to the plant,
# and never into a container -- this box's python3 and ~/standby/vault_seal.py only
python3 ~/standby/vault_seal.py fingerprint prometheya_vault_backup_<date>.sign.pub   # = «Доступи»
python3 ~/standby/vault_seal.py fingerprint ~/standby/vault_sign.pub                 # = the same
python3 ~/standby/vault_seal.py verify prometheya_vault_backup_<date>.tar.enc \
  prometheya_vault_backup_<date>.tar.enc.sig --pub ~/standby/vault_sign.pub         # prints vault_<stamp>.full.enc -- the night you took, or stop
python3 ~/standby/vault_seal.py open prometheya_vault_backup_<date>.tar.enc vault.tar \
  --key /etc/prometheya-standby/vault_backup.key
docker compose stop vault                                  # 1. nothing may write while it is replaced
docker run --rm -v prometheya_vault_data:/data -v "$PWD:/in:ro" alpine:3.20 \
  sh -c 'rm -f /data/db.sqlite3-wal /data/db.sqlite3-shm && tar -x -C /data -f /in/vault.tar'   # 2. stale WAL out, 3. the copy in
docker compose start vault                                 # 4.
shred -u vault.tar                                         # the plaintext holds config.json
```

Then `https://svarog.net.ua/vault/alive` answers 200 and a person signs in with their own master password — the copy holds only what Vaultwarden itself stores, encrypted by each person's key. The restore is also the way back from an upgrade: a newer Vaultwarden migrates the database, and the older binary cannot open what it wrote.

## The second machine (И-2)

**Three copies, three places.** The live database on the primary's disk; the standby's pulls on the second box in the server room (`scripts/standby/`); the nightly `.sql.enc` on Drive. The Drive chain above is untouched — it stays the off-site copy. The standby exists because the server keeps none of its own backups (`backup_job.py` deletes both files in its `finally`) and the Drive token that uploads them can also delete them: a threat that reaches the token reaches every copy. The standby holds no Drive token and pulls nothing from Drive. (The bundle below does carry `Backend/secrets/` — the token and, since «И-7a», the service account's key — for a failover; under `QUARANTINE=1` every Drive call is refused before a credential is read, and `--break-in` empties the folder.)

**The pull.** The standby pulls; the primary holds nothing that reaches the standby. One SSH key on the standby runs `serve.sh` on the primary and nothing else (`scripts/standby/install-primary.md`): `dump` is `pg_dump` over the db container's own socket with `PG_DUMP_FLAGS` — a test keeps the two equal — as `prometheya_backup` once И-8 has created it and as the superuser until then; `counts` is the job's per-table row count, read right after the dump. The dump crosses the wire inside SSH and is sealed on arrival with `core/backup_crypto` and the same `BACKUP_ENCRYPTION_KEY`, read from the pulled `Backend/.env`, so every copy at rest on either box is `.sql.enc` and opens exactly as a Drive copy does («Restore» above). Hourly at :30 from 06:30 to 20:30 and once at 04:30 (`--nightly`): the copy is at most an hour old in working hours and eight hours overnight, against fourteen for the Drive chain. A failed pull is one Telegram line to `STANDBY_CHAT_IDS`, once per outage, and one line when it recovers.

**A copy is three files of one hour** — `pulls/<stamp>.sql.enc`, `<stamp>.counts` and `<stamp>.bundle.tar` (the compose file, both `.env` files and the vault's, `Backend/secrets/`, `scripts/db_roles.sql`, the certificate volume and the password vault's sealed copy with its meta, as the primary had them at that pull); a copy missing any of the three is not a copy. `--copy <stamp>` on the rehearsal and the failover restores that stamp's dump with that stamp's compose file, `.env` and certificate, so «a copy from before the attack» means the whole copy, and a compose file poisoned at 20:00 leaves every stamp before 20:00 usable.

**Retention.** Hourly copies are kept three days (a weekend nobody looked), nightly ones thirty (Drive's `BACKUP_KEEP_DAYS`), the three files of a copy pruned together; the newest copy is never deleted, whatever its age. A copy weighs about the nightly dump (the bundle is kilobytes and one certificate), so at the 200 MB warning above the pulls take about 15 GB — the reason the box needs a real disk and a 15 GB thin client is not it.

**The rehearsal, every night at 04:35.** The newest copy is restored into the standby's own Postgres with `ON_ERROR_STOP=1`, `scripts/db_roles.sql` and the passwords from the pulled `.env` are applied, the restored row counts are compared with the counts taken at the dump (the table list equal, the total within 1 %), and the stack starts for real — db, redis, backend and frontend — under `QUARANTINE=1` from `docker-compose.standby.yml`, which lives in the standby's own `~/standby/` beside the scripts and never comes from the primary, so it sends nothing anywhere; `/health` must answer with `"scheduler": "quarantine"`. Then it stops, and the report goes to Telegram and to a healthchecks.io check of its own (`docs/monitoring.md`, «Дія 4»). On the dev machine the whole chain took 7 s to pull and 54 s to rehearse (66 tables, 409 rows, difference 0); the images, which cross the wire only after a deploy changed them, were 1 072 MB.

**What a compromised primary can and cannot do («И-2d»).** The standby runs the plant's own stack definition against the plant's own images — that is what the rehearsal proves — so what the primary sends is read before any of it runs:
- **The bundle** is listed by `scripts/standby/check_bundle.py` (the host's `python3`, stdlib only) before a byte is unpacked: only regular files and directories, only the names `serve.sh` writes (`./docker-compose.yml`, both `.env` files, `./vault/.env`, `./Backend/secrets/*.json`, `./scripts/db_roles.sql`, `./STANDBY_PROJECT`, `./certbot-etc.tar`, `./vault-data.enc`, `./vault-meta.json`, `./vault-data.sig`, `./vault-sign.pub`), no setuid, setgid or sticky bit, no member twice, at most `BUNDLE_MAX_MB` = 64. A symlink, a hard link, a device or any other name refuses the pull before the copy is written.
- **The compose file** is rendered by `docker compose config` and read by `scripts/standby/check_compose.py` (the host's `python3` — what is judged is never the judge) at the pull, before the rehearsal's `up` and before the failover's `up`. Every key is on an allowlist of what the plant's stack uses (a key compose learns next year is refused by name until somebody has read it), and it refuses, naming the service and the key: `privileged`; `pid`, `ipc` or `network_mode` of `host`, `container:` or `service:`; `userns_mode`, `cgroup_parent`, `cgroup: host`; any `cap_add` or `devices`; `device_cgroup_rules` other than the printers' `c 180:* rmw`; `security_opt` other than `no-new-privileges:true`; `runtime`; `volumes_from`; a bind mount whose real path (through `..` and symlinks) is not under the unpacked stack, not `/dev` read-only and not the sound socket the script chose; a port published beyond `127.0.0.1` other than 80, 443 and 3000; a top-level volume with a driver other than `local` or with `driver_opts`, a network with a driver other than `bridge`, any `secrets` or `configs`. In the rehearsal it also requires the quarantine of the standby's override on `backend` and the `primary-only` profile on `bot`, `model_worker` and `certbot`. A refusal fails the pull at the hour the file changed — the copies before it stand — with the line «docker-compose.yml основного: backend — … так завод не запускають»; after a deploy that legitimately changes the shape, `~/standby` is updated on the standby (`scripts/standby/install.md`) and CI's `test_check_compose.py` has already demanded the allowlist grow in the same PR.
- **The sound socket** the stack binds is the standby's own choice (`PULSE_SOCKET_DIR` exported by the script, the shell beating `.env`), never the path the pulled `.env` names.

So, once И-2d is on the box: a compromised primary **can** feed a poisoned dump (passed over with `--copy`), stop the pulls (loud — the standby's own healthchecks check, a channel the primary cannot redirect), lie about its own row counts, or swap the bot token the standby reports with; it **cannot** run a container with host access on the standby, write outside `~/standby/stack/<project>` and the named volumes, or change the override the rehearsal starts under. **Accepted, said here:** `docker load` of an attacker's image archive is parsed by dockerd as root — the risk every registry pull carries; the box keeps `unattended-upgrades` on `docker-ce` (`scripts/standby/install.md`). And an image that lies inside its own container — a `decrypt_stream` that emits another dump — is the attacker's own data lying about itself, which `--copy` answers. The first step of a suspected compromise is still to stop the standby's cron (`docs/failover-runbook.md`, case 2) — no new copy is wanted from a box that was taken — and the failover is `--break-in`.

The model spool (`model_spool`) is not pulled, as it is not dumped.

**The password vault in the bundle («И-5a», «В-32»).** `serve.sh bundle` asks the sidecar for `python -m services.vault_backup --seal-now --core` — the same consistent copy as the night's, without `attachments/` and `sends/` (so one attached scan can never push the bundle past its 64 MB cap and stop every pull), sealed to the standby's key — accepts only a printed name of the exact shape `now/vault_<YYYYMMDD-HHMMSS>.meta.json`, and reads that meta, its `.core.enc`, its `.core.enc.sig` and the sidecar's `sign.pub` with `docker exec … cat` into `./vault-meta.json`, `./vault-data.enc`, `./vault-data.sig` and `./vault-sign.pub`. The bundle never mounts `vault_data`, and the primary never holds an unsealed copy. A vault that cannot be copied — no sidecar, no key yet — costs the bundle its vault, never the pull. The rehearsal and the failover restore it with `restore_vault` (`lib.sh`): the sealed file's sha256 is checked against the meta (`check_bundle.py --vault-sealed`); no key on the box refuses with «немає ключа копій сховища», and a box without `python3-cryptography` with «… встановіть: sudo apt install -y python3-cryptography»; then the signature («И-5a-fix-2») is verified against `~/standby/vault_sign.pub` — pinned from the first copy that ever arrived (TOFU, logged with its fingerprint), and a copy signed by any other key is refused with «підпис копії не збігається із закріпленим ключем (vault_sign.pub) — зміну ключа підтверджує власник руками» (`scripts/standby/install.md`, «Закріплений ключ підпису»). A signature proves who signed and under which name, not which copy the meta meant, so two checks follow («И-5a-fix-2b» — the review's replay finding: a primary that was taken over could otherwise hand back an older copy it once signed, beside a meta that names it). **The name:** the name `verify` prints must be the meta's `copies.core.file` exactly, and of the one shape the sidecar writes — `vault_<YYYYMMDD-HHMMSS>.core.enc` (or a night's `vault_<YYYYMMDD-HHMM>.core.enc`; `check_bundle.py --vault-name`, its stamp formats held equal to `vault_backup.py`'s by a test) — or the copy is refused with «підпис належить копії X, а опис веде до Y — том не змінено» / «назва копії X — не vault_<час>.core.enc …». **Never older:** the stamp in that name must be strictly newer than `~/standby/vault_last_stamp` (beside the pinned key, `0644`), or the copy is refused with «копія сховища паролів <stamp> не новіша за останню відновлену <stamp> … старішу копію відновлюють лише навмисно, з --older-ok». A box with no stamp file yet (its first restore) accepts any copy; the stamp is written — through a temp file and a rename — only after the volume holds the restored copy. A rehearsal or a failover that wants an older copy on purpose (`--copy <stamp> --older-ok`, the recovery from a poisoned primary) restores it with the log line «УВАГА: навмисно (--older-ok) відновлюю копію сховища паролів … НЕ НОВІШУ за останню відновлену …» and leaves the stamp as it was. A failover right after the night's rehearsal finds its newest copy is the one the rehearsal restored: refused as not newer, and the volume keeps that same copy. Only then is it opened by `vault_seal.py open` with the box's own `python3` — never in a container: every image on the box is the primary's, and its code must never have the key in reach. Every `docker run` in the standby's scripts is started with `--cap-drop ALL --security-opt no-new-privileges` and none mounts the key, `standby.conf`, the pinned key or anything of `~/standby` (`test_standby_scripts.py` greps for both). Each refusal leaves the volume alone. The opened tar is listed by `check_bundle.py --vault` — only Vaultwarden's own names (`db.sqlite3`, `rsa_key*`, `config.json`, `attachments/`, `sends/`), regular files and directories, no `..`, no absolute path, no link, no special bit, nothing group- or world-writable, nothing but zero padding after the archive's end — and a refused copy leaves the volume as it was (the rehearsal fails on the step; a failover goes on without the vault). The checker then writes the accepted members into a fresh tar of its own (root, empty owner names, rwx bits only, the data read through Python's `tarfile`), and only that file is extracted: the db image's tar never parses a byte the primary wrote, so a header the two parsers read differently, or a member hidden after a zero block, cannot reach the volume. Then the box's own `<project>_vault_data` volume is emptied — the stale-WAL rule above — and the rebuilt tar unpacked into it without owners or modes (`tar -x -o --no-same-permissions`) — but only after `check_bundle.py --vault-counts` has opened the rebuilt database (stdlib `sqlite3`, `integrity_check`) and found the meta's users and items; the log then says «сховище паролів: користувачів N, записів M — як в описі копії». The database is the primary's and is read as hostile: opened read-only by URI with `trusted_schema=OFF`, `users` and `ciphers` must be plain tables with no view or trigger anywhere in the file (Vaultwarden 1.37.4 has none), and the whole check runs under a step budget (`VAULT_SQLITE_BUDGET`), so a crafted file is a refusal that skips the vault, never a hung failover. The rehearsal never starts the vault (it starts db, redis, backend and frontend); a failover does, with every item and no attached files until the night's Drive copy is restored over it as above. **Freshness** is the one thing a signature cannot prove — a primary that was taken over can simply stop making copies, and the bundle then comes without the vault while every check stays quiet — so when the stamp in `vault_last_stamp` is older than two days (`VAULT_STALE_DAYS`) the night's rehearsal says so in its log and at the end of its Telegram report: «Найновішій копії сховища N дн. — обробник копій на основному сервері міг зупинитися». Before the first restore there is no stamp and no such line.

Failover from these copies is `docs/failover-runbook.md`; the box and its install are `scripts/standby/install.md`.

## The Drive credential (И-7)

**Since «И-7a» (23.10.2026) the uploads are built for a service account, not a person.** The account (`prometheya-erp@<project>.iam.gserviceaccount.com`, one per plant) owns nothing and has no storage of its own; it is a member of one dedicated shared drive with the role **Content manager**, and the three folders — reports, worklog, backups — live inside that drive. Its key is a JSON file rotated in IAM; nobody's password or 2FA can kill it. Until the owner's steps are done (Ш-11 on the questions page: the account, its key, the shared drive, the folders moved in, the secret) the plant runs on the personal token exactly as before — И-7a is inert without the key.

- **The boundary is the membership, not the scope.** `SCOPES` stays the full `https://www.googleapis.com/auth/drive`: an account that owns nothing reaches exactly the shared drive it is a member of. `drive.file` is undocumented for a folder the account did not create, and it would blind the prune to every copy uploaded before the switch.
- **The key arrives as a file, like the token.** The GitHub Secret `GDRIVE_SERVICE_ACCOUNT_JSON` (the whole JSON key) is written by `deploy.yml`'s inject step to `Backend/secrets/service-account.json`, mode 600, mounted read-only at `/app/secrets`; an empty secret leaves no file (`rm -f`), so the chooser falls to the token. There is no `.env` line for it, so no Postgres restart (`docs/secrets-rotation.md`). The image leak guard, `Backend/.gitignore`, `Backend/.dockerignore` and `scripts/check_committed_secrets.py` all name the file.
- **One chooser** (`_credentials()` in `services/gdrive_service.py`): `service-account.json` there → the service account; else `token.json` → the personal token; else no credential and the sentence «облікових даних Google Диску немає…». The account wins when both are there. A key file that does not load ends exactly like a missing one — no credential and a sentence naming the file — and never falls back to the token: two live paths hide a dead one, and the rollback is «delete the secret, deploy». The client is built inside the try, so a broken file is a reason, never a raw exception out of an upload.
- **Every failure is named with its repair.** The uploads return `DriveUpload(link, file_id, reason)`; `_failure()` turns the library's exceptions into one Ukrainian sentence each:

  | What Google answered | The sentence (service account) | Tried again |
  |---|---|---|
  | `RefreshError` `invalid_grant` | «ключ сервісного акаунта відхилено Google (invalid_grant) — створіть новий ключ в IAM і оновіть секрет» | no |
  | 403 `storageQuotaExceeded` | «файл не на спільному диску — папку перенесено або її id неправильний» | no |
  | 403 `insufficientFilePermissions` / `cannotAddParent` | «сервісний акаунт не є учасником спільного диска (потрібна роль Content manager)» | no |
  | 404 | «папку <id> не знайдено — перевірте GDRIVE_*_FOLDER_ID і чи сервісний акаунт — учасник спільного диска» | no |
  | any other 4xx | «Google Диск відхилив запит (HTTP …): <Google's message>» | no |
  | 5xx, a timeout, a dropped connection | «Google Диск не відповідає (…), спроб: N» | yes, three tries 3 s apart |

  The 404 sentence names the membership because Drive answers 404, not 403, for a folder the caller cannot see. The personal token has its own sentences where the account's would name the wrong repair — «особистий токен Google Диску відхилено Google (invalid_grant) — випустіть новий токен…», «на Google Диску власника токена закінчилося місце» — so the plant's live token never sends anybody to IAM. The backup job raises «Дамп створено, але завантажити його на Google Диск не вдалося: <reason>», which `job_guard` puts in Telegram («ЗБІЙ ФОНОВОЇ ЗАДАЧІ», the first 300 characters) and `backup:last.error` keeps for the card; the export's «⚠️ Помилка Google Drive!» gains the line «Причина: <reason>» above the attached file.
- **The upload is resumable in 8 MiB chunks** (a multiple of the 256 KB Google requires; the library's default was one 100 MiB request) with `execute(num_retries=3)`, so the library retries a chunk's 5xx, 429 or rate-limit 403 with backoff before our own three tries of the whole file begin.
- **The prune moves stale copies to the trash and never deletes them.** A Content manager may trash and may not delete permanently, so a leaked key cannot erase the copies either. `files().update(trashed=True)` replaces `files().delete`; the shared drive empties its trash after 30 days, so a copy outlives `BACKUP_KEEP_DAYS` by 30 more — a safety net in the spirit of Ш — and the Telegram line reads «Прибрано в кошик застарілих копій: N». The listing follows `nextPageToken` (the discovery document: a page is at most 100), lists by `corpora="drive"` and the folder's `driveId` once the folder sits on a shared drive and in the old shape in My Drive, and refuses a folder id that is not `[A-Za-z0-9_-]{10,}` before it enters the query. A pass that fails half-way reports what it had already moved.
- **The card names the identity.** `drive: {kind, email, key_id}` is read from the file and nothing else — no network, so the card's poll costs Google nothing, and it answers under `QUARANTINE=1` too. «Google Диск: сервісний акаунт <email>, ключ …<the first 8 of private_key_id>» is the switch done; «Google Диск: особистий токен (застарілий спосіб — див. И-7)» is the plant until then; «облікових даних немає…» and «файл ключа сервісного акаунта не читається…» are the two faults, in the warning box.

**What proves the switch:** after the secret and a deploy, the card shows the account's address, and the next 18:10 run — or «Зробити копію зараз» — puts a copy into the shared drive's backup folder and a Telegram report with its link. Nothing in the suite reaches Google: `tests/test_gdrive_service.py` drives a recording fake in place of `build` and checks every parameter name against the Drive v3 discovery document shipped inside the client library, and the autouse `no_outbound_drive` fixture in `tests/conftest.py` points both credential paths at nothing for every other test (`docs/testing.md`).

**И-7b, after the proof:** the token path, the inject of `token.json`, the secret `GDRIVE_TOKEN_JSON`, `google-auth-oauthlib`, `scripts/rotate_gdrive_token.py` and the token's runbook below go; the old OAuth client is revoked by the owner last.

### Rotating the service-account key

A key never expires unless the organisation sets `iam.serviceAccountKeyExpiryHours`; rotate on a leak, when somebody who saw it leaves, or on the owner's schedule. The order is the token's: the new key first, the old one deleted last, so there is never a window without a working key.

1. **console.cloud.google.com → IAM & Admin → Service accounts → `prometheya-erp` → Keys → Add key → Create new key → JSON.** The file downloads once. If the console refuses with `constraints/iam.disableServiceAccountKeyCreation`, the Organization Policy Administrator lifts it for the project (Organization policies → that constraint → Manage policy → Override parent's policy → enforcement off), creates the key and may put the enforcement back — the key stays valid.
2. **GitHub → Settings → Secrets and variables → Actions → `GDRIVE_SERVICE_ACCOUNT_JSON` → Update** with the file's whole text, then delete the downloaded file.
3. **Deploy** — any push to `main`. No migration and no `.env` change: a container swap.
4. **Prove it:** the card shows the new `key_id` (the first eight characters of the new key's id in IAM's list), and «Зробити копію зараз» ends with a Telegram report and a link.
5. **Delete the old key** in the same Keys list.

Rollback before step 5: the old key is still valid — put its JSON back into the secret and deploy. After step 5 there is no rollback; make another key.

## Rotating the Google Drive credentials

This is the personal token's runbook, kept until И-7b removes the token; the service account's is «Rotating the service-account key» above.

`Backend/token.json` and `Backend/credentials.json` were committed to this repository in five
commits (the earliest is `a699fb8`). They are gitignored and out of `HEAD` now, and the remote is
private — but a Google OAuth **refresh token does not expire**, its scope here is the whole of
`https://www.googleapis.com/auth/drive`, and the folder it reaches holds every nightly dump of the
plant. Anything that reached version control is rotated in full, not in half.

**`BACKUP_ENCRYPTION_KEY` is not part of this and must not be touched.** It was never in a git
tree, and changing it makes every dump already on Drive unopenable — there is no recovery path,
by design (see the top of this document).

While no `service-account.json` is there, `token.json` is the one file read at runtime (`_credentials()` in `services/gdrive_service.py`). `credentials.json` is the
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
problem. «И-7a» (23.10.2026) is that fix on the code's side — «The Drive credential» above; the account, its key and the shared drive are the owner's steps.
