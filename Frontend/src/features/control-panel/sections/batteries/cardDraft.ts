/**
 * Everything a battery card holds while it is being edited, and the payload it
 * turns into.
 *
 * A module rather than more exports out of `BatteryCardModal.tsx`, for the
 * reason `lib/plural.ts` is one: a file that exports anything but components
 * loses fast refresh. It also puts the one rule that matters here in a place a
 * test can reach — **there is exactly one payload builder**, and «Зберегти» and
 * «В архів» differ by the single boolean they pass it. Two builders is how the
 * archive shortcut came to write `weight_unit` one way and the save button
 * another.
 *
 * Every number a person types is carried as TEXT. A field cleared to retype it
 * is empty for a keystroke, and `Number('')` is 0 — which is how a norm of 155
 * became a norm of 0 on the way past an emptied field.
 */

import type {
    BatteryComponentInput,
    BatteryConfig,
    BatteryConfigPayload,
    BatteryLabelLine,
    BatteryRoleBonusInput,
    TitleFont,
} from '@/api/director.api';
import type { BatteryLabelKind } from '@/api/staff.api';
import type { ArticleParts } from '@/features/control-panel/sections/batteries/article';
import { kopecksFromInput } from '@/lib/money';

/** What the plant weighs batteries in, and what an empty card starts on. */
export const DEFAULT_UNIT = 'кг';

/** The card's own fields, minus the article — the identity has its own draft. */
export interface CardDraft {
    norm: string;
    norm_weld: string;
    norm_assemble: string;
    norm_test: string;
    /**
     * «КЯ-18»: the ISO date each norm runs from when its number is changed;
     * empty is today. Shown only beside a norm that moved.
     */
    norm_valid_from: string;
    norm_weld_valid_from: string;
    norm_assemble_valid_from: string;
    norm_test_valid_from: string;
    weight: string;
    weight_gross: string;
    weight_box: string;
    weight_unit: string;
    units_per_box: string;
    is_active: boolean;
    display_name: string;
    modification: string;
    options: string;
    geometry: string;
    cell_layout: string;
    video_url: string;
    /**
     * The two lead lengths, in CENTIMETRES, which is the only place in the
     * system that unit exists («Ж-3»). The column stores millimetres and the
     * payload carries millimetres; a person measuring a lead against a bench
     * says «сім із половиною сантиметрів», so that is what the field asks for
     * and `cmToMm` is the one place the two meet.
     */
    wire_length_cm: string;
    balancer_length_cm: string;
    weld_strip: string;
    /** «Р-19»: the sticker the print tab offers first; null = «не задано». */
    preferred_label_kind: BatteryLabelKind | null;
    /** «Ж-1f»: words on the article's first line; null = «Автоматично». */
    label_title_break: number | null;
    /** «Ж-1f»: a narrower measured face for the article; null = font D. */
    label_title_font: TitleFont | null;
    label_lines: BatteryLabelLine[];
}

/**
 * Keep the digits and at most one decimal comma, drop everything else.
 *
 * The hard limiter the owner asked for on 04.09.2026, after the plant's
 * stickers spent a month reading «Вага: 1,95 кг кг»: the unit was typed into
 * this field and the sticker appends its own. Typing «кг» here now simply does
 * not appear — there is nowhere for it to land, and the selector beside the
 * field is where it goes. A dot becomes the comma the sticker prints, so two
 * cards cannot end up writing the same quantity two ways.
 */
export const parseWeight = (raw: string): string => {
    const [whole = '', ...fraction] = raw
        .replace(/[^\d.,]/g, '')
        .replace(/\./g, ',')
        .split(',');
    if (!fraction.length) return whole;
    return `${whole},${fraction.join('').slice(0, 3)}`;
};

/**
 * A length in centimetres: digits, one comma, ONE decimal place.
 *
 * One decimal and not two, because a tenth of a centimetre is exactly one
 * millimetre and the column stores whole millimetres. Allowing «7,55» would
 * mean the field accepted a number the card then rounded, and a measurement
 * that changes between typing it and reading it back is worse than one the
 * field refused to take.
 *
 * A typed «0» clears the field, the way `parseCount` clears a count: zero
 * centimetres of lead is not a battery anybody ships, `ck_battery_configs_
 * wire_length` refuses it, and the honest reading of it is «not measured».
 */
export const parseLengthCm = (raw: string): string => {
    const [whole = '', ...fraction] = raw
        .replace(/[^\d.,]/g, '')
        .replace(/\./g, ',')
        .split(',');
    if (!fraction.length) return whole.replace(/^0+/, '');
    return `${whole.replace(/^0+(?=\d)/, '') || '0'},${fraction.join('').slice(0, 1)}`;
};

