import { Modal } from '@/components/ui';
import type { WorkerInfo } from '@/types';

const ABSENCE_REASONS = [
    { id: 'sick', label: 'Лікарняний', textClass: 'text-info' },
    { id: 'vacation', label: 'Відпустка', textClass: 'text-success' },
    { id: 'personal', label: 'За свій рахунок', textClass: 'text-accent-text' },
    { id: 'truancy', label: 'Прогул', textClass: 'text-danger' },
];

interface AbsenceModalProps {
    isOpen: boolean;
    worker: WorkerInfo | null;
    onClose: () => void;
    onSelect: (reason: string) => void;
}

export default function AbsenceModal({ isOpen, worker, onClose, onSelect }: AbsenceModalProps) {
    // A dialog about one specific person: with nobody selected there is nothing to show.
    if (!worker) return null;

    return (
        // A bottom sheet with its own frame: this is an iOS-style list of actions, not a
        // card with a header. Escape, focus trap and focus return come from the primitive.
        <Modal
            isOpen={isOpen}
            onClose={onClose}
            placement="bottom"
            chrome={false}
            size="sm"
            className="max-w-[400px]"
        >
            <div className="mb-2 overflow-hidden rounded-[14px] bg-surface/85 backdrop-blur-2xl">
                <div className="border-b border-line px-4 py-3 text-center">
                    <h2 className="text-[13px] font-semibold tracking-tight text-ink-muted">
                        {worker.full_name}
                    </h2>
                    <p className="mt-0.5 text-xs text-ink-muted">Оберіть причину відсутності</p>
                </div>

                <div className="flex flex-col">
                    {ABSENCE_REASONS.map((r) => (
                        <button
                            key={r.id}
                            type="button"
                            onClick={() => onSelect(r.id)}
                            className={`w-full border-b border-line bg-transparent py-4 text-[20px] font-normal transition-colors last:border-0 hover:bg-line focus-visible:outline focus-visible:-outline-offset-2 focus-visible:outline-accent active:bg-surface-hover ${r.textClass}`}
                        >
                            {r.label}
                        </button>
                    ))}
                </div>
            </div>

            <button
                type="button"
                onClick={onClose}
                className="w-full rounded-[14px] bg-surface/90 py-4 text-[20px] font-semibold text-info backdrop-blur-2xl transition-colors focus-visible:outline focus-visible:-outline-offset-2 focus-visible:outline-accent active:bg-surface-raised"
            >
                Скасувати
            </button>
        </Modal>
    );
}
