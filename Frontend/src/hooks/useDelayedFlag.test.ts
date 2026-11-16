import { act, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { useDelayedFlag } from './useDelayedFlag';

describe('useDelayedFlag (180, 320)', () => {
    beforeEach(() => vi.useFakeTimers());
    afterEach(() => vi.useRealTimers());

    const mount = (active: boolean) =>
        renderHook(({ on }) => useDelayedFlag(on, 180, 320), { initialProps: { on: active } });

    it('raises no flag for a wait shorter than 180 ms', () => {
        const { result, rerender } = mount(true);
        act(() => {
            vi.advanceTimersByTime(179);
        });
        expect(result.current).toBe(false);
        rerender({ on: false });
        act(() => {
            vi.advanceTimersByTime(1000);
        });
        expect(result.current).toBe(false);
    });

    it('raises the flag once the wait has lasted 180 ms', () => {
        const { result } = mount(true);
        act(() => {
            vi.advanceTimersByTime(180);
        });
        expect(result.current).toBe(true);
    });

    it('keeps a raised flag for at least 320 ms when the wait ends at once', () => {
        const { result, rerender } = mount(true);
        act(() => {
            vi.advanceTimersByTime(180);
        });
        expect(result.current).toBe(true);
        // The data lands 20 ms after the skeleton appeared.
        act(() => {
            vi.advanceTimersByTime(20);
        });
        rerender({ on: false });
        act(() => {
            vi.advanceTimersByTime(299);
        });
        expect(result.current).toBe(true);
        act(() => {
            vi.advanceTimersByTime(1);
        });
        expect(result.current).toBe(false);
    });

    it('drops a flag that has been up longer than 320 ms as soon as the wait ends', () => {
        const { result, rerender } = mount(true);
        act(() => {
            vi.advanceTimersByTime(180 + 500);
        });
        rerender({ on: false });
        act(() => {
            vi.advanceTimersByTime(0);
        });
        expect(result.current).toBe(false);
    });

    it('never raises a flag that was not asked for', () => {
        const { result } = mount(false);
        act(() => {
            vi.advanceTimersByTime(1000);
        });
        expect(result.current).toBe(false);
    });
});
