# Installing a station kiosk on a mini-PC

One mini-PC, one monitor, one scanner, one table. The unit in this folder, `station-kiosk@.service`, opens `http://192.168.0.109/station/<code>` full-screen as an unprivileged user and restarts it whenever it exits. What each flag is for, what the station's refusals mean and the rules around it are in `docs/stations.md`; this file is only the install.

## Before you start

- **The table exists.** A `workplaces` row with the code this PC will serve, created as `docs/stations.md` describes (section «Creating the tables and printing their QR codes»). The code is lower-case latin, digits and underscore, at most 16 characters — `solder_1` below stands for it. The unit's instance name must be exactly that code.
- **The PC is on the plant's network**, with a `192.168.0.x` address. For the pilot that is the plant Wi-Fi: the owner decided on 18.09.2026 that no cable is pulled and no switch is bought until the 50+ scale-out, against the recommendation and with the risk recorded — a kiosk has nobody to re-pick a network for it, and the three stations share one consumer access point with every phone in the plant. The installer joins the network itself (pick the `wl…` interface, not `enp…`), the passphrase is persisted to `/etc/network/interfaces`, and step 7 switches the card's power saving off — a sleeping radio drops the kiosk's poll and the print agent's long-poll at night. The acceptance test for the network is therefore a router power cycle outside working hours, not a cable pull. Any other network and the station answers «Ця станція приймає сканування лише із заводської мережі. Перевірте кабель або Wi-Fi станції.»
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

Debian 12 or later, minimal: in the installer's software selection untick every desktop environment and keep «standard system utilities» (add «SSH server» if the programmer manages the PC over the network).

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
in step 4, the PC stops at `station-solder-1 login:` and waits for the administrator account. The
automatic login is LightDM's job, not the installer's.

## 1b. Installed without a network

The normal route is the one above: the installer joins the plant Wi-Fi and everything in step 2
comes from the Debian mirror. The first station of 18.09.2026 did not take it — the wired DHCP
attempt failed, and «Do not configure the network at this time» was chosen at the installer. That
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
ping -c 3 192.168.0.109
```

The `sed` line is not cosmetic: `wpa_passphrase` prints the passphrase back as a `#psk=` comment,
and without that line it stays in the file in clear text. Both files are 0600 because
`/etc/network/interfaces` is world-readable by default. No `wpa-driver` line is needed — the
default is already `nl80211,wext` — and no `ctrl_interface=`, which the ifupdown hook supplies
itself. A card reported as blocked is rfkill: read `/sys/class/rfkill/*/name`, then
`echo 0 > /sys/class/rfkill/rfkillN/soft`.

Last, swap the stick for the real mirror and pick up what the image did not carry:

```bash
printf 'deb https://deb.debian.org/debian trixie main non-free-firmware\ndeb https://security.debian.org/debian-security trixie-security main non-free-firmware\ndeb https://deb.debian.org/debian trixie-updates main non-free-firmware\n' > /etc/apt/sources.list
rm /etc/apt/sources.list.d/usb-installer.list
umount /media/usb
apt-get update
apt-get install -y wireless-regdb iw
```

Without `wireless-regdb` the card runs in the world regulatory domain and may not see every
channel. `iw` is what step 7's power-saving hook calls. From here the page continues at step 2,
with sshd already installed.

If the Wi-Fi card is not visible even to the installed system, there are two ways to get one
session's worth of network: a temporary Ethernet cable (`dhcpcd enp…`) or the phone's USB
tethering, which appears as `enx<mac>` and whose drivers are in the stock kernel. Use either to
reach the real mirror block above, then install `wpasupplicant wireless-tools openssh-server iw
wireless-regdb` and come back to the radio block. Record the PC's model — a card Debian 13 cannot
see at all is worth knowing before the next two machines are bought.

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

## 7. The box itself

Everything above makes the station work. This section makes it stay working, and keeps it from
being a way into the plant's network. The commands run as root on the PC.

**A way in for the programmer, keys only.** The `station` user is not it — it has no password and
no `sudo`. The account to use is the ordinary administrator Debian's installer created. From the
programmer's own laptop, once:

```bash
ssh-copy-id -i ~/.ssh/id_ed25519_prometheya_srv.pub <admin>@192.168.0.<station>
```

Then, on the PC, a drop-in rather than an edit of `/etc/ssh/sshd_config` (an edit is what a package
upgrade asks about and what somebody answers wrongly at 06:30):

```bash
cat > /etc/ssh/sshd_config.d/10-station.conf <<'EOF'
PermitRootLogin no
PasswordAuthentication no
KbdInteractiveAuthentication no
AllowUsers <admin>
EOF
sshd -t && systemctl restart ssh
```

`sshd -t` before the restart is not decoration: a syntax error plus a restart is a station that can
only be repaired with a keyboard at the table. **Do not lock yourself out** — keep the current
session open and open a second one to prove the key works before closing the first.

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

Output is left open on purpose: the station talks to the server, to DNS, to NTP and to Debian's
mirrors, and a station that cannot reach `deb.debian.org` stops getting security updates silently.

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

## 8. Acceptance, before the PC goes to its table

Each of these is part of the pilot's hardware acceptance (plan, «Hardware acceptance (З)»):

1. `systemctl restart station-kiosk@solder_1.service` — the station comes back **without** asking for the password.
2. `reboot` — the same. If the lock comes back after either, the profile is not surviving: see «The station asks for the password after every reboot» in `docs/stations.md`.
3. A printed `unit_qr` label, read at bench distance with this station's scanner, arrives as exactly ten digits followed by Enter. The station either records it or refuses it with a sentence that names the pack. «Номер виробу — рівно 10 цифр. Відскануйте етикетку ще раз.» for a label that is fine means the scanner adds a prefix or suffix of its own: set it back to no prefix and an Enter (CR) suffix.
4. Unplug the network cable: the header badge says «Немає зв'язку» and the last screen stays up. Plug it back: the station recovers within half a minute without a touch.
5. **Pull the PC's power plug** — not `reboot`: a clean shutdown is not what is being tested — and plug it back in. The station comes back without the password, and no bar or bubble offering to restore pages covers any part of it. The unit carries `--disable-session-crashed-bubble` for exactly this, but current Chromium is reported to ignore that flag in kiosk mode (Chromium issue 41150021), so this step is where it is found out. If such a bar appears, the PC does not go to its table: record it for the owner, because the plan fixes the command line and replacing the flag (for example with `--hide-crash-restore-bubble`) is the owner's decision.
6. The hardening of step 7, from the programmer's laptop: `ssh <admin>@<ip>` lands with the key, `ssh -o PreferredAuthentications=password <admin>@<ip>` is refused, and `nmap` (or a plain `telnet <ip> 5900`) finds nothing open but 22. On the PC: `systemctl is-enabled nftables unattended-upgrades` answers `enabled` twice, `systemctl is-enabled sleep.target` answers `masked`, and `Ctrl+Alt+F2` at the keyboard does not leave the kiosk. A station that fails any of these goes to its table anyway if the shop needs it — but the line is written down and repaired over SSH, not forgotten.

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
