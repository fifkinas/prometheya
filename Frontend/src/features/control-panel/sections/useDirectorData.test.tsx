import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { renderHook, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { adminApi } from '@/api/admin.api';
import { directorApi } from '@/api/director.api';
import { useDashboardChannel } from '@/hooks/useDashboardChannel';
import { useDirectorData } from './useDirectorData';

vi.mock('@/api/admin.api', () => ({ adminApi: { getStaff: vi.fn() } }));
vi.mock('@/api/director.api', () => ({
    directorApi: {
        getLiveShifts: vi.fn(),
        getAnalytics: vi.fn(),
        getLiveAttendance: vi.fn(),
        getPhasesAnalytics: vi.fn(),
        getMaterials: vi.fn(),
        getSpecs: vi.fn(),
    },
}));
vi.mock('@/hooks/useDashboardChannel', () => ({ useDashboardChannel: vi.fn(() => false) }));

function renderData(permissions: string[]) {
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
    );
    return renderHook(() => useDirectorData('028', '2026-10-02', permissions), { wrapper });
}

const floorReads = [
    directorApi.getLiveShifts,
    directorApi.getAnalytics,
    directorApi.getLiveAttendance,
    directorApi.getPhasesAnalytics,
    adminApi.getStaff,
];
const warehouseReads = [directorApi.getMaterials, directorApi.getSpecs];

beforeEach(() => {
    vi.clearAllMocks();
    for (const read of [...floorReads, ...warehouseReads]) {
        vi.mocked(read).mockResolvedValue([] as never);
    }
    vi.mocked(directorApi.getAnalytics).mockResolvedValue(null as never);
});

/**
 * Seven reads, five behind `view_all_logs` and two behind `view_warehouse`
 * (the routes' own gates). The order partner («У-1») holds neither: the panel
 * used to fire all seven, swallow seven 403s, and knock on the dashboard socket
 * every five seconds from Dnipro.
 */
describe('useDirectorData', () => {
    it('asks nothing a partner with no floor or warehouse right would be refused', async () => {
        const { result } = renderData(['access_control_panel', 'manage_orders']);

        await waitFor(() => expect(result.current.isSuccess).toBe(true));
        for (const read of [...floorReads, ...warehouseReads]) {
            expect(read).not.toHaveBeenCalled();
        }
        expect(result.current.data?.workers).toEqual([]);
        expect(useDashboardChannel).toHaveBeenCalledWith(expect.anything(), false);
    });

    it('asks the floor reads and opens the socket on view_all_logs alone', async () => {
        const { result } = renderData(['access_control_panel', 'view_all_logs']);

        await waitFor(() => expect(result.current.isSuccess).toBe(true));
        for (const read of floorReads) {
            expect(read).toHaveBeenCalledTimes(1);
        }
        for (const read of warehouseReads) {
            expect(read).not.toHaveBeenCalled();
        }
        expect(useDashboardChannel).toHaveBeenCalledWith(expect.anything(), true);
    });

    it('asks the warehouse reads on view_warehouse and keeps the socket shut', async () => {
        const { result } = renderData(['access_control_panel', 'view_warehouse']);

        await waitFor(() => expect(result.current.isSuccess).toBe(true));
        for (const read of warehouseReads) {
            expect(read).toHaveBeenCalledTimes(1);
        }
        for (const read of floorReads) {
            expect(read).not.toHaveBeenCalled();
        }
        expect(useDashboardChannel).toHaveBeenCalledWith(expect.anything(), false);
    });
});
