import { createPortal } from 'react-dom';
import type { WorkerInfo } from '@/types';

const ABSENCE_REASONS = [
    { id: 'sick', label: 'Лікарняний', textClass: 'text-[#60a5fa]' },
    { id: 'vacation', label: 'Відпустка', textClass: 'text-[#10b981]' },
    { id: 'personal', label: 'За свій рахунок', textClass: 'text-[#eab308]' },
    { id: 'truancy', label: 'Прогул', textClass: 'text-[#ef4444]' },
];

interface AbsenceModalProps {
    isOpen: boolean;
    worker: WorkerInfo | null;
    onClose: () => void;
    onSelect: (reason: string) => void;
}

export default function AbsenceModal({ isOpen, worker, onClose, onSelect }: AbsenceModalProps) {
    if (!isOpen || !worker) return null;

    return createPortal(
        <div className="fixed inset-0 bg-black/50 backdrop-blur-sm z-[999999] flex flex-col justify-end items-center p-4 pb-8" onClick={onClose}>
            <div className="w-full max-w-[400px] animate-fade-in-up" onClick={e => e.stopPropagation()}>
                <div className="bg-[#1c1c1e]/85 backdrop-blur-2xl rounded-[14px] overflow-hidden mb-2">
                    <div className="px-4 py-3 border-b border-white/10 text-center">
                        <h2 className="text-[#8e8e93] text-[13px] font-semibold tracking-tight">
                            {worker.full_name}
                        </h2>
                        <p className="text-[#8e8e93] text-xs mt-0.5">Оберіть причину відсутності</p>
                    </div>

                    <div className="flex flex-col">
                        {ABSENCE_REASONS.map((r) => (
                            <button
                                key={r.id}
                                onClick={() => onSelect(r.id)}
                                className={`w-full py-4 text-[20px] font-normal bg-transparent border-b border-white/10 last:border-0 hover:bg-white/10 active:bg-white/20 transition-colors ${r.textClass}`}
                            >
                                {r.label}
                            </button>
                        ))}
                    </div>
                </div>

                <button
                    onClick={onClose}
                    className="w-full py-4 bg-[#1c1c1e]/90 backdrop-blur-2xl rounded-[14px] text-[#0a84ff] text-[20px] font-semibold transition-colors active:bg-[#2c2c2e]"
                >
                    Скасувати
                </button>
            </div>
        </div>,
        document.body
    );
}