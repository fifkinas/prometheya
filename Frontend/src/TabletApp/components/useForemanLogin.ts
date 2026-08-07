import { useState, useEffect } from 'react';

import { ApiError } from '@/api/client';
import { foremanApi } from '@/api/foreman.api';

interface UseForemanLoginProps {
    onLogin: (code: string) => void;
}

export function useForemanLogin({ onLogin }: UseForemanLoginProps) {
    const [localCode, setLocalCode] = useState<string>('');
    const [pinCode, setPinCode] = useState<string>('');
    const [step, setStep] = useState<'INPUT' | 'WAITING'>('INPUT');
    // Токен ЛИШЕ для опитування статусу. Підтвердити вхід ним не можна —
    // для цього потрібен окремий секрет, який приходить у Telegram.
    const [pollToken, setPollToken] = useState<string>('');
    const [errorMsg, setErrorMsg] = useState<string>('');
    const [isLoading, setIsLoading] = useState(false);
    const [showTgBinding, setShowTgBinding] = useState<boolean>(false);

    // Більше ніякого автологіну (isChecking прибрано).
    // Планшет — це кіоск, тут кожен вхід має бути авторизованим!

    // Полінг статусу (очікування підтвердження з Telegram) залишається
    useEffect(() => {
        if (step !== 'WAITING' || !pollToken) return;

        let cancelled = false;

        const interval = setInterval(async () => {
            try {
                const data = await foremanApi.getAuthStatus(pollToken);
                if (!cancelled && data.status === 'approved') {
                    clearInterval(interval);
                    onLogin(localCode);
                }
            } catch (error) {
                // 404 означає, що сесія згоріла: минув час підтвердження або
                // вхід уже виконано. Далі опитувати немає сенсу.
                if (error instanceof ApiError && error.status === 404) {
                    clearInterval(interval);
                    if (cancelled) return;
                    setStep('INPUT');
                    setPollToken('');
                    setErrorMsg('Час підтвердження минув. Спробуйте ще раз.');
                    return;
                }
                // Мережа могла моргнути — це не привід переривати очікування.
                console.error('Помилка перевірки статусу:', error);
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
        setPinCode(value.replace(/\D/g, '').slice(0, 4));
        if (errorMsg) setErrorMsg('');
    };

    const requestAuth = async () => {
        setIsLoading(true);
        try {
            const data = await foremanApi.requestAuth(localCode, pinCode);
            setPollToken(data.poll_token);
            setStep('WAITING');
        } catch (error) {
            const errText = error instanceof Error && error.message
                ? error.message
                : 'Помилка авторизації';
            setErrorMsg(errText);

            if (errText.includes("Telegram не прив'язано") || errText.includes('Telegram не привязан')) {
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
        state: { localCode, pinCode, step, errorMsg, isLoading, showTgBinding, isChecking: false },
        actions: { handleCodeInput, handlePinInput, requestAuth, resetToInput, hideTgBinding }
    };
}
