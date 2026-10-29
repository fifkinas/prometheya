/**
 * The battery article: spelled from its parts, and read back into them.
 *
 * The browser's half of one grammar. `Backend/core/battery_article.py` is the
 * other, and the two are hand-written copies of each other because neither can
 * call the other: the builder has to say «Розібрано: …» while somebody is still
 * typing, and the server has to refuse a name that reaches it by any other
 * route. Two implementations of one grammar drift — that is not a risk, it is
 * what happened to the small sticker's `BATTERY_TYPES` — so both run
 * `battery_articles.fixture.json`, and a pytest asserts this copy of that file
 * and the backend's are byte-identical. A case added on one side has to be
 * copied to the other before either suite is green.
 *
 * **This is not the article building that was removed on 20.08.2026.** Until
 * then the small battery sticker assembled its own title at PRINT time, from a
 * format string beside a two-branch `if/elif` over «6s3p» and «3s9p» that
 * picked the weight — so every battery the plant added after those two printed
 * «Вага: --- кг» under a name built from a cell format that might not have been
 * its own. What keeps this module from growing back into that is where it sits:
 * it belongs to the catalogue editor, it spells a name once (when a card is
 * created or renamed), and its parts come out of the `battery_cells` directory
 * a director can add to rather than out of formats written into the code.
 * Nothing on the print path may import it.
 *
 * Since «Ж-1e» (the owner, 28.10.2026) the grammar no longer bounds what a
 * card may be called. A name is any one line of text up to `NAME_MAX`, unique
 * ignoring case, and the scheme only suggests: `byTheScheme` decides the note
 * beside the field, never whether the save goes through. How a name fits the
 * stickers is not counted here at all — the server lays it out with the label
 * builders themselves (`GET /director/batteries/title-fit`).
 */

import type { BatteryCell, BatteryLabelLine } from '@/api/director.api';

/**
 * «PRO» is the only prefix there is (owner, 05.09.2026).
 *
 * The two patterns below keep the three letters as a literal instead of
 * interpolating this constant: their text is frozen byte for byte against
 * `core/battery_article.py` and the migrations that wrote it into the schema,
 * and a template string would make that comparison a reconstruction. The test
 * asserts the constant and the patterns still say the same thing.
 */
export const PREFIX = 'PRO';

/**
 * The longest name a card may carry — the owner's number (28.10.2026), not a
 * measurement.
 *
 * `NAME_MAX` in `core/battery_article.py` and `ck_battery_configs_name_shape`
 * say the same. Forty-eight is two lines of the spec label's title with room
 * to spare; a name that takes two lines prints on two (`label_render.title_lines`),
 * so the length of one line refuses nothing any more. That one-line limit (27
 * on the 58×40 roll) lives on the server only, where the roll is.
 */
export const NAME_MAX = 48;

/**
 * The room one line of the small battery sticker and the box label leaves for
 * a name: 65×20 from x = 40 is 480 dots, thirty font-D cells.
 *
 * Not a limit either since «Ж-1e»: a longer name goes on a second line there
 * too. Kept because the shared fixture records it and both sides assert it.
 */
export const SMALL_LABEL_MAX = 30;

/**
 * The grammar, frozen in the places that have to agree byte for byte: here,
 * `core/battery_article.py` and the migrations that wrote it into the schema.
 * Since «Ж-1e» it is the scheme a name is offered in, not a rule a name obeys.
 *
 * Group by group:
 *   ([1-9][0-9]?)S    S — series groups, 1..99, never spelled with a leading zero
 *   ([1-9][0-9]?)P    P — cells per group, the same shape
 *   ([A-Z0-9]{3,8})   the form factor of the cell
 *   ([A-Z0-9]{1,7})   the cell code, the shape `ck_battery_cells_code` holds
 *   ((?!00)[0-9]{2})  the revision: exactly two digits, and never «00»
 *
 * The form factor was four-to-five digits until 05.09.2026. Three cards in the
 * plant's catalogue are prismatic and spell it otherwise — PRO-6S1P-330-29AH-01,
 * PRO-6S1P-SHP320-35AH-01, PRO-6S1P-SY330-29AH-01 — and because the migration
 * lifts a cell code out of a name only when the WHOLE name parses, the narrow
 * shape would have kept cells 29AH and 35AH out of the directory and left those
 * three cards without parts for good.
 */
