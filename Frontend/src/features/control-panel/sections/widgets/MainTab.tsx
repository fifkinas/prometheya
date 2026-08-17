import { useState, lazy, Suspense } from 'react';
import { TrendingUp } from 'lucide-react';

import { Card, CardHeader } from '@/components/ui';

// recharts is ~96 KiB of the director chunk and none of it is needed to paint
// the metrics or the worker cards. Loading it separately lets the dashboard
// shell appear first; the chart drops into a box whose height is already fixed.
const PhasesChart = lazy(() => import('@/features/control-panel/sections/widgets/PhasesChart'));
import WorkerDossierModal from '@/features/control-panel/sections/WorkerDossierModal';
import type { StaffMember } from '@/api/admin.api';
import type { DashboardData } from '@/features/control-panel/sections/useDirectorData';

import StatsRow from '@/features/control-panel/sections/widgets/StatsRow';
import ExportPanel from '@/features/control-panel/sections/widgets/ExportPanel';
import LiveShiftsPanel from '@/features/control-panel/sections/widgets/LiveShiftsPanel';
import PrintMatrixPanel from '@/features/control-panel/sections/widgets/PrintMatrixPanel';
import RosterPanel from '@/features/control-panel/sections/widgets/RosterPanel';
import SalaryRatesPanel from '@/features/control-panel/sections/widgets/SalaryRatesPanel';
import SpecializationsPanel from '@/features/control-panel/sections/widgets/SpecializationsPanel';
import BroadcastPanel from '@/features/control-panel/sections/widgets/BroadcastPanel';

interface MainTabProps {
    data: DashboardData;
    /** The push channel is up — StatsRow shows the live dot. */
    live: boolean;
    /** Passed to the dossier: only a manage_system holder may grant elite access. */
    canGrantElite: boolean;
    /** The viewer's own system role — the dossier offers only roles below it. */
    viewerRole: string;
    loadData: () => void;
    attDate: string;
    setAttDate: (date: string) => void;
    rateHigh: number;
    setRateHigh: (rate: number) => void;
    rateLow: number;
    setRateLow: (rate: number) => void;
}

export default function MainTab({
    data,
    live,
    canGrantElite,
    viewerRole,
    loadData,
    attDate,
    setAttDate,
    rateHigh,
    setRateHigh,
    rateLow,
    setRateLow,
}: MainTabProps) {
    const { liveShifts, analytics, liveAttendance, workers, phasesData } = data;

    const [selectedWorker, setSelectedWorker] = useState<StaffMember | null>(null);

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
                    viewerRole={viewerRole}
                    onClose={() => setSelectedWorker(null)}
                    loadData={loadData}
                    liveAttendance={liveAttendance}
                    liveShifts={liveShifts}
                    attDate={attDate}
                />
            )}

            <StatsRow data={data} live={live} />

            <Card padding="lg">
                <CardHeader
                    title={
                        <span className="flex items-center gap-2">
                            <TrendingUp size={16} aria-hidden="true" />
                            Динаміка по фазах (сьогодні)
                        </span>
                    }
                    action={
                        // The old top-level trend cards, demoted to two quiet
                        // figures — still visible, no longer competing for space.
                        <div className="flex shrink-0 flex-col items-end gap-0.5 text-sm text-ink-muted">
                            <span>
                                Останні 3 дні: {analytics?.global_trends?.last_3_days ?? 0} шт.
                            </span>
                            <span>
                                За тиждень: {analytics?.global_trends?.last_7_days ?? 0} шт.
                            </span>
                        </div>
                    }
                />
                {/* Fixed height, so the lazily-loaded chart lands in a box that
                    already exists and nothing below it moves. */}
                <div className="w-full h-[280px]">
                    <Suspense
                        fallback={
                            <div className="h-full w-full animate-pulse rounded-lg bg-surface-hover" />
                        }
                    >
                        <PhasesChart data={phasesData} />
                    </Suspense>
                </div>
            </Card>

            <div className="grid grid-cols-1 lg:grid-cols-2 gap-8">
                <LiveShiftsPanel visibleLiveShifts={visibleLiveShifts} />
                <PrintMatrixPanel analytics={analytics} />
            </div>

            {/* canGrantElite doubles as "holds manage_system" — the same
                permission that gates the final merge on the backend. */}
            <ExportPanel liveShifts={liveShifts} canRunFinalMerge={canGrantElite} />

            <RosterPanel
                workers={workers}
                liveAttendance={liveAttendance}
                attDate={attDate}
                setAttDate={setAttDate}
                onSelectWorker={setSelectedWorker}
            />

            <SpecializationsPanel />

            <SalaryRatesPanel
                rateHigh={rateHigh}
                setRateHigh={setRateHigh}
                rateLow={rateLow}
                setRateLow={setRateLow}
            />

            <BroadcastPanel />
        </div>
    );
}
