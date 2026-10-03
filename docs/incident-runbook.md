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
| A session you do not recognise in «Мої сесії» | `GET /auth/sessions` | end it there, then change your password; scenario C if it is a management account |

## Who holds which credential

Values are never written here — only which person holds the thing that opens it. The owner fills
in the rows marked «—»; a credential with no named holder is the one nobody rotates.

| Asset | What it opens | Holder |
|---|---|---|
| GitHub repository `fifkinas/prometheya`, admin | the code, the GitHub Secrets, the deploy (a push to `main`) | the owner |
| The plant server, user `svob` and its sudo password | everything on the plant | the owner |
| SSH key `~/.ssh/id_ed25519_prometheya_srv` | the server and every station PC | the owner's workstation |
| The Telegram account that owns the bot (`@BotFather`) | `AUTH_BOT_TOKEN` | — |
| The Google account of the backup folder and its Cloud Console project | every dump of the plant, the Drive token | — |
| The password manager with `BACKUP_ENCRYPTION_KEY` and the Drive `credentials.json` | the only way to open a dump | — |
| The router and the Deco mesh (admin, port forwards, DHCP reservations) | what the internet reaches | — |
| The domain `svarog.net.ua` (registrar and DNS) | where the site's name points | — |
| ElevenLabs, Sentry, the watchdog | voice, error reports, the outside ping | — |
| Rank-6 accounts on the site («Директор», «Програміст») | every right; «Скинути пароль» on each other | each person — two exist so either can reset the other |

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
`docs/secrets-rotation.md`): the Drive token (closes the backups), `AUTH_BOT_TOKEN`,
`JWT_SECRET_KEY` (everybody signs in again, every tablet and station is unlocked again), the
database password, the optional three, the kiosk password, every station agent's key, and the SSH
`authorized_keys` on the server and the stations read line by line. The new values go only into
GitHub Secrets — they reach the server when the runner is back, which is after the restore.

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

**Restore.** A new key on the new machine (`docs/secrets-rotation.md`, «The SSH key»), a fresh
GitHub credential — the narrow one of M2-20n.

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
from the new phone.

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
   `prometheya_db_backup_<date>.sql.enc` files. A file deleted through the API can skip the trash;
   that gap is what И-2's second machine closes, and until И-2 exists the dumps live in one place.

**Revoke** — scenario A's list, every credential, because every one of them was on the box.

**Restore.**
1. A clean machine: one of the mini-PCs (Т-5 names one as the standby) or a new box — Linux,
   Docker, `git clone`, check out the commit `main` deployed.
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

**What is lost.** The dumps run at 04:00 and 18:10. An attack at 03:00 loses what was written after
18:10 — the evening's scans and edits; the day's attendance left at 17:40 as the export on Drive.
The worst hour is just before 18:10: up to fourteen hours since the 04:00 copy.

**Notify** — below.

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
  (`docs/staging.md`), the dump deleted after use.

What does not exist yet: a restore onto a **second machine** that could take the plant over —
И-2's warm standby. Until it is built, scenario D's restore is done for the first time on the day it
is needed. Recommended once a quarter: scenario D's steps 1–3 on a spare mini-PC with the newest
dump, timed, the dump deleted after.
