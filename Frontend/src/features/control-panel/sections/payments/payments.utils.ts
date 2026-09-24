/**
 * Months and money, for the two screens that show what has been paid.
 *
 * Both live here rather than inline because the panel grid and the dossier tab
 * have to agree: a total that reads «12 480 ₴» in one place and «12480» in the
 * other is two numbers as far as anybody comparing them is concerned.
 */

const UK_MONTHS = [
    'січень',
    'лютий',
    'березень',
    'квітень',
    'травень',
    'червень',
    'липень',
    'серпень',
    'вересень',
    'жовтень',
    'листопад',
    'грудень',
] as const;

/** Mon-first, as the plant's week runs and as the calendar below draws it. */
export const WEEKDAY_LABELS = ['пн', 'вт', 'ср', 'чт', 'пт', 'сб', 'нд'] as const;

/** «серпень 2026» — the month a screen is showing, in the nominative. */
export function monthLabel(iso: string): string {
    const [year, month] = iso.split('-');
    const index = Number(month) - 1;
    return UK_MONTHS[index] ? `${UK_MONTHS[index]} ${year}` : iso;
}

/** The first day of the month `iso` falls in, as YYYY-MM-DD. */
export function monthStart(iso: string): string {
    return `${iso.slice(0, 7)}-01`;
}

/**
 * The month `delta` months away, as a YYYY-MM-DD first-of-month.
 *
 * Through Date arithmetic and not string surgery: December + 1 is the case
 * that breaks every version of this written the other way.
 */
export function shiftMonth(iso: string, delta: number): string {
    const [year, month] = iso.split('-').map(Number);
    const day = new Date(year ?? 1970, (month ?? 1) - 1 + delta, 1);
    return `${day.getFullYear()}-${String(day.getMonth() + 1).padStart(2, '0')}-01`;
}

/**
 * «12 480 ₴». The space before the sign is a hard one, written as the escape
 * ` ` because eslint bans the character itself in source, so a total
 * never wraps with the hryvnia sign alone on the next line.
 *
 * Two decimals only when there are kopiykas: the plant's rates are whole
 * hryvnias, so «12 480,00 ₴» in every cell of a thirty-column grid is noise
 * that hides the one row that does have a remainder.
 */
export function money(amount: number): string {
    const whole = Number.isInteger(amount);
    return `${amount.toLocaleString('uk-UA', {
        minimumFractionDigits: whole ? 0 : 2,
        maximumFractionDigits: 2,
    })}\u00A0₴`;
}

/** «8 год» / «7,5 год» — hours as a person writes them, not as a float. */
export function hours(value: number): string {
    return `${value.toLocaleString('uk-UA', { maximumFractionDigits: 2 })}\u00A0год`;
}

/**
 * «03.09.2026, 14:20» — when something was asked, or when it was answered.
 *
 * Both halves are needed and neither is optional: a worker's ask and the
 * office's verdict are read as a pair, and «вчора» would leave the two people
 * arguing about which yesterday. The server sends these already converted to
 * Kyiv, so this only formats.
 *
 * An unparseable value is returned as it arrived rather than as «Invalid
 * Date» — a screen that cannot read a timestamp should show what it was given.
 */
export function dateTime(iso: string | null): string {
    if (!iso) return '';
    const at = new Date(iso);
    if (Number.isNaN(at.getTime())) return iso;
    return at.toLocaleString('uk-UA', {
        day: '2-digit',
        month: '2-digit',
        year: 'numeric',
        hour: '2-digit',
        minute: '2-digit',
    });
}

/** «03.08» — a day inside a month already named above it. */
export function dayMonth(iso: string): string {
    const [, month, day] = iso.split('-');
    return day && month ? `${day}.${month}` : iso;
}

export interface CalendarCell {
    /** null pads the grid before the 1st and after the last day. */
    iso: string | null;
    day: number | null;
}

/**
 * The month laid out as whole Monday-to-Sunday weeks.
 *
 * Padded at both ends so every row has seven cells: a calendar whose first
 * week starts under «ср» is a calendar people misread, and this one is read to
 * answer «which Thursdays are still unpaid».
 */
export function monthWeeks(monthIso: string): CalendarCell[][] {
    const [year, month] = monthIso.split('-').map(Number);
    const first = new Date(year ?? 1970, (month ?? 1) - 1, 1);
    const daysInMonth = new Date(year ?? 1970, month ?? 1, 0).getDate();
    // getDay() is Sunday-first; the plant's week is not.
    const lead = (first.getDay() + 6) % 7;

    const cells: CalendarCell[] = [];
    for (let i = 0; i < lead; i += 1) cells.push({ iso: null, day: null });
    for (let day = 1; day <= daysInMonth; day += 1) {
        cells.push({
            iso: `${monthIso.slice(0, 7)}-${String(day).padStart(2, '0')}`,
            day,
        });
    }
    while (cells.length % 7 !== 0) cells.push({ iso: null, day: null });

    const weeks: CalendarCell[][] = [];
    for (let i = 0; i < cells.length; i += 7) weeks.push(cells.slice(i, i + 7));
    return weeks;
}

/**
 * «Хто відмітив» as one line, or null when there is nobody to name («Р-12»).
 *
 * Both payment screens print the same sentence: the grid's cell tooltip and
 * the day modal answer the same argument, and two wordings for one fact is
 * how «мені поставили не те» turns into a discussion about which screen to
 * believe. The name comes from the server, which resolves a corrector over the
 * submitting foreman; the time is rendered in the reader's own locale because
 * the plant and the office sit in one timezone and the browser knows it.
 *
 * Null means the mark carries no author — it predates the column, or the
 * person who wrote it has been deleted. Each screen says so in its own words
 * rather than this returning a sentence about an absence.
 */
export function markedByLine(
    markedBy: string | null | undefined,
    markedAt: string | null | undefined,
): string | null {
    if (!markedBy) return null;
    if (!markedAt) return `Відмітив ${markedBy}`;
    const at = new Date(markedAt);
    if (Number.isNaN(at.getTime())) return `Відмітив ${markedBy}`;
    const stamp = at.toLocaleString('uk-UA', {
        day: '2-digit',
        month: '2-digit',
        hour: '2-digit',
        minute: '2-digit',
    });
    return `Відмітив ${markedBy} · ${stamp}`;
}
