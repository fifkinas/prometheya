/**
 * How a typed search meets an article («У-9a», P-167 amendment B, 25.11.2026).
 *
 * The partner types «3s6p 21700» and means «PRO-3S6P-21700-50S-01»: case,
 * spaces, hyphens and underscores carry nothing, so both sides drop them
 * before they are compared. One module and not a copy per picker — the table
 * picker of plan P-161 ranks its matches by the same two ranks.
 *
 * - rank 0: the key starts the article at a part boundary (parts are cut at
 *   hyphens, so «PRO-» is a boundary and «3s6p» finds «PRO-3S6P-…»);
 * - rank 1: every other match — the key anywhere in the article, in the plain
 *   name, in the cell code.
 *
 * Inside a rank the articles stand in natural order: 3S4P, 3S6P, 3S9P before
 * 13S4P.
 */

/** «PRO-3S6P 21700_x» → «pro3s6p21700x»: what both sides of a search are reduced to. */
export function searchKey(text: string | null | undefined): string {
    return (text ?? '').toLowerCase().replace(/[\s\-_]+/g, '');
}

/** Where each hyphen-cut part of an article starts inside its search key. */
function partStarts(article: string): number[] {
    const starts: number[] = [];
    let offset = 0;
    for (const part of article.split('-')) {
        const key = searchKey(part);
        if (key) starts.push(offset);
        offset += key.length;
    }
    return starts;
}

/**
 * 0, 1, or null for no match. `article` is the name a person types from; the
 * `others` (a plain name, a cell code) only ever match at rank 1.
 */
export function matchRank(
    query: string,
    article: string,
    others: readonly (string | null | undefined)[] = [],
): 0 | 1 | null {
    const key = searchKey(query);
    if (!key) return 1;
    const target = searchKey(article);
    if (partStarts(article).some((start) => target.startsWith(key, start))) return 0;
    if (target.includes(key)) return 1;
    return others.some((field) => searchKey(field).includes(key)) ? 1 : null;
}

const NATURAL = new Intl.Collator('uk', { numeric: true, sensitivity: 'base' });

/** Natural order of two articles: «3S9P» before «13S4P». */
export const naturalCompare = (a: string, b: string): number => NATURAL.compare(a, b);

/**
 * The items a query finds, rank 0 first, each rank in natural order of the
 * article. An empty query finds nothing here: what an empty search lists is
 * the caller's to say (the order form lists every card by maker).
 */
export function rankMatches<T>(
    items: readonly T[],
    query: string,
    article: (item: T) => string,
    others: (item: T) => readonly (string | null | undefined)[] = () => [],
): T[] {
    if (!searchKey(query)) return [];
    const ranked: { item: T; rank: 0 | 1 }[] = [];
    for (const item of items) {
        const rank = matchRank(query, article(item), others(item));
        if (rank !== null) ranked.push({ item, rank });
    }
    return ranked
        .sort((a, b) => a.rank - b.rank || naturalCompare(article(a.item), article(b.item)))
        .map(({ item }) => item);
}
