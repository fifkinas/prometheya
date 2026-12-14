import { describe, expect, it } from 'vitest';

import type { TrendCounts, TrendSpans } from '@/api/orderInsight.api';

import { trendRow, trendSentence, trendWords, type TrendView } from './trendWords';

/** Numbers are grouped with a non-breaking space; the words here are typed with a plain one. */
const plain = <T>(value: T): T => JSON.parse(JSON.stringify(value).replace(/\u00a0/g, ' ')) as T;

const counts = (over: Partial<TrendCounts> = {}): TrendCounts => ({
    now: 320,
    prev: 286,
    prev_whole: 400,
    last_worked: null,
    ...over,
});

const DAY: TrendView = { period: 'day', against: 'yesterday', today: '2026-12-14' };
const WORKED: TrendView = { ...DAY, against: 'last_worked' };

describe('The cell «Сьогодні» against yesterday', () => {
    const words = (over: Partial<TrendCounts>) => plain(trendWords(counts(over), DAY));

    it('says the growth and the fall with an arrow, and in a word for the reader', () => {
        expect(words({})).toEqual({
            main: '+320',
            sub: '▲ 12 % до вчора',
            direction: 'up',
            spoken: 'Зроблено 320, на 12 % більше, ніж вчора',
        });
        expect(words({ now: 1410, prev: 1500 })).toEqual({
            main: '+1 410',
            sub: '▼ 6 % до вчора',
            direction: 'down',
            spoken: 'Зроблено 1 410, на 6 % менше, ніж вчора',
        });
    });

    it('never says a percent over nothing', () => {
        expect(words({ now: 45, prev: 0, prev_whole: 0 })).toMatchObject({
            main: '+45',
            sub: 'вчора не робили',
            direction: 'none',
        });
        // Yesterday did work, only not by this time of the day.
        expect(words({ now: 45, prev: 0, prev_whole: 12 })).toMatchObject({
            main: '+45',
            sub: 'вчора на цей час ще не робили',
            direction: 'none',
        });
    });

    it('never says minus a hundred percent of a day that has not begun', () => {
        expect(words({ now: 0, prev: 12 })).toEqual({
            main: 'ще не робили',
            sub: 'вчора було 12',
            direction: 'none',
            spoken: 'Ще не робили, вчора було 12',
        });
        expect(words({ now: 0, prev: 0, prev_whole: 0 })).toEqual({
            main: 'ще не робили',
            sub: null,
            direction: 'none',
            spoken: 'Ще не робили',
        });
    });

    it('never says 0 %: the same and almost the same are words', () => {
        expect(words({ now: 400, prev: 400 })).toMatchObject({
            sub: 'стільки ж, скільки вчора',
            direction: 'none',
        });
        expect(words({ now: 1001, prev: 1000 })).toMatchObject({
            sub: 'майже стільки ж, скільки вчора',
            direction: 'none',
        });
    });
});

