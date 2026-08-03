import { useState } from 'react';
import { useAuthStore } from '@/store/useAuthStore';
import { useDirectorData } from '@/TabletApp/components/director/useDirectorData';
import { useProtectedRoute } from '@/features/auth/hooks/useProtectedRoute';
import HRTab from '@/TabletApp/components/director/HRTab';
import '@/TabletApp/components/DirectorDashboard.scss';

export default function HRDashboardDirect() {
    // 1. Вся защита в одной строке! Передаем роли, которым сюда можно.
    const { isLoading: isAuthChecking, workerCode } = useProtectedRoute(['hr', 'super_admin']);

    // 2. Берем новую функцию выхода из стора
    const { clearAuth } = useAuthStore();

    const [attDate] = useState<string>(new Date().toISOString().split('T')[0]);
    const { data: dashboardData, isLoading: isDataLoading, isError } = useDirectorData(workerCode, attDate);

    // Пока проверяем авторизацию или грузим данные — показываем лоадер
    if (isAuthChecking || (isDataLoading && !dashboardData)) {
        return <div className="full-screen-loader"><div className="loader-spinner">⏳</div></div>;
    }

    return (
        <div className="director-container">
            <header className="director-header">
                <div className="title-block">
                    <h1 style={{ color: '#10b981' }}>HR-ПАНЕЛЬ</h1>
                </div>
                <div style={{ display: 'flex', gap: '10px' }}>
                    <button className="nav-btn" onClick={() => clearAuth()}>🚪 Вийти</button>
                </div>
            </header>

            {isError && <div style={{ color: '#ef4444', textAlign: 'center', marginBottom: '20px', fontWeight: 'bold' }}>⚠️ Втрачено зв'язок із сервером.</div>}

            {dashboardData && <HRTab data={dashboardData} />}
        </div>
    );
}