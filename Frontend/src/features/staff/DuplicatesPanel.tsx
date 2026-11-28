import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { staffKeys } from '@/api/queryKeys';
import {
    staffApi,
    type DistinctPair,
    type DuplicateCard,
    type WorkerRemoval,
} from '@/api/staff.api';
import { Badge, Button, Card, Collapsible, LoadFailed, Skeleton, useToast } from '@/components/ui';
import MergePickerModal from '@/features/staff/MergePickerModal';
import MergeWorkersModal from '@/features/staff/MergeWorkersModal';

const ARCHIVE_REASON: Record<string, string> = {
    duplicate: 'Дубль реєстрації',
    dismissed: 'Звільнений',
    internship_failed: 'Не пройшов стажування',
};

function stamp(iso: string | null): string {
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

function PairCard({ card, onOpen }: { card: DuplicateCard; onOpen: (id: number) => void }) {
    return (
        <div className="flex min-w-0 flex-col gap-1 rounded-md border border-line bg-surface p-3">
            <button
                type="button"
                onClick={() => onOpen(card.id)}
                className="self-start rounded-sm text-left text-base font-semibold break-words text-ink underline-offset-2 hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent"
            >
                {card.full_name}
            </button>
            <p className="m-0 text-sm text-ink-muted">
                <span className="font-mono">№ {card.number}</span>
                {card.post_label && ` · ${card.post_label}`}
            </p>
            <p className="m-0 text-sm">
                {card.archived ? (
                    <Badge tone="warning">
                        В архіві
                        {card.archive_reason && ARCHIVE_REASON[card.archive_reason]
                            ? `: ${ARCHIVE_REASON[card.archive_reason]}`
                            : ''}
                    </Badge>
                ) : (
                    <span className="text-ink-muted">У списку</span>
                )}
            </p>
            {(card.registered_by || card.registered_at) && (
                <p className="m-0 text-xs text-ink-muted">
                    Додав(ла): {card.registered_by ?? 'невідомо'}
                    {card.registered_at && `, ${stamp(card.registered_at)}`}
                </p>
            )}
            <p className="m-0 text-xs text-ink-muted">
                Позначок явки: {card.marks} · рядків виробітку: {card.output}
            </p>
        </div>
    );
}

interface DuplicatesPanelProps {
    /** Open a person's card from a name in the list. */
    onOpen: (workerId: number) => void;
}

/**
 * «Можливі дублі» (P-159 amendment 2, S1): the filter of «Люди › Список».
 *
 * Three blocks: the open pairs, each with the card offered to stay first;
 * folded, the pairs marked as two people; folded, the merged and removed
 * cards, newest first, with each one's phone and e-mail on opening (A7).
 * «Це різні люди» is reversible, so it asks nothing first.
 */
export default function DuplicatesPanel({ onOpen }: DuplicatesPanelProps) {
    const toast = useToast();
    const queryClient = useQueryClient();
    const [merging, setMerging] = useState<{ removed: number; kept: number } | null>(null);
    const [picking, setPicking] = useState<DuplicateCard | null>(null);
    const [openRemoval, setOpenRemoval] = useState<number | null>(null);

    const duplicates = useQuery({
        queryKey: staffKeys.duplicates(),
        queryFn: staffApi.getDuplicates,
    });
    const removals = useQuery({
        queryKey: staffKeys.removals(),
        queryFn: staffApi.getRemovals,
    });

    const refresh = () => {
        void queryClient.invalidateQueries({ queryKey: staffKeys.duplicates() });
    };
    const mark = useMutation({
        mutationFn: ({ a, b }: { key: string; a: number; b: number }) =>
            staffApi.markDistinct(a, b),
        onSuccess: refresh,
        onError: (err: Error) => toast.error(err.message, 6000),
    });
    const unmark = useMutation({
        mutationFn: (pair: DistinctPair) => staffApi.unmarkDistinct(pair.a, pair.b),
        onSuccess: refresh,
        onError: (err: Error) => toast.error(err.message, 6000),
    });

    const open = duplicates.data?.open ?? [];
    const distinct = duplicates.data?.distinct ?? [];
    const gone: WorkerRemoval[] = removals.data ?? [];

    return (
        <div className="flex min-w-0 flex-col gap-4">
            <Card padding="md" className="w-full max-w-[960px]">
                {duplicates.isLoading && <Skeleton lines={5} />}
                {duplicates.isError && (
                    <LoadFailed
                        text={`Не вдалося прочитати можливі дублі: ${duplicates.error.message}`}
                        busy={duplicates.isFetching}
                        onRetry={() => void duplicates.refetch()}
                    />
                )}
                {duplicates.isSuccess && open.length === 0 && (
                    <p className="m-0 text-sm text-ink-muted">Схожих карток немає</p>
                )}
                {open.length > 0 && (
                    <ul className="m-0 flex list-none flex-col gap-4 p-0">
                        {open.map((pair) => {
                            const [stays, other] = pair.cards;
                            if (!stays) return null;
                            return (
                                <li
                                    key={pair.key}
                                    className="flex flex-col gap-3 border-b border-line pb-4 last:border-b-0 last:pb-0"
                                >
                                    {pair.verdict && (
                                        <p className="m-0 text-sm font-semibold text-ink">
                                            {pair.verdict}
                                        </p>
                                    )}
                                    <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
                                        <PairCard card={stays} onOpen={onOpen} />
                                        {other && <PairCard card={other} onOpen={onOpen} />}
                                    </div>
                                    <div className="flex flex-wrap gap-2">
                                        {other ? (
                                            <>
                                                <Button
                                                    variant="primary"
                                                    size="sm"
                                                    onClick={() =>
                                                        setMerging({
                                                            removed: other.id,
                                                            kept: stays.id,
                                                        })
                                                    }
                                                >
                                                    Об’єднати…
                                                </Button>
                                                <Button
                                                    variant="outline"
                                                    size="sm"
                                                    isLoading={
                                                        mark.isPending &&
                                                        mark.variables.key === pair.key
                                                    }
                                                    onClick={() =>
                                                        mark.mutate({
                                                            key: pair.key,
                                                            a: stays.id,
                                                            b: other.id,
                                                        })
                                                    }
                                                >
                                                    Це різні люди
                                                </Button>
                                            </>
                                        ) : (
                                            <Button
                                                variant="primary"
                                                size="sm"
                                                onClick={() => setPicking(stays)}
                                            >
                                                Об’єднати з іншою карткою…
                                            </Button>
                                        )}
                                    </div>
                                </li>
                            );
                        })}
                    </ul>
                )}
            </Card>

            {duplicates.isSuccess && (
                <div className="w-full max-w-[960px]">
                    <Collapsible
                        title={`Позначено як різних людей · ${String(distinct.length)}`}
                        storageKey="people.duplicates.distinct"
                    >
                        {distinct.length === 0 ? (
                            <p className="m-0 text-sm text-ink-muted">Позначених пар немає</p>
                        ) : (
                            <ul className="m-0 flex list-none flex-col gap-2 p-0">
                                {distinct.map((pair) => (
                                    <li
                                        key={`${String(pair.a)}-${String(pair.b)}`}
                                        className="flex flex-wrap items-center justify-between gap-3 rounded-md border border-line bg-surface-raised px-3 py-2"
                                    >
                                        <div className="min-w-0 text-sm text-ink">
                                            {pair.cards
                                                .map((c) => `${c.full_name} (№ ${c.number})`)
                                                .join(' і ')}
                                            <p className="m-0 text-xs text-ink-muted">
                                                Позначив(ла): {pair.marked_by ?? 'невідомо'}
                                                {pair.marked_at && `, ${stamp(pair.marked_at)}`}
                                            </p>
                                        </div>
                                        <Button
                                            variant="outline"
                                            size="sm"
                                            isLoading={
                                                unmark.isPending &&
                                                unmark.variables.a === pair.a &&
                                                unmark.variables.b === pair.b
                                            }
                                            onClick={() => unmark.mutate(pair)}
                                        >
                                            Зняти позначку
                                        </Button>
                                    </li>
                                ))}
                            </ul>
                        )}
                    </Collapsible>
                </div>
            )}

            <div className="w-full max-w-[960px]">
                <Collapsible
                    title={`Об’єднані та видалені картки · ${String(gone.length)}`}
                    storageKey="people.duplicates.removals"
                >
                    {removals.isLoading && <Skeleton lines={3} />}
                    {removals.isError && (
                        <LoadFailed
                            text={`Не вдалося прочитати видалені картки: ${removals.error.message}`}
                            busy={removals.isFetching}
                            onRetry={() => void removals.refetch()}
                        />
                    )}
                    {removals.isSuccess && gone.length === 0 && (
                        <p className="m-0 text-sm text-ink-muted">Жодну картку ще не видаляли</p>
                    )}
                    {gone.length > 0 && (
                        <ul className="m-0 flex list-none flex-col gap-2 p-0">
                            {gone.map((row) => {
                                const expanded = openRemoval === row.id;
                                const kept = row.kept;
                                return (
                                    <li
                                        key={row.id}
                                        className="rounded-md border border-line bg-surface-raised px-3 py-2"
                                    >
                                        <button
                                            type="button"
                                            aria-expanded={expanded}
                                            onClick={() => setOpenRemoval(expanded ? null : row.id)}
                                            className="flex w-full flex-wrap items-baseline justify-between gap-x-3 gap-y-1 rounded-sm text-left focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent"
                                        >
                                            <span className="min-w-0 text-sm font-semibold break-words text-ink">
                                                {row.full_name}
                                                {row.number && (
                                                    <span className="font-mono font-normal text-ink-muted">
                                                        {' '}
                                                        № {row.number}
                                                    </span>
                                                )}
                                            </span>
                                            <span className="text-xs text-ink-muted">
                                                {stamp(row.removed_at)}
                                                {row.removed_by && ` · ${row.removed_by}`}
                                            </span>
                                        </button>
                                        <p className="m-0 mt-1 text-sm text-ink-muted">
                                            {row.kind === 'merged' && kept ? (
                                                <>
                                                    об’єднано з{' '}
                                                    <button
                                                        type="button"
                                                        onClick={() => onOpen(kept.id)}
                                                        className="rounded-sm text-accent underline underline-offset-2 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent"
                                                    >
                                                        № {kept.number}
                                                    </button>
                                                </>
                                            ) : row.kind === 'merged' ? (
                                                'об’єднано з карткою, якої вже немає'
                                            ) : (
                                                'видалено порожню'
                                            )}
                                        </p>
                                        {expanded && (
                                            <dl className="m-0 mt-2 grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-sm">
                                                <dt className="text-ink-muted">Телефон</dt>
                                                <dd className="m-0 text-ink">
                                                    {row.phone ?? 'не вказано'}
                                                </dd>
                                                <dt className="text-ink-muted">Пошта</dt>
                                                <dd className="m-0 break-all text-ink">
                                                    {row.email ?? 'не вказано'}
                                                </dd>
                                            </dl>
                                        )}
                                    </li>
                                );
                            })}
                        </ul>
                    )}
                </Collapsible>
            </div>

            {merging && (
                <MergeWorkersModal
                    isOpen
                    removedId={merging.removed}
                    keptId={merging.kept}
                    onClose={() => setMerging(null)}
                />
            )}
            {picking && (
                <MergePickerModal
                    isOpen
                    workerId={picking.id}
                    workerName={picking.full_name}
                    onClose={() => setPicking(null)}
                    onPick={(keptId) => {
                        setPicking(null);
                        setMerging({ removed: picking.id, kept: keptId });
                    }}
                />
            )}
        </div>
    );
}
