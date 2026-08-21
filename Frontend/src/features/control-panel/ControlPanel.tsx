import { useState } from 'react';
import {
    AlertTriangle,
    Banknote,
    BatteryCharging,
    CalendarDays,
    LayoutDashboard,
    Package,
    Printer,
    Settings,
    ShieldCheck,
    User,
    Users,
} from 'lucide-react';
import { useMutation, useQuery } from '@tanstack/react-query';
import { usePersistentState } from '@/hooks/usePersistentState';
import { directorApi } from '@/api/director.api';
import { useDirectorData } from '@/features/control-panel/sections/useDirectorData';
import { useManagementSession } from '@/features/auth/hooks/useManagementSession';
import { useLogout } from '@/features/auth/hooks/useLogout';

import {
    Button,
    Card,
    ConnectionBadge,
    EmptyState,
    FullScreenLoader,
    Input,
    Modal,
    TabPanel,
} from '@/components/ui';
import AppShell from '@/components/layout/AppShell';
import type { NavItem } from '@/components/layout/types';

import MainTab from '@/features/control-panel/sections/widgets/MainTab.tsx';
import WarehouseTab from '@/features/control-panel/sections/WarehouseTab';
import HRTab from '@/features/control-panel/sections/HRTab';
import BatteriesTab from '@/features/control-panel/sections/BatteriesTab';
import QualityTab from '@/features/control-panel/sections/QualityTab';
import PrintersTab from '@/features/control-panel/sections/PrintersTab';
import PrintPanel from '@/features/staff/PrintPanel';
import RegisterWorkerPanel from '@/features/staff/RegisterWorkerPanel';
import ArchivedWorkersPanel from '@/features/staff/ArchivedWorkersPanel';

import { directorKeys } from '@/api/queryKeys';
import { todayLocalISO } from '@/lib/date';
import { systemRoleLabel } from '@/lib/roles';

type TabId = 'main' | 'quality' | 'warehouse' | 'hr' | 'batteries' | 'audit' | 'staff' | 'print';

// One nav config drives the sidebar (≥768) and the TopBar tab strip (<768).
// The permission on each item only hides the section from the chrome — the
// server still enforces on every request behind it.
const NAV: NavItem[] = [
    { id: 'main', label: 'Огляд', icon: LayoutDashboard, permission: 'view_all_logs' },
    { id: 'quality', label: 'Якість', icon: AlertTriangle, permission: 'view_all_logs' },
    { id: 'warehouse', label: 'Склад', icon: Package, permission: 'view_warehouse' },
    { id: 'hr', label: 'HR-календар', icon: CalendarDays, permission: 'view_all_logs' },
    { id: 'batteries', label: 'Батареї', icon: BatteryCharging, permission: 'view_all_logs' },
    { id: 'staff', label: 'Штат', icon: Users, permission: 'register_workers' },
    { id: 'print', label: 'Друк', icon: Printer, permission: 'print_labels' },
    { id: 'printers', label: 'Принтери', icon: Settings, permission: 'manage_system' },
    { id: 'audit', label: 'Журнал', icon: ShieldCheck, permission: 'manage_system' },
];

