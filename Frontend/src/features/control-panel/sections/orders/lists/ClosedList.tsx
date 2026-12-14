import { useEffect, useState, type ReactNode } from 'react';
import {
    keepPreviousData,
    useInfiniteQuery,
    useMutation,
    useQueryClient,
} from '@tanstack/react-query';
import { Search } from 'lucide-react';

import { ordersApi, type Order, type OrderFilter } from '@/api/orders.api';
import { orderKeys } from '@/api/queryKeys';
import { Badge, Button, DateField, Input, LoadFailed, Skeleton, useToast } from '@/components/ui';
import { closedOrdersQuery } from '@/features/panel/queries/orders';
import { stationErrorText } from '@/features/stations/stationErrors';

import { ArticleName } from '../ArticleName';
import { OrderNo } from '../OrderNo';
import { Segmented } from '../Segmented';
import { STATUS_TONES, STATUS_WORDS } from '../words';
import {
    archivedWords,
    cancelledWhy,
    closedHow,
    endedWords,
    madeWords,
    PERIOD_OPTIONS,
    periodRange,
    sentWords,
    whenWho,
    type ClosedPeriod,
} from './closedWords';

export type ClosedStatus = 'shipped' | 'cancelled' | 'archived';

/** Words typed are sent after this pause, not a request a letter. */
const SEARCH_DELAY_MS = 300;

const HEADS: Record<ClosedStatus, { count: string; how: string }> = {
    shipped: { count: 'Відправлено', how: 'Як закрито' },
    cancelled: { count: 'Зроблено', how: 'Чому, хто і коли' },
    archived: { count: 'Відправлено', how: 'Чим закінчилось' },
};

const EMPTY: Record<ClosedStatus, string> = {
    shipped: 'За цей період відвантажених замовлень немає.',
    cancelled: 'За цей період скасованих замовлень немає.',
    archived: 'За цей період в архіві нічого немає.',
};

const ROW = 'md:grid md:grid-cols-[minmax(0,1.2fr)_8rem_minmax(0,1.6fr)_auto] md:gap-x-6';

function How({ order, status }: { order: Order; status: ClosedStatus }) {
    let first: ReactNode;
    let second: string;
    if (status === 'cancelled') {
        const { kind, reason } = cancelledWhy(order);
        first = (
            <>
                {kind && <span className={reason ? 'text-ink-muted' : ''}>{kind}</span>}
                {kind && reason && ': '}
                {reason}
            </>
        );
        second = whenWho(order.cancelled_at, order.cancelled_by_name);
    } else if (status === 'archived') {
        first = endedWords(order);
        second = archivedWords(order);
    } else {
        const how = closedHow(order);
        first = (
            <>
                <span className={how.tone === 'success' ? 'font-semibold text-success' : ''}>
                    {how.text}
                </span>
                {how.short && (
                    <>
                        {' · '}
                        <span className="font-semibold text-warning">{how.short}</span>
                    </>
                )}
            </>
        );
        second = whenWho(order.shipped_at, order.shipped_by_name);
    }
    return (
        <div className="min-w-0 text-sm wrap-break-word text-ink">
            <p className="m-0">{first}</p>
            {second && <p className="m-0 text-ink-muted">{second}</p>}
        </div>
    );
}

/**
 * «Відвантажено», «Скасовано» and «Архів» («ЗВ-9»): one search, one period,
 * page after page. Moving an order in or out of the archive is decided by the
 * server on the press; its refusal is said as it was said.
 */
