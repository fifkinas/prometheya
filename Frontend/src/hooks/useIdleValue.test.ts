import { act, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { useIdleValue } from './useIdleValue';

beforeEach(() => vi.useFakeTimers());
afterEach(() => vi.useRealTimers());

describe('useIdleValue', () => {
    it('holds the first value until the pause has passed', () => {
        const { result, rerender } = renderHook(({ v }) => useIdleValue(v, 1200), {
            initialProps: { v: '' },
        });

        rerender({ v: 'П' });
        act(() => void vi.advanceTimersByTime(1199));

        // Trailing edge only: a leading one would paint «П» instantly and then
        // change it, which is the flicker with an extra step in it.
        expect(result.current).toBe('');
    });

    it('settles on what was typed once the typing stops', () => {
        const { result, rerender } = renderHook(({ v }) => useIdleValue(v, 1200), {
            initialProps: { v: '' },
        });

        rerender({ v: 'Петренко Іван' });
        act(() => void vi.advanceTimersByTime(1200));

        expect(result.current).toBe('Петренко Іван');
    });

    it('never shows a half-typed name, however long the word is', () => {
        const { result, rerender } = renderHook(({ v }) => useIdleValue(v, 1200), {
            initialProps: { v: '' },
        });

        // A keystroke every 150 ms — ordinary typing, nowhere near the pause.
        for (const step of ['П', 'Пе', 'Пет', 'Петр', 'Петре']) {
            rerender({ v: step });
            act(() => void vi.advanceTimersByTime(150));
            expect(result.current).toBe('');
        }

        act(() => void vi.advanceTimersByTime(1200));
        expect(result.current).toBe('Петре');
    });
});
