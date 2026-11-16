/**
 * «08:12», or «10.09, 08:12» when the moment falls on another day — always in
 * Kyiv.
 *
 * The phone is the device in the plant least entitled to its own clock (see
 * `todayKyivISO`): it takes its timezone from whatever carrier it woke up on.
 * A binding is a shop-floor fact, so it is told in the plant's time. The date
 * is added only when it is not today, because a binding left open overnight is
 * exactly the one a person needs to notice.
 */

const TIME = new Intl.DateTimeFormat('uk-UA', {
    timeZone: 'Europe/Kyiv',
    hour: '2-digit',
    minute: '2-digit',
});

// `en-CA` for its YYYY-MM-DD shape only, as in `todayKyivISO`.
const DAY = new Intl.DateTimeFormat('en-CA', {
    timeZone: 'Europe/Kyiv',
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
});

export function formatKyivMoment(iso: string, now: Date = new Date()): string {
    const at = new Date(iso);
    if (Number.isNaN(at.getTime())) return iso;
    const time = TIME.format(at);
    const day = DAY.format(at);
    if (day === DAY.format(now)) return time;
    const [, month, date] = day.split('-');
    return month && date ? `${date}.${month}, ${time}` : time;
}

/**
 * «16.02.2027» — the Kyiv calendar day of a moment, with the year: the day a
 * home session ends («СК-45», A1) is up to ninety days off, so the year counts.
 */
export function formatKyivDate(iso: string): string {
    const at = new Date(iso);
    if (Number.isNaN(at.getTime())) return iso;
    const [year, month, day] = DAY.format(at).split('-');
    return year && month && day ? `${day}.${month}.${year}` : iso;
}
