import { useState, useEffect } from 'react';
import { useNavigate } from 'react-router-dom';
import { createPortal } from 'react-dom';
import { usePersistentState } from '@/hooks/usePersistentState';
import { useAuthStore } from '@/store/useAuthStore';
import { useDirectorData } from '@/TabletApp/components/director/useDirectorData';
import { useProtectedRoute } from '@/features/auth/hooks/useProtectedRoute';

import { Button } from '@/components/ui/Button';
import { Input } from '@/components/ui/Input';

import MainTab from '@/TabletApp/components/director/MainTab';
import WarehouseTab from '@/TabletApp/components/director/WarehouseTab';
import HRTab from '@/TabletApp/components/director/HRTab';
import BatteriesTab from '@/TabletApp/components/director/BatteriesTab';

import '@/TabletApp/components/DirectorDashboard.scss';

// Временно оставляем здесь, но позже вынесем в отдельный файл
function AuditTab({ adminCode }: { adminCode: string }) {
    const [logs, setLogs] = useState<any[]>([]);

    useEffect(() => {
        fetch('/api/v1/director/action-logs', { headers: { 'admin-code': adminCode } })
            .then(res => res.json())
            .then(d => setLogs(d.data || []));
    }, [adminCode]);

    return (
        <div className="panel max-w-[800px] mx-auto">
            <h2 className="panel-title text-blue-500">🛡️ Журнал дій (Останні 50)</h2>
            {logs.length === 0 ? (
                <div className="text-[#71717a] p-5 text-center">Історія порожня</div>
            ) : (
                <div className="flex flex-col gap-2">
                    {logs.map((log, i) => (
                        <div key={i} className={`bg-[#121214] p-3 rounded-lg border-l-4 ${log.action === 'Видалення' ? 'border-red-500' : 'border-blue-500'}`}>
                            <div className="flex justify-between mb-1">
                                <span className="text-white font-bold">👤 {log.admin}</span>
                                <span className="text-[#a1a1aa] text-xs">{log.time}</span>
                            </div>
                            <div className="text-[#a1a1aa] text-sm leading-relaxed">{log.desc}</div>
                        </div>
                    ))}
                </div>
            )}
        </div>
    );
}

export default function DirectorDashboard() {
    const navigate = useNavigate();

    // 1. Вся защита сессии теперь здесь!
    const { isLoading: isAuthChecking, workerCode: adminCode } = useProtectedRoute(['super_admin']);
    const { clearAuth } = useAuthStore();

    const [activeTab, setActiveTab] = usePersistentState<'main' | 'warehouse' | 'hr' | 'batteries' | 'audit'>('director_active_tab', 'main');
    const [attDate, setAttDate] = useState<string>(new Date().toISOString().split('T')[0]);

    const { data: dashboardData, isLoading: isDataLoading, isError, refetch: loadData } = useDirectorData(adminCode || '', attDate);

    const [showSalaryModal, setShowSalaryModal] = useState(false);
    const [salaryStart, setSalaryStart] = useState<string>('');
    const [salaryEnd, setSalaryEnd] = useState<string>('');
    const [isDownloading, setIsDownloading] = useState(false);
    const [salaryError, setSalaryError] = useState<string | null>(null);
    const [rateHigh, setRateHigh] = usePersistentState<number>('director_rate_high', 180);
    const [rateLow, setRateLow] = usePersistentState<number>('director_rate_low', 150);

    const handleLogout = () => { if (window.confirm("🚪 Вийти з профілю?")) clearAuth(); };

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
            {showSalaryModal && createPortal(
                <div className="modal-overlay" onClick={() => setShowSalaryModal(false)}>
                    <div className="modal-content border border-[#10b981]" onClick={e => e.stopPropagation()}>
                        <div className="text-5xl mb-2 text-center">💰</div>
                        <h2 className="text-white mt-0 text-center text-xl font-black uppercase">Розрахунок ЗП</h2>
                        <p className="text-[#a1a1aa] mb-6 text-sm text-center">({rateHigh}₴ / {rateLow}₴)</p>

                        {salaryError && (
                            <div className="bg-red-500/10 text-red-500 p-3 rounded-lg mb-5 border border-red-500/30">
                                {salaryError}
                            </div>
                        )}

                        <div className="flex flex-col gap-4 mb-6">
                            <Input
                                label="ВІД:"
                                type="date"
                                value={salaryStart}
                                onChange={e => { setSalaryStart(e.target.value); setSalaryError(null); }}
                            />
                            <Input
                                label="ДО:"
                                type="date"
                                value={salaryEnd}
                                onChange={e => { setSalaryEnd(e.target.value); setSalaryError(null); }}
                            />
                        </div>

                        <Button
                            variant="success"
                            size="lg"
                            className="w-full"
                            onClick={downloadSalaryReport}
                            isLoading={isDownloading}
                        >
                            ЗАВАНТАЖИТИ EXCEL
                        </Button>
                    </div>
                </div>, document.body
            )}

            <header className="director-header">
                <div className="title-block"><h1>КОМАНДНИЙ ЦЕНТР</h1></div>
                <div className="flex gap-2 flex-wrap">
                    <Button variant="outline" size="sm" onClick={() => navigate('/foreman-dashboard')} className="border-blue-500 text-blue-500 hover:text-blue-500">👷 Бригадир</Button>
                    <Button variant="outline" size="sm" onClick={() => setShowSalaryModal(true)} className="border-emerald-500 text-emerald-500 hover:text-emerald-500">💰 Зарплата</Button>
                    <Button variant="secondary" size="sm" onClick={handleLogout}>🚪 Вийти</Button>
                </div>
            </header>

            <div className="tabs-container">
                <Button variant={activeTab === 'main' ? 'primary' : 'secondary'} size="sm" onClick={() => setActiveTab('main')}>📊 Головна</Button>
                <Button variant={activeTab === 'warehouse' ? 'primary' : 'secondary'} size="sm" onClick={() => setActiveTab('warehouse')}>📦 Склад</Button>
                <Button variant={activeTab === 'hr' ? 'primary' : 'secondary'} size="sm" onClick={() => setActiveTab('hr')}>📅 HR-Календар</Button>
                <Button variant={activeTab === 'batteries' ? 'primary' : 'secondary'} size="sm" onClick={() => setActiveTab('batteries')}>🔋 Батареї</Button>
                <Button variant={activeTab === 'audit' ? 'primary' : 'secondary'} size="sm" onClick={() => setActiveTab('audit')}>🛡️ Журнал</Button>
            </div>

            {isError && <div className="text-red-500 text-center mb-5 font-bold">⚠️ Втрачено зв'язок із сервером.</div>}

            {activeTab === 'main' && dashboardData && <MainTab data={dashboardData} adminCode={adminCode!} loadData={loadData} attDate={attDate} setAttDate={setAttDate} rateHigh={rateHigh} setRateHigh={setRateHigh} rateLow={rateLow} setRateLow={setRateLow} />}
            {activeTab === 'warehouse' && dashboardData && <WarehouseTab materials={dashboardData.materials} specs={dashboardData.specs} adminCode={adminCode!} loadData={loadData} />}
            {activeTab === 'hr' && dashboardData && <HRTab data={dashboardData} />}
            {activeTab === 'batteries' && <BatteriesTab adminCode={adminCode!} />}
            {activeTab === 'audit' && <AuditTab adminCode={adminCode!} />}
        </div>
    );
}