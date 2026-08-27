import { Archive, Trash2 } from 'lucide-react';

import { Avatar, Button, Modal, useConfirm } from '@/components/ui';
import { workerPhotoUrl } from '@/api/workerPhotos.api';
import type { WorkerInfo } from '@/types';
import { getWorkerSpec } from '@/lib/roles';

interface WorkerInfoModalProps {
    worker: WorkerInfo | null;
    onClose: () => void;
    /**
     * The owner, 20.08.2026: «или удалить человека полностью, или в архив».
     * Both come out of this card, because this is where a foreman stands when
     * somebody stops coming in.
     */
    onRemove: (id: number, mode: 'archive' | 'delete') => void;
}

export default function WorkerInfoModal({ worker, onClose, onRemove }: WorkerInfoModalProps) {
    const confirm = useConfirm();
    if (!worker) return null;

    return (
        <Modal isOpen={!!worker} onClose={onClose} size="sm" className="max-w-[360px]">
            <div className="text-center">
                {/* The big one, not the row's thumbnail: this is the card a
                    foreman opens to be sure he has the right person. Tapping it
                    goes bigger still — on a wall tablet, at arm's length,
                    64 pixels of face is not always enough to be sure. */}
                <Avatar
                    name={worker.full_name}
                    src={workerPhotoUrl(worker.id, 'full', worker.photo_version)}
                    fullSrc={workerPhotoUrl(worker.id, 'full', worker.photo_version)}
                    size="lg"
                    className="mx-auto mb-4"
                />
                <h2 className="mb-2 text-xl font-semibold text-ink">{worker.full_name}</h2>
                <p className="mb-1 text-sm font-semibold text-accent-text">
                    {getWorkerSpec(worker)}
                </p>
                <p className="mb-8 text-sm font-medium text-ink-muted">ID: {worker.unique_code}</p>

                <div className="flex flex-col gap-3">
                    <Button variant="secondary" size="lg" onClick={onClose} className="w-full">
                        Закрити
                    </Button>
                    <Button
                        variant="secondary"
                        size="lg"
                        onClick={async () => {
                            const ok = await confirm({
                                title: `Перевести ${worker.full_name} в архів?`,
                                message:
                                    `Зникне зі списку явки. Табельний номер ${worker.unique_code} ` +
                                    'лишається закріпленим за ним назавжди — нікому іншому його не ' +
                                    'видати. Явка та виробіток за минулі зміни залишаються у звітах. ' +
                                    'Повернути може «Керівник».',
                                confirmLabel: 'Перевести в архів',
                            });
                            if (ok) onRemove(worker.id, 'archive');
                        }}
                        className="w-full"
                    >
                        <Archive size={18} aria-hidden="true" />В архів
                    </Button>
                    <Button
                        variant="danger"
                        size="lg"
                        onClick={async () => {
                            const ok = await confirm({
                                title: `Видалити ${worker.full_name} назавжди?`,
                                message:
                                    'Разом із працівником зникне його журнал друку, а табельний ' +
                                    `номер ${worker.unique_code} звільниться і дістанеться ` +
                                    'наступному новачку. Дію не можна скасувати — якщо людина може ' +
                                    'повернутися, оберіть «В архів».',
                                confirmLabel: 'Видалити назавжди',
                                danger: true,
                            });
                            if (ok) onRemove(worker.id, 'delete');
                        }}
                        className="w-full"
                    >
                        <Trash2 size={18} aria-hidden="true" />
                        Видалити працівника
                    </Button>
                </div>
            </div>
        </Modal>
    );
}
