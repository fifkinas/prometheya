# Auth: QR pairing, two-factor management login, rate limits, permissions

A signed cookie is the **only** way to identify a user. The `admin-code` header path is gone — do not reintroduce a "code in a header" shortcut; unique codes are sequential (001, 002, …) and were effectively a public password.

## QR pairing over WebSocket — the central mechanism

The tablet has no keyboard login. `useTabletCore.ts` opens `/ws`, sends `{action:'get_qr'}`, receives a `session_id`, and renders it as a QR code. The worker scans it with a phone, which opens `/` and posts `session_id` to `/api/v1/auth/login` or `/register`. The backend then looks up that tablet's socket in `ConnectionManager.sessions` (`services/ws_manager.py`) and pushes `auth_success` with the worker's name and `today_prints`, advancing the tablet's UI. The tablet uses `today_prints[role]` to pre-fill the label counter's starting number.

Label printing itself also goes over the same socket (`{action:'print'}`), not over HTTP.

## Workers — QR only

`api/routers/auth.py`. JWT in an HttpOnly cookie named `worker_code`, `ACCESS_TOKEN_EXPIRE_MINUTES` (default 12 h). Workers have no password; registration does a "smart merge" onto an existing name-matched row a foreman created earlier.

`POST /login` and `POST /register` **require a live QR session** — `require_qr_session()` rejects with 401 otherwise. QR sessions live in `services/ws_manager.py` (process memory, keyed to the tablet's socket):

- created by `{action:'get_qr'}` with `secrets.token_urlsafe(12)`, TTL `QR_SESSION_TTL` (120 s);
- **claimed** on the phone's first `GET /auth/check?session_id=…`, which extends the deadline to `QR_CLAIM_TTL` (600 s) so there is time to fill in the form;
- **consumed** by `send_auth_success` — one login per QR, no replay;
- destroyed when the tablet's socket drops, and capped at `MAX_SESSIONS_PER_SOCKET`.

The tablet therefore **must** keep reissuing its QR; `useTabletCore.ts` does this every `QR_REFRESH_MS` (90 s) while on the QR screen. If you lengthen the refresh interval past the TTL, workers will scan dead codes.

## Management — password + real Telegram 2FA

`api/routers/foreman.py` → `services/foreman_service.py`. `POST /request-auth` checks code + password against Redis limits (`rate:`, `fails:`, `lockout:`; 3 bad attempts = 15-minute lockout) and returns a **`poll_token`**. A *separate* `confirm_token` goes only to the Telegram DM. `/confirm-auth/{confirm_token}` approves; `/auth-status/{poll_token}` hands back the cookie and burns the session. Both tokens are single-use and expire after `AUTH_SESSION_TTL` (300 s).

**The two tokens must stay distinct**: when one value did both jobs, an attacker completed both 2FA steps from one machine.

Passwords are **bcrypt** in `workers.password_hash` (`core/passwords.py`, shared with `auth_bot.py`). The legacy `pin_code` column (unsalted sha256, sometimes plaintext) is accepted exactly once per account and immediately rehashed to bcrypt with `pin_code` nulled — so the factory is not locked out on deploy day. Once `password_hash` is set, `pin_code` is never read again. Self-service change: `POST /foreman/change-pin`.

Note: `passlib` is **not** usable here — 1.7.4 raises `ValueError` against bcrypt 5.x. Call `bcrypt` directly via `core/passwords.py`.

## Rate limiting

`Depends(RateLimit(bucket, limit, window))` from `core/ratelimit.py` on every auth route, Redis-backed and per-IP, fail-open if Redis is down. `X-Forwarded-For` is read **rightmost-first** and only when the peer is in `TRUSTED_PROXY_CIDRS`. Any limit is overridable via `RATE_LIMIT_<BUCKET>` / `RATE_LIMIT_<BUCKET>_WINDOW`.

## Authorization

The `Permission` enum + `ROLE_PERMISSIONS` map in `core/security.py`, enforced with `Depends(RequirePermission(Permission.X))`. Roles: `worker`, `sub_admin` (бригадир), `super_admin`, `shift_supervisor`, `director`, `hr` — all six have explicit entries. `MANAGEMENT_ROLES` is the set that may hold a password and must have Telegram linked. Warehouse **writes** require `MANAGE_WAREHOUSE`, not the read permission.

Cookies are `secure=False` until the factory has HTTPS. Flip `COOKIE_SECURE=true` (one env var, already wired) at that point.
