import { lazy, useMemo, type ReactNode } from 'react';
import { AlertTriangle } from 'lucide-react';
import { useNavigate } from 'react-router-dom';

import { Button, Card, EmptyState } from '@/components/ui';
import {
    useDirectorData,
    type DashboardData,
} from '@/features/control-panel/sections/useDirectorData';

import MainTab, { type OverviewView } from '@/features/control-panel/sections/widgets/MainTab.tsx';
import PhaseDynamics from '@/features/control-panel/sections/widgets/PhaseDynamics';
import PrintMatrixPanel from '@/features/control-panel/sections/widgets/PrintMatrixPanel';
import SpecializationsPanel from '@/features/control-panel/sections/widgets/SpecializationsPanel';
import WorkerRequestsPanel from '@/features/control-panel/sections/widgets/WorkerRequestsPanel';
import WarehouseTab, {
    type WarehouseSectionId,
} from '@/features/control-panel/sections/WarehouseTab';
import BatteriesTab, {
    type BatterySectionId,
} from '@/features/control-panel/sections/BatteriesTab';
import OrdersTab from '@/features/control-panel/sections/OrdersTab';
import ShipmentsTab from '@/features/control-panel/sections/ShipmentsTab';
import { BatteryPages } from '@/features/control-panel/sections/orders/battery/BatteryPages';
import QualityTab from '@/features/control-panel/sections/QualityTab';
import PrintersTab from '@/features/control-panel/sections/PrintersTab';
import AudioTab from '@/features/control-panel/sections/AudioTab';
import PeopleTab, {
    type PeopleSectionId,
} from '@/features/control-panel/sections/people/PeopleTab';
import PeopleRoster from '@/features/control-panel/sections/people/PeopleRoster';
import PeopleJournal from '@/features/control-panel/sections/people/PeopleJournal';
import PaymentsTab from '@/features/control-panel/sections/PaymentsTab';
import LabelRunsTab from '@/features/production/LabelRunsTab';
import PrintPanel, { type PrintTab } from '@/features/staff/PrintPanel';
import ProductionSection from '@/features/control-panel/sections/production/ProductionSection';
import type { ProductionTab } from '@/features/control-panel/sections/production/ProductionPanel';
import AuditTab from '@/features/control-panel/sections/widgets/AuditTab';
import InstructionsTab from '@/features/control-panel/sections/InstructionsTab';
import SystemTab, { type SystemPart } from '@/features/control-panel/sections/SystemTab';
import SecurityTab from '@/features/control-panel/sections/SecurityTab';
import DevicesTab from '@/features/control-panel/sections/DevicesTab';
import ChangesTab from '@/features/control-panel/sections/ChangesTab';
import DoorTab from '@/features/control-panel/sections/door/DoorTab';
import AssistantScreen from '@/features/assistant/AssistantScreen';
import ForemanDashboard, { type ShiftTab } from '@/TabletApp/components/ForemanDashboard';
import HRDashboardBody, { type HrTab } from '@/TabletApp/components/HRDashboardDirect';
import TablesTab from '@/TabletApp/components/tabs/TablesTab';
import ForemanWarehouseTab from '@/TabletApp/components/tabs/ForemanWarehouseTab';
import { mayHandOutTableSignIn } from '@/features/people/tableSignIn';
import { personPagePath } from '@/features/people/personPageLink';
import { usePersonOpener } from '@/features/people/usePersonOpener';
import FloorHall from '@/features/panel-floor/FloorHall';
import FloorStock from '@/features/panel-floor/FloorStock';
import FloorToday from '@/features/panel-floor/FloorToday';
import { todayLocalISO } from '@/lib/date';

import { loadPersonnelBoard } from './panelPrefetch';
import { PanelSuspense, PanelWait } from './PanelSkeleton';
import { cardOnList, cardOnState, isFallbackHome, type RequestsHome } from './requestsHome';
import type { SkeletonShape, SourceId } from './sections';
import type { PanelSession } from './usePanelSession';

