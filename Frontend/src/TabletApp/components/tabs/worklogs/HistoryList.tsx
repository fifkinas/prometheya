import type { TaskType, WorkLogItem } from '@/types';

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
        <div className="bg-surface rounded-3xl p-5 sm:p-8 shadow-xl border border-surface-hover">
            <h3 className="text-lg text-ink uppercase font-black tracking-widest border-b border-surface-hover pb-4 mb-5 mt-0">
                Історія (Сьогодні)
            </h3>
            {logs.length === 0 ? (
                <div className="text-center py-8 text-ink-subtle font-black uppercase tracking-widest text-sm bg-canvas rounded-2xl border border-dashed border-surface-hover">
                    Пусто
                </div>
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
                            className="flex w-full cursor-pointer items-center justify-between rounded-2xl border border-surface-hover bg-canvas p-4 text-left shadow-sm transition-colors hover:border-accent focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent sm:p-5"
                        >
                            <span className="flex min-w-0 flex-col gap-1 pr-3">
                                <span className="truncate text-base font-black text-ink">
                                    {aggLog.worker_name}
                                </span>
                                <span className="truncate text-xs font-bold uppercase text-ink-muted">
                                    <span className="text-accent-text">{aggLog.battery_name}</span>{' '}
                                    • {aggLog.task_type}
                                </span>
                            </span>
                            <span className="shrink-0 rounded-xl bg-success/15 px-4 py-2.5 text-lg font-black text-success">
                                {aggLog.total_good}
                            </span>
                        </button>
                    ))}
                </div>
            )}
        </div>
    );
}
