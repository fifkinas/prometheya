import { useCallback, useEffect, useRef, useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { useQueryClient } from '@tanstack/react-query';
import { KeyRound, Send } from 'lucide-react';

import { authApi } from '@/api/authService';
import { setPromotionPendingHandler, type PromotionPending } from '@/api/client';
import { Button, Input } from '@/components/ui';
import { PROMOTED_SET_IT_HERE } from '@/features/auth/signInWords';
import { TELEGRAM_BOT_URL } from '@/features/auth/telegram';
import {
    MAX_PASSWORD_LENGTH,
    MIN_PASSWORD_LENGTH,
    passwordFormError,
} from '@/features/profile/passwordRules';

import { isUnattendedRoute } from './unattendedRoutes';

/** How often the screen asks whether the bot has written the chat id. */
export const TELEGRAM_POLL_MS = 5000;

type Stage = { kind: 'password' } | { kind: 'telegram' };

const BOT_LINK_CLASS =
    'inline-flex h-14 w-full items-center justify-center gap-2 rounded-lg border border-line bg-surface-hover px-8 text-base font-semibold text-ink transition-[background-color,border-color,color,transform] duration-200 ease-swift hover:border-line-strong active:scale-[0.98]';

/**
 * Finishes a promotion on the phone the person is already signed in on
 * («Х-4», 08.10.2026).
 *
 * A promotion onto a post that signs in with a password and Telegram used to
 * end the session and open an hour in which whoever knew the phone number
 * could set that password. Now the session stays, the server holds it to two
 * routes until the password and the bot are in place, and every other request
 * answers 403 `promotion_pending` — which is what opens this screen, over
 * whatever page was showing. Until both steps are done the person holds none
 * of the new post's rights, so there is nothing behind the screen to return
 * to: the way out is «Вийти».
 *
 * A chat already bound (a reset, or somebody who linked the bot as a worker) is
 * cleared by the password itself («СК-32», F4): a binding made under the worker
 * credential is no second factor for this one. So every path has the same second
 * step, and that chat hears about the password with a «Це не я» that takes it off.
 */
export function PromotionGate() {
    const navigate = useNavigate();
    const location = useLocation();
    const queryClient = useQueryClient();

    const [pending, setPending] = useState<PromotionPending | null>(null);
    const [stage, setStage] = useState<Stage>({ kind: 'password' });
    const stageRef = useRef<Stage>(stage);

    const [code, setCode] = useState('');
    const [next, setNext] = useState('');
    const [repeat, setRepeat] = useState('');
    const [error, setError] = useState<string | null>(null);
    const [saving, setSaving] = useState(false);

    const go = useCallback((target: Stage) => {
        stageRef.current = target;
        setStage(target);
    }, []);

    // Read through a ref for the reason SessionExpiredGate gives: the handler
    // must not be re-registered on every navigation.
    const pathRef = useRef(location.pathname);
    useEffect(() => {
        pathRef.current = location.pathname;
    }, [location.pathname]);

    const handlePending = useCallback(
        (answer: PromotionPending) => {
            if (isUnattendedRoute(pathRef.current)) return;
            const kind = stageRef.current.kind;
            setPending((prev) =>
                prev?.step === answer.step &&
                prev.post === answer.post &&
                prev.reset === answer.reset
                    ? prev
                    : answer,
            );
            if (kind !== answer.step) go({ kind: answer.step });
        },
        [go],
    );

    useEffect(() => {
        setPromotionPendingHandler(handlePending);
        return () => {
            setPromotionPendingHandler(null);
        };
    }, [handlePending]);

    const close = useCallback(() => {
        setPending(null);
        setCode('');
        setNext('');
        setRepeat('');
        setError(null);
        go({ kind: 'password' });
    }, [go]);

    const finish = useCallback(() => {
        close();
        // Refetched, not cleared: the person is the same, and the pages they
        // return to should fill with the new post's rights at once.
        void queryClient.resetQueries();
        void navigate('/');
    }, [close, navigate, queryClient]);

    const signInAgain = useCallback(() => {
        close();
        // Cleared: there is no session now, and the login form must not show
        // a flash of the worker's screens.
        queryClient.clear();
        void navigate('/');
    }, [close, navigate, queryClient]);

    const leave = useCallback(async () => {
        try {
            await authApi.logout();
        } catch {
            // Signed out locally either way; the cookie the server kept dies
            // with its lifetime.
        }
        signInAgain();
    }, [signInAgain]);

    // Step 2: until the bot writes the chat id.
    useEffect(() => {
        if (stage.kind !== 'telegram') return;
        let stopped = false;
        let timer: ReturnType<typeof setTimeout> | undefined;
        const tick = async () => {
            try {
                const state = await authApi.getPromotion();
                if (stopped) return;
                if (state.step === null) {
                    finish();
                    return;
                }
            } catch {
                if (stopped) return;
                // A blink of the network: the next tick asks again.
            }
            timer = setTimeout(() => void tick(), TELEGRAM_POLL_MS);
        };
        timer = setTimeout(() => void tick(), TELEGRAM_POLL_MS);
        return () => {
            stopped = true;
            clearTimeout(timer);
        };
    }, [stage.kind, finish]);

    if (!pending) return null;

    const submit = async () => {
        // The card shows it as «123 456», and that is how it gets typed.
        const digits = code.replaceAll(' ', '');
        if (!digits) {
            setError('Введіть код від керівника: його читає керівник зміни або директор');
            return;
        }
        const wrong = passwordFormError(next, repeat, '', 'старого');
        if (wrong) {
            setError(wrong);
            return;
        }
        setError(null);
        setSaving(true);
        try {
            const answer = await authApi.setPromotionPassword(next, digits);
            setCode('');
            setNext('');
            setRepeat('');
            if (answer.step === 'telegram') {
                go({ kind: 'telegram' });
            } else if (answer.step === null) {
                finish();
            }
        } catch (err) {
            setError(
                err instanceof Error && err.message ? err.message : 'Не вдалося зберегти пароль',
            );
        } finally {
            setSaving(false);
        }
    };

    const heading = pending.reset
        ? 'Пароль скинуто'
        : pending.post
          ? `Вас підвищено до «${pending.post}»`
          : 'Вас підвищено';

    const stepLine =
        stage.kind === 'password' ? 'Крок 1 з 2 - пароль' : 'Крок 2 з 2 - Telegram-бот';

    return (
        <div
            role="alertdialog"
            aria-modal="true"
            aria-labelledby="promotion-gate-title"
            className="fixed inset-0 z-[1000001] flex items-center justify-center overflow-y-auto bg-[var(--p-overlay)] px-4 py-8"
        >
            <div className="flex w-full max-w-md flex-col gap-4 rounded-lg border border-line bg-surface px-6 py-7">
                <span className="inline-flex items-center gap-2 text-lg font-semibold tracking-tight text-ink">
                    {stage.kind === 'password' ? (
                        <KeyRound size={20} aria-hidden="true" />
                    ) : (
                        <Send size={20} aria-hidden="true" />
                    )}
                    <span id="promotion-gate-title">{heading}</span>
                </span>
                <p className="text-xs font-semibold uppercase tracking-wide text-ink-muted">
                    {stepLine}
                </p>

                {stage.kind === 'password' && (
                    <form
                        className="flex flex-col gap-4"
                        onSubmit={(e) => {
                            e.preventDefault();
                            void submit();
                        }}
                    >
                        {/* «СК-54» (P-187.4, D20): the keeper's code is asked
                            here too, and the sentence names who reads it. */}
                        <p className="text-sm leading-relaxed text-ink-muted">
                            {pending.reset
                                ? 'Пароль скинуто. Придумайте новий тут. Код вам прочитає керівник зміни або директор.'
                                : PROMOTED_SET_IT_HERE}
                        </p>
                        <Input
                            label="Код від керівника"
                            inputMode="numeric"
                            autoComplete="one-time-code"
                            maxLength={7}
                            hint="Шість цифр. Їх читає керівник зміни або директор, коли відкриває вам вікно для пароля."
                            value={code}
                            onChange={(e) => setCode(e.target.value)}
                        />
                        <Input
                            label="Новий пароль"
                            type="password"
                            autoComplete="new-password"
                            hint={`Щонайменше ${MIN_PASSWORD_LENGTH} символів. Нікому не називайте його.`}
                            value={next}
                            maxLength={MAX_PASSWORD_LENGTH}
                            onChange={(e) => setNext(e.target.value)}
                        />
                        <Input
                            label="Новий пароль ще раз"
                            type="password"
                            autoComplete="new-password"
                            value={repeat}
                            maxLength={MAX_PASSWORD_LENGTH}
                            onChange={(e) => setRepeat(e.target.value)}
                        />
                        {error && (
                            <p role="alert" className="text-sm font-semibold text-danger">
                                {error}
                            </p>
                        )}
                        <Button
                            type="submit"
                            isLoading={saving}
                            disabled={!code || !next || !repeat}
                        >
                            Зберегти пароль
                        </Button>
                    </form>
                )}

                {stage.kind === 'telegram' && (
                    <>
                        <p className="text-sm leading-relaxed text-ink-muted">
                            Відкрийте бота й надішліть /start. Він запитає ваш табельний номер і
                            щойно придуманий пароль. Ця сторінка відкриється сама, щойно бот
                            підтвердить прив&apos;язку.
                        </p>
                        <a
                            href={TELEGRAM_BOT_URL}
                            target="_blank"
                            rel="noopener noreferrer"
                            className={BOT_LINK_CLASS}
                        >
                            <Send size={16} aria-hidden="true" />
                            Відкрити Telegram-бота
                        </a>
                        <p role="status" className="text-sm text-ink-muted">
                            Чекаємо, поки бот підтвердить прив&apos;язку.
                        </p>
                    </>
                )}

                <Button variant="ghost" onClick={() => void leave()}>
                    Вийти
                </Button>
            </div>
        </div>
    );
}
