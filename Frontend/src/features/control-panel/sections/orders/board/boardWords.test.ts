import { describe, expect, it } from 'vitest';

import type { OrderEta } from '@/api/orders.api';
import type { TrendCounts } from '@/api/orderInsight.api';
import { order, orderItem } from '@/test/orders';

import { boardLegend, leftWords, lineTrend, sumCounts, termWords } from './boardWords';

const TODAY = '2026-12-14';
const eta = (at: string): OrderEta => ({
    state: 'estimate',
    days: 1,
    hours: 8,
    at,
    bottleneck: 'soldered',
    stages: [],
    articles: [],
    ahead: [],
});

describe('What a row of the board says of its term', () => {
    const said = (due_date: string | null, over: Parameters<typeof order>[0] = {}) =>
        termWords(order({ due_date, ...over }), TODAY).state;

    it('sets the estimate against the term, in a word and in colour', () => {
        expect(said('2026-12-20', { eta: eta('2026-12-16') })).toEqual({
            text: '≈ 16.12, встигаємо',
            tone: 'success',
        });
        expect(said('2026-12-15', { eta: eta('2026-12-16') })).toEqual({
            text: '≈ 16.12, не встигаємо',
            tone: 'danger',
        });
        // No term, nothing to be late for.
        expect(said(null, { eta: eta('2026-12-16') })).toEqual({ text: '≈ 16.12', tone: 'muted' });
    });

    it('counts the days a gone term is late by, over any estimate', () => {
        expect(said('2026-12-10', { eta: eta('2026-12-16') })).toEqual({
            text: 'прострочено на 4 дні',
            tone: 'danger',
        });
        expect(said('2026-12-13')?.text).toBe('прострочено на 1 день');
        // The term's own day is not late yet.
        expect(said('2026-12-14')).toBeNull();
    });
});

describe('Under «Залишилось»', () => {
    it('what is owed already stands on the shelf, or its term is gone, or nothing', () => {
        const late = order({ due_date: '2026-12-10' });
        expect(leftWords(late, 90, 90, TODAY)?.text).toBe('готово, можна везти');
        expect(leftWords(late, 90, 89, TODAY)).toEqual({ text: 'прострочено', tone: 'danger' });
        expect(leftWords(order({ due_date: '2026-12-20' }), 90, 0, TODAY)).toBeNull();
        expect(leftWords(late, 0, 0, TODAY)).toBeNull();
    });
});

describe('The trend of a row', () => {
    const counts = (now: number): TrendCounts => ({
        now,
        prev: 1,
        prev_whole: 2,
        last_worked: { date: '2026-12-12', count: 10, whole: 20 },
    });
    const trend = {
        period: 'day' as const,
        spans: {
            now: { from: '', to: '' },
            prev: { from: '', to: '' },
            prev_whole: { from: '', to: '' },
        },
        plant: counts(0),
        orders: [
            {
                order_id: 12,
                ...counts(9),
                items: [
                    { item_id: 4, battery_id: 7, article: 'A', ...counts(4) },
                    { item_id: 5, battery_id: 7, article: 'A', ...counts(5) },
                ],
            },
        ],
    };

    it('adds the same article up over orders, the last worked day with it', () => {
        expect(sumCounts([counts(3), counts(4)])).toEqual({
            now: 7,
            prev: 2,
            prev_whole: 4,
            last_worked: { date: '2026-12-12', count: 20, whole: 40 },
        });
        expect(sumCounts([])).toBeUndefined();
    });

    it('finds a line by its item, so one battery asked for twice keeps its two numbers', () => {
        expect(lineTrend(trend, 12, { item_id: 5, battery_id: 7 })?.now).toBe(5);
        expect(lineTrend(trend, 12, { battery_id: 7 })?.now).toBe(4);
        expect(lineTrend(trend, 13, { item_id: 5, battery_id: 7 })).toBeUndefined();
        expect(lineTrend(undefined, 12, { item_id: 5, battery_id: 7 })).toBeUndefined();
    });
});

describe('The key under the board', () => {
    it('names only the stages some order ticks, and the shelf after the last one', () => {
        const passed = { assembled: 3, welded: 2, soldered: 1, ready: 1 };
        const routed = (id: number, stages: string[]) =>
            order({
                id,
                route_stages: stages,
                items: [
                    orderItem({
                        bar: { quantity: 3, done: 1, waiting: [], idle: 0, passed, packed: 0 },
                    }),
                ],
            });
        const words = (rows: Parameters<typeof boardLegend>[0]) =>
            boardLegend(rows).map((one) => one.word);
        const whole = routed(12, ['assembled', 'welded', 'soldered', 'ready']);
        expect(words([whole])).toEqual([
            'Холдер',
            'Зварено',
            'Спаяно',
            'ВТК, на полиці',
            'відправлено',
            'не розпочато',
        ]);
        // Two orders that end on different stages: the shelf is said of neither.
        const short = routed(13, ['assembled', 'welded']);
        expect(words([whole, short])).toContain('ВТК');
    });
});
