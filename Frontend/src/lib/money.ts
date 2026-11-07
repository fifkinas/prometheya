/**
 * Money, written one way on every screen («Ж-1d», 03.10.2026).
 *
 * «12 480 ₴»: the sign after the number, thousands grouped, kopecks only when
 * there are any. Before this module three formatters disagreed — the payments
 * grid wrote «12 480 ₴», the norm clock «₴1 500» with a plain space a phone
 * could wrap at, and the salary runs «1583200₴» — so the same sum read as three
 * numbers to anybody comparing two screens.
 *
 * Every hard space is the escape `\u00A0` (eslint bans the character itself in
 * source): a sum never wraps inside its digits or leaves the sign alone on the
 * next line. The grouping is a regex, not `toLocaleString`, so the bytes are
 * the same under any runtime's ICU data and the tests can pin them.
 *
 * The server sends two units, by column: hryvnia (a float when the hours are
 * fractional — 7,5 h × 150 is 1125, 0,25 h × 150 is 37,5) and kopecks (the
 * integer bonus columns). Both leave through `moneyFromKopecks`, so they cannot
 * drift apart. An eslint rule refuses «₴» and «грн» in a string literal
 * anywhere else in `src`.
 */

const NBSP = '\u00A0';
const MINUS = '\u2212';

/** The unit of an hourly rate — beside a number, in a field suffix, in a label. */
export const PER_HOUR = '₴/год';

/** The unit of a per-piece premium field: the field shows «20,50», the label says what of. */
export const PER_UNIT = '₴ за одиницю';

/** The sign alone, for a column heading: «Δ, ₴» («ПР-2»). */
export const UAH = '₴';

/** «1 583 200» — whole hryvnias grouped by thousands with a hard space. */
function grouped(whole: number): string {
    return String(whole).replace(/\B(?=(\d{3})+(?!\d))/g, NBSP);
}

/** The number without the sign: «12 480», «37,50», and a true minus before a negative. */
function digits(kopecks: number): string {
    const abs = Math.abs(kopecks);
    const whole = Math.trunc(abs / 100);
    const rest = abs % 100;
    const body = rest ? `${grouped(whole)},${String(rest).padStart(2, '0')}` : grouped(whole);
    return kopecks < 0 ? `${MINUS}${body}` : body;
}

/** «12 480 ₴» / «37,50 ₴» from an integer of kopecks — the one rendering path. */
export function moneyFromKopecks(kopecks: number): string {
    if (!Number.isFinite(kopecks)) return '—';
    return `${digits(Math.round(kopecks))}${NBSP}₴`;
}

/**
 * «12 480 ₴» from hryvnias as the payroll reads send them.
 *
 * Rounded to kopecks half-up before formatting, so a float from the wire
 * («37.5», «0.30000000000000004») reads as the sum a person would write. A
 * value that is not a number reads «—», never «NaN ₴».
 */
export function money(hryvnia: number): string {
    if (!Number.isFinite(hryvnia)) return '—';
    return moneyFromKopecks(Math.round(hryvnia * 100));
}

/**
 * «+1 240 ₴» / «−430 ₴» / «0 ₴» — a signed sum: the premium's day Δ and its
 * base («ПР-2»), where the sign is the point — a short day lowers the base.
 */
export function signedMoney(hryvnia: number): string {
    if (!Number.isFinite(hryvnia)) return '—';
    const kopecks = Math.round(hryvnia * 100);
    return kopecks > 0 ? `+${moneyFromKopecks(kopecks)}` : moneyFromKopecks(kopecks);
}

/** «180 ₴/год» / «162,50 ₴/год» — one hourly rate («Щ»: the rates are a list). */
export function perHour(value: number): string {
    if (!Number.isFinite(value)) return '—';
    return `${digits(Math.round(value * 100))}${NBSP}${PER_HOUR}`;
}

/**
 * «180 / 150 ₴/год» — the two hourly rates side by side, one sign for both.
 *
 * Three screens show this pair (the payments header, the salary runs, the
 * rates panel); the «/год» is inside because the pair is only ever the rates.
 */
export function ratePair(high: number, low: number): string {
    const side = (value: number) =>
        Number.isFinite(value) ? digits(Math.round(value * 100)) : '—';
    return `${side(high)}${NBSP}/${NBSP}${side(low)}${NBSP}${PER_HOUR}`;
}

/** Digits and at most two decimals — hryvnia as the owner types them, «20,50». */
export function moneyInput(raw: string): string {
    const [whole = '', ...fraction] = raw
        .replace(/[^\d.,]/g, '')
        .replace(/\./g, ',')
        .split(',');
    if (!fraction.length) return whole;
    return `${whole},${fraction.join('').slice(0, 2)}`;
}

/**
 * «20,50» typed in a field as the 2050 kopecks the column holds.
 *
 * Whole and fraction added as integers rather than multiplied as a float:
 * `0.07 * 100` is 7.000000000000001 in this language, and a currency that
 * rounds on the way in is how a fortnight's total ends a kopeck away from the
 * sum of its days.
 */
export function kopecksFromInput(raw: string): number | null {
    const text = moneyInput(raw);
    if (text === '' || text === ',') return null;
    const [whole = '', fraction = ''] = text.split(',');
    return Number(whole || '0') * 100 + Number(fraction.padEnd(2, '0'));
}

/**
 * 2050 back into a field as «20,50», and 1200 as «12» — kopecks only when there
 * are any, no grouping and no sign: the unit is the field's label, and a space
 * inside a value the person edits would be one more character to delete.
 */
export function inputFromKopecks(kopecks: number): string {
    return kopecks % 100 === 0
        ? String(Math.trunc(kopecks / 100))
        : `${Math.trunc(kopecks / 100)},${String(kopecks % 100).padStart(2, '0')}`;
}
