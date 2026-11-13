import { useCallback, useMemo, useRef, useState } from 'react';
import { CalendarDays } from 'lucide-react';

import { Card, TabPanel, Tabs } from '@/components/ui';
import type { RosterStatusFilter } from '@/features/control-panel/sections/director.utils';

import WorkerDossierModal from '@/features/control-panel/sections/WorkerDossierModal';
import type { StaffMember } from '@/api/admin.api';
import type { DashboardData } from '@/features/control-panel/sections/useDirectorData';

import PhaseDynamics from '@/features/control-panel/sections/widgets/PhaseDynamics';
import StatsRow from '@/features/control-panel/sections/widgets/StatsRow';
import ProductionPanel from '@/features/control-panel/sections/production/ProductionPanel';
import ExportPanel from '@/features/control-panel/sections/widgets/ExportPanel';
import LiveShiftsPanel from '@/features/control-panel/sections/widgets/LiveShiftsPanel';
import PrintMatrixPanel from '@/features/control-panel/sections/widgets/PrintMatrixPanel';
import RosterPanel from '@/features/control-panel/sections/widgets/RosterPanel';
import SpecializationsPanel from '@/features/control-panel/sections/widgets/SpecializationsPanel';
import MyAttendanceCard from '@/features/control-panel/sections/widgets/MyAttendanceCard';
import { useUiSettings } from '@/features/auth/hooks/useUiSettings';
import OverviewToday from '@/features/panel-overview/OverviewToday';
import WhoSitsWhere from '@/features/panel-overview/WhoSitsWhere';
import { rankOf } from '@/lib/roles';

interface MainTabProps {
    data: DashboardData;
    /** The push channel is up — StatsRow shows the live dot. */
    live: boolean;
    /** manage_system — the final merge, stealth in the dossier. */
    canManageSystem: boolean;
    /**
     * view_action_logs — the «Останні зміни» feed, a slice of the plant-wide
     * journal. Its own right since 24.09.2026 («Р-16»), the same one the
     * «Журнал» section and GET /director/action-logs are behind.
     */
    canViewActionLogs: boolean;
    /**
     * manage_posts — the «Посади» tab. The dictionary is refused to anybody
     * else, so the tab is not drawn for them rather than drawn empty
     * («Р-16», 25.09.2026). Optional so an older caller keeps the tab.
     */
    canManagePosts?: boolean;
    /**
     * Whether the viewer may edit a person's rights — `assign_roles`, split
     * off manage_system on 27.08.2026 so the HR manager could keep a
     * foreman's card whole. Separate from `canManageSystem` because the two
     * answer different questions: this one opens the dossier's «Права» tab,
     * that one opens the stealth block and the journal.
     */
    canAssignRoles: boolean;
    /** Passed to the dossier: who may rewrite and erase somebody else's day. */
    canOverrideAttendance: boolean;
    /** Passed to the dossier: who may read and change a person's contacts. */
    canEditContacts: boolean;
    /** export_salary — whether the dossier opens its «Оплати» tab. */
    canSeePay: boolean;
    /**
     * view_production — the «Виробництво» panel under the phase chart, and
     * the dossier's «Сканування» tab. The panel is the floor's scans, and a
     * reader without the right sees the chart alone rather than a panel that
     * answers 403. Required, so a new caller has to decide it.
     */
    canViewProduction: boolean;
    /** manage_production — the «Столи» tab and the label bin. */
    canManageProduction: boolean;
    /** correct_production («КЯ-4») — the defect shelf's exits and «Знайти виріб»'s corrections. */
    canCorrectProduction?: boolean;
    /** erase_labels — whether the label bin offers «Стерти назавжди». */
    canEraseLabels: boolean;
    /** archive_workers — whether the dossier offers «Архівувати». */
    canArchive: boolean;
    /**
     * Switch the panel to «Журнал». Handed down rather than routed because the
     * panel's sections are tab state, not URLs — the same reason the global
     * search jumps between them through a callback.
     */
    goToJournal?: (() => void) | undefined;
    /**
     * «Р-27», pass 3b: the «Усі» of «Нововведення» and the «Усі замовлення» of
     * the orders card on «Огляд». Absent, the links are not drawn — the panel
     * that mounts this decides where they lead.
     */
    goToChanges?: (() => void) | undefined;
    /**
     * Opens the one person card (S8c) — a seat on «Хто де сидить» calls it.
     * Without it a seat opens this tab's own dossier, as before «Р-27».
     */
    openPerson?: ((workerId: number) => void) | undefined;
    goToOrders?: (() => void) | undefined;
    /** «Схема залу» on «Виробництво»: «Розподіл» in «Схема»; absent below rank 5. */
    openScheme?: (() => void) | undefined;
    /** The viewer's own system role — the dossier offers only roles below it. */
    viewerRole: string;
    /**
     * The rank of that role, as the server computed it («Л-2d», fix 8).
     * `null` when the answer is missing — an older bundle against a newer
     * server — and then the local table decides, as it always did.
     */
    viewerRank?: number | null;
    /** The viewer's own payroll number, so the dossier knows when it is theirs. */
    viewerCode: string | null;
    loadData: () => void;
    attDate: string;
    setAttDate: (date: string) => void;
    /** «Показати чернетки» — see useDirectorData. */
    showDrafts: boolean;
    setShowDrafts: (show: boolean) => void;
    /**
     * «Р-27d» 3d-3: the one view the panel's tab asked for. Given, the strip
     * «Розділи огляду» is not drawn — it became the panel's own tabs — and a
     * jump inside («Табель», «Хто де сидить») goes through `onView`.
     */
    view?: OverviewView | undefined;
    onView?: ((view: OverviewView) => void) | undefined;
}

