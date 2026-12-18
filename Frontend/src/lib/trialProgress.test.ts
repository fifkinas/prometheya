import { describe, expect, it } from 'vitest';

import {
    dayAndMonth,
    readExtension,
    trialCount,
    trialLine,
    type TrialProgress,
} from './trialProgress';

function progress(over: Partial<TrialProgress> = {}): TrialProgress {
    return {
        days: 3,
        required: 5,
        dates: ['2026-10-13', '2026-10-14', '2026-10-16'],
        since: '2026-10-13',
        extended_on: null,
        reason: null,
        waiting: false,
        ...over,
    };
}

describe('trialProgress', () => {
    it('shortens a date to day and month', () => {
        expect(dayAndMonth('2026-10-03')).toBe('03.10');
        expect(dayAndMonth('not a date')).toBe('not a date');
    });

    it('counts as «N з M»', () => {
        expect(trialCount(3, 5)).toBe('3 з 5');
    });

    it('prints the card line with the marked days', () => {
        expect(trialLine(progress())).toBe(
            'Стажування: день 3 з 5 - відмічені 13.10, 14.10, 16.10',
        );
    });

    it('says zero days in words, not «день 0»', () => {
        expect(trialLine(progress({ days: 0, dates: [] }))).toBe(
            'Стажування: 0 з 5 - жодного відміченого дня',
        );
    });

    it('names the extension, its day and its reason', () => {
        const line = trialLine(
            progress({
                days: 1,
                required: 3,
                dates: ['2026-10-21'],
                extended_on: '2026-10-20',
                reason: 'Мало практики',
            }),
        );
        expect(line).toMatch(/^Стажування: день 1 з 3 - відмічені 21\.10 · продовжено /);
        expect(line).toMatch(/: Мало практики$/);
    });

    it('folds the internship start into the one line', () => {
        expect(trialLine(progress(), '2026-10-14')).toMatch(
            /^Стажування: з \d{2}\.\d{2}\.2026, день 3 з 5 - відмічені 13\.10, 14\.10, 16\.10$/,
        );
        expect(trialLine(progress({ days: 0, dates: [] }), '2026-10-14')).toMatch(
            /^Стажування: з .+, 0 з 5 - жодного відміченого дня$/,
        );
    });

    it('says a finished stage waits for an answer', () => {
        expect(trialLine(progress({ days: 5, waiting: true }))).toBe(
            'Стажування закінчилось (5 з 5) - чекає на рішення',
        );
    });

    it('reads a valid extension and trims the reason', () => {
        expect(readExtension('7', '  ще не паяє  ')).toEqual({
            extension: { days: 7, reason: 'ще не паяє' },
            problem: null,
        });
    });

    it('names what an extension is missing', () => {
        expect(readExtension('0', 'причина').problem).toMatch(/від 1 до 30/);
        expect(readExtension('31', 'причина').problem).toMatch(/від 1 до 30/);
        expect(readExtension('2.5', 'причина').problem).toMatch(/ціле число/);
        expect(readExtension('5', '   ').problem).toMatch(/Вкажіть причину/);
        expect(readExtension('5', 'х'.repeat(121)).problem).toMatch(/120/);
    });
});
