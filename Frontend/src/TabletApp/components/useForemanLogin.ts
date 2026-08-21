import { useState, useEffect } from 'react';

import { ApiError } from '@/api/client';
import { foremanApi } from '@/api/foreman.api';
import {
    TELEGRAM_UNDELIVERABLE_MARKER,
    TELEGRAM_UNLINKED_MARKER,
} from '@/features/auth/serverMarkers';
import { log } from '@/lib/log';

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
    const [step, setStep] = useState<'INPUT' | 'WAITING'>('INPUT');
    // A token for status polling ONLY. It cannot confirm a login -- that needs a
    // separate secret, which arrives over Telegram.
    const [pollToken, setPollToken] = useState<string>('');
    const [errorMsg, setErrorMsg] = useState<string>('');
    const [isLoading, setIsLoading] = useState(false);
    const [showTgBinding, setShowTgBinding] = useState<boolean>(false);
    // Why the binding screen is open: 'unlinked' — no tg_chat_id on the account;
    // 'undeliverable' — a chat id exists but Telegram refused to deliver
    // (deleted chat, stale id). Both are fixed the same way — /start in the bot —
    // but the person deserves to be told which situation they are in.
    const [bindingReason, setBindingReason] = useState<'unlinked' | 'undeliverable'>('unlinked');

    // No more auto-login (isChecking has been removed).
    // The tablet is a kiosk: every login here has to be authorised.

    // Status polling (waiting for confirmation from Telegram) stays
    useEffect(() => {
        if (step !== 'WAITING' || !pollToken) return;

        let cancelled = false;

        const interval = setInterval(async () => {
            try {
                const data = await foremanApi.getAuthStatus(pollToken);
                if (!cancelled && data.status === 'approved') {
                    clearInterval(interval);
                    onLogin(localCode);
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
            setPollToken(data.poll_token);
            setStep('WAITING');
        } catch (error) {
            const errText =
                error instanceof Error && error.message ? error.message : 'Помилка авторизації';
            setErrorMsg(errText);

            if (errText.includes(TELEGRAM_UNLINKED_MARKER)) {
                setBindingReason('unlinked');
                setShowTgBinding(true);
            } else if (errText.includes(TELEGRAM_UNDELIVERABLE_MARKER)) {
                // The backend's 502: the send was refused by Telegram itself.
                // Without this branch the person was left staring at red text
                // that says «відкрийте чат з ботом» with no way to open it.
                setBindingReason('undeliverable');
                setShowTgBinding(true);
            }
        } finally {
            setIsLoading(false);
        }
    };

    const resetToInput = () => {
        setStep('INPUT');
        setPollToken('');
    };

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
            bindingReason,
            isChecking: false,
            /** Whether the payroll field is being stood in for. */
            hasTicket: Boolean(ticket),
        },
        actions: { handleCodeInput, handlePinInput, requestAuth, resetToInput, hideTgBinding },
    };
}
