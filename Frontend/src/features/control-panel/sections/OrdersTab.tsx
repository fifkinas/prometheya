import { useState } from 'react';
import { useMutation, useQuery } from '@tanstack/react-query';
import { Download, Plus } from 'lucide-react';

import { ordersApi, type OrderDetail, type OrderListStatus } from '@/api/orders.api';
import { orderKeys } from '@/api/queryKeys';
import { orderCountsQuery, ordersListQuery } from '@/features/panel/queries/orders';
import { trendQuery } from '@/features/panel/queries/orderInsight';
import { Button, Card, LoadFailed, Skeleton, useToast } from '@/components/ui';
import { stationErrorText } from '@/features/stations/stationErrors';
import { useDashboardChannel } from '@/hooks/useDashboardChannel';
import { useIdleValue } from '@/hooks/useIdleValue';
import { useStationChannel } from '@/hooks/useStationChannel';
import { todayKyivISO } from '@/lib/date';

import { OrdersBoard } from './orders/board/OrdersBoard';
import OrderForm from './orders/form/OrderForm';
import { ClosedList, type ClosedStatus } from './orders/lists/ClosedList';
import { periodRange, type ClosedSearch } from './orders/lists/closedWords';
import { DraftsList } from './orders/lists/DraftsList';
import { PlantDay } from './orders/insight/PlantDay';
import { useWaitingDrafts } from './orders/form/useDraftAutosave';
import { useDraftOwner } from './orders/form/useOrderDraft';
import OrderPage from './orders/OrderPage';
import { Segmented } from './orders/Segmented';
import { STATUS_WORDS } from './orders/words';

/** The server's cap on one list; past it the oldest are not shown. */
const LIST_LIMIT = 200;

/** The board's floor on refetches driven by scans. */
const BOARD_REFETCH_MS = 5_000;

/** Words typed into the closed lists' search are sent after this pause, not a request a letter. */
const SEARCH_DELAY_MS = 300;

const NOTHING_PLACED = 'Замовлень у роботі немає. «Нове замовлення» відкриває форму.';

/** The head's one switch («ЗВ-9», variant A): the lists, each with its number. */
type ListId = OrderListStatus | 'drafts';
const LISTS: readonly { id: ListId; label: string }[] = [
    { id: 'placed', label: STATUS_WORDS.placed },
    { id: 'shipped', label: STATUS_WORDS.shipped },
    { id: 'cancelled', label: STATUS_WORDS.cancelled },
    { id: 'archived', label: 'Архів' },
    { id: 'drafts', label: 'Чернетки' },
];

