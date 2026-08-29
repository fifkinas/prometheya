import { useEffect, useState } from 'react';
import { AlertTriangle, Banknote, Search } from 'lucide-react';
import { useMutation } from '@tanstack/react-query';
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

import GlobalSearch, { type SearchTarget } from '@/features/control-panel/GlobalSearch';
import MyProfileModal from '@/features/profile/MyProfileModal';
import { NAV, type TabId } from '@/features/control-panel/nav';

import MainTab from '@/features/control-panel/sections/widgets/MainTab.tsx';
import WarehouseTab from '@/features/control-panel/sections/WarehouseTab';
import BatteriesTab from '@/features/control-panel/sections/BatteriesTab';
import QualityTab from '@/features/control-panel/sections/QualityTab';
import PrintersTab from '@/features/control-panel/sections/PrintersTab';
import AudioTab from '@/features/control-panel/sections/AudioTab';
import PeopleTab from '@/features/control-panel/sections/people/PeopleTab';
import PaymentsTab from '@/features/control-panel/sections/PaymentsTab';
import PrintPanel from '@/features/staff/PrintPanel';
import AuditTab from '@/features/control-panel/sections/widgets/AuditTab';
import SalaryRunsList from '@/features/control-panel/sections/widgets/SalaryRunsList';

import { todayLocalISO } from '@/lib/date';
import { systemRoleLabel } from '@/lib/roles';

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
        : (visibleNav[0]?.id ?? 'main');

    const userName =
        dashboardData?.workers.find((w) => w.unique_code === adminCode)?.full_name ?? '';

    // Nine sections and, until now, a search box inside exactly one of them.
    // Finding a battery, a material, a post or a printer meant knowing which
    // section holds it — knowledge about how this panel is built rather than
    // about the plant (C-13).
    const [searchOpen, setSearchOpen] = useState(false);
    const [profileOpen, setProfileOpen] = useState(false);
    // A person the palette asked «Люди» to open. Put back to null every time
    // the palette opens, so asking for the same person twice still reads as a
    // change down in the section.
    const [focusWorkerId, setFocusWorkerId] = useState<number | null>(null);
    const openSearch = () => {
        setFocusWorkerId(null);
        setSearchOpen(true);
    };

    // Ctrl+K on the desktop panel, ⌘K on a Mac. The button beside the search
    // is not a nicety: this screen is also opened on a tablet, where there is
    // no shortcut to press and no way to discover that one exists.
    useEffect(() => {
        const onKeyDown = (event: KeyboardEvent) => {
            if (event.key.toLowerCase() !== 'k' || !(event.ctrlKey || event.metaKey)) return;
            event.preventDefault();
            setFocusWorkerId(null);
            setSearchOpen(true);
        };
        window.addEventListener('keydown', onKeyDown);
        return () => window.removeEventListener('keydown', onKeyDown);
    }, []);

    const goToHit = (target: SearchTarget) => {
        setActiveTab(target.section);
        setFocusWorkerId(target.workerId ?? null);
    };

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
                /* One row, one height, one gap. The three used to be dropped
                   straight into the bar's own `gap-1`, so a 36px button, a bare
                   line of text and a second button sat 4px apart with nothing
                   lining up — the badge in particular read as a caption on the
                   button beside it rather than as the connection state. */
                <div className="flex items-center gap-2">
                    {/* Below `sm` the two words go and the icons stay, at 44px
                        instead of 36. Three labelled controls and a menu do not
                        fit beside a title on a 390px phone, and of the two ways
                        to lose that fight — dropping a control or dropping its
                        label — only one keeps the screen usable. Each keeps its
                        name for a screen reader. */}
                    <Button
                        variant="secondary"
                        size="sm"
                        onClick={openSearch}
                        aria-label="Пошук"
                        className="px-3 sm:px-4"
                    >
                        <Search size={16} aria-hidden="true" />
                        <span className="hidden sm:inline">Пошук</span>
                        {/* The hint, not the control: a tablet has no Ctrl. */}
                        <span className="ml-1 hidden rounded border border-line px-1.5 text-xs font-semibold text-ink-muted md:inline">
                            Ctrl+K
                        </span>
                    </Button>
                    <ConnectionBadge isLive={isLive} isError={isError} updatedAt={dataUpdatedAt} />
                    {/* export_salary, not download_excel: payroll is the one
                        export with a right of its own since the audit — a
                        foreman holds download_excel and has no business with
                        what his colleagues earn (M-4). */}
                    {/* On «Оплати» too since 28.08.2026: the rate editor moved
                        there, and changing a rate is the moment somebody wants
                        the payroll workbook it will apply to. */}
                    {(activeTab === 'main' || activeTab === 'payments') &&
                        permissions.includes('export_salary') && (
                            <Button
                                variant="secondary"
                                size="sm"
                                onClick={() => setShowSalaryModal(true)}
                                aria-label="Зарплата"
                                className="px-3 sm:px-4"
                            >
                                <Banknote size={16} aria-hidden="true" />
                                <span className="hidden sm:inline">Зарплата</span>
                            </Button>
                        )}
                </div>
            }
            userName={userName}
            roleLabel={systemRoleLabel(role)}
            onLogout={() => void logout()}
            onOpenProfile={() => setProfileOpen(true)}
            permissions={permissions}
        >
            {/* Owned here rather than by the shell: `components/` does not
                import from `features/`, so the shell only raises the event. */}
            {profileOpen && <MyProfileModal onClose={() => setProfileOpen(false)} />}

            <GlobalSearch
                isOpen={searchOpen}
                onClose={() => setSearchOpen(false)}
                workers={dashboardData.workers}
                materials={dashboardData.materials}
                permissions={permissions}
                onGo={goToHit}
            />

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

                {/* Mounted with the modal, so the list is fetched when it is
                    opened and not on every panel load. The rates above are
                    this browser's; these are the plant's (audit H-2). */}
                <SalaryRunsList />
            </Modal>

            <TabPanel id="main" active={activeTab}>
                {dashboardData && (
                    <MainTab
                        data={dashboardData}
                        live={isLive}
                        canManageSystem={permissions.includes('manage_system')}
                        canAssignRoles={permissions.includes('assign_roles')}
                        canOverrideAttendance={permissions.includes('override_attendance')}
                        canEditContacts={permissions.includes('register_workers')}
                        canSeePay={permissions.includes('export_salary')}
                        canArchive={permissions.includes('archive_workers')}
                        canDelete={permissions.includes('delete_workers')}
                        goToJournal={() => setActiveTab('audit')}
                        viewerRole={role || ''}
                        viewerCode={adminCode ?? null}
                        loadData={loadData}
                        attDate={attDate}
                        setAttDate={setAttDate}
                        showDrafts={showDrafts}
                        setShowDrafts={setShowDrafts}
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
            <TabPanel id="batteries" active={activeTab}>
                <BatteriesTab />
            </TabPanel>
            <TabPanel id="people" active={activeTab}>
                {dashboardData && (
                    <PeopleTab
                        workers={dashboardData.workers}
                        liveAttendance={dashboardData.liveAttendance}
                        canManageSystem={permissions.includes('manage_system')}
                        canAssignRoles={permissions.includes('assign_roles')}
                        canOverrideAttendance={permissions.includes('override_attendance')}
                        canRegister={permissions.includes('register_workers')}
                        // Two rights since batch «Г5»: «This person has left»
                        // lands on HR's desk first, so HR archives and
                        // restores; deleting a row outright stays a separate,
                        // rarer right.
                        canArchive={permissions.includes('archive_workers')}
                        canDelete={permissions.includes('delete_workers')}
                        canSetEmployment={permissions.includes('export_salary')}
                        viewerCode={adminCode ?? null}
                        viewerRole={role || ''}
                        attDate={attDate}
                        loadData={loadData}
                        focusWorkerId={focusWorkerId}
                    />
                )}
            </TabPanel>
            <TabPanel id="payments" active={activeTab}>
                <PaymentsTab
                    canPay={permissions.includes('export_salary')}
                    canOverride={permissions.includes('override_attendance')}
                    rateHigh={rateHigh}
                    setRateHigh={setRateHigh}
                    rateLow={rateLow}
                    setRateLow={setRateLow}
                />
            </TabPanel>
            {/* adminCode is the director's own payroll number -- PrintPanel only
                uses it to gate the workers query, same as the foreman panel. */}
            <TabPanel id="print" active={activeTab}>
                <PrintPanel foremanCode={adminCode || ''} permissions={permissions} />
            </TabPanel>
            <TabPanel id="printers" active={activeTab}>
                <PrintersTab viewerRole={role || ''} />
            </TabPanel>
            <TabPanel id="audio" active={activeTab}>
                <AudioTab />
            </TabPanel>
            <TabPanel id="audit" active={activeTab}>
                <AuditTab canDelete={permissions.includes('delete_action_logs')} />
            </TabPanel>
        </AppShell>
    );
}