/** «7,5» as the 75 millimetres the column holds; empty, «0» and «0,0» as null. */
export const cmToMm = (raw: string): number | null => {
    const text = parseLengthCm(raw);
    if (!text || text === ',') return null;
    const [whole = '', fraction = ''] = text.split(',');
    const millimetres = Number(whole || '0') * 10 + Number(fraction || '0');
    return millimetres > 0 ? millimetres : null;
};

/** 75 back as «7,5», and 150 as «15» — tenths only when there are any. */
export const mmToCm = (value: number | null): string => {
    if (value === null) return '';
    return value % 10 === 0 ? String(value / 10) : `${Math.trunc(value / 10)},${value % 10}`;
};

/** «9» becomes 9, and an emptied field becomes «нікому не відомо», not zero. */
export const parseCount = (raw: string): number | null => {
    const digits = raw.replace(/\D/g, '').replace(/^0+/, '');
    if (!digits) return null;
    return parseInt(digits, 10);
};

/** One typed line, or null — the shape the six description columns read. */
const orNull = (raw: string): string | null => raw.trim() || null;

/** A stored value as its field shows it, and an empty box for «не вказано». */
const numberText = (value: number | null): string => (value === null ? '' : String(value));

/** The card fields of an existing row, as the form holds them. */
export const draftFromCard = (card: BatteryConfig): CardDraft => ({
    norm: String(card.norm),
    norm_weld: numberText(card.norm_weld),
    norm_assemble: numberText(card.norm_assemble),
    norm_test: numberText(card.norm_test),
    norm_valid_from: '',
    norm_weld_valid_from: '',
    norm_assemble_valid_from: '',
    norm_test_valid_from: '',
    weight: card.weight ?? '',
    weight_gross: card.weight_gross ?? '',
    weight_box: card.weight_box ?? '',
    // A card written before the unit column carries none. «кг» is what its
    // sticker has been printing all along, so that is what the field shows
    // rather than an empty box the director must guess at.
    weight_unit: card.weight_unit ?? DEFAULT_UNIT,
    units_per_box: numberText(card.units_per_box),
    is_active: card.is_active,
    display_name: card.display_name ?? '',
    modification: card.modification ?? '',
    options: card.options ?? '',
    geometry: card.geometry ?? '',
    cell_layout: card.cell_layout ?? '',
    video_url: card.video_url ?? '',
    wire_length_cm: mmToCm(card.wire_length_mm),
    balancer_length_cm: mmToCm(card.balancer_length_mm),
    weld_strip: card.weld_strip ?? '',
    preferred_label_kind: card.preferred_label_kind ?? null,
    label_title_break: card.label_title_break ?? null,
    label_title_font: card.label_title_font ?? null,
    // Copied, not aliased: the editor rewrites this list on every keystroke, and
    // the cached query result must not move under it.
    label_lines: card.label_lines.map((line) => ({ ...line })),
});

/** A blank card: norm 1, weighed in kilograms, shown to foremen. */
export const emptyCardDraft = (): CardDraft => ({
    norm: '1',
    norm_weld: '',
    norm_assemble: '',
    norm_test: '',
    norm_valid_from: '',
    norm_weld_valid_from: '',
    norm_assemble_valid_from: '',
    norm_test_valid_from: '',
    weight: '',
    weight_gross: '',
    weight_box: '',
    weight_unit: DEFAULT_UNIT,
    units_per_box: '',
    is_active: true,
    display_name: '',
    modification: '',
    options: '',
    geometry: '',
    cell_layout: '',
    video_url: '',
    wire_length_cm: '',
    balancer_length_cm: '',
    weld_strip: '',
    preferred_label_kind: null,
    label_title_break: null,
    label_title_font: null,
    label_lines: [],
});

/**
 * The one payload builder, for «Зберегти» and for «В архів» alike.
 *
 * `isActive` is the only thing the two differ by (A1). The archive shortcut
 * used to assemble a second literal of its own, which is how it came to omit
 * `label_lines` filtering in one place and keep it in the other.
 */
