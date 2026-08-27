/**
 * Today's date as YYYY-MM-DD in the DEVICE's timezone.
 *
 * The factory's tablets and desktops run Europe/Kyiv, so the local date IS the
 * plant's date — mirroring `today_kyiv()` on the backend. The pattern this
 * replaces, `new Date().toISOString().split('T')[0]`, takes the UTC date:
 * between 00:00 and 03:00 Kyiv time that is still *yesterday*, so a shift
 * closed just after midnight carried the wrong `shift_date` and reports opened
 * on the wrong day (ledger A-26).
 */
export function todayLocalISO(): string {
    return toLocalISO(new Date());
}

/**
 * The date `days` days before today, same timezone reasoning as above.
 *
 * Written through Date arithmetic rather than by subtracting from the string:
 * month ends and the DST changeover are exactly the days a period picker is
 * used on, and `setDate(n - days)` is the only form that survives both.
 */
export function daysAgoLocalISO(days: number): string {
    const day = new Date();
    day.setDate(day.getDate() - days);
    return toLocalISO(day);
}

/**
 * Is this person on the roster on `isoDate`?
 *
 * `starts_on` is null for everybody who already works here, which is almost
 * everybody — so the common answer is the cheap one. Both sides are
 * `YYYY-MM-DD`, and that format compares correctly as a plain string; parsing
 * either into a Date would only add a timezone to a question that has none.
 *
 * The comparison is against the date being LOOKED AT, not against today: on
 * 05.09, looking back at 28.08, somebody who started on 01.09 was not there.
 */
export function hasStarted(startsOn: string | null | undefined, isoDate: string): boolean {
    return !startsOn || startsOn <= isoDate;
}

/** «з 01.09» — a start date as the staff list writes it. */
export function formatStartDate(iso: string): string {
    const [, month, day] = iso.split('-');
    return day && month ? `${day}.${month}` : iso;
}

/**
 * «12.03.2025» — a date the year matters for.
 *
 * `formatStartDate` above drops the year on purpose: a start date is always
 * within the next few weeks, and «з 01.09» is how the staff list has always
 * written it. «Працює з» is the opposite kind of date — most of them are years
 * old, and «12.03» would be unreadable.
 */
export function formatFullDate(iso: string): string {
    const [year, month, day] = iso.split('-');
    return year && month && day ? `${day}.${month}.${year}` : iso;
}

function toLocalISO(day: Date): string {
    const y = day.getFullYear();
    const m = String(day.getMonth() + 1).padStart(2, '0');
    const d = String(day.getDate()).padStart(2, '0');
    return `${y}-${m}-${d}`;
}
