import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ArrowLeftRight } from 'lucide-react';

import { adminApi } from '@/api/admin.api';
import { ApiError } from '@/api/client';
import { directorKeys, foremanKeys, staffKeys } from '@/api/queryKeys';
import { staffApi, type MergeCard, type MergePreview } from '@/api/staff.api';
import { Button, LoadFailed, Modal, Skeleton, useToast } from '@/components/ui';
import { cardNumber, signInLines, tableLine } from '@/features/staff/mergeWords';
import { useSpecLabels } from '@/features/staff/useSpecLabels';

function CardColumn({ title, card }: { title: string; card: MergeCard }) {
    const specLabel = useSpecLabels();
    return (
        <section className="flex min-w-0 flex-col gap-2 rounded-md border border-line bg-surface-raised p-4">
            <h3 className="m-0 text-sm font-semibold text-ink-muted">{title}</h3>
            <p className="m-0 text-base font-semibold break-words text-ink">{card.full_name}</p>
            <p className="m-0 text-sm text-ink-muted">
                {card.specialization ? specLabel(card.specialization) : 'Посаду не вказано'}
                {card.archived && ' · в архіві'}
            </p>
            <div>
                <p className="m-0 text-xs font-semibold text-ink-subtle">Вхід</p>
                <ul className="m-0 list-none p-0 text-sm text-ink">
                    {signInLines(card.sign_in).map((line) => (
                        <li key={line}>{line}</li>
                    ))}
                </ul>
            </div>
        </section>
    );
}

interface MergeWorkersModalProps {
    /** Mounted only while open: the pair below is read once, on mount. */
    isOpen: boolean;
    /** The card offered to go and the one offered to stay; «Поміняти місцями» swaps them. */
    removedId: number;
    keptId: number;
    onClose: () => void;
    /** Called with the card that stayed, once the server said the merge is done. */
    onMerged?: (keptId: number) => void;
}

/**
 * «Об’єднання карток» (P-159 amendment 2, S2): the preview IS the confirmation.
 *
 * Both cards side by side with how each signs in (E4), what the kept card
 * gains, what happens to the records, the fixed sentence about signing in,
 * the warnings and the blockers with their repair. One danger button that
 * says what it does; no second dialog. A refusal is the server's sentence at
 * the top and nothing closes (invariant 29): a stale plan reads the preview
 * again by itself, a busy one leaves the button live.
 */
