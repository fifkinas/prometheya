# Rotating a secret — what breaks and in which order

Written 03.10.2026 («M2-20g»). One section per credential the plant holds. Each says where the
value lives, what stops working the moment it turns, and the order that keeps the gap shortest.
No value is written here or anywhere else in the repository, ever.

The incident plan that calls these steps is `docs/incident-runbook.md`.

## Where the values live

Every server-side secret is a **GitHub Secret** of this repository (Settings → Secrets and
variables → Actions). The deploy job (`.github/workflows/deploy.yml`, the `prod` self-hosted
runner on the plant server) writes them into `Backend/.env` with mode 600 at every run, and
`GDRIVE_TOKEN_JSON` into `Backend/secrets/token.json` — and, since «И-7a»,
`GDRIVE_SERVICE_ACCOUNT_JSON` into `Backend/secrets/service-account.json`; neither file is an
`.env` line, so neither recreates the database. So a rotation is always three moves:
change the value at its source, paste it into the GitHub Secret, re-run the deploy («Actions →
Deploy → Run workflow» — the workflow has `workflow_dispatch` — or any push to `main`).

Two rules follow from that shape:

- **GitHub will not give a secret back.** A value that exists only in GitHub Secrets is lost the
  day it is needed for anything else. Keep the ones marked *keep a copy* below in the password
  manager as well.
- **Any change to `.env` recreates `db`, `backend` and `bot`**, because the three share one
  `env_file`. The database is down about 13 s. Never during 17:20–18:20 (draft reminder, the 17:40
  export, the 18:10 backup) or 02:50–03:45 (the nightly cleanups) Kyiv.

## `JWT_SECRET_KEY` — signs every cookie

- **Where:** GitHub Secret → `.env`. At least 32 characters; the backend refuses to start without
  it (`core/security.py:44-53`). Generate with
  `python -c "import secrets; print(secrets.token_urlsafe(48))"`.
- **What breaks when it turns:** every token it signed fails on its signature at the next request.
  That is every worker and management session (`create_access_token`), **every wall tablet's and
  every station's kiosk cookie** (`create_kiosk_token`, a year long), every station-PIN seat
  session, every «перегляд очима» token (`create_view_as_token`) and every «Вхід з дому» cookie
  (`core/home_session.py` keys on HMAC of this secret; the worker signs in from home again
  after the floor proof, СК-45). The keys of the journal's lines (`services/director_journal`) change
  too, which a page notices only as rows drawn afresh. The stored kiosk password
  itself survives (its fingerprint lives in the database, not in the key), so each tablet and
  station asks for the same password again.
- **Order:**
  1. Pick a quiet hour (a Sunday, or after the 18:10 backup on a working day) and have the kiosk
     password at hand plus somebody to walk past every tablet and station PC.
  2. Generate the value, paste it into the GitHub Secret, re-run the deploy.
  3. Sign in again from your own phone; then unlock each wall tablet and station with the kiosk
     password. A station with no monitor (the headless pilot PCs) needs one carried over for the
     unlock — `docs/stations.md`, «The wall PC and the kiosk unit».
- **When to rotate:** the value was seen outside GitHub Secrets and the server (a log, a
  screenshot, a chat), or the server is under suspicion. Not on a calendar.

## `AUTH_BOT_TOKEN` — the Telegram bot

- **Where:** GitHub Secret → `.env`; read by the bot service (`auth_bot.py:40`), by the backend's
  sender (`services/telegram_service.py:21`) and by the deploy's own failure notice
  (`deploy.yml`, `TG_TOKEN`).
- **What a leaked token gives away:** the bot is a polling bot, and whoever holds the token can
  call `getUpdates` in its place — including the messages in which people link their account (the
  payroll number and the password). **A leaked bot token is rotated at once, not in a window.**
- **What breaks when it turns:** BotFather's `/revoke` kills the old token the same second and
  hands out the new one. From then until the deploy finishes there is no Telegram at all: no
  second factor for the password posts (management cannot sign in), no notification of any kind.
