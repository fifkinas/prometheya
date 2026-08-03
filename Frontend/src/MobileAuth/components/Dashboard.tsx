import { useState } from 'react';
import { useAuthStore } from '@/store/useAuthStore';

interface DashboardProps {
    workerName: string;
    workerNumber: string;
    stats: any;
    onPrintClick: () => void;
}

export function Dashboard({ workerName, workerNumber, stats, onPrintClick }: DashboardProps) {
    const [logoutConfirm, setLogoutConfirm] = useState(false);
    const clearAuth = useAuthStore(state => state.clearAuth); // 2. Дістаємо функцію

    const handleLogout = async () => {
        if (!logoutConfirm) {
            setLogoutConfirm(true);
            setTimeout(() => setLogoutConfirm(false), 3000);
            return;
        }
        try {
            await fetch('/api/v1/auth/logout', { method: 'POST', credentials: 'include' });
        } finally {
            clearAuth(); // 3. Миттєво чистимо стан без перезагрузки сторінки!
        }
    };

    return (
        <div className="dashboard-view" style={{ display: 'flex', flexDirection: 'column', minHeight: '100vh', width: '100%', boxSizing: 'border-box' }}>
            <div className="dashboard-header">
                <p className="welcome-subtext">Особистий кабінет</p>
                <h1 className="worker-name">{workerName}</h1>
                <div className="code-badge">ID: {workerNumber}</div>
            </div>

            <div className="stats-container">
                <div className="stat-card main-stat">
                    <span className="stat-label">Сьогодні надруковано</span>
                    <div className="stat-value-row">
                        <span className="stat-number">{stats?.today || '-'}</span>
                        {stats?.trends?.vs_last_active != null && (
                            <span className={`trend-badge ${stats.trends.vs_last_active > 0 ? 'positive' : 'negative'}`}>
                {stats.trends.vs_last_active > 0 ? '↑' : '↓'} {Math.abs(stats.trends.vs_last_active)}%
              </span>
                        )}
                    </div>
                </div>

                <div className="stats-row">
                    <div className="stat-card">
                        <span className="stat-label">Вчора</span>
                        <span className="stat-number small">{stats?.last_active || '-'}</span>
                    </div>

                    <div className="stat-card">
                        <span className="stat-label">Середнє (тиждень)</span>
                        <div className="stat-value-row">
                            <span className="stat-number small">{stats?.week_avg || '-'}</span>
                            {stats?.trends?.vs_week_avg != null && (
                                <span className={`trend-badge ${stats.trends.vs_week_avg > 0 ? 'positive' : 'negative'}`}>
                  {stats.trends.vs_week_avg > 0 ? '↑' : '↓'} {Math.abs(stats.trends.vs_week_avg)}%
                </span>
                            )}
                        </div>
                    </div>
                </div>
            </div>

            <div style={{ marginTop: 'auto', display: 'flex', flexDirection: 'column', alignItems: 'center', width: '100%', paddingBottom: '10px', paddingTop: '30px' }}>
                <button
                    onClick={onPrintClick}
                    style={{
                        width: '100%', maxWidth: '400px', padding: '20px', borderRadius: '16px', background: '#eab308', color: '#000',
                        border: 'none', fontSize: '1.3rem', fontWeight: '900', textTransform: 'uppercase', cursor: 'pointer',
                        boxShadow: '0 10px 30px rgba(234, 179, 8, 0.25)', transition: 'all 0.2s', display: 'flex', justifyContent: 'center', alignItems: 'center', gap: '10px'
                    }}
                    onMouseDown={(e) => e.currentTarget.style.transform = 'scale(0.97)'}
                    onMouseUp={(e) => e.currentTarget.style.transform = 'scale(1)'}
                    onMouseLeave={(e) => e.currentTarget.style.transform = 'scale(1)'}
                >
                    РОЗДРУКУВАТИ ЗАРАЗ
                </button>

                {/* 🔥 РОЗУМНА КНОПКА ВИХОДУ */}
                <button
                    onClick={handleLogout}
                    style={{
                        marginTop: '25px', background: logoutConfirm ? 'rgba(239, 68, 68, 0.1)' : 'transparent',
                        color: logoutConfirm ? '#ef4444' : '#71717a', border: 'none', fontSize: '1rem',
                        fontWeight: '800', cursor: 'pointer', textTransform: 'uppercase', letterSpacing: '1px', transition: 'all 0.2s',
                        display: 'flex', alignItems: 'center', gap: '6px', padding: '10px 20px', borderRadius: '12px'
                    }}
                >
                    {logoutConfirm ? '⚠️ ТОЧНО ВИЙТИ?' : '🚪 Вийти з профілю'}
                </button>
            </div>
        </div>
    );
}