import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Check, Inbox, X } from 'lucide-react';

import { directorApi, type WorkerRequest } from '@/api/director.api';
import { directorKeys } from '@/api/queryKeys';
import { Badge, Button, Card, CardHeader, Skeleton, useConfirm, useToast } from '@/components/ui';
import { dateTime } from '@/features/control-panel/sections/payments/payments.utils';
import { useDashboardChannel } from '@/hooks/useDashboardChannel';
import { formatFullDate } from '@/lib/date';

/**
 * What the shop floor has asked for, and answering it.
 *
 * The phone's «Оплата» tab has three buttons — pay me, raise me, this day is
 * wrong — and every press lands here. A row is a worklist entry, never a
 * transaction: pressing «Виконано» moves no money and corrects no day. The
 * payout still happens in the grid below this card, the wrong day still in the
 * dossier. What the row records is that somebody asked and that somebody
 * answered, both dated and both signed, so «я ж просив» stops being a memory.
 *
 * A decline must say why. The server refuses one without a comment, and the
 * button here is disabled until there is something to send, because «відхилено»
 * alone on a phone screen is exactly the silence this table was built to end.
 *
 * Open rows are oldest first — whoever has waited longest is on top — and the
 * answered ones are folded away behind «Показати відповіді»: they are read to
 * check yesterday's verdict, not on the way past.
 */

const KIND_LABELS: Record<WorkerRequest['kind'], string> = {
    payout: 'Виплата',
    raise: 'Підвищення ставки',
    dispute: 'Оскарження дня',
};

const STATUS_LOOK: Record<
    WorkerRequest['status'],
    { label: string; tone: 'neutral' | 'success' | 'danger' }
> = {
    open: { label: 'Очікує', tone: 'neutral' },
    resolved: { label: 'Виконано', tone: 'success' },
    declined: { label: 'Відхилено', tone: 'danger' },
};

/** «Виплата» / «Оскарження дня 12.08.2026» — the ask, named in full. */
const askTitle = (request: WorkerRequest): string =>
    request.work_date
        ? `${KIND_LABELS[request.kind]} ${formatFullDate(request.work_date)}`
        : KIND_LABELS[request.kind];

