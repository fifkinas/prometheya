import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';

import { productionApi, type UnattributedRun } from '@/api/production.api';
import { productionKeys } from '@/api/queryKeys';
import { Button, Skeleton } from '@/components/ui';
import { stationErrorText } from '@/features/stations/stationErrors';
import { plural } from '@/lib/plural';

import { stagesLine } from './creditTrades';
import { kyivClock } from './kyivClock';
import RecreditRunModal, { type RunTable } from './RecreditRunModal';

/**
 * «Нічиї скани» under the board's «Не зараховано нікому» («КЯ-13»): the day's
 * scans nobody was bound for, by table and by run — one person who sat down
 * without signing in, as the gaps between the scans tell it — each with
 * «Зарахувати людині…». The same scans as the board's number, so the two
 * cannot disagree; a handheld scan with no table is said in words, since a
 * table's run cannot hold it.
 */
export default function UnattributedRuns({ day }: { day: string }) {
    const [open, setOpen] = useState<{ table: RunTable; run: UnattributedRun } | null>(null);
    const runs = useQuery({
        queryKey: productionKeys.unattributed(day),
        queryFn: () => productionApi.getUnattributed(day),
    });

    if (runs.isPending) return <Skeleton lines={3} />;
    if (runs.isError) {
        return (
            <div role="alert" className="flex flex-col items-start gap-2 text-sm text-danger">
                {stationErrorText(runs.error)}
                <Button size="sm" variant="secondary" onClick={() => void runs.refetch()}>
                    Завантажити ще раз
                </Button>
            </div>
        );
    }
    const data = runs.data;

    return (
        <section aria-label="Нічиї скани" className="flex flex-col gap-3">
            {data.tables.length === 0 && (
                <p className="m-0 text-sm text-ink-muted">
                    За цей день за столами нічиїх сканів немає.
                </p>
            )}
            {data.tables.map((table) => (
                <div key={table.workplace_id} className="rounded-md border border-line">
                    <h4 className="m-0 border-b border-line px-3 py-2 text-sm font-semibold text-ink">
                        {`Стіл «${table.workplace_label ?? table.workplace_code ?? '—'}»`}
                        <span className="ml-2 font-normal text-ink-muted">
                            {`${table.count} ${plural(table.count, 'скан', 'скани', 'сканів')}`}
                        </span>
                    </h4>
                    <ul className="divide-y divide-line">
                        {table.runs.map((run) => (
                            <li
                                key={run.event_ids[0] ?? run.start}
                                className="flex flex-wrap items-center gap-x-4 gap-y-1 px-3 py-2 text-sm"
                            >
                                <span className="tnum font-semibold text-ink">
                                    {`${kyivClock(run.start)}–${kyivClock(run.end)}`}
                                </span>
                                <span className="tnum text-ink">
                                    {`${run.count} ${plural(run.count, 'скан', 'скани', 'сканів')}`}
                                </span>
                                <span className="text-ink-muted">{stagesLine(run.stages)}</span>
                                <Button
                                    size="sm"
                                    variant="outline"
                                    className="ml-auto"
                                    onClick={() => setOpen({ table, run })}
                                >
                                    Зарахувати людині…
                                </Button>
                            </li>
                        ))}
                    </ul>
                </div>
            ))}
            {data.without_table > 0 && (
                <p className="m-0 text-sm text-ink-muted">
                    {`Без столу: ${data.without_table} — їх зараховують по одному на сторінці виробу («Знайти виріб»).`}
                </p>
            )}
            <p className="m-0 text-xs text-ink-muted">
                {`Скани одного столу з перервою не довше ${data.gap_minutes} хв — один проміжок.`}
            </p>
            {open && (
                <RecreditRunModal table={open.table} run={open.run} onClose={() => setOpen(null)} />
            )}
        </section>
    );
}
