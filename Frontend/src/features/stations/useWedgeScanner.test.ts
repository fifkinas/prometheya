import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, renderHook } from '@testing-library/react';

import { useWedgeScanner, WEDGE_GAP_MS, WEDGE_REPEAT_MS } from './useWedgeScanner';

/**
 * A scanner's burst: every key in the same instant, then Enter. Returns what
 * dispatching the Enter returned — false when the hook prevented its default.
 */
function burst(text: string, target: Element = document.body): boolean {
    for (const key of text) fireEvent.keyDown(target, { key });
    return fireEvent.keyDown(target, { key: 'Enter' });
}

beforeEach(() => {
    // Only the clock: the hook measures the gaps with Date.now, and a frozen
    // clock is a scanner that types every key in the same millisecond.
    vi.useFakeTimers({ toFake: ['Date'] });
    vi.setSystemTime(new Date('2026-09-11T08:00:00Z'));
});

afterEach(() => {
    vi.useRealTimers();
});

describe('useWedgeScanner', () => {
    it('reads a burst ending in Enter as one scan, and stops listening on unmount', () => {
        const onScan = vi.fn();
        const { unmount } = renderHook(() => useWedgeScanner({ enabled: true, onScan }));

        const enterWentThrough = burst('0000000017');

        expect(onScan).toHaveBeenCalledTimes(1);
        expect(onScan).toHaveBeenCalledWith('0000000017');
        // The Enter must not press whatever button still holds the focus.
        expect(enterWentThrough).toBe(false);

        unmount();
        vi.advanceTimersByTime(WEDGE_REPEAT_MS + 1);
        burst('0000000025');
        expect(onScan).toHaveBeenCalledTimes(1);
    });

    it('never reads slow typing as a scan', () => {
        const onScan = vi.fn();
        renderHook(() => useWedgeScanner({ enabled: true, onScan }));

        for (const key of '0000000017') {
            fireEvent.keyDown(document.body, { key });
            vi.advanceTimersByTime(WEDGE_GAP_MS + 30);
        }
        const enterWentThrough = fireEvent.keyDown(document.body, { key: 'Enter' });

        expect(onScan).not.toHaveBeenCalled();
        expect(enterWentThrough).toBe(true);
    });

    it('leaves keys typed into a field to the field', () => {
        const onScan = vi.fn();
        renderHook(() => useWedgeScanner({ enabled: true, onScan }));
        const input = document.createElement('input');
        document.body.appendChild(input);

        const enterWentThrough = burst('0000000017', input);

        expect(onScan).not.toHaveBeenCalled();
        expect(enterWentThrough).toBe(true);
        input.remove();
    });

    it('sends the same serial twice inside 1.5 s only once', () => {
        const onScan = vi.fn();
        renderHook(() => useWedgeScanner({ enabled: true, onScan }));

        burst('0000000017');
        vi.advanceTimersByTime(500);
        burst('0000000017');
        expect(onScan).toHaveBeenCalledTimes(1);

        // Past the window it is a genuine second scan and goes through.
        vi.advanceTimersByTime(WEDGE_REPEAT_MS);
        burst('0000000017');
        expect(onScan).toHaveBeenCalledTimes(2);
    });
});
