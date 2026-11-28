# Installing the station agent on a table's PC

The printer that prints unit labels stands beside the assembly table and is plugged into that table's own PC — not into the factory server (owner decision, 17.09.2026). This folder is what makes that PC print: a standard-library Python file of about 1 600 lines, the launcher that picks which signed version of it runs, a systemd unit, and one optional udev rule. The agent dials out to the server over https and holds no open port; nothing on the plant connects *to* this PC.

**Since agent 1.1 («С-1», 27.09.2026) the agent reports the PC itself**: its hostname, uptime and kiosk units, and every USB device and display plugged into it, on every poll. The panel shows the PC and its devices; a Godex appears there the moment it is plugged in, with «Прикріпити», and a job names its printer by serial. So a PC is installed **without a printer**, and the printer is attached from the panel when it arrives — no serial is read by hand and no udev rule is required.

The station kiosk (the screen at welding and soldering) is a separate install — `scripts/station-kiosk/install.md`. A PC can carry both: the assembly PC runs the agent, and runs the kiosk too if that table ever gets a screen.

What this page does **not** repeat is how the PC itself is set up and closed off — the BIOS settings, the installer, the SSH key and its drop-in, the nftables ruleset, the security updates, the sleep mask and the journal cap. Those are steps 0 and 7 of `scripts/station-kiosk/install.md` and they apply to this PC whether or not it ever shows a screen: it sits on the shop floor, it holds a key to the server, and the only thing that should reach it over the network is the programmer's SSH. Do that page first, skip its Chromium half if this table has no monitor, then come back here.

## Before you start

- **The station reaches `https://svarog.net.ua`.** Check it from the station itself, with the agent's own tools — there is no `curl` on a minimal Debian:
  ```bash
  python3 -c "import urllib.request; print(urllib.request.urlopen('https://svarog.net.ua/api/v1/health', timeout=10).status)"
  ```
  Any HTTP answer, including a 404, means the TLS handshake and the proxy both worked. Split DNS makes that name resolve to `192.168.0.109` inside the plant and is the way it is meant to work; **it is not a blocker for the install** — measured on `station-solder-1` on 19.09.2026, the router's hairpin carries the connection out and back, and the agent is happy with it. What the agent will not do is fall back to http: the server refuses its routes on port 80.
- **The PC is added in the panel.** Панель керування → Принтери → Принтери столів → «Додати ПК» (a name is optional — the hostname shows until one is given). The panel answers with an **enrolment code** (`AB3K-7XQ2`), shows it once, and it expires in 15 minutes. Take the code to the station or mint a new one there — «Новий код» on the PC's row.
- **The printer is optional at install.** When a Godex is already plugged in, `bootstrap.sh` reads its serial and writes the udev rule; when none is, it says so and carries on.
- **The PC is on the plant's network**, `192.168.0.x`. The agent routes are LAN-only: a mini-PC that walks out of the plant cannot print from a café, whatever it still holds.

## The one-line install

Steps 1–6 below are what `bootstrap.sh` does, in that order, with the checks. Copy the folder over and run it once:

```bash
# from this machine, as svob (the station's admin account):
scp -i ~/.ssh/id_ed25519_prometheya_srv -r scripts/station-agent     Backend/station_agent/agent.py Backend/station_agent/release_signers     svob@192.168.0.245:/tmp/prometheya-agent-install/

# on the station:
sudo bash /tmp/prometheya-agent-install/bootstrap.sh --hostname station-1 AB3K-7XQ2
```

`--hostname` is optional and is applied **first**. Agent 1.1 reads the hostname on every poll, so the panel follows a rename by itself — and the name people see is the one given on the site, the hostname staying the `station-N` inventory number. What the script's rename is still for is the kiosk: it clears Chromium's profile lock and restarts the display manager, which otherwise crash-loop the screen after a rename.

The enrolment code is optional too: without it the script installs and configures and stops, printing the two lines to run once the panel has minted a code. Run it again as often as you like — every step is a no-op when it is already done.

The rest of this page is the same work by hand, which is what to read when the script refuses.

## 1. Python

```bash
apt install --no-install-recommends python3
```

Debian's own interpreter and nothing else. The agent imports only the standard library on purpose: no venv, no pip, no wheel on a shop-floor PC that nobody will remember to patch.

## 2. The service user

```bash
adduser --system --group --no-create-home printagent
usermod -aG lp printagent
```

`lp` is the group Debian's udev gives the printer node to. That membership is the agent's whole permission — it has no home, no shell session, and no other access to this PC.

## 3. The udev rule — only for a printer card made before «С»

