# When something is wrong — the incident plan

Written 03.10.2026 («M2-20g»). Four scenarios, each in the same order: **isolate → revoke →
restore → notify.** The order matters more than speed inside any one step: revoking before
isolating lets an intruder watch the new keys arrive, and restoring before revoking restores into
a system somebody else still holds.

How each credential turns is `docs/secrets-rotation.md`; how a dump is opened is
`docs/backups.md`, «Restore». This page says when and in which order.

## The signs

| What you see | Where it comes from | First question |
|---|---|---|
| «Нова влада в системі» in Telegram that nobody expected, or «зміну зроблено в обхід панелі» | the minute census, `services/power_watch.py` | who was at the panel then? If nobody — scenario A |
| «Безпека: … змінив пароль планшетів / скинув пароль / увійшов у режим перегляду» that nobody did | the same, the acts | the person named — was it them? |
| The watchdog stops hearing the server | `HEARTBEAT_URL`, `docs/monitoring.md` | power, network, or the box — scenario D if the box answers nothing |
| «🔴 ЧАСТИНА СИСТЕМИ НЕ ВІДПОВІДАЄ» | `services/heartbeat.py` | `docs/monitoring.md`'s table first; an incident only if the cause is not a crash |
| A deploy you did not start | GitHub → Actions → Deploy | a push to `main` is code running on the plant — scenario B |
| `[PRESTART] state=unknown-revision` or `state=stamp-lost` in `docker logs prometheya_backend`, or «повернувся попередній робочий образ» after a deploy that carried a migration | `Backend/prestart.sh`, `.github/workflows/deploy.yml` | did a deploy or its rollback just run? Then `docs/ci.md`, «A rollback after a migration», not an incident. Nobody deployed: somebody changed the image or `alembic_version` by hand, scenario B |
| A session you do not recognise in «Мої сесії» | `GET /auth/sessions` | end it there, then change your password; scenario C if it is a management account |

## Who holds which credential

**On the site, not here** («И-5b», 23.10.2026): «Система» → «Доступи та офбординг», shown to
`MANAGE_ACCESSES` — «Директор» and «Програміст». Every row there is one shared access: its name,
its kind (mailbox, service, device, key, site account), how it is closed when a person leaves (the
password changed by hand, or the thing retrieved), **the named person responsible for it** — the
schema refuses a row without one — the people who hold it now, the name of its item in the
password vault, and the day its password was last marked changed. A value is never written there
either: the tables have no column for a password, token or key (`tests/test_accesses.py` proves
it). A credential with no row is the one nobody rotates.

The registry started empty on purpose — a guessed holder is a lie on screen. These are the rows it
has to carry; the prose table this section used to be named the owner for the first three and
nobody for the rest:

| Asset | What it opens |
|---|---|
| GitHub repository `fifkinas/prometheya`, admin | the code, the GitHub Secrets, the deploy (a push to `main`) |
| The plant server, user `svob` and its sudo password | everything on the plant |
| SSH key `~/.ssh/id_ed25519_prometheya_srv` | the server and every station PC |
| The agent's release key `~/.ssh/prometheya_agent_release` | the code every table PC's agent runs, once deployed («ПГ-6a») |
| The Telegram account that owns the bot (`@BotFather`) | `AUTH_BOT_TOKEN` |
| The Google account of the backup folder and its Cloud Console project | every dump of the plant, the Drive token, the service account and its keys («И-7a») |
| The password manager with `BACKUP_ENCRYPTION_KEY` and the Drive `credentials.json` | the only way to open a dump |
| The router and the Deco mesh (admin, port forwards, DHCP reservations) | what the internet reaches |
| The domain `svarog.net.ua` (registrar and DNS) | where the site's name points |
| ElevenLabs, Sentry, the watchdog | voice, error reports, the outside ping |

Rank-6 accounts on the site («Директор», «Програміст») are people, not shared accesses: each holds
their own, and two exist so either can press «Скинути пароль» on the other.

When a person is archived as «Звільнений» or as a trainee who did not stay, the same card opens
their offboarding list: one step per access they held, due in 24 hours (a key or a device to
retrieve — 7 days), assigned to that access's responsible person, and a Telegram at 09:00 to
whoever has a step overdue. A list that is still open is the answer to «what can that person
still open».

## A. The server is not ours any more

An intruder on the box, a «Нова влада» nobody made, files that changed by themselves.

