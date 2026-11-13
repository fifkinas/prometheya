import { describe, expect, it } from 'vitest';

import type { NormClock } from '@/api/production.api';

import { boardCell, clockLines, fractionText, segmentText } from './normClock';

const clock = (over: Partial<NormClock> = {}): NormClock => ({
    task: 'welding',
    battery_id: 7,
    battery_name: '8S4P',
    norm: 90,
    packs_left: 28,
    seconds_left: 3900,
    tempo_seconds: 138,
    packs_to_premium: null,
    finish_at: '2026-10-02T13:40:00+00:00',
    segments: [],
    ...over,
});

describe('the norm clock in words («У-5»)', () => {
    it('says what is left, the hour it lands on and the tempo it is counted at', () => {
        const { main, details } = clockLines(clock(), true);

        expect(main).toBe('До норми ≈ 1 год 5 хв — о 16:40');
        expect(details).toEqual(['ще 28 шт 8S4P · ваш темп 2,3 хв/шт']);
    });

    it('speaks of the person in the third person off their own phone', () => {
        expect(clockLines(clock(), false).details).toEqual(['ще 28 шт 8S4P · темп 2,3 хв/шт']);
    });

    it('draws no hour on a past day', () => {
        expect(clockLines(clock({ finish_at: null }), true).main).toBe('До норми ≈ 1 год 5 хв');
    });

    it('says the tempo is not measured instead of guessing a time', () => {
        const { main, details } = clockLines(
            clock({ seconds_left: null, tempo_seconds: null, finish_at: null }),
            true,
        );

        expect(main).toBe('До норми ще 28 шт 8S4P');
        expect(details[0]).toMatch(/темп ще не виміряно/);
    });

    it('names a missing norm with its task and article', () => {
        expect(clockLines(clock({ task: 'welding', norm: null }), true)).toEqual({
            main: 'Норму зварювання для 8S4P не задано',
            details: [],
        });
    });

    it('says assembly and testing carry no norm at all, not a missing one («У-5b»)', () => {
        expect(clockLines(clock({ task: 'assembly', norm: null }), true)).toEqual({
            main: 'Для збирання норми немає — рахуються вироби',
            details: [],
        });
        expect(clockLines(clock({ task: 'testing', norm: null }), false).main).toBe(
            'Для ВТК норми немає — рахуються вироби',
        );
        const run = {
            task: 'assembly' as const,
            battery_id: 7,
            battery_name: '8S4P',
            start: '2026-10-02T05:05:00+00:00',
            end: '2026-10-02T11:30:00+00:00',
            packs: 60,
            fraction: null,
        };
        expect(segmentText(run)).toBe('08:05–14:30 · 8S4P × 60 · без норми');
        expect(segmentText({ ...run, task: 'soldering' })).toBe(
            '08:05–14:30 · 8S4P × 60 · норму не задано',
        );
    });

    it('counts to the first premium unit between the norm and the threshold', () => {
        const { main, details } = clockLines(
            clock({ packs_left: 0, seconds_left: 0, packs_to_premium: 2 }),
            true,
        );

        expect(main).toBe('Норму виконано');
        expect(details).toEqual(['до премії ще 2 шт']);
    });

    it('carries no money: the piece bonus line is retired («ПР-4»)', () => {
        const done = clock({ packs_left: 0, seconds_left: 0 });

        for (const own of [true, false]) {
            const { details } = clockLines(done, own);
            expect(details.some((line) => line.includes('премія ≈'))).toBe(false);
            expect(details.some((line) => line.includes('понад норму'))).toBe(false);
        }
    });

    it('fills the board cell with the time, the units, «виконано» or a dash', () => {
        expect(boardCell(clock())).toBe('≈ 1 год 5 хв');
        expect(boardCell(clock({ seconds_left: null }))).toBe('28 шт');
        expect(boardCell(clock({ packs_left: 0 }))).toBe('виконано');
        expect(boardCell(clock({ norm: null }))).toBe('—');
        expect(boardCell(null)).toBe('—');
    });

    it('writes a segment as the span, the article, the count and its share', () => {
        expect(
            segmentText({
                task: 'welding',
                battery_id: 7,
                battery_name: '3S4P',
                start: '2026-10-02T05:05:00+00:00',
                end: '2026-10-02T11:30:00+00:00',
                packs: 60,
                fraction: 0.4,
            }),
        ).toBe('08:05–14:30 · 3S4P × 60 · 0,40 норми');
        expect(fractionText(1)).toBe('1,00 норми');
    });
});
