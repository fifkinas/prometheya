import { useState, useEffect, useCallback } from 'react';
import { useNavigate } from 'react-router-dom';
import { directorApi } from '@/api/director.api';
import type { ShiftLiveStatus, DirectorAnalytics, LiveAttendanceRow } from '@/api/director.api';
import './DirectorDashboard.scss';

const StatusBadge = ({ status }: { status: string }) => {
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

export default function DirectorDashboard() {
    const navigate = useNavigate();

    // 🔥 Auth State (АВТОРИЗАЦІЯ)
    const [adminCode, setAdminCode] = useState<string | null>(null);
    const [isCheckingAuth, setIsCheckingAuth] = useState(true);

    // Data State
    const [liveShifts, setLiveShifts] = useState<ShiftLiveStatus[]>([]);
    const [analytics, setAnalytics] = useState<DirectorAnalytics | null>(null);
    const [liveAttendance, setLiveAttendance] = useState<LiveAttendanceRow[]>([]);

    // UI State
    const [isLoading, setIsLoading] = useState(true);
    const [error, setError] = useState<string | null>(null);

    // 1. ПЕРЕВІРКА ДОСТУПУ
    useEffect(() => {
        fetch(`/api/v1/auth/check?t=${Date.now()}`, { credentials: 'include', cache: 'no-store' })
            .then(res => res.json())
            .then(data => {
                if (data.status === 'success' && data.role === 'super_admin') {
                    setAdminCode(data.worker_id); // Зберігаємо ID директора
                } else {
                    alert('⛔ У доступі відмовлено: Тільки для Директора.');
                    navigate('/');
                }
            })
            .catch(() => {
                alert("Помилка з'єднання з сервером.");
                navigate('/');
            })
            .finally(() => {
                setIsCheckingAuth(false);
            });
    }, [navigate]);

    // 2. ЗАВАНТАЖЕННЯ ДАНИХ (Використовує adminCode)
    const loadData = useCallback(async () => {
        if (!adminCode) return;

        try {
            const [shiftsRes, analyticsRes, attRes] = await Promise.all([
                directorApi.getLiveShifts(adminCode),
                directorApi.getAnalytics(adminCode),
                directorApi.getLiveAttendance(adminCode)
            ]);

            if (shiftsRes.status === 'success') setLiveShifts(shiftsRes.data);
            if (analyticsRes.status === 'success') setAnalytics(analyticsRes);
            if (attRes.status === 'success') setLiveAttendance(attRes.data);

            setError(null);
        } catch (e) {
            console.error("Помилка завантаження даних директора", e);
            setError("Втрачено зв'язок із сервером. Дані можуть бути неактуальними. Очікування відновлення мережі...");
        } finally {
            setIsLoading(false);
        }
    }, [adminCode]);

    // 3. ІНТЕРВАЛ ОНОВЛЕННЯ
    useEffect(() => {
        if (adminCode) {
            setIsLoading(true);
            loadData();
            const interval = setInterval(loadData, 15000);
            return () => clearInterval(interval);
        }
    }, [adminCode, loadData]);

    if (isCheckingAuth || isLoading) {
        return (
            <div className="full-screen-loader">
                <div className="loader-spinner">⏳</div>
                <div className="loader-text">{isCheckingAuth ? "Перевірка доступу..." : "Аналіз даних підприємства..."}</div>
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

            {error && (
                <div style={{ background: 'rgba(239, 68, 68, 0.1)', border: '1px solid #ef4444', color: '#ef4444', padding: '15px', borderRadius: '12px', marginBottom: '25px', textAlign: 'center', fontWeight: 'bold' }}>
                    ⚠️ {error}
                </div>
            )}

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

            {/* ОСНОВНИЙ КОНТЕНТ */}
            <section className="content-grid">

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
                                    <StatusBadge status={shift.status} />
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

                <div className="panel" style={{ gridColumn: '1 / -1' }}>
                    <h2 className="panel-title"><span>👥</span> Жива Явка та Розбіжності</h2>

                    {liveAttendance.length === 0 ? (
                        <div style={{ textAlign: 'center', color: '#71717a', padding: '40px', fontSize: '1.2rem' }}>
                            Ще жоден бригадир не відмітив явку.
                        </div>
                    ) : (
                        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(350px, 1fr))', gap: '20px' }}>
                            {liveAttendance.map((worker, idx) => (
                                <div key={idx} style={{
                                    background: '#09090b',
                                    border: `1px solid ${worker.has_conflict ? '#ef4444' : '#27272a'}`,
                                    borderRadius: '16px',
                                    padding: '20px',
                                    boxShadow: worker.has_conflict ? '0 0 15px rgba(239, 68, 68, 0.15)' : 'none',
                                    transition: 'all 0.3s'
                                }}>
                                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', marginBottom: '15px' }}>
                                        <div>
                                            <div style={{ fontSize: '1.2rem', fontWeight: '900', color: '#fff' }}>{worker.worker_name}</div>
                                            <div style={{ color: '#eab308', fontSize: '0.9rem', fontWeight: 'bold', marginTop: '4px' }}>{worker.specialization}</div>
                                        </div>
                                        {worker.has_conflict && <span className="badge" style={{ background: '#ef4444', color: '#fff', fontSize: '0.8rem' }}>⚠️ КОНФЛІКТ</span>}
                                    </div>

                                    <div style={{ display: 'flex', flexDirection: 'column', gap: '8px' }}>
                                        {worker.marks.map((mark, mIdx) => (
                                            <div key={mIdx} style={{
                                                display: 'flex', justifyContent: 'space-between', alignItems: 'center',
                                                background: '#18181b', padding: '12px 15px', borderRadius: '12px',
                                                borderLeft: `4px solid ${mark.is_present ? '#10b981' : '#ef4444'}`
                                            }}>
                                                <div style={{ display: 'flex', flexDirection: 'column' }}>
                                                    <span style={{ color: '#a1a1aa', fontSize: '0.85rem', fontWeight: 'bold', textTransform: 'uppercase' }}>Бригадир:</span>
                                                    <span style={{ color: '#fff', fontSize: '1rem', fontWeight: '600' }}>{mark.foreman}</span>
                                                </div>
                                                <div style={{ textAlign: 'right' }}>
                                                    <span style={{ fontWeight: '900', fontSize: '1.1rem', color: mark.is_present ? '#10b981' : '#ef4444' }}>
                                                        {mark.is_present ? `Є (${mark.hours}г ${mark.minutes}хв)` : 'ВІДСУТНІЙ'}
                                                    </span>
                                                </div>
                                            </div>
                                        ))}
                                    </div>
                                </div>
                            ))}
                        </div>
                    )}
                </div>

            </section>
        </div>
    );
}