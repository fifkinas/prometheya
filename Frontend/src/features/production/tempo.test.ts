import { describe, expect, it } from 'vitest';

import { perPack, spanText, tempoText } from './tempo';

describe('the tempo in words', () => {
    it('reads a pack under a minute in seconds and the rest in minutes with a comma', () => {
        expect(tempoText(45)).toBe('45 с');
        expect(tempoText(252)).toBe('4,2 хв');
        expect(tempoText(1200)).toBe('20,0 хв');
        expect(perPack(252)).toBe('4,2 хв/шт');
    });

    it('reads a break in whole minutes, and in hours past sixty', () => {
        expect(spanText(1920)).toBe('32 хв');
        expect(spanText(3600)).toBe('1 год');
        expect(spanText(3900)).toBe('1 год 5 хв');
    });
});
