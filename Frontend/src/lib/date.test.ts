import { afterEach, describe, expect, it, vi } from 'vitest';

import { todayLocalISO } from './date';

afterEach(() => {
    vi.useRealTimers();
});

describe('todayLocalISO', () => {
    it('returns the local calendar date, zero-padded', () => {
        // Constructed with the local-time constructor on purpose: the whole
        // point of the helper is that the LOCAL date wins, not the UTC one.
        vi.useFakeTimers();
        vi.setSystemTime(new Date(2026, 0, 5, 0, 30, 0));

        expect(todayLocalISO()).toBe('2026-01-05');
    });

    it('does not slip to yesterday just after local midnight', () => {
        // In any zone ahead of UTC (Kyiv is UTC+2/+3), 00:30 local is still the
        // previous day in UTC — the exact minute the old toISOString() pattern
        // put a shift onto the wrong date.
        vi.useFakeTimers();
        vi.setSystemTime(new Date(2026, 7, 10, 0, 30, 0));

        const local = todayLocalISO();
        expect(local).toBe('2026-08-10');

        const offsetMin = new Date(2026, 7, 10, 0, 30, 0).getTimezoneOffset();
        if (offsetMin < 0) {
            // Zone ahead of UTC: prove the helper differs from the buggy pattern.
            const utcDate = new Date(2026, 7, 10, 0, 30, 0).toISOString().split('T')[0];
            expect(utcDate).toBe('2026-08-09');
        }
    });
});
