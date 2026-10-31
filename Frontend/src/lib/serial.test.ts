import { describe, expect, it } from 'vitest';

import {
    NOT_A_SERIAL,
    badCheckDigit,
    isWellformedSerial,
    luhnDigit,
    padSerial,
    readTypedSerial,
    serialForPeople,
    serialNeedle,
    shortSerial,
} from './serial';

/** `mint_serial` in `core/serials.py`: nine zero-padded digits and the check digit. */
function mint(n: number): string {
    const body = String(n).padStart(9, '0');
    return body + luhnDigit(body);
}

describe('the pack number in two forms («З-12»)', () => {
    it('computes the textbook Luhn digit, as the server does', () => {
        expect(luhnDigit('7992739871')).toBe('3');
        expect(mint(1)).toBe('0000000018');
        expect(isWellformedSerial('0000002808')).toBe(true);
        expect(isWellformedSerial('0000002809')).toBe(false);
    });

    it('keeps the check digit when the leading zeros go', () => {
        for (const n of [1, 2, 9, 10, 28, 101, 280, 12_345, 424_242, 99_999_999, 999_999_999]) {
            const serial = mint(n);
            expect(luhnDigit(String(n))).toBe(serial.slice(-1));
            expect(padSerial(shortSerial(serial))).toBe(serial);
        }
    });

    it('drops the leading zeros and nothing else', () => {
        expect(shortSerial('0000002808')).toBe('2808');
        expect(shortSerial('1000000006')).toBe('1000000006');
        expect(() => shortSerial('0000000000')).toThrow();
        expect(() => shortSerial('2808')).toThrow();
    });

    it('shows «№ 2808» with a non-breaking space, and a refused read as it was read', () => {
        expect(serialForPeople('0000002808')).toBe('№\u00a02808');
        expect(serialForPeople('0000000000')).toBe('0000000000');
        expect(serialForPeople('12ab')).toBe('12ab');
        expect(serialForPeople('')).toBe('');
    });

    it.each(['2808', '№ 2808', '№2808', ' 28 08 ', '№\u00a02808', '0000002808', '002808'])(
        'pads the typed «%s» to the ten digits',
        (typed) => {
            expect(padSerial(typed)).toBe('0000002808');
        },
    );

    it.each(['', '№', '12345678901', '28a8', '2808№', '№№2808', '٢٨٠٨', '-2808'])(
        'refuses «%s» in the server’s sentence',
        (typed) => {
            expect(readTypedSerial(typed)).toEqual({ refusal: NOT_A_SERIAL });
            expect(padSerial(typed)).toBeNull();
        },
    );

    it('turns a search for «№ 2808» into the ten digits the journal stores', () => {
        expect(serialNeedle('№ 2808')).toBe('0000002808');
        expect(serialNeedle(' №2808 ')).toBe('0000002808');
        expect(serialNeedle('2808')).toBeNull();
        expect(serialNeedle('Скан')).toBeNull();
        expect(serialNeedle('№ 12345678901')).toBeNull();
    });

    it('names a wrong check digit as the server does', () => {
        expect(readTypedSerial('№ 2809')).toEqual({ refusal: badCheckDigit('2809') });
    });
});
