import { useState } from 'react';
import { keepPreviousData, useQuery } from '@tanstack/react-query';

import { ordersApi, UnitStageSchema, type UnitStage } from '@/api/orders.api';
import { orderKeys } from '@/api/queryKeys';
import { LoadFailed, Pagination, Select, Skeleton } from '@/components/ui';
import { stationErrorText } from '@/features/stations/stationErrors';

import { kyivDayClock } from '../../production/kyivClock';
import { pieces } from '../words';
import { packStageWord } from './boardRows';

const ALL = 'all';

const STAGE_OPTIONS = [
    { value: ALL, label: 'Усі етапи' },
    ...UnitStageSchema.options.map((stage) => ({ value: stage, label: packStageWord(stage) })),
];

/**
 * The packs behind one article line of the board «В роботі» («ЗВ-2», P-91
 * §2): serial, where it stands, the last scan — and who scanned it for the
 * plant (the server sends the person to a `VIEW_PRODUCTION` holder only). 200
 * a page from the server, one stage or every stage.
 */
export function OrderPacks({ orderId, itemId }: { orderId: number; itemId: number }) {
    const [stage, setStage] = useState<UnitStage | null>(null);
    const [page, setPage] = useState(1);
    const packs = useQuery({
        queryKey: orderKeys.units(orderId, itemId, stage, page),
        queryFn: () => ordersApi.units(orderId, { itemId, stage, page }),
        placeholderData: keepPreviousData,
    });
    const retry = () => void packs.refetch();
    const data = packs.data;

    const filter = (
        <Select
            label="Етап"
            selectSize="sm"
            options={STAGE_OPTIONS}
            value={stage ?? ALL}
            onChange={(event) => {
                const parsed = UnitStageSchema.safeParse(event.target.value);
                setStage(parsed.success ? parsed.data : null);
                setPage(1);
            }}
        />
    );

    if (!data) {
        return packs.isError ? (
            <LoadFailed
                text={`Пакети не завантажились: ${stationErrorText(packs.error)}`}
                onRetry={retry}
                busy={packs.isFetching}
            />
        ) : (
            <Skeleton lines={3} />
        );
    }

    return (
        <div
            className={`flex flex-col gap-3 ${packs.isPlaceholderData ? 'is-stale' : ''}`}
            aria-busy={packs.isPlaceholderData || undefined}
        >
            <div className="flex flex-wrap items-end gap-3">
                <div className="w-56">{filter}</div>
                <p className="m-0 text-sm text-ink-muted tnum">
                    {stage ? `${packStageWord(stage)}: ` : 'Усього: '}
                    {pieces(data.total)}
                </p>
            </div>
            {packs.isError && (
                <LoadFailed
                    text={`Пакети не оновились, показано останні: ${stationErrorText(packs.error)}`}
                    onRetry={retry}
                    busy={packs.isFetching}
                />
            )}
            {data.units.length === 0 ? (
                <p className="m-0 text-sm text-ink-muted">
                    {stage
                        ? 'Пакетів цього виробу на цьому етапі немає.'
                        : 'Пакетів цього виробу за замовленням ще не надруковано.'}
                </p>
            ) : (
                <div className="overflow-x-auto">
                    <table className="w-full border-collapse text-sm tabular-nums">
                        <thead>
                            <tr className="border-b border-line text-left text-ink-muted">
                                <th scope="col" className="py-2 pr-4 font-semibold">
                                    Номер
                                </th>
                                <th scope="col" className="px-2 py-2 font-semibold">
                                    Етап
                                </th>
                                <th scope="col" className="px-2 py-2 font-semibold">
                                    Останній скан
                                </th>
                                {data.shows_people && (
                                    <th scope="col" className="px-2 py-2 font-semibold">
                                        Хто
                                    </th>
                                )}
                            </tr>
                        </thead>
                        <tbody>
                            {data.units.map((unit) => (
                                <tr key={unit.serial} className="border-b border-line">
                                    <td className="py-1.5 pr-4 font-mono text-ink">
                                        {unit.serial}
                                    </td>
                                    <td className="px-2 py-1.5 text-ink">
                                        {packStageWord(unit.stage)}
                                    </td>
                                    <td className="px-2 py-1.5 text-ink-muted">
                                        {unit.last_scan_at
                                            ? kyivDayClock(unit.last_scan_at)
                                            : 'ще не скановано'}
                                    </td>
                                    {data.shows_people && (
                                        <td className="px-2 py-1.5 text-ink">
                                            {unit.person?.full_name ?? '-'}
                                        </td>
                                    )}
                                </tr>
                            ))}
                        </tbody>
                    </table>
                </div>
            )}
            <Pagination page={data.page} pageCount={data.pages} onChange={setPage} />
        </div>
    );
}
