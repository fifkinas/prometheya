import { useQuery } from '@tanstack/react-query';
import { GraduationCap } from 'lucide-react';

import { Avatar, Badge, Card, CardHeader } from '@/components/ui';
import { staffApi, type TraineeEmployment } from '@/api/staff.api';
import { workerPhotoUrl } from '@/api/workerPhotos.api';
import { staffKeys } from '@/api/queryKeys';
import { useSpecLabels } from '@/features/staff/useSpecLabels';

/** «5 днів», «2 дні», «21 день» — the count is read aloud, so it has to agree. */
function daysWord(n: number): string {
    const last = n % 10;
    const teen = n % 100 >= 11 && n % 100 <= 14;
    if (!teen && last === 1) return 'день';
    if (!teen && last >= 2 && last <= 4) return 'дні';
    return 'днів';
}

/**
 * «Стажування закінчено» — whose paperwork still says «стажер».
 *
 * Asked for by the owner on 29.08.2026:
 * «нужно добавить, что у того-то человека закончился период стажирования».
 * It is a reminder and nothing more: the office decides between the two other
 * kinds of employment, and this list exists so somebody remembers to decide at
 * all. The trainee POSTS are a separate mechanism with its own prompt on the
 * foreman's tablet; the two axes are independent and routinely disagree.
 *
 * Renders nothing at all when the list is empty, unlike «До заповнення» beside
 * it: that tab is a place you go and its emptiness is the good news, while this
 * is an interruption in somebody else's tab and has no business taking up room
 * on the ordinary day when nobody's trial has ended.
 */
export default function TraineeEmploymentPanel({
    onOpen,
}: {
    /** Open this person's card with «Оформлення» ringed. */
    onOpen: (worker: TraineeEmployment) => void;
}) {
    const { data, isLoading, isError, error } = useQuery({
        queryKey: staffKeys.finishedTrainees(),
        queryFn: staffApi.getFinishedTrainees,
    });
    // A trainee post is exactly the kind the director types in the panel, so
    // this list is the likeliest place a raw slug would have surfaced.
    const specLabel = useSpecLabels();

    const rows = data ?? [];
    // An error still speaks: a section that vanished on a failed request would
    // tell HR there is nobody to re-file, which is a claim it cannot make.
    if (!isError && (isLoading || rows.length === 0)) return null;

    return (
        <Card padding="lg" className="min-w-0">
            <CardHeader
                title={
                    <span className="flex items-center gap-2">
                        <GraduationCap size={16} aria-hidden="true" />
                        Стажування закінчено
                        {rows.length > 0 && (
                            <span className="rounded-full bg-warning/15 px-2 py-0.5 text-sm font-semibold text-warning">
                                {rows.length}
                            </span>
                        )}
                    </span>
                }
                subtitle="Відпрацювали випробувальні дні, а в картці досі «Стажер». Натисніть, щоб змінити оформлення"
            />

            {isError ? (
                <div
                    role="alert"
                    className="rounded-md border border-danger/30 bg-danger/15 p-3 text-sm font-semibold text-danger"
                >
                    {error instanceof Error ? error.message : 'Не вдалося отримати список'}
                </div>
            ) : (
                <ul className="m-0 flex list-none flex-col gap-2 p-0">
                    {rows.map((person) => (
                        <li key={person.id} className="min-w-0">
                            <button
                                type="button"
                                onClick={() => onOpen(person)}
                                aria-label={`Змінити оформлення: ${person.full_name}`}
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
                                {/* The days, not a tick: five is «щойно» and
                                    twelve is a week of paying the trainee rate
                                    to somebody who stopped being one. */}
                                <Badge tone="warning" size="sm">
                                    {person.days} {daysWord(person.days)}
                                </Badge>
                            </button>
                        </li>
                    ))}
                </ul>
            )}
        </Card>
    );
}
