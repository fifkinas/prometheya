import type { TrendCounts, TrendPeriod, TrendSpans } from '@/api/orderInsight.api';
import { daysBeforeISO, formatStartDate } from '@/lib/date';

import { kyivClock, kyivISODate } from '../../production/kyivClock';
import { percentWords } from '../etaWords';
import { pieces } from '../words';

/**
 * What the trend says in words («ЗВ-13», P-211).
 *
 * The server sends counts and never a percent; the rule of saying one is here
 * and nowhere else. A percent stands only over a count above zero and is a
 * whole number. Where there is nothing to compare with, that is said in words
 * («вчора не робили», «ще не робили»): never 0 %, never an endless one. A
 * growth and a fall carry an arrow and a word, so the colour is never the only
 * thing that tells them apart.
 */

/**
 * What a day stands against: the calendar's yesterday, or the last day the
 * plant worked («до суботи, 12.12»). The server sends both; a week and a month
 * always stand against the one before.
 */
export type DayAgainst = 'yesterday' | 'last_worked';

export interface TrendView {
    period: TrendPeriod;
    against: DayAgainst;
    /** The plant's day, YYYY-MM-DD. */
    today: string;
    /** The weekday without its date, for a cell under a line that names the date. */
    brief?: boolean;
}

/** The count before, and how the sentence names the time it belongs to. */
interface Before {
    /** Up to the same moment of it. */
    count: number;
    whole: number;
    /** «вчора», «суботи, 12.12»: after «до». */
    to: string;
    /** «вчора», «у суботу, 12.12»: when it was. */
    when: string;
    /** `when` names a date, which the words after it are parted from by a comma. */
    dated: boolean;
}

/** «вчора», «у суботу, 12.12,»: the beginning of «… було 12». */
const lead = ({ when, dated }: Before): string => (dated ? `${when},` : when);

const TO_WEEKDAY = [
    'неділі',
    'понеділка',
    'вівторка',
    'середи',
    'четверга',
    'пʼятниці',
    'суботи',
] as const;
const ON_WEEKDAY = [
    'у неділю',
    'у понеділок',
    'у вівторок',
    'у середу',
    'у четвер',
    'у пʼятницю',
    'у суботу',
] as const;

/** The weekday of a calendar day, whatever the device's own zone is. */
const weekday = (iso: string): number => new Date(`${iso}T12:00:00Z`).getUTCDay();

function before(counts: TrendCounts, { period, against, today, brief }: TrendView): Before | null {
    if (period === 'day' && against === 'last_worked') {
        const last = counts.last_worked;
        if (last === null) return null;
        if (last.date !== daysBeforeISO(today, 1)) {
            const day = formatStartDate(last.date);
            const at = weekday(last.date);
            return {
                count: last.count,
                whole: last.whole,
                to: brief ? (TO_WEEKDAY[at] ?? '') : `${TO_WEEKDAY[at] ?? ''}, ${day}`,
                when: brief ? (ON_WEEKDAY[at] ?? '') : `${ON_WEEKDAY[at] ?? ''}, ${day}`,
                dated: !brief,
            };
        }
        return { count: last.count, whole: last.whole, to: 'вчора', when: 'вчора', dated: false };
    }
    const named = {
        day: { to: 'вчора', when: 'вчора' },
        week: { to: 'минулого тижня', when: 'минулого тижня' },
        month: { to: 'минулого місяця', when: 'минулого місяця' },
    }[period];
    return { count: counts.prev, whole: counts.prev_whole, ...named, dated: false };
}

export type Direction = 'up' | 'down' | 'none';

export interface TrendWords {
    /** «+320», or «ще не робили» of a period with nothing in it yet. */
    main: string;
    /** «▲ 12 % до вчора», «вчора не робили», «вчора було 12»; null when there is nothing to add. */
    sub: string | null;
    direction: Direction;
    /** The whole of it as a sentence, with «більше» and «менше» in words: the tooltip and the reader. */
    spoken: string;
}

const NOT_YET = 'ще не робили';

const capital = (text: string): string => text.charAt(0).toUpperCase() + text.slice(1);

/**
 * «вчора було 12», «минулого тижня на цей час було 12»: the count is up to the
 * same moment, and of a week or a month that has to be said, for half of one
 * is easily read as the whole.
 */
const wasWords = (then: Before, period: TrendPeriod): string =>
    `${lead(then)}${period === 'day' ? '' : ' на цей час'} було ${pieces(then.count)}`;

/** The comparison alone: «▲ 12 % до вчора» and its direction. */
function compared(now: number, then: Before): { sub: string; direction: Direction; word: string } {
    if (now === then.count) {
        const same = `стільки ж, скільки ${then.when}`;
        return { sub: same, direction: 'none', word: same };
    }
    const percent = Math.round((Math.abs(now - then.count) / then.count) * 100);
    if (percent === 0) {
        const near = `майже стільки ж, скільки ${then.when}`;
        return { sub: near, direction: 'none', word: near };
    }
    const up = now > then.count;
    return {
        sub: `${up ? '▲' : '▼'} ${percentWords(percent)} до ${then.to}`,
        direction: up ? 'up' : 'down',
        word: `на ${percentWords(percent)} ${up ? 'більше' : 'менше'}, ніж ${then.when}`,
    };
}

