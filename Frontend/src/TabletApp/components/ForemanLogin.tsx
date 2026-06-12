import { useState, useEffect } from 'react';

interface ForemanLoginProps {
    onLogin: (code: string) => void;
    onBack: () => void;
}

export default function ForemanLogin({ onLogin, onBack }: ForemanLoginProps) {
    const [localCode, setLocalCode] = useState<string>('');
    const [step, setStep] = useState<'INPUT' | 'WAITING'>('INPUT');
    const [sessionId, setSessionId] = useState<string>('');
    const [errorMsg, setErrorMsg] = useState<string>('');

    // Очистка ввода: только цифры, убираем ошибку при новом вводе
    const handleInput = (value: string) => {
        const onlyDigits = value.replace(/\D/g, '');
        setLocalCode(onlyDigits);
        if (errorMsg) setErrorMsg('');
    };

    // 1. Отправляем запрос на авторизацию и Telegram-уведомление
    const requestAuth = async () => {
        try {
            const res = await fetch('/api/v1/foreman/request-auth', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ foreman_code: localCode })
            });
            const data = await res.json();

            if (res.status === 429 || res.status === 403 || res.status === 404) {
                // Выводим текст ошибки с бэкенда (лимит попыток, нет телеграма, неверный код)
                setErrorMsg(data.detail);
            } else if (res.ok) {
                // Переводим планшет в режим ожидания
                setSessionId(data.session_id);
                setStep('WAITING');
            } else {
                setErrorMsg(data.detail || 'Помилка авторизації');
            }
        } catch (err) {
            setErrorMsg('Помилка з\'єднання з сервером');
        }
    };

    // 2. Фоновый опрос сервера: ждем, пока бригадир подтвердит с телефона
    useEffect(() => {
        if (step === 'WAITING' && sessionId) {
            const interval = setInterval(async () => {
                try {
                    const res = await fetch(`/api/v1/foreman/auth-status/${sessionId}`);
                    if (res.ok) {
                        const data = await res.json();
                        if (data.status === 'approved') {
                            clearInterval(interval);
                            onLogin(localCode); // УСПЕХ! Пускаем в дашборд
                        }
                    }
                } catch (e) {
                    console.error('Помилка перевірки статусу:', e);
                }
            }, 2000); // Проверяем каждые 2 секунды

            return () => clearInterval(interval); // Очищаем таймер при размонтировании
        }
    }, [step, sessionId, localCode, onLogin]);

    return (
        <div className="screen">
            {step === 'INPUT' ? (
                <>
                    <h1 className="screen-title">Вхід для бригадира</h1>
                    <div className="print-settings-group" style={{ display: 'flex', flexDirection: 'column', alignItems: 'center' }}>
                        <h2 className="settings-label">Введіть ваш унікальний код:</h2>
                        <input
                            className="kiosk-input kiosk-input-small"
                            type="password"
                            inputMode="numeric"
                            pattern="[0-9]*"
                            value={localCode}
                            onChange={(e) => handleInput(e.target.value)}
                            autoFocus
                        />
                        {/* Блок вывода ошибок валидации и 2FA */}
                        {errorMsg && (
                            <div style={{
                                color: '#ef4444',
                                marginTop: '20px',
                                fontSize: '1.2rem',
                                fontWeight: 'bold',
                                maxWidth: '400px',
                                textAlign: 'center',
                                lineHeight: '1.4'
                            }}>
                                {errorMsg}
                            </div>
                        )}
                    </div>
                    <button
                        className="btn-primary"
                        onClick={() => { if (localCode.length > 0) requestAuth(); }}
                        disabled={localCode.length === 0}
                    >
                        ДАЛІ
                    </button>
                    <button className="btn-secondary" onClick={onBack}>
                        ← Назад до QR
                    </button>
                </>
            ) : (
                <>
                    <h1 className="screen-title" style={{ color: '#f59e0b' }}>Підтвердіть вхід</h1>
                    <p style={{ fontSize: '1.5rem', color: '#a1a1aa', textAlign: 'center', marginBottom: '40px', lineHeight: '1.5' }}>
                        Ми відправили запит у ваш Telegram (Auth Bot).<br/>Відкрийте телефон та перейдіть за посиланням.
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