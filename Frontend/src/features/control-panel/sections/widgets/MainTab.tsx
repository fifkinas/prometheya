import { useCallback, useMemo, useRef, useState, lazy, Suspense } from 'react';
import { CalendarDays, TrendingUp } from 'lucide-react';

import { Card, CardHeader, TabPanel, Tabs } from '@/components/ui';
import type { RosterStatusFilter } from '@/features/control-panel/sections/director.utils';

// recharts is ~96 KiB of the director chunk and none of it is needed to paint
// the metrics or the worker cards. Loading it separately lets the dashboard
// shell appear first; the chart drops into a box whose height is already fixed.
const PhasesChart = lazy(() => import('@/features/control-panel/sections/widgets/PhasesChart'));
import WorkerDossierModal from '@/features/control-panel/sections/WorkerDossierModal';
import type { StaffMember } from '@/api/admin.api';
import type { DashboardData } from '@/features/control-panel/sections/useDirectorData';

import StatsRow from '@/features/control-panel/sections/widgets/StatsRow';
import ProductionPanel from '@/features/control-panel/sections/production/ProductionPanel';
import ExportPanel from '@/features/control-panel/sections/widgets/ExportPanel';
import LiveShiftsPanel from '@/features/control-panel/sections/widgets/LiveShiftsPanel';
import PrintMatrixPanel from '@/features/control-panel/sections/widgets/PrintMatrixPanel';
import RosterPanel from '@/features/control-panel/sections/widgets/RosterPanel';
import SpecializationsPanel from '@/features/control-panel/sections/widgets/SpecializationsPanel';
import ChangeFeed from '@/features/control-panel/sections/widgets/ChangeFeed';
import MyAttendanceCard from '@/features/control-panel/sections/widgets/MyAttendanceCard';
import { useUiSettings } from '@/features/auth/hooks/useUiSettings';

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
    /** view_all_logs — «Відмови за період» may be narrowed to one person («КЯ-2»). */
    canViewPersonLogs?: boolean;
    /** archive_workers — whether the dossier offers «Архівувати». */
    canArchive: boolean;
    /**
     * Switch the panel to «Журнал». Handed down rather than routed because the
     * panel's sections are tab state, not URLs — the same reason the global
     * search jumps between them through a callback.
     */
    goToJournal?: (() => void) | undefined;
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
}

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
 */
