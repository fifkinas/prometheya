import type { BadgeSheet as IssuedSheet } from '@/api/admin.api';

/**
 * «Т-8»: the badges of one issued sheet, laid out for A4 the way an Avery
 * L7160 sheet is cut — 3 × 7 cards of 63,5 × 38,1 mm — so self-adhesive
 * sheets print without scissors and plain paper is cut along the thin lines.
 *
 * The page margins are L7160's own (15,15 mm top and bottom, 7,21 mm at the
 * sides, 2,54 mm between columns) rather than a round 10 mm: with 10 mm the
 * three columns would be half a millimetre wider than the paper allows and
 * every card would land off its label.
 */
export const CARDS_PER_PAGE = 21;

/** «Шевченко Тарас Петрович» → «Шевченко Т.П.», as the 30 × 20 sticker shortens it. */
export function badgeName(fullName: string): string {
    const [surname = '', ...rest] = fullName.trim().split(/\s+/);
    const initials = rest
        .filter(Boolean)
        .map((part) => `${part[0]}.`)
        .join('');
    return initials ? `${surname} ${initials}` : surname;
}

export type SheetItem = IssuedSheet['items'][number];

/** The items in pages of 21, the last one padded with empty slots: one person is the top-left card. */
export function sheetPages(items: readonly SheetItem[]): (SheetItem | null)[][] {
    const pages: (SheetItem | null)[][] = [];
    for (let start = 0; start < items.length; start += CARDS_PER_PAGE) {
        const page: (SheetItem | null)[] = items.slice(start, start + CARDS_PER_PAGE);
        while (page.length < CARDS_PER_PAGE) page.push(null);
        pages.push(page);
    }
    return pages;
}
