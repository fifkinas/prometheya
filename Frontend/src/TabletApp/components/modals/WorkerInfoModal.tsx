import { Button, Modal, useConfirm } from '@/components/ui';
import type { WorkerInfo } from '@/types';
import { getWorkerSpec } from '@/TabletApp/components/useForemanDashboard';

interface WorkerInfoModalProps {
    worker: WorkerInfo | null;
    onClose: () => void;
    onDelete: (id: number) => void;
}

export default function WorkerInfoModal({ worker, onClose, onDelete }: WorkerInfoModalProps) {
    const confirm = useConfirm();
    if (!worker) return null;

    return (
        <Modal isOpen={!!worker} onClose={onClose} size="sm" className="max-w-[360px]">
            <div className="text-center">
                <div className="mb-4 text-6xl" aria-hidden="true">
                    👤
                </div>
                <h2 className="mb-2 text-xl font-black tracking-wide text-ink">
                    {worker.full_name}
                </h2>
                <p className="mb-1 text-sm font-bold uppercase tracking-widest text-accent-text">
                    {getWorkerSpec(worker)}
                </p>
                <p className="mb-8 text-sm font-medium text-ink-muted">ID: {worker.unique_code}</p>

                <div className="flex flex-col gap-3">
                    <Button
                        variant="secondary"
                        size="lg"
                        onClick={onClose}
                        className="w-full border-transparent bg-surface-raised hover:bg-line-strong"
                    >
                        ЗАКРИТИ
                    </Button>
                    <Button
                        variant="danger"
                        size="lg"
                        onClick={async () => {
                            const ok = await confirm({
                                title: `Видалити ${worker.full_name}?`,
                                message:
                                    'Разом із працівником зникнуть його явка, виробіток і журнал друку. Дію не можна скасувати.',
                                confirmLabel: 'Видалити',
                                danger: true,
                            });
                            if (ok) onDelete(worker.id);
                        }}
                        className="w-full border-transparent !bg-danger/15 !text-danger hover:!bg-danger/15"
                    >
                        ВИДАЛИТИ ПРАЦІВНИКА
                    </Button>
                </div>
            </div>
        </Modal>
    );
}
