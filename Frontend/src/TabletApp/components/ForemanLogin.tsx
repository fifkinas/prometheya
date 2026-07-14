import { useState, useEffect } from 'react';

interface ForemanLoginProps {
    onLogin: (code: string) => void;
    onBack: () => void;
}

export default function ForemanLogin({ onLogin, onBack }: ForemanLoginProps) {
    const [localCode, setLocalCode] = useState<string>('');
    const [pinCode, setPinCode] = useState<string>('');
    const [step, setStep] = useState<'INPUT' | 'WAITING'>('INPUT');
    const [sessionId, setSessionId] = useState<string>('');
    const [errorMsg, setErrorMsg] = useState<string>('');
    const [isLoading, setIsLoading] = useState(false);

    // Тільки цифри
    const handleCodeInput = (value: string) => {
        setLocalCode(value.replace(/\D/g, ''));
        if (errorMsg) setErrorMsg('');
    };

    // Тільки цифры, макс 4 символи
    const handlePinInput = (value: string) => {
        setPinCode(value.replace(/\D/g, '').slice(0, 4));
        if (errorMsg) setErrorMsg('');
    };

    // 1. Спочатку звіряємо код і ПІН на бекенді. Якщо ок - чекаємо ТГ
    const requestAuth = async () => {
        setIsLoading(true);
        try {
            // ФОРМУЄМО ПРАВИЛЬНИЙ ЗАПИТ
            const payload = {
                foreman_code: localCode,
                pin_code: pinCode
            };

            const res = await fetch('/api/v1/foreman/request-auth', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(payload)
            });
            const data = await res.json();

            if (res.ok) {
                setSessionId(data.session_id);
                setStep('WAITING');
            } else {
                // Перехоплюємо помилки від сервера
                if (res.status === 422) {
                    setErrorMsg('Помилка системи: PIN-код не був відправлений на сервер.');
                } else {
                    setErrorMsg(data.detail || 'Помилка авторизації');
                }
            }
        } catch (err) {
            setErrorMsg('Помилка з\'єднання з сервером');
        } finally {
            setIsLoading(false);
        }
    };

    // 2. Фонове опитування: чекаємо, поки бригадир натисне кнопку в ТГ
    useEffect(() => {
        if (step === 'WAITING' && sessionId) {
            const interval = setInterval(async () => {
                try {
                    const res = await fetch(`/api/v1/foreman/auth-status/${sessionId}`);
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
    }, [step, sessionId, localCode, onLogin]);

    return (
        <div className="screen">
            {step === 'INPUT' ? (
                <>
                    <h1 className="screen-title">Вхід для бригадира</h1>
                    <div className="print-settings-group" style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: '15px' }}>
                        <h2 className="settings-label">Табельний номер:</h2>
                        <input
                            className="kiosk-input kiosk-input-small"
                            type="tel"
                            inputMode="numeric"
                            value={localCode}
                            onChange={(e) => handleCodeInput(e.target.value)}
                            disabled={isLoading}
                            autoFocus
                        />

                        <h2 className="settings-label">PIN-код (4 цифри):</h2>
                        <input
                            className="kiosk-input kiosk-input-small"
                            type="password"
                            inputMode="numeric"
                            maxLength={4}
                            value={pinCode}
                            onChange={(e) => handlePinInput(e.target.value)}
                            disabled={isLoading}
                            style={{ letterSpacing: '0.5em', textAlign: 'center' }}
                        />

                        {/* РОЗУМНИЙ ВИВІД ПОМИЛОК ТА КНОПКИ TELEGRAM */}
                        {errorMsg && (
                            <div style={{ textAlign: 'center', marginTop: '10px' }}>
                                <div style={{ color: '#ef4444', fontSize: '1.2rem', fontWeight: 'bold' }}>
                                    {errorMsg}
                                </div>

                                {/* З'являється ТІЛЬКИ якщо проблема в неприв'язаному Телеграмі */}
                                {errorMsg.includes("Telegram не прив'язано") && (
                                    <a
                                        href={`https://t.me/prometeya_auth_Bot?start=${localCode}`}
                                        target="_blank"
                                        rel="noopener noreferrer"
                                        className="btn-primary"
                                        style={{ display: 'inline-block', marginTop: '20px', textDecoration: 'none', backgroundColor: '#0088cc', border: 'none' }}
                                    >
                                        Відкрити Telegram бота
                                    </a>
                                )}
                            </div>
                        )}
                    </div>

                    <button
                        className="btn-primary"
                        onClick={requestAuth}
                        disabled={localCode.length === 0 || pinCode.length < 4 || isLoading}
                        style={{ marginTop: '20px' }}
                    >
                        {isLoading ? 'ПЕРЕВІРКА...' : 'ДАЛІ'}
                    </button>
                    <button className="btn-secondary" onClick={onBack} disabled={isLoading}>
                        ← Назад
                    </button>
                </>
            ) : (
                <>
                    <h1 className="screen-title" style={{ color: '#f59e0b' }}>Підтвердіть вхід</h1>
                    <p style={{ fontSize: '1.5rem', color: '#a1a1aa', textAlign: 'center', marginBottom: '40px' }}>
                        PIN-код підтверджено.<br/>Перевірте Telegram для завершення входу.
                    </p>
                    <div className="status-huge-text processing">Очікування...</div>
                    <button
                        className="btn-secondary"
                        style={{ marginTop: '40px' }}
                        onClick={() => {
                            setStep('INPUT');
                            setSessionId('');
                        }}
                    >
                        Скасувати
                    </button>
                </>
            )}
        </div>
    );
}