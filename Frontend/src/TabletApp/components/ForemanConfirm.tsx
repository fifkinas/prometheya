import { useState, useEffect } from 'react';

export default function ForemanConfirm() {
    const [sessionId, setSessionId] = useState<string | null>(null);
    const [status, setStatus] = useState<'prompt' | 'loading' | 'success' | 'error'>('prompt');
    const [errorMessage, setErrorMessage] = useState<string>('');

    // При завантаженні сторінки дістаємо session_id з URL
    useEffect(() => {
        const params = new URLSearchParams(window.location.search);
        const session = params.get('session');

        if (session) {
            setSessionId(session);
        } else {
            setStatus('error');
            setErrorMessage('Невірне посилання. Сесію не знайдено.');
        }
    }, []);

    const handleConfirm = async () => {
        if (!sessionId) return;

        setStatus('loading');
        try {
            const res = await fetch(`/api/v1/foreman/confirm-auth/${sessionId}`, {
                method: 'POST'
            });

            if (res.ok) {
                setStatus('success');
            } else {
                const data = await res.json();
                setStatus('error');
                setErrorMessage(data.detail || 'Помилка підтвердження. Можливо, час сесії минув.');
            }
        } catch (err) {
            setStatus('error');
            setErrorMessage('Помилка з\'єднання з сервером.');
        }
    };

    // Динамічний колір для рамки та тіні залежно від статусу
    const getThemeColors = () => {
        switch (status) {
            case 'success': return { border: '#10b981', shadow: 'rgba(16, 185, 129, 0.25)' };
            case 'error': return { border: '#ef4444', shadow: 'rgba(239, 68, 68, 0.25)' };
            case 'loading': return { border: '#f97316', shadow: 'rgba(249, 115, 22, 0.25)' };
            default: return { border: '#f97316', shadow: 'rgba(0, 0, 0, 0.5)' };
        }
    };

    const theme = getThemeColors();

    return (
        <div style={{
            minHeight: '100vh',
            backgroundColor: '#09090b',
            color: '#fff',
            display: 'flex',
            flexDirection: 'column',
            justifyContent: 'center',
            alignItems: 'center',
            padding: '20px',
            fontFamily: 'system-ui, -apple-system, sans-serif'
        }}>
            {/* Анімований контейнер */}
            <div style={{
                backgroundColor: '#18181b',
                padding: '40px 25px',
                borderRadius: '24px',
                border: `2px solid ${theme.border}`,
                boxShadow: `0 20px 50px ${theme.shadow}`,
                width: '100%',
                maxWidth: '420px',
                textAlign: 'center',
                transition: 'all 0.3s ease-in-out',
                animation: 'fadeUp 0.5s ease-out forwards'
            }}>

                {status === 'prompt' && (
                    <>
                        <div style={{ fontSize: '4.5rem', marginBottom: '15px' }}>🔐</div>
                        <h1 style={{ fontSize: '2rem', fontWeight: '900', marginBottom: '15px', textTransform: 'uppercase', letterSpacing: '1px' }}>
                            Запит на вхід
                        </h1>
                        <p style={{ color: '#a1a1aa', fontSize: '1.2rem', marginBottom: '35px', lineHeight: '1.5' }}>
                            Хтось намагається увійти в <span style={{ color: '#f97316', fontWeight: 'bold' }}>Панель Бригадира</span> з планшета на виробництві. Це ви?
                        </p>

                        <button
                            onClick={handleConfirm}
                            style={{
                                width: '100%', padding: '18px', borderRadius: '16px', border: 'none',
                                background: 'linear-gradient(135deg, #10b981 0%, #059669 100%)',
                                color: '#fff', fontSize: '1.2rem', fontWeight: '900', marginBottom: '15px',
                                cursor: 'pointer', textTransform: 'uppercase', letterSpacing: '1px',
                                boxShadow: '0 10px 20px rgba(16, 185, 129, 0.3)'
                            }}
                        >
                            Так, це я (Дозволити)
                        </button>

                        <button
                            onClick={() => { setStatus('error'); setErrorMessage('Вхід заблоковано користувачем.'); }}
                            style={{
                                width: '100%', padding: '18px', borderRadius: '16px', border: 'none',
                                background: '#27272a', color: '#ef4444', fontSize: '1.1rem', fontWeight: '800',
                                cursor: 'pointer', textTransform: 'uppercase', letterSpacing: '1px',
                                transition: 'background 0.2s'
                            }}
                            onMouseOver={(e) => e.currentTarget.style.background = '#3f3f46'}
                            onMouseOut={(e) => e.currentTarget.style.background = '#27272a'}
                        >
                            Ні, заблокувати
                        </button>
                    </>
                )}

                {status === 'loading' && (
                    <>
                        <div style={{
                            fontSize: '4.5rem', marginBottom: '20px', display: 'inline-block',
                            animation: 'spin 1.5s linear infinite'
                        }}>⏳</div>
                        <h2 style={{ color: '#f97316', fontSize: '1.8rem', fontWeight: '900', textTransform: 'uppercase', letterSpacing: '2px' }}>
                            Підтвердження...
                        </h2>
                    </>
                )}

                {status === 'success' && (
                    <>
                        <div style={{ fontSize: '5rem', marginBottom: '15px' }}>✅</div>
                        <h1 style={{ color: '#10b981', fontSize: '2.2rem', fontWeight: '900', marginBottom: '15px', textTransform: 'uppercase', letterSpacing: '2px' }}>
                            Успішно!
                        </h1>
                        <p style={{ color: '#a1a1aa', fontSize: '1.2rem', lineHeight: '1.5' }}>
                            Вхід дозволено. Планшет вже розблоковано. <br/><br/>
                            <span style={{ color: '#fff', fontWeight: 'bold' }}>Можете закрити цю сторінку.</span>
                        </p>
                    </>
                )}

                {status === 'error' && (
                    <>
                        <div style={{ fontSize: '5rem', marginBottom: '15px' }}>❌</div>
                        <h1 style={{ color: '#ef4444', fontSize: '2.2rem', fontWeight: '900', marginBottom: '15px', textTransform: 'uppercase', letterSpacing: '2px' }}>
                            Відмовлено
                        </h1>
                        <p style={{ color: '#a1a1aa', fontSize: '1.2rem', lineHeight: '1.5', background: '#09090b', padding: '15px', borderRadius: '12px', border: '1px dashed #ef4444' }}>
                            {errorMessage}
                        </p>
                    </>
                )}
            </div>

            {/* Стиль для анімацій */}
            <style>
                {`
                    @keyframes spin { 100% { transform: rotate(360deg); } }
                    @keyframes fadeUp { 
                        0% { opacity: 0; transform: translateY(30px); } 
                        100% { opacity: 1; transform: translateY(0); } 
                    }
                `}
            </style>
        </div>
    );
}