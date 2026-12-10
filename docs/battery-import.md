# Reading a catalogue spreadsheet onto the battery cards

The plant has kept its battery catalogue in Excel for years, and it is still the document a
director edits when a new article is agreed. «Ж-3» does not replace that habit — it reads the
book. A director opens **Панель керування → Батареї → Імпорт**, chooses an `.xlsx`, reads a table
saying what each row would do, and only then presses «Застосувати».

Governs `Backend/services/battery_import.py`, the route
`POST /api/v1/director/batteries/import` in `api/routers/director.py`,
`Frontend/src/features/control-panel/sections/batteries/ImportPanel.tsx`, and the three bench-fact
columns migration `d5c9b3e7a142` added to `battery_configs`.

## The four rules

Each is a decision that can be argued with, not an implementation detail.

1. **An empty cell never erases anything.** The card PUT is a full replace — an omitted field
   there means «clear it» — and a spreadsheet is the opposite kind of document: a column left
   blank on row 40 means the person filling it in had nothing to add, not that the stored value is
   wrong. An update overlays the cells the file actually names onto the card as it stands.
2. **The merged card is validated by the card's own payload model.** `BatteryConfigPayload`, the
   one the editing modal posts, is handed to the importer by the route (`_validate_merged_card`).
   That is what stops this module drifting away from what the card accepts — and what turns a
   weight arriving without a unit into one row's error instead of an `IntegrityError` at COMMIT
   that would take every other row in the file with it.
3. **The importer never invents a directory row.** A cell code the catalogue names and
   `battery_cells` does not is reported in `unresolved_cells`, and the card is created with its
   constructor unfilled. Creating the cell would mean inventing its chemistry, capacity and
   manufacturer out of an article string, and every one of those is a number somebody would later
   read off a card believing a person had put it there.
4. **A bad row does not stop the file.** One weight typed «1,95 кг брутто» in a book of two
   thousand articles must not cost the other 1,999 their import. Error rows are listed and
   skipped; everything else is written in one transaction.

## Two calls, one file

`?dry_run=true` (the default, on the server as well as in the panel) plans the file and writes
nothing. `?dry_run=false` does it. The panel will not offer «Застосувати» until it holds a
preview, and the confirmation asks for the word «ЗАСТОСУВАТИ» to be typed, because one call can
create hundreds of cards and there is no undo for it.

The apply **plans the file again from the bytes** rather than replaying the report the browser
sends back. Between the two calls somebody may have created one of these cards by hand, and a
create replayed blindly against it is a unique violation that costs the whole file its import.

Applying the same file twice is therefore all `skip` the second time. That is the property to
check first when something looks wrong.

## The shape of the book

Measured against «Справочник аккумуляторов "ПРОМЕТЕЯ"», sheet «Ассортимент», on 08.09.2026. Three
properties of it break a naive reader, and each is handled:

- **The header is two rows.** A descriptive line sits above a short one, and «Емкость (mA)»,
  «Токоотдача», «Напруга» and «Datasheet» are named only in the upper row with the cell below them
  blank. Each column's header is the header row's cell, or — when that cell is empty — the cell
  directly above it.
- **Column A is empty.** Nothing is in it and nothing ever was.
- **Values carry their units and a decimal comma.** «7,5 см», «10см», «12AWG», «1,95 кг». One
  column spells one unit three ways.

The sheet is the **first one whose first ten rows hold a cell naming the article column**; a
delivery with a cover sheet in front of the data is read correctly. Inside those ten rows the
**last** matching row is the header, so a book that writes «Артикул» in both header rows does not
read its own short header as an article.

A header is normalised before it is matched: lowercased, `ё` folded onto `е`, **anything in
brackets removed with the brackets** («Емкость (mA)» and «Ємність (мАг)» are one key), the
remaining punctuation dropped, runs of whitespace collapsed. Russian and Ukrainian are **not**
transliterated into one another — both spellings are listed in `ALIASES` — because a
transliteration table good enough to fold «Провод» onto «Провід» would also fold words that must
stay apart.

## What lands on a card, and what does not

Written: `display_name`, `modification`, `options` (several «Опція N» columns joined with «; »),
`geometry`, `cell_layout`, `video_url`, `norm`, `norm_weld`, `weight` / `weight_gross` /
`weight_box` with `weight_unit`, `units_per_box`, `is_active`, and the three bench facts
`wire_length_mm`, `balancer_length_mm`, `weld_strip`.