export const ARTICLE =
    /^PRO-([1-9][0-9]?)S([1-9][0-9]?)P-([A-Z0-9]{3,8})-([A-Z0-9]{1,7})-((?!00)[0-9]{2})$/;

/**
 * The same grammar with the revision read at the width somebody typed it. Used
 * only by `resolve()` below, which explains what the second width is for.
 */
export const ARTICLE_ANY_REVISION =
    /^PRO-([1-9][0-9]?)S([1-9][0-9]?)P-([A-Z0-9]{3,8})-([A-Z0-9]{1,7})-([0-9]{2,3})$/;

/** Revisions start at 01 and the column's CHECK reads `BETWEEN 1 AND 99`. */
const FIRST_REVISION = 1;
const LAST_REVISION = 99;

/**
 * The five columns an article is made of, in the order it spells them.
 *
 * The five identity fields of `battery_configs`, and the names are the column
 * names on purpose: these objects travel straight into a payload, and a
 * translation layer between the two spellings is one more place to swap two
 * fields silently.
 *
 * `revision` is a number and not «01». The column is an integer, its CHECK
 * reads `BETWEEN 1 AND 99`, and the two-digit spelling belongs to `compose()`
 * alone — which is what makes «-001» and «-01» the same revision rather than
 * two strings that merely look alike.
 */
export interface ArticleParts {
    cells_series: number;
    cells_parallel: number;
    form_factor: string;
    cell_code: string;
    revision: number;
}

/** An article without its revision: what `nextFreeRevision` is asked about. */
export type ArticleIdentity = Omit<ArticleParts, 'revision'>;

/** The three values a derived label line can be computed from. */
export type CellElectrical = Pick<
    BatteryCell,
    'capacity_mah' | 'nominal_voltage_mv' | 'max_discharge_ma'
>;

/**
 * The five capture groups of either pattern, as the parts object.
 *
 * Shared by both readers so the two differ in the pattern they run and in
 * nothing else — which is the whole claim `resolve()` makes about itself.
 */
function partsFromMatch(pattern: RegExp, name: string): ArticleParts | null {
    const found = pattern.exec(name);
    if (found === null) return null;

    const [, series, parallel, formFactor, cellCode, revision] = found;
    // None of the five can be absent: every group in both patterns is
    // mandatory. TypeScript cannot know that — `noUncheckedIndexedAccess`
    // types a capture as possibly undefined — and five non-null assertions on
    // a value read straight off what somebody typed is the wrong trade.
    if (
        series === undefined ||
        parallel === undefined ||
        formFactor === undefined ||
        cellCode === undefined ||
        revision === undefined
    ) {
        return null;
    }

    return {
        cells_series: Number(series),
        cells_parallel: Number(parallel),
        form_factor: formFactor,
        cell_code: cellCode,
        revision: Number(revision),
    };
}

/**
 * The one spelling these parts have: «PRO-6S3P-21700-EVE50E-01».
 *
 * Two digits for the revision on every path, in every one of the four frozen
 * copies (owner, 05.09.2026). `padStart` is a floor and not a truncation, so a
 * revision of 100 spells itself in three digits and `parse()` then refuses what
 * came back — which is where «a revision above 99 is a parse failure, not a
 * truncation» is actually enforced, rather than in a guard that could be
 * forgotten in one of the copies.
 *
 * Nothing here validates. A CHECK constraint refuses bad parts on the way into
 * the database and `parse()` refuses a bad spelling on the way out; a third
 * opinion in the middle would only give the three of them somewhere to differ.
 */
export function compose(parts: ArticleParts): string {
    const revision = String(parts.revision).padStart(2, '0');
    return `${PREFIX}-${parts.cells_series}S${parts.cells_parallel}P-${parts.form_factor}-${parts.cell_code}-${revision}`;
}

