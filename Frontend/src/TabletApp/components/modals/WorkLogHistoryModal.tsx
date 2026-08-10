import { useState } from 'react';

import { Badge, Button, Input, Modal } from '@/components/ui';
import type { WorkLogItem } from '@/types';

/**
 * A collapsed output row, opened to review or correct the individual entries.
 * The shape matches AggregatedLog in WorkLogsTab.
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
    onAddDefect: (amount: string) => void;
    isPending: boolean;
}

export default function WorkLogHistoryModal({
    aggLog,
    onClose,
    onDelete,
    onAddDefect,
    isPending,
}: WorkLogHistoryModalProps) {
    const [defectAmount, setDefectAmount] = useState('');

    if (!aggLog) return null;

    const handleAdd = () => {
        onAddDefect(defectAmount);
        setDefectAmount('');
    };

    return (
        <Modal
            isOpen={!!aggLog}
            onClose={onClose}
            size="sm"
            className="max-w-[420px]"
            title={aggLog.worker_name}
            description={`${aggLog.battery_name} (${aggLog.task_type})`}
        >
            <div className="scrollbar-hide mb-5 max-h-[200px] overflow-y-auto rounded-xl border border-surface-hover bg-canvas p-3">
                <div className="mb-2 text-xs font-bold uppercase tracking-widest text-ink-muted">
                    Історія записів:
                </div>
                {aggLog.history.map((log) => (
                    <div
                        key={log.id}
                        className="flex items-center justify-between border-b border-surface py-2.5 last:border-0"
                    >
                        <div className="flex items-center gap-2">
                            <span
                                className={`text-lg font-black ${log.is_defect ? 'text-danger' : 'text-success'}`}
                            >
                                {log.is_defect ? '-' : '+'}
                                {log.amount} шт.
                            </span>
                            {log.is_defect && (
                                <Badge tone="danger" size="sm">
                                    БРАК
                                </Badge>
                            )}
                        </div>
                        <Button
                            variant="outline"
                            size="sm"
                            disabled={isPending}
                            onClick={() => log.id !== undefined && onDelete(log.id)}
                        >
                            Видалити
                        </Button>
                    </div>
                ))}
            </div>

            <div className="rounded-xl border border-danger/30 bg-danger/15 p-4">
                <div className="mb-3 text-xs font-bold uppercase tracking-widest text-danger">
                    Зафіксувати брак
                </div>
                <div className="flex items-start gap-3">
                    <Input
                        type="number"
                        inputMode="numeric"
                        aria-label="Кількість браку"
                        placeholder="Кількість..."
                        value={defectAmount}
                        onChange={(e) => setDefectAmount(e.target.value)}
                        className="text-center text-lg font-black"
                    />
                    <Button
                        variant="danger"
                        size="lg"
                        onClick={handleAdd}
                        disabled={isPending || !defectAmount}
                    >
                        Додати
                    </Button>
                </div>
            </div>
        </Modal>
    );
}
