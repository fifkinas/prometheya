/**
 * «08:12» in the plant's time, for the scan lists of the «Виробництво» panel.
 *
 * A scan is a shop-floor fact and the server stores it in UTC; the director's
 * laptop may be anywhere. `kyivClock` leaves the date off, and is only for
 * lists that are already one day: a chosen day's scans, the people board, and
 * the bindings of «Столи» (today's by construction — the 23:50 close ends
 * them). `formatKyivMoment` in the phone screen adds the date, which on a past
 * day would repeat the same date on every row.
 *
 * The defect shelf is NOT one day — it is every pack in `defect` now, however
 * long it has stood there — so it takes `kyivDayClock`, date and time
 * (review of «З-8», 11.09.2026: a bare «о 08:30» under last Tuesday read as
 * last Tuesday).
 */

const TIME = new Intl.DateTimeFormat('uk-UA', {
    timeZone: 'Europe/Kyiv',
    hour: '2-digit',
    minute: '2-digit',
});

const DAY = new Intl.DateTimeFormat('uk-UA', {
    timeZone: 'Europe/Kyiv',
    day: '2-digit',
    month: '2-digit',
});

function parse(iso: string | null | undefined): Date | null {
    if (!iso) return null;
    const at = new Date(iso);
    return Number.isNaN(at.getTime()) ? null : at;
}

export function kyivClock(iso: string | null | undefined): string {
    if (!iso) return '—';
    const at = parse(iso);
    return at ? TIME.format(at) : iso;
}

/** «08.09 о 11:30» — the Kyiv day and time, for a list that spans days. */
export function kyivDayClock(iso: string | null | undefined): string {
    if (!iso) return '—';
    const at = parse(iso);
    return at ? `${DAY.format(at)} о ${TIME.format(at)}` : iso;
}

/** «21.11» — the Kyiv day without the year or the time. */
export function kyivDay(iso: string | null | undefined): string {
    if (!iso) return '—';
    const at = parse(iso);
    return at ? DAY.format(at) : iso;
}

const DATE = new Intl.DateTimeFormat('uk-UA', {
    timeZone: 'Europe/Kyiv',
    day: '2-digit',
    month: '2-digit',
    year: 'numeric',
});

/** «04.10.2026» — the Kyiv date with the year, for a fact that may be months old. */
export function kyivDate(iso: string | null | undefined): string {
    if (!iso) return '—';
    const at = parse(iso);
    return at ? DATE.format(at) : iso;
}

const ISO_DATE = new Intl.DateTimeFormat('en-CA', {
    timeZone: 'Europe/Kyiv',
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
});

/** «2026-10-28» — the Kyiv day a moment fell on, in the API's shape («КЯ-13»). */
export function kyivISODate(iso: string): string {
    const at = parse(iso);
    return at ? ISO_DATE.format(at) : iso.slice(0, 10);
}
