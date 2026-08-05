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
    const clearAuth = useAuthStore(state => state.clearAuth);

    const handleLogout = async () => {
        if (!logoutConfirm) {
            setLogoutConfirm(true);
            setTimeout(() => setLogoutConfirm(false), 3000);
            return;
        }
        try {
            await fetch('/api/v1/auth/logout', { method: 'POST', credentials: 'include' });
        } finally {
            clearAuth();
        }
    };

    return (
        <div className="flex flex-col min-h-screen w-full box-border dashboard-view">
            <div className="dashboard-header">
                <p className="welcome-subtext">З поверненням,</p>
                <h1 className="worker-name">{workerName}</h1>
                <div className="code-badge">ID: {workerNumber}</div>
            </div>

            <div className="stats-container">
                <div className="stat-card main-stat">
                    <span className="stat-label">ЕТИКЕТОК ЗА СЬОГОДНІ</span>
                    <div className="stat-value-row">
                        <span className="stat-number">{stats?.today || '-'}</span>
                        {stats?.trends?.vs_last_active != null && (
                            <span className={`trend-badge ${stats.trends.vs_last_active > 0 ? 'positive' : 'negative'}`}>
                                {stats.trends.vs_last_active > 0 ? '▲' : '▼'} {Math.abs(stats.trends.vs_last_active)}%
                            </span>
                        )}
                    </div>
                </div>
                <div className="stats-row">
                    <div className="stat-card">
                        <span className="stat-label">МИНУЛА ЗМІНА</span>
                        <span className="stat-number small">{stats?.last_active || '-'}</span>
                    </div>
                    <div className="stat-card">
                        <span className="stat-label">СЕРЕДНЄ (7 ДНІВ)</span>
                        <div className="stat-value-row">
                            <span className="stat-number small">{stats?.week_avg || '-'}</span>
                            {stats?.trends?.vs_week_avg != null && (
                                <span className={`trend-badge ${stats.trends.vs_week_avg > 0 ? 'positive' : 'negative'}`}>
                                    {stats.trends.vs_week_avg > 0 ? '▲' : '▼'} {Math.abs(stats.trends.vs_week_avg)}%
                                </span>
                            )}
                        </div>
                    </div>
                </div>
            </div>

            {/* Блок с кнопками полностью на Tailwind */}
            <div className="mt-auto flex flex-col items-center w-full pb-2.5 pt-7">
                <button
                    onClick={onPrintClick}
                    className="w-full max-w-[400px] p-5 rounded-2xl bg-[#eab308] text-black border-none text-[1.3rem] font-black uppercase cursor-pointer shadow-[0_10px_30px_rgba(234,179,8,0.25)] transition-all duration-200 active:scale-95 flex justify-center items-center gap-2.5"
                >
                    ДРУК ЕТИКЕТКИ
                </button>

                <button
                    onClick={handleLogout}
                    className={`mt-6 border-none text-base font-extrabold cursor-pointer uppercase tracking-wide transition-all duration-200 flex items-center gap-1.5 px-5 py-2.5 rounded-xl ${
                        logoutConfirm ? 'bg-red-500/10 text-red-500' : 'bg-transparent text-[#71717a]'
                    }`}
                >
                    {logoutConfirm ? 'ВИЙТИ?' : 'ВИЙТИ З АКАУНТА'}
                </button>
            </div>
        </div>
    );
}