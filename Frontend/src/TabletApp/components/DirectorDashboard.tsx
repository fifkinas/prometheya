import { useState, useEffect, useCallback } from 'react';
import { useNavigate } from 'react-router-dom';
import { directorApi } from '@/api/director.api';
import { usePersistentState } from '@/hooks/usePersistentState';
import './DirectorDashboard.scss';

import MainTab from './director/MainTab';
import WarehouseTab from './director/WarehouseTab';

export default function DirectorDashboard() {
    const navigate = useNavigate();
    const [adminCode, setAdminCode] = useState<string | null>(null);
    const [isCheckingAuth, setIsCheckingAuth] = useState(true);
    const [isLoading, setIsLoading] = useState(true);
    const [error, setError] = useState<string | null>(null);

    const [activeTab, setActiveTab] = usePersistentState<'main' | 'warehouse'>('director_active_tab', 'main');
    const [attDate, setAttDate] = useState<string>(new Date().toISOString().split('T')[0]);

    // Всі дані лежать тут, щоб не робити 100 стейтів
    // 🔥 ФИКС ТИПОВ ДЛЯ TYPESCRIPT
    const [dashboardData, setDashboardData] = useState<any>({
        liveShifts: [],
        analytics: {
            global_trends: { today: 0, last_3_days: 0, last_7_days: 0 },
            worker_totals: {},
            print_matrix: []
        },
        liveAttendance: [],
        workers: [],
        phasesData: [],
        materials: [],
        specs: []
    });

    const [showSalaryModal, setShowSalaryModal] = useState(false);
    const [salaryStart, setSalaryStart] = useState<string>('');
    const [salaryEnd, setSalaryEnd] = useState<string>('');
    const [isDownloading, setIsDownloading] = useState(false);
    const [salaryError, setSalaryError] = useState<string | null>(null);

    const [rateHigh, setRateHigh] = usePersistentState<number>('director_rate_high', 180);
    const [rateLow, setRateLow] = usePersistentState<number>('director_rate_low', 150);

    useEffect(() => {
        fetch(`/api/v1/auth/check?t=${Date.now()}`, { credentials: 'include', cache: 'no-store' })
            .then(res => res.json())
            .then(data => {
                if (data.status === 'success' && data.role === 'super_admin') {
                    if (!data.has_tg) return window.location.href = "https://t.me/prometeya_auth_Bot";
                    setAdminCode(data.worker_id);
                } else navigate('/');
            })
            .catch(() => navigate('/'))
            .finally(() => setIsCheckingAuth(false));
    }, [navigate]);

    const loadData = useCallback(async () => {
        if (!adminCode) return;
        try {
            const [shiftsRes, analyticsRes, attRes, workersRes, phasesRes, matRes, specRes] = await Promise.all([
                directorApi.getLiveShifts(adminCode), directorApi.getAnalytics(adminCode),
                fetch(`/api/v1/director/shifts/live-attendance?date=${attDate}`, { headers: { 'admin-code': adminCode } }).then(r => r.json()),
                fetch(`/api/v1/admin/leaderboard`, { headers: { 'admin-code': adminCode } }).then(r => r.json()),
                directorApi.getPhasesAnalytics ? directorApi.getPhasesAnalytics(adminCode).catch(() => ({ status: 'error', data: [] })) : Promise.resolve({status: 'error', data: []}),
                fetch(`/api/v1/director/materials`, { headers: { 'admin-code': adminCode } }).then(r => r.json()).catch(() => []),
                fetch(`/api/v1/director/specs`, { headers: { 'admin-code': adminCode } }).then(r => r.json()).catch(() => ({ data: [] }))
            ]);

            setDashboardData({
                liveShifts: shiftsRes.status === 'success' ? shiftsRes.data : [],
                analytics: analyticsRes.status === 'success' ? analyticsRes : null,
                liveAttendance: attRes.status === 'success' ? (attRes.data || []) : [],
                workers: workersRes.status === 'success' ? (workersRes.data || []) : [],
                phasesData: phasesRes.status === 'success' ? (phasesRes.data || []) : [],
                materials: Array.isArray(matRes) ? matRes : [],
                specs: specRes?.status === 'success' ? (specRes.data || []) : []
            });
            setError(null);
        } catch (e) { setError("Втрачено зв'язок із сервером."); }
        finally { setIsLoading(false); }
    }, [adminCode, attDate]);

    useEffect(() => {
        if (adminCode) { setIsLoading(true); loadData(); const interval = setInterval(loadData, 15000); return () => clearInterval(interval); }
    }, [adminCode, loadData]);

    const handleLogout = async () => {
        if (window.confirm("🚪 Вийти?")) { await fetch('/api/v1/auth/logout', { method: 'POST', credentials: 'include' }); window.location.href = '/'; }
    };

    const downloadSalaryReport = async () => {
        setSalaryError(null); if (!salaryStart || !salaryEnd) return setSalaryError("Оберіть дати!");
        setIsDownloading(true);
        try {
            const res = await fetch(`/api/v1/director/export/salary?start_date=${salaryStart}&end_date=${salaryEnd}&rate_high=${rateHigh}&rate_low=${rateLow}`, { headers: { 'admin-code': adminCode! } });
            if (!res.ok) throw new Error((await res.json().catch(() => ({}))).detail || `Немає закритих змін.`);
            const url = window.URL.createObjectURL(await res.blob());
            const link = document.createElement('a'); link.href = url; link.download = `Salary_${salaryStart}_to_${salaryEnd}.xlsx`;
            document.body.appendChild(link); link.click(); link.remove(); setShowSalaryModal(false);
        } catch (e: any) { setSalaryError(`❌ ${e.message}`); } finally { setIsDownloading(false); }
    };

    if (isCheckingAuth || isLoading) return <div className="full-screen-loader"><div className="loader-spinner">⏳</div></div>;

    return (
        <div className="director-container">
            {/* МОДАЛКА ЗАРПЛАТИ (Глобальна) */}
            {showSalaryModal && (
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
                </div>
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
            <div style={{ display: 'flex', gap: '10px', padding: '0 25px 20px 25px', borderBottom: '1px solid #27272a', marginBottom: '25px' }}>
                <button onClick={() => setActiveTab('main')} style={{ background: activeTab === 'main' ? '#eab308' : '#18181b', color: activeTab === 'main' ? '#000' : '#a1a1aa', border: '1px solid #3f3f46', padding: '12px 25px', borderRadius: '12px', fontSize: '1.1rem', fontWeight: 'bold', cursor: 'pointer', transition: '0.2s' }}>📊 Головна</button>
                <button onClick={() => setActiveTab('warehouse')} style={{ background: activeTab === 'warehouse' ? '#3b82f6' : '#18181b', color: activeTab === 'warehouse' ? '#fff' : '#a1a1aa', border: '1px solid #3f3f46', padding: '12px 25px', borderRadius: '12px', fontSize: '1.1rem', fontWeight: 'bold', cursor: 'pointer', transition: '0.2s' }}>📦 Склад (WMS)</button>
            </div>

            {error && <div style={{ color: '#ef4444', textAlign: 'center', marginBottom: '20px', fontWeight: 'bold' }}>⚠️ {error}</div>}

            {/* РЕНДЕР АКТИВНОЇ ВКЛАДКИ */}
            {activeTab === 'main' && <MainTab data={dashboardData} adminCode={adminCode} loadData={loadData} attDate={attDate} setAttDate={setAttDate} rateHigh={rateHigh} setRateHigh={setRateHigh} rateLow={rateLow} setRateLow={setRateLow} />}
            {activeTab === 'warehouse' && <WarehouseTab materials={dashboardData.materials} specs={dashboardData.specs} adminCode={adminCode} loadData={loadData} />}
        </div>
    );
}