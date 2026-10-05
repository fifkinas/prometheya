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
  cable was plugged in. This measurement is what reversed the morning's Wi-Fi decision the same
  evening: stations are cabled to a zone node, and that design left this file for
  `docs/network-pilot.md`.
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
- The machines have no wireless hardware, so each one needs a cable; where that cable goes is
  decided in `docs/network-pilot.md` and no longer an open question here.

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

---

## The one argument for a different printer that survived (18.09.2026)

**What happened.** On 18.09.2026 a full market pass concluded that Zebra with Link-OS beats the
plant's Godex on status feedback, tooling and service, and a whole batch («Н») was designed around
switching to native ZPL II. The owner withdrew it the same evening: «пока что проектируемся систему
только под то, что имеем». No new printer is bought, and the state channel the plant actually
needs was built instead against the Godex it owns (batch О-7).

**The one argument that was not answered by that decision, recorded so it is not re-derived:** ZPL
has an offline renderer (Labelary) and EZPL has none. That means a label's bytes can be rendered
and compared in CI without a printer on the desk, which is exactly what makes a layout change
safe to review. Today a Godex label is verified by printing it. Nothing about this is urgent, and
it is not a reason on its own to change a fleet.

**What is known:** the bench of 18.09.2026 measured `~S,CHECK` over usblp on the plant's Godex —
`00` ready, `04` for a head cover open *and* for a roll pulled (one code for both), `01` seen once
after a reload and a FEED, one empty read in 135 over 170 s. That is the state channel О-7 ships.
The Godex cannot distinguish cover from paper, and no software will make it.

**What would have to be decided before this became a plan item:** whether byte-exact label review
in CI is worth a fleet change at all; and if a printer is ever replaced for another reason, whether
the replacement's language has a renderer. The withdrawn Zebra design is kept in the plan file as
reference, the way Ж-4…Ж-7 are.

---

## A read-only root on a station (18.09.2026)

**The question:** a station loses power without warning, and ext4 replays its journal on the next
boot. It has always come back. A read-only overlay root would make that immunity structural rather
than probabilistic.

**What is known today:** a station is Debian minimal with Chromium, LightDM, Openbox and the print
agent; the only state that must survive a reboot is the kiosk profile at `/var/lib/station-kiosk`
(it holds the one-year kiosk cookie) and `/etc/prometheya-agent` (the agent key). Twelve robustness
checks including a pulled plug are in `scripts/station-kiosk/install.md`, section 7c, and the plug
test passes today.

**The cost, which is why it is here and not in a batch:** with a read-only root every change to a
station — a package update, a config fix, a new unit — becomes a remount or an image rebuild, and
the two writable paths need a real partition. That is a different maintenance model for the whole
fleet, and it should be decided together with the imaging-versus-provisioning question above, not
separately.

---

## A hardware watchdog on a station (18.09.2026)

**The question:** `Restart=always` brings Chromium back, and the nightly timer replaces a Chromium
that was updated under the running instance. Neither helps a kernel that has stopped answering.

**What is known:** the t520 likely exposes a watchdog device; `systemd` can drive one with
`RuntimeWatchdogSec` in `system.conf`. Nothing has been read on the hardware, so even that much is
a guess.

**What would have to be decided:** whether a station has ever hung in a way a watchdog would have
caught. Nothing records it today, which is the honest answer and also the reason not to build it
yet.

---

## The station scans the person, so no phone is needed (18.09.2026)

**The question, from the owner's shape of the floor:** binding a worker to a table needs the
worker's phone on the plant Wi-Fi at the moment of the scan. That is the reason the radio question
keeps coming back, and the reason more access points may eventually have to be bought. If the
station scanned the *person* instead, phones would leave the loop entirely.

**What is known:** every station already has a wedge scanner on its USB and a keystroke buffer that
reads it (`useWedgeScanner`). Workers already carry printed badges — the `people` label kind exists
and prints them. A badge scanned at the table is the same input path a serial uses.

**What would have to be decided before this is a plan item:** what a badge carries (the payroll
number is not a secret, so a scanned badge authenticates nobody — it would have to be paired with
the station PIN of З-5b, or accepted as identification-not-authentication with that stated); what
happens when somebody scans another person's badge; and whether the phone path stays for the people
who prefer it. The owner's K2 tablet-with-camera is the other answer to the same question.

**Answered 27.09.2026 (Batch Т, Т-1 in the plan file and `docs/roadmap.md`):** the badge carries a
secret of its own — a token that exists on the paper and as a hash in `worker_badges`, never the
payroll number — so a scanned badge is the З-5b seat with the person's session and no typing; a lost
badge dies when a new one is printed; another person's badge is a seat change with the sitting person
named first; the phone path stays. On the plant since 03.10.2026 (`a8d3f1c6e529`, «Т-1», deployed with
`4c77234`; the code is 25 random digits rather than a token with letters — `core/badges.py` says why);
a foreman prints a badge from the phone too since `19331ed`.

---

## Recorded, no work implied

- A tablet at every table (the owner's K2) — designed 27.09.2026 as Batch Т (`docs/roadmap.md`): the
  tablet runs the station page, the badge seats the person, the printer is on the network.
- **Cameras over the people (owner, 27.09.2026):** «абсолютно отдельная система на отдельных
  коммутаторах» — a camera above each person that films only them, on its own switches and its own
  network, later with an AI reading of what the person is doing that reaches the foreman. Not part of
  Batch Т and not a tablet feature: the tablet's front camera records nothing and is used, at most,
  for the kiosk's local wake-on-motion, off by default. No work implied until the owner opens it.
- Access points beyond one per zone, bought only when a node's client list in a peak shift passes
  roughly thirty devices — read from the mesh app, never assumed (`docs/network-pilot.md`).
