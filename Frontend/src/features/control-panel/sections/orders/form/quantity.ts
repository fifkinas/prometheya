import { plural } from '@/lib/plural';

import { pieces } from '../words';

/**
 * A line's quantity as it is typed and as it is sent («У-9a», P-167 D2).
 *
 * The field takes digits only and groups them as they are typed, through the
 * product's own number format (`pieces`, uk-UA: «1 500»). It keeps no copy of
 * the range — 1…100 000 is the server's sentence, said on the line it refuses.
 * The nine-digit cap is the field's, not a rule: it only stops a number no
 * JSON integer on either side would carry.
 */

const MAX_DIGITS = 9;

/** «1 5a00» → «1500»: what is left of a typed text once everything but digits goes. */
export function digitsOf(text: string): string {
    return text
        .replace(/\D/g, '')
        .replace(/^0+(?=\d)/, '')
        .slice(0, MAX_DIGITS);
}

/** «1500» → «1 500»; an empty text stays empty. */
export function groupQuantity(text: string): string {
    const digits = digitsOf(text);
    return digits ? pieces(Number(digits)) : '';
}

/** The number the server judges, or null while the field is still empty («not filled»). */
export function quantityOf(text: string): number | null {
    const digits = digitsOf(text);
    return digits ? Number(digits) : null;
}

/**
 * Where the caret goes after a regroup: after the same count of digits it
 * stood after, so «1 5|00» typed into stays «15|000» and not at the end.
 */
export function caretAfterDigits(grouped: string, digitsBefore: number): number {
    if (digitsBefore <= 0) return 0;
    let seen = 0;
    for (let i = 0; i < grouped.length; i += 1) {
        if (/\d/.test(grouped[i] ?? '')) seen += 1;
        if (seen === digitsBefore) return i + 1;
    }
    return grouped.length;
}

/** «3 вироби» — the count of lines. */
export const linesWords = (n: number): string => `${n} ${plural(n, 'виріб', 'вироби', 'виробів')}`;

/** «Разом: 3 вироби · 2 700 шт». */
export const totalWords = (lines: number, total: number): string =>
    `Разом: ${linesWords(lines)} · ${pieces(total)} шт`;
