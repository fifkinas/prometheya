import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { renderHook, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { staffApi, type TraineePromotion } from '@/api/staff.api';
import { useDashboardChannel } from '@/hooks/useDashboardChannel';

import { useOpenTrialCount } from './useOpenTrialCount';

vi.mock('@/api/staff.api', () => ({
    staffApi: { getTraineePromotions: vi.fn() },
}));
vi.mock('@/hooks/useDashboardChannel', () => ({ useDashboardChannel: vi.fn(() => false) }));

function question(id: number): TraineePromotion {
    return {
        id,
        worker_id: id,
        worker_name: `Стажер ${id}`,
        spec_code: 'trial_welder',
        spec_label: 'Стажер зварник',
        qualifying_days: 5,
        ended_on: '2026-09-20',
        choices: [],
    };
}

function wrapper({ children }: { children: ReactNode }) {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

beforeEach(() => {
    vi.clearAllMocks();
});

describe('useOpenTrialCount («Р-17»)', () => {
    it('counts the open questions and listens for the night that opens more', async () => {
        vi.mocked(staffApi.getTraineePromotions).mockResolvedValue([question(1), question(2)]);

        const { result } = renderHook(() => useOpenTrialCount(true), { wrapper });

        await waitFor(() => expect(result.current).toBe(2));
        expect(useDashboardChannel).toHaveBeenCalledWith(['staff', 'trainee-promotions'], true);
    });

    it('asks the server nothing for somebody the question is not put to', () => {
        const { result } = renderHook(() => useOpenTrialCount(false), { wrapper });

        expect(result.current).toBe(0);
        expect(staffApi.getTraineePromotions).not.toHaveBeenCalled();
        expect(useDashboardChannel).toHaveBeenCalledWith(['staff', 'trainee-promotions'], false);
    });
});
