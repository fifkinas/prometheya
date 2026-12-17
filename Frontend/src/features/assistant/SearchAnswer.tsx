import { useQuery } from '@tanstack/react-query';

import { assistantApi } from '@/api/assistant.api';
import { assistantKeys } from '@/api/queryKeys';
import { Button, LoadFailed } from '@/components/ui';

import AnswerText from './AnswerText';
import { costLine } from './presets';

/**
 * The assistant's answer inside «Пошук по панелі» («ПМ-3» A7, plan P-214).
 *
 * The search window asked with «Повсякденні задачі» and got a conversation;
 * this draws its answer as «Асистент» draws it: the safe text with its
 * «Відкрити: …» buttons, then the cost line, then «Продовжити в «Асистенті»».
 * The conversation is the server's, so closing the window loses nothing: it
 * waits in the list of conversations.
 */

export const WAITING = 'Шукаю відповідь…';
export const CONTINUE = 'Продовжити в «Асистенті»';
const POLL_MS = 2000;

const FAILED: Record<string, string> = {
    no_key: 'Асистента не налаштовано: немає ключа API',
    web_off: 'Пошук в інтернеті не ввімкнено в обліковому записі сервісу.',
};
const UNAVAILABLE = 'Сервіс відповідей недоступний. Спробуйте за хвилину';

interface SearchAnswerProps {
    threadId: number;
    /** Opens the conversation in «Асистент». */
    onContinue: (threadId: number) => void;
    /** A «Відкрити: …» button was pressed: the window gives way to the screen. */
    onLeave: () => void;
}

export default function SearchAnswer({ threadId, onContinue, onLeave }: SearchAnswerProps) {
    const thread = useQuery({
        queryKey: assistantKeys.thread(threadId),
        queryFn: () => assistantApi.thread(threadId),
        refetchInterval: (query) =>
            query.state.data?.messages.some((message) => message.status === 'pending')
                ? POLL_MS
                : false,
    });

    const answers = thread.data?.messages.filter((message) => message.role === 'assistant');
    const answer = answers?.[answers.length - 1];
    const spent = answer ? costLine(answer) : null;

    return (
        <section
            className="mt-4 flex flex-col gap-3 border-t border-line pt-4"
            aria-label="Асистент"
        >
            <h3 className="overline m-0">Асистент</h3>
            {thread.isError && (
                <LoadFailed
                    text="Не вдалося прочитати відповідь."
                    onRetry={() => void thread.refetch()}
                />
            )}
            {(thread.isLoading || answer?.status === 'pending') && (
                <p role="status" className="m-0 text-sm text-ink-muted">
                    {answer?.reading || WAITING}
                </p>
            )}
            {answer?.status === 'failed' && (
                <p role="alert" className="m-0 text-sm text-danger">
                    {FAILED[answer.error_code ?? ''] ?? UNAVAILABLE}
                </p>
            )}
            {answer?.status === 'done' && (
                // A «Відкрити: …» button is a link: the window closes as it is followed.
                <div
                    onClickCapture={(event) => {
                        if ((event.target as HTMLElement).closest('a')) onLeave();
                    }}
                >
                    <AnswerText text={answer.text ?? ''} />
                </div>
            )}
            {answer?.status === 'done' && spent && (
                <p className="m-0 text-xs text-ink-muted">{spent}</p>
            )}
            {answer && answer.status !== 'pending' && (
                <div>
                    <Button variant="secondary" onClick={() => onContinue(threadId)}>
                        {CONTINUE}
                    </Button>
                </div>
            )}
        </section>
    );
}
