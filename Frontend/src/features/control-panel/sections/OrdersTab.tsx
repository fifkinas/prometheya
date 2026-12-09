import { useState } from 'react';
import { keepPreviousData, useMutation, useQuery } from '@tanstack/react-query';
import { Download, Plus } from 'lucide-react';

import { ordersApi, type Order, type OrderDetail, type OrderStatus } from '@/api/orders.api';
import { orderKeys } from '@/api/queryKeys';
import { ordersListQuery } from '@/features/panel/queries/orders';
import { Button, Card, CardHeader, LoadFailed, Skeleton, useToast } from '@/components/ui';
import { stationErrorText } from '@/features/stations/stationErrors';
import { useDashboardChannel } from '@/hooks/useDashboardChannel';
import { useStationChannel } from '@/hooks/useStationChannel';
import { formatFullDate, todayKyivISO } from '@/lib/date';

import { kyivDayClock } from './production/kyivClock';
import { OrdersBoard } from './orders/board/OrdersBoard';
import OrderForm from './orders/form/OrderForm';
import { OrderNo } from './orders/OrderNo';
import OrderPage from './orders/OrderPage';
import { etaSentence } from './orders/etaWords';
import { OrderProgress } from './orders/OrderProgress';
import { StockWord } from './orders/StockWord';
import { STATUS_ORDER, STATUS_WORDS, isOverdue, itemsLine, pieces } from './orders/words';

/** The server's cap on one list; past it the oldest are not shown. */
const LIST_LIMIT = 200;

/** The board's floor on refetches driven by scans. */
const BOARD_REFETCH_MS = 5_000;

const ZERO: Record<OrderStatus, string> = {
    placed: 'Замовлень у роботі немає. «Нове замовлення» відкриває форму.',
    shipped: 'Відвантажених замовлень ще немає.',
    cancelled: 'Скасованих замовлень немає.',
};

type View =
    | { kind: 'list' }
    | { kind: 'new'; repeat?: OrderDetail }
    | { kind: 'order'; id: number; notes?: string[] }
    | { kind: 'edit'; id: number };

function OrderRow({ order, today, onOpen }: { order: Order; today: string; onOpen: () => void }) {
    const overdue = isOverdue(order, today);
    const change = order.last_revision;
    return (
        <li>
            <button
                type="button"
                onClick={onOpen}
                className="flex w-full flex-col gap-1 py-3 text-left hover:bg-surface-hover focus-visible:bg-surface-hover"
            >
                <span className="flex flex-wrap items-baseline gap-x-3 gap-y-0.5">
                    <span className="text-base font-semibold text-ink">
                        <OrderNo id={order.id} />
                    </span>
                    <span className="text-base text-ink">{order.customer}</span>
                    {order.external_number && (
                        <span className="text-sm text-ink-muted">
                            їхній номер {order.external_number}
                        </span>
                    )}
                </span>
                <span className="font-mono text-sm text-ink">{itemsLine(order.items)}</span>
                <span className="flex flex-wrap gap-x-4 gap-y-0.5 text-sm text-ink-muted">
                    <span>
                        розміщено {kyivDayClock(order.placed_at)} · {order.placed_by_name}
                    </span>
                    {order.due_date && (
                        <span className={overdue ? 'font-semibold text-danger' : undefined}>
                            термін {formatFullDate(order.due_date)}
                            {overdue ? ' — минув' : ''}
                        </span>
                    )}
                </span>
                {order.status !== 'cancelled' && (
                    <span className="block max-w-xl">
                        <OrderProgress
                            variant="compact"
                            percent={order.percent}
                            ready={order.ready}
                            total={order.total}
                            passed={order.passed}
                            spoiled={order.spoiled}
                            bar={order.bar}
                        />
                    </span>
                )}
                {/* «ЗВ-3»: once a pack is packed, ticked or not; an older server sends none. */}
                {order.status !== 'cancelled' && (order.packed ?? 0) > 0 && (
                    <span className="text-sm text-ink tnum">
                        Упаковано {pieces(order.packed ?? 0)} з {pieces(order.total)}
                    </span>
                )}
                {/* «ЗВ-1»: once a truck has left; an older server sends neither number. */}
                {order.status !== 'cancelled' && (order.shipped ?? 0) > 0 && (
                    <span className="text-sm text-ink tnum">
                        Відправлено {pieces(order.shipped ?? 0)} · Залишилось{' '}
                        {pieces(order.remaining ?? 0)}
                    </span>
                )}
                {order.eta && (
                    <span
                        className={`text-sm ${order.eta.state === 'unknown' ? 'text-warning' : 'text-ink'}`}
                    >
                        {etaSentence(order.eta)}
                    </span>
                )}
                {order.stock && <StockWord order={order} stock={order.stock} />}
                {change && change.lines.length > 0 && (
                    <span className="text-sm text-ink-muted">
                        Зміна {change.revision} · {change.changed_by_name} ·{' '}
                        {kyivDayClock(change.changed_at)}: {change.lines.join('; ')}
                    </span>
                )}
            </button>
        </li>
    );
}

