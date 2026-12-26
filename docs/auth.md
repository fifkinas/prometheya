# Auth: QR pairing, two-factor management login, rate limits, permissions

A signed cookie is the **only** way to identify a user. The `admin-code` header path is gone — do not reintroduce a "code in a header" shortcut; unique codes are sequential (001, 002, …) and were effectively a public password.

## QR pairing over WebSocket — the central mechanism

There is no keyboard login on the floor. Since «СК-9b» (11.11.2026) the only screen that draws a login code is a station: the station page `/station/<code>` holds a `/ws` under its kiosk cookie, sends `{action:'get_table_qr'}`, and renders the answer as a QR code bound to its table («The table's one code» below). The worker scans it with a phone, which opens `/`.

From there, one of two things happens, and the first is the common one:

- **The phone already holds a live cookie** — `GET /auth/check?session_id=…` recognises it, signs the person in and seats them at that table on the spot. That is the autologin the plant runs on: «Сканують QR-код — і автовхід», owner's decision, 19.08.2026.
- **It does not** — the phone shows one field, the person types their phone number or email, `POST /api/v1/auth/identify` says which door that opens, and for a worker with a code in hand `POST /api/v1/auth/login` does the same thing.

Either way the backend looks up **the screen** that drew the code in `ConnectionManager.screen_to_ws` (`services/ws_manager.py`) and pushes `auth_success` to it. The frame carries exactly five keys — `{type: "auth_success", worker_id, worker_full_name, seated, workplace_code}` — and nothing about labels: `today_prints` and `print_role` went with the wall kiosk that pre-filled its label counter from them. The socket has no `get_qr` and no `print` any more; both fall where any unknown action falls, without an answer (`tests/test_websocket_endpoint.py`: `test_no_socket_action_draws_a_code_without_a_table`, `test_the_socket_prints_nothing`). Every label is printed over HTTP (`docs/printing.md`).

**There is no `/auth/register`.** A phone cannot create an account; see «No self-registration from a phone» below.

### The table's one code — signed in AND seated («СК-23», P-10, decided on Fable 30.10.2026)

A station draws **one** rotating code, bound to its table: `{action:'get_table_qr'}` on its `/ws` (behind the LAN gate and the kiosk-cookie gate) answers `{type:'new_table_qr', session_id, workplace_code, ttl: 60, refresh_ms: 30000}`. The table is the server's word, never the page's: the kiosk cookie's `tbl` («СК-28»), else the one `station:<code>` topic the socket subscribed to through the STATION gate; a `workplace_code` in the frame is only compared against it (`table_qr_error` «Цей пристрій прив'язаний до іншого стола - оновіть сторінку», or «Пристрій не знає свого стола…» when neither names a table; `api/routers/websocket.py`). The URL is the kiosk's: `/?session=<sid>`.

- **Its life.** `TABLE_QR_TTL` 60 s unscanned, redrawn every `TABLE_QR_REFRESH_MS` 30 s (invariant 25: the redraw stays below the TTL); the 60 s is checked against `issued_at` as well as the Redis TTL. Once a phone has it open, the claim window `QR_CLAIM_TTL` (600 s) takes over as for any code, up to the code's absolute life of 11 min («A code has an absolute life» below), and a claimed table code moves from its screen's index to the claimed one, so the 30-second redraw cannot evict it (cap 5 of its own).
- **The first claim redraws the screen.** The first `/auth/check` that claims it sends `{type:'qr_claimed', session_id}` to the station, which draws the next code at once — the person behind in the queue is never shown a code a phone already has open.
- **One device owns it.** `QrSessionStore.take(sid, owner)`: `SET NX` on `qr:o:{sid}`: the device (`worker_sessions.jti`) that takes it first owns it; any other device hears 409 «Код уже використано — відскануйте новий код з екрана». A screen not on its socket now, or a dead code, is 409 «Екран столу не показує код? Увійдіть паролем для столу чи бейджем або покличте бригадира.» (`auth_service.SCREEN_GONE`, «СК-55» E1): that screen is dark or deaf and draws no fresh code, so the sentence names the ways in that need none. Only `CODE_USED` keeps «відскануйте новий код з екрана», because there the screen has already drawn the next code; `tests/test_sign_in_words.py` holds both.
- **With a live cookie** `GET /auth/check?session_id=` takes the code, proves the device (below) and seats the person through `bind_worker` in the same call when the table is free; the answer carries `seated` and `seat`. An occupied table answers `seat.result: "occupied"` with the occupant, and the code stays this device's: «Пересісти сюди» re-sends `POST /production/bind {workplace_code, session_id, displace: true, expected_seat_id}` within the claim window. A code drawn at another table is 409 «Код з екрана належить іншому столу — відскануйте код цього столу».
- **Without one** `POST /auth/login {session_id, contact_info}` sets the cookie AND seats in one transaction (`bind_worker` commits both); a seat it cannot make (occupied, «present today», a table's own rule) leaves the login whole and says why in `seat`.
- **Only a seat that landed spends the code** — `send_auth_success(…, seated_at=<table>)`, whose frame says `seated: true, workplace_code`; the station shows «Вхід виконано — {ім'я} за столом». A plain code — bound to no table, drawn only by the wall kiosk's `get_qr` until «СК-9b» — is still spent while one lives (15 min at most), and its frame says `seated: false, workplace_code: null`.
- **The second key, «present today»** (`services/presence.present_today`, D3) stands in front of every seat by phone: a door event in the last 16 h that is not an exit, or the station day's hand mark (`is_present`), or a feed that is down (Hik keys unset, as on the plant today, or no door event from anybody in two hours) → open, with `presence: "door" | "mark" | "feed_down"` on the answer. Otherwise `seat.result: "refused"`, «Вас сьогодні не відмічено на заводі — пройдіть через прохідну або попросіть бригадира відмітити явку». It is what stops a photo of the screen sent home within its minute; the station learns nothing of a refused phone. The table password (`/auth/station-login`) and both badges, printed and «Мій бейдж» (`/auth/station-badge`), do not ask it: they call `bind_worker` straight, because each is typed or shown at the station itself. `docs/stations.md` has the station's side; `services/table_login.py` is the shared path.

Label printing does not ride the socket. It did until «СК-9b» — `{action:'print'}`, under a print grant the unlock issued — and every label is HTTP now.

### The station page is a kiosk too («СК-9a», 24.10.2026)

Every phone login spends a live QR session (`require_qr_session`), and until «СК-9a» the wall kiosk `/tablet` was the only screen that asked for one — retiring it would have ended phone logins. «СК-9a» gave the station page `/station/<code>` a code over the same socket, «СК-23» (30.10.2026) made it the table's one code, and «СК-9b» (11.11.2026) retired the wall kiosk with its two socket actions. The phone side (`UnifiedLogin`, `/auth/check`, `/auth/login`) did not change at any step.

- **No new endpoint, no new Redis shape.** The station holds a `/ws` under its kiosk cookie (opened in `StationApp`'s unlocked screen, subscribed to `station:<code>`) and asks for its table's code on that socket, on every open, every `refresh_ms`, and at once after `qr_claimed` or `auth_success`. The station's side is `docs/stations.md`.
- **The limits are a screen's.** One station = one kiosk `tid` = at most `MAX_SESSIONS_PER_TABLET` (5) live codes; the LAN gate and the kiosk-cookie gate stand in front of `get_table_qr`. A refused kiosk answers `kiosk_locked`; the card hides and the page refetches its station, whose 401 puts the lock card on screen.
- **A hidden worker's name is never sent.** `send_auth_success(…, is_hidden=…)` answers `worker_full_name: ""` and, since «Ж-15c», `worker_id: ""` for an `is_hidden` worker — a station is a hall screen anybody walking past reads; the card then names nobody. One rule for every screen, simpler than a rule that asks which screen it is.
- **The log names the screen.** `send_auth_success` writes `[WS] QR login: worker <payroll> on station:<code>` — or `on screen` for a socket with no station topic — read from the socket's own topics (`ConnectionManager.screen_kind`). It was once to be the proof «СК-9b» waited for; plan P-102 replaced that with the browser spec `Frontend/e2e/table-login.spec.ts` («СК-44») and the first real login read from `worker_sessions.proved_station_code` / `proved_at`, which survive a redeploy where a container log does not.

## One door: `/auth/identify`

There used to be three, and the person had to know which was theirs before they had said anything: the QR screen, a «Вхід для керівництва» button beside it, and a plaque telling everybody else to find a foreman. Somebody promoted overnight met all three and could act on none. One field now — phone or email — and the server decides (owner's decision, 21.08.2026).

`services/auth_service.identify_contact` returns one of four, and the route (`api/routers/auth.py`) ships **three**:

| service | wire `outcome` | what the screen shows |
|---|---|---|
| `management` | `management` | the password step, then the existing Telegram wait |
| `promoted` | `promoted` | «Вас підвищено до {роль}» and the form that asks for a password |
| `worker` | `telegram` | the QR instruction, and no bot link («СК-32») |
| `unknown` | `telegram` | **the same answer, field for field** |

**`promoted` is now bounded by a clock, and outside it the answer is a plain worker's.** Since 04.09.2026 `identify_contact` returns `promoted` only while `workers.first_password_open_until` is in the future; a shut window folds into the `worker` arm rather than earning a third sentence. That is deliberate and it is the point of the column: a «вікно зачинено» reply would tell whoever is holding a phone number both that it belongs to management *and* that the account is standing there with no password on it - precisely the directory question the fold above exists to refuse. `test_a_worker_and_a_stranger_are_answered_identically` stays green because the shut-window answer is byte-identical to theirs. **Since «СК-54» (P-187.4, 11.12.2026) the arm admits every password account alike**: no password and the hour open, whatever the bundle; the hour opens only by a keeper, with the code. Shut, the number folds into the `worker` arm, whatever its bundle.

**Why the last two are folded together.** A payroll number is 001, 002, 003 — walk it and you have a directory of the plant, which is why `process_auth_request` and the bot already answer «no such number» and «not a management account» with one sentence. Phone numbers do not run in sequence, so telling a manager's phone from a stranger's is not that gift; a worker's is, because the answer would confirm the person exists and then hand over their payroll number. `test_a_worker_and_a_stranger_are_answered_identically` compares the two response bodies.

**The payroll number never reaches the browser.** `management` gets an opaque `login_ticket` (Redis `login:ticket:{t}`, 10 min) and `POST /foreman/request-auth` accepts `ticket` in place of `foreman_code`.

**Two consumers, two rules about spending it, and the difference is whether a refusal is an ordinary thing to meet.** At the foreman's door it is: a password typed wrong is the common case, so `resolve_login_ticket` reads and leaves it — burning it would cost the person their phone number again for nothing, the ticket alone opens no door (the password and the Telegram confirmation behind it are untouched), and `auth_request` is rate-limited either way. `test_a_wrong_password_does_not_burn_the_ticket` pins that. `/auth/set-first-password` is the opposite: every refusal it can answer is terminal, and the ticket is the only secret standing between a phone number and a credential, so `spend_login_ticket` deletes it on the first use whether that use succeeded or not. An unresolvable ticket answers 410 «Сторінка застаріла — введіть номер телефону ще раз.» at the foreman's door before any number is read, and costs nothing («СК-51»). It used to become an empty code and earn «Невірний номер або пароль», so a person who stayed ten minutes on the password screen was told her right password was wrong. An expired ticket and one never issued are the same missing key, so the answer says nothing about any account.

**The bot link lives in the cabinet («СК-32», F5, 02.11.2026).** `/auth/identify` never gives a worker a ticket: `telegram_ticket` is null on the `telegram` outcome, so a worker and a stranger get identical bodies with a live code or without one. Until then a worker with a live code who was «present today» got the link, and following it bound the chat: a phone number and a photo of a table's screen were enough to read somebody's name and post and to take their notifications. The link is now `POST /auth/profile/telegram-link`, the «Підключити Telegram» button in «Мій профіль» (`profile/TelegramLinkBlock.tsx`): `require_floor_proof` (a device proved today) with `refuse_table_session_profile` in front, because a table PIN or a badge session carries the proof at birth and belongs to the table. `device_may_bind_telegram` is the second gate, the trusted phone («СК-30»). A password account is refused there with the sentence that sends it to the bot's own door. The rate-limit bucket is `telegram_link`, by session.

The answer becomes `t.me/{BOT}?start=lnk_{t}` (Redis `tg:link:{t}`, 10 min, **single-use**). `auth_bot._open_login_link` redeems it:

- **a plain worker is bound only by a ticket minted in the cabinet**: the stored value carries the `cabinet:` mark (`auth_service.TelegramLink.from_cabinet`). Any other ticket earns the greeting below and binds nothing;
- **management is not bound by an `lnk_` ticket at all.** `/auth/identify` still gives a management contact one, and the bot answers it with the greeting: a manager's phone number is in every workers export, and a second factor that binds itself to whoever follows a link built from one is not a second factor. Management binds by the site's own ticket, `bind_…` («The site's button binds Telegram» below);
- **a spent, expired or never-issued ticket** earns the greeting too.

**A chat already bound is asked first («СК-32», F2).** `_link_and_congratulate` moves `tg_chat_id` only when there is nothing to move it from. A different chat holding the account, or having held it in the last week (`telegram_binding.previous_chat`, the promotion below), gets «Хтось прив'язує ваш акаунт до іншого Telegram. Дозволити?» with one «Так»: single-use, ten minutes, `tg:rebind:{token}`. Only that chat can spend it: a press from any other chat answers `CONFIRM_NOT_YOURS` and leaves the button live. The new chat is told to wait and whom to ask. Without a «Так» nothing moves. An old chat Telegram will not deliver to is the same refusal, with the keeper named.

**The lost phone** is `POST /admin/worker/{id}/clear-telegram`, «Відключити Telegram» on the «Права» tab (drawn when a chat is bound OR an old chat still has its say, `old_telegram_has_say`, «СК-53»): `MANAGE_SYSTEM`, the reset's rank (`has_supervisor_authority`) and ladder (`assert_can_manage`), never your own (a stolen session must not free its own second factor), 409 with nothing to clear. It writes the action log and the person's journal, «Очистив прив'язку Telegram '{ПІБ}' (№{code})», forgets the previous chat (before the commit and under the row's lock, «СК-37»), tells the old chat, and announces through `power_watch` (`security_admin_change`). The person binds the next chat themselves. Forgetting the chat also ends every «Це не я» it still holds, because the undo asks `previous_chat` first: a press after the clear changes nothing and answers «Запит застарів — нічого не змінилося.».

`normalise_contact` runs on **both** doors (`identify_contact` and `process_login`): half the plant writes 067… where the column holds +38067…, and a contact that identifies as an account must be the contact `/auth/login` then finds. The lookup then matches every shape the column may hold (`contact_variants`: `+380…`, `380…`, `0…`), because the rows are not normalised either — registration has written down whatever the foreman typed since the plant opened, and a normalised query alone would answer 404 to a person whose own number is in the database.

## Workers — QR only

`api/routers/auth.py`. JWT in an HttpOnly cookie named `worker_code`. Lifetime is role-based via `session_expire_minutes()` (core/security.py): plain workers get `ACCESS_TOKEN_EXPIRE_MINUTES` (default 12 h — their credential is a QR scan, cheap to redo), while every `PASSWORD_2FA_ROLES` holder gets `MANAGEMENT_SESSION_EXPIRE_MINUTES` (default 7 days; owner decision 2026-08-15 — the director and foremen were re-logging every morning — shortened from 30 days on 22.08.2026). Both the JWT expiry and the cookie max_age must come from that one helper.

**The management session slides.** `session_renewal()` re-mints the cookie on any authenticated request that finds it past halfway, so a week is only the limit for a session nobody uses; the number that actually changed on 22.08.2026 is how long a login *forgotten* on a tablet keeps working. It runs at the end of `get_current_user`, after every check — a revoked or off-LAN cookie is refused, never re-issued on the way out — and it is deliberately not applied to plain workers: their tablet is shared, so their twelve hours are fixed and then they scan again. A cookie carrying MORE life than the current setting (one minted in the 30-day era) is trimmed rather than honoured, which is what carried the fleet over the change. `tests/test_session_renewal.py`. `token_version` still revokes management cookies instantly on a role change. Workers have no password.

`POST /login` **requires a live QR session** — `require_qr_session()` rejects with 401 otherwise. QR sessions live in Redis (`QrSessionStore`, `services/ws_manager.py`), keyed by the **screen** that drew them, never by the socket:

- created by `{action:'get_table_qr'}` with `secrets.token_urlsafe(12)`, bound to the table, TTL `TABLE_QR_TTL` (60 s; «The table's one code» above) — the plain code of the wall kiosk's `get_qr`, TTL `QR_SESSION_TTL` (300 s), is drawn by no socket since «СК-9b»; every one stamped with `issued_at`;
- **claimed** on *every* `GET /auth/check?session_id=…`, which pushes the deadline out to `QR_CLAIM_TTL` (600 s) — a sliding window, so being interrupted on the shop floor does not cost a walk back to the screen — but never past the code's absolute life («A code has an absolute life» below);
- a table code is also **taken** by exactly one device (`take`, `SET NX` on `qr:o:{sid}`);
- **consumed** by `send_auth_success` — one login per QR, no replay; a table code only once its seat landed;
- capped at `MAX_SESSIONS_PER_TABLET` (5) per screen, and **not** destroyed when the socket drops.

**The code is the presence proof («СК-24»).** A code is minted only to a kiosk on the LAN with a kiosk cookie, and it is spent (or, for a table code, taken) at a screen that is on its socket now — so it is the proof that the phone saw a screen in the hall. It is written on the device: `worker_sessions.proved_at` + `proved_station_code` (migration `f6a2c9e4b718`), stamped by `/auth/login` (`open_session(proved=True)`), by `/auth/check` with a code (`prove_device`), by the bind with a code, and at birth for a PIN or badge session at a kiosk (`station_pin.open_station_session`). The routes that ACT on the floor ask for it (`require_floor_proof`, «The factory-LAN policy» below).

A station therefore **must** keep redrawing its code: it asks every `TABLE_QR_REFRESH_MS` (30 s, handed to it as `refresh_ms`) against `TABLE_QR_TTL` 60 s. If you lengthen the refresh interval past the TTL, workers will scan dead codes (invariant 25, `tests/test_qr_code_life.py::test_invariant_25_the_redraw_stays_under_the_ttl`).

### A worker signs in from a known phone («СК-30», P-58, M2-21 F1)

A phone number and a live code used to be somebody: anybody standing at a screen, or holding a photo of one, who knew a colleague's number got that colleague's session. Now a code proves a phone stood at a screen, and `services/worker_devices.py` decides whether that phone is that person's.

**The cookie.** `worker_device` (`DEVICE_COOKIE_PARAMS`, `core/security.py`): 128 random bits, HttpOnly, Secure on the plant, SameSite=Lax, 400 days, given another 400 at each login. It says nothing by itself: `worker_devices.token_hash` is the sha256 of `<worker_id>:<cookie>`, so one handset that two people sign in on is two rows and neither's trust touches the other's. The hash is unique among the live rows only, so a refused or forgotten phone keeps its history and asks again on a new row.

**`POST /auth/login` branches** on what `worker_devices.admit` finds, after `resolve_login_worker` has passed the person through every old refusal, and before the code is spent:

| The phone | What happens |
|---|---|
| A trusted row | The login as before, row stamped: `{status:"success", ...}` |
| The person has no trusted phone at all | Trusted on first use (`trusted_by='first'`), no extra step, «Перший телефон прив'язано: …» in the journal |
| Anything else | No session, code unspent: `{status:"confirm_device", via, request_id, title, line}`, the `worker_device` cookie, and the question to the bound chat |

A number nobody holds, an archived person's included, is 404 «Сайт не знайшов цей номер. Перевірте цифри. Якщо все правильно - зверніться до бригадира або у відділ кадрів.» (`auth_service.NUMBER_NOT_FOUND`, «СК-55» E4), the same bytes for both. The code stays alive, so the phone keeps the sentence under the number field until the number is changed (`useWorkerAuth.numberRefusal`); it used to be a six-second toast. The management door's uniform «Невірний номер або пароль» is a different route and is untouched.

The waiting phone's `line` for the old-phone channel ends «Немає старого телефону? Підтвердити може бригадир зі свого екрана.» («СК-55» E5; the foreman's channel below is that road), and every state of `NewPhoneScreen` carries «Не входить - що робити?» to `/help`, in a new tab so the wait is not left (E9).

A management login (password + Telegram) never reaches this: `resolve_login_worker` refuses it first, it writes no row, and neither `station_gate` nor the kiosk routes changed.

**The request** is `dev:confirm:{request}` in Redis for 10 minutes (`CONFIRM_TTL`): the person, the row, the held code, the contact, the channel. A second scan from the same waiting phone reuses it with the fresh code and sends no second Telegram. A phone that opens a new one counts against `dev:flood:{worker}`, 10 per person per 10 minutes, and past that hears 429 «Забагато запитів на новий телефон — спробуйте за 10 хвилин». Redis down is 503 «Підтвердження нового телефону зараз недоступне — спробуйте за хвилину»: no way to ask means no session, not a session.

**Three channels vouch**, all through `answer_request`, whose `UPDATE … WHERE trusted_at IS NULL AND revoked_at IS NULL` lets one answer land:

1. **The bound chat.** `auth_bot.callback_device_request`, callback data `devc:{yes|rep|add|no}:{request}`. «Так, це я» trusts nothing: it opens «Замінити телефон» / «Додати другий» / «Ні», because a one-press yes would leave two phones by default. A press from any other chat is refused. No chat, or a chat the send failed to reach, and the request says `via:"device"` instead of naming a chat that stayed empty. Written as `trusted_by='telegram'`.
2. **The old phone.** `GET /auth/devices` carries the person's own waiting requests, `POST /auth/devices/requests/{id}` answers. Only from a session whose device is a trusted row of this person (`trusted_device_of`), so the phone under question cannot vouch for itself and neither can a cookie from before the list. **And only past probation** («СК-35», F2): under `belt_refuses` every answer, a «Ні» included, is 403 «Цей телефон довірений лише сьогодні — підтвердити інший можна через 2 години після входу або через керівника», beside that gate and not instead of it, and a session that cannot be found is refused too (`refuse_on_probation`). So that the screen does not offer buttons that fail, `GET /auth/devices` keeps the requests and says `can_answer: false` with `can_answer_at`, the moment the belt lifts. Written as `trusted_by='device'`; replacing from that very phone ends it, `ended_self` says so and the cookie goes.
3. **The chief.** `GET /admin/devices/phones` and `POST /admin/devices/phones/requests/{id}` behind `MANAGE_DEVICES`, rank and the stealth mask; the foreman's `GET /foreman/device-requests` and `POST /foreman/device-requests/{id}` behind `SUBMIT_REPORTS`, `reaches()`, rank and the mask. Out of reach and hidden answer as a dead id does, 404. Your own new phone is refused 403 on this channel. **So is the phone in your own hand** («СК-36», F5: a keeper scanned a code as a subordinate and said yes from the same browser): `token_hash(target.id, actor cookie) == row.token_hash` is 403 «Цей телефон у ваших руках — підтвердити його має сама людина або інший керівник», in `load_for_chief`, so both routes; a browser with no readable cookie is not the asking browser, because a password session never held one. Written as `trusted_by='chief:<id>'`. A phone so vouched for stays under the belt for 2 h (below), and the person's bound chat hears it after the commit: «Керівник {name} підтвердив ваш новий телефон: {label}, {place}…», plain text and no button, because the devices list is where a phone is forgotten; a chief hidden from that person (`is_masked_for`) is «Керівник» with no name, and a failed send does not fail the vouch. `trusted_word` says «керівником» in the list and the journal line names the chief.

**The residual, named** (card В-83; built per ★ a: the foreman's channel keeps the power, with the three guards, because the lost-phone and new-hire mornings need a responder in the hall): a foreman with a second handset and a live code can still open a subordinate's cabinet for one session — the journal names the vouch, the devices list and «Не з заводу» show the phone, and the belt keeps the account's credentials.

«Замінити телефон» is the default (one phone per person): every other live row is revoked and its sessions end by `jti` (`revoke_for_device`). «Додати другий» keeps them. «Ні» revokes the row, journals it and tells everybody subscribed to `new_phone_refused` (`MANAGE_DEVICES`, not switchable), except the chief who pressed it.

**A chat stands on a live trusted phone, or on nothing** («СК-35», F4: the intruder's chat outlived the phone that bound it and said «Так» for his next phone the morning after; «СК-39», P-68: the rule made whole). `workers.tg_bound_device_id` names the phone the chat stands on, its anchor. The ticket carries the device id, a rebind carries it through the old chat's «Так», and `_bind_chat` writes it. It is NULL for the password door, for every chat from before the column (no backfill) and for a chat the promotion undo bound back: a NULL anchor never goes with a phone and is never re-anchored, and the table below does not apply to it. A cabinet ticket that names no phone binds nothing, and neither does one whose phone has been forgotten since: `hold_live_phone` locks the row and the chat is told to mint a new link. The rule spans two tables, so no CHECK can say it: `test_every_revoke_of_a_phone_row_settles_the_chat` says every path that revokes a phone row runs the settlement, `answer_request` and `forget_device`; `_sweep_stale` and a refusal close only waiting rows, which nobody's chat ever stood on. It holds while `tg_chat_id` is set: a drop leaves the column filled, below.

| The anchor is revoked by | The chat |
|---|---|
| the chat's own «Замінити» (`telegram`, REPLACE) | stays, moved to the phone it just trusted; journal «Telegram тепер за телефоном: {where}» |
| the anchor's own «Замінити» from its cabinet (`device`, the acting device is the anchor, REPLACE) | stays, moved to the new phone: the person chose it from the phone the chat stands on |
| the chat's or the anchor's «Додати другий» | nothing: the anchor lives. Over a dead anchor from before this fix the chat's own moves it to the phone just trusted |
| the anchor's own «Забути цей телефон» (`ended_self`) | **dropped** and remembered; told «Ви забули телефон {where} — Telegram відв'язано разом із ним. Підключити знову: «Мій профіль» → «Підключити Telegram» з телефону, якому система довіряє.» |
| another phone of the person (`device`, the acting device not the anchor), a foreman's or a keeper's REPLACE (`chief:<id>`), a chief's «Забути пристрій» | **dropped** and remembered; told `chat_gone_with_phone`, or inside `phone_vouched_by_chief` when a chief's answer dropped it |
| a dead anchor from before this fix (the row revoked earlier, the chat still bound), on any drop row above | dropped. No such row exists on the plant: «СК-35» was never deployed |

The self-forget's cost, chosen: a person who wipes their own phone links Telegram again from the next phone, after its 2 h belt when that phone is a first use; the same chat re-binds with no question. The alternative was a chat kept on a phoneless anchor until a chief's revoke, which leaves an intruder's chat with the say and the person's notifications for as long as nobody clears it.

`_settle_chat` does it, in the answer's own transaction: the device rows are flushed first and the worker locked second, the order `_bind_chat` takes them in, so a bind racing a forget is either seen by the forget or sees a revoked phone (`tests/test_concurrency.py`). The journal says «Telegram відв'язано разом із телефоном: {where}». The column stays filled while the chat is empty, and no other clear leaves it so (`test_every_clear_of_a_chat_empties_the_phone_it_remembers`): that pair is what `telegram_lost_with_phone` reads, and the cabinet says «Telegram відв'язано разом із телефоном — підключіть знову» on its first screen and in «Мій профіль» until the person binds again. A one-shot flag would be lost to the next refetch. The dropped chat hears it once, in its last message: when a chief's answer dropped it, inside `phone_vouched_by_chief`, otherwise `chat_gone_with_phone`, because when the phone doing the replacing is not the person's this is the only alarm they get. The vouch notice keeps its addressee: the dropped chat as the last thing it hears, else the chat that stays, which the rule makes the person's live-anchored chat or a password-door chat, never a phoneless intruder's.

**A dropped chat is remembered** (F1). `_settle_chat` calls `telegram_binding.remember_previous_chat` for 7 days, the promotion's memory, so `auth_bot._chat_with_the_say` keeps naming that chat: the next cabinet link from any phone asks it «Хтось прив'язує ваш акаунт до іншого Telegram. Дозволити?», and the same chat re-binds without a question. A stolen second phone, a 2 h old first use or a foreman's rebound chat can end the chat but cannot replace it. The dropped chat answers no device request, because `answer_from_chat` checks `tg_chat_id`, so the «Ні» it keeps is the rebind's alone. It runs before the commit, the order `clear_telegram_binding` uses for its forget, and a Redis failure there fails the whole answer with 503 «Зараз не вдалося відв'язати Telegram разом із телефоном — спробуйте за хвилину»: a drop without its memory is the regression this closes. The cost: an intruder's dropped chat holds the person's rebind for 7 days, and `clear_telegram_binding` (MANAGE_SYSTEM, rank 5, never your own) is the repair, which already forgets the previous chat. The drop cannot revive a promotion's «Це не я»: `undo_promotion_password` needs the undo token of a chat the promotion cleared, and that chat, once re-bound at the password door, has a NULL anchor and is never dropped by a phone.

**Every drop by a chief's hand is said to the keepers** (F3; В-83 keeps the foreman's power, no route gained or lost a gate). A foreman's or a keeper's REPLACE and a keeper's «Забути пристрій» write a «Безпека» line in the plant's journal in the same transaction and, after the commit, reach `security_admin_change` through `power_watch.announce`: «{chief} відв'язав Telegram «{name}» (№{code}) разом із телефоном {where}», the road the keeper's clear takes. A drop by the person's own other phone is told to the dropped chat only: that chat is the person.

**The residual, named.** «Додати другий» by a chief or by another phone over a dead anchor changes nothing: the chat stays on the dead row until the next REPLACE, forget or keeper's clear. It needs a chat bound before this fix, and none exists on the plant.

`GET /auth/devices` marks the anchor (`binds_telegram`, a yes only while the chat is there), so the cabinet warns before a press that takes the chat; `DELETE /auth/devices/{id}` and `POST /auth/devices/requests/{id}` answer `chat_gone`. From the anchor itself a replace moves the chat, so no warning is shown there.

**The poll.** `GET /auth/device-status/{request_id}` is public, because the phone has no session yet; the phone's own `worker_device` cookie is the gate, so an id alone completes nothing and anything but that phone hears what a dead id hears. Counted per request (240 per 10 minutes, the plant is one address behind its NAT) and per address (3000). `pending` also claims the held code, so waiting does not cost a walk back while СК-31's absolute cap still holds. On a yes the login completes in that same answer, with the seat for a table's code; a second poll is `expired`. A code that died on the way answers `{status:"expired", detail:"Відскануйте код ще раз", trusted:true}`, and the next scan logs in at once. The code is not reserved while the phone waits, so a table code somebody else took ends the same way.

**The morning race.** The accepted residual: somebody signs in as X before X does and becomes the first phone. It is visible in X's journal, and X's first confirmation forgets that phone and ends its sessions. For its first 2 h that phone vouches for nobody and binds no chat, so the race gains one session; past that, a chat it bound goes with it whoever ends it, and stays asked about on the next binding for 7 days, so X links their own Telegram only after that chat's «Так», its expiry or a keeper's clear. Two logins racing for the first row are settled by `uq_worker_devices_one_first`: the loser is a request, not a second first phone. A waiting phone whose person has no trusted phone left is promoted to first on its next login. Waiting rows older than the request window are closed as «Запит застарів» by the person's next request.

**The bot link asks for a known phone.** `POST /auth/profile/telegram-link` («СК-32») also needs a trusted phone (`device_may_bind_telegram` → `trusted_device_of`), 403 «Це можна зробити лише зі знайомого телефону» otherwise: a chat bound from a phone nobody vouched for would hand the bound-chat confirmation to whoever holds it. A first use counts once it is 2 h old, and a chief's word on the same terms («СК-35», «СК-36»); before that the route says 403 «Цей телефон довірений лише сьогодні — підключити Telegram можна через 2 години після входу», and the cabinet shows that sentence under «Підключити Telegram». A session from before the deploy waits for its next login, 12 h at most.

**The list.** `GET /auth/devices` and `DELETE /auth/devices/{id}` for the person (only from a known phone), `GET /admin/devices/phones` and `DELETE /admin/devices/phones/{id}` for the chief. «Забути пристрій» revokes the row and ends its sessions; a person who forgets their only phone is back at first use on the next scan.

**The screens** are in `docs/frontend.md` «A new phone on the screen».

**«Не з заводу» («СК-33», cards В-75, В-78, 02.11.2026).** `GET /admin/devices/not-from-plant` (`MANAGE_DEVICES`, the `devices_read` bucket) carries `GET /admin/devices/phones`' gates: a row the reader may not manage (`can_manage`) or may not read (`is_masked_for`) is dropped, not blanked. It lists the logins of 14 days a code proved (`proved_at` in the window, no `station_code`: a password login is never asked a position, a PIN or a badge is at its table) whose reading is a far point, «відмовлено» or «немає». Newest first, 300 rows drawn out of at most 5000 read. It answers a distance and never the coordinates: the chief reads «≈ 3,2 км», not somebody's address. The kind: `seat` when the proof came over 30 s after the session opened (a live cookie scanned a code), `first` / `new_device` on the first session of a phone trusted inside the window (`trusted_by`), `login` otherwise. Two limits to read it with: `worker_sessions` keeps the **latest** reading only (`record_geo`), so a far first login followed by a scan at the plant on the same cookie leaves this list, and only the journal line of «СК-25» keeps it; and with `PLANT_LAT` / `PLANT_LON` unset no point can be called far, so `plant_known: false` and the card says so and lists only the logins with no point. A person archived since stays on the list, marked «(в архіві)», where the phone list drops them: the login happened either way. The table reads as its `label_uk`, its code only when the table has since gone. The card stands outside the `/admin/devices` read, beside «Телефони людей», so a failure of that read does not take it away; a refetch that fails keeps the rows it had.

**The position rides `X-Geo` («СК-33», В-75).** `GET /auth/check` reads `X-Geo: lat,lon,acc,state` (`48.493500,35.046200,40,ok`, `,,,denied`; `geo_signal.from_header`, a value over 64 characters or of any other shape is no reading and no refusal). The reason is the access logs: nginx's stock `main` format and uvicorn's both write the request line with its query and no header, which was checked by sending both through `Frontend/nginx.conf` to a uvicorn: the query's coordinates landed in both logs, the header's in neither. The four `geo_*` query parameters remain for the tabs left open across the deploy and **go in the next deploy**. `POST /auth/login` and `/production/bind` keep the `geo` body field: no log writes a body. `X-Geo` joined `allow_headers` in `main.py`, or a dev stack's preflight would refuse every check with a position. **Sentry is the other way out of the plant:** the installed SDK (2.66.1) attaches the request's headers and query to an error event and to a transaction alike, and `send_default_pii=False` does not filter a custom header, so `core/observability._scrub` cuts `x-geo` and every `geo_*` parameter from `query_string` and `url`, and is wired as `before_send_transaction` too. The `geo_*` cut goes with the fallback; the `x-geo` cut stays. `_scrub` is still a list of what to cut, not of what may leave.

**The position stays a flag, never a gate** (В-63): a confirmed login from home is a login. `tests/test_worker_devices.py`.

**A merge erases the duplicate's ways to sign in, never moves them** («ДЛ-1c», card В-131, P-159 amendment 2 E1). Until 28.11.2026 `worker_merge._fill_card_gaps` handed the duplicate's `password_hash` and Telegram chat to a kept card that had none, and moved its phones and badges the same way: a duplicate made with somebody's own password and chat, merged into a real card without them, signed that somebody in as the kept card. A moved phone row was a defect in the honest case too: its `token_hash` is sha256(`<duplicate's id>:<cookie>`), so it never matched again on the kept card and took the first-use slot (`uq_worker_devices_one_first`) — the person's next login from the very same handset was «a new phone». Now a merge moves facts about a person and nothing that proves who is at the keyboard: the duplicate's password, legacy PIN, table PIN, home password, chat with its anchor and stamp, the first-password window, every row of `worker_sessions`, `home_sessions`, `worker_devices` and `worker_badges` go with the card (`MERGE_RULES` DROP; `CARD_FATES` names the fate of every column of `workers`, `tests/test_worker_merge_rules.py` refuses a column without one and a SECRET filled as a gap). Phone and e-mail still fill a gap: an identifier, not a secret, and the preview says what it means — «Телефон {number} перейде на картку № {kept}: за цим номером людина входитиме з телефона. Перевірте, що це її номер.» The floor login matches e-mail as well (`auth_service._find_by_contact`), so an e-mail says the same: «Пошта {email} перейде на картку № {kept}: з цією адресою людина входитиме з телефона. Перевірте, що це її адреса.» So the kept card's next phone login is a first use when it had no trusted phone, its own badge is untouched, and the person needs the kept card's badge. The preview shows each card's «Вхід» as booleans and counts (`sign_in`: password, Telegram, trusted phones, the last seen moment — never a chat id, a hash or a cookie) and warns when only the duplicate signs in: «Увага: на картці-дублі № {dup} налаштовано вхід (…), а на картці № {kept}, що залишається, — ні. Якщо людина користується карткою № {dup}, залиште її.» The tombstone lists the duplicate's phones and badges by their plain fields (`plan.sign_in`, `plan.phones`, `plan.badges`, no hash), and the kept card's journal line ends «Вхід картки-дубля стерто: …». `tests/test_worker_merge_sign_in.py`. The screen draws that row in «Об’єднання карток» and offers «Залишити № {dup}» under the warning (`staff/MergeWorkersModal`, docs/frontend.md «The screens of duplicates»); the list of removed cards (`GET /admin/workers/removals`) passes on a removed card's name, number, phone and e-mail and nothing of `plan.sign_in` — the phone and the e-mail only to a viewer the ladder lets read them («ДЛ-2», «Who merges duplicate cards» below).

### Why a code outlives its socket

This is the shape the plant reported as «QR-код недійсний» on 19.08.2026, and every part of it was a separate bug:

- `get_valid_session` refused any session whose socket had left `active_connections`, and `disconnect()` deleted every session that socket owned. One Wi-Fi blink, one kiosk unlock, one **deploy** killed every code on every wall in the plant — while the codes stayed on the screens, looking perfectly good.
- Sessions were a dict in the process, so a restart forgot them all.
- `QR_SESSION_TTL` was 120 s against a 90 s redraw: a code could be 30 s from death the moment somebody scanned it.
- `claim_session` extended the window only while `not session.claimed`, so the 600 s started at the scan and never moved.

The fix has two halves that must stay separate. **State** is in Redis under `qr:s:{session_id}` (`{"t": screen_id, "c": claimed, "at": issued_at}` — the key is still `t`) with a per-screen index at `qr:t:{screen_id}`, so it survives a socket, a restart and a deploy. **The live socket** is in process memory as `screen_to_ws` / `ws_to_screen`, resolved at the moment of delivery — so a screen that dropped and came back three seconds later still receives the unlock for a code it drew ten minutes ago. `disconnect()` now removes only the socket entry, and only if that socket is still the current one (a reconnect that overtakes the old handler's `finally` must not erase its own fresh registration).

**The screen id comes from the kiosk cookie and is minted by the server** (`tid` in `create_kiosk_token`, read back by `kiosk_device_id`). It is never accepted from the client, because it is the *delivery address* for `auth_success`: an id a device could name for itself would let any phone on the LAN claim a station's name and take delivery of the unlock meant for it. Cookies minted before `tid` existed fall back to a hash of the cookie itself, so shipping this did not send anyone round the plant re-entering passwords. Since «СК-27» (31.10.2026) the cookie's `tid` is the device's identity for the bench time too: a station's queued scan is stored at its bench time only when the kiosk cookie it arrives with is the one that declared it and that the table saw before the silence (`docs/stations.md` «Declared from the same device the server knows»), and a stack with no kiosk password trusts no bench time at all. Since «СК-28» the cookie also carries `tbl`, the table it is bound to, read back by `core.security.kiosk_table` (signature, expiry and `typ` checked; None for an unbound or legacy cookie): the station's lock card sends its code with the password and the cookie is minted bound to that table (an unknown table is a 404 and no cookie), a page that sends none (a station with no table yet; the wall tablet, until «СК-9b» retired it) stays unbound, and the seated beat that delivers a move from «Пристрої» (or «Закріпити за столом») re-mints the cookie for the move's table with `create_kiosk_token(tid=kiosk_device_id(old), table=move_to)` — the identity string is kept, a legacy cookie's `legacy-<hash>` becoming its `tid` claim, so the QR sessions keyed by it survive. A bench time is believed only from a cookie bound to the scan's table (`docs/stations.md` «Declared from a device whose cookie the password-holder bound to this table»). Since «СК-29» every PC page beat also writes `kiosk_device_id` onto the page's line in Redis (`pc:<device_id>`, `kid`), and a move or «Закріпити» from «Пристрої» is addressed to that identity and taken only by a beat under it (`docs/stations.md` «The addressee»). The one case a cookie is re-minted with the identity it already had is a move from «Пристрої», bound to the new table: a PC page's beat since «СК-28», a table tablet's beat since «СК-38» (`docs/stations.md`).

**Redis going down degrades, it does not stop the plant.** Every store method falls back to an in-process dictionary — the old behaviour exactly, a restart forgets everything — and logs CRITICAL once when it first does. `test_the_plant_keeps_working_when_redis_is_down` pins that leg, including the per-screen cap: an open `/ws` during an outage must not be unbounded memory growth in the one process still standing.

### A code has an absolute life («СК-31», M2-21 F3, plan P-58, 02.11.2026)

`GET /auth/check` needs no cookie and, since «СК-24», no plant LAN, and every call reset the code's expiry. So one code opened within its minute could be polled from home for days and then spent on a colleague's phone number at `/auth/login`, or counted as `at_tablet` (now `at_screen`) at `/auth/identify`. Nothing capped its total life: `issued_at` was read only while the code was unclaimed, and the wall kiosk's code carried 0.0.

- **Every code dies at `issued_at` + its TTL + `QR_CLAIM_TTL`, whatever was polled:** a table code at 60 + 600 s = 11 min, a plain code at 300 + 600 s = 15 min. `get`, `claim`, `take` and `consume` all refuse past it (`QrSessionStore._stale`), so `/auth/check` answers `qr_valid: false`, `/auth/login` 401 «QR-код недійсний або застарів…», and `at_screen` is false. The in-process fallback holds the same cap.
- **The sliding window stays, inside the cap.** A first claim always comes within the TTL, so the person who scanned still has the whole 600 s to act: the 19.08 reason holds. Only the poll that would go past the cap is cut: the Redis expiry is `min(600, what is left)` (`_seconds_left`), so the key dies at the cap and not only the checks in front of it.
- **The owner key `qr:o:{sid}` expires with the code**, on the first take and on the owner's later touches; on the fallback leg the owner is forgotten with the code.
- **A superseded claimed table code is deleted.** A claimed table code leaves `qr:t:` so the redraw cannot evict it, which also took it out of the cap on how many codes one screen may hold alive. It now enters `qr:c:{screen_id}`, scored by `issued_at`: when `MAX_SESSIONS_PER_TABLET` newer codes have been claimed on that screen, the oldest is deleted with its owner key. A redraw alone supersedes nothing: only other phones' claims count, so the person typing a phone number keeps their code. An entry past its life is pruned first, so the dead claims of the day cannot evict somebody busy now.
- **A code with no `issued_at` is refused.** It is a kiosk code drawn before this deploy. Refused rather than capped from now: the deploy's socket drop makes every wall tablet draw a new one on reconnect (`useKioskSocket`), so the only person who notices is somebody mid-login at that moment, who scans again.
- **What it does not change.** The 240-per-code limit on `/auth/check` stays. A claimed plain code stays in `qr:t:`, so a screen that keeps redrawing evicts it after five newer codes, as it always did; 15 min is its ceiling, not a promise, and no socket draws a plain code since «СК-9b». Invariant 25 is untouched: the cap only ever adds to the TTL.

`tests/test_qr_code_life.py`.

### No self-registration from a phone

`POST /auth/register` and `auth_service.process_registration` are **gone**, along with the phone's «Новий співробітник» form. Do not bring either back.

It was the one caller that spent a QR code without signing anybody in, and it broke in the most ordinary case there is: a phone with a live cookie opens the QR link, `/auth/check` unlocks the tablet and burns the code, and the registration button still on screen then answers «QR-код недійсний». That is exactly the owner's report.

It was also redundant, and its «smart merge» — match a foreman's contactless draft row by case-insensitive full name — was a standing target: it once took over a manager's account outright (`tests/test_qr_login_roles.py` remembers why). A new hire is entered by whoever is standing next to them, in «Штат» or the foreman's panel, through `admin_service.create_worker_manually`, where the payroll number is assigned by the system and `REGISTER_WORKERS` says who may do it.

**The one thing that went with it**: a person a foreman entered with no phone number now has nothing to be recognised by at the QR door. Fill the number in from «Штат» (`RosterPanel` edits it). One field, instead of a name-matching heuristic that could be aimed at somebody else's row.

### The phone must be able to get back in without a QR

A worker's 12-hour session expires roughly daily, and the phone's way back in
used to be a dead end. `useSessionQuery` was gated on `enabled: Boolean(sessionId)`,
so `GET /auth/check` was asked **only** when the address carried `?session=` —
and the PWA's `start_url` is `/`, as is every bookmark and history entry. The
result, reported from the shop on 19.08.2026 by people who had been registered
for months: a login form that answered every submit with «відскануйте QR-код»
(the empty session id fails `require_qr_session`), while the store still drew a
cabinet from a session that had died hours earlier.

Three rules follow, and breaking any one of them rebuilds the loop:

- **`/auth/check` runs with or without a session id.** The route answers from
  the cookie alone; that answer is what identifies a returning phone and what
  clears the store when the cookie is gone. It is also the single check that
  catches a demoted manager (`token_version`), which used to need a second
  query of its own.
- **No session id, the same form.** `MobileAuth` no longer draws «Потрібен
  QR-код»: everybody who is not signed in gets one field (`UnifiedLogin`), and
  `/auth/identify` decides. A worker without a code lands on «Потрібен код з
  екрана стола», which says where the code is and, since «СК-55» (E9), carries
  «Не входить - що робити?» to `/help`; management goes on to the password.
- **A refused session id is struck out of the URL** (`history.replaceState`),
  because a reload is the obvious thing to try next and would otherwise send
  the same dead id for ever.

`require_qr_session()` distinguishes the two cases so the message can name the
right action: `QR_MISSING_DETAIL` when nothing was sent, `QR_REQUIRED_DETAIL`
when the code is stale. Both are 401, both still behind the LAN check.

**A failure of `/auth/check` is never about the QR code**, and the error screen
must not say it is. A dead session id is simply not honoured there; the answer
is still 200. So «QR-код застарів» — which the screen showed for every failure —
was wrong every single time it appeared: what had actually broken was the
Wi-Fi, a backend restarting mid-deploy, or a 429. `describeSessionFailure`
(`useWorkerAuth.ts`) names the real cause and the screen retries **in place**
via `refetch`, never by reloading `/`: a reload throws away the scanned
`?session=`, so the network coming back would still cost a fresh scan.

## Management — password + real Telegram 2FA

`api/routers/foreman.py` → `services/foreman_service.py`. `POST /request-auth` checks code + password against the door's budget (`core/door_budget.py`, «One refusal, and a budget per address» below) and returns a **`poll_token`**. A *separate* `confirm_token` goes only to the Telegram DM. `/confirm-auth/{confirm_token}` approves; `POST /auth-status/{poll_token}` hands back the cookie and burns the session — a POST since 04.09.2026, because a request that spends a session and sets a login cookie is not something a GET should do (M2-19-3). The route answers GET as well for one release, so the wall tablets still running the previous bundle keep polling; that leg goes once they have taken the new one. Both tokens are single-use and expire after `AUTH_SESSION_TTL` (300 s). The burn is a single `GETDEL` (19.09.2026): the phone polls every two seconds without waiting for the previous answer, so two polls can hold one approved token at once, and a read followed by a delete let both of them mint a cookie and open a device row — one sign-in, two lines on the devices screen. `GETDEL` hands the value to exactly one caller; the other is told the session is spent, which its own first request had already made true.

**The two tokens must stay distinct**: when one value did both jobs, an attacker completed both 2FA steps from one machine.

**One refusal, and a budget per address (M2-21 F8, F11, 02.11.2026).** A wrong password answers 404 «Невірний номер або пароль», the same bytes as a number nobody holds, a plain worker's number or an archived account's (`tests/test_management_door.py` compares them). It used to answer 403 «Невірний PIN-код! Залишилось спроб: N», which read sequential payroll numbers out as a directory; the count now lives only in the log line `[AUTH] wrong password for … : n of 3`.

The counters are `fails:{subject}:{address}`, `lockout:{subject}:{address}` and `rate:{subject}:{address}`, the address from `client_ip()`. Three misses within fifteen minutes close the door for fifteen minutes **from that address only**; five attempts of any kind in thirty minutes do the same. A right password clears `fails` and `rate` for its address. **An address is what one person can actually hold (M2-21c, F7):** `door_budget.budget_address` keeps a v4 address whole and counts an IPv6 address by its /64, because one home router hands out 2^64 addresses. A v4 address carried in IPv6 (`::ffff:a.b.c.d`) is that v4 address, since all of them sit in one /64 and would otherwise share one budget, and text that is no address (`client_ip` can answer «unknown») keeps a budget of its own under that text, so being unreadable buys nothing. The log line keeps the full address. Until now all three were keyed by the account, so anybody sending junk with the director's number kept the director out, and the attempt counter refused a right password before it was checked; that is why `rate:` took the address too, not only the lockout.

A number that opens nothing has a budget as well (`number_subject`, a hash of the text typed) and burns bcrypt's time (`burn_verification_time`), as does a legacy `pin_code` miss, so the road to the spent budget reads alike, in words and on a stopwatch, whoever the number belongs to. The two answers before the budget stay, as the two paragraphs below say: «Пароля ще немає…» and «Telegram не прив'язано!» reach only somebody who already knows a management number.

**A lock says when it ends, and a try inside it costs nothing («СК-51», P-187 wave 1a, 09.12.2026).** The subject is what was typed (`number_subject(typed.strip())`), read before the number is looked up, so a known account, an unknown number and an archived person share one road: the same status, the same bytes and the same hashing per try (`TestTheLockSaysWhenItEnds` in `tests/test_management_door.py` compares all three through the lock). `door_budget.door_closed` reads both locks and nothing else: a try inside one is neither looked up, nor checked, nor counted, and answers 429 with the minute the lock ends (now + `PTTL`, Kyiv time through `core/timeutils`, rounded **up**, so the person never comes back early into a refusal). The miss that closes the door answers that way at once, never «Невірний номер або пароль». The two sentences: «Вхід закрито до {t}: три невдалі спроби. Зачекайте до цього часу — зараз не спрацює навіть правильний пароль.» for three misses, «Забагато спроб входу. Спробуйте знову після {t} — до цього часу вхід не працює.» for five tries; when both stand, the later one is named. `count_attempt` counts only a try that is about to be checked and refuses a sixth that raced past `door_closed`. After the lookup the misses land on `account_subject(unique_code)`, the account's number as it would be typed; it differs from the typed subject only for a merged duplicate's number («ДЛ-1b»), which reads that lock too before anything is checked. On 09.12.2026 HR's password was reset, the third miss still said «Невірний номер або пароль», and every try after it, her right new password included, was checked, counted and answered «через 15 хвилин»: the wait restarted each time she looked. `test_the_09_12_incident_from_the_reset_to_the_sign_in` is that day, scripted. The keys moved from `lockout:{id}:{addr}` to `lockout:number:{hash}:{addr}`, so locks standing at the deploy were dropped (fifteen minutes at most). The residual: a merged number that resolves to nothing keeps a budget of its own, and «Пароля ще немає…» / «Telegram не прив'язано!» still tell a known account apart, as accepted above; they now come after the typed lock is read. The home door and the change-password route keep «Забагато невдалих спроб…» (`BUDGET_SPENT_DETAIL`); the change-password route charges `account_subject`, so its guesses still spend the login's budget from that address.

The owner's chat gets `send_tg_alert` when a door closes, at most once per fifteen minutes per account (`lockout_alert:{id}`), and it says their own login still works. It goes through `send_detached`, not `BackgroundTasks`: FastAPI drops those when the route raises, so the alarm queued that way before a 403 had never once been sent, and an awaited send would have made the closing refusal slower for a real account than for a number nobody holds.

**A day's count that refuses nobody (M2-21c, F6).** `door_budget.count_wrong_password_today` counts every wrong password at the web door across addresses, the change-password route's included: `fails:day:{id}`, 24 h from the first miss, with the addresses as a HyperLogLog beside it (`fails:day:{id}:addresses`, the /64 rule above; at most 12 KB whatever a stranger rotates through, and no address is kept). Past 20 the account's own chat and every `MANAGE_SYSTEM` chat hear it once per 24 h (`fails:day:{id}:told`, a `SET NX`, so concurrent misses cannot warn twice), through `telegram_service.watch_the_day_of_wrong_passwords` and `management_chat_ids("login_alarm")`: hidden accounts included, as an alarm is. The owner reads «За добу N невірних паролів до вашого акаунта з M адрес; вхід працює, змініть пароль, якщо він простий.», with the words agreeing with the numbers. A keeper reads the same count with the account's name in place of «вашого», because the owner's sentence would read as the keeper's own account, and «людині варто змінити пароль». No password and no address reaches either message. A right password does not wipe the count, or an owner signing in every morning would wipe somebody's patient guessing, and `clear_door_counters` leaves it too: it stands between nobody and anything. A Redis or Telegram failure changes nothing in the answer. The count is awaited, so a real account's miss costs a few Redis round trips a number nobody holds does not; that sits under bcrypt's quarter of a second and the budget allows five samples per half hour.

What this costs, plainly: there is no account-wide ceiling at this door, and the day's count adds none, so somebody with many addresses still buys three guesses per address (per /64 on IPv6) per fifteen minutes. That residual is chosen, not missed: the F11 reasoning stands, an account-wide refusal is the stranger's lockout at a higher price. The owner and the keepers are warned, the per-address `auth_request` limit stands, and a right password still needs the Telegram press. People behind one address, or one /64 (the plant's own NAT, if split DNS ever fails), share a budget.

Every road that gives an account a new password calls `clear_door_counters(worker_id, unique_code)`, which walks all three kinds across every address, under the account's id and under `account_subject(unique_code)`. The bot's own pair went with its password dialog («СК-53»).

**On the e2e stack only, the confirm token goes to the backend's log instead of Telegram** (`E2E_2FA_TO_LOG`, `core/e2e_two_factor.py`, «CI-2»): the HTTP answer is unchanged, and the backend refuses to start with the switch beside `COOKIE_SECURE=true` or a bot token — `docs/testing.md` «The director signs in for real».

**The confirmation happens inside Telegram, not on a web page.** `send_tg_confirmation` ships two `callback_data` buttons — `tg2fa_ok_{confirm_token}` / `tg2fa_no_{confirm_token}` — handled by `callback_login_2fa` in `auth_bot.py`, which calls `confirm_session` / `deny_session` directly (they touch only Redis). Three things must not be broken:

- **Parse with `split("_", 2)`**. `secrets.token_urlsafe` emits `[A-Za-z0-9_-]`, so the token itself contains underscores; a bare `split("_")[2]` truncates it and every confirmation answers «запит не знайдено».
- **`callback_data` is capped at 64 bytes** and the token is 43, so the prefix budget is 21. Telegram rejects the whole message if you exceed it.
- **The bot container needs `REDIS_URL`** (`docker-compose.yml`, `bot` service). It reads the very keys the backend wrote; on the code default (`localhost`) it dials its own container and every press dies with a `ConnectionError`.

The bot additionally checks that the presser's chat is the account's `tg_chat_id` — the HTTP route can only trust the token's secrecy, but a forwarded message must approve nothing. `/foreman-confirm` and the `confirm-auth` / `deny-auth` routes stay as the fallback (messages in flight during a deploy, and a dead bot poller).

The warehouse's `confirm_tx_{id}` button checks its presser too since «Ж-4b» (23.10.2026): `callback_confirm_tx` resolves the person by `from_user`, and stamps a storekeeper's issue only for the person it was issued to and a foreman's own phone move only for a `MANAGE_WAREHOUSE` holder who is not its author. Everything else is refused «Це підтвердження не для вас» and logged as a `[BOT]` warning — `docs/warehouse.md`, «The foreman's phone».

This replaced a URL button, and the reason is worth keeping: Telegram **validates inline-button URLs** and answers `BUTTON_URL_INVALID` for a non-public host, so with `FRONTEND_URL` at its LAN fallback the whole login 502'd. Text fallbacks did not save it either — an `<a href>` to a private host is stripped, and the auto-linker on a bare IP URL stops at the port, so the visible link opened the site root. `callback_data` is never validated, so the login no longer depends on `FRONTEND_URL` at all.

**The Telegram send is awaited, not fire-and-forget**: `request-auth` answers 502 («Не вдалося надіслати повідомлення в Telegram…») and burns both Redis keys when Telegram refuses the message. The background version told the person to press a button in a chat that stayed empty — a deleted chat or a blocked bot produced an unexplained five-minute spinner. On a Telegram 403 the sender also unlinks `tg_chat_id`, so the next attempt says «Telegram не прив'язано!». `send_message` logs Telegram's response body, not just the status code — "chat not found" and "BUTTON_URL_INVALID" are different repairs.

### The site's button binds Telegram; the bot takes no password («СК-53», P-187.3, 11.12.2026)

**The door checks the password before it looks at the chat.** `process_auth_request`: the typed lock, the number, the one refusal for unknown / not management / archived, the account's lock, «Пароля ще немає», the attempt, bcrypt, and only then `tg_chat_id`. A wrong password of an account with no chat is the one refusal, byte for byte (`REFUSED_AT_THE_DOOR`); «Telegram не прив'язано!» is never said any more, because it told anybody with a management number which accounts had no second factor.

**Right password, no chat: the bind link.** `start_telegram_binding` mints `tg:bind:{ticket}` (`{worker_id, poll}`, 600 s, single use by `GETDEL`, `secrets.token_urlsafe(32)`) and a pending `auth_session:{poll}` that lives as long, marked `binding`. The answer is `{status: "bind_telegram", link, expires_at, poll}`, the link `https://t.me/prometeya_auth_Bot?start=bind_{ticket}` (48 characters of payload, inside Telegram's 64). `ForemanLogin` draws «Підключіть Telegram»: the link's QR on a computer, the button «Відкрити Telegram» on a coarse pointer, and the one line «У Telegram натисніть кнопку внизу («Start» або «Розпочати»). Бот надішле код із чотирьох цифр: введіть його тут, до {t}.». It polls `auth-status` with `poll`. On the e2e stack the link and the code are logged beside the token (`e2e_two_factor.deliver_bind_link`, `deliver_bind_code`, same `[E2E 2FA]` marker).

**The link binds nothing; the code typed on the site does** (P-197.1, D1, 11.12.2026). Until then the first chat to open the link was bound on the spot. A link is photographed over a shoulder, forwarded, or opened from a screen share, and that chat got the account's powers (`/shout`, `confirm_tx_`, device answers, its notifications) and, beside a watched password, the whole account; the only guard was a person reading a name the attacker picks. Now the ticket proves the password, and the code proves that the chat's holder sits at the browser that typed it: the proof travels from the chat to the screen, which only the person at the screen can carry.

**The bot on `/start bind_{ticket}`** (`auth_bot._redeem_bind_ticket`) spends the ticket first, then answers in this order:

- gone, spent, or its account no longer a password account with a password: `BIND_DEAD`, «Посилання вже не діє: воно живе 10 хвилин і спрацьовує один раз. Увійдіть на сайті ще раз - він дасть нове.»;
- the chat is bound to another account: `BIND_FOREIGN_CHAT`, «Цей Telegram уже підключено до іншого облікового запису. …»; a keeper moves it, the bot never does;
- the sign-in the ticket names is gone, not `pending`, no binding one or another account's: `BIND_DEAD` too;
- otherwise `bind_code.offer_bind_code`: four digits (`secrets.randbelow`), their HMAC keyed by the poll, the chat's id and name in `tg:bind_code:{poll}` for exactly the sign-in's remaining life, and the sign-in rewritten to `code_sent` with `XX KEEPTTL` (never extended, never revived). The chat reads «🔒 <b>Код для сайту: {code}</b>» / «Введіть його на сторінці входу, де ви щойно вводили пароль. Код діє до {HH:MM}.» / «Нікому не кажіть цей код. Якщо ви зараз не входите на сайт, нічого не робіть.». Nothing is bound and nothing is written.

The poll now answers `{status: "enter_code", telegram: "<name>", expires_at}`, and `ForemanLogin` draws «Введіть код із Telegram»: «Бот надіслав чотири цифри в Telegram {name}. Код діє до {t}.», one four-digit field (`inputMode="numeric"`, `autoComplete="one-time-code"`), «Підключити Telegram», and the muted «Вводьте тільки код зі свого Telegram. Код не прийшов? Почніть вхід ще раз: сайт дасть нове посилання.». The name on that screen is the chat that has the code: a stranger's name there is the stranger's link, and the person has nothing to type.

**`POST /foreman/bind-code` `{poll, code}`** (`bind_code.redeem_bind_code`, plain JSON, the door's own `RateLimit("auth_request")` bucket):

- an unknown or expired poll, or a poll that is no binding one: 404, the one expiry sentence the screen already says, «Час підтвердження минув. Спробуйте ще раз.»; nothing is counted, so a wrong poll tells nothing;
- every try is an atomic `INCR` on `tg:bind_tries:{poll}`, five in all; the compare is `hmac.compare_digest`. A miss is 400 «Код не збігається. Залишилось спроб: {n}.»; the fifth burns the sign-in, the code and the counter, 410 «Код введено неправильно п'ять разів. Почніть вхід ще раз.». The screen clears the field and stays on a 400, and goes back to the number on a 404, 409 or 410;
- the right code is spent by `GETDEL`; a twin post that loses it answers `accepted`, and a post after the code is spent answers the state it left (`approved`, `old_chat_asked`), so two right posts bind once;
- then, in order: the account is still a password account (else the expiry sentence); the chat became another account's meanwhile, 409 `BIND_FOREIGN_CHAT` and the sign-in ends; another chat has the say (the bound one, or one a new password or a promotion took off in the last week, `telegram_binding.previous_chat`): the sign-in moves to `old_chat_asked` first, then the backend sends that chat `REBIND_QUESTION_TEXT` with the «Так» of «A chat already bound is asked first» (`telegram_service.send_message`, `rebind_keyboard`), carrying the poll and the new chat's name, and the screen says «Код прийнято. Старий Telegram цього запису має підтвердити заміну: натисніть у ньому «Так». Немає до нього доступу - керівник зміни або директор відключить його.». Its «Так» binds and approves through the bot's existing `callback_allow_rebind`. If that chat cannot be reached the request is spent, the sign-in ends, and the screen says 409 «Старий Telegram цього запису не відповідає. Керівник зміни або директор відключить його, тоді почніть вхід ще раз.»;
- otherwise `telegram_binding.write_binding`, then `foreman_service.approve_bound_sign_in(poll, worker_id, name, from_status="code_sent")`, the same effect as «Підтвердити вхід», and the chat reads «✅ Telegram підключено до Prometheya. Вхід підтверджено.».

`/auth-status` then answers `{status: "approved", telegram: "<name>"}` with the cookie, and the site's next screen says «Підключено Telegram: {name}. Не ваш - скажіть керівнику зміни.» before «Продовжити». The name is `@username`, else the profile's first and last name.

**Every new binding of a password account is written three times**: the «Паролі» line of `AdminActionLog`, the person's journal («Підключено Telegram {name}»), and `power_watch.announce(db, None, "До запису {ПІБ} підключено Telegram {name}")` (no actor: the person's own chat did it). A worker's cabinet binding («СК-35») writes none of these, as before. The write is `telegram_binding.write_binding`, one function both processes import: the bot's `_bind_chat` (the cabinet's link, the old chat's «Так») holds the phone first and then calls it, and the site's code route calls it directly.

**Why the ticket is not the old hole.** A management chat was bound by no `lnk_` ticket because that ticket was minted from a phone number. The bind ticket is minted only after the bcrypt check, the same proof the typed dialog asked for; what moved is where the password is typed: a TLS form, not a chat's history. Since P-197.1 the ticket is no bearer token either: whoever opens the link gets four digits and nothing more, and the binding waits for those digits on the screen that typed the password. The announcement and the next screen's name stay as the second look. The docstring of `auth_bot._open_login_link` keeps this paragraph.

**`/start` with nothing after it** (`_greet`): an unbound chat hears «Вітаємо в Prometheya. Щоб підключити Telegram, увійдіть на сайті {url}: введіть свій номер і пароль, сайт дасть кнопку.»; a bound one hears whose it is. It opens no dialog: `user_states` holds only the appeal stage now, and the text router answers only that.

**Retired with the dialog:** the stages `id` and `pin`, `process_id_step`, `process_pin_step`, the bot's two budgets (`fails:chat:{id}` / `lockout:chat:{id}` and `fails:{id}` / `lockout:{id}`), the lock sentences of «СК-51» in the bot, the owner's «Вхід за паролем у боті заблоковано» and the keepers' `tell_the_keepers_of_a_closed_bot_door` (F15), the card's «Бот не приймає пароль до {t}», and the site's «Скопіюйте команду /start {номер}». The bot takes no password, so no chat can buy guesses.

**The confirmation reads the same for every role**: «🔒 Запит на вхід у Prometheya о {HH:MM}, {device}. Кнопка діє 5 хвилин. Якщо це не ви - натисніть «Це не я».» (`telegram_service.confirmation_text`, the device from `core.sessions.device_label_from`). The waiting screen says «Чекаємо на підтвердження в Telegram до {t}» from the answer's `expires_at`.

**The old chat keeps its say after a first password too.** `set_first_password` empties `tg_chat_id` as before and now remembers the chat (`telegram_binding.remember_previous_chat`, seven days), as the promotion does. The card's «Відключити Telegram» is drawn while a chat is bound or an old chat has its say, and the card's standing says `old_chat_holds_say`.


Passwords are **bcrypt** in `workers.password_hash` (`core/passwords.py`, shared with `auth_bot.py`). The legacy `pin_code` column (unsalted sha256, sometimes plaintext) is accepted exactly once per account and immediately rehashed to bcrypt with `pin_code` nulled — so the factory is not locked out on deploy day. Once `password_hash` is set, `pin_code` is never read again. Self-service change: `POST /foreman/change-pin`, which needs the current password — see «Changing your own password» below.

Note: `passlib` is **not** usable here — 1.7.4 raises `ValueError` against bcrypt 5.x. Call `bcrypt` directly via `core/passwords.py`.

### The first password, and the order the login checks things in

**The person chooses it themselves, at the login screen, and nobody hands it to them.** `POST /auth/set-first-password {ticket, password}` (`auth_service.set_first_password`) is the route; it needs no cookie, because the account it writes to has no way to get one yet.

This replaced temporary passwords on 28.08.2026, and the reason is worth keeping. The old route generated six digits, showed them to a director once, and left him to get them to the promoted person — read aloud across a shop floor, most often. The credential was therefore known to two people from the moment it existed, which is why it needed `must_change_password` and a whole forced-change screen to get rid of again. The owner's verdict: «это бред, ты поменял ему права и при входе на сайт у человека самого должна высвечиваться панель». Two errands and two screens collapsed into one form.

Promoting somebody into a `password_2fa_roles()` role used to answer 409 «Спочатку прив'яжіть Telegram працівника» — and linking Telegram means proving yourself to the bot **with a password**, which a shop-floor worker has never had. The advice could not be taken, and the plant could not appoint an HR manager at all (owner report, 19.08.2026). That 409 went in August; the second factor did not become optional, it moved to the door. The password has now followed it there.

What guards a route that writes a credential with no credential behind it:

- **the keeper's code («СК-32», F4; one road since «СК-54»).** The hour on its own let anybody who knew the phone number set the password and then bind their own chat at the bot. So every act that opens the hour answers six digits, shown once, which the keeper reads to the person; `/auth/set-first-password` requires them (`auth_service.spend_first_password_code`: a digest in Redis, `first_pw_code:{id}`, for as long as the hour, single-use). A mistyped code costs a retype and keeps the ticket; five wrong kill the code. One sentence covers missing, mistyped and dead. **The hour never opens without a code** (`admin_roles.open_hour_with_code`): the reset, a keeper's promotion and «Відкрити вікно для пароля» stamp and mint together;
- **the ticket.** `/auth/identify` mints it only for a contact matched to a real management account, it lives ten minutes in Redis, it is spent on use here (`spend_login_ticket` — see «Two consumers» above for why the foreman's door does not), and it never contains the payroll number;
- **the hour.** `workers.first_password_open_until`, stamped with the code by the keeper (rank 5 and up holding `manage_system`, `admin_roles.is_password_keeper`) in three acts: a reset, a promotion onto a `password_2fa_roles()` role, and «Відкрити вікно для пароля». Outside it this route answers its **own** Ukrainian 403 (`WINDOW_SHUT_REFUSAL`), not the shared four-state sentence below: a shut window is the one refusal here that the person reading it can do something about. Until 04.09.2026 there was no clock at all, and the state test below was as true six months after a promotion as on the morning of one. A promotion by somebody below the keeper (HR through `ASSIGN_ROLES`), a card created onto a password post, and the nightly pass open nothing; the card then names the keeper's step;
- **the state, exactly.** No `password_hash` *and* no `pin_code`, not archived, in `password_2fa_roles()`. An account that already has a password is refused 409 and sent to «Змінити пароль», which asks for the old one. All four refusals share one sentence — the ticket already names a row, so this is not the directory problem, it is that none of those states is something this screen can act on;
- **Telegram, cleared.** No cookie leaves the route. A chat bound before this credential existed is no second factor for it («СК-32», F4), so `tg_chat_id` is emptied, the old chat told and remembered for seven days («СК-53»); the person signs in with the new password and the door answers with the bind link. `get_current_user` refuses any `password_2fa_roles()` holder whose chat is unbound, so a first password alone opens nothing;
- **the journal and a Telegram message to every `MANAGE_SYSTEM` holder.** This is the one credential in the system nobody in management authorised, so they find out the moment it exists, and the message names the repair;
- **`clear_door_counters`: the lockout and both budgets, from every address.** People arrive here having already tried to sign in with a password they never had. A new password behind a fifteen-minute wall is not a repair.

**The risk this used to carry, and what is left.** For one hour after a promotion or a reset, somebody who knew the phone number could set the password before its owner did, and then bind their own chat, because the chat was empty and the bot asks only for the payroll number and that password. Since «СК-32» (02.11.2026) the hour needs the keeper's code, so what is left is the keeper reading it to the wrong person: the card says «Читайте код лише людині, яку впізнаєте: особисто або знайомим голосом.» under the digits. Management is still told immediately, with «Скинути пароль» one click away.

This paragraph used to end «the window is short by construction: it opens at the promotion and closes the first time the person signs in». **That sentence was never implemented** — nothing closed anything, and the account stood open until somebody used it. It is recorded here rather than quietly deleted because a documented control that does not exist is worse than an absent one: it is what stops the next reader from looking.

**One road for every password account («СК-54», plan P-187.4, card В-146 «a», 11.12.2026).** The order partner and the plant account take the same road: the keeper opens the hour, the card shows «Код для людини: 123 456», the keeper reads it, and the person types the number, the code and a new password on the site (`/auth/identify` answers `promoted` with a ticket, then `/auth/set-first-password`). What was given up, plainly:

- the switch «Вхід без QR-коду» («СК-48»): its card block, `PUT /admin/worker/{id}/entry-without-qr`, `services/entry_without_qr.py` and `auth_service.remote_first_password`. The column `workers.entry_without_qr` stays in the schema, unread (no migration); `tests/test_first_password_road.py` keeps it unread;
- the hall's door: «Відчинити вхід без пароля на 15 хвилин» (`_open_the_tablet`, `TABLET_DOOR_WINDOW`, `keeper_window_open`), the bound chat as a key at a table's screen (`screen_opens_for`, `promoted_at_screen`), and the hall branch of the first password. A table's code is a worker's door only: a password account with no password is refused there with `PROMOTED_BY_A_CODE` or `RESET_BY_A_CODE`, the same sentences its chat hears after a promotion or a reset;
- HR's partner hour: «Відкрити вікно для пароля» is the keeper's (`MANAGE_SYSTEM` on the route, then `is_password_keeper`, 403 `WINDOW_KEEPER_REFUSAL` «Вікно для пароля відкривають лише керівник зміни і директор»), because there is no hour without a code and the code is read by somebody who knows the person;
- a lost code is replaced at once (review F1, 11.12.2026): while a code is live (the standing's road `code_live`) the card's button reads «Дати новий код», and a press re-mints: a new hour, a new code, and the old one dies, because `issue_first_password_code` replaces the digest and clears the miss count, so exactly one code ever works. A 409 that made the person wait out the hour was the 09.12 trap again. Whether a code was live is read before the mint, and then the «Паролі» line, the person's journal and the keepers' `power_watch` line say «Дав новий код для пароля … (попередній скасовано)». The `worker_password` limiter is the only bound. In `code_dead` and `window_shut` the button stays «Відкрити вікно для пароля». The phone panel (`AdminDashboard`) holds a promotion's code in a `Modal` («Код для людини», «Діє до HH:MM») until the person presses «Закрити»; it was a 60-second toast.

**The uniform screen tells an office person the step (D1, D22).** `UnifiedLogin`'s «Потрібен код з екрана столу», the answer a worker, a stranger and a password account outside its hour share, gains one paragraph that is the same for every number: «Працюєте в офісі й входите за паролем? Перевірте номер. Якщо він правильний, пароля зараз немає: керівник зміни або директор відкриє вам вікно для нового пароля і прочитає код. Вхід з дому за паролем - лише для працівників цеху.» The home-door button stays on that screen: hiding it for a password number would tell the account kind apart and break the byte-identical answer, so the paragraph's last sentence says whom it is for. A number with a password never reaches this screen (it gets the password form). `promoted` with no ticket (an older server) lands here too, never on a silent form (D25, `UnifiedLogin.test.tsx`).

**Reopening it.** `POST /admin/worker/{id}/reopen-first-password`: never on yourself (400), the keeper only (403), the ladder (`assert_can_manage`), a password account only, 409 on an account that has a password («скиньте пароль») or a live code. It opens the hour, mints the code, writes «Відкрив вікно для пароля '{ПІБ}' (№{code}) на 1 год» to «Паролі» and the person's journal, tells the person's chat, tells the keepers through `power_watch.announce`, and answers `{open_until, code}`. It shares the reset's `worker_password` rate-limit bucket, because a loop against it is a machine handing out first-password windows on every management account whose number it knows.

**The binding link no longer comes back from `set_first_password`.** It used to: the answer carried a `telegram_ticket` and the screen spent it, so the person went password → Telegram → in. But the only thing that route knows about its caller is that they held a ticket minted for a phone number, and if that was not its owner then handing back the binding link gives the same stranger the second factor in the same breath as the first. The screen now sends them to the bot's front door, which asks for a payroll number — something the account's owner knows and a stranger does not — and the copy on `TELEGRAM_BIND` says so, so the question is not a surprise that reads as a broken link.

#### The two routes that touch somebody else's password

Both `MANAGE_SYSTEM`, both in `services/admin_roles.py`, and the difference between them is whether the person agreed:

- `POST /admin/worker/{id}/change-password {current_password, new_password}` — verified with `verify_and_upgrade_secret` against the **current** password, so the two of them are at one screen together. **No `token_version` bump**, deliberately: the person proved the password in front of a manager, which is consent rather than a seizure, and the account keeps its own devices. (Changing your *own* password does end them — different act, different reason; see below.) Refused on yourself (400 — your own cabinet is the place), on a peer or superior (`assert_can_manage`), and on a QR-only worker (409). **It is no oracle (M2-21 F10, 02.11.2026):** «the same password twice» and «too short» answer before the guess is looked at, because a right guess sent as its own new password used to be a silent 400. A wrong guess answers 403 «Поточний пароль невірний», spends the login's budget for this account from this address (three close both this route and the login there, 429), writes a journal line «Невдала спроба змінити пароль …» and sends the target «Невдала спроба змінити ваш пароль» with the name of whoever tried (`password_change_failed`). A completed change lifts the door counters.
- `POST /admin/worker/{id}/reset-password` - takes the password without knowing it, so **rank 6 only** («Директор», «Програміст»). The route is opened by `MANAGE_SYSTEM` and narrowed by `role_rank` in the service, for the same reason `REGISTER_WORKERS` works that way: the permission is editable data and the owner named two roles. It clears the hash and the legacy pin, sets `password_reset_required`, bumps `token_version`, `revoke_all`s, and lifts the lockout. The account lands back in exactly the state a promotion leaves it in. **Since «Х-2» (07.10.2026) the reset is rank ≥ 5 over a strictly lower target** - `has_supervisor_authority`, then the ladder - refused with «Скидати пароль можуть лише керівник зміни, директор і програміст - і лише людині нижчого рівня». Since «СК-52» (11.12.2026, D3) every account with no password and no PIN, whatever its chat and its bundle, has nothing to reset and is refused 409 `NOTHING_TO_RESET` («Пароля немає - скидати нічого. Відкрийте вікно для пароля.»): a bound chat used to let the reset through, and it ended every session and took nothing. **Since «СК-54» the same press opens the hour and answers the code** (`{"data": {open_until, code}}`, once); the confirm says «Після скидання картка покаже код: прочитайте його людині, і вона придумає новий пароль на сайті.» for everybody, and the person's chat hears `RESET_BY_A_CODE`. The reset writes «Пароль скинуто» in the person's journal.

**`password_reset_required` exists because those two empty states are identical in the columns.** No hash, no pin, either way — and the login screen owes them different sentences: «Вас підвищено, придумайте пароль» and «Пароль скинуто керівництвом». `/auth/identify` returns the flag as `password_reset`; `set_first_password` clears it.

**`process_auth_request` answers the missing password, and then the password itself, BEFORE it checks `tg_chat_id`, and the order is the whole fix.** The person used to be sent to the binding screen first, and the bot then asked for a password they did not have: three guesses, fifteen-minute lockout, on an account whose owner had done nothing wrong. Nothing is counted against them here: an account with no password cannot have got one wrong. Yes, «Пароля ще немає» tells «management account awaiting a password» apart from everything else; the answer only reaches somebody who already knows a management payroll number, and the repair is the person's own to ask for. A missing chat is no longer an answer of its own («СК-53»): only the right password learns it, as the bind link.

**Changing your own password — `POST /foreman/change-pin`, and since «Р-10» it has a door** (the owner, 20.09.2026, item #15). The route has existed since 28.08.2026 and exactly one screen reached it: the forced-change curtain the flag below raises. Somebody who simply wanted to replace their own password — typed in front of a colleague, or on a phone that went missing — had to ask a director to change it for them, which is the one outcome the whole 28.08 redesign was about avoiding: a credential known to two people. The card is «Мій профіль» → «Налаштування» → «Пароль для входу», and it calls the same route rather than a second one, with the rules of what that route accepts shared between the two forms (`features/profile/passwordRules.ts`) so they cannot drift apart. Whether the card is drawn at all comes from the server: `own_profile` ships `password_login` (`system_role in password_2fa_roles()`, the route's own gate, said once) because «Мій профіль» is mounted in the worker cabinet too, and a QR-only worker must not be offered a form that answers «Пароль мають лише облікові записи керівництва».

Two things the route now does that it did not while only a curtain used it. **It ends every other device** — `revoke_others` for the rows, so «Пристрої» says what happened, plus the `token_version` bump, which is the only thing that reaches a cookie minted before that list existed; a password is usually replaced because somebody might know the old one, and four phones left signed in on it answer nothing. The device asking is kept and re-minted in the same response, for the reason `POST /auth/sessions/others` states about the same pair: changing a password must never sign somebody out of the screen they changed it on. **And it writes a «Паролі» line** under the person's own name, naming how many devices went — every other password act in the plant leaves one, and this one was silent, so the journal read as though passwords only ever moved by management's hand.

**Eight characters at the next set or change** («M2-20k», 03.10.2026). Every account that has a
password is a password + Telegram bundle, so a lost phone (which answers the second factor) plus a
four-character password was one guess from the account. The floor is `MIN_PASSWORD_LENGTH = 8` in
`core/passwords.py`, and `password_too_short` answers it with one sentence —
«Пароль має містити щонайменше 8 символів.» — at the three doors that set a password somebody chose: the first password
(read before the ticket is spent, so a retype costs no second trip through «Увійти»), the own change
above, and a manager's change of somebody else's. The request models keep only `min_length=1`, so the
refusal is that sentence and not a 422. **No forced reset:** the login path never reads the number, so
a shorter password already set keeps signing in until its holder changes it. The station PIN (4–6
digits, «З-5b») and the kiosk password keep their own rules — neither is a person's password.

**`must_change_password` and `PasswordChangeGate` stay** even though nothing sets them any more. Temporary passwords issued before 28.08.2026 are still out there on accounts that have not signed in since, and those people must still be made to replace them. `change_own_pin` clears the flag, as do both new routes; the column rides `/foreman/check-session`, which every panel reads on mount, so the frontend gate needs no route of its own.

**Requirement unchanged: no Telegram, no account.** `get_current_user` (`core/security.py`) 403s any `password_2fa_roles()` holder without `tg_chat_id`, and `process_auth_request` starts no login without one: past the right password it answers the bind link instead («СК-53»). `test_a_manager_without_telegram_is_refused_at_every_door` and `test_telegram_is_still_demanded_once_a_password_exists` fail if either ever softens. Since «Х-4» (08.10.2026) the refusal is `PromotionPendingError`: 403 `{code: "promotion_pending", step: "telegram", post, reset}`, on every route but the promotion screen's own, so a director who unlinked the bot lands on that screen at its second step instead of on a sentence.

The whole path, end to end — **two paths since «Х-4» (08.10.2026)**. A plant worker: the post changes → nothing signs out → the phone they are signed in on shows «Вас підвищено до «{post}»» → they invent a password on it → the bot link → they bind Telegram → the screen lands on the post's own page. The external partner, by the hour: assign the role → the person opens the site and types their **phone number** → `/auth/identify` says `promoted` and hands the browser a login ticket → they invent a password and confirm it → the answer carries a bot link that already knows who they are → they bind Telegram → they sign in with the password they chose. Nobody else ever knew it, and there is no forced-change screen at the end, because there is nothing to force out.

### The promotion that keeps the session («Х-4», 08.10.2026)

The owner, 07.10.2026: «по факту его должно тогда выкинуть с экрана, с аккаунта. Хотя лучше, чтобы
этого не было». Until that day a promotion into a password + Telegram post bumped `token_version` —
every cookie of the person died — and stamped the hour above, in which whoever knew the phone number
could set the password before its owner. Both are gone for a plant account.

- **A move ends sessions only when it takes something away** (`admin_roles.move_facts` →
  `MoveFacts.takes_away`): a lower rank, `long_session` turned off, or any right of the person's
  effective set lost — the dialog's default «wipe» of personal exceptions included. A gain, or a
  sideways move that loses nothing, keeps every cookie, and the next request reads the new bundle. A
  bundle the table does not know reads as taking away. A demotion signs out as it always did.
- **The pending state.** `core.security.promotion_step(user)` is `"password"` when a password +
  Telegram wearer has neither `password_hash` nor `pin_code`, `"telegram"` when `tg_chat_id` is
  empty, and `None` otherwise or outside those bundles. While it is set, `get_current_user` answers
  every route except `PROMOTION_PATHS` (the two promotion routes and the role notice) with
  `PromotionPendingError` — 403 with `{detail, code: "promotion_pending", step, post, reset}` at the
  top level of the body — so the person holds no right of the new post until both steps are done.
  Two refusals come first: a table session (a PIN or a badge at a station) is 401, because a password
  is never set on a shared screen; and at the password step the cookie is still the worker's, so it is
  honoured only from the plant network. A pending cookie is never adopted onto the device list or
  renewed into a management month. `/foreman/check-session` answers the same state inside its 200
  (`status: "error"`, `code: "promotion_pending"`, `step`, `post`, `reset`): the panel reads it before
  anything else, and a bound chat with no password would otherwise answer «success» there. `GET
  /auth/profile/promotion` answers `{status, step, post, reset}` for anybody.
- **Step 1 - the password, by the cookie and the keeper's code.** `POST /auth/profile/promotion/password {new_password, code}`
  (`RateLimit("promotion_password", 5, 600)` on the cookie's subject) refuses 403 «Ваш вхід — за
  QR-кодом, пароля у вас немає» outside the password bundles and 409 «Пароль уже є — увійдіть з ним»
  to somebody who has one, and keeps the eight-character floor of «M2-20k». Since «СК-54» (P-187.4,
  D20) it also wants the hour open (403 `PROMOTION_WINDOW_SHUT`) and the keeper's six digits (403
  `FIRST_WINDOW_CODE_REFUSAL`): the pending cookie was minted by the worker's credential and proves no
  more than a phone number. **Peek, send, spend** (review F2): `auth_service.first_password_code_matches`
  checks the code first and consumes nothing (a miss counts, five kill the code, one private helper
  shared with the spend so the two cannot drift); then the old chat's message goes out, and a refused
  send answers 502 «…спробуйте ще раз» with the code still live; `spend_first_password_code` runs right
  before `store_password`, and a false there (a re-mint, a second tab) drops the «Це не я» and refuses
  403 `FIRST_WINDOW_CODE_REFUSAL`. The screen says «Вас підвищено: тепер
  ви входите за паролем. Придумайте його тут. Код вам прочитає керівник зміни або директор.» It clears the
  hour, the reset flag and the temporary-password gate, writes «Паролі»: «Придумав пароль після
  підвищення до «{post}»», lifts the lockout, and tells every `MANAGE_SYSTEM` holder with a chat
  (`auth_service.tell_the_keepers_of_a_password`, the message the first-password route sends). Then
  the chat decides. **In both cases every other session ends, this one is re-minted for the post's
  own lifetime with its row extended, and the answer says `step: "telegram"`** («СК-32», F4):
  - **no chat yet** (the ordinary promotion) — nothing more;
  - **a chat already bound** (a reset, or a worker who linked the bot before) — the write clears
    `tg_chat_id`, because a binding made under the worker credential is no second factor for this one.
    The person binds through the bot's door with payroll number and the new password. Before the row is
    touched that chat is told, with a «Це не я» (`telegram_binding.open_undo`, a week); a message Telegram
    refuses answers 502 and saves nothing, so the person tries again. For the same week the cleared chat
    keeps its say (`tg:prev_chat:{id}`): the same chat binds with the password alone, a different one
    waits for that chat's «Так», since whoever stood at the screen may not have been the owner.
    **«Це не я» takes that password off** (`foreman_service.undo_promotion_password`, `tgundo_` in the
    bot): `password_hash` and `pin_code` emptied, `password_reset_required` set, the chat bound back, every
    session ended, «Паролі»: «Відхилив у Telegram пароль, придуманий на екрані підвищення», and the keepers
    told («Пароль відхилено»). The button lives only while its chat has the say («СК-37», F1): the undo
    refuses unless `previous_chat(id)` is that very chat, and nothing remembered reads as no say. So a
    keeper's clear, or any binding (`telegram_binding.write_binding`), ends every outstanding «Це не я», and the press answers
    «Запит застарів — нічого не змінилося.». The undo and the clear both lock the row, and the clear forgets
    the chat before it commits, so whichever comes second sees what the first did. Until «СК-32» this was a «Підтвердити вхід» step with `poll_token` that
    ended the session; the screen now has one second step whatever the path.
- **Step 2 — the bot.** The screen shows the bot link and polls `GET /auth/profile/promotion` every
  five seconds until `step` is null, then lands where check-session says.
- **No cookie at all** — a new phone, an expired worker cookie, a reset that ended every session.
  Since «СК-54» (P-187.4) the one road: the keeper opens the hour and reads the code, and the person
  sets the password on the site (`/auth/identify` answers `promoted` with a ticket). A table's screen
  is no door for a password account with no password: `process_login` refuses 403 `PROMOTED_BY_A_CODE`
  («Вас підвищено: тепер ви входите за паролем. Придумайте його на сайті: керівник зміни або директор
  відкриє вам вікно для пароля і прочитає код.») or, after a reset, `RESET_BY_A_CODE`, and the code is
  not spent. The bound chat and the keeper's fifteen minutes («Х-4b», `screen_opens_for`,
  `promoted_at_screen`) are gone. Outside the hour the number is a `worker`, field for field.
- **The screen** is `App/PromotionGate.tsx`, mounted once in `App.tsx` over every page but the
  stations: «Вас підвищено до «{post}»» (or «Пароль скинуто»), «Крок 1 з 2 — пароль», then «Крок 2
  з 2 — Telegram-бот», and «Вийти» on every step. `client.ts` hands it the 403
  (`announcePromotionPending`), `useManagementSession` hands it the check-session answer.
- **The residual risk, stated plainly** (rewritten 11.12.2026 for «СК-54»). The security review of
  08.10.2026 found the wall tablet's door as first built («Х-4») open to a takeover, and «Х-4b» narrowed
  it to a bound chat or a keeper's fifteen minutes. Both doors are gone: every first password now needs
  the six digits a keeper read out, on the site or on the promotion screen. What is left is the keeper
  reading the code to the wrong person, and a stranger with the code still cannot bind a chat without
  the payroll number. The device that was signed in as the worker is trusted to become the post once
  the code is typed on it.

`tests/test_promotion_pending.py`; frontend `App/PromotionGate.test.tsx`.

## «Вхід з дому» — a worker reads his own pay from home («СК-45», P-125, P-151 A1)

A second door, not a flag on the first. Everything above keeps a worker's
session tied to the plant — the table's code, the floor proof, the phone the
plant knows. A worker asked to see his pay and output from home; the design
gives him a separate door with its own cookie, its own session rows and its own
router of reads, so nothing the floor door guards becomes reachable from home.

**The cookie.** `home_code`: a JWT with `typ: "home"`, `sub`, `ver` (the
person's `token_version`), `sid` (a `home_sessions.jti`) and `exp`, signed with
`HMAC-SHA256(SECRET_KEY, "home-session-v1")` — a key derived from the house key
(`core/home_session.py`). `core.security.verify_token` refuses any token with
`typ: "home"` and the home verifier refuses anything without it, so neither door
reads the other's cookie even if a browser sent it under the wrong name (the
key differs as well). The verifier checks the signature, the key, `typ` and
that `exp` is present, but does not enforce `exp`: it is the row's
`expires_at`, and every caller that admits anybody reads the row, so the row
decides when the cookie ends and the person reads the sentence below. HttpOnly, `Secure` by `COOKIE_SECURE`, SameSite lax, and
`Path=/api/v1/home`: a browser never sends it to a route that acts. Only
`api/routers/home.py` depends on `get_home_user`, and that router only reads:
`check`, `profile`, `pay`, `production`, `production/days` and, since «ЗК-2»,
`requests`, each calling the cabinet's own service with the session's worker id
and dropping every field that names another person (`marked_by`,
`voided_by_name`, `found_by_name`, at any depth; `requests` also drops
`resolved_by_name` and carries a file COUNT, never a file). No instruction,
writing of a request, upload, attendance mark, badge, PIN, table, print, device
list or socket — «Звернення» are written at the plant (P-180 D3, the owner's
q1 «a» of 06.12.2026).

**Ninety days, fixed.** A home session lives `HOME_SESSION_DAYS = 90` from its
birth and is never renewed by use; at most `MAX_LIVE_HOME_SESSIONS = 3` live per
person and the oldest ends («Автоматично (забагато входів з дому)»). A session
that renews itself never ends on a computer somebody forgot; ninety days is a
quarter's pay slips without a weekly password. The end — `expires_at` passed,
asked of the row, so the day-90 cookie gets it too — reads «Вхід з дому діяв
90 днів — введіть пароль ще раз…»; every other end reads one sentence, «Вхід з
дому закінчився. Увійдіть ще раз.» — why the door shut is nothing a stranger
with a stale cookie needs.

**Five conditions, asked at every request** (`home_door_open`, D3), in order:
the plant's switch «Вхід з дому для працівників» on «Система»
(`auth_settings.home_login_enabled`, one row, off by default, `MANAGE_SYSTEM`,
journalled under «Доступ»); the account is not archived; no promotion is
pending (`promotion_step`), and then it is not a password post
(`password_2fa_roles()`); a home password is set; and the chat bound now is the chat the password was set from
(`home_password_chat_id`) **and** the password is no older than that binding
(`home_password_set_at >= workers.tg_bound_at`). `get_home_user` adds the cookie checks in D8's order:
the verifier → the worker → `ver` equals `token_version` → a live row of that
worker by `jti` → not past `expires_at` → the row is not older than
`home_password_set_at`. The promotion is asked before the bundle (P-154 A3):
`promotion_step` answers only inside `password_2fa_roles()`, so asked second it
could never be reached and a person promoted a moment ago read the management
sentence, which tells somebody with no password yet to use the ordinary login.
The order matters only to the two reads a signed-in person makes about their
own account — `GET` and `PUT /auth/profile/home-login`, through
`closed_sentence` and `home_login.bundle_refusal` — where `promotion` reads
«Спершу завершіть налаштування входу керівника: пароль і Telegram. Після цього
входитимете з дому звичайним входом керівника.» — worded for a manager who
unlinked the bot as well, whom `promotion_step` also answers — and `management` reads «Для
керівників вхід з дому — це звичайний вхід за паролем і Telegram». (Over HTTP
`get_current_user` answers `promotion_pending` in front of both routes while
the promotion waits, so the promotion screen is what the person actually sees;
the sentence is the service's answer behind it.) `/home/login` gives its one
refusal for every reason, in any order. Because all of it is asked per request, the seven
paths that empty or move `tg_chat_id` (forgetting the phone the chat stands on,
the keepers' clear, the first-password and promotion routes, a Telegram 403, a
neighbour binding the same chat, the promotion undo) need no hook: the next home
request finds the chat changed and the door shut. The explicit revokes in
`services/home_login.py` keep the phone's list truthful; they are not the lock.

**The same chat, bound again, is a new binding** (the security review of
16.11.2026). A private chat's id is the person's own Telegram id, so after a
lost phone — the keeper clears the chat, the worker binds his Telegram again —
`tg_chat_id` equals `home_password_chat_id` once more. Equality alone would
revive every session from before the clear for the rest of its 90 days, and
the old password with it. `workers.tg_bound_at` is stamped with `now_kyiv()`
wherever `tg_chat_id` becomes a chat: `telegram_binding.write_binding` (the
bot's `_bind_chat` and the site's bind code, P-197.1) when the chat
differs from the one the account holds (a re-bind to the same held chat is no
new binding), and `foreman_service.undo_promotion_password`. A binding newer
than the password reads as «changed chat»: every older session and the old
password are dead until a new password is set after it. NULL — a chat bound
before the column existed — passes. Nothing but habit would keep a third bind
site from forgetting the stamp, so `tests/test_chat_bind_stamp.py` holds it
over the AST: every write of a value other than None to `tg_chat_id` under
`Backend/` (outside `tests/` and `alembic/`) — an attribute assignment, a
`.values(...)` or constructor keyword, a dict key, a `setattr` — needs a write
to `tg_bound_at` in the same function. A clear (`= None`) needs none. It also
checks that the scan still sees today's two sites, and runs itself on a
synthetic snippet to prove that it fails.

**Setting it.** `PUT /auth/profile/home-login` from «Мій профіль», with the same
gates as the Telegram link: not a table session, the floor proof, not a password
post, a phone the plant knows (`trusted_device_of`), out of the belt
(«Цей телефон довірений лише сьогодні — увімкнути вхід з дому можна через 2 години після входу»),
then the switch, a bound chat (409), and the password rules — at least 8
characters, at most 72 bytes, not the person's phone, payroll number or name.
The old password is never asked: the floor proof and the known phone are the
credential. One clock value stamps `home_password_set_at` and the new row's
`created_at`; every older home session ends; the calling phone is signed in in
the same transaction (P-151 A1), with no press. The bound chat hears «Вхід з
дому увімкнено з телефону {label}. Цей телефон пам'ятає вхід 90 днів. Якщо це
були не ви — натисніть «Вимкнути».» with one button `homeoff_{token}`:
single-use, 24 h, honoured only from that chat; it clears the password and ends
every home session. `DELETE /auth/profile/home-login` switches it off;
`DELETE …/sessions/{id}` ends one. `/auth/identify` carries `home_login` (the
switch) on all three answers, so the login page knows whether to offer the door.

**The phone says the road («СК-50», P-185 L4, 06.12.2026).** The switch had been
on for a day and of 105 floor people 2 had a phone of their own bound, 1 a
Telegram and 0 a home password: nothing on the phone said the road existed. So
the cabinet's first screen («Сьогодні», `MobileAuth/components/HomeRoadCard.tsx`)
carries one card, «Зарплата й виробіток з дому — два кроки», with
«Підключити Telegram» and «Задати пароль для входу з дому»; a done step is
ticked, a step not done opens «Мій профіль» scrolled to its block (`focus`
on `MyProfileModal`). No route of its own: it reads `telegram_bound` and
`password_login` from `GET /auth/profile` and the home block's
`GET /auth/profile/home-login`, which carries two fields for it — `switch_on`
(the plant's switch, so the card does not compare sentences) and
`belt_lifts_at`, the moment a known phone under the 2 h belt may take both
steps (`belt_lifts_at` of `worker_devices`, as `GET /auth/devices` names it in
`can_answer_at`; null past the belt and on a phone the plant does not know).
While it runs the card says
«Можна буде о {гг:хх} — цей телефон щойно прив'язано». Not drawn while the switch is off (or a rolled-back server does not
name it), for a password post, on a table session (both reads are refused
there), and once both steps are done; «Не зараз» hides it on this phone for
this person (`localStorage`, `prometheya.homeRoad.notNow.{payroll number}`, a
refused storage hides it for the visit). The two blocks in «Мій профіль» stay
as they are; the belt and «СК-48» are unchanged (P-185 L2, L3).

**Signing in from home.** `POST /home/login` with the number and the password.
The door FAILS CLOSED: it pings Redis first and answers 503 «Вхід з дому тимчасово
недоступний» before reading any account, because `RateLimit` fails open and
the budget would too; a Redis failure later in the login (the counters, the
request record) or in `login-status` (the read or the `GETDEL`) answers the same
503, sends no prompt and mints no session. Every refusal — unknown number, wrong
password, switch off, archived, management, a pending promotion, no password, no
chat, changed chat, the same chat bound again, closed for the day —
answers the same 404 «Невірний номер або пароль», byte for byte, and every path
that verifies nothing burns bcrypt's time (`burn_verification_time`). The
budget is `core/door_budget.py` under `home:{id}` (or the number's subject for
an unknown one) with the address: 3 misses lock 15 min, 5 attempts per 30 min,
429 «Забагато невдалих спроб…». Ten misses in a day from any addresses close the
account until Kyiv midnight (`home:day:{id}`) and tell the chat once. A right
password sends one press to the bound chat — «Так, це я» / «Ні, це не я»
(`home_ok_` / `home_no_`), five minutes, at most six an hour per person on top
of the per-address limiter — and the browser polls
`POST /home/login-status/{poll_token}`; the poll is a `GETDEL`, so two polls
mint one cookie, and after it the poll re-reads the worker and refuses
(«expired») unless the password is the one the press was about — compared as an
instant, since the row may come back in another offset than the record was
written from — and the door is still open: a «Ні» on another prompt, a new
password, a lost or re-bound chat or the switch turned off between the press and
the poll wins over the press.

**Every right password is its own request, bound to its own browser** (the
security review of 16.11.2026, amending P-125 D6). The first build handed a
second right password the request already pending, so anybody who knew the
password and logged in while the worker was confirming his own login got the
same poll token, and the worker's «Так» admitted both: the password alone was
enough. Now each right password gets a fresh poll token, a fresh confirm token
and a prompt of its own, which names the request's Kyiv time to the second, so
two prompts in a row read as two attempts; a «Так» admits only the request it
was sent for. `POST /home/login` also sets `home_login_nonce` — random,
HttpOnly, SameSite=Strict, `Secure` by `COOKIE_SECURE`, `Path=/api/v1/home`,
five minutes — and the request record keeps only its SHA-256. The poll without
that cookie, or with another browser's, answers exactly what an unknown token
answers («expired»). Only `success` and `denied` clear the cookie (P-154 A1):
those two are reached only after the nonce matched the poll, so they prove the
cookie was that login's own. An «expired» answer proves nothing about it. A
stale tab, a record past its 300 s or another login's poll would otherwise
clear the one cookie a browser has. A newer login in the same browser would
then lose its nonce and read «expired» too. So an «expired» answer leaves the
cookie to its own five minutes. Nothing is weakened: a nonce is worthless
without its poll record, and the `GETDEL` that issues the session spends the
record, so the nonce cannot be replayed. A press from another chat, or by
another person inside the owner's chat, confirms nothing. «Ні» burns the
password and ends every home session. `POST /home/logout` ends this session
only. The e2e stack delivers the press to its log (`core/e2e_two_factor.py`);
no test reaches Telegram.

**The screens** (the frontend half). «Мій профіль» draws the block «Вхід з
дому» under «Підключити Telegram» (`features/profile/HomeLoginBlock.tsx`): the
server's `reason` instead of a button that would fail, one field and one button
that names its act, the live sessions with «Вийти», and after a PUT the server
took the A1 sentence with the date from its `expires_at`. The login page offers
«Увійти з дому за паролем» under the Telegram instruction only when `/auth/identify`
says `home_login` (`features/auth/HomeLoginDoor.tsx`); the wait screen polls
every 2 s, drops its token on «Скасувати» and on every final answer, and says
each refusal in the server's words with the password cleared and the number
kept. The home cabinet (`MobileAuth/components/HomeCabinet.tsx`) is asked only
when the floor session answered «no session» — the floor wins (D9) — and a dead
home cookie is cleared through `POST /home/logout` so the login page shows the
server's sentence once, the day-90 one included.

**What remains** (P-125 residuals). A phone left signed in at home is a pay slip
readable for up to 90 days by whoever holds it; «Вимкнути», the list of
sessions, a new password or the switch end it. Whether Safari keeps a
SameSite-lax cookie past its seven-day script-storage cap is only provable on a
real iPhone (the cookie is server-set and HttpOnly, which ITP is not meant to
cap). Tests: `tests/test_home_login.py`.

## «Вхід без QR-коду» (retired by «СК-54», 11.12.2026)

The switch («СК-48», P-179, 04.12.2026) let the keeper open the partner's road for a plant account on
a password post: an HR manager in another building has no screen to scan. «СК-54» (P-187.4, card
В-146 «a») made that road the only one for every password account, so the switch had nothing left to
decide and went, with its route, its service and every reader. The column `workers.entry_without_qr`
stays in the schema, unread, so no migration rides with the retirement (`docs/database.md`); a merge
still names its fate (`worker_merge.CARD_FATES`, `KEPT`). The road itself: «One road for every
password account» above.

## The card's standing («СК-52»)

On 09.12.2026 an HR account could not sign in for about two hours and her password was reset twice, because the card said nothing about her sign-in. Since «СК-52» (plan P-187.2, 11.12.2026) the «Права» payload (`GET /admin/worker/{id}/permissions`) carries `sign_in`: finished sentences for THIS reader, built in `services/sign_in_standing.py`. The card composes none. `null` for an account that does not sign in by a password: the test is `system_role in password_2fa_roles()`, the one the management door and `admin_roles._assert_password_account` use.

**Kinds**, tested in the door's order: `archived` («В архіві: вхід закрито.»), `no_password` (no hash and no PIN), `needs_telegram` (no `tg_chat_id`), `ready` («Може входити.»). `tests/test_sign_in_standing.py` asks the real door with the right and a wrong password for every kind and road: the card never says «Може входити.» for an account the door refuses, and never refuses one it lets through.

**Roads**, with `no_password` only, one set for every password account since «СК-54»: `code_live` (the hour is open, `first_password_open_until`, and `first_pw_code:{id}` exists), `code_dead` (the hour is open and the code is gone; `first_pw_code_fails:{id}` at five says the misses killed it, so the fifth miss deletes the code and leaves the count for its hour) or `window_shut`. The hall roads (`hall_own`, `hall_keeper`) went with the hall's door. Each road names one next step and whose it is; a reader who cannot make the keeper's step (below rank 5, or without `manage_system`) reads «Далі - керівник зміни або директор: …» with the same verb.

**Facts**, a row only when known: «Пароль: задано {date}» from `password_set_at` («Пароль: є» for a password older than the column), «Telegram: підключено {date}» from `tg_bound_at`, «Останній вхід: {date}» from the newest `worker_sessions.created_at`, «Невдалих спроб коду: {n} з 5». Dates read «10.12.2026 о 14:05», Kyiv time.

**Locks** are a line of their own and never change the kind: the site's latest `lockout:` and the latest `rate:` standing at its cap, from any address, under both subjects `clear_door_counters` walks (the id and `account_subject` of the number), and the bot's `lockout:{id}`; the minute from `door_budget.lock_clock`. Under them «Невдалих спроб за останню добу: {n}.» from `fails:day:{id}`. `reset_warning` is the reset confirm's first sentence: a password set less than 24 hours ago, or a person who has a password and only Telegram left.

**«Зняти блокування»**, `POST /admin/worker/{id}/lift-locks`: `MANAGE_SYSTEM` on the route, then rank 5 and up («Блокування знімає керівник зміни або директор.»), never yourself (400), the ladder, a password account (409), a live lock (409 «Блокування немає - знімати нічого.»), three lifts a day per person (`lifts:day:{id}`, 24 hours, charged only by a lift that happened, its increment and expiry one atomic step, `door_budget.count_a_lift`). The cap, because every lift hands a guesser three more tries per address: three bound a day at twelve. Then `clear_door_counters`, the «Паролі» line and the person's journal «Блокування входу знято» in one commit; after it the bound chat is told who lifted it and the keepers hear through `power_watch`. A message that fails never fails the lift. The answer is the fresh `sign_in`. `lift.refusal` in the payload is the reason THIS reader cannot press, so the button is drawn disabled with it.

**The password's date.** `core.passwords.store_password` hashes, clears the legacy pin and stamps `workers.password_set_at`; `drop_password` takes all three. Every writer goes through them: the first password by the code, the promotion screen, the own cabinet, a manager's change, the reset and «Це не я». The legacy rehash inside `verify_and_upgrade_secret` assigns the hash directly and leaves the date: the password is the same. `tests/test_password_stamp.py` refuses any other write of a worker's `password_hash`. The person's journal says each step: «Людина задала пароль», «Людина змінила пароль», «Пароль скинуто», «Пароль скасовано: людина натиснула «Це не я»». Schema: `docs/database.md` «A password's date».

## Rate limiting

`Depends(RateLimit(bucket, limit, window))` from `core/ratelimit.py` on every auth route, Redis-backed and per-IP, fail-open if Redis is down. `X-Forwarded-For` is read **rightmost-first** and only when the peer is in `TRUSTED_PROXY_CIDRS`. Any limit is overridable via `RATE_LIMIT_<BUCKET>` / `RATE_LIMIT_<BUCKET>_WINDOW`.

**`/auth/check` is the exception, and the reason generalises.** The plant reaches the internet through one NAT hairpin, so for a route every phone polls, "one address" means "everybody at once" — the first 429 lands on people who did nothing, and this particular route is what keeps a scanned code alive, so what they lose is not a delayed request but their QR code. It therefore counts against the **session id** (`key_by=qr_session_subject`, ids are server-minted and unguessable, so nobody can hide behind a stranger's counter), with a second, much looser per-address dependency (`auth_check_ip`, 3000/10 min) stacked underneath to bound the key space.

**`/auth/login` and `/auth/identify` now follow it** (audit 26.08.2026, finding M-5). They were left on plain per-address counters — 30 and 20 per ten minutes — for a mechanical reason rather than a considered one: they carry the QR code in the **body**, and `qr_session_subject` reads the query string. Thirty logins in ten minutes is an ordinary shift change, so the plant could lock itself out of its own front door, and the person who trips it is never the person who filled it. `body_session_subject` in `api/routers/auth.py` is the body twin: it reads the cached body (Starlette caches it on the Request, so the endpoint's own parsing is not disturbed), keys on `qr:{session_id}`, and falls back to the address for `/identify` called with no code and for any body it cannot parse — a malformed body is the route's error to report, not a 500 from the limiter that runs before it. `auth_login_ip` (600/10 min) and `auth_identify_ip` (400/10 min) bound the key space underneath, exactly as `auth_check_ip` does.

**`/auth/device-status/{request_id}` («СК-30») counts per request** (240 per ten minutes, `key_by=_device_request_subject`), with a per-address ceiling of 3000 for invented ids. A new phone's requests have their own count, 10 per person per ten minutes, in `worker_devices.open_request`.

**The door from home («СК-45»)** has its own buckets: `home_login` 20 per ten minutes per address on `POST /home/login` (over `door_budget`'s per-account count, and the door refuses without Redis instead of failing open); `home_login_status` 240 per poll token over `home_login_status_ip` 3000 per address; `home_read` 240 per home session (`home-sid:<jti>`, the address for no cookie) on the five reads; `home_logout` 60 per address; on «Мій профіль» `home_login_state` 240 and `home_login_set` 5 per ten minutes per device (`cookie_session_subject`, shared by the PUT and both DELETEs); `home_login_switch` 30 per address on the switch of «Система».

`RateLimit.key_by` may now be `async def`; `__call__` awaits it if what it returns is awaitable. Use this pattern for any future route the whole shop floor hits; do not simply raise the address limit.

**`/auth/profile/tables` («П-10», 26.09.2026) counts per person from the start** (`key_by=cookie_worker_subject`, 240 per ten minutes). The cabinet's unbound «Стіл» tab polls it every 30 s, and under the hairpin a per-address bucket would be the whole plant's. It sits behind the BIND gate rather than `get_current_user` alone: the list is useful only where the bind is allowed, and who sits at which bench does not leave the plant. Its rows name an occupant by name and time only — no payroll number of somebody else's.

**`/auth/profile/table` followed it the same day (owner, 26.09.2026).** It had been on a plain per-address bucket since «М-5» (240 per ten minutes), and every open cabinet polls it every 30 s — twenty requests a person per ten minutes, so twelve cabinets behind the hairpin filled the plant's one bucket and the thirteenth person read a 429 on «Стіл». Same numbers, `key_by=cookie_worker_subject`. The other `/profile/*` reads stay per address: they are read when a tab opens or the page comes back into view, not on a timer.

**`RateLimit("workplace_view", 240, 600)`, per person («И-6j», «В-29», 24.10.2026)**, on the phone's single-table read `GET /production/workplace/{code}` (behind the BIND gate). Keyed by `cookie_worker_subject` through a call-time wrapper in the production router (`workplace_view_subject` — the auth router imports the production router, so a module-level import back would be a cycle). 240 per ten minutes is four times a foreman walking the hall; the 429 says «Забагато запитів до столів — зачекайте {seconds} с» (the seconds of `Retry-After`, «СК-51»). `RATE_LIMIT_WORKPLACE_VIEW` / `RATE_LIMIT_WORKPLACE_VIEW_WINDOW` override it. What the read names is in `docs/stations.md`, «Stealth on the hall screens».

**`RateLimit("check_session", 240, 600)`, per device («СК-46», the night smoke of 14.11.2026)**, on `GET /foreman/check-session`, keyed by `core.security.cookie_session_subject` (`sid:<jti>`, then `worker:<code>` for a cookie from before the device list), over `RateLimit("check_session_ip", 3000, 600)` per address. It had counted per address since the route got a limiter, and the plant reaches the server as one NAT address: every phone, tablet and office screen that polls its session shared 240 checks per ten minutes, and the 429 landed on whoever asked next. A request with no cookie, or a forged one, falls to the address in both buckets and learns nothing new — the route still refuses it before any database read. The two instances are module-level in the foreman router (`check_session_rate`, `check_session_ip_rate`) so a test can override one; `RATE_LIMIT_CHECK_SESSION` and `RATE_LIMIT_CHECK_SESSION_IP` (and their `_WINDOW`) tune them. Tests: `tests/test_check_session_rate.py`.

**`RateLimit("urlfetch", 30, 600)`, per client address («Ж-4d», 23.10.2026)**, on the two routes that make the server fetch a link a person typed: `POST /director/materials/fetch-info` and `POST /director/materials/{id}/photo-from-url` share the bucket (a material with its photo is two calls), declared as a parameter after `RequirePermission(MANAGE_WAREHOUSE)`, so a refused right spends none of it. The plant arrives as one address through the hairpin, so it is thirty per ten minutes for the whole plant — far above two or three storekeepers registering by hand, and the ceiling on what a stolen session could make the server fetch. Key it by person (`cookie_worker_subject`) if it ever bites. The guard itself: `docs/warehouse.md`, «Smart registration by URL».

### The socket has its own ceilings, and they are not Redis-backed

`RateLimit` guards HTTP routes. `/ws` had nothing: it accepted an unbounded number of connections, an unbounded number of frames on each, and — on uvicorn's default `--ws-max-size` — 16 MB per frame, all of it before a single cookie was read. Four numbers in `services/ws_manager.py` close that (M2-19-4, 04.09.2026), each overridable by an env var of the same name:

| | default | what it bounds |
|---|---|---|
| `WS_MAX_MESSAGE_BYTES` | 65536 | one frame; over it the socket closes with 1009 |
| `WS_MAX_MESSAGES_PER_MINUTE` | 240 | frames per connection per fixed minute; over it, 1008 |
| `WS_MAX_CONNECTIONS` | 500 | open sockets in the process |
| `WS_MAX_CONNECTIONS_PER_IP` | 40 | open sockets from one address |

Both connection caps are refused **before** `accept()` and with code 1013, not the LAN gate's 1008: that refusal is temporary and the client should come back, which is exactly what a station does by itself. A global cap alone would protect the process and not the plant — one machine on the LAN could spend the whole budget and leave the station screens unable to connect — so the per-address cap is the one that matters and the global one is the backstop.

**In-process integers, deliberately, where `core/ratelimit.py` uses Redis.** That limiter fails open when Redis is unreachable, which is right for an HTTP route and wrong here: a Redis outage must not be the moment these ceilings evaporate, and a fail-*closed* Redis limiter would be worse still — it would lock the plant's stations out of the socket that carries their QR codes. A plain integer answers correctly whatever Redis is doing. The frame counter is a per-connection local, so there is no shared dictionary to leak; a fixed window rather than a rolling one, since the worst it allows is two budgets across one boundary.

Every number is roughly twenty-five times a measured peak — a ceiling on absurdity, not a throttle anybody legitimate can feel. The peak was measured on the wall kiosk (`useKioskSocket.ts`, 04.09.2026): one `get_qr` per 90 s and one `pong` per 20 s server ping, so four frames a minute, maybe fifteen through a whole login-and-print; its largest frame was the print payload, a few hundred bytes; one socket per wall tablet, sixteen then, plus whatever dashboards were open. A station since «СК-9b» sends one `get_table_qr` per 30 s, its pongs and a few subscriptions, and its largest frame is a few dozen bytes — further below every ceiling, not nearer. The frame count is charged **before** the JSON parse, so a stream of malformed frames — the cheapest thing there is to send — costs what a real one costs.

uvicorn is started with `--ws-max-size 262144` in both `Backend/Dockerfile` and `docker-compose.yml`. It is set higher than `WS_MAX_MESSAGE_BYTES` on purpose: anything between the two is refused by the endpoint, where the reason reaches the log, rather than dropped inside the protocol layer. The application cap is what actually holds — it survives the process being started some other way, by a local `uvicorn --reload`, by the tests, or by a future gunicorn worker.

### The flood guard in nginx («M2-20j», 03.10.2026)

The limits above are per route and live in Redis; in front of them `nginx-ssl.conf`
now holds one coarse guard per address on `/api/` (the zone `api_per_address`,
30 requests a second, a burst of 300, refusal 429) — for the one thing the per-route
limits do not answer, a single source flooding every route at once. Only the 443
server has it: the plain-http LAN path is the plant's own and stays unguarded, and
`/ws` has its ceilings above.

**It ships in dry run** (`limit_req_dry_run on`): nginx writes «limiting requests,
dry run» to its error log for what it would refuse, and refuses nothing. Inside the
plant every phone arrives through the hairpin as the router's one WAN address (see
the netpolicy section below), so the guard must be sized above the whole floor's
busiest minute, and nobody has read that minute yet — 30 a second is a guess. To
read it, on the server, after a working week:

```bash
docker logs --since 168h prometheya_frontend 2>/dev/null \
  | awk '$7 ~ /^\/api\// {print $1, substr($4, 2, 17)}' | sort | uniq -c | sort -rn | head
```

Each line is an address and a minute; the top count divided by 60 is the busiest
second-average, and the dry-run warnings (`docker logs prometheya_frontend 2>&1 | grep
"dry run"`) say whether the guard would have refused anybody. Arm it when the top
line from the plant's address sits well below 30 × 60 and the warnings name no
address of the plant: delete the `limit_req_dry_run on;` line, and nothing else.
Split DNS («М-10») takes the floor off the hairpin; after it the rate can come down.

## The factory-LAN policy (netpolicy)

`core/netpolicy.py`. With svarog.net.ua on the internet, WHO may connect from
WHERE splits by what the caller is. **Since «СК-24» (P-10/P-11, the owner on
«В-63»: «мы хотим чтобы люди не были в нашей сети вообще») worker phones are
off the plant's network by design**, so the network stopped being the
worker's proof:

- **the kiosk side stays LAN-only, exactly as it was** — `station_gate`,
  `/auth/station-login`, `/auth/station-badge`, `/auth/kiosk-unlock`, the
  `/ws` kiosk actions (`get_table_qr`, `subscribe`), the
  print agent and `instructions.py`'s kiosk read; the kiosks are wired to the
  LAN, and a code minted there is what proves a phone stood at one;
- **a worker's cookie reads its own cabinet from anywhere** for its 12 h:
  `get_current_user` no longer refuses worker roles off the LAN, and
  `/auth/login` and `/auth/check` lost `require_factory_lan`. A worker reading
  his own pay and output from home is a feature, not a leak. A new phone gets no
  session until somebody vouches for it («СК-30»), and
  `GET /auth/device-status/{request_id}`, its poll, is open for the same reason
  the login is;
- **what ACTS on the floor asks a fresh table code instead** —
  `core.security.require_floor_proof`: the device's `proved_at` within the
  current station day (from 06:00 Kyiv, `STATION_DAY_STARTS_HOUR` =
  `SHIFT_STARTS_HOUR`), refusal 403 «Спочатку відскануйте код зі столу — так
  завод бачить, що ви тут». Asked by the BIND gate (every route behind it), the
  self-mark `PUT /auth/profile/attendance`, and every `POST /print/*` that puts
  ink on a roll (`/mobile`, `/badge/{id}`, `/battery`, `/trainee`,
  `/battery-spec`, `/box`; the preview stays a read). Asked of everybody whose
  bundle does not sign in with a password + Telegram, and of a promoted person
  with no password yet; management works from anywhere as before;
- **a seat by phone also asks «present today»** (D3, «The table's one code»
  above).

**A stolen cookie off the plant, after this:** reads that one person's own
profile, pay and output for ≤ 12 h; cannot seat, release, reprint, print or
self-mark unless its owner already proved that device at a table that day —
then only that day; the device list shows «вхід не з заводу» for it, and
`/auth/sessions` (the person or the foreman) ends it.

**Rate keys follow the device, not the address** — the hall's Wi-Fi is one
address for everybody: `production_bind` counts per code (`qr:<session_id>`
from the body) or per device (`sid:<jti>`, `core.security.cookie_session_subject`),
with `production_bind_ip` (600/600 s) under it; `my_attendance` per device;
`auth_check` and `auth_login` per code as before.

The client address comes from `client_ip()` (see Rate limiting below), so a
forged `X-Forwarded-For` from an untrusted peer cannot fake a LAN address.

The client address comes from `client_ip()` (see Rate limiting below), so a
forged `X-Forwarded-For` from an untrusted peer cannot fake a LAN address.

The production router's gates (`api/routers/production.py`), and what each one
asks for:

| Gate | Asks | Routes |
|---|---|---|
| STATION (`station_gate`) | factory LAN, then a kiosk cookie that still authorises | every `/station/{code}…` route, the station's reads |
| BIND (`bind_gate`) | a signed-in worker on a device proved at a table today (`require_floor_proof`, «СК-24»; the factory LAN until then) | the phone's `/workplace/{code}`, `/release`, the `my-table` family, `/auth/profile/tables`. `/bind` itself takes `get_current_user` and asks the proof unless the body carries the table's code, which IS the proof |
| LAN only (`station_lan_gate`, «О-4c») | factory LAN, **no credential**; 60 in ten minutes per address on top of the per-page `pc_beat` class, and a page's line is rewritten only from the address that wrote it. A page id is 128 random bits, seen only on «Пристрої» by those who hold the right to move pages anyway — so an id read there adds no power, which is why the line is bound to its address rather than to a secret on the page (first-writer-wins squatting is an accepted residual risk, Fable 24.10.2026) | `POST /station/pc-beat` alone |

**Why the last row is safe without a cookie.** It is the beat of a PC page that
knows no table yet (`docs/stations.md`, «The first seat from «Пристрої»»), and
a kiosk cookie cannot exist on such a PC: it is typed in at a table's lock
card. What the route can do is the whole argument. It writes one Redis line,
`pc:<device_id>` with `code: None`, that expires in 180 s; the id is one the
page minted itself (`^[A-Za-z0-9._-]{8,64}$`), so a caller can only describe
itself. It answers only a move a `MANAGE_DEVICES` holder addressed to that id,
and a move is just a table code — the page then opens `/station/<code>`, which
asks the STATION gate as always, so the kiosk password stays the only door into
work. It sets no cookie, reads no table, and says nothing about any other page.
The worst a LAN device can do is put a line on «Пристрої» for three minutes.
Two findings of the security review of 24.10.2026 are closed in the route
itself: ids are free to mint, so besides the per-page `pc_beat` class there is
`pc_beat_unseated_addr`, 60 in ten minutes per address; and an id is no proof
of whose page it is, so a beat for an id whose line was written from another
address writes nothing, takes no move and answers `{}`
(`station_pages.beat_unseated`). The same address — a seated PC whose page fell
back to the bare `/station` — and an id with no line proceed.

**The NAT hairpin does not preserve the source address on the plant's router**
— this doc and the module both used to claim it did. Since «СК-24» it no
longer matters for phones (they use the public name on 4G and the floor proof
is the code); it still matters for the kiosks, which is why the paragraph
stays. Measured 19.08.2026 from
192.168.0.208, same route, same minute: via `http://192.168.0.109` the backend
saw the LAN address (401 «QR-код недійсний»), via `https://svarog.net.ua` it
saw the router's WAN address (403 «лише з території заводу»). A phone standing
in the plant and dialling the public name is therefore *off-LAN* to every rule
above, and worker login fails on it. Fix it at the network, not by widening the
policy: resolve `svarog.net.ua` to `192.168.0.109` inside the plant
(split-horizon DNS — `dnsmasq` on the server itself, decided 03.10.2026,
`docs/network-pilot.md`), so internal traffic never leaves. Failing
that, list the router's WAN address in `FACTORY_LAN_CIDRS` as a **single
host** — only hairpinned traffic from inside can arrive bearing it.

An unparseable `FACTORY_LAN_CIDRS` falls back to the default list with a
CRITICAL log — "nobody is on the LAN" would stop the plant. So does an entry
that is public *and* wider than one host: `0.0.0.0/0` is a plausible typo that
parses perfectly and would declare the whole internet to be the factory LAN,
switching off everything above at once and silently. `95.46.73.84/32` is
allowed for the hairpin case above; `95.46.0.0/16` is not.

**The default stays `/24`, and the plant widens it on its own `.env`.** The
repository's default is loopback + `192.168.0.0/24` because that is the one
subnet the plant runs today, and a default wider than the network it guards
would admit addresses nobody has assigned yet. The plant overrides
`FACTORY_LAN_CIDRS` (a GitHub Variable written into `.env` by the deploy) and
widens it to `192.168.0.0/22` on the gateway's cut-over day — wave 3 since
03.10.2026, when the hundred-point network takes four `/24`s (`docs/network-100.md`,
«Addressing»). `10.5.5.0/24`, the WireGuard tunnel from the owner's laptop, is
deliberately **not** listed: the tunnel carries management, which signs in by
password + Telegram from anywhere already, and listing it would turn a stolen
laptop config into a worker identity.

Setup order, port forwarding and rollback: `docs/https-runbook.md`.

### A write from another site («M2-20e», 03.10.2026)

CORS decides what a page of another site may *read*; it never stopped one from
*sending*. A form or a `fetch(…, {mode: "no-cors"})` on any site can POST here,
and the browser decides by itself which cookies go with it. `SameSite=lax` keeps
the session cookie off such a POST today; `core/origin.py` is the second layer.

- **Writes.** The `refuse_foreign_writes` middleware (`main.py`) answers 403
  «Запит прийшов з чужого сайту. Відкрийте сайт заводу за його адресою і повторіть
  дію.» to a POST, PUT, PATCH or DELETE whose `Origin` is neither this host nor a
  `CORS_ORIGINS` entry — before any route runs, cookie or not (simpler than asking
  which cookie a request carries, and nothing legitimate is refused by it). The
  refusal still carries the security headers and the request id: the middleware
  is declared first, so it sits innermost.
- **The socket.** `/ws` closes with 1008 before `accept` on the same rule — a
  page of another site cannot open the socket with the cookies the browser holds
  for us (cross-site socket hijacking).
- **What passes.** A request without `Origin`: the station agent, curl, the test
  client and the server's own jobs send none, and a browser always sends one on a
  write from a page. GET is left to CORS. "This host" is compared by **hostname
  only**: nginx forwards `Host: $host`, which has no port, while a page served on
  `http://192.168.0.109:3000` puts the port in its `Origin`. The Vite dev server
  passes through `CORS_ORIGINS` (its proxy rewrites `Host`).
- **Refused on sight.** `Origin: null` (a sandboxed frame, a file, a redirect
  across sites) and a missing `Host`.

CORS itself was narrowed in the same change: `allow_methods` to the five the
frontend uses, `allow_headers` to `Content-Type` — the client sets nothing else,
and every other header a browser adds is safelisted. The allowed-origin list and
its fail-closed rule (audit F-8) moved from `main.py` to `core/origin.py` with it.

### The headers every answer carries («M2-20b», 03.10.2026)

nginx is the one source of the baseline headers, on both servers and on every
answer — the built files, nginx's own error pages, and the proxied API alike:
`X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy:
strict-origin-when-cross-origin`, and `Permissions-Policy: camera=(self),
microphone=(), geolocation=(self), payment=()` — the camera stays open to this origin
because the cabinet's table scanner («П-10») reads QR codes with it on the
phone, and the position since «СК-25» (01.11.2026) because the phone reports it
once with a table's code (`Frontend/src/lib/position.ts`; a recorded signal,
never a gate) — the browser still asks the person first. The table tablet («Т») does not: Fully denies the camera to web pages
(`scripts/station-tablet/install.md`), and its door is the wedge scanner. Until this change only the backend's answers carried the first
three; the static files and the error pages carried none. The backend's copies are
hidden at the proxy (`proxy_hide_header`) so no answer carries a header twice, and
`main.py`'s `security_headers` stays for a call made straight to `:8000`. HSTS and
the CSP stay on the 443 server only, and the CSP is untouched.

Also in the same change: `server_tokens off` (the `Server` header and the error
pages say «nginx» without a version); a path segment that starts with a dot
answers 404 on both content servers (the ACME challenge's block is `^~`, so the
certificate keeps renewing); and no source map reaches the docroot —
`vite.config.ts` builds them `hidden` for the Sentry upload and the Dockerfile
deletes them from the image. `tests/test_nginx_hardening.py` pins all of it,
including the CSP string word for word.

## The kiosk password — the second gate, for inside the plant

The LAN policy answers "is this device inside the plant". It cannot answer "is
this device one of OURS", and inside the plant that is the question that
matters: any phone on the factory wifi could open a kiosk page (the wall
kiosk `/tablet` then, a station page today), be handed a genuine QR code,
and — until «СК-9b» took the socket print away — print labels under the
payroll number of whoever scanned it. The print grant, retired with that
print, never helped: it proved a worker scanned *something*, not that they
scanned one of our screens.

The kiosk password closes it. It lives in the `kiosk_settings` row and is
changed from the panel («Система» → «Пароль планшетів», on «Принтери та
формати» until «И-1», 18.10.2026); the
`TABLET_KIOSK_PASSWORD` variable survives only as the pre-database floor for
tests and not-yet-migrated databases — the GitHub secret was deleted after the
migration that seeded the row (`f2c7a91e4d63`, deployed 29.08.2026):

- `POST /api/v1/auth/kiosk-unlock` takes the password, compares it with
  `secrets.compare_digest`, and sets `kiosk_token` — a signed cookie carrying
  `typ: "kiosk"`, good for a year so a station never asks a shift for a
  password. LAN-only and rate-limited (10 per 10 minutes per address).
- `/ws` reads that cookie from the handshake and gates `get_table_qr` on it,
  answering `{"type": "kiosk_locked"}` instead. The handshake itself still
  succeeds — that is how a station learns to show its password screen. The
  page reconnects after unlocking, because the cookie is only sent with a
  handshake.
- **The answer is re-asked per action** (M2-19-4, 04.09.2026), and this is
  about revocation, not about the cookie: `websocket.cookies` is parsed from
  the handshake and cannot change mid-connection, but the *password* it is
  measured against can. Kiosk cookies are good for a year, so a tablet
  unlocked at 08:00 went on issuing QR codes at 18:00 on a password rotated at
  noon — the socket had asked once, at 08:00, and never again. Asking per
  action costs nothing: `kiosk_token_is_valid` compares `kiosk_ver` against a
  fingerprint held in an in-memory snapshot.
- The `typ` claim is checked explicitly. A worker's token is signed with the
  same secret, so without that check copying `worker_code` into `kiosk_token`
  would widen a worker session into a kiosk grant.

**Locked with no password in force** (M2-21a, F9 + F18, plan P-58). It was
fail-open until 02.11.2026: with no password every LAN device was a kiosk, so a
phone on the factory wifi minted login codes, printed, and passed `station_gate`.
Three roads led there — never set, cleared, and a startup read that failed with
the variable empty, which nothing re-read. Now `kiosk_token_is_valid` answers no
on all three, for every socket action and every station route, and the lock
screen is what the device shows:

- **The lock screen says what to do.** No typed word opens a locked gate, so
  `kiosk-unlock` answers `KIOSK_UNSET_DETAIL` «Пароль планшетів ще не встановлено.
  Попросіть керівника встановити його в панелі: «Система» → «Пароль планшетів».»
  rather than «Невірний пароль планшета», which would send a foreman guessing.
- **The re-read.** `kiosk_service.reload_kiosk_settings` runs on the role
  registry's clock (`ROLE_CACHE_TTL_SECONDS`, job «Оновлення пароля планшетів»).
  A read that fails keeps the last snapshot, so a stored password keeps working
  through a database hiccup; a startup read that failed locks the gates until the
  next read succeeds rather than until a restart.
- **A developer's stack opts in** with `KIOSK_OPEN_WITHOUT_PASSWORD=1`
  (`Backend/.env.example`), exactly that word. `kiosk_open_without_password` is
  asked only after `kiosk_password_is_set` said no, so it never widens a stack
  that has a password. Under `APP_ENV=production` it is refused: `main.py` logs
  CRITICAL through `kiosk_gate_report` and the gate stays locked. A line, never a
  dead backend — stopping the boot would take the plant down over a setting that
  opens nothing. The suite turns the flag on in `conftest.py`;
  `tests/test_kiosk_fail_closed.py` takes it off.

The plant has had its row since `f2c7a91e4d63` and sees no change. An e2e stack
seeds a password (`scripts/e2e_seed.py`), as does the load test, and staging uses
the plant's row.

The endpoint itself never opened with the gate: an empty configured password
matches nothing, so `""` cannot unlock anything.

**A revoked cookie no longer names a screen either.** The kiosk cookie carries
two separable things: whether this device may act (`kiosk_ver` against the
current password) and *which* wall it is (`kiosk_device_id`, which checks the
signature and the `typ` claim and nothing else — a device's name must survive a
password rotation, or every screen would lose its identity along with its
unlock). The endpoint read the name unconditionally, so a cookie minted against
a password since changed still registered under a real screen id: it could do
nothing on its own socket, but it took that screen's place in `screen_to_ws`
and with it the delivery of the `auth_success` a worker on the real wall had
just earned. The name is now read only while the cookie still authorises;
otherwise the socket is an anonymous one like any phone's.

Owner action after deploying this: set the secret, then enter it once on each
wall tablet.

## The table PIN — taking a station without a phone

Batch «З», item «З-5b». The ordinary way to take a table is the phone at the
table's QR (`/w/:code`, `POST /production/bind`). A person whose phone is in a
locker types a payroll number and 4-6 digits on the station itself. The
columns and their repair are `docs/database.md`, «The table PIN».

**`POST /api/v1/auth/station-login`** `{payroll_number, pin, workplace_code,
displace?, expected_seat_id?}`:

- Behind the STATION gate (`station_gate`, the production router's: factory
  LAN, then the kiosk cookie, locked while no kiosk password is set) and
  two counters: `RateLimit("station_login", 10, 600)` per address, and
  `RateLimit("station_login_number", 10, 3600)` per payroll number
  (`station_number_subject` reads it from the body). The second exists because
  the first is per station PC: sixteen tables, or every LAN device while the
  kiosk gate is open, would otherwise give one number sixteen times the
  guesses. Unknown numbers count as well, so a 429 says nothing about which
  exist. The price: ten wrong tries on somebody's number keep that number off
  the station keyboards for up to an hour - the phone QR still seats them.
  **It counts misses only** («СК-55» E2): the hit is taken at the door, as
  every bucket's is, so requests racing in parallel still meet the limit
  before a check; once `station_pin.authenticate` passes, the route hands it
  back (`RateLimit.refund`, a decrement that never goes below zero or revives
  an expired key). A right entry is never refused by misses under the limit,
  right entries alone never lock, and nine misses still let the right digits
  in. The address counter is unchanged and still counts every try.
- The digits are checked with bcrypt through `core/passwords.py`, in a thread.
  An unknown number, a person with no PIN (or a stored value that is not
  bcrypt), an empty PIN and a wrong PIN all cost exactly one bcrypt
  verification (`burn_verification_time` when there is nothing to verify
  against — an empty PIN is burned against the dummy hash, never against the
  person's own, so it cannot match a real «0000»), and an archived person is
  refused only after the hash was checked. So every miss takes the same time
  and gets the same 401 sentence: «Номер або пароль невірні. Пароль для столу
  задається у «Мій профіль» або у відділі кадрів.». A test counts the bcrypt
  calls per miss.
- **A refusal about the post is not a refusal about the credentials.** That
  401 says one thing for every credential miss, on purpose. «О-4»'s per-table
  access answers a different class: the number and the digits were right, and
  the table is closed to the post this person wears. It comes from
  `bind_worker` as a 409 naming both ways out — «За столом «{label}» працюють
  лише: {посади}. Ваша посада — «{посада}». Бригадир може відкрити стіл для вас
  у панелі («Столи» → «Хто працює за столом») або оберіть інший стіл.» The
  station's modal prints the server's sentence verbatim (`stationErrorText`),
  so the person reads the cause and its repair instead of being sent to check
  a password that was correct. Today's plan («И-6d», `docs/stations.md`)
  answers in the same class from the same place: a table pinned to other
  people or posts, or a reserved table somebody holds, is a 409 with the
  sentence (`table_reserved`, `table_reserved_occupied`) on the PIN, the badge
  and the phone alike — only the foreman's seat from the panel passes it.
- The station's modal forgets what was typed, and the occupied step with it,
  after 60 seconds untouched (`STATION_LOGIN_IDLE_MS`), so a number and PIN
  left behind «Пересісти сюди» cannot seat an absent person.
- **Signing in is taking the table.** The plan's «the worker profile opens at
  the table» (K2) is read as the binding the station header draws: the route
  calls `production_service.bind_worker` with the `/bind` semantics and answers
  with its result. `occupied` opens no session and sets no cookie; the station
  names the occupant and sends the same credentials again with `displace` and
  the occupant's id, exactly as the phone does.
- On `bound`: a `worker_sessions` row labelled «Стіл {code}» and the ordinary
  `worker_code` cookie, 12 hours (`STATION_SESSION_LIFETIME`), minted with
  `create_session_token` against that row. It can be ended from «Мої пристрої»
  like any other device.
- **Not for the roles that log in with a password and Telegram**
  (`password_2fa_roles()`, `senior` included). A PIN is a weaker credential
  than that pair, so for them the login binds the table and mints no cookie
  and no session: the station credits their scans, and their account stays
  behind its own login.
- **The device ends with the seat.** The 12-hour cookie sits in the browser of
  a shared PC and can outlive the seat by most of a shift: left alone, it
  would keep that person signed in for whoever walks up next, with the
  own-PIN page (which asks for no old PIN) one address away. So whenever the
  seat ends, `production_service._end_station_sessions` revokes that person's
  unrevoked «Стіл {code}» rows for that table, with `revoked_reason`
  «Автоматично (стіл звільнено)» (`STATION_SESSION_ENDED`), in the same
  transaction as the release. A seat ends five ways: «Звільнити стіл» on the
  phone (`release_binding`, `left`), somebody else taking the table by phone
  or by PIN (`displaced`), the person taking another table (`moved`, which
  ends the old table's device), the table being switched off in the panel
  (`retired`, «О-4» — the panel asks first, `docs/stations.md`), and the 23:50
  close (`close_open_bindings`, `shift_end`). A post that got no session
  (above) has nothing to revoke.

**Setting the digits.** 4-6 ASCII digits (`[0-9]{4,6}`), else 422 «Пароль для
столу — від 4 до 6 цифр.». A set stores a fresh bcrypt hash and stamps
`station_pin_set_at`; a clear empties both. Each set or clear writes an
«Паролі» line in the action journal and a line in the person's own journal —
who, whose, set/changed/cleared — and never the digits.

- `GET/PUT /api/v1/auth/station-pin` — the caller's own, from «Мій профіль» →
  «Налаштування». Needs the caller's current session (401 without one).
  Buckets `my_station_pin` (240/600) and `my_station_pin_write` (20/600).
- `GET/PUT /api/v1/admin/worker/{id}/station-pin` — the dossier, behind
  `register_workers` **and** `access_control_panel` (`_keeps_table_sign_in`,
  «Ж-16c»). The GET answers `editable` from `can_manage`; the PUT calls
  `assert_can_manage`, so a shift lead sets a line worker's PIN and not a
  director's. Bucket `worker_station_pin` (60/600).

**Why two rights («Ж-16c», 23.12.2026).** The owner on 19.12.2026: HR registers
people and does not hand out a way into a table. `register_workers` alone is
exactly HR's bundle, so the table password, the badge and the A4 sheet also ask
for the panel's door. The screen draws the two cards and «Бейджі на A4…» by the
same pair (`mayHandOutTableSignIn`, `features/people/tableSignIn.ts`); from
«Ж-16» until this gate it only hid the cards, and the routes answered her. A
foreman's bundle («Бригадир», worn by nobody on the plant on 23.12.2026) has no
door either: he prints a badge for his own people from the phone, below.

## The badge — taking a table with one scan («Т-1», 03.10.2026)

The table PIN asks for two fields on a keyboard the table tablet («Т») does not
have. The badge is the same seat and the same session with nothing typed: a
sticker with a QR that the station's own scanner reads. The code, the stored
hash and the layout are `core/badges.py` and `docs/printing.md`, «The badge
sticker»; the rows are `docs/database.md`, «The badge and the table session».

**What the QR carries.** Twenty-five random digits (`BADGE_DIGITS`, 83 bits),
not the plan's `PMB.<token>`: a wedge scanner types through the keyboard
layout, and a Ukrainian layout turns letters into Cyrillic while digits arrive
whole on every layout. A unit serial is exactly ten digits, so the length alone
tells a badge from a pack. The code exists on the sticker and, as a sha256, in
`worker_badges.token_hash` — never in an answer, a journal line or a log (the
phone's one-time code is its own thing, «The badge on the phone» below). sha256
rather than bcrypt: this is 83 bits of randomness, not a human secret, and the
scan must answer in milliseconds.

**`POST /api/v1/auth/station-badge`** `{code, workplace_code, displace?,
expected_seat_id?}`:

- Behind the STATION gate and `RateLimit("station_badge", 30, 600)` per
  address. There is no per-badge counter: with 83 bits there is nothing to
  count per code, and a counter keyed on what the scanner typed would be a
  counter an attacker chooses.
- An unknown code, a revoked badge and an archived person get one sentence:
  «Бейдж не діє. Зверніться до бригадира.» (`worker_badges`; since «СК-55» it promises no new badge,
  which an archived owner would never get).
- Then exactly what the PIN route does after its check: `bind_worker`,
  `occupied` as an answer with the person named, `displace` with the
  sitting shown, the «Стіл {code}» session of 12 hours with
  `worker_sessions.station_code` set, ended with the seat
  (`_end_station_sessions`), and a password-and-Telegram post seated but not
  signed in. The person's journal gets «Увійшов бейджем на столі «{label}»».
- The station drops a badge burst from its work screen (`isStationGesture`)
  and hands it to the header (`useBadgeSeat`), which opens the cabinet for
  the seated person; the same badge at a table it already holds only reopens
  the cabinet.

**Issuing.** A badge prints as the `badge` label kind; nothing is written unless
the sticker left the printer (`print_and_wait`), so no badge exists that nobody
holds. Printing a new one revokes the old in the same transaction
(`reissued`), so a lost badge is dead the moment its replacement prints.

- `GET/POST/DELETE /api/v1/admin/worker/{id}/badge` — the dossier, behind the
  table PIN's two rights («Ж-16c»); GET answers `editable` from `can_manage` (and not for an
  archived card), POST and DELETE call `assert_can_manage`. DELETE is «Бейдж
  загублено»: the badge stops working and nothing is printed (`lost`).
  Bucket `worker_badge` (20/600).
- `POST /api/v1/print/badge/{worker_id}` — the phone, behind `print_labels`
  and the print bucket: oneself, or one's own people through the same gate a
  label run for somebody else reads (`printer_service.assert_may_print_for` —
  the right, then the trade roster), then the rank ladder. A person no roster
  holds (hidden, archived, not started) is the 404 a wrong id is. The
  cabinet's «Друк за працівника» calls it — «Надрукувати бейдж» under the
  person picked, behind a confirm that says the badge in hand stops working.
- `POST /api/v1/admin/badges/sheet` `{worker_ids}` («Т-8», 31.10.2026) — the A4
  sheet from «Люди» → «Бейджі на A4…», the third channel. The dossier's gates
  exactly: both rights, then the rank ladder for **every** id, and it
  fails closed — one id that is unknown, above the actor or archived refuses the
  whole sheet (403, 404, 409 in that order of gravity, one Ukrainian sentence
  counting each reason) and nothing is issued. 1–300 ids (422 past that),
  duplicates dropped, bucket `badge_sheet` (10/600). One transaction issues a
  new badge per person and revokes the old one `reissued`. The answer is the
  **only** place the plain codes ever exist — `Cache-Control: no-store`, never
  a log line or the journal; the browser holds them in the sheet view's state
  and drops them on close (never a query key, storage or the URL). It is the
  one exception to «printed, then written»: the office printer is the
  browser's, so the server cannot see the paper; a sheet that never printed is
  issued again, which kills the codes nobody holds. The journal: a line per
  person («Видав (новий) бейдж на A4 (аркуш №N): …») and one per sheet
  «Видано бейджі на A4: {n} (аркуш №N)» — N is 1 + the earlier sheet lines,
  counted under an advisory lock, so no migration and no Redis counter.
  `GET /api/v1/admin/badges/sheet/people` (the same two rights) is the picker:
  everybody not archived the actor may manage, with `has_badge`, never a code.
- Archiving revokes the badge in force (`archived`, `admin_archive`).

**A table session reads no money and edits nothing of the account.** A session
with `station_code` — opened by the PIN or the badge — sits in a shared
browser. `core.security.is_table_session` reads it off the session row, and:

- `GET /profile/pay`, `GET/POST /profile/requests` answer 403 «Виплати
  відкриваються лише на вашому телефоні.» (`refuse_table_session`);
- `GET/PATCH /profile` and `PUT /station-pin` answer 403 «Профіль і контакти
  відкриваються лише на вашому телефоні.» (`refuse_table_session_profile`) —
  the PIN because a badge picked up off the floor must not buy its finder a
  PIN that outlives the badge's revocation;
- `GET /profile/production` stays open (the cabinet's numbers) without the
  premium: the norm clock's money keys are dropped (`norms_service.
  clock_without_money`, the station header's own rule).

The phone's session carries no `station_code` and reads all of it.

### The badge on the phone («Т-7», 05.11.2026)

The printed code is permanent, so a photo of it is a badge in somebody else's
gallery; the phone never draws it. It asks for a new one
(`services/phone_badges.py`): the same twenty-five digits, one seat or ninety
seconds, bound to the person whose cookie asked. A screenshot is dead after
either.

**`GET /api/v1/auth/my-badge`** mints on every read and answers `{code,
expires_at}` with `Cache-Control: no-store`; the service worker's `/api/` rule is
`NetworkOnly`, so no cache holds a code either. Redis holds `sha256(code) ->
worker id` for 90 s under a key that is the hash: the code itself reaches this
answer and the QR it draws, never a log, a journal line, a Redis key or the row
`worker_badges`.

- **Who is refused.** A table session (`refuse_table_session_profile`: a badge at
  a shared screen must not buy credentials). A view-as session, 403: `get_current_user`
  answers with the person being viewed, and nobody mints for another. An archived
  card, 403 (`offered_to`). Every active post has the button since «Т-12» (plan
  P-80, the owner's note on В-94), management included: a password post — a senior,
  a director — is seated by the badge without being signed in
  (`station_pin.may_hold_station_cookie`), as the printed one does.
  `GET /auth/profile` carries the same answer as `phone_badge`, which is what draws
  the button; the rule is the route's, the field only saves a refused tap.
- **The rate limit** is `RateLimit("my_badge", 12, 600)` keyed per session
  (`key_by=cookie_session_subject`), not per address: behind the plant's NAT an
  address is the whole hall. A card held open spends seven in ten minutes.
- **A Redis that does not answer.** On minting: 503 with a Ukrainian sentence that
  names the cause and the two other ways in, never a 500. On the station's read:
  `claim` answers None and `authenticate_badge` goes on to the printed check, so
  the printed badge works through the outage.
- **At the station** the digits take the route above with the phone tried first.
  An archived person's unspent code is the same «Бейдж не діє» as a printed one.
- **A dead phone code says so in the phone's words («Т-11», plan P-75).** The scan
  cannot tell a phone code from a printed one (both are `new_badge_code`) and a
  dead live key is simply gone, so `mint` writes a marker `phone_badge:was:<hash>`
  = "1" for `PHONE_BADGE_MEMORY_SECONDS` (900 s), in one pipeline with the live key
  and before it; it holds no worker id and no code. When both lookups fail,
  `authenticate_badge` asks `was_minted` and answers 401 with
  `phone_badges.PHONE_CODE_DEAD` («Код із телефону вже не діє. Відкрийте «Мій
  бейдж» ще раз і покажіть новий код.») — expired, spent, or claimed on another
  kiosk — else `BADGE_REFUSED`; a Redis that does not answer is the printed
  sentence. `count_refusals` counts it as a badge refusal (`scan_refusals`). A
  screenshot older than fifteen minutes hears the printed sentence: that is a
  thief, not the person.
- **Both landings draw the button («Т-11»).** `useMyBadgeOffer`
  (`Frontend/src/MobileAuth/hooks`) is the one rule — the profile read,
  `phone_badge`, the offline clause and the face — for `Dashboard` and the
  plant-wide `AdminDashboard`, so a bundle the director makes with «веде всіх» and
  no management flag gets its badge wherever its session lands.
  The journal names the channel: «Увійшов бейджем з телефону на столі «{label}»»,
  the printed wording unchanged.
- **Claimed by the first kiosk, spent by the seat («Т-9», plan P-70; «Т-10», plan
  P-74).** The first read marks the value `<worker id>@<holder>` in one Lua script
  (`claim`, TTL kept), so of two kiosks racing for one code one gets it, and from
  then on the code is good for that holder for every step of its 90 s and dead for
  any other. The holder is `phone_badges.claim_holder`: `d:<device>` from the kiosk
  cookie (`kiosk_device_id`: the server-minted `tid`, or the `legacy-<hash>` of a
  cookie minted before `tid`), never the `workplace_code` the body names — that is
  any unlocked kiosk's word, and a claim by table («Т-9» as first built) left a
  photo of a `held` code alive on every kiosk on the LAN for the rest of its 90 s
  (a station cookie for its owner, or `release` of their table). Only a stack
  whose gate admits requests without a cookie (no kiosk password and the dev
  opt-in) falls back to `t:<table code>`; on the plant that never applies. A code
  claimed by another kiosk answers `0` from the script and `claim` logs
  «a claimed code was shown on another kiosk (holder …)» — the holder only, never
  the code or the person — and the route refuses before anything is seated, freed,
  journalled or signed in. In `/auth/station-badge` a new seat (`bound`, not the
  idempotent one answered `held`) and a release spend it (`spend`); `occupied` and
  `held` keep it, so «Пересісти сюди» and «КЯ-7»'s release send the same digits
  from the same kiosk and are no refusal; a seat `bind_worker` refused hands it
  back (`unclaim`), so the person scans the right table — on any kiosk — with the
  same card. A kiosk moved by «Пристрої» keeps its `tid`, so a claim survives the
  move.

## The print agent — a credential held by a machine («М»)

Until 17.09.2026 this system knew two kinds of caller: a person (a worker's QR
session, a manager's password session, a table PIN) and a station screen (the
kiosk cookie, one shared password for the whole plant, a year long). Batch «М»
adds a third, because the printer at the assembly bench hangs off that table's
own PC and something on that PC has to be allowed to ask the server for work.

**It is a device credential, not a person's.** Per machine, hashed at rest,
revocable one at a time, good for exactly one printer and its own job ids.
Nothing about it is in this repository, in `.env` or in a GitHub secret — like
an SSH host key, it is created where it lives:
`/etc/prometheya-agent/agent.key`, mode 0600, owned by the `printagent` system
user.

| Route (`/api/v1/agent/…`) | Who may call it | What it is allowed to do |
| --- | --- | --- |
| `POST /enroll` | factory LAN, https, a valid enrolment code | trade the code once for `{agent_id, key}`; the key is answered once and never again |
| `POST /poll` | factory LAN, https, `Authorization: Bearer <key>` | report the printer it sees, and receive at most one job for **its own** printer |
| `POST /jobs/{id}/ack` | the same | say `printed` or `failed` for a job id **this** agent was issued; any other id is a 404 |

That is the whole surface. An agent cannot mint a unit, record a scan, bind a
table, read a person, list anything, or reach a second printer. The server, for
its part, never executes what the agent sends: the printer report is stored as
JSON capped at 1 KiB with three known keys and is only ever drawn as a badge.

**Both halves refuse plain http.** The port-80 vhost proxies `/api/` as well,
so each agent route reads `X-Forwarded-Proto` — nginx stamps it itself on both
vhosts, so it cannot be forged through the proxy — and refuses anything but
`https` in a sentence naming the config file to fix; an absent header is a
developer's own uvicorn and passes. The agent refuses a `server` that does not
begin with `https://` before it sends a byte. So a key and an enrolment code
cannot cross the LAN in the clear, split DNS or not. Both routes also pass
`require_factory_lan` with the agent's own refusal rather than the worker-login
one, so a mini-PC that leaves the plant cannot print from a café.

**The key** is 32 bytes from `secrets`, urlsafe-base64; the server keeps
`sha256(key)` and looks the agent up by that hash. bcrypt is for a secret a
human chose — against 256 random bits a slow hash buys nothing, and this is the
mirror image of `worker_sessions.jti`, which is random and *not* secret and
therefore stored as it is.

**The enrolment code** is two groups of four from a 30-symbol alphabet with no
look-alikes (about 39 bits): held in Redis under its own hash for 15 minutes,
consumed with `GETDEL`, single use, LAN-only, https-only, ten attempts per ten
minutes per address. It is minted in the panel by a `MANAGE_SYSTEM` holder and
shown once. A row whose agent has not enrolled yet has no key at all, answers
401 to any bearer, and refuses a print run with a sentence that says so rather
than failing at the machine.

**Revocation** is a column, not a deletion: the next poll answers 401, the
agent stops polling and says why in its log. Re-enrolment reuses the same row —
a fresh code, the new hash overwriting the old — so the printer keeps its card
and the tables keep pointing at it; the history lives in the «Принтери» journal
rows. Every enrol, revoke and code mint is an `AdminActionLog` line.

**What the batch demands of the plant.** Split DNS (on the server, decided 03.10.2026,
`docs/network-pilot.md`; so the public
name resolves to `192.168.0.109` inside the plant and the plant's own
certificate covers every LAN client; still owed — the owner's five commands) and
`COOKIE_SECURE=true`, on the plant since 18.09.2026, which is why the wall tablets
and the stations sit on the https name — a `Secure` cookie is not stored over
plain http. There is no internal CA and no
mTLS: the certificate the plant already serves is what every client verifies,
against the system trust store, with nothing installed on a phone.

**The counter-example, kept in view.** `PRINT_AGENT_URL`
(`services/export_job.py`) had this server POST the evening workbook *into* an
office Windows box: inbound, unauthenticated, plain http, one address in an env
var. It was removed by «M2-33» (14.11.2026) and is named here so that nobody
brings it back as the house pattern — the print agent inverts every one of
those four decisions.

## The door's webhook — a signature, not a cookie («ХК-6», 18.10.2026)

`POST /api/v1/hik/events/webhook` is pushed by the Hik-Connect cloud. No cookie can come from
there, so it is on the public list (`tests/test_route_gates.py`, `docs/security-checklist.md`) and
gated instead by `HIK_WEBHOOK_SECRET`, the one variable the batch added to `.env` and `deploy.yml`.

- **No secret.** 503 «Вебхук не налаштовано: на сервері не задано секрет HIK_WEBHOOK_SECRET». An
  empty secret never verifies anything.
- **The signature.** `X-Hook-Signature` must carry HMAC-SHA256 of `X-Hook-Timestamp` + `.` +
  the **raw** body under the secret, with or without `sha256=`. It is compared with
  `hmac.compare_digest`. The timestamp is digits and within ±5 minutes of now, so a captured push
  is worthless five minutes later. Otherwise 401.
- **The standby.** With `QUARANTINE=1` the push answers 503, so the portal retries it elsewhere.
- **The body.** Read only up to 64 KB, else 413. A stored payload is bounded to 4 KB with its
  images stripped.
- **Rate.** `RateLimit("hik_webhook", 600, 60)` per address.
- **What it can do.** Insert rows into `door_events` and recompute those people's days, nothing
  else. It cannot change a mark, a person or a right.
- **Verification.** `GET` on the same path answers the portal's verification by signing
  `timestamp.batch_id` under `HMAC(secret, "verify")` — a key no push is ever checked against —
  and only for a fresh digit timestamp and a batch id of `[A-Za-z0-9_-]{1,64}`. The review
  (18.10.2026) proved the old GET, which signed any pair with the push key, a signing oracle: a
  JSON body split at its first `.` came back as a valid push signature.

The other door routes take the cookie as usual:

| Route | Right |
|---|---|
| the day, a person's days, the Excel | `VIEW_ALL_LOGS` **and** rank ≥ 5 (`RequireRank(SUPERVISOR_RANK)`): «Прохідну відкривають лише керівник зміни, директор і програміст.» — `sub_admin` (3) and `hr` (4) hold the right and are refused |
| the import, the summary on «Система» | `MANAGE_SYSTEM` |
| reading the breaks | `ACCESS_CONTROL_PANEL` |
| changing the breaks | `MANAGE_SYSTEM` |

## Authorization

The `Permission` enum in `core/permissions.py`, enforced with `Depends(RequirePermission(Permission.X))`. Warehouse **writes** require `MANAGE_WAREHOUSE`, not the read permission.

**`print_for`, and why a phone may not get it (Л-1).** `GET /foreman/check-session` answers
`print_for: "plant" | "trade" | "nobody"` — `PRINT_FOR_OTHERS` held AND `foreman_service.reach_of`
not `no_trade`. It is the only thing either print screen reads to decide whether to offer a list
of people, shipped rather than recomputed for the same reason `is_management` is: the answer is a
right AND a post's ділянка, and the client holds only half of that. The precondition belongs to
the route itself — a phone receives a permission list at all only when the bundle is
`long_session` and Telegram is linked. Every builtin holding `print_for_others` is `long_session`,
and `seed_post_bundle` copies the flag into the hidden `post_{id}` clone, so a senior appointed
after Д1 gets the answer. A post a director creates today clones «Працівник», which is QR-only:
ticking `print_for_others` onto it changes nothing on a phone until «Л-2a», and the dossier says
so beside the right. See `docs/printing.md`, «Хто друкує за кого», for the reach table and the
four refusals. Since «Х-6» (07.10.2026) the reach no longer reads `VIEW_ALL_LOGS`:
`LEAD_EVERYONE` → `plant`; a post that leads the lower posts of its group («Л-2a») → its trade; and
`LEAD_OUTSIDE_TRADES` → «the rest», every post outside management and the led groups
(`core.post_groups.rest_posts`).

**The other five answers the session ships, and why none of them is a role code (Л-2d).** Same
argument as `print_for`, applied to the rest of the screen. Since Д1 a person's `system_role` is
usually `post_{spec.id}`, a code no client has a table for — so a screen that reads the code
reads a foreman as a stranger. `GET /foreman/check-session` therefore also answers:

- `rank` — `role_rank(system_role)`, the ladder step of the bundle being worn. The client's own
  map holds the seven builtins and nothing else, so every rank gate read a post base as 0.
- `role_label` — the bundle's `label_uk`. A post clone's name IS the post's name
  (`seed_post_bundle` copies it), and the client's caption for `post_12` was the empty string.
- `landing` — `"control_panel" | "hr" | "cabinet"`, in that order: rank ≥ `SUPERVISOR_RANK`
  **and** `ACCESS_CONTROL_PANEL` → the panel (an external bundle too, «У-1»); `VIEW_ALL_LOGS`
  without `SUBMIT_REPORTS` → the HR
  calendar; everybody else their cabinet. This is what the literal `role !== 'sub_admin'` used to
  approximate, said by rank — and it keeps a foreman handed the panel by hand (decision 26) in
  his cabinet, where that right opens a button rather than a redirect off the phone.
- `admin_view` — `print_for == "plant"`: whether the cabinet draws the whole-plant roster with a
  «Друк» button per card instead of the one-person dashboard. The reach that decides printing
  decides this, because they are the same question.
- `guards.stealth` — `{editable, refusal}` from `has_full_authority`, the very call the save
  makes. The dossier greys its stealth switches with the server's own sentence, «Стелс-режим
  змінює лише «Директор».», imported into both places rather than typed into two. The save asks
  the same question at the top of `update_worker_profile`, before a field is staged — a payload
  carrying both a post change and a stealth flag used to reset the rights, end the person's
  sessions and only then refuse — and asks it about a switch that would MOVE. A payload that
  merely carries the card's current visibility back changes no switch, and judging it by
  «mentions a stealth field» would answer this sentence to somebody whose real refusal is the
  rank ladder.

Three fields ride every staff row of `/admin/leaderboard` for the same reason: `role_rank`,
`runs_a_brigade` (`role_service.runs_a_brigade` — `SUBMIT_REPORTS` without `ACCESS_CONTROL_PANEL`,
read off the **bundle**, never the person's effective set, so a panel right ticked onto one card
never changes who receives material) and `marks_own_hours`
(`self_attendance.self_mark_is_offered` — the rank floor and the named exclusion, deliberately
without `can_mark_self`, which is the switch this answer decides whether to draw).

Since batch Д1 (29.08.2026) access is **four layers**, and the middle two are data:

1. **Rights** — the atomic verbs of `Permission`. They stay in code: they are the names of what the code actually checks, so a right that is not in the enum guards nothing. Each one needs a Ukrainian label in `PERMISSION_LABELS`, or the director is offered a checkbox with no name; a structural test fails on a right without one. **Each one also sits in exactly one of `PERMISSION_GROUPS`** («Ч-2», 16.10.2026) — «Явка і кабінет», «Панель бригадира», «Панель керування», «Дії над людьми», «Лише програміст», the headings the «Права» tab draws it under — and may name what else it needs in `PERMISSION_REQUIRES` («Ч-3»: every control-panel section right needs `access_control_panel`; `view_action_logs` needs `view_all_logs` for the card's «Журнал» tab only, `PERMISSION_REQUIRES_FOR`), with the post conditions of `print_for_others` and `assign_trade_posts` in words (`PERMISSION_CONDITIONS`). These are hints, never guards: no route reads them, a right held without its prerequisite is a legal saved state, and the tab only says it does nothing yet. **The one exception is `HARD_REQUIRES`** («БХ-2c», 11.12.2026): `manage_pay_rates` does not act without `export_salary`, enforced in `permissions_for` (`role_registry.hard_requires_dropped`, to a fixed point; nothing stored is rewritten); every hard pair is also in `PERMISSION_REQUIRES`, so the tab's hint stays literally true, and a new pair takes a census on the plant first. `admin_rights.permission_catalog()` ships them on all three matrix payloads (`all_permissions` in group order with `group`, `order`, `requires`, `requires_partial`, `condition_uk`, `min_rank`, `programmer_only`, plus `permission_groups`); the person's rights payload adds `rank` and `blocked` — the grants the card refuses whoever asks (a rank-5 key below rank 5, in `set_worker_permission`'s own sentence `top_tier_refusal`; the programmer's pair on anybody but a programmer). `tests/test_permissions.py` keeps every right in one group, every requirement pointing at a right that exists, no cycle, and every section right behind the door.
2. **A «набір прав»** — a named bundle, a row in `roles` (`code`, `label_uk`, `rank`, `display_order`, `is_builtin`, `is_management`, `long_session`, `is_post_base`) with its rights in `role_permissions`. The human-made ones are still edited in «Системні ролі» (`POST/PUT/DELETE /admin/roles`, `services/role_service.py`); they exist for management appointments, which no post should hand out by itself.
3. **A post OWNS its base bundle** — a hidden, auto-managed row `post_{spec.id}` flagged `is_post_base`, created by the Д1 migration and by `create_specialization` (a clone of «Працівник» for a new post). `specializations.default_role_code` points at it, and it is not a suggestion any more: registration, a post change in the dossier, and a trainee promotion all **apply** it through `admin_rights.apply_post_rights` — the person is moved onto the new post's base, their personal deviations are wiped, `token_version` bumps and other sessions are revoked, all in one journal line («Ролі»). The owner's rule of 29.08.2026: «при смене специализации базовые права сбрасываются на базовые». Since «К-N6» (11.09.2026, the owner's question 11) that wipe is the default answer of a choice rather than the only one: the dossier's and the HR card's «Змінити посаду?» names every personal exception and offers «Залишити персональні винятки» beside «Застосувати права посади» — `keep_overrides=true` on `PUT /admin/worker/{id}/specialization` repoints the bundle through the same guards, bump and session end and leaves both arrays alone (journal «Посада змінена: персональні винятки збережено ({n})»; the wipe's line ends «застосовано права посади, знято винятків: {n}»). **`keep_overrides` keeps the arrays, not the bundle, and `apply_post_rights` has no guard for somebody standing on a builtin one**: change the post on the head of HR's card and she is repointed off «HR-Менеджер» onto the new post's base, whatever that base hands out. That is why «Л-2c» seeds `hr_manager`'s base as a clone of `hr` rather than of «Працівник» — a post has to hand out what its one wearer already holds, or the first dossier save is a demotion nobody asked for. The trap itself is older than that migration and is not closed by it; it is the same reasoning as `b6e4d9a2c751` cloning «Директор»'s post from `super_admin`. The wipe without a post change is `POST /admin/worker/{id}/rights/apply-post-base` (`ASSIGN_ROLES`, then the self rule, `assert_can_manage` and `role_grant_refusal` on the post's bundle — `admin_rights.apply_post_base`), drawn on «Права» as «Повернути права посади» when the payload's `has_custom_rights` is true — which counts a personal exception **or** a `system_role` that is not the post's own bundle, so the pre-Д1 senior still wearing `sub_admin` with an empty pair of arrays is offered it too (the «К-N8» review); it ends sessions only when a bundle moved onto different rights or a hand-granted right went — two clones of one bundle are repointed silently through the same `_same_rights` branch `apply_post_rights` has, so a bundle's NAME never ends a shift's tablet session. The payload's `post_base` (`label`, `moves_bundle`, `ends_sessions`) is that same reckoning handed to the panel, which has no bundle codes to compare: it is what lets the button's hint and its confirm name the MOVE for somebody whose only deviation is the bundle and who therefore has no marked checkbox to point at, and what keeps the logout warning on exactly the presses that log somebody out. The base itself is edited per post — «Права посади» in the dictionary, `PUT /admin/specializations/{id}/permissions` (`MANAGE_SYSTEM`), which delegates to `update_role(allow_post_base=True)` so the five guards, the holder bump and the journal are the same machinery; the direct `/admin/roles` writes refuse post bundles, and `refresh_roles` logs CRITICAL if anyone wears a code the snapshot cannot name. **Reading a base is not editing one** («Л-2d», 16.09.2026): the GET beside that PUT asks for `MANAGE_POSTS` **or** `MANAGE_SYSTEM`, so whoever keeps the dictionary can see what a post hands out, and answers `editable` with the sentence that goes beside a greyed screen — «Права посади змінює «Директор». Ви бачите їх лише для перегляду.» — rather than leaving the panel to guess from a role code which of the two readers it is drawing for. `GET /admin/roles` still filters post bases out **by default**, and `?include_posts=true` (`MANAGE_SYSTEM`) brings them back in a read-only group, each row flagged `is_post_base`: most of the plant wears one, and a «Системні ролі» that shows «Бригадир» with nobody in it while every foreman stands on a bundle the screen does not list is a map missing the roads people drive on. The refusal names the right — «Набори посад бачить той, хто має право «Керує системою».» — instead of quietly answering with a shorter list, which would read as «this plant has no post bundles».
4. **A person carries deviations** — `workers.granted_permissions` / `revoked_permissions` (TEXT arrays; `ck_workers_permission_overlap` forbids a right in both). Effective rights = post base ∪ granted − revoked, computed in `permissions_for`. Edited from the dossier's «Права» tab as one checkbox per request (`PUT /admin/worker/{id}/permissions`, `ASSIGN_ROLES`, service `services/admin_rights.py`): granting resolves against the base (a tick that matches the base just clears the revocation), you cannot edit your own rights, you cannot grant a right you do not hold, and the `super_admin`/`id=1` pair `ACCESS_CONTROL_PANEL`+`MANAGE_SYSTEM` is locked. A toggle that shrinks the effective set bumps `token_version` and revokes the person's other sessions; a pure grant rips nothing. Journal `action_type="Доступ"`, which retention never deletes. Rank never moves with a checkbox — a solderer given the panel is still rank 0 on the ladder.

**A new post may start from somebody else's rights** («Р-20», 24.09.2026). «Додати посаду» takes «Права як у» — another post (`rights_from_post`: its base bundle) or a named person (`rights_from_worker`: their effective set, personal ticks included) — never both; with neither, the base is still a clone of «Працівник». The copy carries the source's rank, `is_management`, `long_session` and panel sections along with its rights, so `MANAGE_POSTS` on its own could otherwise assemble authority by cloning somebody else's. `admin_posts._rights_source` therefore bounds the copy by its creator before anything is written: the source's rank stands below the creator's (equal only at full authority), it holds nothing the creator lacks beyond «Працівник»'s own two rights (`print_labels`, `view_own_logs` — HR holds no `print_labels`, yet every post created without a source receives it, so the floor cannot be the thing that refuses her), and a maintenance key (`TOP_TIER_ONLY_PERMISSIONS`) never lands on a base below rank 6. The registry is refreshed first (`refresh_roles`), because a post base the snapshot has not seen yet reads as the «Працівник» floor and would pass every check. Each refusal names the source and the repair («Права посади «…» стоять на рівні 4 — не нижче за ваш…», «У «…» є права, яких немає у вас: …»); a refused source leaves no half-made post; the journal line and the Telegram notice name where the rights came from and the group.

**A post is retired, never deleted — and below rank 5 only by request** («Р-16», the owner's answers of 25.09.2026). The code has never deleted a post: «Вивести з ужитку» sets `is_retired`, the post leaves every picker, everybody wearing it keeps it (D-5), and «Повернути» undoes it. Two rules now sit on `PUT /admin/specializations/{id}` in `admin_posts.update_specialization_flags`. **The ladder, on every field:** a post whose base stands at or above the actor's rank is not the actor's to touch (`assert_post_below` — the `_rights_source` predicate: strictly below, level only at full authority), refused with «Посада «…» стоїть на рівні N — не нижче за ваш. Її змінює той, хто стоїть вище.»; the registry is refreshed first, for the reason given above. So the group leader and the HR manager (rank 4) edit the rate, group and default of the posts of ranks 0–3 and never «Груп лідер», «HR-менеджер» or management; «Керівник зміни» (rank 5) never «Директор» or «Програміст». **Retirement is rank ≥ 5** (`SUPERVISOR_RANK`), the owner's «управляющие смены, директоры»: below it the change is refused with «Вивести посаду з ужитку може керівник зміни або директор. Надішліть запит — вони отримають сповіщення.» — the HR manager, who retired posts directly until this day, asks like the group leader. To make that reachable, `a7d2e9c4b163` (amended in place, unshipped) seeds `manage_posts` to `shift_lead` and to the group leader's base; `manage_posts` therefore left the list of the director's keys the shift lead's shape is tested against. The dictionary answers each viewer with `may_retire` and a per-row `may_edit`, so the panel draws the ladder the server enforces and keeps no copy of it. **The request** (`services/post_requests.py`, table `post_deletion_requests`): `POST /admin/specializations/{id}/deletion-request {reason}` (`MANAGE_POSTS`; a reason is required, a retired post is refused, the partial unique index answers «Запит на видалення цієї посади вже відкрито»); `GET /admin/post-requests` (`MANAGE_POSTS` — everything open, then the answers of the last 30 days); `POST /admin/post-requests/{id}/decide {accept, note}` (`MANAGE_POSTS` and rank ≥ 5 — «Прийняти чи відхилити запит може керівник зміни або директор»). Accepting runs the one retire path in the same transaction, after the ladder check, so a shift lead cannot retire «Директор» by accepting somebody's ask for it; declining requires a line («Напишіть, чому запит відхилено…»), kept in `decision_note`. Both land in the journal under «Посади»; the deciders hear the ask (`post_deletion_requested`, rank ≥ 5 holders of `manage_posts` except the asker) and the asker hears the answer (`post_deletion_decided`, never-mutable — the answer to one's own request).

`workers.system_role` is still the bundle's **code as a string** — fourteen places compare it to a literal, so an id would have meant fourteen rewrites. What replaced `ck_workers_system_role` is an FK to `roles.code` (ON DELETE RESTRICT). A NULL post still lands on «Працівник».

**Naming a post bundle.** `roles.label_uk` is spoken: the dossier's rights tab prints it as the base a person's rights come from, a password login answers with it, the Telegram notice about a changed post carries it, and the registration refusal for a password-entry post names it. The post dictionary is half seeded English codes (`solderer`) and half Ukrainian a director typed in («Стажер паяльщик»), so the label goes through **`core.schemas.post_label`** — the dictionary lookup with the code as its fallback — and never through `spec.code` directly. Д1 shipped without it and put seventeen English identifiers on screen; `e1a9d7c3b204` translated them, skipping any row whose label somebody had since edited. `post_label` is the one place that decides this: `_spec_label` in the admin router and the promotion service both call it.

The codes themselves (`post_11`) are machinery and must never be printed. The backend hides them by filtering `is_post_base` out of `GET /admin/roles`; the frontend hides them with `isPostBundle` in `src/lib/roles.ts`, which makes `systemRoleLabel` answer with nothing rather than fall back to the raw code as it does for a bundle the director invented.

Adding a right is the one thing that still takes a deploy — it is code — but *handing it out* does not. `print_trainee_labels` (batch 11) is the worked example: the enum entry, its Ukrainian label and the five builtin bundles that get it ship together in `b7d1c93a0f45`, and from then on the director grants or revokes it in «Системні ролі» without one. The migration seeds only bundles marked `is_builtin`; a bundle the director invented is theirs, and a later migration must not reach into it.

### The eight bundles that ship

`BUILTIN_ROLES` in `core/role_registry.py` is the floor the application falls back to when the `roles` table cannot be read, so it is also the shortest honest list of what the plant runs on:

| code | «набір прав» | rank | display_order |
|---|---|---|---|
| `super_admin` | Директор | 6 | 20 |
| `programmer` | Програміст | 6 | 30 |
| `shift_lead` | Керівник зміни | 5 | 35 |
| `hr` | HR-Менеджер | 4 | 50 |
| `accountant` | Бухгалтер | 4 | 55 |
| `sub_admin` | Бригадир | 3 | 40 |
| `senior` | Старший (вхід без QR) | 1 | 60 |
| `worker` | Працівник | 0 | 70 |

**Rank 4 is shared, and that is the decision rather than an oversight.** Since «Л-2c»
(`c7e3a1d9b620`, 14.09.2026) the post «Груп лідер» hands out its own base at rank 4 with
«Бригадир»'s whole set — the owner's words on 12.09.2026 were «рангом выше, чем бригадир, на одну
ступень» — which puts its wearer level with `hr`. The ladder is strictly-below outside the top
tier, so the head of HR loses **three doors** on that one card and keeps every other card on the
plant: she can no longer open or edit the group leader's dossier (post, photo, phone, rights,
archive), edit «Права посади» for that post, or register a hire onto it. Only «Керівник зміни»
(rank 5) and the top tier can. The raise of 27.08.2026 opened that card for her; this one closes
it again, and the price was named to the owner before the migration was written. The group leader's
own base is a `post_{id}` row, so the rank travels on the row («Л-2d» fix 8) rather than through
`SYSTEM_ROLE_RANK`, which knows no post codes.

A senior appointed before Д1 may still wear `sub_admin` («К-N8», 11.09.2026) — the whole-plant roster and the post editor of `AdminDashboard` instead of the trade-scoped print list in «Друк» — and saving the dossier with the post he already holds leaves it on him, because `update_worker_profile` calls `apply_post_rights` only when the post actually changes: moving him to any other post does narrow it (that save lands him on the new post's base and ends his sessions), while the move back is silent — two worker-clone bases carry the same rights, and `apply_post_rights` then repoints `system_role` through its `_same_rights` branch with no guard, no bump and no journal line, so nobody is logged off by the return leg. The repair that needs no round trip is `POST /admin/worker/{id}/rights/apply-post-base` («Повернути права посади», «К-N6»), which puts him on his current post's base in one step. Since «Л-0» (12.09.2026) the payload behind that button (`post_base`) also says what the press takes — `losing`, every right held today that the post's base lacks; `loses_password_login`; and `post_in_dictionary` — and the dialog prints them. That last flag is for the foreman: `sub_admin` has no dictionary row (`c9d5e7f3a8b2` left it out), so his «post's base» is «Працівник» by fallback, and the same press would take the plant, the roster tools and the export from him and end his password login; the dialog used to name a move between two bundles and nothing else, and now says why the base is not the post on his card, names the rights, and names the password. The button itself stays — a director may mean it.

**This list is the plant's org chart, and 05.09.2026 is the day it was made to read as one** (`b6e4d9a2c751`). The owner's complaint was that it did not — «из главных только программист, нету бригадиров, нет директора» — and three things were true at once: the top bundle was called «Керівник», a word this plant uses for any boss and which therefore names no particular job; rank 5 stood empty; and the two people who actually run the place, the director and the shift supervisor, wore that same single bundle, so the list said the plant had two of whatever it was. So the top bundle is labelled **«Директор»** and keeps the code `super_admin` — the code is what fourteen comparisons, the FK on `workers.system_role` and the break-glass protection are all written against, and renaming it would be a data migration to fix a caption. This is **not** the retired «Директор» coming back: that bundle was a second name for the rights «Керівник» already held and `e5b2c8a41f36` deleted it as a duplicate on 26.08.2026; what happened now is the name moving onto the bundle that had those rights all along. And rank **5** is staffed — `shift_lead`, «Керівник зміни», `display_order` 35 so that it slots between «Програміст» and «Бригадир» without renumbering anybody. Its fourteen rights are the operational day: attendance across every brigade, people in and out, the foreman panel, both label series and printing them for others, reading stock, the control panel, seeing and running the scanned shop floor — and none of the director's keys, so no `assign_roles`, no `manage_system`, no `export_salary`, no `delete_workers`. The step it stands on was kept by that same retirement as a **threshold rather than a role**, precisely so that a bundle arriving at rank 5 one day would join the shift-paperwork audience by standing there instead of by somebody editing a list; this is that bundle, and nothing had to be edited. Its code is `shift_lead` and not `shift_supervisor` on purpose: bundle codes and post codes are separate namespaces, `shift_supervisor` is the **post** two people carry, and reusing it would resurrect the very code the retirement spent its length removing.

«Директор» and «Керівник зміни» are rows of «Довідник посад» now, inserted by the same migration under those two literal codes — `slugify_post_code` would have produced `dyrektor` and `kerivnyk_zminy`, which are new strings nobody carries, and the point of the insert was to give the values already sitting in `workers.specialization` a dictionary row rather than a second spelling of themselves. From there on they are ordinary posts: each owns its `post_{id}` base bundle like every other post, «Права посади» edits that base, and the drag handle moves the row in the dictionary. **Whether somebody is management is decided by the bundle, full stop** — `is_management_worker` reads `system_role` and nothing else. It used to read a closed list of post strings beside it (`LEGACY_MANAGEMENT_SPECIALIZATIONS`), and that list existed for exactly one reason: those two job titles had no dictionary row, so they had no bundle, so nothing in the application would otherwise have called their holders management. They have a row now, and a post makes its holder management the way every post does — through the bundle it hands out.

**Both men wear a builtin bundle; neither wears his own post's clone, and that is deliberate.** Both men, and not four: the number is measured rather than remembered — the plant's database was read on 05.09.2026, exactly two people carry these two job titles, and both of them were on `super_admin` with nobody else on it. The director keeps `super_admin` — he is the one worn instance of the break-glass bundle, and the protection in `role_service.py` (no delete, no rank downgrade, two rights that cannot be unticked) is worth nothing on a bundle nobody wears. The shift supervisor was moved by `b6e4d9a2c751` onto `shift_lead` itself for the symmetry rather than in spite of it: on the clone he would have been a man doing a job whose row in «Системні ролі» shows no holders, invisible on the very screen whose emptiness started this batch, and the owner's first tick on that row would have reached nobody. `specializations.default_role_code` points at the `post_{id}` clone for both posts all the same — every post owning its own bundle is a CI gate, and the clone is what the NEXT appointment to the post hands out, at whatever rights «Права посади» has been edited to by then. The column is a **default**, not a lock: these two are the first people on the plant standing one bundle away from their own post's base, and that is the distinction the word default was carrying all along.

**`CORRECT_EXPORTED_DAY` — a day corrected after its export** («Х-9», 29.10.2026; «Виправляє явку після зведення дня: розблоковує, переписує, формує корекцію»). It requires `ACCESS_CONTROL_PANEL` and `OVERRIDE_ATTENDANCE`, and ships in «Директор», «Програміст» and «Керівник зміни» — not in HR, who corrects an open day, and not in the foremen. `e7b3d9f2a614` seeds it on those three builtins by code and on every bundle holding `manage_system`, because `POST /director/timesheet/{date}/reopen` moved from `MANAGE_SYSTEM` onto it and a director's own post bundle must not lose the unlock on deploy morning; a card that was granted or refused `manage_system` by hand is granted or refused this the same way. The four director writers ask it through `services/exported_day.pass_exported_day` (`docs/shifts-and-exports.md`).

**Shape A withholds `MANAGE_SYSTEM`, and the owner should know where that bites.** Rank 5 puts «Керівник зміни» into both `supervisor_roles()` Telegram audiences — «ТАБЕЛЬ РОЗБЛОКОВАНО» when a day already on Drive is reopened, and the note that a foreman has recalled his shift after the upload — and both of those messages end by telling their reader to press «Фінальне зведення дня». He cannot: `POST /director/export/run-daily` and `POST /director/timesheet/{work_date}/reopen` («розблокувати табель») are `MANAGE_SYSTEM` routes, so he is in the audience of two alerts whose instruction he is refused. The same right holds back rejecting a submitted report from the Telegram bot, «скинути явку за день» (the per-person «Скинути явку» is his — that one rides on `OVERRIDE_ATTENDANCE`), the audit journal and the printer registry; the payroll workbook is `EXPORT_SALARY`; and every door behind `FULL_AUTHORITY_RANK` stays shut — archiving or restoring management, stealth mode, password resets and the kiosk password. None of this is a defect: the owner picked shape A on 05.09.2026 knowing the eleven rights, and every one of the rest is one tick on his row in «Системні ролі» the day it turns out to be wrong.

**Shape A is withdrawn («Х-1», 07.10.2026).** The owner: «у него должны быть абсолютно такие же
права, как и у директора». `d4a8f2c6e917` seeds the ten rights the shift lead lacked —
`approve_orders`, `assign_roles`, `delete_workers`, `erase_labels`, `export_salary`,
`manage_devices`, `manage_orders`, `manage_system`, `manage_warehouse`, `view_as_other` — and the
rule is one test over the whole enum: every bundle at rank ≥ `SUPERVISOR_RANK` holds every
`Permission` except `PROGRAMMER_ONLY_PERMISSIONS` (`delete_action_logs`, `assign_external_posts`, and since «ЗК-1» `answer_bug_reports`; `merge_workers` stood there from «ДЛ-1b» until «ДЛ-2», 06.12.2026 — see «Who merges duplicate cards» below) and `OWNERS_ONLY_PERMISSIONS` (`manage_accesses`, since «ЗК-1» `answer_staff_requests` — see «Who reads «Звернення»» below — and since «ПМ-1a» S3 `manage_assistant` «Налаштовує асистента: модель, ліміти, бюджет», the assistant's card on «Система»: seeded by `d7a2c4f9b631` to «Директор» and «Програміст» only, because through `manage_system` the shift lead could raise his own daily limit and the plant's budget; `docs/assistant.md`).
The doors that stood at `FULL_AUTHORITY_RANK` open at rank 5 over a strictly lower target («Х-2»,
`admin_authority.has_supervisor_authority`): the password reset, view-as, the two stealth switches,
archiving and restoring management, management trainee promotions and the maintenance-key floors —
and, by the owner's answer of the same evening, the two that name no person: the kiosk-password
reset and «Розподіл персоналу» (И-6). Every alert above that tells him to press something is now
his to act on. He still manages nobody at rank 5 or above: the ladder stands in front of each door.
Four earlier decisions this reversed, said to the owner: «К-N15b» (view-as at rank 6 only), «С-2»
(`manage_devices` for rank 6), «У-1» (the order rights not to the shift lead) and «Р-16»'s scope.

`workers.is_elite` used to sit beside the layers as a one-right override adding `ACCESS_CONTROL_PANEL` — the one «елітний бригадир» who needed the panel without the rights that normally come with it. Д1 retired it into the layer it always was: the migration moved every elite flag that granted anything into `granted_permissions`, the `/elite` route and the dossier switch are gone, and the panel is now one checkbox among many in the «Права» tab. The column itself stays unread for one release as the cheap rollback, then leaves.

Note what the right is *not*: `PRINT_LABELS` is held by every worker, for their own labels. A trainee's number belongs to nobody and is typed by hand, which is a different decision about a different person — so it is a right of its own rather than a role check bolted onto the first one.

**Printing under somebody else's number is `print_for_others`** («Друкує етикетки за інших», owner item N4, 11.09.2026). `POST /print/mobile` with a `target_worker_code` other than the caller's own used to ask for `view_all_logs` — a read right gating a write — and a senior, who is a foreman of one trade and holds no `view_all_logs`, saw his welders in the foreman panel's print picker and had every print refused. Now the new right opens the door and `view_all_logs` decides how far it reaches: held together, the whole plant, as before; `print_for_others` alone, only the caller's own roster — `foreman_service.get_allowed_workers`, the very list the picker shows (his trade and its trainees; management left it with «Р-2» for
printing and «Х-5» for attendance). That narrowing exists only on a post with a trade (a trade group with lower posts in it, «Л-2a»); on any other post the roster is the whole visible plant, so a holder there without `view_all_logs` is refused outright, before any lookup, by a sentence naming that read right as the way through — otherwise one tick on a bundle would let its wearers print into anybody's statistics. Outside the roster the refusal names the person and says the foreman prints for them; a code nobody holds is still the plain 404, looked up before the roster check so no refusal ever names anyone for a missing code — and so is a person no roster can hold (hidden, archived, not started yet: `foreman_service.on_the_floor_today`, the same three conditions the roster starts from), or typing short payroll codes would list the names of the director's hidden people; a caller without the right is refused before any lookup. Printing for oneself needs `print_labels` and nothing else. The image ships the right in `super_admin`, `programmer`, `shift_lead`, `sub_admin` and `senior` — as of `e3a9f6c1b724` «Директор» is twenty rights, «Програміст» twenty-one, «Керівник зміни» twelve (`a3f7d1c5e982` adds two to each, below). `e3a9f6c1b724` seeds it in three arms, each with its own count in the deploy log: those five codes while the row is still `is_builtin`; every post base bundle holding `print_trainee_labels`, because since Д1 a senior wears his post's `post_{id}` clone and seeding `senior` alone reaches nobody; and every bundle holding both `print_labels` and `view_all_logs`, a director's own included. That third arm is the exception to «a later migration must not reach into an invented bundle», for the reason `d8b3f1c6a742` was: this is a split, it names a capability that already existed, and a split may not take away what a bundle could already do. It is also the first split to meet the per-person overlays of `b8e2d4a7c951`, so the same rule is applied per person in two more arms: somebody who printed for others through a personal grant of either half of the pair is granted the new right personally, and somebody whose `view_all_logs` was personally revoked from a bundle that holds it has the new right revoked beside it. A revocation of `view_all_logs` against a bundle that never held it — a senior's — took nothing away, so it is not carried. Each carried deviation is one «Доступ» line in the journal, signed «Система (міграція)»; the downgrade strips the code from both arrays as well as from the bundles.

**Who a person leads is two rights since «Х-6» (07.10.2026)**, and `view_all_logs` is a read right
again. `lead_everyone` («Веде всіх працівників: явка і друк за всіх») gives the whole plant;
`lead_outside_trades` («Веде всіх поза ділянками старших: різноробочі, фідери й посади без
старшого») gives «the rest» — every post whose group is neither management nor a group some post
leads under «Л-2a», plus the trainee posts that name no led post — computed from the dictionary, so
a new post with no senior (an electrician) falls to the group leader by itself, and the day a
director creates «Старший різноробочий» the handymen move to him without a deploy. `d4a8f2c6e917`
seeds `lead_everyone` to the three bundles at rank ≥ 5 and to every bundle holding `view_all_logs`
except the group leader's (`post_12`), and mirrors a personal grant or revocation of
`view_all_logs` onto `lead_everyone` («a card that said «sees everybody» by hand keeps saying it»);
`lead_outside_trades` goes to the three bundles and `post_12`. The group leader keeps
`view_all_logs` for «Огляд» and «Люди», and it widens her roster no more. The per-person «see
everyone» tick the owner asked for is `lead_everyone` — narrower than `view_all_logs`, which also
opens the per-worker journal and the staff list.

**The scanned shop floor is two rights: `view_production`** («Бачить виробництво за сканами») **and `manage_production`** («Керує виробництвом: столи, поточний виріб, брак»; batch З, 11.09.2026). The first reads what the scans say — who made what, where each pack stands; the second runs the floor: the tables and who is bound to them, the article currently in production, marking a pack as defect. Holding the second implies the first, the same way writing the warehouse implies reading it. The image ships both in `super_admin`, `programmer`, `shift_lead` and `sub_admin` — «Директор» is twenty-two rights now, «Програміст» twenty-three, «Керівник зміни» fourteen, «Бригадир» thirteen — and in none of `senior`, `hr` or `worker`: a senior is a line worker with a login, whose scans are what the rights read. Unlike `print_for_others` these are **new rights, not a split**, so nothing anybody could already do is carried over and `manage_system` implies neither, as with `manage_posts`. `a3f7d1c5e982` seeds them in two arms, one count each in the deploy log: the four codes while the row is still `is_builtin`, and every post base bundle holding `access_control_panel` or both `submit_reports` and `view_all_logs` — the clones the floor's bosses actually wear. There is no per-person arm, because nobody can have been granted or refused part of a capability that did not exist; a bundle the director invented keeps exactly what it had. The downgrade removes both codes from the bundles and from both personal arrays.

**Correcting the production book is `correct_production`** («Виправляє облік виробництва: брак, переробка, списання, зарахування іншому», «КЯ-4», 25.10.2026; the owner: «груп лидер, управляющий и выше» may change or add). It carries the defect shelf's three acts — «Позначити брак», «На переробку», «Списати», which rode `manage_production` until then — and «Зарахувати іншому», a scan credited to the person who actually did the work (`docs/stations.md` «The corrections on «Знайти виріб»»). A right of its own rather than `manage_production`, because «Старший» holds this one and must not hold the tables, their QR sheets and the current article. It requires `access_control_panel` and `view_production` (`PERMISSION_REQUIRES`) and stands beside the two production rights in «Права». The image ships it in `super_admin`, `programmer`, `shift_lead`, `sub_admin` and `senior` — «Директор» is thirty-two rights, «Керівник зміни» thirty-one — and in neither `hr` nor `worker`. The right is the door, not the reach: a correction acts on somebody else's pay, so it asks `foreman_service.reaches` as the print and the post door do — a senior corrects his own trade, a `lead_everyone` holder the plant — and nobody credits a scan to himself or moves credit on a paid day. A nobody's scan is the trade's only by its stage («КЯ-17», 31.10.2026): with no «before» side to reach, a senior credits a nobody's weld or solder only when his trade scans that stage, and a nobody's assembly or ВТК scan only a plant reach credits (`docs/stations.md` «The corrections on «Знайти виріб»»).

**The senior's panel is one section.** His bundle gains `access_control_panel` and `view_production` beside the new right, and `control_panel_sections = ['production']`: the panel opens «Виробництво» alone, a section of its own (`nav.ts`, `PANEL_SECTIONS`) drawn for whoever reads the floor without `view_all_logs` — a reader who holds both finds the same panel inside «Огляд» — and without the list `print_labels` would open «Друк» beside it. Reading the floor opens the board, «Потік», the racks, a pack's history, the hall plan, «Звірка» and the printed-labels card to him; a named person's day (`/production/worker/{id}`, `/production/norms/{id}`) stays behind `view_all_logs`, and the board's clock carries no money for anybody (`norms_service.clock_without_money`). His landing is untouched — rank 1 lands in the cabinet, where the panel is a button — and he stays a line worker everywhere else: not management, and still on the warehouse's «кому видаємо матеріал» list (`role_service.runs_a_brigade` counts the panel only on a management bundle). `c9e4a7d2f158` seeds it in four arms, each counted in the deploy log: the five codes while the row is still `is_builtin`; every bundle holding `manage_production` — the clones the floor's bosses wear, the group leader's base among them, marked defects yesterday and still can; the senior bundles (the builtin and the bases of `senior_welder` and `senior_solderer`) with the door, the read and the section — set where the list was NULL, appended where a director had narrowed it; and per person, a card given or refused `manage_production` by hand gets the same tick of the new right. The downgrade counts the corrections it drops, strips the right from the bundles and from both arrays, and takes the door, the read and the section back off the senior bundles.

**Who reads whose production («КЯ-16», 30.10.2026; plan P-4 ★ b, card В-62).** `view_production` is the door to the floor, not the reach over its people. The rule, recorded as the owner's: what a floor scoreboard shows — names and counts — is the floor's open business; everything such a board does not show — the norm %, the balance, the tempo, the defects a person made, the refused scans, the corrections — is the trade's own business. `production_reads.person_scope(db, actor)` is the one answer: `None` (the plant) for a `lead_everyone` holder — the director, the programmer, the shift lead, the group leader, HR — and otherwise the ids `foreman_service.reaches` gives him: his trade and its trainees (from `trainee_next_posts`), «усі інші» with `lead_outside_trades`, and himself; a post that leads nobody reads himself alone, a set and never `None`. It narrows, in `api/routers/production_reads.py`: the board's `people` (`/dashboard`, with credit, norm %, tempo and defects made), «За період» (`/people/productivity`, the screen and the workbook), the «Баланс» column (`/people/norm-balance`), the two named series of «Графіки» (`norm_by_person_by_day`, whose eight lines are the eight of his, and `defects_by_producer`), and the refusals (`/refusals` and `.xlsx`: the rows and `by_person`; a refusal at a free table names nobody and everybody reads it, a deleted card's copied name nobody's reach reads). Dropped, not blanked: a row outside the scope is not on his list at all. The plant's figures beside them stay the plant's for both readers — the flow, the racks, the shelf's packs (its two names — who made the defect, who found it — read «інша дільниця» outside the scope), the unattributed counts, `total` and `by_table` of the refusals (`rows_total` is his list's own count, which the «Показано N з M» line reads). The `worker_id` filter of the refusals asks the scope instead of `view_all_logs`: a person inside it is one the unfiltered report already shows; one outside it is refused 403 «Ця людина не з вашої ділянки…» rather than answered with an empty list that would read «no refusals» (the 26.10.2026 review's MEDIUM: until then the filter was gated while the unfiltered rows named everybody). A pack's history (`/units/{serial}/timeline`) keeps every step for every reader — the pack is everybody's — and names a person outside the scope «інша дільниця» with no id, on the scan, on a correction's from and to, and on the pack's refusals. The scope narrows free text too: every name outside it is replaced by «інша дільниця» inside a correction's reason and a refusal's station sentence («Цей пакет зібрали …, {name}») on the panel and in the workbook (`production_reads.scope_mask`), the stealth mask applied first; who made a correction is not narrowed — an administrative actor, as who printed or erased a label. The stealth mask (`core.stealth`) stays above the scope: a hidden person inside it is still «приховано» below the stealth gate. The TV board this rule was written beside is retired («Р-27b», 11.11.2026), and its sessionless leaderboard went with it («M2-31»): no sessionless read carries a person's name any more, and a future board would read through a device session. Untouched: the article and table counts, and the per-person reads behind `view_all_logs` (`/production/worker/{id}`, `/people/{id}/productivity`, `/people/{id}/norm-balance`), which were never his. A phone opens the same panel on the same routes and has nothing of its own to narrow. Tests: `tests/test_person_scope.py`.

**Seeing the site as somebody else is `view_as_other`** («Дивиться сайт очима іншого», «К-N15», 11.09.2026, the owner's question 18a). A director told «у мене цього не видно» has no way to see what that person sees: rights are four layers deep since Д1, and reading those four off a screen is not the same thing as looking at the screen they add up to. `f1b3c5e7a802` ships the right and **two holders — `super_admin` and `programmer`, and nobody else** (owner, the evening of 12.09.2026, «К-N15b»: «только у программиста и у директора; отключить можно в настройках»). For one day it was seeded to `programmer` alone on the `DELETE_ACTION_LOGS` precedent, and that precedent turns out to be about a different thing: erasing a line of the journal is a right the journal's own subject may not hold, while wearing a screen read-only writes nothing at all — and the director is precisely the person who gets told «у мене цього не видно». Seeding him is also the whole of «отключить можно в настройках»: a right nobody holds cannot be unticked by anybody, so there is no settings row and no switch of its own. Below the top of the ladder the code may not sit at all: `role_service.TOP_TIER_ONLY_PERMISSIONS` refuses the tick on any bundle under rank 6 («Системні ролі» and «Права посади» alike, since both go through `update_role`) and `admin_rights.set_worker_permission` refuses it on any person under rank 6. Both guard the **grant** only — taking the key away is never blocked, and that asymmetry is what lets a director take it off somebody without first moving them up the ladder. One arm, by code and only while the row is still `is_builtin` — a new capability, not a split, so nobody can lose anything and there is no per-person arm to carry — with `ON CONFLICT DO NOTHING` so a re-run, or a director who ticked it himself between a deploy and a rollback, cannot stop the backend from starting, and the count of bundles actually reached in the deploy log. The downgrade strips the code from every bundle, the director's own included, and from both personal arrays. The route it guards — a second cookie, GET-only, thirty minutes, the real session untouched — ships with the rest of «К-N15».

**And this is that route, in full** (12.09.2026). `POST /api/v1/admin/view-as/{worker_id}` mints a **second** cookie, `view_as`, carrying `{typ:'view_as', sub:target_code, act:actor_code, sid:actor_session_id}` and the same flags as the session cookie — httponly, `COOKIE_SECURE`, `path=/` — for thirty minutes; `DELETE /api/v1/admin/view-as` clears it. The `worker_code` cookie is never touched, no `worker_sessions` row is written and no `telegram_ticket` is issued: nothing about the target's credentials moves, and the device list still shows exactly the devices the ACTOR is signed in on. The substitution happens in `get_current_user` and it is deliberately the **last** thing that dependency does — never by feeding the target's `sub` back through the checks, which would fail anyway (`sid` names a row belonging to the actor) and would be the wrong shape besides. By the time it runs, the real user has passed the archive check, the version check, the device check, the Telegram rule and the LAN rule, so the mode can only ever be worn by a session that was already good. Four things must hold on **every** request, not once at the door: the cookie is a live view-as token; its `act` and `sid` are this person and this device, so a copy of it in another browser is worth nothing without the actor's session cookie, at which point the thief is the actor; the actor still holds `view_as_other`, so unticking the right in «Системні ролі» ends every mode in flight on the next request; and the target is a live, non-archived card that is not the actor. Anything else is **ignored, not refused** — the real user goes on working and the dead cookie is cleared on the way out, because losing the mode must never cost somebody their session. `request.method == "GET"` and nothing else: every other method answers 403 «Режим перегляду очима іншого: змінювати дані в ньому не можна. Вийдіть із режиму і повторіть.», with one exception quoted by path in `core/security.py` — `DELETE /api/v1/admin/view-as` itself, or the way out of the mode would be refused by the mode. «Read-only» is a statement about METHODS, and one caveat belongs beside it: a handful of GET handlers seed their own defaults and commit while doing it (`audio.py`'s `list_slots`, `get_gong`, `get_settings`, `voice_preview`), and `/auth/check` claims a scanned QR session. Those rows are idempotent seeding rather than attributable acts, so no journal line can be mistaken for the target's own — but the mode does not make the database untouchable, it makes every *attributable* write impossible. `/ws` refuses a connection carrying a **live** view-as cookie outright, before `accept()`: a socket subscribes, prints and stays open for a whole shift, so there is no read-only version of one. Live is decided by the same four questions as the HTTP side, over the worker cookie on the same handshake (`_wearing_somebody_elses_screen`) — refusing on the signature alone was a defect, because a cookie HTTP ignores would then take label printing and dashboard updates away from whoever sat down at that browser next, silently and with no way to clear a httponly cookie from a kiosk. `POST /api/v1/auth/logout` clears the `view_as` cookie alongside `worker_code`, and is the only route that can: it deliberately does not go through `get_current_user`, so the mode never refuses a sign-out, and without that line the cookie would ride into the next session on the machine. Both session routes report the mode — `/auth/check` for the phone and `/foreman/check-session` for the panel — each answering with the TARGET's identity and permissions plus `viewing_as {name, code, expires_at}`, because a panel that kept drawing the actor's own menu would hide the one thing the mode exists to show; `/auth/check` deliberately does **not** unlock a wall tablet while the mode is on, since `send_auth_success` hands the kiosk a print token under whatever name it is given. One field on the panel's answer stays the **actor's** for the same reason — `must_change_password`: a credential is precisely what the mode does not transfer, and reporting the target's flag would raise `PasswordChangeGate` over the actor's whole panel, a curtain with no dismiss whose only button is a POST this mode refuses. Both routes resolve the device the way `get_current_user` does (`resolved_session_id`), so an actor still on a pre-26.08 cookie — adopted on sight under an id derived from the cookie — is reported in the mode rather than being in it everywhere except in the answer that draws the banner. `App/RoleChangeNotice.tsx` is skipped while the mode is on for the matching reason on the screen: `/auth/role-notice` is a GET, so in the mode it answers about the target, and «Вашу роль змінено» would be a false statement about the reader's own account. Entering and leaving are one «Права» journal line each, under the actor's own name — «Увійшов у режим перегляду очима {ПІБ} ({код})» / «Вийшов з режиму перегляду очима {ПІБ} ({код})» — and with writes impossible no other row in the plant can be mistaken for the target's own act, which is what made option (b), a full identity swap, unacceptable: every journal row it produced would have lied about who acted. **Three bounds on who may be worn, and the third is the one that works** (the owner's answer of 12.09.2026, evening, «К-N15b»). The target must stand no higher than the actor on the rank ladder (`role_rank`) — a bound that can no longer fire on a real row, now that the actor is pinned at the top of the ladder and `ck_roles_rank` caps every bundle at 6; it is kept because the dossier's disabled button says that same sentence, and because the cap is a constraint somebody could widen rather than a law of nature. But that ladder bounds rank, not rights, and rank is not a superset relation: two bundles at neighbouring steps can each hold something the other does not, so the ladder alone would let a holder wear a lower-ranked screen and read on GET routes what their own bundle refuses them — a «Керівник зміни» at rank 5 wearing HR's screen at rank 4 would have read the payroll workbook. So `view_as_service.enter` asks two more questions: the actor's own bundle stands at `FULL_AUTHORITY_RANK`, refused with «Дивитися сайт очима іншого можуть лише «Директор» і «Програміст».», and every right the target holds is one the actor holds, refused with «Дивитися очима цієї людини не можна: у неї є права, яких немає у вас — {назви}. Спершу отримайте ці права або оберіть іншого співробітника.» naming the missing rights through `PERMISSION_LABELS`. Both are re-asked in `view_as_target` on **every** request rather than once at the door, because a personal grant outlives a demotion (nothing clears the overlay when somebody is moved down), a post change can carry the overlay across, and a row may simply predate the bound; there the failure is the quiet one — `None`, the cookie cleared, the actor working on as himself. A consequence by design: **a director cannot wear the programmer's screen**, and the sentence says which right is in the way — `delete_action_logs` is exactly the right the journal's own subject may not use, in a mode or out of one. Switching the mode off is the checkbox and nothing else: «Панель керування → Системні ролі → Директор / Програміст», untick «Дивиться сайт очима іншого». It is a **one-way door per bundle** — `RoleBundleModal` greys out a row the viewer does not hold, so the bundle that unticked it cannot tick it back; the other holder restores it, and if both untick it, only a re-run of the seed does. On screen it is a sticky strip at the top of every page (`App/ViewAsBanner.tsx`, skipped on the unattended routes) reading «Ви бачите сайт очима: {ПІБ}. Режим лише для перегляду.» with «Вийти з режиму» beside it, and the way in is «Подивитися очима» in the person's dossier, drawn only for a holder of the right and disabled for anybody above the reader.

**Since «Х-1» and «Х-2» (07.10.2026) the floor is rank 5.** `shift_lead` holds the right,
`TOP_TIER_ONLY_PERMISSIONS` refuses the tick below rank 5 (and so `erase_labels` below), and
`view_as_service.enter` refuses an actor below it with «Дивитися сайт очима іншого можуть лише
керівник зміни, директор і програміст.». The rank bound now fires for real: the target stands
strictly below the actor, rank 6 beside rank 6 excepted, so the shift lead wears no director's and
no programmer's screen; the rights bound is unchanged.

**Erasing a label for good is `erase_labels`** («Стирає етикетки назавжди», «П-8», 20.09.2026, the owner's «нужно добавить и мягкое списание и твердое»). Two acts sit on the printed-labels card and they are not one act with two names. «Викинути» is the reversible one: the row stays, at the stage `discarded`, carrying the day and the name of whoever binned it; every bench refuses the number with them, and one press in «Викинуті» puts a serial or a whole sweep back to `printed`. That one is a brigadier's act and rides `manage_production` with the rest of the card. «Стерти назавжди» deletes the row together with its `reprint` events and leaves a tombstone row in `erased_labels` holding the print facts, so «надруковано» never moves — but nothing puts that serial back, and no future label ever takes the number. That is why it is a right of its own rather than a second button under the first: the bin is where a mistake is caught, and the only irreversible act on that screen may not have the same holder as the reversible one. `e4c9a7b2f150` seeds it to **`super_admin` and `programmer`, and nobody else** — the two bundles at rank 6 — by code and only while the row is still `is_builtin`, with `ON CONFLICT DO NOTHING` so a re-run cannot stop the backend from starting, and the count of bundles actually reached printed in the deploy log. It is the second member of `role_service.TOP_TIER_ONLY_PERMISSIONS`, so a director cannot tick it onto «Бригадир» from «Системні ролі» or «Права посади», and `admin_rights.set_worker_permission` refuses it on any person under rank 6; as with `view_as_other`, only the **grant** is guarded — taking the key away is never blocked. Two further bounds live in the service rather than on the ladder, and they are what keeps the act narrow: a row is erasable only once it has lain in the bin longer than `ERASE_MIN_AGE_DAYS` (seven days), and only if no bench ever scanned it — a `reprint` row is a print fact and travels with its label, any other event keeps the label in «Викинутих» and the residue is counted on screen. A viewer without the right reads what the screen can do instead of a button that answers 403: «Стирати назавжди може директор або програміст. Попросіть їх, або залиште етикетки у «Викинутих» — вони нікому не заважають.»

### The HR manager one step up, and «Програміст» at the top

Two decisions of the owner, 27.08.2026, that are one change to the ladder — `c8f3d1a7b264`.

**The complaint was that HR could not open a foreman's card.** Nothing was broken: «Груп лідер» and the senior solderer hold `sub_admin` (rank 3), HR held rank 2, and the strictly-below rule did exactly what it says. But from the office side there is no difference between those cards and any other, so the refusal read as the system failing rather than as a rule, and the photographs went unfixed. **HR is rank 4 now.** Rank 2 is an empty step; rank 6 is still out of her reach, in both directions.

The raise is one number and four consequences, and each one had to be built:

1. **`SUPERVISOR_RANK` moved 4 → 5.** Authority over people and authority over shifts are different axes that happened to share a number. Left at 4, the raise would silently have handed HR five shift powers nobody asked for: editing any brigade's closed shift and recalling another foreman's (`assert_can_edit_shift`), disputing a report on a day she never worked, and two Telegram audiences. Moving the threshold kept that day's membership exactly as it was — «Директор» and the bundle added beside it, and nobody else; the step itself stayed empty until «Керівник зміни» was seated on it on 05.09.2026. `tests/test_role_registry.py` and `TestSupervisionDidNotMoveWithHer` pin both halves.
2. **`ASSIGN_ROLES` was split off `MANAGE_SYSTEM`.** The raise buys nothing without a way to put a bundle on the card, and the only right that did that was `MANAGE_SYSTEM` — which is also the audit log, the printer registry and «скинути явку за день», deliberately withheld from her on 21.08.2026. So «putting a named bundle on a person» became a right of its own, exactly as `manage_posts`, `export_salary` and `override_attendance` were before it. It is **not** «editing what a bundle contains»; that is still `MANAGE_SYSTEM` and the three write routes on `/admin/roles` did not move. `GET /admin/roles` did, because a Select cannot be filled from a list its user is refused.
    The seed follows the capability, not a roster of names: every bundle already holding `manage_system` gets it, plus `hr` by name. Nobody gained a screen and nobody lost one. «Бригадир» never held `manage_system` and does not get it — a foreman who can hand out bundles below his own rank is a foreman promoting his friends.
    The right is a door, not a licence. Everything behind it still goes through the rank ladder in `services/admin_authority.py`, so HR may grant bundles strictly below rank 4 and no others.
3. **«Програміст» — `programmer`, rank 6**, holding every right «Директор» holds plus `DELETE_ACTION_LOGS`, which was the right to erase one row of the audit journal and nothing else in it. Since «Р-9» (20.09.2026) it opens no route and stays as the marker of that one difference — see «`DELETE_ACTION_LOGS` — a key that no longer opens a door» below. The bundle stands at full authority *on purpose*: that is the tier where equals manage equals —
**except that since «Х-3» (07.10.2026) the programmer stands above the director** (see «Who may
edit whom» below) — and a bundle nobody can demote is a bundle the person paying for the plant cannot remove. The code is seeded here and to no other bundle — not to «Директор», who is who the journal is a record **of**. Like every right it is data, so the owner can still tick it elsewhere from «Системні ролі»; a migration may not.
4. **Withdrawn 18.12.2026 («Ж-13», below): HR no longer hands «Програміст» out, and `UPWARD_GRANTABLE_ROLES` is empty.** What follows is the rule as it stood. **HR may hand «Програміст» out, and may not take it back.** The one upward grant in the system, so she can onboard whoever keeps the plant running without waiting for the owner to be at a computer. It is *named*, not computed - `UPWARD_GRANTABLE_ROLES` in `services/admin_authority.py` - so it cannot spread to a foreman by arithmetic. The one-way-ness is not a second rule: `assert_can_manage` runs before `role_grant_refusal` in `set_worker_role`, so the moment the bundle lands the person is rank 6, and their role, their post, their card and their deletion are all out of her reach. `TestGivingItAndNotTakingItBack`.

    **And since 04.09.2026 the appointee has to be somebody already** (M2-19-1). Every argument above is about who holds the bundle *afterwards*, and none of them noticed that HR can create the card first. A brand-new card has no password and no bound chat, so nothing about it can sign in as itself; the only way in is the phone number written on it, and the person who wrote that number is the one making the grant. She signs in as the programmer, binds her own Telegram, and the grant that only went one way has come back to her with full authority attached. The bounded first-password window narrows this to an hour and does not close it — she is the one who starts the clock. So an upward grant is refused unless the target already holds a credential (`password_hash` or `pin_code`) **and** a `tg_chat_id`, with a Ukrainian sentence naming which half is missing. The check is scoped to the carve-out branch and is deliberately **not** conditioned on `password_2fa_roles()`: that reads the registry, which falls back to `BUILTIN_ROLES` after a database blip, and a fallback answering «not a password bundle» would skip the check on exactly the grant it exists for.

**Two things in the plan for this batch could not be built as written, and were dropped rather than forced:**

- **`specializations.programmer.default_role_code = 'programmer'`** would have made the post «Програміст» impossible to register anybody onto. `assert_usable_as_post_default` refused a long-session bundle as a post default and re-checked at every registration, and its reasoning was sound: a password bundle needs a linked Telegram account, a new hire has none, and the account would be created unable to log in. The post's Д1 base is therefore a clone of «Працівник», and the bundle is handed out from the dossier afterwards. (Д1 replaced the blanket refusal with `assert_registrable_bundle`: a long-session base is legal now, but registering onto such a post demands a phone or an email so the account is born able to log in.) Pinned by `check_migration_repairs.py`.
- **Inserting the bundle over one the plant had already made by hand.** The migration inserts `programmer` only when no row holds that code, and logs it when one does. Overwriting would have silently promoted whoever was wearing the director's own bundle to full authority.

**The same refusal left a hole on the other side, and Д1 closed it for good.** Because the column was forbidden to say `senior`, the two senior trades' real base lived in a code-side overlay (`SENIOR_POST_BUNDLES`) that only fed the *suggestion* machinery — so the panel's promise that a post carries rights held for every post but the two where it mattered most (owner, 28.08.2026). The Д1 migration cloned those two posts' bundles **from «Старший»**, not from the column, and deleted the map: «Старший паяльщик» now honestly carries a password login at rank 1 as its base, applied like any other post's. The registration side is guarded where the problem actually is — `assert_registrable_bundle` demands a phone or an email when the post's base is long-session («Посада входить за паролем — вкажіть телефон або пошту»).

### Two screens on one right, and what that cost

`VIEW_ALL_LOGS` opened two unrelated things: the attendance calendar and the warehouse (`/warehouse` plus `GET /warehouse/materials` and `GET /warehouse/specs`). Nobody had reason to notice until the owner asked for an HR manager who sees the calendar **and nothing else** (19.08.2026) — at which point there was no way to hand over one without the other. Neither obvious move works: taking `VIEW_ALL_LOGS` off `hr` takes the calendar with it, and re-gating the warehouse reads on `MANAGE_WAREHOUSE` shuts the screen to everyone who may look but not touch.

So the read became `VIEW_WAREHOUSE`, seeded by `d8b3f1c6a742`. That migration deliberately does what the paragraph above says not to do — it reaches into bundles the director invented — and the difference is worth naming. `print_trainee_labels` was **new capability being handed out**, so touching a director's bundle would have been inventing policy on their behalf. `view_warehouse` is **existing capability being given a name**: a bundle holding `view_all_logs` opens the warehouse today, and skipping it would quietly take a screen away. The seed therefore follows the capability — every bundle with `view_all_logs` or `manage_warehouse`, minus `hr` by code — and `tests/test_permissions.py` pins that `hr` is the only bundle that came out of it having lost something.

A permission split is never only a permission. The same change closed two ways back out of the HR screen: the «Панель бригадира» button in `Sidebar` was drawn unconditionally while every section above it went through the permission filter (now gated on `submit_reports`), and `/foreman-dashboard`, whose sign-in form stays open to every role by design (D-2), now sends anyone holding neither `submit_reports` nor `print_labels` home **after** the check succeeds — the form is the management login, but passing it is not the same as belonging on that screen.

**A personal grant of `ACCESS_CONTROL_PANEL` overrides all of it.** Ticking that box on an HR manager in the dossier's «Права» tab undoes the restriction in one click. That is the overlay doing exactly its job; it simply must not be given to the person the restriction exists for — and unlike the old `is_elite` switch, the grant now requires the granter to hold the right themselves and is refused on one's own card.

### A write behind a read, twice

`VIEW_ALL_LOGS` is «бачить явку і виробіток усіх». Three routes that **rewrite and erase** attendance were gated on it: `PUT /director/attendance/{id}/override`, `PUT /director/attendance/override-day` and `POST /director/attendance/reset`, the last of which deletes every mark a person has for a date and leaves a tombstone so no panel can put one back. Every foreman holds `VIEW_ALL_LOGS`, so every foreman could erase any worker's day, and the erased day went into payroll. This is the same defect `MANAGE_WAREHOUSE` was split off to fix, found again in another corner (22.08.2026).

`OVERRIDE_ATTENDANCE` is the write half, seeded by `a3f6b2e70c94`. That migration deliberately does **not** follow the capability the way `d8b3f1c6a742` and `f7d3a2c8e061` did, and the difference is the whole point: seeding every `view_all_logs` holder would reproduce the hole exactly and call it a migration. The grant is by code — `director`, `super_admin`, `shift_supervisor`, `hr` as they stood that day, which was `super_admin` and `hr` after `e5b2c8a41f36` retired the other two, and is those two plus «Керівник зміни» since `b6e4d9a2c751` seated that bundle again — and «Бригадир» is the one bundle meant to lose it. He marks his own shift through the foreman panel, which has its own guard; these routes reach across every foreman's shift at once. A bundle a director built by hand and used for corrections loses it too, and gets it back with one tick in «Системні ролі» — the migration names those bundles in the deploy log so the day it happens is the day it is noticed.

Reading was left alone: a foreman still opens the calendar, the output and a person's attendance history. `WorkerDossierModal` takes `canOverrideAttendance` and simply does not draw «Скинути явку» or the correction block without it — a button that answers «Недостатньо прав» is worse than no button.

### A read behind a read, twice more

The full-site audit of 26.08.2026 found `VIEW_ALL_LOGS` carrying two more
things that are not «бачить явку і виробіток усіх», and both went out from
under it in the closing batch.

**`EXPORT_SALARY` — the payroll workbook** (finding M-4). `GET
/director/export/salary` was gated on `VIEW_ALL_LOGS`: one notch **below** the
attendance sheet beside it in the same file, which asks for `DOWNLOAD_EXCEL`.
Every foreman could download what every colleague earns. Swapping to
`DOWNLOAD_EXCEL` would have changed nothing — «Бригадир» holds that too — and
the sheet is a different kind of document from a day's attendance, not a
heavier one, so it got a right of its own. `c3a8f1e7d420` follows the
capability for `manage_system` and adds `hr` by code: the HR manager already
downloads the reports and registers everybody, and taking the pay sheet off her
was a change nobody asked for. «Бригадир» is the bundle the right exists to
exclude. `GET /director/salary/runs` — what the last workbooks were priced with
— sits behind the same right, because a list of payroll parameters is payroll
information. `tests/test_export_salary_right.py`.
Since batch «Щ» (16.10.2026) the same right opens the rates list —
`GET/POST /director/pay-rates`, `PATCH /director/pay-rates/{id}`, `POST
…/{id}/amounts`, `DELETE …/{id}/amounts/{valid_from}`, `POST …/retire`,
`…/restore`, `…/make-default` — and one person's rate, `GET/POST
/admin/worker/{id}/pay-rate`, beside the post route on purpose: a personal rate
is payroll information, not a post's, so `MANAGE_POSTS` does not reach it. The
writes share the rate class `payroll_rates` (30 per 600 s). Moving a post to
another rate stays on `MANAGE_POSTS` (the post's own update route) — the post
editor already decided who is paid as a solderer. No new gate class:
`test_route_gates` is unchanged.

**`MANAGE_SYSTEM` — the action journal** (finding L-1). `GET
/director/action-logs` was on `VIEW_ALL_LOGS` as well, and it carries role
changes, archive and deletion events, stealth reasons and — as of 25.08.2026 —
the old and new value of every edited phone number and email in plain text (never
a password value: its «Паролі» lines say a password was issued or reset, not what
it was — the Ж-7 review, 23.10.2026). This is not a new rule so much as the one the screens already
assumed: «Журнал» has always been a `manage_system` section in the panel's nav.
The two other readers now hide behind the same flag — the overview's «Останні
зміни» and a person's «Журнал» tab — so the plant's one elite foreman is not
shown a widget that would answer «Недостатньо прав».

**`VIEW_ACTION_LOGS` — the journal's own right since 24.09.2026 («Р-16»).** The
group leader was to read the journal without the settings `MANAGE_SYSTEM` also
opens, and the first draft of «Р-16» moved the gate onto `VIEW_ALL_LOGS` — which
would have undone L-1, because every foreman and the HR manager hold that. The
owner chose a right of its own, «Читає журнал дій». Migration `a7d2e9c4b163`
seeds it to the three builtins of rank 5 and above by code («Керівник зміни»
never held `MANAGE_SYSTEM`, and is the one reader added among them), to every
bundle that held `MANAGE_SYSTEM`, and to the group leader's post base; nobody
lost the journal on the morning of the split. All three readers move together
— `GET /director/action-logs`, «Останні зміни» and the card's «Журнал» tab —
because one left on the old key is a door around the new one. The card tab's
route, `GET /admin/worker/{id}/journal`, stayed on `VIEW_ALL_LOGS` until «Ж-14»
(below): what it answers is already sanitised (stealth paperwork is never
written there, money and contacts need `EXPORT_SALARY`), and the panel draws
the tab on the journal's right. `tests/test_export_salary_right.py`,
`tests/test_permissions.py`.

**`VIEW_PEOPLE_LOGS` - the journal of acts with people («Ж-14», P-239,
18.12.2026).** The owner: the HR manager reads who added a person, who changed
a card and who moved somebody to another post, and nothing else of the
journal. The right «Читає журнал дій з людьми» (group «Дії над людьми», needs
`VIEW_ALL_LOGS` and not the panel's door, since the plant's HR officer has
none) opens «Люди › Журнал» (`GET /admin/people-journal`) and a card's
«Журнал» tab. **One function names the kinds:**
`services/worker_journal.journal_reach(held)` answers None without
`VIEW_ALL_LOGS` and one of the two journal rights; `VIEW_ACTION_LOGS` reads
every kind, a kind the module does not know included; `VIEW_PEOPLE_LOGS` alone
reads registration, post, profile, archive, «Інше», pay and «Доступи», never
«Права» (roles, single rights, passwords, Telegram) and never an unknown kind
(fail closed); either way money, registration and contact lines need
`EXPORT_SALARY` and «Доступи» `MANAGE_ACCESSES`, as before. Both routes carry
`RequirePermission(VIEW_ALL_LOGS)` and `RequireAnyPermission(VIEW_ACTION_LOGS,
VIEW_PEOPLE_LOGS)`, the card draws the tab on the same pair, and
`person_profile._journal` draws the card's last three lines by the same
function. **The per-person route was tightened:** `VIEW_ALL_LOGS` alone used
to open it, «Права» lines included, for every foreman no screen of his drew
the tab for; a foreman now gets a 403 there (`tests/test_route_gates.py`
holds both routes to the card's gate). The list: inclusive Kyiv days, the last
30 by default, at most 366 (422 otherwise), `kind` inside the reader's reach
(an unknown code 422, a closed one 403 naming the right that opens it),
`worker_id`, `actor` (part of the doer's name, `%` and `_` literal), 200 a page
with a `(created_at, id)` cursor, `outerjoin(Worker)` so a deleted card's line
keeps its words, read on `ix_worker_journal_created`. Migration `a7c4e2f9d318`
seeds the right onto `hr`, the bundle of the post `hr_manager` (by the post's
code) and every bundle holding `VIEW_ACTION_LOGS`, grants it beside a personal
grant of `VIEW_ACTION_LOGS` and revokes it beside a personal revoke; a right
given ends no session. `tests/test_people_journal.py`.

**The journal by period, and as a workbook («Ж-7», 23.10.2026).** The owner asked
to choose the first and the last day the journal shows and to take that period
away as a styled Excel file. `GET /director/action-logs` takes `date_from` /
`date_to` — inclusive Kyiv days, `[from 00:00, to + 1 day 00:00)` in
Europe/Kyiv through `start_of_day_kyiv`, either end may be open — and then
answers `total` (the lines the period holds) and `first_at` (the journal's
first stamp, which «Весь час» fills into «від») beside the newest ≤ 500 lines;
without either date the answer is `{status, data}` exactly as before, because
the overview's «Останні зміни» shares it. A reversed period is a 422 «Початок
періоду пізніше за кінець — виправте одну з дат.». `GET
/director/action-logs/export.xlsx?date_from&date_to` (`services/journal_export.py`)
sits behind the same `VIEW_ACTION_LOGS` — whoever may read the journal may take
the period with them — and needs both days (422 «Оберіть період: дату «від» і
дату «до».»). It counts first and answers 413 past `MAX_EXPORT_ROWS` (200 000,
the print-log export's cap): bounded by rows, not days, because «Ш-1» keeps the
whole journal reachable. One sheet «Журнал дій», newest first, the rows the
screen lists for the same period, `SAFE_STRINGS`, built in `asyncio.to_thread`.
**Contact values and stealth reasons leave the file; the fact of the change
stays.** In a «Профіль» line (`MASKED_ACTIONS`, one constant in that module —
the card's save in `services/admin_people.py` and «Мій профіль» in
`services/self_profile.py`) «телефон: '…' на '…'» and «пошту: '…' на '…'» read
«телефон: (контакти приховано — дивіться на сайті)», and «причина стелсу: «…»»
reads «(причину приховано — дивіться на сайті)»: a screen stays in the building,
a file is mailed and copied to a stick. The summary adds «Контакти та причини
приховування у файлі приховано.» only when at least one line lost a value. **The
journal never held a password value** — the Ж-7 review (23.10.2026) read every
«Паролі» writer, the pre-28.08 «Видано тимчасовий пароль для '…' (№…)» included,
and each says that a password was set, reset or refused, never what it was — so
those lines leave whole. The screen is unchanged. **Every download is a line of its own** —
«Вивантаження журналу», «{ПІБ} вивантажив журнал дій за {a}–{b}: N рядків»,
written after the file is built — so the route refuses under view-as before it
counts anything, as `download_backup` does (`viewing_as_of`, 403 «Журнал не
вивантажують у режимі перегляду очима іншого. Вийдіть із режиму і натисніть «Excel
за період» ще раз.»), while the on-screen read stays open in the mode.
`tests/test_journal_period.py`.

**`MANAGE_PRINTERS` — «Принтери» on its own right since 24.09.2026 («Р-16»).**
The same split, the other half: every route under `/admin/printers` (the cards,
«Знайти новий принтер», the table printers and their agents, «Тестовий друк»)
and `PUT /admin/label-kinds/{code}` open on it, and the nav entry and the global
search's printer rows are drawn on it. Seeded by the same three arms, so nobody
lost the screen. The tablet-password card on that tab stays on `MANAGE_SYSTEM`
and is not drawn without it: rotating the password relocks every station on the
floor, which is a settings act, not a printer one. `tests/test_printer_admin.py`.

**`MANAGE_DEVICES` — «Пристрої», the director's and the programmer's only
(«С-2», 27.09.2026).** The owner's «только у элиты»: every station PC, every
device plugged into it, renamed where it stands. Seeded by `c6e2a9d4f871` to
`super_admin` and `programmer` by code and nobody else — `shift_lead` does not
hold it, and it sits in the list of the director's keys the shift lead's shape
is tested against. Opens `GET /admin/devices`, `PUT /admin/devices/agents/{id}`
(the PC's name on the site; the hostname is never renamed from here),
`PUT /admin/devices/{id}` (a device's name, and «Це сканер» and back — the only
correction of the kernel's kind a person may make), and the two «Забути»
(`DELETE /admin/devices/{id}`: an absent row no card depends on;
`DELETE /admin/devices/agents/{id}`: revoked or never enrolled, and carrying no
printer card). And the two acts of «С-4», `POST /admin/devices/agents/{id}/command
{kind: restart_kiosk | reboot}` — three a minute per PC, refused while the PC
prints, is silent or runs an agent below 1.1 (`services/station_commands.py`,
`docs/stations.md` «The two acts»). The two printer acts stay on `MANAGE_PRINTERS`, so a person who
could add a station printer before «С» keeps it without the page:
`POST /admin/devices/agents` («Додати ПК» — the row and a code, no printer) and
`POST /admin/devices/{id}/attach` («Прикріпити» — a reported Godex becomes a
table's card). Every write is a journal row under «Пристрої», which the cosmetic
purge never touches. `tests/test_device_admin.py`.
The table tablets («Т-2b») ride the same right: `PUT /admin/devices/tablets/{id}`
(the name), `POST /admin/devices/tablets/{id}/command {kind: reload_page |
reboot_tablet}` (three a minute per tablet; refused for a silent tablet, a reboot
outside Fully, and a second press before the first is answered) and
`DELETE /admin/devices/tablets/{id}` (a silent tablet only). The tablet's own two
routes are on the station gate — LAN and the kiosk cookie, like every station
write: `POST /production/station/{code}/tablet` (the beat, limited per device id)
and `POST /production/station/{code}/tablet/commands/{id}/ack` (404 unless that
command was given to that device). `tests/test_station_tablets.py`.

**`MANAGE_ACCESSES` — «Доступи та офбординг», the director's and the
programmer's only («И-5b», 23.10.2026).** The registry of the plant's shared
credentials — every common mailbox, supplier cabinet, device and key, the person
who answers for it and the people who hold it — and the offboarding lists that
archiving a person leaves. Seeded by `e3b7c9d2a614` to `super_admin` and
`programmer` and nobody else, and listed in `OWNERS_ONLY_PERMISSIONS`
(`core/role_registry.py`): the shift lead's `MANAGE_SYSTEM` opens «Система» but
not the map of who can open what, so his shape is the director's minus exactly
this right (`tests/test_org_chart_roles.py`, the harness's bundle check). It
requires `ACCESS_CONTROL_PANEL` and `MANAGE_SYSTEM`, because the card is drawn on
that tab. Every route under `/api/v1/accesses` is
`RequirePermission(MANAGE_ACCESSES)` — the registry, «Додати доступ», «Додати
тримача», «Закрити тримача», «Відмічено: пароль змінено», the open lists — with
two exceptions on `get_current_user`: `POST /accesses/steps/{id}/done` and
`/skip` admit the step's own assignee too (anybody else without the right is
403), and `GET /accesses/offboardings/worker/{id}` answers everybody, filtered
to the steps the reader may act on — the whole list for the right, the reader's
own steps otherwise, an empty list for a stranger — so the archived card can
ask without a 403. The tables carry names, kinds, holders, dates and the name
of the vault item, never a password, token or key; the test suite reads the
columns to prove it. Every write is a journal row under «Доступи»; the person
journal shows those rows only to a reader holding the right, and so does the
plant journal: its own right, `VIEW_ACTION_LOGS`, is the shift lead's too, so
`director_journal.visible_to` drops the «Доступи» lines for a reader without
`MANAGE_ACCESSES` from the screen, the period, its count, its first stamp and
the «Excel за період» workbook alike — one clause, so no total counts a line
the list does not show — and «Журнал» files «Доступи» under «Люди» only for
that reader. A journal sentence names a hidden person «приховано» when it is
written, for every reader (`shared_accesses.journal_name`): it is written once
and read by every holder of the right, a personal grant below the stealth gate
included. Holders and owners on the card are people, resolved through the
viewer-aware helper, so a stealth account is masked below the stealth gate
exactly as in the warehouse rows («Ж-4a»). `tests/test_accesses.py`.

**Workspace rotation («И-5c», 24.10.2026; «И-5c-fix», 25.10.2026).** With a
Workspace key the checklist closes one kind of step through Google itself — a
shared mailbox's password — from `services/workspace_admin.py` and behind
`MANAGE_ACCESSES` only (an assignee without the right keeps the two manual
buttons). The key is a **separate** service account from the Drive one —
`Backend/secrets/workspace.json` from the secret `GOOGLE_WORKSPACE_SA_JSON` — so
the Drive key never carries user-management power; it acts through domain-wide
delegation with two scopes (`admin.directory.user`,
`admin.directory.user.security`) as `GOOGLE_WORKSPACE_ADMIN_SUBJECT`, a dedicated
admin holding a custom role «Users: Read, Update» and nothing else, never a
super admin. The company domain is read from that address. A shared mailbox
whose access is `api_google` names its account (`shared_accesses.account_address`,
required there by `ck_shared_accesses_api_google_address`), and its step offers
«Змінити автоматично»: `POST /accesses/{id}/rotate` with the step's id generates
a 20-character password, `users.update(password, changePasswordAtNextLogin=False)`,
then `users.signOut`, sets `last_rotated_at`, closes the step «змінено
автоматично» and the leaver's holder row, journals «Пароль акаунта {address}
змінено автоматично», and returns the password in that one response
(`Cache-Control: no-store`) — it is never written to the database, the journal or
a log, and a second press is refused because the step is closed. A sign-out
Google refuses still returns the password but leaves the step open, saying so.
**The boundary is Google's, not the code's («И-5c-fix»).** `rotate` targets
whatever `account_address` says, and a `MANAGE_ACCESSES` holder writes that
field, so a check in the code alone would let him reset any personal mailbox —
and anybody who can change the code or read the key can change the check with
it. The boundary therefore lives in the admin console: the shared mailboxes sit
in the organisational unit «Спільні скриньки» and the dedicated admin's role is
scoped to that unit (Ш-16), so `users.get`/`users.update` on any other account
is a 403 from Google, said as `workspace_outside_scope` — «Google відмовив:
адреса не в підрозділі «Спільні скриньки» — пароль особистої скриньки ERP не
змінює». The code adds a belt on top: an address equal (trimmed, lower-cased) to
any `workers.email`, archived cards included, is refused before a client is even
built (`workspace_personal`, «Це адреса людини, не спільної скриньки»). **The
second pair of eyes:** every successful rotation (the sign-out failing
included — the password did change) sends each `MANAGE_ACCESSES` holder one
Telegram line «Пароль скриньки {address} змінено — {who}, {HH:MM}» through the
offboarding kind `offboarding_due` (not mutable; no new secret or chat id),
after the commit and never with the password; a send that fails is logged and
the response still carries the password. Archiving a person whose `email` is in
the domain adds the step «Призупинити акаунт Google: {email}» (kind `google`,
assigned to whoever archived, due in 24 hours), and since «И-5c-fix» it is a
**hand step**: the person edits `workers.email` in «Мій профіль», so no button
acts on it. The step shows the address, who last changed it on the card and when
(the newest journal line «… пошту: 'old' на 'new'» that `self_profile` and the
dossier already write — the director checks it before suspending anything), and
the link `https://admin.google.com/ac/users?q={email}`; the director opens the
account there, presses «Призупинити», and ticks «Виконано». `suspend()` and
`POST /accesses/steps/{id}/suspend` are gone (404). `/restore` never unsuspends:
a cancelled list whose Google step was done says the account is still suspended,
and the owner re-enables it in the console. Before any write the target is read
back: the subject itself, worker 1's address and any `isAdmin` or
`isDelegatedAdmin` account are refused («цей акаунт не змінюється
автоматично»), as is an address outside the domain. Every refusal is a typed 409
(`WorkspaceRefusalError`, codes `workspace_no_key`, `outside_scope`,
`personal`, `not_found`, `protected`, `outside_domain`, `bad_address`,
`quarantine`, `failed`) whose sentence names the cause; with `QUARANTINE` set
nothing calls Google. **Ш-16, the owner's console steps:** (1) create the
service account for Workspace (not the Drive one), its JSON key into the secret
`GOOGLE_WORKSPACE_SA_JSON`; (2) in the admin console grant it domain-wide
delegation with the two scopes above; (3) create the dedicated admin user and
put its address in the variable `GOOGLE_WORKSPACE_ADMIN_SUBJECT`; (4) create the
organisational unit «Спільні скриньки» and move every shared mailbox into it —
and nobody's personal account; (5) create the custom role «Users: Read, Update»
and assign it to the dedicated admin **scoped to the unit «Спільні скриньки»**,
never to the whole organisation; (6) check from the site: a shared mailbox
rotates, and a personal account outside the unit is refused by Google with the
`outside_scope` sentence (the dedicated admin's own test account serves; an
address on a worker's card stops at the belt first). Without the file or the variable `workspace_admin.ready()` is false, the
steps carry no `auto`, and everything stays manual exactly as in «И-5b».
`PATCH /accesses/{id}` («И-5c») edits an access and its responsible person —
only the fields sent, a 422 when nothing differs — with one journal line naming
what changed. `tests/test_workspace_admin.py`; the `no_outbound_workspace`
autouse guard keeps every test off Google.

**The shared mailbox rotated by hand behind a link («И-5f», 30.10.2026 —
decision «В-45» ★ a, plan P-3).** The automatic path above stays in the code
and stays dark: `GOOGLE_WORKSPACE_SA_JSON` is never created, so
`workspace_admin.ready()` is false and no step carries `auto`; Ш-16 and the
billed admin user fall away. Why: the API path is a standing domain-wide
user-admin credential on the very server the security pass treats as the
attack surface (a taken server = every mailbox's password), for an act that
happens a few times a year and costs a person two pastes. The designed path:
archiving opens the step «Змінити пароль скриньки {address}» for a `mailbox`
access (the access's name when it has no address; other kinds keep «Змінити
пароль: {name}»), and the step's row, for whoever may act on it, is four lines
in order — «Згенерувати пароль»: `POST /accesses/steps/{id}/password`
(`offboarding.mailbox_password`, the assignee or `MANAGE_ACCESSES`, the step
open on an open list, the access a mailbox that is not `retrieve`) returns 20
characters from `secrets` (`workspace_admin.generate_password`) with
`Cache-Control: no-store` and writes nothing: no column, no journal line, no
log. The screen shows it once with «Копіювати пароль» and drops it after 60 s
or when the row leaves the screen; a second press is a new password. Then the
link to the mailbox in the admin console (`workspace_admin.console_url`, the
users list `https://admin.google.com/ac/users` when no address is recorded —
the `?q=` search form is the one «И-5c-fix» ships and was not checked against
a live console), then «Збережіть той самий пароль у сховищі паролів: запис …»
(the `bw` bridge «И-5d» stays deferred, so the vault paste is a hand step
too), then «Пароль змінено» — the ordinary `/done` under its real name, which
stamps `last_rotated_at`, `last_rotated_by_id` (migration `c4e7a2d9f316`) and
`rotation = 'manual'`, closes the holder row, and journals «Пароль скриньки
{address} змінено вручну за посиланням; {person}: «{step}» — виконано» —
the mailbox and the person, never the password. «Відмічено: пароль змінено»
on the card stamps the author too, and the registry row prints who. The
migration re-labels every `api_google` row `manual` (idempotent, counted; the
CHECK still admits `api_google`, the card no longer offers it), and the card
asks for the address of every mailbox, saying «ротація — вручну за посиланням
(рішення В-45)». `tests/test_accesses.py` («И-5f» block).

**A bundle's own section list — `roles.control_panel_sections` («Р-16»).** The
two rights above decide which sections a person *may* open; the list decides
which of those a bundle's panel *draws*. NULL is «every section the rights
open», the state of every bundle but one; the group leader's post base carries
`{main, printers, audit}` from `a7d2e9c4b163`. The list narrows and never
widens: a section still needs its own right, so a ticked section whose right is
missing is drawn by nobody. Check-session ships it as `sections`, the nav and
the global search filter on it, and the dossier's «Відкриває панель керування»
row names the overlap. It is edited in «Системні ролі» and «Права посади» by the
row «Розділи панелі керування» (`PanelSectionsField.tsx`), on the same PUT as
the rights with a three-way field: absent — left alone, `null` — every section,
a list — those and no others. The server stores it in nav order, journals it in
words («розділи панелі: усі, які відкривають права → Огляд, Принтери») and ends
nobody's session over it: it is not a right, and the next check-session reads
it. Three shapes are refused: an empty list (keeping a bundle out of the panel
is `ACCESS_CONTROL_PANEL`'s job, and the sentence says so), an id that names no
section, and any list on a bundle of rank 5 and above — the seventh guard below.
The ids are a copy of `NAV` in `nav.ts` (`role_registry.PANEL_SECTIONS`), and
`tests/test_panel_sections_edit.py` fails the day the two disagree.

Neither right is a ceiling. Both are ordinary rows in `role_permissions`, so the
owner puts either back with one tick in «Системні ролі» and no deploy.

**`DELETE_ACTION_LOGS` — a key that no longer opens a door («Р-9», the owner,
20.09.2026: «записи из журнала не должны удаляться»).** The route the right
promised at `c8f3d1a7b264` was `DELETE /director/action-logs/{id}`, the only one
in this application a `super_admin` was refused, because «Директор» is who the
journal is a record **of**. It removed one row by id, refused a «Журнал» line
with a 409 so nobody could tidy up their own tracks, and wrote a marker naming
the id, the type, the author and the day in its place. All of it is gone — the
route, `journal_retention.delete_entry`, the client call and the bin on every
row of «Журнал дій». No line leaves the journal by anybody's hand now.

The permission member stays, and its label says why: «Службовий ключ
«Програміста» — нічого не відкриває». It is the one right that separates
«Програміст» from «Директор», and the ladder is read as exactly that in two
places — `test_view_as.py`, where it is the right a director lacks and therefore
the reason a director cannot wear the programmer's screen, and
`test_hr_authority_and_programmer.py`, which pins the difference between the two
bundles as this single code. Deleting the member would rewrite that ladder,
which is not what the instruction asked for.

The monthly pass beside it is a different mechanism with a different shape — it
takes no argument and therefore cannot be aimed, it can only ever reach rows the
database itself marks cosmetic, and it answers to no right at all;
`docs/database.md` and `docs/shifts-and-exports.md` have it.

### Archiving splits off deletion

`DELETE_WORKERS` carried two acts that only share a button row: the archive,
which is reversible and keeps the payroll number reserved forever, and the
deletion, which frees the number for the next hire and cannot be taken back.
«Ця людина звільнилась» lands on the HR manager's desk first — she registers
everybody and keeps their cards — and the owner's ask of 28.08.2026 was that
she holds the first act without the second. `ARCHIVE_WORKERS` is seeded by
`d4b7e2a9c163` the same way `c3a8f1e7d420` was: by capability (every bundle
holding `delete_workers` keeps what it could already do) plus `hr` by code,
`ON CONFLICT DO NOTHING` so a right already ticked by hand in «Системні ролі»
does not fail the deploy. `POST /worker/{id}/restore` and `GET
/workers/archived` moved to the new right with it — the person HR archives has
to be somewhere she can bring them back from.

Two of the routes are one route. `DELETE /admin/worker/{id}` serves both acts,
told apart by `?mode=`, and `RequirePermission` cannot read a query parameter —
so the handler resolves the right itself and raises the dependency's own 403
wording. Neither right may gate the other's mode: both are ordinary
`role_permissions` rows a director can tick independently, so a bundle with
only `archive_workers` must archive and only that. The rank ladder is
untouched — HR archives workers and seniors, never management — and it grew a
mirror: `restore_worker` now refuses management below full authority too,
because restoring re-arms an account, and whoever may not put a foreman INTO
the archive must not hand back the login she cannot take away. The refusal
verbs name the mode («архівувати»/«видаляти»/«повертати»), so the journalled
403 says which door was tried. `tests/test_worker_archive.py` (the «Г5»
section) and the two structural pins in `tests/test_permissions.py`.

**Since «Ш-3» (the owner, 16.10.2026: «ничего не удаляется») `delete_workers`
is dormant**, the way `delete_action_logs` has been since «Р-9». The route's
default is `mode=archive`; `mode=delete` answers 422 «Людей не видаляють —
архівуйте з причиною. Архівна картка зберігає всю історію людини» before any
right is read, and the hard-delete branch is gone from `admin_archive.py`. The
only right the route reads is `archive_workers`, so a bundle holding
`delete_workers` alone opens nothing. The member stays in the enum and in the
seeded bundles (no migration); its label on «Права» says «Службовий ключ —
нічого не відкриває. Видалення людей вимкнено правилом власника 16.10.2026»,
and it sits in the group «Лише програміст» beside `delete_action_logs` — that
group is where the dormant keys sit, not who may hold them, so it is not in
`PROGRAMMER_ONLY_PERMISSIONS`. `?reason=` is `dismissed` (default) or
`duplicate` («Дубль реєстрації», stored as NULL — `docs/database.md`, «What is
never deleted»). `tests/test_worker_archive.py` (the «Ш-3» section).

### What the roster answers with, and to whom

Gating a screen is not gating a payload. `GET /admin/leaderboard` is the plant's people list and it is open to every `VIEW_ALL_LOGS` holder — every foreman, and HR. Its four pay rates were already gated on `FULL_AUTHORITY_RANK` (`api/routers/admin.py`) and have since left the payload altogether — nothing read them, so finding M-6 took the fields off the screens and the roster both; four columns beside them were not gated at all, and went to everybody: `stealth_reason`, `stealth_set_by_id`, `stealth_set_at`, `stealth_until` (audit 26.08.2026, finding H-3). The reason somebody is hidden is written by a director for a director; «на лікарняному, не поширювати» reaching a foreman's browser is the disclosure the feature exists to prevent, and it never appeared on any screen — it sat in the JSON.

**The rows, since «Ж-15c» (24.12.2026).** A hidden person's row does not leave the server for a reader below the stealth gate (`get_leaderboard_data` asks `core.stealth.stealth_mask`; no `viewer` = nobody hidden is answered). Until then every row travelled and the browser hid the hidden ones, so the names were in the JSON of every `VIEW_ALL_LOGS` holder. A hidden reader keeps their own row. The flags below stay on the rows that do travel: the screens of a reader at the gate filter on them.

The split is narrower than «gate the stealth fields», and deliberately so. The three **flags** (`is_hidden`, `is_hidden_from_status`, `show_in_status_when_hidden`; the fourth, «поза рейтингом» `is_hidden_from_rating`, left the payload with «M2-31» — its one reader was the TV board) stay ungated because `HRTab.tsx` filters the calendar on `is_hidden`: taking it away would silently put hidden people back onto HR's screen. Only the **paperwork** — why, by whom, when, until when — moves behind `full_authority`. All seven fields are already `.optional()` in `admin.api.ts`, so absence is a shape the client already handles. `get_leaderboard_data(db, full_authority=False)` defaults to the safe side, so a future caller that forgets the argument leaks nothing. `tests/test_leaderboard_rates.py`.

### Whose card a viewer may open («Р-27», pass 3, 08.11.2026)

`GET /api/v1/people/{id}/profile` (and `/people/me/profile`) is one read behind the drawer, the page and the phone's «Профіль», so its gate is the roster's, not a screen's. `services/person_profile.subject_for`: your own id, or `me`, is always yours; anybody else needs `SUBMIT_REPORTS` first, and then one of two doors. **The roster** - the person is in `foreman_service.get_allowed_workers(viewer)`, the same set «Явка» draws. **Off the floor** («Р-27k», 16.11.2026) - the person is on nobody's roster today for a reason `on_the_floor_today()` names, and the viewer already sees that kind of person in a list: archived needs `ARCHIVE_WORKERS` (the «Архів» chip); hidden needs `VIEW_ALL_LOGS` **and** rank ≥ `SUPERVISOR_RANK` (the leaderboard's own test for the stealth papers); a first day ahead and an outside partner need `VIEW_ALL_LOGS`. A person off the floor for two reasons needs both rights; a future hire waiting in the archive with no `archive_reason` (`not_yet_started`) is «not started», not «archived». The reasons are read in SQL as the negations of `on_the_floor_today()`'s own conditions, so the two cannot drift apart. A person on the floor but outside a senior's trade has no reason and stays refused. Every refusal - no right, no reason, no such id - is the same 403 and the same sentence, «Цієї людини немає у вашому списку явки, тому її картка вам недоступна. Її бачить той, хто веде її зміну, і керівник зміни.», and a viewer past the gate runs both reads either way, so nothing in the answer tells a missing id from a hidden person. An off-the-floor card carries `off_roster: {reason, since, archive_reason}` (`archived` → the Kyiv date of `archived_at` and the stored code, so a failed trainee is named «Не пройшов стажування» rather than «архів»; `not_started` → `starts_on`; `hidden` and `partner` → null; archived, hidden, not_started, partner is the order the card names one in), `today: null` and `foreman: null` - the day is not read for them. A path id outside 1…2³¹−1 is refused with the same 403 before any read, since bound into SQL it would overflow `workers.id` into a 500. The `SUBMIT_REPORTS` gate is not decoration: for a viewer with no trade the roster read returns the whole plant, so without it a plain worker could read every colleague's card. Inside an allowed card each key has its own right and arrives `null` without it: rates `EXPORT_SALARY` (or your own), the month your own only, the journal by `worker_journal.journal_reach` («Ж-14»: `VIEW_ALL_LOGS` and `VIEW_ACTION_LOGS` or `VIEW_PEOPLE_LOGS`, the latter never reading «Права») with its sensitive lines behind `EXPORT_SALARY` and its access lines behind `MANAGE_ACCESSES`; `page` says whether `ACCESS_CONTROL_PANEL` lets the viewer open `/panel/people/:id`. Both routes refuse a table session and are rate-limited (`person_profile`, 240 per 10 minutes). Consequence worth knowing: «HR» holds `LEAD_EVERYONE` but not `SUBMIT_REPORTS`, so HR is refused other people's cards today. `tests/test_people_profile.py`.

### The registry, and why an empty table is survivable

`core/role_registry.py` holds the snapshot. `BUILTIN_ROLES` in that module is a **complete, working access map** — it ships in the image, the migration seeds the table from it, and every lookup falls back to it when `roles` is empty or unreadable. A wiped table is a factory running on this morning's rules, not a factory nobody can log into. `refresh_roles` also keeps the last good snapshot when the query *raises*: a database hiccup must not demote every logged-in manager for the length of one request.

`permissions_for()` stays **synchronous** and reads that module-level snapshot — six call sites (`RequirePermission`, `/session`, the websocket subscribe check, `printer_service`, `stats_service`, `foreman.py`) have no database session to hand.

**This assumes one backend replica.** The API refreshes after every write and on a 60 s scheduler job; `auth_bot.py` is a separate process and catches up through `ensure_roles_fresh` (same 60 s TTL). A second API replica would need a version key in Redis to invalidate the other process's cache. Today there is one.

### The seven guards on editing a bundle

Rights that are data can be switched off with a click, including the click that locks out the last director. `services/role_service.py`:

- **«Директор» (`super_admin`) keeps a floor, not a wall.** It used to be uneditable outright, and the owner could not tick a box on it (21.08.2026). It is an ordinary bundle now except that `ACCESS_CONTROL_PANEL` and `MANAGE_SYSTEM` cannot be unticked, its rank cannot be lowered, and it cannot be deleted — take those away and there is nothing left to recover the plant with. `GET /admin/roles` ships the pair as `locked_permissions`, so the greyed checkbox and the check that refuses come from one list.
- **You cannot hand out a right you do not hold** — otherwise anyone assembles a bundle stronger than themselves and then wears it.
- **You cannot create or edit a bundle above your own rank, and at your own rank only with full authority.** The same ladder `canManageRank` already applies to people: rank 6 manages rank 6, everyone below is strictly downwards. It used to be strictly downwards for everybody, which is what shut the holder of a rank-6 bundle out of the bundle he was wearing.
- **A bundle somebody wears cannot be deleted.** The FK is RESTRICT, so this survives a hand-written UPDATE too.
- **Revoking a right bumps `token_version` for every holder** — including the actor, now that a director may edit the bundle on their own back. A right taken away at 16:00 that keeps working until the cookie expires is not taken away; and the answer carries `session_refreshed` with a replacement cookie in the same response, the same repair a self role change already has.
- **A maintenance key may end up only on a bundle at rank 6** (`TOP_TIER_ONLY_PERMISSIONS`, «К-N15b», 12.09.2026; `erase_labels` joined it with «П-8» on 20.09.2026 — the two members today). The guard reads the rank and the rights **together**, and about the state the edit would end on, because ticking the key onto a rank-3 bundle and walking a rank-6 bundle that holds it down to rank 5 leave the same row in the same place. It is computed before the first write, like every other guard here: one placed after the rights DELETE/INSERT would be leaning on the rollback to undo a change it had already issued. The refusal names the repair both ways — «Зніміть це право або підніміть рівень набору до 6».
- **A bundle of rank 5 and up carries no section list** («Р-16», 24.09.2026). «Керівник зміни» and above see every section their rights open, now and later; asked, like the maintenance key, about the rank the edit ends on, so walking a narrowed rank-4 bundle up to 5 is refused until the same save sets the list back to «Усі, які відкривають права» — which is what both editors send on their own when the rank crosses the line.

`GET /admin/roles` ships `viewer_rank` **and** `viewer_permissions` so the panel can grey a checkbox out instead of letting the save come back 403 — the client never guesses the viewer's rights from their role code.

### Sets derived from the registry, not from lists

`MANAGEMENT_ROLES`, `PASSWORD_2FA_ROLES` (a superset — `senior` logs in with a password and is not management) and the rank ladder all read the registry now, so a new bundle takes effect without editing a list.

Notification audiences follow the same rule with one deliberate exception. Most are derived from a **right** (`roles_with(Permission.X)`). Shift paperwork — submitted, recalled, disputed — is derived from **rank** (`SUPERVISOR_RANK`, `supervisor_roles()`), because no right separates «Керівник зміни» from «Бригадир» in that direction: a foreman holds strictly *more* rights (`DELETE_WORKERS`) and still must not be told about every brigade's paperwork. The audience is «Директор», «Програміст» and, since 05.09.2026, «Керівник зміни» — which is the threshold paying for itself: the bundle joined the audience by being seated at rank 5, and no list of codes moved with it. `supervisor_roles()` reads every row in the registry, post bases included, so the two hidden clones the same migration made for the posts «Директор» and «Керівник зміни» (ranks 6 and 5) are in it too — nobody wears them today, and whoever is registered onto one of those posts later belongs in this audience anyway. The number is **5** since `c8f3d1a7b264`: it was 4, and leaving it there while the HR manager rose to that rank would have added her to this audience and to four other things, silently. `tests/test_role_registry.py` pins both halves.

### The last five hand-kept lists, and why an alarm is not a mailing

The shift notice was moved onto `workers_with_permission` in August. Five other places were not, and the audit of 26.08.2026 found them (M-7, M-8): `telegram_service.admin_chat_ids` (every scheduler alarm), `stealth_expiry` («стелс закінчився»), `broadcast_service` (the management announcement), `auth_bot` appeal recipients, and `export_job._admin_chat_ids` (the evening export result — this one was missed by the audit's own sweep, because it hides behind a helper name rather than sitting at the call site).

Each named its audience with a literal `system_role` comparison, which in a system whose point is that the owner builds bundles at runtime is a guess about the access map rather than a reading of it. The rights chosen preserve today's audience exactly — `MANAGE_SYSTEM` for the two alarms, `SUBMIT_REPORTS` («runs a brigade») for the announcement, the appeals and the export result — because widening or narrowing who hears something is the owner's decision, not a side effect of a repair. Two of the lists had never filtered `archived_at` either, so an appeal about today's shift went to a foreman who left in March. `auth_bot` reaches the same registry through `ensure_roles_fresh`, so a bundle created in the panel is honoured by the bot within the cache TTL.

The swap raised a question the old queries never had to answer. `workers_with_permission` skips anyone in stealth, because stealth promises «розсилки» among what it hides — but the two MANAGE_SYSTEM sites are **alarms**, not mailings, and a hidden director is still the director. Hence `skip_hidden=False`, which lifts exactly that one filter: a chat id is still required, and somebody who left in March is still not on call. The stealth-expiry notice is the sharp case — it is *about* stealth, and the hidden director who ordered one is precisely who must hear that it lapsed.

The same audit found the bot **authorizing** by role code as well as addressing by it: `/shout`, which is the plant's loudspeaker, and the button that sends a submitted report back to draft. Both now ask `permissions_for(worker)` for a right — `SUBMIT_REPORTS` and `MANAGE_SYSTEM` respectively, the second being the bot's twin of `POST /director/timesheet/{date}/reopen`.

The scan of 04.09.2026 found a third question of that kind, and this one had no gate at all (M2-19-8): who may *send* an appeal. `/start appeal_5` is typed by hand and opened the appeal stage for whoever typed it; `process_appeal_step` then looked the sender up, and when the chat belonged to nobody it broadcast the text to every foreman in the plant over the name «Невідомий бригадир». All three doors — the deep link, the inline button under a complaint, and the broadcast itself — now go through `_brigade_leader`, which asks for `SUBMIT_REPORTS`: the same right the recipient list is built from, so the people who may send an appeal are exactly the people who receive one. The deep-link branch is gated rather than deleted, because such a link may be in circulation outside this repository and a foreman following one should meet a sentence naming the repair, not silence.

`tests/test_notifications.py` pins the mailing/alarm split and carries a structural check that fails if a sixth literal list appears; `tests/test_auth_bot.py` carries the same check for the bot, plus a bundle a director could have built this morning proving both halves.

Cookies carry `Secure` on the plant since 18.09.2026 (`COOKIE_SECURE=true`, step 4 of `docs/https-runbook.md`). The code default stays `false`, so a local http stack keeps its login.

Wherever the flag is off the backend **says so on every start**: `session_security_warnings()` logs that the session cookie crosses the plant network in clear text, and, separately, that a management session lasting more than `LONG_SESSION_WARNING_DAYS` (7) is that many days of an intercepted cookie still working. The default now sits exactly on that line and so the second warning is silent — it is there for a plant that raises the variable. `secure=True` over plain HTTP means the cookie is never sent at all, so the first one is a setting, not a bug. The runtime's job is to keep saying which trade is currently in force, in the place the person who can change it will read.

## Who may edit whom (rank)

Permissions say what a role may *do*; its **rank** says *to whom*. Rank is a column on `roles`, read through `role_rank()`; it guards `update_worker_profile`, `update_worker_role`, `set_worker_elite` and `remove_worker` through `_assert_can_manage`, and it guards bundle editing itself (see above). `Frontend/src/lib/roles.ts` still carries `SYSTEM_ROLE_RANK`/`canManageRank`/`canAssignRank`, but as the **shipped fallback**: every screen that can reach `GET /admin/roles` takes ranks and labels from the server, and only the login gate and the pre-fetch render fall back to the static map. Ranks are comparative-only and never persisted in a token, so renumbering is safe within one deploy.

**At `FULL_AUTHORITY_RANK` (6) an actor manages peers as well as subordinates** — owner decision. From that rank up they may hand out any bundle up to their own, their own included. Below it the strictly-below rule still stands, and it is not decoration: since Д1 a post **is** a bundle — changing somebody's post applies that post's base through `apply_post_rights` — so rewriting a colleague's post rewrites his rights and his rank with them, and foremen free to do that to each other have a ladder to self-promotion. The rule leans on the ladder for this and no longer on a list of post names: «Директор» and «Керівник зміни» are dangerous to hand out because their base bundles stand at rank 6 and rank 5, which is a fact `assert_can_manage` can read, and not because their spelling was written down somewhere.

The rule was written when two shipped bundles stood on rank 6 and neither could correct the other. That pair was «Директор» and «Керівник» — one bundle under two names — and `e5b2c8a41f36` retired the duplicate, but the step did not empty out: «Програміст» was seated there the next day for the same reason equals must manage equals, so «Директор» and «Програміст» share it today. The rule is about the rank and never about those two particular names, and the plant can seat a third bundle beside them from the panel any morning.

**Except a programmer («Х-3», 07.10.2026).** The owner: «самая главная роль это программист, после
программиста идет директор, и потом управляющие смены». At rank 6 `can_manage` keeps peers
correcting peers, with one exception: nobody but a programmer edits a programmer's card, and the
`programmer` bundle is granted by a programmer only — «Набір «Програміст» призначає і змінює лише
програміст» (`PROGRAMMER_ONLY_REFUSAL`). So a programmer manages a director and a programmer; a
director manages a director and never a programmer; the shift lead (rank 5) manages everybody below
rank 5 and nobody beside or above him.

This is a **reversal of the original strictly-below-everywhere design**, which left a plant with two directors unable to correct either of them — neither could demote, re-post, or remove the other. Do not "fix" the equality back. What survives it:

- **You cannot delete yourself** (400), and **your own role moves sideways or not at all**: from `FULL_AUTHORITY_RANK` you may assign yourself another bundle of the *same* rank — which hands out nothing and takes nothing away — and nothing else. Below that rank, and in either direction, only somebody else can move you. The point of the rule is the downward half: nobody may strip their own authority and leave the plant with no one able to give it back. It was an outright ban until 19.08.2026, which left the plant's only «Директор» unable to reach the peer bundle beside him at all; the dossier now offers exactly the roles the server will accept, so the refusal is not something the director has to discover by being refused.
- **The very first account (`super_admin` with `id == 1`) can never be deleted** — the last line of defence if two directors turn on each other. The frontend mirrors exactly this condition; it used to disable the delete button for *every* «Директор», which the backend never did.
- Promotion into `PASSWORD_2FA_ROLES` still needs Telegram linked first, and every role change still bumps `token_version` — the actor's own cookie is reissued in the same response rather than exempted from the bump (see «Session revocation» below). **Neither holds since «Х-4» (08.10.2026):** a promotion lands on the pending state and the person links the bot from the promotion screen, and a move bumps `token_version` only when it takes something away (see «The promotion that keeps the session»).

The power is mutual and has no undo short of database access. `tests/test_role_changes.py`, `tests/test_worker_removal.py`, `tests/test_specializations.py`.

### A door by rank: «Розподіл персоналу» («И-6», 08.10.2026)

`core/security.RequireRank(rank, refusal)` is the third kind of gate beside `RequirePermission` and `RequireAnyPermission`: it refuses below a rung of the ladder whatever is ticked on the card, with the sentence it is given, and `tests/test_route_gates.py` counts it as a gate. Two pages use it. The second is «Зберігання даних» («Ш-5», 16.10.2026): `GET` and `PUT /api/v1/director/retention-windows` and `GET …/retention-windows/preview`, behind `RequireRank(SUPERVISOR_RANK, «Вікна зберігання даних змінюють керівник зміни, директор і програміст»)` — the owner named the three posts, so a person below rank 5 holding `manage_system` sees «Система» without the card and one line in its place, and the «Права» tab says under `manage_system` «Вікна зберігання даних — з рівня керівника зміни.» (`tests/test_retention_windows.py`). The first is the personnel board, `GET` and `PUT /api/v1/personnel/board` (`api/routers/personnel.py`), both behind `RequireRank(SUPERVISOR_RANK, BOARD_REFUSAL)`: «Керівник зміни», «Директор» and «Програміст», the owner's answer of 07.10.2026 (Batch Х, question 1 — the plan had said rank 6). A right would be one more tick in «Права посади» that must never be ticked below rank 5; a rank cannot be ticked, so there is no permission, no seed and no migration. Under view-as the door reads the viewed person's rank, as every door does. The save has its own bucket, `personnel_save`, 300 per 600 s per cookie subject — the plant reaches the server from one address. The page says the same refusal before it asks anything (`PersonnelBoard.BOARD_REFUSAL` is the server's sentence word for word), and the control panel draws it as the section «Розподіл» from rank 5 only (`NavItem.minRank`, «И-6e», 16.10.2026; until then a link at the bottom of «Мій профіль»). The cards' marks for today read the roster's `GET /director/shifts/live-attendance` under `VIEW_ALL_LOGS`, which rank 5 and up hold by the bundle rule; a bundle without it gets the board without the marks, and the page does not ask. `tests/test_personnel_board.py`.

### The programmer's door («И-1», 18.10.2026)

`core/security.RequireProgrammer(refusal)` is the fourth kind of gate, and `tests/test_route_gates.py` counts it beside the other three. «Директор» and «Програміст» share rank 6, so `RequireRank` cannot tell them apart; the programmer stands above by role code alone («Х-3», `services.admin_authority.wears_programmer`: `system_role == "programmer"`), and this door asks exactly that and nothing else — no tick in «Права посади» opens it and no rank reaches it. A right was the alternative and was rejected in the design: a tick in the matrix that only one bundle may ever hold, seeded by a migration of its own, to serve one card. Under view-as `get_current_user` answers the viewed person, so a programmer looking through a director's screen meets the director's refusal, as at every door. The import of `wears_programmer` is inside `__call__` because `services.admin_authority` imports `core.security`.

One page uses it: the backup card in «Система» — `GET /api/v1/director/backup`, `POST …/backup/run`, `POST …/backup/download` and `GET …/backup/download/{token}`, all behind `RequireProgrammer(«Резервні копії бази робить і завантажує лише програміст»)` (`docs/backups.md`, «From the panel (И-1)»; `tests/test_backup_panel.py` refuses «Директор» and «Керівник зміни» on all four). The frontend draws the card for `viewerRole === 'programmer'` only. Two lessons from its review (19.10.2026) apply to any door of this kind: put the `RateLimit` in the route's parameters **after** the gate, not in `dependencies=[…]` (which FastAPI resolves first), or somebody else's refused calls spend the holder's bucket; and a GET that hands out something the journal should name the real actor for must refuse under view-as itself (`viewing_as_of(request)`), because the mode lets every GET through as the viewed person.

Both lessons were missed again by «ЗК-1» and repaired after its review (07.12.2026). The upload `POST /auth/profile/requests/{id}/files` and the read `GET /auth/profile/requests/files/{id}` carried their buckets in `dependencies=[…]`, so a call with no cookie spent them, and the read was counted by the address the whole plant shares: both buckets are now route parameters after the gate, counted by the person behind the cookie (`cookie_worker_subject`), and a call without one is answered 401 with no counter touched. And the cabinet's list handed the author's bug reports to whoever looked through the author's screen, although a bug report is `ANSWER_BUG_REPORTS`' alone (the programmer): under view-as `GET /auth/profile/requests` leaves out the `bug` rows and the file route answers a bug report's file with the same 404 as a missing one (`tests/test_staff_requests.py`, `TestFileBuckets`, `TestViewAs`).

### Two doors onto one field: the post editor («Р-15», 24.09.2026)

`PUT /admin/worker/{id}/specialization` is the one route in the system behind
`RequireAnyPermission`. `REGISTER_WORKERS` is the door it has always had: the
whole card, the whole plant, every post in the dictionary. `ASSIGN_TRADE_POSTS`
is the door added for a senior, and it opens **one field, for his own people,
onto the posts his own section of the floor is worked under**. The owner, on
20.09.2026: a senior welder should be able to make his own welder a welder
without walking to the foreman — and he should not be able to do anything else.

A gate can only say yes or no, so which door this was is decided a second time
in the service. `update_worker_profile` asks for `REGISTER_WORKERS` in the
caller's effective set; a holder walks through the wide door and nothing below
applies to him (taking the wide door back from somebody who also holds the
narrow one would make the narrower right a demotion instead of an addition).
Everybody else meets `assert_may_assign_trade_post`, which asks four questions
in the order a person meets them, each with the repair in the same sentence:

1. **Is this only the post?** The payload may carry `specialization` and
   `keep_overrides` and nothing else, and the post must be a real one —
   clearing it takes a person off every roster, including the one that admitted
   the caller. Otherwise: «Ви змінюєте лише посаду…».
2. **Does the caller lead a section at all?** `foreman_service.print_reach_of`
   answers, and only `trade` passes: a `plant` reach belongs to somebody who
   holds `VIEW_ALL_LOGS` and is therefore management, and `no_trade` is a post
   that leads nobody however the bundle was ticked. Otherwise: «Ваша посада не
   веде жодної ділянки…».
3. **Is this person one of his?** `foreman_service.reaches` — the same function
   the print route uses. A senior who sees a welder in his print picker and is
   then refused that welder's post would be reading two definitions of his own
   section, and neither screen could tell him which one the plant means.
   Otherwise the refusal names the person.
4. **Is this post one his section is worked under?** `trade_line_posts` — the
   live post dictionary filtered twice: the trade from `core/print_roles.py`
   (the map that already decides which sticker series a post prints in), and
   rank 0 from the post's own base bundle. So a senior welder may assign
   «Зварник» and not «Старший зварник»; a senior solderer may assign both
   «Паяльщик» and «Паяльщик конекторів», because that post was split off for
   the pay tier and not because the trade changed. A post on his own section
   but above him gets its own sentence, because «не ваша ділянка» would be a
   lie and would send him looking through the list for a post that is on it.

The rank ladder above still runs first and still runs afterwards: a senior
never reaches a card he may not manage, and `apply_post_rights` refuses a base
at or above his own rank in any case. The narrow door exists so that the
refusal a senior actually meets names something he can act on.

The right is seeded by `a7d2e9c4b163` to «Старший», to every `is_post_base`
clone of a senior post — the shape every senior appointed since Д1 actually
wears — and to the three bundles at rank 5 and above, which could already do
all of it through `REGISTER_WORKERS`. `tests/test_trade_post_door.py`.

**Seniors no longer hold it («Х-7», 07.10.2026).** The owner: «старшие не должны иметь возможности
изменять профессию и специальность». `d4a8f2c6e917` removes it from «Старший» and the two senior
post bundles; it stays on the three bundles at rank ≥ 5 and as a per-person tick, and the door
works as written for whoever holds it — question 2 now reads the «Х-6» reach, where `plant` is
`LEAD_EVERYONE` and not `VIEW_ALL_LOGS`. Without the right the senior's cabinet shows «Посаду
змінює бригадир або відділ кадрів» where the post control was.

### An outside partner is not on the ladder («У-1», 02.10.2026)

The order manager from Dnipro places and corrects orders and is not staff: no
attendance, no table, no pay, no roster, no TV. The rank ladder has no word for
«not staff», and it is the wrong word anyway: a rank-0 bundle is one that any
foreman may register a card into and any director may re-post or re-tick. So
the post «Менеджер замовлень» (`order_manager`, seeded by `e5b8c2f7a931`) wears
a bundle marked **`roles.is_external`**, and the flag is read in three places.

**Who may touch it.** `Permission.ASSIGN_EXTERNAL_POSTS` («Призначає посади
зовнішніх партнерів») is held by «Програміст» alone — the director included
does not hold it, the `DELETE_ACTION_LOGS` precedent. One predicate,
`admin_authority.external_refusal(actor, *bundle_codes)`, answers «Посаду
зовнішнього партнера призначає і змінює лише програміст» at four doors,
because the ladder has no single one:

1. `role_grant_refusal` — onto the post and off it (a director moving the
   partner to «Працівник» is refused too);
2. `can_manage` / `assert_can_manage` — every card edit, archive and password
   reset of a wearer; oneself excepted, so the partner edits his own profile
   the way anybody does;
3. `admin_posts.assert_registrable_bundle` — registration, the one door the
   ladder never guarded: a foreman with `REGISTER_WORKERS` would otherwise mint
   the post;
4. `role_service.update_role` — «Права посади» on the bundle itself, read from
   the row and not the registry, so a director cannot tick `VIEW_ALL_LOGS` onto
   it.

**Where he is not.** `employment_dates.on_the_staff()` — the wearer's bundle is
not an external one, a subquery on `roles`, so it holds whatever the registry
snapshot says — sits beside `on_the_books()` on every list of the floor: the
foreman's and the print roster (`on_the_floor_today`),
«До заповнення» and the «Працівники» sheet of the day export. HR «Люди» keeps
him, because the programmer has to find the card: `/admin/leaderboard` ships
`is_external`, and `PeopleList` puts him last under «Зовнішні партнери».
«Огляд» and the HR tablet's «Штат» leave him out client-side.

**What his browser is told.** Rank 0 with `is_external` — not rank 5, which
would have bought the landing and pulled him into the shift alerts that read
`supervisor_roles()` with no rights check and cannot be muted.
`/foreman/check-session` answers `landing = control_panel` when the session
holds `ACCESS_CONTROL_PANEL` and is rank ≥ 5 **or** external, and ships
`is_external`; the panel then offers no «Кабінет працівника» and names him from
the session (`full_name`), because the roster it used to read the name from is
behind `VIEW_ALL_LOGS`. `useDirectorData` asks each of its seven reads only
when the right that read's route checks is held (five on `VIEW_ALL_LOGS`, two
on `VIEW_WAREHOUSE`) and opens the dashboard socket only on `VIEW_ALL_LOGS` —
before, the partner's panel fired seven requests the server refused and, off
the LAN, knocked on a socket the handshake refuses every five seconds.

Under the registry's shipped fallback (an empty `roles` table) the bundle is
unknown and resolves to «Працівник» with no rights — the panel stays shut,
which is the safe side. `tests/test_external_post.py`.

**His one section** («У-2», 02.10.2026). «Замовлення» opens on
`MANAGE_ORDERS`; every route under `/api/v1/orders` checks it, and
«Відвантажено» alone needs `APPROVE_ORDERS`, which only «Директор» and
«Програміст» hold. The article picker reads `GET /orders/articles`, not the
catalogue: `/director/batteries` is `VIEW_ALL_LOGS`, which he must not hold.
Off the plant's LAN the dashboard socket is refused to him, so the section
polls every 30 s and on focus; the plant's panels refetch on the socket's
`orders` push. Telegram is his live channel — the four order kinds below reach
him wherever he is. Rows, rules and files: `docs/orders.md`.

### The partner reads the floor: `view_floor` («ЗВ-4», 10.12.2026)

**The right.** `view_floor` «Бачить цех наживо» (`Permission.VIEW_FLOOR`,
behind the panel's door) is the first **external-only** right:
`role_registry.EXTERNAL_ONLY_PERMISSIONS`. It stands on an outside partner's
bundle (`roles.is_external`) and nowhere else, so «every right» for the
director, the shift lead and the programmer now reads «every plant right» —
none of them holds it, and `tests/test_permissions.py` pins the exception. No
bundle ships with it and no migration seeds it: the programmer ticks it onto
the partner's bundle in «Посади» and takes it back the same way.

A cross-table CHECK cannot say «this row's bundle is external», so the rule
is held in four places, each refusing in the one sentence
`EXTERNAL_ONLY_REFUSAL`:

- `role_registry._read_roles` drops it from a non-external bundle as it loads
  the live map, so a `role_permissions` row written past the service opens
  nothing;
- `security.permissions_for` drops it from any staff card, a stray
  `granted_permissions` deviation included;
- `role_service.create_role` refuses it (a created bundle is never external)
  and `update_role` refuses it on a non-external bundle;
- `admin_rights.set_worker_permission` refuses it as a person's deviation —
  it is a bundle's right, never one person's — and `seed_post_bundle` does not
  copy it.

The ordinary rule «you hand out only what you hold» has one written
exception: a holder of `assign_external_posts` (the programmer) may tick it
without holding it — `admin_authority.grantable_rights`, which also feeds
`viewer_permissions` to «Системні ролі» and «Права посади» so the row is not
greyed as «Цього права немає у вас». The catalogue flags the row
`external_only`; the bundle editors grey it on a plant bundle with the
server's sentence, and a person's card always greys it with the same sentence
(`blocked`).

**The read.** `GET /api/v1/floor/live` (`api/routers/floor.py`,
`services/floor_live.py`) asks two questions at the door: the right, and that
the session's bundle is external — a staff session never reaches the service
whatever its rows say. The response models are the allowlist: every key is
declared and built by name, and `tests/test_floor_live.py` lists them
literally. The plant's own reads are not opened to `view_floor` and never
learn to strip fields for a second audience. He reads:

- the hall plan (items with a fixed payload allowlist — a zone's default posts
  stay out; no editor's name) and per table its code, name, kind, whether it
  is on, the sitter's name, the article of its last counted scan today, and
  the count of its main stage today with the stage's word («спаяно 46»);
- each foreman's state in three words — «здав» (closed or exported), «не
  здав» (a draft), «немає зміни» — and «на зміні N» with the names, from the
  statements handed in only: a foreman's draft is his until «Зберегти зміну»;
- every material with its quantity, and per order in work what it lacks
  (`order_stock.answers`, the answer the order page already gives him).

No hours, reasons, comments, phones, rates, journal or cards, and no person's
id. A hidden or archived person — a sitter, a foreman, a name on a statement —
reads «приховано» with no condition, through one mask for every part
(`floor_live._name`, `is_masked_for`). An archived person reaches it only as a
sitter still bound to a table: the two director boards «На зміні» reads leave
him out («Р-8»), so he is neither named nor counted there: the service
takes no reader and masks as for one below the stealth gate (`viewer=None`),
because `sees_hidden` is rank alone and a partner's bundle raised to rank 5
must not lift it (S1). People are ordered «посада → прізвище → id»
(`spec_order.sort_workers`).

No free hall text (S2, 10.12.2026): a caption item (`text`) is left out whole
and no item carries a `text` key; a table is named by its `workplaces` row; the
label typed on a wall, a door, a window, a room, a rack or a fixture stays out.
A zone's name is the one typed word the partner reads — whoever names a zone
names it for him too.

**The panel.** No eleventh section (P-127): the source `floor` mounts three
read-only parts at the plant's own places — «Огляд › Сьогодні», «Огляд › Зал»,
«Склад › Залишки» — each shut wherever the plant's part opens (`unless`), and
outside the bundle's narrowed list. They share one cache entry polled every
30 s (`useFloorLive`); there is no socket for him. The hall's tiles carry the
name and under it the count; the plan draws the same two lines, and zoomed out
below `TWO_LINES_MIN_SCALE` it keeps one, chosen by «Імена · Штуки».

### The office posts and their key («БХ-1», 13.11.2026)

The sixth post group is `office`, «Інше»: the posts that run the office rather
than the floor — «HR-менеджер» (`hr_manager`, moved from management),
«Бухгалтер» (`accountant`, new), «Менеджер замовлень» (`order_manager`, the
outside partner, moved there) and «Менеджер замовлень заводу» (`order_clerk`,
new — the partner's rights without `is_external`, for somebody on the staff who
places the plant's own orders). `b8d4f2a6c913` widens the CHECK to six groups,
moves the two posts, seeds the rest and refuses its own downgrade while anybody
wears one of the new posts or bundles. The group has no default post: a trainee
never graduates into the office (`trainee_promotions` and the post card both
say so).

**«Бухгалтер» is a builtin bundle**, `accountant`, rank 4 beside `hr`,
management, long session, `display_order` 55, and the post of the same code
points at it. Three rights — `access_control_panel`, `view_all_logs`,
`export_salary` — and two sections, «Люди» and «Оплати»: she reads people and
cards, pays and voids a day and a premium, and changes nothing else (no
registration, archive, rights, posts, accesses). Like HR she does not mark her
own day (`SELF_MARK_EXCLUDED_ROLES` / `_POSTS`). Her landing stays HR's until
«БХ-2» moves it onto «Оплати».

**Who changes how the plant pays («БХ-2a», 10.12.2026).** Paying by the rules
and writing them are two rights now. `Permission.MANAGE_PAY_RATES`, «Ставки та
правила оплати», sits in the pay group right after `export_salary` and requires
it and `access_control_panel`. It gates the rates list's writes, a person's own
rate, the premium settings, «Виплати ведуться з», paying days at a typed
amount (`rate_override`) and — beside `correct_production` — the «КЯ-12»
norm-balance reset, which raises the premium (the routes:
`docs/shifts-and-exports.md`, «Who changes how the plant pays»); reads, paying
and voiding a day and a premium, the workbooks and the worker requests stay on
`export_salary`. The builtins holding it are «Директор», «Програміст», «Керівник
зміни» and «HR-Менеджер» — every builtin with `export_salary` except
«Бухгалтер», whose screens draw those controls disabled with the reason
«Змінювати ставки може той, хто має право «Ставки та правила оплати»» (named
after the right since «БХ-2c»: «HR-Менеджер» holds it too).

`e4b8c2f6a917` seeds it on every bundle that holds `export_salary` except the
builtin `accountant` — post bundles and hand-made ones included, `ON CONFLICT DO
NOTHING`. A person with `export_salary` in `granted_permissions` (and neither
right in the bundle) gets `manage_pay_rates` granted too; a person with
`export_salary` revoked whose bundle just got the new right gets it revoked as
well, so nobody wakes up writing rates they cannot read. Each arm prints its
«[МІГРАЦІЯ]» count. The downgrade strips the bundles and both arrays, counted.
`scripts/check_migration_repairs.py` [87/89] proves it on a planted database.

**Three more doors and one hard pair («БХ-2c», P-194, 11.12.2026).** A post's
rate link (`PUT`/`POST /admin/specializations`, a `pay_rate_id` that moves or
is not the default: `admin_posts.POST_RATE_REFUSAL`), a battery norm (a card
save that moves one, a new card, an import that writes one:
`battery_norms.NORM_RIGHT_REFUSAL`) and a per-post bonus on a battery
(`director_batteries.BONUS_RIGHT_REFUSAL`) ask for `manage_pay_rates` beside
`manage_posts` and `manage_system`, checked before anything of the request is
written. Appointing a person to a post on another rate stays with the assign
rights. And `manage_pay_rates` does not act without `export_salary`
(`permissions.HARD_REQUIRES`): `permissions_for` drops it when the payroll is
missing, whichever way, and giving the payroll back brings it back. The
person's rights payload carries `not_acting`, the rights the stored state
switches on that a pair holds back (`security.held_back_by_hard_pairs`); the
tab draws them on with the hint, and `set_worker_permission` calls a press a
no-op when the STORED switch already stands as asked. One pair,
not the whole map: the census of 11.12.2026 found `hr` and «Груп лідер» holding
rights without the door by design. The routes and the panel:
`docs/shifts-and-exports.md`, «Who changes how the plant pays».

**Who appoints.** `Permission.ASSIGN_OFFICE_POSTS` («Призначає офісні посади»,
relabelled «Призначає посади з правами» and widened by «Ж-13», below)
is held by «Директор», «Програміст», «Керівник зміни» and the post «Груп лідер»
(seeded by code on the three builtins, on the group leader's post bundle, and on
every other non-external post bundle at rank ≥ 5, because the supervisor rule
says such a bundle holds every right outside `PROGRAMMER_ONLY_PERMISSIONS`). HR
does not hold it: the head of HR sees «Інше» greyed in both pickers with the
reason «призначає керівник зміни або груп-лідер» and is refused at the server
with «Посади групи «Інше» призначає керівник зміни, груп-лідер, директор або
програміст». An office post is a post of group `office` whose bundle is not
external; `order_manager` stays behind `ASSIGN_EXTERNAL_POSTS`, the programmer's
key, and the key here never reaches it.

The key alone puts a person on an office post and moves them between office
posts; moving them off «Інше» onto any other post takes `REGISTER_WORKERS`
besides the key (fix of 13.11.2026, asked in `update_worker_profile`). Without
it the key was the register right's post half in two steps — a person below the
holder's rank onto an office post, then off it onto any post strictly below that
rank, so a rank-5 key-only bundle could make a group leader. A key-only caller
reads «Ви призначаєте лише посади групи «Інше». Перевести людину з посади цієї
групи на іншу може керівник зміни, груп-лідер, директор або програміст.» The four
seeded holders of the key (director, programmer, shift lead, group leader) all
hold `REGISTER_WORKERS` as well, so the rule bites only a key-only bundle — a
post base the plant made at rank ≥ 5, which `SUPERVISOR_POSTS_ARM` hands the key
without the register right.

The key is asked at the same four doors as the partner's
(`admin_authority.office_refusal`): `role_grant_refusal` (onto the post and off
it), `admin_posts.assert_registrable_bundle` (registration),
`admin_people.update_worker_profile` (the card's «Посада» — a post move into or
out of «Інше» is decided by the key and not by `_same_rights`, which would
otherwise repoint the bundle in silence) and `role_service.update_role`
(«Права посади» on a bundle only office posts point at). A holder without
`REGISTER_WORKERS` may change only the post field, and only onto an office post
(«Ви призначаєте лише посади групи «Інше». Іншу посаду призначає бригадир або
відділ кадрів.»); `PUT /admin/worker/{id}/specialization` admits any of the
three keys.

**The ladder, lifted for three posts and no further.** `office_reach(actor,
code)` is true for an office bundle when the actor holds the key and the
bundle's rank is not above his own. So the rank-4 group leader gives a person
who can already sign in the post «Бухгалтер» (rank 4, which the strictly-below
rule alone refuses) and takes it back, but never gives «Директор», and nobody
reaches above himself through this key. A grant at the giver's own rank asks
the M2-19-1 sign-in (`sign_in_refusal`): the target needs a password and a
Telegram chat first. Hence registration lifts nothing at the registrar's own
rank: a person being registered cannot sign in yet, so an equal-rank office
post there is refused with «Спершу людина має увійти й придумати собі пароль —
лише тоді їй можна дати цю роль» — register onto a floor post, then give the
post on the card after the first sign-in. Strictly below, the key registers as
the ladder always did.

**The card stays the ladder's** (correction of 13.11.2026). `can_manage` does
not know the key: the password reset, the archive, rights, devices, the badge,
the photo and every other field of a rank-4 accountant's card stay shut to a
rank-4 group leader. The one act the key opens there is
`may_change_office_post` — `update_worker_profile` with the post alone
(`specialization`, `keep_overrides`) on a person wearing an office post within
the key's reach, passed down to `apply_post_rights` as `office_post_only`. A
request that mixes the post with any other field gets today's
`assert_can_manage` refusal. `assign_office_posts` is not in `SENSITIVE_RIGHTS`, because it never
grants above its holder and `POWER_RANK` already watches every rank-4 account.

**What the browser is told.** `GET /admin/specializations` ships per post
`group_code`, `heading` and `office`, plus `headings` (the picker's order:
Паяльщики · Зварники · Різноробочі · Фідери · Стажери · Керівництво · Інше ·
Без групи), `assigns_office` and `office_note`. `staffApi.postOptions` files the
options under those headings (`<optgroup>` through `Select`'s `group`), keeps
the drag-order inside a heading, and greys an office post with the note for a
reader without the key. `tests/test_office_posts.py`.

### HR gives plain posts only, the key opens the rest («Ж-13», P-239, 18.12.2026)

The owner, 18.12.2026: the HR manager appoints the shop-floor posts; a post
that hands out rights in the system is given by the shift lead, the group
leader, the director or the programmer.

**Plain.** A post is plain when its group is neither «Керівництво» nor «Інше»
and its bundle is the plain worker's: rank 0, not management, not external, no
long session, no panel sections, and no right outside the SHIPPED «Працівник»
set (`BUILTIN_ROLES["worker"]`, not the live row). Computed at the moment of the
write from the bundles and the posts read afresh (`refresh_post_facts`), never
stored: the day somebody ticks a right onto a floor post's bundle, that post
stops being plain by itself. A code the snapshot cannot name is not plain (no
fallback to «Працівник» here); no post at all is plain.

**The one rule.** `services/admin_authority.post_grant_refusal(actor, target,
new_post=, new_role=)` decides every write of a person's post or bundle. A
change is plain when the person's post AND bundle before it and after it are
plain (at registration: after it, and the bundle must be the post's own). A
plain change needs what it always did, REGISTER_WORKERS (or a foreman's trade
line) and the ladder over the person, asked by the door. Anything else needs
the key `assign_office_posts`, then the ladder for the bundle
(`role_grant_refusal`, «БХ-1»'s reach for the office posts unchanged; at
registration `assert_registrable_bundle`). Without the key the refusal is
«Цю посаду призначає керівник зміни, груп-лідер, директор або програміст -
вона дає права в системі. Ви призначаєте цехові посади.», or, when only the
person's present post or bundle is not plain, «Посаду цієї людини змінює …».
The system itself (`actor is None`) holds no key and makes plain moves only.

**The doors.** The registration (`create_worker_manually`), the card's post
change (`update_worker_profile`: before its other doors for a holder of
`register_workers`, after the trade door's own sentences for the foreman's
narrow door), `apply_post_rights`
(before its early returns, so a repoint between two bundles of equal rights
cannot skip it; the trainee promotions go through it), `apply_post_base` and
the role route (`update_worker_role`). `tests/test_post_grant_doors.py` reads
`services/` and `api/` and fails on a function that writes
`Worker.specialization` or `Worker.system_role` without calling the rule,
unless it stands on its allow-list with the caller that asks it.

**The key.** The code stays `assign_office_posts`, so no grant moved; the label
is «Призначає посади з правами», the condition «Усі посади поза цехом і ті, чий
набір прав більший за робітничий; не вище за власний рівень.» Holders as before:
«Директор», «Програміст», «Керівник зміни», the post «Груп лідер». A foreman
without the key is narrowed exactly as HR is; his trade line rule stays on top.

**`assign_roles` left HR.** Migration `f5a2c8e1d473` takes it off the builtin
`hr` and off the bundle of the post `hr_manager` (found by the post's code),
bumps `token_version` of every holder of a bundle it actually left and stamps
their open device rows «Змінено набір прав», the pair a revoked right does in
the API, so her session ends once at that deploy. `BUILTIN_ROLES["hr"]` agrees.
She keeps plain post changes through REGISTER_WORKERS and loses the role route,
the single-right switch and «Повернути права посади». The same migration files
`industrial_engineer` and `product_engineer` under «Інше» while their group is
empty.

**The withdrawn exception.** `UPWARD_GRANTABLE_ROLES` is empty: the owner's
word of 18.12.2026 replaces his decision of 27.08.2026, and nobody hands
«Програміст» upward any more. Two programmers stand on the plant.

**The dictionary.** With MANAGE_POSTS and no key, creating a post in
«Керівництво» or «Інше», or moving a post into or out of them, is refused:
«Посади керівництва та групи «Інше» створює і переносить той, хто призначає
посади з правами.» (`post_group_refusal`). A post moved into a trade group or
cloned «Права як у …» a richer post stays non-plain while its bundle carries
anything above the worker's set, because the rule reads the bundle.

**What the browser is told.** `GET /admin/specializations` still names every
post and adds `assignable` per post for the reader (`assignable_post`: plain,
or the key held) and `present_post_note`. `staffApi.postOptions(directory,
grant, current)` drops the rows a reader without the key cannot give, except
the person's present post, kept disabled as «{посада} (змінює керівник зміни,
груп-лідер, директор або програміст)»; a reader with the key keeps today's
greyed rows with their reasons. «Нова посада» of the trainee promotions is
filtered on the server the same way (`_choices_for(viewer=)`).
`tests/test_hr_plain_posts.py`.

**The consequence is said where it is caused (rule 10, «Ж-14»).** «Права
посади» (`GET /admin/specializations/{id}/permissions`) carries
`appointed_by` from `admin_authority.who_gives_post`, which is `is_plain_post`
with words: «Призначає кадровик», or «Призначають лише керівники: посада дає
права «…», «…»» naming the bundle's rights above the worker's set, or, for a
post not plain for another reason, that reason (the group «Керівництво» or
«Інше», the level, a management or a password bundle, panel sections). Beside
it `on_post` (people on the post, archived ones aside) and `plain_rights` (the
worker's ceiling). Before a holder of `MANAGE_SYSTEM` saves a draft that
would take a plain post out of plain (a right above the ceiling, a level, the
management or password switch, panel sections), the dialog confirms
«Після цього посаду «{назва}» призначатимуть лише керівники - у кадровика вона
зникне зі списку. Людей на посаді: {n}.»

### A date of «Оформлення» a week back at most, and never one's own («Ж-11b», P-239 D3, 18.12.2026)

The owner's pick «C», 18.12.2026: below full authority a date of
«Оформлення» reaches back at most 7 calendar days; further back is the
director's or the programmer's. Nobody changes «Оформлення» or its date on
their own card, full authority included. EXPORT_SALARY, the ladder, the upper
bound (not after today, a hire ahead: their first day), the three acts and the
journal sentences are unchanged; «Працює з» (`employed_since`) is not under
the floor.

**The one rule.** `services/admin_authority.employment_backdate_refusal(actor,
earliest_changed_day, run_started=)`: the floor is `today_kyiv() - 7`, inclusive
(`employment_floor`, None at full authority, rank 6). The earliest day a write
changes is the typed date (registration, act 1, act 2 earlier), or the start of
the run a write re-files (act 2 later with a run before it, the inner cancel of
act 1, «Скасувати останню зміну»: the run's first day). Typed, the refusal is
«Дату оформлення раніше ніж {межа} ставить директор або програміст. Ви можете
поставити дату від {межа} до сьогодні; для давнішої напишіть їм, кого і з
якого дня.»; reached back to, «Це оформлення діє з {дата}, давніше ніж 7 днів
тому, тому таку зміну робить директор або програміст. Напишіть їм, що саме
виправити.» Both are 403. A typed date is asked before the person's row is
locked and before the 422s of the acts, so a typed date both too early and
before the run before is answered with the floor; a reach back is asked under
the lock, after the runs are read, before the first write.
`tests/test_employment_backdate.py` reads `services/` and fails on a function
that calls `employment_history.record` or `refile` without calling the rule
first.

**One's own.** `assert_not_own_employment` refuses «Своє оформлення ніхто не
змінює сам - це робить директор або програміст.» (403) to a change of the kind,
a move of its date and the undo, before anything is read. The rest of one's own
card saves as before.

**What the screens are told.** check-session's `guards.employment.earliest_since`
(ISO, null at full authority) feeds the registration form; the roster row's
office block, the card save's `employment` and the undo's answer carry
`employment_earliest_since` and `employment_locked_reason` (`employment_guard`).
The date fields take the floor as `min` and the line «Не раніше ніж {дата}.
Давнішу дату ставить директор або програміст.»; one's own card keeps
«Оформлення», its date and «Скасувати останню зміну» on screen, disabled, with
the sentence under them.

**«Ж-11c».** A trainee registered with a typed date of «Оформлення» on a
trainee post gets `internship_started_on` = that date; moving the «Стажер»
kind's date on the card (act 2) moves `internship_started_on` with it while the
person is on a trainee post and the stage has not ended. No repair migration.

### Three gaps in the HR officer's rights closed («Ж-15», 19.12.2026)

A security read of «Ж-11b» … «Ж-14» found three doors the rules above did not
yet reach, and a second read of the fix two more (D5, D6). One line each, and
the defect it closes:

- **The journal shows only what the card shows.** Both readers of
  `worker_journal` (`GET /admin/people-journal`, `GET /admin/worker/{id}/journal`)
  ask `worker_journal.JournalSubjects`: a line about an `is_hidden` person
  reaches only a reader who sees hidden people in the roster
  (`core.stealth.sees_hidden`, filtered in SQL with `.isnot(True)` so the page
  and the cursor stay right; a deleted card's line stays), and a phone, an
  e-mail or a Telegram name about a person whose contacts
  `admin_authority.may_read_contacts` (the contacts route's own rule) refuses
  is «приховано», the field name kept. Closed: HR read a hidden person's
  history and a director's old and new phone in «Люди › Журнал» although the
  roster and the card hid both. A station PIN event is journalled as
  «rights» since (it was «other»).
- **A hidden actor stays hidden (D6).** `actor_name` is text, so
  `JournalSubjects.actor_hidden` is a correlated EXISTS beside each row: a
  line whose actor is the `full_name` of any worker with `is_hidden IS TRUE`
  reads «приховано» for a reader below the stealth gate, in «Люди › Журнал»
  and on the card's «Журнал» tab (its attendance half too; one's own card in
  the person card keeps every name), and `actor_unmasked` keeps the actor
  filter from ever matching such a line, so neither rows nor the cursor give
  the name away. Closed: HR read, and could search by, a hidden director's
  name in the actor column. Residuals, accepted: a namesake of a hidden person
  is masked too (the safe side); lines a hidden person wrote under an earlier
  name are not matched; a details sentence that names another person is not
  rewritten.
- **Below the office key only a «plain person» is archived, restored or moved
  to another post.** `admin_authority.is_plain_person` = a plain post, a plain
  bundle and no right granted alone (`granted_permissions`); `remove_worker`,
  `restore_worker` and `post_grant_refusal` ask it on the row read under
  `FOR UPDATE`, and so do the merge (both cards, D5:
  `worker_merge.plain_people_refusal`, a preview blocker and a 403 before the
  digest) and «Видалити порожню картку» (`remove_empty`, its preview's
  `refusal`), the archive by other doors. The refusal: «Цю людину архівує,
  повертає з архіву, переводить на іншу посаду, об'єднує з дублем і видаляє її
  порожню картку керівник зміни, груп-лідер, директор або програміст - у неї є
  права в системі, від посади або надані окремо. Ви робите це для людей на
  цехових посадах без окремих прав.» (403). Closed: HR, who gives plain posts
  only, could still archive or restore a senior, move a person who held a
  right granted alone (wiping it with the post change), or remove such a card
  by merging it away or into another.
- **A merge is a writer of «Оформлення».** `worker_merge.employment_refusal`
  asks `employment_backdate_refusal` with the earliest start of the rows that
  would move onto the kept card (`EMPLOYMENT_HISTORY_KEYS`) and refuses with
  its sentence, a blocker in the preview and a 403 at the press before the
  digest; rows moving onto the actor's own kept card get
  `OWN_EMPLOYMENT_REFUSAL` (only «Програміст» gets that far). The «ДЛ-2»
  own-card refusal below already covered either card being one's own.
  Closed: HR could carry a month-old «Оформлення» onto a card through a merge
  although the card refused her the same date.

`tests/test_journal_subjects.py`, `tests/test_hr_plain_posts.py`,
`tests/test_employment_backdate.py`; `tests/test_post_grant_doors.py` now also
reads `core/`, `auth_bot.py` and `scripts/`, counts a `setattr` with a field
it cannot read, `Worker(**kw)`, `.values(...)` and raw SQL as writes, and does
not count a `post_grant_refusal(...)` whose answer is thrown away.

### The same rule on every read of attendance («Ж-15b», 24.12.2026)

The card's «Зміни явки» block (`GET /director/worker/{id}/attendance-history`,
`view_all_logs`, so every foreman) went on answering a hidden person's lines and
hidden authors' names after the journal beside it had stopped. The rule is the
journal's, asked from the same place (`JournalSubjects`):

- **The person.** Below the stealth gate a hidden person's history is what a
  person with no lines answers, byte for byte, and so is an unknown id
  (`history_clause`, in the one query all three run).
- **The author.** A hidden author of a visible person's line reads «приховано».
- **The words.** A hidden person named in a line's `details` («у бригадира: …») reads
  «приховано» too (`StealthMask.scrub`), here, on the card, in «Люди › Журнал» and on
  one's own page: found by reading every GET route on a copy of the plant's data,
  25.12.2026.
- **One's own** history is read whole whatever the flag, one's own name in it
  included; another hidden author there stays masked (`history_actor`).

The sweep, 24.12.2026: every other route that hands out `attendances`,
`attendance_history` or the names of who made them, person by person, where the
reader can be below the gate. They ask `core.stealth.stealth_mask`, the same gate
by id, and read an author through `StealthMask.author` (whole, never a
replacement inside a longer name) or `mask_authors`:

| Read | What a reader below the gate gets |
|---|---|
| `GET /director/shifts/live-attendance` | no row of a hidden person; «приховано» for the foreman, the corrector and the one who locked (`board_as_read`) |
| `GET /foreman/shift/current` | the holder's own book, other foremen's marks and notes: no hidden person, «приховано» for a hidden foreman |
| `GET /foreman/shift/{id}/readonly` | the same, over marks and output |
| `POST /foreman/shift/{id}/conflict-notice` | 404 «Працівника не знайдено» for a hidden person, as for an unknown id; a hidden foreman is «приховано» in the answer |
| `GET /stats/{code}` | 404 as for an unknown number: the shape is counters and cannot be emptied |
| `GET /people/{id}/profile`, `/people/me/profile` | «приховано» for a hidden foreman of the day |
| `GET /director/payments`, `/payments/worker/{id}`, `/auth/profile/pay` | «приховано» for a hidden marker (`marked_by`) and, since «Ж-15c», for whoever voided a receipt or set a rate; the people are not narrowed |

**Pay is not narrowed by person, on purpose:** `export_salary` is its own gate,
and an officer who pays the plant must be able to pay a hidden person. The
timesheet files (`download_excel`, the 17:40 export) and the door reads (behind
the supervisor's rank) keep theirs. Not rewritten, as in the journal: a `details`
sentence that names another foreman. Not routes, so not touched: the evening
conflict message and the notice one foreman sends another by Telegram, which name
the foremen who disagree.

`tests/test_attendance_subjects.py` holds the behaviour. `tests/test_attendance_doors.py`
reads the source: a function that touches `attendances`, `attendance_history`,
`voided_attendances` or `worker_journal` and neither asks the gate nor stands on
its list with a reason fails the build, and so does a route that hands out one of
the unmasked reads without `stealth_mask`.

### The photograph on anybody's card («Ж-16b», 24.12.2026)

The owner, 19.12.2026: the HR officer reaches everybody, the director and the
programmer included, to change the avatar and nothing else. Two things stood in
the way: the ladder (`assert_can_manage`) in the photo routes on a card of her
rank or above, and the stealth gate, which keeps hidden people off her list.

**The right** is `edit_any_photo` («Змінювати фото будь-кого»), group «Люди»,
useless without `register_workers` (`PERMISSION_REQUIRES`). `b9d5f3a1c7e2` seeds
it on the builtin «HR-Менеджер» and on the bundle of the post `hr_manager`, unless
that bundle is a builtin one or another post wears it too; nobody else holds it,
because whoever outranks a person changes that photograph by the ladder already.
The downgrade takes it off every bundle and out of both personal arrays.

**What it opens: two places, and `tests/test_edit_any_photo.py` counts them.**

- `photo_service._load_target` lets a holder past the ladder on a card that is on
  the books; an archived one stays behind it. The upload, the source frame, the
  crop and the removal all come through it, and each change is a «Фото» line of
  the general journal as before. «Люди › Журнал» holds no photograph lines, for
  anybody. The general journal (`view_action_logs`) answers a reader below the
  stealth gate without a hidden person's lines, these included («Ж-15c» below).
- `GET /admin/people/photo-only` (`services/photo_only.py`) answers a holder with
  the people her roster hides: `id`, `full_name`, `post_label`, `photo_version`,
  in the one order of people, and no fifth key. Who is hidden comes from
  `core.stealth.stealth_mask`, so a reader at the gate gets an empty list and
  nobody finds themselves on it. An archived person is not on it. It asks
  `register_workers` beside the right, as the photo routes do; without either, 403.

**What it does not open.** Everything else about such a person answers a holder
the way it answers the same officer without the right: the test walks every GET
with a person's id in its path, taken from the application, and the lists beside
it. The panel follows: «Люди › Список» draws the rows in «Працюють» marked «лише
фото», without a number, and in no other filter; such a person opens as
`PhotoOnlyCard`, the name, the post, the photograph and one sentence, and the page
asks the server for nothing else about them.

**A visible person of the holder's rank or above keeps the whole card**, and the
photograph on it now saves. The server accepts more from the officer there than
the ladder suggests: the day's hours, its reset and the pay rate have no ladder,
and the reset is on no other screen. Drawing the photo-only card for these people
too (D5 as written) would take those acts away in the browser alone, so it waits
for a decision.

**Who gives it.** Not its holder. `OFFICE_KEY_PERMISSIONS` in
`core/role_registry.py`: the right is given with the office key
(`assign_office_posts`), by a personal tick, a bundle edit or a post cloned from
a richer one («Права як у»), whether or not the giver holds it himself
(`grantable_rights`, `ungrantable_sentence`: «Право «Змінювати фото будь-кого»
видає директор або програміст», the two who hold every door the key is asked at).
A person or a bundle carrying it is not plain in the sense of «Ж-13». «Режим
перегляду» lets its wearer see a screen only when they hold every right on it, and
nobody above HR holds this one: `core.security.wearable_rights` counts it as held
by a rank-6 holder of the key, whom the ladder lets change every photograph, so the
director and the programmer still look at the site through HR's eyes. A shift lead
holds the key and stays refused: the ladder keeps the director's card from him.

**The door is not part of it (D7).** When a photograph starts going to the door
terminals («ХК-4»), one changed under this right must not reach the door without
the approval that item defines: a face at the door is a key to the building.
Nothing marks such a photograph yet: `worker_photos` keeps no author.

### The action journal, the roster and the pay answers («Ж-15c», 24.12.2026)

Three doors of the same kind stood open beside the ones above. **What the decision of
24.12.2026 (plan `p237` 8.14) adds and is not built yet is named at the end.**

**The journal.** `services/director_journal.visible_to(db, reader)` is the one WHERE
of every read of `admin_action_logs`: the page, the count and the workbook by period.
For a reader below the gate (`sees_hidden` false) it adds
`core.stealth.journal_clauses`, so nothing is masked and nothing leaves a hole in a
page: a line is absent when

- its **`subject_worker_id`** is a hidden person (the column of `c3e8a5d1f794`,
  below); a line about nobody passes, or
- its author (`admin_name`) is a hidden person's **full name**, or
- its words hold that name, in any case. A name of one word («Іван») is looked for in
  the quotes the lines use, «'Іван'» or ««Іван»», or it would take «Іванов» out too, or
- its words hold a hidden person's **payroll number** as the lines write it beside a
  name, «(№12)». A bare «№12» is a payout or a correction, and stays.

The net of words is permanent: the lines from before the column have nothing else, and
a line about two people names the second one in words alone. A visible person whose name
begins with a hidden one («Мельник Вікторія» beside «Мельник Віктор») keeps their lines:
such names are taken out of a line before it is searched (`_longer_names`).

A reader at the gate reads everything, as before. **The reader's own acts are no
exception**: a line they wrote about a hidden person would hand back the name that the
act itself answered with «приховано». The reader is never on their own hidden list, so
a hidden reader keeps their own acts and the lines about them.

`first_at`, the day «Весь час» starts from, is the journal's own for every reader: a
date says nothing about a person. An answer's `id` is `line_key`, a keyed digest of the
row's number, the same for everybody: the page keys its rows by it, and the gaps of the
sequence no longer count the lines left out.

- **`subject_worker_id` is written by whoever writes the line.** Nullable, no
  backfill, `ON DELETE SET NULL`; a merge of two cards moves it to the kept one.
  `tests/test_journal_line_subjects.py` reads the source: a line written where a
  person is at hand passes it, or stands on the test's list with a reason. Two people
  in one line: view-as = the one viewed as; a shift's line = whose shift it is; a
  merge = the card that stays; a pack credited to somebody else = who gets it.
- **Every new read asks.** `tests/test_hidden_people_journal.py` reads `services/`,
  `api/` and `core/`: a `select` over the journal that does not apply the WHERE fails
  the build unless it is on the list. On it: the badge sheet's number (a COUNT that
  must not shrink), the last release line, the power watch's Telegram message.

**The roster** leaves the rows out on the server («What the roster answers with»).

**The pay answers.** `core.stealth.authors_for(db, reader, answer)` replaces a hidden
author by «приховано» under every doer's key (`*_by`, `*_by_name` and `DOER_KEYS`) in the month, the period, one
person's payments, one's own pay tab, the pay rates, the premiums and their receipts
and the built workbooks; the premium sheet of the salary workbook and the refusals
that say who was first («вже скасовано … - …») go through the same mask. So do the
workers' asks (who read, handed over and answered one, on «Оплати», on the author's own
phone and in «Запит уже закрито») and the confirmation an exported day asks for. A name
the row copied carries its author's id to the mask (`core.stealth.copied_name`), so a
hidden author renamed since is masked too. **The people who are paid are not
narrowed**, as above.

**Accepted.** A namesake of a hidden person is left out too. Whoever is shown again is
back in the journal, the old lines included. An earlier name of a hidden person renamed
since still shows in a line that carries no subject; so do the words about a card that
was deleted or merged away, a one-word name with no quotes around it, and the former
name of whoever pressed the day's export or answered an ask (those rows copied a name
and no id).

#### What a hidden person may look like: six kinds, and nothing else

The rule of 24.12.2026 (plan `p237-hr-wishes-and-scans.md` 8.14). A new read below the gate
is one of these; a place that fits none is a question for the design, not a guess.

| Kind | Below the gate |
|---|---|
| (a) a list of people, or a route about ONE person | the row is absent; the route answers what it answers for an id nobody has, a filter by the hidden id included |
| (b) a figure somebody made (output, scrap, labels, scans) | the figure stays in the total; the person is «приховано» with no id, number, post or photo, and several hidden people may be one row |
| (c) who did it (marked, printed, reset, answered) | «приховано» |
| (d) who sits at a table | «приховано» |
| (e) a line of the general journal | absent, above |
| (f) named on purpose | «Оплати» and the salary files for a holder of `export_salary`, and the timesheet sheets («Явка», «Виробіток») with the people whole and a comment's hidden author masked |

Kinds (a) and (b) are built where the answer is built: `stealth_mask(db, reader)` once a
request, then `.hides(id)`, `.person(id, name)` or `.name(id, name)`. The predicate is always
the mask's, never `is_masked_for`: that one lets a person read himself, which a list for
others must not depend on. Two consequences worth knowing:

- a workbook that groups by the name adds the hidden people up under one «приховано», so
  the plant's total does not move (`admin_reports`, `director_analytics`, `defect_service`);
- a filter by a hidden id answers as the filter by an id nobody has, not with an error and
  not with masked rows: either would say that somebody is there (`production_reads`).

**An ask to the office** is drawn for a reader by ONE function
(`services/worker_requests._office_view`): the list, «прочитано», the hand-over and the
answer. The kinds about pay name the asker to a holder of `export_salary`, as «Оплати»
does; every other kind of a hidden person reads «приховано» for whoever answers it.

**Hik-Connect** (`/director/hik/*`) opens from rank 5: a portal has people by name and
photograph, the hidden ones too, and matching them is the whole of its use. Whoever
holds the right below that rank has no such screen any more; the refusal is «Hik-Connect відкривають лише керівник зміни,
директор і програміст.», and the panel's card follows the rank.

#### The floor on the wire: whoever acted

About sixty keys in forty services say who did a thing, and a mask per route loses to the
next new key. `main.mask_hidden_doers` closes the class once, on the bytes a route has
already answered (`core/stealth_floor.py`, whose docstring is the contract):

- in any JSON answer, the value of a doer's key that IS a hidden full name reads
  «приховано». The keys: whatever ends in `_by` or `_by_name`, and `DOER_KEYS` (`actor`,
  `admin`, `author`, `by`, `foreman` …). **A new field that says who acted gets such a
  name, and is then masked with nothing else to do**;
- in a refusal (400 and up) the hidden names inside `detail` are replaced as whole words;
- the reader's own name is never masked from him; the paths that name the person paid
  (`names_the_paid`) keep their refusals.

**A name is compared one-spaced, never as it is stored.** A card typed with a space after
the name is copied into old rows with it or without it, so an exact comparison misses one
of the two: on a copy of the plant's data of 25.12.2026 a hidden person had 372 lines of
the journal left in sight that way. In Python the comparison goes through
`stealth.one_spaced` (and a text is searched for `stealth.to_look_for`), in SQL through
`btrim` on both sides. `tests/test_stealth_names.py`.

**A text stored while the person was visible is masked at the reading, never at the
writing.** Somebody can be hidden after the line was written, so a mask chosen at the
write protects only those hidden already. The two texts of this kind that said more than a
name, both found 26.12.2026: the title of an offboarding's Google step carries the address
(`offboarding.title_for` says it for the list and for both morning messages), and a line on
one person's card that names another writes the payroll number beside the name («№ 014
«…»»), which `StealthMask.scrub` takes out together with the name. **A new stored text that
carries an address, a phone or a number of a person needs such a function**; the walk's
plant holds both cases and looks for the address too.

Not in its reach, so masked where they are built: an id, a payroll number, «Прізвище І.», a
workbook, a WebSocket frame, text in a data field (a page may save it back), and the name
a renamed person had before, copied in an old row with no id beside it.

The list of the hidden people is one per process, five seconds old at most, dropped by
every write that changes it (`forget_hidden`: hiding, showing, renaming, creating,
merging, the nightly expiry). **It is read before the route runs**, one read at a time:
read after it, every request of a full pool would wait for a second connection while it
held its first (30 at once stood still until the pool's timeout, measured in the review of
24.12.2026). When the read fails or takes longer than 1.5 s, nobody is assumed visible:
every doer in that answer reads «приховано» until a read succeeds. `/` and `/health` skip
it, so a hung database does not fail a deploy's check.

The reader comes from `request.state`, where `get_current_user` leaves `RequestReader`
(who, rank, full name) and nothing else: the hook asks the database for nobody.

**Accepted.** A hidden person whose card holds one word («Іван») takes that word out of
other people's refusals too.

#### A route about one person answers as an id nobody has

`GONE` is one answer, not two that look alike: the status, the sentence and what was
written are those of an id nobody has. In a service that is
`(await stealth_mask(db, reader)).hides(worker_id)` or `is_unknown_to(reader, worker)`,
raising what the missing row raises, **before** any other test of the row: «already
closed» or «not your people» said first tells that he exists. Never `is_masked_for` there:
it hides an archived person too, and the archive is not a secret. The same holds for a
write that names a person in its body, and for a write keyed by a row that is his alone (a
mark, an output row, a phone, a request of a new phone). A row that stays on a worklist
masked (an ask, a holder of an access, a step of a checklist) is worked with as anybody's
and reads «приховано».

#### The walk: every route has a line

Two test files hold the rule for the whole application, and **a new route fails them until
it has a line with a reason** - that line is where the author decides how a hidden person
looks in it. Both run over one plant (`tests/stealth_walk_seed.py`) where a hidden worker
and a hidden director left a trace in every place that keeps one.

- `tests/test_stealth_walk.py`: every GET route, one verdict each. The whole answer is
  searched (JSON, every cell of a workbook, a file's name) for the two of them: id, number,
  name, surname, phone, e-mail. `above` (rank 5) is the control: an answer without them proves
  something only when `above` finds them in the same answer.
- `tests/test_stealth_walk_writes.py`: every other route that names a person in its
  address, query or body, found by the field's name (`names_a_person`). The write is sent
  about him, about nobody and about somebody visible, each undone after; the answers and
  the tables that moved are compared. `ROW_WRITES` is the one list kept by hand, because no
  field name says that a row belongs to one person: **a new write by the id of such a row is
  added there.**

Two readers below the gate: `below` holds every right of rank 4, so only the person is left
to refuse; `below_plain` holds the shipped bundle, for the leak that exists only without a
right. The verdicts are the six kinds: `PEOPLE`, `NOBODY`, `GONE`, `NAMED_PAY`,
`NAMED_WHOLE`, `REFUSED` (a whole door from rank 5) and the few with a reason of their own.
`GET /workers/{id}/photo` stands on `OWNER`: whether a face may be read by a guessed number
is the owner's question, open since 24.12.2026.

### A sitting has its own key («Ж-15c», 24.12.2026)

The person's id beside a «приховано» named a hidden sitter to anybody who could read
that id elsewhere, and nulling it alone would not do: the table's screens ran on it, and
a null id already meant «the table is free». So a sitting is named by itself (plan
`p237` 8.14, decision 2). The key went out first and the id left in a deploy of its own
(step B, 26.12.2026): a masked sitter is `worker_id: null` beside a `seat_id`, in every
answer below.

- **`seat_id`** is the number of the open row of `workplace_bindings`. It is new at every
  sitting and is no person's number. It stands in every answer that says who sits at a
  table: the bind answers (`binding`, `occupant`), the station's `binding`, the phone's
  table and table list, the panel's table list, «Мій день» (beside `person_id`, null for
  whom the wall calls «приховано»). A free table has none.
- **A scan carries it when it is of this sitting**: `last_scan.seat_id` of the station and
  `credited.seat_id` of the scan's answer are the open sitting's when the scan is its
  sitter's and not older than `bound_at`, else null (`production_service._sitting_of`).
- **`expected_seat_id`** says whom the page drew, on six doors: `/production/bind` with and
  without a table's code, the panel's seat, `/auth/station-login`, `/auth/station-badge`
  and the wall's label run. The server alone turns it into the person
  (`_is_somebody_else`), so the rules are the old ones: the same person who sat down again
  is still whom the page showed, null asserts nothing, and a sitting at another table or
  one that never was is «the table changed».
- **The browser keys and compares by `seat_id` alone**: the sitting on screen
  (`features/stations/sitting.ts`), the open cabinet, the caches of the cabinet and of «Мій
  день», «somebody else sat down meanwhile», and what a displacing request names. The
  person's id answers two questions only, «is it me» on a phone and «which photo», and both
  take null for «not me» and «no photo» (`workerPhotoUrl`). A held table is one whose
  occupant is not null, never one whose occupant has an id. `src/test/seat-key.test.ts`
  keeps it: the person's id stands in the sources of the station, the phone's table and the
  phone only in the files it lists, each with a count and a reason. A masked sitter opens
  nobody's card.
- **The old fields** `expected_occupant_id` and `expected_worker_id` (the person's id) are
  accepted for pages not yet reloaded. They go not before 08.01.2027, as a row of their
  own.
- **Whoever reads the answer is the one it is masked for** (24.12.2026). The panel's table
  list takes its reader; the «occupied» answer is read by the actor at the panel
  (`seated_by`), else by the person sitting down; a scan at a table has no reader, so it
  says «Зараховано: приховано.» with a masked event and `credited`, and the table's
  `last_scan` follows it; the same defect sent from the person's own cabinet names him to
  himself. The `auth_success` frame leaves `worker_id`, the payroll number, empty whenever
  it leaves the name empty. The journal's lines keep the real name. The person's own id is
  null wherever the name is the word: `mask_person` answers both, and `event`, `credited`,
  `last_scan` and `person_id` take theirs from it.
- **What an old page draws.** A page loaded before the key existed compares ids, so a
  masked sitter's table reads held by «приховано» and its cabinet opens by itself, until
  the page reloads (plan `p237` 8.15, point 12). Nothing is lost by it: credit,
  displacement and label runs are decided on the server.
- A label run that meets a newcomer masked for the wall says «За столом тепер інша людина.
  Оновіть сторінку і надрукуйте знову.», without a name.

### Who merges duplicate cards («ДЛ-2», P-184 «В-126», 06.12.2026)

The owner: the merge was built for HR and the keepers, and only the programmer
held it. `merge_workers` («Об'єднує дублі карток і видаляє порожні картки») left
`PROGRAMMER_ONLY_PERMISSIONS` and the group «Лише програміст» for «Дії над
людьми», beside `archive_workers`, tickable like any other right; its
`condition_uk` says the two guards below in words. `d6b3f9a2c847` seeds it on the
builtin «Директор», «Керівник зміни» and «HR-Менеджер» by code and on the bundles
of the posts `director`, `shift_supervisor`, `group_leader` and `hr_manager`,
found by the post's code (`ON CONFLICT DO NOTHING`); `BUILTIN_ROLES` says the
same. Not seeded: «Старший», «Бригадир» (`sub_admin`), «Бухгалтер». The
downgrade takes it off every bundle but «Програміст» and out of the personal
grants of everybody who does not wear «Програміст».

Two guards keep it safe. **The ladder, unchanged:** `worker_merge` asks
`assert_can_manage(actor, removed)` and `(actor, kept)`, so the actor stands
above both cards — a group leader merges floor people and seniors, never an HR's
card or another group leader's, and a phone that fills the kept card's gap opens
an account only below the one who merged. **The own card, new (M3):** the
actor's card on either side refuses with «Власну картку об'єднує інший
керівник.» (`worker_merge.own_card_refusal`) — a blocker in the preview, so the
press is never offered, and 409 `merge_own_card` at the press, read before the
digest so a stale plan does not hide it. Without it a keeper could pour a
subordinate's shifts, output and payouts onto his own card. «Програміст» is
exempt (nobody stands above him) except as the duplicate, the «ДЛ-1b» sentence.
No new screen: every press of the duplicates (`can('merge_workers')`) reads the
person's effective rights. `tests/test_merge_rights.py`.

**The two lists follow the same ladder.** «Можливі дублі»
(`worker_duplicates.open_pairs`) offers only a pair whose BOTH cards pass
`can_manage` for the viewer — the merge would answer anything else with a 403,
and a list does not offer what the save refuses («До заповнення» is the
precedent). The removed cards (`removals`, `GET /admin/workers/removals`) keep
every row, but a removed card's phone and e-mail are null for a viewer the
ladder keeps below the role stored in `plan.card.system_role` — the question
`admin_people.get_worker_contacts` asks of a live card, the programmer's card
included; a stored plan without a role is unreadable below full authority.
Before this a group leader holding the new right read an HR card's contacts
off its tombstone.

### Who reads «Звернення» («ЗК-1», P-180 D4, 07.12.2026)

The workers' written requests from «Мій профіль › Звернення» are read by part,
each part by its own right, and nobody else sees a row of it:

| Kind | Topic | Right | Builtins holding it |
|---|---|---|---|
| `pay` (and the old `payout`, `raise`, `dispute`) | Питання про оплату | `export_salary` | as before |
| `other` | Інше | `answer_staff_requests` «Звернення працівників» | «Директор», «Програміст», «HR-Менеджер» |
| `bug` | Помилка в програмі | `answer_bug_reports` «Повідомлення про помилки» | «Програміст» |

`answer_bug_reports` sits in `PROGRAMMER_ONLY_PERMISSIONS`: the owner's «bugs by
the programmer», and a personal grant of it to anybody else is blocked like the
other two programmer keys. `answer_staff_requests` sits in
`OWNERS_ONLY_PERMISSIONS` beside `manage_accesses`, so the shift lead's
equal-rights rule stops at it; «HR-Менеджер» holds it by its own bundle. The plan
named «директор і HR» — the programmer reads «Інше» too, because the tested rule
«Програміст holds every right» admits no exception; the form's readers line says
so truthfully. `e4a7c9d2f816` seeds both rights on the builtins above and on the
post bundles `director` and `hr_manager` (`ON CONFLICT DO NOTHING`); its downgrade
takes them off every bundle and out of every personal array.

The routes ask the right per kind, in SQL: `GET /director/worker-requests`
admits any of the three rights and returns only the kinds the reader holds (and
`kinds`, so the panel draws only those tabs); `PUT …/{id}`, `POST …/{id}/seen`,
`POST …/{id}/handover` and `GET …/files/{file_id}` answer a row outside the
reader's part with the same 404 as a missing one. Writing is
`POST /auth/profile/requests` from a personal session only — a table session
(`refuse_table_session`) and a partner account
(«Звернення пишуть працівники заводу зі свого входу.») are refused; files go
one by one to `POST /auth/profile/requests/{id}/files` (own open row, 30
minutes, five a row, twenty a day) and are read back through
`GET /auth/profile/requests/files/{file_id}` (own rows only). Every file
answer carries the stored allowlisted type, `nosniff`, `Cache-Control:
private, no-store` and an `attachment` disposition. `tests/test_staff_requests.py`.

**A stored video carries no metadata, and the disk keeps a floor** («ЗК-4»,
07.12.2026). A phone writes where a clip was filmed, the phone's make and model
and the time into the file, and a video filmed at home shows where the worker
lives — so the upload itself is never stored. After the probe,
`request_files.prepare` remuxes it: one ffmpeg run, `-c copy` (nothing is
decoded), the first video and the first audio stream only, no data or subtitle
tracks, no chapters, `-map_metadata -1` globally and per stream, `+faststart`
for an MP4; the copy is probed again (same codec, its length) and that copy is
hashed and stored. The rotation is the stream's display matrix, side data that
`-map_metadata` leaves alone, so a portrait clip stays portrait. The demuxer is
forced from the magic bytes — `mov` for `ftyp`, `matroska` for EBML — with
`-protocol_whitelist file`, so a playlist or an `ffconcat` script dressed as a
video is refused («Відео не читається…») and never followed. A failed or timed-out
remux (20 s) is the file's fault; a missing ffmpeg is the server's (503). Before
the body is read, `admit` also refuses a file while the volume's filesystem or
the temporary folder's has less than 10 GiB free: «На диску сервера лишилося
мало місця, тому файл не прийнято. Скажіть про це програмісту. Текст звернення
вже надіслано.» — and the programmer is told once a day, on a Redis key of its
own, so the 16 GiB volume warning of the same day does not swallow it.

## Leaving the plant: archive or delete

`DELETE /admin/worker/{id}` takes a `mode`, because taking somebody off the roster is two different acts and the owner asked for the choice at the moment of pressing (20.08.2026). The difference is the payroll number.

- **`archive`** stamps `workers.archived_at` (and `archived_by_id`). The row stays, so the unique index on `unique_code` keeps the number out of circulation and `get_next_worker_code_async` — which reads the table unfiltered — never offers it to a new hire. `POST /admin/worker/{id}/restore` is the way back, and `GET /admin/workers/archived` is the list; both sit behind `ARCHIVE_WORKERS` — the right that puts people there, not the one that erases them. Since «К-N16b» there is a second list, `GET /admin/workers/failed-trainees`, behind the same right: somebody whose trial ended badly is stored exactly like a leaver and is shown as nothing of the kind (see «A trial that ended badly» below).
- **`delete`** is the original hard delete. The number goes back into circulation with the row, and the confirmation on screen says so.

**`archived_at` is deliberately not another stealth level.** Stealth is a director's decision about visibility with a 03:00 job that lifts it; the archive is a fact about employment. Sharing a column would mean restoring somebody could reveal a person who was hidden on purpose.

**An archived person can be opened, since 28.08.2026.** The list drew rows and no card, so the archive was the one screen in the product where a name led nowhere (owner). `GET /admin/worker/{id}/archived-card` answers with the whole card — contacts, `employment_kind`, `employed_since`, `photo_version`, who archived them and when — and it is a route of its own rather than more columns on `GET /admin/workers/archived` for one reason: the list is fetched whole every time «Архів» is opened, and a phone number on every row of it would ship the personal details of everybody who has ever left the plant to a browser that draws four of them. It is behind `REGISTER_WORKERS`, not the `ARCHIVE_WORKERS` that opens either list, because the distinguishing content is the contacts and that is the right which gates them everywhere else; nobody is locked out by the difference, since every bundle holding `ARCHIVE_WORKERS` holds `REGISTER_WORKERS` too. `assert_can_manage` still applies, so a foreman cannot read a departed director's number, and anybody who is not archived is a 404 — this must not become a second reader for the live roster with a weaker permission on it. The card on the frontend (`features/staff/ArchivedWorkerCard.tsx`) is read-only, because every edit route filters `archived_at` and drawing the controls would be offering buttons that cannot work; the way back stays on the row behind it, labelled «Повернути у штат» in «Архів» and «Повернути на стажування» in the other list. `tests/test_archived_card.py`.

Every surface where a person can be picked, marked or counted filters `Worker.archived_at.is_(None)` next to the existing `is_hidden.isnot(True)` (invariant 4): `get_allowed_workers`, `get_leaderboard_data`, `get_live_shifts_status`, the warehouse's picker of who takes and returns (`warehouse_service.warehouse_people`, «Ж-4a» — a hidden person given by id is refused below rank 5 with the very 404 a missing one gets, `docs/warehouse.md` «Hidden people»), the broadcast audience and both Telegram notices. **Reports and payroll do not filter** — invariant 3's `outerjoin(Worker)` is what keeps a March leaver on March's payslip.

Both refusals over a taken number name the holder, because the number is on no roster anybody can open: «Табельний номер 101 вже зайнятий: Іван Петренко», or, for an archived one, «закріплений за: … — працівника переведено в архів 20.08.2026. Номер не звільняється.» `code_conflict_detail` writes both. `tests/test_worker_archive.py`.

### A trial that ended badly (К-N16b, 12.09.2026)

Storage is the archive's, and nothing else about it is. The owner: «не должны в архив попадать;
отдельная колонка, отдельный фильтр, в отдельном всём». `archived_at` plus
`archive_reason = 'internship_failed'` is kept because that pair is what ends the session, refuses
the cookie and clears the person off every roster — the three paragraphs below are exactly what
would have to be rebuilt for a third state, and each is a place somebody could go on signing in
after their trial ended.

- **Two lists, one shape.** `list_archived_workers` excludes the reason, `list_failed_trainees` is
  its mirror, and both run through one helper so the future-hire rule cannot drift between them.
- **One restore route, branching on the stored reason.** No `mode` parameter: the data already
  says which return this is. For a failed trainee `restore_worker` also clears
  `internship_ended_on` and leaves `internship_started_on` alone, so the tablets ask about the post
  again five qualifying days after the previous trial ended rather than counting from scratch. The
  answer carries `restored_to`, `post_label` and `is_trial_post`, because a post the director has
  since turned into an ordinary one gives no second trial and the screen must not promise one.
- **Who may end a trial: rank ≥ 4 («Груп лідер» and above)** — owner decision 5-b of 12.09.2026
  (rank ≥ `FOREMAN_RANK`), moved one step up on 20.09.2026 («Р-17»). The check is
  `trainee_promotions.may_end_a_trial(actor)` (`TRIAL_ANSWER_RANK = FOREMAN_RANK + 1`), in the
  service rather than at either route, so the tablet door (`SUBMIT_REPORTS`) and the office door
  (`REGISTER_WORKERS`) cannot disagree about it. A foreman or a senior is refused with «Відмова:
  позначити «Не пройшов стажування» може груп лідер або вище. Питання вже чекає на груп лідера й
  керівника зміни.»
- **Who is asked: rank 4–5 holding `SUBMIT_REPORTS`** — `asked_about_trials(actor)`, the other
  half of the owner's sentence of 20.09.2026 («не старшие, не директор и не программист — только
  груп лидер и керівник зміни»). It decides the tablet's dialog, the badge on «Люди» and the
  Telegram audience of `trainee_prompt`. Everybody asked may answer; the reverse is not true, on
  purpose: the director is excused from the question, not refused it, and «HR-Менеджер» (rank 4,
  no `SUBMIT_REPORTS`) is neither asked nor shown the button, though the service would take her
  answer at the office door. `GET /foreman/check-session` ships both `may_end_trial` and
  `asked_about_trials`; the dialog is closable since the same day and comes back an hour later
  (`docs/frontend.md`, «The trial question»).
- **Who may extend a trial, and who may end one early** (batch «Э», 17.10.2026). «Продовжити
  стажування» on the tablet needs rank ≥ 4 — `trainee_promotions.may_extend_on_tablet`, checked
  at `POST /foreman/trainee-promotions/{id}/resolve`, so a foreman or a senior (rank ≤ 3) gets 403
  `EXTENSION_TABLET_REFUSAL` («Відмова: продовжити стажування на планшеті може груп лідер або
  керівник зміни…»). At the office door the right alone decides: whoever holds `REGISTER_WORKERS`
  may extend, HR included (from her own «Штат» too), because she is the one who keeps the
  people's dates. On both doors the extension then runs `_fail_promotion`'s three refusals
  (the review of 18.10.2026): nobody extends their own stage («Не можна продовжити стажування
  самому собі»), `assert_can_manage` refuses a peer or a superior, and a manager's trial is
  extended only by somebody with supervisor authority. «Завершити
  стажування зараз» exists only at the office — `POST /admin/trainees/{worker_id}/end-stage`,
  `REGISTER_WORKERS` plus `assert_can_manage` on the trainee — and opens the question rather than
  answering it, so the rank rules above still decide who may answer it afterwards.
- **The word «архів» is never written about these people** — not in either dialog, not in the
  journal line, not on the card, not in the payments grid where they still appear for days already
  worked. That is a copy rule with no enforcement in code, so it is a review item, not a test.

### Archiving ends access, and for a long time it did not

This is finding H-1 of the full-site audit of 26.08.2026 (`docs/site-audit-2026-08-26.md`). Everything in the paragraph above was true and complete as a *roster* rule, and that was the whole of it: `archived_at` was read by nine files, not one of which was on an authentication path. `get_current_user` resolved the cookie, checked `token_version`, checked the session row, checked the Telegram link, checked the LAN policy — and never asked whether this person still worked here. Because the geo-split lets management work from anywhere, **an archived manager's password and Telegram went on opening the door over the internet, indefinitely.**

Three things now stand in the way, and each covers what the others cannot:

1. **`archive_worker` bumps `token_version` and calls `revoke_all(db, worker.id, "Переведено в архів")`.** The same pair `admin_roles.py` already uses for a role change and a password reset, for the same reason: only the bump reaches cookies minted before `sid` existed, and only the rows make «Пристрої» stop insisting four phones are signed in.
2. **`get_current_user` refuses `archived_at` outright**, with one of two sentences. A leaver — and anybody archived before `archive_reason` existed, about whom the plant knows they left without knowing why — reads `ARCHIVED_ACCOUNT_DETAIL`, «Обліковий запис переведено в архів. Зверніться до кадровика.» Somebody whose trial ended badly reads `TRIAL_ENDED_ACCOUNT_DETAIL`, «Стажування не пройдено, доступ закрито. Зверніться до кадровика.», because the word «архів» is never written about those people (the owner, 12.09.2026, «К-N16b») and this door was the last one still writing it. Either way it is the refusal that makes the column mean something to authentication rather than a filter somebody has to remember, and it is what catches a row archived by hand in the database.
3. **Both login doors answer an archived account exactly as they answer an unknown one.** `process_login` and `identify_contact` return the stranger's answer; `process_auth_request` folds `archived_at` into its existing one-answer condition. A login screen that can tell «цей номер був, але він в архіві» from «такого немає» is a directory of everybody who has ever left — the same reasoning that already governs those three routes.

The asymmetry is deliberate: the doors say nothing, the cookie says everything. Somebody holding a signed cookie has already proved who they are, so there is nothing left to disclose and every reason to say what happened.

**`restore_worker` un-revokes nothing, and should not.** Coming back means logging in again — one QR scan for a worker, the ordinary password plus Telegram for a manager. `tests/test_archived_access.py`.

**Archiving also leaves a list of what is outside the site («И-5b», 23.10.2026).** Everything above closes the site; the shared mailbox the person knew the password of stays open until somebody changes it. `archive()` with the reason `dismissed` or `internship_failed` (never `duplicate` — nobody left) opens one `offboardings` row in the same transaction: the acts it has just done written as done steps with their time (sessions ended, badge revoked, seat freed — the proof), the Hik door as an open step the 09:00 job closes once the door's own state is settled, one open step per shared access the person holds in «Доступи» («Змінити пароль: …», due in 24 hours; a key or a device «Забрати: …», 7 days) assigned to that access's responsible person — or to the person pressing «Архівувати» when the responsible one is the leaver or is archived — and, for a management leaver who held anything, «Прибрати з організації у сховищі паролів» and «Відкликати доступи до папок Google Диска». A step is done or skipped (skipping takes a reason, `ck_offboarding_step_skip_note`); completing a password or retrieve step closes the holder row it was about; the last step closes the list. A failed trainee's list never says «архів». `restore_worker` cancels an open list («скасовано — повернувся»); nothing in it is deleted (Ш). `services/offboarding.py`, `tests/test_accesses.py`.

### Changing a payroll number ends the sessions it named

Finding M-1 of the same audit. The number is the cookie's `sub`, so `update_worker_profile` changing `unique_code` killed every cookie the person held whether or not anybody said so. What they experienced was 401 on every request mid-shift while the device list went on calling the session live; what the person who made the edit saw was a successful save.

Same pair, same reasons: `worker.token_version += 1` and `revoke_all(db, worker.id, "Змінено табельний номер")`, inside the `if new_code != worker.unique_code` branch so that a rates-only or posts-only save signs nobody out.

`set_worker_elite` goes through `_assert_can_manage` too. It changes nothing today — `MANAGE_SYSTEM` sits on the two rank-6 bundles and nowhere below them — but the moment a bundle carrying it can exist lower down, handing a peer the control panel is exactly the sideways promotion the ladder refuses.

**The order roles are LISTED in is `display_order`, not rank.** Two bundles can share a rank — «Директор» and «Програміст» both stand on 6 — and sorting by rank leaves the tie to whatever order the role map happens to be written in, which is how «Керівник» came to be listed above «Директор» in three separate places back when those were two names for one bundle. The column settles it: rank is a coarse ladder for «who may edit whom», and the plant can seat two bundles on one step from the panel. The server ships `display_order` on `GET /admin/roles` (ascending, in tens, so a role can be slotted between two without renumbering); `Frontend/src/lib/roles.ts` mirrors it as `SYSTEM_ROLE_ORDER` for the dossier's Select. An unlisted role sorts to the BOTTOM (`UNORDERED_ROLE = 999`) — defaulting to 0 would park an unknown role above «Директор».

## Signing out

`POST /auth/logout` clears the cookie server-side, and the **only** way out of the app on the client is `useLogout()` (`features/auth/hooks/useLogout.ts`). Three screens — the control panel, the HR calendar and the warehouse — used to call `clearAuth()` on its own. That empties localStorage and nothing else: the `worker_code` cookie stayed alive, `useManagementSession` re-read it and went on answering «доступ є», and none of the three navigated anywhere, so the button changed nothing at all on screen («в пустоту нажимать её или нет» — the owner, 19.08.2026).

The hook does four things in order and all four matter: confirm, `authApi.logout()`, `clearAuth()`, `navigate('/')`, then `queryClient.clear()`. The cache is emptied because it holds the last person's surnames, rates and attendance, and a wall tablet is shared. The server call is wrapped in `try/catch` — a network blip must not be able to keep somebody signed in, and the cookie then dies of its own expiry. One screen is deliberately not a logout at all: `ForemanDashboardDirect` is a director stepping back into the control panel, so it passes `logoutLabel="Назад до панелі керування"` and navigates rather than signing out. `useLogout.test.tsx`.

## Session revocation (token_version)

The cookie payload is `{"sub": code, "ver": token_version}`, minted only via
`create_session_token()`. A role change (`update_worker_role`) bumps
`workers.token_version`, so every cookie minted earlier answers 401 «Сесія
недійсна» — a demoted director does not keep director access for the rest of
the cookie's lifetime (7 days for management, renewed on activity). Legacy tokens without `"ver"` read as version 0, matching
the backfilled column, so deploying this logged nobody out. The same check
runs in `/auth/check`, `/foreman/check-session` and the WebSocket dashboard
subscription.

**Changing your OWN role does not sign you out.** The counter still moves — so
every other copy of your cookie dies — but the role endpoint mints a
replacement and sets it on the same response, and answers
`session_refreshed: true` so the panel knows to redraw rather than redirect.
Nothing is protected by revoking there: the request arrived signed by a live
cookie, and the server is the party that changed the role. Before this, the
owner moved himself between the two bundles standing at rank 6 and watched every
panel empty out, because the open page kept sending a cookie the bump had just
killed (report, 19.08.2026). The replacement's lifetime comes from
`session_expire_minutes(new_role)`, not the old one: a bundle that drops
`long_session` has to shorten the cookie along with the rights.

**Because the bump kills the session, a role change cannot be announced with a
toast.** `update_worker_role` stamps `role_notice_from` / `role_notice_at` on
the *victim's* row (never the actor's — they are the one who just did it), and
`GET /auth/role-notice` reads it back at the person's next login;
`POST /auth/role-notice/ack` clears both columns. One pair of routes rather
than a field on two different session answers, because the notice is owed
equally to a promoted manager (`/foreman/check-session`) and a demoted worker
(`/auth/check`), and the frontend then needs one component instead of two cache
readers. Anybody who already has a linked chat also gets a Telegram message on
the spot; the column is for everybody else.

The other revocation path is a permission-bundle edit (`_bump_holders` in
`role_service.py`), and since 21.08.2026 it *can* reach the actor: full
authority manages its own step, so a «Директор» may untick a right on the
bundle they are wearing. It gets the same repair for the same reason —
`update_role` answers `session_refreshed: true` and the route sets a
replacement cookie — and `_bump_holders` spares the actor's own device row
(`keep_session`) so the replacement does not point at a session that was just
ended.

## The devices somebody is signed in on

`token_version` is revocation with one setting: everything, everywhere, at
once. It is the right answer to a demotion and the wrong answer to «я заходив
з чужого телефона» — ending that one phone should not sign the foreman out of
the tablet in his hand. So since `a9f4d21e6b70` the cookie also carries a
`sid`, and `worker_sessions` holds one row per signed-in device:
`core/sessions.py` is the whole of it.

| Where | What happens |
|---|---|
| `POST /auth/login`, `POST /foreman/auth-status/{token}` | `open_session()` writes the row **before** the token is minted — a cookie naming a session that does not exist is one `get_current_user` refuses |
| `get_current_user` | refuses a token whose row is missing or revoked, stamps `last_seen_at` (throttled to `SEEN_THROTTLE`, 5 min), and extends `expires_at` when the sliding renewal re-mints the cookie |
| `GET /auth/sessions` | the person's own list, current device first |
| `DELETE /auth/sessions/{id}` | ends one; if it is the one asking, the cookie is cleared in the same response and `ended_self` says so |
| `DELETE /auth/sessions` | ends the others **and** bumps `token_version`, then re-mints this device at the new version |
| `DELETE /auth/devices/{id}`, `DELETE /admin/devices/phones/{id}`, «Замінити телефон» | a **phone** ends every session on it: `worker_sessions.device_id` → `revoke_for_device` («СК-30», «A worker signs in from a known phone») |
| `POST /auth/logout` | ends the row behind the cookie. Reads the cookie softly, with no `get_current_user`: signing out has to work from a broken session, which is often why somebody is pressing it |
| 03:00 nightly | `unexported_shifts.remind_unexported_shifts` reminds the supervisors about shifts older than 60 days that never reached a report; it deletes nothing («Ш-1», 16.10.2026 — the site keeps shifts, attendance, output and both journals for all time) |
| 03:10 nightly | `retention_job.apply_retention_windows` («Ш-5», 16.10.2026) deletes finished sessions unused for longer than the `sessions` window of `retention_windows` (seeded 30 from the old setting, edited in «Система» → «Зберігання даних», «Назавжди» selectable) — a live row is never in range, whatever its dates say (`core.sessions.prunable`, the predicate the card's count reads too) |

Three rules the rest of the code depends on.

**A token with no `sid` is still valid.** Every cookie in the plant on deploy
morning was minted before the claim existed, and refusing those would have
signed the whole shift out at 06:00 — which is not a security improvement.
They are governed by `token_version` exactly as before. `session_still_open()`
answers `True` for `None` for this reason, and the three routes that read the
cookie without `get_current_user` — `/auth/check`, `/foreman/check-session` and
the WebSocket dashboard handshake — all call it.

**And such a cookie is adopted onto the list on sight.** It used to be merely
invisible, on the reasoning that there is nothing honest to say about a device
nobody recorded. That is true and it is useless: «Пристрої» is a screen people
open *because* they suspect a session they did not start, and an empty list is
the worst possible answer to that question. The person most likely to still
hold a pre-sessions cookie is whoever has not had to sign in since — a
management session lasts a week and renews itself on activity — which is the
owner, and it is the owner who found his own list empty on 27.08.2026.

So `get_current_user`, meeting a valid cookie with no `sid` on a long-session
bundle, writes the row from the request in hand (`adopt_legacy_cookie`) and
re-mints the cookie carrying its id. Four things make that safe, and each is a
test in `tests/test_legacy_cookie_adoption.py`:

- **The `sid` is derived from the cookie**, `blake2s` of the token
  (`session_id_for_cookie`), with `ON CONFLICT DO NOTHING` behind it. A
  dashboard fires a handful of requests the moment it loads, all carrying the
  same cookie and none holding the answer to the others; random ids would have
  written a row each, and `MAX_LIVE_SESSIONS` trimming would then have revoked
  the person's real devices to make room for the duplicates.
- **The clock does not move.** The re-minted cookie carries its predecessor's
  remaining lifetime and the row's `expires_at` matches, so being adopted is
  not a quiet week's extension — otherwise never signing in would be the way to
  live forever. Exactly one `Set-Cookie` goes out either way: the sliding
  renewal and the adoption are mutually exclusive branches.
- **Every refusal comes first.** A cookie killed by a `token_version` bump, an
  archived account, a missing second factor — each still dies exactly as
  before, and none of them leaves a device behind on the way out. A row written
  for a login that was refused is this feature inventing evidence.
- **Workers are left alone.** Their cookie is twelve fixed hours from a QR scan
  on a shared tablet; they have no device list to appear in, and re-issuing the
  cookie is the one thing `session_renewal` refuses to do for them — a session
  that kept sliding forward would end the shift belonging to whoever touched
  the tablet last.

The whole thing ages out on its own: once no pre-sessions cookie is left alive
anywhere, the branch is dead code and can go.

**And it says which way it went.** For a day it did all of the above in
silence, and both give-ups — a cookie whose `exp` will not decode, a row that
could not be established — returned quietly to «carry on as before». That is
the correct behaviour and the wrong amount of noise: the only symptom of either
is a device list emptier than the person expected, on the one screen where an
empty answer is indistinguishable from a true one. `prometheya.security` now
logs an INFO on every adoption and a WARNING on each of the two refusals.

There is a third way for the list to stay empty and it is not a bug in this
code at all. Adoption is gated on `password_2fa_roles()`, read live from
`roles.long_session`, so clearing that tick in «Системні ролі» switches the
feature off for an entire management bundle without a line changing.
`warn_if_long_session_flag_cleared` compares the live set against
`BUILTIN_ROLES` and files one warning per role per process — once, not per
request, because such a person's cookie never gains a `sid` and so takes the
branch on every call they make. A role a director invented is not compared
against anything: whether it should hold a week is recorded nowhere but the
table.

The three routes that read the cookie past `get_current_user` still do not
adopt. They were considered and left alone: a row is only worth writing
together with the re-minted cookie that names it, because «Завершити сеанс»
next to a device whose cookie carries no `sid` is a button that cannot do what
it says. Whoever holds a legacy cookie reaches a protected route within the
same page load, and `get_current_user` does the whole job there.

**A row is never deleted to end a session.** `revoked_at` and `revoked_reason`
are stamped instead, because «вийшов о 14:20» beside a device is the answer
somebody asking about a strange login actually needs. Revoked and expired rows
stay in the list for the same reason.

**The label is computed once, at login.** `device_label_from()` is a crude
User-Agent read — «Chrome на Android» — because its whole job is to let
somebody pick their own phone out of a list of two. It is stored rather than
re-derived so it cannot change under them because the parser improved, and it
says «Невідомий пристрій» rather than guessing confidently and wrongly. The raw
header is kept beside it: the label is a guess, and when somebody says «це не
я» the evidence should not have been prettified away.

Both revocations fire wherever a session is being killed on purpose, and they
are not interchangeable: the rows are what make the list honest, the counter is
the only thing that reaches a cookie from before the list. A role change ends
the victim's devices (`revoke_others`), issuing a temp password ends all of
theirs (`revoke_all`), a bundle edit ends every holder's (`revoke_for_role`) —
each sparing the actor's own device when the actor is the subject. Tests:
`test_worker_sessions.py`.

## «Мій профіль» — the two fields a person owns

`GET`/`PATCH /auth/profile` (`services/self_profile.py`) is the only route on
which somebody edits their own account, and it takes a body with **two keys**:
`phone` and `email`. Name, surname and payroll number are absent by design and
not guarded away — a guard is forgotten the next time the model grows a field,
and a field that does not exist cannot be sent. Those three go through whoever
holds `register_workers`, in the dossier, where the payroll number takes an
advisory lock. The owner's rule, 26.08.2026.

- Omitted means unchanged, `null` means clear — `model_fields_set`, the same
  contract the dossier uses. Saving an email must not wipe a phone, and an
  emptied phone is a state to reach deliberately.
- A taken number is refused with 409 **naming the holder**: a contact is nearly
  always typed onto the wrong card, not invented.
- Every change lands in «Журнал дій» as `action_type="Профіль"`. A phone is a
  credential here — `/auth/identify` finds a management account by number and
  offers it a password field — so moving one between cards moves who can start
  that login.
- `editable` travels down with the profile instead of being decided again on
  the screen. Tests: `test_own_profile.py`.
- **The belt: trust on first use is probation, not trust («СК-30», «СК-35»,
  «СК-36», P-59).** A phone trusted on the phone number and a live code alone may
  do nothing in its first 2 h that outlives its session or widens the account's
  circle. One predicate, `worker_devices.belt_refuses`: a session younger than 2 h
  whose phone is not trusted, or is trusted with `first` or `chief:<id>` less than
  2 h ago. A chief's word counts with first use because a keeper's yes opens the
  cabinet for the morning, and it is not the person's yes: such a phone changes no
  contact, PIN or chat and vouches for nobody until it is 2 h old. A phone the
  person themself vouched for (`device`, `telegram`) passes at once. Every such
  action calls it, each with its own sentence:

  | Action | Refusal |
  |---|---|
  | `PATCH /auth/profile`, `PUT /auth/station-pin` | «Цей вхід ще свіжий, а телефон новий — змінити контакти чи PIN-код можна через 2 години після входу»; management exempt (`floor_proof_required`) |
  | `POST /auth/devices/requests/{id}` | «Цей телефон довірений лише сьогодні — підтвердити інший можна через 2 години після входу або через керівника» |
  | `POST /auth/profile/telegram-link` | «Цей телефон довірений лише сьогодні — підключити Telegram можна через 2 години після входу» |
  | `DELETE /auth/devices/{id}` of another phone | «Цей телефон довірений лише сьогодні — забути інший можна через 2 години після входу або через керівника»; the phone in hand may always forget itself |

  The last row is the spec's principle applied one step further than its list: a
  phone that could forget the bound-from phone could drop the real chat, which is
  the very loop this closes. `belt_lifts_at` is what `can_answer_at` says, whichever
  of the session and the trust reaches 2 h first. A cookie naming no session row
  is older than the belt by construction and stays under `token_version` on the
  first row; the other three refuse it (`refuse_on_probation`), because a phone
  asking to vouch has to be found first.

On screen it is one dialog, `features/profile/MyProfileModal.tsx`, with the
device list above as its second tab: «звідки я заходив» is asked in the same
breath as «який у мене номер». It is reachable from the sidebar footer and the
phone top bar (`AppShell` raises `onOpenProfile`; the three shells that mount
it own the dialog, because `components/` does not import from `features/`),
from the foreman panel's header, and from the worker's own phone beside «Вийти
з акаунта» — the only screen most of the plant ever sees. No permission gate
anywhere: it is the caller's own account, and a worker with no rights at all
must still be able to see that their number was used from a phone they do not
own.

## «Налаштування» — the account's own screens

`PUT /auth/ui-settings` (`services/ui_settings.py`), the third tab of the same
dialog, batch «Д7». Self-scoped exactly as the device list is: no `Permission`
dependency, `current_user.id` is the only worker id in any signature in the
service, and `RateLimit("ui_settings", 60, 600)` is the whole of the gate. What
somebody's own roster looks like is not an authorization question.

- **Reading is not a route.** The answers ride `/foreman/check-session`, which
  every panel already reads on mount — the same carriage `must_change_password`
  uses, for the same reason. A separate `GET` would mean the roster paints once
  in the shipped state and again a moment later in the person's own, and the
  thing being settled here is a colour on sixty cards.
- **No row means the shipped defaults**, not «everything off». `DEFAULTS` in the
  service states them a second time beside the `server_default` on the column,
  because a person who has never opened the tab has no row to read; the two have
  to agree, and the test that pins it is `test_defaults_without_a_row`.
- **An omitted key means «не чіпати».** The payload is all-optional and `None`
  is dropped before the write, so a screen saving one switch cannot reset the
  others on the way past — the same `model_fields_set` contract as the profile,
  reached with defaults instead of the sentinel.
- **The write is an upsert** (`ON CONFLICT DO UPDATE`, invariant 8). Two open
  tabs saving for the first time at once would otherwise be a duplicate key on
  a primary key.
- **Nothing is journalled.** «Журнал дій» is what one person did to another
  person's account; a switch that changes only what the person themself sees
  would bury the entries that matter. Tests: `tests/test_ui_settings.py`.
- **`show_present` / `show_absent` are saved by the screen that draws them**
  (item К-N11, owner 11.09.2026, on dev 12.09.2026, deployed 14.09.2026). The foreman's attendance
  tab writes the two roster switches here as they are tapped, rather than
  sending anybody to «Мій профіль» to keep a choice they are looking at. On the
  tablet they are seeded back out of the session check by
  `useAttendanceVisibility`, which holds the working copy in the foreman store
  so the roster still filters at the speed of a finger; a refused write puts
  the switch back where the server has it. The seed is a **layout** effect
  because the roster reads the store: copied after the first paint it would
  show the whole crew for a frame to somebody who had switched half of it away,
  and `ForemanDashboardDirect` has the session answer in hand before this tab
  is mounted at all. The reason they are not in
  `localStorage` is the reason the tint is not: a shared tablet's browser would
  answer with the last foreman's choice (question 14).

`worker_ui_settings` is a table, not columns on `workers` — `select(Worker)`
runs every two minutes on every open panel, and `WorkerPhoto` is the precedent.
Each future setting is one more `NOT NULL` column with a server default and one
more entry in `DEFAULTS`; there is no JSON blob, and `docs/database.md` has why.

### «Нововведення» — what this person has already read («Р-24», 24.09.2026; «Ю», 17.10.2026)

`POST /api/v1/changes/seen {up_to}` (`api/routers/changes.py` →
`services/ui_settings.mark_changes_seen`) writes
`worker_ui_settings.seen_changes_at`; `GET /api/v1/changes` carries it back as
`seen_at` beside the list, and check-session still carries it as
`seen_changes_at` (null = never read). The entries live in
`Backend/data/changes.json` (`docs/frontend.md`, «Нововведення»); the server
keeps one timestamp per account and nothing else. Self-scoped like the
switches above: no `Permission`, `RateLimit("changes_seen", 60, 600)`, no
journal line. Reading the list needs the panel (`ACCESS_CONTROL_PANEL`); the
workbook `GET /director/changes/export.xlsx` is rank 6 (`RequireRank`,
«Нововведення вивантажують лише директор і програміст.»).

- **`up_to` is the newest entry the card showed, never the moment of the
  press.** An entry reaches the plant with the build that carries it, which can
  be days after the sentence was written; a stamp taken from the clock between
  those two moments would hide that entry forever from whoever pressed
  «Прочитано» in the gap.
- **The stamp only moves forward** — `GREATEST` in the upsert — so a second
  device still on yesterday's bundle cannot bring back what was read.
- **It never passes the server's clock**, so a hand-made request cannot hide
  entries that have not been written yet.
- **A naive time is refused** (422, `AwareDatetime`): «21:00» alone is a
  different moment in Kyiv and on the server's UTC clock.

Tests: `tests/test_changes_seen.py`.

## «Сповіщення» — who hears what, and what a person may switch off

`GET`/`PUT /auth/notification-prefs` (`services/notification_prefs.py`), the
fourth tab of «Мій профіль», batch «К-N17» (the owner, 11.09.2026). Self-scoped
exactly as the two tabs above it: no `Permission` dependency, `current_user.id`
is the only worker id in any signature, and `RateLimit("notification_prefs", 60,
600)` is the whole of the gate.

Until this landed, being sent a notification was a matter of RIGHTS and of
nothing else. Every audience was derived from a `Permission` at the emitter, so
everybody holding it got every message that right carried — correct about
eligibility, silent about preference. `shift_submitted` is the case the owner
named: every `VIEW_ALL_LOGS` holder on the plant, every time any foreman saved
any report.

**The catalogue is `core/notification_kinds.py`** and it is an audit, not a
list somebody invented: every row names the module and function that composes
the message (`sent_by`), and `tests/test_notification_prefs.py` RESOLVES every
one of those names, so the table below is checked by the suite rather than
believed. `offered_to` is the right the audience is derived from; `None` means
the message is about the person themself.

The first pass (11.09.2026) grepped `send_message(` / `notify_chats(` /
`management_chat_ids(` and so read none of `auth_bot.py`, which sends through
telebot as `bot.send_message`. It therefore missed the appeal fan-out — every
foreman in the plant, over one foreman's name, which is exactly the noise this
item exists to let somebody decline — and nine of its `sent_by` names had been
written from memory and resolved to nothing. Both were repaired on 12.09.2026;
the resolve test is there so the column cannot rot again.

| Kind | Українською | Importance | Offered to | Mutable | Composed in |
|---|---|---|---|---|---|
| `login_2fa` | Підтвердження входу | important | — | **no** | `telegram_service.send_tg_confirmation` |
| `login_alarm` | Тривога: невдалі спроби входу | important | — | **no** | `telegram_service.send_tg_alert`, `telegram_service.watch_the_day_of_wrong_passwords` |
| `password_reset` | Ваш пароль скинуто | important | — | **no** | `admin_roles.reset_worker_password` |
| `password_changed` | Ваш пароль змінено | important | — | **no** | `admin_roles.change_worker_password` |
| `password_change_failed` | Невдала спроба змінити ваш пароль | important | — | **no** | `admin_roles.change_worker_password` |
| `password_window` | Вікно для пароля відкрито | important | — | **no** | `admin_roles.reopen_first_password_window` |
| `account_relinked` | Акаунт прив'язують до іншого чату | important | — | **no** | `auth_bot._ask_the_bound_chat` |
| `phone_vouched_by_chief` | Керівник підтвердив ваш новий телефон | important | — | **no** | `telegram_service.send_phone_vouched` |
| `chat_gone_with_phone` | Telegram відв'язано разом із телефоном | important | — | **no** | `telegram_service.send_chat_unbound_with_phone` |
| `security_admin_change` | Нова влада в системі | important | `VIEW_ACTION_LOGS`, rank ≥ 5 only (`offered_from_rank`) | **no** | `power_watch.census`, `power_watch.announce` |
| `offboarding_due` | Офбординг: прострочені кроки | important | `MANAGE_ACCESSES`; each assignee hears their own overdue steps whatever their right | **no** | `offboarding.send_overdue_reminders` (09:00, «И-5b») |
| `seat_today` | Ваш стіл на сьогодні | important | — | **no** | `seat_notice.notify_seats` |
| `shift_submitted` | Бригадир здав звіт | routine | `VIEW_ALL_LOGS` | yes | `foreman_service.close_shift_and_notify`, `._notify_other_admins` |
| `shift_closed_for_you` | Вашу зміну здали за вас | important | — | **no** | `foreman_service.close_shift_and_notify` |
| `shift_reopened` | Звіт відкликано після вивантаження | important | `OVERRIDE_ATTENDANCE` | yes | `foreman_service.reopen_shift` |
| `draft_reminder` | Нагадування здати звіт | routine | `SUBMIT_REPORTS` | yes | `export_job.draft_reminder_to_foremen` |
| `conflict_warning` | Розбіжності у звітах за день | important | `SUBMIT_REPORTS` | yes | `conflict_watch._warn_involved_foremen`, `conflict_watch.send_conflict_notice` («Повідомити про розбіжність», «Р-23») |
| `complaint` | Скарга на ваш звіт | important | `SUBMIT_REPORTS` | yes | `foreman_service.process_complaint` |
| `trainee_prompt` | Закінчилось стажування | routine | `SUBMIT_REPORTS`, narrowed at the emitter to «Груп лідер» and «Керівник зміни» («Р-17») | yes | `trainee_promotions._tell_the_foremen` |
| `broadcast` | Повідомлення від керівництва | important | `SUBMIT_REPORTS` | **бригадир і вище** | `broadcast_service.send_telegram_broadcast` |
| `appeal` | Апеляція бригадира | important | `SUBMIT_REPORTS` | yes | `auth_bot.process_appeal_step` |
| `export_done` | Табель дня вивантажено | routine | `SUBMIT_REPORTS` | yes | `export_job._notify_export_result` |
| `export_failed` | Помилка вивантаження табеля | important | `SUBMIT_REPORTS` | **no** | `export_job._notify_export_result` |
| `day_unlocked` | Табель за день розблоковано | important | `OVERRIDE_ATTENDANCE` | yes | `director_day_export.reopen_exported_day` |
| `stale_shifts` | Старі зміни без вивантаження | routine | `OVERRIDE_ATTENDANCE` | yes | `unexported_shifts.remind_unexported_shifts` |
| `defect_weekly` | Тижневий звіт про брак | routine | `ACCESS_CONTROL_PANEL` | yes | `conflict_watch.weekly_defect_report` |
| `day_digest` | Підсумок дня і тижня | routine | `ACCESS_CONTROL_PANEL`, with `VIEW_ALL_LOGS` at the emitter | yes | `day_digest.send_digest` (18:00 Mon–Sat; the week Monday 08:00; once per period and day, «АВ-3») |
| `worker_idle` | Людина за столом довго без сканувань | routine | `SUBMIT_REPORTS`, narrowed by reach; `MANAGE_PRODUCTION` hears everybody; never about oneself | yes | `idle_watch.notify_idle_workers` (every 15 min, Mon–Sat 06:00–18:59; the silence inside the shift and outside the breaks since «АВ-2»; once per binding and «since») |
| `quality_person` | Частка браку людини вища за поріг | routine | `SUBMIT_REPORTS`, narrowed by reach; `MANAGE_PRODUCTION` hears everybody; never about oneself | yes | `quality_alerts.check_defect` (once a person a day) |
| `quality_article` | Частка браку виробу вища за поріг | routine | `MANAGE_PRODUCTION` | yes | `quality_alerts.check_defect` (once an article a day) |
| `refusal_streak` | Стіл кілька разів поспіль відмовив у скануванні | routine | `SUBMIT_REPORTS` reaching the table's holder, `MANAGE_PRODUCTION`; a free table: `MANAGE_PRODUCTION` | yes | `quality_alerts.check_streak` (once a streak) |
| `label_runs_closed` | Уночі закрито зупинені запуски друку наклейок | routine | `MANAGE_PRODUCTION` | yes | `label_run.close_undecided` (23:40, one message a night, only when a stopped run was closed; «ДР-1», `docs/printing.md`) |
| `worker_request_new` | Новий запит працівника | routine | `EXPORT_SALARY` | yes | `worker_requests._tell_the_office` |
| `worker_request_other_new` | Нове звернення: інше | routine | `ANSWER_STAFF_REQUESTS` | yes | `worker_requests._tell_the_office` («Нове звернення працівника: інше.» — no words, no name, «ЗК-1» D9) |
| `worker_request_bug_new` | Нове повідомлення про помилку | routine | `ANSWER_BUG_REPORTS` | yes | `worker_requests._tell_the_office` (the post, 120 characters, the count of files) |
| `request_media_storage_full` | Сховище файлів звернень заповнюється | important | `ANSWER_BUG_REPORTS` | yes | `request_files.warn_the_programmer` (from 16 GiB, once a day) and `_guard_the_disk` (under 10 GiB free, once a day, its own key) |
| `worker_request_answer` | Відповідь на ваш запит | important | — | **no** | `worker_requests._tell_the_worker` |
| `post_added` | Нова посада у довіднику | routine | `MANAGE_POSTS` | yes | `admin_posts.create_specialization` |
| `post_deletion_requested` | Запит на видалення посади | important | `MANAGE_POSTS` (sent to rank ≥ 5 only) | yes | `post_requests._tell_the_deciders` |
| `post_deletion_decided` | Рішення щодо вашого запиту про посаду | important | — | **no** | `post_requests._tell_the_asker` |
| `model_processed` | 3D-модель оброблено | important | — | **no** | `model_worker._tell_the_uploader` (the uploader alone; nothing without a bot chat — the panel is the channel) |
| `worker_starts_today` | Сьогодні виходять на роботу | routine | `REGISTER_WORKERS` | yes | `employment_dates.unarchive_started` |
| `order_placed` | Нове замовлення | important | `MANAGE_ORDERS`, `SUBMIT_REPORTS`, `MANAGE_PRODUCTION` | yes | `order_service.announce` (never to the actor; only a senior's rank or an office post, whatever rights a line worker was given by hand, and no outside partner: `hears_of_orders`, 14.12.2026) |
| `order_changed` | Замовлення змінено | important | `MANAGE_ORDERS`, `SUBMIT_REPORTS`, `MANAGE_PRODUCTION` | yes | `order_service.announce` (the difference in words, `order_reads.change_line`) |
| `order_shipped` | Замовлення відвантажено | routine | `MANAGE_ORDERS`, `SUBMIT_REPORTS`, `MANAGE_PRODUCTION` | yes | `order_service.announce` |
| `order_cancelled` | Замовлення скасовано | important | `MANAGE_ORDERS`, `SUBMIT_REPORTS`, `MANAGE_PRODUCTION` | yes | `order_service.announce` (with the reason) |
| `order_stock_short` | Для замовлення не вистачає комплектуючих | important | `MANAGE_ORDERS`, `VIEW_WAREHOUSE` | yes | `order_service.announce_stock` — on the change into short, at placement or correction (never to the actor) |
| `order_stock_ok` | Для замовлення тепер вистачає комплектуючих | routine | `MANAGE_ORDERS`, `VIEW_WAREHOUSE` | yes | `order_service.recheck_short` after a receipt, or `announce_stock` on a correction out of short |
| `printer_appeared` | Новий принтер на ПК столу | routine | `MANAGE_PRINTERS` | yes | `device_inventory.sync_devices` (a Godex attached to no card) |
| `printer_lost` | Принтер зник з ПК столу | important | `MANAGE_PRINTERS` | yes | `device_inventory.confirm_lost` (attached cards only, after 30 s) |
| `scanner_lost` | Сканер зник з ПК столу | important | `MANAGE_PRODUCTION` | yes | `device_inventory.confirm_lost` (rows marked «сканер» only, after 30 s) |
| `station_offline` | ПК столу не на зв'язку | important | `MANAGE_SYSTEM` (since «АВ-2») | yes | `station_watch.watch_stations` (5 min silent, 06:00–19:00 Mon–Sat, once per silence) |
| `agent_update` | Оновлення агентів ПК столів | important | `MANAGE_SYSTEM` | yes | `agent_release.tell` («ПГ-6b»: a failed version once per PC and version, a halt and the end of a rollout once per version; a `busy` refusal and a `deferred` send nothing) |
| `warehouse_confirm` | Підтвердіть отримання матеріалу | important | `SUBMIT_REPORTS`, `MANAGE_WAREHOUSE` | yes | `warehouse_service.process_transaction` (the person issued to); `foreman_warehouse._tell_the_storekeepers` (every `MANAGE_WAREHOUSE` holder but the actor, when a foreman records a take or a return from the phone, «Ж-4b») |
| `low_stock` | Матеріали закінчуються | routine | `MANAGE_WAREHOUSE` | yes | `stock_prediction.analyze_stock_and_predict` |
| `backup_ok` | Бекап бази вдався | routine | `MANAGE_SYSTEM` | yes | `backup_job._notify_backup_success` |
| `job_failed` | Збій фонової задачі | important | `MANAGE_SYSTEM` | **no** | `scheduler_service._alert_admins_job_failed` |
| `component_down` | Частина системи не відповідає | important | `MANAGE_SYSTEM` | yes | `heartbeat.report_component_changes` |
| `stealth_expiry` | Закінчився термін стелсу | routine | `MANAGE_SYSTEM` | yes | `stealth_expiry.expire_stealth` |
| `hik_sync` | Hik-Connect: прохідна не синхронізована | important | `MANAGE_SYSTEM` | yes | `hik_sync._alert_management` — the refused key, or persons left unsynchronised (once a day each) |

- **A kind may be offered to more than one right** («У-2», 02.10.2026). The
  four order kinds go to the placers (`MANAGE_ORDERS`), the foremen
  (`SUBMIT_REPORTS`) and the plant (`MANAGE_PRODUCTION`) — the owner's «всем».
  `offered_to` is a tuple there; `audience(kind)` returns it, eligibility and
  the mute refusal read «holds any of them», and every older kind keeps its
  one right. The actor never hears about their own act.
- **The never-mutable set is what keeps «вимкнено» honest.** The seven messages
  an account gets about ITSELF (`login_2fa`, `login_alarm`, `password_reset`,
  `password_changed`, `password_change_failed`, `password_window`,
  `account_relinked`), the answer to
  your own request, your own shift closed for you while you pressed nothing,
  and `job_failed` — whose audience is `MANAGE_SYSTEM`, so the programmer and
  the director. Silence about a crashed job is indistinguishable from a calm
  night, and `backup_ok` beside it is only meaningful if somebody notices it
  stop. The self-addressed six go to one chat each and run through no filter
  at all — there is nothing to filter and nobody may switch them off — but
  they are catalogued anyway, so «may I be sure a password change still
  reaches me?» is answered by the table rather than by the absence of a row.
- **New power is said out loud** («M2-20f», 03.10.2026). `security_admin_change`
  goes to the journal's readers at rank 5 and above — «Керівник зміни»,
  «Директор», «Програміст», hidden accounts included, because it is an alarm
  and not a mailing — and nobody may switch it off. Two halves:
  - **the census** (`services/power_watch.census`, run by the minute pulse):
    who stands at rank 4 or above and who holds one of `SENSITIVE_RIGHTS`
    (`MANAGE_SYSTEM`, `MANAGE_DEVICES`, `DELETE_ACTION_LOGS`, `VIEW_AS_OTHER`,
    `ERASE_LABELS`, `ASSIGN_EXTERNAL_POSTS`) is compared with the last minute's
    answer, kept in Redis (`power_census:v1`). A census rather than a hook in
    every writer: five places assign `system_role`, bundles and personal
    rights are edited elsewhere, and the path an alarm exists for is the one
    nobody wrote. Who did it is read from the journals of the same window —
    the person's own lines (registration, post, rights) or, for a bundle edit,
    the plant journal's «Ролі»; when the window holds neither, the message says
    the change was made around the panel (database, migration or script).
    The first look in an empty Redis is silent — it takes the plant as it is.
    Losing power is not news. Each gain also writes a «Безпека» journal row,
    kept forever;
  - **the acts** with no state to compare, told by their writers after the
    commit (`power_watch.announce`): the kiosk password set, changed or reset,
    a view-as session opened, somebody else's password changed or reset.
  `offered_from_rank` (new on `NotificationKind`) is what keeps the screen
  honest: a rank-4 holder of `VIEW_ACTION_LOGS` is never written to, so the
  kind reads «не надходить» there instead of «завжди надходить».
- **`export_done` and `export_failed` are two kinds because they are two
  messages.** `_notify_export_result` has three branches and only the first
  means the workbook reached Drive; the other two ATTACH the `.xlsx` precisely
  because it did not. While one routine kind fed all three, switching off
  «Табель дня вивантажено» — or merely choosing «Лише важливі» — also stopped
  the Drive-failure alarm and the only copy of the day's paperwork that exists
  off Drive: the very «a mute took the alarm down with it» defect this item
  exists to remove. `_admin_chat_ids` filters once per kind and returns both
  sets, and `tests/test_notification_prefs.py` pins the split. **Since
  12.09.2026 `export_failed` cannot be muted at all** (owner's decision): the
  split stopped a mute of the evening notice from taking the alarm with it but
  left the alarm switchable under its own name, and the evening it matters is
  the evening nobody is expecting it.
- **One kind is answered by the ladder rather than by the kind** (owner,
  12.09.2026). «Повідомлення від керівництва» may be switched off from
  `FOREMAN_RANK` (3, «Бригадир») up and not below it: a senior solderer and a
  senior welder always hear an announcement, while a foreman, «Керівник
  зміни», «Груп лідер», the director and the programmer may decline one. No
  right marks that line — a senior holds `SUBMIT_REPORTS` exactly as a foreman
  does, which is why he is in the audience at all — so `allowed()` takes a
  rank, `catalogue()` answers `mutable` per person, and the screen writes
  «вимикає лише бригадир і вище» under the fixed switch instead of «завжди
  надходить». One limit of the threshold, written where it is defined: a post's
  own bundle carries whatever rank the director gave that post. «Груп лідер»'s
  base stands at 4 since Л-2c («c7e3a1d9b620», 14.09.2026), so its wearer
  declines the broadcast by rank the way a foreman does — which is what the
  line above already promised about the job and what the bundle now answers.
  The pre-Д1 senior who wore «Бригадир» outright was the other limit, and the
  plant census of 14.09.2026 found none: both seniors had worn their post's own
  base since Д1. If one turns up, «Повернути права посади» is the repair.
- **`backup_ok` is offered where `MANAGE_SYSTEM` is held and nowhere else** —
  never a foreman. That was already true of the emitter; the catalogue now
  pins it, and `test_notification_prefs.py` fails if it drifts.
- **The emitters were not restructured.** Each call site replaced its own
  `{w.tg_chat_id for w in recipients}` with
  `notification_prefs.filter_chats(db, "<kind>", recipients)` — the audience is
  still chosen by the right, and the filter only ever removes from a list
  somebody else built. Three sites hold chat ids rather than rows and call
  `filter_chat_ids`; three hand `Worker` rows straight on and call
  `filter_workers` — two to `notify_admins_about_shift`, and the bot's own
  appeal loop, which sends through telebot and so was invisible to the first
  audit. A chat id matching no worker is kept, because an unreadable row must
  not turn into silence.
- **`management_chat_ids` takes the kind.** Its two callers are not one
  message, and it keeps its own session for the reason its docstring gives: it
  is called by background jobs, one of which is reporting that the database
  may be the problem.
- **No row means «усі» and nothing muted**, the shape `worker_ui_settings`
  uses, so the day this landed not one message changed. The write is an upsert
  and nothing is journalled — the journal records what one person did to
  another's account.
- **The PUT refuses a mute it cannot honour**, naming the kind and the repair:
  a never-mutable kind, a kind this person is not eligible for, or a code this
  release does not know. `notification_prefs.refusal` holds those sentences,
  beside the catalogue they are about. Tests:
  `tests/test_notification_prefs.py`.

## «Моя явка» — the one timesheet write whose subject is the writer

`GET`/`PUT /auth/profile/attendance` (`services/self_attendance.py`). A senior,
a foreman, a shift lead and the director record how many hours they were at the
plant today, themselves. Before this the only writer of an attendance row was a
foreman submitting a shift, so anybody not in a crew reached the timesheet only
if somebody else thought of them (owner, 27.08.2026).

**The route carries no worker id and no date, and that is the guard.** There is
nothing on the wire to point the write at somebody else or at another day: the
cookie names the person, `today_kyiv()` names the day. Correcting a colleague,
or any day but today, stays where it was — the dossier and the foreman panel,
both behind `override_attendance`.

Three conditions, and all of them must hold:

- **Rank ≥ `SELF_MARK_RANK` (1).** Compared through `role_rank`, not against a
  list of codes, so a bundle the plant invents at rank 2 is management here
  without a deploy — the same shape as `SUPERVISOR_RANK`. A line worker is
  refused even with the switch on: their day is recorded by whoever watched
  them work, and on a `worker` card `can_mark_self` was a control with nothing
  behind it.
- **The bundle is not in `SELF_MARK_EXCLUDED_ROLES`.** One entry, `hr`, and it
  is a code rather than a rank because rank cannot say it: HR sits at 4,
  between the foreman at 3 and the director at 6, and both of those do mark
  themselves. The owner drew the line by name on 28.08.2026 — HR keeps the
  calendar and the paperwork for everybody else, and their own hours are
  entered the way any office worker's are. `a3f7c81b5d24` clears the switch
  that `f1b6d3e9c257` had set for them, and the dossier stops drawing it on an
  HR card; the check here is what actually refuses the write, and the other two
  exist so nothing offers a control that would be refused. **Nor is the post in
  `SELF_MARK_EXCLUDED_POSTS`** (16.10.2026, the owner's «Никогда сам»): one entry,
  `hr_manager`. The roles set matches the builtin `hr` bundle only, and the
  «HR-менеджер» post points at a hidden bundle of its own (`post_31` on the
  plant), so a new HR registered on the post sat at rank 4 above the floor and
  followed her switch like a senior. The post code closes that: HR never marks
  herself, whichever bundle she wears. `self_mark_is_offered` (and through it
  `may_mark_self`, the card's `marks_own_hours`, and since M2-21a (F7)
  `refuse_own_hours`) reads both sets; no default
  turns the switch on for an excluded card (`hr_manager` is not in
  `SELF_MARK_DEFAULT_POSTS`, and a test keeps the two sets apart), and the live
  HR's inert `true` from `d4a8f2c6e917` stays as it is — no data change.
- **`can_mark_self` is true.** Still a switch per person, and `f1b6d3e9c257`
  turned it on for the management ranks that now have somewhere to record it.
  Turning it off for one person takes the card away and leaves everything else
  alone.

**Where the switch starts is the post** («Ч-1», 16.10.2026; the owner's voice
note of 15.10). `SELF_MARK_DEFAULT_POSTS` in `services/self_attendance.py` —
`senior_solderer`, `senior_welder`, `group_leader` — start with it on; every
other post starts with it off, the shift lead, HR, the brigadier (`sub_admin`)
and the line included («изначально нельзя», «все остальные»). One predicate,
`default_can_mark_self(post_code)`, and `follow_post_default(worker, post)`
sets it and returns the journal fragment only when the value moved. Three
writers read it: `create_worker_manually` (a new card), the post change in
`update_worker_profile` (the NEW post's default, right after
`apply_post_rights`; the existing «може відмічати себе: Так/Ні» line is written
only on a change, and a value the same save sends is applied later and wins),
the trainee promotion (`trainee_promotions._apply_promotion`, because
`apply_post_rights` moves the bundle and nothing on the row), and «Повернути
права посади» (`admin_rights.apply_post_base`, which names the switch in its
journal line when it moved). The switch alone does not make that button
appear — `has_custom_rights` still counts the bundle and the two arrays — the
deviation is visible instead beside the switch, «За посадою: увімкнено /
вимкнено», from `self_mark_default` on the staff row. It is a default, not a
rule: the rank floor and the `hr` exclusion above still decide whether the
switch means anything, and live rows are untouched by the deploy — the shift
lead and HR keep what `d4a8f2c6e917` gave them (the owner's answer of
07.10.2026).

The cards that reached the three posts before the deploy are found by
`scripts/apply_self_mark_defaults.py`: dry run by default, it prints the live
rows on those posts whose switch is off, names masked as `<ПІБ>`;
`--apply` turns them on in one transaction with one «Профіль» line per person,
actor «Скрипт «Ч-1»». Nothing on another post is read. On the plant on
16.10.2026 every live senior and the group leader already held true, so the
script answers 0 there; it exists for a row that turns up later. Tests:
`test_self_attendance.py`, `test_post_change_rights.py`, `test_staff_rows.py`.

An exported day is refused like every other timesheet write
(`assert_day_not_exported`, `ShiftStateError`), the mark lands in «Журнал дій»
as `action_type="Явка"`, and the row is written by the same
`write_attendance_row` the foreman panel uses — one copy of the tombstone, the
lock, `marked_at` and `spec_code`, because a second would be a second set of
rules and they would drift.

**And from 28.08.2026 the shift will not go in until it is answered.** The
predicate above is public — `may_mark_self` — because `foreman_service` asks
the same question from the other side: `_assert_marked_self` refuses a submit
from somebody who may mark themselves and has not. One predicate and two
readers, deliberately, because a lock that demanded a mark this module would
then refuse is a shift nobody can hand in. What that lock does and does not
cover is in `docs/shifts-and-exports.md` («The submit will not take a day its
holder has not answered for»).

Which shift the row lands in, and why that decides whether it is ever paid, is
in `docs/shifts-and-exports.md` («A self-mark closes the shift it had to
create»). On screen: «Моя явка сьогодні» in the panel's «Огляд»
(`sections/widgets/MyAttendanceCard.tsx`, absent entirely for somebody who may
not mark themselves — HR included, who reads `allowed: false` with the real
state rather than a refusal, so the widget can say what the day holds without
offering a form) and a «Моя явка» block above the crew on the tablet
(`TabletApp/components/tabs/MyAttendanceBlock.tsx`). In the roster the mark
reads as «сам про себе» — `director_live.py` sends `is_self` beside `is_auto`,
because a day nobody else witnessed is worth reading differently from one a
foreman recorded. Tests: `test_self_attendance.py`.
