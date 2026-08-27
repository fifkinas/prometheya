import { useCallback, useMemo, useRef, useState, lazy, Suspense } from 'react';
import { CalendarDays, TrendingUp } from 'lucide-react';

import { Card, CardHeader, Collapsible, Switch } from '@/components/ui';
import type { RosterStatusFilter } from '@/features/control-panel/sections/director.utils';

// recharts is ~96 KiB of the director chunk and none of it is needed to paint
// the metrics or the worker cards. Loading it separately lets the dashboard
// shell appear first; the chart drops into a box whose height is already fixed.
const PhasesChart = lazy(() => import('@/features/control-panel/sections/widgets/PhasesChart'));
import WorkerDossierModal from '@/features/control-panel/sections/WorkerDossierModal';
import type { StaffMember } from '@/api/admin.api';
import type { DashboardData } from '@/features/control-panel/sections/useDirectorData';

import StatsRow from '@/features/control-panel/sections/widgets/StatsRow';
import OutputPanel from '@/features/control-panel/sections/widgets/OutputPanel';
import ExportPanel from '@/features/control-panel/sections/widgets/ExportPanel';
import LiveShiftsPanel from '@/features/control-panel/sections/widgets/LiveShiftsPanel';
import PrintMatrixPanel from '@/features/control-panel/sections/widgets/PrintMatrixPanel';
import RosterPanel from '@/features/control-panel/sections/widgets/RosterPanel';
import SalaryRatesPanel from '@/features/control-panel/sections/widgets/SalaryRatesPanel';
import SpecializationsPanel from '@/features/control-panel/sections/widgets/SpecializationsPanel';
import BroadcastPanel from '@/features/control-panel/sections/widgets/BroadcastPanel';
import ChangeFeed from '@/features/control-panel/sections/widgets/ChangeFeed';

interface MainTabProps {
    data: DashboardData;
    /** The push channel is up — StatsRow shows the live dot. */
    live: boolean;
    /** Passed to the dossier: only a manage_system holder may grant elite access. */
    canGrantElite: boolean;
    /**
     * Whether the viewer may put a «набір прав» on a person — `assign_roles`,
     * split off manage_system on 27.08.2026 so the HR manager could keep a
     * foreman's card whole. Separate from `canGrantElite` because the two
     * answer different questions: this one opens the dossier's «Права» tab,
     * that one opens the stealth block and the elite switch.
     */
    canAssignRoles: boolean;
    /** Passed to the dossier: who may rewrite and erase somebody else's day. */
    canOverrideAttendance: boolean;
    /** Passed to the dossier: who may read and change a person's contacts. */
    canEditContacts: boolean;
    /** export_salary — whether the dossier opens its «Оплати» tab. */
    canSeePay: boolean;
    /**
     * Switch the panel to «Журнал». Handed down rather than routed because the
     * panel's sections are tab state, not URLs — the same reason the global
     * search jumps between them through a callback.
     */
    goToJournal?: (() => void) | undefined;
    /** The viewer's own system role — the dossier offers only roles below it. */
    viewerRole: string;
    /** The viewer's own payroll number, so the dossier knows when it is theirs. */
    viewerCode: string | null;
    loadData: () => void;
    attDate: string;
    setAttDate: (date: string) => void;
    /** «Показати чернетки» — see useDirectorData. */
    showDrafts: boolean;
    setShowDrafts: (show: boolean) => void;
    rateHigh: number;
    setRateHigh: (rate: number) => void;
    rateLow: number;
    setRateLow: (rate: number) => void;
}

