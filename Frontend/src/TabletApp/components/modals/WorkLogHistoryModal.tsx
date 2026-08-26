import { useState } from 'react';

import { Badge, Button, Input, Modal, Select } from '@/components/ui';
import type { DefectOptions, WorkLogItem } from '@/types';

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
    onAddDefect: (amount: string, reason: string, stage: string) => void;
    // `| undefined` explicitly: exactOptionalPropertyTypes is on, so a query
    // that has not resolved yet cannot be passed through a bare `?:`.
    defectOptions?: DefectOptions | undefined;
    isPending: boolean;
}

export default function WorkLogHistoryModal({
    aggLog,
    onClose,
    onDelete,
    onAddDefect,
    defectOptions,
    isPending,
}: WorkLogHistoryModalProps) {
    const [defectAmount, setDefectAmount] = useState('');
    const [reason, setReason] = useState('');
    const [stage, setStage] = useState('');
    // Collapsed by default, and that is the whole design. The amount is the one
    // thing a foreman must supply (owner decision, 18.08.2026); putting two
    // more fields in his way at the moment he is holding a scrapped battery is
    // how a form starts getting answered with whatever is quickest.
    const [showDetails, setShowDetails] = useState(false);

    if (!aggLog) return null;

    const handleAdd = () => {
        onAddDefect(defectAmount, reason, stage);
        setDefectAmount('');
        setReason('');
        setStage('');
        setShowDetails(false);
    };

    // «Не вказано» is a real option rather than the Select's `placeholder`,
    // which renders as a DISABLED option: with it, a foreman who picked a
    // reason by mistake could never take it back short of closing the modal.
    // The field is optional, so emptying it has to stay possible.
    const NOT_SPECIFIED = { value: '', label: 'Не вказано' };
    const reasonOptions = [
        NOT_SPECIFIED,
        ...(defectOptions?.reasons ?? []).map((r) => ({ value: r.code, label: r.code })),
    ];
    const stageOptions = [
        NOT_SPECIFIED,
        ...(defectOptions?.stages ?? []).map((s) => ({ value: s, label: s })),
    ];
    const hasDetails = (defectOptions?.reasons.length ?? 0) > 0;

    return (
        <Modal
            isOpen={!!aggLog}
            onClose={onClose}
            size="sm"
            className="max-w-[420px]"
            title={aggLog.worker_name}
            description={`${aggLog.battery_name} (${aggLog.task_type})`}
        >
            <div className="scrollbar-hide mb-5 max-h-[200px] overflow-y-auto rounded-md border border-surface-hover bg-canvas p-3">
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

            <div className="rounded-md border border-danger/30 bg-danger/15 p-4">
                <div className="overline mb-3">Зафіксувати брак</div>
                <div className="flex items-start gap-3">
                    <Input
                        type="number"
                        inputMode="numeric"
                        aria-label="Кількість браку"
                        placeholder="Кількість…"
                        value={defectAmount}
                        onChange={(e) => setDefectAmount(e.target.value)}
                        className="text-center text-lg font-semibold"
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

                {hasDetails && (
                    <div className="mt-3">
                        <button
                            type="button"
                            aria-expanded={showDetails}
                            onClick={() => setShowDetails((open) => !open)}
                            className="text-sm font-semibold text-ink-subtle underline-offset-4 hover:underline"
                        >
                            {showDetails ? '▴' : '▾'} Деталі (необов&apos;язково)
                        </button>

                        {showDetails && (
                            <div className="mt-3 flex flex-col gap-3">
                                <Select
                                    label="Причина"
                                    selectSize="sm"
                                    options={reasonOptions}
                                    value={reason}
                                    onChange={(e) => setReason(e.target.value)}
                                />
                                <Select
                                    label="Де виявлено"
                                    selectSize="sm"
                                    options={stageOptions}
                                    value={stage}
                                    onChange={(e) => setStage(e.target.value)}
                                />
                            </div>
                        )}
                    </div>
                )}
            </div>
        </Modal>
    );
}
