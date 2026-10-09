import { useCallback, useEffect, useRef, useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { useQueryClient } from '@tanstack/react-query';
import { KeyRound, Send } from 'lucide-react';

import { authApi } from '@/api/authService';
import {
    ApiError,
    expectSessionDeath,
    setPromotionPendingHandler,
    type PromotionPending,
} from '@/api/client';
import { foremanApi } from '@/api/foreman.api';
import { Button, Input } from '@/components/ui';
import { TELEGRAM_BOT_URL } from '@/features/auth/telegram';
import {
    MAX_PASSWORD_LENGTH,
    MIN_PASSWORD_LENGTH,
    passwordFormError,
} from '@/features/profile/passwordRules';

import { isUnattendedRoute } from './unattendedRoutes';

/** How often the screen asks whether the bot has written the chat id. */
export const TELEGRAM_POLL_MS = 5000;

/** How often it asks whether the button in the chat was pressed — the password door's rhythm. */
export const CONFIRM_POLL_MS = 2000;

const CONFIRM_EXPIRED =
    'Час на підтвердження минув. Пароль збережено — увійдіть з ним, і бот попросить підтвердити вхід ще раз.';
/**
 * «Х-4b» (09.10.2026): «Це не я» under a password chosen here takes that
 * password off — whoever stood at the tablet may not have been the owner — so
 * the way back is the tablet again, where the owner's chat opens the door.
 */
export const CONFIRM_DENIED =
    'Вхід відхилено в Telegram — пароль знято, придумайте його заново біля планшета.';

type Stage =
    | { kind: 'password' }
    | { kind: 'telegram' }
    | { kind: 'confirm'; pollToken: string }
    | { kind: 'ended'; sentence: string; action: string };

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
 * With a chat already bound (a reset, or somebody who linked the bot as a
 * worker) the password ends every cookie, this one included, and the chat's
 * «Підтвердити вхід» button mints the next one; the screen polls for it the
 * way the password door does.
 */
export function PromotionGate() {
    const navigate = useNavigate();
    const location = useLocation();
    const queryClient = useQueryClient();

    const [pending, setPending] = useState<PromotionPending | null>(null);
    const [stage, setStage] = useState<Stage>({ kind: 'password' });
    const stageRef = useRef<Stage>(stage);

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
            // Once the confirmation is under way the cookie is gone, and an
            // answer still in flight from before must not rewind the screen.
            const kind = stageRef.current.kind;
            if (kind === 'confirm' || kind === 'ended') return;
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
            expectSessionDeath(false);
        };
    }, [handlePending]);

    const close = useCallback(() => {
        expectSessionDeath(false);
        setPending(null);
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

    // The chat's button, when a chat was already bound.
    const pollToken = stage.kind === 'confirm' ? stage.pollToken : null;
    useEffect(() => {
        if (!pollToken) return;
        let stopped = false;
        let timer: ReturnType<typeof setTimeout> | undefined;
        const tick = async () => {
            try {
                const answer = await foremanApi.getAuthStatus(pollToken);
                if (stopped) return;
                if (answer.status === 'approved') {
                    finish();
                    return;
                }
                if (answer.status === 'denied') {
                    go({ kind: 'ended', sentence: CONFIRM_DENIED, action: 'Повернутися до входу' });
                    return;
                }
            } catch (err) {
                if (stopped) return;
                if (err instanceof ApiError && err.status === 404) {
                    go({
                        kind: 'ended',
                        sentence: CONFIRM_EXPIRED,
                        action: 'Увійти з новим паролем',
                    });
                    return;
                }
                // Anything else is a blink: keep waiting.
            }
            timer = setTimeout(() => void tick(), CONFIRM_POLL_MS);
        };
        timer = setTimeout(() => void tick(), CONFIRM_POLL_MS);
        return () => {
            stopped = true;
            clearTimeout(timer);
        };
    }, [pollToken, finish, go]);

    if (!pending) return null;

    const submit = async () => {
        const wrong = passwordFormError(next, repeat, '', 'старого');
        if (wrong) {
            setError(wrong);
            return;
        }
        setError(null);
        setSaving(true);
        try {
            const answer = await authApi.setPromotionPassword(next);
            setNext('');
            setRepeat('');
            if (answer.step === 'confirm' && answer.poll_token) {
                expectSessionDeath(true);
                go({ kind: 'confirm', pollToken: answer.poll_token });
            } else if (answer.step === 'telegram') {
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
        stage.kind === 'password'
            ? 'Крок 1 з 2 — пароль'
            : stage.kind === 'telegram'
              ? 'Крок 2 з 2 — Telegram-бот'
              : stage.kind === 'confirm'
                ? 'Крок 2 з 2 — підтвердження в Telegram'
                : null;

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
                {stepLine && (
                    <p className="text-xs font-semibold uppercase tracking-wide text-ink-muted">
                        {stepLine}
                    </p>
                )}

                {stage.kind === 'password' && (
                    <form
                        className="flex flex-col gap-4"
                        onSubmit={(e) => {
                            e.preventDefault();
                            void submit();
                        }}
                    >
                        <p className="text-sm leading-relaxed text-ink-muted">
                            {pending.reset
                                ? 'Придумайте новий пароль. Після нього бот попросить підтвердити вхід — і панель відкриється.'
                                : 'Нова посада входить за паролем і Telegram-ботом. Придумайте пароль — права посади відкриються, щойно обидва кроки буде зроблено.'}
                        </p>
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
                        <Button type="submit" isLoading={saving} disabled={!next || !repeat}>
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

                {stage.kind === 'confirm' && (
                    <>
                        <p className="text-sm leading-relaxed text-ink-muted">
                            Пароль збережено. Бот надіслав у ваш чат кнопку «Підтвердити вхід» —
                            натисніть її, і відкриється панель нової посади.
                        </p>
                        <a
                            href={TELEGRAM_BOT_URL}
                            target="_blank"
                            rel="noopener noreferrer"
                            className={BOT_LINK_CLASS}
                        >
                            <Send size={16} aria-hidden="true" />
                            Відкрити Telegram
                        </a>
                        <p role="status" className="text-sm text-ink-muted">
                            Чекаємо на підтвердження в Telegram.
                        </p>
                    </>
                )}

                {stage.kind === 'ended' && (
                    <>
                        <p role="alert" className="text-sm leading-relaxed text-ink">
                            {stage.sentence}
                        </p>
                        <Button onClick={signInAgain}>{stage.action}</Button>
                    </>
                )}

                {stage.kind !== 'ended' && (
                    <Button variant="ghost" onClick={() => void leave()}>
                        Вийти
                    </Button>
                )}
            </div>
        </div>
    );
}