**Isolate.**
1. On the router, turn off the port forwards of 80 and 443. The internet loses the site; the plant
   keeps it — stations and tablets reach `http://192.168.0.109` on the LAN. Phones that come in
   through the hairpin lose it too: that is the price.
2. GitHub → Settings → Actions → Runners → remove the `prod` runner. A deploy hands that machine
   every secret; while it is suspect, it gets none.
3. Do not power the server off unless something is visibly destroying data (then scenario D):
   the plant works on it, and its memory and logs are the evidence.
4. Copy the evidence off the box before anything changes: `docker compose logs --since 72h`, the
   nginx access log, and a dump (`pg_dump` into a file you take away on a USB stick — never
   uploaded anywhere new).

**Revoke** — from a clean machine, in this order (each step is a section of
`docs/secrets-rotation.md`): the Drive credential (closes the backups — the token's grant, and
once «И-7a»'s key is in, that key deleted in IAM), `AUTH_BOT_TOKEN`,
`JWT_SECRET_KEY` (everybody signs in again, every tablet and station is unlocked again), the
database password, the optional three, the kiosk password, every station agent's key, and the SSH
`authorized_keys` on the server and the stations read line by line. The new values go only into
GitHub Secrets — they reach the server when the runner is back, which is after the restore.
Then every row of «Доступи та офбординг» that was reachable from the box (a password the server
stored, a mailbox it sent from): change it, update the vault item, press «Відмічено: пароль
змінено» — the date on the row is the proof it was done after the intrusion.

**Restore.** If the intrusion is understood and closed (a leaked password, nothing installed on the
host), re-register the runner and deploy: the new secrets land, the containers are rebuilt from the
repository. If it is not understood — anything on the host itself changed — the box is rebuilt,
not cleaned: scenario D's restore, on a fresh install, from a dump made before the first sign.

**Notify** — below.

## B. A laptop with the key

The owner's workstation is lost, stolen or runs something it should not. It holds the SSH key to
the server and every station, the GitHub credential (a push to `main` is a deploy — code on the
plant), and a management session on the site.

**Isolate.**
1. From the phone or another computer: GitHub → Settings → Sessions → sign out everywhere; change
   the GitHub password; Settings → Applications and Developer settings → revoke every token and
   authorised app the laptop used. Until this is done, the laptop can deploy.
2. Watch GitHub → Actions for a run you did not start; cancel it.

**Revoke.**
1. At the server's own keyboard (the key on the laptop is the way in, so it cannot be the way to
   close it): delete the laptop's line from `~svob/.ssh/authorized_keys`. The same on every station
   PC — its own keyboard, or over SSH from the server once the server is closed.
2. Your site session: «Мої сесії» → end the others, from the phone; then change the password.
3. Anything the laptop had signed in: the Google account of the backups (myaccount.google.com →
   Security → your devices → sign out), Telegram Desktop (Telegram → Settings → Devices).
4. «Доступи та офбординг», from the phone: every row whose holders include the laptop's owner is
   something the laptop may have had open or saved. Change each, mark it «Відмічено: пароль
   змінено»; a row with no date after the loss is one still to do.

