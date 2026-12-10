# Security checklist — the attack census of 27.09.2026 (M2-20)

What protects this site against each attack class, where in the code that protection
lives, what is missing, and the roadmap row that closes the gap. The census was four
read-only passes and a web survey over dev `2b22b5d` on 27.09.2026. The route counts
were re-read from the live application on 02.10.2026. The owner's Russian write-up
(sources, the five incidents of 2025–2026) is in his doc «Атаки на vibe-code — проверка
Prometheya 27.09.2026».

**Keep it live:** when a row below lands, its line here changes in the same commit,
the way `docs/roadmap.md` does.

**Verdict.** None of the five attacks that broke the vibe-coded apps in the 2025–2026
reports is present here: a secret in the tree, a route without a right, another
person's object reached by id, SQL injection or XSS, an invented package. One HIGH gap
was found (the app's Postgres role, И-8), six MEDIUM and seven LOW.

## What is open to the internet since «СК-24» (on dev 01.11.2026, the main push at the owner's word after the M2-21 scan)

Worker phones left the plant's network by design (P-10/P-11, the owner on
«В-63»: «мы хотим чтобы люди не были в нашей сети вообще»). Until then a
worker's cookie was honoured only from `FACTORY_LAN_CIDRS`; now:

| Surface | From the internet | Why it is safe enough | Where |
|---|---|---|---|
| `POST /auth/login`, `GET /auth/check`, `GET /auth/device-status/{id}` | open (no LAN test) | A new phone gets no session until the bound chat, the old phone or the chief vouches for it («СК-30»), and the poll completes only for the phone whose `worker_device` cookie asked. Both others need a live QR code, minted only to a kiosk on the LAN with a kiosk cookie and spent or taken at a screen that is on its socket now; a table's code lives 60 s, belongs to the first device that takes it (`SET NX`), and a seat behind it also asks «present today» (door, hand mark, or a feed that is down) | `api/routers/auth.py`, `services/table_login.py`, `services/presence.present_today` |
| A worker's own cabinet reads (`/auth/profile`, `/auth/profile/pay`, `/auth/profile/production`, `/auth/profile/attendance` GET, `/auth/sessions`, the rest of `get_current_user`) | open for the cookie's 12 h | One person's own data; the cookie is httponly, secure, samesite, revocable by `jti` from the device list (the person or the foreman); a worker reading his pay at home is a feature | `core/security.get_current_user` |
| What ACTS on the floor: the BIND gate (`/bind` without a code, `/release`, `/workplace/{code}`, the `my-table` family, `/auth/profile/tables`), the self-mark PUT, every `POST /print/*` but the preview | closed unless the device was proved at a table today | `require_floor_proof`: `worker_sessions.proved_at` within the station day (06:00 Kyiv), stamped only by a fresh code at a live screen or a PIN / badge at a kiosk; 403 «Спочатку відскануйте код зі столу — так завод бачить, що ви тут» | `core/security.require_floor_proof`, migration `f6a2c9e4b718` |
| The kiosk side: `station_gate`, `/auth/station-login`, `/auth/station-badge`, `/auth/kiosk-unlock`, `/ws` `get_table_qr` / `subscribe`, the print agent | **LAN-only, unchanged** | The kiosks are wired to the LAN; the codes they draw are the floor's proof. The wall kiosk's `get_qr` and socket `print`, with the print grants behind it, are gone since «СК-9b» (11.11.2026): both actions go unanswered, and every label is HTTP behind `require_floor_proof` | `core/netpolicy.py`, `api/routers/websocket.py` |
| Management (password + Telegram) | open, as before | Two factors | — |

**The residual risk, named.** A worker at home with a photo of a table's screen
sent within its minute, and his own cookie, proves his device for the day; if
the Hik feed is down (the keys are unset on the plant today) «present today» is
open and the seat lands. The position is recorded with the claim («СК-25»)
and the chief's device list and the journal say «вхід не з заводу (≈ 3,2 км)»
when it is farther than 300 m + accuracy from `PLANT_LAT` / `PLANT_LON`; the
gate itself is the door or the hand mark once the Hik keys are in. A stolen
cookie alone reads its owner's cabinet for ≤ 12 h and acts nowhere.

