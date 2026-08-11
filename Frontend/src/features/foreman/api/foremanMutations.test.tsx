import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { renderHook, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { describe, expect, it, vi } from 'vitest';

import { foremanKeys } from '@/api/queryKeys';
import { useUpdateAttendanceMutation } from './foremanMutations';

vi.mock('@/api/foreman.api', () => ({
    foremanApi: {
        updateAttendance: vi.fn(() => Promise.reject(new Error('Зміна вже закрита'))),
    },
}));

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
