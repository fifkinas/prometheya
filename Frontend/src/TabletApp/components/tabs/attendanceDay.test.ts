import { describe, expect, it } from 'vitest';

import type { ShiftDayRow } from '@/api/foreman.api';
import {
    forecastLine,
    outputLine,
    peopleCount,
    peopleWord,
    shiftDayWords,
    subLine,
} from './attendanceDay';

const row = (over: Partial<ShiftDayRow>): ShiftDayRow => ({
    worker_id: 1,
    today_output: null,
    forecast: null,
    table: null,
    mark: null,
    ...over,
});

describe('the line under a name on «Явка»', () => {
    it('says the table and a mark the person made themselves', () => {
        const day = row({
            table: { label: 'Зварка 1_0', since: '2026-11-06T05:40:00Z' },
            mark: { at: '2026-11-06T05:52:00Z', self: true },
        });
        expect(subLine(day, true, 'Зварник')).toEqual({
            where: 'Зварка 1_0',
            rest: 'самовідмітка 07:52',
        });
    });

    it('falls back to the post when the person sits at no table', () => {
        const day = row({ mark: { at: '2026-11-06T06:10:00Z', self: false } });
        expect(subLine(day, true, 'Паяльщик')).toEqual({
            where: 'Паяльщик',
            rest: 'відмічено 08:10',
        });
    });

    it('says who is at a table with no mark yet', () => {
        const day = row({ table: { label: 'Пайка 1_6', since: '2026-11-06T09:47:00Z' } });
        expect(subLine(day, false, 'Паяльщик')).toEqual({
            where: 'за столом Пайка 1_6 з 11:47',
            rest: 'явку не відмічено',
        });
    });

    it('says only the post when the day knows nothing', () => {
        expect(subLine(undefined, false, 'Паяльщик')).toEqual({ where: 'Паяльщик', rest: null });
    });
});

describe('the output and the forecast', () => {
    it('names the task in the impersonal past', () => {
        expect(outputLine(row({ today_output: { task: 'soldering', count: 42 } }))).toEqual({
            words: 'сьогодні спаяно',
            count: 42,
        });
        expect(outputLine(row({}))).toBeNull();
    });

    it('marks a forecast past five o’clock as late', () => {
        const late = forecastLine(
            row({ forecast: { at_tempo: '16:50', with_evening: '17:25', ratio_days: 10 } }),
        );
        expect(late).toEqual({
            text: 'за темпом норма о 16:50 · з поправкою на вечір ≈ 17:25',
            late: true,
        });
        const onTime = forecastLine(
            row({ forecast: { at_tempo: '15:10', with_evening: '15:40', ratio_days: 4 } }),
        );
        expect(onTime?.late).toBe(false);
        expect(forecastLine(row({}))).toBeNull();
    });
});

describe('counting people in Ukrainian', () => {
    it('declines the genitive after «до» and «для»', () => {
        expect([1, 2, 5, 11, 21].map(peopleWord)).toEqual([
            '1 людини',
            '2 людей',
            '5 людей',
            '11 людей',
            '21 людини',
        ]);
    });

    it('declines the nominative for a count on its own', () => {
        expect([1, 3, 5, 12, 22].map(peopleCount)).toEqual([
            '1 людина',
            '3 людини',
            '5 людей',
            '12 людей',
            '22 людини',
        ]);
    });

    it('reads the shift date as a calendar day', () => {
        expect(shiftDayWords('2026-11-06')).toBe('пт 06.11');
    });
});
