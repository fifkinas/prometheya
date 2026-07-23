import { useState, useEffect } from 'react';
import { useNavigate } from 'react-router-dom';
import { directorApi } from '@/api/director.api';
import type { ShiftLiveStatus, DirectorAnalytics } from '@/api/director.api';
import './DirectorDashboard.scss'; // 🔥 Підключаємо наш преміальний стиль

export default function DirectorDashboard() {
    const navigate = useNavigate();
    const [liveShifts, setLiveShifts] = useState<ShiftLiveStatus[]>([]);
    const [analytics, setAnalytics] = useState<DirectorAnalytics | null>(null);
    const [isLoading, setIsLoading] = useState(true);

    const loadData = async () => {
        try {
            const [shiftsRes, analyticsRes] = await Promise.all([
                directorApi.getLiveShifts(),
                directorApi.getAnalytics()
            ]);
            if (shiftsRes.status === 'success') setLiveShifts(shiftsRes.data);
            if (analyticsRes.status === 'success') setAnalytics(analyticsRes);
        } catch (e) {
            console.error("Помилка завантаження даних директора", e);
        } finally {
            setIsLoading(false);
        }
    };

    useEffect(() => {
        loadData();
        const interval = setInterval(loadData, 15000); // Автооновлення 15 сек
        return () => clearInterval(interval);
    }, []);

    const renderStatusBadge = (status: string) => {
        switch (status) {
            case 'closed':
            case 'exported':
                return <span className="badge success">✅ Здано</span>;
            case 'draft':
                return <span className="badge warning">✍️ Чернетка</span>;
            default:
                return <span className="badge neutral">⏳ Не починав</span>;
        }
    };

    if (isLoading) {
        return (
            <div className="full-screen-loader">
                <div className="loader-spinner">⏳</div>
                <div className="loader-text">Аналіз даних підприємства...</div>
            </div>
        );
    }

    return (
        <div className="director-container">

            {/* ШАПКА */}
            <header className="director-header">
                <div className="title-block">
                    <h1>КОМАНДНИЙ ЦЕНТР ДИРЕКТОРА</h1>
                    <p>Онлайн моніторинг виробництва та аналітика виробітку</p>
                </div>
                <button className="nav-btn" onClick={() => navigate('/')}>
                    ← Вийти
                </button>
            </header>

            {/* ВІДЖЕТИ МЕТРИК */}
            <section className="metrics-grid">
                <div className="metric-card">
                    <span className="metric-title">Надруковано сьогодні</span>
                    <h2 className="metric-value today">{analytics?.global_trends.today || 0} <span>шт.</span></h2>
                </div>
                <div className="metric-card">
                    <span className="metric-title">За останні 3 дні</span>
                    <h2 className="metric-value days3">{analytics?.global_trends.last_3_days || 0} <span>шт.</span></h2>
                </div>
                <div className="metric-card">
                    <span className="metric-title">За тиждень (7 днів)</span>
                    <h2 className="metric-value days7">{analytics?.global_trends.last_7_days || 0} <span>шт.</span></h2>
                </div>
            </section>

            {/* ОСНОВНИЙ КОНТЕНТ (2 Колонки) */}
            <section className="content-grid">

                {/* ЛІВА КОЛОНКА: Статуси Змін */}
                <div className="panel">
                    <h2 className="panel-title"><span>📋</span> Статуси бригадирів (Сьогодні)</h2>

                    <div className="shift-list">
                        {liveShifts.map((shift) => (
                            <div key={shift.foreman_id} className="list-item">
                                <div className="item-info">
                                    <div className="name">{shift.foreman_name}</div>
                                    <div className="subtext">
                                        {shift.submitted_at !== '-' ? `Звіт здано о ${shift.submitted_at}` : 'Звіт ще не сформовано'}
                                    </div>
                                </div>
                                <div className="item-actions">
                                    {renderStatusBadge(shift.status)}
                                    {shift.shift_id && (
                                        <button
                                            className="action-btn"
                                            onClick={() => navigate(`/read-only-shift/${shift.shift_id}`)}
                                        >
                                            👁️ Перегляд
                                        </button>
                                    )}
                                </div>
                            </div>
                        ))}
                        {liveShifts.length === 0 && <div className="subtext">Бригадирів не знайдено</div>}
                    </div>
                </div>

                {/* ПРАВА КОЛОНКА: Матриця Друку */}
                <div className="panel">
                    <h2 className="panel-title"><span>🖨️</span> Матриця друку (Сьогодні)</h2>

                    <div className="matrix-list">
                        {analytics?.print_matrix && analytics.print_matrix.length > 0 ? (
                            analytics.print_matrix.map((item, idx) => (
                                <div key={idx} className="matrix-card">
                                    <div className="matrix-header">
                                        <span className="author">👤 {item.author}</span>
                                        <span className="total">Всього: {item.total_by_author} шт.</span>
                                    </div>
                                    <div className="matrix-details">
                                        {item.printed_for.map((targetInfo, tIdx) => (
                                            <div key={tIdx} className="target-row">
                                                <span>↳ для {targetInfo.target}</span>
                                                <span className="amount">{targetInfo.amount} шт.</span>
                                            </div>
                                        ))}
                                    </div>
                                </div>
                            ))
                        ) : (
                            <div style={{ textAlign: 'center', color: '#71717a', padding: '40px', fontSize: '1.2rem' }}>
                                Сьогодні ще ніхто нічого не друкував
                            </div>
                        )}
                    </div>
                </div>

            </section>
        </div>
    );
}