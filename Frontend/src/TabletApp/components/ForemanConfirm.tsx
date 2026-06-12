import { useState, useEffect } from 'react';

export default function ForemanConfirm() {
    const [sessionId, setSessionId] = useState<string | null>(null);
    const [status, setStatus] = useState<'prompt' | 'loading' | 'success' | 'error'>('prompt');
    const [errorMessage, setErrorMessage] = useState<string>('');

    // При загрузке страницы достаем session_id из URL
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
            fontFamily: 'sans-serif'
        }}>
            <div style={{
                backgroundColor: '#18181b',
                padding: '40px 20px',
                borderRadius: '24px',
                border: '1px solid #27272a',
                width: '100%',
                maxWidth: '400px',
                textAlign: 'center'
            }}>
                {status === 'prompt' && (
                    <>
                        <div style={{ fontSize: '4rem', marginBottom: '20px' }}>🔐</div>
                        <h1 style={{ fontSize: '1.8rem', marginBottom: '15px' }}>Підтвердження входу</h1>
                        <p style={{ color: '#a1a1aa', fontSize: '1.1rem', marginBottom: '40px', lineHeight: '1.5' }}>
                            Хтось намагається увійти в Панель Бригадира з планшета на виробництві. Це ви?
                        </p>
                        <button
                            onClick={handleConfirm}
                            style={{ width: '100%', padding: '16px', borderRadius: '12px', border: 'none', backgroundColor: '#10b981', color: '#fff', fontSize: '1.2rem', fontWeight: 'bold', marginBottom: '15px', cursor: 'pointer' }}
                        >
                            ТАК, ЦЕ Я (Дозволити)
                        </button>
                        <button
                            onClick={() => { setStatus('error'); setErrorMessage('Вхід скасовано.'); }}
                            style={{ width: '100%', padding: '16px', borderRadius: '12px', border: 'none', backgroundColor: '#ef4444', color: '#fff', fontSize: '1.2rem', fontWeight: 'bold', cursor: 'pointer' }}
                        >
                            НІ, ЗАБЛОКУВАТИ
                        </button>
                    </>
                )}

                {status === 'loading' && (
                    <>
                        <div style={{ fontSize: '3rem', marginBottom: '20px', animation: 'spin 2s linear infinite' }}>⏳</div>
                        <h2 style={{ color: '#f59e0b' }}>Відправка...</h2>
                    </>
                )}

                {status === 'success' && (
                    <>
                        <div style={{ fontSize: '4rem', marginBottom: '20px' }}>✅</div>
                        <h1 style={{ color: '#10b981', marginBottom: '15px' }}>Успішно!</h1>
                        <p style={{ color: '#a1a1aa', fontSize: '1.1rem' }}>
                            Ви можете повернутися до планшета, вхід дозволено. Цю сторінку можна закрити.
                        </p>
                    </>
                )}

                {status === 'error' && (
                    <>
                        <div style={{ fontSize: '4rem', marginBottom: '20px' }}>❌</div>
                        <h1 style={{ color: '#ef4444', marginBottom: '15px' }}>Помилка</h1>
                        <p style={{ color: '#a1a1aa', fontSize: '1.1rem' }}>{errorMessage}</p>
                    </>
                )}
            </div>
        </div>
    );
}