export function buildPayload(
    draft: CardDraft,
    name: string,
    isActive: boolean,
    parts: ArticleParts | null = null,
): BatteryConfigPayload {
    // One unit serves all three weights, so it is cleared only when net, gross
    // and box are all empty — `ck_battery_configs_weight_unit` says the same
    // thing from the other side. A unit standing alone is a leftover the next
    // person to fill a weight in would inherit silently.
    const weighed = Boolean(
        draft.weight.trim() || draft.weight_gross.trim() || draft.weight_box.trim(),
    );

    return {
        name,
        // «Ж-1e»: the card's own parts, kept as given whatever the name says.
        // The form factor stays behind — it is the cell's, and the server takes
        // it off the directory.
        ...(parts
            ? {
                  cells_series: parts.cells_series,
                  cells_parallel: parts.cells_parallel,
                  cell_code: parts.cell_code,
                  revision: parts.revision,
              }
            : {}),
        // The save button is disabled while this field is empty, so the fallback
        // is unreachable; it is here because a payload may not carry NaN, and
        // `norm` is NOT NULL with a `> 0` CHECK behind it.
        norm: parseCount(draft.norm) ?? 1,
        norm_weld: parseCount(draft.norm_weld),
        norm_assemble: parseCount(draft.norm_assemble),
        norm_test: parseCount(draft.norm_test),
        // «КЯ-18»: the server writes a date only beside a norm that moved, so a
        // date left behind after the number was put back writes nothing.
        norm_valid_from: draft.norm_valid_from || null,
        norm_weld_valid_from: draft.norm_weld_valid_from || null,
        norm_assemble_valid_from: draft.norm_assemble_valid_from || null,
        norm_test_valid_from: draft.norm_test_valid_from || null,
        weight: draft.weight.trim() || null,
        weight_gross: draft.weight_gross.trim() || null,
        weight_box: draft.weight_box.trim() || null,
        weight_unit: weighed ? draft.weight_unit || null : null,
        is_active: isActive,
        units_per_box: parseCount(draft.units_per_box),
        display_name: orNull(draft.display_name),
        modification: orNull(draft.modification),
        options: orNull(draft.options),
        geometry: orNull(draft.geometry),
        cell_layout: orNull(draft.cell_layout),
        video_url: orNull(draft.video_url),
        wire_length_mm: cmToMm(draft.wire_length_cm),
        balancer_length_mm: cmToMm(draft.balancer_length_cm),
        weld_strip: orNull(draft.weld_strip),
        preferred_label_kind: draft.preferred_label_kind,
        label_title_break: draft.label_title_break,
        label_title_font: draft.label_title_font,
        // A line with no wording is a row somebody added and left blank; it
        // would print as «: значення». The value may be empty — that is how a
        // line is switched off.
        label_lines: draft.label_lines.filter((line) => line.label.trim()),
    };
}

/** One bill-of-material line while it is being edited: the quantity is text. */
export interface ComponentRow {
    material_id: number;
    quantity: string;
}

/** One post's premium while it is being edited, in hryvnia as typed. */
export interface BonusRow {
    specialization_code: string;
    amount: string;
}

/**
 * The rows the server will accept, and nothing else.
 *
 * A row with no material chosen yet, and one whose quantity is still empty, are
 * both half-typed rather than wrong — the editor keeps them on screen and they
 * simply do not travel. `quantity_per_unit` has `gt=0` behind it, so a zero is
 * refused at the door rather than stored as «this battery consumes nothing of
 * this material», which would silently stop it ever being charged.
 */
export const toComponentInputs = (rows: ComponentRow[]): BatteryComponentInput[] =>
    rows
        .filter((row) => row.material_id > 0 && Number(row.quantity.replace(',', '.')) > 0)
        .map((row) => ({
            material_id: row.material_id,
            quantity_per_unit: Number(row.quantity.replace(',', '.')),
        }));

/** The same rule for the premiums: an empty amount is «no premium on this post». */
export const toBonusInputs = (rows: BonusRow[]): BatteryRoleBonusInput[] =>
    rows
        .map((row) => ({
            specialization_code: row.specialization_code,
            bonus_kopecks: kopecksFromInput(row.amount) ?? 0,
        }))
        .filter((row) => row.bonus_kopecks > 0);

/**
 * Whether two full-replacement lists say the same thing.
 *
 * Sorted by their natural key first, because the ORDER of a replacement list
 * carries no meaning to the server — a director who dragged nothing and only
 * reopened the section must not cost the card a write, and a write nobody asked
 * for is a journal line nobody can explain.
 */
export const sameComponents = (a: BatteryComponentInput[], b: BatteryComponentInput[]): boolean => {
    if (a.length !== b.length) return false;
    const key = (row: BatteryComponentInput) => row.material_id;
    const left = [...a].sort((x, y) => key(x) - key(y));
    const right = [...b].sort((x, y) => key(x) - key(y));
    return left.every(
        (row, index) =>
            row.material_id === right[index]?.material_id &&
            row.quantity_per_unit === right[index]?.quantity_per_unit,
    );
};

export const sameBonuses = (a: BatteryRoleBonusInput[], b: BatteryRoleBonusInput[]): boolean => {
    if (a.length !== b.length) return false;
    const left = [...a].sort((x, y) => x.specialization_code.localeCompare(y.specialization_code));
    const right = [...b].sort((x, y) => x.specialization_code.localeCompare(y.specialization_code));
    return left.every(
        (row, index) =>
            row.specialization_code === right[index]?.specialization_code &&
            row.bonus_kopecks === right[index]?.bonus_kopecks,
    );
};
