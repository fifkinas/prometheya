import { createPortal } from 'react-dom';
import { Button } from '@/components/ui/Button';
import type { WorkerInfo } from '@/types';
import { getWorkerSpec } from '@/TabletApp/components/useForemanDashboard';

interface WorkerInfoModalProps {
    worker: WorkerInfo | null;
    onClose: () => void;
    onDelete: (id: number) => void;
}

export default function WorkerInfoModal({ worker, onClose, onDelete }: WorkerInfoModalProps) {
    if (!worker) return null;

    return createPortal(
        <div className="fixed inset-0 bg-black/85 backdrop-blur-sm z-[999999] flex justify-center items-center p-4" onClick={onClose}>
            <div className="bg-[#1c1c1e] p-6 sm:p-8 rounded-[24px] w-full max-w-[360px] border border-[#2c2c2e] text-center shadow-2xl animate-fade-in" onClick={e => e.stopPropagation()}>
                <div className="text-6xl mb-4">👤</div>
                <h2 className="text-white mb-2 text-xl font-black tracking-wide">{worker.full_name}</h2>
                <p className="text-[#eab308] text-sm mb-1 font-bold uppercase tracking-widest">{getWorkerSpec(worker)}</p>
                <p className="text-[#8e8e93] text-sm mb-8 font-medium">ID: {worker.unique_code}</p>

                <div className="flex flex-col gap-3">
                    <Button variant="secondary" size="lg" onClick={onClose} className="w-full border-transparent bg-[#2c2c2e] hover:bg-[#3a3a3c]">
                        ЗАКРИТИ
                    </Button>
                    <Button
                        variant="danger"
                        size="lg"
                        onClick={() => { if(window.confirm(`Видалити працівника ${worker.full_name}?`)) { onDelete(worker.id); } }}
                        className="w-full !bg-red-500/10 !text-red-500 border-transparent hover:!bg-red-500/20"
                    >
                        ВИДАЛИТИ ПРАЦІВНИКА
                    </Button>
                </div>
            </div>
        </div>,
        document.body
    );
}