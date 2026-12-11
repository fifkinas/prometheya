import { useState, useEffect } from 'react';

import { ApiError } from '@/api/client';
import { foremanApi } from '@/api/foreman.api';
import { TELEGRAM_UNDELIVERABLE_MARKER } from '@/features/auth/serverMarkers';
import { log } from '@/lib/log';

/** «15:47» in Kyiv time, the plant's clock, from the server's ISO moment. */
export function kyivClock(iso: string): string {
    const moment = new Date(iso);
    if (Number.isNaN(moment.getTime())) return '';
    return new Intl.DateTimeFormat('uk-UA', {
        timeZone: 'Europe/Kyiv',
        hour: '2-digit',
        minute: '2-digit',
    }).format(moment);
}

interface UseForemanLoginProps {
    onLogin: (code: string) => void;
    /**
     * Identity already settled by /auth/identify, because the person gave a
     * phone number rather than a payroll number. With one of these the form
     * asks for the password alone — and the payroll number behind it stays on
     * the server, which is the whole reason the ticket exists.
     */
    ticket?: string | undefined;
}

export function useForemanLogin({ onLogin, ticket }: UseForemanLoginProps) {
    const [localCode, setLocalCode] = useState<string>('');
    const [pinCode, setPinCode] = useState<string>('');
    // BIND: the right password of an account with no Telegram («СК-53»): the
    // screen hands over the bot's link and polls the same session. CODE: the
    // link bound nothing (P-197.1); the bot sent the chat four digits and they
    // are typed here. OLD_CHAT: the code was right and the account's old
    // Telegram has to say «Так». BOUND: the chat was bound on the way in, and
    // the screen names it before going on.
    const [step, setStep] = useState<'INPUT' | 'WAITING' | 'BIND' | 'CODE' | 'OLD_CHAT' | 'BOUND'>(
        'INPUT',
    );
    // A token for status polling ONLY. It cannot confirm a login -- that needs a
    // separate secret, which arrives over Telegram.
    const [pollToken, setPollToken] = useState<string>('');
    const [errorMsg, setErrorMsg] = useState<string>('');
    const [isLoading, setIsLoading] = useState(false);
    // A chat id exists but Telegram refused to deliver (the chat was deleted
    // or the bot blocked): the person opens the bot, presses «Start» and signs
    // in again. An account with no chat at all no longer lands here: since
    // «СК-53» its right password answers with the bind link instead.
    const [showTgBinding, setShowTgBinding] = useState<boolean>(false);
    // Until when the screen waits («до 15:47»), the bot's link to bind a chat,
    // and the name of the chat that was bound.
    const [expiresAt, setExpiresAt] = useState<string>('');
    const [bindLink, setBindLink] = useState<string>('');
    const [boundName, setBoundName] = useState<string>('');
    // The code step: the chat the bot sent the digits to, the field, the
    // server's word about the last try, and whether a right code is waiting
    // for the poll to carry the cookie (the poll alone claims the sign-in, so
    // the submit never polls on its own).
    const [codeChat, setCodeChat] = useState<string>('');
    const [bindCode, setBindCode] = useState<string>('');
    const [codeError, setCodeError] = useState<string>('');
    const [codeBusy, setCodeBusy] = useState(false);
    const [codeAccepted, setCodeAccepted] = useState(false);

    // No more auto-login (isChecking has been removed).
    // The tablet is a kiosk: every login here has to be authorised.

    // Status polling (waiting for confirmation from Telegram) stays
    useEffect(() => {
        const polling =
            step === 'WAITING' || step === 'BIND' || step === 'CODE' || step === 'OLD_CHAT';
        if (!polling || !pollToken) return;

        let cancelled = false;

        const interval = setInterval(async () => {
            try {
                const data = await foremanApi.getAuthStatus(pollToken);
                if (!cancelled && data.status === 'approved') {
                    clearInterval(interval);
                    // The cookie is already set. A chat bound on the way in is
                    // named first, so a stranger's Telegram does not slip by.
                    if (data.telegram) {
                        setBoundName(data.telegram);
                        setStep('BOUND');
                        return;
                    }
                    onLogin(localCode);
                    return;
                }
                // The bot sent the chat its code: the screen asks for it and
                // names the chat that has it, so a stranger's link shows.
                if (!cancelled && data.status === 'enter_code') {
                    setCodeChat(data.telegram ?? '');
                    if (data.expires_at) setExpiresAt(data.expires_at);
                    setStep((current) => (current === 'BIND' ? 'CODE' : current));
                    return;
                }
                if (!cancelled && data.status === 'old_chat_asked') {
                    setStep('OLD_CHAT');
                    return;
                }
                // The owner pressed «Ні» in Telegram (F-9): the session is
                // dead, so waiting further would only mislead whoever is at
                // the tablet.
                if (!cancelled && data.status === 'denied') {
                    clearInterval(interval);
                    setStep('INPUT');
                    setPollToken('');
                    setErrorMsg('Вхід відхилено через Telegram.');
                }
            } catch (error) {
                // A 404 means the session is burnt: either the confirmation window passed or
                // the login already happened. There is no point polling further.
                if (error instanceof ApiError && error.status === 404) {
                    clearInterval(interval);
                    if (cancelled) return;
                    setStep('INPUT');
                    setPollToken('');
                    setErrorMsg('Час підтвердження минув. Спробуйте ще раз.');
                    return;
                }
                // The network may have blinked -- that is no reason to abandon the wait.
                log.warn('[auth] status poll failed:', error);
            }
        }, 2000);

        return () => {
            cancelled = true;
            clearInterval(interval);
        };
    }, [step, pollToken, localCode, onLogin]);

    const handleCodeInput = (value: string) => {
        setLocalCode(value.replace(/\D/g, ''));
        if (errorMsg) setErrorMsg('');
    };

    const handlePinInput = (value: string) => {
        // Free text, not digits-only: seniors and management sign in from
        // computers with real passwords. 72 is bcrypt's input limit, the same
        // cap the change-pin endpoint enforces.
        setPinCode(value.slice(0, 72));
        if (errorMsg) setErrorMsg('');
    };

    const requestAuth = async () => {
        setIsLoading(true);
        try {
            const data = await foremanApi.requestAuth(
                ticket ? { ticket } : { foremanCode: localCode },
                pinCode,
            );
            setExpiresAt(data.expires_at ?? '');
            if (data.status === 'bind_telegram') {
                setBindLink(data.link);
                setPollToken(data.poll);
                setStep('BIND');
                return;
            }
            setPollToken(data.poll_token);
            setStep('WAITING');
        } catch (error) {
            const errText =
                error instanceof Error && error.message ? error.message : 'Помилка авторизації';
            setErrorMsg(errText);

            if (errText.includes(TELEGRAM_UNDELIVERABLE_MARKER)) {
                // The backend's 502: the send was refused by Telegram itself.
                // Without this branch the person was left staring at red text
                // that says «відкрийте чат з ботом» with no way to open it.
                setShowTgBinding(true);
            }
        } finally {
            setIsLoading(false);
        }
    };

    const handleBindCodeInput = (value: string) => {
        setBindCode(value.replace(/\D/g, '').slice(0, 4));
        if (codeError) setCodeError('');
    };

    const clearCodeStep = () => {
        setCodeChat('');
        setBindCode('');
        setCodeError('');
        setCodeAccepted(false);
    };

    /**
     * The four digits to the server (P-197.1). Nothing is said to be done
     * until the poll's «approved» arrives (invariant 29): a miss or the
     * door's limit stays on this screen with the server's sentence and an
     * empty field; a burnt, expired or refused sign-in goes back to the
     * number with its sentence; a request that never came back keeps the
     * digits, because they were not refused.
     */
    const submitBindCode = async () => {
        if (bindCode.length !== 4 || codeBusy || codeAccepted || !pollToken) return;
        setCodeBusy(true);
        try {
            const data = await foremanApi.submitBindCode(pollToken, bindCode);
            if (data.status === 'old_chat_asked') {
                setStep('OLD_CHAT');
                return;
            }
            setCodeAccepted(true);
        } catch (error) {
            const message =
                error instanceof Error && error.message
                    ? error.message
                    : 'Код не прийнято. Спробуйте ще раз.';
            if (error instanceof ApiError && [404, 409, 410].includes(error.status)) {
                clearCodeStep();
                setStep('INPUT');
                setPollToken('');
                setBindLink('');
                setErrorMsg(message);
                return;
            }
            if (error instanceof ApiError && error.status < 500) setBindCode('');
            setCodeError(message);
        } finally {
            setCodeBusy(false);
        }
    };

    const resetToInput = () => {
        setStep('INPUT');
        setPollToken('');
        setBindLink('');
        clearCodeStep();
    };

    const continueAfterBound = () => onLogin(localCode);

    const hideTgBinding = () => {
        setShowTgBinding(false);
        setErrorMsg('');
    };

    return {
        state: {
            localCode,
            pinCode,
            step,
            errorMsg,
            isLoading,
            showTgBinding,
            expiresAt,
            bindLink,
            boundName,
            codeChat,
            bindCode,
            codeError,
            codeBusy,
            codeAccepted,
            isChecking: false,
            /** Whether the payroll field is being stood in for. */
            hasTicket: Boolean(ticket),
        },
        actions: {
            handleCodeInput,
            handlePinInput,
            requestAuth,
            resetToInput,
            hideTgBinding,
            continueAfterBound,
            handleBindCodeInput,
            submitBindCode,
        },
    };
}