// Lazy, as on its own route: the canvas is the heaviest screen of the panel and
// only rank 5 and up ever open it. The loader is the prefetch's own promise.
const PersonnelBoard = lazy(loadPersonnelBoard);

/** What the tabs of «Панель» are drawn from: the session and the shell's state. */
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
    /** The director's dashboard read, for the tabs drawn from it. */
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
    /** Open where an item of the eight-section panel lives now, on one person when there is one. */
    goTo: (id: SourceId, workerId?: number) => void;
    /** Open a tab of the panel by its address. */
    goToTab: (section: string, tab: string) => void;
    /** Does this session open an item of the eight-section panel (its rule, unchanged)? */
    opens: (id: SourceId) => boolean;
    /** «Схема залу»: «Розподіл» in «Схема», when it opens. */
    openScheme: (() => void) | undefined;
    /** The person «Люди» was asked to open (the search, the board, `?worker=`). */
    focusWorkerId: number | null;
    /** «Розподіл» asked for in a mode (`?mode=scheme`, «Схема залу»). */
    boardAsk: 'scheme' | null;
    /** Where the office card of «Звернення» stands for this viewer (`requestsHome`, «ЗК-4»). */
    requestsHome: RequestsHome | null;
}

/**
 * The tabs that read the director's dashboard wait for it: the tab's shaped
 * skeleton («Р-27i», m2 — nothing under 180 ms, at least 320 ms once shown),
 * and in words when the read failed.
 */
function NeedsDashboard({
    dashboard,
    shape,
    children,
}: {
    dashboard: PanelItemContext['dashboard'];
    shape: SkeletonShape;
    children: (data: DashboardData) => ReactNode;
}) {
    const { data } = dashboard;
    return (
        <PanelWait waiting={!data && dashboard.isLoading} shape={shape}>
            {() => (data ? children(data) : <DashboardFailed reload={dashboard.reload} />)}
        </PanelWait>
    );
}

/**
 * «Огляд › Сьогодні» is today whatever day the panel shows («Р-27m», review
 * 17.11.2026). Its floor, scrap and hall are today's reads already; the people
 * and the foremen came from the panel's read, which follows the chosen day,
 * so on 16.11 the screen said «сьогодні» over 16.11's marks. Mounted only
 * while the panel is on another day: on today the panel's own read is today's,
 * and a second hook on the same key would only open a second socket.
 */
function TodayDashboard({
    ctx,
    shape,
    children,
}: {
    ctx: PanelItemContext;
    shape: SkeletonShape;
    children: (data: DashboardData, live: boolean) => ReactNode;
}) {
    const read = useDirectorData(ctx.workerId, todayLocalISO(), ctx.permissions, ctx.showDrafts);
    return (
        <NeedsDashboard
            dashboard={{
                data: read.data,
                isLoading: read.isLoading,
                isLive: read.isLive,
                reload: () => void read.refetch(),
            }}
            shape={shape}
        >
            {(data) => children(data, read.isLive)}
        </NeedsDashboard>
    );
}

/**
 * A failed FIRST read: the chrome stays, and the tab says what happened and
 * offers the retry. Later failures keep the last data on screen and the
 * connection badge says it is stale. «Список» says its own failed read here
 * too («Ж-12»), with the reason the request was given.
 */
function DashboardFailed({
    reload,
    title = 'Не вдалося завантажити панель',
    reason = "Немає зв'язку із сервером. Перевірте мережу та спробуйте ще раз.",
}: {
    reload: () => void;
    title?: string;
    reason?: string;
}) {
    return (
        <Card padding="md" className="w-full max-w-md">
            <EmptyState
                icon={<AlertTriangle size={20} aria-hidden="true" />}
                title={title}
                description={reason}
                action={
                    <Button variant="primary" onClick={reload}>
                        Спробувати ще раз
                    </Button>
                }
            />
        </Card>
    );
}

/**
 * «Список» over a staff read that failed («Ж-12»): the failure and its
 * reason, never an empty plant. The read falls back to an empty list so the
 * other blocks still draw, and on 18.12.2026 that empty list read as «nobody
 * works here».
 */
