import type { TaskType, WorkLogItem } from '@/types';
import { Card, CardHeader, EmptyState } from '@/components/ui';

/** Output entries collapsed into one row per worker x battery x phase. */
export interface AggregatedLog {
    key: string;
    worker_id: number;
    worker_name: string;
    battery_name: string;
    task_type: TaskType;
    total_good: number;
    total_defect: number;
    history: WorkLogItem[];
}

interface HistoryListProps {
    logs: AggregatedLog[];
    onOpen: (aggLog: AggregatedLog) => void;
}

/** Today's aggregated output; each row opens the entry-history modal. */
export default function HistoryList({ logs, onOpen }: HistoryListProps) {
    return (
        <Card padding="lg">
            <CardHeader title="Історія (Сьогодні)" />
            {logs.length === 0 ? (
                <EmptyState
                    title="Записів ще немає"
                    description="Тут збирається все, що записано за сьогодні - по працівнику, батареї та процесу. Заповніть форму вище і натисніть «Додати»."
                />
            ) : (
                <div className="flex flex-col gap-3">
                    {logs.map((aggLog) => (
                        // The row opens the entry history and allows output
                        // to be deleted -- that is an action, so <button>.
                        <button
                            key={aggLog.key}
                            type="button"
                            onClick={() => onOpen(aggLog)}
                            aria-label={`Історія записів: ${aggLog.worker_name}, ${aggLog.battery_name}, ${aggLog.task_type}`}
                            className="flex w-full cursor-pointer items-center justify-between rounded-lg border border-surface-hover bg-canvas p-4 text-left shadow-sm transition-colors hover:border-accent focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent sm:p-5"
                        >
                            <span className="flex min-w-0 flex-col gap-1 pr-3">
                                <span className="truncate text-base font-semibold text-ink">
                                    {aggLog.worker_name}
                                </span>
                                <span className="truncate text-xs font-semibold text-ink-muted">
                                    <span className="text-accent-text">{aggLog.battery_name}</span>{' '}
                                    • {aggLog.task_type}
                                </span>
                            </span>
                            <span className="flex shrink-0 items-center gap-2">
                                {/* The scrap sits next to the output rather than
                                    inside it: «40» with three bad ones hidden
                                    behind it is the reading that let defects
                                    count as production for as long as they did. */}
                                {aggLog.total_defect > 0 && (
                                    <span className="tnum rounded-md bg-danger/15 px-3 py-2.5 text-sm font-semibold text-danger">
                                        −{aggLog.total_defect} брак
                                    </span>
                                )}
                                <span className="tnum rounded-md bg-success/15 px-4 py-2.5 text-lg font-semibold text-success">
                                    {aggLog.total_good}
                                </span>
                            </span>
                        </button>
                    ))}
                </div>
            )}
        </Card>
    );
}