export default function WorkerRequestsPanel() {
    const toast = useToast();
    const confirm = useConfirm();
    const queryClient = useQueryClient();

    /** The row whose refusal is being written, and the words being written. */
    const [decliningId, setDecliningId] = useState<number | null>(null);
    const [reason, setReason] = useState('');
    const [showClosed, setShowClosed] = useState(false);

    const query = useQuery({
        queryKey: directorKeys.workerRequests(),
        queryFn: () => directorApi.getWorkerRequests(),
        // The house 120 s safety net (invariant 24), and here it is not merely
        // a net: this card opens on EXPORT_SALARY while the dashboard socket
        // below only accepts a subscription that holds VIEW_ALL_LOGS, so a
        // bookkeeper with one right and not the other is pushed nothing at all
        // and would learn of an ask only by reloading the tab.
        refetchInterval: 120_000,
    });

    // The same wiring the dashboard uses, pointed at this card's own key: the
    // backend calls notify_dashboard("worker_requests") both when a phone asks
    // and when somebody answers, and the socket carries a signal rather than
    // data — so what arrives is «refetch», and who may read the list stays the
    // server's decision. Without it the office would learn of an ask only by
    // reopening the tab, which for a person standing at the window asking about
    // their money is the whole delay.
    useDashboardChannel(directorKeys.workerRequests(), true);

    const answer = useMutation({
        mutationFn: (vars: {
            id: number;
            action: 'resolve' | 'decline';
            comment?: string;
            /** Only for the toast — the row is gone from the list by then. */
            title: string;
            who: string;
        }) => directorApi.answerWorkerRequest(vars.id, vars.action, vars.comment),
        onSuccess: (_data, vars) => {
            // Invariant 29: the editor closes and the field clears because the
            // server wrote the verdict, and the list is refetched rather than
            // patched — a 409 «Запит уже закрито» means somebody else answered
            // first, and the list on screen is the thing that was wrong.
            setDecliningId(null);
            setReason('');
            void queryClient.invalidateQueries({ queryKey: directorKeys.workerRequests() });
            toast.success(
                vars.action === 'resolve'
                    ? `«${vars.title}» — виконано. ${vars.who} побачить відповідь у себе в кабінеті`
                    : `«${vars.title}» — відхилено. ${vars.who} побачить причину дослівно`,
            );
        },
        onError: (error: Error) => toast.error(error.message, 6000),
        onSettled: () => {
            void queryClient.invalidateQueries({ queryKey: directorKeys.workerRequests() });
        },
    });

    const open = query.data?.open ?? [];
    const closed = query.data?.closed ?? [];

    const startDeclining = (id: number) => {
        setReason('');
        setDecliningId(id);
    };

    /**
     * «Виконано» asks first. Declining already does — a refusal cannot be sent
     * until its reason is typed, and that typing is itself the second thought.
     * Resolving had no such step: one tap on a row in a list closed the ask for
     * good and fired a Telegram message to somebody about their money, and the
     * row it was aimed at is one of several stacked a thumb's width apart.
     */
    const askToResolve = async (request: WorkerRequest) => {
        const ok = await confirm({
            title: 'Позначити запит виконаним?',
            message: `${request.worker_name} — ${askTitle(request)}. Запит закриється, і працівник одразу отримає повідомлення в Telegram. Скасувати це не можна.`,
            confirmLabel: 'Позначити виконаним',
        });
        if (!ok) return;
        answer.mutate({
            id: request.id,
            action: 'resolve',
            title: askTitle(request),
            who: request.worker_name,
        });
    };

    return (
        <Card padding="lg" className="min-w-0">
            <CardHeader
                title={
                    <span className="flex items-center gap-2">
                        <Inbox size={16} aria-hidden="true" />
                        Запити працівників
                    </span>
                }
                subtitle="Прохання з телефонів: виплата, підвищення ставки, спірний день"
                action={open.length > 0 ? <Badge tone="warning">{open.length}</Badge> : undefined}
            />

            {query.isLoading && <Skeleton lines={3} className="h-24" />}

            {query.isError && (
                <div className="flex flex-wrap items-center gap-3">
                    <p className="text-sm text-ink-muted">Не вдалося завантажити запити.</p>
                    <Button variant="secondary" size="sm" onClick={() => void query.refetch()}>
                        Спробувати ще раз
                    </Button>
                </div>
            )}

            {query.data && open.length === 0 && (
                <p className="text-sm text-ink-muted">
                    Відкритих запитів немає. Нові приходять із кабінетів працівників.
                </p>
            )}

            {open.length > 0 && (
                <ul className="flex flex-col gap-3">
                    {open.map((request) => (
                        <li
                            key={request.id}
                            className="flex flex-col gap-2 rounded-lg border border-line bg-surface-raised/40 p-3"
                        >
                            <div className="flex flex-wrap items-start justify-between gap-2">
                                <div className="min-w-0">
                                    <p className="font-semibold text-ink">{request.worker_name}</p>
                                    <p className="text-sm text-ink-muted">{askTitle(request)}</p>
                                </div>
                                <span className="shrink-0 text-xs text-ink-subtle tnum">
                                    {dateTime(request.created_at)}
                                </span>
                            </div>

                            {/* The worker's own words, verbatim and quoted: the
                                office answers what was actually said, not a
                                summary of it. */}
                            {request.message && (
                                <p className="text-sm text-ink">«{request.message}»</p>
                            )}

                            <div className="flex flex-wrap gap-2">
                                <Button
                                    variant="success"
                                    size="sm"
                                    isLoading={
                                        answer.isPending &&
                                        answer.variables?.id === request.id &&
                                        answer.variables.action === 'resolve'
                                    }
                                    onClick={() => void askToResolve(request)}
                                >
                                    <Check size={16} aria-hidden="true" />
                                    Виконано
                                </Button>
                                <Button
                                    variant="danger"
                                    size="sm"
                                    onClick={() => startDeclining(request.id)}
                                >
                                    <X size={16} aria-hidden="true" />
                                    Відхилити
                                </Button>
                            </div>

                            {/* Written under the ask rather than in a dialog
                                over it: a refusal is composed against what was
                                asked, and hiding the question to type the
                                answer is how «не за що платити» ends up under
                                a request about a wrong day. */}
                            {decliningId === request.id && (
                                <div className="flex flex-col gap-2 border-t border-line pt-2">
                                    <label className="flex flex-col gap-1">
                                        <span className="text-sm font-semibold text-ink">
                                            Причина відмови
                                        </span>
                                        <textarea
                                            aria-label="Причина відмови"
                                            className="h-[80px] w-full resize-none rounded-md border border-line bg-surface p-3 text-sm text-ink outline-none focus:border-accent"
                                            placeholder="Працівник побачить це дослівно"
                                            maxLength={500}
                                            value={reason}
                                            onChange={(e) => setReason(e.target.value)}
                                            autoFocus
                                        />
                                    </label>
                                    <div className="flex flex-wrap gap-2">
                                        <Button
                                            variant="danger"
                                            size="sm"
                                            disabled={reason.trim() === ''}
                                            isLoading={
                                                answer.isPending &&
                                                answer.variables?.id === request.id &&
                                                answer.variables.action === 'decline'
                                            }
                                            onClick={() =>
                                                answer.mutate({
                                                    id: request.id,
                                                    action: 'decline',
                                                    comment: reason.trim(),
                                                    title: askTitle(request),
                                                    who: request.worker_name,
                                                })
                                            }
                                        >
                                            Надіслати відмову
                                        </Button>
                                        <Button
                                            variant="ghost"
                                            size="sm"
                                            onClick={() => setDecliningId(null)}
                                        >
                                            Скасувати
                                        </Button>
                                    </div>
                                </div>
                            )}
                        </li>
                    ))}
                </ul>
            )}

            {closed.length > 0 && (
                <div className="mt-4 flex flex-col gap-3 border-t border-line pt-3">
                    <div>
                        <Button
                            variant="ghost"
                            size="sm"
                            onClick={() => setShowClosed((shown) => !shown)}
                        >
                            {showClosed
                                ? 'Сховати відповіді'
                                : `Показати відповіді (${closed.length})`}
                        </Button>
                    </div>
                    {showClosed && (
                        <ul className="flex flex-col gap-2">
                            {closed.map((request) => (
                                <li
                                    key={request.id}
                                    className="flex flex-col gap-1 border-b border-line pb-2 text-sm last:border-0 last:pb-0"
                                >
                                    <div className="flex flex-wrap items-center justify-between gap-2">
                                        <span className="font-semibold text-ink">
                                            {request.worker_name} — {askTitle(request)}
                                        </span>
                                        <Badge tone={STATUS_LOOK[request.status].tone} size="sm">
                                            {STATUS_LOOK[request.status].label}
                                        </Badge>
                                    </div>
                                    {request.resolution_comment && (
                                        <p className="text-ink-muted">
                                            {request.resolution_comment}
                                        </p>
                                    )}
                                    <span className="text-xs text-ink-subtle tnum">
                                        {request.resolved_by_name}
                                        {request.resolved_at &&
                                            `, ${dateTime(request.resolved_at)}`}
                                    </span>
                                </li>
                            ))}
                        </ul>
                    )}
                </div>
            )}
        </Card>
    );
}
