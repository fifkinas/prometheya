import { useQuery } from '@tanstack/react-query';
import { foremanApi } from '@/api/foreman.api';
import { foremanKeys } from '@/api/queryKeys';

// The code is taken only to gate the query on authorisation (enabled).
//
// `enabled` is the second gate and it is about a right, not a session: both
// routes are behind `submit_reports`, and the foreman panel admits a visitor
// who holds only `print_labels` («Л-3»). Asking anyway would answer 403 twice
// on every mount of a screen that has nothing to do with a shift.
export const useWorkersQuery = (workerCode: string | null, enabled = true) => {
    return useQuery({
        queryKey: foremanKeys.workers(),
        queryFn: () => foremanApi.getWorkers(), // NO ARGUMENTS!
        enabled: enabled && !!workerCode,
        staleTime: 1000 * 60 * 5,
    });
};

export const useCurrentShiftQuery = (workerCode: string | null, enabled = true) => {
    return useQuery({
        queryKey: foremanKeys.currentShift(),
        queryFn: () => foremanApi.getCurrentShift(), // NO ARGUMENTS!
        enabled: enabled && !!workerCode,
    });
};

export const useActiveBatteriesQuery = () => {
    return useQuery({
        queryKey: foremanKeys.activeBatteries(),
        queryFn: () => foremanApi.getActiveBatteries(),
        staleTime: 1000 * 60 * 60, // Cached for an hour -- these change rarely
    });
};

/**
 * The scrap reasons and stages for the defect form.
 *
 * Cached for an hour like the batteries, and for the same reason: the director
 * edits this list a few times a year. A reason added mid-shift reaches the
 * tablet on its next reload, which is soon enough for a field nobody is
 * required to fill in.
 */
export const useDefectOptionsQuery = () => {
    return useQuery({
        queryKey: foremanKeys.defectOptions(),
        queryFn: () => foremanApi.getDefectOptions(),
        staleTime: 1000 * 60 * 60,
    });
};

/**
 * The trial questions waiting on this tablet — asked for only where
 * check-session says the person is asked («Р-17»).
 *
 * Polled, unlike everything else in this file, and that is the whole point of
 * the interval: the row is closed by whichever lead answers first, and the
 * other tablets are standing in front of a modal that has no reason to be
 * there any more. Thirty seconds is short enough that nobody argues with a
 * screen and long enough to be nothing on a LAN.
 *
 * `staleTime: 0` for the same reason — a cached «yes, still open» is exactly
 * the answer this query must not give.
 */
export const useTraineePromotionsQuery = (enabled: boolean) => {
    return useQuery({
        queryKey: foremanKeys.traineePromotions(),
        queryFn: () => foremanApi.getTraineePromotions(),
        enabled,
        staleTime: 0,
        refetchInterval: 30_000,
    });
};

/**
 * «Нові телефони» («СК-30»). Thirty seconds, like the trial question: a person is
 * waiting, the route's limit is per ten minutes, and a tablet stays open all shift.
 */
export const useForemanDeviceRequestsQuery = () => {
    return useQuery({
        queryKey: foremanKeys.deviceRequests(),
        queryFn: () => foremanApi.getDeviceRequests(),
        staleTime: 0,
        refetchInterval: 30_000,
    });
};

// --- «Склад» on the foreman's phone («Ж-4b») ---------------------------------
//
// Each is read only while the tab is open (`TabPanel` unmounts the rest). The
// picker and the warehouses change a few times a month, so five minutes;
// «Мої рухи» is refreshed by the write itself and once a minute besides, so a
// storekeeper's «Підтверджую» in Telegram shows up without a reload.

export const useForemanMaterialsQuery = () => {
    return useQuery({
        queryKey: foremanKeys.warehouseMaterials(),
        queryFn: () => foremanApi.getWarehouseMaterials(),
        staleTime: 1000 * 60 * 5,
    });
};

export const useForemanWarehousesQuery = () => {
    return useQuery({
        queryKey: foremanKeys.warehouses(),
        queryFn: () => foremanApi.getWarehouseList(),
        staleTime: 1000 * 60 * 5,
    });
};

export const useMyMovesQuery = () => {
    return useQuery({
        queryKey: foremanKeys.myMoves(),
        queryFn: () => foremanApi.getMyMoves(),
        refetchInterval: 60_000,
    });
};

/**
 * The roster's day under each name on «Явка» («Р-27» pass 2): today's output,
 * the forecast, the open table and who made the mark. A minute, like the
 * station's own norm clock — the forecast moves with every scan, but nobody
 * reads it to the second. Gated like the shift itself: `submit_reports`.
 */
export const useShiftDayQuery = (enabled: boolean) => {
    return useQuery({
        queryKey: foremanKeys.shiftDay(),
        queryFn: () => foremanApi.getShiftDay(),
        enabled,
        refetchInterval: 60_000,
    });
};
