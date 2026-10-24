# The primary's half of the warm standby («И-2b»)

What the plant server needs so the standby can take a copy of it: one line in
the plant user's `~/.ssh/authorized_keys` and one file, `~/standby/serve.sh`.
No sudo, no package, no port, no change to the stack. Installed by whoever
holds the plant user's SSH key, after the standby box exists
(`install.md` steps 1–4) and before its first pull (step 6).

Everything the standby's key can do is in `serve.sh`: five verbs, each one
read-only — `dump`, `counts`, `bundle`, `image-ids`, `images`. Nothing it can
say stops, changes or deletes anything on this server.

**The password vault's part («В-32»).** `bundle` asks the `vault_backup`
sidecar (`docker exec prometheya_vault_backup python -m services.vault_backup
--seal-now --core`) for a copy sealed to the standby's public key and ships it
with its meta; nothing on this server can open it. The sidecar runs only when
the deploy had `VAULT_BACKUP_PUBLIC_KEY` (`install.md`, step 5b); without it
the bundle simply goes without the vault. The backend no longer mounts the
vault's data at all.

## 1. Check the user can do what serve.sh does

As the plant user (the one the runner deploys with):

```bash
id -nG | tr ' ' '\n' | grep -x docker          # must print «docker»
docker inspect --format '{{ index .Config.Labels "com.docker.compose.project.working_dir" }}' prometheya_backend
```

The second line is the deploy's checkout. That user must be able to read
`Backend/.env`, `Backend/secrets/` and `scripts/db_roles.sql` there — it is
the runner's own checkout, so it can.

## 2. The file

From the dev machine:

```bash
ssh -i ~/.ssh/id_ed25519_prometheya_srv svob@192.168.0.109 'mkdir -p ~/standby && chmod 700 ~/standby'
scp -i ~/.ssh/id_ed25519_prometheya_srv scripts/standby/serve.sh svob@192.168.0.109:standby/serve.sh
ssh -i ~/.ssh/id_ed25519_prometheya_srv svob@192.168.0.109 'chmod 700 ~/standby/serve.sh'
```

Try it on the server before any key is involved (a verb runs locally when no
SSH command is set):

```bash
~/standby/serve.sh counts | head -3            # three "table|rows" lines
~/standby/serve.sh image-ids                   # "image id" per image, no "missing"
~/standby/serve.sh bundle | tar -t             # the members below
~/standby/serve.sh nonsense; echo $?           # «[РЕЗЕРВ] Відмовлено…», 2
```

`bundle` lists `./docker-compose.yml`, `./.env`, `./Backend/.env`,
`./Backend/secrets/…`, `./scripts/db_roles.sql`, `./STANDBY_PROJECT` and
`./certbot-etc.tar` — and nothing else: the standby's `check_bundle.py`
refuses any other member, and `docker-compose.standby.yml` is the standby's
own file since «И-2d», never shipped from here. Do not print its contents: it
carries the plant's secrets.

`serve.sh` is copied again (the `scp` line above) whenever it changes in the
repository; a standby whose checker meets a bundle from an older `serve.sh`
says so in its pull's refusal.

## 3. The key line

The standby's public key comes from the standby box
(`cat ~/.ssh/id_ed25519_standby.pub`, `install.md` step 4) and its address
from its DHCP reservation. Append one line to `~/.ssh/authorized_keys` on the
server — one physical line, the options before the key, no spaces between
them:

```
command="/home/svob/standby/serve.sh",from="<standby address>",no-pty,no-port-forwarding,no-agent-forwarding,no-X11-forwarding ssh-ed25519 AAAA… standby
```

What each option does:

| option | effect |
|---|---|
| `command=` | whatever the standby asks for, sshd runs this file; the request arrives as `SSH_ORIGINAL_COMMAND` and serve.sh answers only the five verbs |
| `from=` | the key works only from the standby's own address — a copy of the key elsewhere is useless |
| `no-pty`, `no-*-forwarding` | no shell, no tunnels, no agent |

Append, never rewrite: the file also holds the keys the deploy and the owner
use.

```bash
printf '%s\n' 'command="/home/svob/standby/serve.sh",from="<standby address>",no-pty,no-port-forwarding,no-agent-forwarding,no-X11-forwarding <the standby public key>' >> ~/.ssh/authorized_keys
```

## 4. Check from the standby

On the standby, the first connection records the server's host key — compare
the fingerprint it shows with `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub`
on the server before answering «yes»:

```bash
ssh -i ~/.ssh/id_ed25519_standby svob@192.168.0.109 counts | head -3
ssh -i ~/.ssh/id_ed25519_standby svob@192.168.0.109 'bash -i'     # refused, exit 2
```

## 5. The log

Every call, answered or refused, is one syslog line:

```bash
journalctl -t standby-serve --since today
```

`verb=dump from=<standby address>` hourly in working hours is the pull;
`refused verb=…` is something that is not the pull, and worth a look.

## Removing it

Delete the line from `~/.ssh/authorized_keys`. The standby's next pull fails
and says so in Telegram once. `~/standby/serve.sh` can stay or go.