const OVERVIEW_TABS = [
    { id: 'today', label: 'Огляд' },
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
    canViewPersonLogs = false,
    canArchive,
    goToJournal,
    openScheme,
    viewerRole,
    viewerRank = null,
    viewerCode,
    loadData,
    attDate,
    setAttDate,
    showDrafts,
    setShowDrafts,
}: MainTabProps) {
    const { liveShifts, analytics, liveAttendance, workers, phasesData } = data;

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
    const [section, setSection] = useState('today');
    const tabs = canManagePosts ? OVERVIEW_TABS : OVERVIEW_TABS.filter((tab) => tab.id !== 'specs');

    // The roster's attendance filter lives here, not inside RosterPanel: the
    // counters above drive it, and a counter cannot reach state below itself.
    const [statusFilter, setStatusFilter] = useState<RosterStatusFilter>('all');

    // «Підсвічувати оформлення», read from the session this panel has already
    // fetched and handed to the roster. It is read here rather than down there
    // so the roster stays a component that renders what it is given.
    const { show_employment_tint: showTint } = useUiSettings();
    const rosterRef = useRef<HTMLDivElement>(null);

    const focusRoster = useCallback((filter: RosterStatusFilter) => {
        // The counters live on «Огляд» and so does the roster, but a jump from
        // a global search can arrive with another section open — scrolling to
        // a card that is not rendered lands nowhere at all.
        setSection('today');
        setStatusFilter(filter);
        rosterRef.current?.scrollIntoView({
            // docs/frontend.md: an animated jump is exactly what this setting
            // asks us not to do, and it can make a person motion-sick.
            behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches
                ? 'auto'
                : 'smooth',
            block: 'start',
        });
    }, []);

    // No client-side stealth filter here anymore: the backend excludes both
    // stealth levels from /director/shifts/live itself (is_hidden and
    // is_hidden_from_status, NULL-safe). Filtering again from the roster
    // payload would re-hide someone the moment the two queries disagreed.
    const visibleLiveShifts = liveShifts;

    return (
        <div className="flex flex-col gap-8 animate-fade-in pb-12">
            {selectedWorker && (
                <WorkerDossierModal
                    worker={selectedWorker}
                    canManageSystem={canManageSystem}
                    canAssignRoles={canAssignRoles}
                    canOverrideAttendance={canOverrideAttendance}
                    canEditContacts={canEditContacts}
                    canSeePay={canSeePay}
                    canViewProduction={canViewProduction}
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

            {/* The date governs the counters, the roster and the HR calendar
                alike, so it sits above all of them and outside the section
                strip: switching to «Виробництво» does not change which day is on
                screen, and a control that disappeared when it did would say
                otherwise. «Показати чернетки» moved into the roster's own
                header, next to the list it narrows. */}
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

            <Tabs tabs={tabs} active={section} onChange={setSection} label="Розділи огляду" />

            <TabPanel id="today" active={section}>
                <div className="flex flex-col gap-8">
                    <StatsRow data={data} live={live} onFocusRoster={focusRoster} />

                    {/* The two things that answer «що зараз на заводі»: who is
                        on shift, and who is on the floor. */}
                    <LiveShiftsPanel
                        visibleLiveShifts={visibleLiveShifts}
                        canSubmitForForeman={canOverrideAttendance}
                        attDate={attDate}
                    />

                    {/* Directly under the live picture, because it answers the
                        other half of the same question. That panel says what is
                        happening now; this one says what happened while the
                        reader was away (C-14).

                        Behind manage_system, as the final merge is. The
                        journal moved to that right on 26.08.2026 (audit L-1): it
                        carries temporary passwords, stealth reasons and edited
                        phone numbers in plain text, and a foreman granted the
                        panel is exactly who ACCESS_CONTROL_PANEL says may
                        see the panel and not the log. */}
                    {canViewActionLogs && <ChangeFeed goToJournal={goToJournal} />}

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

            <TabPanel id="output" active={section}>
                <div className="flex flex-col gap-8">
                    <div>
                        <CardHeader
                            title={
                                <span className="flex items-center gap-2">
                                    <TrendingUp size={16} aria-hidden="true" />
                                    Динаміка по фазах (сьогодні)
                                </span>
                            }
                            action={
                                // The old top-level trend cards, demoted to two
                                // quiet figures — still visible, no longer
                                // competing for space.
                                <div className="flex shrink-0 flex-col items-end gap-0.5 text-sm text-ink-muted">
                                    <span>
                                        Останні 3 дні: {analytics?.global_trends?.last_3_days ?? 0}{' '}
                                        шт.
                                    </span>
                                    <span>
                                        За тиждень: {analytics?.global_trends?.last_7_days ?? 0} шт.
                                    </span>
                                </div>
                            }
                        />
                        {/* Fixed height, so the lazily-loaded chart lands in a
                            box that already exists and nothing below it moves. */}
                        <div className="w-full h-[280px]">
                            <Suspense
                                fallback={
                                    <div className="h-full w-full animate-pulse rounded-lg bg-surface-hover" />
                                }
                            >
                                <PhasesChart data={phasesData} />
                            </Suspense>
                        </div>
                    </div>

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
                            canViewPersonLogs={canViewPersonLogs}
                        />
                    )}
                </div>
            </TabPanel>

            <TabPanel id="print" active={section}>
                <PrintMatrixPanel analytics={analytics} />
            </TabPanel>

            {/* manage_system is the same permission that gates the final
                merge on the backend. */}
            <TabPanel id="export" active={section}>
                <ExportPanel liveShifts={liveShifts} canRunFinalMerge={canManageSystem} />
            </TabPanel>

            {canManagePosts && (
                <TabPanel id="specs" active={section}>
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
