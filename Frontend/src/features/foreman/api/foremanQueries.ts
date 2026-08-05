import { useQuery } from '@tanstack/react-query';
import { foremanApi } from '@/api/foreman.api';

// Принимаем код только для проверки авторизации (enabled)
export const useWorkersQuery = (workerCode: string | null) => {
    return useQuery({
        queryKey: ['foreman', 'workers'],
        queryFn: () => foremanApi.getWorkers(), // БЕЗ АРГУМЕНТОВ!
        enabled: !!workerCode,
        staleTime: 1000 * 60 * 5,
    });
};

export const useCurrentShiftQuery = (workerCode: string | null) => {
    return useQuery({
        queryKey: ['foreman', 'shift', 'current'],
        queryFn: () => foremanApi.getCurrentShift(), // БЕЗ АРГУМЕНТОВ!
        enabled: !!workerCode,
    });
};