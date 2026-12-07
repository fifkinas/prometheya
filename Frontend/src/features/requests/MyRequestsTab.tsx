import { useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { ChevronLeft } from 'lucide-react';

import { authApi, myRequestFileUrl } from '@/api/authService';
import type { WorkerRequest, WrittenKind } from '@/api/payments.schema';
import { authKeys } from '@/api/queryKeys';
import { Badge, Button, Skeleton } from '@/components/ui';

import { OwnRequestList } from './OwnRequestList';
import { RequestComposer } from './RequestComposer';
import { RequestFileStrip } from './RequestFileStrip';
import { KIND_TITLES, TOPICS, VERDICTS, isWritten, moment } from './requestWords';

const BACK = 'До моїх звернень';

/** Z-6: one request as its author reads it — the words, then the three steps. */
function OwnRequestDetail({ request, onBack }: { request: WorkerRequest; onBack: () => void }) {
    const verdict =
        request.status !== 'open' && isWritten(request.kind)
            ? VERDICTS[request.kind][request.status === 'resolved' ? 'resolved' : 'declined']
            : null;
    return (
        <div className="flex flex-col gap-4">
            <Button variant="ghost" size="sm" className="self-start" onClick={onBack}>
                <ChevronLeft size={16} aria-hidden="true" />
                {BACK}
            </Button>
            <h3 className="m-0 text-base font-semibold text-ink">{KIND_TITLES[request.kind]}</h3>
            <p className="m-0 text-sm break-words whitespace-pre-line text-ink">
                «{request.message}»
            </p>
            <RequestFileStrip
                files={request.files ?? []}
                urlOf={myRequestFileUrl}
                viewer="inline"
            />
            <ol className="m-0 flex list-none flex-col gap-2 border-l-2 border-line p-0 pl-3">
                <li className="text-sm font-semibold text-ink tnum">
                    Надіслано {moment(request.created_at)}
                </li>
                {request.seen_at && (
                    <li className="text-sm font-semibold text-ink tnum">
                        Прочитано {moment(request.seen_at)}
                    </li>
                )}
                {request.status !== 'open' && (
                    <li className="flex flex-col gap-1">
                        <span className="flex flex-wrap items-center gap-2 text-sm font-semibold text-ink tnum">
                            Відповідь {moment(request.resolved_at)}
                            {verdict && (
                                <Badge
                                    tone={request.status === 'resolved' ? 'success' : 'neutral'}
                                    size="sm"
                                >
                                    {verdict}
                                </Badge>
                            )}
                        </span>
                        {request.resolution_comment && (
                            <p className="m-0 text-sm break-words whitespace-pre-line text-ink">
                                {request.resolution_comment}
                            </p>
                        )}
                    </li>
                )}
            </ol>
        </div>
    );
}

type View = { at: 'list' } | { at: 'write' } | { at: 'read'; id: number };

/**
 * «Мій профіль › Звернення» («ЗК-2», P-180 D2, amendment 1 D2b): the person's
 * own requests and the form, inside the tab — the list gives way to the form
 * and «До моїх звернень» brings it back; never a modal over this modal.
 *
 * The writing is refused by the server on a table session and for a partner
 * account; the refusal arrives as its own sentence under the press.
 */
export function MyRequestsTab({ initialKind = 'bug' }: { initialKind?: WrittenKind }) {
    const queryClient = useQueryClient();
    const [view, setView] = useState<View>({ at: 'list' });
    // The page behind the profile, for a bug's context (D10) — read when the tab draws.
    const [page] = useState(() => window.location.pathname);

    const appeals = useQuery({ queryKey: authKeys.myAppeals(), queryFn: authApi.getMyAppeals });

    const refresh = () => {
        void queryClient.invalidateQueries({ queryKey: authKeys.myAppeals() });
        void queryClient.invalidateQueries({ queryKey: authKeys.myRequests() });
    };

    if (view.at === 'write') {
        return (
            <RequestComposer
                topics={TOPICS}
                initialKind={initialKind}
                readers={appeals.data?.readers}
                onBack={() => setView({ at: 'list' })}
                backLabel={BACK}
                page={page}
                onChanged={refresh}
            />
        );
    }

    const own = (appeals.data?.requests ?? []).filter((r) => isWritten(r.kind));
    const opened = view.at === 'read' ? own.find((r) => r.id === view.id) : undefined;
    if (opened) return <OwnRequestDetail request={opened} onBack={() => setView({ at: 'list' })} />;

    return (
        <div className="flex flex-col gap-4">
            <h3 className="m-0 text-base font-semibold text-ink">Мої звернення</h3>
            {appeals.isPending ? (
                <Skeleton lines={3} className="h-16 w-full" />
            ) : appeals.isError ? (
                <div className="flex flex-col items-start gap-3">
                    <p role="alert" className="m-0 text-sm font-semibold text-danger">
                        {appeals.error.message}
                    </p>
                    <Button variant="secondary" size="sm" onClick={() => void appeals.refetch()}>
                        Спробувати ще раз
                    </Button>
                </div>
            ) : (
                <>
                    {own.length === 0 && (
                        <p className="m-0 text-sm text-ink-muted">
                            Ви ще нічого не надсилали керівництву.
                        </p>
                    )}
                    <Button
                        variant="secondary"
                        size="lg"
                        className="w-full"
                        onClick={() => setView({ at: 'write' })}
                    >
                        Написати керівництву
                    </Button>
                    {own.length > 0 && (
                        <OwnRequestList
                            requests={own}
                            onOpen={(request) => setView({ at: 'read', id: request.id })}
                        />
                    )}
                </>
            )}
        </div>
    );
}
