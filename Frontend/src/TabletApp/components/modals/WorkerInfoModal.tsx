import { User } from 'lucide-react';

import { Button, Modal, useConfirm } from '@/components/ui';
import type { WorkerInfo } from '@/types';
import { getWorkerSpec } from '@/lib/roles';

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
                <div
                    aria-hidden="true"
                    className="mx-auto mb-4 flex h-16 w-16 items-center justify-center rounded-full bg-surface-raised"
                >
                    <User size={40} />
                </div>
                <h2 className="mb-2 text-xl font-semibold text-ink">
                    {worker.full_name}
                </h2>
                <p className="mb-1 text-sm font-semibold text-accent-text">
                    {getWorkerSpec(worker)}
                </p>
                <p className="mb-8 text-sm font-medium text-ink-muted">ID: {worker.unique_code}</p>

                <div className="flex flex-col gap-3">
                    <Button
                        variant="secondary"
                        size="lg"
                        onClick={onClose}
                        className="w-full"
                    >
                        Закрити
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
                        className="w-full"
                    >
                        Видалити працівника
                    </Button>
                </div>
            </div>
        </Modal>
    );
}
