import { describe, expect, it } from 'vitest';

import type { TempoStage } from '@/api/orderInsight.api';
import { stockAnswer, stockLine } from '@/test/orders';

import { againstNorm, dayWord, madeWords, stockFor, unscannedWords } from './batteryWords';

const plain = (text: string) => text.replace(/\s/g, ' ');
const days = (...counts: number[]) =>
    counts.map((count, i) => ({ date: `2026-12-${String(8 + i).padStart(2, '0')}`, count }));
const stage = (over: Partial<TempoStage>): TempoStage => ({
    stage: 'assembled',
    scans: 40,
    per_hour: 200,
    seconds: 18,
    why: null,
    norm: 180,
    norm_why: null,
    ...over,
});

describe('What the battery’s page says of the packs made', () => {
    it('stops yesterday at the same minute, and says a day without work in words', () => {
        const made = {
            today: 45,
            yesterday_same_time: 0,
            days: days(380, 420, 390, 310, 160, 0, 45),
        };
        expect(madeWords(made, '2026-12-14T14:05:00+02:00')).toMatchObject({
            today: 'сьогодні до 14:05.',
        });
        expect(plain(madeWords(made, '2026-12-14T14:05:00+02:00').rest)).toBe(
            'Вчора не робили. За 7 днів 1 705.',
        );
        const worked = { ...made, yesterday_same_time: 30, days: days(0, 0, 0, 0, 0, 80, 45) };
        expect(madeWords(worked, '2026-12-14T14:05:00+02:00').rest).toBe(
            'Вчора до 14:05 було 30. За 7 днів 125.',
        );
        expect(dayWord('2026-12-13')).toBe('нд');
    });
});

describe('The pace against the norm', () => {
    it('is said only where both stand, with an arrow and a word', () => {
        expect(againstNorm(stage({}))).toEqual({
            text: '▲ 11 %',
            direction: 'up',
            spoken: 'на 11 % вище норми',
        });
        expect(againstNorm(stage({ per_hour: 90 }))?.text).toBe('▼ 50 %');
        expect(againstNorm(stage({ per_hour: 180 }))?.text).toBe('як норма');
        expect(againstNorm(stage({ norm: null }))).toBeNull();
        expect(againstNorm(stage({ per_hour: null }))).toBeNull();
    });

    it('names the stages nobody scanned in one sentence', () => {
        const silent = { why: 'no_scans' as const, scans: 0, per_hour: null, seconds: null };
        expect(
            unscannedWords([
                stage({}),
                stage({ stage: 'welded', ...silent }),
                stage({ stage: 'soldered', ...silent }),
                stage({ stage: 'testing', ...silent }),
            ]),
        ).toBe('За останні робочі дні не сканували: зварювання, паяння і ВТК. Темпу там ще немає.');
        expect(unscannedWords([stage({})])).toBeNull();
    });
});

describe('How many packs the stock is enough for', () => {
    it('is the scarcest component, after what the orders in work still take', () => {
        expect(
            stockFor(
                stockAnswer({
                    lines: [
                        stockLine({ name: 'Комірка', needed: 12, in_stock: 1000, reserved: 400 }),
                        stockLine({ name: 'Провід', needed: 0.5, in_stock: 100, reserved: 80 }),
                    ],
                }),
            ),
        ).toEqual({ packs: 40, stops: 'Провід' });
        expect(
            stockFor(stockAnswer({ lines: [stockLine({ needed: 1, in_stock: 3, reserved: 9 })] })),
        ).toMatchObject({ packs: 0 });
        expect(stockFor(stockAnswer({ lines: [] }))).toBeNull();
    });
});
