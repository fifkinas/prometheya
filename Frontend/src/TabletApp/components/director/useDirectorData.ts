import { useQuery } from '@tanstack/react-query';
import { directorApi } from '@/api/director.api';
import { api } from '@/api/client';

// Жорстка типізація того, що ми віддаємо компоненту
export interface DashboardData {
    liveShifts: any[];
    analytics: any;
    liveAttendance: any[];
    workers: any[];
    phasesData: any[];
    materials: any[];
    specs: any[];
}

export const useDirectorData = (workerCode: string | null, attDate: string) => {
    return useQuery<DashboardData | null>({
        // Кеш тепер залежить тільки від дати
        queryKey: ['director_dashboard', attDate],
        queryFn: async () => {
            if (!workerCode) return null;

            // Виконуємо всі запити паралельно через захищений API клієнт
            const [shiftsRes, analyticsRes, attRes, workersRes, phasesRes, matRes, specRes] = await Promise.all([
                directorApi.getLiveShifts().catch(() => ({ status: 'error', data: [] })),
                directorApi.getAnalytics().catch(() => null),
                directorApi.getLiveAttendance(attDate).catch(() => ({ status: 'error', is_empty: true, data: [] })),
                api.get<{ status: string; data: any[] }>('/api/v1/admin/leaderboard').catch(() => ({ status: 'error', data: [] })),
                directorApi.getPhasesAnalytics().catch(() => ({ status: 'error', data: [] })),
                directorApi.getMaterials().catch(() => []),
                directorApi.getSpecs().catch(() => [])
            ]);

            return {
                liveShifts: shiftsRes?.status === 'success' ? shiftsRes.data : [],
                analytics: analyticsRes?.status === 'success' ? analyticsRes : null,
                liveAttendance: attRes?.status === 'success' ? (attRes.data || []) : [],
                workers: workersRes?.status === 'success' ? (workersRes.data || []) : [],
                phasesData: phasesRes?.status === 'success' ? (phasesRes.data || []) : [],
                materials: matRes || [],
                specs: specRes || []
            };
        },
        enabled: !!workerCode, // Запит не полетить, поки немає сесії (захист від 401 спаму)
        refetchInterval: 15000, // React Query сам оновлюватиме дані кожні 15с
        staleTime: 10000,
    });
};