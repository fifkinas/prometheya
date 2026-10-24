# The warm standby box («И-2b»)

A second machine in the server room that takes a copy of the plant every hour,
proves every night that the copy starts as the whole stack, and on the day the
plant server dies becomes the plant with one command
(`docs/failover-runbook.md`). The design is the plan's «И-2»; the scripts are
in this directory:

| file | runs on | what |
|---|---|---|
| `serve.sh` | the primary | the five read-only verbs the standby's key may ask for (`install-primary.md`) |
| `lib.sh` | the standby | what the three scripts below share |
| `pull.sh` | the standby, cron | the copy: images when they changed, the bundle (listed and its compose file judged before it is kept), the dump sealed with the plant's backup key, the row counts, the retention |
| `rehearse.sh` | the standby, cron | the copy restored into this box's Postgres and the stack started in quarantine (`QUARANTINE=1`), `/health` checked, everything stopped |
| `failover.sh` | the standby, by hand with sudo | the copy restored, the primary's address taken, the stack started in two steps (db, redis, backend, frontend waited for; the rest after, reported) — this box is the plant; `--break-in` starts it without the primary's keys |
| `check_bundle.py` | the standby, by the scripts | the bundle's members listed before a byte is unpacked: regular files and directories under the names `serve.sh` writes, nothing else («И-2d») |
| `check_compose.py` | the standby, by the scripts | the rendered compose file read against an allowlist before anything in it starts — no privileged container, no host path, no host namespace («И-2d») |
| `docker-compose.standby.yml` | the standby | the quarantine override the rehearsal starts under — this box's own file, never the primary's (from the repository root) |
| `standby.conf.example` | the standby | the settings, copied to `standby.conf` |

The standby never builds and never talks to GitHub: the images, the compose
file and the `.env` come from the primary in each pull, and nothing of them
runs before `check_bundle.py` and `check_compose.py` have read it
(`docs/backups.md`, «What a compromised primary can and cannot do»). The two
checkers are run by this box's own `python3`, never by an image the primary
built.

## 1. The box

Bought by the owner (the plan's «И-2» point 7: 4 cores, ≥ 8 GB RAM, ≥ 256 GB
SSD, one Ethernet port). Into the server room, on the UPS, on a cable.

- **Ubuntu Server LTS**, hostname `prometheya-standby`, timezone
  `Europe/Kyiv` (`sudo timedatectl set-timezone Europe/Kyiv`) — the cron
  times and the copies' names are plant time.
- **One user with uid 1000** — the backend container runs as uid 1000 and
  writes `Backend/logs` through a bind mount; the installer's first user is
  uid 1000.
- **Key-only SSH**: `PasswordAuthentication no` in
  `/etc/ssh/sshd_config.d/`, the owner's and the dev machine's public keys in
  `~/.ssh/authorized_keys`.
- **`ufw`** as on the primary: `sudo ufw allow from 192.168.0.0/24 to any port
  22 proto tcp`, `sudo ufw enable`. Docker's published ports pass `ufw` by
  design — said here because the rehearsal publishes 80, 443 and 3000 for its
  few minutes at 04:35 (a quarantined copy of the site on this box's own
  address; it sends nothing and is overwritten the next night).
