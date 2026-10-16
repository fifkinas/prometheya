import { useState } from 'react';
import { Archive } from 'lucide-react';

import { Avatar, Button, Modal } from '@/components/ui';
import { workerPhotoUrl } from '@/api/workerPhotos.api';
import ArchiveWorkerDialog from '@/features/staff/ArchiveWorkerDialog';
import type { WorkerInfo } from '@/types';
import { getWorkerSpec } from '@/lib/roles';
import type { ArchiveChoice } from '@/lib/workerStatus';

interface WorkerInfoModalProps {
    worker: WorkerInfo | null;
    onClose: () => void;
    /**
     * «Ш-3» (the owner, 16.10.2026: «ничего не удаляется»): the archive, with
     * a reason, is the one way off the crew from this card — this is where a
     * foreman stands when somebody stops coming in. «Видалити працівника»,
     * which cascaded the print journal and freed the number, is gone.
     */
    onArchive: (id: number, reason: ArchiveChoice) => void;
}

export default function WorkerInfoModal({ worker, onClose, onArchive }: WorkerInfoModalProps) {
    const [asking, setAsking] = useState(false);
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

                <Button
                    variant="secondary"
                    size="lg"
                    onClick={() => setAsking(true)}
                    className="w-full"
                >
                    <Archive size={18} aria-hidden="true" />
                    Архівувати
                </Button>
            </div>
            {asking && (
                <ArchiveWorkerDialog
                    fullName={worker.full_name}
                    message={
                        `Зникне зі списку явки. Табельний номер ${worker.unique_code} ` +
                        'лишається закріпленим за карткою назавжди — нікому іншому його не ' +
                        'видати. Явка, виробіток і журнал друку залишаються у звітах. ' +
                        'Повернути може «Директор».'
                    }
                    onCancel={() => setAsking(false)}
                    onConfirm={(reason) => {
                        setAsking(false);
                        onArchive(worker.id, reason);
                    }}
                />
            )}
        </Modal>
    );
}
