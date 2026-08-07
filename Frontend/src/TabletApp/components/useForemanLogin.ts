import { useState, useEffect } from 'react';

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
        if (step === 'WAITING' && pollToken) {
            const interval = setInterval(async () => {
                try {
                    const res = await fetch(`/api/v1/foreman/auth-status/${pollToken}`, { credentials: 'include' });

                    if (res.status === 404) {
                        // Сесія згоріла: минув час підтвердження або вхід
                        // уже виконано. Далі опитувати немає сенсу.
                        clearInterval(interval);
                        setStep('INPUT');
                        setPollToken('');
                        setErrorMsg('Час підтвердження минув. Спробуйте ще раз.');
                        return;
                    }

                    if (res.ok) {
                        const data = await res.json();
                        if (data.status === 'approved') {
                            clearInterval(interval);
                            onLogin(localCode);
                        }
                    }
                } catch (e) {
                    console.error('Помилка перевірки статусу:', e);
                }
            }, 2000);
            return () => clearInterval(interval);
        }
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
            const payload = { foreman_code: localCode, pin_code: pinCode };

            const res = await fetch('/api/v1/foreman/request-auth', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                credentials: 'include',
                body: JSON.stringify(payload)
            });
            const data = await res.json();

            if (res.ok) {
                setPollToken(data.poll_token);
                setStep('WAITING');
            } else {
                const errText = data.detail || 'Помилка авторизації';
                setErrorMsg(errText);

                if (errText.includes("Telegram не прив'язано") || errText.includes("Telegram не привязан")) {
                    setShowTgBinding(true);
                }
            }
        } catch (err) {
            setErrorMsg('Помилка з\'єднання з сервером');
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