- **A DHCP reservation of its own** on the router (the owner's click, by the
  box's MAC). That address is what `from=` on the primary's key line names.
  It must never be `192.168.0.109`: that is the primary's.
- No full-disk encryption: a passphrase at boot defeats a box that must come
  back by itself after a power cut.

## 2. Docker and the tools

Docker Engine with the compose plugin from Docker's own apt repository
(docs.docker.com, «Install using the apt repository»), then:

```bash
sudo usermod -aG docker "$USER"     # log out and in
sudo apt install -y curl iproute2 iputils-ping python3 openssl unattended-upgrades
docker compose version              # v2
python3 --version                   # 3.9 or newer: the two checkers
```

`python3` runs the two checkers; `openssl` makes the new JWT secret of
`failover.sh --break-in`. Ubuntu Server ships both; the line makes sure.

**Docker stays patched by itself.** `docker load` of an image archive the
primary sent is parsed by dockerd as root — the one risk of the pull no check
can read away (`docs/backups.md`). `unattended-upgrades` covers Ubuntu's own
archive only, so Docker's repository is added to its origins:

```bash
echo 'Unattended-Upgrade::Origins-Pattern { "origin=Docker,label=Docker CE"; };' \
  | sudo tee /etc/apt/apt.conf.d/52prometheya-docker
apt-cache policy docker-ce          # the download.docker.com line reads o=Docker,l=Docker CE
sudo unattended-upgrade --dry-run --debug 2>&1 | grep -i 'docker'
```

The pattern must match what `apt-cache policy` prints for Docker's line; if
the origin or label reads otherwise, the file takes those words.

## 3. The plant's split DNS, installed and switched off

Only when the primary runs it (`docs/network-pilot.md`, «Split DNS on the
server»). The same two files, so `failover.sh` can start it the minute this
box holds the primary's address:

```bash
sudo apt install -y dnsmasq
sudo install -m 0644 dnsmasq-prometheya.conf /etc/dnsmasq.d/prometheya.conf
sudo mkdir -p /etc/systemd/system/dnsmasq.service.d
sudo install -m 0644 dnsmasq-prometheya-unit.conf /etc/systemd/system/dnsmasq.service.d/prometheya.conf
sudo systemctl daemon-reload
sudo systemctl disable --now dnsmasq
```

(`scripts/host/dnsmasq-prometheya.conf` and `dnsmasq-prometheya-unit.conf`
from the repository, copied over with `scp`.) Disabled is the right state on
a standby: the file listens on `192.168.0.109`, which this box does not have.

## 4. The key to the primary

```bash
ssh-keygen -t ed25519 -f ~/.ssh/id_ed25519_standby -N '' -C standby
cat ~/.ssh/id_ed25519_standby.pub
```

No passphrase: cron uses it at night. It can do nothing but the five verbs,
and only from this box's address. The public line goes to the primary —
`install-primary.md`, which also records the primary's host key here on the
first connection.

## 5. The scripts and the settings

From the dev machine, into `~/standby/` on this box:

```bash
ssh <standby> 'mkdir -p ~/standby && chmod 700 ~/standby'
scp scripts/standby/{lib.sh,pull.sh,rehearse.sh,failover.sh,serve.sh,check_bundle.py,check_compose.py,standby.conf.example} <standby>:standby/
scp docker-compose.standby.yml <standby>:standby/
ssh <standby> 'chmod 700 ~/standby/*.sh && cp ~/standby/standby.conf.example ~/standby/standby.conf'
```

`docker-compose.standby.yml` travels with the scripts and from nowhere else:
it is the law of the rehearsal, and the primary no longer ships it in the
bundle — a primary that could write it could switch the quarantine off.

Then `~/standby/standby.conf`: `PRIMARY_SSH="svob@192.168.0.109"`, the key
path, the address and the gateway as they are; `STANDBY_PING_URL` and
`STANDBY_CHAT_IDS` stay empty until step 8. The copies (three files each:
`<stamp>.sql.enc`, `.counts`, `.bundle.tar`) and the stack live under
`~/standby/` (`pulls/`, `state/`, `stack/`, all mode 700), the logs under
`~/standby/log/`.

**After a deploy that changes the shape of `docker-compose.yml`** — a new
service, a new mount, a new key — the next pull refuses the new file with
«docker-compose.yml основного: … так завод не запускають. Якщо це після деплою
— оновіть ~/standby на резервному», once, and keeps the copies it has. The
pull request that changed the file also extended `check_compose.py`
(`Backend/tests/test_check_compose.py` fails until it does); copy the two
checkers, the override and the scripts again with the `scp` lines above, and
the next pull passes. `serve.sh` on the primary is copied again the same way
when it changed (`install-primary.md`, step 2).

## 5b. The vault key («Ключ копій сховища», «В-32»)

The password vault's copies are sealed on the primary to a public key, and
this box holds the only private key that opens them — the primary never does.
Made once, here, after step 5 and the first deploy that carries «В-32» (the
backend image must know `core.vault_seal`; any python with `cryptography`
would do as well):

```bash
sudo install -d -m 700 -o root -g root /etc/prometheya-standby
image=$(docker image ls --format '{{.Repository}}' | grep -m1 -- '-backend$')
sudo docker run --rm --network none -v /etc/prometheya-standby:/out --user 0:0 \
  --entrypoint python "$image" -m core.vault_seal keygen --dir /out
sudo chmod 600 /etc/prometheya-standby/vault_backup.key
sudo cat /etc/prometheya-standby/vault_backup.pub      # one line, 44 characters
```

1. The `.pub` line → GitHub → Settings → Secrets and variables → Actions →
   **Variables** → `VAULT_BACKUP_PUBLIC_KEY`. A variable, not a secret: it is
   public. The next deploy writes it to `vault/backup.pub` and starts the
   `vault_backup` sidecar; until then the plant's pulse says «копії сховища
   паролів немає».
2. The private key's second copy goes offline — a USB stick in the safe, with
   the owner — and one line in «Доступи»: kind `key`, «Ключ копій сховища
   паролів», owner = the owner. Lost here and offline = the sealed copies are
   unreadable (the live vault is untouched): `docs/incident-runbook.md`, «A
   lost vault key».
3. `VAULT_KEY_FILE` in `standby.conf` only if the key lives elsewhere; the
   default is the path above.

Rotation: keygen into a new folder, the new `.pub` into the Variable, deploy.
The old key stays (offline too) for 30 days — the Drive copies sealed to it
open only with it.

## 6. The first pull, by hand

```bash
~/standby/pull.sh
```

The first one loads every image (≈ 1,5 GB — minutes); later pulls move images
only after a deploy. It ends with «Копію … забрано: N МБ, таблиць K». A failure
names its step and the reason on the last line and in
`~/standby/log/pull-<date>.log`.

## 7. The first rehearsal, watched

Only after «И-2a» is on the plant: the rehearsal refuses a backend image that
does not know `QUARANTINE`, and a box without `~/standby/docker-compose.standby.yml`
(step 5).

```bash
~/standby/rehearse.sh
```

Each step prints its seconds. The run ends with «копію … відновлено (таблиць:
N, рядків: M, різниця з основним: D), стек піднявся за S с». The restored
database stays in this box's volume between nights.

## 8. The two signals and the schedule

The owner, in the healthchecks.io account the primary's check already lives in:
a second check «standby-rehearsal», period 1 day, grace 3 hours; its ping URL
into `STANDBY_PING_URL`. The owner's and the director's Telegram chat ids
(`docs/monitoring.md`, «Дія 2») into `STANDBY_CHAT_IDS`, separated by a space.

Then `crontab -e`:

```
30 6-20 * * * $HOME/standby/pull.sh >/dev/null 2>&1
30 4 * * *    $HOME/standby/pull.sh --nightly >/dev/null 2>&1
35 4 * * *    $HOME/standby/rehearse.sh >/dev/null 2>&1
```

Hourly copies from 06:30 to 20:30, the copy kept thirty days at 04:30, the
rehearsal right after it (it waits for that pull's lock). Everything the
scripts say is in `~/standby/log/`; cron's own output is dropped.

## 9. The drill

The standby exists the day the drill passes, not before. A Sunday, the owner
present: the primary really powered off, `sudo ~/standby/failover.sh` here,
the site answering from this box, then back with `failover.sh --planned` on
the repaired machine once it is installed as the standby
(`docs/failover-runbook.md`).

## What the box never does

It never builds an image, never pulls from GitHub, never runs the bot or the
scheduler before `failover.sh` (`QUARANTINE=1` in every rehearsal), never
deletes the newest copy, and never touches a stack it did not unpack itself:
containers of the same project started from any other directory make the
rehearsal and the failover refuse.
