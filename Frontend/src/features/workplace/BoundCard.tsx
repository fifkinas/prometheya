import type { BoundWorker, Workplace, WorkplaceRef } from '@/api/production.api';
import { workerPhotoUrl } from '@/api/workerPhotos.api';
import { Avatar, Button, Card } from '@/components/ui';

import { formatKyivMoment } from './kyivTime';

interface BoundCardProps {
    workplace: Workplace;
    /** This phone's own binding at this table. */
    binding: BoundWorker;
    /** The table the server took this person from in the same `/bind`, if any. */
    movedFrom: WorkplaceRef | null;
    isReleasing: boolean;
    /** The refusal of `/release`, in the server's words. */
    error: string | null;
    onRelease: () => void;
}

/**
 * «You are at this table», and the one way to stop being at it.
 *
 * The move notice is a line on the card, not a toast (plan, «З-5»). A binding
 * that jumped from one table to another is the single thing on this screen a
 * person could miss and later dispute — «I was at welding 2 all morning» — so
 * it stays in view for as long as the card does.
 *
 * «Звільнити стіл» asks nothing first: leaving is undone by scanning the QR
 * again, and a confirmation on a reversible step only teaches people to tap
 * through the one that matters.
 */
export function BoundCard({
    workplace,
    binding,
    movedFrom,
    isReleasing,
    error,
    onRelease,
}: BoundCardProps) {
    return (
        <>
            {movedFrom && (
                <p
                    role="status"
                    className="rounded-md border border-info/30 bg-info/15 p-3 text-base font-semibold text-info"
                >
                    Вас переміщено зі столу {movedFrom.label_uk}
                </p>
            )}
            <Card padding="lg">
                <p className="text-sm text-ink-muted">Ви за столом</p>
                <h1 className="mt-1 text-3xl font-semibold tracking-tight text-ink">
                    {workplace.label_uk}
                </h1>
                <p className="mt-1 font-mono text-sm text-ink-subtle">{workplace.code}</p>

                <div className="mt-6 flex items-center gap-3">
                    <Avatar
                        name={binding.full_name}
                        src={workerPhotoUrl(binding.worker_id, 'thumb', binding.photo_version)}
                        size="md"
                    />
                    <div className="min-w-0">
                        <p className="font-semibold text-ink">{binding.full_name}</p>
                        <p className="text-sm text-ink-muted">
                            за столом з {formatKyivMoment(binding.bound_at)}
                        </p>
                    </div>
                </div>

                <p className="mt-5 text-base leading-relaxed text-ink-muted">
                    Сканування на цьому столі зараховуються вам.
                </p>

                {error && (
                    <p
                        role="alert"
                        className="mt-5 rounded-md border border-danger/30 bg-danger/15 p-3 text-sm font-semibold text-danger"
                    >
                        {error}
                    </p>
                )}

                <Button
                    variant="secondary"
                    size="xl"
                    className="mt-6"
                    onClick={onRelease}
                    isLoading={isReleasing}
                >
                    Звільнити стіл
                </Button>
            </Card>
        </>
    );
}
