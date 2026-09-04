import { afterEach, describe, expect, it, vi } from 'vitest';

import { todayKyivISO, todayLocalISO } from './date';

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

/**
 * The worker cabinet runs on personal phones, which roam timezones and carry
 * whatever clock their owner set; the server's day is always Kyiv's and it
 * refuses a later one outright. These fix the instant a device an hour east of
 * Kyiv would have asked for tomorrow.
 */
describe('todayKyivISO', () => {
    it('gives Kyiv the calendar date, zero-padded, whatever the device runs', () => {
        // 21:30 UTC on 09.08 is 00:30 on 10.08 in Kyiv (UTC+3 in summer).
        vi.useFakeTimers();
        vi.setSystemTime(new Date('2026-08-09T21:30:00Z'));

        expect(todayKyivISO()).toBe('2026-08-10');
    });

    it('stays on today when a phone an hour east has already turned over', () => {
        // 22:10 UTC on 09.08 is 01:10 on 10.08 in Kyiv and 02:10 on 10.08 in
        // Tbilisi — but at 20:10 UTC the two disagree, and that is the window
        // the cabinet used to ask for a day the server had not reached.
        vi.useFakeTimers();
        vi.setSystemTime(new Date('2026-08-09T20:10:00Z'));

        expect(todayKyivISO()).toBe('2026-08-09');
        expect(
            new Intl.DateTimeFormat('en-CA', {
                timeZone: 'Asia/Tbilisi',
                year: 'numeric',
                month: '2-digit',
                day: '2-digit',
            }).format(new Date()),
        ).toBe('2026-08-10');
    });

    it('zero-pads a single-digit month and day', () => {
        vi.useFakeTimers();
        vi.setSystemTime(new Date('2026-01-05T12:00:00Z'));

        expect(todayKyivISO()).toBe('2026-01-05');
    });
});
