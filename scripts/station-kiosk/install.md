# Installing a station kiosk on a mini-PC

One mini-PC, one monitor, one scanner, one table. The unit in this folder, `station-kiosk@.service`, opens `https://svarog.net.ua/station/<code>` full-screen as an unprivileged user and restarts it whenever it exits. What each flag is for, what the station's refusals mean and the rules around it are in `docs/stations.md`; this file is only the install.

## One command (СК-11)

`setup.sh` in this folder runs sections 2 to 7d below, in their order, on a PC that has been through sections 0 and 1. Every step is a no-op when its result is already there, so running it again after a failure is the repair. The folder is built on a developer machine and copied over; the owner types the sudo password once:

```bash
bash scripts/station-kiosk/bundle.sh <dir>                       # from the repo root: <dir>/prometheya-station
scp -r <dir>/prometheya-station svob@192.168.0.<n>:~/
ssh -t svob@192.168.0.<n> 'sudo bash ~/prometheya-station/setup.sh'    # --enrol for the print agent
```

`--dry-run` prints every change and makes none; `--reboot` reboots at the end when every check passed; `--enrol` runs `scripts/station-agent/bootstrap.sh` from the bundle and asks for the code from «Додати ПК» at the terminal — typed, not shown, never in an argument or a log.

What it decides by itself:

- **It refuses before anything changes** a PC that is not Debian 12 or later, a run that is not root, a PC with no wired interface holding a `192.168.0.x` address, and a hostname not of the form `station-N` — it never renames («Do not rename the PC after the first start», below). It warns, and carries on, when `svarog.net.ua` does not answer on 443.
- **The unit is the instance-less `station-kiosk.service`** («О-4»: the table comes from the sticker scanned on the PC), not an instance of `station-kiosk@.service` as section 5 shows. A PC that already runs an instance keeps it.
- **It never locks the admin out.** SSH passwords go off only when the admin's `authorized_keys` holds a key sshd will accept — a key line with no BOM in front of it, the home, `~/.ssh` and the file owned by the admin and writable by nobody else; the firewall is loaded only when every open SSH session comes from `192.168.0.0/24`. Otherwise the step is skipped whole, with a line saying so. `sshd -t` and `sshd -T` check the drop-in, `nft -c` the ruleset, before either is loaded.
- **Three places where it differs from the text, on purpose:** the power-button lines go into a logind drop-in, as `robustness.sh` writes them, not appended to `logind.conf` (an append stacks on every run); on a PC whose installer took DHCP on the cable, the installer's own `allow-hotplug <if>` becomes `auto <if>` instead of a second stanza for the same card in `interfaces.d`; logind and LightDM read their files at the reboot rather than being restarted under a live session.
- **A planted symlink steers nothing.** The script is re-run by design, so it refuses a target that is a symlink, writes beside a target under a `mktemp` name rather than a fixed one, and writes a file under `/home/station` (the kiosk user's own directory) as `station`, not as root.
- It ends with the checks of section 8 that need no person, read-only, and names what failed.

What it does not do: the BIOS (section 0), the Debian installer (section 1), the router's DHCP reservation, the tablet password at the first start (section 6), the sticker that homes the PC, and the acceptance by a person — section 8 items 2–8 and the thirteen rows of 7c. The sections below stay the specification: `setup.sh` follows them, and a decision changes here first.

## Before you start

- **The table exists, and you know its code.** A `workplaces` row with the code this PC will serve, created as `docs/stations.md` describes (section «Creating the tables and printing their QR codes»). The code is lower-case latin, digits and underscore, at most 16 characters, and it is **not** the table's label. Read it out of the plant database rather than guessing it — a unit named after the label opens a page that does not exist:

  ```bash
  docker exec -i prometheya_postgres psql -U admin -d factory_db \
    -c "select code, station_kind, label_uk from workplaces order by display_order;"
  ```

  Read on 03.10.2026 it answers three rows, all of the pilot: `1_0` (welding), `1_1` (assembly, with the station printer card `st_1_2`) and `1_2` (its kind also reads assembly — left as it is until О-3 renames the three to their hall codes after the pilot). The answer changes as tables are created from «Схема залу», which is why the command is run each time and never copied from this page. `1_1` stands for the table's code in the examples below: the unit is `station-kiosk@<code>.service` and the page `/station/<code>`.
- **The PC is on the plant's network, on a cable**, with a `192.168.0.x` address. A station is never on Wi-Fi. The decision of the morning of 18.09.2026 («the pilot runs on the plant Wi-Fi, no cable until the 50+ scale-out») was reversed by the owner the same evening: the machines have no radio (the bullet below), and the zone-node design that replaces it is `docs/network-pilot.md`. The cable goes to the zone's mesh node or to the eight-port switch beside it, never across the hall to the router. The installer takes DHCP on the `enp…` interface and the address comes from a reservation by MAC on the router, so a PC moved to another port or another switch keeps its address. Any other network and the station answers «Ця станція приймає сканування лише із заводської мережі. Перевірте кабель або Wi-Fi станції.»
- **The PC has the network card the plan assumes.** Check this before anything else:

  ```bash
  lspci -nn | grep -iE 'network|wireless|802.11'
  ls /sys/class/net/
  ```

  The first station, an **HP t520 Flexible Series** thin client (AMD GX-212JC, 3.3 GB RAM, 15 GB SSD), has **no wireless hardware at all**: one Realtek RTL8111 Ethernet port (`enp1s0`, driver `r8169`, 1000 Mb/s full duplex), and nothing else. That measurement is why the bullet above says cable and means it: on this class of machine there is nothing to join a network with. It is also why the radio half of section 1b is unreachable here — that section is the repair for a PC installed before its cable arrived, and on a t520 only its wired half applies.
- **The brigadier is there**, with the tablet password and a USB keyboard. The first start asks for the password once.

## 0. The BIOS, before Debian

Four settings, on the PC's own setup screen (every vendor labels them differently — these are what
to look for, not the exact words):

- **After a power failure: power on.** The default on most boxes is «stay off», which means a
  station that was fine at 17:00 is a dark screen at 06:30 after a cut in the night, and somebody
  has to walk round the plant pressing buttons. This is the one setting that must not be skipped.
- **Boot order: the internal disk first.** Otherwise a USB stick left in a port stops the boot at a
  prompt nobody is standing in front of.
- **Deep sleep / suspend: off**, if the box offers it in firmware. The systemd side is masked in
  step 7; do both, because a firmware sleep does not ask the operating system first.
- **A setup password**, so that the boot order cannot be changed at the table. It must be the
  **Administrator (Setup)** password and never a User or Power-on one: a power-on password holds
  the boot until somebody types it, which defeats «after a power failure: power on» above and
  turns a night-time cut into a dark plant at 06:30. One password for the whole station fleet,
  12–16 characters, latin letters and digits only — no symbols and no look-alikes, because it is
  typed on a US layout on a keyboard borrowed for the occasion. Re-enter the BIOS once before
  leaving the machine to prove it was typed as intended. It lives in Bitwarden (organisation
  «Прометея», collection «Цех / Станції», item «Станції — пароль BIOS», whose note carries the
  date and the table codes it is set on), not on a note under the PC. Why one and not one per PC:
  every station is the same class of machine — same kiosk cookie, same LAN, an unencrypted disk,
  and a CMOS reset removes the password anyway — so per-PC passwords buy no protection and cost N
  hand-typed entries. The revocation that does work is in the panel: the kiosk cookie and the
  agent key are both revocable there. The server's BIOS password is its own item and is never
  this one.

