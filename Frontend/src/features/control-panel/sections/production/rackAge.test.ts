import { describe, expect, it } from 'vitest';

import { ageText, stepText } from './rackAge';

const NOW = Date.parse('2026-09-26T12:00:00Z');
const before = (ms: number) => new Date(NOW - ms).toISOString();
const HOUR = 3600 * 1000;

describe('ageText', () => {
    it('says nothing when there is no moment', () => {
        expect(ageText(null, NOW)).toBeNull();
        expect(ageText('not a date', NOW)).toBeNull();
    });

    it('rounds down to whole hours under a day and whole days after', () => {
        expect(ageText(before(20 * 60 * 1000), NOW)).toBe('менше години');
        expect(ageText(before(5.9 * HOUR), NOW)).toBe('5 год');
        expect(ageText(before(3.5 * 24 * HOUR), NOW)).toBe('3 дн');
    });

    it('reads a clock a little ahead of the server as no time at all', () => {
        expect(ageText(new Date(NOW + 60_000).toISOString(), NOW)).toBe('менше години');
    });
});

describe('stepText', () => {
    it('names seconds, minutes, hours with minutes, and days', () => {
        expect(stepText(40)).toBe('+40 с');
        expect(stepText(240)).toBe('+4 хв');
        expect(stepText(3600)).toBe('+1 год');
        expect(stepText(4800)).toBe('+1 год 20 хв');
        expect(stepText(3 * 86400 + 5)).toBe('+3 дн');
    });
});
