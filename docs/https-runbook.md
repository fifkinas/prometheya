# HTTPS on svarog.net.ua — the owner's runbook

One-time steps to put the factory on TLS, in order. The moving parts shipped
in the repo already: nginx is the TLS edge (`Frontend/nginx.conf` +
`Frontend/nginx-ssl.conf`), a `certbot` sidecar renews the certificate, and
`start-nginx.sh` enables the 443 server only when the certificate exists — so
every step below is safe to do gradually, and plain-http LAN access keeps
working throughout.

The security model after the switch: **management** (password + Telegram 2FA)
works from anywhere; **workers** (QR login, no password) are accepted only
from `FACTORY_LAN_CIDRS` — enforced by the backend per request
(`core/netpolicy.py`), with the Ukrainian refusal «Доступ можливий лише з
мережі підприємства».

## 1. DNS (cityhost.ua panel)

- A record: `svarog.net.ua` → the factory's public IP, TTL 600.
- Optional: `www` CNAME → `svarog.net.ua`.
- If the ISP hands out a **dynamic** IP, stop here and either order a static
  IP or set up DDNS first — Let's Encrypt is fine with either, but a silently
  changed IP takes the site down until DNS catches up.

## 2. Factory router

- Forward TCP **80** and **443** → the server (`192.168.0.109`).
- Enable **NAT loopback / hairpin** so on-site devices that open
  `https://svarog.net.ua` still arrive. Hairpinned clients keep their
  `192.168.0.x` source address — that is exactly what lets the LAN policy
  pass them on-site while blocking the same phone on mobile data.

## 3. First deploy + certificate

```bash
# On the server, after pulling this version:
docker compose up -d --build frontend backend
# 443 is not served yet (no certificate) — that is expected. Issue it.
# --entrypoint certbot is REQUIRED: the compose service's own entrypoint is
# the twice-a-day renewal loop, and without the override the arguments below
# are swallowed by that shell script instead of issuing anything.
docker compose run --rm --entrypoint certbot certbot certonly \
    --webroot -w /var/www/certbot \
    -d svarog.net.ua --email <your-email> --agree-tos --no-eff-email
# Enable the 443 server (start-nginx.sh finds the certificate on boot):
docker compose restart frontend
```

If you created the `www` CNAME in step 1, add `-d www.svarog.net.ua` to the
same command. nginx answers for both names, so without it `www` shows a
certificate warning. Adding a name that does not resolve fails the whole
issuance, so only add it once the CNAME is live.

Check: `https://svarog.net.ua` loads with a padlock; `http://svarog.net.ua`
redirects to it; `http://192.168.0.109:3000` still works (LAN fallback).
Renewal needs nothing further — the `certbot` sidecar renews twice a day and
nginx reloads itself every 6 hours.

If issuance fails, it is almost always one of: port 80 not forwarded yet, DNS
not propagated (`nslookup svarog.net.ua` from outside the plant), or Let's
Encrypt's five-failures-per-hour limit after repeated tries — add
`--dry-run` while debugging, it does not count against the limit.

## 4. GitHub configuration (Variables tab), then redeploy

| Variable | Value |
|---|---|
| `COOKIE_SECURE` | `true` |
| `CORS_ORIGINS` | `https://svarog.net.ua,http://192.168.0.109:3000` |
| `FRONTEND_URL` (secret, already exists) | `https://svarog.net.ua` |
| `FACTORY_LAN_CIDRS` | `127.0.0.0/8,::1/128,192.168.0.0/24` (adjust if the plant subnet differs) |

`FRONTEND_URL` is the one people forget, because nothing visibly breaks: the
site works, the login works (the Telegram 2FA buttons are callbacks and never
touch a URL), but Telegram refuses a button pointing at a private address —
and it refuses the whole message. The «Бригадир зберіг звіт» notification
then arrives without its «Переглянути звіт» button and with a link that has
to be copied by hand. The backend logs a CRITICAL line on startup while the
value is wrong, and the deploy prints a warning.

Redeploy through Actions (a rebuild, not a restart — the image bakes the code
in). After this, cookies are `Secure`: **sessions work only over
`https://svarog.net.ua`**, so the kiosks must be moved to the new address
(next step). Plain-http LAN access remains as a break-glass path but cannot
keep a login once `COOKIE_SECURE=true`.

## 5. PWA / tablets

The origin changes, so every wall tablet and phone must open
`https://svarog.net.ua` once and **re-add the home-screen app**. Old
home-screen icons pointing at `http://192.168.0.109:3000` keep opening the
old origin; its caches die with it. Foreman bookmarks likewise.

## 6. Rollback

1. GitHub Variables: `COOKIE_SECURE=false`, `CORS_ORIGINS` back to
   `http://192.168.0.109:3000`; redeploy.
2. Tablets return to `http://192.168.0.109:3000`. Nothing else to undo: the
   443 server disables itself if the certificate is ever removed, and LAN
   http never stopped working.

## Appendix: `chmod +x deploy.sh`

Only needed to run `./deploy.sh` directly; `bash deploy.sh` works without it,
and real deploys run via GitHub Actions anyway. To commit the executable bit
from Windows: `git update-index --chmod=+x deploy.sh`.
