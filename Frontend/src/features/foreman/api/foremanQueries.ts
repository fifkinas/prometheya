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
