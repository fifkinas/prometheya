import { useState, useEffect } from 'react';
import { useNavigate } from 'react-router-dom';
import { usePersistentState } from '@/hooks/usePersistentState';
import { useAuthStore } from '@/store/useAuthStore';
import { useDirectorData } from '@/TabletApp/components/director/useDirectorData';
import '@/TabletApp/components/DirectorDashboard.scss';

import MainTab from '@/TabletApp/components/director/MainTab';
import WarehouseTab from '@/TabletApp/components/director/WarehouseTab';
import HRTab from '@/TabletApp/components/director/HRTab';
import BatteriesTab from '@/TabletApp/components/director/BatteriesTab';
import { createPortal } from 'react-dom';

// 🔥 КОМПОНЕНТ АУДИТУ
function AuditTab({ adminCode }: { adminCode: string }) {
    const [logs, setLogs] = useState<any[]>([]);
    useEffect(() => {
        fetch('/api/v1/director/action-logs', { headers: { 'admin-code': adminCode } })
            .then(res => res.json()).then(d => setLogs(d.data || []));
    }, [adminCode]);

    return (
        <div className="panel" style={{ maxWidth: '800px', margin: '0 auto' }}>
            <h2 className="panel-title" style={{ color: '#3b82f6' }}>🛡️ Журнал дій (Останні 50)</h2>
            {logs.length === 0 ? <div style={{ color: '#71717a', padding: '20px', textAlign: 'center' }}>Історія порожня</div> : (
                <div style={{ display: 'flex', flexDirection: 'column', gap: '8px' }}>
                    {logs.map((log, i) => (
                        <div key={i} style={{ background: '#121214', padding: '12px 15px', borderRadius: '8px', borderLeft: `3px solid ${log.action === 'Видалення' ? '#ef4444' : '#3b82f6'}` }}>
                            <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: '6px' }}>
                                <span style={{ color: '#fff', fontWeight: 'bold' }}>👤 {log.admin}</span>
                                <span style={{ color: '#a1a1aa', fontSize: '0.8rem' }}>{log.time}</span>
                            </div>
                            <div style={{ color: '#a1a1aa', fontSize: '0.9rem', lineHeight: '1.4' }}>{log.desc}</div>
                        </div>
                    ))}
                </div>
            )}
        </div>
    );
}