/**
 * The parts of a stored article, or null when the name is not one.
 *
 * Strict, and deliberately what every path that WRITES uses. Exactly two
 * revision digits, plus the round-trip law on top of the regex: a name links to
 * parts only when `compose()` spells those parts back byte for byte.
 *
 * Today the regex alone already refuses every non-canonical spelling this file
 * knows of — `PRO-06S3P-…` fails `[1-9]`, `…-001` fails the two-digit tail — so
 * the round trip looks redundant read next to it. It is the lock that keeps the
 * rule true the next time the grammar widens, and the grammar widened once
 * already: the form factor went from four digits to three-to-eight characters
 * three weeks after it was written down as frozen. One law, no special cases,
 * and a card can hold exactly one spelling of its own name.
 *
 * A trailing newline is refused, unlike in a language whose `$` also matches in
 * front of one: JavaScript anchors `$` at the end of the input when the `m`
 * flag is absent, which is what makes this the same reader as the backend's
 * `fullmatch`. A newline inside a name is a free hand over an EZPL printer.
 */
export function parse(name: string): ArticleParts | null {
    const parts = partsFromMatch(ARTICLE, name);
    if (parts === null) return null;
    return compose(parts) === name ? parts : null;
}

/**
 * The parts of an article somebody typed, with «-001» read as revision 1.
 *
 * The catalogue delivery of 05.09.2026 writes the same three batteries both
 * ways: three article codes and five folder names carry `-001`, while all
 * twelve live cards and «Довідка акумулятори.xlsx» carry `-01` without
 * exception, and the three-digit form also sits inside the instruction
 * workbooks a shop-floor sheet is printed from. Reading one onto the card that
 * already exists is what keeps one battery to one row, one norm and one output
 * total, instead of offering to create a second card beside the first.
 *
 * Two callers on this side and no more: the «Вставити артикул» paste path in
 * the builder, and whatever asks `GET /director/batteries/parse` which card an
 * article names. What is SAVED is always `compose()` of the result, so only the
 * canonical spelling ever reaches the column and `parse()` stays the strict
 * reader of everything already there.
 *
 * The refusals need no branches of their own, which is the point of writing it
 * this way: `-000` composes back to `-00`, which `(?!00)` in ARTICLE refuses,
 * and `-100` composes back to three digits, which its two-digit tail refuses.
 * Returning `parts` rather than what the strict reader answered is the same
 * object either way — `compose()` separates all five fields with characters
 * none of them may contain, so a name it wrote can be read back only one way.
 */
export function resolve(name: string): ArticleParts | null {
    const parts = partsFromMatch(ARTICLE_ANY_REVISION, name);
    if (parts === null) return null;
    return parse(compose(parts)) === null ? null : parts;
}

/**
 * Whether this name is spelled by the scheme — what «За схемою» says.
 *
 * `parse`, the strict reader, as on the server: «-001» is legible to `resolve`
 * and still not the scheme's spelling. A name off the scheme is legal; this
 * decides which of two notes the card shows and nothing else.
 */
export function byTheScheme(name: string): boolean {
    return parse(name) !== null;
}

/**
 * The name as it is stored: trimmed, every inner run of whitespace one space.
 *
 * `normalise_name` on the server, case for case through the shared fixture's
 * `names` list. The server also refuses a line break rather than joining it;
 * the field here is a single-line input, which drops a pasted break before
 * this function sees the text, so that branch has no twin.
 */
export function normaliseName(text: string): string {
    return text.split(/\s+/).filter(Boolean).join(' ');
}

/**
 * What is wrong with a normalised name, in the server's own sentence, or null.
 *
 * Empty, longer than `NAME_MAX`, or carrying a character nobody can see on a
 * label. `name_problem` on the server says the same words, so the note beside
 * the field and the refusal after «Зберегти» cannot disagree. Uniqueness is
 * not here: it needs the catalogue, and the builder checks it against that.
 */
export function nameProblem(name: string): string | null {
    if (name === '') return 'Введіть артикул батареї';
    if (name.length > NAME_MAX) {
        return `Артикул — не довше ${NAME_MAX} символів, а тут ${name.length}. Скоротіть його`;
    }
    // Python's `str.isprintable`: control, format and private-use characters,
    // and any separator but the plain space, are invisible on a sticker.
    if (/[\p{C}\p{Zl}\p{Zp}]|[^\P{Zs} ]/u.test(name)) {
        return 'В артикулі є невидимий символ — введіть його заново з клавіатури';
    }
    return null;
}

