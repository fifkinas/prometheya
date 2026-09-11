# Installing a station kiosk on a mini-PC

One mini-PC, one monitor, one scanner, one table. The unit in this folder, `station-kiosk@.service`, opens `http://192.168.0.109/station/<code>` full-screen as an unprivileged user and restarts it whenever it exits. What each flag is for, what the station's refusals mean and the rules around it are in `docs/stations.md`; this file is only the install.

## Before you start

- **The table exists.** A `workplaces` row with the code this PC will serve, created as `docs/stations.md` describes (section «Creating the tables and printing their QR codes»). The code is lower-case latin, digits and underscore, at most 16 characters — `solder_1` below stands for it. The unit's instance name must be exactly that code.
- **The PC is on the plant's network**, on an Ethernet run to the switch (Wi-Fi only as the fallback), with a `192.168.0.x` address. Any other network and the station answers «Ця станція приймає сканування лише із заводської мережі. Перевірте кабель або Wi-Fi станції.»
- **The brigadier is there**, with the tablet password and a USB keyboard. The first start asks for the password once.

## 1. The operating system

Debian 12 or later, minimal: in the installer's software selection untick every desktop environment and keep «standard system utilities» (add «SSH server» if the programmer manages the PC over the network).

**Not Ubuntu.** Ubuntu's `chromium` is a snap, and a snap is confined to its user's home: it cannot write a profile under `/var/lib`, so the `--user-data-dir` the kiosk cookie lives in would not work. Debian ships Chromium as an ordinary package at `/usr/bin/chromium`, which is the path the unit names.

## 2. Packages

```bash
apt install --no-install-recommends xserver-xorg lightdm lightdm-gtk-greeter openbox chromium fonts-dejavu-core
```

LightDM is there only to log the `station` user in automatically; the greeter is installed because LightDM will not start without one, even when it never shows it. Openbox is the smallest window manager Chromium's kiosk mode is happy under. `fonts-dejavu-core` covers Cyrillic. No terminal emulator is installed, on purpose: the kiosk has nothing to open one with, and nothing on this list pulls one in.

The Ukrainian locale, which the unit's `LANG=uk_UA.UTF-8` names — Chromium's own dialogs then speak the page's language and it never offers to translate the station:

```bash
apt install --no-install-recommends locales
sed -i 's/^# *uk_UA.UTF-8 UTF-8/uk_UA.UTF-8 UTF-8/' /etc/locale.gen
locale-gen
```

Openbox's right-click desktop menu is the one thing reachable on the bare desktop in the five seconds a crashed Chromium takes to come back, at a table with a mouse. Give the `station` user an empty one:

```bash
install -d -o station -g station /home/station/.config/openbox
printf '<openbox_menu>\n  <menu id="root-menu" label="Menu"></menu>\n</openbox_menu>\n' > /home/station/.config/openbox/menu.xml
chown station:station /home/station/.config/openbox/menu.xml
```

The user must exist first (step 3); run this block after it.

## 3. The user

```bash
adduser --disabled-password --gecos "" station
```

No password and no `sudo` group: nobody logs in as `station` by hand, and the kiosk has no business administering the PC.

## 4. Log in automatically, never blank the screen

In `/etc/lightdm/lightdm.conf`, under the `[Seat:*]` section (the keys are already there, commented out):

```ini
[Seat:*]
autologin-user=station
autologin-user-timeout=0
autologin-session=openbox
xserver-command=X -s 0 -dpms
```

`-s 0 -dpms` turns off the X screensaver and monitor power-saving. A station whose screen went black after ten minutes still records scans, but the worker can no longer see which name they are credited to.

Make sure the PC boots into the graphical target:

```bash
systemctl set-default graphical.target
```

## 5. The unit

Copy `station-kiosk@.service` onto the PC, then:

```bash
install -m 0644 station-kiosk@.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable station-kiosk@solder_1.service
reboot
```

Mode `0644`: systemd warns about a unit file that is executable, and a copy made from a Windows share or a USB stick usually is.

The unit waits for nothing but the network. Until the autologin has put X on display `:0`, Chromium exits for want of a display and the unit tries again five seconds later; the station appears within a few seconds of the login.

## 6. The first start

The monitor shows the station's lock: «Станцію заблоковано. Введіть пароль планшета.» above the tablet's own unlock card («Планшет заблоковано»). The brigadier types the tablet password with the keyboard and presses «Розблокувати». The screen moves on to the station by itself.

## 7. Acceptance, before the PC goes to its table

Each of these is part of the pilot's hardware acceptance (plan, «Hardware acceptance (З)»):

1. `systemctl restart station-kiosk@solder_1.service` — the station comes back **without** asking for the password.
2. `reboot` — the same. If the lock comes back after either, the profile is not surviving: see «The station asks for the password after every reboot» in `docs/stations.md`.
3. A printed `unit_qr` label, read at bench distance with this station's scanner, arrives as exactly ten digits followed by Enter. The station either records it or refuses it with a sentence that names the pack. «Номер виробу — рівно 10 цифр. Відскануйте етикетку ще раз.» for a label that is fine means the scanner adds a prefix or suffix of its own: set it back to no prefix and an Enter (CR) suffix.
4. Unplug the network cable: the header badge says «Немає зв'язку» and the last screen stays up. Plug it back: the station recovers within half a minute without a touch.
5. **Pull the PC's power plug** — not `reboot`: a clean shutdown is not what is being tested — and plug it back in. The station comes back without the password, and no bar or bubble offering to restore pages covers any part of it. The unit carries `--disable-session-crashed-bubble` for exactly this, but current Chromium is reported to ignore that flag in kiosk mode (Chromium issue 41150021), so this step is where it is found out. If such a bar appears, the PC does not go to its table: record it for the owner, because the plan fixes the command line and replacing the flag (for example with `--hide-crash-restore-bubble`) is the owner's decision.

## Day-to-day

**Logs and state:**

```bash
systemctl status station-kiosk@solder_1.service
journalctl -u station-kiosk@solder_1.service -b
```

**Moving the PC to another table** is a different instance, and a different instance is a different profile — the new one asks for the password once:

```bash
systemctl disable --now station-kiosk@solder_1.service
systemctl enable --now station-kiosk@weld_1.service
rm -rf /var/lib/station-kiosk/solder_1
```

The last line deletes the old profile, which still holds a working kiosk cookie. A credential with nothing left to do is not left lying on a PC in the shop.

**Updating Chromium** is done between shifts, and the kiosk restarted after it:

```bash
apt update && apt install --only-upgrade chromium
systemctl restart station-kiosk@solder_1.service
```

**Do not rename the PC after the first start.** Chromium stamps the profile's lock with the host name and refuses a profile that looks locked by another computer; the unit then restarts it forever. If it has happened: `systemctl stop station-kiosk@solder_1.service`, `rm /var/lib/station-kiosk/solder_1/Singleton*`, `systemctl start station-kiosk@solder_1.service`.