function AuditTab() {
    const { data: logs = [] } = useQuery({
        queryKey: directorKeys.actionLogs(),
        queryFn: () => directorApi.getActionLogs(),
    });

    return (
        <Card padding="md" className="mx-auto max-w-[800px]">
            <h2 className="mb-4 flex items-center gap-2 border-b border-line pb-2.5 text-lg font-semibold text-info">
                <ShieldCheck size={20} aria-hidden="true" />
                Журнал дій (Останні 50)
            </h2>
            {logs.length === 0 ? (
                <EmptyState
                    icon={<ShieldCheck size={20} aria-hidden="true" />}
                    title="Журнал порожній"
                />
            ) : (
                <div className="flex flex-col gap-2">
                    {logs.map((log) => (
                        <div
                            key={log.id}
                            className={`bg-canvas p-3 rounded-md border-l-4 ${log.action === 'Видалення' ? 'border-danger' : 'border-info'}`}
                        >
                            <div className="flex justify-between mb-1">
                                <span className="text-ink inline-flex items-center gap-1.5 font-semibold">
                                    <User size={14} aria-hidden="true" />
                                    {log.admin}
                                </span>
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

export default function ControlPanel() {
    // Gate on the permission, not a role list: re-listing roles here is the
    // documented bug that once locked the actual director out of this screen.
    const {
        isLoading: isAuthChecking,
        isReady,
        workerId: adminCode,
        role,
        permissions,
    } = useManagementSession('access_control_panel');
    const logout = useLogout();

    const [storedTab, setActiveTab] = usePersistentState<TabId>('director_active_tab', 'main');
    const [attDate, setAttDate] = useState<string>(todayLocalISO());
    // Persisted, like the salary rates: it is a standing preference about how
    // this director wants to read the day, not a per-visit choice. Off by
    // default — an unsubmitted shift is the foreman's, not the board's.
    const [showDrafts, setShowDrafts] = usePersistentState<boolean>('director_show_drafts', false);

    const {
        data: dashboardData,
        isLoading: isDataLoading,
        isError,
        isLive,
        dataUpdatedAt,
        refetch: loadData,
    } = useDirectorData(adminCode || '', attDate, showDrafts);

    // The persisted tab may name a section this session cannot see (e.g.
    // «Журнал» remembered from before manage_system was revoked) — fall back
    // to the first visible section rather than an empty panel.
    const visibleNav = NAV.filter(
        (item) => !item.permission || permissions.includes(item.permission),
    );
    const activeTab: TabId = visibleNav.some((item) => item.id === storedTab)
        ? storedTab
        : ((visibleNav[0]?.id ?? 'main') as TabId);

    const userName =
        dashboardData?.workers.find((w) => w.unique_code === adminCode)?.full_name ?? '';

    const [showSalaryModal, setShowSalaryModal] = useState(false);
    const [salaryStart, setSalaryStart] = useState<string>('');
    const [salaryEnd, setSalaryEnd] = useState<string>('');
    const [salaryError, setSalaryError] = useState<string | null>(null);
    const [rateHigh, setRateHigh] = usePersistentState<number>('director_rate_high', 180);
    const [rateLow, setRateLow] = usePersistentState<number>('director_rate_low', 150);

    const salaryExport = useMutation({
        mutationFn: () => directorApi.exportSalary(salaryStart, salaryEnd, rateHigh, rateLow),
        onSuccess: () => setShowSalaryModal(false),
        onError: (error: Error) => setSalaryError(error.message || 'Немає закритих змін.'),
    });

    const downloadSalaryReport = () => {
        setSalaryError(null);
        if (!salaryStart || !salaryEnd) {
            setSalaryError('Оберіть дати!');
            return;
        }
        salaryExport.mutate();
    };

    if (isAuthChecking || !isReady || (isDataLoading && !dashboardData)) {
        return <FullScreenLoader label="Завантажуємо панель" />;
    }

    // Every panel below is gated on `dashboardData`, so a FAILED first fetch
    // used to render the whole chrome around nothing at all: sidebar, title,
    // blank page, no explanation and no way to try again. Later failures are
    // different — the cached data stays on screen and ConnectionBadge in the
    // header says the link is stale.
    if (!dashboardData) {
        return (
            <div className="flex min-h-screen items-center justify-center bg-canvas p-6">
                <Card padding="md" className="w-full max-w-md">
                    <EmptyState
                        icon={<AlertTriangle size={20} aria-hidden="true" />}
                        title="Не вдалося завантажити панель"
                        description="Немає зв'язку із сервером. Перевірте мережу та спробуйте ще раз."
                        action={
                            <Button variant="primary" onClick={() => loadData()}>
                                Спробувати ще раз
                            </Button>
                        }
                    />
                </Card>
            </div>
        );
    }

    return (
        <AppShell
            nav={NAV}
            active={activeTab}
            onSelect={(id) => setActiveTab(id as TabId)}
            title={NAV.find((n) => n.id === activeTab)?.label ?? 'Панель керування'}
            actions={
                <>
                    <ConnectionBadge isLive={isLive} isError={isError} updatedAt={dataUpdatedAt} />
                    {activeTab === 'main' && permissions.includes('download_excel') && (
                        <Button
                            variant="secondary"
                            size="sm"
                            onClick={() => setShowSalaryModal(true)}
                        >
                            <Banknote size={16} aria-hidden="true" />
                            Зарплата
                        </Button>
                    )}
                </>
            }
            userName={userName}
            roleLabel={systemRoleLabel(role)}
            onLogout={() => void logout()}
            permissions={permissions}
        >
            {/* This used to be its own portal with a backdrop: no Escape, no focus
                trap and no role="dialog". The primitive gives all of that for free. */}
            <Modal
                isOpen={showSalaryModal}
                onClose={() => setShowSalaryModal(false)}
                title={
                    <span className="inline-flex items-center gap-2">
                        <Banknote size={16} aria-hidden="true" />
                        Розрахунок ЗП
                    </span>
                }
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
                        Завантажити Excel
                    </Button>
                }
            >
                {salaryError && (
                    <div
                        role="alert"
                        className="mb-5 rounded-lg border border-danger/30 bg-danger/15 p-3 text-danger"
                    >
                        {salaryError}
                    </div>
                )}

                <div className="flex flex-col gap-4">
                    <Input
                        label="Від:"
                        type="date"
                        value={salaryStart}
                        onChange={(e) => {
                            setSalaryStart(e.target.value);
                            setSalaryError(null);
                        }}
                    />
                    <Input
                        label="До:"
                        type="date"
                        value={salaryEnd}
                        onChange={(e) => {
                            setSalaryEnd(e.target.value);
                            setSalaryError(null);
                        }}
                    />
                </div>
            </Modal>

            <TabPanel id="main" active={activeTab}>
                {dashboardData && (
                    <MainTab
                        data={dashboardData}
                        live={isLive}
                        canGrantElite={permissions.includes('manage_system')}
                        viewerRole={role || ''}
                        viewerCode={adminCode ?? null}
                        loadData={loadData}
                        attDate={attDate}
                        setAttDate={setAttDate}
                        showDrafts={showDrafts}
                        setShowDrafts={setShowDrafts}
                        rateHigh={rateHigh}
                        setRateHigh={setRateHigh}
                        rateLow={rateLow}
                        setRateLow={setRateLow}
                    />
                )}
            </TabPanel>
            <TabPanel id="quality" active={activeTab}>
                <QualityTab canManage={permissions.includes('manage_system')} />
            </TabPanel>
            <TabPanel id="warehouse" active={activeTab}>
                {dashboardData && (
                    <WarehouseTab
                        materials={dashboardData.materials}
                        specs={dashboardData.specs}
                        loadData={loadData}
                        permissions={permissions}
                    />
                )}
            </TabPanel>
            <TabPanel id="hr" active={activeTab}>
                {dashboardData && (
                    <HRTab
                        data={dashboardData}
                        showDrafts={showDrafts}
                        // The same day the whole panel is showing. The picker in
                        // «Огляд» and the one in the calendar are two views of
                        // one piece of state — a director who changes the date
                        // here finds the counters above already agreeing.
                        attDate={attDate}
                        setAttDate={setAttDate}
                        canDownload={permissions.includes('download_excel')}
                        viewerRole={role || ''}
                    />
                )}
            </TabPanel>
            <TabPanel id="batteries" active={activeTab}>
                <BatteriesTab />
            </TabPanel>
            <TabPanel id="staff" active={activeTab}>
                <div className="flex flex-col gap-6">
                    <RegisterWorkerPanel />
                    {/* The archive sits under the form that fills it: a number
                        refused as «закріплений за…» is answered here, and
                        nowhere else. Only whoever may archive people sees it —
                        the HR manager, who adds people but does not remove
                        them, does not. */}
                    {permissions.includes('delete_workers') && <ArchivedWorkersPanel />}
                </div>
            </TabPanel>
            {/* adminCode is the director's own payroll number -- PrintPanel only
                uses it to gate the workers query, same as the foreman panel. */}
            <TabPanel id="print" active={activeTab}>
                <PrintPanel foremanCode={adminCode || ''} permissions={permissions} />
            </TabPanel>
            <TabPanel id="printers" active={activeTab}>
                <PrintersTab />
            </TabPanel>
            <TabPanel id="audit" active={activeTab}>
                <AuditTab />
            </TabPanel>
        </AppShell>
    );
}
