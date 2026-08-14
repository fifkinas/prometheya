import { useQuery } from '@tanstack/react-query';

import { adminApi, type StaffMember } from '@/api/admin.api';
import {
    directorApi,
    type BatterySpec,
    type DirectorAnalytics,
    type LiveAttendanceRow,
    type Material,
    type PhasePoint,
    type ShiftLiveStatus,
} from '@/api/director.api';
import { directorKeys } from '@/api/queryKeys';
import { useDashboardChannel } from '@/hooks/useDashboardChannel';

/**
 * Everything the director's screens read, in one query.
 *
 * The fields used to be `any[]`, so a renamed backend field surfaced as an
 * empty panel rather than an error. They are `z.infer` types now — see
 * api/director.api.ts.
 */
export interface DashboardData {
    liveShifts: ShiftLiveStatus[];
    analytics: DirectorAnalytics | null;
    liveAttendance: LiveAttendanceRow[];
    workers: StaffMember[];
    phasesData: PhasePoint[];
    materials: Material[];
    specs: BatterySpec[];
}

/**
 * How often to refetch with no WebSocket telling us to.
 *
 * This is a safety net, not the mechanism: the backend pushes an invalidation
 * the moment a foreman touches attendance, output, a shift or the warehouse.
 * The old value was 15 s × 7 requests, running all shift on every open panel,
 * almost always to re-receive identical data.
 */
const FALLBACK_POLL_MS = 120_000;

export const useDirectorData = (workerCode: string | null, attDate: string) => {
    const queryKey = directorKeys.dashboard(attDate);

    // Push updates only make sense once there is a session to authorize them.
    const isLive = useDashboardChannel(queryKey, !!workerCode);

    const query = useQuery<DashboardData | null>({
        queryKey,
        queryFn: async () => {
            if (!workerCode) return null;

            // Each request falls back to an empty result on its own, so one
            // dead panel cannot blank the other six.
            const [shifts, analytics, attendance, workers, phases, materials, specs] =
                await Promise.all([
                    directorApi.getLiveShifts().catch(() => [] as ShiftLiveStatus[]),
                    directorApi.getAnalytics().catch(() => null),
                    directorApi.getLiveAttendance(attDate).catch(() => [] as LiveAttendanceRow[]),
                    adminApi.getStaff().catch(() => [] as StaffMember[]),
                    directorApi.getPhasesAnalytics().catch(() => [] as PhasePoint[]),
                    directorApi.getMaterials().catch(() => [] as Material[]),
                    directorApi.getSpecs().catch(() => [] as BatterySpec[]),
                ]);

            return {
                liveShifts: shifts,
                analytics,
                liveAttendance: attendance,
                workers,
                phasesData: phases,
                materials,
                specs,
            };
        },
        enabled: !!workerCode, // The query does not fire until there is a session (guards against a flood of 401s)
        refetchInterval: FALLBACK_POLL_MS,
        staleTime: 10_000,
    });

    return { ...query, isLive };
};