- **Order:**
  1. Open the GitHub Secret page first, so the paste is one move.
  2. In Telegram, the account that owns the bot: `@BotFather` → `/revoke` → the bot → copy the new
     token.
  3. Paste it into `AUTH_BOT_TOKEN`, re-run the deploy. The gap is the deploy's length,
     ≈ 5–10 minutes.
  4. Send yourself a sign-in to see the second factor arrive.
- Never run the `bot` service anywhere else while the plant's is up: two pollers on one token
  fight over every update.

## `HIK_WEBHOOK_SECRET` — the door webhook's signature

- **Where:** GitHub Secret → `.env`; read by `api/routers/door_events.py`. Nothing else
  authenticates `POST /api/v1/hik/events/webhook`: whoever holds it can write door passes and
  so `presence_days`. Generate with `openssl rand -hex 32`.
- **What breaks when it turns:** the portal's pushes answer 401 until the portal is given the
  new value. The poll job does not use it and goes on; a pass the push missed comes by the poll.
- **Order:** the new value into the GitHub Secret, re-run the deploy, the same value into the
  portal's subscription, one walk through the door to see it arrive.
- **`failover.sh --break-in`** regenerates it with `JWT_SECRET_KEY` (M2-21a, F23): the box comes
  up without the stolen one, and the portal is refused until the order above. The new secret
  goes into GitHub as well, or the first deploy brings the stolen value back.
  `Backend/tests/test_break_in_secrets.py` lists every signing secret the backend reads from
  the code and fails when the rotation misses one.

## The database password — `POSTGRES_PASSWORD` and `DATABASE_URL`

- **Where:** two GitHub Secrets → `.env`. `DATABASE_URL` carries the same password inside the URL.
  Generate with `python -c "import secrets; print(secrets.token_hex(24))"` — letters and digits
  only, so nothing needs URL-encoding.
- **The trap:** `POSTGRES_PASSWORD` is read by the Postgres image **only when the data volume is
  created**. On the plant's volume, changing the secret changes nothing in the database: the role
  keeps its old password, the backend comes up with the new `DATABASE_URL` and cannot connect, the
  health gate fails — and the rollback image reads the same new `.env`, so it cannot connect
  either. Changing the secrets first takes the plant down.
- **Order — the database first, the secrets second:**
  1. In the quiet hour, on the server, change the role's password inside the running database,
     typed at the prompt so the value never lands in the shell history:
     `docker exec -it prometheya_postgres psql -U <POSTGRES_USER> -d <POSTGRES_DB>`, then
     `\password <POSTGRES_USER>`.
     Connections already open keep working; new ones need the new password.
  2. At once, update **both** `POSTGRES_PASSWORD` and `DATABASE_URL`, then re-run the deploy:
     `db`, `backend` and `bot` are recreated with the new value.
  3. Confirm: the site answers, and «Огляд» shows today's data. The 18:10 or 04:00 backup that
     follows is the second proof — it Telegrams the director on success.
- **After the И-8 window there are three more passwords** — `prometheya_app` (inside
  `DATABASE_URL`), `prometheya_migrate` (`MIGRATION_DATABASE_URL`) and `prometheya_backup`
  (`BACKUP_DATABASE_URL`); `docs/database.md`, «Database roles (И-8)». Each is rotated the same
  way, **one at a time**: `\password <role>` at the prompt, then at once that role's secret, then
  the deploy, then the proof — the site for the app, the health gate for migrate (alembic runs
  at every start), the next backup's Telegram for backup. Two at once and a failure cannot say
  which one broke. The superuser's own pair (`POSTGRES_USER` / `POSTGRES_PASSWORD`) stays in
  `.env` and is rotated as above; after the window nothing in the backend connects with it.

## `BACKUP_ENCRYPTION_KEY` — the key of every dump

**`BACKUP_ENCRYPTION_KEY` is never rotated without a re-encryption plan.** Every dump on Drive —
thirty days of them, two a day — is sealed with it, and a dump sealed with a key nobody holds is
gone: there is no recovery path, by design (`docs/backups.md`). Changing the secret makes every
existing copy unopenable while the nightly restore check keeps reporting success, because it only
ever opens the dump it has just made.

- **Where:** GitHub Secret → `.env`, **and a copy in the password manager** — the only one that
  matters on the day of a restore. Never in the Drive account that holds the backups.