Agent 1.1 finds the printer by the serial each job carries, so this step serves only a card made before «С» (a job with no serial goes to `device`). Skip it on a new PC. Otherwise copy `99-godex.rules` from this folder to `/etc/udev/rules.d/99-godex.rules`, replace `<SERIAL>` with the printer's serial (`udevadm info -a -n /dev/usb/lp0 | grep -m1 serial`), then:

```bash
udevadm control --reload && udevadm trigger
ls -l /dev/godex_assembly
```

The last line must print a `crw-rw----` entry owned by group `lp`. If it prints nothing, the serial in the rule does not match the printer — read it back with the `udevadm info` line above and try again. The agent still works without the rule (it scans `/sys/class/usbmisc/lp*` for the serial in `agent.toml`), but then the node moves whenever the PC is rebooted with the cable in another port.

## 4. The files

`ssh-keygen` must be on the PC (`/usr/bin/ssh-keygen`, package `openssh-client`, which `openssh-server` depends on): the launcher checks every agent update with it, and `bootstrap.sh` stops without it.

```bash
install -d -m 0700 -o printagent -g printagent /etc/prometheya-agent
install -m 0640 -o printagent -g printagent agent.toml.example /etc/prometheya-agent/agent.toml
install -d -m 0755 /usr/local/lib/prometheya-agent
install -m 0644 agent.py /usr/local/lib/prometheya-agent/agent.py
install -m 0644 release_signers /usr/local/lib/prometheya-agent/release_signers
echo 3 > /usr/local/lib/prometheya-agent/installer_generation
install -m 0755 prometheya-agent /usr/local/bin/prometheya-agent
install -m 0644 prometheya-print-agent.service /etc/systemd/system/prometheya-print-agent.service
systemctl daemon-reload
apt-get install -y --no-install-recommends polkitd
install -m 0644 50-prometheya-agent.rules /etc/polkit-1/rules.d/50-prometheya-agent.rules
```

`agent.py` and `release_signers` are `Backend/station_agent/agent.py` and `Backend/station_agent/release_signers` in this repository; copy them over with `scp` from the machine that holds the checkout. `release_signers` is the public half of the agent's release key and the one file on the PC that decides which downloaded agent may run; `installer_generation` is the number `bootstrap.sh` writes (`INSTALLER_GENERATION`). The unit creates `/var/lib/prometheya-agent` itself (`StateDirectory=`). Then edit `/etc/prometheya-agent/agent.toml` — the `server` line stays as it is; `device` and `serial` are only for a card made before «С» (step 3) and are deleted on a new PC.

## 5. Enrol — as the service user, before the unit starts

```bash
sudo -u printagent prometheya-agent enroll AB3K-7XQ2
```

This trades the panel's one-time code for this station's key and writes it to `/etc/prometheya-agent/agent.key`, mode 0600, owned by `printagent`. Run **as that user**: the key file must be its own, and the running unit mounts `/etc/prometheya-agent` read-only, so it could never write it itself.

The key is shown nowhere — not on screen, not in the journal. It exists in that one file. Lose it and the repair is «Новий код» in the panel and this command again; there is nothing to read back.

The code is single-use and dies in 15 minutes. `Код реєстрації невірний або прострочений` means exactly that: mint another.

## 6. Start it

```bash
systemctl enable --now prometheya-print-agent
systemctl status prometheya-print-agent
journalctl -u prometheya-print-agent -f
```

Within a few seconds the PC's row (Принтери → Принтери столів) turns from «очікує реєстрації» to «на зв'язку», and a Godex plugged into it appears under it as «Новий принтер» (every other device — scanners, monitors — is listed on «Пристрої», which the director and the programmer open). A Godex that is on no card yet shows «Прикріпити»: pick the assembly table and the roll, and the card is made with the serial nobody typed. Press «Тестовий друк» on it — that is also the «З-0» printer-day diagnostic, run on the machine that will actually print unit labels: the native QR first, then the bitmap, and the verdict goes into `docs/printing.md`.

Then one real run from a phone: a person bound to that table opens the cabinet → «Стіл» → «Друкувати».

## When something refuses

Every refusal names its own repair. The ones that reach a person standing at the PC:

