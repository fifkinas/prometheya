import type { BoundWorker } from '@/api/production.api';
import { Avatar, Button, Modal } from '@/components/ui';

import { OCCUPIED_COPY } from './occupiedCopy';

interface StationOccupiedModalProps {
    isOpen: boolean;
    tableLabel: string;
    /** Who holds the table, as the server named them. */
    occupant: BoundWorker;
    /** Somebody else sat down between the first answer and «Пересісти сюди». */
    occupantChanged: boolean;
    /** The displacing request is in flight. */
    pending: boolean;
    onCancel: () => void;
    /** Take the table from `occupant`, and only from them. */
    onDisplace: () => void;
}

/**
 * The occupied-table step at a station, shared by the PIN («З-5b») and the
 * badge («Т-1»): the person at the table is named, with since when, before
 * «Пересісти сюди» exists on screen.
 *
 * Initials only, never the photograph: the photo route answers a signed-in
 * worker, and a station holds the kiosk cookie alone.
 */
export function StationOccupiedModal({
    isOpen,
    tableLabel,
    occupant,
    occupantChanged,
    pending,
    onCancel,
    onDisplace,
}: StationOccupiedModalProps) {
    return (
        <Modal
            isOpen={isOpen}
            onClose={onCancel}
            dismissible={!pending}
            title={OCCUPIED_COPY.title(tableLabel)}
            footer={
                <>
                    <Button variant="secondary" size="lg" onClick={onCancel} disabled={pending}>
                        Скасувати
                    </Button>
                    <Button size="lg" onClick={onDisplace} isLoading={pending}>
                        {OCCUPIED_COPY.displace}
                    </Button>
                </>
            }
        >
            {occupantChanged && (
                // Above the name, so it is read before the new face.
                <p
                    role="alert"
                    className="mb-4 rounded-md border border-warning/40 bg-warning/15 p-3 text-sm font-semibold text-warning"
                >
                    {OCCUPIED_COPY.occupantChanged}
                </p>
            )}
            <div className="flex items-center gap-4">
                <Avatar name={occupant.full_name} size="lg" />
                <div className="min-w-0">
                    <p className="text-lg font-semibold text-ink">{occupant.full_name}</p>
                    {occupant.post_label && (
                        <p className="text-sm text-ink-muted">{occupant.post_label}</p>
                    )}
                    <p className="text-sm text-ink-muted">
                        {OCCUPIED_COPY.since(occupant.bound_at)}
                    </p>
                </div>
            </div>
            <p className="mt-5 text-base leading-relaxed text-ink-muted">
                {OCCUPIED_COPY.consequence}
            </p>
        </Modal>
    );
}
