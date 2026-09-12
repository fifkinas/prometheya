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
import { useSpecLabels } from '@/features/staff/useSpecLabels';
import {
    statusOf,
    WORKER_STATUS_LABELS,
    WORKER_STATUS_TONE,
    type WorkerStatus,
} from '@/lib/workerStatus';

/**
 * The two endings this list can hold.
 *
 * «Працює» is not one of them, and not by oversight: nobody in the archive is
 * working, so offering it would be a chip that always empties the list. The
 * middle one is the folder the owner asked for on 11.09.2026 — the failed
 * trainees are this list narrowed, not a screen of their own, because they are
 * archived people and this is where archived people are read.
 */
const ARCHIVE_FILTERS: { id: 'all' | WorkerStatus; label: string }[] = [
    { id: 'all', label: 'Всі' },
    { id: 'internship_failed', label: WORKER_STATUS_LABELS.internship_failed },
    { id: 'dismissed', label: WORKER_STATUS_LABELS.dismissed },
];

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
 * «Пішов Петро» → «Пішов». Names are stored surname first throughout.
 *
 * The whole name would be the safer challenge and the wrong one: a person
 * confirming a delete has the row in front of them and would copy it back
 * word for word without reading either word.
 *
 * TODO(«Л-1» landed): this is the third copy of the rule — move one into
 * `lib/roles.ts` beside `compareWorkers` and delete all three.
 */
function surnameOf(fullName: string): string {
    return fullName.trim().split(/\s+/)[0] ?? fullName.trim();
}