| What you see | What it means |
|---|---|
| `Агент друку приймається лише через https…` | `server` in `agent.toml` is `http://` or an IP address. The agent will not dial it and the server would refuse it. Split DNS first, then the public name. |
| `Агент друку приймається лише із заводської мережі…` | The PC is not on `192.168.0.x`, or the router sends `svarog.net.ua` out to the WAN address and back (no split DNS), so the server sees the WAN address instead of the station's. |
| `Цей принтер відкликано в панелі…` | Somebody pressed «Відкликати». The agent stops polling and retries every ten minutes. Repair: «Новий код» in the panel, then step 5 again (with the unit stopped). |
| `Ключ агента не діє…` | The key on this disk was never ours — a copied file, or a printer row deleted in the panel. Same repair. |
| The card says «на зв'язку · принтер не видно» | The PC is talking to the server, the printer is not answering it: check the USB cable and the printer's power, then `ls /sys/class/usbmisc/`. |
| A label acks `write stalled` | The head stopped taking bytes: paper, the head cover, or the pause button on the printer. The phone says so in Ukrainian and the run offers «Надрукувати решту». |
| A label acks `printer not attached` | The job names a printer by serial and no USB node on this PC carries it: unplugged, switched off, or plugged into another PC. The phone reads «не підключено до ПК — перевірте кабель USB і живлення принтера». |
| A card says «Емуляція» | `device = "MOCK"` in `agent.toml`, and no attached printer answers for it. From «С» a run to it is refused with a sentence instead of «printing» nothing; attach the Godex from the panel, or delete the line. |

## Re-enrolling after a revoke

```bash
systemctl stop prometheya-print-agent
sudo -u printagent prometheya-agent enroll <the new code>
systemctl start prometheya-print-agent
```

The same row in the panel is re-used: the PC's row keeps who registered it and when, its printers stay attached, and the journal keeps every revocation. Nothing about the history is lost by re-enrolling.

## Updating the agent

**From agent 1.3 and installer generation 3 (`bootstrap.sh` since «ПГ-6a») the agent updates itself**: a deploy that brings a newer signed `agent.py` is the release, the server offers it to a PC whose tables are idle, the PC checks it (size, sha256, the signature against `release_signers`, the version, a self-test) and runs it on trial, falling back by itself when it does not start. Nothing on this page is needed for that. What an update can and cannot do, the state directory and the reasons the panel shows: `docs/stations.md`, «The agent updates itself — the PC side».

What still needs a hand is a PC below generation 3 (once, to get there) and a release that raises `REQUIRES_INSTALLER` — the panel says «потрібне ручне встановлення». Both are the same command: re-run `bootstrap.sh` without a code with the new folder beside it (`agent.py`, `release_signers` and the rest). It installs the new floor, the launcher, the signers file and the unit, keeps the key and the config, and restarts the unit. The version the PC reports appears on its row, so it is visible from the office which PC is behind.

To see what a PC runs and why: `sudo ls -l /var/lib/prometheya-agent/` (`current`, `failed`, `last_fallback`), `sudo -u printagent prometheya-agent selftest`, `journalctl -u prometheya-print-agent -n 40`.

## Restart and reboot from the site

«Пристрої» can restart a PC's kiosk screen and reboot the PC («С-4»). The agent asks systemd for it as `printagent`, and the only thing that allows it is `/etc/polkit-1/rules.d/50-prometheya-agent.rules`, which `bootstrap.sh` installs with `polkitd`. polkit picks a new rule file up by itself. Read it back once per PC, before anybody presses the buttons — each line prints what it should without doing anything:

```bash
# the rule is there (rules.d is root:polkitd 0750, so even ls needs sudo)
sudo ls -l /etc/polkit-1/rules.d/50-prometheya-agent.rules
sudo journalctl -u polkit -n 5 --no-pager
# polkit takes --detail only from root, and a question about another user's
# process only from root, so every line asks as root about the running agent
P=$(systemctl show -p MainPID --value prometheya-print-agent)
# allowed: restart the kiosk, reboot
sudo pkcheck --action-id org.freedesktop.systemd1.manage-units --detail unit station-kiosk@1_2.service --detail verb restart --process $P && echo allowed
sudo pkcheck --action-id org.freedesktop.login1.reboot --process $P && echo allowed
sudo pkcheck --action-id org.freedesktop.login1.reboot-multiple-sessions --process $P && echo allowed
# refused: any other unit, any other verb
sudo pkcheck --action-id org.freedesktop.systemd1.manage-units --detail unit ssh.service --detail verb restart --process $P || echo refused
sudo pkcheck --action-id org.freedesktop.systemd1.manage-units --detail unit station-kiosk@1_2.service --detail verb stop --process $P || echo refused
```

*Corrected 03.10.2026 on station-1:* the first version of this block ran `pkcheck` as `printagent`
with `--detail`, and polkit answers every such line «Only trusted callers (e.g. uid 0 or an action
owner) can use CheckAuthorization() and pass details» whatever the rule says; `ls` without sudo is
«Permission denied» on the directory.

Put the PC's own kiosk code in place of `1_2` (`systemctl list-units 'station-kiosk*'`). Then from the panel: «Перезапустити екран» with somebody watching the monitor, and «Перезавантажити ПК» last — «Увімкнений» on the PC's row starts again from zero when it is back. A restart the PC refuses comes back on the row in systemd's own words; `Interactive authentication required` means the rule is not loaded.