type View =
    | { kind: 'list' }
    | { kind: 'new'; repeat?: OrderDetail; draft?: string }
    | { kind: 'order'; id: number; notes?: string[] }
    | { kind: 'edit'; id: number };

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
export default function OrdersTab({
    live,
    openId,
    onLeave,
}: {
    live: boolean;
    /** «Відвантаження» opens one order here, and «Назад» goes back to it. */
    openId?: number;
    onLeave?: () => void;
}) {
    const [view, setView] = useState<View>(
        openId === undefined ? { kind: 'list' } : { kind: 'order', id: openId },
    );
    const leave = onLeave ?? (() => setView({ kind: 'list' }));
    const [status, setStatus] = useState<ListId>('placed');
    const today = todayKyivISO();
    // The closed lists open on the last month; the search and the period
    // stay when one closed list gives way to another.
    const [search, setSearch] = useState<ClosedSearch>({
        q: '',
        period: 'month',
        from: null,
        to: null,
    });
    const q = useIdleValue(search.q, SEARCH_DELAY_MS).trim();
    const filter = { ...(q ? { q } : {}), ...periodRange(search, today) };
    const owner = useDraftOwner();
    useWaitingDrafts(owner);
    const counts = useQuery({
        ...orderCountsQuery(),
        refetchInterval: 30_000,
        refetchOnWindowFocus: true,
        enabled: view.kind === 'list',
    });

    const list = useQuery({
        ...ordersListQuery('placed'),
        refetchInterval: 30_000,
        refetchOnWindowFocus: true,
        enabled: view.kind === 'list' && status === 'placed',
    });
    // «ЗВ-13»: beside the rows and never instead of them: a board whose
    // comparison did not load is still the board.
    const trend = useQuery({
        ...trendQuery('day'),
        refetchInterval: 60_000,
        refetchOnWindowFocus: true,
        enabled: view.kind === 'list' && status === 'placed',
    });
    useDashboardChannel(orderKeys.all, live, 'orders');
    // «ЗВ-2»: a scan moves the board's counts, and scans speak on `production`,
    // not on the dashboard. At most one refetch in five seconds — the board's
    // read dates the whole queue, and a busy floor scans every second.
    useStationChannel(
        'production',
        [
            orderKeys.list('placed'),
            orderKeys.unitsAll(),
            orderKeys.trendAll(),
            orderKeys.batteryAll(),
        ],
        live && view.kind === 'list' && status === 'placed',
        undefined,
        { minIntervalMs: BOARD_REFETCH_MS },
    );
    const toast = useToast();
    const exportList = useMutation({
        mutationFn: (one: OrderListStatus) =>
            ordersApi.exportList(one, one === 'placed' ? {} : filter),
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
                draft={view.draft}
                repeat={view.repeat}
                lastCustomer={lastCustomer ?? ''}
                onCancel={leave}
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
                onBack={leave}
                onEdit={() => setView({ kind: 'edit', id: view.id })}
                onRepeat={(order) => setView({ kind: 'new', repeat: order })}
            />
        );
    }

    const rows = list.data ?? [];
    const retry = () => void list.refetch();
    return (
        <Card padding="lg" className="min-w-0">
            <div className="mb-4 flex flex-col items-start gap-3 min-[85rem]:flex-row min-[85rem]:items-center min-[85rem]:justify-between">
                <Segmented
                    label="Список замовлень"
                    options={LISTS.map((one) => ({ ...one, count: counts.data?.[one.id] }))}
                    value={status}
                    onChange={setStatus}
                />
                <span className="flex flex-wrap gap-2">
                    {status !== 'drafts' && (
                        <Button
                            variant="secondary"
                            isLoading={exportList.isPending}
                            onClick={() => exportList.mutate(status)}
                        >
                            <Download size={16} aria-hidden="true" />
                            Завантажити xlsx
                        </Button>
                    )}
                    <Button onClick={() => setView({ kind: 'new' })}>
                        <Plus size={16} aria-hidden="true" />
                        Нове замовлення
                    </Button>
                </span>
            </div>
            {status === 'drafts' ? (
                <DraftsList
                    owner={owner}
                    onOpen={(token) => setView({ kind: 'new', draft: token })}
                />
            ) : status !== 'placed' ? (
                <ClosedList
                    status={status satisfies ClosedStatus}
                    today={today}
                    filter={filter}
                    search={search}
                    onSearch={setSearch}
                    onOpen={(id) => setView({ kind: 'order', id })}
                />
            ) : list.data ? (
                <div className="flex flex-col gap-3">
                    {list.isError && (
                        <LoadFailed
                            text={`Список замовлень не оновився, показано останній: ${stationErrorText(list.error)}`}
                            onRetry={retry}
                            busy={list.isFetching}
                        />
                    )}
                    {rows.length === 0 ? (
                        <p className="m-0 text-sm text-ink-muted">{NOTHING_PLACED}</p>
                    ) : (
                        <OrdersBoard
                            orders={rows}
                            today={today}
                            onOpen={(id) => setView({ kind: 'order', id })}
                            trend={trend.data}
                            lead={
                                trend.data ? (
                                    <PlantDay day={trend.data} />
                                ) : trend.isError ? (
                                    <p className="m-0 text-sm text-ink-muted">
                                        Порівняння за сьогодні не завантажилось:{' '}
                                        {stationErrorText(trend.error)}
                                    </p>
                                ) : null
                            }
                        />
                    )}
                    {rows.length >= LIST_LIMIT && (
                        <p className="m-0 text-sm text-ink-muted">
                            Показано {LIST_LIMIT} замовлень, старіші в цьому списку не вміщаються.
                        </p>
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
