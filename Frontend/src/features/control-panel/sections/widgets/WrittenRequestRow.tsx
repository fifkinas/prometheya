import { Check, X } from 'lucide-react';

import { officeRequestFileUrl } from '@/api/director.api';
import type { WorkerRequest, WrittenKind } from '@/api/payments.schema';
import { Badge, Button } from '@/components/ui';
import { RequestFileStrip } from '@/features/requests/RequestFileStrip';
import {
    ANSWER_PRESSES,
    CONTEXT_LABELS,
    HAND_PRESSES,
    KIND_TITLES,
    NO_ANSWER_TEXT,
    TOPICS,
    contextValue,
    filesCount,
    handedLine,
    moment,
    shortName,
} from '@/features/requests/requestWords';

/** The row's badge (the pictures' K-1): unread, read, answered. */
function stateBadge(request: WorkerRequest) {
    if (request.status !== 'open') {
        return (
            <Badge tone="success" size="sm">
                відповіли
            </Badge>
        );
    }
    return request.seen_at ? (
        <Badge tone="info" size="sm">
            прочитано
        </Badge>
    ) : (
        <Badge tone="neutral" size="sm">
            нове
        </Badge>
    );
}

function filesLine(request: WorkerRequest): string {
    const files = request.files ?? [];
    if (files.length === 0) return '';
    return filesCount(
        files.filter((f) => f.kind === 'photo').length,
        files.filter((f) => f.kind === 'video').length,
    );
}

/** «Що надіслала програма» — the bug's own description of where it was written (D10). */
function ContextBlock({ context }: { context: Record<string, unknown> }) {
    const rows = Object.entries(context).filter(([key]) => key in CONTEXT_LABELS);
    if (rows.length === 0) return null;
    return (
        <div className="flex flex-col gap-2">
            <span className="text-sm font-semibold text-ink">Що надіслала програма</span>
            <dl className="m-0 grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-sm">
                {rows.map(([key, value]) => (
                    <div key={key} className="contents">
                        <dt className="text-ink-muted">{CONTEXT_LABELS[key]}:</dt>
                        <dd className="m-0 break-words text-ink">{contextValue(value)}</dd>
                    </div>
                ))}
            </dl>
        </div>
    );
}

export interface WrittenRequestRowProps {
    request: WorkerRequest & { kind: WrittenKind };
    opened: boolean;
    onToggle: () => void;
    /** This reader's own press opened it in this sitting — «Ви відкрили». */
    seenByMe: boolean;
    draft: string;
    onDraft: (text: string) => void;
    onAnswer: (action: 'resolve' | 'decline') => void;
    onHandOver: (to: WrittenKind) => void;
    /** Which press is waiting on the server, to show it as loading. */
    busy: 'resolve' | 'decline' | 'hand' | null;
}

/**
 * One request written in «Мій профіль › Звернення», as the office reads it
 * («ЗК-3», P-180 D8, D11): a line that opens, the words, the files, the
 * bug's context, the answer that closes it only with words (D8a), and the
 * hand-over to another part (D4). The open press is what marks it «Прочитано».
 */
