import { useQuery } from '@tanstack/react-query';
import { directorApi } from '@/api/director.api';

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

export const useDirectorData = (adminCode: string | null, attDate: string) => {
    return useQuery<DashboardData | null>({
        queryKey: ['director_dashboard', adminCode, attDate],
        queryFn: async () => {
            if (!adminCode) return null;

            // Виконуємо всі запити паралельно
            const [shiftsRes, analyticsRes, attRes, workersRes, phasesRes, matRes, specRes] = await Promise.all([
                directorApi.getLiveShifts(adminCode),
                directorApi.getAnalytics(adminCode),
                fetch(`/api/v1/director/shifts/live-attendance?date=${attDate}`, { headers: { 'admin-code': adminCode } }).then(r => r.json()),
                fetch(`/api/v1/admin/leaderboard`, { headers: { 'admin-code': adminCode } }).then(r => r.json()),
                directorApi.getPhasesAnalytics(adminCode).catch(() => ({ status: 'error', data: [] })),
                directorApi.getMaterials(adminCode).catch(() => []),
                directorApi.getSpecs(adminCode).catch(() => [])
            ]);

            return {
                liveShifts: shiftsRes?.status === 'success' ? shiftsRes.data : [],
                analytics: analyticsRes?.status === 'success' ? analyticsRes : null,
                liveAttendance: attRes?.status === 'success' ? (attRes.data || []) : [],
                workers: workersRes?.status === 'success' ? (workersRes.data || []) : [],
                phasesData: phasesRes?.status === 'success' ? (phasesRes.data || []) : [],

                // 🔥 ФІКС: api.getMaterials та api.getSpecs вже повертають чистий масив!
                materials: matRes || [],
                specs: specRes || []
            };
        },
        enabled: !!adminCode, // Запит не полетить, поки немає токена
        refetchInterval: 15000, // React Query сам оновлюватиме дані кожні 15с
        staleTime: 10000,
    });
};