function StaffFailed({ reason, reload }: { reason: string; reload: () => void }) {
    return (
        <DashboardFailed
            title="Не вдалося завантажити список людей"
            reason={reason}
            reload={reload}
        />
    );
}

/**
 * «Список» for a reader of «Люди» without the panel's door (HR, the group
 * leader): the panel reads no floor for them, so the staff is read here, as
 * the HR page read it — the order partner («У-1») and the hidden left out.
 */
function StaffRoster({
    ctx,
    shape,
    children,
}: {
    ctx: PanelItemContext;
    shape: SkeletonShape;
    children: (workers: DashboardData['workers']) => ReactNode;
}) {
    const { data, isLoading, refetch } = useDirectorData(
        ctx.workerId,
        todayLocalISO(),
        ctx.permissions,
    );
    const staff = useMemo(
        () => (data?.workers ?? []).filter((w) => !w.is_hidden && !w.is_external),
        [data],
    );
    const failure = data?.failed?.workers;
    return (
        <PanelWait waiting={isLoading && !data} shape={shape}>
            {() =>
                failure === undefined ? (
                    children(staff)
                ) : (
                    <StaffFailed reason={failure} reload={() => void refetch()} />
                )
            }
        </PanelWait>
    );
}

/** Two blocks of one tab, one under the other (R1: a block lower on the same screen). */
function Stack({ children }: { children: ReactNode }) {
    return <div className="flex min-w-0 flex-col gap-6">{children}</div>;
}

const OVERVIEW_VIEW: Record<string, OverviewView> = { today: 'today', hall: 'hall', day: 'export' };
const PRODUCTION_TAB: Record<string, ProductionTab> = {
    flow: 'flow',
    output: 'people',
    reconcile: 'reconcile',
    charts: 'charts',
    tables: 'tables',
};
const PRINT_TAB: Record<string, PrintTab> = {
    workers: 'worker',
    trainees: 'trainee',
    batteries: 'battery',
    boxes: 'box',
};
const CATALOG_TAB: Record<string, BatterySectionId> = {
    batteries: 'models',
    cells: 'cells',
    colors: 'colors',
    import: 'import',
};
const WAREHOUSE_TAB: Record<string, WarehouseSectionId> = {
    stock: 'wh-stock',
    moves: 'wh-moves',
    places: 'wh-places',
    auto: 'wh-auto',
};
const SYSTEM_PART: Record<string, SystemPart> = { state: 'state', workday: 'workday' };
/** «Зміна»'s tabs drawn by the foreman's book, by the key of their address. */
const SHIFT_KEY: Record<ShiftTab, string> = {
    ATTENDANCE: 'hours',
    WORK_LOGS: 'output',
    DEFECTS: 'defects',
};

/**
 * One tab of «Панель» («Р-27d» 3d-3): the screens the control panel, the
 * foreman's panel and the HR page drew, re-mounted without their own tab
 * rows. `open` holds the ids of the tab's parts this session opens
 * (`sections.ts`); a part that is shut draws nothing, and the registry is the
 * only place that decides which part opens.
 *
 * «ЗК-4»: a reader of «Звернення» none of the card's own three mounts reaches
 * (`requestsHome`) finds the card on the first tab he opens, above that
 * tab's own body — once, and never beside a mount of its own.
 */
export default function PanelItemBody(props: PanelItemProps) {
    const { section, tab, ctx } = props;
    if (!isFallbackHome(ctx.requestsHome, section, tab)) return <TabBody {...props} />;
    return (
        <Stack>
            <WorkerRequestsPanel />
            <TabBody {...props} />
        </Stack>
    );
}

interface PanelItemProps {
    section: string;
    tab: string;
    open: readonly string[];
    /** The tab's skeleton (`sections.ts`), for every wait inside it. */
    shape: SkeletonShape;
    ctx: PanelItemContext;
}

