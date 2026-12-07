import { useState, type ReactNode } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Check, Inbox, X } from 'lucide-react';

import { directorApi, type WorkerRequest } from '@/api/director.api';
import type { WorkerRequestKind, WrittenKind } from '@/api/payments.schema';
import { directorKeys } from '@/api/queryKeys';
import {
    Badge,
    Button,
    Card,
    CardHeader,
    Skeleton,
    TabPanel,
    Tabs,
    useConfirm,
    useToast,
    type TabItem,
} from '@/components/ui';
import { dateTime } from '@/features/control-panel/sections/payments/payments.utils';
import { workerRequestsQuery } from '@/features/panel/queries/director';
import { KIND_TITLES, VERDICTS, isWritten } from '@/features/requests/requestWords';
import { useDashboardChannel } from '@/hooks/useDashboardChannel';
import { formatFullDate } from '@/lib/date';

import { WrittenRequestRow } from './WrittenRequestRow';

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
 *
 * «ЗК-3» (P-180 D4, D8, D11): the requests written in the profile tab
 * «Звернення» land here too, each in its part — «Оплата», «Інше», «Помилки» —
 * and the server sends only the parts the reader's rights cover (`kinds`), so
 * a tab is drawn only for a part that is theirs. A written row opens instead
 * of carrying its presses on the line: opening it is what tells the author
 * «Прочитано», and its answer closes it only with words, whichever end.
 * The same component is mounted on «Система › Стан» for the bug reports and
 * on «Люди» for «Інше» (`PanelItemBody`), for a reader «Оплати» is closed to.
 *
 * «ЗК-4»: where it stands for a reader is one rule (`panel/requestsHome`), and
 * while a written row is open and nobody has opened it, the section of that
 * place carries the menu's «нове» (`useUnreadRequestCount`) — the row's
 * opening below is what puts it out.
 */

const KIND_LABELS: Record<WorkerRequest['kind'], string> = KIND_TITLES;

type Part = 'all' | 'pay' | 'other' | 'bug';

const PART_LABELS: Record<Part, string> = {
    all: 'Усі',
    pay: 'Оплата',
    other: 'Інше',
    bug: 'Помилки',
};

/** The part a kind is read in: every money ask is «Оплата». */
const partOf = (kind: WorkerRequestKind): Exclude<Part, 'all'> =>
    kind === 'other' || kind === 'bug' ? kind : 'pay';

/** The parts the reader holds, in the order of the pictures. */
function partsOf(kinds: readonly WorkerRequestKind[]): Exclude<Part, 'all'>[] {
    const held = new Set(kinds.map(partOf));
    return (['pay', 'other', 'bug'] as const).filter((part) => held.has(part));
}

const isWrittenRow = (request: WorkerRequest): request is WorkerRequest & { kind: WrittenKind } =>
    isWritten(request.kind);

