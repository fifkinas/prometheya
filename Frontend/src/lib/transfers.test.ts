import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import {
    beginTransfer,
    onTransfersIdle,
    transfersHold,
    transfersInFlight,
    TRANSFERS_SETTLE_MS,
} from './transfers';

/**
 * «Ю-7c»: the count of file transfers in flight that holds the self-update.
 * Every case leaves the count where it found it, at 0.
 */
describe('transfers', () => {
    beforeEach(() => {
        vi.useFakeTimers();
    });

    afterEach(() => {
        vi.runOnlyPendingTimers();
        vi.useRealTimers();
    });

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

    it('tells the listeners once the last transfer has ended and settled, not before', () => {
        const idle = vi.fn();
        const unsubscribe = onTransfersIdle(idle);
        const first = beginTransfer();
        const second = beginTransfer();

        first();
        vi.advanceTimersByTime(TRANSFERS_SETTLE_MS);
        expect(idle).not.toHaveBeenCalled();
        second();
        expect(idle).not.toHaveBeenCalled();
        vi.advanceTimersByTime(TRANSFERS_SETTLE_MS);
        expect(idle).toHaveBeenCalledOnce();

        // A second release of the same transfer is not a second idle moment.
        second();
        vi.advanceTimersByTime(TRANSFERS_SETTLE_MS);
        expect(idle).toHaveBeenCalledOnce();
        unsubscribe();
    });

    it('holds through the gap between two files sent one after another', () => {
        const idle = vi.fn();
        const unsubscribe = onTransfersIdle(idle);

        beginTransfer()();
        expect(transfersInFlight()).toBe(0);
        expect(transfersHold()).toBe(true);

        vi.advanceTimersByTime(TRANSFERS_SETTLE_MS - 1);
        const next = beginTransfer();
        vi.advanceTimersByTime(TRANSFERS_SETTLE_MS * 2);
        expect(transfersHold()).toBe(true);
        expect(idle).not.toHaveBeenCalled();

        next();
        vi.advanceTimersByTime(TRANSFERS_SETTLE_MS);
        expect(transfersHold()).toBe(false);
        expect(idle).toHaveBeenCalledOnce();
        unsubscribe();
    });

    it('stops telling a listener once it unsubscribes', () => {
        const idle = vi.fn();
        const unsubscribe = onTransfersIdle(idle);
        unsubscribe();

        beginTransfer()();
        vi.advanceTimersByTime(TRANSFERS_SETTLE_MS);
        expect(idle).not.toHaveBeenCalled();
    });
});
