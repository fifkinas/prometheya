import { describe, expect, it } from 'vitest';

import {
    NO_FILTERS,
    dayHeading,
    dayRuns,
    daysPhrase,
    filtersActive,
    periodLabel,
    periodProblem,
    postsInGrid,
    rowMatches,
    visibleTotals,
} from './payments.utils';

describe('periodProblem', () => {
    it('accepts a quarter and refuses a day more, in the server’s words', () => {
        expect(periodProblem('2026-06-01', '2026-08-31')).toBeNull();
        expect(periodProblem('2026-06-01', '2026-09-01')).toBe(
            'Період — не більше 92 днів. Оберіть коротший проміжок або дивіться помісячно.',
        );
    });

    it('refuses an end before the start and a missing date', () => {
        expect(periodProblem('2026-09-10', '2026-09-01')).toBe(
            'Кінець періоду раніше за його початок. Поміняйте дати місцями.',
        );
        expect(periodProblem('', '2026-09-01')).toBe('Оберіть обидві дати — «від» і «до».');
    });

    it('accepts a single day', () => {
        expect(periodProblem('2026-09-01', '2026-09-01')).toBeNull();
    });
});

describe('periodLabel and dayHeading', () => {
    it('writes a period as two full dates', () => {
        expect(periodLabel('2026-08-25', '2026-09-05')).toBe('25.08.2026 – 05.09.2026');
    });

    it('names the month only where a day number alone would be ambiguous', () => {
        expect(dayHeading('2026-08-25', true)).toBe('25.08');
        expect(dayHeading('2026-08-26', false)).toBe('26');
        expect(dayHeading('2026-09-01', false)).toBe('01.09');
        expect(dayHeading('2026-09-02', false)).toBe('2');
    });
});

describe('rowMatches', () => {
    const welder = {
        full_name: 'Бражник Станіслав',
        specialization: 'welder',
        post_label: 'Зварник',
        group_code: 'welder',
        employment_kind: 'official',
    };
    const legacy = { full_name: 'Старий Сервер', specialization: 'packer' };

    it('lets everybody through with no filter', () => {
        expect(rowMatches(welder, NO_FILTERS)).toBe(true);
        expect(rowMatches(legacy, NO_FILTERS)).toBe(true);
    });

    it('searches the name, ignoring case and outer spaces', () => {
        expect(rowMatches(welder, { ...NO_FILTERS, query: '  браж ' })).toBe(true);
        expect(rowMatches(welder, { ...NO_FILTERS, query: 'Коваль' })).toBe(false);
    });

    it('matches a group, a post, and «Без групи» for a row that carries none', () => {
        expect(rowMatches(welder, { ...NO_FILTERS, post: 'group:welder' })).toBe(true);
        expect(rowMatches(welder, { ...NO_FILTERS, post: 'group:solderer' })).toBe(false);
        expect(rowMatches(welder, { ...NO_FILTERS, post: 'post:welder' })).toBe(true);
        expect(rowMatches(legacy, { ...NO_FILTERS, post: 'group:-' })).toBe(true);
        expect(rowMatches(welder, { ...NO_FILTERS, post: 'group:-' })).toBe(false);
    });

    it('matches «Оформлення», and «Не вказано» for a row nobody filed', () => {
        expect(rowMatches(welder, { ...NO_FILTERS, employment: 'official' })).toBe(true);
        expect(rowMatches(welder, { ...NO_FILTERS, employment: 'trainee' })).toBe(false);
        expect(rowMatches(legacy, { ...NO_FILTERS, employment: '-' })).toBe(true);
    });

    it('treats whitespace alone as no search', () => {
        expect(filtersActive({ ...NO_FILTERS, query: '   ' })).toBe(false);
        expect(filtersActive({ ...NO_FILTERS, post: 'group:welder' })).toBe(true);
    });
});

describe('postsInGrid', () => {
    it('lists each post once, in the order the rows arrive, under its name', () => {
        expect(
            postsInGrid([
                { full_name: 'A', specialization: 'welder', post_label: 'Зварник' },
                { full_name: 'B', specialization: 'solderer', post_label: 'Паяльник' },
                { full_name: 'C', specialization: 'welder', post_label: 'Зварник' },
                { full_name: 'D', specialization: null },
                { full_name: 'E', specialization: 'free_text' },
            ]),
        ).toEqual([
            { code: 'welder', label: 'Зварник' },
            { code: 'solderer', label: 'Паяльник' },
            { code: 'free_text', label: 'free_text' },
        ]);
    });
});

describe('visibleTotals', () => {
    it('adds kopiykas without drifting', () => {
        const rows = Array.from({ length: 10 }, () => ({
            period_amount: 0.1,
            debt_amount: 0.1,
            debt_days: 1,
        }));
        expect(visibleTotals(rows)).toEqual({ periodAmount: 1, debtAmount: 1, debtDays: 10 });
    });

    it('is nought for no rows', () => {
        expect(visibleTotals([])).toEqual({ periodAmount: 0, debtAmount: 0, debtDays: 0 });
    });
});

/** «Щ-7»: the same cases as the server's `tests/test_days_phrase.py`. */
describe('daysPhrase', () => {
    const nov = (...days: number[]) => days.map((d) => `2026-11-${String(d).padStart(2, '0')}`);
    const newYear = ['2026-12-30', '2026-12-31', '2027-01-01', '2027-01-02'];

    it.each([
        ['one day', nov(14), '14.11.2026'],
        ['a run', nov(3, 4, 5, 6, 7), '03.11–07.11.2026'],
        ['three runs', nov(3, 4, 5, 10, 14, 15), '03.11–05.11, 10.11, 14.11–15.11.2026'],
        [
            'eight runs',
            nov(1, 3, 5, 7, 9, 11, 13, 15),
            '01.11, 03.11, 05.11, 07.11, 09.11, 11.11.2026 … і ще 2 дн. ' +
                '(усього 8 дн. з 01.11.2026 по 15.11.2026)',
        ],
        ['a run across the new year', newYear, '30.12.2026–02.01.2027'],
        [
            'two years, every date with its year',
            ['2026-12-28', ...newYear],
            '28.12.2026, 30.12.2026–02.01.2027',
        ],
        ['unsorted, a duplicate', nov(5, 3, 4, 4), '03.11–05.11.2026'],
        ['nothing', [], ''],
    ])('%s', (_name, dates, phrase) => {
        expect(daysPhrase(dates)).toBe(phrase);
    });

    it('runs by the calendar, not by working days', () => {
        // A Friday and the Monday after are two runs: no schedule is consulted.
        expect(dayRuns(nov(20, 23))).toEqual([
            ['2026-11-20', '2026-11-20'],
            ['2026-11-23', '2026-11-23'],
        ]);
    });
});