- **If it leaked:** the dumps are readable only by somebody who holds both the key and the Drive
  folder. Rotate the Drive credential first (below) — that closes the folder. Re-encrypting is then
  its own piece of work, decided by the owner: a script that downloads every dump, decrypts it with
  the old key, encrypts it with the new one, uploads and verifies it, and only then deletes the
  old file — and the key changes after the last dump is re-sealed. Nothing of that is built.
- **The copies waiting on the server count too («И-13»):** a copy in the `backup_spool` volume is
  sealed with the key of its day, so a key change waits until the card shows no waiting copy
  (`docs/backups.md`, «The copy that waits on the server»).

## `GDRIVE_TOKEN_JSON` — the Drive credential until И-7b

The full procedure, with its order and its rollback, is `docs/backups.md`, «Rotating the Google
Drive credentials»: mint the new token first, deploy, prove it with a real backup, revoke the old
grant last. The open rotation of the token that reached git history is M2-17-2 (owner). Once the
service account's key below is in, the token is no longer read — the key wins — and И-7b removes
the token, its secret and this section.

## `GDRIVE_SERVICE_ACCOUNT_JSON` — the Drive service account's key («И-7a»)

- **Where:** GitHub Secret → `Backend/secrets/service-account.json` (mode 600, mounted read-only
  at `/app/secrets`), written by the same inject step as the token; an empty secret leaves no
  file and the plant stays on the token. No copy is kept anywhere else: IAM makes a new key in a
  minute, and the downloaded file is deleted once it is pasted.
- **What breaks when it turns:** nothing, in the order below — the old key stays valid until it
  is deleted in IAM. A key file that does not load stops the uploads with «файл
  service-account.json не читається…» on the «Резервна копія» card and in Telegram; it never
  falls back to the token.
- **Order:** a new key in IAM → the secret → deploy → the card shows the new `key_id` and
  «Зробити копію зараз» uploads → delete the old key in IAM. The clicks, the organisation-policy
  refusal and the rollback: `docs/backups.md`, «Rotating the service-account key».
- **If it leaked:** delete the key in IAM first (Service accounts → `prometheya-erp` → Keys) —
  that kills it at once — then make a new one as above. It reaches the one shared drive the
  account is a member of and nothing else, and as a Content manager it may trash files there but
  may not delete them permanently or change the drive's members (`docs/incident-runbook.md`).

## `VAULTWARDEN_ADMIN_TOKEN_HASH` — the vault's /admin page («И-5a»)

- **What it is:** the argon2id hash of the password that opens `https://svarog.net.ua/vault/admin`
  — «Сховище паролів (Vaultwarden)»'s own settings: invitations, deleting a user, the SMTP test.
  It opens no one's passwords: every item is encrypted by its owner's master password, which the
  server never holds.
- **Where:** GitHub Secret → `./vault/.env` (mode 600, the vault's own env_file, never
  `Backend/.env`, so a change recreates the vault alone — nobody is signed out). **The password
  the hash was made from goes into the vault itself** (an item in the «Прометея» organisation),
  and the hash is the only thing GitHub holds. Empty secret = no /admin page.
