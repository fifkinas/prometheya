# Printing

Read this before touching `services/printer_service.py`, `core/printer_registry.py`, the `printers` / `label_kinds` tables, or anything that builds an EZPL stream.

## The machines are rows, and the code is the floor

There were two Godex printers, their USB serials were two module-level constants, and choosing between them was a pair of positional arguments in an `if/else`. A third machine does not fit that shape, and neither does choosing which printer a label goes to without a deploy.

Since `f5c1e8a3b0d7` a printer is a row in `printers` — serial, fallback device, roll geometry (`width_mm`, `height_mm`, `gap_mm`), `darkness`, `speed` — and `label_kinds` says which kind of sticker goes to which machine.

This is the same trade `roles` made, and it carries the same floor for the same reason. **A wrong printer card does not fail.** It prints battery labels onto the roll of worker stickers, and nobody finds out until somebody comes to collect them. So:

- **`BUILTIN_PRINTERS` in `core/printer_registry.py` is exactly what the code hardcoded before the table existed** — 30×20 gap 2 darkness 12 speed 5 for people, 65×20 gap 3 darkness 12 speed 4 for batteries. It ships in the image, the migration seeds from the same numbers, and every lookup falls back to it when `printers` is empty or unreadable. `test_printer_service.py` asserts the setup block still comes out byte-identical to the two literals it replaced.
- **The cache never empties itself on a failed read.** A database hiccup must not turn every printer into an emulation that silently produces nothing.
- `scripts/check_migration_repairs.py` re-checks the seed against those numbers on every CI run, including that no two printers answer to one serial — `254607DA` and `254607F6` are one batch apart and a copy-paste between them is invisible until the rolls come out wrong.

The third printer is USB S/N `254607F6`, read off its own self-test page, on a 58 × 40 mm roll measured by the owner. Its gap is seeded at the 3 mm the printer itself reports; if the roll disagrees, that is one edit on the printer card, not a deploy.

### Which sticker comes off which roll

