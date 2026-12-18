import { describe, expect, it } from 'vitest';

import {
    inputFromKopecks,
    kopecksFromInput,
    money,
    moneyFromKopecks,
    moneyInput,
    perHour,
    ratePair,
} from './money';

// The bytes are the point: a hard space between the groups and before the
// sign, a comma before kopecks, a true minus. Written as escapes so a reader
// sees which space is which.
const NBSP = '\u00A0';

describe('moneyFromKopecks — the one rendering path', () => {
    it.each([
        [0, `0${NBSP}₴`],
        [4500, `45${NBSP}₴`],
        [3750, `37,50${NBSP}₴`],
        [150000, `1${NBSP}500${NBSP}₴`],
        [1248000, `12${NBSP}480${NBSP}₴`],
        [158320000, `1${NBSP}583${NBSP}200${NBSP}₴`],
        [7, `0,07${NBSP}₴`],
        [-3750, `\u221237,50${NBSP}₴`],
    ])('%i kopecks read «%s»', (kopecks, text) => {
        expect(moneyFromKopecks(kopecks)).toBe(text);
    });

    it('reads a value that is not a number as a dash, never «NaN ₴»', () => {
        expect(moneyFromKopecks(Number.NaN)).toBe('-');
    });
});

describe('money — hryvnias from the payroll reads', () => {
    it('writes a whole sum without kopecks', () => {
        expect(money(12480)).toBe(`12${NBSP}480${NBSP}₴`);
        expect(money(1125)).toBe(`1${NBSP}125${NBSP}₴`);
    });

    it('writes kopecks when the hours leave some', () => {
        // 0,25 h × 150 ₴ — the shape a quarter-hour shift produces.
        expect(money(37.5)).toBe(`37,50${NBSP}₴`);
    });

    it('rounds a float from the wire to the kopeck a person would write', () => {
        expect(money(0.1 + 0.2)).toBe(`0,30${NBSP}₴`);
    });

    it('reads a null that slipped past the schema as a dash', () => {
        expect(money(Number.NaN)).toBe('-');
        expect(money(Number.POSITIVE_INFINITY)).toBe('-');
    });
});

describe('ratePair — the two hourly rates', () => {
    it('shares one sign and one unit between the two', () => {
        expect(ratePair(180, 150)).toBe(`180${NBSP}/${NBSP}150${NBSP}₴/год`);
    });

    it('keeps a fractional rate to the kopeck', () => {
        expect(ratePair(5.35, 4)).toBe(`5,35${NBSP}/${NBSP}4${NBSP}₴/год`);
    });
});

describe('perHour — one hourly rate («Щ»)', () => {
    it('writes the amount with the unit', () => {
        expect(perHour(180)).toBe(`180${NBSP}₴/год`);
        expect(perHour(162.5)).toBe(`162,50${NBSP}₴/год`);
    });

    it('writes a dash for a value that is not a number', () => {
        expect(perHour(Number.NaN)).toBe('-');
    });
});

describe('the bonus field codec', () => {
    it('keeps digits and at most two decimals, a dot read as a comma', () => {
        expect(moneyInput('20.505 грн')).toBe('20,50');
        expect(moneyInput('12')).toBe('12');
    });

    it('carries hryvnia to kopecks without a float in the way', () => {
        // `0.07 * 100` is 7.000000000000001 in this language, and a currency
        // that rounds on the way in is how a fortnight's total ends a kopeck
        // away from the sum of its days.
        expect(kopecksFromInput('0,07')).toBe(7);
        expect(kopecksFromInput('20,50')).toBe(2050);
        expect(kopecksFromInput('12')).toBe(1200);
        expect(kopecksFromInput('')).toBeNull();
    });

    it('shows kopecks back only when there are any, with no sign and no grouping', () => {
        expect(inputFromKopecks(2050)).toBe('20,50');
        expect(inputFromKopecks(1200)).toBe('12');
        expect(inputFromKopecks(7)).toBe('0,07');
        expect(inputFromKopecks(150000)).toBe('1500');
    });
});