export default function DirectorDashboard() {
    const navigate = useNavigate();
    const { workerCode: adminCode, role, hasTg, isAuthChecking, checkSession, logout } = useAuthStore();

    // 🔥 ДОДАНО ВКЛАДКУ 'audit'
    const [activeTab, setActiveTab] = usePersistentState<'main' | 'warehouse' | 'hr' | 'batteries' | 'audit'>('director_active_tab', 'main');
    const [attDate, setAttDate] = useState<string>(new Date().toISOString().split('T')[0]);

    const { data: dashboardData, isLoading: isDataLoading, isError, refetch: loadData } = useDirectorData(adminCode, attDate);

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

    const handleLogout = () => { if (window.confirm("🚪 Вийти з профілю?")) logout(); };

    const downloadSalaryReport = async () => {
        setSalaryError(null);
        if (!salaryStart || !salaryEnd) return setSalaryError("Оберіть дати!");
        setIsDownloading(true);
        try {
            const res = await fetch(`/api/v1/director/export/salary?start_date=${salaryStart}&end_date=${salaryEnd}&rate_high=${rateHigh}&rate_low=${rateLow}`, { headers: { 'admin-code': adminCode! } });
            if (!res.ok) throw new Error((await res.json().catch(() => ({}))).detail || `Немає закритих змін.`);
            const url = window.URL.createObjectURL(await res.blob());
            const link = document.createElement('a'); link.href = url; link.download = `Salary_${salaryStart}_to_${salaryEnd}.xlsx`;
            document.body.appendChild(link); link.click(); link.remove(); window.URL.revokeObjectURL(url);
            setShowSalaryModal(false);
        } catch (e: any) { setSalaryError(`❌ ${e.message}`); } finally { setIsDownloading(false); }
    };

    if (isAuthChecking || (isDataLoading && !dashboardData)) return <div className="full-screen-loader"><div className="loader-spinner">⏳</div></div>;

    const TabBtn = ({ id, icon, label }: any) => (
        <button onClick={() => setActiveTab(id)} style={{ flexShrink: 0, background: activeTab === id ? '#eab308' : '#18181b', color: activeTab === id ? '#000' : '#a1a1aa', border: '1px solid #3f3f46', padding: '10px 20px', borderRadius: '10px', fontSize: '0.95rem', fontWeight: 'bold', cursor: 'pointer', transition: '0.2s' }}>
            {icon} {label}
        </button>
    );

    return (
        <div className="director-container">
            {showSalaryModal && createPortal(
                <div className="modal-overlay" onClick={() => setShowSalaryModal(false)}>
                    <div className="modal-content" style={{textAlign: 'center', border: '1px solid #10b981'}} onClick={e => e.stopPropagation()}>
                        <div style={{ fontSize: '3rem', marginBottom: '10px' }}>💰</div><h2 style={{ color: '#fff', marginTop: 0 }}>Розрахунок ЗП</h2>
                        <p style={{ color: '#a1a1aa', marginBottom: '25px', fontSize: '0.9rem' }}>({rateHigh}₴ / {rateLow}₴)</p>
                        {salaryError && <div style={{ background: 'rgba(239, 68, 68, 0.1)', color: '#ef4444', padding: '12px', borderRadius: '8px', marginBottom: '20px' }}>{salaryError}</div>}
                        <div style={{ display: 'flex', flexDirection: 'column', gap: '15px', marginBottom: '25px' }}>
                            <div style={{ textAlign: 'left' }}><span className="modal-label">ВІД:</span><input type="date" className="modal-input" value={salaryStart} onChange={e => { setSalaryStart(e.target.value); setSalaryError(null); }} /></div>
                            <div style={{ textAlign: 'left' }}><span className="modal-label">ДО:</span><input type="date" className="modal-input" value={salaryEnd} onChange={e => { setSalaryEnd(e.target.value); setSalaryEnd(null); }} /></div>
                        </div>
                        <button onClick={downloadSalaryReport} disabled={isDownloading} className="action-btn" style={{ background: '#10b981', width: '100%', padding: '15px' }}>{isDownloading ? '⏳ ФОРМУВАННЯ...' : 'ЗАВАНТАЖИТИ EXCEL'}</button>
                    </div>
                </div>, document.body
            )}

            <header className="director-header">
                <div className="title-block"><h1>КОМАНДНИЙ ЦЕНТР</h1></div>
                <div style={{ display: 'flex', gap: '10px', flexWrap: 'wrap' }}>
                    <button className="nav-btn" onClick={() => navigate('/foreman-dashboard')} style={{ borderColor: '#3b82f6', color: '#3b82f6' }}>👷 Бригадир</button>
                    <button className="nav-btn" style={{ borderColor: '#10b981', color: '#10b981' }} onClick={() => setShowSalaryModal(true)}>💰 Зарплата</button>
                    <button className="nav-btn" onClick={handleLogout}>🚪 Вийти</button>
                </div>
            </header>

            {/* Мобільний скрол для вкладок */}
            <div className="tabs-container">
                <TabBtn id="main" icon="📊" label="Головна" />
                <TabBtn id="warehouse" icon="📦" label="Склад" />
                <TabBtn id="hr" icon="📅" label="HR-Календар" />
                <TabBtn id="batteries" icon="🔋" label="Батареї" />
                <TabBtn id="audit" icon="🛡️" label="Журнал" /> {/* 🔥 НОВА ВКЛАДКА */}
            </div>

            {isError && <div style={{ color: '#ef4444', textAlign: 'center', marginBottom: '20px', fontWeight: 'bold' }}>⚠️ Втрачено зв'язок із сервером.</div>}

            {activeTab === 'main' && dashboardData && <MainTab data={dashboardData} adminCode={adminCode!} loadData={loadData} attDate={attDate} setAttDate={setAttDate} rateHigh={rateHigh} setRateHigh={setRateHigh} rateLow={rateLow} setRateLow={setRateLow} />}
            {activeTab === 'warehouse' && dashboardData && <WarehouseTab materials={dashboardData.materials} specs={dashboardData.specs} adminCode={adminCode!} loadData={loadData} />}
            {activeTab === 'hr' && dashboardData && <HRTab data={dashboardData} />}
            {activeTab === 'batteries' && <BatteriesTab adminCode={adminCode!} />}
            {activeTab === 'audit' && <AuditTab adminCode={adminCode!} />}
        </div>
    );
}