import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { staffApi } from '@/api/staff.api';
import { ToastProvider } from '@/components/ui';
import HomeLoginSwitchCard from './HomeLoginSwitchCard';

vi.mock('@/api/staff.api', () => ({
    staffApi: { getHomeLoginSwitch: vi.fn(), setHomeLoginSwitch: vi.fn() },
}));

const OFF = { enabled: false, updated_at: null, updated_by: null };

function renderCard() {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    return render(
        <QueryClientProvider client={queryClient}>
            <ToastProvider>
                <HomeLoginSwitchCard />
            </ToastProvider>
        </QueryClientProvider>,
    );
}

describe('HomeLoginSwitchCard', () => {
    beforeEach(() => {
        vi.clearAllMocks();
        vi.mocked(staffApi.getHomeLoginSwitch).mockResolvedValue(OFF);
    });

    it('shows the stored state, off by default', async () => {
        renderCard();
        const toggle = await screen.findByRole('switch');
        expect(toggle).not.toBeChecked();
        expect(screen.getByText('Вимкнено')).toBeInTheDocument();
    });

    it('turns it on and shows who moved it, from the server answer', async () => {
        vi.mocked(staffApi.setHomeLoginSwitch).mockResolvedValue({
            enabled: true,
            updated_at: '2026-11-16T19:00:00+02:00',
            updated_by: 'Директор Тестовий',
        });
        const user = userEvent.setup();
        renderCard();
        await user.click(await screen.findByRole('switch'));
        await waitFor(() => expect(staffApi.setHomeLoginSwitch).toHaveBeenCalledWith(true));
        expect(await screen.findByText('Увімкнено')).toBeInTheDocument();
        expect(screen.getByRole('switch')).toBeChecked();
        expect(screen.getByText(/Директор Тестовий/)).toBeInTheDocument();
    });

    it('a refused flip leaves the switch where it was and says the server sentence', async () => {
        vi.mocked(staffApi.setHomeLoginSwitch).mockRejectedValue(new Error('Недостатньо прав'));
        const user = userEvent.setup();
        renderCard();
        await user.click(await screen.findByRole('switch'));
        expect(await screen.findByRole('alert')).toHaveTextContent('Недостатньо прав');
        expect(screen.getByRole('switch')).not.toBeChecked();
    });
});
