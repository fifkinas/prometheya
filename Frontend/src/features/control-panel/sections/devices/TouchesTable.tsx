import { useQuery } from '@tanstack/react-query';

import { devicesApi, type TableTouches } from '@/api/devices.api';
import { staffKeys } from '@/api/queryKeys';
import { Card, CardHeader, LoadFailed, Skeleton } from '@/components/ui';
import { stationErrorText } from '@/features/stations/stationErrors';

import { TOUCH_DAYS, dayLabel } from './words';

/**
 * «Дотики за 14 днів» («Т-6a»): the pilot's comparison at two weeks, read on
 * one screen — a row per day, a column per table a device stands at, each
 * cell «дотики / з телефона». A table and not a chart: three tables and
 * fourteen days are forty-two pairs of small numbers, and the owner reads
 * them as numbers («here nobody touched the screen; there the phone did it»).
 *
 * The rows come from the server in the same day order for every table, so
 * the first table's days are the rows. Refetched every five minutes: a
 * fortnight's count does not move with the device pushes of a morning. A
 * refetch that fails keeps the numbers it could not replace, and says so.
 */
export default function TouchesTable() {
    const query = useQuery({
        queryKey: staffKeys.deviceTouches(TOUCH_DAYS),
        queryFn: () => devicesApi.getTouches(TOUCH_DAYS),
        refetchInterval: 300_000,
    });

    const retry = () => void query.refetch();

    return (
        <Card padding="md" className="min-w-0">
            <CardHeader
                title="Дотики за 14 днів"
                subtitle="Скільки разів за день торкалися екрана столу (планшет, ПК) і скільки разів стіл відкривали з телефона. Звідси після пілоту видно, де потрібен монітор."
            />
            {query.data ? (
                <div className="flex flex-col gap-3">
                    {query.isError && (
                        <LoadFailed
                            text={`Дотики не оновилися, показано останні: ${stationErrorText(query.error)}`}
                            onRetry={retry}
                            busy={query.isFetching}
                        />
                    )}
                    <TouchesGrid tables={query.data} />
                </div>
            ) : query.isError ? (
                <LoadFailed
                    text={`Дотики не завантажилися: ${stationErrorText(query.error)}`}
                    onRetry={retry}
                />
            ) : (
                <Skeleton lines={3} className="h-[96px]" />
            )}
        </Card>
    );
}

export function TouchesGrid({ tables }: { tables: TableTouches[] }) {
    const days = tables[0]?.days.map((row) => row.day) ?? [];
    if (tables.length === 0 || days.length === 0) {
        return (
            <p className="m-0 text-sm text-ink-muted">
                Жоден планшет чи ПК ще не стоїть за столом - рахувати нема чого.
            </p>
        );
    }
    return (
        <div className="overflow-x-auto">
            <table className="w-full border-collapse text-sm tabular-nums">
                <caption className="pb-1 text-left text-xs text-ink-subtle">
                    У клітинці: дотики екрана / відкриття з телефона
                </caption>
                <thead>
                    <tr className="border-b border-line text-left text-ink-muted">
                        <th scope="col" className="py-2 pr-4 font-semibold">
                            День
                        </th>
                        {tables.map((table) => (
                            <th
                                key={table.code}
                                scope="col"
                                className="px-2 py-2 text-right font-semibold"
                            >
                                {table.label}
                            </th>
                        ))}
                    </tr>
                </thead>
                <tbody>
                    {days.map((day, index) => (
                        <tr key={day} className="border-b border-line">
                            <th
                                scope="row"
                                className="whitespace-nowrap py-1.5 pr-4 text-left font-normal text-ink-muted"
                            >
                                {dayLabel(day)}
                            </th>
                            {tables.map((table) => {
                                const cell = table.days[index];
                                return (
                                    <td
                                        key={table.code}
                                        className="whitespace-nowrap px-2 py-1.5 text-right text-ink"
                                    >
                                        {cell ? `${cell.touches} / ${cell.phone_opens}` : '-'}
                                    </td>
                                );
                            })}
                        </tr>
                    ))}
                </tbody>
            </table>
        </div>
    );
}
