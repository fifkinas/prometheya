import type { ShiftDayRow } from '@/api/foreman.api';
import { kyivClock } from '@/features/control-panel/sections/production/kyivClock';
import { DONE_WORDS } from '@/lib/doneWords';

/**
 * The three lines under a name on «Явка» («Р-27» pass 2, S4), as words.
 *
 * Every figure comes from `GET /foreman/shift/current/day`; nothing here
 * counts or guesses. A line with nothing to say is `null` and is not drawn:
 * an office worker never scanned, so there is no «0 шт» under the director.
 */

/**
 * «Зварка 1_0 · самовідмітка 07:52» — where the person is and who marked
 * them, as two parts: `where` (the table, or the post when there is none)
 * and what follows it, or null.
 */
export function subLine(
    day: ShiftDayRow | undefined,
    marked: boolean,
    post: string,
): { where: string; rest: string | null } {
    const table = day?.table ?? null;
    const mark = day?.mark ?? null;
    if (!marked) {
        // The chip already says «Без відмітки»; the line says what the floor
        // knows about the person meanwhile.
        if (!table) return { where: post, rest: null };
        const since = table.since ? ` з ${kyivClock(table.since)}` : '';
        return { where: `за столом ${table.label}${since}`, rest: 'явку не відмічено' };
    }
    const where = table ? table.label : post;
    if (!mark?.at) return { where, rest: null };
    return {
        where,
        rest: `${mark.self ? 'самовідмітка' : 'відмічено'} ${kyivClock(mark.at)}`,
    };
}

/** «сьогодні зварено 38 шт» — the task the person did most of today. */
export function outputLine(day: ShiftDayRow | undefined): { words: string; count: number } | null {
    const output = day?.today_output;
    if (!output) return null;
    return { words: `сьогодні ${DONE_WORDS[output.task]}`, count: output.count };
}

/**
 * «за темпом норма о 15:10 · з поправкою на вечір ≈ 15:40».
 *
 * `late` when the evening estimate lands past the end of the day shift
 * (17:00 Kyiv), the one case the foreman has to do something about.
 */
export function forecastLine(day: ShiftDayRow | undefined): { text: string; late: boolean } | null {
    const forecast = day?.forecast;
    if (!forecast) return null;
    // Both hours arrive as the Kyiv wall clock («15:10»), already formatted.
    return {
        text: `за темпом норма о ${forecast.at_tempo} · з поправкою на вечір ≈ ${forecast.with_evening}`,
        late: forecast.with_evening > '17:00',
    };
}

/** «1 людини», «3 людей», «21 людини» — the genitive after «до», «для», «явку». */
export function peopleWord(n: number): string {
    return n % 10 === 1 && n % 100 !== 11 ? `${n} людини` : `${n} людей`;
}

/** «1 людина», «3 людини», «11 людей» — the nominative, for a count on its own. */
export function peopleCount(n: number): string {
    const tens = n % 100;
    const ones = n % 10;
    if (tens >= 11 && tens <= 14) return `${n} людей`;
    if (ones === 1) return `${n} людина`;
    if (ones >= 2 && ones <= 4) return `${n} людини`;
    return `${n} людей`;
}

const WEEKDAYS = ['нд', 'пн', 'вт', 'ср', 'чт', 'пт', 'сб'];

/** «пт 06.11» from an ISO date, read as a calendar day (no timezone shift). */
export function shiftDayWords(iso: string): string {
    const [y, m, d] = iso.split('-').map(Number);
    if (!y || !m || !d) return iso;
    const weekday = WEEKDAYS[new Date(Date.UTC(y, m - 1, d)).getUTCDay()] ?? '';
    return `${weekday} ${String(d).padStart(2, '0')}.${String(m).padStart(2, '0')}`;
}
