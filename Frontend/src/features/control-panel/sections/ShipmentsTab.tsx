import { useState } from 'react';
import { keepPreviousData, useInfiniteQuery } from '@tanstack/react-query';
import { Search } from 'lucide-react';

import { orderKeys } from '@/api/queryKeys';
import type { RegisterTruck, WaybillFilter } from '@/api/shipments.api';
import { Button, Card, DateField, Input, LoadFailed, Skeleton } from '@/components/ui';
import { shipmentsQuery } from '@/features/panel/queries/shipments';
import { stationErrorText } from '@/features/stations/stationErrors';
import { useDashboardChannel } from '@/hooks/useDashboardChannel';
import { useIdleValue } from '@/hooks/useIdleValue';
import { todayKyivISO } from '@/lib/date';

import { Segmented } from './orders/Segmented';
import {
    defaultPeriodWords,
    REGISTER_PERIODS,
    registerRange,
    WAYBILL_OPTIONS,
    type RegisterSearch,
} from './orders/shipments/registerWords';
import { EditTruck } from './orders/shipments/EditTruck';
import { TRUCK_COLUMNS } from './orders/shipments/truckColumns';
import { TruckRow } from './orders/shipments/TruckRow';
import { pieces } from './orders/words';
import OrdersTab from './OrdersTab';

/** Words typed are sent after this pause, not a request a letter. */
const SEARCH_DELAY_MS = 300;

/**
 * «Відвантаження» («ЗВ-10»): every truck of every order, the newest first.
 *
 * It opens with no period asked: the server then answers the last 90 days and
 * says so, and the page repeats it, so a part is never taken for the whole and
 * a search typed at once looks through every truck there was. An order opens
 * here and «Назад» comes back to the same search.
 */
