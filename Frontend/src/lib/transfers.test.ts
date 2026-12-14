import { describe, expect, it, vi } from 'vitest';

import { beginTransfer, onTransfersIdle, transfersInFlight } from './transfers';

/**
 * «Ю-7c»: the count of file transfers in flight that holds the self-update.
 * Every case leaves the count where it found it, at 0.
 */
describe('transfers', () => {
    it('counts each open transfer and counts it out on release', () => {
        expect(transfersInFlight()).toBe(0);
        const first = beginTransfer();
        const second = beginTransfer();
        expect(transfersInFlight()).toBe(2);

        first();
        expect(transfersInFlight()).toBe(1);
        second();
        expect(transfersInFlight()).toBe(0);
    });

    it('counts a transfer out only once, however often it is released', () => {
        const kept = beginTransfer();
        const release = beginTransfer();

        release();
        release();
        expect(transfersInFlight()).toBe(1);

        kept();
        expect(transfersInFlight()).toBe(0);
    });

    it('tells the listeners when the last transfer ends, not before', () => {
        const idle = vi.fn();
        const unsubscribe = onTransfersIdle(idle);
        const first = beginTransfer();
        const second = beginTransfer();

        first();
        expect(idle).not.toHaveBeenCalled();
        second();
        expect(idle).toHaveBeenCalledOnce();

        // A second release of the same transfer is not a second idle moment.
        second();
        expect(idle).toHaveBeenCalledOnce();
        unsubscribe();
    });

    it('stops telling a listener once it unsubscribes', () => {
        const idle = vi.fn();
        const unsubscribe = onTransfersIdle(idle);
        unsubscribe();

        beginTransfer()();
        expect(idle).not.toHaveBeenCalled();
    });
});
