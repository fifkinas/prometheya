import { useState } from 'react';

import type { StationOrder, StationOrderItem } from '@/api/production.api';

import { count, hasPrintLeft } from '../runSubject';
import { DeskButton } from './DeskButton';
import { rowsThatFit, useBoxHeight, vminPx } from './deskLayout';
import { moreOrders, orderRowLine, pageRange, printedOrdersLine } from './deskText';

interface DeskOrdersProps {
    orders: StationOrder[];
    /** The list's own sentence instead of rows: loading, refused, none in work. */
    message: string | null;
    onPick: (order: StationOrder, item: StationOrderItem) => void;
}

interface OrderRow {
    order: StationOrder;
    item: StationOrderItem;
}

/**
 * «Р-27w-1» (P-217 W6, pictures 01 and 02): the orders in work, one row per
 * article with something left, in the article's colour. As many rows as the
 * measured box holds — tall while all of them fit, compact when they do not,
 * and then «Ще N замовлення» turns the page; nothing scrolls. The orders
 * printed in full fold into one quiet line under the list.
 */
export default function DeskOrders({ orders, message, onPick }: DeskOrdersProps) {
    const [boxRef, height] = useBoxHeight();
    const [page, setPage] = useState(0);

    const rows: OrderRow[] = orders
        .filter(hasPrintLeft)
        .flatMap((order) =>
            order.items.filter((item) => item.remaining > 0).map((item) => ({ order, item })),
        );
    const printed = printedOrdersLine(orders.filter((o) => !hasPrintLeft(o)).map((o) => o.id));

    const gap = vminPx(1.66, 8, 16);
    const tall = vminPx(17.3, 88, 150);
    const compact = vminPx(11.8, 64, 104);
    const tallFit = rowsThatFit(height, tall, gap);
    const isTall = tallFit === null || tallFit >= rows.length;
    const perPage = isTall ? rows.length : (rowsThatFit(height, compact, gap) ?? rows.length);
    const pages = Math.max(1, Math.ceil(rows.length / Math.max(1, perPage)));
    const at = Math.min(page, pages - 1);
    const shown = rows.slice(at * perPage, at * perPage + perPage);
    const after = rows.slice((at + 1) * perPage);
    const laterOrders = new Set(after.map((row) => row.order.id)).size;

    return (
        <div className="flex min-h-0 flex-1 flex-col gap-[1.66vmin]">
            <div className="flex h-dk-target shrink-0 items-center justify-between gap-[2vmin]">
                <h2 className="text-dk-head font-semibold text-ink">Оберіть замовлення</h2>
                {pages > 1 && (
                    <div className="flex items-center gap-[2vmin]">
                        <span className="text-dk-body tnum text-ink-muted">
                            {pageRange(at * perPage + 1, at * perPage + shown.length, rows.length)}
                        </span>
                        <DeskButton
                            size="small"
                            onClick={() => setPage(at + 1 < pages ? at + 1 : 0)}
                        >
                            {at + 1 < pages ? moreOrders(laterOrders) : 'На початок'}
                        </DeskButton>
                    </div>
                )}
            </div>
            <div ref={boxRef} className="flex min-h-0 flex-1 flex-col overflow-hidden">
                {message ? (
                    <p className="text-dk-label text-ink-muted">{message}</p>
                ) : (
                    <ul
                        aria-label="Замовлення в роботі"
                        className="flex flex-col"
                        style={{ gap: `${gap}px` }}
                    >
                        {shown.map(({ order, item }) => (
                            <li key={`${order.id}:${item.battery_id}`}>
                                <OrderButton
                                    order={order}
                                    item={item}
                                    height={isTall ? tall : compact}
                                    tall={isTall}
                                    onPick={onPick}
                                />
                            </li>
                        ))}
                    </ul>
                )}
            </div>
            {printed && <p className="shrink-0 text-dk-body text-ink-muted">{printed}</p>}
        </div>
    );
}

function OrderButton({
    order,
    item,
    height,
    tall,
    onPick,
}: {
    order: StationOrder;
    item: StationOrderItem;
    height: number;
    tall: boolean;
    onPick: DeskOrdersProps['onPick'];
}) {
    const color = item.battery?.color ?? null;
    const article = item.battery?.name ?? item.article;
    return (
        <button
            type="button"
            data-tint=""
            onClick={() => onPick(order, item)}
            style={{
                height: `${height}px`,
                ...(color ? { backgroundColor: color.bg, color: color.fg } : {}),
            }}
            className={`flex w-full items-center justify-between gap-[3vmin] overflow-hidden rounded-xl px-[3.33vmin] text-left ${
                color ? '' : 'bg-surface-raised text-ink'
            }`}
        >
            <span className="flex min-w-0 flex-col">
                <span
                    className={`truncate font-bold ${tall ? 'text-dk-title' : 'text-dk-row'}`}
                    title={article}
                >
                    {article}
                </span>
                <span className="truncate text-dk-body opacity-90">{orderRowLine(order)}</span>
            </span>
            <span className="flex shrink-0 flex-col items-end">
                <span className={`font-bold tnum ${tall ? 'text-dk-title' : 'text-dk-row'}`}>
                    {count(item.remaining)}
                </span>
                <span className="text-dk-body tnum opacity-90">{`залишилось з ${count(item.quantity)}`}</span>
            </span>
        </button>
    );
}
