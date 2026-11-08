import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { KeyboardEvent as ReactKeyboardEvent } from 'react';
import { act, fireEvent, renderHook } from '@testing-library/react';

import {
    useWedgeScanner,
    WEDGE_GAP_MS,
    WEDGE_REPEAT_MS,
    WEDGE_SLOW_GAP_MS,
    type WedgeScanner,
} from './useWedgeScanner';

/**
 * A scanner's burst: every key `gapMs` after the one before, then Enter.
 * Returns what dispatching the Enter returned — false when a hook prevented
 * its default.
 */
function burst(text: string, target: Element = document.body, gapMs = 0): boolean {
    for (const key of text) {
        fireEvent.keyDown(target, { key });
        if (gapMs > 0) vi.advanceTimersByTime(gapMs);
    }
    return fireEvent.keyDown(target, { key: 'Enter' });
}

/** One key into a field's onKeyDown, the way React hands it over. */
function fieldKey(
    scanner: WedgeScanner,
    input: HTMLInputElement,
    key: string,
    restore: (before: string) => void,
) {
    const event = {
        key,
        ctrlKey: false,
        metaKey: false,
        altKey: false,
        currentTarget: input,
        preventDefault: vi.fn(),
    };
    act(() => {
        scanner.fieldKeyDown(event as unknown as ReactKeyboardEvent<HTMLInputElement>, restore);
    });
    return event;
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
    it('reads a scan while a check mark of the run card holds the focus, and does not tick it', () => {
        // «Р-27»: the card's ticks are buttons with role="checkbox"; a tapped
        // one keeps the keyboard focus (the ring on the screen).
        const onScan = vi.fn();
        const onTick = vi.fn();
        renderHook(() => useWedgeScanner({ enabled: true, onScan }));
        const box = document.createElement('button');
        box.setAttribute('role', 'checkbox');
        box.addEventListener('click', onTick);
        document.body.appendChild(box);
        box.focus();

        const enterWentThrough = burst('0000000017', box);

        expect(onScan).toHaveBeenCalledWith('0000000017', { slow: false });
        expect(enterWentThrough).toBe(false);
        expect(onTick).not.toHaveBeenCalled();
        box.remove();
    });

    it('reads a burst ending in Enter as one scan, and stops listening on unmount', () => {
        const onScan = vi.fn();
        const { unmount } = renderHook(() => useWedgeScanner({ enabled: true, onScan }));

        const enterWentThrough = burst('0000000017');

        expect(onScan).toHaveBeenCalledTimes(1);
        expect(onScan).toHaveBeenCalledWith('0000000017', { slow: false });
        // The Enter must not press whatever button still holds the focus.
        expect(enterWentThrough).toBe(false);

        unmount();
        vi.advanceTimersByTime(WEDGE_REPEAT_MS + 1);
        burst('0000000025');
        expect(onScan).toHaveBeenCalledTimes(1);
    });

    it('takes a burst with 150 ms pauses as a scan, and names the scanner slow («СК-6»)', () => {
        const onScan = vi.fn();
        const { result } = renderHook(() =>
            useWedgeScanner({ enabled: true, onScan, notices: true }),
        );

        const enterWentThrough = burst('0000000017', document.body, 150);

        expect(onScan).toHaveBeenCalledWith('0000000017', { slow: true });
        expect(enterWentThrough).toBe(false);
        expect(result.current.notice).toEqual({ kind: 'slow' });

        // The next scan at a scanner's own pace takes the word back.
        vi.advanceTimersByTime(WEDGE_REPEAT_MS);
        burst('0000000025');
        expect(onScan).toHaveBeenLastCalledWith('0000000025', { slow: false });
        expect(result.current.notice).toBeNull();
    });

    it('never reads pauses over 400 ms as a scan', () => {
        const onScan = vi.fn();
        renderHook(() => useWedgeScanner({ enabled: true, onScan, notices: true }));

        const enterWentThrough = burst('0000000017', document.body, WEDGE_SLOW_GAP_MS + 30);

        expect(onScan).not.toHaveBeenCalled();
        expect(enterWentThrough).toBe(true);
    });

    it('names a burst of two to five characters too short, and lets one key and an Enter pass', () => {
        const onScan = vi.fn();
        const { result } = renderHook(() =>
            useWedgeScanner({ enabled: true, onScan, notices: true }),
        );

        const shortEnter = burst('0017');
        expect(onScan).not.toHaveBeenCalled();
        expect(result.current.notice).toEqual({ kind: 'short', length: 4 });
        // A scanner that lost half a label must not press «Готово» with the rest.
        expect(shortEnter).toBe(false);

        vi.advanceTimersByTime(WEDGE_SLOW_GAP_MS + 1);
        expect(burst('7')).toBe(true);
        expect(result.current.notice).toEqual({ kind: 'short', length: 4 });
    });

    it('keeps no notice for a hook that did not ask for one', () => {
        const { result } = renderHook(() => useWedgeScanner({ enabled: true, onScan: vi.fn() }));

        burst('0017');
        expect(result.current.notice).toBeNull();
        vi.advanceTimersByTime(WEDGE_SLOW_GAP_MS + 1);
        burst('0000000017', document.body, 150);
        expect(result.current.notice).toBeNull();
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

    it('hands a burst caught in a field to every hook on the page, the field put back', () => {
        const station = vi.fn();
        const badge = vi.fn();
        const owner = renderHook(() => useWedgeScanner({ enabled: true, onScan: station }));
        renderHook(() => useWedgeScanner({ enabled: true, onScan: badge }));
        const input = document.createElement('input');
        input.value = '12';
        document.body.appendChild(input);
        const restore = vi.fn();

        for (const key of '0000000000000000000000017')
            fieldKey(owner.result.current, input, key, restore);
        const enter = fieldKey(owner.result.current, input, 'Enter', restore);

        expect(enter.preventDefault).toHaveBeenCalled();
        expect(restore).toHaveBeenCalledWith('12');
        expect(station).toHaveBeenCalledWith('0000000000000000000000017', { slow: false });
        expect(badge).toHaveBeenCalledWith('0000000000000000000000017', { slow: false });
        input.remove();
    });

    it('keeps the strict 120 ms rule in a field: slow typing there is a person', () => {
        const onScan = vi.fn();
        const { result } = renderHook(() => useWedgeScanner({ enabled: true, onScan }));
        const input = document.createElement('input');
        const restore = vi.fn();

        for (const key of '0000000017') {
            fieldKey(result.current, input, key, restore);
            vi.advanceTimersByTime(WEDGE_GAP_MS + 30);
        }
        const enter = fieldKey(result.current, input, 'Enter', restore);

        expect(onScan).not.toHaveBeenCalled();
        expect(enter.preventDefault).not.toHaveBeenCalled();
        expect(restore).not.toHaveBeenCalled();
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

describe('useWedgeScanner: a burst that never gets its Enter («О-4d»)', () => {
    beforeEach(() => {
        // The silence that ends such a burst is a timer, so the timers are
        // faked here as well as the clock.
        vi.useFakeTimers();
        vi.setSystemTime(new Date('2026-10-24T08:00:00Z'));
    });

    function keys(text: string): void {
        for (const key of text) fireEvent.keyDown(document.body, { key });
    }

    it('reports it after the pause that would start the buffer over', () => {
        const onScan = vi.fn();
        const onIncomplete = vi.fn();
        renderHook(() => useWedgeScanner({ enabled: true, onScan, onIncomplete }));

        keys('https://svarog.net.ua/w/sold_1');
        vi.advanceTimersByTime(WEDGE_SLOW_GAP_MS - 50);
        expect(onIncomplete).not.toHaveBeenCalled();
        vi.advanceTimersByTime(100);

        expect(onIncomplete).toHaveBeenCalledExactlyOnceWith('https://svarog.net.ua/w/sold_1');
        // The buffer was emptied: a late Enter is a stray key, not that scan.
        fireEvent.keyDown(document.body, { key: 'Enter' });
        expect(onScan).not.toHaveBeenCalled();
    });

    it('says nothing about a burst that ended in Enter, or one too short to be a label', () => {
        const onScan = vi.fn();
        const onIncomplete = vi.fn();
        renderHook(() => useWedgeScanner({ enabled: true, onScan, onIncomplete }));

        burst('0000000017');
        keys('ab');
        vi.advanceTimersByTime(WEDGE_SLOW_GAP_MS * 2);

        expect(onScan).toHaveBeenCalledTimes(1);
        expect(onIncomplete).not.toHaveBeenCalled();
    });

    it('names it as a notice on a work screen, until the next scan («СК-12»)', () => {
        const onScan = vi.fn();
        const { result } = renderHook(() =>
            useWedgeScanner({ enabled: true, onScan, notices: true }),
        );

        act(() => {
            keys('0000000017');
            vi.advanceTimersByTime(WEDGE_SLOW_GAP_MS + 50);
        });
        expect(result.current.notice).toEqual({ kind: 'no-enter', text: '0000000017' });
        expect(onScan).not.toHaveBeenCalled();

        act(() => {
            vi.advanceTimersByTime(WEDGE_REPEAT_MS);
            burst('0000000018');
        });
        expect(onScan).toHaveBeenCalledExactlyOnceWith('0000000018', { slow: false });
        expect(result.current.notice).toBeNull();
    });

    it('drops it without a word for a caller that did not ask, as before', () => {
        const onScan = vi.fn();
        renderHook(() => useWedgeScanner({ enabled: true, onScan }));

        keys('0000000017');
        vi.advanceTimersByTime(WEDGE_SLOW_GAP_MS * 2);
        fireEvent.keyDown(document.body, { key: 'Enter' });

        expect(onScan).not.toHaveBeenCalled();
    });
});
