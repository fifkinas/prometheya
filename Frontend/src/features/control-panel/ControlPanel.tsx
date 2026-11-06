import { lazy, Suspense, useEffect, useState } from 'react';
import { AlertTriangle, Search } from 'lucide-react';
import { usePersistentState } from '@/hooks/usePersistentState';
import { useOpenTrialCount } from '@/features/control-panel/useOpenTrialCount';
import { useDirectorData } from '@/features/control-panel/sections/useDirectorData';
import { useManagementSession } from '@/features/auth/hooks/useManagementSession';
import { useLogout } from '@/features/auth/hooks/useLogout';

import {
    Button,
    Card,
    ConnectionBadge,
    EmptyState,
    FullScreenLoader,
    Skeleton,
    TabPanel,
} from '@/components/ui';
import AppShell from '@/components/layout/AppShell';
import type { NavItem } from '@/components/layout/types';

import GlobalSearch, { type SearchTarget } from '@/features/control-panel/GlobalSearch';
import ChangesStrip from '@/features/control-panel/changes/ChangesStrip';
import VersionLine from '@/features/control-panel/changes/VersionLine';
import { freshBySection } from '@/features/control-panel/changes/changesCodes';
import { useChanges } from '@/features/control-panel/changes/useChanges';
import MyProfileModal from '@/features/profile/MyProfileModal';
import { NAV, opensSection, type TabId } from '@/features/control-panel/nav';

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
import DevicesTab from '@/features/control-panel/sections/DevicesTab';
import ChangesTab from '@/features/control-panel/sections/ChangesTab';
import DoorTab from '@/features/control-panel/sections/door/DoorTab';
// Lazy, as on its own route: the canvas is the heaviest screen of the panel and
// only rank 5 and up ever open it.
const PersonnelBoard = lazy(() => import('@/features/personnel/PersonnelBoard'));

import { noteServerBuild } from '@/lib/appUpdate';
import { todayLocalISO } from '@/lib/date';
import { bundleLabel, rankOf } from '@/lib/roles';

/** The worker id in `?worker=`, or null when there is none or it is not an id. */
function workerFromAddress(search: string): number | null {
    const id = Number(new URLSearchParams(search).get('worker'));
    return Number.isInteger(id) && id > 0 ? id : null;
}

/** `?mode=scheme` («Я-2»): «Розподіл» asked for in its «Схема» mode, or null. */
function boardModeFromAddress(search: string): 'scheme' | null {
    return new URLSearchParams(search).get('mode') === 'scheme' ? 'scheme' : null;
}

