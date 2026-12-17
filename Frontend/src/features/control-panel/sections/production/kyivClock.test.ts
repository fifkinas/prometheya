import { describe, expect, it } from 'vitest';

import { kyivClock, kyivDate, kyivDayClock } from './kyivClock';

describe('kyivClock', () => {
    // 21:30 UTC on 03.10 is already 04.10 in Kyiv (UTC+3 in October): the
    // date a person reads must be the plant's, not the laptop's.
    const LATE = '2026-10-03T21:30:00Z';

    it('gives the Kyiv time of day', () => {
        expect(kyivClock(LATE)).toBe('00:30');
    });

    it('gives the Kyiv day and time for a list that spans days', () => {
        expect(kyivDayClock(LATE)).toBe('04.10 о 00:30');
    });

    it('gives the Kyiv date with the year for a fact that may be months old', () => {
        expect(kyivDate(LATE)).toBe('04.10.2026');
    });

    it('draws a dash for a missing moment and hands back what it cannot read', () => {
        expect(kyivDate(null)).toBe('-');
        expect(kyivClock(undefined)).toBe('-');
        expect(kyivDate('не дата')).toBe('не дата');
    });
});
