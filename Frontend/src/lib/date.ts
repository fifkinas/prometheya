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
 * Today's date as YYYY-MM-DD in EUROPE/KYIV, whatever the device believes.
 *
 * `todayLocalISO` above is correct for anything bolted to the plant: the
 * tablets and the office desktops run Kyiv time, so their local date IS the
 * plant's date. A worker's phone is bolted to nothing. It travels, it takes its
 * timezone from whatever carrier it woke up on, and its clock is whatever its
 * owner set — while the server's day is always Kyiv's and it refuses a date
 * ahead of that day outright («Цей день ще не настав»). A phone an hour east of
 * Kyiv therefore asked for tomorrow, was refused, and the cabinet drew an empty
 * «Огляд» with nothing on screen to say why.
 *
 * So the phone surfaces ask the plant what day it is instead of their own
 * clock. `en-CA` is chosen for its format and not for its country: it is the
 * locale that writes a date as YYYY-MM-DD, which is the shape the API and the
 * `<input type="date">` both want, with no reassembly of parts in between.
 */
export function todayKyivISO(): string {
    return new Intl.DateTimeFormat('en-CA', {
        timeZone: 'Europe/Kyiv',
        year: 'numeric',
        month: '2-digit',
        day: '2-digit',
    }).format(new Date());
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
