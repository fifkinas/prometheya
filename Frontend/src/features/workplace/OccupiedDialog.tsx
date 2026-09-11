import type { BoundWorker } from '@/api/production.api';
import { workerPhotoUrl } from '@/api/workerPhotos.api';
import { Avatar, Button, Modal } from '@/components/ui';

import { formatKyivMoment } from './kyivTime';

interface OccupiedDialogProps {
    /** Who holds the table now. The dialog is open exactly while this is set. */
    occupant: BoundWorker | null;
    /** Somebody else sat down after the dialog opened; the name above is the new one. */
    occupantChanged: boolean;
    tableLabel: string;
    isPending: boolean;
    /** The refusal of the displacing `/bind`, in the server's words. */
    error: string | null;
    onDisplace: () => void;
    onCancel: () => void;
}

/**
 * The person already at the table, named before anything is offered.
 *
 * Taking a table that somebody holds moves their credit: every scan at it
 * from then on is counted to whoever took it. So the dialog shows the face,
 * the name and since when, and only below that the two answers. A plain
 * two-button Modal and not a typed confirmation (plan, «З-5»): displacing is
 * reversible — the other person scans the QR again and has the table back.
 */
export function OccupiedDialog({
    occupant,
    occupantChanged,
    tableLabel,
    isPending,
    error,
    onDisplace,
    onCancel,
}: OccupiedDialogProps) {
    return (
        <Modal
            isOpen={occupant !== null}
            onClose={onCancel}
            // Not while the displacing request is in flight: a backdrop tap
            // then would hide the answer without stopping it.
            dismissible={!isPending}
            title={`Стіл «${tableLabel}» зайнятий`}
            footer={
                <>
                    <Button variant="secondary" size="lg" onClick={onCancel} disabled={isPending}>
                        Скасувати
                    </Button>
                    <Button size="lg" onClick={onDisplace} isLoading={isPending}>
                        Пересісти сюди
                    </Button>
                </>
            }
        >
            {occupant && (
                <>
                    {occupantChanged && (
                        // Above the name, so it is read before the new face.
                        <p
                            role="alert"
                            className="mb-4 rounded-md border border-warning/40 bg-warning/15 p-3 text-sm font-semibold text-warning"
                        >
                            За столом тепер інша людина. Перевірте ім'я, перш ніж пересідати.
                        </p>
                    )}
                    <div className="flex items-center gap-4">
                        <Avatar
                            name={occupant.full_name}
                            src={workerPhotoUrl(
                                occupant.worker_id,
                                'thumb',
                                occupant.photo_version,
                            )}
                            size="lg"
                        />
                        <div className="min-w-0">
                            <p className="text-lg font-semibold text-ink">{occupant.full_name}</p>
                            {occupant.post_label && (
                                <p className="text-sm text-ink-muted">{occupant.post_label}</p>
                            )}
                            <p className="text-sm text-ink-muted">
                                за столом з {formatKyivMoment(occupant.bound_at)}
                            </p>
                        </div>
                    </div>
                    <p className="mt-5 text-base leading-relaxed text-ink-muted">
                        Якщо пересядете сюди, сканування на цьому столі зараховуватимуться вам.
                    </p>
                    {error && (
                        <p
                            role="alert"
                            className="mt-4 rounded-md border border-danger/30 bg-danger/15 p-3 text-sm font-semibold text-danger"
                        >
                            {error}
                        </p>
                    )}
                </>
            )}
        </Modal>
    );
}
