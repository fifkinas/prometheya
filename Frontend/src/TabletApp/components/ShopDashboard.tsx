import { useState, useEffect } from 'react';
import { useNavigate } from 'react-router-dom';

export default function ShopDashboard() {
    const navigate = useNavigate();
    const [leaders, setLeaders] = useState<{name: string, amount: number}[]>([]);
    const [time, setTime] = useState(new Date());

    // 1. Годинник реального часу
    useEffect(() => {
        const timer = setInterval(() => setTime(new Date()), 1000);
        return () => clearInterval(timer);
    }, []);

    // 2. Завантаження даних лідерів (кожні 10 сек)
    useEffect(() => {
        const fetchData = async () => {
            try {
                // Перевірка авторизації (Телевізор теж має бути авторизований один раз)
                const authRes = await fetch(`/api/v1/auth/check?t=${Date.now()}`, { credentials: 'include' });
                const authData = await authRes.json();

                if (authData.status === 'success') {
                    // Беремо дані з аналітики Директора
                    const leadRes = await fetch('/api/v1/director/analytics', { headers: { 'admin-code': authData.worker_id } });
                    const leadData = await leadRes.json();

                    if (leadData.status === 'success' && leadData.worker_totals) {
                        // Конвертуємо об'єкт { "Іван Іванов": 150 } в масив і сортуємо
                        const sorted = Object.entries(leadData.worker_totals)
                            .map(([name, amount]) => ({ name, amount: amount as number }))
                            .sort((a, b) => b.amount - a.amount);

                        setLeaders(sorted);
                    }
                } else {
                    navigate('/');
                }
            } catch (e) {
                console.error("Помилка завантаження лідерборду", e);
            }
        };

        fetchData();
        const interval = setInterval(fetchData, 10000);
        return () => clearInterval(interval);
    }, [navigate]);

    // Стилізація для Топ-3
    const getMedal = (index: number) => {
        if (index === 0) return '🥇';
        if (index === 1) return '🥈';
        if (index === 2) return '🥉';
        return `#${index + 1}`;
    };

    const getCardStyle = (index: number) => {
        if (index === 0) return { border: '4px solid #eab308', background: 'rgba(234, 179, 8, 0.15)', color: '#eab308' };
        if (index === 1) return { border: '3px solid #9ca3af', background: 'rgba(156, 163, 175, 0.15)', color: '#9ca3af' };
        if (index === 2) return { border: '3px solid #b45309', background: 'rgba(180, 83, 9, 0.15)', color: '#b45309' };
        return { border: '2px solid #27272a', background: '#121214', color: '#fff' };
    };

    return (
        <div style={{ backgroundColor: '#000', minHeight: '100vh', color: '#fff', padding: '40px', boxSizing: 'border-box', display: 'flex', flexDirection: 'column', fontFamily: 'system-ui, sans-serif' }}>

            {/* ШАПКА ДАШБОРДУ */}
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '50px', borderBottom: '3px solid #27272a', paddingBottom: '25px' }}>
                <h1 style={{ fontSize: '4.5rem', margin: 0, fontWeight: '900', color: '#fff', textTransform: 'uppercase', letterSpacing: '3px' }}>
                    🏭 PROMETHEYA <span style={{ color: '#10b981' }}>LIVE</span>
                </h1>
                <div style={{ textAlign: 'right' }}>
                    <div style={{ fontSize: '4.5rem', fontWeight: '900', color: '#3b82f6', lineHeight: 1 }}>
                        {time.toLocaleTimeString('uk-UA', { hour: '2-digit', minute: '2-digit', second: '2-digit' })}
                    </div>
                    <div style={{ fontSize: '2rem', color: '#a1a1aa', fontWeight: 'bold', marginTop: '10px', textTransform: 'uppercase' }}>
                        {time.toLocaleDateString('uk-UA', { weekday: 'long', day: 'numeric', month: 'long' })}
                    </div>
                </div>
            </div>

            {/* ЛІДЕРБОРД */}
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(500px, 1fr))', gap: '35px', flex: 1, alignContent: 'start' }}>
                {leaders.length === 0 ? (
                    <div style={{ fontSize: '3rem', color: '#71717a', textAlign: 'center', width: '100%', marginTop: '150px', fontWeight: 'bold' }}>
                        ⏳ Очікування виробітку...
                    </div>
                ) : (
                    leaders.map((worker, idx) => {
                        const style = getCardStyle(idx);
                        // Розділяємо ім'я та прізвище для гарного відображення
                        const nameParts = worker.name.split(' ');
                        const shortName = nameParts.length >= 2 ? `${nameParts[0]} ${nameParts[1]}` : worker.name;

                        return (
                            <div key={worker.name} style={{ ...style, borderRadius: '30px', padding: '35px', display: 'flex', alignItems: 'center', justifyContent: 'space-between', boxShadow: idx < 3 ? `0 15px 50px ${style.background}` : 'none', transition: 'all 0.5s ease' }}>

                                <div style={{ display: 'flex', alignItems: 'center', gap: '30px' }}>
                                    <div style={{ fontSize: '5rem', fontWeight: '900', width: '100px', textAlign: 'center', lineHeight: 1 }}>
                                        {getMedal(idx)}
                                    </div>
                                    <div>
                                        <div style={{ fontSize: '3rem', fontWeight: '900', textTransform: 'uppercase', lineHeight: 1.1 }}>
                                            {shortName}
                                        </div>
                                    </div>
                                </div>

                                <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', background: '#09090b', padding: '20px 40px', borderRadius: '25px', border: `3px solid ${style.color}` }}>
                                    <span style={{ fontSize: '4.5rem', fontWeight: '900', lineHeight: 1 }}>{worker.amount}</span>
                                    <span style={{ fontSize: '1.5rem', fontWeight: 'bold', textTransform: 'uppercase', color: '#a1a1aa', marginTop: '5px' }}>шт.</span>
                                </div>

                            </div>
                        );
                    })
                )}
            </div>
        </div>
    );
}