| Label kind | Printer | Roll | Usable after 2 mm margins |
|---|---|---|---|
| `people` | `people` | 30 × 20 mm | 176 × 128 dots |
| `battery_small` | `batteries` | 65 × 20 mm | 488 × 128 dots |
| `box` | `batteries` | 65 × 20 mm | 488 × 128 dots |
| `battery_spec` | `spec` | 58 × 40 mm | 432 × 288 dots |
| `unit_qr` | `spec` | 58 × 40 mm | 432 × 288 dots — see [Unit QR label](#unit-qr-label-з-0з-2) |

**One «Батареї» tab for both battery stickers («Р-19», 24.09.2026).** The print screen used to carry «Батареї» (small) and «Великі наклейки» (big) as two tabs. Now the battery is picked once — the dropdown filed under cell makers by the catalogue's own rule and narrowed by a search over the article, the cell code and the maker — and the size is preselected from the card's `battery_configs.preferred_label_kind`, set in «Батареї → Моделі → Наклейка». A card that does not say gets no size preselected: the tab asks and names where the choice is made for good. A size changed on the tab is for that run only. The two label kinds, their printers and their bytes are untouched — the tab only chooses which form is drawn, and so which kind is queued.

`box` moved off `spec` on 22.08.2026 — «наклейки на коробку переместить на маленькие но длинные» (owner). Two things about that move are worth knowing before anything is moved back:

- **It is the small battery sticker with one row swapped.** `box_items` is deliberately the twin of `battery_small_items`: font `D`, multiplier 1, x=40, rows at y=20/60/100. Same three lines, same 40-dot step. The first attempt at this move invented a layout instead — one collapsed row under a double-height name — and the owner sent back the GoLabel template it was supposed to look like: «просто возьми и сожми эти данные… по высоте их друг к другу приблизь и всё» (22.08.2026). Nothing here is searched, so nothing can raise `LabelOverflowError` either: a model name past 30 characters runs off the edge, visibly on the preview and silently on the paper, exactly as it always has on the battery sticker.
- **It is two places, not one.** `BUILTIN_LABEL_KINDS` is the floor the image ships and a fresh install falls back to; `a9e4c7b1d503` moves the row on a plant that is already running. Changing one without the other means the factory server and the file disagree, and the file is not the one printing labels.

## There is no failover

Printing used to reroute a failed run to the other machine. That is switched off by owner decision (19.08.2026): each Godex carries a different roll, so a battery run rescued onto the worker-sticker printer is not a rescue — it is a ruined roll plus a label nobody can use. `_attempt_print` reports the machine **by its Ukrainian name** and lets the job fail. Do not reintroduce a fallback printer.

For the same reason **`MOCK` is never a safe default for a machine that physically exists**: `send_to_hardware` returns success without touching `/dev`, so the panel says «Готово» and no label comes out. `printers.device_fallback` is seeded from `PRINTER_DEVICE` / `PRINTER_BATTERIES` / `PRINTER_SPEC` in `docker-compose.yml`, each a udev symlink on the factory server. A missing symlink raises, which is the point.

**And a path that exists is not enough — it has to be a device** (M2-19-6, 04.09.2026). The question asked was `Path.exists()`, and an ordinary file passes it: a typed path, a udev rule that produced a plain file, a leftover from a bench session. Every one of them takes the whole run, returns without error and prints nothing — the same silent success `MOCK` gives, arrived at by a typo instead of a switch. `send_to_hardware` now asks `is_char_device()` **after** the `exists()` raise, so a symlink whose target is gone keeps its own loud message about the missing udev rule, and raises `NotAPrinterDeviceError` otherwise. It subclasses `OSError` and deliberately not `FileNotFoundError`: `_attempt_print` catches `(FileNotFoundError, OSError)` and has to keep catching it, while the `FileNotFoundError` arm sends the reader after a rule for a path that is not there.

Three failures, three different people, which is why they are three messages and not one. A missing node is the server's udev rule («Це не кабель — потрібне правило udev»). A path that is not a device is the printer card, and the repair is on the screen the reader already has open. Anything else on a node that really is one is the cable, the power switch or a jammed head. `queue_test_print` carries the same split, with its `except NotAPrinterDeviceError` **before** the `except OSError` arm — below it the arm would be unreachable and «Тестовий друк» would report a dead machine that was never asked anything. `probe_printer` uses the same predicate, so the card is no longer drawn healthy over a path the sink will refuse; it falls into the existing `missing` state, so nothing on the frontend changes.

## One queue in, one drain task per printer

Every caller still puts onto `print_queue`; `print_worker` is now a dispatcher that resolves the label kind to a machine and fans the job into a per-printer queue, creating that printer's drain task on first use and cancelling it on shutdown. Sequential within a printer — two runs interleaved on one head produce two half-labels — and parallel between them, because a hundred box labels used to sit in front of six worker stickers in the single queue.

**Every job arrives over HTTP since «СК-9b» (11.11.2026).** The wall kiosk queued its runs straight from its socket — `{action:'print'}` under a print grant its unlock issued, with the socket inside the job so the drain task could answer on it. That path and the grants are gone, and the socket prints nothing (`tests/test_websocket_endpoint.py::test_the_socket_prints_nothing`). What is left of it is `_notify` and the job's optional `websocket` key, the **observer socket**: no caller hands a job one any more — each HTTP route answers through its response or a `result` future — so in production `_notify` returns at once. It stays because `tests/test_printer_service.py` reads a job's outcome through it.

**No retries, ever.** The printer may already have produced some of the labels, and a retry would print duplicates carrying the same numbers. A failure is surfaced to the person who pressed the button, who decides whether to print again. The browser keeps the same rule since «АУ-1» (24.12.2026): every mutation that prints names `networkMode: 'always'`, so a press made with the device offline is refused at once and is not held back to print by itself when the link returns (`docs/frontend.md`, «A write that was refused is never reported as done»).

## Finding a printer

`get_printer_port_by_serial` probes `/sys/class/usbmisc/lp*`, and the label bytes go to `/dev/usb/lpN` — the `/dev/godex_*` names are udev symlinks onto those, keyed by USB serial (`/etc/udev/rules.d/99-godex.rules` on the server).

**How the container is allowed to reach them.** It used to be `privileged: true`, which is root on the host in all but name. It is now the `/dev` bind mount — **read-only since 04.09.2026** — plus one `device_cgroup_rule` in `docker-compose.yml`: major 180, `usbmisc`, the printers. `/sys` is no longer mounted at all — docker's own read-only sysfs already carries `/sys/class/usbmisc`, which is everything the probe reads.

The `:ro` is about the directory and not about the printers. Writing to a character device is not a filesystem write — the kernel exempts device nodes from the read-only mount check — so `open("/dev/usb/lpN", "wb")` still sends label bytes exactly as before. What it takes away is the container's ability to create, delete, rename or repoint anything in the host's `/dev`, including the three `godex_*` symlinks every print depends on. `/dev/pts` and `/dev/shm` are unaffected: the runtime mounts those inside the container.

Narrowing the source to `/dev/usb` instead was considered and rejected. devtmpfs creates that directory with the first usblp node and removes it with the last, so all three printers switched off at the wall overnight destroys it — and the replug creates a new inode while the container's bind mount stays pinned to the dead one. Both paths then fail at once and nothing in the plant can print: the same frozen-at-create-time failure that `devices:` entries are refused for, one directory up.

Major 116 (ALSA) was granted alongside it until 04.09.2026, as a hedge in case the shop-floor announcements ever stopped going through PulseAudio. They never did: the sound reaches the speakers over the mounted PulseAudio socket, and the `bot` service plays `/shout` with no `/dev` mount and no cgroup rules at all — a running proof that the announcement path needs no sound device. Holding every ALSA node on the host for a hedge is not a trade worth making; if the host session is ever moved onto raw ALSA, announcements will go silent and the rule comes back.

Do not "tidy" this into explicit `devices:` entries. A printer switched off at the wall takes its udev symlink with it, and compose refuses to *start* a container whose `devices:` names a path that is not there: one printer off in the morning would mean no login and no shift entry, for everybody. A device handed over at create time is also frozen at that minor number, so replugging a printer would point the container at the wrong machine in silence.

**A machine on the bus with no card shows itself** (batch «Д5»). `list_printers` carries `attached_unbound` — the same scan, in the same answer as the cards — and «Принтери та формати» draws each one as a dashed, dimmed card: «Принтер без картки», the serial, the device node, the badge «Підключений, без картки», and a «Створити картку» button that opens the new-card form with the serial already in it. It is not counted in the heading, because the heading counts machines something can be printed on. The listing polls every 15 s: plugging a printer in produces no event the browser can hear, and the owner's complaint (29.08.2026) was precisely that a new GODEX was connected and the screen said nothing.

The card is deliberately not labelled with a make. The scan reads a serial out of `/sys` and nothing else, so «Godex» on that card would be the office's assumption printed back at it as fact.

To read the serials off a machine nobody has configured yet, the panel is also the primary way (batch «Г6»): «Знайти новий принтер» in the new-card form calls `GET /api/v1/admin/printers/discover` (`MANAGE_PRINTERS`), which scans `lp0..lp9` and answers only with serials no `printers` row claims — one hit is written into the field, several become a choice, an empty list is said out loud. The shell alternative still works:

```bash
python scripts/list_printers.py
```

from the repo root on the server. `scripts/` is outside the backend image's build context
(`Backend/`), so there is no `/app/list_printers.py` — `docker compose exec backend python
/app/list_printers.py` answers «No such file or directory». Copy it in first if you want it
inside the container: `docker compose cp scripts/list_printers.py backend:/app/`.

It reports every slot, its serial, and whether a printer card already claims it. The known serials come from `BUILTIN_PRINTERS`, never from a copy pasted into the script.

**The udev symlink is optional for a new machine.** The serial scan is how every print finds its device (`get_printer_port_by_serial` runs on each job), so a card whose serial is right prints before any rule exists on the server. What the card should still carry is a real path in `device_fallback` — `/dev/godex_<code>` by convention, even while no rule creates it — because the fallback is only consulted when the serial probe fails, and at that moment a nonexistent path raises loudly while `MOCK` would emulate and say «Готово» (the 20.08.2026 trap above). Create the rule when the machine becomes permanent; it is a resilience step, not a precondition for the first label.

## EZPL

- **cp1251, strictly.** The printer prints mojibake for anything else and nobody sees it until the labels are on batteries. `test_ezpl_output_is_strict_cp1251` decodes with `errors='strict'` as the assertion.
- **It is a line protocol.** A `\r` or `\n` inside a value starts a new command — a free hand over printer configuration, up to and including a reset. That is why `BatteryPrintRequest` restricts its fields by pattern rather than escaping them.
- `ezpl_setup()` builds the `^G1 ^Q ^W ^H ^P ^S` block from the printer card, and is the only place that does. Its `extra` parameter exists solely to keep the battery run byte-identical: it has always sent `^I8` and the people run has not, and which spelling the printer honours is a question for a test print rather than for a refactor meant to change nothing.
- 203 dpi, so **8 dots per millimetre**: the coordinates in `AG,`/`AD,` are dots, the `^W`/`^Q` values are millimetres.

## What a battery card carries (`a7d2e4f81c93`)

`battery_configs` used to hold a name, a norm, a weight and a flag. Two things the big label needs could not be said with those.

**`units_per_box`** — «сколько помещается в одной коробке» (owner, 19.08.2026). Nullable, and NULL is not a synonym for zero: NULL means nobody has answered and the print form asks, while zero would divide an order into infinitely many boxes. `ck_battery_configs_units_per_box` allows NULL and refuses zero and negatives. Nothing was backfilled — a guessed count is not a blank field, it is a wrong number printed on a box and shipped.

**`battery_label_lines`** — `battery_id` / `position` / `label` / `value`, one row per line of the big label, in the order the screen shows them. Entirely free-form: the five items on today's labels («Конфігурація», «Ємність», «Напруга», «Струмовіддача», «Елементи») are what the plant happens to print, not a schema. The migration seeds none of them; the card editor offers them when a card is first opened.

Two rules to keep in mind before changing anything here:

- **An empty `value` means the line is not printed.** That is the owner's «автоматически» — a filled field prints, an empty one makes the row disappear — with no second setting to keep in sync. It is also why `value` is NOT NULL with a default of `''` rather than nullable: «nobody typed anything» and «somebody cleared it» are the same instruction to the printer.
- **`ck_battery_label_lines_no_newlines` is not decoration.** EZPL is a line protocol, so a carriage return or a newline inside either field starts a new command. The pattern on the router payload closes the same hole, but the CHECK is written where the data is, because the graphic renderer will not be the last thing to read these rows.

The service replaces the whole list on every save (`_replace_label_lines`), deleting and flushing before it inserts — `uq_battery_label_lines_battery_position` would otherwise collide with the row still holding position 1 during a reorder.

## The big labels are spelled, and drawn again for the screen (`services/label_render.py`)

They were drawn once and sent as a `GW` bitmap. On 21.08.2026 the plant ran the first real batch of box labels and every one came off the roll blank — the paper fed, the panel said «Готово», nothing was on it — while the worker sticker and the small battery sticker printed correctly on the other two machines the same afternoon.

**Blank is not a polarity mistake.** With the bits the wrong way round a bitmap prints as a solid black rectangle with white letters in it. Blank means the machine never rendered the bitmap and `^P` ejected the labels regardless. So the real print path is now `ezpl_text_label`, built out of the same pieces the two working machines have taken for years:

- `ezpl_setup(printer)` from the card, ending `^P1` — never `^P{n}` with a single block;
- one `^L…E` block per label, repeated;
- internal font `D` through `A{font},x,y,mult,mult,0,0,` with the text in cp1251, which is what `^XSET,CODEPAGE,16` selects;
- the trailing near-empty `^L AD,1,1,1,1,0,0, E` label that **both** old generators end with. It was copied whole rather than selectively: the one run that deviated from this shape printed nothing.

**The font cell is measured off those two labels, not looked up in a manual.** `generate_ezpl_command` right-aligns its counter with `230 - len*20` on a 240-dot label, and `generate_battery_ezpl_command` starts a twenty-five character «Дата виробництва: 08.2026» at x=40 on a 520-dot label and steps rows by 40 dots with the last glyphs ending near 130. `CELL_W = 16`, `CELL_H = 24` satisfies both; 24 dots wide would run that date off the edge of a label that has printed correctly for years. Size is then the integer multiplier the `A` command already takes (`MAX_MULTIPLIER = 4`), so no second font letter is guessed at — a wrong cell prints the right words at the wrong size, a wrong font letter prints nothing, and this module has already made the second mistake once.

`plan_label` is the single layout: it searches body multipliers downwards, lets the title take one step above the body where that still fits, and pads captions to one width so every value starts in the same column (free in a fixed-width font, and why a row is one command rather than two). «Чтобы при добавлении пункта весь текст уменьшался до одного размера» is that search — one row prints large, five rows print smaller, and all five print at one size. A layout that will not fit even at multiplier 1 raises `LabelOverflowError` with a Ukrainian message rather than printing something unreadable.

That search is settled by **width**: on the 58 mm roll the extended label's longest row runs about twenty-five characters, 400 of the 432 dots it leaves, and the next multiplier up would need 800. So a big label cannot be made larger — and at the tight leading it came out as three lines stacked in the middle of a roll two thirds empty. Vertical is the only room left, so once the size is settled `_leading` pushes the rows apart to `MAX_LINE_PITCH` or as far as the roll allows, whichever comes first, and the block is centred on where the ink actually ends rather than on the reserved height. The whole row step under the last line stays reserved: the preview's DejaVu is matched to the cell's *width* and comes out taller than the cell, and that step is the slack its descenders need.

**Eight rows fit the 58 x 40 spec label, and the ninth does not.** That is the vertical search run
to its end rather than a chosen number, and it is a constant: at multiplier 1 the roll leaves 288
dots between its margins, the title reserves 30 with 12 of air under it, and every row costs 30,
so 246 / 30 = 8 with six dots to spare. The title's own length does not move it -- a one-character
name and a 27-character one (`SPEC_TITLE_MAX`, one line of the roll) both stop at eight --
because the title fits on one line either way and the width search settles the size before the
height search runs. A name on two lines (below, «Ж-1e») costs one row: seven fit under it. The ninth row raises
`LabelOverflowError`, which is a refusal after the card has been filled in, so the card editor
counts the rows that will actually print (a row with an empty caption or an empty value is dropped
by `rows_from_pairs` and does not count) and says «Друкуються N рядків, вміщується 8» while
somebody is still typing. `LINES_FIT` in `LabelLinesEditor.tsx` is that 8; if this measurement ever
moves, it moves with it.

The title is set **flush with the rows**, not centred over them. The longest row is usually wider than the model name, so centring started the name a few millimetres right of every caption under it — «почему у меня артикул по центру центруется, а не по левой стороне, как характеристики» (owner, 21.08.2026). A heading that lines up with nothing below it reads as a slip, not as a heading.

`render_label` draws the same plan for the browser preview, in **DejaVu Sans Mono** at a point size searched to match the printer's cell, so the preview is the character grid the head will burn rather than a nicer drawing of it. `fonts-dejavu-core` is installed in the `Dockerfile` for this; a missing font raises rather than printing boxes.

Geometry comes from the printer card in millimetres and is converted at `DOTS_PER_MM = 8` (203 dpi is 7.992, and every coordinate in the older labels is built on the rounded 8).

`to_cp1251` is the only encoder anything on a label goes through, including the small battery sticker. cp1251 covers Ukrainian and most of what a phone keyboard produces, but not a non-breaking hyphen and not an emoji — and `.encode("cp1251")` raising inside the print worker takes a hundred box labels down over one character in a battery's name. Substitutions first for what has a plain equivalent, then `errors="replace"`.

### One description, two outputs (`TextItem`)

The worker sticker and the small battery sticker were the last two labels nobody could look at before pressing print, and the reason was duller than anyone deciding they did not need it: both generators were format strings. A format string is not a layout — nothing can read back where a line landed — so there was nothing to draw.

«нужно добавить превью и когда печатаешь людям наклейки и когда на маленькие наклейки для батарей» (owner, 22.08.2026). Both now describe their label as a list of `TextItem(font, x, y, mult, text)`, and one description feeds both ends:

- `ezpl_items(labels, printer, extra="")` turns it into the command stream — `A{font},{x},{y},{mult},{mult},0,0,` plus cp1251 text, one `^L…E` block per label, the same trailing near-empty label as before;
- `render_items(items, printer)` turns the same list into the picture.

`plan_label` did this already for the two big labels; `plan_items` is the adapter, so all four stickers now reach the head through `ezpl_items` and the screen through `render_items`.

**The bytes did not change, and that is asserted rather than hoped for.** The tests in `test_printer_service.py` and `test_trainee_labels.py` that pin the old coordinates, the counter arithmetic, the cp1251 encoding and the trailing label were left untouched through the refactor. Green there means the plant prints what it printed.

**Font `G` is a reconstruction, and the only number here that is.** The worker sticker sets its code in `G` and its counter in `D`. `D` is measured off two labels that have printed for years (above); nothing in the repository documents `G`. `EZPL_CELLS["G"] = (38, 57)` comes from how the shipped generator centres the code on a 240-dot roll — six characters at x=7, five at x=26, both landing on ≈37.6 dots per character. The blast radius is bounded: the picture can be a few per cent off the sticker, the *bytes* carry a font letter and the head does the laying out. One printed sticker held next to the screen settles it.

### The fixed-coordinate labels and the roll they were written for («Р-3», 24.09.2026)

Two of the four labels are laid out by a search and two are not. `plan_label` measures the big labels against the printer's card and refuses when no size fits; `battery_small_items` and `box_items` carry the coordinates of the plant's own GoLabel templates, written for the 65 × 20 roll, and never read the printer's width at all. Nothing enforced the roll they assume. Point either kind at the 30 × 20 badge machine — one dropdown in «Принтери» → «Що на якому принтері друкується» — and the same bytes go out with the article running off the paper, which is what the owner photographed on 20.09.2026. The small sticker's rows start at x=40 in `D`: 480 usable dots on the roll it was written for, 200 on the badge roll, so thirty characters become twelve.

`assert_items_fit(items, printer, repair)` in `label_render.py` is the guard. It measures every font-`D` item against `printer.width_mm × DOTS_PER_MM` and raises `LabelOverflowError` naming the line, the roll, the machine, how many characters there are and how many fit, followed by both repairs in one sentence — shorten the name on the card, or check which printer the kind points at. The routes map it to 422: `submit_battery_print_job` and `submit_box_print_job` check **before** the queue, because the drain task has nobody to tell, and `_fixed_preview` checks before drawing, because a picture with text running past the canvas reads as a rendering quirk rather than as the ruined roll it is. For the box label one check answers for the whole batch — every run carries the same name and date — so a batch either queues whole or not at all.

**Font `G` is skipped, deliberately.** Its cell is the reconstruction described above; the worker badges the plant prints every morning are `G`, and a guard built on a number nobody measured would start refusing real work. `test_label_render.py` pins that so the exemption is not «fixed» later.

A card's name longer than one line of the 65 mm roll (30 characters from x = 40) goes on two lines since «Ж-1e» (the section below), so on a correctly pointed machine the guard fires only for a name two lines cannot hold — and otherwise it is saying the kind is on the wrong printer.

### A name longer than one line («Ж-1e», 28.10.2026)

Since «Ж-1e» a card's name is any one line of text up to 48 characters (`core/battery_article.NAME_MAX`, `ck_battery_configs_name_shape`), and the owner's rule for the stickers is that the title fits rather than being refused: «PRO-6S3P-21700-EVE50E-01 (стрлк)» is 32 characters, five more than one line of the 58 × 40 roll holds.

**The automatic path is two lines of font `D`.** Two `A` commands in the font every sticker already prints in are the one primitive proven on the floor. (When this was written the only smaller face on offer was a picture, and the picture had drawn on none of the three Godex; since «Ж-1g» a narrower *resident* face is the card's own choice, below.) `label_render.title_lines(text, chars)` decides the split: one line if it fits; otherwise the break at the last space that leaves both halves within a line; otherwise a hard cut at the line width; `None` when even two lines cannot hold it.

- **Spec 58 × 40** (`plan_label`). The one-line search runs first, unchanged, so a title of up to 27 characters produces the same bytes it always did — `tests/test_label_titles.py` pins fifteen jobs by hash, taken from the code at `c236e59f`. Only when that search fails and the title is longer than a line does it split; the second line (`LabelPlan.title_cont`) sits one title step (30 dots at multiplier 1) under the first and costs one row: seven rows fit under a two-line title, eight under one. Past two lines it raises `LabelOverflowError` naming the title («… не вміщається на наклейку 58×40 мм навіть у два рядки …»).
- **Unit QR** (`unit_qr_items`). The article wraps at the room beside or under the symbol; when the second line does not fit the roll's height the article is left off, as before — the serial identifies the pack.
- **Small battery sticker and box label, 65 × 20** (`battery_small_items`, `box_items`). Up to 30 characters the rows keep their literal GoLabel positions. A longer name takes rows at y 8 / 38 and pushes the weight or count to 72 and the date to 106 (without a middle row: 20 / 50 / 100); 61 characters with no space is past two lines and `assert_items_fit` refuses it before the queue.
- **Saved layouts** (`fill_layout`). A title field («Артикул», «Назва») wraps at the room to the right edge of the roll the job prints on; the second line goes one step under the first, and if a field below is in the way the job is refused with «Назва друкується у два рядки, а другому рядку «…» на макеті немає місця …». `validate_layout` no longer refuses a title field by its character count — it measures it at the room the line has and warns, in the editor, when there is no room for a second line under it.

**What the card editor is told** comes from the same builders: `GET /director/batteries/title-fit?name=` (`printer_service.title_fit_report`) lays the name out for each of the four kinds on the roll that kind goes to today, including a saved layout, and answers per label «Характеристики 58×40: 2 рядки, рядків характеристик уміщається 7» or the overflow sentence. A roll change in «Принтери та формати» moves the note without a deploy.

### The card's own setting for its article («Ж-1f», 30.10.2026)

The owner, looking at «(стрлк)» alone on the second line: the article goes on one line, with a custom setting right on the card to shrink it or to carry a few words over to the next line. Two nullable columns on `battery_configs` (`c7e4a1f9d362`) hold it, both NULL being «Автоматично»: **`label_title_break`** (1–7, `ck_battery_configs_label_title_break`) is how many words print on line 1, and **`label_title_font`** (`'B'` or `'C'`, `ck_battery_configs_label_title_font`) a narrower internal face the article prints in on one line. `label_render.fit_title` is the one fit order, used by every builder — spec (`plan_label`), both 65 × 20 stickers, the unit label and saved layouts (`fill_layout`):

1. **The card's setting.** A break at N puts the first N words on line 1 and the rest on line 2; a break at or past the word count reads as automatic (`effective_title`), and a rename resets the break. On spec, small and box a line the roll cannot hold is refused — at the card's SAVE, with the count («Перший рядок 28 символів, на наклейці 58×40 входить 27. Перенесіть артикул після попереднього слова.», `printer_service.title_setting_refusal`), so the refusal never waits for a print. The unit label and a `unit_qr` layout fall back to the automatic order instead: the article there is a courtesy.
2. **Font `D` on one line** — every name the plant printed before keeps its bytes (the hashes in `test_label_titles.py`).
3. **A narrower face on one line**, widest first (`narrower_fonts`: C, then B) — **only while `label_render.AUTO_NARROWER` is on, and it is off** («Ж-1g», below). Off, «Автоматично» prints exactly what it printed before, and `tests/test_label_titles.py` passes untouched.
4. **The «Ж-1e» two-line split in `D`** above, with the amber note on the card («Артикул друкується у два рядки — оберіть, після якого слова переносити, або дрібніший шрифт»).
5. **The refusal.**

The card editor (`TitleSettingField`, under the preview) offers «Автоматично», «Перенести на другий рядок після слова…» with the article's words as chips, and «Дрібніший шрифт, в один рядок», enabled whenever `measured_fonts` is not empty and carrying, once chosen, «На екрані дрібніший шрифт показано з запасом ширини: на папері рядок вийде не довшим.»; the preview request and `title-fit?break=&font=` carry the unsaved setting, and the «Моделі» list marks a card whose big label prints the article on two lines («артикул у 2 рядки», `label_title_lines`).

#### The narrower face by an upper bound («Ж-1g», 17.11.2026)

Until «Ж-1g» step 3 and the card's «Дрібніший шрифт» waited on a measurement of B and C off a ruler label against a photograph. The owner rejected the photo (and the rename) on 17.11. The narrower faces need no reading to be safe:

- The generic GoDEX EZPL manual lists the resident faces by size — A 6, B 8, C 10, D 12 points — and D's cell is known from years of labels: 16 dots. A face smaller than D is narrower than D, so **C is at most 15 dots** a character. B, at 8/12 of D, comes to 10.7; **13** is two dots over it. `EZPL_CELLS["C"] = (15, 24)`, `EZPL_CELLS["B"] = (13, 24)`, listed in `BOUNDED_FONTS`; `MEASURED_FONTS` stays `("D",)`, so the saved-layout editor (which places text by exact position) still offers D alone.
- A line laid out by an upper bound can come off the roll **shorter** than planned, never longer. Fitting needs a bound; only centring and right-alignment need the exact cell, and a title is neither: `_search` sets it flush left with the rows, so the worst case is the block a few millimetres left of centre.
- `font_usable(font)` — a cell, and measured or bounded — is what `effective_title`, `assert_items_fit` (which now guards C and B lines too) and `font_refusal` ask. `font_refusal` keeps one sentence for a letter with no cell: «Шрифт C для артикула не підтримується — оберіть «Автоматично» або перенесення на другий рядок.»

**The card's face is a ladder** (`font_ladder`, `ladder_face`): from the stored letter down — C → C, B; B → B — the first face whose line fits that sticker's room wins, with or without a break, in `fit_title` and in `plan_label`. The editor stores `'C'`. None fits → `setting_overflow` in its present sentence naming the narrowest face tried: «Артикул шрифтом B — 34 символів, на наклейці 58×40 входить 33. Оберіть перенесення на другий рядок.», at the card's save.

| Roll | D | C | B |
|---|---|---|---|
| 58 × 40 (432 dots) | 27 | 28 | 33 |
| 65 × 20 (480 dots from x = 40) | 30 | 32 | 36 |

So the plant's «PRO-6S3P-21700-EVE50E-01 (стрлк)» (32 characters) prints in B on the 58 × 40 stickers (spec and unit label) and in C on the two 65 × 20 ones. Face A (about 1.5 mm tall) is not in the ladder: 34 characters or more on 58 × 40, or 37 or more on 65 × 20, still print on two lines of D. The card editor's note says the face in words when it is not D («Характеристики 58×40: 1 рядок дрібнішим шрифтом, рядків характеристик уміщається 8»), and the journal line says «артикул дрібнішим шрифтом в один рядок».

**Two steps, one constant — and step 2 will not come** («НЛ-1b», 05.12.2026, plan block N5). Step 1 (this build): the card's own choice may use C and B; `AUTO_NARROWER = False` keeps step 3 of the automatic order shut, and `test_label_title_setting.py` pins it there. Step 2 was to be `AUTO_NARROWER = True` after the owner's print. It is withdrawn: the resident faces are proportional, so a narrower letter still lays out by a fixed cell and still runs ragged, and the cure for a long title is now «Малюнок (рівні поля)» with the kind's «Малюнком» on («The drawn sticker», below), which measures every line exactly. The constant stays, off, with its pin. What his print could have shown, kept for the record:

| On the paper | Means | Next |
|---|---|---|
| One line, «(стрлк)» readable, nothing cut | The faces carry cp1251 and the bounds hold | Step 2 |
| «(стрлк)» as other letters or signs | C and B have no Cyrillic under code page 16 | The card back to «Перенести…»; the `Q` road (below) becomes the plan |
| The end of the line cut | A bound is too small (it would contradict the manual) | The bound grows by the characters missing, no ruler |
| No article at all | The head refuses the face letter | As the Cyrillic row |

The «Лінійка шрифтів» test label stays as a look at how each face prints on a roll; nothing waits on it.

### What is left of the bitmap

`ezpl_graphic` and `printers.graphic_invert` still exist, with exactly one caller: `queue_test_print` (and the unit label's `UNIT_QR_RENDER=bitmap`, below). «Тестовий друк» sends **two** labels back to back, one spelled and one drawn, each naming itself in a «Спосіб» row. On a roll too narrow for the card's name and the «Пристрій» row — every 30 × 20 card, the station printers and the people machine — each label carries the card's code and the «Спосіб» row only (`_test_layout`, 03.10.2026: until then every press there was refused with «Текст не вміщається», sixteen times on station-1). One press settles whether these machines render `GW` at all — if they do the drawn label can come back and this section gets shorter; if they do not, the function and the column go together in the next batch. **The people machine answered
on 10.10.2026** (the owner, at the plant): the spelled label printed («people · Спосіб: ТЕКСТ»), the drawn one came off
blank between the two trailers — one printed and three blank in all; `GW` does not draw there, as on the box run of
21.08.2026. The other machines have not been asked. The two labels are concatenated into one job rather than queued twice, because two queue entries can be separated by somebody else's run and two diagnostic labels are only an answer while they come off the roll next to each other.

**The picture is sent as `Q` since «Ж-1g» (17.11.2026).** This repository never had a Godex manual, and the picture went out as `GW…,` — EPL2's «direct graphic write». The generic «GoDEX EZPL User Manual» (manualsdir.com, viewer pages 47, 52 and 75, read 17.11.2026) names the picture command `Qx,y,width,height`: width in bytes, height in dots, the raw rows after the command line (its example: `Q40,10,2,8` and sixteen bytes). `GW` is on none of the pages read. So «`GW` drew on none of the three Godex» (21.08 and 10.10.2026) reads as the wrong command, not as heads that cannot draw. `_graphic_command` now spells `Q{x},{y},{bytes_per_row},{height}` + CR, the raw rows, then CRLF. CR alone before the rows: the manual ends every command with CR, and an LF there could be read as the first data byte; the first byte of a label picture is white margin (of a QR symbol, a dark module), never `0x0A`, so either reading of the firmware prints it. **Still unknown, settled only by paper:** which bit is black (`graphic_invert` on the printer's card answers a black rectangle), and whether (x, y) is the top-left corner — the manual says «left-bottom» of every object, barcodes included. Its callers are the drawn half of «Тестовий друк» and the unit label's bitmap mode; neither is on the floor's path. If the owner presses «Тестовий друк» and the second label is not blank, pictures work on these heads — and a one-line article of 34 to 48 characters can then be a strip drawn at min(room / length, 16) dots a character. That is a design for that day.

**Since «НЛ-1a» (25.11.2026) the picture is a production path:** a printer whose card says «Малюнок (рівні поля)» prints the spec sticker as one `Q` picture drawn by `services/label_draw.py` («The drawn sticker», below). `_graphic_command` and `graphic_invert` are what it sends through.

Running these tests needs Pillow and the DejaVu fonts, which the backend image has and a bare checkout may not: `python -m pytest tests/test_label_render.py` from a container built off `Backend/Dockerfile`.

## Boxes, and the four print routes

`core/boxes.py` is one line of arithmetic in its own module, because it is the line the shop checks against a pallet. `box_runs(100, 9)` is `[BoxRun(9, 11), BoxRun(1, 1)]` — eleven full boxes and one holding a single battery, twelve labels. 99 at 9 gives eleven and no remainder label; 5 at 9 gives one label saying «Кількість: 5». **Boxes are not numbered**: «там нуберация не надо» (owner, 19.08.2026), and numbering would make the labels non-interchangeable — a reprint leaves a hole in the sequence, printing a pallet twice makes two box 3s.

Runs rather than a flat list of twelve, because identical labels ride one bitmap and a copy count.

| Route | What it does |
|---|---|
| `GET /print/batteries` | the battery cards all three forms offer |
| `POST /print/battery` | the small battery sticker: EZPL text, name and weight from the card |
| `POST /print/battery-spec` | the extended label: everything on the battery card, drawn |
| `POST /print/box` | box labels, either from a total (`total_units`) or a plain count (`boxes`) |
| `POST /print/preview` | the PNG of any of the four stickers. Prints nothing, queues nothing |

All four sit behind `PRINT_LABELS`. The rate limits on the new three are deliberately generous: through the router's NAT hairpin the whole building arrives from one address, so a limit tight enough to stop an attacker stops a shift instead, and the permission check is the real gate.

**The big labels are rendered at submit time, not at drain time.** The drain task has no database session — it resolves a printer card and writes to a device — so a label built from a battery's rows cannot be assembled there. The job carries finished bytes under `ezpl`, and `_run_one_job` sends them as they are. Rendering costs real CPU, so it goes through `asyncio.to_thread` (invariant 21).

Two behaviours worth not rediscovering:

- **An empty value drops its line, and unticking a line drops it from one run only.** `include_positions` filters what this batch prints; it never writes to the card. Printing one batch without «Елементи» must not clear a value somebody typed.
- **An empty `date_str` becomes the current month**, `MM.YYYY` in Kyiv time — «Авто, но можно изменить». The date is right almost every time, and retyping it per run is how a wrong month reaches a pallet.

## The small sticker stopped being hardcoded

Until 20.08.2026 the small battery label built its text as `PRO-{тип}-21700-EVE50E-01` from a request field, and picked the weight with a two-branch `if/elif` on `6s3p` / `3s9p`. Every battery the plant added afterwards printed «Вага: --- кг» under a name assembled from a cell format that may not have been its own. The frontend matched: `BATTERY_TYPES = ['6s3p', '3s9p']`, a literal, so those batteries could not be selected at all.

Both now come from `battery_configs`. `POST /print/battery` takes a `battery_id`, and `submit_battery_print_job` reads the name and the weight — at submit time, for the same reason the big labels are drawn there: the drain task has no session.

Three consequences worth knowing:

- **`GET /print/batteries` exists rather than reusing `GET /director/batteries`.** The catalogue route asks for `VIEW_ALL_LOGS`, which is the right the HR manager holds for the attendance calendar. Whoever may print needs this list; whoever may not, does not. The print list also leaves out retired cards — a battery nobody makes is a wrong roll waiting in a dropdown.
- **A card's name reaches the EZPL stream, and a card is edited by a person.** The card editor's schema forbids `\r` and `\n` in a line, but the `name` column predates it, so `label_render.ezpl_field` replaces both with a space before the text is encoded. A newline mid-`AD` command is the difference between one label and a reconfigured printer.
- **The name is encoded cp1251, not ascii.** It used to be an ascii f-string, which would have thrown on a card named «Тягова-48».

An empty weight prints **no weight line at all**. «Вага: --- кг» was what the unknown-type branch used to say, and a card with the field left blank inherited it — three rows, one of them dashes where a number belongs. The owner's answer on 21.08.2026 was «мы вес полностью убираем»: the name and the date are laid out at y=30/85 instead of 20/60/100, so the label is evenly spread rather than top-heavy with a hole under it.

## «Вага: 1,95 кг кг» — the unit was in the data (04.09.2026)

For about a month the plant's small stickers printed the unit twice. The template appends it once, and it was appended once — `battery_configs.weight` held the string `1,95 кг`, typed that way on two cards out of twelve.

Nothing anywhere refused it. The column was free text; `BatteryConfigPayload.weight` was a bare `str | None` with no `pattern`, unlike its `label`/`value` siblings; the service assigned it verbatim; and the field in the panel was labelled «Вага (необов'язково)» — it named the quantity and never the unit, so typing «1,95 кг» was the reasonable thing to do.

The tests over that line were green throughout and always would have been: `assert "Вага: 1,32 кг" in text` is a **substring** check, and `"Вага: 1,32 кг кг"` contains it. They also only ever fed a clean `"1,32"`. `test_label_preview` compares the preview against `battery_small_items` itself, so it proves preview/print parity — which is why the preview faithfully reproduced the defect instead of catching it. Those two assertions are equality now.

What shipped, after the owner asked for a hard limiter and a chooser:

- `weight` is the **number only**, `ck_battery_configs_weight` refusing anything but digits with at most one separator and three decimals. It stays TEXT: nothing does arithmetic on it, and making it `Numeric` would insert a formatter between the card and the head — which is exactly where a printed byte changes without anyone deciding it should.
- the unit is `battery_configs.weight_unit`, an FK to the new `weight_units` dictionary (`RESTRICT` on delete, `CASCADE` on update), seeded «кг»/«г»/«мг» and extensible from inside the battery card.
- `ck_battery_configs_weight_unit` refuses a number with no unit. The sticker would otherwise have to guess, and guessing is what printed «кг кг».
- `battery_small_items(name, weight, date_str, unit)` reads the unit off the card. A `NULL` unit still prints «кг», so a row written before `b9e2f4a71c53` prints exactly what it always printed.
- the payload **refuses** «1,95 кг» rather than stripping it. A server that quietly rewrites what was typed teaches nobody where the unit belongs, and the panel now has a selector for it.

`b9e2f4a71c53` takes the existing values apart — a bare number is given «кг», because «кг» is what the old template printed after it — and prints the name of any card whose weight it could not read, having cleared it. A weight that cannot be read cannot be invented.

## Editing the cards (`services/printer_admin_service.py`)

The table is only half the trade: a row nobody can edit is still a deploy. The other half is the control-panel tab «Принтери та формати», `MANAGE_PRINTERS` (split off `MANAGE_SYSTEM` on 24.09.2026, «Р-16», so a group leader can run the machines without the settings `MANAGE_SYSTEM` opens; every former holder was seeded the new right, and the tablet-password card, which stayed on `MANAGE_SYSTEM`, moved to «Система» with «И-1», 18.10.2026), five routes:

| Route | What it does |
|---|---|
| `GET /admin/printers` | every card plus the label-to-printer assignment |
| `POST /admin/printers` | a new machine, or a second roll size on one that exists |
| `PUT /admin/printers/{code}` | edit one card; an omitted field is left as it was |
| `DELETE /admin/printers/{code}` | remove a machine nothing prints on any more |
| `PUT /admin/label-kinds/{code}` | send one kind of sticker to a different machine |

This is `role_service` again, for a different table and with a different failure mode: a wrong permission bundle produces a 403 somebody complains about, a wrong printer card produces battery labels on the roll of worker stickers. So the guards are about what cannot be undone from the shop floor.

- **`code` is immutable, and the edit form does not render the field.** It is what `label_kinds.printer_code` points at, what `BUILTIN_PRINTERS` falls back to, and what four `printer_for_kind` call sites pass as a literal. Renaming it would be a silent reassignment, so `PrinterUpdatePayload` is `Partial<Omit<PrinterCreatePayload, 'code'>>` and the service takes no `code` at all.
- **A built-in card can be switched off but not deleted.** `printer_for` falls back to the map in the image, so deleting the row would not remove the printer — only make it uneditable.
- **A machine a label kind still points at cannot be deleted**, and the refusal names the kinds rather than counting them — «Спочатку переназначте наклейки на інший принтер: Коробка». The FK is RESTRICT, so this holds against a hand-written DELETE too; what the service adds is a Ukrainian sentence instead of a constraint name.
- **Geometry is bounded** (`LIMITS`): width and height 10–200 mm, gap 0–20, darkness 0–20, speed 1–10. Not opinions about printing — the range in which a typo is still a roll. `^W300` on a 30 mm roll does not fail; it prints one label across ten. The panel clamps the same numbers as you type.
- **Every write refreshes the registry and lands in `AdminActionLog`** with the old value beside the new (`darkness: 12 -> 15`). A roll that suddenly prints 30 mm wide is a question of who changed what, and the answer has to survive the person not remembering.

**«Активний» is honoured where the job is sent, not only where it is assigned.** `is_active` was carried by the registry and consulted nowhere: unticking it changed nothing, which is worse than having no switch — it reads as an assurance nobody is honouring. `_run_one_job` now refuses the job — «Принтер Батареї вимкнений у налаштуваннях.» — before it reaches the device, and `assign_label_kind` refuses to point a sticker at a machine that is off.

**Adding a new label *kind* from the screen is deliberately not offered.** A `label_kinds` row only matters if some code path asks `printer_for_kind(code)` for it, so a user-invented kind would be a dropdown that prints nothing. The owner's «размеры наклеек должны быть добавляемыми» is served by adding a **printer card** with a new roll size, and «выбирать принтер, на который это печатать» by the per-kind dropdown on the same screen.

## When nothing comes out (`probe_printer`, «Тестовий друк»)

On 20.08.2026 the owner reported «печать вообще не работает нигде» — all three machines at once — and no screen in the system could say why. Two failures produce exactly that, and both are invisible from a print form because both end with the panel saying «Готово»:

1. **A card holding `MOCK`.** `MOCK` is not «not configured yet»; it is the switch that makes `send_to_hardware` emulate. The seeding migration (`f5c1e8a3b0d7`) fills `device_fallback` from the container's environment — `device = os.getenv(env_var) or "MOCK"` — so an `alembic upgrade head` run *without* `PRINTER_DEVICE`/`PRINTER_BATTERIES`/`PRINTER_SPEC` sets **every** machine to emulation in one go. That is the only failure mode that hits all three at once, which is why it is the first thing to check.
2. **A device path with no udev rule behind it.** `/dev/godex_spec` was exactly this: the third Godex (S/N `254607F6`) is real, its card is right, and the symlink naming it was never created. The job then dies inside a queue worker whose log nobody is reading at that moment.

`printer_service.probe_printer(usb_serial, device_fallback)` answers the question directly, using the same lookup `_attempt_print` uses so it reports the real destination rather than a second opinion about it. Four states:

| State | Meaning | What the card says |
|---|---|---|
| `serial` | matched by USB serial number | «Знайдено за серійним номером: /dev/usb/lp1» |
| `fallback` | serial not found, configured path exists | «Пристрій: /dev/godex_spec» |
| `missing` | the path does not exist | «Пристрою … немає — не створено правило udev» (red) |
| `mock` | emulation | «Емуляція: наклейка не виходить із принтера» (amber) |

**Since «С-2» (27.09.2026) a run into `mock` is refused**, not emulated, unless the environment says
this is a bench (`PRINT_EMULATION_ALLOWED=true` — the test suite and `docker-compose.e2e.yml` set
it; the plant's deploy never does). A label run, a test print and the drain task itself answer
«Принтер «…» працює в емуляції (MOCK): папір не вийде. Підключіть Godex і вкажіть його в картці.»
The station half is below («Since «С»»).

`GET /admin/printers` runs one probe per machine through `asyncio.to_thread` (invariant 21) and returns it as `probe` on each card. The edit routes do not probe: they answer with the row they just wrote.

**`POST /admin/printers/{code}/test` prints one label and waits for the outcome.** Most jobs are answered the moment they are queued (until «СК-9b» the wall kiosk's were answered over its socket), which is right for a run of stickers and useless for a director asking «is this machine alive» — so the test job carries an `asyncio.Future` the drain task resolves, and the route awaits it (30 s). It goes **through the queue**, not straight to the device: the per-printer worker exists because two runs interleaved on one head produce two half-labels, and a diagnostic that can ruin a roll is not one. The job is addressed by `printer_code` rather than by label kind (`printer_for_job`) — routing a printer test by label kind would test whichever machine that kind points at today, which is the wrong one and silently so.

**The failure message no longer blames the cable for a missing device node.** `_attempt_print` splits `FileNotFoundError` from the rest: a device that does not exist is a server-side udev rule and says so («Це не кабель — потрібне правило udev»), while an `OSError` on a node that does exist really is the cable, the power switch or a jammed head. The old single message sent everyone on the same wasted trip to the machine.

Diagnosing from the server, in order:

```bash
docker compose exec -T db psql -U prometeya -d prometeya \
  -c "SELECT code, usb_serial, device_fallback, is_active FROM printers ORDER BY code;"
ls -l /dev/godex_people /dev/godex_batteries /dev/godex_spec
docker compose exec backend printenv | grep PRINTER_
```

A `MOCK` in that first column is fixed **without a deploy**, on the «Принтери та формати» screen: the «Пристрій» field is the same column.

## Хто друкує за кого (Л-1)

`POST /print/mobile` accepts a `target_worker_code`. Until 12.09.2026 two rules decided who
could name one, and they disagreed. `foreman_service.get_allowed_workers` narrowed the roster
only for the two posts hardcoded in `SENIOR_TRADES` (a map in `foreman_service`, gone since «Л-2a») and never looked at a right;
`printer_service.submit_mobile_print_job` looked at rights first. A senior appointed before Д1
wears the builtin `sub_admin` bundle, which holds `VIEW_ALL_LOGS` — so the roster screen
narrowed him to his own trade while every other screen handed him the whole plant. That is the
«странно» the owner reported.

There is one rule now, `foreman_service.reach_of(user) -> Reach`, and both callers read it.

| reach | when | who that is |
|---|---|---|
| `plant` | `LEAD_EVERYONE` is held («Х-6», 07.10.2026; `VIEW_ALL_LOGS` until then) | every visible person, hidden and not-yet-started included |
| `trade` | the post stands in a trade group with lower posts in it («Л-2a», 07.10.2026) | the posts of its group below its own rank, their trainees, and himself |
| `trade` + rest | `LEAD_OUTSIDE_TRADES` is held («Х-6») — the group leader | «the rest»: every post below her rank outside management and the led groups (`core.post_groups.rest_posts`), the trainees headed nowhere or outside them, and herself — a trade of her own, if her post had one, is added |
| `no_trade` | none of these | nobody but oneself |

`VIEW_ALL_LOGS` widens nobody's reach since «Х-6»: it is a read right again («Огляд», «Люди»).
The group leader holds it for those sections and reaches «the rest» only; the per-person «see
everyone» tick is `LEAD_EVERYONE`. A new post with no senior — an electrician — falls into «the
rest» by itself, and leaves it the day a director creates a senior post in its group.

The gate is two stages and the order matters: the right is checked before any lookup, so a
caller who may print for nobody learns nothing about which payroll numbers exist.

| refusal | when |
|---|---|
| «Друк за іншого працівника: у вас немає права «Друкує етикетки за інших». Попросіть директора додати його вашій посаді.» | `PRINT_FOR_OTHERS` is not held (403) |
| «Друк за іншого працівника: ваша посада не веде жодної ділянки. Ділянку задає група на картці посади (Огляд → Посади): посада веде посади своєї групи нижчого рівня. Попросіть директора вказати групу або додати вашій посаді право «Веде всіх працівників: явка і друк за всіх».» (`NO_TRADE_FOR_OTHERS`) | the right is held and `reach_of` is `no_trade` (403) |
| «Працівника з таким номером не знайдено» | no such payroll number on the floor today (404) |
| «{ПІБ} не з вашої ділянки — етикетки для нього друкує бригадир.» | `trade` reach, target on somebody else's roster (403) |

The `plant` branch has no `on_the_floor_today` filter of its own, deliberately: the control
panel's leaderboard lists hidden and not-yet-started people with a print button on each card,
and a filter here would put a 404 under a button its reader is looking at.

**The sticker series is a suggestion, never a rule.** `core/print_roles.py` maps a post onto
`welder` or `solderer`, and `GET /foreman/workers` carries the answer as `print_role` on every
row; both print screens prefill «Роль» from it on every pick and both leave it editable. A
person's task differs from their post often enough — a solderer sent to the welding bench for a
morning — and a senior cannot change a post himself, so a refusal here would name a cause its
reader has no way to repair. A trainee post inherits the trade its `trainee_next_posts` names
when that is unambiguous; a trainee of two trades, and every post that does neither trade,
answer nothing, and the picker says so rather than starting on a guess.

The wall kiosk read the same answer until «СК-9b» (11.11.2026) retired it, and it was the one
screen where the suggestion decided what was drawn rather than what was preselected («Р-13»,
owner 20.09.2026): `send_auth_success` carried `print_role` on the unlock frame, and the kiosk
opened on the run length with the series set and its counter on `today_prints[series] + 1`.
The unlock frame carries neither since «СК-9b» (`docs/auth.md`, «QR pairing over WebSocket»);
`services/post_roles.print_role_of`, which reads the post's group in one `specializations`
select (a trainee post with next posts costs a second), still answers the foreman's roster.

**The trade is the group on the post's card** («Л-2a», 07.10.2026). A post in a trade group
leads every post of that group whose base bundle stands lower (`core/post_groups.trade_of`),
and its sticker series is that group (`print_roles.print_role_for`). The two server maps that
said it before — `SENIOR_TRADES` and `PRINT_ROLE_BY_POST` — are gone; the client's
`TRADE_GROUPS` reads the roster's `trade_group` first and keeps its lists only for a post with
no group (assemblers, the legacy Ukrainian labels). A post a director creates «як у Старший
зварник» in the welders' group reaches the welders on the next request — no deploy. With the
post cache still empty (a fresh process before its first refresh) the rule answers from
`foreman_service.FROZEN_SENIOR_TRADES`, the 24.09 map kept as data.

**The print list was not the attendance list** («Р-2», owner 20.09.2026: «старший паяльщик
может распечатать только паяльщикам или себе»; since «Х-5», 07.10.2026, the two are the same
list again — see the end of this paragraph). Both used to be `get_allowed_workers`, and that
one carries management for everybody — because somebody has to be able to mark the director's
day, which is an owner decision of 19.08.2026 and stays exactly as it was. Marking a director
present and printing a welder's sticker under his payroll number are not the same act, so the
print side has a rule of its own: `foreman_service.may_print_for(caller, target, reach,
own_posts)` — the whole plant for a `VIEW_ALL_LOGS` holder, the trade and its trainees for a
senior, and the caller himself in both cases. `GET /foreman/workers` flags every row with
`can_print_for` from that same rule and the picker drops the rows flagged false, so the list a
senior is shown and the list the route accepts still cannot come apart. A row with no flag at
all is an older server and is left where it is: an empty picker would be the worse of the two
wrongs. The attendance tab reads no flag and shows the roster whole. **Since «Х-5» (07.10.2026)
management is off the senior's attendance roster too** — the owner: «старший паяльщик видит
только всех пайщиков и все, ни больше, ни меньше» — so the 19.08.2026 arm is gone from
`get_allowed_workers` and the two lists of a senior hold the same people. Management marks its own
day («Моя явка сьогодні»; `d4a8f2c6e917` switched `can_mark_self` on for every live management
wearer), and a `LEAD_EVERYONE` holder — a foreman — still has them on his roster.

**Oneself always, on every screen** («Ч-4», 16.10.2026; the owner, 15.10: «почему старший
сейчас не может распечатать себе наклейку?»). The server never refused it —
`assert_may_print_for` returns at once for one's own code, and `test_print_for_others.py`
pins it — but the «Друк» tab of both panels (`PrintPanel`, mounted in the control panel and
the foreman panel) drew its targets from `GET /foreman/workers`, the attendance roster, which
drops the holder unless «Може відмічати себе» is on. A senior with the switch off had no row of
his own and was sent to the phone. Now the worker form always starts with «Я — {ПІБ}» and his
number, built from the session (`check-session` ships `worker_id`, `full_name` and, since
«Ч-4», `print_role` — his own post's sticker series, prefilled into «Роль» exactly as a
picked row's is). His own row in the roster, when the switch put him there, is left out so he
is not offered twice. Without reach the form shows that row alone — the refusal sentence stays
above it to say why nobody else is listed, and the roster is still never requested. The
attendance roster itself is unchanged, and the phone cabinet (`CabinetPrintTargets`) already
drew the own-labels form for everybody.

**Л-1 carries no migration.** No table, no column, no constraint: there is no harness stage for
it and no `CONSTRAINT_MESSAGES` line, and the stage count stays where К wave 1 left it. Nothing
is missing — do not go looking for it.

## Unit QR label (З-0/З-2)

Every battery carries a label with a QR of its serial — ten digits, nine of a counter and a Luhn check digit (`core/serials.py`) — and every bench from assembly onwards reads it with a wedge scanner. **Printing one does not make a pack** («П-1», 20.09.2026): the label comes off the roll before the holder is filled, and the pack begins when somebody sticks the label on, scans it at the assembly bench, and that bench writes the `assembled` event. Until then the serial stands at `printed`, and welding, soldering and ВТК refuse it by name — «Цей номер ще не зібрано: етикетку надруковано, але на столі збирання її не сканували.» That refusal is the assembly scan doing its job, not a fault of the printer or the roll. The payload is **the bare ten digits** (owner decision): the scanner types exactly what the symbol holds into whatever input has the focus, so a URL or a prefix would be typed into the page too. The check digit is for the other path, a scuffed label typed by hand: one wrong digit is refused instead of landing on another real pack.

No label in the plant has ever carried a QR, and there is no Godex manual in this repository, so how the symbol reaches the head is the one open question of batch З. There are three routes, all built and all chosen without a deploy:

| Route | How it prints | Switched by |
|---|---|---|
| Native | the EZPL `W` command on the `spec` printer (58 × 40), the text as the usual `A` commands | default — `UNIT_QR_RENDER` unset or `native` |
| Bitmap | a `Q` picture (until «Ж-1g» `GW`) of **just the symbol**, drawn by `qrcode` + Pillow and packed by `mono_rows`, the text still `A` commands | `UNIT_QR_RENDER=bitmap` in the backend environment, read at render time — no rebuild, but see [Switching the render mode](#switching-the-render-mode) for what survives a deploy |
| Another roll | `unit_qr` reassigned to the `batteries` printer (65 × 20) or to a station printer on the 30 × 20 badge roll, on «Принтери та формати»; either of the two above, in the compact or tight layout | the label-kind dropdown |

The bitmap route only ships if `GW` prints on that machine at all — the 21.08.2026 blank-label incident above is the reason to doubt it, and on 10.10.2026 the doubt was confirmed on three machines (the verdict below). It sends the symbol and never the serial as a picture, so if `GW` does fail, the human-readable number still comes off the roll.

`W` is spelled in its documented form, `W{x},{y},{mode},{type},{ec},{mask},{mul},{len},{rotate}` CRLF `{data}` CRLF, with data mode `1` (numeric), model `2`, error correction `M`, mask `8` (automatic) and rotation `0` — the constants `QR_MODE`…`QR_ROTATE` in `services/label_render.py`. **Nothing there is measured yet**; it has the same standing as font `G`'s cell. If the printer day shows a wrong parameter, the fix is one constant. Numeric is the default because the payload is always ten ASCII digits and numeric is the one data mode whose framing of them is not in question — *if* `1` means numeric on these machines, which is the documented form and nothing more. That field is the least certain one, so the native diagnostic prints one label per candidate (`1` numeric, `3` binary, `5` mixed, `QR_INPUT_MODES_TRIED`) instead of one: a blank label in one data mode must not become the verdict «native does not work» when another data mode would have printed.

**The layout follows the roll, not the text.** `unit_qr_items(serial, article, date_text, printer)` reads the size off the card the `unit_qr` kind resolves to:

| Layout | Roll | Module | Symbol | What is on the label |
|---|---|---|---|---|
| **full** | 58 × 40 | 1 mm (8 dots) | 21 mm | symbol, serial and date `DD.MM.YYYY` beside it, article across the width underneath |
| **compact** | 65 × 20 | 0.75 mm (6 dots) | 15.8 mm | symbol, serial beside it at double size, nothing else |
| **tight** | 30 × 20 | 0.625 mm (5 dots) | 13.1 mm | the symbol alone, centred |

- **full** wins only when it costs the symbol no module size against compact: the QR is what every later station reads, so text never buys room from it.
- **The human line is the short number** («З-12», 31.10.2026, `unit_serial_line`): the symbol still holds the bare ten digits, and the text beside it prints «№ 2808» for `0000002808` — what a person reads and types. It is laid out in the room ten characters always had (the column is sized by the serial, not by the line), so the module size, the multiplier and the position are byte for byte what the printer days measured (`test_label_titles.py` puts the ten digits back and compares the old hashes). A plain space after «№», which cp1251 carries as `0xB9`; a short form too long for «№ » within ten characters (a body past 99 999 999) drops the sign; the diagnostic label's `0000000000` has no short form and prints whole. A П-9 layout's `serial` text element prints the same line. **Not yet seen on a head:** «№» in internal font D is the code page's promise, like the rest of cp1251 on these machines.
- **compact** exists because twenty millimetres of height holds a symbol or three lines of text, not both.
- **tight** («М-14», 19.09.2026 — the owner chose the badge roll for the unit label) is reached **only when compact is impossible**, so it cannot move a byte on the two bigger rolls. It carries **the symbol and nothing else** («М-16», the same evening: «давай печатать только QR-код; потом, если что, выведем»). Dropping the digits buys the symbol no size: the usable height is 128 dots, and a multiplier-6 symbol is 126 dots of ink plus 24 of quiet zone against 17 of spare — so the quiet zone is kept and the symbol stays 13.1 mm, above the 0.5 mm module floor a handheld wedge scanner reads. **The cost, stated:** a scuffed or torn code carries no digits to type into «Ввести серійний номер вручну», so the serial is then found in the run that made it, not on the pack (see below) — where, since «П-1» (20.09.2026), every serial of the run also carries its own state: not yet scanned, scanned at assembly, or thrown away.

Four modules of quiet zone are kept on every side — on the tight layout that is what caps the symbol, on the other two it is what keeps text off the code. The article line wraps to a second line at the width of the roll actually in use («Ж-1e», `title_lines`), and one that two lines cannot hold is left off rather than run off the edge — the serial is what identifies the pack, the article is a courtesy. A roll too small even for the tight layout at 0.5 mm modules — under about **26.5 × 14.5 mm** — is refused with `plan_label`'s own sentence.

`services/unit_labels.queue_unit_labels` puts one job per serial on the ordinary queue as `{"label_kind": "unit_qr", "ezpl": …}` — rendered at submit time under `asyncio.to_thread`, like the big labels — and the dispatcher routes it by kind. Before anything is queued it refuses a switched-off printer and a missing device node in the sentences `queue_test_print` already uses, because a station PC listens on no websocket and a job failing in the drain task would fail where nobody at the assembly table can see it. A reprint is the same call with one serial; it never mints.

**A label that never reaches a holder** («П-8», 20.09.2026). Paper is spent whether or not a pack gets built, so the number stays and the run that made it keeps its count. A label nobody scanned can be thrown away: the unit moves to `discarded`, every bench refuses it with the day and the name of whoever binned it, and a `MANAGE_PRODUCTION` holder puts it back with one press. What was thrown away can later be erased for good — only by the two rank-6 holders of `erase_labels`, only after it has lain in the bin seven days, and only if no bench ever scanned it: the row goes, a tombstone in `erased_labels` keeps the print facts, and the label's `reprint` rows go with it. That is the one place in the application where a `stage_events` row is deleted, and it is allowed because a reprint is a print fact belonging to the label, not a scan belonging to a bench. Neither act moves «Надруковано» on the panel card — the paper came off the roll; «викинуто» and «стерто» stand beside the total instead.

**The trailer feeds a label, and the unit label no longer carries one** («М-15», 19.09.2026). The envelope ends every job with a near-empty label (`^L AD,1,1,1,1,0,0, E`, above), and one job per serial is the lanes' contract — so a run of five came off the station roll as printed / blank / printed / blank, which the owner measured on the plant that afternoon. That answers the question this paragraph used to leave to the printer day. `ezpl_items` now takes `trailer=True` and the two unit-QR builders — `build_unit_qr_job` and `_build_unit_qr_test_print` — pass `False`; the four older kinds keep theirs, so `people`, `battery_small`, `box` and `battery_spec` are byte-identical on three plant printers and their pinned tests do not move.

The trailer was never documented as load-bearing: `0deaa4a` (12.06.2026) turned a bare `^L E` into the `AD` form with no comment, and the later run that «printed nothing» was the `GW` bitmap bug above, not this. **The bench is the button, not a raw write:** press «Тестовий друк» on the station printer's card, then on `spec`, and count — native is three labels, bitmap is one, and there must be no blank after either. If the last label stops under the head instead of at the tear bar, the remedy is one *eject* job per run (`ezpl_items([], printer, trailer=True)`, queued after the last serial, awaited outside the serial zip so it can never occupy a serial's slot) — one blank per run instead of one per label. If nothing prints at all without the trailer, revert `trailer` to `True` and go to the one-job-of-N design; neither is built until the roll says so.

### Running the diagnostic

`queue_test_print(code, unit_qr_mode="native" | "bitmap")` prints the unit label in that mode on the machine named by `code`, laid out for its roll, carrying the serial `0000000000`, as one job:

- `bitmap` — **one** label, the line «Тест QR: РАСТР»;
- `native` — **three** labels in this order, one per data mode, the lines «Тест QR: ТЕКСТ, режим 1», «…, режим 3», «…, режим 5». The compact layout on the batteries roll carries no article line, so there the order on the roll is what tells them apart.

The sequence starts at 1 and `mint_serial(0)` raises, so that number is never on a real pack: scanned on the floor, it answers «не знайдено» instead of crediting anybody. Nothing is written to the database. Without the parameter the button prints the text/bitmap pair exactly as before.

The route is `POST /api/v1/admin/printers/{code}/test?unit_qr_mode=native` (or `bitmap`), behind the same `MANAGE_PRINTERS` as «Тестовий друк». Since 05.10.2026 («З-0») the panel sends it: beside every «Тестовий друк» — the server-room printer's card on «Принтери», the table printer's row on «Пристрої» and on «Принтери столів» — a list «Що надрукує тест» offers «Звичайний тест — текст і растр» (the default, the pair above), «QR виробу текстом — 3 етикетки» (`native`) and «QR виробу растром — 1 етикетка» (`bitmap`), and the answer names the test that went out. Nobody types a `curl` on the printer day. On a 58 × 40 or 65 × 20 card on «Принтери» the list also offers «Лінійка шрифтів — 1 етикетка» (`?ruler=true`, «Ж-1f»): ONE label, not the spelled + drawn pair — for each of B, C and D at multiplier 1, forty digits from x = 16 and the Ukrainian capitals, each pair led by its letter in D (`printer_service.ruler_items`; on 65 × 20 the Cyrillic row of B is dropped so the rows stay 28 dots apart). The panel describes it as «Одна етикетка: цифри й літери шрифтами B, C і D — як кожен шрифт виглядає на цьому рулоні.» — since «Ж-1g» nothing waits on a photograph of it. It ends with the usual trailer, is refused on any other roll and on the emulation, and is journalled under «Принтери» with who pressed it. On the printer day, in order:

1. `spec`, `native` — three labels. The first one whose symbol is sharp and which a wedge scanner at a station reads as `0000000000` is the verdict: data mode `1` changes nothing; `3` or `5` alone means `QR_MODE` becomes that value (one constant, one commit) and the plant stays native. **Count what comes off the roll**: since «М-15» the unit label carries no trailer, so three labels means three — a fourth, near-blank one now means the machine feeds one of its own, which is the eject question above.
2. `spec`, `bitmap` — only if all three native labels came out blank or wrong: a readable symbol here means `UNIT_QR_RENDER=bitmap` on the server (next section).
3. `batteries`, `native` then `bitmap` — the pre-agreed third option, if the 58 × 40 roll fails both.

Scan each label with the wedge scanner the stations will use, not with a phone: a phone reads almost anything, and the station is the reader that counts.

**Verdict, 10.10.2026 (the owner, at the plant): `spec` (58 × 40) — native, data modes 1, 3 and 5 all printed sharp and each read as `0000000000` by the assembly bench's combo scanner (the station answered «Виріб з номером 0000000000 не знайдено»); `st_1_2`, the assembly table's own Godex through its agent (30 × 20, the tight layout) — the same three, all read; `bitmap` on `spec` — the text lines printed and the symbol's area stayed blank, exactly as on `people` the same hour: `GW` draws on none of the three Godex asked.** So `QR_MODE` stays 1, `UNIT_QR_RENDER` stays unset, no constant changes, the `batteries` option was not needed. The counting: on `spec` the three native labels came off with no blank between them and the bitmap test followed at once; on `st_1_2` the strip was torn right after the third, so whether that machine feeds one of its own is read on the first real run (the eject question above). The bitmap route is dead on this family and stays only as the diagnostic's second half. The verdict is never assumed: no line goes here that a scanner on the floor did not read.

### Switching the render mode

`UNIT_QR_RENDER` is read from `Backend/.env`, and `.github/workflows/deploy.yml` **rewrites that file from scratch on every main push** (the first `echo` uses `>`). So a value typed into it by hand on the server lasts until the next deploy, which puts the plant back on native — the mode the verdict just ruled out — without an error anywhere.

- **The switch that lasts** is a GitHub repository Variable `UNIT_QR_RENDER` (`bitmap`), carried into the env file by a line in `deploy.yml` in the pattern of `CORS_ORIGINS` and `FACTORY_LAN_CIDRS`: `echo "UNIT_QR_RENDER=${{ vars.UNIT_QR_RENDER || 'native' }}" >> ./Backend/.env`. The line is in `deploy.yml`; with the Variable unset the plant stays native.
- **The switch for this afternoon**: add `UNIT_QR_RENDER=bitmap` to `Backend/.env` on the server and run `docker compose up -d backend`. `docker compose restart` does not re-read `env_file`, so a restart alone changes nothing. Set the Variable as well, or the next main push undoes it.

### The table-QR sheet

`services/workplace_qr.render_qr_sheet(workplaces, base_url)` draws one A4 PNG at 300 dpi for `GET /api/v1/production/workplaces/qr-sheet.png`: a QR of `<base_url>/w/<code>` per table, with its Ukrainian name and code under it, laminated and cut on the grey lines. It is a picture for an office printer and has nothing to do with the Godex machines; it lives next to them because it reuses the same `qrcode` matrix and the DejaVu Sans Mono face `label_render` already needs for Cyrillic. The cell size is in the module docstring: 63 × 69 mm for up to twelve tables and smaller grids up to 35, which is what one sheet holds. A shop past that is paged rather than refused («О-3», 19.09.2026): `?page=n` chooses a sheet, `PAGE_SIZE` tables to a page in `display_order`, the answer carries `X-Page-Count`, and a page past the end is a 404 naming how many there are. The renderer itself still refuses more than 35 — a page can never hold them — and the last page, holding fewer, is laid out on the larger grid its own count earns, so the final sheet of a big shop carries the same cards a small shop gets. No text on a card is smaller than 2 mm (`TEXT_MIN_PX`, 24 px): a table name (up to 80 characters) that would need smaller type wraps to a second line, and one that does not fit two lines even at that size is cut with an ellipsis. The code under it, 16 characters at most, always fits, and nothing is drawn past a cell's padding.

### Where the assembly printer stands

At the assembly bench, cabled to the **assembly PC's** USB — not to the server. The owner refused
the server run on 17.09.2026, in capitals: the people who press «Друкувати» stand at the table,
and that cable would have crossed the shop floor to a machine in another room (passive USB dies
past about 5 m, so it would also have needed an active repeater). The server-side line proposed
for `99-godex.rules` is withdrawn with the cable, and the server's `/dev` mount, its cgroup rule
and its three existing udev rules are untouched. The rule that matters now lives on the station
(`scripts/station-agent/99-godex.rules`), and what drives the machine is the print agent below.
The bench side is in `docs/stations.md`.

## The printer on the table's own PC («М»)

`printers.transport` says which end of the cable a machine hangs off: `usb` for the three in the
server room, which the queue writes to through `/dev` as it always has, and `agent` for a printer
on a station PC, which the queue hands to a program running beside it. Everything above this
section describes `usb` and is unchanged by «М» — the same queue, the same drain task per
printer, the same EZPL bytes, the same «no retries, ever». What follows is the second branch, and
only the second branch.

### The station dials out; the server never dials in

The agent (`Backend/station_agent/agent.py`, standard library only) long-polls
`https://svarog.net.ua/api/v1/agent/…`. Three routes, and nothing else exists for it:

| Route | What it does |
|---|---|
| `POST /agent/enroll` | trades a one-time enrolment code for `{agent_id, key}`; the key is answered **once** and never again |
| `POST /agent/poll` | the heartbeat and the fetch in one call — records `last_seen_at` and the printer report, holds up to `POLL_HOLD_SECONDS` (25 s), and answers `{jobs: […]}` the instant a job is queued |
| `POST /agent/jobs/{id}/ack` | `printed` or `failed` with the agent's own text; a job id not issued to **this** agent is a 404 and not a hint |

The old `PRINT_AGENT_URL` box (`services/export_job.py`) was the opposite of every one of those
decisions — the server POSTed the evening workbook *into* an office Windows machine over plain
http with no authentication at all. It was removed by «M2-33» (14.11.2026) and is named here so
that nobody brings it back as the pattern.

**https is checked, not assumed.** The port-80 vhost proxies `/api/` too (`Frontend/nginx.conf`),
so each agent route reads `X-Forwarded-Proto` — nginx stamps that header itself on both vhosts, so
a client cannot forge it through the proxy — and refuses plain http in one sentence naming the
file to fix. An **absent** header passes, which is a developer's own uvicorn and never a station.
The agent refuses a `server` that does not start with `https://` before it sends anything, so
neither a key nor an enrolment code can cross the LAN in the clear even while split DNS is still
missing. Both routes also pass `require_factory_lan`, with the agent's own refusal rather than the
worker-login one: a mini-PC that walks out of the plant cannot print from a café.

**The key** is 32 random bytes, urlsafe-base64; the server stores `sha256(key)` and nothing else.
bcrypt is deliberately not used — it is for a secret a human chose, and this one is 256 bits out
of `secrets`, where a slow hash buys nothing against a preimage nobody can guess. **The enrolment
code** is two groups of four from a 30-symbol alphabet with no look-alikes (about 39 bits), held
in Redis under its own hash for 15 minutes and consumed with `GETDEL` — single use, LAN-only,
https-only, ten attempts per ten minutes per address. Revocation is a column: the next poll
answers 401 and the agent stops. Re-enrolment reuses the same row, so the printer keeps its card
and the `workplaces.printer_id` pointers at it; the history is the «Принтери» journal rows, not
the table.

### One pipeline, one branch

`_attempt_print` is where the two transports part. `usb` goes to `get_printer_port_by_serial` and
`send_to_hardware` byte for byte as before. `agent` goes to
`print_agent_service.dispatch(printer.code, ezpl, title)`, which puts the job on that agent's
in-memory outbox, wakes its `asyncio.Event`, and awaits the ack future for `ACK_TIMEOUT_SECONDS`
(15 s) — above the agent's own 10 s write deadline, so a printer that stops taking bytes is
reported by the agent's own sentence and the server's timeout is left for a cable pulled or a PC
rebooted mid-run. A `failed` ack raises the agent's text; the one text the server owns a sentence
for is a stalled write, because «paper, head cover, pause» is a thing to do at the machine and
`write stalled` is not. Because the drain task is sequential per printer, one outstanding job per
agent is the invariant — the agent never sees two.

**A printer switched off in the panel mid-run** used to resolve a pending job's future with a bare
`True`: the serial was committed as printed and no print was attempted. It now resolves with a
`PrintError` naming the switch, so that serial lands among the owed ones where a person can see
it.

### Presence is a row, not a device node

`probe_printer` is untouched — it is a synchronous two-string function that reads this server's
filesystem in a worker thread, and a machine two hundred metres away is not on it. Presence of an
agent printer is `print_agent_service.probe_agent_printer`, which answers the same
`{state, device}` shape out of the `print_agents` row, so nothing in memory decides it and a
backend restart changes no answer:

| State | Meaning | What the card says |
|---|---|---|
| `agent_pending` | a row in the panel, no agent has enrolled yet | «Очікує реєстрації: агент на ПК столу ще не ввів код» |
| `agent_offline` | revoked, or no poll for `OFFLINE_AFTER_SECONDS` (40 s — one missed hold plus slack) | «ПК столу не на зв'язку — перевірте живлення і мережу ПК» |
| `agent_no_device` | the PC answers and reports no printer | «ПК столу на зв'язку, але не бачить принтер (…)» |
| `agent_mock` | the PC answers and its agent is configured to emulate («С-2») | «Емуляція: ПК столу налаштовано на MOCK» — a run is refused |
| `ok` | the PC answers and names the device it sees | the device the **station** reported, never one this server looked at |

Four callers branch on `printer.transport` **before** their `to_thread(probe_printer, …)` call:
`unit_labels.queue_unit_labels`, `queue_test_print`, `printer_admin_service.list_printers` and the
phone's `/auth/profile/table`. `device_fallback` is never consulted for an `agent` row — the
station's PC chooses the node, and the edit routes refuse to pretend otherwise («Принтер столу
підключений через агент — пристрій обирає ПК столу, не сервер.»). A run is refused on all three
bad states before a single serial is minted, in a sentence that names the cause and the errand:
nothing is queued for later, because a label that prints at 06:00 with nobody there is paper on
the floor.

### The not-ready sentence and its short form («ПГ-1», 26.11.2026)

`print_agent_service.not_ready_detail` is the one sentence for the test print, a label run, the
station screen, the phone's «Стіл» tab and the Telegram alert. The state on the wire stays one of
the closed enum's words — `agent_offline` covers a silent, a never-heard and a revoked PC, because
a new value would fail the parse on every tab that has not reloaded — and
`not_ready_cause` splits it for the words: `silent`, `never`, `revoked`, `pending`, `no_pc`
(the card hangs on no PC: `agent_for_printer` answers None), `no_device`, `mock`.

- The card's label is said once: `printer_words` leaves a label that already begins «Принтер» as
  it is and wraps any other in «Принтер столу «…»» — the a1_1 tablet read the label twice.
- The PC is named by `pc_name` (its site name, else its hostname); a silence carries its date
  when it began on another day (`core.timeutils.kyiv_day_clock`, the helper `station_watch`
  shares: «17:41» today, «24.11 о 17:41» otherwise); a revoked PC says «прибрано з системи
  21.11» and where to return it («Повернути ПК» since «ПГ-2», `docs/stations.md`), never «не на зв'язку».
- Every sentence ends with the repair, and is never cut: the table printer block
  (`production_service.printer_state`) carries an optional `short` — «Принтер: ПК вимкнений з
  {since}», «Принтер: ПК прибрано з системи», «Принтер: немає зв'язку» for a network printer —
  which the station header strip draws whole, while the assembly body draws `detail` whole in
  `PrinterNotReadyNotice` (wrapping, no clamp, no fixed height, a state rather than a toast). The
  print button stays pressable, so the first press after the repair prints. A tab from before
  `short` ignores the field and draws the old line.
- `folded` («Р-27t», 03.12.2026) is the third length in the same payload: the cause and the
  repair on one line («ПК столу вимкнений з 29.11 о 15:36 — увімкніть ПК, друк запрацює за хвилину»),
  `print_agent_service.FOLDED_BY_CAUSE`, one per cause. The station's header strip draws it while
  the confirm card is open on a screen too short for `detail` (`docs/stations.md`), and then neither
  `short` nor `detail` is drawn. It is the server's because a silent PC and a revoked one share a
  state word and not a repair; the browser never parses the long sentence. Optional: without it
  the old pair stays.
- `unreachable_sentence` follows the same rule for a network printer's label.

**When the Telegram alert is sent** («ПГ-7», plan P-189, 10.12.2026; `services/table_printer_alert.py`,
the callers in `docs/stations.md`). Until then a seat and a refused print told at once, and every
morning Telegram got one message per table: a person sits down first and switches the table's PC on
after, and the shift check's list wrote no key per table, so the next seat told the same table again.
Three rules now:

- **The grace.** A seat or a refusal sends nothing itself. It puts the table on a Redis sorted set,
  `tg:table_printer:pending` — member `<workplace_id>:seat` or `<workplace_id>:refusal`, score the
  epoch second it is due, `SEAT_GRACE_SECONDS` (300) later, `ZADD NX`, so a second seat does not
  move the first one's time. The minute pulse's `check_pending` takes what is due: `ZREM` first and
  only the pass that removed the entry goes on; a seat whose table nobody holds any more is dropped
  unsent, a refusal is told whoever holds the table; the printer is read again, so a PC switched on
  inside the five minutes is no message, and the two-hour key per table and cause still holds.
- **The morning.** A seat on a working day (Monday to Saturday) before «Початок зміни» plus ten
  minutes, while the day's shift key does not exist yet, queues nothing — the collected message lists
  every seated or planned table that is still dark. A refusal has no morning rule: a table nobody
  took and nobody planned is in no collected list.
- **The key after the list.** When the shift check wins the day's key and sends its list, it writes
  the two-hour key (`repeat_key`, plain `SET … EX 7200`) for every table it lists, so the seat two
  minutes later at the same dark table is the errand already told.

Redis down queues nothing and sends nothing; the seat and the print answer are never touched.
`check_pending` re-raises after logging and `heartbeat.pulse` catches it, after `check_shift_start`.
The sentences of the messages did not change.

### A run that is awaited, and a run that stops half-way

For an `agent` printer `queue_unit_labels` stops being fire-and-forget: one job per serial with a
`result` future, awaited in order, and the caller learns what came out. Three bounds keep a run
inside nginx's `proxy_read_timeout` (300 s): **fail-fast** — the first failure or timeout aborts
the run, and its still-queued jobs are resolved with the abort instead of paying 15 s each; a
**wall-clock budget** of `RUN_BUDGET_SECONDS` (240 s); and the 200-label cap the route already
had. ~~The mint transaction stays open across the run~~ — since «ДР-1» (26.11.2026) the run is
minted and committed first and printed after, so no transaction and no order-item lock spans the
print; see «A run is numbered labels» below.

A run that stops half-way commits what came out and **owes** the rest. The answer carries
`printed`, `unprinted` and one sentence:

> Надруковано {k} із {n}. {cause} Натисніть «Надрукувати решту», коли принтер відповість.

with the cause the run actually met — the printer stopped answering after label {serial} (the last
one that **did** come out, which is where a person finds their place in the stack), the printer is
not taking data, or the run took longer than four minutes. «Надрукувати решту» is **one route**
(`POST …/runs/{id}/finish`, on the phone and on the wall), not k reprints: it re-dispatches the
owed serials and writes **no** `stage_event` — since «ДР-1» as the SAME run, its owed labels
sent again (a run written before «ДР-1», with no labels of its own, still re-dispatches as a run of
its own and shrinks the original row's `unprinted`). k reprints would have written k false «reprint» rows into that person's own scan
list for labels that never came out once. The per-row «Передрукувати» stays the real reprint, for
a label that came out and got damaged — and both reprint entry points now resolve the printer from
the **asking** table, so a scuffed label reprinted at welding comes off the machine the person is
standing at. Since «ДР-6» (28.11.2026) those rows are the table's own labels read from the server
(`GET /production/table-labels`), not the page's memory of its last run: the paper by run, the
scanned ones folded, a search by number across the plant — `docs/stations.md` «Передрукувати»
reads the server».

Zero acks used to roll the whole run back; since «ДР-1» they close it, which erases its units the
bin's way — the same end for the caller, sequence numbers burnt — unless a label may have paper
(below).

### Two orphans, written down rather than papered over

- **The ack that never arrives.** The label is on the roll, the network dies before the ack. Before
  «ДР-1» the transaction rolled back and the serial on that paper was in no table. Since «ДР-1» the
  run is committed before it prints: that label is `unconfirmed`, its unit is kept through a close,
  and the table answers whether it came out whole.
- **A backend restart mid-run.** The outboxes are in memory and die with the process, and the
  request with it. Before «ДР-1» nothing was committed; since, the start-up stops the run
  («Сервер перезапустився під час друку») and the label in hand is `unconfirmed` (D9 below).
- **A blocking write used to hang forever, and no longer does (М-13, 18.09.2026).** A Godex out of
  paper, head open or paused does not refuse a write: it stops consuming it. `send_to_hardware`
  opened the node in blocking mode, so the worker thread waited on that write for the life of the
  process, holding the printer's `_drain_printer` task and every job queued behind it; the repair
  was a backend restart and the tablet showed a spinner throughout. Both sides now write the same
  way — `O_WRONLY | O_NONBLOCK`, a `select()` before each 512-byte chunk, and a ten-second
  deadline — and `printer_service.WRITE_DEADLINE_SECONDS` is the same number, under the same name,
  as the agent's, pinned by a test that compares them. On the deadline the node is closed, the next
  job opens a fresh one, and the person reads «Принтер «{назва}» не приймає дані: перевірте папір,
  кришку головки і паузу на принтері.» — word for word what the agent path produces for its own
  stall, so one fault reads as one cause whichever transport carried it. No retry, by the rule that
  governs every other failure here: a machine that does not answer is a fact for a person.

A late ack for a job whose id has already timed out is dropped, so a label that comes out late
duplicates a serial the run reported as owed — the physical outcome of any reprint: one of the two
is discarded. Printed paper is never re-sent by the server.

### The test print is З-0's diagnostic on the machine that matters

`queue_test_print` branches on `transport` the same way, so «Тестовий друк» and the
`?unit_qr_mode=native|bitmap` parameter above run **on the station's own Godex through its
agent**. That is where З-0's verdict has to be taken: the render question is per machine (the
21.08.2026 blank-label incident looked like one printer until 10.10.2026, when `GW` came off blank on `people`, `spec` and the station's Godex alike — it is the family), and the machine that will print
every unit label at the assembly bench is this one.

### What is recorded

`label_runs` holds one row per run (and, since «ДР-1», `label_run_items` one row per label of a
unit run — below): the table, the printer code, the label kind,
the person who asked (NULL for a kiosk with nobody bound), `requested`, `printed` (NULL for a
`usb` run — the server's own machines never ack, and a number nobody measured is not written),
`unprinted` (NULL once the run is complete) and `source` (`station`, `phone` or `panel`). It
answers «who printed 300 labels at 03:00», which nothing could answer before: `create_print_log`
is only ever called from the staff-badge path. `PrintLog` is untouched and still means what it
meant.

### A run is numbered labels («ДР-1», 26.11.2026)

24.11.2026: five runs, seventeen labels, every one acked by the table's PC and written «printed» —
one label on the table. The ack means «the bytes reached `/dev/usb/lpN`», not paper; and the run
was one row with two numbers, printed inside the mint's open transaction, so nothing said which
label was where when it stopped and the order item stayed locked for the whole run. P-166 (the
plan) decides the cure; «ДР-1» is its server half, `services/label_run.py`. Unit runs only
(`unit_qr`): every other sticker keeps its path.

**Minted first, printed after (D2).** `create_units` holds the order check under the item lock, the
serials, the units, the run and one `label_run_items` row per label in one short transaction and
commits; then the run prints. A second table on the same order waits milliseconds, not the first
table's whole run — it is refused with the number at once if the first run took the last labels.

**The states.** A label (`label_run_items.state`, position 1…n): `queued` → `sent` (the one in the
printer's hands, written before it is awaited) → `printed`; or `failed` (the transport refused it —
no paper for certain: no PC, no printer on it, a card switched off), `unconfirmed` (it was in the
printer when the fault, the timeout or the restart came — maybe paper), back to `queued` (the run
was aborted before it was sent), `dropped` (the run was closed without it). Each state is
committed the moment it changes, through `unit_labels.RUN_OBSERVER` — `queue_unit_labels` keeps
its signature. `confirmed_by` on a printed label: `ack` until «ДР-3» (the completed write or the
agent's ack is all this wave knows), `person` (answered at the table), `scan` (scanned at a later
step: it provably exists); `printer` arrives with «ДР-3». The run (`label_runs.state`): `printing`
→ `done`, or `stopped` (a fault, «Зупинити друк», a restart — `stop_detail` says which) → the
table decides → `printing` again or `closed`. `confirm_mode` is `ack` on an agent run and NULL on
the server's own printers, which are never awaited (their labels stay `sent`, the run `done`).
`printed` and `unprinted` on the run are kept in step for the readers written before.

**One run per printer (D8).** Inside the mint, under an advisory lock on the printer's code, a
printer already `printing` another table's run refuses this one: «На цьому принтері зараз друкує
стіл «…»: 37 із 100» (`printer_busy`) — no queueing behind it. The same table is not refused; its
screens print in turn as they always did.

**Stop, continue, close (D6).** `POST /runs/{id}/stop` aborts the labels behind the one in hand
(the queue's own run abort) and the run settles `stopped`. `POST /runs/{id}/continue` sends the
SAME run's owed labels again — no second run row; a label that is `unconfirmed` is answered first
(`uncertain_printed`: true = printed by the person, false = owed), otherwise 409
`run_answer_first` «Спершу скажіть, чи вийшла цілою наклейка № …». `POST /runs/{id}/close` decides
the rest is not printed: the `queued` and `failed` labels become `dropped`, and their units are
binned and deleted by the bin's own delete («П-8», `label_run.delete_binned_units`, shared with
`erase_labels`), so the order's «made» and the stack on the table agree. **A label that may have
paper is never erased by the system** — an `unconfirmed` label keeps its unit through a close. No
`erased_labels` tombstone is written for a dropped label: a tombstone counts in «надруковано» as
spent paper, and a dropped label never was. The old `…/finish` is «continue» for a numbered run:
the same run, the label in hand reprinted without asking — the old screen never asked.

**A restart (D9).** At boot (`main.py`, before the print worker starts) every run still `printing`
belonged to a process that is gone: it becomes `stopped` with «Сервер перезапустився під час
друку», its `sent` label `unconfirmed`.

**The night.** `label_run.close_undecided` at 23:40 (`job_guard` «Закриття зупинених запусків
друку») closes every stopped run nobody decided, the way «Не друкувати решту» does, and sends one
Telegram message to `MANAGE_PRODUCTION` (kind `label_runs_closed`) with a line per run: the table,
when, printed k of n, how many numbers were erased, how many labels stay uncertain.

**The reads (D3).** `GET /runs/{id}?workplace_code=` (the wall) and `GET /my-table/runs/{id}` (the
phone): the run with its counts (`printed`, `left`, `owed`), `in_hand`, `uncertain`, `stop_detail`
and the labels in order. `GET /table-run?workplace_code=` and `GET /my-table/run`: the table's
unfinished run (`printing` or `stopped`) or `null`, so a reload or a second screen shows the same
card. On the phone the rights are the people at that table (the binding).

**The opt-in: `follow`.** ДР-1 deploys before the run card (ДР-2), so the screens built before it
must see nothing change. `POST /units` and `POST /my-table/units` without `follow` wait for the run
and answer today's shape (`printed`, `unprinted`, `detail` — a run that printed nothing and has no
uncertain label is still the 503 «Жодної етикетки не надруковано»; with an uncertain one the run
stays `stopped` and the answer is the partial one). With **`"follow": true`** in the body the
printer is asked before a serial is minted, a table with an unfinished run is refused
(`run_undecided`), and the answer comes at once — the mint's fields plus `run` (the read above,
`state = 'printing'`); the run prints in a background task with its own session and nothing the
answer depends on. `continue` always prints in the background; the card follows by `GET /runs/{id}`.

**A reprint** (`…/units/{serial}/reprint`) writes its `reprint` event only when its label is counted
(`printed` contains it, or the server's own printer, which is never awaited); a reprint that printed
nothing used to land in the person's scan list as a label printed twice.

### The run card («ДР-2», 27.11.2026)

The client half of D3/D6: the assembly station (`AssemblyStation`) and the phone's «Мій стіл»
(`TableTab`) send `follow: true` and follow the run they get back on one card,
`features/stations/LabelRunCard.tsx`, through `useLabelRun` (the transport differs: `…/runs/{id}`
with the table's code on the wall, `/my-table/runs/{id}` on the phone). The words of a run —
a label's state, the counts, what the buttons name — live in `features/production/labelRun.ts`,
shared with the panel.

- **A «Друкується».** The counter «k із n», a bar, «Зараз друкується № …», «Зупинити друк» and the
  last five labels. The card asks `GET /runs/{id}` every second while the run is `printing` and stops
  asking when it is not; a stop answer that still says `printing` keeps the polling until it turns.
- **B «Зупинився».** `stop_detail` in the server's words, then the one question «Наклейка № … вийшла
  цілою?» — «Так, ціла» / «Ні». **The answer is kept on the card, not sent**: the server has no
  answer route, it travels as `uncertain_printed` with «Продовжити друк: ще N» (the same run id) or
  «Не друкувати решту (N)». So the card says «її буде зараховано», not «зараховано» — nothing is
  written until the press. N is the owed labels plus the uncertain one unless the answer is «так»;
  N = 0 after «так» reads «Завершити запуск». «Продовжити» pressed before an answer shows the
  server's `run_answer_first` sentence. **A scan of the uncertain label is the answer «так»**: the
  station's `onScan` hands the serial to the card before anything else reads it.
- **B2, the wider question.** On the server's own printers (`confirm_mode` NULL) nothing says which
  label was in hand, so the card asks «Яка наклейка вийшла останньою цілою? Відскануйте її або
  виберіть у списку.» The list offers the last uncertain label (= true) and the one before it
  (= false); both buttons wait for a pick. **The limit:** the server's answer is all-or-nothing for
  the uncertain label, so an older pick («the one three back») is not offered — that is «Вийшли
  не всі» (below), once the run is decided.
- **C.** «Надруковано k із n» (`ack`/`printer`) or «Надіслано на принтер k із n» (NULL); a closed run
  says how many numbers were erased and how many labels stay uncertain. Under every card whose mode
  is not `printer`: «Цей принтер не повідомляє про папір — перелічіть наклейки на столі.»

**One run at a time at a table.** On mount the station reads `GET /table-run` (30 s) and the phone
`GET /my-table/run`: an unfinished run is the card again after a reload or on a second screen, and
while it is open the orders, the battery pick, «Передрукувати» and the print button are hidden — a
stopped run is decided before another starts (the server refuses with `run_undecided` too). A refused
stop, continue or close shows `error.message` in a `role="alert"` line and the card stays as it was
(invariant 29). `printer_busy` is shown in the server's words on the print form. An answer without
`run` (a server before «ДР-1») falls back to the old batch pane.

**The panel: «Друк → Запуски друку»** (`LabelRunsTab`, `manage_production`). `GET /label-runs`
(`label_run.runs_of_day`): today's runs plus any still printing or stopped, the stopped ones first,
at most 200 — the table, the printer, the battery, the order, «k із n» and the state. A run opens
in place by `GET /label-runs/{id}` with its cause, its counts and every label; its presses are
«ДР-4»'s (below).

Not in this wave: «ready before the next», agent 1.2 and the printer's own status commands («ДР-3»);
the swap («ДР-5»).

### «Вийшли не всі»: a label or a range of a run, again («ДР-4», 10.12.2026)

P-166 D7. A run said «100 із 100» and the table counts 97: the person picks what is missing and it
prints again — as a **run of its own**, tied to the run it reprints from (`label_runs.parent_run_id`,
written since «ДР-1»; no migration). `label_run.reprint_chosen`, called by `production_service`
(`reprint_label_run`, `panel_reprint_label_run`).

**What may be picked** (`_label_fates`, the run's view once it is not printing: `pickable`, `scanned`,
`scanned_at`, `reprinted` per label, `parent_run_id` on the run). A label whose unit is still at
`printed` and whose item is `printed`; `sent` once the run is over (the server's own printers never
say more); `unconfirmed` once the run is `done` or `closed` (a stopped run asks its own question).
**Never** a scanned label (its unit left `printed` — the pack exists; shown «відскановано о HH:MM —
наклейка є»), a label the run still owes (`queued`, `failed`: «Продовжити друк» prints those), a
dropped one, or a binned or erased unit.

**The range is a range of one run.** `first` and `last` are two labels of that run (the same label
twice = one label); every pickable label between their positions prints, in the run's order. A
number outside the run: 409 `reprint_not_in_run` «Наклейки № … немає в цьому запуску — виберіть
номери з його списку.» Nothing pickable in it: 409 `reprint_nothing`. A run still printing: 409
«Запуск ще друкується — …». A **stopped** run may be picked from: its printed labels reprint, its owed
ones stay its own, and «Продовжити друк» on the parent then continues from the right serial.

**One run at a time, still.** The reprint prints on the printer of the run's **own** table — from the
panel too — under the same printer lock (D8). A table with a run `printing` refuses
(`table_printing`); a table with another undecided run refuses with `run_undecided`; the parent
itself may stay stopped beside its reprint. The answer is the new run (`printing`), printed in the
background like «Продовжити»; the card follows it, and `GET /table-run` returns the newest open run,
so once the reprint is done a stopped parent is the card again.

**The `reprint` event only for a counted label.** A reprint run writes one `stage='reprint'` event per
label at the moment it is counted: the item turns `printed` (the agent's ack included — the same rule
the single «Передрукувати» has kept since «ДР-1», so the two never disagree), a person's «Так, ціла»,
or the server's own printer's `sent` once the run settles. A label that failed, stayed uncertain or
was never sent writes nothing. The event names the person credited at the table (the panel's: nobody).
**Closing a reprint run erases nothing** (`_close_reprint`): its labels' units are the parent's; what
it never sent becomes `dropped` in the reprint run only.

**«Передрукувати» (ДР-6) is unchanged.** Its reads (`_paper_of`, the minted map, the search) take
`parent_run_id IS NULL`: a label stays under the run that minted it, listed once.

**Routes.** `POST /runs/{id}/reprint` (the wall: `workplace_code`, `first`, `last`), `POST
/my-table/runs/{id}/reprint` (the phone), and on the panel (`manage_production`) `POST
/label-runs/{id}/reprint`, `…/continue`, `…/close` — the panel's continue and close act on the run's
own table through the same service the table uses.

**The screens.** The picker (`ReprintPicker`, `useReprintPick`; picture R-D): «Торкніться наклейки —
вибрано одну; торкніться другої — вибрано всі між ними», the range line «З № … по № … — N наклейок»,
the rows with what became of each, «Ще N нижче», «Відсканувати останню цілу» (the next scan sets the
range from the label after it to the run's last pickable one) and «Надрукувати вибрані ще раз». The
station opens it from the C card's «Вийшли не всі» (R-C-ack) and from a run's head in «Передрукувати»;
the open picker takes the work area and its head's «Вийшли не всі» closes it. The phone picks by
touch only — its camera is not the card's scanner. The panel (R-P): «Продовжити друк: ще N» / «Не
друкувати решту (N)» on a stopped run and «Вийшли не всі» on any run with a pickable label. The panel
asks no question about an uncertain label and never guesses its answer (since 10.12.2026): the office
cannot see the paper, so «Продовжити» prints only the labels that never reached the printer (the count
on the button says so) and leaves the uncertain one `unconfirmed` — `prepare_continue(...,
leave_uncertain=True)`; with nothing else owed the run is whole, and `_settle` no longer stops a run
for a label left so. That label stays in the table's «Передрукувати» marked «Невідомо, чи вийшла»
(the run head's `uncertain`), and the person at the table reprints it with the row's one press. The
mark goes with that press the moment the new label is counted (`settle_uncertain_by_reprint`, called
by `reprint_unit`): the row turns `printed` by `person`, the run's `printed` follows and the serial
leaves its `unprinted`; a reprint that printed nothing leaves the mark. An
older page's `uncertain_printed` is ignored. «Не друкувати решту» keeps its number.

### Since «С»: the PC is the row, the job names its printer, and MOCK refuses

Batch «С» (designed 27.09.2026, «С-2») turns the agent's row from «one printer's agent» into the
PC itself. `printers.agent_id` points at the PC (RESTRICT), so one PC carries any number of
cards and a PC is enrolled before a printer is ever plugged into it. The outbox, the wake-up and
the issued ids are keyed by the PC, and **a job carries `serial`** — the card's `usb_serial` —
so an agent 1.1 finds the node by the printer's own serial, and two Godex on one PC are two cards
and one poll. An empty serial is a card made before «С», and the agent then writes to its
configured device as 1.0 did. A serial no node on the PC carries is not guessed at: the agent
opens nothing and acks `printer not attached` (`NOT_ATTACHED_ERROR`, «С-1»), and `dispatch` turns
it into the second sentence this server owns beside the stall — «Принтер столу «…» не підключено
до ПК — перевірте кабель USB і живлення принтера.» The serial also outranks a configured `MOCK`,
so the 26.09 table prints on paper the moment its Godex is attached. `bootstrap.sh` no longer
dies without a Godex: it installs, enrols and reports, and the udev rule is written only when a
printer is already plugged in (`scripts/station-agent/install.md`).

**The printer that finds itself (П-11).** Agent 1.1 reports every USB device and display on its
PC with each poll (`services/device_inventory.py`, table `station_devices`). A Godex attached to
no card is a `printer_appeared` message to `MANAGE_PRINTERS` holders, and «Прикріпити»
(`POST /admin/devices/{id}/attach {workplace_id, roll}`) makes it the table's printer in one
press: the card `st_<n>` (the smallest free number — the code no longer names a table, because a
printer moves with its PC and the table is `workplaces.printer_id`), the serial nobody typed,
the roll's geometry, and the table's pointer. A table whose card is a station card that no Godex
holds yet — the plant's `st_1_2`, made before any printer and printing into MOCK since — has that
card taken over instead of refused: same code, the serial written in. «Додати принтер столу»
becomes «Додати ПК» (`POST /admin/devices/agents`): the row and a code, no printer, no roll.

**Presence reads the printer's own row.** For a card a 1.1 agent has reported attached,
`agent_state(agent, device_present)` answers `serial` or `agent_no_device` from that row's
`present` — the configured device and its MOCK no longer matter, because the job names the
printer by serial. Without such a row (a 1.0 agent, or a card not yet attached) the one-printer
report decides as before, and a configured `MOCK` is its own state, **`agent_mock`**, refused like
the server's `mock` with «Принтер столу «…» працює в емуляції (MOCK): папір не вийде. Підключіть
Godex до ПК столу і прикріпіть його: Принтери → Принтери столів.» `agent_and_state` gives the
three readiness callers (the test print, a label run, the phone's «Стіл» tab) the PC and the
state in one call.

**Lost is a message once.** An attached printer absent for `DEVICE_LOST_CONFIRM_SECONDS` (30 s)
is `printer_lost` to `MANAGE_PRINTERS` holders, once per disappearance; a USB re-enumeration that
comes back within a poll says nothing. `docs/stations.md` «Every device on the site («С»)» has the
scanners, the monitors and the silent PC.

## The printer on the network («Т-3»)

A table whose screen is a tablet has no PC to hang a USB Godex on, and Android's web view has
no WebUSB, so its printer is on the network and this server writes to it directly: transport
`tcp`, the card's `address`, port 9100 (`printer_service.TCP_PORT`). The plant's USB printers
are untouched — the three in the server room on `usb` («people» 30 × 20, which also prints the
badge; «batteries» 65 × 20; «spec» 58 × 40) and any Godex on a table's PC on `agent`; new printers for tablet tables are ordered with Ethernet (the G500
UES), plugged into the network, and their address is fixed on the router by a DHCP
reservation — the printer prints its MAC and IP on its self-test page.

- **The card.** «Принтери» → «Додати мережевий принтер»: a name, the address, the roll. The
  code is `st_<n>` (the smallest free n — a printer is not named after a table). The address
  must be an IPv4 on the plant's own floor — inside a private, non-loopback
  `FACTORY_LAN_CIDRS` range, not its network or broadcast address; anything else is refused
  with «Адреса принтера має бути IPv4-адресою в мережі заводу (…)», and an address another
  card holds with «Адресу … уже має принтер «…»». A network card has no USB serial and no
  device; its address is edited on the card.
- **The table.** A network printer belongs to a table, not to a PC: «Столи» → the table → the
  printer, the same pointer (`workplaces.printer_id`) an agent printer uses.
- **A pair of benches, one printer («Ф-6», 03.10.2026).** Assembly is the only stage that
  prints at a bench, so the hall's printers stand there: one G500 UES on a shelf between a pair
  of assembly benches, both tables pointed at the one card. `workplaces.printer_id` carries no
  unique, and the printer's lock takes the two tables' runs one after the other
  (`test_two_assembly_tables_share_one_network_printer`). Fourteen assembly benches → seven
  printers; the server room keeps its three.
- **One run.** The USB path's order over a connection: under the printer's lock, ask the state
  (`^XSET,IMMEDIATE,1` then `~S,CHECK`), refuse on «paper or cover» with the sentence that
  ends in «Друк» ще раз, then the run in one write, the connection closed after the drain.
  Nothing answering on the port is refused before a byte is sent: «Принтер «…» (адреса) не
  відповідає на порту 9100 — перевірте кабель Ethernet і живлення принтера.»
- **«Тестовий друк»** asks the state over the wire at the press, so the person reads at once
  whether the address on the card is a printer at all.
- **The poller.** Every twenty seconds the state is asked of every network card too; three
  sweeps in a row with nothing answering (`TCP_LOST_AFTER_CHECKS`) turn the card to «не
  відповідає» and send `printer_lost` once to the holders of `MANAGE_PRINTERS`; an answer
  resets the count. The count lives in memory: a restart forgets it, and the next three
  sweeps say again what is true. The card and the table tab read the count — they never open
  a connection of their own.
- **Before a unit run** the assembly page asks over the wire too, before a serial is minted:
  a run to a silent or a cover-open network printer is refused at the table.

Not built yet, and said so: `printer_appeared` is not sent for a network printer (its card
is typed, and shows its state within twenty seconds); `^XGET,CONFIG` is not read back into
the card; and the status command is the EZPL manual's for the UES models, not yet read off a
machine on this network — a wrong guess there can only read `unknown`, which refuses
nothing. The first network card's «Тестовий друк» is the check.

## The badge sticker («Т-1»)

A badge is the `badge` label kind (`core/printer_registry.BADGE_KIND`) on the
machine that prints the people sticker — the 30 × 20 roll. The migration points
the kind at whatever `people` points at (`docs/database.md`).

- **The layout** (`label_render.badge_items`): the QR centred, the name
  centred under it in font D, the block centred on the label with the full
  quiet zone above the symbol and below the name. The module is the largest
  that fits, never below the 0.5 mm floor a wedge scanner reads
  (`QR_MIN_MUL`); on 30 × 20 that is a 10.5 mm version-1 symbol (twenty-five
  digits fit version 1 at error correction M). A name too long for the line is
  shortened to the surname and initials, then cut (`badge_name`). A roll too
  small for the symbol is refused before anything prints: «Наклейка занадто
  мала для бейджа. Перевірте розміри в картці принтера.»
- **Digits, numeric mode.** The QR is the same numeric mode as the unit label
  (`UNIT_QR_RENDER` decides native or bitmap for both), so the printer verdict
  of «З-0» covers the badge, and a Ukrainian keyboard layout cannot mangle what
  the scanner types.
- **Nothing but the name.** No payroll number, no post: the sticker is a key,
  and what identifies the account is the code, which is never printed in
  words.
- **Printed, then written.** The issue waits for the sticker to leave the queue
  (`print_and_wait`); a printer that refuses or fails leaves no badge row, so
  no code exists that nobody holds. The run is journalled as «Бейдж: {ПІБ}» in
  the print log, without the code.

## Badges on an A4 sheet («Т-8», 31.10.2026)

The director refused laminated cards (owner, 26.10.2026); the badge stays on
paper and, beside the 30 × 20 sticker, can come out of the office printer as
small cards on A4 — one person, a picked list or everybody. The issue and its
gates are `docs/auth.md`, «The badge»; this is the paper.

- **The layout is an Avery L7160 sheet** (`people/badgeSheetLayout.ts`): 3 × 7
  cards of 63,5 × 38,1 mm, 21 a page, so self-adhesive sheets print without
  scissors; on plain paper each card carries a 0,1 mm line to cut along. The
  page margins are L7160's own — 15,15 mm top and bottom, 7,21 mm at the sides,
  2,54 mm between columns — not a round 10 mm: with 10 mm the three columns are
  half a millimetre wider than the paper allows and every card lands off its
  label. One person is one card top-left with the rest of the page empty; 22
  people are two pages.
- **A card**: the QR of the 25 digits (numeric mode, error correction M,
  `qrcode.react` as the tablet uses it) at 26 mm with a two-module margin, so
  the symbol is 21,8 mm and a module about 1 mm; beside it the plant mark
  «Прометея», the surname and initials (`badgeName`, the sticker's own
  shortening) and the post. Unlike the sticker the card carries the post — the
  office hands out a sheet of thirty and has to tell them apart — and still
  nothing that names the account: no payroll number, and the code never in
  words.
- **Black on white whatever the theme**: the sheet takes the paper tokens of
  the personnel board's print block in `index.css` (`.badge-print`), because a
  QR on a dark card does not scan.
- **Printed by the browser** (`window.print()`, once when the sheet arrives and
  again from «Надрукувати ще раз»): only the sheet is under `body` for the
  print dialog; the panel and the dialog are taken out of the layout. The
  screen warns «Коди на цьому аркуші дійсні — не залишайте роздруківку без
  нагляду», and the server cannot know whether the paper came out — a sheet
  that never printed is issued again, which revokes the codes nobody holds.

## Label layouts («П-9»)

The owner, 19.09.2026: the fields of a sticker switched on and dragged into
place with the mouse, printed exactly as shown, every change kept with a way
back. Three kinds take part — the unit label (`unit_qr`) and both battery
stickers (`battery_small`, `box`), the owner's pick of 10.10.2026. The worker
sticker, the badge and the big spec label keep the code's layout: the first is
the plant's most-printed label with a legacy right-aligned counter, the second
is a security shape («nothing else that names the account»), the third is a
size search over rows, not a set of fields.

- **A template of fields, never literal strings.** A saved layout
  (`label_layouts.items`, `docs/database.md`) is a list of `{kind, field, x,
  y, …}`; `field` names what fills the element, because the serial changes on
  every pack. `services/label_layouts.fill_layout` turns the template and one
  job's values into the same `TextItem` / `QrItem` list the builders return,
  and `ezpl_items` / `render_items` take that list — the bytes and the picture
  stay one description.
- **The fields and their widest values.** `unit_qr`: the QR (exactly one,
  required), the serial (10), the date (`DD.MM.YYYY`, 10), the article (one
  line of up to 27; a longer one takes a second line under it, and one with
  no room for the second is left off, as the builder leaves it off).
  `battery_small`: the name (as the article: two lines when it is longer
  than the room to the right edge), the weight («Вага:
  {number} {unit}», measured at 27: four whole digits, three decimals, a
  twelve-character unit; dropped when the card has none), the date («Дата
  виробництва: MM.YYYY», 25). `box`: the name, «Кількість: {n}» (16, `n` ≤
  10 000), the date. On every kind up to two free lines the person types (≤ 40
  characters, one line, through `ezpl_field` like every other string).
- **Keyed by kind and roll**, not by printer: one layout serves every machine
  holding that roll. `core/label_layout_registry.py` caches the printing
  version per key, loaded at startup and refreshed after every save, with the
  printer registry's floor — a failed read keeps the last good map.
- **Nothing saved, nothing changed.** `items_for` falls back to the builder
  whenever no version prints for the kind on that roll, so every pinned byte of
  `build_unit_qr_job`, `generate_battery_ezpl_command`, `submit_box_print_job`,
  the З-0 diagnostic and the preview stays where it was. The fit check before
  the queue (`assert_items_fit`) runs on whichever list prints.

**The rules of the roll** (`validate_layout`, run by the preview and again by
the save; the first failure is one sentence):

- every field measured at its widest value inside the printable area (2 mm on
  every side) — «Рядок «Дата» (до 10 символів) не вміщається на рулоні …
  Посуньте його ліворуч або зменшіть розмір.»; a title field («Артикул»,
  «Назва») is measured at the room its line has, not at 27 — a longer name is a
  second line, not a refusal («Ж-1e») — and the editor warns when no second
  line fits under it: ««Назва»: до N символів — 1 рядок. Довша назва
  друкується у два рядки, а під цим полем другому рядку місця немає …»;
- the QR's ink inside the printable area, and no text inside its quiet zone
  (four modules) — «Рядок «Серійний номер» заходить у тиху зону QR-коду —
  відсуньте його на 4 мм від коду.»; when the roll leaves no side of the
  symbol for the line even at the smallest size, the sentence adds «На рулоні
  30 × 20 поруч із QR-кодом місця немає — приберіть поле або оберіть ширший
  рулон.»;
- no two lines overlapping at their widest;
- a quiet zone that runs past the label's edge is a **warning**, not a
  refusal: «До краю наклейки менше ніж 4 модулі тихої зони — сканер може
  читати гірше». The code's own compact unit label on 65 × 20 does exactly
  that at module 6, and a refusal would refuse it;
- font D only while `G` is unmeasured («Розмір шрифту G ще не виміряно —
  оберіть D»); the caliper on a worker sticker lifts it (`MEASURED_FONTS`).

**The routes** (`/api/v1/admin/label-layouts…`, all `MANAGE_PRINTERS`): the
list (one row per kind and roll the plant prints it on, the unit label's rolls
including every table printer's), the editor's start (the fields, the roll's
rules, the code's layout as a template, the versions), the preview (`{png,
warnings}` of the draft with sample values — the longest article the card
allows, `TEST_UNIT_SERIAL`; `RateLimit("label_layout_preview", 600, 600)`), the
save (the next version, journalled under «Принтери»; a save over an older
version than the newest is a 409 `stale_version` naming who saved the newer
one), the restore (a copy as the newest; version 0 — «Як у коді» — switches the
printing version off and the builders print again) and a test print of the
unsaved draft on a machine holding that roll, in each kind's own envelope
(`RateLimit("label_layout_test", 20, 600)`).

### A roll no card holds yet («П-9b»)

The owner, 10.10.2026: a layout made ahead — sizes typed or taken from a
machine already on the floor — so that a printer connected later finds it
there. Nothing new was needed underneath, only a door to it:

- **The layouts are keyed by roll, never by card**, so a roll nobody holds is
  storable as it is. The editor's start answers for any roll 10–300 mm: with no
  card holding it, `_roll_printer` hands the builders a stand-in record
  («Рулон w × h», MOCK) — the builders read only `width_mm` / `height_mm` off a
  card — and `printers` comes back `[]`, which is what disables «Надрукувати
  пробну» with its reason.
- **A roll the kind cannot be laid out on at all is a 422**, never a 500 and
  never an empty editor: `code_layout` turns the builder's `LabelOverflowError`
  into a `ValidationError` in the builder's own sentence — the unit label on
  20 × 10, «Наклейка занадто мала для друку. Перевірте розміри в картці
  принтера.».
- **The list's `rolls`** (beside `data` in `GET /admin/label-layouts`,
  `plant_rolls`) is every distinct roll across every card the plant has — not
  only the cards a kind prints on — each with the machines holding it, sorted
  by size. It is what «Додати макет для іншого рулону» offers, so «like the
  batteries roll» is picked rather than typed.
- **Opening writes nothing.** A card-less roll is listed only while it has
  versions, so a roll opened and abandoned leaves no row; a saved one stays
  listed with «Зараз жоден принтер не тримає цей рулон», and «Як у коді» there
  switches it off while the row lives on its versions.
- **When a card takes the roll, nothing moves**: printing resolves the layout
  by the card's roll at job time (`active_layout`), so the first label prints
  the saved layout. The printer card's save (`create_printer`,
  `update_printer`) carries `layouts_on_roll` — one query,
  `label_layout_admin.layouts_on_roll` — and the panel names them in the
  save's toast (on an edit only when the roll moved, and only the kinds the
  card prints): «Для рулону 58 × 40 уже є збережений макет: Етикетка виробу, версія
  2 — друкуватиметься він.». The network printer's own form
  (`create_network_printer`) does not say it yet.

## The bench Godex on the laptop («НЛ-0», 18.11.2026)

The owner will not walk to a plant printer to judge a sticker: «у меня тут возле меня стоит лишний принтер GoDEX». `scripts/godex_bench.py` prints on a Godex plugged into the Windows laptop.

- **No driver, no queue, no admin.** Windows binds its own `usbprint` to any USB printer and publishes a device path (`GUID_DEVINTERFACE_USBPRINT`) a program may open and write to. The path carries the USB serial; `list` shows it.
- **The plant's builders, so the plant's bytes.** `sticker small|box|spec|unit|people|badge|ruler` calls the functions the print routes call, with the extras each route passes. It takes the plant's card for that sticker and `--roll WxHxG` for the roll really loaded. Saved layouts (`label_layouts`) are not consulted; the plant had none on 18.11.2026.
- **A plant machine is refused** unless `--serial` names it: its roll is production stock. Several Godex at once are refused too.
- **The preview** needs DejaVu Sans Mono, which Windows lacks, so on the laptop only the job is written. For the picture run the same command in `prometheya-backend:latest` with `--dry-run`.
- **`sticker <kind> --picture`** («НЛ-1a» for spec, «НЛ-1b» for every kind but the ruler) builds the drawn sticker instead of the spelled one, from the same content builders the plant uses (`label_draw.*_content`). The font ships in the repository, so it previews on the laptop too («Drawn at N px» names the size the ladder chose), and the send says how long it took. Only `people` needs a database URL (its code line comes from `printer_service`). A sticker that cannot be drawn is refused with the engine's sentence: the plant prints that one by the printer's font. The ruler shows the printer's own faces and has no picture.
- **`proofs --out DIR`** never prints. Every kind is drawn at its floor roll (people and badge 30 × 20, small and box 65 × 20, spec and unit 58 × 40) with four samples — short, long, capitals and digits, Ukrainian with «Щ», «Ї» and an apostrophe — as `<kind>-<roll>-<n>.png`, numbered above the sticker. Then twenty unit labels with unique serials (`mint_serial`) go to `DIR/unit_jobs/` as picture and text jobs with both byte totals: on 05.12.2026, 372 840 bytes drawn against 3 880 as text (≈ 18,6 KB against ≈ 194 B a label). The bench print of those twenty is the speed check before anybody turns «Малюнком» on for the unit label (N6), and it is the owner's.

Not yet proved on a head: the first real print is the check of the USB path.

## The drawn sticker («НЛ-1a», 25.11.2026)

The Godex resident fonts are proportional, and `label_render` lays every sticker out by a fixed character cell. On the bench that showed as uneven side margins, a ragged value column and an article running into the right edge (НЛ-1). The owner took proof 2 of a sticker drawn by the server on 19.11.2026 («Пробу 2 берем»; plan block P-160). `services/label_draw.py` draws it; the printer only burns the picture.

**The look is bench proof 2 of 18.11.2026**, the paper the owner took: the title in the bold cut, the column gutter 0,5 of the type size the sticker took (`GUTTER_SHARE`), measured ink to ink — from the right edge of the widest caption's ink to the left edge of the values' ink, never from advance widths, which put 3–6 dots of side bearing into it, the line gap 0,5 (`GAP_SHARE`), 1,4 gaps after the title (`TITLE_GAP`). One narrow width on every line: the title in PT Sans Narrow Bold, the rows in PT Sans Narrow Regular, both at one size per sticker — the largest step of 64, 56, 48, 40, 36, 32, 30, 28, 26, 24, 22, 20, 18 px at which everything fits. Captions and values stand in two columns, every value starting at one x. At least 16 dots (2 mm) of white on every side, and the block centred both ways: across by its ink, down from the cap top of the first line to the baseline of the last. Ink is measured from the 1-bit mask FreeType gives (`getmask2`), not from `getbbox`, which was up to 3 dots off at 64 px. The title follows the card's setting: a break on the card gives two lines; «Дрібніший шрифт» keeps one line down to 18 px; automatic keeps one line down to 22 px, and below that tries every break at a space after the article and keeps the larger size. The article — the title up to its first space — is one unbreakable token: it never breaks at a hyphen or anywhere else; the whole sticker steps down the ladder until it stands on one line, what follows it may wrap at a space, and a card whose article does not fit a line at 18 px prints by the text path (N3; the spec sticker is refused instead) (correction round of 05.12.2026: proofs box-2 and small-2 had broken «PRO-6S3P-…» at a hyphen). Nothing is ever cut. A sticker that cannot fit at 18 px is refused with «Не вміщується рядок «…»: скоротіть його або оберіть більшу наклейку», naming the line, and nothing is printed. When the card asked for its article on one line and that line is what does not fit, the choice on the card is never silently overridden by a split. The refusal names the repair instead: «Артикул «…» не вміщується в один рядок: у картці виробу в «Артикул на наклейці» оберіть «Автоматично» або перенесення на другий рядок — або оберіть більшу наклейку». The plant's long card on a 30 × 20 roll is refused by design: nothing goes below 18 px. A QR, when a sticker has one, stands left of the text on whole dots with four modules of white round it.

**The font.** PT Sans Narrow Regular and Bold (ParaType, SIL OFL 1.1), `Backend/assets/label_fonts/PT_Sans-Narrow-Web-Regular.ttf` and `…-Bold.ttf` with one `OFL.txt` beside them, taken from `google/fonts` (`ofl/ptsansnarrow`). `FONT_SHA256` and `BOLD_FONT_SHA256` pin them and `tests/test_label_draw.py` reads the files, so every build draws the same dots. Liberation Sans Narrow 1.07.5 was the first choice (Arial Narrow's metric twin, every Cyrillic glyph present), and it failed the 1-bit check: at 20 and 22 px FreeType drew stems of one and two dots side by side on one line. Both PT cuts pass it at every size of the ladder (the straight stems of «ПШЦ», 28 per size, one width each: Bold 8 dots at 64 px down to 2 at 18, Regular 5 down to 1). `*.ttf` is `binary` in `.gitattributes`.

**The bytes.** Today's envelope (`ezpl_setup`) with one `Q` picture in it and the sticker kind's own trailer (`picture_job`). Polarity follows the card's `graphic_invert`, exactly as `_graphic_command` does. Identical copies are one picture and `^P{n}`; a `^P1` goes before the trailer, so the trailer feeds one blank and not n. **That last point is reasoned from the manual, not yet seen on paper.** A sticker is drawn once per content and roll (`lru_cache`), and drawing runs in `asyncio.to_thread`.

**The switch.** `printers.print_mode`: `text` (every card on the day of the deploy) or `picture` (schema: `docs/database.md`, `e5b8c2d7f413`). On «Принтери та формати» the card's «Вид наклейок» offers «Шрифт принтера» and «Малюнок (рівні поля)», with the hint «Малюнком друкуються лише ті наклейки, для яких це ввімкнено нижче»: since «НЛ-1b» the printer's mode alone draws nothing but the kinds switched on (below). Choosing «Малюнок» on a card that is not yet on it shows what to look at (even margins on every side, sharp letters, nothing cut off, «Інвертувати малюнок» for a solid black sticker), with «Тестовий друк малюнком» beside it. The same test is in «Що надрукує тест» as «Наклейка малюнком — 1 етикетка» (`?picture=true`, `_build_picture_test_print`). It prints one sticker naming the method, the roll and the device, and drops rows the roll has no room for. A request for two tests at once is refused with «Оберіть один тест: лінійку шрифтів, QR або малюнок».

**The preview.** For a `picture` printer the PNG is the very picture sent to the head, and the answer carries `X-Label-Exact: 1`. For a `text` printer it is drawn from the same placed strings in DejaVu Sans Mono and carries `0`. `LabelPreview` then writes «Перегляд приблизний: у шрифті принтера літери мають різну ширину» under it.

**Rollback** is the switch: set the card back to «Шрифт принтера». The next sticker is spelled as before, with no deploy. The migration's down only drops the column.

## Every sticker on the drawing engine, one switch per kind («НЛ-1b», 05.12.2026)

The other five kinds — the person's sticker, the badge, the small battery sticker, the box label and the unit label — are drawn by the same engine, each behind its own switch (plan block P-160, amendment N1–N7).

**The rule, in one function** (`printer_service.drawn_kind(kind, printer)`): a kind is drawn when its printer is on «Малюнок (рівні поля)», **and** its switch `label_kinds.drawn` is on, **and** no saved «П-9» layout is active for it on that roll. Every print route asks it — the person's run, the small battery run, the box runs, the unit label at a station, the badge, the spec sticker — and so do the preview (`X-Label-Exact`) and the name-fit line. The switch is a column (`f2c7a9d4e851`, `docs/database.md`), true on the deploy day only for `battery_spec`, so the spec sticker keeps printing as it did under «НЛ-1a» and nothing else changes until somebody turns a kind on. `core.printer_registry.kind_drawn` reads it from the cached map.

**The panel.** Beside each kind's printer Select on «Що на якому принтері друкується»: a switch «Малюнком» and «Надрукувати пробну малюнком». The switch is inactive with its reason while that printer is on «Шрифт принтера» («Спершу перемкніть принтер на «Малюнок (рівні поля)».») or while a saved layout is active («Діє збережений макет — він друкується шрифтом принтера.»). The server refuses the same two with 422 (`printer_admin_service.set_label_kind_drawn`); turning a kind **off** is never refused, it is the rollback. A change is journalled «Наклейки «…» на «…» тепер друкуються малюнком» (or «шрифтом принтера»). `PUT /api/v1/admin/label-kinds/{code}/drawn` sits on `MANAGE_PRINTERS` with the kind's assignment beside it. The test press is `POST /admin/printers/{code}/test?picture=true&kind=…` (`_build_kind_picture_test_print`): one sample of that kind, drawn, whatever its switch says — the paper to look at before turning it on.

**What each kind says** (`label_draw.*_content`): exactly the fields its text builder prints. The small sticker: the name, «Вага» when the card has one, «Дата виробництва». The box: the name, «Кількість», «Дата виробництва». The person's sticker: the code line in bold, the counter under it — one `^L … E` picture per label, since the counter differs (`pictures_job`). The unit label in the tier the roll gives the text builder (`unit_qr_tier`): the code alone, the code with «№ 2808», or the code with «№ 2808» in bold and the date beside it and the article under it in the regular cut. The badge: the code and the same short name. A QR sits on whole dots with four modules of white round it, measured from the sticker's edge; on 65 × 20 the compact unit label is drawn at module 5 where the text path uses 6, because 6 leaves less than four modules to the edge. Every QR is read back in the tests.

**Never cut, never a stopped table (N3).** A drawn kind that cannot fit even at 18 px is not refused: that card prints by the text path (`drawn_or_none` logs it), and the panel's fit line says «Приблизно: …» with the «НЛ-3a» sentence. A station's run of unit labels never stops on typography. The spec sticker alone keeps its 422 refusal from «НЛ-1a».

**A saved layout wins (N4).** A kind with an active «П-9» layout on its roll prints that layout, in the printer's font, whatever the switch says; the panel shows why the switch is inactive.

**The bytes.** The envelope each kind always had: the small run keeps `^I8` (`SMALL_EXTRA`), the unit label and the badge have no trailer, the others keep `EZPL_TRAILER`. A drawn sticker on 58 × 40 is ≈ 18,6 KB against ≈ 194 B of text; twenty unit labels are 372 840 bytes against 3 880 (`godex_bench.py proofs`). Whether that is fast enough at a station is measured on the bench before the unit label's first switch (N6).

**The day of the deploy** changes no byte: every switch but the spec sticker's is off, and `tests/test_label_kind_drawn.py` compares the jobs of every kind with the text builders' and pins one golden picture job per kind.

## Will the name fit? The estimate on every print («НЛ-3a», «НЛ-3b», 28.11.2026)

On «Шрифт принтера» the layout fits the article by the font cell (`label_render`), and the Godex sets it in a resident face whose letters are not one width. A name of capitals can then run off the edge and nothing refuses it. The plant cut «PRO-3S4P-21700-EVE50PL-01» on 58 × 40 this way. Plan P-176 D2/D3 answers it with a warning, not a refusal: **the button still prints**.

**The estimate** (`label_render.estimated_text_dots`) adds up measured advances of face D in dots at ×1. Face C is ×15/16 of that, B ×13/16, and any other face counts its cell width. Then +5 %, rounded up. `title_may_overflow` asks it of the title items only, at each item's own size, against the printable width and the roll edge. The long article measures 478 dots against 432 printable on 58 × 40 and warns. «PRO-3S6P-21700-50S-01» measures 386 and does not. A drawn sticker («Малюнок (рівні поля)») is measured exactly by the server and is never estimated.

**The rows matter.** The spec sticker sets its name as large as the cell allows when the card has no characteristic rows (×4 on 58 × 40), and at that size even a short name may warn. With rows the name stays at ×2 or less. So every estimate of the spec sticker is made with the card's rows (`printer_service.card_rows`).

**One sentence, made once** (`label_render.fit_warning_sentence(printer)`): it names the roll and the cure, «Малюнок (рівні поля)» on «Принтери та формати». It arrives as an optional field wherever a battery-name sticker print is offered:

- the station's confirm card: `fit_warning` per card in `GET /production/batteries?table=` and per item in the station's orders, for the table's own printer;
- the phone's «Стіл» tab: the same batteries read for the seated table;
- the panel's print forms (foreman's and control panel's): `fit_warnings` per sticker (spec, small, box) in the print batteries read.

On screen it is `FitWarning` (`features/production`), right above the print button: a triangle, the word «Увага» and the sentence. The yellow edge only repeats them.

**The card's lines («НЛ-3b»).** Under the article on the battery card there is one line per sticker (`title-fit` with `?battery=`, `printer_service.name_fit_line`): one line or two, the estimate marked «Приблизно» with the triangle, or the engine's own refusal.

**«Назви, що не влазять: N»** stands under each printer card on «Принтери та формати» (`GET /admin/printers/name-fit`, `printer_admin_service.name_fit_by_printer`). It asks every active card's name of every kind the printer prints, and the unit label on every table printer. Each name links to its card (`/panel/catalog/batteries?card=<id>`). There is no line at zero. The read is bounded: one select of the cards, one of their rows, and the layout runs in `asyncio.to_thread`. `scripts/name_fit_report.py` prints the same answer, card names only, and writes nothing.

**The line names its cure («НЛ-4», plan P-182 F2, 06.12.2026).** Beside `data` the read carries `cure`, per printer (`printer_admin_service.name_fit_report`, `_overflow_names`): `draw` when a name kind that a card overflows prints by the printer's font (`drawn_kind` is false) and no saved layout holds it, `layout` when a saved «П-9» layout holds every such kind, nothing when the overflowing kinds are already drawn. The line then reads «Назви, що не влазять: {n} — цей формат друкується шрифтом принтера.» with «Друкувати малюнком» beside the fold, or «Назви, що не влазять: {n} — діє збережений макет, він друкується шрифтом принтера.» with no press; with no cure it is the bare count. The press is `POST /api/v1/admin/printers/{code}/draw-names` on `MANAGE_PRINTERS` (`printer_admin_service.draw_names`): ONE request and ONE commit set the printer to «Малюнок» and turn on «Малюнком» for every name kind on it that prints by the font and is free of a layout, journalled as the two panel changes it stands for («Змінив принтер «…» (code): print_mode: … -> picture» and «Наклейки «…» на «…» тепер друкуються малюнком»). It is refused with 422 and the reason — «Діє збережений макет — він друкується шрифтом принтера.» when layouts hold every such kind, «На цьому принтері немає наклейок із назвою, які друкуються шрифтом принтера.» when there is none — and the refusal is said under the press in the server's words (invariant 29). The `unit_qr` switch is plant-wide, so a press on one table printer draws the unit label on every table printer that is on «Малюнок». The text path stays: turning a kind's «Малюнком» off is the rollback, as before.

**A new printer is born drawing its names («НЛ-4», plan P-182 F1).** `create_printer` assigns no kinds, so the birth happens at the first assignment: when a name kind (`battery_spec`, `unit_qr`, `battery_small`, `box`) moves onto a USB card that carries no kind yet and no workplace owns (`_born_carrying_names` in `assign_label_kind`), the same commit puts the card on «Малюнок» and that kind's «Малюнком» on, journalled with the assignment. A table printer — an `agent` or `tcp` card, or one a workplace owns — is born on the printer's font, as before; so is a card whose first sticker is `people` or `badge`. A saved layout for that kind on that roll leaves the switch off (the card still goes to «Малюнок»; the layout prints by the font).

**The kind's «Малюнком» is plant-wide, and stays so (confirmed 07.12.2026).** `draw-names` and the birth above turn on the KIND's switch, not a printer's: a sticker kind has one look on the whole plant («НЛ-1b» — the proportion belongs to the sticker, not to the machine), so the press on one card also turns that kind to a picture on every other card already on «Малюнок». A per-printer override of the kind was considered and not built: one label would then have two looks.

## How many labels a run offers first («ДР-7», 28.11.2026)

A run by order used to open with the order's remainder held to 200, so an order with 11 774 left offered 200 labels at once. Plan P-176 D5 adds one plant-wide number, `production_settings.label_run_default_quantity`: 1–200, default 10 (schema: `docs/database.md`, `c5e1a7d93f42`). It is edited on «Принтери та формати» under «Скільки етикеток пропонувати спочатку». Whoever opens the page reads it; only `MANAGE_SYSTEM` saves it, and the change is journaled. A number out of range is refused with «Кількість етикеток спочатку — від 1 до 200.». The card then keeps the stored number and shows that sentence under the field (invariant 29).

The number rides inside the station's orders read (`label_run_default_quantity`), so the card needs no request of its own. The confirm card opens with `runSubject.defaultQuantity`: min(setting, what the order still needs), at least 1. So 11 774 left offers 10, 4 left offers 4, and a setting of 50 offers 50. Until the number arrives the field shows 10, never 200. A run without an order still opens with 1. The 200 ceiling per run is unchanged: more can always be typed, up to 200. The phone's «Стіл» tab has no run by order, so its field stays at 1.
