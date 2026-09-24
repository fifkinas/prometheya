import { describe, expect, it } from 'vitest';

import { NO_MAKER, groupByMaker, matchesQuery } from './batteryMakers';

interface Card {
    id: number;
    cell_code: string | null;
    maker: string | null;
}

const card = (id: number, cell_code: string | null, maker: string | null): Card => ({
    id,
    cell_code,
    maker,
});

describe('groupByMaker', () => {
    it('puts the maker with the most cards first and the cards with no maker last', () => {
        const groups = groupByMaker(
            [
                card(1, null, null),
                card(2, '50S', 'Samsung'),
                card(3, 'EVE50E', 'EVE'),
                card(4, 'EVE40P', 'EVE'),
            ],
            (c) => c.maker,
        );

        expect(groups.map((g) => g.maker)).toEqual(['EVE', 'Samsung', NO_MAKER]);
    });

    it('keeps «Інші» last even when it is the biggest group', () => {
        const groups = groupByMaker(
            [card(1, null, null), card(2, null, null), card(3, '50S', 'Samsung')],
            (c) => c.maker,
        );

        expect(groups.map((g) => g.maker)).toEqual(['Samsung', NO_MAKER]);
    });

    it("sets one cell's modifications side by side, the newest last", () => {
        const groups = groupByMaker(
            [card(9, 'EVE50E', 'EVE'), card(3, 'EVE40P', 'EVE'), card(5, 'EVE50E', 'EVE')],
            (c) => c.maker,
        );

        expect(groups[0]?.items.map((c) => c.id)).toEqual([3, 5, 9]);
    });

    it('breaks a tie in size by the maker name', () => {
        const groups = groupByMaker(
            [card(1, '50S', 'Samsung'), card(2, 'EVE50E', 'EVE')],
            (c) => c.maker,
        );

        expect(groups.map((g) => g.maker)).toEqual(['EVE', 'Samsung']);
    });
});

describe('matchesQuery', () => {
    it('finds a piece of any field, ignoring case and outer spaces', () => {
        expect(matchesQuery('  eve50 ', ['PRO-6S3P-21700-EVE50E-01', null])).toBe(true);
        expect(matchesQuery('molicel', ['PRO-6S3P-21700-EVE50E-01', 'EVE'])).toBe(false);
    });

    it('lets everything through an empty search', () => {
        expect(matchesQuery('   ', [null])).toBe(true);
    });
});
