import { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useMutation, useQuery } from '@tanstack/react-query';
import { usePersistentState } from '@/hooks/usePersistentState';
import { useAuthStore } from '@/store/useAuthStore';
import { directorApi } from '@/api/director.api';
import { useDirectorData } from '@/TabletApp/components/director/useDirectorData';
import { useProtectedRoute } from '@/features/auth/hooks/useProtectedRoute';

import { Button, Card, FullScreenLoader, Input, Modal, TabPanel, Tabs, useConfirm } from '@/components/ui';

import MainTab from '@/TabletApp/components/director/widgets/MainTab.tsx';
import WarehouseTab from '@/TabletApp/components/director/WarehouseTab';
import HRTab from '@/TabletApp/components/director/HRTab';
import BatteriesTab from '@/TabletApp/components/director/BatteriesTab';
import PrintPanel from '@/features/staff/PrintPanel';
import RegisterWorkerPanel from '@/features/staff/RegisterWorkerPanel';

import { directorKeys } from '@/api/queryKeys';

type TabId = 'main' | 'warehouse' | 'hr' | 'batteries' | 'audit' | 'staff' | 'print';

const TABS = [
    { id: 'main', label: '📊 Головна' },
    { id: 'warehouse', label: '📦 Склад' },
    { id: 'hr', label: '📅 HR-Календар' },
    { id: 'batteries', label: '🔋 Батареї' },
    { id: 'staff', label: '➕ Штат' },
    { id: 'print', label: '🖨 Друк' },
    { id: 'audit', label: '🛡️ Журнал' },
];

function AuditTab() {
    const { data: logs = [] } = useQuery({
        queryKey: directorKeys.actionLogs(),
        queryFn: () => directorApi.getActionLogs(),
    });

    return (
        <Card padding="md" className="mx-auto max-w-[800px]">
            <h2 className="mb-4 border-b border-line pb-2.5 text-lg font-black uppercase text-info">
                🛡️ Журнал дій (Останні 50)
            </h2>
            {logs.length === 0 ? (
                <div className="text-ink-subtle p-5 text-center">Історія порожня</div>
            ) : (
                <div className="flex flex-col gap-2">
                    {logs.map((log) => (
                        <div key={log.id} className={`bg-canvas p-3 rounded-lg border-l-4 ${log.action === 'Видалення' ? 'border-danger' : 'border-info'}`}>
                            <div className="flex justify-between mb-1">
                                <span className="text-ink font-bold">👤 {log.admin}</span>
                                <span className="text-ink-muted text-xs">{log.time}</span>
                            </div>
                            <div className="text-ink-muted text-sm leading-relaxed">{log.desc}</div>
                        </div>
                    ))}
                </div>
            )}
        </Card>
    );
}