**Read and never written**, because each is a fact about the CELL that `battery_cells` already
holds, and copying it onto the card would create a second place for the same number to be wrong
in: `configuration`, `chemistry`, `cell`, `capacity_mah`, `current_a`, `cells_count`. The importer
compares them and warns — see below.

**Recognised, deliberately not written, and reported with the reason**: the connector, the
balancer model and the wire gauge. Those are bill-of-material lines (`battery_specs`), and a flat
sheet that names a part without a quantity cannot write one. «Спецификация» is the article again.
The importer writes no `battery_specs` line at all, so «Ж-4e» changed nothing here: since
`d6a2f8c4b519` a line is keyed by the card's id alone and is written by the card's
«Комплектуючі» or the warehouse's `/specs` — `docs/database.md` «One key for a bill of material».
The report shows these in `ignored_columns` so that «my connector column did nothing» is answered
on the screen instead of in a support conversation.

Anything else lands in `unknown_columns`, which is never an error.

**The two norms are dated rows** («КЯ-18», 31.10.2026). `norm` and `norm_weld` are written
through `battery_norms.set_norm` — a row of `battery_norms` from Kyiv today under the importer's
name, and the column beside it as today's cache — and only when the file's number differs from the
card's (a new card: each norm the row carries). A norm the file repeats unchanged writes nothing,
so re-importing the same book adds no history. The comparison reads the columns: the norm in
force today. A file cannot back-date a norm; a past date is the card's «Діє з» field.
`docs/database.md` «A battery's norms, dated».

### The three bench facts (`d5c9b3e7a142`)

`wire_length_mm`, `balancer_length_mm` (both `CHECK (… IS NULL OR … > 0)`) and `weld_strip`
(String(120), inside `ck_battery_configs_text_no_newlines` — it can reach an EZPL field). Nothing
in the schema derives any of them and a director cannot read them off anything the card already
holds, which is why these three and no others got columns.

**Stored in millimetres, shown in centimetres.** The sheet writes «15 см», «7,5 см» and «10см» in
one column, so a text column would hand that disagreement to every reader downstream and a float
would invite arithmetic on a figure measured with a tape. Millimetres make 7,5 см exactly 75 and
leave nothing to round. `cardDraft.ts` (`cmToMm` / `mmToCm`) is the only place on the frontend
where the two units meet; the card's field takes **one decimal place and no more**, because a
tenth of a centimetre is exactly one millimetre.

A bare number in the file is read as **centimetres**. Every length in the plant's catalogue that
carries a unit carries «см», and a lead 15 mm long does not leave the case; refusing a unitless
number would refuse the column the day somebody formats it as a number in Excel.

## The cross-checks

Warnings, never errors, and never a value the card ends up holding. A disagreement means one of
the two is wrong, and the importer is not the thing that decides which.

| the sheet says | compared against | note |
|---|---|---|
| «Конфигурация» | `{S}S{P}P` of the article | |
| «Элементы» | `{form factor}-{cell code}` of the article | |
| «Кол-во элементов» | S × P | |
| «Химия» | the directory cell's `chemistry` | |
| «Емкость (mA)» | `battery_cells.capacity_mah` × P | 15000 = 5000 × 3 on every row of the reference book |
| «Токоотдача» | `battery_cells.max_discharge_ma` × P ÷ 1000 | **the directory is in milliamps and the sheet is in amps** — 135 А beside a 45 А cell at 3P |

Comparison is within half a percent: the workbook rounds (a 4 850 mA·h cell at 3P is written
«14500», not «14550»), and a report that warns on the majority of correct rows is one nobody
reads. A cross-check cell that cannot be parsed at all («див. даташит») simply does not run that
check — it is not a row error, because the card never wanted the value.

## The refusals

**The whole file** — a `ValidationError` carrying `code="workbook_refused"`, answered 422 by the
handler in `main.py`:

