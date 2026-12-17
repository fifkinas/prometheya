import type { StationBattery } from '@/api/production.api';

/**
 * «Р-27w-1» (P-217 W6, picture 04): how the product list falls into the
 * desk's two columns. Kept apart from `DeskProducts.tsx` so the component
 * file exports components only (fast refresh) and the rule has its own test.
 */

export type ProductCell =
    | { kind: 'head'; group: string; key: string }
    | { kind: 'row'; battery: StationBattery; key: string };

/** The cell maker a product's column is grouped by (fork 4, ★): the maker, else the cell code. */
export function groupOf(battery: StationBattery): string {
    const maker = battery.manufacturer?.trim();
    if (maker) return maker;
    const code = battery.cell_code?.trim();
    return code ? code : 'без комірок';
}

/** Heads and rows in the list's order: each group's head, then its products. */
export function productCells(batteries: StationBattery[]): ProductCell[] {
    const groups = new Map<string, StationBattery[]>();
    for (const battery of batteries) {
        const key = groupOf(battery);
        groups.set(key, [...(groups.get(key) ?? []), battery]);
    }
    return [...groups.entries()].flatMap(([group, list]) => [
        { kind: 'head' as const, group, key: `head:${group}` },
        ...list.map((battery) => ({ kind: 'row' as const, battery, key: battery.id })),
    ]);
}

/**
 * Lay the cells into columns of `height` px, two columns a page.
 *
 * The picture puts one maker on the left and the next on the right, so a
 * group's head that arrives in a page's left column after other rows starts
 * the right column instead of packing under them; in the right column groups
 * pack one under another. A head never ends a column, and a group carried
 * into the next column repeats its head, so every column says whose cells it
 * lists. Before the box is measured (`height` null) nothing breaks by height.
 */
export function paginate(
    cells: ProductCell[],
    height: number | null,
    head: number,
    row: number,
): ProductCell[][][] {
    const limit = height ?? Number.POSITIVE_INFINITY;
    const columns: ProductCell[][] = [];
    let column: ProductCell[] = [];
    let used = 0;
    let group: string | null = null;
    const close = () => {
        columns.push(column);
        column = [];
        used = 0;
    };
    for (const cell of cells) {
        if (cell.kind === 'head') {
            group = cell.group;
            if (column.length > 0 && columns.length % 2 === 0) close();
        }
        const need = cell.kind === 'head' ? head + row : row;
        if (used + need > limit && column.length > 0) {
            close();
            if (cell.kind === 'row' && group !== null) {
                column.push({ kind: 'head', group, key: `${group}:again:${cell.key}` });
                used += head;
            }
        }
        column.push(cell);
        used += cell.kind === 'head' ? head : row;
    }
    if (column.length > 0) columns.push(column);
    const pages: ProductCell[][][] = [];
    for (let i = 0; i < columns.length; i += 2) pages.push(columns.slice(i, i + 2));
    return pages.length > 0 ? pages : [[[]]];
}
