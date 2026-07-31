import { useState, useEffect } from 'react';
import { useNavigate } from 'react-router-dom';
import { usePersistentState } from '@/hooks/usePersistentState';
import { useAuthStore } from '@/store/useAuthStore';
import { useDirectorData } from '@/TabletApp/components/director/useDirectorData';
import '@/TabletApp/components/DirectorDashboard.scss';

import MainTab from '@/TabletApp/components/director/MainTab';
import WarehouseTab from '@/TabletApp/components/director/WarehouseTab';
import HRTab from '@/TabletApp/components/director/HRTab';
import BatteriesTab from '@/TabletApp/components/director/BatteriesTab'; // 🔥 Додано імпорт Батарей
import { createPortal } from 'react-dom';

export default function DirectorDashboard() {
    const navigate = useNavigate();

    // Глобальний стан авторизації (Zustand)
    const { workerCode: adminCode, role, hasTg, isAuthChecking, checkSession, logout } = useAuthStore();

    // 🔥 Додано 'batteries' у типи вкладок
    const [activeTab, setActiveTab] = usePersistentState<'main' | 'warehouse' | 'hr' | 'batteries'>('director_active_tab', 'main');
    const [attDate, setAttDate] = useState<string>(new Date().toISOString().split('T')[0]);

    // Чистий імпорт даних через наш хук
    const { data: dashboardData, isLoading: isDataLoading, isError, refetch: loadData } = useDirectorData(adminCode, attDate);

    // Локальні стейти для модалки зарплати
    const [showSalaryModal, setShowSalaryModal] = useState(false);
    const [salaryStart, setSalaryStart] = useState<string>('');
    const [salaryEnd, setSalaryEnd] = useState<string>('');
    const [isDownloading, setIsDownloading] = useState(false);
    const [salaryError, setSalaryError] = useState<string | null>(null);

    const [rateHigh, setRateHigh] = usePersistentState<number>('director_rate_high', 180);
    const [rateLow, setRateLow] = usePersistentState<number>('director_rate_low', 150);

    useEffect(() => {
        checkSession().then(() => {
            if (role !== 'super_admin') navigate('/');
            else if (!hasTg) window.location.href = "https://t.me/prometeya_auth_Bot";
        });
    }, [checkSession, role, hasTg, navigate]);

    const handleLogout = () => {
        if (window.confirm("🚪 Вийти з профілю?")) {
            logout();
        }
    };

    const downloadSalaryReport = async () => {
        setSalaryError(null);
        if (!salaryStart || !salaryEnd) return setSalaryError("Оберіть дати!");
        setIsDownloading(true);
        try {
            const res = await fetch(`/api/v1/director/export/salary?start_date=${salaryStart}&end_date=${salaryEnd}&rate_high=${rateHigh}&rate_low=${rateLow}`, { headers: { 'admin-code': adminCode! } });
            if (!res.ok) throw new Error((await res.json().catch(() => ({}))).detail || `Немає закритих змін.`);

            const url = window.URL.createObjectURL(await res.blob());
            const link = document.createElement('a');
            link.href = url;
            link.download = `Salary_${salaryStart}_to_${salaryEnd}.xlsx`;
            document.body.appendChild(link);
            link.click();
            link.remove();
            window.URL.revokeObjectURL(url);
            setShowSalaryModal(false);
        } catch (e: any) {
            setSalaryError(`❌ ${e.message}`);
        } finally {
            setIsDownloading(false);
        }
    };

    if (isAuthChecking || (isDataLoading && !dashboardData)) {
        return <div className="full-screen-loader"><div className="loader-spinner">⏳</div></div>;
    }

    return (
        <div className="director-container">
            {/* МОДАЛКА ЗАРПЛАТИ (PORTAL) */}
            {showSalaryModal && createPortal(
                <div className="modal-overlay" onClick={() => setShowSalaryModal(false)}>
                    <div className="modal-content" style={{textAlign: 'center', border: '1px solid #10b981'}} onClick={e => e.stopPropagation()}>
                        <div style={{ fontSize: '3rem', marginBottom: '10px' }}>💰</div><h2 style={{ color: '#fff', marginTop: 0 }}>Розрахунок ЗП</h2>
                        <p style={{ color: '#a1a1aa', marginBottom: '25px', fontSize: '0.9rem' }}>Використовуються ставки ({rateHigh}₴ / {rateLow}₴)</p>
                        {salaryError && <div style={{ background: 'rgba(239, 68, 68, 0.1)', color: '#ef4444', padding: '12px', borderRadius: '8px', marginBottom: '20px' }}>{salaryError}</div>}
                        <div style={{ display: 'flex', flexDirection: 'column', gap: '15px', marginBottom: '25px' }}>
                            <div style={{ textAlign: 'left' }}><span className="modal-label">ВІД:</span><input type="date" className="modal-input" value={salaryStart} onChange={e => { setSalaryStart(e.target.value); setSalaryError(null); }} /></div>
                            <div style={{ textAlign: 'left' }}><span className="modal-label">ДО:</span><input type="date" className="modal-input" value={salaryEnd} onChange={e => { setSalaryEnd(e.target.value); setSalaryError(null); }} /></div>
                        </div>
                        <button onClick={downloadSalaryReport} disabled={isDownloading} className="action-btn" style={{ background: '#10b981', width: '100%', padding: '15px', marginBottom: '10px' }}>{isDownloading ? '⏳ ФОРМУВАННЯ...' : 'ЗАВАНТАЖИТИ EXCEL'}</button>
                    </div>
                </div>,
                document.body
            )}

            <header className="director-header" style={{ borderBottom: 'none', paddingBottom: 0 }}>
                <div className="title-block"><h1>КОМАНДНИЙ ЦЕНТР</h1></div>
                <div style={{ display: 'flex', gap: '12px', flexWrap: 'wrap' }}>
                    <button className="nav-btn" onClick={() => navigate('/foreman-dashboard')} style={{ borderColor: '#3b82f6', color: '#3b82f6' }}>👷 Панель Бригадира</button>
                    <button className="nav-btn" style={{ borderColor: '#10b981', color: '#10b981' }} onClick={() => setShowSalaryModal(true)}>💰 Зарплата</button>
                    <button className="nav-btn" onClick={handleLogout}>🚪 Вийти</button>
                </div>
            </header>

            {/* ВКЛАДКИ */}
            <div style={{ display: 'flex', gap: '10px', padding: '0 25px 20px 25px', borderBottom: '1px solid #27272a', marginBottom: '25px', overflowX: 'auto' }}>
                <button onClick={() => setActiveTab('main')} style={{ background: activeTab === 'main' ? '#eab308' : '#18181b', color: activeTab === 'main' ? '#000' : '#a1a1aa', border: '1px solid #3f3f46', padding: '12px 25px', borderRadius: '12px', fontSize: '1.1rem', fontWeight: 'bold', cursor: 'pointer', transition: '0.2s', whiteSpace: 'nowrap' }}>📊 Головна</button>
                <button onClick={() => setActiveTab('warehouse')} style={{ background: activeTab === 'warehouse' ? '#3b82f6' : '#18181b', color: activeTab === 'warehouse' ? '#fff' : '#a1a1aa', border: '1px solid #3f3f46', padding: '12px 25px', borderRadius: '12px', fontSize: '1.1rem', fontWeight: 'bold', cursor: 'pointer', transition: '0.2s', whiteSpace: 'nowrap' }}>📦 Склад (WMS)</button>
                <button onClick={() => setActiveTab('hr')} style={{ background: activeTab === 'hr' ? '#8b5cf6' : '#18181b', color: activeTab === 'hr' ? '#fff' : '#a1a1aa', border: '1px solid #3f3f46', padding: '12px 25px', borderRadius: '12px', fontSize: '1.1rem', fontWeight: 'bold', cursor: 'pointer', transition: '0.2s', whiteSpace: 'nowrap' }}>📅 HR-Календар</button>
                {/* 🔥 Додана кнопка Батарей */}
                <button onClick={() => setActiveTab('batteries')} style={{ background: activeTab === 'batteries' ? '#eab308' : '#18181b', color: activeTab === 'batteries' ? '#000' : '#a1a1aa', border: '1px solid #3f3f46', padding: '12px 25px', borderRadius: '12px', fontSize: '1.1rem', fontWeight: 'bold', cursor: 'pointer', transition: '0.2s', whiteSpace: 'nowrap' }}>🔋 Батареї</button>
            </div>

            {isError && <div style={{ color: '#ef4444', textAlign: 'center', marginBottom: '20px', fontWeight: 'bold' }}>⚠️ Втрачено зв'язок із сервером.</div>}

            {/* РЕНДЕР АКТИВНОЇ ВКЛАДКИ */}
            {activeTab === 'main' && dashboardData && <MainTab data={dashboardData} adminCode={adminCode!} loadData={loadData} attDate={attDate} setAttDate={setAttDate} rateHigh={rateHigh} setRateHigh={setRateHigh} rateLow={rateLow} setRateLow={setRateLow} />}
            {activeTab === 'warehouse' && dashboardData && <WarehouseTab materials={dashboardData.materials} specs={dashboardData.specs} adminCode={adminCode!} loadData={loadData} />}
            {activeTab === 'hr' && dashboardData && <HRTab data={dashboardData} />}
            {/* 🔥 Рендер вкладки Батарей */}
            {activeTab === 'batteries' && <BatteriesTab adminCode={adminCode!} />}
        </div>
    );
}