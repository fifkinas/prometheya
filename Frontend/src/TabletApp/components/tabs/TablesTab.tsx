import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { UserMinus, UserPlus, Users } from 'lucide-react';

import { productionApi, type WorkplaceWithBinding } from '@/api/production.api';
import { productionKeys } from '@/api/queryKeys';
import { Badge, Button, EmptyState, Skeleton, useConfirm, useToast } from '@/components/ui';
import { stationKindLabel } from '@/features/production/stageLabels';
import { stationErrorText } from '@/features/stations/stationErrors';
import SeatDialog from '@/features/control-panel/sections/production/SeatDialog';
import TableAccessDialog from '@/features/control-panel/sections/production/TableAccessDialog';
import {
    ANYONE,
    accessLabels,
    accessSaved,
    shutsOutOccupant,
    shutsOutQuestion,
} from '@/features/control-panel/sections/production/tableAccess';
import { useSeating } from '@/features/control-panel/sections/production/useSeating';

/**
 * «Столи»: who may work at each table, changed from the aisle («О-4»).
 *
 * The same control as the panel's, on the screen the person who needs it is
 * actually holding: a foreman decides a bench is welders-only while the shift
 * runs, and the panel is a desktop in another building. Nothing else about a
 * table is here — a code is printed on a sticker and a stage is a decision
 * about the hall, and neither belongs on a phone between two benches.
 *
 * Switched-off tables are left out: they refuse every scan already, so their
 * restriction answers a question nobody is asking at the bench.
 *
 * Since «Р-18» a table also carries «Посадити» and «Звільнити»: the person
 * with no phone is seated from here, and one who went home is released —
 * the same flow the panel runs, from the same hook.
 */