## The five attack classes of the reports

| Attack | How it is closed here | Gap | Row |
|---|---|---|---|
| A secret committed to the tree | `.env` is assembled from GitHub Secrets at deploy (`deploy.yml`, chmod 600); `scripts/check_committed_secrets.py` is a CI gate (`scripts/ci/secrets.sh`, in `pr.yml`) and a pre-commit hook (M2-17-1); the image is scanned for leaked files at build | The Drive refresh token and service-account key from before 05.09.2026 are still in git history | M2-17-2 (owner) |
| A route without a right | 298 routes (320 method-path pairs on 03.10.2026); 280 carry a gate dependency (`get_current_user`, `RequirePermission`, `station_gate`, `bind_gate`, `agent_transport_gate`, `authenticated_agent`, `instruction_reader`); the 18 without one are listed below and are public by design | ~~Nothing stops a new route from shipping without a gate~~ closed by M2-20a on dev 03.10.2026 | M2-20a |
| Another person's object by id | Every write to a person goes through `assert_can_manage` (`services/admin_authority.py:151`) and `role_grant_refusal`; cabinet reads take the person from the session, never from the path; view-as has 25+ tests | — | — |
| SQL injection / XSS | SQLAlchemy binds every value; `tests/test_sql_surface.py` refuses string-built SQL in the app; React escapes by default and `dangerouslySetInnerHTML` is absent; CSP `script-src 'self'`, `frame-ancestors 'none'` (`Frontend/nginx-ssl.conf:34`); person-typed text is escaped in every Telegram HTML message (M2-6) | ~~`test_sql_surface.py` skips `Backend/alembic/`~~ closed by M2-20l on dev 03.10.2026; ~~xlsx exports turn a cell that starts with `=` into a live formula~~ closed by M2-20c on dev 03.10.2026 | M2-20l, M2-20c |
| An invented package (slopsquatting) | Every unfamiliar dependency name was checked on its index (`ast-serialize`, `librt`, `annotated-doc`, `@rolldown/plugin-babel` are real); 60 `==` pins and `package-lock.json`; `pip-audit` and `npm audit` block on dev (`pr.yml:206-210`, `:95-97`) | GitHub Actions are pinned by tag (11 sites, all `actions/*`, GitHub-owned) — the rule and its test landed with M2-20m on dev 03.10.2026 | M2-20m |

## The owner's eighteen slide items

