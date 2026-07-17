import { useState, useEffect } from 'react';

interface UseForemanLoginProps {
    onLogin: (code: string) => void;
}

export function useForemanLogin({ onLogin }: UseForemanLoginProps) {
    const [localCode, setLocalCode] = useState<string>('');
    const [pinCode, setPinCode] = useState<string>('');
    const [step, setStep] = useState<'INPUT' | 'WAITING'>('INPUT');
    const [sessionId, setSessionId] = useState<string>('');
    const [errorMsg, setErrorMsg] = useState<string>('');
    const [isLoading, setIsLoading] = useState(false);
    const [showTgBinding, setShowTgBinding] = useState<boolean>(false);
    const [isChecking, setIsChecking] = useState(true);

    // Авто-вход при загрузке
    useEffect(() => {
        const checkExistingSession = async () => {
            try {
                const res = await fetch('/api/v1/foreman/check-session', { credentials: 'include' });
                if (res.ok) {
                    const data = await res.json();
                    if (data.status === 'success' && (data.role === 'sub_admin' || data.role === 'super_admin')) {
                        onLogin(data.worker_id);
                        return;
                    }
                }
                setIsChecking(false);
            } catch (err) {
                console.error("Авто-вход не удался", err);
                setIsChecking(false);
            }
        };
        checkExistingSession();
    }, [onLogin]);

    // Поллинг статуса (ожидание подтверждения из Telegram)
    useEffect(() => {
        if (step === 'WAITING' && sessionId) {
            const interval = setInterval(async () => {
                try {
                    const res = await fetch(`/api/v1/foreman/auth-status/${sessionId}`, { credentials: 'include' });
                    if (res.ok) {
                        const data = await res.json();
                        if (data.status === 'approved') {
                            clearInterval(interval);
                            onLogin(localCode);
                        }
                    }
                } catch (e) {
                    console.error('Ошибка проверки статуса:', e);
                }
            }, 2000);
            return () => clearInterval(interval);
        }
    }, [step, sessionId, localCode, onLogin]);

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
                setSessionId(data.session_id);
                setStep('WAITING');
            } else {
                const errText = data.detail || 'Ошибка авторизации';
                setErrorMsg(errText);

                if (errText.includes("Telegram не прив'язано") || errText.includes("Telegram не привязан")) {
                    setShowTgBinding(true);
                }
            }
        } catch (err) {
            setErrorMsg('Ошибка соединения с сервером');
        } finally {
            setIsLoading(false);
        }
    };

    const resetToInput = () => {
        setStep('INPUT');
        setSessionId('');
    };

    const hideTgBinding = () => {
        setShowTgBinding(false);
        setErrorMsg('');
    };

    return {
        state: { localCode, pinCode, step, errorMsg, isLoading, showTgBinding, isChecking },
        actions: { handleCodeInput, handlePinInput, requestAuth, resetToInput, hideTgBinding }
    };
}