import { useState, type KeyboardEvent } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { MessageSquarePlus, Trash2 } from 'lucide-react';

import { assistantApi, type AssistantMessage } from '@/api/assistant.api';
import { assistantKeys } from '@/api/queryKeys';
import { Button, EmptyState, LoadFailed, Skeleton, useConfirm, useToast } from '@/components/ui';

import AnswerText from './AnswerText';

/**
 * «Асистент» («ПМ-1a» D10): the person's conversations on the left with
 * «Нова розмова», the open one in the middle, the composer under it.
 *
 * A question is stored by the server and answered in the background (D9): the
 * open thread is polled while its answer is pending, so a reload or a dropped
 * connection loses nothing. The composer is cleared only when the server took
 * the question (invariant 29); a refusal — the day's limit, a phone in the
 * text, no key — is said under it in the server's words.
 */

export const NO_KEY = 'Асистента не налаштовано: немає ключа API';
export const UNAVAILABLE = 'Сервіс відповідей недоступний — спробуйте за хвилину';
export const EMPTY = 'Запитайте, як щось зробити в системі, або про цифри виробництва';
export const WAITING = 'Шукаю відповідь…';
export const COMPOSER_NOTE =
    'Не пишіть імена, телефони та суми оплат — запит обробляє зовнішній сервіс.';

const ANSWER_ERRORS: Record<string, string> = { no_key: NO_KEY, unavailable: UNAVAILABLE };

const POLL_MS = 2000;

const TEXTAREA =
    'field-sizing-content max-h-48 min-h-[52px] w-full resize-none rounded-md border border-line bg-surface-raised/50 px-4 py-3 text-base text-ink outline-none transition-colors focus:border-accent';

function Message({ message }: { message: AssistantMessage }) {
    if (message.role === 'user') {
        return (
            <div className="ml-auto max-w-[85%] whitespace-pre-wrap rounded-lg bg-surface-raised px-4 py-3 text-base text-ink">
                {message.text}
            </div>
        );
    }
    if (message.status === 'pending') {
        return (
            <p role="status" className="m-0 text-sm text-ink-muted">
                {message.reading || WAITING}
            </p>
        );
    }
    if (message.status === 'failed') {
        return (
            <p role="alert" className="m-0 text-sm text-danger">
                {ANSWER_ERRORS[message.error_code ?? ''] ?? UNAVAILABLE}
            </p>
        );
    }
    return <AnswerText text={message.text ?? ''} />;
}

