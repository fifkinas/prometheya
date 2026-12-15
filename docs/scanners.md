# Scanners

How a scanner on this plant is chosen, set up, accepted, written down and repaired. The page code
that reads it is `Frontend/src/features/stations/useWedgeScanner.ts`; where each scanner stands
today is «One scanner per station» in `docs/stations.md`. Written for «СК-5» (05.10.2026), the
scanner pass of the «З Ф У Т О Р М» census.

## The standard

Every scanner on a bench is set up the same way:

| Setting | Value | Why |
| --- | --- | --- |
| Interface | USB keyboard (HID) | The station page reads keys, nothing else. A tablet takes it on its PD hub over OTG. |
| Suffix | Enter (CR) | Only Enter ends a scan. A scanner sending Tab or nothing is a person typing to the page. |
| Prefix | none | The one exception is the ВТК defect scanner, below. |
| Symbologies | QR on | Every code the plant prints is a QR: the unit label, the badge, the table sticker. |
| Read mode (XB-D30 on its stand) | «Sensing Mode», sensitivity High | Hands-free: the person holds the unit under the head and keeps both hands on the work. The recipe is below. |

The model for a new bench is the wired **Syble XB-D30** on a stand («Ф-5», 03.10.2026). What the
plant runs now:

| Scanner | Table | Model |
| --- | --- | --- |
| Wired, on a stand | soldering | Syble XB-D30 |
| Combo (stationary head and handheld) | assembly | not recorded — not needed (the owner, 10.10.2026) |
| Handheld | welding | not recorded — not needed (the owner, 10.10.2026) |
| Spare | the brigadier | to buy |

