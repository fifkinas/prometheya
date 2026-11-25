import { describe, expect, it } from 'vitest';

import { matchRank, rankMatches, searchKey } from './searchKey';

/** The search key of amendment B («У-9a»): case, spaces, hyphens and underscores dropped. */
describe('searchKey', () => {
    it('drops case, spaces, hyphens and underscores', () => {
        expect(searchKey(' PRO-3S4P_21700 eve50e ')).toBe('pro3s4p21700eve50e');
        expect(searchKey(null)).toBe('');
    });

    it('ranks a key that starts a hyphen part first, any other match second', () => {
        expect(matchRank('3s', 'PRO-3S4P-21700-EVE50E-01', [])).toBe(0);
        expect(matchRank('3s', 'PRO-13S4P-21700-EVE50E-01', [])).toBe(1);
        expect(matchRank('eve 50', 'PRO-3S4P-21700-EVE50E-01', [])).toBe(0);
        expect(matchRank('50pl', 'PRO-6S1P', ['EVE50PL'])).toBe(1);
        expect(matchRank('lg', 'PRO-3S4P-21700-EVE50E-01', ['Акумулятор 3S4P'])).toBeNull();
    });

    it('orders rank 0 before rank 1, each in natural order', () => {
        const names = [
            'PRO-13S4P-21700-EVE50E-01',
            'PRO-3S9P-21700-EVE50E-01',
            'PRO-3S10P-21700-EVE50E-01',
            'PRO-3S4P-21700-EVE50E-01',
        ];
        expect(rankMatches(names, '3s', (n) => n)).toEqual([
            'PRO-3S4P-21700-EVE50E-01',
            'PRO-3S9P-21700-EVE50E-01',
            'PRO-3S10P-21700-EVE50E-01',
            'PRO-13S4P-21700-EVE50E-01',
        ]);
        expect(rankMatches(names, '  ', (n) => n)).toEqual([]);
    });
});
