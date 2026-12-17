/**
 * Months, hours and dates, for the two screens that show what has been paid.
 *
 * They live here rather than inline because the panel grid and the dossier tab
 * have to agree. Money itself is written by `@/lib/money` («Ж-1d»), which every
 * screen with a sum shares.
 */

import { matchesQuery } from '@/lib/batteryMakers';
import { daysInRange } from '@/lib/date';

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

/**
 * «БХ-2a»: what stands beside a control of the rates and the rules of «Оплати»
 * when the viewer holds `export_salary` without `manage_pay_rates` — the
 * accountant pays by the rules and does not write them. The control is drawn
 * disabled with this beside it, never hidden: she sees the rule she pays by.
 */
export const RATES_LOCKED_REASON =
    'Змінювати ставки може той, хто має право «Ставки та правила оплати»';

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

const UK_WEEKDAYS = ['неділя', 'понеділок', 'вівторок', 'середа', 'четвер', 'пʼятниця', 'субота'];

const UK_MONTHS_OF = [
    'січня',
    'лютого',
    'березня',
    'квітня',
    'травня',
    'червня',
    'липня',
    'серпня',
    'вересня',
    'жовтня',
    'листопада',
    'грудня',
] as const;

/**
 * «середа, 2 грудня» («Р-27y»): the pressed day as the line under the calendar
 * names it; `capital` gives the window's title «Середа, 2 грудня». Read from
 * the ISO parts, never through a `Date` in the screen's timezone. An
 * unreadable value is returned as it came.
 */