/** The tab's own screens, by its section and key. */
function TabBody({ section, tab, open, shape, ctx }: PanelItemProps) {
    const { permissions } = ctx;
    // R4: every list of people opens the one card — the drawer, or the page
    // for a viewer the server reads no cards for (`usePersonOpener`).
    const openPerson = usePersonOpener(permissions);
    const navigate = useNavigate();
    const can = (right: string) => permissions.includes(right);
    const has = (part: string) => open.includes(part);

    const mainTab = (view: OverviewView, data: DashboardData, live: boolean) => (
        <MainTab
            data={data}
            live={live}
            canManageSystem={can('manage_system')}
            canExportSalary={can('export_salary')}
            canViewActionLogs={can('view_action_logs')}
            canManagePosts={can('manage_posts')}
            canManageRates={can('manage_pay_rates')}
            canAssignRoles={can('assign_roles')}
            canOverrideAttendance={can('override_attendance')}
            canViewProduction={can('view_production')}
            canManageProduction={can('manage_production')}
            canCorrectProduction={can('correct_production')}
            canEraseLabels={can('erase_labels')}
            goToJournal={() => ctx.goTo('audit')}
            goToChanges={() => ctx.goTo('changes')}
            goToOrders={() => ctx.goTo('orders')}
            openPerson={openPerson}
            openScheme={ctx.openScheme}
            viewerRole={ctx.role || ''}
            viewerRank={ctx.rank}
            viewerCode={ctx.workerId}
            attDate={ctx.attDate}
            setAttDate={ctx.setAttDate}
            showDrafts={ctx.showDrafts}
            setShowDrafts={ctx.setShowDrafts}
            view={view}
            onView={(next) => {
                if (next === 'export') ctx.goToTab('shift', 'day');
                // The counters and «Персонал та явка» live on «Явка».
                else if (next === 'roster') ctx.goToTab('people', 'attendance');
                else if (next === 'hall') ctx.goToTab('overview', 'hall');
                else if (next === 'today') ctx.goToTab('overview', 'today');
            }}
        />
    );
    const overview = (view: OverviewView) =>
        view === 'today' && ctx.attDate !== todayLocalISO() ? (
            <TodayDashboard ctx={ctx} shape={shape}>
                {(data, live) => mainTab(view, data, live)}
            </TodayDashboard>
        ) : (
            <NeedsDashboard dashboard={ctx.dashboard} shape={shape}>
                {(data) => mainTab(view, data, ctx.dashboard.isLive)}
            </NeedsDashboard>
        );

    const production = (which: ProductionTab) => (
        <ProductionSection
            tab={which}
            attDate={ctx.attDate}
            setAttDate={ctx.setAttDate}
            canManage={can('manage_production')}
            canManageDevices={can('manage_devices')}
            canCorrect={can('correct_production')}
            canManageRates={can('manage_pay_rates')}
            canErase={can('erase_labels')}
            onOpenScheme={ctx.openScheme}
            isProgrammer={ctx.role === 'programmer'}
        />
    );

    const hr = (only: readonly HrTab[]) => (
        <HRDashboardBody
            workerCode={ctx.workerId}
            viewerRole={ctx.role}
            rank={ctx.rank}
            permissions={permissions}
            mayEndTrial={ctx.mayEndTrial}
            only={only}
            onOpenPerson={openPerson}
        />
    );

    const people = (only: readonly PeopleSectionId[]) => (
        <NeedsDashboard dashboard={ctx.dashboard} shape={shape}>
            {(data) => (
                <PeopleTab
                    only={only}
                    workers={data.workers}
                    canRegister={can('register_workers')}
                    mayEndTrial={ctx.mayEndTrial}
                    canArchive={can('archive_workers')}
                    loadData={ctx.dashboard.reload}
                />
            )}
        </NeedsDashboard>
    );

    // «ЗК-3» (P-180 D11): «Інше» is answered by a right that does not open
    // «Оплати», where the card lives — so for such a reader the same card
    // stands above the list on «Люди». Whoever opens «Оплати» reads it there.
    // The condition is `requestsHome`'s own («ЗК-4»), so the menu's «нове»
    // points at the tab that really holds the card.
    const withStaffAsks = (list: ReactNode) =>
        cardOnList(ctx) ? (
            <Stack>
                <WorkerRequestsPanel />
                {list}
            </Stack>
        ) : (
            list
        );

    // «Список» (3d-1): the one list, its chips, the sheet «Новий працівник».
    // `workers` null is the foreman's «Штат» — the form alone, no list.
    const roster = (workers: DashboardData['workers'] | null) => (
        <PeopleRoster
            workers={workers}
            // The HR page drew the form for every reader of «Штат»; the panel
            // and the foreman's page behind register_workers (`sections.ts`).
            offerNewWorker={has('staff') || can('register_workers')}
            canPrintBadges={mayHandOutTableSignIn(can)}
            canArchive={can('archive_workers')}
            canMerge={can('merge_workers')}
            // «До заповнення» holds two worklists, each behind its route's
            // right: the blank cards on register_workers
            // (`/admin/workers/incomplete`), the finished trials on
            // export_salary. The chip comes with either; a viewer with neither
            // gets no chip and sends no request. The accountant keeps the
            // finished trials and never asks for the blank cards.
            showTodo={has('todo') && (can('register_workers') || can('export_salary'))}
            canSeeIncomplete={can('register_workers')}
            canSetEmployment={can('export_salary')}
            earliestKindSince={ctx.guards?.employment?.earliest_since ?? null}
            onOpen={openPerson}
            // «Ж-16b»: always the page, whose photo-only card is the one thing
            // drawn for such a person; the drawer would read the profile.
            {...(can('edit_any_photo') &&
                can('register_workers') && {
                    onOpenPhotoOnly: (id: number) => void navigate(personPagePath(id)),
                })}
            focusWorkerId={ctx.focusWorkerId}
        />
    );

    // `printFor` is the server's own answer: without it the form fell back to
    // «nobody» and told a whole-plant printer they had no trade («Р-1»).
    const print = (which: PrintTab) => (
        <PrintPanel
            tab={which}
            foremanCode={ctx.workerId || ''}
            permissions={permissions}
            printFor={ctx.printFor}
            selfName={ctx.fullName}
            selfPrintRole={ctx.printRole}
        />
    );

    const foreman = (which: ShiftTab) => (
        <ForemanDashboard
            embedded
            tab={which}
            onTab={(next) => ctx.goToTab('shift', SHIFT_KEY[next])}
            foremanCode={ctx.workerId || ''}
            permissions={permissions}
            printFor={ctx.printFor}
            selfName={ctx.fullName}
            selfPrintRole={ctx.printRole}
            askedAboutTrials={ctx.askedAboutTrials}
            earliestKindSince={ctx.guards?.employment?.earliest_since ?? null}
        />
    );

    switch (section) {
        case 'overview':
            // «ЗВ-4»: the order partner's read, wherever the plant's own is shut.
            if (has('floor')) return tab === 'hall' ? <FloorHall /> : <FloorToday />;
            return overview(OVERVIEW_VIEW[tab] ?? 'today');

        case 'shift':
            if (tab === 'hours') return foreman('ATTENDANCE');
            if (tab === 'output') return foreman('WORK_LOGS');
            if (tab === 'defects') return foreman('DEFECTS');
            // «День»: the shift's life, draft → closed → exported (3d-2); the
            // counters and the roster are «Люди › Явка»'s since 13.11.2026.
            return overview('export');

        case 'people':
            switch (tab) {
                case 'list':
                    if (has('panel')) {
                        return withStaffAsks(
                            <NeedsDashboard dashboard={ctx.dashboard} shape={shape}>
                                {(data) => {
                                    const failure = data.failed?.workers;
                                    return failure === undefined ? (
                                        roster(data.workers)
                                    ) : (
                                        <StaffFailed
                                            reason={failure}
                                            reload={ctx.dashboard.reload}
                                        />
                                    );
                                }}
                            </NeedsDashboard>,
                        );
                    }
                    if (has('staff')) {
                        return withStaffAsks(
                            <StaffRoster ctx={ctx} shape={shape}>
                                {roster}
                            </StaffRoster>,
                        );
                    }
                    return withStaffAsks(roster(null));
                case 'attendance':
                    return (
                        <Stack>
                            {/* «Персонал та явка» with its counters, first: the
                                day's roster, by the rule that opens «День». */}
                            {has('roster') && overview('roster')}
                            {has('calendar') && hr(['hr-calendar'])}
                            {/* «Прохідна» («ХК-6»): the door's day beside the mark. */}
                            {has('door') && <DoorTab canImport={can('manage_system')} />}
                        </Stack>
                    );
                // «Розподіл» («И-6e»): the board itself, without its page's top
                // bar. «Відкрити картку» opens the one card over the board (R4),
                // so the hall stays where it was.
                case 'board':
                    return (
                        <PanelSuspense shape={shape}>
                            <PersonnelBoard
                                embedded
                                onOpenCard={(workerId) => openPerson(workerId)}
                                {...(ctx.boardAsk && { initialMode: ctx.boardAsk })}
                            />
                        </PanelSuspense>
                    );
                case 'trainees':
                    return (
                        <Stack>
                            {has('panel') && people(['trainees'])}
                            {has('failed') && people(['failed'])}
                            {has('staff') && hr(['hr-trainees'])}
                        </Stack>
                    );
                // «Ж-14»: either journal right opens the one screen.
                case 'journal':
                    return <PeopleJournal onOpenPerson={(workerId) => openPerson(workerId)} />;
                case 'payments':
                    return (
                        <PaymentsTab
                            canPay={can('export_salary')}
                            canOverride={can('override_attendance')}
                            canManageRates={can('manage_pay_rates')}
                        />
                    );
                default:
                    // «Посади»: one copy. From «Огляд» the posts' own bundles
                    // rode along for a manage_system reader («Л-2d», fix 2);
                    // the HR page never asked for the rights matrix. The matrix
                    // is `GET /admin/roles`, which answers `assign_roles` only:
                    // a manage_posts reader without it was shown the refusal
                    // as «Набори прав не завантажилися. Оновіть сторінку»
                    // (the walk after deploy 421, 15.11.2026, a group leader).
                    return has('main') ? (
                        <SpecializationsPanel
                            canManageSystem={can('manage_system')}
                            canEditBundles={can('assign_roles')}
                            canManageRates={can('manage_pay_rates')}
                        />
                    ) : (
                        <SpecializationsPanel
                            canEditBundles={false}
                            canManageRates={can('manage_pay_rates')}
                        />
                    );
            }

        case 'production':
            if (tab === 'orders' || tab === 'shipments') {
                const live = can('view_all_logs');
                return (
                    <BatteryPages
                        backLabel={tab === 'orders' ? 'До замовлень' : 'До відвантажень'}
                        order={(id, leave) => <OrdersTab live={live} openId={id} onLeave={leave} />}
                        onCatalog={ctx.opens('batteries') ? () => ctx.goTo('batteries') : undefined}
                    >
                        {tab === 'orders' ? (
                            <OrdersTab live={live} />
                        ) : (
                            <ShipmentsTab live={live} />
                        )}
                    </BatteryPages>
                );
            }
            if (tab === 'charts') {
                return (
                    <Stack>
                        {has('main') && (
                            <NeedsDashboard dashboard={ctx.dashboard} shape={shape}>
                                {(data) => <PhaseDynamics data={data} />}
                            </NeedsDashboard>
                        )}
                        {(has('own') || (has('main') && can('view_production'))) &&
                            production('charts')}
                    </Stack>
                );
            }
            if (tab === 'tables' && !has('main') && !has('own')) return <TablesTab />;
            return production(PRODUCTION_TAB[tab] ?? 'flow');

        case 'print':
            // «ДР-2»: the day's label runs, beside the forms that print.
            if (tab === 'runs') return <LabelRunsTab />;
            return print(PRINT_TAB[tab] ?? 'worker');

        case 'catalog':
            if (tab === 'instructions') return <InstructionsTab />;
            if (tab === 'parts') {
                return <SystemTab part="parts" viewerRole={ctx.role || ''} viewerRank={ctx.rank} />;
            }
            return (
                <BatteriesTab
                    section={CATALOG_TAB[tab] ?? 'models'}
                    canManage={can('manage_system')}
                    canManageRates={can('manage_pay_rates')}
                    canViewWarehouse={can('view_warehouse')}
                    canManageWarehouse={can('manage_warehouse')}
                />
            );

        case 'quality':
            return (
                <QualityTab
                    part={tab === 'settings' ? 'settings' : 'figures'}
                    canManage={can('manage_system')}
                    canManageProduction={can('manage_production')}
                />
            );

        case 'warehouse': {
            // «ЗВ-4»: the partner's shelf, never the plant's warehouse screens.
            if (tab === 'stock' && has('floor')) return <FloorStock />;
            const plant = has('panel') || tab !== 'moves';
            return (
                <Stack>
                    {plant && (
                        <NeedsDashboard dashboard={ctx.dashboard} shape={shape}>
                            {(data) => (
                                <WarehouseTab
                                    section={WAREHOUSE_TAB[tab] ?? 'wh-stock'}
                                    materials={data.materials}
                                    specs={data.specs}
                                    loadData={ctx.dashboard.reload}
                                    permissions={permissions}
                                />
                            )}
                        </NeedsDashboard>
                    )}
                    {/* The foreman's «Взяв / Повернув / Мої рухи», his own moves. */}
                    {tab === 'moves' && has('own') && <ForemanWarehouseTab />}
                </Stack>
            );
        }

        case 'system':
            switch (tab) {
                case 'devices':
                    return (
                        <Stack>
                            {/* «Додати ПК» and «Принтер без картки» live on
                                «Принтери» (R3); «Пристрої» links there. */}
                            {has('devices') && (
                                <DevicesTab
                                    canManageSystem={can('manage_system')}
                                    canManageProduction={can('manage_production')}
                                    onOpenPrinters={
                                        ctx.opens('printers')
                                            ? () => ctx.goToTab('system', 'printers')
                                            : undefined
                                    }
                                />
                            )}
                            {has('kiosk') && (
                                <SystemTab
                                    part="kiosk"
                                    viewerRole={ctx.role || ''}
                                    viewerRank={ctx.rank}
                                />
                            )}
                        </Stack>
                    );
                case 'printers':
                    return (
                        <Stack>
                            {has('printers') && <PrintersTab />}
                            {has('matrix') && (
                                <NeedsDashboard dashboard={ctx.dashboard} shape={shape}>
                                    {(data) => <PrintMatrixPanel analytics={data.analytics} />}
                                </NeedsDashboard>
                            )}
                        </Stack>
                    );
                case 'sound':
                    return <AudioTab />;
                case 'changes':
                    return <ChangesTab />;
                default: {
                    const part = SYSTEM_PART[tab] ?? 'state';
                    const state = (
                        <SystemTab
                            part={part}
                            viewerRole={ctx.role || ''}
                            viewerRank={ctx.rank}
                            canManageAssistant={can('manage_assistant')}
                        />
                    );
                    // «ЗК-3» (P-180 D11): the bug reports are read on «Стан»
                    // by whoever holds their right — the same card as on
                    // «Оплати», showing only the parts the server sends.
                    if (part !== 'state' || !cardOnState(ctx)) return state;
                    return (
                        <Stack>
                            <WorkerRequestsPanel />
                            {state}
                        </Stack>
                    );
                }
            }

        case 'security':
            return tab === 'journal' ? (
                <AuditTab canManageAccesses={can('manage_accesses')} />
            ) : (
                <SecurityTab
                    canManageAccesses={can('manage_accesses')}
                    canManageSystem={can('manage_system')}
                    viewerRole={ctx.role || ''}
                    viewerRank={ctx.rank}
                />
            );

        case 'assistant':
            return <AssistantScreen />;

        default:
            return null;
    }
}
