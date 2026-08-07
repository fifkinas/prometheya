import { useQuery } from '@tanstack/react-query';
import { foremanApi } from '@/api/foreman.api';
import { foremanKeys } from '@/api/queryKeys';

// Принимаем код только для проверки авторизации (enabled)
export const useWorkersQuery = (workerCode: string | null) => {
    return useQuery({
        queryKey: foremanKeys.workers(),
        queryFn: () => foremanApi.getWorkers(), // БЕЗ АРГУМЕНТОВ!
        enabled: !!workerCode,
        staleTime: 1000 * 60 * 5,
    });
};

export const useCurrentShiftQuery = (workerCode: string | null) => {
    return useQuery({
        queryKey: foremanKeys.currentShift(),
        queryFn: () => foremanApi.getCurrentShift(), // БЕЗ АРГУМЕНТОВ!
        enabled: !!workerCode,
    });
};

export const useActiveBatteriesQuery = () => {
    return useQuery({
        queryKey: foremanKeys.activeBatteries(),
        queryFn: () => foremanApi.getActiveBatteries(),
        staleTime: 1000 * 60 * 60, // Кешуємо на 1 годину, вони рідко змінюються
    });
};