export default function ShipmentsTab({ live }: { live: boolean }) {
    const today = todayKyivISO();
    const [search, setSearch] = useState<RegisterSearch>({
        q: '',
        period: 'recent',
        from: null,
        to: null,
    });
    const [waybill, setWaybill] = useState<WaybillFilter>('any');
    const [order, setOrder] = useState<number | null>(null);
    const [edited, setEdited] = useState<RegisterTruck | null>(null);
    const q = useIdleValue(search.q, SEARCH_DELAY_MS).trim();

    const register = useInfiniteQuery({
        ...shipmentsQuery({ ...(q ? { q } : {}), ...registerRange(search, today), waybill }),
        placeholderData: keepPreviousData,
        refetchOnWindowFocus: true,
        enabled: order === null,
    });
    useDashboardChannel(orderKeys.all, live, 'orders');

    if (order !== null) {
        return <OrdersTab live={live} openId={order} onLeave={() => setOrder(null)} />;
    }

    const first = register.data?.pages[0];
    const trucks = register.data?.pages.flatMap((page) => page.trucks) ?? [];
    const said = first ? defaultPeriodWords(first, today) : null;
    return (
        <Card padding="lg" className="min-w-0">
            <div className="mb-4 flex flex-col gap-3">
                <div className="flex flex-col gap-3 xl:flex-row xl:items-start">
                    <div className="relative min-w-0 flex-1">
                        <Search
                            size={18}
                            aria-hidden="true"
                            className="pointer-events-none absolute top-3 left-3 text-ink-subtle"
                        />
                        <Input
                            type="search"
                            inputSize="sm"
                            aria-label="Пошук відправок"
                            placeholder="ТТН, замовлення, клієнт, артикул, дата"
                            value={search.q}
                            onChange={(event) => setSearch({ ...search, q: event.target.value })}
                            className="pl-10"
                        />
                    </div>
                    <Segmented
                        label="Період"
                        options={REGISTER_PERIODS}
                        value={search.period}
                        onChange={(period) => setSearch({ ...search, period })}
                        className="border-0 bg-transparent p-0"
                    />
                    <Segmented
                        label="ТТН"
                        options={WAYBILL_OPTIONS}
                        value={waybill}
                        onChange={setWaybill}
                    />
                </div>
                {search.period === 'custom' && (
                    <div className="flex flex-wrap items-center gap-2">
                        <DateField
                            aria-label="Від дня"
                            value={search.from}
                            max={search.to ?? today}
                            onChange={(from) => setSearch({ ...search, from })}
                        />
                        <span className="text-sm text-ink-muted">до</span>
                        <DateField
                            aria-label="До дня"
                            value={search.to}
                            min={search.from ?? undefined}
                            max={today}
                            onChange={(to) => setSearch({ ...search, to })}
                        />
                    </div>
                )}
            </div>
            {first ? (
                <div
                    className={`@container flex flex-col gap-3 ${register.isPlaceholderData ? 'is-stale' : ''}`}
                    aria-busy={register.isPlaceholderData || undefined}
                >
                    {register.isError && (
                        <LoadFailed
                            text={`Список не оновився, показано останній: ${stationErrorText(register.error)}`}
                            onRetry={() => void register.refetch()}
                            busy={register.isFetching}
                        />
                    )}
                    <p className="m-0 text-base text-ink tabular-nums">
                        Відправок <strong>{pieces(first.summary.trucks)}</strong> · виробів{' '}
                        <strong>{pieces(first.summary.pieces)}</strong>
                        {first.summary.without_waybill > 0 && (
                            <>
                                {' · '}
                                <span className="text-warning">
                                    без ТТН <strong>{pieces(first.summary.without_waybill)}</strong>
                                </span>
                            </>
                        )}
                    </p>
                    {said && <p className="m-0 text-sm text-ink-muted">{said}</p>}
                    {trucks.length === 0 ? (
                        <p className="m-0 text-sm text-ink-muted">
                            {q || waybill !== 'any'
                                ? 'Таких відправок немає. Змініть пошук, період або ТТН.'
                                : 'За цей період відправок немає.'}
                        </p>
                    ) : (
                        <>
                            <div role="table" aria-label="Відвантаження">
                                <div
                                    role="row"
                                    className={`hidden border-b border-line pb-2 text-sm font-semibold text-ink-muted ${TRUCK_COLUMNS}`}
                                >
                                    <span role="columnheader">Коли</span>
                                    <span role="columnheader">Відпр.</span>
                                    <span role="columnheader">Замовлення</span>
                                    <span role="columnheader">Що поїхало</span>
                                    <span role="columnheader" className="text-right">
                                        Штук
                                    </span>
                                    <span role="columnheader">ТТН</span>
                                    <span role="columnheader">Хто відправив</span>
                                    <span role="columnheader">
                                        <span className="sr-only">Дії</span>
                                    </span>
                                </div>
                                {trucks.map((truck) => (
                                    <TruckRow
                                        key={truck.id}
                                        truck={truck}
                                        onOpenOrder={setOrder}
                                        onEdit={setEdited}
                                    />
                                ))}
                            </div>
                            {trucks.some((truck) => truck.voided) && (
                                <p className="m-0 text-sm text-ink-muted">
                                    Скасовані відправки у підсумок не входять.
                                </p>
                            )}
                        </>
                    )}
                    {register.hasNextPage && (
                        <div>
                            <Button
                                variant="secondary"
                                size="sm"
                                isLoading={register.isFetchingNextPage}
                                onClick={() => void register.fetchNextPage()}
                            >
                                Показати ще
                            </Button>
                        </div>
                    )}
                </div>
            ) : register.isError ? (
                <LoadFailed
                    text={`Відправки не завантажились: ${stationErrorText(register.error)}`}
                    onRetry={() => void register.refetch()}
                />
            ) : (
                <Skeleton lines={3} className="h-[120px]" />
            )}
            {edited && (
                <EditTruck
                    orderId={edited.order.id}
                    truckId={edited.id}
                    number={edited.number}
                    onClose={() => setEdited(null)}
                />
            )}
        </Card>
    );
}
