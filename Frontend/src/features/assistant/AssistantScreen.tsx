import { useState, type KeyboardEvent } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { MessageSquarePlus, Trash2 } from 'lucide-react';

import {
    assistantApi,
    type AssistantMessage,
    type AssistantPage,
    type AssistantSource,
} from '@/api/assistant.api';
import { assistantKeys } from '@/api/queryKeys';
import {
    Button,
    EmptyState,
    LoadFailed,
    Select,
    Skeleton,
    useConfirm,
    useToast,
} from '@/components/ui';

import AnswerText from './AnswerText';
import { SourcePicker, WEB_HINT } from './ClarifyForm';
import { useClarifyForm } from './useClarifyForm';
import { asksOf, parseAnswer } from './answerBlocks';
import { useHandedQuestion } from './useHandedQuestion';
import { PICK_HINT, useAssistantPick } from './useAssistantPick';

/**
 * «Асистент» («ПМ-1a» D10): the person's conversations on the left with
 * «Нова розмова», the open one in the middle, the composer under it.
 *
 * A question is stored by the server and answered in the background (D9): the
 * open thread is polled while its answer is pending, so a reload or a dropped
 * connection loses nothing. The composer is cleared only when the server took
 * the question (invariant 29); a refusal (the day's limit, a phone in the
 * text, no key) is said under it in the server's words.
 *
 * «ПМ-2b» (P-195.3, P-195.4): the last answer's clarifying questions become
 * the question form (`ClarifyForm`); while «Пошук в інтернеті» is on, the
 * composer and the form carry «Де шукати», and a web answer lists the pages
 * it cites under «Джерела з інтернету».
 *
 * A web answer never sees the thread's panel answers (P-197 D2: the server
 * sends it the thread's web turns only), so with «В інтернеті» picked in a
 * thread that holds panel answers the composer says to write the question in
 * full: a state under the field, not a toast.
 *
 * «ПМ-2e» (P-198 D2): when the person may pick more than one pair, the
 * composer carries «Модель» and «Рівень роздумів» (`useAssistantPick`) and
 * every question, the form's included, is sent with the pick; each answer
 * says under its text the pair it was made with («Opus 5.5 · високий»).
 */

export const NO_KEY = 'Асистента не налаштовано: немає ключа API';
export const UNAVAILABLE = 'Сервіс відповідей недоступний. Спробуйте за хвилину';
export const EMPTY = 'Запитайте, як щось зробити в системі, або про цифри виробництва';
export const WAITING = 'Шукаю відповідь…';
export const COMPOSER_NOTE =
    'Не пишіть імена, телефони та суми оплат: запит обробляє зовнішній сервіс.';
export const WEB_OFF =
    'Пошук в інтернеті не ввімкнено в обліковому записі сервісу. Скажіть тому, хто налаштовує асистента.';
export const WEB_SEES_NO_PANEL =
    'Пошук в інтернеті не бачить відповідей із панелі в цій розмові. Напишіть питання повністю.';

const ANSWER_ERRORS: Record<string, string> = {
    no_key: NO_KEY,
    unavailable: UNAVAILABLE,
    web_off: WEB_OFF,
};

/** Whether the thread holds an answer to a question asked «У панелі» (an old one has no source). */
function holdsPanelAnswers(messages: AssistantMessage[]): boolean {
    return messages.some((message, index) => {
        const asked = index > 0 ? messages[index - 1] : undefined;
        return (
            message.role === 'assistant' &&
            message.status === 'done' &&
            asked?.role === 'user' &&
            asked.source !== 'web'
        );
    });
}

/** Only a page reached over http(s) becomes a link; anything else is not drawn. */
function safePage(page: AssistantPage): { title: string; url: string; host: string } | null {
    try {
        const url = new URL(page.url);
        if (url.protocol !== 'https:' && url.protocol !== 'http:') return null;
        return { title: page.title || url.host, url: url.href, host: url.host };
    } catch {
        return null;
    }
}

function Sources({ pages }: { pages: AssistantPage[] }) {
    const shown = pages.map(safePage).filter((page) => page !== null);
    if (shown.length === 0) return null;
    return (
        <div className="flex flex-col gap-1 border-t border-line pt-3">
            <p className="m-0 text-sm font-semibold text-ink">Джерела з інтернету</p>
            <ul className="m-0 flex list-none flex-col gap-1 p-0 text-sm">
                {shown.map((page) => (
                    <li key={page.url} className="min-w-0">
                        <a
                            href={page.url}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="text-accent underline-offset-2 hover:underline"
                        >
                            {page.title}
                        </a>{' '}
                        <span className="text-ink-muted">{page.host}</span>
                    </li>
                ))}
            </ul>
        </div>
    );
}

interface FormProps {
    source: AssistantSource;
    onSource: (source: AssistantSource) => void;
    searchOn: boolean;
    busy: boolean;
    refusal: string | null;
    onSend: (text: string) => void;
}

/** The last answer with its clarifying questions drawn as the form. */
function ClarifiedAnswer({ text, ...props }: FormProps & { text: string }) {
    const form = useClarifyForm({ asks: asksOf(parseAnswer(text)), ...props });
    return <AnswerText text={text} form={form} />;
}