/** The cell «Сьогодні» of a row, and the line «Завод сьогодні» over the table. */
export function trendWords(counts: TrendCounts, view: TrendView): TrendWords {
    const then = before(counts, view);
    if (counts.now === 0) {
        const sub = then !== null && then.count > 0 ? wasWords(then, view.period) : null;
        return {
            main: NOT_YET,
            sub,
            direction: 'none',
            spoken: capital(sub ? `${NOT_YET}, ${sub}` : NOT_YET),
        };
    }
    const main = `+${pieces(counts.now)}`;
    const none = (sub: string): TrendWords => ({
        main,
        sub,
        direction: 'none',
        spoken: `Зроблено ${pieces(counts.now)}, ${sub}`,
    });
    if (then === null) return none('два тижні до цього не робили');
    if (then.whole === 0) return none(`${lead(then)} не робили`);
    if (then.count === 0) return none(`${lead(then)} на цей час ще не робили`);
    const { sub, direction, word } = compared(counts.now, then);
    return { main, sub, direction, spoken: `Зроблено ${pieces(counts.now)}, ${word}` };
}

/** One line of «Скільки зробив завод»: this period against the one before it. */
export interface TrendRow {
    /** «Сьогодні», «Цей тиждень», «Цей місяць». */
    label: string;
    /** «вчора до 14:05», «минулий, до понеділка 14:05», «листопад, 1-14 до 14:05». */
    against: string;
    now: number;
    /** Null when there is nothing to stand against. */
    was: number | null;
    /** «▲ 6 %»; null where no percent may be said, and then `against` and the counts say it all. */
    change: { text: string; direction: Direction; spoken: string } | null;
    /** «день: 1 310»: the whole of the period before. */
    whole: string | null;
}

const LABELS: Record<TrendPeriod, string> = {
    day: 'Сьогодні',
    week: 'Цей тиждень',
    month: 'Цей місяць',
};
const WHOLE: Record<TrendPeriod, string> = { day: 'день', week: 'тиждень', month: 'місяць' };

const MONTH = new Intl.DateTimeFormat('uk-UA', { timeZone: 'Europe/Kyiv', month: 'long' });

/** Where the comparison was cut, so a half of a day is never read as a whole one. */
function spanWords(spans: TrendSpans, then: Before, period: TrendPeriod): string {
    const clock = kyivClock(spans.prev.to);
    if (period === 'day') return `${lead(then)} до ${clock}`;
    const day = kyivISODate(spans.prev.to);
    if (period === 'week') return `минулий, до ${TO_WEEKDAY[weekday(day)] ?? ''} ${clock}`;
    const month = MONTH.format(new Date(spans.prev.from));
    // The 31st against a shorter month: the server compares with the whole of it.
    if (spans.prev.to === spans.prev_whole.to) return `${month}, увесь`;
    const last = Number(day.slice(8));
    return `${month}, ${last === 1 ? '1' : `1-${last}`} до ${clock}`;
}

export function trendRow(
    { period, spans, plant }: { period: TrendPeriod; spans: TrendSpans; plant: TrendCounts },
    view: Omit<TrendView, 'period'>,
): TrendRow {
    const then = before(plant, { period, ...view });
    if (then === null) {
        return {
            label: LABELS[period],
            against: 'два тижні до цього не робили',
            now: plant.now,
            was: null,
            change: null,
            whole: null,
        };
    }
    let change: TrendRow['change'] = null;
    if (plant.now > 0 && then.count > 0) {
        const { sub, direction, word } = compared(plant.now, then);
        // The line names its period already: the percent stands alone beside it.
        change = { text: sub.replace(` до ${then.to}`, ''), direction, spoken: word };
    }
    return {
        label: LABELS[period],
        against: spanWords(spans, then, period),
        now: plant.now,
        was: then.count,
        change,
        whole: `${WHOLE[period]}: ${pieces(then.whole)}`,
    };
}

/**
 * The sentences under a row opened for its numbers: what was made by this
 * clock time, and why there is no percent when there is none.
 */
export function trendSentence(counts: TrendCounts, view: TrendView, clock: string): string {
    const then = before(counts, view);
    const upTo = view.period === 'day' ? ` до ${clock}` : '';
    const thenUpTo = upTo || ' на цей час';
    const nowWord = { day: 'Сьогодні', week: 'Цього тижня', month: 'Цього місяця' }[view.period];
    if (counts.now === 0) {
        const past =
            then !== null && then.count > 0
                ? ` ${capital(lead(then))}${thenUpTo} було ${pieces(then.count)}.`
                : '';
        return `${nowWord} ще не робили.${past}`;
    }
    const made = `${nowWord}${upTo} зроблено ${pieces(counts.now)}.`;
    if (then === null) {
        return `Два тижні до цього не робили. ${made} Відсотка немає: порівнювати нема з чим.`;
    }
    const when = capital(lead(then));
    if (then.count === 0) {
        const nothing = then.whole === 0 ? ' не робили' : `${thenUpTo} ще не робили`;
        return `${when}${nothing}. ${made} Відсотка немає: порівнювати нема з чим.`;
    }
    return `${made} ${when}${thenUpTo} було ${pieces(then.count)}.`;
}