| sentence | when |
|---|---|
| «Файл не є книгою Excel (.xlsx). Збережіть його як «Книга Excel (.xlsx)» — не .xls і не .csv» | not a zip, or a zip with no `xl/workbook.xml` |
| «У жодному аркуші немає колонки «Артикул»…» | no sheet has an article header in its first ten rows |
| «У файлі більше рядків, ніж імпортер читає за раз (2000). Розділіть файл…» | over `MAX_ROWS` data rows |
| «Файл більший за 10 МБ…» (413, in the route, before a byte is parsed) | over `MAX_WORKBOOK_BYTES` |
| «Файл завеликий після розпакування» | the zip's central directory sums over `MAX_INFLATED_BYTES` (50 MB), or over `MAX_INFLATE_RATIO` (100) times its compressed size, read by `infolist()` before `load_workbook` opens a member (M2-21a, F16): a few kilobytes of repeated shared string inflate to gigabytes under the 10 MB cap |

**One row** — an `error` action in the report, listed and skipped:

- «Порожній артикул».
- «цей артикул уже є в рядку N — залиште один рядок на артикул». Merging the two would let the
  lower row silently win on every column the upper one also filled.
- «"0,019" — тут має бути ціле число, без дробової частини». A fraction is refused rather than
  truncated: the plant's own book has a «Время на ячейку» column reading 0,019, and a reader that
  answered 0 would write a norm of zero and call the file imported.
- «"12AWG" — невідома одиниця довжини; пишіть «мм», «см» або «м»».
- «одиниці ваги «фунта» немає в довіднику — додайте її в картці батареї або виправте комірку».
  Checked against the **active** rows of `weight_units`: a retired unit still satisfies the
  foreign key, and accepting one here would put it back on a sticker through a path with no
  dropdown to notice it in.
- «вага без одиниці виміру — напишіть її в комірці, наприклад «1,95 кг»». The card's own sentence
  is «Разом із вагою виберіть одиницю виміру», which is true in a modal with a selector and
  useless in front of a spreadsheet. A card that already reads «кг» takes a bare «2,10» without a
  word.
- «елемент «EVE50E» у довіднику має форм-фактор 18650, а артикул каже 21700». Caught in the
  preview rather than at write time, where `_apply_article` would raise it — a refusal that only
  appeared on apply would be a preview that lied.
- Anything else `BatteryConfigPayload` refuses, in the sentence the editing modal would have
  shown.

## Journal and rights

`MANAGE_SYSTEM`, and `RateLimit("battery_import", limit=30, window=600)` — each call parses a
workbook and reads every battery card, which is not work a screen should be able to ask for in a
loop.

**A file that writes a norm asks for the pay rules too** («БХ-2c», P-194, 11.12.2026). The premium
is output over the norm, so a norm is a pay rule. Both `preview` and `apply` take the actor, plan
the file, and when the plan holds a norm write (`RowPlan.writes_norm`: any create, which is born
with its soldering norm, 1 when the file has none, or an update whose «Норма паяння» or «Норма
зварювання» moves) and the actor lacks `manage_pay_rates`, the whole file is refused before
anything is written: 403 with `battery_norms.NORM_RIGHT_REFUSAL` and `code="workbook_refused"`, so
the panel shows the sentence where it shows any refused file, draws no table and offers no
«Застосувати». A 403 rather than the 422 of the table above, because it is a decision about who
asks, not something wrong in the file. A file that moves no norm imports as before.

An apply writes exactly **one** `AdminActionLog` line, `action_type="Імпорт"`, naming the file,
the four counts and the norm rows written («записів норм: N», «КЯ-18»; since «КЯ-18c» a created card's first rows run from the floor, so the count no longer says «з сьогодні»). «Імпорт» is not in `core/journal_policy.py`'s `COSMETIC_ACTIONS`, so the line is
kept forever — right for a catalogue change, and it needed no migration.

## Adding a column the importer understands

Two edits and a test row:

1. Add the spelling to `ALIASES` in `battery_import.py`, keyed by the canonical field. Russian,
   Ukrainian and English spellings all go in the same tuple.
2. If the field is new to the card, it must exist in `BatteryConfigPayload`, in `FIELD_LABELS`
   (which is what `WRITABLE` is derived from), and in `director_batteries._battery_dict`,
   `create_battery_config` and `update_battery_config`.
3. Add the spelling to `TestTheAliases` in `Backend/tests/test_battery_import.py` — it walks the
   whole table, so a typo'd entry fails there rather than on a director's file.

A column that should be recognised and **not** written goes into `IGNORED`, keyed by the Ukrainian
sentence explaining why. That sentence is shown to the person who chose the file.
