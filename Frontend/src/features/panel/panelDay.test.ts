import { describe, expect, it } from 'vitest';

import { dayWords, dayWordsShort, resolveDay, shiftDay, storeDay } from './panelDay';

// «Р-27m» (P-156 D2): nothing chosen is today; a choice drops at the turn of the day.
describe('the panel day', () => {
    it('follows today across midnight while nothing is chosen', () => {
        expect(resolveDay(null, '2026-11-17')).toBe('2026-11-17');
        expect(resolveDay(null, '2026-11-18')).toBe('2026-11-18');
    });

    it('keeps a chosen day for the rest of the day it was chosen on', () => {
        const chosen = storeDay('2026-11-16', '2026-11-17');

        expect(resolveDay(chosen, '2026-11-17')).toBe('2026-11-16');
    });

    it('drops a chosen day when the calendar day turns', () => {
        const chosen = storeDay('2026-11-16', '2026-11-17');

        expect(resolveDay(chosen, '2026-11-18')).toBe('2026-11-18');
    });

    it('stores nothing when today is picked, or a day after it', () => {
        expect(storeDay('2026-11-17', '2026-11-17')).toBeNull();
        expect(storeDay('2026-11-19', '2026-11-17')).toBeNull();
        expect(storeDay('', '2026-11-17')).toBeNull();
    });

    it('steps across a month end', () => {
        expect(shiftDay('2026-11-01', -1)).toBe('2026-10-31');
        expect(shiftDay('2026-10-31', 1)).toBe('2026-11-01');
    });

    it('says the day in words, with the year only when it is another year', () => {
        expect(dayWords('2026-11-16', '2026-11-17')).toBe('понеділок, 16 листопада');
        expect(dayWords('2025-12-31', '2026-01-02')).toBe('середа, 31 грудня 2025');
        expect(dayWordsShort('2026-11-16')).toBe('пн, 16.11');
    });
});