| # | Item | Closed by | Gap | Severity → row |
|---|---|---|---|---|
| 1 | Password guessing — limits and MFA | A rate limit on every sign-in door (`core/ratelimit.py`): login 30 / 10 min per subject + 600 per address, kiosk unlock 10, station sign-in and PIN their own buckets (`api/routers/auth.py`); 3 failed confirmations → 15-min lockout; bcrypt 12 rounds (`core/passwords.py:29`); every password bundle needs a bound Telegram for its second factor (`core/security.py`); own and foreign contacts answer alike (`test_unified_login.py`) | ~~Minimum password length is 4 everywhere (`auth.py:299`, `admin.py:1090`, `admin.py:1242`, `passwordRules.ts`) — meant for the station PIN, applied to management passwords too~~ eight for a password a person sets or changes (M2-20k, on dev 03.10.2026); the station PIN and the kiosk password keep 4 | LOW → closed by M2-20k |
| 2 | DDoS — filtering and a CDN | Application limits in Redis on every sign-in door and the few public routes below; the sessionless `/api/v1/public/*` router is closed since «M2-31» (11.11.2026); everything else sits behind a cookie | ~~No `limit_req` in nginx~~ a per-address guard on `/api/` (M2-20j, on dev 03.10.2026, dry run until the busiest minute is read); no CDN | LOW → arm the guard; CDN not now |
| 3 | File uploads — type, size, separate storage | Photos: size cap, pixel-count bomb guard, re-encoded to webp (`services/photo_service.py`); models: 6 MB and the glb validator (`services/catalog_media_service.py`, `core/glb.py`); instruction media: the type is derived from the bytes (webp, glb, `ftyp` + ffprobe for video, `services/instruction_service.py`); xlsx import: zip and `xl/workbook.xml` checked, `read_only`, `data_only`, ≤ 2000 rows (`services/battery_import.py`); no SVG accepted; everything stored as bytea, nothing written to disk under a client name; no `FileResponse` / `StaticFiles` built from request input | — | — |
| 4 | Dependencies — pins and audits | `==` pins, the npm lockfile, `pip-audit` and `npm audit` blocking on dev and advisory on main; Dependabot security PRs on, version PRs off (owner, 15.08.2026) | Actions on tags | LOW → M2-20m |
| 5 | Supply chain — a swapped package, the lockfile | The lockfile fixes the tree; the image is scanned at deploy (`deploy.yml`); unfamiliar names verified on the index | The station agent updates only by a `bootstrap.sh` re-run — self-update deferred on purpose (С-4) | — |
| 6 | Prompt injection | The application has no LLM (openai / anthropic / langchain / ollama: 0 files). The exposure is the assistant that writes this code: no secrets in the tree, `main` pushed only by the owner, every dev push through the CI gates | The GitHub token in Git Credential Manager is a broad OAuth token | LOW → M2-20n (owner) |
| 7 | Dangerous acts only with a confirmation | Irreversible acts sit behind a two-button `danger` confirm: «Очистити журнал» (`DELETE_ACTION_LOGS`, programmer only), label erasure with the `erased_labels` tombstone (П-8), attendance reset with `attendance_resets`, PC reboot (С-4); reversible ones ask nothing | — | — |
| 8 | A leaked key — revoke and replace | Sessions revoke by `jti` (`core/sessions.py`); a kiosk-password change kills every kiosk cookie; agent keys are sha256-hashed and revoked from the panel (`services/print_agent_service.py`); the Drive token has a rotation runbook (`docs/backups.md`) | M2-17-2 open since 05.09.2026; ~~no runbook for `JWT_SECRET_KEY`, `AUTH_BOT_TOKEN`, `SENTRY_DSN`, the DB password~~ `docs/secrets-rotation.md` (M2-20g, on dev 03.10.2026) | MEDIUM → M2-17-2 (owner) |
| 9 | Lateral movement | The server never dials a station — the agent polls out; two commands only (`restart_kiosk`, `reboot`) through a polkit rule for `printagent` (С-4); station sshd is key-only; the agent runs with `NoNewPrivileges`, `ProtectSystem=strict`; db, redis and the backend listen on 127.0.0.1 (`docker-compose.yml:22,35,54`) | The plant network is flat (VLANs are in the 100-point network plan, not built); `PasswordAuthentication no` on the server's sshd not yet read | LOW |
| 10 | Segments and least privilege | Only the API reaches the database (loopback); the bot is its own container; rights by post, rank and permission (`RequirePermission`, `assert_can_manage`); the journal has its own right `VIEW_ACTION_LOGS` since 24.09.2026 | **One Postgres role for the app, the migrations and the backups — the image's superuser** (`POSTGRES_USER`): an SQL injection (none found) would become command execution in the db container | **HIGH → И-8** |
| 11 | Exfiltration and persistence | The backup is encrypted, uploaded nightly to Drive and restore-checked in CI (`scripts/check_backup_restore.py`); the 02:50–03:45 nightly window is where ransomware would hit the hot database, and the answer is the И-2 standby that pulls its own copy | No alert on a new account or right (item 15); the Drive token's `drive` scope can delete the backups it made — `drive.file` (И-7) does not change that, a second machine that pulls does | MEDIUM → И-2, И-7 |
| 12 | The four links: test server, secret in config, open network, monitoring | Staging on loopback only (`docker-compose.staging.yml`), the e2e stack only for a run; no secret in the tree, `.env` from GitHub Secrets; outside, only 80/443 and key-only SSH; a minute pulse (`heartbeat.pulse`), `component_down` for db / redis / scheduler, Sentry, `station_offline` (С-2) | The server's open ports (`ss -tlnp`) not read; no external ping (healthchecks.io, И-2) — if the server itself dies nobody hears until morning | MEDIUM |
| 13 | Defence in layers | TLS + CSP → LAN gates on the kiosk side (forwarded-for trusted only from `TRUSTED_PROXY_CIDRS`, the rightmost hop: `core/ratelimit.py`, `core/netpolicy.py`); for a worker's phone since «СК-24» the floor proof of a fresh table code (`require_floor_proof`) and «present today» on a seat → cookie httponly / secure / samesite (`core/security.py`) → a write from another site refused by its `Origin` (`core/origin.py`, M2-20e) → right + rank → second factor → limits → journal → encrypted backup | ~~Security headers only on `/api/*` through middleware (`main.py:562-572`): SPA responses and the port-80 vhost go without them; no `Permissions-Policy`; `server_tokens` on; source maps shipped to the docroot (`Frontend/vite.config.ts:130`); dotfiles not denied~~ closed by M2-20b on dev 03.10.2026 (`tests/test_nginx_hardening.py`) | — |
| 14 | Infrastructure | Images rebuilt on every deploy; db, redis and backend on loopback only; the backup lives off the server, encrypted | Both Dockerfiles run as root (no `USER`); `certbot/certbot` untagged (`docker-compose.yml:257`); no healthchecks or memory limits on production services; no host-OS patch policy | MEDIUM → M2-20i |
| 15 | Logs without alerts | Telegram for `component_down`, backup failures, failed sign-ins, password changes | ~~No alert on a new rank ≥ 4 account, a grant of `MANAGE_SYSTEM` / `MANAGE_DEVICES` / `DELETE_ACTION_LOGS`, a kiosk-password change (`services/kiosk_service.py` logs only), a `view_as_other` session~~ closed by M2-20f on dev 03.10.2026. Log injection: 7 sites log person-typed text unsanitised (`main.py:159,557`, `api/routers/print_agent.py:197`, printer labels in `printer_admin_service.py` / `printer_service.py`, `self_profile.py`) | MEDIUM → M2-20f; LOW → M2-20d |
| 16 | A plan before the incident | Restores are proven: the nightly restore check and the CI one (`docs/backups.md`) | ~~No incident plan~~ `docs/incident-runbook.md` (M2-20g, on dev 03.10.2026); the И-2 standby not built, so a restore onto a second machine is still unrehearsed | MEDIUM → И-2 |
| 17 | The order: isolate, revoke, restore, notify | Each tool exists alone: isolate = power off the primary (И-2's first step, so the bot never runs twice); revoke = sessions by `jti`, agent keys, the kiosk password, GitHub Secrets → redeploy; restore = the dump restores (`check_backup_restore.py`) | ~~The order and the list of credential holders are not written in one place~~ written in `docs/incident-runbook.md` (M2-20g, on dev 03.10.2026); the holders moved onto the site — «Система» → «Доступи та офбординг» («И-5b», on dev 23.10.2026), where a row without a named person responsible is refused by the schema; the registry is empty until the owner fills it | LOW → owner |
| 18 | White hats — only with permission | The full `claude-security` scan runs by the owner's word only; any check on the plant server is read-only, in one SSH session | No external penetration test ordered | — |

## The routes without a gate dependency (02.10.2026, 18 of 298; four fewer since «M2-31», 11.11.2026; three more with «СК-45», 16.11.2026)

Public by design. A route not in this list must carry a gate; `tests/test_route_gates.py`
(«M2-20a», 03.10.2026) holds this list as `PUBLIC` and fails in both directions — a new
route without a gate, and a listed route that gained one without the list being told.
The four `/api/v1/public/*` rows of the shop-floor TV left the list with «M2-31»
(11.11.2026): the leaderboard and the shift list are gone, the two counts of «Огляд» moved
under `/api/v1/director/` behind `view_all_logs`, and no sessionless route returns a
person's name.
FastAPI's schema pages (`/openapi.json`, `/docs`, `/redoc`) are outside it: they exist on a
developer's machine only, and production turns them off (M2-20l, `main.schema_pages`).

| Method | Path | Why it is open |
|---|---|---|
| POST | `/api/v1/auth/login` | Sign-in; with a table's code it also seats (`services/table_login.py`), behind the code, its single owner and «present today» |
| POST | `/api/v1/auth/identify` | The first step of sign-in |
| GET | `/api/v1/auth/device-status/{request_id}` | A new phone waits for somebody to vouch for it («СК-30»); it has no session yet, its own `worker_device` cookie is the gate and an id alone completes nothing |
| POST | `/api/v1/auth/set-first-password` | The first password, behind the ten-minute login ticket `identify` issued |
| POST | `/api/v1/auth/kiosk-unlock` | Unlocks a station screen with the kiosk password |
| GET | `/api/v1/auth/check` | Reads the caller's own cookie; with a table's code and a live cookie it seats, behind the same three keys as the login |
| POST | `/api/v1/auth/logout` | Ends the caller's own session |
| WS | `/ws` | The socket; the handshake checks the `Origin` and the cookie itself |
| POST | `/api/v1/foreman/request-auth` | The wall tablet's login QR |
| GET, POST | `/api/v1/foreman/auth-status/{poll_token}` | The tablet polls its own token |
| GET | `/api/v1/foreman/check-session` | Reads the caller's own cookie |
| POST | `/api/v1/foreman/confirm-auth/{confirm_token}` | The Telegram confirmation, behind its token |
| POST | `/api/v1/foreman/deny-auth/{confirm_token}` | The Telegram refusal, behind its token |
| POST | `/api/v1/home/login` | The door from home («СК-45»): number + home password; one answer for every refusal, the budget, the day's ceiling of ten misses, 503 without Redis; a right password only sends the press to the bound chat (`docs/auth.md` «Вхід з дому») |
| POST | `/api/v1/home/login-status/{poll_token}` | The browser polls its own token; `GETDEL` mints the home cookie once, after the press in the bound chat |
| POST | `/api/v1/home/logout` | Ends the caller's own home session |
| GET, POST | `/api/v1/hik/events/webhook` | The portal's event push («ХК-6»): no cookie can come from the cloud, so the door is the HMAC-SHA256 of `timestamp.body` under `HIK_WEBHOOK_SECRET` in constant time, the timestamp within ±5 min; the GET handshake signs under the derived key `HMAC(secret, "verify")` and only a digit timestamp with a plain batch id — 503 unset or `QUARANTINE=1`, 401 wrong or stale, 413 past 64 KB, 600 / min per address; writes `door_events` only (`docs/hik-connect.md`) |
| GET | `/` | Liveness |
| GET | `/health` | Database, Redis and scheduler state for the deploy gate |
| GET | `/api/v1/health/floor-quiet` | `{"quiet": true|false}` only — whether a scan or a refusal was written in the last 60 s; the deploy waits on it before the swap, asked on the host's 127.0.0.1:8000 and failing open («СК-20»); nginx answers 404 for it, and there is deliberately no loopback check (the curl arrives from the Docker bridge gateway); two primary-key reads, no person, no serial |

## Gaps → rows

| Row | What | Severity | ≈ d | Window |
|---|---|---|---|---|
| И-8 | Three Postgres roles instead of the superuser: `prometheya_app` (DML only) for the API and the bot, `prometheya_migrate` (schema owner) for alembic at start, `prometheya_backup` (reads everything, `CREATEDB` for its own restore check) for `pg_dump` — `scripts/db_roles.sql`, two optional URLs (`MIGRATION_DATABASE_URL`, `BACKUP_DATABASE_URL`) that fall back to `DATABASE_URL`, `scripts/check_db_roles.py` in CI; the window recreates db, backend and bot, ≈ 13 s down (`docs/database.md`, «Database roles (И-8)») — **on dev 03.10.2026**, the window owner-gated | HIGH | 1 | 06:30, its own |
| M2-20a | `tests/test_route_gates.py`: every route carries a known gate or stands in the allowlist above — **on dev 03.10.2026** | MEDIUM | 0.25 | — |
| M2-20b | nginx: security headers `always` on both vhosts, `Permissions-Policy` with `camera=(self)`, `server_tokens off`, dotfiles → 404, `sourcemap: 'hidden'`; the CSP untouched — **on dev 03.10.2026** | MEDIUM | 0.5 | frontend deploy |
| M2-20c | xlsx: `strings_to_formulas` and `strings_to_urls` off at every writer through `excel_service.SAFE_STRINGS` (the generic export, the one-sheet table of «У-3», the shift report, the production report, the salary sheet); `tests/test_excel_formulas.py` reads `=HYPERLINK(…)` back as a string with no `<f>` and no `<hyperlink>` — **on dev 03.10.2026** | MEDIUM | 0.5 | — |
| M2-20d | A logging filter that renders `\r` / `\n` in messages as `\\r` / `\\n` — `core/logger._LineBreakFilter` on both app handlers; the five `getLogger(__name__)` modules (print agent router and service, order reads, payments, scan write-off) now log under «prometheya»; `tests/test_log_line_breaks.py` — **on dev 03.10.2026** | LOW | 0.25 | — |
| M2-20e | An `Origin` check on every write and the `/ws` handshake — `core/origin.foreign_origin`, the `refuse_foreign_writes` middleware and the socket's close 1008; CORS methods narrowed to the five used and headers to `Content-Type`; `tests/test_origin_check.py` — **on dev 03.10.2026** | LOW | 0.5 | — |
| M2-20f | `security_admin_change` notification (important, rank ≥ 5, not mutable) on new power: rank ≥ 4 account, sensitive grants, kiosk-password change, `view_as_other`, somebody else's password changed or reset — a minute census in `services/power_watch.py` plus the acts told by their writers; `tests/test_power_watch.py` — **on dev 03.10.2026** | MEDIUM | 1 | — |
| M2-20g | `docs/incident-runbook.md` and `docs/secrets-rotation.md` (`BACKUP_ENCRYPTION_KEY` is never rotated without a re-encryption plan) — **on dev 03.10.2026** | MEDIUM | 0.5 | — |
| M2-20i | Containers: non-root `USER` (the backend in group `lp`, the server-room Godex test-printed on the bench first), certbot tag pinned, healthchecks, `mem_limit` -- **backend half on dev 03.10.2026**: uid 1000 (the plant's PipeWire socket directory is 0700), group `lp`, certbot `v5.7.0@sha256:34ee91…`, healthchecks on db / redis / backend, limits from the plant's measured peaks, the root-owned logs folder moved aside by the deploy (`docs/ci.md`, «The containers run as uid 1000»); nginx keeps its own root-master / `nginx`-worker split by decision (owner, 03.10.2026 -- the unprivileged image needs a key-loosening certbot hook whose failure takes the site down) | MEDIUM | 0.5 | 06:30, its own |
| M2-20j | `limit_req` on `/api/`, sized from the access log's peak minute (the plant arrives as one address through the hairpin) — **on dev 03.10.2026** (dry run until the busiest minute is read) | LOW | 0.25 | frontend deploy |
| M2-20k | Management passwords: minimum 8 at the next change; the station PIN stays 4–6 — **on dev 03.10.2026** | LOW | 0.25 | — |
| M2-20l | `test_sql_surface.py` covers `Backend/alembic/` (constants only in a migration's f-string SQL; 29 older files listed); `openapi_url`, `docs_url`, `redoc_url` `None` when `APP_ENV=production` — **on dev 03.10.2026** | LOW | 0.25 | — |
| M2-20m | `actions/*` stay on tags; any third-party action pinned by SHA (rule in `docs/testing.md`) — **on dev 03.10.2026** (`tests/test_workflow_actions.py`) | LOW | 0.1 | — |
| M2-20n | Owner: a fine-grained PAT for this repository instead of the OAuth token | LOW | — | owner |
| M2-17-2 | Owner: rotate the Drive refresh token and the service-account key (`docs/backups.md`) | MEDIUM | — | owner |
| И-2 | The standby — existing row | MEDIUM | — | И |
| И-7 | The `drive.file` scope — **closed by design 23.10.2026, «И-7a» on dev:** the scope stays `drive` and the boundary is the membership. A service account owns nothing, so `drive` reaches only the one shared drive it is a Content manager of; `drive.file` is undocumented for a folder the account did not create and would blind the prune to every copy made before the switch. Until the owner's key is in, the personal token still uploads (`docs/backups.md`, «The Drive credential») | MEDIUM | — | И-7a on dev; the key is the owner's |
| И-5 | A leaver keeps what he knew: the shared mailboxes, cabinets and keys were on nobody's list (the runbook's holders «—»), and archiving closed only the site and the Hik door — **closed by design 23.10.2026.** «И-5b» on dev: the registry «Доступи» (a named person responsible on every row, holders with dates, the vault item's name — never a password, token or key; `tests/test_accesses.py` reads the columns); archiving a leaver opens a list with the site's own closures as done proofs and one step per held access, due in 24 hours (a key or a device to retrieve in 7 days), skipped only with a reason, a Telegram at 09:00 to whoever has a step overdue; `MANAGE_ACCESSES` to «Директор» and «Програміст» only (`docs/auth.md`). «И-5a» the vault (Vaultwarden) beside it; «И-5c» the automatic rotation only where the mailboxes are Google Workspace (В-26). **«И-5d» deferred, and why:** a bridge that writes the new password into the vault item needs a vault master password on the server, and in scenario A that hands the intruder the whole vault — not before the standby and a bench proof that the CLI edits against Vaultwarden | MEDIUM | 1.5 | И-5b on dev; filling the registry is the owner's |
| Ж-4d | Server-side request forgery, new with the smart registration (23.10.2026) and closed by design: the one place the server fetches a link a person typed is `core/urlfetch.py` — http/https on ports 80, 443, 8080, 8443; every resolved address checked before the connection and again after each of at most three redirects (loopback, private, link-local with 169.254.169.254, unique-local, site-local, shared, multicast, reserved, the IPv4 inside a mapped, NAT64, 6to4 or Teredo address — one bad address refuses the name); the connection to the checked address, never a second lookup (DNS rebinding), with `Host` and SNI the name; 1 MiB for a page and 5 MiB for a photo counted on the bytes, ten seconds in all, `html.parser` only; the two routes behind `MANAGE_WAREHOUSE` and 30 calls per ten minutes, a refused address and a name that does not resolve one identical answer (422, the same bytes) with the class, host and address in the log only, so the routes are no oracle over our network's names; `tests/test_urlfetch.py` and `tests/test_urlfetch_routes.py` never open a socket (`docs/warehouse.md`, «Smart registration by URL») — **on dev 23.10.2026** | HIGH if unguarded | 1 | — |

## The M2-21 baseline scan (01.11.2026) → decisions (Fable, plan P-58)

`claude-security` 0.12.0 over the whole repository at `009f0087` (dev, clean tree), `medium`, the attack-surface
focus: 23 findings — 0 critical, 0 high, 7 medium, 16 low; 154 agents, 15,97 M tokens, 56 min. The report lives in
`CLAUDE-SECURITY-20261101-122655/` at the repo root, gitignored by its own `.gitignore` — never committed, never
quoted for its two CWE-798 values (F15's key id, F22's password). The panel lowered F8 and F15 MEDIUM → LOW; the
stamp says «unverified» for one reason only — F15 names a file that exists only in history, so the renderer left it
out of the JSONL/SARIF. Decided 01.11.2026 16:30 on Fable; built under the deferred-verdict rule.

| # | Sev | Where | What | Decision → row |
|---|---|---|---|---|
| F1 | MED | `auth.login_worker` | a phone number + any live code signs in as that person, from any network | a known phone: first-use trust, a second phone confirmed by the bound chat, the old phone or the chief → **СК-30** |
| F3 | MED | `ws_manager.QrSessionStore.claim` | cookieless polling keeps a table code alive forever | an absolute life: issue + TTL + claim window (11 / 15 min) → **СК-31** |
| F4 | MED | `auth.identify` | the anonymous identify hands out the Telegram ticket | no worker ticket from identify; the partner window needs a keeper's code; a promotion clears the chat → **СК-32** |
| F5 | MED | `auth_bot._open_login_link` | the bot binds a worker's chat from a phone-number ticket | the bot link only from the cabinet behind a proved, trusted session → **СК-32** |
| F2 | MED | `auth_bot._link_and_congratulate` | the password alone moves `tg_chat_id`; bot failures counted per chat | the bound chat presses «Так» first; failures count against the account → **СК-32** |
| F6 | MED | `urlfetch._media_type` | ReDoS on a remote Content-Type stalls the one worker | the value capped at 256, one `\s*["']?`, long header lines refused → **M2-21a** |
| F7 | MED | `director.override_day_attendance` (+ `:1479`, `:1594`, `pay_days`, `void_payout`, `set_personal`) | HR rewrites and locks her own hours | 403 when the subject is the actor and the actor is excluded from self-marking → **M2-21a** |
| F8 | LOW | `foreman_service.process_auth_request:524` | a wrong password answers differently from an unknown number | one 404, no count on the wire → **M2-21a** |
| F9 + F18 | LOW | `security.kiosk_token_is_valid` | the kiosk gate fails open with no password or a failed startup read | fail closed; a dev opt-in flag refused in production; the settings re-read on a timer → **M2-21a** |
| F10 | LOW | `admin_roles.change_worker_password` | a password oracle with no lockout, journal or notice | cheap checks first, the login's fail/lockout keys, journal + Telegram → **M2-21a** |
| F11 | LOW | `foreman_service.process_auth_request:518` | anyone locks a manager out by account id | the lockout keyed by account + address → **M2-21a** |
| F12 + F20 | LOW | `production_reads.get_productivity`, `reconcile`, the person's card | hidden people shown below the stealth gate | `masked_people` / 404; the order page's «Хто робив» → **M2-21a** |
| F13 | LOW | `StationApp.notAStickerText`, `stationErrors.noEnterScanText` | 24 of 25 badge digits on the screen | badge-shaped text never echoed → **M2-21a** |
| F14 | LOW | `admin_archive.archived_worker_card` | employment fields to `REGISTER_WORKERS` without `EXPORT_SALARY` | gated on `EXPORT_SALARY` → **M2-21a** |
| F15 | LOW | history only: commit `22f91fca` | the `prometheya-bot` service-account key, no record of its deletion | the owner deletes it in IAM (**Ш-22**); no history rewrite while the remote is private |
| F16 | LOW | `battery_import.read_sheet` | an xlsx zip bomb | `infolist()` sizes and ratio before `load_workbook` → **M2-21a** |
| F17 | LOW | `role_service.update_role` | a director lowers «Програміст» to rank 5 | the programmer bundle's rank only under `wears_programmer` → **M2-21a** |
| F19 | LOW | `export_job._send_print_copy` | the daily workbook over plain HTTP to a default LAN address | the push removed at the owner's word, 14.11.2026 → **M2-33** (closed) |
| F21 | LOW | `scripts/station-agent/bootstrap.sh:137` | the USB serial unescaped into a root udev rule | an allowlist + `printf` → **M2-21a** |
| F22 | LOW | `scripts/staging_migrate.py:58` | a constant staging superuser password, the copy left running | a per-run password, no host port, teardown by default — with the next rehearsal → **M2-21b**, built 10.12.2026 (`docs/staging.md`) |
| F23 | LOW | `scripts/standby/failover.sh:199` | `--break-in` keeps `HIK_WEBHOOK_SECRET` | regenerated with the JWT secret; a coverage test → **M2-21a** |

After both batches: a `claude-security` «scan changes» over `009f0087..dev`; the final whole-repo gate after Р-27,
with the 97 files the baseline's inventory put in no component (the compose files, `deploy.sh`, the Dockerfiles,
`prestart.sh`, the nginx confs, the foreman frontend api, `nav.ts`, `useDirectorData.ts`) scoped in explicitly.

## Not yet verified on the plant (read-only, one SSH session)

- `PasswordAuthentication no` in the server's `sshd_config`.
- The server's listening ports (`ss -tlnp`).
- ~~The live Postgres roles (`\du`)~~ — **read 03.10.2026, the premise holds:** `admin` is a
  superuser and owns all 348 objects in `public`; the only other login is `stas_readonly`, a
  reporting role fed SELECT on every new table by a default-privileges rule of `admin`'s, which
  `db_roles.sql` copies onto the new schema owner.
- Branch protection on `main` in GitHub.