/**
 * «Замовлення» — the orders from Dnipro («У-2», 02.10.2026).
 *
 * One section for both sides: the partner places and corrects, the plant reads,
 * ships and cancels — what each may press comes from the server with the order
 * (`acts`), so the screens keep no copy of the rule.
 *
 * A list and not cards: an order is a row of facts read across (number,
 * customer, what, when, how far), and the plant scans forty of them for the
 * one that is late.
 *
 * Live: the plant's panels hold the dashboard socket and refetch on `orders`;
 * the partner signs in from outside the plant, where the socket is refused, so
 * the list also polls every 30 s and on focus — the bar moves one pack at a
 * time, and thirty seconds is invisible on it. A poll that fails keeps the rows
 * it could not replace, and says so.
 */
export default function OrdersTab({ live }: { live: boolean }) {
    const [view, setView] = useState<View>({ kind: 'list' });
    const [status, setStatus] = useState<OrderStatus>('placed');
    const today = todayKyivISO();

    const list = useQuery({
        ...ordersListQuery(status),
        // «Р-27i»: another status keeps the rows of the last one on screen,
        // dimmed, until its own land — the list does not blank for a second.
        placeholderData: keepPreviousData,
        refetchInterval: 30_000,
        refetchOnWindowFocus: true,
        enabled: view.kind === 'list',
    });
    useDashboardChannel(orderKeys.all, live, 'orders');
    // «ЗВ-2»: a scan moves the board's counts, and scans speak on `production`,
    // not on the dashboard. At most one refetch in five seconds — the board's
    // read dates the whole queue, and a busy floor scans every second.
    useStationChannel(
        'production',
        [orderKeys.list('placed'), orderKeys.unitsAll()],
        live && view.kind === 'list' && status === 'placed',
        undefined,
        { minIntervalMs: BOARD_REFETCH_MS },
    );
    const toast = useToast();
    const exportList = useMutation({
        mutationFn: () => ordersApi.exportList(status),
        onError: (error: Error) =>
            toast.error(
                error.message || 'Таблицю замовлень не вивантажено — спробуйте ще раз',
                6000,
            ),
    });

    if (view.kind === 'new') {
        // The customer of the newest order seen: one firm today, typed once.
        const lastCustomer = [...(list.data ?? [])].sort((a, b) =>
            (b.placed_at ?? '').localeCompare(a.placed_at ?? ''),
        )[0]?.customer;
        return (
            <OrderForm
                repeat={view.repeat}
                lastCustomer={lastCustomer ?? ''}
                onCancel={() => setView({ kind: 'list' })}
                onSaved={(id, notes) => setView({ kind: 'order', id, notes })}
            />
        );
    }
    if (view.kind === 'edit') {
        return (
            <OrderForm
                orderId={view.id}
                onCancel={() => setView({ kind: 'order', id: view.id })}
                onSaved={(id) => setView({ kind: 'order', id })}
            />
        );
    }
    if (view.kind === 'order') {
        return (
            <OrderPage
                id={view.id}
                notes={view.notes ?? []}
                onBack={() => setView({ kind: 'list' })}
                onEdit={() => setView({ kind: 'edit', id: view.id })}
                onRepeat={(order) => setView({ kind: 'new', repeat: order })}
                onOpenDraft={() => setView({ kind: 'new' })}
            />
        );
    }

    const rows = list.data ?? [];
    // The rows on screen belong to the previous status while this one loads.
    // An empty previous answer is not shown for the new status: its «nothing
    // here» sentence would name a status nobody has read yet.
    const stale = list.isPlaceholderData;
    const retry = () => void list.refetch();
    return (
        <Card padding="lg" className="min-w-0">
            <CardHeader
                title="Замовлення"
                subtitle="Що замовлено, на коли і скільки вже готово. Кожна зміна приходить у Telegram заводу і тому, хто розміщує."
                action={
                    <span className="flex flex-wrap gap-2">
                        <Button
                            variant="outline"
                            size="sm"
                            isLoading={exportList.isPending}
                            onClick={() => exportList.mutate()}
                        >
                            <Download size={16} aria-hidden="true" />
                            Завантажити xlsx
                        </Button>
                        <Button
                            variant="success"
                            size="sm"
                            onClick={() => setView({ kind: 'new' })}
                        >
                            <Plus size={16} aria-hidden="true" />
                            Нове замовлення
                        </Button>
                    </span>
                }
            />
            <div role="group" aria-label="Стан замовлень" className="mb-3 flex flex-wrap gap-2">
                {STATUS_ORDER.map((code) => (
                    <Button
                        key={code}
                        size="sm"
                        variant={code === status ? 'primary' : 'outline'}
                        aria-pressed={code === status}
                        onClick={() => setStatus(code)}
                    >
                        {STATUS_WORDS[code]}
                    </Button>
                ))}
            </div>
            {list.data && !(stale && rows.length === 0) ? (
                <div
                    className={`flex flex-col gap-3 ${stale ? 'is-stale' : ''}`}
                    aria-busy={stale || undefined}
                >
                    {list.isError && (
                        <LoadFailed
                            text={`Список замовлень не оновився, показано останній: ${stationErrorText(list.error)}`}
                            onRetry={retry}
                            busy={list.isFetching}
                        />
                    )}
                    {rows.length === 0 ? (
                        <p className="m-0 text-sm text-ink-muted">{ZERO[status]}</p>
                    ) : status === 'placed' && !stale ? (
                        <div>
                            <OrdersBoard
                                orders={rows}
                                today={today}
                                onOpen={(id) => setView({ kind: 'order', id })}
                            />
                            {rows.length >= LIST_LIMIT && (
                                <p className="mt-3 text-sm text-ink-muted">
                                    Показано {LIST_LIMIT} замовлень — старіші в цьому списку не
                                    вміщаються.
                                </p>
                            )}
                        </div>
                    ) : (
                        <div>
                            <ul className="m-0 list-none divide-y divide-line p-0">
                                {rows.map((order) => (
                                    <OrderRow
                                        key={order.id}
                                        order={order}
                                        today={today}
                                        onOpen={() => setView({ kind: 'order', id: order.id })}
                                    />
                                ))}
                            </ul>
                            {rows.length >= LIST_LIMIT && (
                                <p className="mt-3 text-sm text-ink-muted">
                                    Показано {LIST_LIMIT} замовлень — старіші в цьому списку не
                                    вміщаються.
                                </p>
                            )}
                        </div>
                    )}
                </div>
            ) : list.isError ? (
                <LoadFailed
                    text={`Список замовлень не завантажився: ${stationErrorText(list.error)}`}
                    onRetry={retry}
                />
            ) : (
                <Skeleton lines={3} className="h-[120px]" />
            )}
        </Card>
    );
}
