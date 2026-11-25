import { useId } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { Link, useInRouterContext } from 'react-router-dom';

import { adminApi } from '@/api/admin.api';
import { directorKeys, foremanKeys, staffKeys } from '@/api/queryKeys';
import type { SimilarPerson } from '@/api/staff.api';
import { Badge, Button, useToast } from '@/components/ui';
import { personPagePath } from '@/features/people/personPageLink';
import { formatFullDate } from '@/lib/date';
import { workerStatusLabel } from '@/lib/workerStatus';

interface SimilarPeopleNoticeProps {
    /** The cards the server named; empty when every similar card is hidden. */
    matches: readonly SimilarPerson[];
    /** «Це інша людина» — whether the tick under the list is set. */
    acknowledged: boolean;
    onAcknowledge: (next: boolean) => void;
    /** archive_workers — «Відновити з архіву» is drawn for this reader. */
    canRestore: boolean;
    /** Open a person where this screen opens people; a plain link otherwise. */
    onOpenPerson?: ((workerId: number) => void) | undefined;
    /** What stops the button while the tick is not set, said beside the tick. */
    error?: string | null | undefined;
    /** «Додати» on registration, «Зберегти» on the card: what the tick lets through. */
    actionWord: string;
}

/** «Додав Кадровик Ольга 12.03.2026» — the registration line, when the card has one. */
function registeredLine(person: SimilarPerson): string | null {
    if (!person.registered_by && !person.registered_at) return null;
    const when = person.registered_at ? formatFullDate(person.registered_at.slice(0, 10)) : '';
    return ['Додав(ла)', person.registered_by, when].filter(Boolean).join(' ');
}

/**
 * The warning under the name field (P-159 D3): a state on the form before the
 * button, not a dialog after it.
 *
 * A row per card with what tells two people apart — the number, the post, the
 * archive, who entered it and when — and the two ways out that are not a new
 * card: «Відкрити картку», and for an archived card «Відновити з архіву»
 * (or who may do it, for a reader without the right). The third way is the
 * tick: father and son with one full name exist, so the form never blocks for
 * good, it asks to be told.
 */
export default function SimilarPeopleNotice({
    matches,
    acknowledged,
    onAcknowledge,
    canRestore,
    onOpenPerson,
    error,
    actionWord,
}: SimilarPeopleNoticeProps) {
    const toast = useToast();
    const queryClient = useQueryClient();
    const tickId = useId();
    // A router link where there is a router (every screen of the app); a plain
    // link where the form is drawn without one.
    const inRouter = useInRouterContext();

    const restore = useMutation({
        mutationFn: (person: SimilarPerson) => adminApi.restoreWorker(person.id),
        onSuccess: (result) => {
            // The roster prefix carries the similar read too, so the row
            // redraws without «в архіві» and the button goes.
            void queryClient.invalidateQueries({ queryKey: staffKeys.roster() });
            void queryClient.invalidateQueries({ queryKey: foremanKeys.workers() });
            void queryClient.invalidateQueries({ queryKey: directorKeys.all });
            toast.success(
                `Відновлено з архіву: ${result.data.full_name}, № ${result.data.unique_code}`,
                6000,
            );
        },
        onError: (e: Error) => toast.error(e.message || "Помилка з'єднання з сервером", 6000),
    });

    return (
        <section
            aria-label="Схожі люди вже є в системі"
            className="flex flex-col gap-3 rounded-md border border-warning/40 bg-warning/10 px-4 py-3"
        >
            <h3 className="text-sm font-semibold text-ink">Схожі люди вже є в системі</h3>
            {matches.length > 0 ? (
                <ul className="flex flex-col gap-2">
                    {matches.map((person) => {
                        const registered = registeredLine(person);
                        return (
                            <li
                                key={person.id}
                                className="flex flex-wrap items-center gap-x-3 gap-y-2 rounded-sm border border-line bg-surface px-3 py-2"
                            >
                                <div className="min-w-0 flex-1">
                                    <p className="text-sm font-semibold break-words text-ink">
                                        {person.full_name}
                                    </p>
                                    <p className="text-xs text-ink-muted">
                                        № {person.unique_code}
                                        {person.post_label ? ` · ${person.post_label}` : ''}
                                        {registered ? ` · ${registered}` : ''}
                                    </p>
                                </div>
                                {person.archived && (
                                    <Badge tone="neutral">
                                        В архіві:{' '}
                                        {workerStatusLabel(
                                            'archived',
                                            person.archive_reason,
                                        ).toLowerCase()}
                                    </Badge>
                                )}
                                {onOpenPerson ? (
                                    <Button
                                        type="button"
                                        variant="secondary"
                                        size="sm"
                                        onClick={() => onOpenPerson(person.id)}
                                    >
                                        Відкрити картку
                                    </Button>
                                ) : inRouter ? (
                                    <Link
                                        to={personPagePath(person.id)}
                                        className="rounded-sm px-2 py-1 text-sm font-semibold text-accent-text hover:underline"
                                    >
                                        Відкрити картку
                                    </Link>
                                ) : (
                                    <a
                                        href={personPagePath(person.id)}
                                        className="rounded-sm px-2 py-1 text-sm font-semibold text-accent-text hover:underline"
                                    >
                                        Відкрити картку
                                    </a>
                                )}
                                {person.archived &&
                                    (canRestore ? (
                                        <Button
                                            type="button"
                                            variant="secondary"
                                            size="sm"
                                            isLoading={
                                                restore.isPending &&
                                                restore.variables?.id === person.id
                                            }
                                            onClick={() => restore.mutate(person)}
                                        >
                                            Відновити з архіву
                                        </Button>
                                    ) : (
                                        <span className="w-full text-xs text-ink-muted">
                                            Повернути картку з архіву може той, хто має право
                                            «Архівує і повертає працівників».
                                        </span>
                                    ))}
                            </li>
                        );
                    })}
                </ul>
            ) : null}
            <label htmlFor={tickId} className="flex items-start gap-2 text-sm text-ink">
                <input
                    id={tickId}
                    type="checkbox"
                    className="mt-0.5 accent-accent"
                    checked={acknowledged}
                    onChange={(e) => onAcknowledge(e.target.checked)}
                />
                <span>
                    Це інша людина
                    <span className="block text-xs text-ink-muted">
                        Тоді «{actionWord}» створить окрему картку, а журнал запише, що схожість
                        бачили
                    </span>
                </span>
            </label>
            {error && <p className="text-xs text-danger">{error}</p>}
        </section>
    );
}
