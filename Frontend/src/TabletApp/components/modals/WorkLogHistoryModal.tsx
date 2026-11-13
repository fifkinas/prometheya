import { Badge, Button, Modal } from '@/components/ui';
import type { WorkLogItem } from '@/types';

/**
 * A collapsed output row, opened to review or correct the individual entries.
 * The shape matches AggregatedLog in WorkLogsTab.
 *
 * It lists the defect rows beside the output and deletes either; a defect is
 * written on «Зміна › Брак» since «Р-27d» 3d-2 (the form left this modal for
 * its own tab, so the shift's scrap is read and written in one place).
 */
interface AggLogView {
    worker_name: string;
    battery_name: string;
    task_type: string;
    history: WorkLogItem[];
}

interface WorkLogHistoryModalProps {
    aggLog: AggLogView | null;
    onClose: () => void;
    onDelete: (logId: number) => void;
    isPending: boolean;
}

export default function WorkLogHistoryModal({
    aggLog,
    onClose,
    onDelete,
    isPending,
}: WorkLogHistoryModalProps) {
    if (!aggLog) return null;

    return (
        <Modal
            isOpen={!!aggLog}
            onClose={onClose}
            size="sm"
            className="max-w-[420px]"
            title={aggLog.worker_name}
            description={`${aggLog.battery_name} (${aggLog.task_type})`}
        >
            <div className="scrollbar-hide max-h-[320px] overflow-y-auto rounded-md border border-surface-hover bg-canvas p-3">
                <div className="overline mb-2">Історія записів:</div>
                {aggLog.history.map((log) => (
                    <div
                        key={log.id}
                        className="flex items-center justify-between border-b border-surface py-2.5 last:border-0"
                    >
                        <div className="flex min-w-0 flex-col gap-1">
                            <div className="flex items-center gap-2">
                                <span
                                    className={`text-lg font-semibold ${log.is_defect ? 'text-danger' : 'text-success'}`}
                                >
                                    {log.is_defect ? '-' : '+'}
                                    {log.amount} шт.
                                </span>
                                {log.is_defect && (
                                    <Badge tone="danger" size="sm">
                                        Брак
                                    </Badge>
                                )}
                            </div>
                            {/* Only when it was actually filled in. A row reading
                                «Причина: —» would put the same reproach under
                                every entry of a plant that has not started using
                                the field yet. */}
                            {log.is_defect && (log.defect_reason || log.defect_stage) && (
                                <span className="text-xs text-ink-subtle">
                                    {[log.defect_reason, log.defect_stage]
                                        .filter(Boolean)
                                        .join(' · ')}
                                </span>
                            )}
                        </div>
                        <Button
                            variant="outline"
                            size="md"
                            disabled={isPending}
                            onClick={() => log.id !== undefined && onDelete(log.id)}
                        >
                            Видалити
                        </Button>
                    </div>
                ))}
            </div>
        </Modal>
    );
}
