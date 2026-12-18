import { useQuery } from '@tanstack/react-query';

import { directorApi } from '@/api/director.api';
import { directorKeys } from '@/api/queryKeys';
import { StatCard } from '@/components/ui';
import { formatFullDate } from '@/lib/date';

interface PersonOutputProps {
    workerId: number;
    /** The day the panel is showing. */
    attDate: string;
    /** Labels printed FOR this person today, from the roster payload. */
    printedToday: number;
    /** Whether `attDate` is today — the printed figure is a today-only number. */
    isToday: boolean;
}

/**
 * What this person made on the chosen day.
 *
 * The good/defect figures come from `/director/analytics/output`, which is
 * built by the same core/output.py merge the evening export uses — so a number
 * read here is the number that will be in the file. No arithmetic happens in
 * this component on purpose: every screen that summed these rows its own way is
 * how a doubled total once stayed invisible for months.
 *
 * The printed-labels figure is shown beside it and named for what it is. They
 * are two different counts of one person's day — a label is printed before the
 * work, the work is written after it — and the plant reads them as one number
 * that disagrees with itself. Saying which is which is not a decision about
 * which one the shop board should show; that question is still the owner's.
 */
export default function PersonOutput({
    workerId,
    attDate,
    printedToday,
    isToday,
}: PersonOutputProps) {
    const { data: rows = [], isLoading } = useQuery({
        queryKey: directorKeys.workerOutput(attDate),
        queryFn: () => directorApi.getWorkerOutput(attDate),
    });

    const row = rows.find((r) => r.worker_id === workerId);
    const good = row?.good ?? 0;
    const defect = row?.defect ?? 0;

    // «Р-27m» (P-156 D7): a day with nothing says so, never a row of zeros.
    const empty = !isLoading && !row;

    return (
        <div className="flex flex-col gap-4">
            {!empty && (
                <div className="grid gap-3 sm:grid-cols-3">
                    <StatCard label="Придатних" value={isLoading ? '…' : good} />
                    <StatCard label="Браку" value={isLoading ? '…' : defect} />
                    <StatCard
                        label="Частка браку"
                        value={isLoading ? '…' : `${(row?.defect_rate ?? 0).toFixed(1)}%`}
                    />
                </div>
            )}

            {empty && (
                <p className="text-sm text-ink-muted">
                    За {formatFullDate(attDate)} виробітку не записано. Це не помилка: у звіт
                    потрапляє лише те, що бригадир записав у зміну.
                </p>
            )}

            {isToday && (
                <div className="rounded-lg border border-line bg-surface-raised/40 p-4">
                    <p className="text-sm font-semibold text-ink">
                        Надруковано наклейок сьогодні: {printedToday}
                    </p>
                    <p className="mt-1 text-xs leading-relaxed text-ink-muted">
                        Це інше число: наклейку друкують перед роботою, а виробіток записують після
                        неї. Розбіжність між ними - нормальна протягом зміни; у зарплату йде
                        виробіток.
                    </p>
                </div>
            )}
        </div>
    );
}
