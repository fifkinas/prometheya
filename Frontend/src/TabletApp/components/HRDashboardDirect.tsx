import { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useAuthStore } from '@/store/useAuthStore';
import { useDirectorData } from '@/TabletApp/components/director/useDirectorData';
import HRTab from '@/TabletApp/components/director/HRTab';
import '@/TabletApp/components/DirectorDashboard.scss';

export default function HRDashboardDirect() {
    const navigate = useNavigate();
    const { workerCode, role, isAuthChecking, checkSession, logout } = useAuthStore();
    const [attDate] = useState<string>(new Date().toISOString().split('T')[0]);

    useEffect(() => {
        checkSession().then(() => {
            if (role !== 'hr' && role !== 'super_admin') {
                navigate('/');
            }
        });
    }, [checkSession, role, navigate]);

    const { data: dashboardData, isLoading, isError } = useDirectorData(workerCode, attDate);

    if (isAuthChecking || (isLoading && !dashboardData)) {
        return <div className="full-screen-loader"><div className="loader-spinner">⏳</div></div>;
    }

    return (
        <div className="director-container">
            <header className="director-header">
                <div className="title-block">
                    <h1 style={{ color: '#10b981' }}>HR-ПАНЕЛЬ</h1>
                </div>
                <div style={{ display: 'flex', gap: '10px' }}>
                    <button className="nav-btn" onClick={() => logout()}>🚪 Вийти</button>
                </div>
            </header>

            {isError && <div style={{ color: '#ef4444', textAlign: 'center', marginBottom: '20px', fontWeight: 'bold' }}>⚠️ Втрачено зв'язок із сервером.</div>}

            {dashboardData && <HRTab data={dashboardData} />}
        </div>
    );
}