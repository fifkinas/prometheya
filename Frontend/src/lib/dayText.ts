/**
 * A day typed as «дд.мм.рррр» (P-167 D14) — the reading and the typing help
 * of `DateField`, kept apart from the component so both are plain functions.
 *
 * Only dots separate: «12/10» is exactly the text an English browser teaches
 * a person to type for 10 December, and reading it as 12 October is the
 * wrong order D14 exists to prevent — so a slash is not read at all.
 */

/** What `DateField` says when it cannot read the text. */
export const UNREADABLE_DAY = 'Дата - день.місяць.рік, наприклад 12.12.2026';

/** «2026-12-12» → «12.12.2026»; null or an unreadable value → empty. */
export function dayText(iso: string | null): string {
    if (!iso) return '';
    const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso);
    return match ? `${match[3] ?? ''}.${match[2] ?? ''}.${match[1] ?? ''}` : '';
}

export type DayReading = { kind: 'empty' } | { kind: 'day'; iso: string } | { kind: 'unreadable' };

const pad = (n: number): string => String(n).padStart(2, '0');

/** Whether the calendar has that day (31.02 does not). */
function exists(year: number, month: number, day: number): boolean {
    if (month < 1 || month > 12 || day < 1) return false;
    const at = new Date(Date.UTC(year, month - 1, day, 12));
    return at.getUTCMonth() === month - 1 && at.getUTCDate() === day;
}

/**
 * Read «дд.мм.рррр», «дд.мм.рр» (a two-digit year is 20xx) or «дд.мм». A day without a year is
 * this year's (`today`, the Kyiv day) — or the next year's when `min` is given
 * and this year's day is before it, unless next year's day would pass `max`: a
 * field bounded by a past floor and today («Ж-11b») reads «05.12» as this
 * year's, the day the person meant, and leaves the floor to its owner. Digits
 * typed without the dots (a paste of «12122026») are read as if the dots stood
 * where the typing help puts them.
 */
export function readDay(
    text: string,
    today: string,
    min?: string | null,
    max?: string | null,
): DayReading {
    let t = text.trim();
    if (!t) return { kind: 'empty' };
    if (/^\d{8}$/.test(t)) t = `${t.slice(0, 2)}.${t.slice(2, 4)}.${t.slice(4)}`;
    else if (/^\d{6}$/.test(t)) t = `${t.slice(0, 2)}.${t.slice(2, 4)}.${t.slice(4)}`;
    else if (/^\d{4}$/.test(t)) t = `${t.slice(0, 2)}.${t.slice(2)}`;
    t = t.replace(/\.$/, '');
    const match = /^(\d{1,2})\.(\d{1,2})(?:\.(\d{2}|\d{4}))?$/.exec(t);
    if (!match) return { kind: 'unreadable' };
    const day = Number(match[1]);
    const month = Number(match[2]);
    const typedYear = match[3];
    let year: number;
    if (typedYear === undefined) {
        year = Number(today.slice(0, 4));
        const iso = `${String(year)}-${pad(month)}-${pad(day)}`;
        const nextYear = `${String(year + 1)}-${pad(month)}-${pad(day)}`;
        if (min && iso < min && !(max && nextYear > max)) year += 1;
    } else {
        year = typedYear.length === 2 ? 2000 + Number(typedYear) : Number(typedYear);
    }
    if (!exists(year, month, day)) return { kind: 'unreadable' };
    return { kind: 'day', iso: `${String(year)}-${pad(month)}-${pad(day)}` };
}

/**
 * The typing help: what the field holds after one keystroke turned `before`
 * into `after`. Only a change at the end is helped — a caret in the middle
 * gets exactly what it typed:
 *
 * - one digit appended after «дд» or «дд.мм» gets its dot first
 *   («121» → «12.1», «12.122» → «12.12.2»);
 * - one character that is neither a digit nor a dot is refused, as is a
 *   second dot in a row and anything past ten characters;
 * - Backspace over a trailing dot takes the digit before it too
 *   («12.» → «1»);
 * - several characters at once (a paste) stay as pasted, to be read on leaving.
 */
export function typeDay(before: string, after: string, caretAtEnd: boolean): string {
    if (!caretAtEnd) return after;
    if (after.length === before.length - 1 && before.startsWith(after) && before.endsWith('.')) {
        return after.slice(0, -1);
    }
    if (after.length !== before.length + 1 || !after.startsWith(before)) return after;
    const typed = after.slice(-1);
    if (!/[\d.]/.test(typed)) return before;
    if (after.length > 10) return before;
    if (typed === '.') return before === '' || before.endsWith('.') ? before : after;
    if (/^\d{2}$/.test(before) || /^\d{1,2}\.\d{2}$/.test(before)) return `${before}.${typed}`;
    return after;
}
