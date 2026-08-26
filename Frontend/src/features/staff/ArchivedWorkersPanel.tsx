import { useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { RotateCcw } from 'lucide-react';

import { Button, Card, EmptyState, Input, Spinner, useConfirm, useToast } from '@/components/ui';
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

export default function ArchivedWorkersPanel() {
    const toast = useToast();
    const confirm = useConfirm();
    const queryClient = useQueryClient();
    const [query, setQuery] = useState('');

    const { data: archived = [], isLoading } = useQuery({
        queryKey: directorKeys.archivedWorkers(),
        queryFn: adminApi.getArchivedWorkers,
    });

    // Name, payroll number and post — the three things somebody arrives here
    // knowing. Matched case-insensitively and anywhere in the field, because
    // «за ким 101» and «куди дівся Петро» are the same lookup from two ends.
    const found = useMemo(() => {
        const needle = query.trim().toLowerCase();
        if (!needle) return archived;
        return archived.filter((person) =>
            [person.full_name, person.unique_code, getRoleLabel(person.specialization)]
                .join(' ')
                .toLowerCase()
                .includes(needle),
        );
    }, [archived, query]);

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
            <div className="flex flex-col gap-3">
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
                        description={`За запитом «${query.trim()}» в архіві немає нікого. В архіві ${String(archived.length)} — спробуйте частину прізвища або номер.`}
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
                        <div className="min-w-0">
                            <p className="truncate font-semibold text-ink">{person.full_name}</p>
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
                            isLoading={restoreMut.isPending && restoreMut.variables === person.id}
                        >
                            <RotateCcw size={16} aria-hidden="true" />
                            Повернути
                        </Button>
                    </div>
                ))}
            </div>
        </Card>
    );
}