- **Make the hash:** `docker run --rm -it vaultwarden/server:1.37.4-alpine /vaultwarden hash
  --preset owasp`, type the password twice, paste the whole `$argon2id$…` line into the secret,
  unchanged — the deploy writes it single-quoted (`docs/ci.md`, «The vault's file»). A plain
  password in the secret also works but the deploy warns, and the vault logs a warning at start.
- **What breaks when it turns:** nothing; the old password stops opening /admin after the deploy.
  A token saved on /admin itself lands in `config.json` and beats the environment — so it is never
  saved there (`docs/backups.md`, «The password vault»: config.json is in the copy).
- **If it leaked:** a new password, its hash → secret → deploy. Then on /admin → «Users» look for
  an invitation nobody sent. The vault's items are not readable with it.

## `VAULTWARDEN_SMTP_*` — the vault's outgoing mail («И-5a»)

`VAULTWARDEN_SMTP_HOST`, `_FROM`, `_USERNAME`, `_PASSWORD` (secrets) and `_PORT`, `_SECURITY`
(variables or secrets; `starttls` on 587, `force_tls` on 465). Optional: without them invitations
are not mailed and the invited person signs up at `/vault/#/signup` with the invited address.
Rotating the password: a new app password at the mail provider → the secret → deploy → revoke the
old one. A leaked one lets somebody send mail as that mailbox; it opens nothing in the vault.

## The optional services

| Secret | What it is | What breaks when it turns | Order |
|---|---|---|---|
| `ELEVENLABS_API_KEY` | the voice of new announcements (`services/audio_pipeline.py:99`) | nothing audible: announcements already voiced are files; a new one made in the gap is voiced by the free fallback | new key in the ElevenLabs dashboard → GitHub Secret → deploy → delete the old key |
| `SENTRY_DSN` | the error-report address (`core/observability.py:22`) | errors in the gap go unreported; a leaked DSN lets somebody fill the project with noise, nothing more | new client key in the Sentry project → secret → deploy → disable the old key |
| `HEARTBEAT_URL` | the outside watchdog's ping address (`services/heartbeat.py:101`) | the watchdog sees silence until the deploy ends; a leaked URL lets somebody ping it and hide an outage | a new check (or a regenerated ping URL) at the watchdog → secret → deploy → delete the old check |

`OWNER_TG_CHAT_ID`, `FRONTEND_URL` and the three folder ids are addresses, not credentials: they
are not rotated.

## Credentials that are not GitHub Secrets

- **The kiosk password** — the database; changed on «Система» → «Пароль планшетів» (routes
  `/admin/kiosk-password/change` and `/reset`). Every tablet and station asks for the new one at
  the next request, and the change is told to the journal's readers at rank 5 and above
  («M2-20f»).
- **A station PC's agent key** — hashed in `print_agents`; «Відкликати» and «Новий код» on
  «Пристрої» (or «Принтери → Принтери столів»). The PC prints nothing until it is enrolled again
  with the new code (`scripts/station-agent/install.md`). «Повернути ПК» («ПГ-2») is not a
  rotation: it lifts the revoke and keeps the old key, so a key that may have left the plant is
  answered with «Зареєструвати знову», never with the return.
- **One person's sessions** — «Скинути пароль» on the person's card (rank 6) ends every session the
  person has and is told to rank 5 and above; archiving ends them as well. A person ends their own
  other sessions in «Мої сесії».
- **The SSH key `~/.ssh/id_ed25519_prometheya_srv`** — the owner's workstation; its public half
  sits in `~svob/.ssh/authorized_keys` on the server and on each station PC. Rotation: make a new
  key, append its public half on every machine over the old key, sign in with the new one on each,
  then delete the old line on each. If the workstation itself is lost, the old line is removed
  first, from the server's own keyboard — `docs/incident-runbook.md`, «A laptop with the key».
- **The agent's release key `~/.ssh/prometheya_agent_release`** («ПГ-6a», plan P-175, D2–D3) —
  the owner's workstation, beside the plant's SSH key, without a passphrase; a copy in his vault
  (step Ш-46). It signs `Backend/station_agent/agent.py` (`scripts/station-agent/sign_release.sh`,
  by path, never printed); its public half is `Backend/station_agent/release_signers`, which
  `bootstrap.sh` installs root-owned on every table PC as
  `/usr/local/lib/prometheya-agent/release_signers`. It is **not** on the server and not in
  GitHub: a server break-in can withhold an update or offer a real one, never run its own code on
  a PC. Rotation costs one hand visit per PC, because the signers file is root's and the update
  path cannot change it (D1): make a new key, put its public line in `release_signers`, sign the
  current `agent.py` with the new key in the same commit, deploy, then run `bootstrap.sh` (no
  code) on every PC with the new folder — until a PC has the new signers file it refuses every
  newer release with `signature` and keeps running what it has, which halts that version for all
  PCs; so do the hand visits before the next release, not after. Lost or stolen with the
  workstation: `docs/incident-runbook.md`, «A laptop with the key».
- **The `svob` password, the Wi-Fi passphrases** — the owner's, typed by him, never written.
- **The GitHub credential on the owner's workstation** — a push to `main` is a deploy, so this is a
  key to the plant. Narrowing it to a token for this repository alone is M2-20n (owner).
