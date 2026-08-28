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
        // The name goes in the modal's own title. It used to be an <h2> in the
        // body, which left the header holding nothing but the × — a bordered
        // empty strip across the top of the card, which is what the owner
        // reported on 28.08.2026.
        <Modal
            isOpen={!!worker}
            onClose={onClose}
            title={worker.full_name}
            description={`${getWorkerSpec(worker)} · № ${worker.unique_code}`}
            size="sm"
            className="max-w-[360px]"
        >
            <div className="text-center">
                {/* The big one, not the row's thumbnail: this is the card a
                    foreman opens to be sure he has the right person. Tapping it
                    goes bigger still — on a wall tablet, at arm's length,
                    64 pixels of face is not always enough to be sure. */}
                <Avatar
                    name={worker.full_name}
                    src={workerPhotoUrl(worker.id, 'full', worker.photo_version)}
                    fullSrc={workerPhotoUrl(worker.id, 'full', worker.photo_version)}
                    size="xl"
                    className="mx-auto mb-6"
                />

                <div className="flex flex-col gap-3">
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
