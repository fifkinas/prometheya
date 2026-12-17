import { describe, expect, it } from 'vitest';

import type { StationBattery } from '@/api/production.api';

import { paginate, productCells, type ProductCell } from './deskProductColumns';

function battery(id: string, manufacturer: string | null, cellCode: string | null): StationBattery {
    return {
        id,
        name: `PRO-${id}`,
        norm: 100,
        weight: null,
        manufacturer,
        cell_code: cellCode,
        display_name: null,
        norm_weld: null,
    };
}

/** A column as the reader sees it: «#group» for a head, the id for a product. */
function said(column: ProductCell[]): string[] {
    return column.map((cell) => (cell.kind === 'head' ? `#${cell.group}` : cell.battery.id));
}

const HEAD = 40;
const ROW = 50;

describe('the desk product list in two columns (P-217 W6, picture 04)', () => {
    it('puts the second maker in the right column, not under the first', () => {
        const cells = productCells([battery('a1', '50S', null), battery('b1', 'EVE', 'EVE50E')]);
        const pages = paginate(cells, 600, HEAD, ROW);
        expect(pages).toHaveLength(1);
        expect(pages.map((page) => page.map(said))[0]).toEqual([
            ['#50S', 'a1'],
            ['#EVE', 'b1'],
        ]);
    });

    it('does the same before the box is measured', () => {
        const cells = productCells([battery('a1', '50S', null), battery('b1', 'EVE', null)]);
        expect(paginate(cells, null, HEAD, ROW).map((page) => page.map(said))[0]).toEqual([
            ['#50S', 'a1'],
            ['#EVE', 'b1'],
        ]);
    });

    it('packs a third maker under the second in the right column', () => {
        const cells = productCells([
            battery('a1', '50S', null),
            battery('b1', 'EVE', null),
            battery('c1', 'Samsung', null),
        ]);
        expect(paginate(cells, 600, HEAD, ROW).map((page) => page.map(said))[0]).toEqual([
            ['#50S', 'a1'],
            ['#EVE', 'b1', '#Samsung', 'c1'],
        ]);
    });

    it('carries a long group on with its head repeated', () => {
        // 40 + 4 × 50 = 240: four products fit under the head, the fifth moves on.
        const list = ['a1', 'a2', 'a3', 'a4', 'a5'].map((id) => battery(id, '50S', null));
        const pages = paginate(productCells(list), 240, HEAD, ROW);
        expect(pages.map((page) => page.map(said))[0]).toEqual([
            ['#50S', 'a1', 'a2', 'a3', 'a4'],
            ['#50S', 'a5'],
        ]);
    });

    it('starts a new page with a maker of its own on the left', () => {
        const list = [
            battery('a1', '50S', null),
            battery('b1', 'EVE', null),
            battery('b2', 'EVE', null),
            battery('b3', 'EVE', null),
            battery('b4', 'EVE', null),
            battery('c1', 'Samsung', null),
        ];
        const pages = paginate(productCells(list), 240, HEAD, ROW);
        expect(pages.map((page) => page.map(said))).toEqual([
            [
                ['#50S', 'a1'],
                ['#EVE', 'b1', 'b2', 'b3', 'b4'],
            ],
            [['#Samsung', 'c1']],
        ]);
    });

    it('groups by the cell code when the maker is not filled', () => {
        const cells = productCells([battery('a1', null, '50S'), battery('b1', null, null)]);
        expect(cells.filter((cell) => cell.kind === 'head').map((cell) => cell.key)).toEqual([
            'head:50S',
            'head:без комірок',
        ]);
    });
});