**The agent's release key** (`~/.ssh/prometheya_agent_release`, «ПГ-6a»). It sits on the same
laptop and signs the agent every table PC runs. A thief who also has the GitHub credential could
sign a release of his own and deploy it; one without it has nothing to deliver it through, since
the PCs take an update only from the plant's server. So the GitHub step above comes first, and
then, until the key is replaced:
1. On «Пристрої» switch «Оновлювати агентів самостійно, коли стіл вільний» off — no PC takes anything new.
2. Watch `main` for a commit touching `Backend/station_agent/agent.py.sig` that you did not make.
3. Replace the key (`docs/secrets-rotation.md`, «The agent's release key»): a new key, its public
   line in `release_signers`, the current `agent.py` signed with it, a deploy — and **one hand
   visit per table PC** with `bootstrap.sh` and the new folder, because the signers file is root's
   and nothing remote changes it. That is the whole cost of a lost key: no PC has to be
   reinstalled, and a PC not yet visited simply keeps the agent it has.
4. Switch the self-update back on after the last PC is visited.

**Restore.** A new key on the new machine (`docs/secrets-rotation.md`, «The SSH key»), a fresh
GitHub credential — the narrow one of M2-20n, and the new release key of the step above.

**Notify** — below.

## C. A management phone

A phone of somebody at rank 5 or 6 is lost or taken. It holds the site's session cookie and,
worse, **the Telegram account that is the second factor** of the password sign-in.

**Isolate — Telegram before the password,** because a reset hands the next sign-in to whoever
answers the second factor:
1. The mobile operator blocks the SIM (the SMS that re-registers Telegram stops arriving there).
2. From another device signed in to the same Telegram account: Settings → Devices → terminate the
   lost phone's session. Without another device: a new SIM from the operator, Telegram on a new
   phone, then the same Devices screen.
3. Find My Device (Google) or Samsung Find — lock or erase.

**Revoke.** The other rank-6 person presses «Скинути пароль» on the card: every session of that
account ends at once, and rank 5 and above are told («M2-20f»). The person sets a new password
from the new phone. Then «Доступи та офбординг»: the rows that person holds are what the phone may
have reached besides the site — a shared mailbox in its mail app, a cabinet in its browser.
Change those and mark each.

**Restore.** Read «Журнал дій» for the account's acts since the loss and the «Безпека» rows of the
same window; anything done in between is undone by hand with the same screens.

**Notify** — below. A worker's phone (rank below 4) holds that person's own cookie and nothing
else; it is not an incident — the person signs in on the new phone and ends the old session in
«Мої сесії».

## D. Ransomware at 03:00

The server answers nothing, or answers with files nobody can open. 03:00 is the bad hour on
purpose: the night jobs run 02:50–03:45, nobody is in the hall, and the last copy is the 18:10 one.

**Isolate.**
1. Pull the server's network cable. If the disk is still working hard, pull the power too —
   what is not yet encrypted stays so.
2. **The Drive token is on that box**, and with its scope it can delete the backups it made. From
   another device, at once: myaccount.google.com → Security → Third-party access → remove the
   backup app's access. Then open the backup folder and the Drive trash and count the
   `prometheya_db_backup_<date>.sql.enc` files. A file deleted through the API can skip the trash.
   The standby's copies (`~/standby/pulls` on `prometheya-standby`) are out of that token's
   reach: the standby holds no Drive token, and the server holds nothing that reaches the standby.
   **Once the service account's key is in («И-7a»), it is on that box too:**
   console.cloud.google.com → IAM & Admin → Service accounts → `prometheya-erp` → Keys → delete
   the key; that kills it at once, and a new key is made only when a clean machine is ready to
   receive it (`docs/secrets-rotation.md`). The key reaches the one shared drive the account is a
   member of and nothing else, and as a Content manager it may move files to the trash but may
   not delete them permanently or change the drive's members — so what an attacker did with it is
   in the shared drive's trash for 30 days: restore from there.
3. **The standby's cron, paused** — on the standby: `crontab -l > ~/crontab.backup && crontab -r`.
   With the server unplugged its pulls only fail, and no new copy is wanted from a server that was
   taken. The copies already pulled stay; each carries the compose file, the `.env` and the
   certificate of its own hour, and nothing in a compose file starts on the standby before
   `check_compose.py` has read it (`docs/backups.md`, «What a compromised primary can and cannot
   do»).

**Revoke** — scenario A's list, every credential, because every one of them was on the box, and
the rows of «Доступи та офбординг» it names; with the standby, its place in the order is step 3
below. The registry lives in the database, so while the server is out it is read on the standby
once it serves the restored copy.

**Restore — with the standby, in this order.** `docs/failover-runbook.md`, case 2, is the
procedure in Ukrainian; the order and its reasons are here.
1. The server powered off (isolate, above) and the standby's cron paused (step 3 above).
2. On the standby: `sudo ~/standby/failover.sh --break-in --copy <stamp> --older-ok` with a copy
   from before the attack (`ls ~/standby/pulls`; a copy is the dump, the compose file, the `.env`
   and the certificate of one hour). `--older-ok` because that copy's password vault is older
   than the one the last rehearsal restored, and without it the vault is refused as «не новіша
   за останню відновлену» and the volume keeps the newer one — the attacker's, possibly
   («И-5a-fix-2b»). The one command restores the copy, sets the roles and their
   passwords, takes `192.168.0.109`, starts split DNS and the stack. `--break-in` because the
   copy's `.env` is the attacker's too: before anything starts, `JWT_SECRET_KEY` and
   `HIK_WEBHOOK_SECRET` are replaced by new random ones (written into the stack's `Backend/.env`
   only, never printed; the portal's door pushes are refused until it has the new one),
   `AUTH_BOT_TOKEN`
   is blanked, `Backend/secrets/` (the Drive token and the service account's key) is emptied, the bot is not started and
   nothing goes to Telegram — the summary is in `~/standby/log/failover-<date>.log` on the box.
   Every forged session and kiosk cookie dies at that minute. Until the deploy in step 4: the
   floor works (phones and the tablet QR sign workers in without the bot), **nobody at rank 5 or
   above can sign in** (password + Telegram needs the bot), every station and tablet asks for the
   kiosk password once, nothing reaches Telegram, and the 04:00 backup fails for want of a Drive
   token — with the standby's cron paused, no new copy exists anywhere. The standby's own
   healthchecks ping is untouched.
3. From a clean machine — scenario A's «Revoke», with two differences in order: **Google** access
   revoked first (the Drive copies); the old **`prod` runner** removed in GitHub before any deploy
   (A, isolate 2 — a deploy hands that machine every secret); **BotFather** `/revoke` (before or
   after the failover — the script no longer waits for the bot); the new values into GitHub
   Secrets — `JWT_SECRET_KEY`, `HIK_WEBHOOK_SECRET` (and the same value in the portal), `AUTH_BOT_TOKEN`, the Drive token after a new grant (or the service account's new key), `HEARTBEAT_URL`
   after regenerating the check's ping key; the database passwords through `scripts/db_roles.sql`
   at leisure; **`BACKUP_ENCRYPTION_KEY` never** — every copy on the standby and on Drive is sealed
   with it.
4. The runner registered on the new box with the label `prod`, then the deploy: the bot, Telegram
   and Drive come back, and the `JWT_SECRET_KEY` from GitHub Secrets replaces the one `--break-in`
   made — a second sign-out for everybody, said plainly to the foremen.
5. The kiosk password rotated from the panel; the certificate re-issued and the old one revoked
   (`docs/https-runbook.md`); the DHCP reservation and the rest of the morning list of
   `docs/failover-runbook.md`.

Without `--break-in` — a server that died without an intruder — the box starts on the pulled
`.env` and the whole stack, bot included; a bot whose token is dead is reported in the summary
and never stops the switch.

**Restore — if the standby is gone too.**
1. A clean machine: a spare mini-PC or a new box — Linux, Docker, `git clone`, check out the
   commit `main` deployed.
2. `.env` from the new values of the rotation; `BACKUP_ENCRYPTION_KEY` from the password manager —
   it is the one secret that must **not** be new (`docs/secrets-rotation.md`).
3. The newest dump from before the attack, opened as `docs/backups.md`, «Restore», says —
   `ON_ERROR_STOP=1` is not optional.
4. **Only one bot, ever:** before `docker compose up -d` on the new box, the old one must be
   unplugged — two pollers on one token fight, and a restored copy beside a living one sends every
   notification twice.
5. The router: the server's DHCP reservation (`192.168.0.109`) moved to the new box's MAC, the
   port forwards back on; the certificate re-issued (`docs/https-runbook.md`); the runner
   registered with the label `prod`; a deploy to prove the chain.

**What is lost.** With the standby: what was written after the copy the failover restores. It
pulls hourly at :30 from 06:30 to 20:30 and once at 04:30, so in working hours at most an hour is
lost, and an attack at 03:00 loses the night's writes after 20:30 — the 04:30 pull fails against
an unplugged server, and a copy pulled after the attack began is passed over with `--copy`.
Without it, the Drive dumps at 04:00 and 18:10: an attack at 03:00 loses what was written after
18:10 — the evening's scans and edits; the day's attendance left at 17:40 as the export on Drive.
The worst hour is just before 18:10: up to fourteen hours since the 04:00 copy.

**Notify** — below.

## E. The vault copies' key («В-32»)

Every copy of the password vault — on Drive, in `vault_backups` on the plant, in the standby's
bundles — is sealed to one X25519 key. Its private half lives in two places only: the standby's
`/etc/prometheya-standby/vault_backup.key` and the owner's offline copy («Доступи»: «Ключ копій
сховища»).

**Lost** (the standby's disk died and the offline copy is gone). Nothing is exposed: the copies
made so far open for nobody, and the live vault is untouched. Make a new pair on the standby
(`scripts/standby/install.md`, «Ключ копій сховища»), put its public half into the Variable
`VAULT_BACKUP_PUBLIC_KEY`, and deploy; the sidecar seals to the new key from its start. The
copies sealed to the old key are dead weight until Drive's 30 days prune them — until the next
night's copy exists, a lost live vault cannot be restored, so do this the same day.

**Exposed** (the standby taken over, or the offline copy seen by someone). Whoever holds it opens
every copy ever sealed to it — the vault's database, still encrypted by each person's master
password, but open to an offline guess at a weak one. Order: isolate the standby (scenario A,
for that box); a new pair, the Variable, a deploy; then ask every vault user to change a master
password that is not long and unique, and rotate the shared items whose holders are in doubt
(«Доступи» lists them). Whether the old copies on Drive are deleted is the owner's decision.

**The signing key («И-5a-fix-2»).** The sidecar signs every copy with its own Ed25519 key, kept
in the volume `prometheya_vault_sign` that only the sidecar mounts; the standby pins its public
half and the nightly message names its fingerprint. A standby that suddenly refuses with
«підпис копії не збігається із закріпленим ключем» means the plant now signs with another key:
either that volume was lost (a rebuilt server) or somebody on the plant made copies that are not
the sidecar's. Compare the fingerprint in the nightly message with «Доступи» before anything
else; only a change the owner can explain is accepted, by removing `~/standby/vault_sign.pub`
by hand (`scripts/standby/install.md`, «Закріплений ключ підпису»). Otherwise it is scenario A
for the plant, and the copies from before the change are the ones to trust.

The same key cannot make an old copy pass for a new one («И-5a-fix-2b»): the standby binds the
signature to the copy's name and refuses a stamp not newer than `~/standby/vault_last_stamp`, so
«копія сховища паролів … не новіша за останню відновлену» in a rehearsal's failure is a primary
handing back a copy it signed before — scenario A for the plant. And the one thing a signature
cannot show, a primary that simply stopped making copies, ends the night's standby line with
«Найновішій копії сховища N дн. — обробник копій на основному сервері міг зупинитися»: look at
`prometheya_vault_backup` on the plant the same day.

## Notify — the same for every scenario

1. The director and the owner, by phone, not by the bot — the bot may be what was taken.
2. The plant: when sessions or tablets stop (a rotated `JWT_SECRET_KEY`, a rotated kiosk
   password), the foremen first, before the shift notices, with what to do — «увійдіть ще раз;
   планшети розблокує {хто}».
3. **Personal data.** The dump is the whole personnel file — names, phones, e-mails, PIN hashes,
   hourly rates (`docs/backups.md`). If a copy may have left the plant, whether and whom the law
   requires to be told is a lawyer's question, asked the same day; the count of people is
   `SELECT count(*) FROM workers`, read from the restored database.
4. Afterwards: one page under `docs/` — what happened, when it was seen, what each step took, what
   changes so it does not happen the same way. Recorded, not remembered.

## The drill

A restore that has never been rehearsed is a hope. What exists today:

- every backup restores itself into `prometheya_restore_check` before it reports success
  (`docs/backups.md`, «The job verifies its own backup»);
- CI runs `scripts/check_backup_restore.py` — dump, encrypt, decrypt, restore, compare;
- a real dump rehearsed on a second database: `scripts/staging_migrate.py --from-dump`
  (`docs/staging.md`), the dump deleted after use;
- the standby, every night at 04:35: the newest pulled copy restored into its own Postgres and the
  stack started in quarantine, reported to Telegram and to its own healthchecks.io check
  (`docs/backups.md`, «The second machine (И-2)»; `docs/monitoring.md`, «Дія 4»).

The drill itself is a **real failover**, once a quarter, on a Sunday with the hall idle and the
owner on site: the server powered off by its button, `sudo ~/standby/failover.sh` on the standby,
the site answering from it — from a phone on mobile data and from a tablet in the hall — then the
way back (`docs/failover-runbook.md`, case 5 and «Навчання»). The time of each step comes from
`~/standby/log/failover-<date>.log` and is written below, one line per drill: the date, the copy
restored, the minutes from the command to `/health` 200, the way back, what broke.

The standby exists from the day the first drill passes. Until then scenario D's restore is the
five steps under «if the standby is gone too», done for the first time on the day it is needed.

Drills: none yet — the first after the box is installed (`scripts/standby/install.md`).
