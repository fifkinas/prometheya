import { describe, expect, it } from 'vitest';

import { caretAfterDigits, digitsOf, groupQuantity, quantityOf, totalWords } from './quantity';

/** The quantity field of «У-9a» (P-167 D2): digits only, grouped as typed. */
describe('quantity', () => {
    it('keeps digits only, without leading zeros, nine at most', () => {
        expect(digitsOf('0 2,7a00')).toBe('2700');
        expect(digitsOf('1234567890123')).toBe('123456789');
        // A typed zero stays a zero: the server's sentence refuses it, not the field.
        expect(digitsOf('000')).toBe('0');
    });

    it('groups through the product number format and reads it back', () => {
        expect(groupQuantity('2700')).toBe('2 700');
        expect(quantityOf('2 700')).toBe(2700);
        expect(quantityOf('')).toBeNull();
    });

    it('puts the caret after the same count of digits', () => {
        expect(caretAfterDigits('12 700', 2)).toBe(2);
        expect(caretAfterDigits('12 700', 3)).toBe(4);
    });

    it('words the total with plurals', () => {
        expect(totalWords(1, 2700)).toBe('Разом: 1 виріб · 2 700 шт');
        expect(totalWords(3, 2700)).toBe('Разом: 3 вироби · 2 700 шт');
        expect(totalWords(5, 10)).toBe('Разом: 5 виробів · 10 шт');
    });
});