Secure Boot needs no decision: Debian 12 boots with it on.

Keep the installer's USB stick and the Debian image: a station is rebuilt from this page in about
half an hour, and that is the recovery plan for a dead disk.

## 1. The operating system

Debian 12 or later, minimal: in the installer's software selection untick every desktop environment and keep «standard system utilities» and «SSH server». The first station runs Debian 13 (trixie).

**Build a station from this file only.** The Russian page «Станция с нуля» of 18.09.2026 is retired: its http unit (refused once `COOKIE_SECURE=true`), its label in place of the table code («Стіл не знайдено»), its Wi-Fi steps and its agent 1.0 steps build a station that does not work. Only its Rufus and installer screens were right, and they are below.

### The USB stick (Rufus)

On any Windows PC, with Rufus (portable, from rufus.ie — nothing to install):

1. Download the netinst image, `debian-13.<x>.<y>-amd64-netinst.iso` (≈ 700 MB), from debian.org/download. Debian 12 (bookworm) netinst is the fallback for hardware 13 refuses.
2. **Device**: the stick. Check its size against the one in your hand — everything on it is erased.
3. **Boot selection**: SELECT → the `.iso`.
4. **Partition scheme** GPT, **Target system** UEFI (non CSM).
5. START → «Write in ISO Image mode (Recommended)» → OK, and wait for READY.

### The installer, screen by screen