export default function DirectorDashboard() {
    const navigate = useNavigate();

    const { isLoading: isAuthChecking, workerCode: adminCode } = useProtectedRoute(['super_admin']);
    const { clearAuth } = useAuthStore();
    const confirm = useConfirm();

    const [activeTab, setActiveTab] = usePersistentState<TabId>('director_active_tab', 'main');
    const [attDate, setAttDate] = useState<string>(new Date().toISOString().split('T')[0]);

    const { data: dashboardData, isLoading: isDataLoading, isError, refetch: loadData } = useDirectorData(adminCode || '', attDate);

    const [showSalaryModal, setShowSalaryModal] = useState(false);
    const [salaryStart, setSalaryStart] = useState<string>('');
    const [salaryEnd, setSalaryEnd] = useState<string>('');
    const [salaryError, setSalaryError] = useState<string | null>(null);
    const [rateHigh, setRateHigh] = usePersistentState<number>('director_rate_high', 180);
    const [rateLow, setRateLow] = usePersistentState<number>('director_rate_low', 150);

    const handleLogout = async () => {
        const ok = await confirm({ title: 'Вийти з профілю?', confirmLabel: 'Вийти', danger: true });
        if (ok) clearAuth();
    };

    const salaryExport = useMutation({
        mutationFn: () => directorApi.exportSalary(salaryStart, salaryEnd, rateHigh, rateLow),
        onSuccess: () => setShowSalaryModal(false),
        onError: (error: Error) => setSalaryError(`❌ ${error.message || 'Немає закритих змін.'}`),
    });

    const downloadSalaryReport = () => {
        setSalaryError(null);
        if (!salaryStart || !salaryEnd) {
            setSalaryError('Оберіть дати!');
            return;
        }
        salaryExport.mutate();
    };

    if (isAuthChecking || (isDataLoading && !dashboardData)) {
        return <FullScreenLoader label="Завантажуємо панель" />;
    }

    return (
        <div className="min-h-screen w-full overflow-x-hidden bg-canvas px-3 py-3 text-ink md:px-8 md:py-5">
            {/* Раніше це був власний портал з підкладкою: без Escape, без пастки
                фокуса й без role="dialog". Примітив дає все це безкоштовно. */}
            <Modal
                isOpen={showSalaryModal}
                onClose={() => setShowSalaryModal(false)}
                title="💰 Розрахунок ЗП"
                description={`Ставки: ${rateHigh}₴ / ${rateLow}₴`}
                size="sm"
                footer={
                    <Button
                        variant="success"
                        size="lg"
                        className="w-full"
                        onClick={downloadSalaryReport}
                        isLoading={salaryExport.isPending}
                    >
                        ЗАВАНТАЖИТИ EXCEL
                    </Button>
                }
            >
                {salaryError && (
                    <div role="alert" className="mb-5 rounded-lg border border-danger/30 bg-danger/15 p-3 text-danger">
                        {salaryError}
                    </div>
                )}

                <div className="flex flex-col gap-4">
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
            </Modal>

            <header className="mb-4 flex flex-col gap-4 border-b border-line pb-4 md:mb-6 md:flex-row md:items-center md:justify-between">
                <h1 className="m-0 text-center text-2xl font-black uppercase tracking-tight text-accent-text md:text-left">
                    КОМАНДНИЙ ЦЕНТР
                </h1>
                <div className="flex flex-wrap gap-2">
                    <Button variant="outline" size="sm" onClick={() => navigate('/foreman-dashboard')} className="border-info text-info hover:border-info">👷 Бригадир</Button>
                    <Button variant="outline" size="sm" onClick={() => setShowSalaryModal(true)} className="border-success text-success hover:border-success">💰 Зарплата</Button>
                    <Button variant="secondary" size="sm" onClick={handleLogout}>🚪 Вийти</Button>
                </div>
            </header>

            {/* Примітив Tabs існував із Фази 4, але не був підключений ніде —
                смуга вкладок тут була просто рядком кнопок. Тепер це справжні
                role="tab" зі стрілками, Home/End і зв'язком із панеллю. */}
            <Tabs
                className="mb-6"
                active={activeTab}
                onChange={(id) => setActiveTab(id as TabId)}
                tabs={TABS}
            />

            {isError && <div className="text-danger text-center mb-5 font-bold">⚠️ Втрачено зв'язок із сервером.</div>}

            <TabPanel id="main" active={activeTab}>
                {dashboardData && <MainTab data={dashboardData} loadData={loadData} attDate={attDate} setAttDate={setAttDate} rateHigh={rateHigh} setRateHigh={setRateHigh} rateLow={rateLow} setRateLow={setRateLow} />}
            </TabPanel>
            <TabPanel id="warehouse" active={activeTab}>
                {dashboardData && <WarehouseTab materials={dashboardData.materials} specs={dashboardData.specs} loadData={loadData} />}
            </TabPanel>
            <TabPanel id="hr" active={activeTab}>
                {dashboardData && <HRTab data={dashboardData} />}
            </TabPanel>
            <TabPanel id="batteries" active={activeTab}><BatteriesTab /></TabPanel>
            <TabPanel id="staff" active={activeTab}><RegisterWorkerPanel /></TabPanel>
            {/* adminCode is the director's own табельний номер — PrintPanel only
                uses it to gate the workers query, same as the foreman panel. */}
            <TabPanel id="print" active={activeTab}><PrintPanel foremanCode={adminCode || ''} /></TabPanel>
            <TabPanel id="audit" active={activeTab}><AuditTab /></TabPanel>
        </div>
    );
}