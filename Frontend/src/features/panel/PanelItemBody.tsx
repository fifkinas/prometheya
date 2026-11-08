import { lazy, Suspense, type ReactNode } from 'react';
import { AlertTriangle } from 'lucide-react';

import { Button, Card, EmptyState, Skeleton } from '@/components/ui';
import type { DashboardData } from '@/features/control-panel/sections/useDirectorData';

import MainTab from '@/features/control-panel/sections/widgets/MainTab.tsx';
import WarehouseTab from '@/features/control-panel/sections/WarehouseTab';
import BatteriesTab from '@/features/control-panel/sections/BatteriesTab';
import OrdersTab from '@/features/control-panel/sections/OrdersTab';
import QualityTab from '@/features/control-panel/sections/QualityTab';
import PrintersTab from '@/features/control-panel/sections/PrintersTab';
import AudioTab from '@/features/control-panel/sections/AudioTab';
import PeopleTab from '@/features/control-panel/sections/people/PeopleTab';
import PaymentsTab from '@/features/control-panel/sections/PaymentsTab';
import PrintPanel from '@/features/staff/PrintPanel';
import ProductionSection from '@/features/control-panel/sections/production/ProductionSection';
import AuditTab from '@/features/control-panel/sections/widgets/AuditTab';
import InstructionsTab from '@/features/control-panel/sections/InstructionsTab';
import SystemTab from '@/features/control-panel/sections/SystemTab';
import SecurityTab from '@/features/control-panel/sections/SecurityTab';
import DevicesTab from '@/features/control-panel/sections/DevicesTab';
import ChangesTab from '@/features/control-panel/sections/ChangesTab';
import DoorTab from '@/features/control-panel/sections/door/DoorTab';
import ForemanDashboard from '@/TabletApp/components/ForemanDashboard';
import HRDashboardBody from '@/TabletApp/components/HRDashboardDirect';
import { useOpenProfile } from '@/features/people/ProfileDrawerProvider';

import type { PanelItemId } from './sections';
import type { PanelSession } from './usePanelSession';

// Lazy, as on its own route: the canvas is the heaviest screen of the panel and
// only rank 5 and up ever open it.
const PersonnelBoard = lazy(() => import('@/features/personnel/PersonnelBoard'));

/** What the items of «Панель» are drawn from: the session and the shell's state. */
export interface PanelItemContext {
    workerId: string | null;
    fullName: string;
    printRole: PanelSession['printRole'];
    role: string | null;
    rank: number | null;
    permissions: string[];
    printFor: PanelSession['printFor'];
    guards: PanelSession['guards'];
    mayEndTrial: boolean;
    askedAboutTrials: boolean;
    /** The director's dashboard read, for the items drawn from it. */
    dashboard: {
        data: DashboardData | null | undefined;
        isLoading: boolean;
        isLive: boolean;
        reload: () => void;
    };
    attDate: string;
    setAttDate: (date: string) => void;
    showDrafts: boolean;
    setShowDrafts: (show: boolean) => void;
    /** Open an item of the panel, on one person when there is one. */
    goTo: (id: PanelItemId, workerId?: number) => void;
    /** «Схема залу» on «Огляд»: «Розподіл» in «Схема», when it opens. */
    openScheme: (() => void) | undefined;
    /** The person «Люди» was asked to open (the search, the board, `?worker=`). */
    focusWorkerId: number | null;
    /** «Розподіл» asked for in a mode (`?mode=scheme`, «Схема залу»). */
    boardAsk: 'scheme' | null;
    /** «Оплати» is an item of «Люди» for this session: «Штат» draws no copy. */
    paymentsOpen: boolean;
}

/** The three items that read the director's dashboard wait for it, in words. */
function NeedsDashboard({
    dashboard,
    children,
}: {
    dashboard: PanelItemContext['dashboard'];
    children: (data: DashboardData) => ReactNode;
}) {
    if (dashboard.data) return <>{children(dashboard.data)}</>;
    if (dashboard.isLoading) return <Skeleton lines={8} />;
    // A failed FIRST read: the chrome stays, and the item says what happened
    // and offers the retry. Later failures keep the last data on screen and
    // the connection badge in the bar says it is stale.
    return (
        <Card padding="md" className="w-full max-w-md">
            <EmptyState
                icon={<AlertTriangle size={20} aria-hidden="true" />}
                title="Не вдалося завантажити панель"
                description="Немає зв'язку із сервером. Перевірте мережу та спробуйте ще раз."
                action={
                    <Button variant="primary" onClick={dashboard.reload}>
                        Спробувати ще раз
                    </Button>
                }
            />
        </Card>
    );
}

/**
 * One item of «Панель»: the screen the control panel, the foreman's panel or
 * the HR page drew for it, unchanged, with the props it was given there.
 */
