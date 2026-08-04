import { useQuery } from '@tanstack/react-query';
import { foremanApi } from '@/api/foreman.api';

export const useWorkersQuery = (foremanCode: string) => {
    return useQuery({
        queryKey: ['foreman', 'workers', foremanCode],
        queryFn: () => foremanApi.getWorkers(foremanCode),
        enabled: !!foremanCode, // Запрос пойдет только если есть код
        staleTime: 1000 * 60 * 5, // Кешируем на 5 минут
    });
};

export const useCurrentShiftQuery = (foremanCode: string) => {
    return useQuery({
        queryKey: ['foreman', 'shift', 'current', foremanCode],
        queryFn: () => foremanApi.getCurrentShift(foremanCode),
        enabled: !!foremanCode,
    });
};