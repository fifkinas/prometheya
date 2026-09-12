import { useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { RotateCcw, Trash2 } from 'lucide-react';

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
import { foremanApi } from '@/api/foreman.api';
import { directorKeys, foremanKeys, staffKeys } from '@/api/queryKeys';
import ArchivedWorkerCard from '@/features/staff/ArchivedWorkerCard';
import { removeForeverDialog } from '@/features/staff/removeForeverDialog';
import { useSpecLabels } from '@/features/staff/useSpecLabels';
import { WORKER_STATUS_LABELS, WORKER_STATUS_TONE } from '@/lib/workerStatus';

/**
 * «12.09.2026 14:05» — when the trial ended, to the minute.
 *
 * The minute matters here and not in a roster: this row is read when somebody
 * asks why a person stopped being able to sign in, and the answer is a moment
 * in a shift. Third copy of the rule in this folder; the other two are in
 * `ArchivedWorkersPanel` and `ArchivedWorkerCard`, and all three are one
 * `lib/date.ts` line away from being one — a tidy-up for the week that is not
 * this one.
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

/**
 * «Не пройшли стажування» — a category of its own, not a corner of the archive.
 *
 * The owner, 12.09.2026: «не должны в архив попадать», and asked for
 * «отдельная колонка, отдельный фильтр, в отдельном всём». Under the floor
 * these people are stored exactly like a leaver — an `archived_at` and a
 * reason — because that pair is what takes somebody off the attendance, off the
 * tablets, out of the QR login and off the shop-floor board, and a third state
 * would mean editing every one of those places. On screen they are none of it:
 * their own tab, their own count, their own way back, and the word «архів»
 * nowhere near them.
 *
 * The way back is the difference that earns the separate panel. «Повернути» in
 * the archive puts somebody back on the staff; here it puts them back ON THE
 * TRIAL — the stamp that ended the internship comes off, the day it started
 * does not move, and the tablets ask about the post again once five more
 * qualifying days have passed since the previous trial ended. The one case
 * where that is not what happens is a post the director has since turned into
 * an ordinary one, and the toast says so rather than promising a question that
 * will never come.
 */
export default function FailedTraineesPanel({ canDelete = false }: { canDelete?: boolean } = {}) {
    const toast = useToast();
    const confirm = useConfirm();
    const queryClient = useQueryClient();
    // The same reason the archive resolves labels: a director-typed post is
    // «Мотальник» in the dictionary and `motalnyk` in the row, and both the
    // search box and the sentence about the post have to say the word the
    // reader sees on screen.
    const specLabel = useSpecLabels();
    const [query, setQuery] = useState('');
    /** Whose card is open — an id, resolved against the list on every render. */
    const [openId, setOpenId] = useState<number | null>(null);

    const { data: failed = [], isLoading } = useQuery({
        queryKey: directorKeys.failedTrainees(),
        queryFn: adminApi.getFailedTrainees,
    });

    const open = failed.find((person) => person.id === openId) ?? null;

    const found = useMemo(() => {
        const needle = query.trim().toLowerCase();
        if (!needle) return failed;
        return failed.filter((person) =>
            [person.full_name, person.unique_code, specLabel(person.specialization)]
                .join(' ')
                .toLowerCase()
                .includes(needle),
        );
    }, [failed, query, specLabel]);

    const restoreMut = useMutation({
        mutationFn: (workerId: number) => adminApi.restoreWorker(workerId),
        onSuccess: (res) => {
            const { full_name, unique_code, post_label, is_trial_post } = res.data;
            toast.success(
                is_trial_post
                    ? `${full_name} знову на стажуванні під номером ${unique_code}.`
                    : `${full_name} знову у штаті, посада «${post_label}» — вона вже не ` +
                          `стажерська, призначте посаду в картці.`,
                6000,
            );
            // This list, and the three places a person reappears in: the crew
            // list on the tablets, the shared roster, every director screen.
            // `directorKeys.all` is what refreshes an open card behind the
            // modal — `archivedWorkers` is a PREFIX of `archivedCard`, not the
            // other way round, so invalidating the card key alone reaches
            // neither list.
            void queryClient.invalidateQueries({ queryKey: directorKeys.failedTrainees() });
            void queryClient.invalidateQueries({ queryKey: directorKeys.all });
            void queryClient.invalidateQueries({ queryKey: foremanKeys.workers() });
            void queryClient.invalidateQueries({ queryKey: staffKeys.roster() });
        },
        onError: (err: Error) => toast.error(err.message || 'Не вдалося повернути', 6000),
    });

    /**
     * Back onto the trial, and the dialog says what that means.
     *
     * No typed surname: this is the undo of an ending, and asking somebody to
     * spell a name before undoing something is how a challenge box stops being
     * read at the one place it matters — the delete below.
     */
    const restore = async (person: ArchivedWorker) => {
        const ok = await confirm({
            title: `Повернути ${person.full_name} на стажування?`,
            message:
                `Людина знову з’явиться у явці, у ростері й на планшетах на посаді ` +
                `«${specLabel(person.specialization)}». Планшет запитає про посаду знову, коли ` +
                `після попереднього стажування набереться п’ять робочих днів.`,
            confirmLabel: 'Повернути на стажування',
        });
        if (ok) restoreMut.mutate(person.id);
    };

    const deleteMut = useMutation({
        mutationFn: (workerId: number) => foremanApi.deleteWorker(workerId, 'delete'),
        onSuccess: (res) => {
            setOpenId(null);
            toast.success(
                `Картку ${res.data.full_name} видалено назавжди. Номер ${res.data.unique_code} звільнено.`,
                6000,
            );
            void queryClient.invalidateQueries({ queryKey: directorKeys.failedTrainees() });
        },
        // Invariant 29: the server's own sentence — for this route the 409 that
        // names how many unpaid days stand in the way and what closes them.
        onError: (err: Error) => toast.error(err.message || 'Не вдалося видалити', 6000),
    });

    const remove = async (person: ArchivedWorker) => {
        if (await confirm(removeForeverDialog(person))) deleteMut.mutate(person.id);
    };

    return (
        <Card>
            <div className="flex flex-col gap-3">
                <p className="text-sm leading-relaxed text-ink-muted">
                    Ці люди не пройшли стажування: їх немає ні в явці, ні в ростері, ні на
                    планшетах, а вхід у систему для них закрито. Табельний номер лишається
                    закріпленим за людиною.
                </p>

                <Input
                    inputSize="sm"
                    value={query}
                    onChange={(e) => setQuery(e.target.value)}
                    placeholder="Прізвище, табельний номер або посада"
                    aria-label="Пошук серед тих, хто не пройшов стажування"
                />

                {isLoading && <Spinner />}

                {!isLoading && failed.length === 0 && (
                    <EmptyState
                        title="Тут нікого немає"
                        description="Сюди потрапляє той, кому відповіли «Не пройшов стажування» на планшеті або в «Людях»."
                    />
                )}

                {!isLoading && failed.length > 0 && found.length === 0 && (
                    <EmptyState
                        title="Нікого не знайдено"
                        description={`За запитом «${query.trim()}» тут немає нікого. Усього ${String(failed.length)} — спробуйте частину прізвища або номер.`}
                    />
                )}

                {found.length > 0 && (
                    <p aria-live="polite" className="text-xs text-ink-subtle">
                        {query.trim()
                            ? `Знайдено ${String(found.length)} з ${String(failed.length)}`
                            : `Не пройшли стажування: ${String(failed.length)}`}
                    </p>
                )}

                {found.map((person) => (
                    <div
                        key={person.id}
                        className="flex flex-wrap items-center justify-between gap-3 rounded-md border border-line bg-surface-raised px-4 py-3"
                    >
                        <button
                            type="button"
                            className="min-w-0 flex-1 rounded-md text-left focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent"
                            onClick={() => setOpenId(person.id)}
                        >
                            <span className="block truncate font-semibold text-ink">
                                {person.full_name}
                            </span>
                            <span className="block text-sm text-ink-muted">
                                № {person.unique_code} · {specLabel(person.specialization)}
                            </span>
                            <span className="mt-1 block">
                                <Badge tone={WORKER_STATUS_TONE.internship_failed} size="sm">
                                    {WORKER_STATUS_LABELS.internship_failed}
                                </Badge>
                            </span>
                            {person.archived_at && (
                                <span className="block text-xs text-ink-muted">
                                    Стажування не пройдено {formatStamp(person.archived_at)}
                                    {person.archived_by ? ` · ${person.archived_by}` : ''}
                                </span>
                            )}
                        </button>
                        <div className="flex shrink-0 flex-wrap items-center gap-3">
                            <Button
                                variant="secondary"
                                onClick={() => void restore(person)}
                                isLoading={
                                    restoreMut.isPending && restoreMut.variables === person.id
                                }
                            >
                                <RotateCcw size={16} aria-hidden="true" />
                                Повернути на стажування
                            </Button>
                            {canDelete && (
                                <Button
                                    variant="danger"
                                    onClick={() => void remove(person)}
                                    isLoading={
                                        deleteMut.isPending && deleteMut.variables === person.id
                                    }
                                >
                                    <Trash2 size={16} aria-hidden="true" />
                                    Видалити назавжди
                                </Button>
                            )}
                        </div>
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