**Hands-free on the XB-D30 («СК-10»).** The booklet in the box offers «Bracket Sensing Mode»; the XB-D30 does not take it (another tone, no read on the stand, the owner's test of 12.10.2026). The family's full manual («XB-D50 full user manual», syblecode.com, «Scan mode», pp. 11–14) is the one that works: scan «Sensing Mode», then «Sensitivity High» («Extra high» only where High misses a label), then a «Delay time for reading the same barcode» of 1000–3000 ms; «Factory Default» first if the scanner refuses a code, «Manual mode» to go back. The codes do not read off a screen in a dark theme — Code 128 needs its quiet zone — so they are printed from the page «Коды настройки XB-D30» (https://claude.ai/artifact/GB7j71Gx1onj6iErkmDpXo). **The owner's test passed on 24.10.2026: the label raised under the head gives one beep and one read, with no button** (question В-30, answer «a»), so this is the standard for every XB-D30 on a stand. The same-code delay and the page's own 1.5 s drop window (below) guard the same thing from two sides: a label left under the head is not read twice.

**What the page accepts.** Six characters or more, ending in Enter, no pause over 400 ms between
two keys. A pause over 120 ms is still a scan, and the station says under the result «Сканер
повільний — перевірте кабель або USB-хаб» («СК-6»). Two to five characters and Enter are a label
read in part: nothing is sent, and the station says «Код закороткий: 4 символи, не 10 — відскануйте
етикетку ще раз». Six characters or more with no Enter after them are a scanner off the «Suffix» row,
and every station screen says «Сканер надрукував «…», але не надіслав Enter…» («СК-12», 28.10.2026;
before, only a PC that knew no table said it, and a work screen stayed exactly as it was). The same
code again within 1.5 s is the trigger held too long and is dropped.

**Codes are digits on purpose.** A wedge types through the keyboard layout, so a letter can arrive as
another letter; a digit arrives as itself on every layout. A unit label is ten digits, a badge
twenty-five (`core/badges.py`), and the length alone tells them apart.

## Acceptance

A scanner is accepted at its bench, not on a desk: **ten reads out of ten of a 30 × 20 unit label at
the bench distance**, each arriving as exactly ten digits and Enter. The bench distance is a number
in centimetres that the owner measures with a tape at the pilot bench and writes here. **There is
no number, and the owner dropped the tape measurement on 10.10.2026** — the tablet's «Замір пілоту» below
is the reading; until a number exists, the acceptance is «at the distance the person works at». On 10.10.2026 the assembly combo read all six
З-0 test labels — three 30 × 20 off the station's own Godex and three 58 × 40 off `spec` — each as
`0000000000` (`docs/printing.md`, the verdict).

The 30 × 20 symbol is 13.1 mm at 0.625 mm a module (`docs/printing.md`). A scanner that reads the
58 × 40 label and not the 30 × 20 one fails.

On a tablet the server keeps the measurement itself («СК-3»): «Пристрої» → the tablet → «Замір
пілоту — сьогодні» reads «Останні 10 сканів цілі й швидші за 120 мс: так» or names how many of the
ten were not. That line is the tablet's acceptance; nobody counts beeps by ear.

## The register

A scanner is a keyboard to the page, so no page can tell which one is plugged in. A person writes it
down:

- **On a tablet** — «Пристрої» → «Планшети столів» → the tablet → «Записати сканер»: the model and the
  number on its sticker, e.g. «XB-D30 № 3» («СК-4»). «Змінити сканер» changes it; an empty field
  clears it.
- **On a PC** — the agent reports every USB device (`docs/stations.md`, «Every device on the site»).
  A scanner arrives as «клавіатура або сканер», because the kernel cannot tell a wedge from an office
  keyboard; «Це сканер» on its row marks it, and from then on the same model on any PC is born a
  scanner. Only a marked scanner raises «Сканер зник» when it is unplugged.

A Bluetooth scanner is invisible to the agent's USB walk (`core/devices.py`). It is the fallback for a
tablet whose hub cannot charge and carry a scanner at once, and it is written on the tablet's «Сканер»
line like a wired one.

## Spares

One spare for every ten scanners on benches, rounded up, kept in the server room configured like the
others. For the hall of the book (72 scanning benches) that is eight. The first spare goes to the
brigadier now, as the scanner table in `docs/stations.md` says.

## The ВТК defect scanner («Ф-4»)

Not built. The ВТК bench gives its verdict with one scan and a tap on «Готово» or «Брак». The second
scanner is bought the day ВТК passes about two hundred packs a day, or the tester's hands are on the
instrument:

1. The defect scanner is programmed with the prefix `D` (a configuration barcode in its manual);
   the OK scanner keeps no prefix.
2. `classifyScan` (`features/stations/scans.ts`) gains one arm: `D` and ten digits is a defect verdict
   on that serial at stage «ВТК», with the reason sheet open for the tester.
3. The register names both: «XB-D30 № 7 — брак».

`D` is the one letter in any code on the plant, so it is the one the keyboard layout can change: on a
Ukrainian layout the same key types «В». The tablet's keyboard is English (US)
(`scripts/station-tablet/install.md`); a PC gets the same layout before its defect scanner goes live,
and the acceptance scans a `D` label once and reads the verdict.

## The scanner beeps and the screen is silent

**The scanner's beep means it decoded the symbol. It never means the plant took the pack.** A refused
scan beeps the same as an accepted one. What the plant answered is the station's own tone («СК-1»):
two short rising pips for an accepted scan or a seated badge, two longer falling tones for a refusal.
The PC plays it through a USB speaker or the PC's jack; the tablet through its own speaker, with
«Autoplay of media» on in Fully Kiosk.

**A PC that knows no table yet speaks for every scan** («О-4d», 24.10.2026; the screen «Цей ПК ще не
знає, за яким столом стоїть.»). It was silent until then — on 24.10.2026 the owner scanned a sticker
at station-3 and nothing happened; 70 minutes of nginx log hold no request from that PC's browser, so
the scan never became a URL and an Enter inside the page. Now each scan leaves one sentence
that stays until the next one (`docs/stations.md`, «The unhomed screen is never silent about a scan»):

- «Сканер надрукував «…», але не надіслав Enter…» — the scanner is off the standard: the «Suffix»
  row above. Re-program it to send CR from its manual; nothing on the page can fix it.
- «Прочитано «…» — це не наклейка стола…» — the scanner works and sends Enter, but the code is not
  a table sticker (a pack label, say). Scan the laminated sticker on the table.
- «Спершу відскануйте наклейку стола, потім бейдж» — the same, and the code was a badge. A badge's
  digits are a credential, so no screen ever quotes them: `quotedScan` says «бейдж» instead, the
  burst with no Enter included («Сканер надрукував бейдж, але не надіслав Enter…», M2-21a, F13).
- Any other sentence is the server's answer to the sticker it read: off the factory LAN, the kiosk
  lock, or a code no table has. Its repair is in the sentence.

If nothing at all appears on that screen, the keys are not reaching the page: step 3 below. The
other way to seat the PC needs no scanner: «Пристрої» → the PC → «Перенести на стіл…».

When the scanner beeps and the station neither sounds nor changes, go in this order:

1. **Look at the line under the last scan.** A refusal names its cause and its repair
   («Цей виріб ще не зварений. Спершу зварювання.», «Бейдж не діє. Зверніться до
   бригадира.»). A slow or partial read says so in its own line, and so does a scan with no Enter
   («Сканер надрукував «…», але не надіслав Enter…» — re-program the scanner's CR suffix).
2. **No tone, but the screen answers** — the sound is off: the speaker's cable or volume on a PC; on a
   tablet «Autoplay of media» in Fully, or the tablet's volume. The scans are recorded; only the tone
   is missing.
3. **Nothing changes at all** — the keys are not reaching the page. First look at the top of the
   screen: «Екран не слухає сканер — торкніться екрана» («СК-26», `docs/stations.md`) means the
   browser window has lost the keyboard focus — after a reboot, or to another window. Tap the screen
   anywhere; the line goes and the next scan lands. A text field that has the focus
   takes a person's typing (the run quantity and the typed serial hand a scan back to the station; any
   other field does not): tap an empty part of the screen. A browser dialog in front of the page (the
   offer to restore pages after a power cut, a permission prompt) takes the keys: close it. On a
   tablet, plug the scanner straight into the hub and watch whether the tablet charges at the same
   time. **If the scanner beeps and its beam is red, the screen is tapped and still nothing comes,
   pull the hub out of the tablet and plug it straight back.** On 28.11.2026 at table 1_0 this was
   the only cure: the first scan went through at 16:13:45, seconds after the replug. Our reading,
   not proven: the tablet woke with the hub already attached and kept its port as a charger only; a
   replug makes it ask again and take the hub as a host. The page cannot see USB, so no screen can
   say it; «ПГ-5b»'s start-of-shift plan carries the sentence «Сканер пищить, а на екрані нічого —
   вийміть хаб із планшета і вставте назад.»
4. **The station says «Стіл заблоковано. Введіть пароль планшета.»** — the kiosk lock. Nothing
   scans until the brigadier types the tablet password (`docs/stations.md`, «The kiosk-password rule»
   and «When a station refuses»).
5. **The header says «Немає зв'язку»** — the station cannot reach the server. Since «СК-20» a scan
   made then is kept on the device and sent when the connection returns («Збережено на цьому
   пристрої — сервер не відповідає. Піде само, коли зв'язок повернеться», `docs/stations.md`,
   «Scans that survive an outage»). The network first, then the server.
6. **Count what was refused.** «Пристрої» under the PC or the tablet and «Звірка» → «Відмови
   сканування» show «відмов сьогодні: N» with the classes — дублікат, не той етап, у браку або
   списаний, хибний номер, стіл недоступний, бейдж не діє, забагато сканів, інше («СК-2»). Many
   «дублікат» at one table is a scanner set to read continuously or a held trigger; «забагато сканів»
   is the rate limit, which counts the whole plant as one address until split DNS (the pilot-day raise
   list in `docs/stations.md`).
7. **The scanner itself.** Scan a label at the bench that works; if the same label fails here, swap in
   the spare and write the swap in the register. The quickest proof needs no pack: the printer's test
   label `0000000000` answers «Сканер працює» on a neutral card for four seconds at any table, seated
   or free, at any stage — it records nothing and counts no refusal («Р-27p»). If that card comes and
   a real label is refused, the scanner is fine and the sentence on the red card says why.
   The same check is open to anyone without a login at `/skaner/` («P-206», 15.12.2026): one
   static page, `Frontend/public/skaner/index.html`, that prints to one A4 sheet; the code, what
   the tablet must show, and five colour-named failures a worker can tell the foreman.
8. **What the office sees («СК-26b»).** Nobody at the table may notice that nothing is being recorded.
   «Пристрої» names it from the other side: under the PC's page line, «сканів немає N хв» in the
   warning colour once a seated table whose page beats has had no scan — accepted or refused — for
   45 minutes. Walk to that table, or call it: the line on its screen (step 3), the scanner's cable,
   then the scanner. A free table never draws the line, and a page that does not beat has its own,
   «Сторінку не бачили понад 3 хв».

A welding or soldering PC with no screen has only the tone. An accepted scan also reaches the person's
phone within ten seconds while the cabinet's «Стіл» tab is open; a refused scan writes no event, so it
reaches no phone — the falling tone and the count of step 6 are all that say it happened.