/**
 * The lowest revision this S/P/form-factor/cell combination has not used yet.
 *
 * What «Нова ревізія» offers, and what the create form hints at while somebody
 * is typing. `null` means every revision from 01 to 99 is taken — not a real
 * state at this plant, and returning 100 instead would compose a name
 * `parse()` refuses, so the card would save with five NULL parts and nobody
 * would be told why.
 *
 * Computed from the NAMES rather than from the parts columns of the catalogue
 * rows, and that is deliberate: a card created before the constructor existed
 * carries a name the constructor can read and five columns the backend has not
 * filled in yet (it fills them on the card's next save). Reading the parts
 * columns would offer a revision that is already on a sticker.
 */
export function nextFreeRevision(
    names: readonly string[],
    identity: ArticleIdentity,
): number | null {
    const taken = new Set<number>();
    for (const name of names) {
        const parts = parse(name);
        if (parts === null) continue;
        if (
            parts.cells_series === identity.cells_series &&
            parts.cells_parallel === identity.cells_parallel &&
            parts.form_factor === identity.form_factor &&
            parts.cell_code === identity.cell_code
        ) {
            taken.add(parts.revision);
        }
    }

    for (let revision = FIRST_REVISION; revision <= LAST_REVISION; revision += 1) {
        if (!taken.has(revision)) return revision;
    }
    return null;
}

/**
 * Millivolts or milliamps as a decimal, the way the plant writes one.
 *
 * A comma, because the sticker beside it already says «22,2 В», and no trailing
 * zeros: 3 × 3600 mV is «10,8» and 6 × 25000 mA is «150», not «150,000».
 */
function fromMilli(milli: number): string {
    const whole = Math.trunc(milli / 1000);
    const rest = Math.abs(milli % 1000);
    if (rest === 0) return String(whole);
    return `${whole},${String(rest).padStart(3, '0').replace(/0+$/, '')}`;
}

/**
 * The label lines «Підставити з конструктора» offers, or none at all.
 *
 * A SUGGESTION and never a computation: the button writes these four rows into
 * the editable list, the director corrects whatever is wrong, and what prints a
 * month later is the stored row. Nothing is derived at print time, nothing is
 * stored as derived, and nothing is backfilled (owner, 05.09.2026) — which is
 * what keeps a cell's capacity being corrected in the directory from silently
 * restating what is already on a pallet.
 *
 * Every number comes off the card and the cell: the pack capacity is the cell's
 * own multiplied by P, the voltage is its nominal multiplied by S, and the
 * discharge is its maximum multiplied by P. The four rows and their formats are
 * copied from what the plant prints on battery 13 today.
 *
 * **All three electrical values or nothing.** An empty list is the answer when
 * the card has no parts, when no cell is chosen, or when the directory is short
 * of any one of the three — the card then names which cell is missing what,
 * rather than offering three rows and leaving the fourth blank. «Елементи», the
 * fifth line on today's stickers, is not here: «EVE 50E» is not a spelling of
 * «EVE50E» that anything in the directory could produce, and inventing the
 * space is exactly the class of guess this module exists to stop.
 */
export function derivedLines(
    parts: ArticleParts | null,
    cell: CellElectrical | null | undefined,
): BatteryLabelLine[] {
    if (parts === null || cell === null || cell === undefined) return [];

    const capacity = cell.capacity_mah;
    const voltage = cell.nominal_voltage_mv;
    const discharge = cell.max_discharge_ma;
    if (capacity === null || voltage === null || discharge === null) return [];

    return [
        { label: 'Конфігурація', value: `${parts.cells_series}S${parts.cells_parallel}P` },
        // «мАг» as the server spells it in its own refusals, so the dictionary
        // screen and the sticker do not disagree about the unit.
        { label: 'Ємність', value: `${capacity * parts.cells_parallel} мАг` },
        { label: 'Напруга', value: `${fromMilli(voltage * parts.cells_series)} В` },
        { label: 'Струмовіддача', value: `${fromMilli(discharge * parts.cells_parallel)} А` },
    ];
}
