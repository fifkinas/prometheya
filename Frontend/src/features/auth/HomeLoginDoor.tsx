import { useCallback, useEffect, useRef, useState } from 'react';
import type { SyntheticEvent } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { ArrowLeft, House, Send } from 'lucide-react';

import { NetworkError } from '@/api/client';
import { homeApi } from '@/api/home.api';
import { dropHomeReads } from '@/api/homeCache';
import { homeKeys } from '@/api/queryKeys';
import { Button, Card, Input } from '@/components/ui';
import { formatKyivMoment } from '@/features/workplace/kyivTime';

/** How often the wait screen asks whether the chat has pressed. */
export const HOME_POLL_MS = 2000;

interface HomeLoginDoorProps {
    /** The number or email already typed on the first screen; kept on every refusal. */
    contact: string;
    /** Back to the screen that offered this door. */
    onBack: () => void;
    /**
     * A sentence the form opens with: the server's word about a home session
     * that has just ended (day 90 reads the A1 sentence about ninety days).
     */
    notice?: string | null;
    /** The poll's pace; tests shorten it. */
    pollMs?: number;
}

/** The poll in flight: its token and the moment the server took the password. */
interface Pending {
    token: string;
    sentAt: string;
}

/**
 * «Увійти з дому за паролем» («СК-45», D6): the number, the home password, then a
 * wait for the press in Telegram.
 *
 * One pending login per browser. The server binds each poll to this browser's
 * nonce cookie, one cookie per browser, so a second submit while one waits would
 * make the first poll clear the second login's nonce (the review of 16.11.2026,
 * PROBE-3). The form is gone while a login waits, and «Скасувати» drops the old
 * token before the form comes back: a poll token is never reused across two
 * submits.
 *
 * Every outcome reads in the server's words — «Невірний номер або пароль», the
 * 429, the 503, the press refused, the five minutes gone — with the password
 * cleared and the number kept, so the next try is one field.
 */
export function HomeLoginDoor({
    contact,
    onBack,
    notice = null,
    pollMs = HOME_POLL_MS,
}: HomeLoginDoorProps) {
    const queryClient = useQueryClient();
    const [password, setPassword] = useState('');
    const [error, setError] = useState<string | null>(null);
    const [submitting, setSubmitting] = useState(false);
    const [pending, setPending] = useState<Pending | null>(null);
    // The token the live poll loop belongs to; a loop whose token is no longer
    // here stops on its next tick, so «Скасувати» never races an old answer.
    const live = useRef<string | null>(null);

    const backToForm = useCallback((sentence: string | null) => {
        live.current = null;
        setPending(null);
        setPassword('');
        setError(sentence);
    }, []);

    useEffect(() => {
        if (!pending) return;
        const { token } = pending;
        live.current = token;
        let timer: ReturnType<typeof setTimeout> | undefined;

        const tick = async () => {
            if (live.current !== token) return;
            try {
                const answer = await homeApi.loginStatus(token);
                if (live.current !== token) return;
                if (answer.status === 'pending') {
                    timer = setTimeout(() => void tick(), pollMs);
                    return;
                }
                if (answer.status === 'success') {
                    live.current = null;
                    // A new cookie may be a new person: nothing read under the
                    // old one is drawn for them, even for a moment.
                    dropHomeReads(queryClient);
                    // The cabinet's own question, asked again: the cookie is set.
                    await queryClient.invalidateQueries({ queryKey: homeKeys.session() });
                    return;
                }
                backToForm(answer.detail ?? null);
            } catch (e) {
                if (live.current !== token) return;
                // A dropped connection is not an answer: ask again. A refusal
                // (429, 503) is, and it is said in the server's words.
                if (e instanceof NetworkError) {
                    timer = setTimeout(() => void tick(), pollMs);
                    return;
                }
                backToForm(e instanceof Error ? e.message : null);
            }
        };

        timer = setTimeout(() => void tick(), pollMs);
        return () => {
            if (timer) clearTimeout(timer);
        };
    }, [pending, queryClient, backToForm, pollMs]);

    // Leaving the screen ends the loop too.
    useEffect(
        () => () => {
            live.current = null;
        },
        [],
    );

    const submit = async (e: SyntheticEvent) => {
        e.preventDefault();
        if (submitting || pending) return;
        setSubmitting(true);
        setError(null);
        try {
            const token = await homeApi.login(contact, password);
            setPassword('');
            setPending({ token, sentAt: new Date().toISOString() });
        } catch (err) {
            setPassword('');
            setError(err instanceof Error ? err.message : "Помилка з'єднання з сервером");
        } finally {
            setSubmitting(false);
        }
    };

    if (pending) {
        return (
            <Card padding="lg">
                <div className="mb-4 flex justify-center text-ink-muted">
                    <Send size={36} aria-hidden="true" />
                </div>
                <h1 className="mb-3 text-center text-2xl font-semibold tracking-tight text-ink">
                    Підтвердьте вхід у Telegram
                </h1>
                <p
                    role="status"
                    className="mb-6 text-center text-base leading-relaxed text-ink-muted"
                >
                    {`Запит надіслано о ${formatKyivMoment(pending.sentAt)}. Натисніть «Так, це я» в чаті з ботом — кабінет відкриється тут сам. Запит діє 5 хвилин.`}
                </p>
                <Button variant="ghost" className="w-full" onClick={() => backToForm(null)}>
                    <ArrowLeft size={16} aria-hidden="true" />
                    Скасувати
                </Button>
            </Card>
        );
    }

    return (
        <Card padding="lg">
            <div className="mb-4 flex justify-center text-ink-muted">
                <House size={32} aria-hidden="true" />
            </div>
            <h1 className="mb-2 text-center text-2xl font-semibold tracking-tight text-ink">
                Вхід з дому
            </h1>
            <p className="mb-6 text-center text-sm leading-relaxed text-ink-subtle">
                Лише перегляд: виплати, виробіток і профіль. Пароль задають на заводі в «Мій
                профіль» → «Вхід з дому».
            </p>

            {notice && !error && (
                <p
                    role="status"
                    className="mb-5 rounded-md border border-line bg-surface-raised p-3 text-sm font-semibold text-ink"
                >
                    {notice}
                </p>
            )}

            <form onSubmit={(e) => void submit(e)} className="flex flex-col gap-5">
                <div className="flex flex-col gap-1">
                    <span className="text-sm font-semibold text-ink">Номер або пошта</span>
                    <span className="text-base font-semibold tnum text-ink">{contact}</span>
                </div>
                <Input
                    label="Пароль для входу з дому"
                    type="password"
                    autoComplete="current-password"
                    inputSize="lg"
                    maxLength={200}
                    required
                    disabled={submitting}
                    value={password}
                    onChange={(ev) => setPassword(ev.target.value)}
                    error={error ?? undefined}
                />
                <Button type="submit" size="xl" isLoading={submitting} disabled={!password}>
                    Надіслати запит у Telegram
                </Button>
                <Button type="button" variant="ghost" onClick={onBack} disabled={submitting}>
                    <ArrowLeft size={16} aria-hidden="true" />
                    Назад
                </Button>
            </form>
        </Card>
    );
}
