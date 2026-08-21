import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Archive, ChevronDown, ChevronUp, RotateCcw } from 'lucide-react';

import { Button, Card, EmptyState, Spinner, useConfirm, useToast } from '@/components/ui';
import { adminApi, type ArchivedWorker } from '@/api/admin.api';
import { directorKeys, foremanKeys, staffKeys } from '@/api/queryKeys';
import { getRoleLabel } from '@/lib/roles';

/**
 * Everyone the plant has parted with, and the payroll number each still holds.
 *
 * The list is not a convenience. Reusing a reserved number is refused by name
 * — «Табельний номер 101 закріплений за: Петро Пішов» — and that refusal is
 * unanswerable if the person it names appears on no screen anybody can open:
 * the archive is exactly what every roster filters out.
 *
 * Folded shut by default. On a normal day this is a list nobody needs, and the
 * staff tab's first job is adding people, not reading about the ones who left.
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

export default function ArchivedWorkersPanel() {
    const toast = useToast();
    const confirm = useConfirm();
    const queryClient = useQueryClient();
    const [open, setOpen] = useState(false);

    const { data: archived = [], isLoading } = useQuery({
        queryKey: directorKeys.archivedWorkers(),
        queryFn: adminApi.getArchivedWorkers,
    });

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

    return (
        <Card>
            <button
                type="button"
                onClick={() => setOpen((prev) => !prev)}
                aria-expanded={open}
                className="flex w-full cursor-pointer items-center justify-between gap-3 rounded-md text-left focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent"
            >
                <span className="flex min-w-0 items-center gap-2">
                    <Archive size={18} aria-hidden="true" className="shrink-0 text-ink-muted" />
                    <span className="truncate text-base font-semibold tracking-tight text-ink">
                        Архів{archived.length > 0 ? ` (${archived.length})` : ''}
                    </span>
                </span>
                {open ? (
                    <ChevronUp size={18} aria-hidden="true" className="shrink-0 text-ink-muted" />
                ) : (
                    <ChevronDown size={18} aria-hidden="true" className="shrink-0 text-ink-muted" />
                )}
            </button>

            {open && (
                <div className="mt-4 flex flex-col gap-3">
                    <p className="text-sm leading-relaxed text-ink-muted">
                        Ці люди більше не працюють, але їхні табельні номери закріплені за ними
                        назавжди — видати такий номер новачку не можна.
                    </p>

                    {isLoading && <Spinner />}

                    {!isLoading && archived.length === 0 && (
                        <EmptyState
                            title="Архів порожній"
                            description="Сюди потрапляють ті, кого прибрали зі штату через «В архів»."
                        />
                    )}

                    {archived.map((person) => (
                        <div
                            key={person.id}
                            className="flex flex-wrap items-center justify-between gap-3 rounded-md border border-line bg-surface-raised px-4 py-3"
                        >
                            <div className="min-w-0">
                                <p className="truncate font-semibold text-ink">
                                    {person.full_name}
                                </p>
                                <p className="text-sm text-ink-muted">
                                    № {person.unique_code} · {getRoleLabel(person.specialization)}
                                </p>
                                {person.archived_at && (
                                    <p className="text-xs text-ink-muted">
                                        В архіві з {formatStamp(person.archived_at)}
                                        {person.archived_by ? ` · ${person.archived_by}` : ''}
                                    </p>
                                )}
                            </div>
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
                        </div>
                    ))}
                </div>
            )}
        </Card>
    );
}
