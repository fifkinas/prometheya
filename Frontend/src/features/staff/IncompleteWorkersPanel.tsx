import { useQuery } from '@tanstack/react-query';
import { ClipboardList } from 'lucide-react';

import { Avatar, Badge, Card, CardHeader, EmptyState } from '@/components/ui';
import { INCOMPLETE_FIELD_LABELS, staffApi, type IncompleteWorker } from '@/api/staff.api';
import { workerPhotoUrl } from '@/api/workerPhotos.api';
import { staffKeys } from '@/api/queryKeys';
import { useSpecLabels } from '@/features/staff/useSpecLabels';

/**
 * «До заповнення» — the cards the office has not finished, worst first.
 *
 * The owner, 27.08.2026: HR should be able to walk the shop with a list rather
 * than open sixty cards to find the four with no telephone number. The server
 * computes it (`services/admin_incomplete.py`); this only draws it, and hands
 * the missing field names to the card so the person opening it does not have
 * to re-read the row they just clicked.
 *
 * A face is drawn for the people who have one. Most rows here will not, and
 * that is the point: a column of initials is the tab explaining itself.
 */
export default function IncompleteWorkersPanel({
    onOpen,
}: {
    /** Open this person's card, with the blanks marked. */
    onOpen: (worker: IncompleteWorker) => void;
}) {
    const { data, isLoading, isError, error } = useQuery({
        queryKey: staffKeys.incompleteWorkers(),
        queryFn: staffApi.getIncompleteWorkers,
    });
    // The rows carry the stored CODE, and since «Е5» a code the director typed
    // is a slug the shipped map has never heard of.
    const specLabel = useSpecLabels();

    const rows = data ?? [];

    return (
        <Card padding="lg" className="min-w-0">
            <CardHeader
                title={
                    <span className="flex items-center gap-2">
                        <ClipboardList size={16} aria-hidden="true" />
                        До заповнення
                        {rows.length > 0 && (
                            <span className="rounded-full bg-warning/15 px-2 py-0.5 text-sm font-semibold text-warning">
                                {rows.length}
                            </span>
                        )}
                    </span>
                }
                subtitle="Картки, у яких чогось бракує. Натисніть, щоб відкрити й дозаповнити"
            />

            {isError ? (
                <div
                    role="alert"
                    className="rounded-md border border-danger/30 bg-danger/15 p-3 text-sm font-semibold text-danger"
                >
                    {error instanceof Error ? error.message : 'Не вдалося отримати список'}
                </div>
            ) : isLoading ? (
                <p className="m-0 p-6 text-center text-sm font-semibold text-ink-subtle">
                    Завантаження…
                </p>
            ) : rows.length === 0 ? (
                <EmptyState
                    title="Усі картки заповнені"
                    description="Немає нікого без фото, телефону, табельного номера чи оформлення."
                />
            ) : (
                <ul className="m-0 flex list-none flex-col gap-2 p-0">
                    {rows.map((person) => (
                        <li key={person.id} className="min-w-0">
                            <button
                                type="button"
                                onClick={() => onOpen(person)}
                                aria-label={`Дозаповнити картку: ${person.full_name}`}
                                className="flex w-full min-w-0 cursor-pointer items-center gap-3 rounded-lg border border-line bg-surface-raised px-4 py-3 text-left transition-colors duration-100 hover:border-line-strong focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent"
                            >
                                <Avatar
                                    name={person.full_name}
                                    src={workerPhotoUrl(
                                        person.id,
                                        'thumb',
                                        person.photo_version ?? null,
                                    )}
                                    size="sm"
                                />
                                <span className="flex min-w-0 flex-1 flex-col gap-1">
                                    <span className="flex min-w-0 items-baseline gap-2">
                                        <span className="min-w-0 truncate text-base font-semibold text-ink">
                                            {person.full_name}
                                        </span>
                                        <span className="shrink-0 font-mono text-xs text-ink-muted">
                                            № {person.unique_code}
                                        </span>
                                    </span>
                                    <span className="truncate overline">
                                        {specLabel(person.specialization)}
                                    </span>
                                </span>
                                {/* The words themselves, not a count. A row
                                    saying «бракує 3» tells the reader to open
                                    the card to find out what, which is the
                                    click this tab exists to save. */}
                                <span className="flex shrink-0 flex-wrap justify-end gap-1">
                                    {person.missing.map((field) => (
                                        <Badge key={field} tone="warning" size="sm">
                                            {INCOMPLETE_FIELD_LABELS[field] ?? field}
                                        </Badge>
                                    ))}
                                </span>
                            </button>
                        </li>
                    ))}
                </ul>
            )}
        </Card>
    );
}
