import { useQuery } from '@tanstack/react-query';
import { foremanApi } from '@/api/foreman.api';
import { foremanKeys } from '@/api/queryKeys';

// The code is taken only to gate the query on authorisation (enabled)
export const useWorkersQuery = (workerCode: string | null) => {
    return useQuery({
        queryKey: foremanKeys.workers(),
        queryFn: () => foremanApi.getWorkers(), // NO ARGUMENTS!
        enabled: !!workerCode,
        staleTime: 1000 * 60 * 5,
    });
};

export const useCurrentShiftQuery = (workerCode: string | null) => {
    return useQuery({
        queryKey: foremanKeys.currentShift(),
        queryFn: () => foremanApi.getCurrentShift(), // NO ARGUMENTS!
        enabled: !!workerCode,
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
 * The blocking questions waiting on this tablet.
 *
 * Polled, unlike everything else in this file, and that is the whole point of
 * the interval: the row is closed by whichever foreman answers first, and the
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