export type OverviewView = 'today' | 'hall' | 'export' | 'output' | 'specs' | 'print';

/**
 * The questions «Огляд» answers, one tab each.
 *
 * Everything below the roster used to be a stack of Collapsible folds — six of
 * them, all shut, so reading the day's output or changing a rate meant
 * scrolling past the whole screen and remembering which fold it was in (owner,
 * 27.08.2026). A tab strip says what the screen contains before anything is
 * opened, which is the thing a fold cannot do.
 *
 * Ordered by how often the plant asks, which the owner corrected on
 * 28.08.2026: today's picture, then the paperwork that has a deadline on it,
 * then what was built, then the dictionary — and the print matrix last, being
 * the one nobody opens twice a month.
 *
 * Two tabs left this strip the same day, each to the screen that already
 * answers its question. «Ставки» is in «Оплати», beside the money it decides;
 * «Оголошення» is in «Звук», beside the schedule and the volume.
 *
 * «Р-27», pass 3b (S5, S7): «Огляд» is the day on one screen, and
 * «Хто де сидить» follows it. The counters, the foremen's live list and the
 * roster the first tab used to stack moved to «Вивантаження й табель», where
 * the card «Люди сьогодні» sends the reader with its «Табель».
 */
const OVERVIEW_TABS = [
    { id: 'today', label: 'Огляд' },
    { id: 'hall', label: 'Хто де сидить' },
    { id: 'export', label: 'Вивантаження й табель' },
    // Named for what it holds since «З-8»: the phase chart and the stations'
    // panel under it (owner's brief K6).
    { id: 'output', label: 'Виробництво' },
    { id: 'specs', label: 'Посади' },
    { id: 'print', label: 'Друк' },
];