const POLL_MS = 2000;

const TEXTAREA =
    'field-sizing-content max-h-48 min-h-[52px] w-full resize-none rounded-md border border-line bg-surface-raised/50 px-4 py-3 text-base text-ink outline-none transition-colors focus:border-accent';

function Message({ message, form }: { message: AssistantMessage; form?: FormProps | undefined }) {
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
    const text = message.text ?? '';
    const asks = form ? asksOf(parseAnswer(text)) : [];
    return (
        <div className="flex flex-col gap-3">
            {form && asks.length > 0 ? (
                <ClarifiedAnswer text={text} {...form} />
            ) : (
                <AnswerText text={text} />
            )}
            {message.sources && message.sources.length > 0 && <Sources pages={message.sources} />}
            {message.made_with && <p className="m-0 text-xs text-ink-muted">{message.made_with}</p>}
        </div>
    );
}

export default function AssistantScreen() {
    const queryClient = useQueryClient();
    const confirm = useConfirm();
    const toast = useToast();
    const [threadId, setThreadId] = useState<number | null>(null);
    const [draft, setDraft] = useState('');
    useHandedQuestion(setDraft, 'assistant-question');
    const [refusal, setRefusal] = useState<string | null>(null);
    const [formRefusal, setFormRefusal] = useState<string | null>(null);
    const [picked, setPicked] = useState<AssistantSource>('panel');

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

    const searchOn = status.data?.web_search ?? false;
    const source: AssistantSource = searchOn ? picked : 'panel';
    const choice = useAssistantPick(status.data?.choices);
    // Sent only when offered: with one choice the question is today's request.
    const sentPick = choice.offered ? choice.pick : null;

    const ask = useMutation({
        mutationFn: (question: { text: string; fromForm: boolean }) =>
            sentPick
                ? assistantApi.ask(question.text, threadId, source, sentPick)
                : assistantApi.ask(question.text, threadId, source),
        onMutate: () => {
            setRefusal(null);
            setFormRefusal(null);
        },
        onSuccess: (answer, question) => {
            if (!question.fromForm) setDraft('');
            setThreadId(answer.thread_id);
            void queryClient.invalidateQueries({ queryKey: assistantKeys.threads() });
            void queryClient.invalidateQueries({
                queryKey: assistantKeys.thread(answer.thread_id),
            });
        },
        onError: (error: Error, question) => {
            const said = error.message || 'Сервер не прийняв питання. Спробуйте ще раз.';
            if (question.fromForm) setFormRefusal(said);
            else setRefusal(said);
        },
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
        ask.mutate({ text, fromForm: false });
    };

    const open = (id: number | null) => {
        setThreadId(id);
        setRefusal(null);
        setFormRefusal(null);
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
    const last = messages[messages.length - 1];
    const webSeesNoPanel = source === 'web' && holdsPanelAnswers(messages);
    const form: FormProps = {
        source,
        onSource: setPicked,
        searchOn,
        busy: ask.isPending || waiting,
        refusal: formRefusal,
        onSend: (text) => {
            if (!ask.isPending && !waiting) ask.mutate({ text, fromForm: true });
        },
    };

    return (
        <div className="grid min-h-[60vh] gap-4 md:grid-cols-[16rem_1fr]">
            <aside className="flex flex-col gap-2" aria-label="Розмови">
                <Button variant="secondary" onClick={() => open(null)}>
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
                                onClick={() => open(item.id)}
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
                        <Message
                            key={message.id}
                            message={message}
                            form={
                                message === last && message.role === 'assistant' ? form : undefined
                            }
                        />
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
                    {searchOn && (
                        <SourcePicker
                            value={source}
                            onChange={setPicked}
                            disabled={ask.isPending || waiting}
                        />
                    )}
                    {choice.offered && choice.pick && (
                        <div className="flex flex-wrap items-end gap-3">
                            {choice.models.length > 1 && (
                                <Select
                                    label="Модель"
                                    selectSize="sm"
                                    options={choice.models}
                                    value={choice.pick.model}
                                    onChange={(event) => choice.setModel(event.target.value)}
                                    disabled={ask.isPending || waiting}
                                />
                            )}
                            {choice.levels.length > 1 && (
                                <Select
                                    label="Рівень роздумів"
                                    selectSize="sm"
                                    options={choice.levels}
                                    value={choice.pick.effort}
                                    onChange={(event) => choice.setEffort(event.target.value)}
                                    disabled={ask.isPending || waiting}
                                />
                            )}
                        </div>
                    )}
                    <div className="flex flex-wrap items-center justify-between gap-2">
                        <div id="assistant-note" className="flex flex-col gap-1">
                            <p className="m-0 text-xs text-ink-muted">{COMPOSER_NOTE}</p>
                            {choice.offered && (
                                <p className="m-0 text-xs text-ink-muted">{PICK_HINT}</p>
                            )}
                            {source === 'web' && (
                                <p className="m-0 text-xs text-ink-muted">{WEB_HINT}</p>
                            )}
                            {webSeesNoPanel && (
                                <p className="m-0 text-xs text-ink-muted">{WEB_SEES_NO_PANEL}</p>
                            )}
                        </div>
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
