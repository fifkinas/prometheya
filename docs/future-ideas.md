# Future ideas — the parking lot

Things the owner has raised that are **not designed and not planned**. Nothing here is a
commitment, an estimate or an architecture. Each entry records the question, what is known about
it today, and what would have to be decided before it could become a plan item.

The rule for this file: an entry may state facts read from the repository, the plant or the
hardware. It may not state a design. When an entry is ready to become real work, it is designed
first (on Fable, with the owner's decisions), then it leaves this file for
`~/.claude/plans/tidy-plotting-mitten.md` and `docs/roadmap.md`.

---

## Where a station's computer physically lives (owner, 18.09.2026)

**The question, in the owner's words:** does the mini-PC stand at the table with the monitor, or
does it live somewhere central — a cabinet or a rack — with only a cable reaching the table? He
called carrying a monitor to the table "полная хуйня" and asked whether the mini-PC could instead
be plugged into a LAN cable that already runs to a monitor in the office.

**What is known today (facts, 18.09.2026):**

- The first station PC is an **HP t520 Flexible Series** thin client: AMD GX-212JC, 3.3 GB RAM,
  15 GB SSD, Debian 13 (trixie), kernel 6.12.107.
- **It has no wireless hardware at all.** No PCI wireless device, no USB adapter, one network
  interface (`enp1s0`, Realtek RTL8111/8168, driver `r8169`). It reached the network only when a
  cable was plugged in. The owner's decision of 18.09.2026 to run the pilot on plant Wi-Fi does
  not apply to this machine; either a cable reaches it, or a wireless adapter is bought for it.
- A station's screen is a web page served by the plant server (`/station/<code>`). The station PC
  runs Chromium in kiosk mode and nothing else.

**What would have to be decided before this is a plan item:**

- Video: a monitor far from its PC needs either a long video run (HDMI over a cable rated for the
  distance, or HDMI-over-Ethernet extenders) or a thin client at the table. Each has a cost per
  table and a failure mode; neither has been priced.
- One PC per table versus one PC driving several screens. The station page is per workplace code,
  so one PC currently equals one table.
- Whether the scanner, which is USB, stays at the table. A scanner at the table and a PC in a
  cabinet means a USB run as well as a video run — passive USB dies past roughly 5 m.
- Whether a tablet at the table (the owner's K2 idea) makes the mini-PC question moot.

---

## Who installs and maintains a station when there are many of them (owner, 18.09.2026)

**The question:** today one person installs a station by hand over SSH, following
`scripts/station-kiosk/install.md`, and every step is typed. At a plant with many tables that is
not a process — the owner asked for a systematic answer to "who sets it up, who maintains it, how
does it happen".

**What is known today:**

- Installation is a written page, not a script: BIOS, Debian installer, packages, a `station`
  user, LightDM autologin, one systemd unit per workplace code, a Chromium policy file, an sshd
  drop-in, an nftables ruleset, unattended-upgrades, a sleep mask, a journald cap and an Xorg
  lock. Roughly forty commands.
- Every station is the same class of machine with the same configuration except one value: the
  workplace code in the systemd instance name and the page URL.
- The kiosk cookie and, from batch М, the print agent key are per device and revocable from the
  control panel. A station's secrets are therefore replaceable without touching the machine.
- The machines have no wireless hardware today, so each one currently needs a cable.

**What would have to be decided before this is a plan item:**

- Whether stations are imaged (one prepared disk cloned per machine) or provisioned (a script run
  against a fresh Debian install). Imaging is faster per machine and needs identical hardware;
  provisioning survives mixed hardware and is what the current page already almost is.
- Who runs it: the programmer over SSH for every station, or a person on the floor with a
  one-command procedure.
- How a station is replaced when it dies mid-shift — the spare-machine story does not exist yet.
- Whether the configuration is checked in (an answer file plus a setup script in this repository)
  or stays a page a human follows.
- What tells the owner a station is unhealthy before a worker does. Today nothing does.

---

## Recorded, no work implied

- A tablet with a camera at every table (the owner's K2), which would change both questions above.
- Access points for phones, deferred until the TP-Link's client list is read in a peak shift.
- Cabling and a rack switch, deferred by the owner to the 50-plus scale-out.
