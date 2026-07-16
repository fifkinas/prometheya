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

                // Защита: проверяем и укр, и рус вариант сообщения с бекенда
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

    if (isChecking) {
        return (
            <div style={{ display: 'flex', flexDirection: 'column', justifyContent: 'center', alignItems: 'center', minHeight: '50vh' }}>
                <div style={{ fontSize: '4rem', animation: 'spin 1s linear infinite' }}>⏳</div>
                <div style={{ color: '#a1a1aa', marginTop: '20px', fontSize: '1.2rem', textTransform: 'uppercase' }}>Проверка доступа...</div>
                <style>{`@keyframes spin { 100% { transform: rotate(360deg); } }`}</style>
            </div>
        );
    }

    return (
        <div className="screen fade-in-up">
            {step === 'INPUT' ? (
                showTgBinding ? (
                    <div className="tg-binding-view fade-in-up" style={{ width: '100%', display: 'flex', flexDirection: 'column', alignItems: 'center' }}>
                        <h1 className="screen-title warning-gradient">Внимание!</h1>
                        <p style={{ color: '#a1a1aa', fontSize: '1.4rem', textAlign: 'center', marginBottom: '30px' }}>
                            Ваш аккаунт не привязан к Telegram.<br/>Без этого вход невозможен.
                        </p>

                        <div className="industrial-box">
                            <p className="box-label">СКОПИРУЙТЕ КОМАНДУ:</p>
                            <div className="code-block">
                                /start {localCode}
                            </div>

                            <a
                                href={`tg://resolve?domain=prometeya_auth_Bot&start=${localCode}`}
                                className="btn-primary"
                                style={{ display: 'block', textDecoration: 'none', marginBottom: '15px' }}
                            >
                                📱 ОТКРЫТЬ ПРИЛОЖЕНИЕ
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
                            ← Назад к вводу
                        </button>
                    </div>
                ) : (
                    <div className="input-view fade-in-up" style={{ width: '100%', display: 'flex', flexDirection: 'column', alignItems: 'center' }}>
                        <h1 className="screen-title">Вход для бригадира</h1>

                        <div className="print-settings-group" style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: '20px' }}>
                            <h2 className="settings-label">Табельный номер:</h2>
                            <input
                                className="kiosk-input kiosk-input-small"
                                type="tel"
                                inputMode="numeric"
                                value={localCode}
                                onChange={(e) => handleCodeInput(e.target.value)}
                                disabled={isLoading}
                                autoFocus
                            />

                            <h2 className="settings-label" style={{ marginTop: '15px' }}>PIN-код (4 цифры):</h2>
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
                                <div className="error-text" style={{ color: '#ef4444', fontWeight: 'bold', marginTop: '10px' }}>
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
                            {isLoading ? 'ПРОВЕРКА...' : 'ВОЙТИ'}
                        </button>

                        <button className="btn-secondary" onClick={handleLocalBack} disabled={isLoading}>
                            ← Отмена
                        </button>
                    </div>
                )
            ) : (
                <div className="fade-in-up" style={{ display: 'flex', flexDirection: 'column', alignItems: 'center' }}>
                    <h1 className="screen-title warning-gradient">Подтвердите вход</h1>
                    <p style={{ fontSize: '1.5rem', color: '#a1a1aa', textAlign: 'center', marginBottom: '20px' }}>
                        PIN-код верный.<br/>Нажмите кнопку в Telegram для входа.
                    </p>
                    <div className="status-huge-text processing" style={{ marginBottom: '30px' }}>Ожидание...</div>

                    {/* === ИНТЕГРИРОВАННЫЙ БЛОК ДЛЯ TELEGRAM === */}
                    <div style={{ display: 'flex', flexDirection: 'column', gap: '15px', alignItems: 'center', background: '#18181b', padding: '20px', borderRadius: '20px', border: '1px solid #27272a', width: '100%', maxWidth: '350px' }}>
                        <p style={{ color: '#a1a1aa', fontSize: '1rem', textAlign: 'center', margin: 0 }}>
                            Бот не прислал сообщение или вы удалили чат?
                        </p>
                        <a
                            href="https://t.me/prometeya_auth_Bot"
                            target="_blank"
                            rel="noopener noreferrer"
                            style={{
                                background: '#0088cc',
                                color: '#fff',
                                padding: '12px 20px',
                                borderRadius: '12px',
                                textDecoration: 'none',
                                fontWeight: 'bold',
                                fontSize: '1.1rem',
                                display: 'inline-flex',
                                alignItems: 'center',
                                gap: '10px',
                                transition: 'all 0.2s',
                                width: '100%',
                                justifyContent: 'center',
                                boxSizing: 'border-box'
                            }}
                        >
                            <svg width="24" height="24" viewBox="0 0 24 24" fill="currentColor">
                                <path d="M12 0C5.373 0 0 5.373 0 12s5.373 12 12 12 12-5.373 12-12S18.627 0 12 0zm5.894 8.221l-1.97 9.28c-.145.658-.537.818-1.084.508l-3-2.21-1.446 1.394c-.14.18-.357.295-.6.295-.002 0-.003 0-.005 0l.213-3.054 5.56-5.022c.24-.213-.054-.334-.373-.121l-6.869 4.326-2.96-.924c-.64-.203-.658-.64.135-.954l11.566-4.458c.538-.196 1.006.128.832.94z"/>
                            </svg>
                            Открыть Telegram Бота
                        </a>
                    </div>
                    {/* ========================================= */}

                    <button
                        className="btn-secondary"
                        style={{ marginTop: '30px', width: '100%', maxWidth: '350px' }}
                        onClick={() => {
                            setStep('INPUT');
                            setSessionId('');
                        }}
                    >
                        Отмена
                    </button>
                </div>
            )}
        </div>
    );
}