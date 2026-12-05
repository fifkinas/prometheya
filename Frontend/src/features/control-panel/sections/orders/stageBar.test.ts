import { describe, expect, it } from 'vitest';

import type { OrderBar } from '@/api/orders.api';

import { passedByStage, stageRows } from './stageBar';

/**
 * The one count the bar's rows and the order page's stage columns share
 * («ЗВ-2b»): packs past each ticked stage, capped, in the line's order.
 */

const BAR: OrderBar = {
    quantity: 100,
    done: 40,
    waiting: [
        { stage: 'assembled', next: 'soldered', packs: 30 },
        { stage: 'soldered', next: 'ready', packs: 20 },
    ],
    idle: 10,
    passed: { assembled: 90, soldered: 60, ready: 40 },
};

describe('passedByStage', () => {
    it('reads the ticked stages of the route in order, with no unticked one', () => {
        expect(passedByStage(BAR, ['assembled', 'soldered', 'ready'])).toEqual([
            { stage: 'assembled', passed: 90 },
            { stage: 'soldered', passed: 60 },
            { stage: 'ready', passed: 40 },
        ]);
    });

    it("falls back to the bar's own keys and skips a code the bar does not know", () => {
        expect(passedByStage(BAR).map((p) => p.stage)).toEqual(['assembled', 'soldered', 'ready']);
        expect(passedByStage(BAR, ['assembled', 'tumbling', 'ready'])).toEqual([
            { stage: 'assembled', passed: 90 },
            { stage: 'ready', passed: 40 },
        ]);
    });

    it("is the very number of the bar's rows", () => {
        const route = ['assembled', 'soldered', 'ready'];
        expect(stageRows(BAR, {}, route).map((row) => row.passed)).toEqual(
            passedByStage(BAR, route).map((p) => p.passed),
        );
    });
});