export default function MainTab({
    data,
    live,
    canManageSystem,
    canViewActionLogs,
    canManagePosts = true,
    canAssignRoles,
    canOverrideAttendance,
    canEditContacts,
    canSeePay,
    canViewProduction,
    canManageProduction,
    canCorrectProduction = false,
    canEraseLabels,
    canArchive,
    goToJournal,
    goToChanges,
    goToOrders,
    openPerson,
    openScheme,
    viewerRole,
    viewerRank = null,
    viewerCode,
    loadData,
    attDate,
    setAttDate,
    showDrafts,
    setShowDrafts,
    view,
    onView,
}: MainTabProps) {
    const { liveShifts, analytics, liveAttendance, workers } = data;

    /**
     * Whose dossier is open — an id, and the object is looked up from `workers`
     * on every render.
     *
     * This used to be `useState<StaffMember | null>` holding the object itself:
     * a snapshot taken the moment the card was clicked, which nothing ever
     * refreshed. The dossier's panel-access switch of the time read its flag
     * from it, so the grant looked broken — the request succeeded, the
     * invalidation refetched `data.workers`, and the switch still snapped back
     * under the director's finger because the object behind it was the frozen
     * copy. Anything else the dossier shows was equally stale; the switch is
     * only where it was visible.
     */
    const [selectedWorkerId, setSelectedWorkerId] = useState<number | null>(null);
    const selectedWorker = useMemo(
        () => workers.find((w) => w.id === selectedWorkerId) ?? null,
        [workers, selectedWorkerId],
    );

    // Stable identity, so the memoized worker cards are not all re-rendered by
    // every dashboard push — see WorkerCard in RosterPanel.
    const selectWorker = useCallback((worker: StaffMember) => setSelectedWorkerId(worker.id), []);

    // Which section is open. Deliberately not persisted: unlike the folds it
    // replaces, this strip is visible, so a panel that reopened on «Друк»
    // because somebody looked at the print matrix last Tuesday would be a
    // screen that had silently moved.
    const [ownSection, setOwnSection] = useState<string>('today');
    const section: string = view ?? ownSection;
    const setSection = useCallback(
        (next: string) => {
            if (view !== undefined) onView?.(next as OverviewView);
            else setOwnSection(next);
        },
        [view, onView],
    );
    const tabs = canManagePosts ? OVERVIEW_TABS : OVERVIEW_TABS.filter((tab) => tab.id !== 'specs');

    // The roster's attendance filter lives here, not inside RosterPanel: the
    // counters above drive it, and a counter cannot reach state below itself.
    const [statusFilter, setStatusFilter] = useState<RosterStatusFilter>('all');

    // «Підсвічувати оформлення», read from the session this panel has already
    // fetched and handed to the roster. It is read here rather than down there
    // so the roster stays a component that renders what it is given.
    const { show_employment_tint: showTint } = useUiSettings();
    const rosterRef = useRef<HTMLDivElement>(null);

    const focusRoster = useCallback(
        (filter: RosterStatusFilter) => {
            // The counters and the roster share «Вивантаження й табель» since
            // «Р-27» pass 3b, but a jump can arrive with another section open —
            // scrolling to a card that is not rendered lands nowhere at all.
            setSection('export');
            setStatusFilter(filter);
            // Never animated: no smooth scrolling anywhere (owner, 30.10.2026).
            rosterRef.current?.scrollIntoView({ behavior: 'auto', block: 'start' });
        },
        [setSection],
    );

    // No client-side stealth filter here anymore: the backend excludes both
    // stealth levels from /director/shifts/live itself (is_hidden and
    // is_hidden_from_status, NULL-safe). Filtering again from the roster
    // payload would re-hide someone the moment the two queries disagreed.
    const visibleLiveShifts = liveShifts;

    // «Огляд» and «Хто де сидить» are sized to the window («Р-27», S5/S7):
    // the date card, the viewer's own mark and the page's bottom margin would
    // push them below the fold, and neither screen reads a chosen day.
    const fitsWindow = section === 'today' || section === 'hall';
    const rank = rankOf(viewerRank, viewerRole);

    return (
        <div
            className={`flex flex-col animate-fade-in ${fitsWindow ? 'gap-3 lg:gap-[14px]' : 'gap-8 pb-12'}`}
        >
            {selectedWorker && (
                <WorkerDossierModal
                    worker={selectedWorker}
                    canManageSystem={canManageSystem}
                    canAssignRoles={canAssignRoles}
                    canOverrideAttendance={canOverrideAttendance}
                    canEditContacts={canEditContacts}
                    canSeePay={canSeePay}
                    canViewProduction={canViewProduction}
                    canCorrectProduction={canCorrectProduction}
                    canArchive={canArchive}
                    viewerCode={viewerCode}
                    viewerRole={viewerRole}
                    viewerRank={viewerRank}
                    onClose={() => setSelectedWorkerId(null)}
                    loadData={loadData}
                    liveAttendance={liveAttendance}
                    liveShifts={liveShifts}
                    attDate={attDate}
                />
            )}

            {view === undefined && (
                <Tabs tabs={tabs} active={section} onChange={setSection} label="Розділи огляду" />
            )}

            {/* The date governs the counters, the roster, the HR calendar and
                the stations' panel alike, so it sits above every section that
                reads a day. «Огляд» and «Хто де сидить» are today by
                construction and leave it out. «Показати чернетки» lives in the
                roster's own header, next to the list it narrows. */}
            {!fitsWindow && (
                <>
                    <Card padding="md">
                        <label className="flex min-w-0 max-w-full flex-col gap-2 sm:max-w-[280px]">
                            <span className="flex items-center gap-2 text-sm font-semibold text-ink">
                                <CalendarDays size={16} aria-hidden="true" />
                                Дані за день
                            </span>
                            <input
                                type="date"
                                value={attDate}
                                onChange={(e) => setAttDate(e.target.value)}
                                className="min-w-0 max-w-full rounded-lg border border-line-strong bg-surface-raised/50 px-4 py-3 text-sm font-semibold text-ink shadow-sm outline-none transition-colors focus:border-accent"
                            />
                        </label>
                    </Card>

                    <MyAttendanceCard />
                </>
            )}

            <TabPanel id="today" active={section} nested={view !== undefined}>
                <OverviewToday
                    data={data}
                    viewerCode={viewerCode}
                    canViewProduction={canViewProduction}
                    rank={rank}
                    onOpenTimesheet={() => setSection('export')}
                    onOpenHall={() => setSection('hall')}
                    onOpenChanges={goToChanges}
                    onOpenOrders={goToOrders}
                />
            </TabPanel>

            <TabPanel id="hall" active={section} nested={view !== undefined}>
                <WhoSitsWhere
                    workers={workers}
                    canViewProduction={canViewProduction}
                    rank={rank}
                    canViewActionLogs={canViewActionLogs}
                    // The one person card when the panel hands it over, else
                    // the dossier this tab already opens off a roster card.
                    onPersonClick={openPerson ?? setSelectedWorkerId}
                    onOpenJournal={goToJournal}
                />
            </TabPanel>

            <TabPanel id="output" active={section} nested={view !== undefined}>
                <div className="flex flex-col gap-8">
                    <PhaseDynamics data={data} />

                    {/* Right under the chart, because it answers the question
                        the chart raises: the bars say what the foreman wrote,
                        and this says what the stations saw, per stage and per
                        person, with «Звірка» setting the two side by side («З-8»,
                        11.09.2026 — it replaced «Хто скільки зробив», which
                        read the foreman's book alone). Behind view_production:
                        a reader holding view_all_logs only (HR) sees the chart
                        and nothing here, and still reads one person's output
                        on «Люди» → «Виробіток». */}
                    {canViewProduction && (
                        <ProductionPanel
                            attDate={attDate}
                            canManage={canManageProduction}
                            canCorrect={canCorrectProduction}
                            canErase={canEraseLabels}
                            onOpenScheme={openScheme}
                            isProgrammer={viewerRole === 'programmer'}
                        />
                    )}
                </div>
            </TabPanel>

            <TabPanel id="print" active={section} nested={view !== undefined}>
                <PrintMatrixPanel analytics={analytics} />
            </TabPanel>

            {/* «Панель › Зміна › День» («Р-27d» 3d-2): the shift's life,
                draft → closed → exported, one block under another — who has
                handed in («Статуси бригадирів»), the merge and download
                («Зведення та вивантаження»), and under its header
                «Закриття дня» with «Фінальне зведення». Each act is the one
                it was on «Вивантаження й табель». The counters and the roster
                follow until «Люди › Явка» takes them (3d-1). manage_system is
                the same permission that gates the final merge on the backend. */}
            <TabPanel id="export" active={section} nested={view !== undefined}>
                <div className="flex flex-col gap-8">
                    <LiveShiftsPanel
                        visibleLiveShifts={visibleLiveShifts}
                        canSubmitForForeman={canOverrideAttendance}
                        attDate={attDate}
                    />

                    <ExportPanel liveShifts={liveShifts} canRunFinalMerge={canManageSystem} />

                    <StatsRow data={data} live={live} onFocusRoster={focusRoster} />

                    {/* scroll-mt: the app's header is sticky, so a bare
                        scrollIntoView parks the card's title underneath it. */}
                    <div ref={rosterRef} className="scroll-mt-[80px]">
                        <RosterPanel
                            workers={workers}
                            liveAttendance={liveAttendance}
                            onSelectWorker={selectWorker}
                            attDate={attDate}
                            statusFilter={statusFilter}
                            setStatusFilter={setStatusFilter}
                            viewerCode={viewerCode}
                            showDrafts={showDrafts}
                            setShowDrafts={setShowDrafts}
                            showTint={showTint}
                        />
                    </div>
                </div>
            </TabPanel>

            {canManagePosts && (
                <TabPanel id="specs" active={section} nested={view !== undefined}>
                    {/* «Л-2d», fix 2: the flag decides how the bundle list is
                    ASKED for — the posts' own bundles ride along only for a
                    MANAGE_SYSTEM reader, and the request is refused outright
                    for anybody else. */}
                    <SpecializationsPanel canManageSystem={canManageSystem} />
                </TabPanel>
            )}
        </div>
    );
}