export default function PanelItemBody({ id, ctx }: { id: PanelItemId; ctx: PanelItemContext }) {
    const openProfile = useOpenProfile();
    const { permissions } = ctx;
    const can = (right: string) => permissions.includes(right);

    switch (id) {
        case 'main':
            return (
                <NeedsDashboard dashboard={ctx.dashboard}>
                    {(data) => (
                        <MainTab
                            data={data}
                            live={ctx.dashboard.isLive}
                            canManageSystem={can('manage_system')}
                            canViewActionLogs={can('view_action_logs')}
                            canManagePosts={can('manage_posts')}
                            canAssignRoles={can('assign_roles')}
                            canOverrideAttendance={can('override_attendance')}
                            canEditContacts={can('register_workers')}
                            canSeePay={can('export_salary')}
                            canViewProduction={can('view_production')}
                            canManageProduction={can('manage_production')}
                            canCorrectProduction={can('correct_production')}
                            canEraseLabels={can('erase_labels')}
                            canArchive={can('archive_workers')}
                            goToJournal={() => ctx.goTo('audit')}
                            goToChanges={() => ctx.goTo('changes')}
                            goToOrders={() => ctx.goTo('orders')}
                            openPerson={openProfile}
                            openScheme={ctx.openScheme}
                            viewerRole={ctx.role || ''}
                            viewerRank={ctx.rank}
                            viewerCode={ctx.workerId}
                            loadData={ctx.dashboard.reload}
                            attDate={ctx.attDate}
                            setAttDate={ctx.setAttDate}
                            showDrafts={ctx.showDrafts}
                            setShowDrafts={ctx.setShowDrafts}
                        />
                    )}
                </NeedsDashboard>
            );
        // «КЯ-4»: the floor on its own, for a reader without «Огляд».
        case 'production':
            return (
                <ProductionSection
                    attDate={ctx.attDate}
                    setAttDate={ctx.setAttDate}
                    canManage={can('manage_production')}
                    canCorrect={can('correct_production')}
                    canErase={can('erase_labels')}
                />
            );
        case 'quality':
            return (
                <QualityTab
                    canManage={can('manage_system')}
                    canManageProduction={can('manage_production')}
                />
            );
        case 'warehouse':
            return (
                <NeedsDashboard dashboard={ctx.dashboard}>
                    {(data) => (
                        <WarehouseTab
                            materials={data.materials}
                            specs={data.specs}
                            loadData={ctx.dashboard.reload}
                            permissions={permissions}
                        />
                    )}
                </NeedsDashboard>
            );
        case 'batteries':
            return (
                <BatteriesTab
                    canManage={can('manage_system')}
                    canViewWarehouse={can('view_warehouse')}
                    canManageWarehouse={can('manage_warehouse')}
                />
            );
        case 'orders':
            return <OrdersTab live={can('view_all_logs')} />;
        case 'people':
            return (
                <NeedsDashboard dashboard={ctx.dashboard}>
                    {(data) => (
                        <PeopleTab
                            workers={data.workers}
                            liveAttendance={data.liveAttendance}
                            canManageSystem={can('manage_system')}
                            canViewActionLogs={can('view_action_logs')}
                            canAssignRoles={can('assign_roles')}
                            canOverrideAttendance={can('override_attendance')}
                            canRegister={can('register_workers')}
                            mayEndTrial={ctx.mayEndTrial}
                            // Since «Ш-3» the archive is the only way off the
                            // roster; `delete_workers` opens nothing.
                            canArchive={can('archive_workers')}
                            canSetEmployment={can('export_salary')}
                            canViewProduction={can('view_production')}
                            canCorrectProduction={can('correct_production')}
                            viewerCode={ctx.workerId}
                            viewerRole={ctx.role || ''}
                            viewerRank={ctx.rank}
                            stealthGuard={ctx.guards?.stealth ?? null}
                            attDate={ctx.attDate}
                            loadData={ctx.dashboard.reload}
                            focusWorkerId={ctx.focusWorkerId}
                        />
                    )}
                </NeedsDashboard>
            );
        // «Розподіл» («И-6e»): the board itself, without its page's top bar.
        // «Відкрити картку» opens «Люди» here instead of a page load.
        case 'personnel':
            return (
                <Suspense fallback={<Skeleton lines={8} />}>
                    <PersonnelBoard
                        embedded
                        onOpenCard={(workerId) => ctx.goTo('people', workerId)}
                        {...(ctx.boardAsk && { initialMode: ctx.boardAsk })}
                    />
                </Suspense>
            );
        // «Прохідна» («ХК-6»): the door's day beside the foreman's mark.
        case 'door':
            return <DoorTab canImport={can('manage_system')} />;
        case 'payments':
            return (
                <PaymentsTab
                    canPay={can('export_salary')}
                    canOverride={can('override_attendance')}
                />
            );
        // `printFor` is the server's own answer: without it the tab fell back
        // to «nobody» and told a whole-plant printer they had no trade («Р-1»).
        case 'print':
            return (
                <PrintPanel
                    foremanCode={ctx.workerId || ''}
                    permissions={permissions}
                    printFor={ctx.printFor}
                    selfName={ctx.fullName}
                    selfPrintRole={ctx.printRole}
                />
            );
        case 'instructions':
            return <InstructionsTab />;
        case 'printers':
            return <PrintersTab />;
        case 'audio':
            return <AudioTab />;
        case 'system':
            return <SystemTab viewerRole={ctx.role || ''} viewerRank={ctx.rank} />;
        case 'security':
            return (
                <SecurityTab
                    canManageAccesses={can('manage_accesses')}
                    canManageSystem={can('manage_system')}
                />
            );
        case 'changes':
            return <ChangesTab />;
        case 'devices':
            return <DevicesTab />;
        case 'audit':
            return <AuditTab canManageAccesses={can('manage_accesses')} />;
        // «Зміна»: the foreman's panel, inside. The shift is the session's own.
        case 'shift':
            return (
                <ForemanDashboard
                    embedded
                    foremanCode={ctx.workerId || ''}
                    permissions={permissions}
                    printFor={ctx.printFor}
                    selfName={ctx.fullName}
                    selfPrintRole={ctx.printRole}
                    askedAboutTrials={ctx.askedAboutTrials}
                />
            );
        // «Штат»: the HR page's body.
        case 'staff':
            return (
                <HRDashboardBody
                    workerCode={ctx.workerId}
                    viewerRole={ctx.role}
                    rank={ctx.rank}
                    permissions={permissions}
                    mayEndTrial={ctx.mayEndTrial}
                    withPayments={!ctx.paymentsOpen}
                />
            );
    }
}
