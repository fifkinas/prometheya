import { describe, expect, it } from 'vitest';

import { plural } from './plural';

describe('plural', () => {
    const day = (n: number) => plural(n, 'день', 'дні', 'днів');

    it('picks the singular for one', () => {
        expect(day(1)).toBe('день');
        expect(day(21)).toBe('день');
        expect(day(101)).toBe('день');
    });

    it('picks the few form for two through four', () => {
        expect(day(2)).toBe('дні');
        expect(day(4)).toBe('дні');
        expect(day(22)).toBe('дні');
    });

    it('picks the many form for five and up', () => {
        expect(day(0)).toBe('днів');
        expect(day(5)).toBe('днів');
        expect(day(20)).toBe('днів');
    });

    it('treats the teens as the exception they are', () => {
        // The whole reason this function exists rather than a check on the last
        // digit: 11..14 end in 1..4 and still take the many form.
        expect(day(11)).toBe('днів');
        expect(day(12)).toBe('днів');
        expect(day(13)).toBe('днів');
        expect(day(14)).toBe('днів');
        expect(day(111)).toBe('днів');
    });
});