export function weekdayDate(iso: string, capital = false): string {
    const [y, m, d] = iso.split('-').map(Number);
    if (!y || !m || !d) return iso;
    const weekday = UK_WEEKDAYS[new Date(Date.UTC(y, m - 1, d)).getUTCDay()] ?? '';
    const text = `${weekday}, ${d} ${UK_MONTHS_OF[m - 1] ?? ''}`;
    return capital ? text.charAt(0).toUpperCase() + text.slice(1) : text;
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

/**
 * «Скасовано: Ольга Касир, 16.10.2026» — a cancelled receipt, named («Ш-6»).
 *
 * The same sentence the server refuses a second cancellation with, so the line
 * on screen and the refusal agree. The date alone: who took the money back and
 * on which day is what an argument about it needs. An unknown canceller is
 * said out loud rather than left as a gap after the colon.
 */
export function voidedLine(voidedBy: string | null | undefined, voidedAt: string): string {
    const at = new Date(voidedAt);
    const day = Number.isNaN(at.getTime())
        ? voidedAt
        : at.toLocaleDateString('uk-UA', { day: '2-digit', month: '2-digit', year: 'numeric' });
    return `Скасовано: ${voidedBy || 'невідомо хто'}, ${day}`;
}

/**
 * The longest period «Оплати» draws, mirrored from the server's
 * `payments.MAX_PERIOD_DAYS` («Р-21»). The server refuses a longer one with
 * its own sentence; the screen says it first so nobody waits for a refusal.
 */
export const MAX_PERIOD_DAYS = 92;

/**
 * Why a period cannot be drawn, or null when it can — the server's two
 * sentences, word for word, so the screen and the refusal never disagree.
 */
export function periodProblem(start: string, end: string): string | null {
    if (!start || !end) return 'Оберіть обидві дати — «від» і «до».';
    if (end < start) return 'Кінець періоду раніше за його початок. Поміняйте дати місцями.';
    if (daysInRange(start, end) > MAX_PERIOD_DAYS) {
        return `Період — не більше ${MAX_PERIOD_DAYS} днів. Оберіть коротший проміжок або дивіться помісячно.`;
    }
    return null;
}

/** «01.08.2026 – 05.09.2026» — a period that is not one calendar month. */
export function periodLabel(start: string, end: string): string {
    const full = (iso: string) => {
        const [year, month, day] = iso.split('-');
        return day && month && year ? `${day}.${month}.${year}` : iso;
    };
    return `${full(start)} – ${full(end)}`;
}

/**
 * The column heading for one day of the grid: the bare day number, except
 * where the reader needs the month to know which day it is — the 1st of a
 * month (a period may cross into the next one) and the first column (a period
 * may start mid-month).
 */
export function dayHeading(iso: string, isFirstColumn: boolean): string {
    const day = iso.slice(8, 10);
    if (isFirstColumn || day === '01') return dayMonth(iso);
    return String(Number(day));
}

/** The one post filter: everybody, a whole group, or a single post. */
export type PostFilter = 'all' | `group:${string}` | `post:${string}`;

/** «Без групи» — a post the dictionary files under no group, or no post at all. */
export const NO_GROUP = '-';

/** «Не вказано» in the employment filter — the office has not filed the person. */
export const NO_EMPLOYMENT = '-';

/** The fields of a grid row the filters read, and nothing else. */
export interface FilterableRow {
    full_name: string;
    specialization: string | null;
    post_label?: string | null | undefined;
    group_code?: string | null | undefined;
    employment_kind?: string | null | undefined;
}

/** What the three controls above the grid hold. */
export interface PaymentsFilters {
    query: string;
    post: PostFilter;
    /** 'all', an employment code, or `NO_EMPLOYMENT`. */
    employment: string;
}

export const NO_FILTERS: PaymentsFilters = { query: '', post: 'all', employment: 'all' };

/** Whether any of the three controls narrows the list. */
export function filtersActive(filters: PaymentsFilters): boolean {
    return filters.query.trim() !== '' || filters.post !== 'all' || filters.employment !== 'all';
}

/**
 * Whether a row survives the three filters.
 *
 * The search reads the surname — the whole name, so «Ков» and «Наталія» both
 * find «Ковальова Наталія», which is what a person typing in a hurry expects.
 * A row from an older server carries no group or employment: it falls under
 * «усі», and under «Без групи» / «Не вказано» when those are asked for,
 * because that is exactly what the screen knows about it.
 */
export function rowMatches(row: FilterableRow, filters: PaymentsFilters): boolean {
    if (!matchesQuery(filters.query, [row.full_name])) return false;

    if (filters.post.startsWith('group:')) {
        const group = filters.post.slice('group:'.length);
        const rowGroup = row.group_code ?? NO_GROUP;
        if (rowGroup !== group) return false;
    } else if (filters.post.startsWith('post:')) {
        if (row.specialization !== filters.post.slice('post:'.length)) return false;
    }

    if (filters.employment !== 'all') {
        const kind = row.employment_kind ?? NO_EMPLOYMENT;
        if (kind !== filters.employment) return false;
    }
    return true;
}

/** A post present in the grid, for the «Посада» filter. */
export interface PostOption {
    code: string;
    label: string;
}

/**
 * The posts the grid's people hold, each once, in the order the grid already
 * sorts people (invariant 28 puts posts first) — so the dropdown reads in the
 * same order as the rows below it.
 */
export function postsInGrid(rows: readonly FilterableRow[]): PostOption[] {
    const seen = new Map<string, string>();
    for (const row of rows) {
        if (row.specialization && !seen.has(row.specialization)) {
            seen.set(row.specialization, row.post_label ?? row.specialization);
        }
    }
    return [...seen].map(([code, label]) => ({ code, label }));
}

/** The money of the rows on screen — what the footer adds up. */
export interface VisibleTotals {
    periodAmount: number;
    debtAmount: number;
    debtDays: number;
}

/**
 * The footer's sums over the rows the filters left.
 *
 * Summed in kopiykas and divided once: adding 0.1 hryvnia a hundred times in
 * floating point is how a footer ends up one kopiyka off the rows above it.
 */
export function visibleTotals(
    rows: readonly { period_amount: number; debt_amount: number; debt_days: number }[],
): VisibleTotals {
    let period = 0;
    let debt = 0;
    let days = 0;
    for (const row of rows) {
        period += Math.round(row.period_amount * 100);
        debt += Math.round(row.debt_amount * 100);
        days += row.debt_days;
    }
    return { periodAmount: period / 100, debtAmount: debt / 100, debtDays: days };
}

/** More runs than this and `daysPhrase` stops listing — the server's `MAX_RUNS`. */
const MAX_RUNS = 6;

/** Whole days from the epoch for an ISO date, by UTC so no clock change moves it. */
function epochDay(iso: string): number {
    const [year, month, day] = iso.split('-').map(Number);
    return Math.round(Date.UTC(year ?? 1970, (month ?? 1) - 1, day ?? 1) / 86_400_000);
}

/** The dates as calendar runs, oldest first; duplicates count once. */
export function dayRuns(dates: readonly string[]): [string, string][] {
    const runs: [string, string][] = [];
    for (const iso of [...new Set(dates)].sort()) {
        const last = runs[runs.length - 1];
        if (last && epochDay(iso) - epochDay(last[1]) === 1) last[1] = iso;
        else runs.push([iso, iso]);
    }
    return runs;
}

/** «14.11» or «14.11.2026» from an ISO date. */
function shortDate(iso: string, withYear: boolean): string {
    const [year, month, day] = iso.split('-');
    return withYear ? `${day}.${month}.${year}` : `${day}.${month}`;
}

/**
 * «03.11–05.11, 10.11, 14.11.2026» — the days of one payment as they are
 * («Щ-7», P-162 D4): the twin of the server's `core/days_phrase.days_phrase`,
 * tested on the same cases, so the confirm and the journal line name one
 * receipt in one sentence. The year once at the end when every day is in one
 * year; every date carries it otherwise. More than six runs: the first six,
 * then the count and the bounds. Runs are by the calendar, never by the
 * person's working days.
 */
export function daysPhrase(dates: readonly string[]): string {
    const days = [...new Set(dates)].sort();
    const first = days[0];
    const last = days[days.length - 1];
    if (!first || !last) return '';
    const runs = dayRuns(days);
    const oneYear = first.slice(0, 4) === last.slice(0, 4);
    const shown = runs.slice(0, MAX_RUNS);
    let text = shown
        .map(([start, end]) =>
            start === end
                ? shortDate(start, !oneYear)
                : `${shortDate(start, !oneYear)}–${shortDate(end, !oneYear)}`,
        )
        .join(', ');
    if (oneYear) text = `${text}.${first.slice(0, 4)}`;
    if (runs.length > MAX_RUNS) {
        const shownDays = shown.reduce(
            (sum, [start, end]) => sum + epochDay(end) - epochDay(start) + 1,
            0,
        );
        text =
            `${text} … і ще ${days.length - shownDays} дн. ` +
            `(усього ${days.length} дн. з ${shortDate(first, true)} по ${shortDate(last, true)})`;
    }
    return text;
}