export default function TablesTab() {
    const queryClient = useQueryClient();
    const toast = useToast();
    const confirm = useConfirm();

    const [narrowing, setNarrowing] = useState<WorkplaceWithBinding | null>(null);
    const [failure, setFailure] = useState<string | null>(null);

    const tables = useQuery({
        queryKey: productionKeys.workplaces(),
        queryFn: () => productionApi.getWorkplaces(),
    });

    // The posts a table may be narrowed to. Asked of the server for the same
    // reason the panel asks: the dictionary decides who is a solderer, and a
    // second list written in the client is how two screens come to disagree.
    const posts = useQuery({
        queryKey: productionKeys.postOptions(),
        queryFn: () => productionApi.getPostOptions(),
    });
    const postOptions = posts.data ?? [];

    const seating = useSeating(setFailure);

    const narrow = useMutation({
        mutationFn: ({ id, posts: allowed }: { id: number; posts: string[] | null }) =>
            productionApi.updateWorkplace(id, { allowed_posts: allowed }),
        onMutate: () => setFailure(null),
        onSuccess: (workplace) => {
            setNarrowing(null);
            toast.success(
                accessSaved(workplace.label_uk, accessLabels(workplace.allowed_posts, postOptions)),
            );
        },
        onError: (err) => setFailure(stationErrorText(err)),
        // The whole branch: a narrowed table changes the wall's own header as
        // well as this list.
        onSettled: () => queryClient.invalidateQueries({ queryKey: productionKeys.all }),
    });

    /**
     * Write the restriction, asking first when it shuts out whoever is there.
     *
     * The one case worth a question on a phone: the foreman is walking the
     * floor and may not be looking at the bench being narrowed.
     */
    const saveAccess = async (workplace: WorkplaceWithBinding, allowed: string[] | null) => {
        const named = accessLabels(allowed, postOptions);
        if (shutsOutOccupant(workplace, named)) {
            if (!(await confirm(shutsOutQuestion(workplace, named)))) return;
        }
        narrow.mutate({ id: workplace.id, posts: allowed });
    };

    if (tables.isPending) {
        return (
            <div className="space-y-2">
                <Skeleton className="h-16 w-full" />
                <Skeleton className="h-16 w-full" />
                <Skeleton className="h-16 w-full" />
            </div>
        );
    }

    if (tables.isError) {
        return (
            <EmptyState
                title="Столи не завантажилися"
                description={stationErrorText(tables.error)}
                action={<Button onClick={() => void tables.refetch()}>Спробувати ще раз</Button>}
            />
        );
    }

    const live = (tables.data ?? []).filter((table) => table.is_active);

    if (live.length === 0) {
        return (
            <EmptyState
                title="Увімкнених столів немає"
                description="Столи додають і вмикають у панелі керування: «Виробництво» → «Столи»."
            />
        );
    }

    return (
        <div className="space-y-3">
            <p className="text-sm text-ink-muted">
                Стіл без обмеження займає будь-хто. Обмеження діє з наступного закріплення: того,
                хто вже стоїть за столом, воно не зрушить.
            </p>

            {failure && (
                <p role="alert" className="text-sm font-semibold text-warning">
                    {failure}
                </p>
            )}

            <ul className="space-y-2">
                {live.map((table) => {
                    const named = accessLabels(table.allowed_posts, postOptions);
                    const kind = stationKindLabel(table.station_kind);
                    return (
                        <li key={table.id} className="rounded-lg border border-line bg-surface p-3">
                            <div className="flex min-w-0 items-start justify-between gap-3">
                                <div className="min-w-0">
                                    <p className="truncate font-semibold text-ink">
                                        {table.label_uk}
                                    </p>
                                    <p className="text-xs text-ink-muted">
                                        {kind ? `${table.code} · ${kind}` : table.code}
                                    </p>
                                </div>
                                <Button
                                    size="sm"
                                    variant="secondary"
                                    className="shrink-0"
                                    onClick={() => setNarrowing(table)}
                                >
                                    Хто працює
                                </Button>
                            </div>

                            <p className="mt-2 flex flex-wrap items-center gap-1.5 text-sm">
                                <Users size={14} aria-hidden="true" className="text-ink-muted" />
                                <span className="text-ink-muted">Працюють:</span>
                                {named.length === 0 ? (
                                    <span className="text-ink">{ANYONE}</span>
                                ) : (
                                    named.map((post) => (
                                        <Badge key={post} tone="info" size="sm">
                                            {post}
                                        </Badge>
                                    ))
                                )}
                            </p>

                            {/* Who is standing there now, so a narrowing that shuts
                                somebody out is visible before the question is asked. */}
                            <p className="mt-1 text-sm text-ink-muted">
                                {table.binding
                                    ? `Зараз за столом: ${table.binding.full_name}${
                                          table.binding.post_label
                                              ? ` (${table.binding.post_label})`
                                              : ''
                                      }`
                                    : 'Зараз за столом нікого.'}
                            </p>

                            <div className="mt-2 flex flex-wrap gap-2">
                                <Button
                                    size="sm"
                                    variant="secondary"
                                    disabled={seating.busyCode === table.code}
                                    onClick={() => seating.openSeat(table)}
                                >
                                    <UserPlus size={14} aria-hidden="true" />
                                    {table.binding ? 'Пересадити' : 'Посадити'}
                                </Button>
                                {table.binding && (
                                    <Button
                                        size="sm"
                                        variant="ghost"
                                        disabled={seating.busyCode === table.code}
                                        onClick={() => void seating.free(table)}
                                    >
                                        <UserMinus size={14} aria-hidden="true" />
                                        Звільнити
                                    </Button>
                                )}
                            </div>
                        </li>
                    );
                })}
            </ul>

            {seating.seating && (
                <SeatDialog
                    code={seating.seating.code}
                    label={seating.seating.label_uk}
                    onClose={seating.closeSeat}
                    onPick={(person) => {
                        if (seating.seating) void seating.pick(seating.seating, person);
                    }}
                />
            )}

            {narrowing && (
                <TableAccessDialog
                    label={narrowing.label_uk}
                    allowed={narrowing.allowed_posts}
                    options={postOptions}
                    isSaving={narrow.isPending}
                    onClose={() => setNarrowing(null)}
                    onSave={(allowed) => void saveAccess(narrowing, allowed)}
                />
            )}
        </div>
    );
}
