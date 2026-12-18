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
    /**
     * The reads that failed, each with the sentence its error carried
     * («Ж-12»). A failed read still falls back to its empty value, so one dead
     * panel cannot blank the other six; a screen where that empty value would
     * read as a fact («Список» with nobody on it) looks here and says the
     * failure instead. Absent when every read answered.
     */
    failed?: Partial<Record<DashboardRead, string>>;
}

/** The reads the dashboard is made of, by the field each one fills. */
export type DashboardRead =
    | 'liveShifts'
    | 'analytics'
    | 'liveAttendance'
    | 'workers'
    | 'phasesData'
    | 'materials'
    | 'specs';

/** What a failed read says on the screen: the error's own sentence when it has one. */
function failureReason(error: unknown): string {
    return error instanceof Error && error.message
        ? error.message
        : 'Сервер не відповів на запит. Спробуйте ще раз.';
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

/**
 * @param permissions The session's own rights. Each read is asked only when
 *   the right its route checks is held: the order partner («У-1») opens the
 *   panel with `access_control_panel` and `manage_orders` alone, and seven
 *   requests answered 403 and swallowed were seven lies in the server's log.
 * @param showDrafts «Показати чернетки» — pull in shifts the foremen have not
 *   submitted yet. Attendance only; every other panel here is unaffected.
 */
export const useDirectorData = (
    workerCode: string | null,
    attDate: string,
    permissions: readonly string[],
    showDrafts = false,
) => {
    // One query function per key («Ж-12»). Without a session the function
    // below answers null, so that reader gets a key of its own: on the shared
    // one TanStack Query refetched with the options of whichever reader had
    // rendered last, and the panel outside its door (`workerCode` null)
    // emptied the HR officer's «Список» at every push and every save.
    const queryKey = workerCode
        ? directorKeys.dashboard(attDate, showDrafts)
        : directorKeys.dashboardIdle();
    const seesTheFloor = permissions.includes('view_all_logs');
    const seesTheWarehouse = permissions.includes('view_warehouse');

    // Push updates only make sense once there is a session to authorize them,
    // and the server pushes them only to a socket holding `view_all_logs`: off
    // the plant the handshake refuses anybody else, and the client would knock
    // again every five seconds all day.
    const isLive = useDashboardChannel(queryKey, !!workerCode && seesTheFloor);

    const query = useQuery<DashboardData | null>({
        queryKey,
        queryFn: async () => {
            if (!workerCode) return null;

            // Each request falls back to an empty result on its own, so one
            // dead panel cannot blank the other six; the failure is kept
            // beside it, so an empty result is never mistaken for an answer.
            const failed: Partial<Record<DashboardRead, string>> = {};
            const guarded = <T>(
                held: boolean,
                name: DashboardRead,
                read: () => Promise<T>,
                empty: T,
            ): Promise<T> =>
                held
                    ? read().catch((error: unknown) => {
                          failed[name] = failureReason(error);
                          return empty;
                      })
                    : Promise.resolve(empty);
            const floor = <T>(name: DashboardRead, read: () => Promise<T>, empty: T) =>
                guarded(seesTheFloor, name, read, empty);
            const warehouse = <T>(name: DashboardRead, read: () => Promise<T>, empty: T) =>
                guarded(seesTheWarehouse, name, read, empty);
            const [shifts, analytics, attendance, workers, phases, materials, specs] =
                await Promise.all([
                    floor(
                        'liveShifts',
                        () => directorApi.getLiveShifts(attDate),
                        [] as ShiftLiveStatus[],
                    ),
                    floor<DirectorAnalytics | null>(
                        'analytics',
                        () => directorApi.getAnalytics(),
                        null,
                    ),
                    floor(
                        'liveAttendance',
                        () => directorApi.getLiveAttendance(attDate, showDrafts),
                        [] as LiveAttendanceRow[],
                    ),
                    floor('workers', () => adminApi.getStaff(), [] as StaffMember[]),
                    floor('phasesData', () => directorApi.getPhasesAnalytics(), [] as PhasePoint[]),
                    warehouse('materials', () => directorApi.getMaterials(), [] as Material[]),
                    warehouse('specs', () => directorApi.getSpecs(), [] as BatterySpec[]),
                ]);

            return {
                liveShifts: shifts,
                analytics,
                liveAttendance: attendance,
                workers,
                phasesData: phases,
                materials,
                specs,
                ...(Object.keys(failed).length > 0 ? { failed } : {}),
            };
        },
        enabled: !!workerCode, // The query does not fire until there is a session (guards against a flood of 401s)
        refetchInterval: FALLBACK_POLL_MS,
        staleTime: 10_000,
    });

    return { ...query, isLive };
};
