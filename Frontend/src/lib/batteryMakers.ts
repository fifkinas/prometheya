/** The heading a card with no cell, or a cell the directory has lost, sits under. */
export const NO_MAKER = 'Інші';

export interface MakerGroup<T> {
    maker: string;
    items: T[];
}

/**
 * Battery cards cut into groups by the maker of their cell («Р-3»).
 *
 * Eighteen cards in one flat list ordered by article is a list read with a
 * finger on the screen: the modifications of one cell sit apart because their
 * articles differ in the middle, and the newest card lands wherever the
 * alphabet puts it. So: the maker is the heading, its cards are sorted by cell
 * code so one cell's modifications are adjacent, and inside a cell the id
 * orders them — ids are minted in order, so the newest card of a cell is the
 * last one, which is where the director looks for what he just added.
 *
 * Group order is by card count, biggest first, because the maker the plant
 * builds most of is the one searched most often; «Інші» is last whatever its
 * count, since it is not a maker but the absence of one.
 *
 * One rule for the catalogue («Моделі») and the print tab («Друк → Батареї»,
 * «Р-19»), so a battery sits under the same heading on both screens. The
 * caller says where the maker comes from: the catalogue looks it up in the
 * cell directory, the print list carries it on the row.
 */
export function groupByMaker<T extends { id: number; cell_code?: string | null | undefined }>(
    cards: T[],
    makerOf: (card: T) => string | null | undefined,
): MakerGroup<T>[] {
    const byMaker = new Map<string, T[]>();
    for (const card of cards) {
        const maker = makerOf(card) || NO_MAKER;
        const bucket = byMaker.get(maker);
        if (bucket) bucket.push(card);
        else byMaker.set(maker, [card]);
    }

    for (const items of byMaker.values()) {
        items.sort(
            (a, b) => (a.cell_code ?? '').localeCompare(b.cell_code ?? '', 'uk') || a.id - b.id,
        );
    }

    return [...byMaker.entries()]
        .map(([maker, items]) => ({ maker, items }))
        .sort((a, b) => {
            if (a.maker === NO_MAKER) return 1;
            if (b.maker === NO_MAKER) return -1;
            return b.items.length - a.items.length || a.maker.localeCompare(b.maker, 'uk');
        });
}

/** Whether a search finds any of a card's fields, ignoring case and outer spaces. */
export const matchesQuery = (query: string, fields: (string | null | undefined)[]): boolean => {
    const needle = query.trim().toLowerCase();
    return needle === '' || fields.some((field) => (field ?? '').toLowerCase().includes(needle));
};
