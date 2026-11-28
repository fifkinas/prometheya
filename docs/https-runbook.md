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

- A record: `svarog.net.ua` → the factory's public IP, TTL 600. The panel ships
  the domain pointing at cityhost's own parking IP, so this is an edit of an
  existing record, not a new one.
- `www`: the panel ships it as a second A record. nginx answers for both names,
  so either point it at the same IP and put it in the certificate, or leave it
  alone entirely — www resolving to the plant **without** being in the
  certificate is the one combination that produces a browser warning.
- If the ISP hands out a **dynamic** IP, stop here and either order a static
  IP or set up DDNS first — Let's Encrypt is fine with either, but a silently
  changed IP takes the site down until DNS catches up.
- Check the router's WAN address before trusting `curl ifconfig.me`: the plant
  was behind **CGNAT**, where `ifconfig.me` reports a real-looking address that
  is shared with other subscribers and forwards nothing. TP-Link → Advanced →
  Network → Internet, field `IP Address`. Anything in `10.x`, `100.64–100.127`,
  `172.16–172.31` or `192.168.x` means no port forward can ever work; order a
  public ("білий") static IP from the ISP first. Symptom if you skip this:
  every check-host.net node reports `Connection refused` while the router's
  forwarding rules look perfect.

## 2. Factory router

- **Reserve the server's address before anything else.** In the router's DHCP
  settings, bind `192.168.0.109` to the server's MAC. The forward below points
  at an IP, and an IP the DHCP server may reassign is not an address — it is a
  lease. The plant stood still on 24.08.2026 for exactly this: the server was
  rebooted, came back holding a different lease, and the forwarding rule went
  on aiming at an address where nothing answered. Nothing was *refused* — the
  packets simply vanished — which is why the phones sat on «Перевіряємо
  сесію» instead of showing an error, and why `ssh` to the old address hung
  as well. Every container was healthy throughout. Verify the reservation the
  only way that counts: reboot the server, then `ping 192.168.0.109`.

  **Since then the address is held by the server itself** (read 27.11.2026):
  the Wi-Fi profile `ZAKARPATTIA` carries `192.168.0.109/24` as a manual
  address, so a reboot can no longer move it. The reservation stays, and its
  job is now the other half — it keeps .109 away from every other device the
  router hands an address to. **The cable needs no router change:**
  `scripts/server/to_cable.sh` writes the same manual address into the wired
  profile, and the reservation is left on the Wi-Fi card's MAC (P-171 D4;
  `scripts/server/README.md`).
- Forward TCP **80** and **443** → the server (`192.168.0.109`).
- Enable **NAT loopback / hairpin** so on-site devices that open
  `https://svarog.net.ua` still arrive.

  **Then check what the router does to the source address, because there are
  two implementations and this runbook used to assert the friendlier one.** It
  said hairpinned clients keep their own `192.168.0.x` address, and that this
  is what lets the LAN policy pass them on-site. That is true of one kind of
  router and false of the other: many consumer models hairpin by rewriting the
  *source* as well as the destination, so every on-site device reaches nginx
  as the router itself. The LAN policy survives either way — the router's
  address is `192.168.0.x` too, so `connection_on_factory_lan` passes, and a
  phone on mobile data still arrives from outside and is still refused. What
  does not survive is anything counted **per IP**: `core/ratelimit.py` keys its
  buckets on the client address, so under source-rewriting hairpin the whole
  plant shares one bucket. `auth_status` is 400 requests per 10 minutes and
  every wall tablet polls it every two seconds — that is one bucket for the
  shop. This is the same shape as the defect M2-9 fixed by keying the ask limit
  to the person instead of «the plant's one NAT address»; the rest of the
  buckets have not been moved.

  Check it, do not assume it: open the site by hostname from a phone on the
  shop Wi-Fi and read one line of `docker compose logs frontend`. The address
  nginx logs is the address the limiter will count. If it is the router's, either
  turn off hairpin and let on-site devices keep using `http://192.168.0.109:3000`,
  or raise the affected buckets before the tablets meet them.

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
    -d svarog.net.ua -d www.svarog.net.ua \
    --email <your-email> --agree-tos --no-eff-email
# Enable the 443 server (start-nginx.sh finds the certificate on boot):
docker compose restart frontend
```

Drop the second `-d` if `www` does not resolve to the plant — a name that does
not resolve fails the whole issuance, and a `www` that resolves without being
in the certificate shows a warning. Both or neither.

The certificate issued on 2026-08-19 covers both names and was **not** issued
by the command above: the compose run died on `Failed to resolve
acme-v02.api.letsencrypt.org`, because the `certbot` service was the only one
in `docker-compose.yml` without a `networks:` key and so ran on compose's
implicit `default` network, which had no working DNS — while the backend on
`prometeya-network` resolved the same names fine. The service now joins
`prometeya-network` explicitly. If that fix has not reached the server yet,
issue from the default bridge instead, which resolves:

```bash
docker run --rm \
    -v prometheya_certbot-etc:/etc/letsencrypt \
    -v prometheya_certbot-web:/var/www/certbot \
    certbot/certbot certonly --webroot -w /var/www/certbot \
    -d svarog.net.ua -d www.svarog.net.ua \
    --email <your-email> --agree-tos --no-eff-email
```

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