export default function MainTab({
    data,
    live,
    canGrantElite,
    canAssignRoles,
    canOverrideAttendance,
    canEditContacts,
    canSeePay,
    goToJournal,
    viewerRole,
    viewerCode,
    loadData,
    attDate,
    setAttDate,
    showDrafts,
    setShowDrafts,
    rateHigh,
    setRateHigh,
    rateLow,
    setRateLow,
}: MainTabProps) {
    const { liveShifts, analytics, liveAttendance, workers, phasesData } = data;

    /**
     * Whose dossier is open — an id, and the object is looked up from `workers`
     * on every render.
     *
     * This used to be `useState<StaffMember | null>` holding the object itself:
     * a snapshot taken the moment the card was clicked, which nothing ever
     * refreshed. The dossier's «Доступ до Панелі керування» switch reads
     * `worker.is_elite` from it, so the grant looked broken — the request
     * succeeded, the invalidation refetched `data.workers`, and the switch
     * still snapped back under the director's finger because the object behind
     * it was the frozen copy. Anything else the dossier shows was equally
     * stale; the switch is only where it was visible.
     */
    const [selectedWorkerId, setSelectedWorkerId] = useState<number | null>(null);
    const selectedWorker = useMemo(
        () => workers.find((w) => w.id === selectedWorkerId) ?? null,
        [workers, selectedWorkerId],
    );

    // Stable identity, so the memoized worker cards are not all re-rendered by
    // every dashboard push — see WorkerCard in RosterPanel.
    const selectWorker = useCallback((worker: StaffMember) => setSelectedWorkerId(worker.id), []);

    // The roster's attendance filter lives here, not inside RosterPanel: the
    // counters above drive it, and a counter cannot reach state below itself.
    const [statusFilter, setStatusFilter] = useState<RosterStatusFilter>('all');
    const rosterRef = useRef<HTMLDivElement>(null);

    const focusRoster = useCallback((filter: RosterStatusFilter) => {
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
                    canGrantElite={canGrantElite}
                    canAssignRoles={canAssignRoles}
                    canOverrideAttendance={canOverrideAttendance}
                    canEditContacts={canEditContacts}
                    canSeePay={canSeePay}
                    viewerCode={viewerCode}
                    viewerRole={viewerRole}
                    onClose={() => setSelectedWorkerId(null)}
                    loadData={loadData}
                    liveAttendance={liveAttendance}
                    liveShifts={liveShifts}
                    attDate={attDate}
                />
            )}

            {/* The date used to be buried inside the roster card, though it
                governs the counters and the HR calendar too. Both controls
                that decide *which day's data this whole screen shows* now sit
                together, above the first thing they change. */}
            <Card padding="md">
                <div className="flex flex-col gap-4 sm:flex-row sm:items-end sm:justify-between sm:gap-6">
                    <label className="flex min-w-0 flex-col gap-2">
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
                    <Switch
                        checked={showDrafts}
                        onChange={setShowDrafts}
                        label="Показати чернетки"
                        description="Явка бригад, які ще не натиснули «Зберегти зміну»"
                        className="sm:max-w-[420px]"
                    />
                </div>
            </Card>

            <StatsRow data={data} live={live} onFocusRoster={focusRoster} />

            {/* The two things that answer «що зараз на заводі»: who is on
                shift, and who is on the floor. Everything else on this screen
                is a question somebody comes here to ask, not a thing they need
                in front of them, so it folds below. */}
            <LiveShiftsPanel
                visibleLiveShifts={visibleLiveShifts}
                canSubmitForForeman={canOverrideAttendance}
            />

            {/* Directly under the live picture, because it answers the other
                half of the same question: that panel is «що зараз», this one
                is «що сталося, поки мене не було» (C-14).

                Behind canGrantElite — which doubles as «holds manage_system»
                here, as it does for the final merge below. The journal moved
                to that right on 26.08.2026 (audit L-1): it carries temporary
                passwords, stealth reasons and edited phone numbers in plain
                text, and an elite foreman opening this panel is exactly who
                ACCESS_CONTROL_PANEL says may see the panel and not the log. */}
            {canGrantElite && <ChangeFeed goToJournal={goToJournal} />}

            {/* scroll-mt: the app's header is sticky, so a bare scrollIntoView
                parks the card's title underneath it. */}
            <div ref={rosterRef} className="scroll-mt-[80px]">
                <RosterPanel
                    workers={workers}
                    liveAttendance={liveAttendance}
                    onSelectWorker={selectWorker}
                    attDate={attDate}
                    statusFilter={statusFilter}
                    setStatusFilter={setStatusFilter}
                    viewerCode={viewerCode}
                />
            </div>

            {/* Open by default, because it is the one fold that answers a
                question about TODAY rather than about how the plant is set
                up — and it is where the shop's output for the day is read. */}
            <Collapsible title="Виробіток за день" storageKey="director_fold_output" defaultOpen>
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
                        the chart raises: the bars say the shop built 240 today,
                        and the only way to learn who built them used to be
                        waiting for the export. */}
                    <OutputPanel attDate={attDate} />
                </div>
            </Collapsible>

            <Collapsible title="Друк наклейок по типах" storageKey="director_fold_print">
                <PrintMatrixPanel analytics={analytics} />
            </Collapsible>

            {/* canGrantElite doubles as "holds manage_system" — the same
                permission that gates the final merge on the backend. */}
            <Collapsible title="Вивантаження та табель" storageKey="director_fold_export">
                <ExportPanel liveShifts={liveShifts} canRunFinalMerge={canGrantElite} />
            </Collapsible>

            <Collapsible title="Довідник посад" storageKey="director_fold_specs">
                <SpecializationsPanel />
            </Collapsible>

            <Collapsible title="Ставки для розрахунку ЗП" storageKey="director_fold_rates">
                <SalaryRatesPanel
                    rateHigh={rateHigh}
                    setRateHigh={setRateHigh}
                    rateLow={rateLow}
                    setRateLow={setRateLow}
                />
            </Collapsible>

            <Collapsible title="Оголошення для бригадирів" storageKey="director_fold_broadcast">
                <BroadcastPanel />
            </Collapsible>
        </div>
    );
}
