import { describe, expect, it } from 'vitest';

import { OrderSchema, type Order, type OrderBar } from '@/api/orders.api';
import { order, orderItem } from '@/test/orders';

import {
    articleRows,
    boardColumns,
    etaShort,
    lineCells,
    orderName,
    orderRows,
    packStageWord,
    sumCells,
} from './boardRows';

/**
 * The board «В роботі» («ЗВ-2») as arithmetic: the cells are the order
 * page's own numbers (`itemPassed`), the columns are the union of the routes
 * shown, and «Всього» is the sum of exactly the rows on screen.
 */

const FIVE = ['assembled', 'welded', 'soldered', 'ready', 'packed'];

function bar(passed: Record<string, number>, quantity = 20): OrderBar {
    return { quantity, done: 0, waiting: [], idle: 0, passed, packed: passed.packed ?? 0 };
}

function staged(id: number, route: string[], passed: Record<string, number>, quantity = 20): Order {
    return order({
        id,
        order_number: `ORD-${id}`,
        route_stages: route,
        items: [
            orderItem({
                item_id: id * 10,
                quantity,
                bar: bar(passed, quantity),
                shipped: 0,
                on_shelf: passed.ready ?? 0,
                remaining: quantity,
            }),
        ],
        total: quantity,
    });
}

describe('the board «В роботі»', () => {
    it('an article line is cumulative and never rises left to right', () => {
        const o = staged(1, FIVE, { assembled: 15, welded: 11, soldered: 8, ready: 6, packed: 1 });
        const cells = lineCells(o, o.items[0]!);
        const run = FIVE.map((stage) => cells[stage as keyof typeof cells] ?? -1);

        expect(run).toEqual([15, 11, 8, 6, 1]);
        for (let i = 1; i < run.length; i += 1) expect(run[i]).toBeLessThanOrEqual(run[i - 1]!);
        expect(cells.ordered).toBe(20);
        expect(cells.remaining).toBe(14);
    });

    it('a three-stage route has three stage columns and no cell for the stage it skips', () => {
        const o = staged(2, ['assembled', 'soldered', 'ready'], {
            assembled: 6,
            soldered: 3,
            ready: 1,
        });
        const headers = boardColumns([o]).map((c) => c.header);

        expect(headers).toEqual([
            'Замовлено',
            'Холдер',
            'Спаяно',
            'ВТК',
            'Відправлено',
            'На полиці',
            'Залишилось',
        ]);
        expect(lineCells(o, o.items[0]!).welded).toBeNull();
    });

    it('a mixed list shows the union, with an empty cell where a route skips a stage', () => {
        const full = staged(3, FIVE, { assembled: 9, welded: 7, soldered: 5, ready: 4, packed: 2 });
        const short = staged(4, ['assembled', 'soldered', 'ready'], {
            assembled: 6,
            soldered: 3,
            ready: 1,
        });
        const columns = boardColumns([full, short]);
        expect(columns.map((c) => c.key)).toContain('welded');

        const [, second] = orderRows([full, short], columns);
        expect(second!.cells.welded).toBeNull();
    });

    it('«Всього» sums exactly the rows shown, and leaves an all-empty column empty', () => {
        const a = staged(5, ['assembled', 'soldered', 'ready'], {
            assembled: 6,
            soldered: 3,
            ready: 1,
        });
        const b = staged(6, ['assembled', 'soldered', 'ready'], {
            assembled: 10,
            soldered: 4,
            ready: 2,
        });
        const columns = boardColumns([a, b]);
        const rows = orderRows([a, b], columns);
        const total = sumCells(
            rows.map((r) => r.cells),
            columns,
        );

        expect(total.ordered).toBe(40);
        expect(total.assembled).toBe(16);
        expect(total.soldered).toBe(7);
        expect(total.ready).toBe(3);

        // One row shown: «Всього» is that row.
        const one = orderRows([a], boardColumns([a]));
        expect(sumCells([one[0]!.cells], boardColumns([a]))).toEqual(one[0]!.cells);
        expect(
            sumCells([{ welded: null }, { welded: null }], [{ key: 'welded', header: '' }]),
        ).toEqual({
            welded: null,
        });
    });

    it('«За артикулом» adds one article across its orders', () => {
        const a = staged(7, FIVE, { assembled: 5, welded: 4, soldered: 3, ready: 2, packed: 1 });
        const b = staged(8, FIVE, { assembled: 7, welded: 6, soldered: 5, ready: 4, packed: 0 });
        const columns = boardColumns([a, b]);
        const rows = articleRows([a, b], columns);

        expect(rows).toHaveLength(1);
        expect(rows[0]!.lines).toHaveLength(2);
        expect(rows[0]!.cells.soldered).toBe(8);
        expect(rows[0]!.cells.ordered).toBe(40);
    });

    it('a spoiled column stands only when a pack is spoiled, in the order page’s words', () => {
        const clean = staged(9, FIVE, {
            assembled: 1,
            welded: 1,
            soldered: 1,
            ready: 1,
            packed: 0,
        });
        expect(boardColumns([clean]).some((c) => c.muted)).toBe(false);

        const spoiled = order({ items: [orderItem({ counts: { defect: 2 } })] });
        const muted = boardColumns([spoiled]).filter((c) => c.muted);
        expect(muted.map((c) => c.header)).toEqual(['Брак']);
        expect(lineCells(spoiled, spoiled.items[0]!).defect).toBe(2);
    });

    it('an old answer without a bar, a route or the shipping numbers still parses and reads', () => {
        const old = OrderSchema.parse({
            ...order(),
            items: [{ ...orderItem(), ready: 4 }],
        });
        const columns = boardColumns([old]);
        expect(columns.map((c) => c.header)).toEqual([
            'Замовлено',
            'Холдер',
            'Зварено',
            'Спаяно',
            'ВТК',
            'Відправлено',
            'На полиці',
            'Залишилось',
        ]);
        const cells = lineCells(old, old.items[0]!);
        expect(cells.shipped).toBe(0);
        expect(cells.shelf).toBe(4);
        expect(cells.remaining).toBe(1496);
    });

    it('names an order by the customer’s number, the date in two words, a pack in the bar’s word', () => {
        expect(orderName({ id: 12, external_number: 'DN-881' })).toBe('DN-881');
        expect(orderName({ id: 12, external_number: null })).toBe('№ 12');
        expect(
            etaShort({
                state: 'estimate',
                days: 1,
                hours: 8,
                at: '2026-11-14',
                bottleneck: 'soldered',
                stages: [],
                articles: [],
                ahead: [],
            }),
        ).toBe('≈ 14.11');
        expect(packStageWord('assembled')).toBe('Холдер');
        expect(packStageWord('defect')).toBe('Брак');
    });
});