export function WrittenRequestRow({
    request,
    opened,
    onToggle,
    seenByMe,
    draft,
    onDraft,
    onAnswer,
    onHandOver,
    busy,
}: WrittenRequestRowProps) {
    const files = filesLine(request);
    const handed = handedLine(request);
    const isOpen = request.status === 'open';
    const presses = ANSWER_PRESSES[request.kind];
    const empty = draft.trim() === '';
    const elsewhere = TOPICS.filter((topic) => topic !== request.kind);

    return (
        <li className="rounded-lg border border-line bg-surface-raised/40">
            <button
                type="button"
                aria-expanded={opened}
                onClick={onToggle}
                className="flex min-h-[44px] w-full flex-wrap items-start gap-x-3 gap-y-1 rounded-lg p-3 text-left hover:bg-surface-hover/40 focus-visible:outline-2 focus-visible:outline-accent"
            >
                <span className="flex min-w-0 flex-col">
                    <span className="font-semibold text-ink">{request.worker_name}</span>
                    {request.worker_post && (
                        <span className="text-xs text-ink-muted">{request.worker_post}</span>
                    )}
                </span>
                <span className="text-sm font-semibold text-ink">{KIND_TITLES[request.kind]}</span>
                {request.message && (
                    <span className="line-clamp-1 min-w-0 flex-1 basis-40 text-sm break-words text-ink-muted">
                        {request.message}
                    </span>
                )}
                {files && <span className="text-xs text-ink-muted">{files}</span>}
                <span className="text-xs text-ink-subtle tnum">{moment(request.created_at)}</span>
                {stateBadge(request)}
            </button>

            {opened && (
                <div className="flex flex-col gap-4 border-t border-line p-3 md:flex-row md:items-start">
                    <div className="flex min-w-0 flex-1 flex-col gap-4">
                        {handed && <p className="m-0 text-sm font-semibold text-ink">{handed}</p>}
                        {request.message && (
                            <p className="m-0 text-sm break-words whitespace-pre-line text-ink">
                                «{request.message}»
                            </p>
                        )}
                        {request.seen_at && (
                            <p className="m-0 text-sm text-ink-muted">
                                {seenByMe || !request.seen_by_name
                                    ? `Ви відкрили звернення ${moment(request.seen_at)}`
                                    : `Відкрито ${moment(request.seen_at)}, ${shortName(request.seen_by_name)}`}{' '}
                                — працівник бачить «Прочитано».
                            </p>
                        )}
                        <RequestFileStrip
                            files={request.files ?? []}
                            urlOf={officeRequestFileUrl}
                            viewer="modal"
                        />
                        {request.kind === 'bug' && request.context && (
                            <ContextBlock context={request.context} />
                        )}

                        {isOpen ? (
                            <div className="flex flex-col gap-2">
                                <label className="flex flex-col gap-1">
                                    <span className="text-sm font-semibold text-ink">
                                        Відповідь працівнику
                                    </span>
                                    <textarea
                                        className="h-[96px] w-full resize-none rounded-md border border-line bg-surface p-3 text-sm text-ink outline-none focus:border-accent"
                                        placeholder="Працівник побачить це дослівно"
                                        maxLength={500}
                                        value={draft}
                                        onChange={(e) => onDraft(e.target.value)}
                                    />
                                </label>
                                <div className="flex flex-wrap gap-2">
                                    <Button
                                        variant="success"
                                        size="sm"
                                        disabled={empty || busy !== null}
                                        isLoading={busy === 'resolve'}
                                        onClick={() => onAnswer('resolve')}
                                    >
                                        <Check size={16} aria-hidden="true" />
                                        {presses.resolve}
                                    </Button>
                                    <Button
                                        variant="danger"
                                        size="sm"
                                        disabled={empty || busy !== null}
                                        isLoading={busy === 'decline'}
                                        onClick={() => onAnswer('decline')}
                                    >
                                        <X size={16} aria-hidden="true" />
                                        {presses.decline}
                                    </Button>
                                </div>
                                {empty && (
                                    <p className="m-0 text-xs text-ink-muted">{NO_ANSWER_TEXT}</p>
                                )}
                            </div>
                        ) : (
                            request.resolution_comment && (
                                <div className="flex flex-col gap-1">
                                    <span className="text-sm font-semibold text-ink">
                                        Відповідь працівнику
                                    </span>
                                    <p className="m-0 text-sm break-words whitespace-pre-line text-ink">
                                        {request.resolution_comment}
                                    </p>
                                    <span className="text-xs text-ink-subtle tnum">
                                        {request.resolved_by_name}
                                        {request.resolved_at && `, ${moment(request.resolved_at)}`}
                                    </span>
                                </div>
                            )
                        )}
                    </div>

                    {isOpen && (
                        <div className="flex flex-col gap-2 md:w-56 md:shrink-0">
                            {elsewhere.map((to) => (
                                <Button
                                    key={to}
                                    variant="outline"
                                    size="sm"
                                    className="whitespace-normal"
                                    disabled={busy !== null}
                                    onClick={() => onHandOver(to)}
                                >
                                    {HAND_PRESSES[to]}
                                </Button>
                            ))}
                        </div>
                    )}
                </div>
            )}
        </li>
    );
}
