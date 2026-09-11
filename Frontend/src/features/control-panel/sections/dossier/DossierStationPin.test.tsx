import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { adminApi } from '@/api/admin.api';
import { ToastProvider } from '@/components/ui';

import DossierStationPin from './DossierStationPin';

vi.mock('@/api/admin.api', () => ({
    adminApi: { getWorkerStationPin: vi.fn(), setWorkerStationPin: vi.fn() },
}));

function renderSection() {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    render(
        <QueryClientProvider client={queryClient}>
            <ToastProvider>
                <DossierStationPin workerId={7} />
            </ToastProvider>
        </QueryClientProvider>,
    );
}

beforeEach(() => {
    vi.clearAllMocks();
});

/** «З-5b»: HR sets the digits a person types at a station. */
describe('DossierStationPin', () => {
    it('sets a PIN for the person and says so, without showing the digits back', async () => {
        vi.mocked(adminApi.getWorkerStationPin).mockResolvedValue({
            is_set: false,
            set_at: null,
            editable: true,
        });
        vi.mocked(adminApi.setWorkerStationPin).mockResolvedValue({
            is_set: true,
            set_at: '2026-09-11T06:00:00Z',
            editable: true,
        });
        const user = userEvent.setup();
        renderSection();

        expect(await screen.findByText('Пароль для столу не задано.')).toBeInTheDocument();
        await user.type(screen.getByLabelText('Пароль для столу'), '4821');
        await user.click(screen.getByRole('button', { name: 'Задати пароль для столу' }));

        await waitFor(() => expect(adminApi.setWorkerStationPin).toHaveBeenCalledWith(7, '4821'));
        expect(await screen.findByText('Пароль для входу за столом збережено')).toBeInTheDocument();
        expect(screen.getByText('Пароль для столу задано 11.09.2026.')).toBeInTheDocument();
        expect(screen.getByLabelText('Новий пароль для столу')).toHaveValue('');
    });

    it('offers nothing to press on a person above the reader on the rank ladder', async () => {
        vi.mocked(adminApi.getWorkerStationPin).mockResolvedValue({
            is_set: true,
            set_at: '2026-09-03T07:00:00Z',
            editable: false,
        });
        renderSection();

        expect(await screen.findByText('Пароль для столу задано 03.09.2026.')).toBeInTheDocument();
        expect(
            screen.getByText(
                'Змінити пароль для столу цій людині може лише той, хто вищий за неї рангом.',
            ),
        ).toBeInTheDocument();
        // A password field has no textbox role, so ask for the input itself.
        expect(document.querySelector('input')).toBeNull();
        expect(screen.queryByRole('button')).not.toBeInTheDocument();
    });

    it('clears a PIN with one press — typing new digits undoes it', async () => {
        vi.mocked(adminApi.getWorkerStationPin).mockResolvedValue({
            is_set: true,
            set_at: '2026-09-03T07:00:00Z',
            editable: true,
        });
        vi.mocked(adminApi.setWorkerStationPin).mockResolvedValue({
            is_set: false,
            set_at: null,
            editable: true,
        });
        const user = userEvent.setup();
        renderSection();

        await user.click(await screen.findByRole('button', { name: 'Прибрати пароль для столу' }));

        await waitFor(() => expect(adminApi.setWorkerStationPin).toHaveBeenCalledWith(7, null));
        expect(await screen.findByText('Пароль для входу за столом прибрано')).toBeInTheDocument();
        expect(screen.getByText('Пароль для столу не задано.')).toBeInTheDocument();
    });
});
