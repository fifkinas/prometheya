import { useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { RotateCcw } from 'lucide-react';

import {
    Badge,
    Button,
    Card,
    EmptyState,
    Input,
    Spinner,
    useConfirm,
    useToast,
} from '@/components/ui';
import { adminApi, type ArchivedWorker } from '@/api/admin.api';
import { directorKeys, foremanKeys, staffKeys } from '@/api/queryKeys';
import ArchivedWorkerCard from '@/features/staff/ArchivedWorkerCard';
import { doorLine } from '@/features/staff/doorLine';
import { useSpecLabels } from '@/features/staff/useSpecLabels';
import { WORKER_STATUS_LABELS, WORKER_STATUS_TONE } from '@/lib/workerStatus';

/**
 * Everyone the plant has parted with, and the payroll number each still holds.
 *
 * The list is not a convenience. Reusing a reserved number is refused by name
 * — «Табельний номер 101 закріплений за: Петро Пішов» — and that refusal is
 * unanswerable if the person it names appears on no screen anybody can open:
 * the archive is exactly what every roster filters out.
 *
 * It used to fold itself shut, inside a second fold with the same label, at
 * the bottom of «Люди». It is now that section's own tab, so the fold is gone
 * — a panel you navigated to on purpose has no business hiding its contents —
 * and the thing that actually makes a list of departed staff usable took its
 * place: a search box. The plant has been open for years; the answer to
 * «за ким закріплений 101?» must not be «прогорніть».
 *
 * Leavers only, since «К-N16b». Somebody who did not pass a trial has a list
 * of their own — «Не пройшли стажування» — and is never called archived
 * anywhere (owner, 12.09.2026). The reason chips that stood here are gone with
 * them: with one ending left they could only ever have said «Звільнений».
 * Since «Ш-6» a second ending is stored — a card typed twice — and only that
 * row is badged, «Дубль реєстрації»; a leaver's row still carries no word.
 *
 * Nothing here deletes, since «Ш-3» (the owner, 16.10.2026:
 * «ничего не удаляется»). «Видалити назавжди» stood beside «Повернути» and took the
 * person's print journal, photographs and payroll number with the row; the
 * card is already archived, so the button went and nothing replaced it.
 */
function formatStamp(iso: string | null): string {
    if (!iso) return '';
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return '';
    return d.toLocaleString('uk-UA', {
        day: '2-digit',
        month: '2-digit',
        year: 'numeric',
        hour: '2-digit',
        minute: '2-digit',
    });
}

export default function ArchivedWorkersPanel({
    title,
}: {
    /**
     * A heading inside the card, for hosts that stack it under other panels.
     * «Люди» leaves it unset — there the panel fills a tab already labeled
     * «Архів», and a second «Архів» directly under the first would read as
     * two different archives.
     */
    title?: string;
} = {}) {
    const toast = useToast();
    const confirm = useConfirm();
    const queryClient = useQueryClient();
    // The rows and the search index must speak the same language as the card
    // this panel opens: a director-typed post is «Мотальник» in the dictionary
    // and `motalnyk` in the static map, and somebody searching by the word
    // they read on screen has to find the person.
    const specLabel = useSpecLabels();
    const [query, setQuery] = useState('');
    /**
     * Whose card is open — an id, resolved against the list on every render.
     *
     * Holding the row object instead would keep the modal open over somebody
     * who has just been restored out of this very list, describing them as
     * archived while the roster behind already has them back.
     */
    const [openId, setOpenId] = useState<number | null>(null);

    const { data: archived = [], isLoading } = useQuery({
        queryKey: directorKeys.archivedWorkers(),
        queryFn: adminApi.getArchivedWorkers,
    });

    const open = archived.find((person) => person.id === openId) ?? null;

    // Name, payroll number and post — the three things somebody arrives here
    // knowing. Matched case-insensitively and anywhere in the field, because
    // «за ким 101» and «куди дівся Петро» are the same lookup from two ends.
    const found = useMemo(() => {
        const needle = query.trim().toLowerCase();
        return archived.filter((person) => {
            if (!needle) return true;
            return [person.full_name, person.unique_code, specLabel(person.specialization)]
                .join(' ')
                .toLowerCase()
                .includes(needle);
        });
    }, [archived, query, specLabel]);

    const restoreMut = useMutation({
        mutationFn: (workerId: number) => adminApi.restoreWorker(workerId),
        onSuccess: (res) => {
            toast.success(
                `${res.data.full_name} повернувся у штат під номером ${res.data.unique_code}`,
                6000,
            );
            // The same three places a new hire appears in: the crew list on the
            // tablets, the shared roster, every director screen — plus this list.
            void queryClient.invalidateQueries({ queryKey: directorKeys.all });
            void queryClient.invalidateQueries({ queryKey: foremanKeys.workers() });
            void queryClient.invalidateQueries({ queryKey: staffKeys.roster() });
        },
        onError: (err: Error) => toast.error(err.message || 'Не вдалося повернути', 6000),
    });

    const restore = async (person: ArchivedWorker) => {
        const ok = await confirm({
            title: `Повернути ${person.full_name} у штат?`,
            message:
                `Знову з’явиться у явці, у списку людей і на дошці в цеху під своїм ` +
                `табельним номером ${person.unique_code}.`,
            confirmLabel: 'Повернути у штат',
        });
        if (ok) restoreMut.mutate(person.id);
    };

    return (
        <Card>
            <div className="flex flex-col gap-3">
                {title && (
                    <h2 className="m-0 text-lg font-semibold tracking-tight text-ink">{title}</h2>
                )}
                <p className="text-sm leading-relaxed text-ink-muted">
                    Ці люди більше не працюють, але їхні табельні номери закріплені за ними назавжди
                    - видати такий номер новачку не можна.
                </p>

                <Input
                    inputSize="sm"
                    value={query}
                    onChange={(e) => setQuery(e.target.value)}
                    placeholder="Прізвище, табельний номер або посада"
                    aria-label="Пошук в архіві"
                />

                {isLoading && <Spinner />}

                {!isLoading && archived.length === 0 && (
                    <EmptyState
                        title="Архів порожній"
                        description="Сюди потрапляють ті, кого прибрали зі штату через «Архівувати»."
                    />
                )}

                {/* Told apart from the empty archive on purpose:
                    «нікого не знайдено» and «архів порожній» send the
                    reader to two different next steps. */}
                {!isLoading && archived.length > 0 && found.length === 0 && (
                    <EmptyState
                        title="Нікого не знайдено"
                        description={`За запитом «${query.trim()}» в архіві немає нікого. В архіві ${String(archived.length)} - спробуйте частину прізвища або номер.`}
                    />
                )}

                {found.length > 0 && (
                    <p aria-live="polite" className="text-xs text-ink-subtle">
                        {query.trim()
                            ? `Знайдено ${String(found.length)} з ${String(archived.length)}`
                            : `В архіві: ${String(archived.length)}`}
                    </p>
                )}

                {found.map((person) => (
                    <div
                        key={person.id}
                        className="flex flex-wrap items-center justify-between gap-3 rounded-md border border-line bg-surface-raised px-4 py-3"
                    >
                        {/* A button, not the div it used to be: this row was
                            the one place in the product where a person's name
                            was on screen and led nowhere (owner, 28.08.2026).
                            «Повернути» stays its sibling rather than moving
                            inside — a button within a button is invalid, and
                            the two do genuinely different things. */}
                        <button
                            type="button"
                            className="min-w-0 flex-1 rounded-md text-left focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent"
                            onClick={() => setOpenId(person.id)}
                        >
                            {/* Spans, not the paragraphs these were: a button
                                may hold phrasing content only, and a <p> inside
                                one is markup the browser is free to reflow
                                around. `block` does the layout instead. */}
                            <span className="block truncate font-semibold text-ink">
                                {person.full_name}
                            </span>
                            {person.archive_reason === 'duplicate' && (
                                <Badge tone={WORKER_STATUS_TONE.duplicate} size="sm">
                                    {WORKER_STATUS_LABELS.duplicate}
                                </Badge>
                            )}
                            <span className="block text-sm text-ink-muted">
                                № {person.unique_code} · {specLabel(person.specialization)}
                            </span>
                            {person.archived_at && (
                                <span className="block text-xs text-ink-muted">
                                    В архіві з {formatStamp(person.archived_at)}
                                    {person.archived_by ? ` · ${person.archived_by}` : ''}
                                </span>
                            )}
                            {/* Whether the door was taken from somebody who
                                left — the question asked of this list («ХК-3b»). */}
                            {doorLine(person.door) && (
                                <span
                                    className={`block text-xs ${
                                        // An open door on somebody who left is the
                                        // alarming case, not a footnote.
                                        person.door?.status === 'active' ||
                                        person.door?.status === 'failed' ||
                                        person.door?.status === 'revoke_waiting'
                                            ? 'text-danger'
                                            : 'text-ink-muted'
                                    }`}
                                >
                                    {doorLine(person.door)}
                                </span>
                            )}
                        </button>
                        <Button
                            variant="secondary"
                            className="shrink-0"
                            onClick={() => void restore(person)}
                            isLoading={restoreMut.isPending && restoreMut.variables === person.id}
                        >
                            <RotateCcw size={16} aria-hidden="true" />
                            Повернути
                        </Button>
                    </div>
                ))}
            </div>

            {open && (
                <ArchivedWorkerCard
                    workerId={open.id}
                    name={open.full_name}
                    onClose={() => setOpenId(null)}
                />
            )}
        </Card>
    );
}