The cable is in before the PC is switched on (a t520 has no radio — «Before you start»). Boot from the stick (the vendor's boot-menu key, F9 on an HP), then:

- **Graphical install.**
- **Language** English; **location** other → Europe → Ukraine; **locale** United States (`en_US.UTF-8`) — the Ukrainian locale the kiosk needs comes in step 2; **keyboard** American English.
- **Network**: the wired `enp…` interface, DHCP. If DHCP fails the cable is not in, or the port is dead: fix that and go back, rather than choosing «Do not configure the network at this time» — that path works and is repaired by section 1b, but it is the recovery, not the route.
- **Hostname** `station-N`, the next free number («Пристрої» lists the PCs that exist); never a trade and never a table code — the site's name for the PC is set on «Пристрої», and the code is the unit's. **Domain** empty. The hostname is final: see «Do not rename the PC after the first start» under «Day-to-day».
- **Root password**: both fields empty. Root stays locked and the first user gets `sudo`.
- **Full name** `Prometheya`, **username** `svob`, a long password from the password manager, typed by the person who keeps it there.
- **Clock**: Kyiv.
- «Force UEFI installation?» → **Yes**.
- **Partitioning**: Guided – use entire disk → All files in one partition → Finish partitioning and write changes → **Yes**. No encryption and no LVM, on purpose: a passphrase at boot defeats «after a power failure: power on», and LVM buys nothing on a 15 GB disk.
- «Scan extra installation media?» → **No**.
- **Mirror**: Ukraine, `deb.debian.org`; HTTP proxy empty.
- **Popularity contest** → No.
- **Software selection**: untick «Debian desktop environment» and «GNOME»; keep «SSH server» and «standard system utilities».
- **GRUB** onto the internal disk (`/dev/sda` or `/dev/nvme0n1`, never the stick); «Force GRUB installation to the EFI removable media path?» → **Yes** — some thin-client firmware boots only from that path.
- **Finish**, pull the stick out, and the PC reboots to its login prompt (below).

**Not Ubuntu.** Ubuntu's `chromium` is a snap, and a snap is confined to its user's home: it cannot write a profile under `/var/lib`, so the `--user-data-dir` the kiosk cookie lives in would not work. Debian ships Chromium as an ordinary package at `/usr/bin/chromium`, which is the path the unit names.

### The boot menu, and the noise on the console

Three things the first station met on 18.09.2026 that look like faults and are not.

**GRUB waits five seconds with a menu.** That is Debian's default, and on a station it is five
seconds of a screen nobody is standing in front of. Hide it, keep one second of it, and quieten
the console at the same time:

```bash
cp /etc/default/grub /etc/default/grub.bak
sed -i -e '/^GRUB_TIMEOUT=/d' -e '/^GRUB_TIMEOUT_STYLE=/d' -e '/^GRUB_CMDLINE_LINUX_DEFAULT=/d' /etc/default/grub
printf 'GRUB_TIMEOUT_STYLE=hidden\nGRUB_TIMEOUT=1\nGRUB_CMDLINE_LINUX_DEFAULT="quiet loglevel=3"\n' >> /etc/default/grub
update-grub
```

`GRUB_TIMEOUT=1` rather than `0` on purpose: one second is invisible to a person switching the PC
on, and holding `Esc` or `Shift` through it still opens the menu. At zero that door is gone, and a
station that will not boot has to be reinstalled instead of repaired from recovery.

**ACPI errors scroll past on the way to the login prompt.** On a no-name mini-PC they read like
this, and they are firmware bugs, not a bad install:

```
ACPI BIOS Error (bug): AE_AML_BUFFER_LIMIT, Index (0x50) is beyond end of object
ACPI Error: Aborting method \_SB.WMID.WQBE due to previous error
```

`\_SB.WMID.WQBD` / `WQBE` / `WMAA` / `\HWMC` are the vendor's own WMI methods, declared with a
buffer shorter than what they write into. Linux calls them, gets nonsense and says so. What breaks
is vendor WMI — fan curves, hotkeys, a temperature read — none of which a kiosk uses. Power, USB,
the network, the printer and «restore on AC power loss» are untouched, and the machine boots.
`loglevel=3` above keeps them off the screen; they stay in the journal, readable with
`journalctl -k -p err`. Do **not** flash a BIOS update for them: on this class of machine that is
a real chance of a brick in exchange for cosmetics. Once step 4 runs, the console is behind the
kiosk anyway.

**The login prompt is not a failure either.** Until LightDM is installed in step 2 and configured
in step 4, the PC stops at `station-N login:` and waits for the administrator account. The
automatic login is LightDM's job, not the installer's.

## 1b. Installed without a network

The normal route is the one above: the PC's cable is in, the installer takes DHCP on `enp…`, and
everything in step 2 comes from the Debian mirror. The first station of 18.09.2026 did not take it
— its cable had not been pulled yet, the wired DHCP attempt failed, and «Do not configure the
network at this time» was chosen at the installer. That
path is legal and the install completes; this section is how the machine is repaired at its first
boot. It is the recovery, not the route.

What that choice changes: only the hostname is asked, with no domain screen; the only mirror
question is «Continue without a network mirror?», answered **Yes**; tasksel offers no «SSH
server» entry, because that task's package is not on the image; `/etc/network/interfaces` is
loopback-only and `/etc/apt/sources.list` holds one commented `#deb cdrom:` line, because
finish-install disables media sources for a USB install. Firmware the running installer loaded is
still copied into the target. GRUB is unaffected; the «Force UEFI installation?» screen that a
disk carrying an old BIOS-mode system provokes is answered **Yes**.

Everything needed is on the same USB stick. The netinst image carries `wpasupplicant`,
`wireless-tools`, `openssh-server`, `nftables` and twenty `firmware-*` packages (iwlwifi, realtek,
atheros, mediatek, brcm80211 among them). It does **not** carry `iw`, `rfkill`, `wireless-regdb`,
`net-tools` or `isc-dhcp-client`; on trixie the DHCP client is `dhcpcd-base`, which ifupdown's
`inet dhcp` reaches after trying dhclient and udhcpc. Keep the stick to hand at the first boot.

```bash
sudo -i
ip -br link                      # the Wi-Fi card is wlp…, wlo… or wlx…, never wlan0
dmesg | grep -i firmware         # «loaded» is what you want to see
lsblk -o NAME,SIZE,FSTYPE,LABEL  # the stick is the whole device, FSTYPE iso9660
mkdir -p /media/usb
mount -o ro /dev/sdb /media/usb
echo 'deb [trusted=yes] file:/media/usb trixie main non-free-firmware' > /etc/apt/sources.list.d/usb-installer.list
apt-get update
apt-get install -y --no-install-recommends wpasupplicant wireless-tools openssh-server
```

`trusted=yes` because the image's Release file is not signed the way a mirror's is, and `file:`
rather than `cdrom:` because a `cdrom:` source blocks on «please insert the disc» for a USB
install. If firmware failed to load, add the package for the chip named by
`lspci -nnk | grep -i -A3 net`.

Then the radio. The passphrase is typed at the prompt, so it never lands in shell history:

```bash
WL=wlp2s0
umask 077
wpa_passphrase 'SSID' > /etc/wpa_supplicant/wpa_supplicant-$WL.conf
sed -i '/^\s*#psk=/d' /etc/wpa_supplicant/wpa_supplicant-$WL.conf
printf 'allow-hotplug %s\niface %s inet dhcp\n    wpa-conf /etc/wpa_supplicant/wpa_supplicant-%s.conf\n' $WL $WL $WL > /etc/network/interfaces.d/wifi
chmod 600 /etc/network/interfaces.d/wifi /etc/wpa_supplicant/wpa_supplicant-$WL.conf
ifup $WL
ip -br addr show $WL
ping -c 2 192.168.0.1                                  # the gateway answers
timeout 3 bash -c '</dev/tcp/192.168.0.109/80' && echo 'server answers on 80'
getent hosts deb.debian.org                            # DNS resolves
date                                                   # the clock is right
```

The `sed` line is not cosmetic: `wpa_passphrase` prints the passphrase back as a `#psk=` comment,
and without that line it stays in the file in clear text. Both files are 0600 because
`/etc/network/interfaces` is world-readable by default. No `wpa-driver` line is needed — the
default is already `nl80211,wext` — and no `ctrl_interface=`, which the ifupdown hook supplies
itself. A card reported as blocked is rfkill: read `/sys/class/rfkill/*/name`, then
`echo 0 > /sys/class/rfkill/rfkillN/soft`.

**Do not test the network by pinging the server.** `192.168.0.109` runs ufw and drops ICMP: a failed
`ping 192.168.0.109` on a perfectly good connection sends the installer looking for a network fault
that is not there. Ping the gateway, which answers, and prove the server with a TCP connection to a
port it serves. The `date` line is not decoration either — a clock hours out of true makes every
https mirror refuse its own certificate, and the error apt prints then talks about signatures, not
about time. If the DHCP reservation on the router is ignored and the PC keeps taking a pool address,
it is `dhcpcd` identifying itself by DUID rather than by MAC: add `clientid` to `/etc/dhcpcd.conf`
and bring the interface up again.

Last, swap the stick for the real mirror and pick up what the image did not carry:

```bash
printf '%s\n' \
  'deb https://deb.debian.org/debian trixie main contrib non-free-firmware' \
  'deb https://deb.debian.org/debian trixie-updates main contrib non-free-firmware' \
  'deb https://security.debian.org/debian-security trixie-security main contrib non-free-firmware' \
  > /etc/apt/sources.list
grep -rl 'file:/media/usb' /etc/apt/sources.list.d/ 2>/dev/null | xargs -r rm -f
umount /media/usb
apt-get update
apt-get install -y wireless-regdb iw
```

Without `wireless-regdb` the card runs in the world regulatory domain and may not see every
channel. `iw` is what step 7's power-saving hook calls. From here the page continues at step 2,
with sshd already installed.

Two details in that block are repairs of what went wrong on the first station, not style.
**Delete the stick's source by what it contains, not by the name this page gave it**: it had been
saved as `usb.list`, an `rm` naming `usb-installer.list` missed it, and every later `apt-get update`
ended in `E: Failed to fetch file:/media/usb/dists/... File not found`. Apt keeps failing on a
source whose medium is gone, so `apt-get install` refuses to run and the machine looks as though it
has no network at all. **`printf '%s\n'` with one argument per line** rather than one long string
carrying `\n`: the second form loses its newlines the moment the command travels through `ssh` and
`sudo`, and writes all three sources onto one line, which apt then reads as one repository with
nonsense components. https to `deb.debian.org` works from the plant — measured on the first station,
18.09.2026 — so there is no reason to fall back to plain http.

If the Wi-Fi card is not visible even to the installed system, there are two ways to get one
session's worth of network: a temporary Ethernet cable (`dhcpcd enp…`) or the phone's USB
tethering, which appears as `enx<mac>` and whose drivers are in the stock kernel. Use either to
reach the real mirror block above, then install `wpasupplicant wireless-tools openssh-server iw
wireless-regdb` and come back to the radio block. Record the PC's model — a card Debian 13 cannot
see at all is worth knowing before the next two machines are bought.

## 2. Packages

```bash
apt-get install -y --no-install-recommends \
  xserver-xorg xserver-xorg-video-all xserver-xorg-input-libinput xinit \
  lightdm lightdm-gtk-greeter openbox chromium fonts-dejavu-core
```

LightDM is there only to log the `station` user in automatically; the greeter is installed because
LightDM will not start without one, even when it never shows it. Openbox is the smallest window
manager Chromium's kiosk mode is happy under. `fonts-dejavu-core` covers Cyrillic. No terminal
emulator is installed, on purpose: the kiosk has nothing to open one with, and nothing on this list
pulls one in.

**Why the two driver packages are named.** `--no-install-recommends` is what keeps a desktop out of
this machine, and it is also what would leave `xserver-xorg` without a video or an input driver:
those are Recommends, not Depends. An X server with neither starts, finds no screen and no keyboard,
and LightDM restarts it in a loop that reads on the monitor as a flashing cursor. Name them. On the
first station (an HP t520, Radeon R2E) the driver that is actually loaded is `amdgpu`, but the
metapackage is what makes sure the right one is present on the next machine, whatever it turns out
to be.

On the first station, `xserver-xorg`, `lightdm`, `openbox`, `chromium` and `unattended-upgrades`
were all absent before this step; `sudo`, `nftables`, `python3`, `xauth` and `ca-certificates` were
already there from the installer's standard system. `openssh-server` is checked separately — see
section 1b, and install it **without** `--no-install-recommends`.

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
chown -R station:station /home/station
```

The user must exist first (step 3); run this block after it.

**The `chown -R` is the whole home directory on purpose, and it is not decoration.** `install -d`
with a path several levels deep applies `-o` and `-g` to the last component only: it creates
`/home/station/.config` owned by **root** and `/home/station/.config/openbox` owned by `station`.
Chromium does not keep its crash-handler database in `--user-data-dir`; it keeps it under
`~/.config/chromium/Crash Reports`, which it must create. It cannot create a directory inside a
root-owned `.config`, so it passes an empty path to its crash handler and the handler refuses to
start. The browser then dies on its own assertion. Measured on `station-solder-1`, 18.09.2026,
Chromium 153.0.8010.47: the unit restarted every five seconds forever, and the only visible
reason was three lines in `journalctl -u station-kiosk@1_1.service -b`:

```
chrome_crashpad_handler: --database is required
recvmsg: Connection reset by peer (104)
station-kiosk@1_1.service: Main process exited, code=killed, status=5/TRAP
```

A kiosk that restarts forever shows a black screen with a mouse pointer, which reads on the shop
floor as «PC is broken». The check that catches it is one line, and it is in section 8:
`ls -ld /home/station /home/station/.config` — both must say `station station`.

## 3. The user

```bash
adduser --disabled-password --gecos "" station
```

No password and no `sudo` group: nobody logs in as `station` by hand, and the kiosk has no business administering the PC.

## 4. Log in automatically, never blank the screen

A drop-in, not an edit of `/etc/lightdm/lightdm.conf` — for the reason the sshd drop-in exists in
section 7: an edited conffile is what a package upgrade asks a question about, and the question is
answered wrongly at 06:30. The directory does not exist until LightDM is installed, so this comes
after step 2:

```bash
install -d /etc/lightdm/lightdm.conf.d
cat > /etc/lightdm/lightdm.conf.d/50-station.conf <<'EOF'
[Seat:*]
autologin-user=station
autologin-user-timeout=0
autologin-session=openbox
xserver-command=X -s 0 -dpms
EOF
```

`-s 0 -dpms` turns off the X screensaver and monitor power-saving. A station whose screen went black after ten minutes still records scans, but the worker can no longer see which name they are credited to.

Make sure the PC boots into the graphical target:

```bash
systemctl set-default graphical.target
```

## 4b. Close what `--kiosk` leaves open

`--kiosk` hides the browser's furniture; it does not take the browser away. With a keyboard at the
table — and there is one, the acceptance test needs it — `F12` opens DevTools, `Ctrl+O` opens a file
picker on the station's own disk, and `Ctrl+P` opens a print dialog nobody wants on a shop floor.
None of that is closed by a command-line flag; it is closed by a managed policy, which Chromium
reads from a directory root owns and a page cannot change:

```bash
install -d /etc/chromium/policies/managed
cat > /etc/chromium/policies/managed/10-station.json <<'EOF'
{
  "DeveloperToolsAvailability": 2,
  "URLBlocklist": ["file://*"],
  "DownloadRestrictions": 3,
  "PrintingEnabled": false,
  "IncognitoModeAvailability": 1,
  "BrowserSignin": 0,
  "PasswordManagerEnabled": false,
  "TranslateEnabled": false,
  "DefaultNotificationsSetting": 2,
  "DefaultGeolocationSetting": 2,
  "SpellcheckEnabled": false,
  "BookmarkBarEnabled": false,
  "ShowHomeButton": false
}
EOF
python3 -c "import json,io; json.load(io.open('/etc/chromium/policies/managed/10-station.json', encoding='utf-8')); print('policy json ok')"
```

Check the JSON before the reboot, not after: Chromium ignores a policy file it cannot parse, in
silence, and the station then looks exactly as it did before. `chrome://policy` on the station shows
what was actually read.

`DeveloperToolsAvailability: 2` is «disallowed», `DownloadRestrictions: 3` is «block all»,
`IncognitoModeAvailability: 1` is «disabled», `BrowserSignin: 0` is «do not allow». The two
`Default*Setting: 2` lines refuse notifications and geolocation for every site, so nothing on the
station can raise a permission bubble over the page.

## 5. The unit

Copy `station-kiosk@.service` onto the PC, then:

```bash
install -m 0644 station-kiosk@.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable station-kiosk@1_1.service
reboot
```

Mode `0644`: systemd warns about a unit file that is executable, and a copy made from a Windows
share or a USB stick usually is.

`1_1` is the **workplace code** read out of the database in «Before you start», not the table's
label. The same code goes into the URL the unit opens, `/station/1_1`, and into the profile
directory `/var/lib/station-kiosk/1_1`. A unit named after the label starts, opens a page the server
does not have, and the monitor shows «Стіл не знайдено» with a code nobody recognises.

The unit waits for nothing but the network. Until the autologin has put X on display `:0`, Chromium exits for want of a display and the unit tries again five seconds later; the station appears within a few seconds of the login.

## 6. The first start

The monitor shows the station's lock: «Станцію заблоковано. Введіть пароль планшета.» above the tablet's own unlock card («Планшет заблоковано»). The brigadier types the tablet password with the keyboard and presses «Розблокувати». The screen moves on to the station by itself.

**If it does not - the password is right and the screen locks again.** That is the `Secure` cookie,
not the password. The plant runs `COOKIE_SECURE=true`, so the kiosk cookie is stored only over
https; a unit still pointing at `http://192.168.0.109/station/<code>` gets a successful unlock and
then a 401 on every request after it, for ever, with nothing on the monitor to say so. Read it from
a desk instead, on the server:

```bash
docker logs --tail 400 prometheya_frontend 2>&1 | grep 192.168.0.<station>
```

`POST /api/v1/auth/kiosk-unlock` answering `200` with the next line's
`GET /api/v1/production/station/<code>` answering `401` is that failure and no other. The repair is
the unit's address, on the station, as root:

```bash
sed -i 's|http://192.168.0.109/station/%i|https://svarog.net.ua/station/%i|' /etc/systemd/system/station-kiosk@.service
systemctl daemon-reload
systemctl restart station-kiosk@<code>.service
```

A cookie belongs to one origin, so the tablet password is typed once more after the change - and
then it holds for a year. Measured on station-solder-1, 18.09.2026.

## 7. The box itself

Everything above makes the station work. This section makes it stay working, and keeps it from
being a way into the plant's network. The commands run as root on the PC.

**A way in for the programmer, keys only.** The `station` user is not it — it has no password and
no `sudo`. The account to use is the ordinary administrator Debian's installer created — on the
first station `svob`, uid 1000, in group `sudo`. The key goes there once, from the programmer's
own laptop.

**Windows has no `ssh-copy-id`.** Windows' own OpenSSH client ships `ssh`, `scp` and `ssh-keygen`
and nothing else, so the usual one-liner is not available on the laptop this plant is administered
from. Do it by hand, and do it in a way that cannot corrupt the file. In PowerShell:

```powershell
$key = Get-Content $env:USERPROFILE\.ssh\id_ed25519_prometheya_srv.pub -Raw
ssh <admin>@192.168.0.<station> "mkdir -p ~/.ssh && chmod 700 ~/.ssh && printf '%s' '$key' >> ~/.ssh/authorized_keys && chmod 600 ~/.ssh/authorized_keys && wc -c ~/.ssh/authorized_keys"
```

**Never pipe the key into `ssh` from PowerShell.** `Get-Content … | ssh …` prepends a UTF-8 byte
order mark to the first line it sends, the BOM lands in front of `ssh-ed25519`, and sshd then reads
a key type it does not know and refuses it — while `cat authorized_keys` on the station looks
perfectly correct, because the three bytes are invisible in a terminal. The symptom is a password
prompt that never goes away no matter how many times the key is copied. `wc -c` at the end of the
line above is the check: an ed25519 public key with its comment is around 100 bytes, and a file
three bytes longer than the key it holds is the BOM.

If the station has not been given a key yet and password login is still on, the same copy can be
made from the station's own side; after this section's sshd drop-in, passwords are off and the key
is the only way in.

Then, on the PC, a drop-in rather than an edit of `/etc/ssh/sshd_config` (an edit is what a package
upgrade asks about and what somebody answers wrongly at 06:30):

```bash
ADMIN=svob                       # the account the installer created; check with: ls /home
cat > /etc/ssh/sshd_config.d/10-station.conf <<EOF
PermitRootLogin no
PasswordAuthentication no
KbdInteractiveAuthentication no
AllowUsers $ADMIN
EOF
sshd -t
sshd -T | grep -Ei '^(allowusers|passwordauthentication|permitrootlogin|kbdinteractiveauthentication)'
systemctl restart ssh
```

Note the unquoted `EOF` on that heredoc, and the shell variable above it. **`AllowUsers <admin>`
written literally locks everybody out**, and it does it quietly: `sshd -t` checks syntax only, and
`<admin>` is a syntactically valid user name. The drop-in then allows exactly one account, which
does not exist, and the next connection is refused before it reaches the key. The repair needs a
keyboard at the table.

`sshd -t` checks the syntax; `sshd -T` prints the configuration sshd will actually use, and that is
the line to read. It must name the real account. On the first station it reads:

```
allowusers svob
passwordauthentication no
kbdinteractiveauthentication no
permitrootlogin no
```

**Do not lock yourself out** — keep the current session open and open a second one to prove the key
works before closing the first.

**The firewall: out, not in.** A station calls the server and nothing calls a station, except the
programmer's SSH. `/etc/nftables.conf`:

```nft
#!/usr/sbin/nft -f
flush ruleset

table inet filter {
  chain input {
    type filter hook input priority 0; policy drop;
    ct state established,related accept
    iif lo accept
    ip protocol icmp accept
    meta l4proto ipv6-icmp accept
    # The programmer, from the office subnet only. Drop this rule on a station
    # nobody administers over the network.
    ip saddr 192.168.0.0/24 tcp dport 22 accept
  }
  chain forward {
    type filter hook forward priority 0; policy drop;
  }
  chain output {
    type filter hook output priority 0; policy accept;
  }
}
```

```bash
systemctl enable --now nftables
nft list ruleset
```

Both ICMP lines are needed. `ip protocol icmp` matches IPv4 only; IPv6 carries its own protocol
number, and without the second line a link-local IPv6 network on the shop floor loses neighbour
discovery and path-MTU discovery — which shows up not as «no network» but as connections that open
and then stall on the first large response.

Output is left open on purpose: the station talks to the server, to DNS, to NTP and to Debian's
mirrors, and a station that cannot reach `deb.debian.org` stops getting security updates silently.

**The cable must come up at boot, with nothing plugged in yet.** A station is switched on by
whoever arrives first, and the switch it hangs on may still be starting. `allow-hotplug` brings an
interface up when the kernel reports the device — which it does not do when the cable is dead at
boot, so the PC comes up with no address and the kiosk shows a connection error until somebody
notices. `auto` brings it up regardless and the DHCP client keeps trying:

```bash
cat > /etc/network/interfaces.d/eth <<'EOF'
auto enp1s0
iface enp1s0 inet dhcp
EOF
chmod 0644 /etc/network/interfaces.d/eth
```

The interface name is whatever `ls /sys/class/net/` shows — on the first station `enp1s0`, a
Realtek RTL8111 on the `r8169` driver. It is not `eth0` on Debian 13 and writing `eth0` here gives a
station with no network and no error message.

**Security updates, but never a reboot during a shift:**

```bash
apt install --no-install-recommends unattended-upgrades
cat > /etc/apt/apt.conf.d/52-station <<'EOF'
Unattended-Upgrade::Automatic-Reboot "false";
EOF
systemctl enable --now unattended-upgrades
```

The reboot stays the brigadier's, between shifts, and Chromium is upgraded by hand with it («Day-to-day»).

**Never sleep.** A station that suspends stops recording scans and looks switched off:

```bash
systemctl mask sleep.target suspend.target hibernate.target hybrid-sleep.target
```

The X side of this is step 4's `-s 0 -dpms`; both are needed, they answer to different things.

**Bound the journal**, so that months of Chromium chatter cannot fill a small disk:

```bash
sed -i 's/^#\?SystemMaxUse=.*/SystemMaxUse=200M/' /etc/systemd/journald.conf
systemctl restart systemd-journald
```

**Lock the screen to the kiosk.** Without this, `Ctrl+Alt+F2` at the table drops to a text login
and `Ctrl+Alt+Backspace` kills X:

```bash
install -d /etc/X11/xorg.conf.d
cat > /etc/X11/xorg.conf.d/10-kiosk.conf <<'EOF'
Section "ServerFlags"
    Option "DontVTSwitch" "true"
    Option "DontZap"      "true"
EndSection
EOF
```

It locks the programmer out of the console too — that is the trade, and it is why SSH is set up
first. To undo it: remove the file over SSH and `systemctl restart lightdm`.

## 7b. Getting in later, when something is wrong

The point of section 7 is not hardening for its own sake: it is that the station can be reached from
a desk at any moment and asked what is wrong, without walking to the table and without a keyboard.
What that takes in practice:

```bash
ssh -i ~/.ssh/id_ed25519_prometheya_srv svob@192.168.0.<station>
systemctl status station-kiosk@1_1.service     # is the kiosk running, and since when
journalctl -u station-kiosk@1_1.service -b     # why it is restarting, this boot
journalctl -u lightdm -b | tail -40            # X did not start
ip -br addr; ip route                          # the network as the PC sees it
systemctl is-enabled ssh nftables unattended-upgrades station-kiosk@1_1.service
```

**Two things in that journal are noise, and both look like the fault.** A healthy station prints
them on every start:

```
Failed to connect to the bus: Could not parse server address: Unknown address type
Failed to call method: org.freedesktop.DBus.NameHasOwner
```

A system unit has no session bus, so Chromium asks for one, is told no, and carries on. The line
about `org.freedesktop.UPower` is the same thing: a thin client has no battery. What a genuine
fault looks like instead is the unit never reaching `active` — `systemctl is-active
station-kiosk@1_1.service` answering `activating` for longer than a minute after boot, with the
restart counter climbing. **One restart per boot is normal** and is not a fault: the unit starts
before LightDM has put X on `:0`, Chromium exits for want of a display, and `Restart=always`
brings it back five seconds later — the unit file says so in its own comment.

**The administrator account has a password and `sudo` asks for it**, which is right, and which also
means a remote session cannot run a root command on its own. Three ways to live with that, and the
plant's choice is the third:

1. Type the password into an interactive `ssh` session by hand. Correct, and useless for anything
   scripted or run from a laptop by somebody who is not the owner.
2. `NOPASSWD` in `/etc/sudoers.d/`, permanently. One line, and it turns every foothold on that
   account into root on the station.
3. **A temporary `NOPASSWD` line for the setup, removed when the setup is over** — the choice made
   on 18.09.2026 for the first station. The owner types it himself, in a session of his own:

   ```bash
   echo 'svob ALL=(ALL) NOPASSWD: ALL' | sudo tee /etc/sudoers.d/90-svob >/dev/null
   sudo chmod 0440 /etc/sudoers.d/90-svob
   ```

   and removes it at the end:

   ```bash
   sudo rm -f /etc/sudoers.d/90-svob
   sudo -n true; echo "exit $? — 1 means the password is required again"
   ```

   Never edit `/etc/sudoers` itself for this. A syntax error there breaks `sudo` for everybody on
   the machine, and the repair needs a root shell the station does not offer.

**What replaces it once the setup is over — two groups, and no `sudo` rule at all** (decided
18.09.2026, done on `station-solder-1`). Everything a person needs in order to answer «what is
wrong with this station» is readable without root, provided the account is in the right groups:

```bash
usermod -aG adm,systemd-journal svob
rm -f /etc/sudoers.d/90-svob
```

After the next login, `journalctl -u station-kiosk@1_1.service -b`, `journalctl -k` (which is
what `dmesg` would have shown), `systemctl status`, `systemctl is-active`, `is-enabled`, `ip` and
`ss` all answer for an ordinary session. `systemd-journal` is the group systemd itself names in
the notice it prints when a journal is read without it. This is narrower than a `NOPASSWD` list
of the same commands would be, for a reason worth stating: `sudo journalctl` opens a pager **as
root**, and a pager runs shell commands (`!sh`) — a read-only allowance on the wrong command is a
root shell. Group membership grants the read and nothing else. What it deliberately does not
grant: restarting a unit, editing a file, `nft list ruleset`, reading `sshd_config.d`. Those are
setup work, and setup is done by the owner in a session of his own.

What is worth keeping after the removal is the narrow version — the read-only diagnostics above,
without a password, and nothing else:

```
svob ALL=(ALL) NOPASSWD: /usr/bin/journalctl, /usr/bin/systemctl status *, /usr/bin/dmesg, /usr/bin/ss, /usr/sbin/ip
```

That answers «what is wrong with this station» from a desk at any hour and grants no write anywhere.
Whether to install it is the owner's call, not the installer's.

## 7c. Robustness — what happens when somebody does the wrong thing

Thirteen checks, each with the fix that belongs in the image and the test that proves it. Written
18.09.2026 after the owner asked for «максимальная защита дураков»: boot straight into Debian, work
with no monitor, survive a pulled cable and a pulled plug. Run the table once on the bench and once
on the floor; a station that fails a row goes to its table anyway if the shop needs it, but the row
is written down.

Four of the thirteen are already in this page and are listed here so the table is complete: the GRUB
menu (section 1), sleep and suspend masked (section 7), `Restart=always` in the unit, and the VT
lock (section 7). The rest are below.

**A station installed before these rows existed** gets rows 1, 2, 6–7, 8–9, 11 and 13 in one run:
copy `scripts/station-kiosk/robustness.sh` to it and run `sudo bash robustness.sh` at a keyboard or
over SSH, typing the admin password yourself. It writes each file whole, so a second run changes
nothing, and it restarts logind and the kiosk at the end — between shifts. station-1 had none of
the six on 26.09.2026 (`GRUB_TIMEOUT=5`, no logind drop-in, no `wait-for-server`): at its boot that
evening Chromium opened before the cable came up, exited, and `Restart=always` brought it back five
seconds later.

| # | Somebody… | Expected | Where the fix is |
|---|---|---|---|
| 1 | powers the PC on | Debian boots with no menu; **Shift** held through one invisible second still opens it | section 1, `GRUB_TIMEOUT_STYLE=hidden` + `GRUB_TIMEOUT=1` |
| 2 | presses the power button | nothing happens (a four-second hold is a hardware cut and stays) | below, logind |
| 3 | pulls the plug and puts it back | the PC comes up by itself, the page is there, no password asked | BIOS «After Power Loss: Power On» (section 0) plus the kiosk cookie in `--user-data-dir` |
| 4 | pulls the LAN cable and puts it back | «немає зв'язку», then live again by itself within half a minute | nothing new: DHCP re-leases on carrier, the page polls every 30 s, the socket reconnects after 3 s, the print agent backs off 1 → 30 s |
| 5 | moves the cable to another port or another switch | the same address | the router's reservation by MAC (`docs/network-pilot.md`) |
| 6 | boots the PC **with no monitor**, plugs one in later | X starts headless; the page appears when the monitor is plugged | below, the drm hotplug rule |
| 7 | unplugs the monitor mid-shift and plugs it back | the page is still there | same rule; X keeps running |
| 8 | boots the PC while the server is still booting | the page appears when the server does, with no touch | below, `wait-for-server` |
| 9 | has a dead CMOS battery, so the clock is wrong | the page loads | below, `systemd-time-wait-sync` |
| 10 | closes Chromium (Alt+F4, Ctrl+W), or it crashes | back in five seconds | the unit, `Restart=always` + `RestartSec=5` |
| 11 | lets an update replace Chromium under the running instance | the old binary serves until 03:30, then the new one | below, the nightly restart timer |
| 12 | presses Ctrl+Alt+F2 or Ctrl+Alt+Backspace, plugs in a USB stick, right-clicks the desktop | nothing | section 7, `DontVTSwitch` / `DontZap`, no automounter, the empty Openbox menu |
| 13 | switches the PC off (a four-second press, a clean power-off) and nobody is at the plant | «Пристрої» → «Увімкнути ПК» switches it on; the row reads «Вмикання по мережі: готове» | below, row 13 — plus the BIOS list in `docs/stations.md` «Wake» |

**Row 13 — the wired card wakes by the network** («ПГ-3a», plan P-168 D6.2). The row writes one
drop-in, `/etc/systemd/network/99-default.link.d/50-prometheya-wake.conf` (`[Link]` +
`WakeOnLan=magic`) — a drop-in to the distro's `99-default.link` and never a link file of its own,
which would replace the default for the card, lose `NamePolicy`, rename it `eth0` and take the box
off the network. Before it ends it proves itself with `udevadm test-builtin net_setup_link` per
wired card: the card keeps its name, `99-default.link` is still the file, the drop-in is listed;
otherwise the file is taken back out and the row exits non-zero naming the failed check. It takes
effect at the next boot — reboot between shifts; after it `device/power/wakeup` reads `enabled`
and agent 1.2 reports `armed`. `sudo bash robustness.sh --wake-only` runs this row alone; `setup.sh`
runs it on a new box. It runs last, after the summary of the other rows.

Row 9 is the one that looks like a broken station and is not. A wrong clock makes the plant's TLS
certificate invalid, and Chromium then shows a certificate interstitial that never reloads itself —
a black-looking station that only a person with a keyboard can repair. The fix costs two commands.

**Row 2 — the power button does nothing.**

```bash
printf 'HandlePowerKey=ignore\nHandleSuspendKey=ignore\nHandleHibernateKey=ignore\n' \
  >> /etc/systemd/logind.conf
systemctl restart systemd-logind
```

**Rows 8 and 9 — wait for the server, and for the clock.** The station is up in about 40 seconds
and the server in about two minutes, so after a plant-wide power cut the kiosk reliably opens
before there is anything to open. `ExecStartPre` holds it back:

```bash
cat > /usr/local/bin/wait-for-server <<'SH'
#!/bin/bash
# Hold the kiosk until the plant server answers TLS, and until the clock is
# plausible -- a wrong clock makes the certificate invalid and Chromium then
# shows an interstitial that never reloads itself. No cap on the server wait:
# a kiosk with no server has nothing to show, and somebody is coming anyway.
#
# bash, not sh: /dev/tcp is a bash feature and dash (Debian's /bin/sh) does
# not have it. Testing the port this way keeps the script dependency-free --
# curl and nc are not installed on a minimal station.
for _ in $(seq 1 90); do
  [ "$(timedatectl show -p NTPSynchronized --value)" = yes ] && break
  sleep 1
done
until timeout 3 bash -c 'exec 3<>/dev/tcp/svarog.net.ua/443' 2>/dev/null; do sleep 2; done
SH
chmod 755 /usr/local/bin/wait-for-server

systemctl enable systemd-time-wait-sync
mkdir -p /etc/systemd/system/systemd-time-wait-sync.service.d
printf '[Service]\nTimeoutStartSec=90s\n' \
  > /etc/systemd/system/systemd-time-wait-sync.service.d/cap.conf

mkdir -p /etc/systemd/system/station-kiosk@.service.d
printf '[Unit]\nAfter=time-sync.target\n\n[Service]\nExecStartPre=/usr/local/bin/wait-for-server\n' \
  > /etc/systemd/system/station-kiosk@.service.d/wait.conf
systemctl daemon-reload
```

`TimeoutStartSec=90s` is the cap that matters: without it a station with no route to an NTP server
waits for the unit's default and nothing draws. Ninety seconds, then Chromium starts regardless.

**Row 11 — a restart between shifts.** The kiosk cookie lives in the profile directory, so a
restart costs nothing.

```bash
cat > /etc/systemd/system/station-kiosk-restart.timer <<'SH'
[Unit]
Description=Restart the station kiosk nightly, so a replaced Chromium actually runs

[Timer]
OnCalendar=*-*-* 03:30:00
Persistent=true

[Install]
WantedBy=timers.target
SH
cat > /etc/systemd/system/station-kiosk-restart.service <<'SH'
[Unit]
Description=Restart the station kiosk

[Service]
Type=oneshot
ExecStart=/usr/bin/systemctl restart station-kiosk@1_1.service
SH
systemctl enable --now station-kiosk-restart.timer
```

`03:30` is inside the plant's own quiet window and outside both deploy windows.

**Rows 6 and 7 — the monitor.** Test first: on this hardware X may well start headless and pick the
output up on its own, and then nothing is needed. If the screen stays black after a hotplug, one
udev rule repairs it:

```bash
cat > /usr/local/bin/kiosk-hotplug <<'SH'
#!/bin/sh
export DISPLAY=:0 XAUTHORITY=/home/station/.Xauthority
su -s /bin/sh station -c 'xrandr --auto'
SH
chmod 755 /usr/local/bin/kiosk-hotplug
printf 'ACTION=="change", SUBSYSTEM=="drm", RUN+="/usr/local/bin/kiosk-hotplug"\n' \
  > /etc/udev/rules.d/99-kiosk-hotplug.rules
udevadm control --reload
```

**On the server, the same idea.** The EliteDesk gets the same BIOS «After Power Loss: Power On»
line, the UPS named in `docs/ups-runbook.md` shuts the stack down cleanly at low battery, and every
compose service carries a restart policy. Two things deliberately not built and recorded in
`docs/future-ideas.md`: a read-only overlay root for stations, and a hardware watchdog.

## 7d. A touch monitor: one touch device, not three («СК-16»)

The assembly table a1_0 (station-1, an HP t520) has a VGA touch monitor whose controller is an
**eGalax `0eef:0001`** («D-WAV Scientific Co., Ltd Titan6001», a resistive panel). The owner, 28.10.2026:
the touch lagged, missed taps and did not always register a press. The PC was not the cause — load
≈ 1.1 on two cores, Chromium 14 % and Xorg 3 % CPU. The input stack was.

**Why one controller became three devices.** The controller has one USB interface, class 03 (HID),
and its report descriptor carries two top-level collections: report ID 2, a Digitizer / Touch Screen
(tip switch, in range, X/Y 0..4095), and report ID 1, a Generic Desktop / Pointer with two buttons — a
mouse that emulates the touch. The kernel's quirk table gives this VID:PID `HID_QUIRK_MULTI_INPUT`, so
`usbhid` made three input nodes out of it, all in one `LIBINPUT_DEVICE_GROUP`:

| Node | Name | udev tag | What X did with it (`/var/log/Xorg.0.log`, read 28.10.2026 17:05–17:12) |
|---|---|---|---|
| event0 | «eGalax Inc. USB TouchController Touchscreen» | `ID_INPUT_TABLET=1` (it claims a pen) | rejected: «libinput bug: missing tablet capabilities: resolution. Ignoring this device», PreInit returned 2 |
| event1 | «eGalax Inc. USB TouchController UNKNOWN» | `ID_INPUT_MOUSE=1` (absolute X/Y + left/right) | added as `type: MOUSE, id 8`, by the libinput pointer catchall |
| event2 | «eGalax Inc. USB TouchController» | `ID_INPUT_TOUCHSCREEN=1` | added as `type: TOUCHSCREEN, id 9`, by the libinput touchscreen catchall |

So every finger reached X **twice**: as a touch, and as an absolute mouse click. Chromium cancels a
touch gesture when a mouse event lands inside the touch sequence, which on the floor reads as a tap
that did nothing, a tap that clicked twice, and lag. The kernel's own driver for the panel,
`usbtouchscreen` (`CONFIG_TOUCHSCREEN_USB_EGALAX=y`), was loaded and bound to nothing: `usbhid` claims
a HID-class interface first.

**The repair is one command**, `sudo touch-egalax` (`scripts/station-kiosk/touch-egalax.sh`, which
`setup.sh` installs in `/usr/local/sbin`). It needs a person at the screen for twelve seconds and never
restarts anything: X takes the new node by hotplug, the kiosk keeps running, Chromium needs no restart.

- **Route A, tried first — `usbtouchscreen`, one node.** It unbinds the one interface from `usbhid`
  (never the whole module: `usbhid` also drives the scanner, `248d:8012`) and binds it to
  `usbtouchscreen`. A plain bind does not work, and this is why the script exists rather than a line
  in this page: `usbtouchscreen`'s id table lists `0eef:0001` on a HID-class interface **as ignored**
  (`driver_info = 0`, «ignore the HID capable devices, handled by usbhid», Linux 6.12), and the first
  matching entry wins, so the bind answers `ENODEV`. A dynamic id that borrows the driver data of the
  eGalax entry `3823:0001` — `echo '0eef 0001 3 3823 0001' > /sys/bus/usb/drivers/usbtouchscreen/new_id`
  — is matched before the static table, and binds it. Exactly one event node must appear within 3 s,
  tagged `ID_INPUT_TOUCHSCREEN=1`.
- **The tap test.** «Tap the screen five times, anywhere, in the next 12 seconds» — on an empty part of
  the page, because the taps reach the kiosk as well. The script counts `BTN_TOUCH` presses on that node
  with a few lines of `python3` reading the raw evdev events, and prints each tap as it lands. Whether
  this firmware speaks the eGalax protocol once `usbtouchscreen` sends it the «check active» packet is
  exactly what nobody can know off the hardware, and the count is the answer.
- **Three taps or more → permanent.** `/etc/modprobe.d/egalax-touch.conf` holds two lines:
  `options usbhid quirks=0x0eef:0x0001:0x0004` (`HID_QUIRK_IGNORE`, so `usbhid` lets go at boot), and an
  `install usbtouchscreen` line that adds the same dynamic id the moment udev loads the module at boot —
  without it the next boot leaves the controller on no driver at all. `usbhid` loads from the initramfs
  on Debian, so the script runs `update-initramfs -u`. No reboot is needed now; the next boot uses the
  same driver.
- **Fewer than three → route B.** The interface goes back to `usbhid`, the modprobe file is removed,
  and `/etc/udev/rules.d/71-egalax-touch.rules` (after `60-input-id.rules`, which sets the tags) gives
  every eGalax event node **not** tagged touchscreen `LIBINPUT_IGNORE_DEVICE=1`. The two other nodes
  are announced again (`udevadm trigger --action=remove`, then `add`) so X drops them and, under the
  rule, does not take them back; then the same tap test runs on the touchscreen node. When `usbhid`
  was itself loaded with the ignore quirk at this boot, it cannot take the controller back before the
  next one: the script says so, writes the rule, and leaves the controller on `usbtouchscreen` until
  then rather than on nothing.
- **Fewer than three on route B as well** is the panel or its cable, not the driver: the script exits 1
  and says so.

The summary at the end names the route, the node, the driver before and after, the tap counts and the
files written. `touch-egalax --status` (no root needed) prints the nodes, their drivers and udev tags,
which route is in place, and the eGalax lines of the Xorg log; `--dry-run` prints the plan and changes
nothing. On a PC without the controller every mode says «no eGalax 0eef:0001 controller on this PC»
and exits 0.

`setup.sh` writes the same modprobe file on every PC (on one without the controller it names a VID:PID
that is not there and nothing reads it) and runs `update-initramfs -u` only when the file changed — so
a new PC with this monitor boots on route A without the tap test, and the test is still run once at
the table. A PC where the test chose route B keeps its rule, and `setup.sh` does not write the file
there. Its acceptance step reports a controller still on `usbhid` without the rule as a note, not a
refusal: the touch works, only badly.

**Where the finger lands.** `usbtouchscreen` reports 0..2047 on each axis instead of `usbhid`'s 0..4095,
and an older resistive panel is rarely mounted true. After route A, touch a button: if the press lands
somewhere else, `sudo touch-egalax --calibrate` installs `xinput-calibrator` when it is missing (a clear
line when apt cannot), runs it on the kiosk's display (`DISPLAY=:0`, `XAUTHORITY=/var/run/lightdm/root/:0`)
with `--output-type xorg.conf.d`, and writes the `Section … EndSection` it prints to
`/etc/X11/xorg.conf.d/99-calibration.conf`. When the calibrator prints no section, nothing is written.
X reads the file at its next start — `systemctl restart lightdm` between shifts is the admin's choice;
the script never restarts it.

**Undoing it.** `sudo touch-egalax --revert` removes both files, puts the interface back on `usbhid`,
drops the dynamic id, re-announces the hidden nodes and runs `update-initramfs -u`. The calibration
file is kept; remove it by hand if the calibration goes too.

**The kiosk's touch flags**, in both unit files since «СК-16»: `--touch-events=enabled`,
`--disable-pinch`, `--disable-features=OverscrollHistoryNavigation` — what each is for is in
`docs/stations.md`. On station-1 they arrive with the switch to `station-kiosk.service` (`setup.sh`
copies that unit); the instance unit already installed there is not rewritten.

## 8. Acceptance, before the PC goes to its table

Each of these is part of the pilot's hardware acceptance (plan, «Hardware acceptance (З)»). The
thirteen robustness rows of section 7c are run alongside them, and a PC that has not been through
both lists has not been accepted.

1. `ls -ld /home/station /home/station/.config` — both answer `station station`, and
   `journalctl -u station-kiosk@1_1.service -b | grep -c 'Scheduled restart'` answers 0 or 1 a
   minute after boot. A root-owned `.config` makes Chromium die on its own assertion every five
   seconds (section 2), and every test below then passes or fails for the wrong reason.
2. `systemctl restart station-kiosk@1_1.service` — the station comes back **without** asking for the password.
3. `reboot` — the same. If the lock comes back after either, the profile is not surviving: see «The station asks for the password after every reboot» in `docs/stations.md`.
4. A printed `unit_qr` label, read at bench distance with this station's scanner, arrives as exactly ten digits followed by Enter. The station either records it or refuses it with a sentence that names the pack. «Номер виробу — рівно 10 цифр. Відскануйте етикетку ще раз.» for a label that is fine means the scanner adds a prefix or suffix of its own: set it back to no prefix and an Enter (CR) suffix.
5. Unplug the network cable: the header badge says «Немає зв'язку» and the last screen stays up. Plug it back: the station recovers within half a minute without a touch.
6. **Pull the PC's power plug** — not `reboot`: a clean shutdown is not what is being tested — and plug it back in. The station comes back without the password, and no bar or bubble offering to restore pages covers any part of it. The unit carries `--disable-session-crashed-bubble` for exactly this, but current Chromium is reported to ignore that flag in kiosk mode (Chromium issue 41150021), so this step is where it is found out. If such a bar appears, the PC does not go to its table: record it for the owner, because the plan fixes the command line and replacing the flag (for example with `--hide-crash-restore-bubble`) is the owner's decision.
7. The hardening of step 7, from the programmer's laptop: `ssh <admin>@<ip>` lands with the key, `ssh -o PreferredAuthentications=password <admin>@<ip>` is refused, and `nmap` (or a plain `telnet <ip> 5900`) finds nothing open but 22. On the PC: `systemctl is-enabled nftables unattended-upgrades` answers `enabled` twice, `systemctl is-enabled sleep.target` answers `masked`, and `Ctrl+Alt+F2` at the keyboard does not leave the kiosk. A station that fails any of these goes to its table anyway if the shop needs it — but the line is written down and repaired over SSH, not forgotten.
8. **A touch monitor, at a table that has one** (section 7d): a tap registers once, nothing lags; the scanner still types. `sudo touch-egalax` has counted its taps and named its route, a button pressed with a finger reacts once and under the finger, a swipe sideways does not leave the page, and a label scanned right after still arrives as ten digits and an Enter.

## Day-to-day

**Logs and state:**

```bash
systemctl status station-kiosk@1_1.service
journalctl -u station-kiosk@1_1.service -b
```

**Moving the PC to another table** is a different instance, and a different instance is a different profile — the new one asks for the password once:

```bash
systemctl disable --now station-kiosk@1_1.service
systemctl enable --now station-kiosk@1_0.service
rm -rf /var/lib/station-kiosk/1_1
```

The last line deletes the old profile, which still holds a working kiosk cookie. A credential with nothing left to do is not left lying on a PC in the shop.

**Updating Chromium** is done between shifts, and the kiosk restarted after it:

```bash
apt update && apt install --only-upgrade chromium
systemctl restart station-kiosk@1_1.service
```

**Do not rename the PC after the first start.** Chromium stamps the profile's lock with the host name and refuses a profile that looks locked by another computer; the unit then restarts it forever. If it has happened: `systemctl stop station-kiosk@1_1.service`, `rm /var/lib/station-kiosk/1_1/Singleton*`, `systemctl start station-kiosk@1_1.service`.
