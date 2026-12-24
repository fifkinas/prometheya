import { onlineManager, QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, renderHook, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { foremanApi } from '@/api/foreman.api';
import { foremanKeys } from '@/api/queryKeys';
import {
    useClearAttendanceMutation,
    useMarkEverybodyPresentMutation,
    useUpdateAttendanceMutation,
} from './foremanMutations';

vi.mock('@/api/foreman.api', () => ({
    foremanApi: {
        updateAttendance: vi.fn(() => Promise.reject(new Error('Зміна вже закрита'))),
        clearAttendance: vi.fn(() => Promise.resolve({ status: 'success' })),
        markEverybodyPresent: vi.fn(() => Promise.resolve({ status: 'success', marked: 1 })),
    },
}));

afterEach(() => onlineManager.setOnline(true));

describe('useUpdateAttendanceMutation', () => {
    it('refetches the shift when the server rejects an optimistic mark', async () => {
        // The dashboard writes the mark into the cache before the server
        // answers. Without this invalidation a 409 left the tablet showing
        // attendance the server never accepted, and nothing ever corrected it
        // (ledger A-25).
        const queryClient = new QueryClient({
            defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
        });
        const invalidate = vi.spyOn(queryClient, 'invalidateQueries');
        const wrapper = ({ children }: { children: ReactNode }) => (
            <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
        );

        const { result } = renderHook(() => useUpdateAttendanceMutation(), { wrapper });
        result.current.mutate({
            shiftId: 1,
            workerId: 2,
            isPresent: true,
            hours: 9,
            minutes: 0,
        });

        await waitFor(() => {
            expect(result.current.isError).toBe(true);
        });
        expect(invalidate).toHaveBeenCalledWith({ queryKey: foremanKeys.currentShift() });
    });
});

describe('a mark made while the device is offline («АУ-1»)', () => {
    it('waits without an error, so the finger’s answer stays on screen, and goes out by itself', async () => {
        const queryClient = new QueryClient({
            defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
        });
        const invalidate = vi.spyOn(queryClient, 'invalidateQueries');
        const wrapper = ({ children }: { children: ReactNode }) => (
            <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
        );
        const { result } = renderHook(
            () => ({
                mark: useUpdateAttendanceMutation(),
                clear: useClearAttendanceMutation(),
                everybody: useMarkEverybodyPresentMutation(),
            }),
            { wrapper },
        );
        vi.mocked(foremanApi.updateAttendance).mockClear();
        onlineManager.setOnline(false);

        act(() => {
            result.current.mark.mutate({
                shiftId: 1,
                workerId: 2,
                isPresent: true,
                hours: 9,
                minutes: 0,
            });
            result.current.clear.mutate({ shiftId: 1, workerId: 3 });
            result.current.everybody.mutate(1);
        });

        await waitFor(() => expect(result.current.everybody.isPaused).toBe(true));
        expect(result.current.mark.isPaused).toBe(true);
        expect(result.current.clear.isPaused).toBe(true);
        expect(foremanApi.updateAttendance).not.toHaveBeenCalled();
        // The refetch an error brings would draw the server's old values over
        // every mark made so far.
        expect(invalidate).not.toHaveBeenCalled();

        act(() => onlineManager.setOnline(true));

        await waitFor(() => expect(foremanApi.updateAttendance).toHaveBeenCalledTimes(1));
        await waitFor(() => expect(foremanApi.clearAttendance).toHaveBeenCalledTimes(1));
        await waitFor(() => expect(foremanApi.markEverybodyPresent).toHaveBeenCalledTimes(1));
    });
});