export function ClosedList({
    status,
    today,
    filter,
    onFilter,
    onOpen,
}: {
    status: ClosedStatus;
    today: string;
    filter: OrderFilter;
    onFilter: (next: OrderFilter) => void;
    onOpen: (id: number) => void;
}) {
    const queryClient = useQueryClient();
    const toast = useToast();
    const [typed, setTyped] = useState(filter.q ?? '');
    const [period, setPeriod] = useState<ClosedPeriod>('month');
    const [custom, setCustom] = useState<{ from: string | null; to: string | null }>({
        from: null,
        to: null,
    });

    useEffect(() => {
        const timer = setTimeout(
            () => onFilter({ q: typed.trim(), ...periodRange(period, today, custom) }),
            SEARCH_DELAY_MS,
        );
        return () => clearTimeout(timer);
    }, [typed, period, custom, today, onFilter]);

    const list = useInfiniteQuery({
        ...closedOrdersQuery(status, filter),
        placeholderData: keepPreviousData,
        refetchOnWindowFocus: true,
    });
    const rows = list.data?.pages.flat() ?? [];

    const move = useMutation({
        mutationFn: ({ id }: { id: number }) =>
            status === 'archived' ? ordersApi.unarchive(id) : ordersApi.archive(id),
        onSuccess: (order) => {
            queryClient.setQueryData(orderKeys.one(order.id), order);
            void queryClient.invalidateQueries({ queryKey: orderKeys.all });
            toast.success(
                status === 'archived'
                    ? `№ ${order.id} повернуто з архіву`
                    : `№ ${order.id} перенесено в архів`,
            );
        },
        onError: (error: Error) => toast.error(error.message, 6000),
    });

    const act = status === 'archived' ? 'Повернути з архіву' : 'В архів';
    return (
        <div className="flex flex-col gap-4">
            <div className="flex flex-col gap-3 lg:flex-row lg:items-start">
                <div className="relative min-w-0 flex-1">
                    <Search
                        size={18}
                        aria-hidden="true"
                        className="pointer-events-none absolute top-3 left-3 text-ink-subtle"
                    />
                    <Input
                        type="search"
                        aria-label="Пошук замовлень"
                        placeholder="Номер, клієнт, артикул або причина"
                        value={typed}
                        onChange={(event) => setTyped(event.target.value)}
                        className="pl-10"
                    />
                </div>
                <div className="flex flex-col gap-2">
                    <Segmented
                        label="Період"
                        options={PERIOD_OPTIONS}
                        value={period}
                        onChange={setPeriod}
                        className="border-0 bg-transparent p-0"
                    />
                    {period === 'custom' && (
                        <div className="flex flex-wrap items-center gap-2">
                            <DateField
                                aria-label="Від дня"
                                value={custom.from}
                                max={custom.to ?? today}
                                onChange={(from) => setCustom((was) => ({ ...was, from }))}
                            />
                            <span className="text-sm text-ink-muted">до</span>
                            <DateField
                                aria-label="До дня"
                                value={custom.to}
                                min={custom.from ?? undefined}
                                max={today}
                                onChange={(to) => setCustom((was) => ({ ...was, to }))}
                            />
                        </div>
                    )}
                </div>
            </div>

            {list.data ? (
                <div
                    className={list.isPlaceholderData ? 'is-stale' : ''}
                    aria-busy={list.isPlaceholderData || undefined}
                >
                    {list.isError && (
                        <LoadFailed
                            text={`Список не оновився, показано останній: ${stationErrorText(list.error)}`}
                            onRetry={() => void list.refetch()}
                            busy={list.isFetching}
                        />
                    )}
                    {rows.length === 0 ? (
                        <p className="m-0 text-sm text-ink-muted">{EMPTY[status]}</p>
                    ) : (
                        <div
                            role="table"
                            aria-label={status === 'archived' ? 'Архів' : STATUS_WORDS[status]}
                        >
                            <div
                                role="row"
                                className={`hidden border-b border-line pb-2 text-sm font-semibold text-ink-muted ${ROW}`}
                            >
                                <span role="columnheader">Замовлення</span>
                                <span role="columnheader" className="text-right">
                                    {HEADS[status].count}
                                </span>
                                <span role="columnheader">{HEADS[status].how}</span>
                                <span role="columnheader">
                                    <span className="sr-only">Дія</span>
                                </span>
                            </div>
                            {rows.map((order) => (
                                <div
                                    key={order.id}
                                    role="row"
                                    className={`flex flex-col gap-2 border-b border-line py-3 last:border-b-0 ${ROW}`}
                                >
                                    <div role="cell" className="flex min-w-0 flex-col gap-1">
                                        <span className="flex flex-wrap items-center gap-x-3 gap-y-1">
                                            <button
                                                type="button"
                                                onClick={() => onOpen(order.id)}
                                                className="min-h-8 text-left text-base font-semibold text-ink hover:underline"
                                            >
                                                <OrderNo id={order.id} />
                                            </button>
                                            <span className="text-sm text-ink">
                                                {order.customer}
                                            </span>
                                            {status === 'archived' && (
                                                <Badge tone={STATUS_TONES[order.status]}>
                                                    {STATUS_WORDS[order.status]}
                                                </Badge>
                                            )}
                                        </span>
                                        {order.items.map((item) => (
                                            <ArticleName
                                                key={item.item_id ?? item.battery_id}
                                                batteryId={item.battery_id}
                                                article={item.article}
                                            />
                                        ))}
                                    </div>
                                    <div
                                        role="cell"
                                        className="text-sm whitespace-nowrap text-ink tabular-nums md:text-right"
                                    >
                                        <span className="text-ink-muted md:hidden">
                                            {HEADS[status].count}:{' '}
                                        </span>
                                        {status === 'cancelled'
                                            ? madeWords(order)
                                            : sentWords(order)}
                                    </div>
                                    <div role="cell" className="min-w-0">
                                        <How order={order} status={status} />
                                    </div>
                                    <div role="cell" className="md:justify-self-end">
                                        <Button
                                            variant="outline"
                                            size="sm"
                                            isLoading={
                                                move.isPending && move.variables.id === order.id
                                            }
                                            onClick={() => move.mutate({ id: order.id })}
                                            aria-label={`${act}: № ${order.id}`}
                                        >
                                            {act}
                                        </Button>
                                    </div>
                                </div>
                            ))}
                        </div>
                    )}
                    {list.hasNextPage && (
                        <div className="pt-3">
                            <Button
                                variant="outline"
                                size="sm"
                                isLoading={list.isFetchingNextPage}
                                onClick={() => void list.fetchNextPage()}
                            >
                                Показати ще
                            </Button>
                        </div>
                    )}
                </div>
            ) : list.isError ? (
                <LoadFailed
                    text={`Список не завантажився: ${stationErrorText(list.error)}`}
                    onRetry={() => void list.refetch()}
                />
            ) : (
                <Skeleton lines={3} className="h-[120px]" />
            )}
        </div>
    );
}
