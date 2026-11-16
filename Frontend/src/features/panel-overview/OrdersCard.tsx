import type { UseQueryResult } from '@tanstack/react-query';

import type { Order } from '@/api/orders.api';
import { Badge, Skeleton } from '@/components/ui';
import { useEnteringRows } from '@/hooks/useEnteringRows';
import { isOverdue, orderTitle, pieces } from '@/features/control-panel/sections/orders/words';

import { listOf } from './listOf';
import { articlesOf, byDue, dayMonth, readFailure } from './overviewWords';
import { CardLink, CardNote, OverviewCard, RetryButton } from './parts';

/**
 * «Замовлення в роботі»: the orders in work, nearest due first. «x з y» is
 * the order's own «готово» over its total, the figure «Замовлення» shows; a
 * row with nothing ordered on it has no «з» to say and leaves it out, and the
 * bar is drawn only when the server sent the stage-weighted percent.
 * Rendered only for `manage_orders` — the caller decides.
 */
export default function OrdersCard({
    orders,
    today,
    onOpenAll,
}: {
    orders: Pick<
        UseQueryResult<Order[]>,
        'data' | 'isPending' | 'isError' | 'dataUpdatedAt' | 'refetch'
    >;
    today: string;
    /** «Усі замовлення»; absent when the panel gave no way to the section. */
    onOpenAll?: (() => void) | undefined;
}) {
    const { stale, failed } = readFailure(orders, 'замовлення');
    const aside = onOpenAll ? <CardLink label="Усі замовлення" onClick={onOpenAll} /> : undefined;
    // «Р-27i» i-3: an order put into work while the screen is open enters with
    // the flash; its bar grows by `scaleX` (`meter-fill`). Null until read,
    // so the first list is a load and nothing enters.
    const entering = useEnteringRows(
        orders.data ? listOf(orders.data).map((order) => order.id) : null,
    );

    let body;
    if (orders.isPending) {
        body = (
            <div className="px-4 pb-3">
                <Skeleton lines={3} className="h-9 w-full" />
            </div>
        );
    } else if (failed || !orders.data) {
        body = (
            <>
                <CardNote tone="danger">
                    {failed ?? 'Сервер не відповів: замовлення не прочитано.'}
                </CardNote>
                <RetryButton onClick={() => void orders.refetch()} />
            </>
        );
    } else if (listOf(orders.data).length === 0) {
        body = <CardNote>Замовлень у роботі немає.</CardNote>;
    } else {
        const rows = [...listOf(orders.data)].sort(byDue);
        body = (
            <>
                {stale && <CardNote>{stale}</CardNote>}
                <ul className="m-0 flex-1 list-none p-0">
                    {rows.map((order) => {
                        const share =
                            order.percent !== undefined
                                ? Math.min(1, Math.max(0, order.percent / 100))
                                : null;
                        return (
                            <li
                                key={order.id}
                                className={`${entering.has(order.id) ? 'row-enter ' : ''}flex min-w-0 items-center gap-3 border-t border-line px-4 py-2 first:border-t-0 [@media(max-height:820px)]:py-1`}
                            >
                                <div className="flex min-w-0 flex-[1.4] flex-col">
                                    <b className="truncate text-[14px] font-semibold text-ink tabular-nums">
                                        <span className="font-mono">{orderTitle(order)}</span> ·{' '}
                                        {order.customer}
                                    </b>
                                    <span
                                        className="truncate font-mono text-[13px] text-ink-muted"
                                        title={articlesOf(order)}
                                    >
                                        {articlesOf(order)}
                                    </span>
                                </div>
                                {share !== null && (
                                    <span
                                        aria-hidden="true"
                                        className="hidden h-1.5 min-w-[40px] flex-1 overflow-hidden rounded-full bg-surface-hover xl:block"
                                    >
                                        <span
                                            className="meter-fill block h-full bg-accent"
                                            style={{ transform: `scaleX(${String(share)})` }}
                                        />
                                    </span>
                                )}
                                {order.total > 0 && (
                                    <span className="shrink-0 text-[13px] font-semibold text-ink tabular-nums">
                                        {pieces(order.ready)} з {pieces(order.total)}
                                    </span>
                                )}
                                {order.due_date && (
                                    <Badge tone={isOverdue(order, today) ? 'warning' : 'neutral'}>
                                        до {dayMonth(order.due_date)}
                                    </Badge>
                                )}
                            </li>
                        );
                    })}
                </ul>
            </>
        );
    }

    return (
        <OverviewCard id="orders" title="Замовлення в роботі" aside={aside}>
            {body}
        </OverviewCard>
    );
}
