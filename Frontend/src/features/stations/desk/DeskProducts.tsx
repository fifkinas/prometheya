import { Fragment, useState } from 'react';

import type { StationBattery } from '@/api/production.api';

import { DeskButton } from './DeskButton';
import { useBoxHeight, vminPx } from './deskLayout';
import { moreProducts, pageRange } from './deskText';

interface DeskProductsProps {
    batteries: StationBattery[];
    /** The list's own sentence instead of rows: loading or refused. */
    message: string | null;
    /** The plant's current product and the table's last one, tagged in the list. */
    currentId: string | null;
    lastId: string | null;
    onPick: (id: string) => void;
}

type Cell =
    | { kind: 'head'; group: string; key: string }
    | { kind: 'row'; battery: StationBattery; key: string };

/** The cell maker a product's column is grouped by (fork 4, ★): the maker, else the cell code. */
function groupOf(battery: StationBattery): string {
    const maker = battery.manufacturer?.trim();
    if (maker) return maker;
    const code = battery.cell_code?.trim();
    return code ? code : 'без комірок';
}

/**
 * The article with its two facts in ink and the rest muted, as the picture
 * draws it: «PRO-» «8S4P» «-21700-» «EVE50E» «-01».
 */
function ArticleParts({ battery }: { battery: StationBattery }) {
    const name = battery.name;
    const marks = [/\d+S\d+P/.exec(name)?.[0], battery.cell_code ?? undefined].filter(
        (mark): mark is string => Boolean(mark),
    );
    const parts: { text: string; ink: boolean }[] = [];
    let rest = name;
    for (const mark of marks) {
        const at = rest.indexOf(mark);
        if (at < 0) continue;
        if (at > 0) parts.push({ text: rest.slice(0, at), ink: false });
        parts.push({ text: mark, ink: true });
        rest = rest.slice(at + mark.length);
    }
    if (rest) parts.push({ text: rest, ink: false });
    return (
        <>
            {parts.map((part, index) => (
                <span
                    key={index}
                    className={part.ink ? 'font-semibold text-ink' : 'text-ink-muted'}
                >
                    {part.text}
                </span>
            ))}
        </>
    );
}

/**
 * Lay the cells into columns of `height` px, two columns a page. A group's
 * head never ends a column, and a group carried into the next column repeats
 * its head, so every column says whose cells it lists.
 */
function paginate(cells: Cell[], height: number | null, head: number, row: number): Cell[][][] {
    if (height === null) {
        const half = Math.ceil(cells.length / 2);
        return [[cells.slice(0, half), cells.slice(half)]];
    }
    const columns: Cell[][] = [];
    let column: Cell[] = [];
    let used = 0;
    let group: string | null = null;
    for (const cell of cells) {
        if (cell.kind === 'head') group = cell.group;
        const need = cell.kind === 'head' ? head + row : row;
        if (used + need > height && column.length > 0) {
            columns.push(column);
            column = [];
            used = 0;
            if (cell.kind === 'row' && group !== null) {
                column.push({ kind: 'head', group, key: `${group}:again:${cell.key}` });
                used += head;
            }
        }
        column.push(cell);
        used += cell.kind === 'head' ? head : row;
    }
    if (column.length > 0) columns.push(column);
    const pages: Cell[][][] = [];
    for (let i = 0; i < columns.length; i += 2) pages.push(columns.slice(i, i + 2));
    return pages.length > 0 ? pages : [[[]]];
}

/**
 * «Р-27w-1» (P-217 W6, picture 04): every product in two columns by the
 * maker of its cells, the plant's current one tagged. Pages when they do not
 * fit; nothing scrolls. The head row (`DeskProductsHead`) carries the way
 * back and the page.
 */
export default function DeskProducts({
    batteries,
    message,
    currentId,
    lastId,
    onPick,
}: DeskProductsProps) {
    const [boxRef, height] = useBoxHeight();
    const [page, setPage] = useState(0);
    const head = vminPx(7.5, 44, 72);
    const row = vminPx(8.5, 48, 80);

    const groups = new Map<string, StationBattery[]>();
    for (const battery of batteries) {
        const key = groupOf(battery);
        groups.set(key, [...(groups.get(key) ?? []), battery]);
    }
    const cells: Cell[] = [...groups.entries()].flatMap(([group, list]) => [
        { kind: 'head' as const, group, key: `head:${group}` },
        ...list.map((battery) => ({ kind: 'row' as const, battery, key: battery.id })),
    ]);
    const pages = paginate(cells, height, head, row);
    const at = Math.min(page, pages.length - 1);
    const rowsOf = (p: Cell[][][]) => p.flat(2).filter((cell) => cell.kind === 'row').length;
    const before = rowsOf(pages.slice(0, at));
    const here = rowsOf(pages.slice(at, at + 1));
    const later = batteries.length - before - here;

    return (
        <div className="flex min-h-0 flex-1 flex-col gap-[1.66vmin]">
            {pages.length > 1 && (
                <div className="flex h-dk-target shrink-0 items-center justify-end gap-[2vmin]">
                    <span className="text-dk-body tnum text-ink-muted">
                        {pageRange(before + 1, before + here, batteries.length)}
                    </span>
                    <DeskButton
                        size="small"
                        onClick={() => setPage(at + 1 < pages.length ? at + 1 : 0)}
                    >
                        {at + 1 < pages.length ? moreProducts(later) : 'На початок'}
                    </DeskButton>
                </div>
            )}
            <div
                ref={boxRef}
                className="grid min-h-0 flex-1 grid-cols-2 gap-x-[3.66vmin] overflow-hidden"
            >
                {message ? (
                    <p className="col-span-2 text-dk-label text-ink-muted">{message}</p>
                ) : (
                    (pages[at] ?? []).map((column, index) => (
                        <ul key={index} className="flex min-w-0 flex-col">
                            {column.map((cell) => (
                                <Fragment key={cell.key}>
                                    {cell.kind === 'head' ? (
                                        <li
                                            className="flex shrink-0 items-center rounded-lg bg-surface-raised px-[2vmin] text-dk-body font-semibold text-ink"
                                            style={{ height: `${head - 8}px`, marginBottom: '8px' }}
                                        >
                                            {`Комірки ${cell.group}`}
                                        </li>
                                    ) : (
                                        <li>
                                            <button
                                                type="button"
                                                onClick={() => onPick(cell.battery.id)}
                                                style={{ height: `${row}px` }}
                                                className="flex w-full items-center justify-between gap-[1.5vmin] border-b border-line text-left text-dk-label hover:bg-surface-hover"
                                            >
                                                <span className="min-w-0 [overflow-wrap:anywhere]">
                                                    <ArticleParts battery={cell.battery} />
                                                </span>
                                                {cell.battery.id === currentId ? (
                                                    <span className="shrink-0 text-dk-body text-ink-muted">
                                                        поточний
                                                    </span>
                                                ) : cell.battery.id === lastId ? (
                                                    <span className="shrink-0 text-dk-body text-ink-muted">
                                                        останній тут
                                                    </span>
                                                ) : null}
                                            </button>
                                        </li>
                                    )}
                                </Fragment>
                            ))}
                        </ul>
                    ))
                )}
            </div>
        </div>
    );
}