/** The list is the panel of the part's tab when there are tabs; a reader of one part gets none. */
function PartBody({ tabbed, id, children }: { tabbed: boolean; id: string; children: ReactNode }) {
    return tabbed ? (
        <TabPanel id={id} active={id}>
            {children}
        </TabPanel>
    ) : (
        <>{children}</>
    );
}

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
    const [part, setPart] = useState<Part>('all');
    /** The written row that is open, its draft answers, and what this reader opened. */
    const [openedId, setOpenedId] = useState<number | null>(null);
    const [drafts, setDrafts] = useState<Record<number, string>>({});
    const [seenByMe, setSeenByMe] = useState<ReadonlySet<number>>(() => new Set());

    // One definition with the menu's «нове» count («ЗК-4»): the key, the read
    // and the house 120 s safety net (invariant 24) — and here it is not
    // merely a net: this card opens on EXPORT_SALARY while the dashboard
    // socket below only accepts a subscription that holds VIEW_ALL_LOGS, so a
    // bookkeeper with one right and not the other is pushed nothing at all
    // and would learn of an ask only by reloading the tab.
    const query = useQuery(workerRequestsQuery());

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
            /** A written request's verdict word (D8a), for the toast. */
            verdict?: string;
        }) => directorApi.answerWorkerRequest(vars.id, vars.action, vars.comment),
        onSuccess: (_data, vars) => {
            // Invariant 29: the editor closes and the field clears because the
            // server wrote the verdict, and the list is refetched rather than
            // patched — a 409 «Запит уже закрито» means somebody else answered
            // first, and the list on screen is the thing that was wrong.
            setDecliningId(null);
            setReason('');
            setDrafts((was) =>
                Object.fromEntries(Object.entries(was).filter(([id]) => Number(id) !== vars.id)),
            );
            void queryClient.invalidateQueries({ queryKey: directorKeys.workerRequests() });
            if (vars.verdict) {
                toast.success(
                    `«${vars.title}» — ${vars.verdict}. ${vars.who} побачить відповідь у «Мій профіль › Звернення»`,
                );
                return;
            }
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

    // D8: the author's «Прочитано». A refusal here costs nothing but the
    // word on the author's phone, so it is said and the row stays open.
    const see = useMutation({
        mutationFn: (id: number) => directorApi.seeWorkerRequest(id),
        onSuccess: (_data, id) => {
            setSeenByMe((was) => new Set(was).add(id));
            void queryClient.invalidateQueries({ queryKey: directorKeys.workerRequests() });
        },
        onError: (error: Error) => toast.error(error.message, 6000),
    });

    // D4: the row moves to another part, and out of this list if the reader
    // does not hold that part.
    const handOver = useMutation({
        mutationFn: (vars: { id: number; to: WrittenKind; who: string }) =>
            directorApi.handOverWorkerRequest(vars.id, vars.to),
        onSuccess: (_data, vars) => {
            setOpenedId(null);
            toast.success(`Звернення від ${vars.who} передано: «${KIND_TITLES[vars.to]}»`);
        },
        onError: (error: Error) => toast.error(error.message, 6000),
        onSettled: () => {
            void queryClient.invalidateQueries({ queryKey: directorKeys.workerRequests() });
        },
    });

    const parts = partsOf(query.data?.kinds ?? []);
    // A part the reader lost since (a right taken away) falls back to «Усі».
    const shown: Part = part !== 'all' && !parts.includes(part) ? 'all' : part;
    const inPart = (request: WorkerRequest) => shown === 'all' || partOf(request.kind) === shown;
    const allOpen = query.data?.open ?? [];
    const open = allOpen.filter(inPart);
    const closed = (query.data?.closed ?? []).filter(inPart);
    const tabs: TabItem[] = (['all', ...parts] as const).map((id) => ({
        id: `wr-${id}`,
        label: PART_LABELS[id],
    }));

    const toggle = (request: WorkerRequest) => {
        if (openedId === request.id) {
            setOpenedId(null);
            return;
        }
        setOpenedId(request.id);
        if (!request.seen_at && request.status === 'open' && !see.isPending) {
            see.mutate(request.id);
        }
    };

    const writtenRow = (request: WorkerRequest & { kind: WrittenKind }) => (
        <WrittenRequestRow
            key={request.id}
            request={request}
            opened={openedId === request.id}
            onToggle={() => toggle(request)}
            seenByMe={seenByMe.has(request.id)}
            draft={drafts[request.id] ?? ''}
            onDraft={(text) => setDrafts((was) => ({ ...was, [request.id]: text }))}
            onAnswer={(action) =>
                answer.mutate({
                    id: request.id,
                    action,
                    comment: (drafts[request.id] ?? '').trim(),
                    title: KIND_TITLES[request.kind],
                    who: request.worker_name,
                    verdict:
                        VERDICTS[request.kind][
                            action === 'resolve' ? 'resolved' : 'declined'
                        ].toLowerCase(),
                })
            }
            onHandOver={(to) => handOver.mutate({ id: request.id, to, who: request.worker_name })}
            busy={
                answer.isPending && answer.variables?.id === request.id
                    ? answer.variables.action
                    : handOver.isPending && handOver.variables?.id === request.id
                      ? 'hand'
                      : null
            }
        />
    );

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
                action={
                    allOpen.length > 0 ? <Badge tone="warning">{allOpen.length}</Badge> : undefined
                }
            />

            {parts.length > 1 && (
                <Tabs
                    tabs={tabs}
                    active={`wr-${shown}`}
                    onChange={(id) => setPart(id.replace('wr-', '') as Part)}
                    label="Частини"
                    fill
                    className="mb-3"
                />
            )}

            <PartBody tabbed={parts.length > 1} id={`wr-${shown}`}>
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
                        {open.map((request) =>
                            isWrittenRow(request) ? (
                                writtenRow(request)
                            ) : (
                                <li
                                    key={request.id}
                                    className="flex flex-col gap-2 rounded-lg border border-line bg-surface-raised/40 p-3"
                                >
                                    <div className="flex flex-wrap items-start justify-between gap-2">
                                        <div className="min-w-0">
                                            <p className="font-semibold text-ink">
                                                {request.worker_name}
                                            </p>
                                            <p className="text-sm text-ink-muted">
                                                {askTitle(request)}
                                            </p>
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
                            ),
                        )}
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
                                {closed.map((request) =>
                                    isWrittenRow(request) ? (
                                        writtenRow(request)
                                    ) : (
                                        <li
                                            key={request.id}
                                            className="flex flex-col gap-1 border-b border-line pb-2 text-sm last:border-0 last:pb-0"
                                        >
                                            <div className="flex flex-wrap items-center justify-between gap-2">
                                                <span className="font-semibold text-ink">
                                                    {request.worker_name} — {askTitle(request)}
                                                </span>
                                                <Badge
                                                    tone={STATUS_LOOK[request.status].tone}
                                                    size="sm"
                                                >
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
                                    ),
                                )}
                            </ul>
                        )}
                    </div>
                )}
            </PartBody>
        </Card>
    );
}
