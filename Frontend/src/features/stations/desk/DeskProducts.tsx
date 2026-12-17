import { Fragment, useState } from 'react';

import type { StationBattery } from '@/api/production.api';

import { DeskButton } from './DeskButton';
import { useBoxHeight, vminPx } from './deskLayout';
import { paginate, productCells } from './deskProductColumns';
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
 * «Р-27w-1» (P-217 W6, picture 04): every product in two columns by the
 * maker of its cells, the plant's current one tagged. Each column is as wide
 * as its longest article, so an article stays on one line while the two fit
 * side by side; only a name wider than the room left wraps. Pages when they
 * do not fit; nothing scrolls. The head row (`DeskProductsHead`) carries the
 * way back and the page.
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

    const pages = paginate(productCells(batteries), height, head, row);
    const at = Math.min(page, pages.length - 1);
    const rowsOf = (p: typeof pages) => p.flat(2).filter((cell) => cell.kind === 'row').length;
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
                className="grid min-h-0 flex-1 grid-cols-[repeat(2,minmax(0,max-content))] gap-x-[3.66vmin] overflow-hidden"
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