export default function AssistantScreen() {
    const queryClient = useQueryClient();
    const confirm = useConfirm();
    const toast = useToast();
    const [threadId, setThreadId] = useState<number | null>(null);
    const [draft, setDraft] = useState('');
    const [refusal, setRefusal] = useState<string | null>(null);

    const status = useQuery({ queryKey: assistantKeys.status(), queryFn: assistantApi.status });
    const threads = useQuery({
        queryKey: assistantKeys.threads(),
        queryFn: assistantApi.threads,
        refetchInterval: (query) =>
            query.state.data?.some((thread) => thread.pending) ? POLL_MS : false,
    });
    const thread = useQuery({
        queryKey: assistantKeys.thread(threadId ?? 0),
        queryFn: () => assistantApi.thread(threadId ?? 0),
        enabled: threadId !== null,
        refetchInterval: (query) =>
            query.state.data?.messages.some((message) => message.status === 'pending')
                ? POLL_MS
                : false,
    });

    const waiting =
        threadId !== null &&
        (thread.data?.messages.some((message) => message.status === 'pending') ?? false);

    const ask = useMutation({
        mutationFn: (text: string) => assistantApi.ask(text, threadId),
        onMutate: () => setRefusal(null),
        onSuccess: (answer) => {
            setDraft('');
            setThreadId(answer.thread_id);
            void queryClient.invalidateQueries({ queryKey: assistantKeys.threads() });
            void queryClient.invalidateQueries({
                queryKey: assistantKeys.thread(answer.thread_id),
            });
        },
        onError: (error: Error) =>
            setRefusal(error.message || 'Сервер не прийняв питання. Спробуйте ще раз.'),
    });

    const hide = useMutation({
        mutationFn: (id: number) => assistantApi.hide(id),
        onSuccess: (_answer, id) => {
            if (id === threadId) setThreadId(null);
            void queryClient.invalidateQueries({ queryKey: assistantKeys.threads() });
            toast.success('Розмову видалено');
        },
        onError: (error: Error) => toast.error(error.message || 'Розмову не видалено.'),
    });

    const send = () => {
        const text = draft.trim();
        if (!text || ask.isPending || waiting) return;
        ask.mutate(text);
    };

    const onKey = (event: KeyboardEvent<HTMLTextAreaElement>) => {
        if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
            event.preventDefault();
            send();
        }
    };

    const remove = async (id: number, title: string) => {
        const ok = await confirm({
            title: `Видалити розмову «${title}»?`,
            message: 'Вона зникне зі списку, і повернути її не вийде.',
            confirmLabel: 'Видалити розмову',
            danger: true,
        });
        if (ok) hide.mutate(id);
    };

    if (status.data && !status.data.configured) {
        return (
            <div className="rounded-lg border border-warning/30 bg-warning/10 px-4 py-3 text-sm text-ink">
                <p className="m-0 font-semibold">{NO_KEY}</p>
                <p className="m-0 mt-1">
                    Ключ записують у файл на сервері заводу (див. документацію розробника); після
                    цього розділ запрацює для всіх, кому дано право «Питає асистента панелі».
                </p>
            </div>
        );
    }

    const messages = threadId !== null ? (thread.data?.messages ?? []) : [];

    return (
        <div className="grid min-h-[60vh] gap-4 md:grid-cols-[16rem_1fr]">
            <aside className="flex flex-col gap-2" aria-label="Розмови">
                <Button
                    variant="secondary"
                    onClick={() => {
                        setThreadId(null);
                        setRefusal(null);
                    }}
                >
                    <MessageSquarePlus size={16} aria-hidden="true" /> Нова розмова
                </Button>
                {threads.isLoading && <Skeleton lines={4} />}
                {threads.isError && (
                    <LoadFailed
                        text="Не вдалося прочитати розмови."
                        onRetry={() => void threads.refetch()}
                    />
                )}
                <ul className="m-0 flex list-none flex-col gap-1 p-0">
                    {threads.data?.map((item) => (
                        <li key={item.id} className="group flex items-center gap-1">
                            <button
                                type="button"
                                onClick={() => {
                                    setThreadId(item.id);
                                    setRefusal(null);
                                }}
                                aria-current={item.id === threadId ? 'true' : undefined}
                                className={`min-w-0 flex-1 truncate rounded-md px-3 py-2 text-left text-sm ${
                                    item.id === threadId
                                        ? 'bg-surface-raised font-semibold text-ink'
                                        : 'text-ink-muted hover:bg-surface-raised'
                                }`}
                            >
                                {item.title}
                            </button>
                            <button
                                type="button"
                                aria-label={`Видалити розмову «${item.title}»`}
                                onClick={() => void remove(item.id, item.title)}
                                className="rounded-md p-2 text-ink-muted hover:text-danger"
                            >
                                <Trash2 size={14} aria-hidden="true" />
                            </button>
                        </li>
                    ))}
                </ul>
            </aside>

            <section className="flex min-w-0 flex-col gap-4" aria-label="Розмова">
                <div className="flex flex-1 flex-col gap-4">
                    {threadId !== null && thread.isLoading && <Skeleton lines={3} />}
                    {threadId !== null && thread.isError && (
                        <LoadFailed
                            text="Не вдалося прочитати розмову."
                            onRetry={() => void thread.refetch()}
                        />
                    )}
                    {messages.length === 0 && !thread.isLoading && <EmptyState title={EMPTY} />}
                    {messages.map((message) => (
                        <Message key={message.id} message={message} />
                    ))}
                </div>

                <form
                    className="flex flex-col gap-2"
                    onSubmit={(event) => {
                        event.preventDefault();
                        send();
                    }}
                >
                    <label htmlFor="assistant-question" className="sr-only">
                        Питання асистенту
                    </label>
                    <textarea
                        id="assistant-question"
                        value={draft}
                        onChange={(event) => setDraft(event.target.value)}
                        onKeyDown={onKey}
                        maxLength={2000}
                        rows={2}
                        className={TEXTAREA}
                        aria-describedby="assistant-note"
                    />
                    <div className="flex flex-wrap items-center justify-between gap-2">
                        <p id="assistant-note" className="m-0 text-xs text-ink-muted">
                            {COMPOSER_NOTE}
                        </p>
                        <Button type="submit" disabled={!draft.trim() || ask.isPending || waiting}>
                            Запитати
                        </Button>
                    </div>
                    {refusal && (
                        <p role="alert" className="m-0 text-sm text-danger">
                            {refusal}
                        </p>
                    )}
                </form>
            </section>
        </div>
    );
}