export default function ArchivedWorkersPanel({
    title,
    canDelete = false,
}: {
    /**
     * A heading inside the card, for hosts that stack it under other panels.
     * «Люди» leaves it unset — there the panel fills a tab already labeled
     * «Архів», and a second «Архів» directly under the first would read as
     * two different archives.
     */
    title?: string;
    /**
     * `delete_workers` — whether «Видалити назавжди» is drawn at all.
     *
     * Threaded from the host rather than read here: both hosts already hold
     * the viewer's permission list, and archiving (`archive_workers`, which
     * is what puts people in this list) is a separate right held by HR.
     */
    canDelete?: boolean;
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
    /** «Всі», or one of the two reasons somebody is in here («К-N16»). */
    const [statusFilter, setStatusFilter] = useState<'all' | WorkerStatus>('all');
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
            // The reason narrows first, because it is the coarse question —
            // «хто не пройшов стажування» — and the search box then finds one
            // person inside that answer.
            if (
                statusFilter !== 'all' &&
                statusOf(person.archived_at, person.archive_reason) !== statusFilter
            ) {
                return false;
            }
            if (!needle) return true;
            return [person.full_name, person.unique_code, specLabel(person.specialization)]
                .join(' ')
                .toLowerCase()
                .includes(needle);
        });
    }, [archived, query, specLabel, statusFilter]);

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
                `Знову з’явиться у явці, у ростері й на дошці в цеху під своїм ` +
                `табельним номером ${person.unique_code}.`,
            confirmLabel: 'Повернути у штат',
        });
        if (ok) restoreMut.mutate(person.id);
    };

    const deleteMut = useMutation({
        mutationFn: (workerId: number) => foremanApi.deleteWorker(workerId, 'delete'),
        onSuccess: (res) => {
            // The card of the person just erased must not stay open over a
            // list they are no longer in.
            setOpenId(null);
            // «Картку … видалено», not «… видалений»: half the plant is women,
            // and the masculine participle was printed over every one of them.
            // The neuter form agrees with «картку» and so fits any name.
            toast.success(
                `Картку ${res.data.full_name} видалено назавжди. Номер ${res.data.unique_code} звільнено.`,
                6000,
            );
            void queryClient.invalidateQueries({ queryKey: directorKeys.archivedWorkers() });
        },
        // Invariant 29: the server's own sentence, and for this route that is
        // the 409 naming how many unpaid days stand in the way and what closes
        // them. A generic «не вдалося» would hide the only thing the operator
        // needs to act on. The fallback covers a failure with no body at all.
        onError: (err: Error) => toast.error(err.message || 'Не вдалося видалити', 6000),
    });

    /**
     * The one action here that no screen can undo — hence the typed surname.
     *
     * Restoring is the opposite of archiving and archiving is the opposite of
     * restoring; this row is the only place in the panel where a wrong tap
     * costs something that cannot be tapped back.
     *
     * The dialog used to promise «залишаться в журналах» of the past shifts'
     * pay. That is true of the payroll workbook, which keeps a nameless
     * pooled row, and false of everything to do with debt: after the
     * delete the person's days and payouts are gone from every payments screen,
     * so the promise read as «нічого не втратиться» to the one operator whose
     * job is to find them again. It now says which of the two happens to which,
     * and names the refusal that comes back when the debt is still open.
     */
    const remove = async (person: ArchivedWorker) => {
        const ok = await confirm({
            title: `Видалити ${person.full_name} назавжди?`,
            message:
                `Картка зникне без сліду, а табельний номер ${person.unique_code} ` +
                `звільниться — його зможе отримати новачок. ` +
                `У зведенні зарплати за минулі зміни залишиться знеособлений рядок ` +
                `«Видалений працівник», але сама людина зникне з екранів оплати: ` +
                `її відпрацьовані дні та виплати там більше не знайти. ` +
                `Якщо за нею є неоплачені дні, сервер відмовить у видаленні — ` +
                `спершу закрийте виплату в «Оплаті». ` +
                `Повернути цю людину з архіву після цього неможливо.`,
            requireText: surnameOf(person.full_name),
            confirmLabel: 'Видалити назавжди',
            danger: true,
        });
        if (ok) deleteMut.mutate(person.id);
    };

    return (
        <Card>
            <div className="flex flex-col gap-3">
                {title && (
                    <h2 className="m-0 text-lg font-semibold tracking-tight text-ink">{title}</h2>
                )}
                <p className="text-sm leading-relaxed text-ink-muted">
                    Ці люди більше не працюють, але їхні табельні номери закріплені за ними назавжди
                    — видати такий номер новачку не можна.
                </p>

                <Input
                    inputSize="sm"
                    value={query}
                    onChange={(e) => setQuery(e.target.value)}
                    placeholder="Прізвище, табельний номер або посада"
                    aria-label="Пошук в архіві"
                />

                {/* Chips rather than a dropdown, and the same chips the roster
                    filter uses: there are three answers, one of them is the
                    thing somebody comes to this panel for, and a one-tap
                    control beats a menu that hides it. */}
                <div
                    role="group"
                    aria-label="Фільтр за причиною"
                    className="flex flex-wrap items-center gap-2"
                >
                    {ARCHIVE_FILTERS.map((f) => (
                        <button
                            key={f.id}
                            type="button"
                            onClick={() => setStatusFilter(f.id)}
                            aria-pressed={statusFilter === f.id}
                            className={`inline-flex min-h-11 items-center rounded-full border px-3 py-1 text-sm font-semibold transition-colors duration-100 md:min-h-0 ${
                                statusFilter === f.id
                                    ? 'border-accent bg-accent/15 text-accent-text'
                                    : 'border-transparent text-ink-muted hover:bg-surface-hover hover:text-ink'
                            }`}
                        >
                            {f.label}
                        </button>
                    ))}
                </div>

                {isLoading && <Spinner />}

                {!isLoading && archived.length === 0 && (
                    <EmptyState
                        title="Архів порожній"
                        description="Сюди потрапляють ті, кого прибрали зі штату через «В архів»."
                    />
                )}

                {/* Told apart from the empty archive on purpose:
                    «нікого не знайдено» and «архів порожній» send the
                    reader to two different next steps. */}
                {!isLoading && archived.length > 0 && found.length === 0 && (
                    <EmptyState
                        title="Нікого не знайдено"
                        description={
                            query.trim()
                                ? `За запитом «${query.trim()}» в архіві немає нікого. В архіві ${String(archived.length)} — спробуйте частину прізвища або номер.`
                                : `З такою причиною в архіві немає нікого. В архіві ${String(archived.length)} — натисніть «Всі».`
                        }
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
                            <span className="block text-sm text-ink-muted">
                                № {person.unique_code} · {specLabel(person.specialization)}
                            </span>
                            {/* Why they are here, in a word. The column the
                                owner asked for («Причина», 11.09.2026) — under
                                the name rather than in a column of its own,
                                because this list is rows on a phone as often
                                as it is a table on a monitor. */}
                            <span className="mt-1 block">
                                <Badge
                                    tone={
                                        WORKER_STATUS_TONE[
                                            statusOf(person.archived_at, person.archive_reason)
                                        ]
                                    }
                                    size="sm"
                                >
                                    {
                                        WORKER_STATUS_LABELS[
                                            statusOf(person.archived_at, person.archive_reason)
                                        ]
                                    }
                                </Badge>
                            </span>
                            {person.archived_at && (
                                <span className="block text-xs text-ink-muted">
                                    В архіві з {formatStamp(person.archived_at)}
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
                                Повернути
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
