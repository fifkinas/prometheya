import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { adminApi } from '@/api/admin.api';
import { ApiError } from '@/api/client';
import { ConfirmProvider, ToastProvider } from '@/components/ui';

import DossierBadge from './DossierBadge';

vi.mock('@/api/admin.api', () => ({
    adminApi: { getWorkerBadge: vi.fn(), issueWorkerBadge: vi.fn(), revokeWorkerBadge: vi.fn() },
}));

function renderSection() {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    render(
        <QueryClientProvider client={queryClient}>
            <ToastProvider>
                <ConfirmProvider>
                    <DossierBadge workerId={7} fullName="Коваленко Олег" />
                </ConfirmProvider>
            </ToastProvider>
        </QueryClientProvider>,
    );
}

const NONE = { issued: false, issued_at: null, issued_by_name: null, editable: true };
const ISSUED = {
    issued: true,
    issued_at: '2026-10-03T06:00:00+03:00',
    issued_by_name: 'Мельник Ганна',
    editable: true,
};

beforeEach(() => {
    vi.clearAllMocks();
});

/** «Т-1»: the badge a person scans at a table. */
describe('DossierBadge', () => {
    it('prints a badge and names the printer, never the code', async () => {
        vi.mocked(adminApi.getWorkerBadge).mockResolvedValue(NONE);
        vi.mocked(adminApi.issueWorkerBadge).mockResolvedValue({ ...ISSUED, printer: 'Офіс' });
        const user = userEvent.setup();
        renderSection();

        expect(await screen.findByText('Бейджа немає.')).toBeInTheDocument();
        await user.click(screen.getByRole('button', { name: 'Видати бейдж' }));

        await waitFor(() => expect(adminApi.issueWorkerBadge).toHaveBeenCalledWith(7));
        expect(
            await screen.findByText('Бейдж надруковано на «Офіс». Попередній більше не діє.'),
        ).toBeInTheDocument();
        expect(screen.getByText('Бейдж видано 03.10.2026 · Мельник Ганна.')).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Видати новий бейдж' })).toBeInTheDocument();
    });

    it('switches a lost badge off only after the confirm', async () => {
        vi.mocked(adminApi.getWorkerBadge).mockResolvedValue(ISSUED);
        vi.mocked(adminApi.revokeWorkerBadge).mockResolvedValue(NONE);
        const user = userEvent.setup();
        renderSection();

        await user.click(await screen.findByRole('button', { name: 'Бейдж загублено' }));
        expect(adminApi.revokeWorkerBadge).not.toHaveBeenCalled();
        await user.click(await screen.findByRole('button', { name: 'Вимкнути бейдж' }));

        await waitFor(() => expect(adminApi.revokeWorkerBadge).toHaveBeenCalledWith(7));
        expect(await screen.findByText('Бейджа немає.')).toBeInTheDocument();
    });

    it('offers nothing to press on a person above the reader on the rank ladder', async () => {
        vi.mocked(adminApi.getWorkerBadge).mockResolvedValue({ ...ISSUED, editable: false });
        renderSection();

        expect(
            await screen.findByText(
                'Видати чи вимкнути бейдж цій людині може лише той, хто вищий за неї рангом.',
            ),
        ).toBeInTheDocument();
        expect(screen.queryByRole('button')).not.toBeInTheDocument();
    });

    it('shows the printer’s refusal in the server’s words', async () => {
        vi.mocked(adminApi.getWorkerBadge).mockResolvedValue(NONE);
        vi.mocked(adminApi.issueWorkerBadge).mockRejectedValue(
            new ApiError(409, { detail: 'Принтер «Офіс» не відповідає — перевірте кабель USB.' }),
        );
        const user = userEvent.setup();
        renderSection();

        await user.click(await screen.findByRole('button', { name: 'Видати бейдж' }));

        expect(
            await screen.findByText('Принтер «Офіс» не відповідає — перевірте кабель USB.'),
        ).toBeInTheDocument();
        expect(screen.getByText('Бейджа немає.')).toBeInTheDocument();
    });
});
