import { lazy, Suspense } from 'react';
import { TrendingUp } from 'lucide-react';

import { CardHeader } from '@/components/ui';
import type { DashboardData } from '@/features/control-panel/sections/useDirectorData';

// recharts is ~96 KiB of the director chunk and none of it is needed to paint
// the rest of the screen. Loading it separately lets the screen appear first;
// the chart drops into a box whose height is already fixed.
const PhasesChart = lazy(() => import('@/features/control-panel/sections/widgets/PhasesChart'));

/**
 * «Динаміка по фазах (сьогодні)»: the foreman's book by phase, with the last
 * three days and the week beside it. It headed «Огляд › Виробництво»; since
 * «Р-27d» 3d-3 it heads «Виробництво › Графіки» for a reader of everyone.
 */
export default function PhaseDynamics({ data }: { data: DashboardData }) {
    const { analytics, phasesData } = data;
    return (
        <div>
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
                        <span>Останні 3 дні: {analytics?.global_trends?.last_3_days ?? 0} шт.</span>
                        <span>За тиждень: {analytics?.global_trends?.last_7_days ?? 0} шт.</span>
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
        </div>
    );
}
