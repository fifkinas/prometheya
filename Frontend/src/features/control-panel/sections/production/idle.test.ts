import { describe, expect, it } from 'vitest';

import { idleText } from './idle';

describe('idleText', () => {
    it('says minutes, hours, and hours with minutes the way the Telegram notice does', () => {
        expect(idleText(45)).toBe('45 хв');
        expect(idleText(120)).toBe('2 год');
        expect(idleText(200)).toBe('3 год 20 хв');
    });

    it('never reads a negative or a fractional minute', () => {
        expect(idleText(-5)).toBe('0 хв');
        expect(idleText(59.9)).toBe('59 хв');
    });
});
