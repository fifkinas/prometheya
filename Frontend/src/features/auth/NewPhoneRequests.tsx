import { useState } from 'react';
import { useMutation, useQueryClient, type QueryKey } from '@tanstack/react-query';

import {
    phoneWhere,
    type PhoneAnswer,
    type PhoneAnswerResult,
    type PhoneRequest,
} from '@/api/phones.schema';
import { Button, useToast } from '@/components/ui';
import { compareWorkers } from '@/lib/roles';

/**
 * «Нові телефони» as the chief and the foreman answer them («СК-30»): «Пристрої»
 * in the panel and the foreman's panel, one component behind two routes, each
 * route's own gate deciding who is on the list. This screen filters nothing.
 *
 * Two steps, as the bot has: «Це він/вона» only opens the choice, because a
 * one-press yes would leave two phones by default, and the design's default is
 * one phone per person. «Замінити телефон» is the primary button so that a phone
 * which slipped in under first use goes at the person's first confirmation.
 *
 * Draws nothing with no requests: the block is a question, and no question is
 * not a state anybody needs to read.
 *
 * The answers carry no post, so `compareWorkers` orders them by surname and id.
 */

function answerLine(name: string, result: PhoneAnswerResult): string {
    if (result.result === 'denied') return `${name}: вхід з нового телефону відхилено`;
    return result.replaced > 0
        ? `${name}: новий телефон підтверджено, старих телефонів забуто: ${result.replaced}`
        : `${name}: новий телефон підтверджено`;
}

interface NewPhoneRequestsProps {
    requests: PhoneRequest[];
    answerFn: (requestId: string, answer: PhoneAnswer) => Promise<PhoneAnswerResult>;
    /** The list this block was read from: an answer changes it, a refusal too. */
    queryKey: QueryKey;
}

export default function NewPhoneRequests({ requests, answerFn, queryKey }: NewPhoneRequestsProps) {
    const toast = useToast();
    const queryClient = useQueryClient();
    const [vouching, setVouching] = useState<string | null>(null);

    const answer = useMutation({
        // Not paused while the browser says it is offline: a press fails now and
        // says so, it does not fire by itself later when nobody is looking.
        networkMode: 'always',
        mutationFn: ({ request, choice }: { request: PhoneRequest; choice: PhoneAnswer }) =>
            answerFn(request.request_id, choice),
        onSuccess: (result, { request }) => {
            setVouching(null);
            toast.success(answerLine(request.worker_name, result), 6000);
        },
        // The row stays until the list says otherwise: a request somebody else
        // answered goes with the refetch, and anything else can be pressed again.
        onError: (e: Error) => toast.error(e.message || "Помилка з'єднання з сервером", 6000),
        onSettled: () => queryClient.invalidateQueries({ queryKey }),
    });

    if (requests.length === 0) return null;

    const ordered = [...requests].sort((a, b) =>
        compareWorkers(
            { id: a.worker_id, full_name: a.worker_name },
            { id: b.worker_id, full_name: b.worker_name },
        ),
    );

    return (
        <ul className="m-0 flex list-none flex-col gap-3 p-0">
            {ordered.map((request) => {
                const pressed = answer.isPending ? answer.variables : null;
                const isThis = pressed?.request.request_id === request.request_id;
                const busy = answer.isPending;
                const press = (choice: PhoneAnswer) => answer.mutate({ request, choice });
                return (
                    <li
                        key={request.request_id}
                        className="flex flex-col gap-3 rounded-md border border-warning/40 bg-warning/10 p-3"
                    >
                        <p className="m-0 min-w-0 text-sm font-semibold break-words text-ink">
                            Нові телефони: {request.worker_name} — {phoneWhere(request)}
                        </p>
                        {vouching === request.request_id ? (
                            <>
                                <p className="m-0 text-sm text-ink-muted">
                                    «Замінити телефон»: старі телефони людини вийдуть з акаунта,
                                    працюватиме лише новий. «Додати другий»: працюватимуть усі.
                                </p>
                                <div className="flex flex-wrap gap-2">
                                    <Button
                                        size="sm"
                                        isLoading={isThis && pressed?.choice === 'replace'}
                                        disabled={busy}
                                        onClick={() => press('replace')}
                                    >
                                        Замінити телефон
                                    </Button>
                                    <Button
                                        size="sm"
                                        variant="outline"
                                        isLoading={isThis && pressed?.choice === 'add'}
                                        disabled={busy}
                                        onClick={() => press('add')}
                                    >
                                        Додати другий
                                    </Button>
                                    <Button
                                        size="sm"
                                        variant="ghost"
                                        disabled={busy}
                                        onClick={() => setVouching(null)}
                                    >
                                        Назад
                                    </Button>
                                </div>
                            </>
                        ) : (
                            <div className="flex flex-wrap gap-2">
                                <Button
                                    size="sm"
                                    disabled={busy}
                                    onClick={() => setVouching(request.request_id)}
                                >
                                    Це він/вона
                                </Button>
                                <Button
                                    size="sm"
                                    variant="outline"
                                    isLoading={isThis && pressed?.choice === 'deny'}
                                    disabled={busy}
                                    onClick={() => press('deny')}
                                >
                                    Відхилити
                                </Button>
                            </div>
                        )}
                    </li>
                );
            })}
        </ul>
    );
}
