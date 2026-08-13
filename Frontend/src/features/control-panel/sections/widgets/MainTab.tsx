import { useState, useMemo, lazy, Suspense } from 'react';
import { TrendingUp } from 'lucide-react';

// recharts is ~96 KiB of the director chunk and none of it is needed to paint
// the metrics or the worker cards. Loading it separately lets the dashboard
// shell appear first; the chart drops into a box whose height is already fixed.
const PhasesChart = lazy(() => import('@/features/control-panel/sections/widgets/PhasesChart'));
import WorkerDossierModal from '@/features/control-panel/sections/WorkerDossierModal';
import type { StaffMember } from '@/api/admin.api';
import type { DashboardData } from '@/features/control-panel/sections/useDirectorData';

import StatsRow from '@/features/control-panel/sections/widgets/StatsRow';
import LiveShiftsPanel from '@/features/control-panel/sections/widgets/LiveShiftsPanel';
import PrintMatrixPanel from '@/features/control-panel/sections/widgets/PrintMatrixPanel';
import RosterPanel from '@/features/control-panel/sections/widgets/RosterPanel';
import SalaryRatesPanel from '@/features/control-panel/sections/widgets/SalaryRatesPanel';
import SpecializationsPanel from '@/features/control-panel/sections/widgets/SpecializationsPanel';
import BroadcastPanel from '@/features/control-panel/sections/widgets/BroadcastPanel';

interface MainTabProps {
    data: DashboardData;
    /** Passed to the dossier: only a manage_system holder may grant elite access. */
    canGrantElite: boolean;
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
    canGrantElite,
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

    const stealthIds = useMemo(
        () => new Set(workers.filter((w) => w.is_hidden).map((w) => w.id)),
        [workers],
    );
    const visibleLiveShifts = useMemo(
        () => liveShifts.filter((s) => !stealthIds.has(s.foreman_id)),
        [liveShifts, stealthIds],
    );

    return (
        <div className="flex flex-col gap-8 animate-fade-in pb-12">
            {selectedWorker && (
                <WorkerDossierModal
                    worker={selectedWorker}
                    canGrantElite={canGrantElite}
                    onClose={() => setSelectedWorker(null)}
                    loadData={loadData}
                    liveAttendance={liveAttendance}
                    liveShifts={liveShifts}
                />
            )}

            <StatsRow analytics={analytics} />

            <div className="bg-surface border border-surface-raised rounded-lg p-8 shadow-lg">
                <h2 className="flex items-center gap-2 text-xl font-semibold text-accent-text mb-8">
                    <TrendingUp size={16} aria-hidden="true" />
                    Динаміка по фазах (Сьогодні)
                </h2>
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
            </div>

            <div className="grid grid-cols-1 lg:grid-cols-2 gap-8">
                <LiveShiftsPanel visibleLiveShifts={visibleLiveShifts} />
                <PrintMatrixPanel analytics={analytics} />
            </div>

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
