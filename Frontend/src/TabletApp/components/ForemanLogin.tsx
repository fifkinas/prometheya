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
    const [showTgBinding, setShowTgBinding] = useState<boolean>(false);

    const [isChecking, setIsChecking] = useState(true);

    useEffect(() => {
        const checkExistingSession = async () => {
            try {
                // 🔥 ФІКС: ДОДАНО credentials: 'include'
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
                console.error("Авто-вхід не вдався", err);
                setIsChecking(false);
            }
        };
        checkExistingSession();
    }, [onLogin]);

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

            // 🔥 ФІКС: ДОДАНО credentials: 'include'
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
                const errText = data.detail || 'Помилка авторизації';
                setErrorMsg(errText);

                if (errText.includes("Telegram не прив'язано")) {
                    setShowTgBinding(true);
                }
            }
        } catch (err) {
            setErrorMsg('Помилка з\'єднання з сервером');
        } finally {
            setIsLoading(false);
        }
    };

    const handleLocalBack = () => {
        if (showTgBinding) {
            setShowTgBinding(false);
            setErrorMsg('');
        } else {
            onBack();
        }
    };

    useEffect(() => {
        if (step === 'WAITING' && sessionId) {
            const interval = setInterval(async () => {
                try {
                    // 🔥 ФІКС: ДОДАНО credentials: 'include'
                    const res = await fetch(`/api/v1/foreman/auth-status/${sessionId}`, { credentials: 'include' });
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

    if (isChecking) {
        return (
            <div style={{ display: 'flex', flexDirection: 'column', justifyContent: 'center', alignItems: 'center', minHeight: '50vh' }}>
                <div style={{ fontSize: '4rem', animation: 'spin 1s linear infinite' }}>⏳</div>
                <div style={{ color: '#a1a1aa', marginTop: '20px', fontSize: '1.2rem', textTransform: 'uppercase' }}>Перевірка доступу...</div>
                <style>{`@keyframes spin { 100% { transform: rotate(360deg); } }`}</style>
            </div>
        );
    }

    return (
        <div className="screen fade-in-up">
            {step === 'INPUT' ? (
                showTgBinding ? (
                    <div className="tg-binding-view fade-in-up" style={{ width: '100%', display: 'flex', flexDirection: 'column', alignItems: 'center' }}>
                        <h1 className="screen-title warning-gradient">Увага!</h1>
                        <p style={{ color: '#a1a1aa', fontSize: '1.4rem', textAlign: 'center', marginBottom: '30px' }}>
                            Ваш акаунт не прив'язаний до Telegram.<br/>Без цього вхід неможливий.
                        </p>

                        <div className="industrial-box">
                            <p className="box-label">СКОПІЮЙТЕ КОМАНДУ:</p>
                            <div className="code-block">
                                /start {localCode}
                            </div>

                            <a
                                href={`tg://resolve?domain=prometeya_auth_Bot&start=${localCode}`}
                                className="btn-primary"
                                style={{ display: 'block', textDecoration: 'none', marginBottom: '15px' }}
                            >
                                📱 ВІДКРИТИ ДОДАТОК
                            </a>

                            <a
                                href={`https://telegram.me/prometeya_auth_Bot?start=${localCode}`}
                                target="_blank"
                                rel="noopener noreferrer"
                                className="btn-secondary"
                                style={{ display: 'block', textDecoration: 'none' }}
                            >
                                🌐 TELEGRAM WEB
                            </a>
                        </div>

                        <button className="btn-secondary" onClick={handleLocalBack} style={{ marginTop: '30px', width: '100%', maxWidth: '350px' }}>
                            ← Назад до вводу
                        </button>
                    </div>
                ) : (
                    <div className="input-view fade-in-up" style={{ width: '100%', display: 'flex', flexDirection: 'column', alignItems: 'center' }}>
                        <h1 className="screen-title">Вхід для бригадира</h1>

                        <div className="print-settings-group" style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: '20px' }}>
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

                            <h2 className="settings-label" style={{ marginTop: '15px' }}>PIN-код (4 цифри):</h2>
                            <input
                                className="kiosk-input kiosk-input-small"
                                type="password"
                                inputMode="numeric"
                                maxLength={4}
                                value={pinCode}
                                onChange={(e) => handlePinInput(e.target.value)}
                                disabled={isLoading}
                                style={{ letterSpacing: '0.4em', textAlign: 'center' }}
                            />

                            {errorMsg && (
                                <div className="error-text">
                                    {errorMsg}
                                </div>
                            )}
                        </div>

                        <button
                            className="btn-primary"
                            onClick={requestAuth}
                            disabled={localCode.length === 0 || pinCode.length < 4 || isLoading}
                            style={{ marginTop: '30px' }}
                        >
                            {isLoading ? 'ПЕРЕВІРКА...' : 'УВІЙТИ'}
                        </button>

                        <button className="btn-secondary" onClick={handleLocalBack} disabled={isLoading}>
                            ← Скасувати
                        </button>
                    </div>
                )
            ) : (
                <div className="fade-in-up" style={{ display: 'flex', flexDirection: 'column', alignItems: 'center' }}>
                    <h1 className="screen-title warning-gradient">Підтвердіть вхід</h1>
                    <p style={{ fontSize: '1.5rem', color: '#a1a1aa', textAlign: 'center', marginBottom: '40px' }}>
                        PIN-код правильний.<br/>Натисніть кнопку в Telegram для входу.
                    </p>
                    <div className="status-huge-text processing">Очікування...</div>
                    <button
                        className="btn-secondary"
                        style={{ marginTop: '50px' }}
                        onClick={() => {
                            setStep('INPUT');
                            setSessionId('');
                        }}
                    >
                        Скасувати
                    </button>
                </div>
            )}
        </div>
    );
}