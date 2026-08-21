import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ConfirmProvider, ToastProvider } from '@/components/ui';
import ArchivedWorkersPanel from './ArchivedWorkersPanel';
import { adminApi, type ArchivedWorker } from '@/api/admin.api';

vi.mock('@/api/admin.api', () => ({
    adminApi: {
        getArchivedWorkers: vi.fn(),
        restoreWorker: vi.fn(),
    },
}));

const leaver: ArchivedWorker = {
    id: 12,
    unique_code: '101',
    full_name: 'Пішов Петро',
    specialization: 'solderer',
    system_role: 'worker',
    archived_at: '2026-08-20T10:15:00+03:00',
    archived_by: 'Директор Дмитро',
};

function renderPanel() {
    const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const wrapper = ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={queryClient}>
            <ToastProvider>
                <ConfirmProvider>{children}</ConfirmProvider>
            </ToastProvider>
        </QueryClientProvider>
    );
    return render(<ArchivedWorkersPanel />, { wrapper });
}

/**
 * The list exists because of a refusal elsewhere: reusing a reserved number is
 * answered with «закріплений за: Пішов Петро — в архіві», and the person named
 * appears on no roster. Without this panel that message names a ghost.
 */
describe('ArchivedWorkersPanel', () => {
    beforeEach(() => {
        vi.mocked(adminApi.getArchivedWorkers).mockResolvedValue([leaver]);
        vi.mocked(adminApi.restoreWorker).mockResolvedValue({
            status: 'success',
            data: { full_name: 'Пішов Петро', unique_code: '101' },
        });
    });

    it('stays folded until asked, and counts who is inside', async () => {
        renderPanel();

        expect(await screen.findByRole('button', { name: /Архів \(1\)/ })).toBeInTheDocument();
        expect(screen.queryByText('Пішов Петро')).not.toBeInTheDocument();
    });

    it('names the person and the number still held by them', async () => {
        renderPanel();

        await userEvent.click(await screen.findByRole('button', { name: /Архів/ }));

        expect(await screen.findByText('Пішов Петро')).toBeInTheDocument();
        expect(screen.getByText(/№ 101/)).toBeInTheDocument();
        expect(screen.getByText(/Директор Дмитро/)).toBeInTheDocument();
    });

    it('puts somebody back under the number that stayed theirs', async () => {
        renderPanel();

        await userEvent.click(await screen.findByRole('button', { name: /Архів/ }));
        await userEvent.click(await screen.findByRole('button', { name: /Повернути/ }));
        expect(await screen.findByText(/під своїм табельним номером 101/)).toBeInTheDocument();
        await userEvent.click(screen.getByRole('button', { name: 'Повернути у штат' }));

        await waitFor(() => {
            expect(adminApi.restoreWorker).toHaveBeenCalledWith(12);
        });
    });

    it('says the archive is empty rather than showing an empty box', async () => {
        vi.mocked(adminApi.getArchivedWorkers).mockResolvedValue([]);
        renderPanel();

        await userEvent.click(await screen.findByRole('button', { name: /Архів/ }));

        expect(await screen.findByText('Архів порожній')).toBeInTheDocument();
    });
});
