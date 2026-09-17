# Installing the print agent on the assembly station PC

The printer that prints unit labels stands beside the assembly table and is plugged into that table's own PC — not into the factory server (owner decision, 17.09.2026). This folder is what makes that PC print: a ~400-line standard-library Python file, a systemd unit, and one udev rule. The agent dials out to the server over https and holds no open port; nothing on the plant connects *to* this PC.

The station kiosk (the screen at welding and soldering) is a separate install — `scripts/station-kiosk/install.md`. A PC can carry both: the assembly PC runs the agent, and runs the kiosk too if that table ever gets a screen.

What this page does **not** repeat is how the PC itself is set up and closed off — the BIOS settings, the installer, the SSH key and its drop-in, the nftables ruleset, the security updates, the sleep mask and the journal cap. Those are steps 0 and 7 of `scripts/station-kiosk/install.md` and they apply to this PC whether or not it ever shows a screen: it sits on the shop floor, it holds a key to the server, and the only thing that should reach it over the network is the programmer's SSH. Do that page first, skip its Chromium half if this table has no monitor, then come back here.

## Before you start

- **Split DNS is on the router.** Inside the plant, `svarog.net.ua` must resolve to `192.168.0.109`. Check from any phone on the factory Wi-Fi: `https://svarog.net.ua` opens with the padlock. Without this the agent cannot reach the server over https, and it will not fall back to http — the server would refuse it anyway.
- **The table has a printer in the panel.** Панель керування → Принтери → Принтери столів → «Додати принтер столу»: pick the assembly table and the roll. The panel answers with an **enrolment code** (`AB3K-7XQ2`), shows it once, and it expires in 15 minutes. Take the code to the station or mint a new one there — «Новий код» on the same card.
- **The printer's USB serial**, written on its label, or read back once it is plugged in:
  ```bash
  udevadm info -a -n /dev/usb/lp0 | grep -m1 serial
  ```
- **The PC is on the plant's network**, `192.168.0.x`. The agent routes are LAN-only: a mini-PC that walks out of the plant cannot print from a café, whatever it still holds.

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

## 3. The udev rule

Copy `99-godex.rules` from this folder to `/etc/udev/rules.d/99-godex.rules`, replace `<SERIAL>` with the printer's serial, then:

```bash
udevadm control --reload && udevadm trigger
ls -l /dev/godex_assembly
```

The last line must print a `crw-rw----` entry owned by group `lp`. If it prints nothing, the serial in the rule does not match the printer — read it back with the `udevadm info` line above and try again. The agent still works without the rule (it scans `/sys/class/usbmisc/lp*` for the serial in `agent.toml`), but then the node moves whenever the PC is rebooted with the cable in another port.

## 4. The files

```bash
install -d -m 0700 -o printagent -g printagent /etc/prometheya-agent
install -m 0640 -o printagent -g printagent agent.toml.example /etc/prometheya-agent/agent.toml
install -d -m 0755 /usr/local/lib/prometheya-agent
install -m 0644 agent.py /usr/local/lib/prometheya-agent/agent.py
install -m 0755 prometheya-agent /usr/local/bin/prometheya-agent
install -m 0644 prometheya-print-agent.service /etc/systemd/system/prometheya-print-agent.service
systemctl daemon-reload
```

`agent.py` is `Backend/station_agent/agent.py` in this repository; copy it over with `scp` from the machine that holds the checkout. Then edit `/etc/prometheya-agent/agent.toml` — the `server` line stays as it is, `device` matches the symlink from step 3, and `serial` is worth filling in as the fallback.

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

Within a few seconds the panel card (Принтери → Принтери столів) turns from «очікує реєстрації» to «на зв'язку · принтер видно». Press «Тестовий друк» there — that is also the «З-0» printer-day diagnostic, run on the machine that will actually print unit labels: the native QR first, then the bitmap, and the verdict goes into `docs/printing.md`.

Then one real run from a phone: a person bound to that table opens the cabinet → «Стіл» → «Друкувати».

## When something refuses

Every refusal names its own repair. The ones that reach a person standing at the PC:

| What you see | What it means |
|---|---|
| `Агент друку приймається лише через https…` | `server` in `agent.toml` is `http://` or an IP address. The agent will not dial it and the server would refuse it. Split DNS first, then the public name. |
| `Агент друку приймається лише із заводської мережі…` | The PC is not on `192.168.0.x`, or the router sends `svarog.net.ua` out to the WAN address and back (no split DNS), so the server sees the WAN address instead of the station's. |
| `Цей принтер відкликано в панелі…` | Somebody pressed «Відкликати». The agent stops polling and retries every ten minutes. Repair: «Новий код» in the panel, then step 5 again (with the unit stopped). |
| `Ключ агента не діє…` | The key on this disk was never ours — a copied file, or a printer row deleted in the panel. Same repair. |
| The card says «на зв'язку · принтер не видно» | The PC is talking to the server, the printer is not answering it: check the USB cable and the printer's power, then `ls -l /dev/godex_assembly`. |
| A label acks `write stalled` | The head stopped taking bytes: paper, the head cover, or the pause button on the printer. The phone says so in Ukrainian and the run offers «Надрукувати решту». |

## Re-enrolling after a revoke

```bash
systemctl stop prometheya-print-agent
sudo -u printagent prometheya-agent enroll <the new code>
systemctl start prometheya-print-agent
```

The same row in the panel is re-used: the card keeps who registered this printer and when, and the journal keeps every revocation. Nothing about the history is lost by re-enrolling.

## Updating the agent

Copy the new `agent.py` over the old one and `systemctl restart prometheya-print-agent`. The key and the config are untouched by an update, and the version the station reports appears on the panel card, so it is visible from the office which PC is behind.
