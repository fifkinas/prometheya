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

export const useActiveBatteriesQuery = () => {
    return useQuery({
        queryKey: ['foreman', 'batteries', 'active'],
        queryFn: () => foremanApi.getActiveBatteries(),
        staleTime: 1000 * 60 * 60, // Кешуємо на 1 годину, вони рідко змінюються
    });
};