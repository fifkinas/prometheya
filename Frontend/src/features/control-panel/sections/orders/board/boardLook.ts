/**
 * How wide the board has to be to stand as a table («ЗВ-9»).
 *
 * A queue whose orders tick one stage needs far less than one that counts all
 * five, so the threshold follows the columns: under it every row is a card of
 * named counts, above it a table, and wider still «Виконано» leaves the first
 * cell for a column of its own. The widths are the board's own (a container),
 * not the window's: the sidebar may be open or folded.
 */

/** Up to «Замовлено», one stage, «Відправлено», «На полиці», «Залишилось» and one more. */
const FEW_COLUMNS = 6;

export interface BoardLook {
    table: string;
    head: string;
    body: string;
    foot: string;
    row: string;
    first: string;
    cell: string;
    /** «Залишилось»: a line of its own in a card, with its words beside the number. */
    owed: string;
    /** A cell with nothing in it: no line of the card, an empty cell of the table. */
    emptyCell: string;
    /** The column's name inside a card. */
    cellLabel: string;
    done: string;
    doneHead: string;
    /** The bar inside the first cell, while it has no column. */
    doneFold: string;
    term: string;
    termState: string;
    today: string;
    /** A cell across the whole row. */
    wide: string;
}

const CARD_ROW = 'grid grid-cols-2 gap-x-6 gap-y-1 border-b border-line py-3';
const CARD_FIRST = 'col-span-2 min-w-0 text-left font-normal';
const CARD_CELL = 'flex flex-wrap items-baseline justify-between gap-x-2';
const CARD_WIDE = 'col-span-2 flex flex-wrap items-baseline gap-x-2 text-left';

// Written out twice, because Tailwind reads class names from the text.
const FEW: BoardLook = {
    table: 'block w-full border-collapse text-sm @min-[56rem]:table',
    head: 'hidden @min-[56rem]:table-header-group',
    body: 'block @min-[56rem]:table-row-group',
    foot: 'block @min-[56rem]:table-footer-group',
    row: `${CARD_ROW} @min-[56rem]:table-row`,
    first: `${CARD_FIRST} @min-[56rem]:table-cell @min-[56rem]:w-full @min-[56rem]:max-w-0 @min-[56rem]:py-2 @min-[56rem]:pr-3 @min-[56rem]:align-top`,
    cell: `${CARD_CELL} @min-[56rem]:table-cell @min-[56rem]:px-1.5 @min-[56rem]:py-2 @min-[56rem]:text-right @min-[56rem]:align-top`,
    owed: `${CARD_WIDE} @min-[56rem]:table-cell @min-[56rem]:px-1.5 @min-[56rem]:py-2 @min-[56rem]:text-right @min-[56rem]:align-top`,
    emptyCell: 'hidden @min-[56rem]:table-cell',
    cellLabel: 'text-ink-muted @min-[56rem]:hidden',
    done: 'hidden @min-[68rem]:table-cell @min-[68rem]:min-w-28 @min-[68rem]:py-2 @min-[68rem]:pr-3 @min-[68rem]:align-top',
    doneHead: 'hidden py-2 pr-3 @min-[68rem]:table-cell',
    doneFold: 'mt-1.5 block max-w-60 pl-[26px] @min-[68rem]:hidden',
    term: `${CARD_WIDE} @min-[56rem]:table-cell @min-[56rem]:py-2 @min-[56rem]:pr-1.5 @min-[56rem]:pl-3 @min-[56rem]:align-top @min-[56rem]:whitespace-nowrap`,
    termState: '@min-[56rem]:block',
    today: `${CARD_WIDE} @min-[56rem]:table-cell @min-[56rem]:min-w-30 @min-[56rem]:py-2 @min-[56rem]:pl-1.5 @min-[56rem]:text-right @min-[56rem]:align-top`,
    wide: 'col-span-2 block min-w-0 @min-[56rem]:table-cell @min-[56rem]:py-2',
};
const MANY: BoardLook = {
    table: 'block w-full border-collapse text-sm @min-[66rem]:table',
    head: 'hidden @min-[66rem]:table-header-group',
    body: 'block @min-[66rem]:table-row-group',
    foot: 'block @min-[66rem]:table-footer-group',
    row: `${CARD_ROW} @min-[66rem]:table-row`,
    first: `${CARD_FIRST} @min-[66rem]:table-cell @min-[66rem]:w-full @min-[66rem]:max-w-0 @min-[66rem]:py-2 @min-[66rem]:pr-3 @min-[66rem]:align-top`,
    cell: `${CARD_CELL} @min-[66rem]:table-cell @min-[66rem]:px-1.5 @min-[66rem]:py-2 @min-[66rem]:text-right @min-[66rem]:align-top`,
    owed: `${CARD_WIDE} @min-[66rem]:table-cell @min-[66rem]:px-1.5 @min-[66rem]:py-2 @min-[66rem]:text-right @min-[66rem]:align-top`,
    emptyCell: 'hidden @min-[66rem]:table-cell',
    cellLabel: 'text-ink-muted @min-[66rem]:hidden',
    done: 'hidden @min-[84rem]:table-cell @min-[84rem]:min-w-28 @min-[84rem]:py-2 @min-[84rem]:pr-3 @min-[84rem]:align-top',
    doneHead: 'hidden py-2 pr-3 @min-[84rem]:table-cell',
    doneFold: 'mt-1.5 block max-w-60 pl-[26px] @min-[84rem]:hidden',
    term: `${CARD_WIDE} @min-[66rem]:table-cell @min-[66rem]:py-2 @min-[66rem]:pr-1.5 @min-[66rem]:pl-3 @min-[66rem]:align-top @min-[66rem]:whitespace-nowrap`,
    termState: '@min-[66rem]:block',
    today: `${CARD_WIDE} @min-[66rem]:table-cell @min-[66rem]:min-w-30 @min-[66rem]:py-2 @min-[66rem]:pl-1.5 @min-[66rem]:text-right @min-[66rem]:align-top`,
    wide: 'col-span-2 block min-w-0 @min-[66rem]:table-cell @min-[66rem]:py-2',
};

export const boardLook = (columns: number): BoardLook => (columns <= FEW_COLUMNS ? FEW : MANY);