export default function MergeWorkersModal({
    isOpen,
    removedId,
    keptId,
    onClose,
    onMerged,
}: MergeWorkersModalProps) {
    const toast = useToast();
    const queryClient = useQueryClient();
    const [pair, setPair] = useState({ removed: removedId, kept: keptId });
    const [refusal, setRefusal] = useState<string | null>(null);

    const preview = useQuery({
        queryKey: staffKeys.mergePreview(pair.removed, pair.kept),
        queryFn: () => staffApi.getMergePreview(pair.removed, pair.kept),
        enabled: isOpen,
        staleTime: 0,
    });
    const plan = preview.data;

    const swap = () => {
        setRefusal(null);
        setPair((p) => ({ removed: p.kept, kept: p.removed }));
    };

    const refreshEverything = () => {
        void queryClient.invalidateQueries({ queryKey: staffKeys.roster() });
        void queryClient.invalidateQueries({ queryKey: directorKeys.all });
        void queryClient.invalidateQueries({ queryKey: foremanKeys.workers() });
    };

    const restore = useMutation({
        mutationFn: (workerId: number) => adminApi.restoreWorker(workerId),
        onSuccess: (res) => {
            toast.success(
                `${res.data.full_name} повернувся у штат під номером ${res.data.unique_code}`,
                6000,
            );
            refreshEverything();
            void preview.refetch();
        },
        onError: (err: Error) => setRefusal(err.message),
    });

    const merge = useMutation({
        mutationFn: (p: MergePreview) =>
            staffApi.mergeWorkers(p.removed.id, p.kept.id, p.digest).then(() => p),
        onSuccess: (p) => {
            toast.success(
                `Картки об’єднано: № ${cardNumber(p.removed)} видалено, записи перенесено на № ${cardNumber(p.kept)}`,
                6000,
            );
            refreshEverything();
            onClose();
            onMerged?.(p.kept.id);
        },
        onError: (err: Error) => {
            setRefusal(err.message);
            // «Дані змінилися — перегляньте ще раз»: the plan moved; read it again.
            if (err instanceof ApiError && err.code === 'merge_stale') void preview.refetch();
        },
    });

    const kept = plan ? cardNumber(plan.kept) : '';
    const dup = plan ? cardNumber(plan.removed) : '';
    const blocked = (plan?.blockers.length ?? 0) > 0;

    const footer = plan ? (
        <div className="flex w-full flex-col gap-2">
            <div className="flex flex-wrap justify-end gap-2">
                <Button variant="secondary" onClick={onClose}>
                    Не об’єднувати
                </Button>
                <Button
                    variant="danger"
                    disabled={blocked || preview.isFetching}
                    isLoading={merge.isPending}
                    onClick={() => merge.mutate(plan)}
                >
                    Об’єднати: видалити № {dup}, залишити № {kept}
                </Button>
            </div>
            {blocked && (
                <p className="m-0 text-right text-sm text-danger">
                    Об’єднати не можна: {plan.blockers[0]}
                </p>
            )}
        </div>
    ) : undefined;

    return (
        <Modal
            isOpen={isOpen}
            onClose={onClose}
            title="Об’єднання карток"
            size="xl"
            footer={footer}
        >
            <div className="flex flex-col gap-5">
                {refusal && (
                    <p role="alert" className="m-0 text-sm font-semibold text-danger">
                        {refusal}
                    </p>
                )}

                {preview.isLoading && <Skeleton lines={6} />}
                {preview.isError && !plan && (
                    <LoadFailed
                        text={`Не вдалося прочитати, що буде з картками: ${preview.error.message}`}
                        busy={preview.isFetching}
                        onRetry={() => void preview.refetch()}
                    />
                )}

                {plan && (
                    <>
                        <div className="grid grid-cols-1 items-stretch gap-3 md:grid-cols-[1fr_auto_1fr]">
                            <CardColumn title={`Залишається — № ${kept}`} card={plan.kept} />
                            <div className="flex items-center justify-center">
                                <Button variant="outline" size="sm" onClick={swap}>
                                    <ArrowLeftRight size={16} aria-hidden="true" />
                                    Поміняти місцями
                                </Button>
                            </div>
                            <CardColumn title={`Видаляється — № ${dup}`} card={plan.removed} />
                        </div>

                        {plan.gain_lines.length > 0 && (
                            <section className="flex flex-col gap-1">
                                <h3 className="m-0 text-sm font-semibold text-ink">
                                    Що отримає картка № {kept}
                                </h3>
                                <ul className="m-0 flex list-disc flex-col gap-1 pl-5 text-sm text-ink">
                                    {plan.gain_lines.map((line) => (
                                        <li key={line}>{line}</li>
                                    ))}
                                </ul>
                            </section>
                        )}

                        {plan.tables.length > 0 && (
                            <section className="flex flex-col gap-1">
                                <h3 className="m-0 text-sm font-semibold text-ink">
                                    Що буде з записами
                                </h3>
                                <ul className="m-0 flex list-disc flex-col gap-1 pl-5 text-sm text-ink">
                                    {plan.tables.map((line) => (
                                        <li key={line.key}>{tableLine(line)}</li>
                                    ))}
                                </ul>
                            </section>
                        )}

                        <p className="m-0 text-sm text-ink-muted">{plan.sign_in_note}</p>

                        {(plan.sign_in_warning || plan.warnings.length > 0) && (
                            <section className="flex flex-col gap-2 border-l-4 border-warning pl-3">
                                {plan.sign_in_warning && (
                                    <div className="flex flex-col items-start gap-2">
                                        <p className="m-0 text-sm text-ink">
                                            {plan.sign_in_warning}
                                        </p>
                                        <Button variant="outline" size="sm" onClick={swap}>
                                            Залишити № {dup}
                                        </Button>
                                    </div>
                                )}
                                {plan.warnings.map((line) => (
                                    <p key={line} className="m-0 text-sm text-ink">
                                        {line}
                                    </p>
                                ))}
                            </section>
                        )}

                        {blocked && (
                            <section className="flex flex-col gap-2 border-l-4 border-danger pl-3">
                                {plan.blockers.map((line) => (
                                    <p key={line} className="m-0 text-sm text-ink">
                                        {line}
                                    </p>
                                ))}
                                {plan.kept_archived && (
                                    <Button
                                        variant="outline"
                                        size="sm"
                                        className="self-start"
                                        isLoading={restore.isPending}
                                        onClick={() => restore.mutate(plan.kept.id)}
                                    >
                                        Відновити з архіву № {kept}
                                    </Button>
                                )}
                            </section>
                        )}
                    </>
                )}
            </div>
        </Modal>
    );
}