describe('The cell «Сьогодні» against the last day worked', () => {
    const saturday = { date: '2026-12-12', count: 286, whole: 400 };
    const words = (over: Partial<TrendCounts>) => plain(trendWords(counts(over), WORKED));

    it('names the day, and takes its numbers and not the calendar’s', () => {
        expect(words({ prev: 0, prev_whole: 0, last_worked: saturday })).toEqual({
            main: '+320',
            sub: '▲ 12 % до суботи, 12.12',
            direction: 'up',
            spoken: 'Зроблено 320, на 12 % більше, ніж у суботу, 12.12',
        });
    });

    it('calls yesterday yesterday', () => {
        expect(words({ last_worked: { ...saturday, date: '2026-12-13' } })).toMatchObject({
            sub: '▲ 12 % до вчора',
        });
    });

    it('says in words that this article was not made that day', () => {
        expect(words({ now: 45, last_worked: { ...saturday, count: 0, whole: 0 } })).toMatchObject({
            sub: 'у суботу, 12.12, не робили',
        });
        expect(words({ now: 45, last_worked: { ...saturday, count: 0 } })).toMatchObject({
            sub: 'у суботу, 12.12, на цей час ще не робили',
        });
        expect(words({ now: 0, last_worked: saturday })).toMatchObject({
            main: 'ще не робили',
            sub: 'у суботу, 12.12, було 286',
        });
    });

    it('names the weekday alone in a cell under the line that names the date', () => {
        const brief = (over: Partial<TrendCounts>) =>
            plain(trendWords(counts(over), { ...WORKED, brief: true })).sub;
        expect(brief({ last_worked: saturday })).toBe('▲ 12 % до суботи');
        expect(brief({ now: 0, last_worked: saturday })).toBe('у суботу було 286');
        expect(brief({ now: 45, last_worked: { ...saturday, count: 0, whole: 0 } })).toBe(
            'у суботу не робили',
        );
    });

    it('says so when the plant has not worked for two weeks', () => {
        expect(words({ last_worked: null })).toMatchObject({
            main: '+320',
            sub: 'два тижні до цього не робили',
            direction: 'none',
        });
        expect(words({ now: 0, last_worked: null })).toMatchObject({
            main: 'ще не робили',
            sub: null,
        });
    });

    it('knows every weekday by its name', () => {
        // 07.12.2026 is a Monday; today is far enough that none of them is yesterday.
        const named = [7, 8, 9, 10, 11, 12, 13].map(
            (day) =>
                trendWords(
                    counts({
                        last_worked: {
                            date: `2026-12-${String(day).padStart(2, '0')}`,
                            count: 286,
                            whole: 400,
                        },
                    }),
                    { ...WORKED, today: '2026-12-20' },
                ).sub,
        );
        expect(plain(named)).toEqual([
            '▲ 12 % до понеділка, 07.12',
            '▲ 12 % до вівторка, 08.12',
            '▲ 12 % до середи, 09.12',
            '▲ 12 % до четверга, 10.12',
            '▲ 12 % до пʼятниці, 11.12',
            '▲ 12 % до суботи, 12.12',
            '▲ 12 % до неділі, 13.12',
        ]);
    });
});

describe('A week and a month', () => {
    it('stand against the one before, whatever the day stands against', () => {
        const week: TrendView = { ...WORKED, period: 'week' };
        expect(plain(trendWords(counts(), week)).sub).toBe('▲ 12 % до минулого тижня');
        expect(plain(trendWords(counts(), { ...week, period: 'month' })).sub).toBe(
            '▲ 12 % до минулого місяця',
        );
        expect(trendWords(counts({ prev: 0, prev_whole: 0 }), week).sub).toBe(
            'минулого тижня не робили',
        );
        // Half a week is not the week: the moment is said.
        expect(trendWords(counts({ now: 0, prev: 12 }), week).sub).toBe(
            'минулого тижня на цей час було 12',
        );
    });
});

