import { describe, expect, it } from 'vitest';

import { deskBody, type DeskState } from './deskBody';

const REST: DeskState = {
    runOpen: false,
    refusalHeld: false,
    product: false,
    pane: null,
    batchWaiting: false,
    restOnOrders: false,
};

describe('what the assembly desk body shows (P-217 W5)', () => {
    it('rests on the orders when nothing holds', () => {
        expect(deskBody(REST)).toBe('orders');
    });

    it('rests on the last batch while it has labels not scanned', () => {
        expect(deskBody({ ...REST, batchWaiting: true })).toBe('after-print');
    });

    it('«До замовлень» on the batch holds the orders until the next print or scan', () => {
        expect(deskBody({ ...REST, batchWaiting: true, restOnOrders: true })).toBe('orders');
    });

    it('an opened pane comes before the rest', () => {
        for (const pane of ['products', 'reprint', 'defect', 'day', 'person'] as const) {
            expect(deskBody({ ...REST, batchWaiting: true, pane })).toBe(pane);
        }
    });

    it('the picked product comes before a pane', () => {
        expect(deskBody({ ...REST, pane: 'day', product: true })).toBe('product');
    });

    it('a refused scan comes before the product', () => {
        expect(deskBody({ ...REST, product: true, pane: 'day', refusalHeld: true })).toBe(
            'refusal',
        );
    });

    it('an open run comes before everything', () => {
        expect(
            deskBody({
                runOpen: true,
                refusalHeld: true,
                product: true,
                pane: 'defect',
                batchWaiting: true,
                restOnOrders: false,
            }),
        ).toBe('run');
    });
});
