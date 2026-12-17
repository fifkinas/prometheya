import { useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';

import { productionApi, type DashboardPerson, type ReconciliationRow } from '@/api/production.api';
import { productionKeys } from '@/api/queryKeys';
import { Badge, Button, Skeleton, type BadgeTone } from '@/components/ui';
import { STATION_KIND_LABELS } from '@/features/production/stageLabels';
import { stationErrorText } from '@/features/stations/stationErrors';
import ReconciliationDrilldown, { type DrilldownSubject } from './ReconciliationDrilldown';
import ReconciliationExit from './ReconciliationExit';
import ReconciliationPeriodRefusals from './ReconciliationPeriodRefusals';
import ReconciliationRefusals from './ReconciliationRefusals';

/** From this far apart the row is worth a look… */
const WARN_FROM = 1;
/** …and from this far, somebody's book is wrong. */
const DANGER_FROM = 5;

function deltaTone(delta: number): BadgeTone | null {
    const size = Math.abs(delta);
    if (size >= DANGER_FROM) return 'danger';
    if (size >= WARN_FROM) return 'warning';
    return null;
}

/** «+3» / «−3» with a real minus: a hyphen next to a digit reads as a dash. */
function signed(delta: number): string {
    if (delta > 0) return `+${delta}`;
    if (delta < 0) return `−${Math.abs(delta)}`;
    return '0';
}

/** A row's identity: the id, never the name — two namesakes are two people. */
function rowKey(row: ReconciliationRow): string {
    return `${row.worker_id ?? 'deleted'}:${row.battery_name}:${row.task}`;
}

interface ReconciliationViewProps {
    attDate: string;
    /**
     * The board's people for the same day, already the reader's own («КЯ-16»):
     * the refusals' person filter is filled from them, never a second read.
     */
    people?: DashboardPerson[] | undefined;
}

/**
 * «Звірка»: the scan book against the foreman's book, per person, article
 * and task («З-8»).
 *
 * The rows arrive joined on `worker_id` and are drawn one per row, never
 * grouped by name here — the two namesakes the plant already has must not
 * become one person with the sum of both days. A deleted worker's rows carry
 * `worker_id: null` and the server's «картку видалено»; they stay rows of
 * their own and open nothing, since there is no card to open.
 *
 * Sorted by the size of the gap, biggest first, whatever order they came in:
 * the question the screen answers is «where do the books disagree», and the
 * answer is the top of the table. The sort is stable, so equal gaps keep the
 * server's name order.
 */
export default function ReconciliationView({ attDate, people }: ReconciliationViewProps) {
    const [subject, setSubject] = useState<DrilldownSubject | null>(null);

    const { data, isPending, isError, error, refetch } = useQuery({
        queryKey: productionKeys.reconciliation(attDate),
        queryFn: () => productionApi.getReconciliation(attDate),
        refetchInterval: 120_000,
        staleTime: 30_000,
    });

    const rows = useMemo(
        () => [...(data?.rows ?? [])].sort((a, b) => Math.abs(b.delta) - Math.abs(a.delta)),
        [data],
    );

    if (isPending) return <Skeleton lines={5} />;

    if (isError) {
        return (
            <div role="alert" className="flex flex-col items-start gap-3 text-sm text-danger">
                {stationErrorText(error)}
                <Button size="sm" variant="secondary" onClick={() => void refetch()}>
                    Завантажити звірку ще раз
                </Button>
            </div>
        );
    }

    const { totals } = data;

    return (
        <div className="flex flex-col gap-4">
            <p className="text-sm font-semibold text-ink">
                Дві книги ведуться паралельно. Поки не зійдуться - платить табель бригадира.
            </p>

            <ReconciliationExit />

            {rows.length === 0 ? (
                // No row can still mean scans: every one of them unbound, or
                // made by a card deleted since, is counted in `unattributed`
                // and joins nobody. «No scans» would then contradict the
                // totals right below it (review, 11.09.2026).
                <p className="text-sm text-ink-muted">
                    {totals.unattributed > 0
                        ? 'Звіряти нема з чим: сканування за цей день є, але жодне не записане на людину, а бригадир нічого не записав. Скан рахується людині, коли вона закріплена за столом: для цього працівник сканує телефоном QR-код столу.'
                        : 'Звіряти ще нічого: за цей день немає ні сканувань, ні записів бригадира.'}
                </p>
            ) : (
                <div className="max-h-[480px] overflow-auto rounded-md border border-line">
                    <table className="w-full min-w-[640px] border-collapse text-sm">
                        <thead className="sticky top-0 z-10 bg-surface-raised">
                            <tr className="text-left text-xs uppercase tracking-wide text-ink-muted">
                                <th scope="col" className="px-3 py-2 font-semibold">
                                    Працівник
                                </th>
                                <th scope="col" className="px-3 py-2 font-semibold">
                                    Виріб
                                </th>
                                <th scope="col" className="px-3 py-2 text-right font-semibold">
                                    Сканування
                                </th>
                                <th scope="col" className="px-3 py-2 text-right font-semibold">
                                    Бригадир
                                </th>
                                <th scope="col" className="px-3 py-2 text-right font-semibold">
                                    Розбіжність
                                </th>
                            </tr>
                        </thead>
                        <tbody>
                            {rows.map((row, rowIndex) => {
                                const tone = deltaTone(row.delta);
                                const workerId = row.worker_id;
                                return (
                                    <tr
                                        // The place breaks a tie: two masked people on one
                                        // battery and task carry the same null id.
                                        key={`${rowKey(row)}:${row.worker_id === null ? rowIndex : ''}`}
                                        data-testid="reconciliation-row"
                                        className="border-t border-line"
                                    >
                                        <th
                                            scope="row"
                                            className="px-3 py-2 text-left font-semibold"
                                        >
                                            {workerId === null ? (
                                                <span className="italic text-ink-muted">
                                                    {row.full_name}
                                                </span>
                                            ) : (
                                                <button
                                                    type="button"
                                                    className="text-left text-ink underline decoration-line-strong underline-offset-4 hover:decoration-accent"
                                                    onClick={() =>
                                                        setSubject({
                                                            worker_id: workerId,
                                                            full_name: row.full_name,
                                                        })
                                                    }
                                                >
                                                    {row.full_name}
                                                </button>
                                            )}
                                        </th>
                                        <td className="px-3 py-2">
                                            <span className="text-ink">{row.battery_name}</span>{' '}
                                            <span className="text-xs text-ink-muted">
                                                {STATION_KIND_LABELS[row.task]}
                                            </span>
                                        </td>
                                        <td className="tnum px-3 py-2 text-right text-ink">
                                            {row.scanned}
                                        </td>
                                        <td className="tnum px-3 py-2 text-right text-ink">
                                            {row.foreman}
                                        </td>
                                        <td className="tnum px-3 py-2 text-right">
                                            {tone ? (
                                                <Badge tone={tone} size="sm">
                                                    {signed(row.delta)}
                                                </Badge>
                                            ) : (
                                                <span className="text-ink-subtle">0</span>
                                            )}
                                        </td>
                                    </tr>
                                );
                            })}
                        </tbody>
                    </table>
                </div>
            )}

            <dl className="tnum grid grid-cols-2 gap-x-6 gap-y-2 text-sm sm:grid-cols-4">
                <div>
                    <dt className="text-xs text-ink-muted">Сканувань</dt>
                    <dd className="font-semibold text-ink">{totals.scanned}</dd>
                </div>
                <div>
                    <dt className="text-xs text-ink-muted">У табелі бригадира</dt>
                    <dd className="font-semibold text-ink">{totals.foreman}</dd>
                </div>
                <div>
                    <dt className="text-xs text-ink-muted">Без закріплення</dt>
                    <dd className="font-semibold text-ink">{totals.unattributed}</dd>
                </div>
                <div>
                    <dt className="text-xs text-ink-muted">Закріплено за людьми</dt>
                    {/* Null on a day without scans: «0 %» would say nobody
                        bound, which is a different and alarming fact. */}
                    <dd className="font-semibold text-ink">
                        {totals.bind_rate === null ? '-' : `${Math.round(totals.bind_rate * 100)}%`}
                    </dd>
                </div>
            </dl>

            <ReconciliationRefusals refusals={data.refusals} />

            <ReconciliationPeriodRefusals attDate={attDate} people={people} />

            <ReconciliationDrilldown
                subject={subject}
                date={attDate}
                rows={
                    subject
                        ? (data.rows ?? []).filter((r) => r.worker_id === subject.worker_id)
                        : []
                }
                onClose={() => setSubject(null)}
            />
        </div>
    );
}