describe('«Скільки зробив завод»', () => {
    const at = (from: string, to: string) => ({ from, to });
    const spans = (prev: TrendSpans['prev'], whole = at(prev.from, 'later')): TrendSpans => ({
        now: at('2026-12-14T00:00:00+02:00', '2026-12-14T14:05:00+02:00'),
        prev,
        prev_whole: whole,
    });
    const view = { against: 'yesterday' as const, today: '2026-12-14' };

    it('says up to which moment each period is compared', () => {
        const plant = counts({ now: 775, prev: 731, prev_whole: 1310 });
        expect(
            plain(
                trendRow(
                    {
                        period: 'day',
                        plant,
                        spans: spans(at('2026-12-13T00:00:00+02:00', '2026-12-13T14:05:00+02:00')),
                    },
                    view,
                ),
            ),
        ).toEqual({
            label: 'Сьогодні',
            against: 'вчора до 14:05',
            now: 775,
            was: 731,
            change: { text: '▲ 6 %', direction: 'up', spoken: 'на 6 % більше, ніж вчора' },
            whole: 'день: 1 310',
        });
        expect(
            trendRow(
                {
                    period: 'week',
                    plant,
                    spans: spans(at('2026-12-07T00:00:00+02:00', '2026-12-07T14:05:00+02:00')),
                },
                view,
            ),
        ).toMatchObject({ label: 'Цей тиждень', against: 'минулий, до понеділка 14:05' });
        expect(
            trendRow(
                {
                    period: 'month',
                    plant,
                    spans: spans(at('2026-11-01T00:00:00+02:00', '2026-11-14T14:05:00+02:00')),
                },
                view,
            ),
        ).toMatchObject({ label: 'Цей місяць', against: 'листопад, 1-14 до 14:05' });
    });

    it('says the whole of a month that has no such day, and the first day as one day', () => {
        const plant = counts();
        const november = at('2026-11-01T00:00:00+02:00', '2026-12-01T00:00:00+02:00');
        expect(
            trendRow({ period: 'month', plant, spans: spans(november, november) }, view).against,
        ).toBe('листопад, увесь');
        expect(
            trendRow(
                {
                    period: 'month',
                    plant,
                    spans: spans(at('2026-11-01T00:00:00+02:00', '2026-11-01T14:05:00+02:00')),
                },
                view,
            ).against,
        ).toBe('листопад, 1 до 14:05');
    });

    it('leaves the percent out where there is none, and names the day worked', () => {
        const day = spans(at('2026-12-13T00:00:00+02:00', '2026-12-13T14:05:00+02:00'));
        expect(
            trendRow({ period: 'day', plant: counts({ now: 0 }), spans: day }, view).change,
        ).toBeNull();
        expect(
            trendRow({ period: 'day', plant: counts({ prev: 0 }), spans: day }, view).change,
        ).toBeNull();
        const worked = { ...view, against: 'last_worked' as const };
        expect(
            trendRow(
                {
                    period: 'day',
                    plant: counts({ last_worked: { date: '2026-12-12', count: 286, whole: 400 } }),
                    spans: day,
                },
                worked,
            ).against,
        ).toBe('у суботу, 12.12, до 14:05');
        expect(trendRow({ period: 'day', plant: counts(), spans: day }, worked)).toMatchObject({
            against: 'два тижні до цього не робили',
            was: null,
            change: null,
            whole: null,
        });
    });
});

describe('The sentences of a row opened for its numbers', () => {
    const say = (over: Partial<TrendCounts>, view = DAY) =>
        plain(trendSentence(counts(over), view, '14:05'));

    it('explains why there is no percent', () => {
        expect(say({ now: 45, prev: 0, prev_whole: 0 })).toBe(
            'Вчора не робили. Сьогодні до 14:05 зроблено 45. Відсотка немає: порівнювати нема з чим.',
        );
        expect(say({ now: 45, prev: 0, prev_whole: 12 })).toBe(
            'Вчора до 14:05 ще не робили. Сьогодні до 14:05 зроблено 45. Відсотка немає: порівнювати нема з чим.',
        );
        expect(say({ now: 0, prev: 12 })).toBe('Сьогодні ще не робили. Вчора до 14:05 було 12.');
        expect(say({ now: 0, prev: 0 })).toBe('Сьогодні ще не робили.');
        expect(say({}, WORKED)).toBe(
            'Два тижні до цього не робили. Сьогодні до 14:05 зроблено 320. Відсотка немає: порівнювати нема з чим.',
        );
    });

    it('gives both numbers where there is something to compare', () => {
        expect(say({})).toBe('Сьогодні до 14:05 зроблено 320. Вчора до 14:05 було 286.');
        expect(say({}, { ...DAY, period: 'week' })).toBe(
            'Цього тижня зроблено 320. Минулого тижня на цей час було 286.',
        );
    });
});