export default function ControlPanel() {
    // Gate on the permission, not a role list: re-listing roles here is the
    // documented bug that once locked the actual director out of this screen.
    const {
        isLoading: isAuthChecking,
        isReady,
        workerId: adminCode,
        fullName,
        printRole,
        isExternal,
        role,
        // The rank of the bundle behind that code, from the server («Л-2d»,
        // fix 8). Drilled beside `role` wherever a screen decides whose card
        // this person may edit: the local table under `SYSTEM_ROLE_RANK` has no
        // row for a post bundle, and most of the plant wears one.
        rank: viewerRank,
        roleLabel,
        permissions,
        printFor,
        guards,
        sections,
        mayEndTrial,
        askedAboutTrials,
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
    } = useDirectorData(adminCode || '', attDate, permissions, showDrafts);

    // The persisted tab may name a section this session cannot see (e.g.
    // «Журнал» remembered from before manage_system was revoked) — fall back
    // to the first visible section rather than an empty panel.
    //
    // Two conditions, both the server's: the section's own right, and — when
    // the bundle was narrowed in the database («Р-16», 24.09.2026; the group
    // leader's base is) — its id on the bundle's list. The list never widens:
    // a section it names but the rights do not open stays hidden.
    // The open trial questions, counted on «Люди» for the two ranks they are
    // put to («Р-17», owner 20.09.2026). The list lives in «Люди», so the badge
    // needs the right that opens it there.
    const openTrials = useOpenTrialCount(
        askedAboutTrials && permissions.includes('register_workers'),
    );

    //
    // A third for «Розподіл» («И-6e»): the viewer's rank, read the way every
    // screen of the panel reads it — the server's, else the built-in table.
    const viewerStep = rankOf(viewerRank, role);
    // «Нововведення» («Ю»): one read for the «нове» marks, the line inside a
    // section and the version at the bottom.
    const changes = useChanges(isReady);
    // The server's version is a deploy's word too: the worker looks for the
    // new build now instead of at its next five-minute check, and «Ю-7»
    // applies it at the first safe moment. Nothing is shown and nothing is
    // pressed (the owner, 31.10.2026: no «Оновити зараз»).
    const serverVersion = changes.data?.version;
    useEffect(() => {
        noteServerBuild(serverVersion);
    }, [serverVersion]);
    const openedNav = NAV.filter((item: NavItem) =>
        opensSection(item, permissions, sections, viewerStep),
    );
    const fresh = freshBySection(
        changes.data?.entries ?? [],
        changes.data?.seen_at ?? null,
        new Set(openedNav.map((item) => item.id)),
    );
    const visibleNav = openedNav.map((item) => {
        const marked = fresh.has(item.id) ? { ...item, dot: true } : item;
        return item.id === 'people' && openTrials > 0 ? { ...marked, badge: openTrials } : marked;
    });
    // Nothing at all is a state of its own, and it is reachable: every section
    // in NAV but «Розподіл» (a rank's) carries a right, and
    // `access_control_panel` opens none of them — it opens the door. Somebody handed only that (which is exactly how the
    // panel is given out per person) used to land on «Огляд» drawn out of an
    // empty list and read it as a broken build. Said instead, with the rights
    // that open each section — see the EmptyState below.
    const hasNoSection = visibleNav.length === 0;
    const activeTab: TabId = visibleNav.some((item) => item.id === storedTab)
        ? storedTab
        : (visibleNav[0]?.id ?? 'main');

    // The roster needs `view_all_logs`; the session's own name does not, so the
    // order partner («У-1») reads his name in the corner too.
    const userName =
        dashboardData?.workers.find((w) => w.unique_code === adminCode)?.full_name || fullName;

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

    // «Відкрити картку» on the personnel board («И-6») arrives as
    // `?worker=<id>`, read once as the panel mounts: «Люди» opens with that
    // person, the way the search's hit does, and the parameter leaves the
    // address so a reload does not open it again over whatever was chosen since.
    const [arrivedFor] = useState(() => workerFromAddress(window.location.search));
    const [arrivalSeen, setArrivalSeen] = useState(false);
    if (arrivedFor !== null && !arrivalSeen) {
        setArrivalSeen(true);
        goToHit({ section: 'people', workerId: arrivedFor });
    }
    // «Схема залу» on «Виробництво» arrives as `?mode=scheme` («Я-2»): «Розподіл»
    // opens in «Схема», once — leaving the section forgets the ask, so coming
    // back opens the mode this person left it in.
    const [boardAsk, setBoardAsk] = useState(() => boardModeFromAddress(window.location.search));
    const [boardAskSeen, setBoardAskSeen] = useState(false);
    if (boardAsk !== null && !boardAskSeen) {
        setBoardAskSeen(true);
        setActiveTab('personnel');
    }
    const arrivedWithMode = boardAskSeen;
    useEffect(() => {
        if (arrivedFor === null && !arrivedWithMode) return;
        const { pathname, hash } = window.location;
        window.history.replaceState(window.history.state, '', `${pathname}${hash}`);
    }, [arrivedFor, arrivedWithMode]);
    // Leaving «Розподіл» forgets the ask: the tab seen last render is kept,
    // and a move away from «Розподіл» drops it.
    // «Схема залу» on «Виробництво»: the same ask, made in place («Я» review).
    const canOpenBoard = visibleNav.some((item) => item.id === 'personnel');
    const openScheme = () => {
        setBoardAsk('scheme');
        setBoardAskSeen(true);
        setActiveTab('personnel');
    };
    const [lastTab, setLastTab] = useState<TabId>(activeTab);
    if (lastTab !== activeTab) {
        setLastTab(activeTab);
        if (lastTab === 'personnel' && boardAsk !== null) setBoardAsk(null);
    }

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
            nav={visibleNav}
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
                    {/* «Зарплата» used to stand here, shown on «Огляд» and
                        «Оплати» and hidden everywhere else — a control in the
                        chrome that belonged to one screen. Batch «Д6» moved it
                        into «Оплати» as «Розрахунок ЗП», beside the rates it
                        prices with. */}
                </div>
            }
            userName={userName}
            roleLabel={bundleLabel(role, roleLabel)}
            onLogout={() => void logout()}
            onOpenProfile={() => setProfileOpen(true)}
            permissions={permissions}
            isExternal={isExternal}
            // «И-6i»: on a computer «Розподіл» fills the panel's height and the
            // page has nothing to scroll; every other section scrolls as before.
            fill={activeTab === 'personnel'}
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
                sections={visibleNav.map((item) => item.id)}
                onGo={goToHit}
            />

            {/* «Ю»: only the section a change is about says so, in one line
                («Р-24»'s card above every section is gone). */}
            {changes.data?.entries[0] && fresh.get(activeTab) && (
                <ChangesStrip
                    entries={fresh.get(activeTab) ?? []}
                    upTo={changes.data.entries[0].at}
                />
            )}

            {hasNoSection && (
                <Card padding="md" className="w-full max-w-2xl">
                    <EmptyState
                        icon={<AlertTriangle size={20} aria-hidden="true" />}
                        title="Панель відкрито, але жоден розділ вам не доступний"
                        description={`Право «Відкриває панель керування» відчиняє двері, а кожен розділ за ними відкриває окреме право: ${NAV.filter(
                            (item: NavItem) => item.permission,
                        )
                            .map((item) => item.label)
                            .join(', ')}. Попросіть директора додати потрібне право вашій посаді.`}
                    />
                </Card>
            )}

            <TabPanel nested id="main" active={activeTab}>
                {!hasNoSection && dashboardData && (
                    <MainTab
                        data={dashboardData}
                        live={isLive}
                        canManageSystem={permissions.includes('manage_system')}
                        canViewActionLogs={permissions.includes('view_action_logs')}
                        canManagePosts={permissions.includes('manage_posts')}
                        canAssignRoles={permissions.includes('assign_roles')}
                        canOverrideAttendance={permissions.includes('override_attendance')}
                        canEditContacts={permissions.includes('register_workers')}
                        canSeePay={permissions.includes('export_salary')}
                        canViewProduction={permissions.includes('view_production')}
                        canManageProduction={permissions.includes('manage_production')}
                        canCorrectProduction={permissions.includes('correct_production')}
                        canEraseLabels={permissions.includes('erase_labels')}
                        canArchive={permissions.includes('archive_workers')}
                        goToJournal={() => setActiveTab('audit')}
                        openScheme={canOpenBoard ? openScheme : undefined}
                        viewerRole={role || ''}
                        viewerRank={viewerRank}
                        viewerCode={adminCode ?? null}
                        loadData={loadData}
                        attDate={attDate}
                        setAttDate={setAttDate}
                        showDrafts={showDrafts}
                        setShowDrafts={setShowDrafts}
                    />
                )}
            </TabPanel>
            {/* «КЯ-4»: «Виробництво» on its own, for a reader of the floor
                without «Огляд» (a senior) — the nav hides it from everybody
                who reads it inside «Огляд». */}
            <TabPanel nested id="production" active={activeTab}>
                <ProductionSection
                    attDate={attDate}
                    setAttDate={setAttDate}
                    canManage={permissions.includes('manage_production')}
                    canCorrect={permissions.includes('correct_production')}
                    canErase={permissions.includes('erase_labels')}
                />
            </TabPanel>
            <TabPanel nested id="quality" active={activeTab}>
                <QualityTab
                    canManage={permissions.includes('manage_system')}
                    canManageProduction={permissions.includes('manage_production')}
                />
            </TabPanel>
            <TabPanel nested id="warehouse" active={activeTab}>
                {dashboardData && (
                    <WarehouseTab
                        materials={dashboardData.materials}
                        specs={dashboardData.specs}
                        loadData={loadData}
                        permissions={permissions}
                    />
                )}
            </TabPanel>
            <TabPanel nested id="batteries" active={activeTab}>
                <BatteriesTab
                    canManage={permissions.includes('manage_system')}
                    canViewWarehouse={permissions.includes('view_warehouse')}
                    canManageWarehouse={permissions.includes('manage_warehouse')}
                />
            </TabPanel>
            <TabPanel nested id="orders" active={activeTab}>
                <OrdersTab live={permissions.includes('view_all_logs')} />
            </TabPanel>
            <TabPanel nested id="people" active={activeTab}>
                {dashboardData && (
                    <PeopleTab
                        workers={dashboardData.workers}
                        liveAttendance={dashboardData.liveAttendance}
                        canManageSystem={permissions.includes('manage_system')}
                        canViewActionLogs={permissions.includes('view_action_logs')}
                        canAssignRoles={permissions.includes('assign_roles')}
                        canOverrideAttendance={permissions.includes('override_attendance')}
                        canRegister={permissions.includes('register_workers')}
                        mayEndTrial={mayEndTrial}
                        // «This person has left» lands on HR's desk first, so
                        // HR archives and restores. Since «Ш-3» the archive is
                        // the only way off the roster; `delete_workers` opens
                        // nothing.
                        canArchive={permissions.includes('archive_workers')}
                        canSetEmployment={permissions.includes('export_salary')}
                        canViewProduction={permissions.includes('view_production')}
                        canCorrectProduction={permissions.includes('correct_production')}
                        viewerCode={adminCode ?? null}
                        viewerRole={role || ''}
                        viewerRank={viewerRank}
                        stealthGuard={guards?.stealth ?? null}
                        attDate={attDate}
                        loadData={loadData}
                        focusWorkerId={focusWorkerId}
                    />
                )}
            </TabPanel>
            {/* «Розподіл» («И-6e»): the board itself, without its page's top
                bar. «Відкрити картку» opens «Люди» here instead of reloading
                the panel through `?worker=`. */}
            <TabPanel
                nested
                id="personnel"
                active={activeTab}
                className="lg:flex lg:min-h-0 lg:flex-1 lg:flex-col"
            >
                <Suspense fallback={<Skeleton lines={8} />}>
                    <PersonnelBoard
                        embedded
                        onOpenCard={(workerId) => goToHit({ section: 'people', workerId })}
                        {...(boardAsk && { initialMode: boardAsk })}
                    />
                </Suspense>
            </TabPanel>
            {/* «Прохідна» («ХК-6»): the door's day beside the foreman's mark. */}
            <TabPanel nested id="door" active={activeTab}>
                <DoorTab canImport={permissions.includes('manage_system')} />
            </TabPanel>
            <TabPanel nested id="payments" active={activeTab}>
                <PaymentsTab
                    canPay={permissions.includes('export_salary')}
                    canOverride={permissions.includes('override_attendance')}
                />
            </TabPanel>
            {/* adminCode is the director's own payroll number -- PrintPanel only
                uses it to gate the workers query, same as the foreman panel.
                `printFor` is the server's own answer and is threaded through:
                without it the panel fell back to «nobody» and told a
                whole-plant printer they had no trade («Р-1»). */}
            <TabPanel nested id="print" active={activeTab}>
                <PrintPanel
                    foremanCode={adminCode || ''}
                    permissions={permissions}
                    printFor={printFor}
                    selfName={fullName}
                    selfPrintRole={printRole}
                />
            </TabPanel>
            <TabPanel nested id="instructions" active={activeTab}>
                <InstructionsTab />
            </TabPanel>
            <TabPanel nested id="printers" active={activeTab}>
                <PrintersTab />
            </TabPanel>
            <TabPanel nested id="audio" active={activeTab}>
                <AudioTab />
            </TabPanel>
            <TabPanel nested id="system" active={activeTab}>
                <SystemTab
                    viewerRole={role || ''}
                    viewerRank={viewerRank}
                    canManageAccesses={permissions.includes('manage_accesses')}
                />
            </TabPanel>
            <TabPanel nested id="changes" active={activeTab}>
                <ChangesTab />
            </TabPanel>
            <TabPanel nested id="devices" active={activeTab}>
                <DevicesTab />
            </TabPanel>
            <TabPanel nested id="audit" active={activeTab}>
                <AuditTab canManageAccesses={permissions.includes('manage_accesses')} />
            </TabPanel>
            <VersionLine version={changes.data?.version} />
        </AppShell>
    );
}
